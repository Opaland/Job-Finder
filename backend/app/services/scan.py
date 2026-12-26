"""Orchestration d'un scan : interroger les sources, dédoublonner, scorer, enregistrer.

Règle absolue : un scan n'archive et ne supprime JAMAIS une offre. Une offre qui
n'apparaît plus à la source est marquée `still_online=False`, mais elle reste
visible et son statut n'est modifié que par l'utilisateur.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import asdict
from datetime import timedelta

from sqlalchemy.orm import Session

from ..config import settings
from ..connectors import ALL_CONNECTORS
from ..connectors.base import resume_erreur
from ..models import DESCRIPTION_COMPLETE_MIN, STATUTS_CLOS, Offer, Profile, ScanRun, local_now
from .claude_ai import ai_score_offer, cli_available
from .diagnostic import CHAMPS_ATTENDUS, champs_vides_sur_toutes_les_offres
from .enrich import fetch_full_description
from .scoring import combined_score, score_offer
from .textutils import fingerprint, normalize, titles_similar
from .verrou import ScanDejaEnCours, verrou_scan

logger = logging.getLogger("jobfinder.scan")

# Un seul scan à la fois.
_scan_lock = threading.Lock()
_current_scan: dict = {"running": False, "scan_id": None}

# Budget de temps de l'affinage IA : avec un timeout CLI jusqu'à 300s par offre,
# ai_max_offers_per_scan réglé trop haut dépasse l'ExecutionTimeLimit d'1h de la
# tâche planifiée Windows (tache-quotidienne.xml) — le process serait alors tué
# avant même la construction du digest/email. Cette marge laisse de quoi
# terminer le scan et envoyer le digest même un jour anormalement lent, quel que
# soit ce réglage ; les offres non affinées restent candidates au prochain scan
# (ai_score reste None).
AI_BUDGET_SECONDES = 20 * 60


# Politesse envers un site qu'on lit sans y être invité : une page par seconde.
ENRICHISSEMENT_PAUSE_SECONDES = 1.0
# Trois pages refusées d'affilée = le site nous bloque (anti-robot), pas trois
# annonces illisibles : on s'arrête là, et ces offres seront retentées.
ENRICHISSEMENT_ECHECS_MAX = 3


def scan_status() -> dict:
    return dict(_current_scan)


def profile_to_dict(profile: Profile) -> dict:
    return {
        "target_titles": profile.target_titles or [],
        "skills": profile.skills or [],
        "location_keywords": profile.location_keywords or [],
        "radius_km": profile.radius_km,
        "remote_ok": profile.remote_ok,
        "contracts": profile.contracts or [],
        "sector_bonus": profile.sector_bonus or [],
        "excluded_keywords": profile.excluded_keywords or [],
        "scoring_weights": profile.scoring_weights or {},
        "search_queries": profile.search_queries or [],
        "min_salary": profile.min_salary,
    }


def offer_to_scoring_dict(offer: Offer) -> dict:
    return {
        "title": offer.title,
        "company": offer.company,
        "location": offer.location,
        "description": offer.description,
        "contract_type": offer.contract_type,
        "remote": offer.remote,
        "salary_text": offer.salary_text,
        "ai_reason": offer.ai_reason,
    }


def rescore_offer(offer: Offer, profile_dict: dict) -> None:
    """Recalcule score, détail et score final d'une offre (l'avis IA existant est conservé)."""
    result = score_offer(offer_to_scoring_dict(offer), profile_dict)
    offer.score = result.score
    offer.score_breakdown = result.breakdown
    offer.final_score = combined_score(offer.score, offer.ai_score)


def enrichir_description(offer: Offer, raw, profile_dict: dict) -> bool:
    """Complète la description si la source en fournit une plus riche, et re-score.

    Appelé par les deux branches du scan : l'offre revue sur sa propre source,
    et l'offre retrouvée sur une AUTRE source (le jumeau). Sans cela, une offre
    d'abord collectée en extrait chez HelloWork puis retrouvée complète chez
    France Travail gardait son score d'extrait pour toujours.
    """
    if len(raw.description or "") <= len(offer.description or ""):
        return False
    offer.description = raw.description
    offer.ai_score = None      # l'avis IA portait sur l'extrait
    offer.ai_reason = ""
    rescore_offer(offer, profile_dict)
    return True


def enrichir_offres_courtes(
    db: Session,
    profile_dict: dict,
    *,
    sources: set[str],
    recuperer=None,
    pause: float | None = None,
) -> dict:
    """Va lire la page des meilleures offres qui n'ont qu'un extrait, et re-score.

    Mesuré le 12/12/2026 : 93,6 % des offres HelloWork arrivent avec une
    description de 15 à 33 caractères — zéro matière pour le critère
    Compétences, pour l'avis IA, pour la lettre. Jusqu'ici la description
    complète n'arrivait que si l'utilisateur cliquait « Enrichir » offre par
    offre ; le scan le fait maintenant lui-même, pour les offres qui en valent
    la peine.

    Garde-fous :
    - seulement les sources qui déclarent `description_sur_la_page` ;
    - seulement les offres non closes, encore en ligne, au-dessus de
      `enrich_min_score`, les mieux notées d'abord, `enrich_max_per_scan` au plus ;
    - UNE tentative automatique par offre (`enrichment_tried_at`) : une page
      illisible n'est pas relue chaque matin. Le bouton « Enrichir » reste là ;
    - trois échecs d'affilée arrêtent tout — c'est un blocage, pas trois pages
      illisibles — et ces trois offres ne sont PAS marquées comme tentées.

    Ne change jamais un statut. `recuperer` est le point d'entrée réseau : les
    tests de l'orchestration en fournissent un autre, comme ils fournissent un
    connecteur factice.
    """
    # Défauts lus à l'appel, pas à la définition (ils restent remplaçables).
    recuperer = recuperer or fetch_full_description
    pause = ENRICHISSEMENT_PAUSE_SECONDES if pause is None else pause
    bilan = {"tentees": 0, "enrichies": 0, "interrompu": False}
    if not sources or settings.enrich_max_per_scan <= 0:
        return bilan
    from sqlalchemy import func

    candidates = (
        db.query(Offer)
        .filter(
            Offer.source.in_(sources),
            Offer.enrichment_tried_at.is_(None),
            Offer.still_online.is_(True),
            Offer.status.notin_(STATUTS_CLOS),
            Offer.score >= settings.enrich_min_score,
            # Même seuil que le score et les pépites : entre 300 et 400
            # caractères, une offre n'était ni complétée ni « complète ».
            func.length(Offer.description) < DESCRIPTION_COMPLETE_MIN,
            Offer.url != "",
        )
        .order_by(Offer.score.desc(), Offer.id)
        .limit(settings.enrich_max_per_scan)
        .all()
    )
    echecs_d_affilee: list[Offer] = []
    for rang, offer in enumerate(candidates):
        if rang and pause:
            time.sleep(pause)
        texte = recuperer(offer.url)
        offer.enrichment_tried_at = local_now()
        bilan["tentees"] += 1
        if texte and len(texte) > len(offer.description or ""):
            offer.description = texte
            offer.ai_score = None      # l'avis IA éventuel portait sur l'extrait
            offer.ai_reason = ""
            rescore_offer(offer, profile_dict)
            bilan["enrichies"] += 1
            echecs_d_affilee = []
            continue
        echecs_d_affilee.append(offer)
        if len(echecs_d_affilee) >= ENRICHISSEMENT_ECHECS_MAX:
            for bloquee in echecs_d_affilee:
                bloquee.enrichment_tried_at = None
            bilan["tentees"] -= len(echecs_d_affilee)
            bilan["interrompu"] = True
            logger.warning(
                "Enrichissement interrompu : %d pages refusées d'affilée (blocage probable).",
                ENRICHISSEMENT_ECHECS_MAX,
            )
            break
    db.commit()
    return bilan


def index_offres_connues(db: Session):
    """Index en mémoire des offres connues, construits en un seul parcours.

    Renvoie (known_ids, fingerprints, company_index) — utilisés par le scan et
    par l'import CSV pour dédoublonner sans une requête par ligne.
    """
    known_ids: dict[tuple[str, str], int] = {}
    fingerprints: dict[str, int] = {}
    company_index: dict[str, list[tuple[int, str]]] = {}
    for oid, osource, osource_id, ofp, otitle, ocompany in db.query(
        Offer.id, Offer.source, Offer.source_id, Offer.fingerprint, Offer.title, Offer.company
    ).all():
        known_ids[(osource, osource_id)] = oid
        fingerprints.setdefault(ofp, oid)
        key = normalize(ocompany or "")
        if len(key) >= 3:
            company_index.setdefault(key, []).append((oid, otitle))
    return known_ids, fingerprints, company_index


def find_twin(
    db: Session,
    title: str,
    company: str,
    *,
    fingerprints: dict[str, int] | None = None,
    company_index: dict[str, list[tuple[int, str]]] | None = None,
) -> Offer | None:
    """Offre déjà suivie correspondant à (titre, entreprise), ou None.

    Règle unique du dédoublonnage, partagée par le scan et l'ajout manuel :
    empreinte exacte d'abord, puis même entreprise + titre quasi identique.
    Sans entreprise identifiée, aucune fusion : deux « Test Manager H/F »
    d'entreprises inconnues peuvent être deux offres distinctes.

    `fingerprints` (empreinte → id) et `company_index` (entreprise normalisée →
    [(id, titre)]) sont fournis par le scan pour éviter une requête par offre.
    """
    company_key = normalize(company or "")
    if not company_key:
        return None
    fp = fingerprint(title, company)
    if fingerprints is not None:
        twin_id = fingerprints.get(fp)
        twin = db.get(Offer, twin_id) if twin_id else None
    else:
        twin = db.query(Offer).filter(Offer.fingerprint == fp).first()
    if twin is not None or len(company_key) < 3:
        return twin
    if company_index is not None:
        candidates = company_index.get(company_key, [])
    else:
        candidates = [
            (oid, otitle)
            for oid, otitle, ocompany in db.query(Offer.id, Offer.title, Offer.company).all()
            if normalize(ocompany or "") == company_key
        ]
    for oid, otitle in candidates:
        if titles_similar(title, otitle):
            return db.get(Offer, oid)
    return None


def run_scan(db: Session, trigger: str = "manuel") -> ScanRun:
    """Exécute un scan complet. Bloquant — à lancer dans un thread/background task.

    Deux verrous : un verrou mémoire (deux requêtes du même processus) et un
    verrou de fichier (l'interface et la tâche planifiée sont deux processus).
    """
    if not _scan_lock.acquire(blocking=False):
        raise ScanDejaEnCours("Un scan est déjà en cours")
    try:
        with verrou_scan():
            return _executer_scan(db, trigger)
    finally:
        _scan_lock.release()


def _executer_scan(db: Session, trigger: str) -> ScanRun:
    """Corps du scan, verrous déjà pris."""
    run = ScanRun(trigger=trigger, status="en_cours")
    db.add(run)
    db.commit()
    _current_scan.update({"running": True, "scan_id": run.id})

    try:
        profile = db.get(Profile, 1)
        profile_dict = profile_to_dict(profile)
        enabled = profile.sources_enabled or {}
        stats: dict[str, dict] = {}

        # Index en mémoire des offres connues : évite deux requêtes par offre.
        known_ids, fingerprints, company_index = index_offres_connues(db)

        for connector in ALL_CONNECTORS:
            if not enabled.get(connector.name, True):
                stats[connector.name] = {"label": connector.label, "skipped": True}
                continue
            logger.info("Scan de %s…", connector.label)
            source_stat = {
                "label": connector.label,
                "fetched": 0, "new": 0, "seen": 0, "errors": [],
                "configured": connector.is_configured(),
            }
            try:
                result = connector.fetch(profile_dict)
            except Exception as exc:  # noqa: BLE001 — un connecteur ne doit jamais tuer le scan
                logger.exception("Connecteur %s en erreur", connector.name)
                source_stat["errors"].append(f"Erreur inattendue : {resume_erreur(exc)}")
                stats[connector.name] = source_stat
                continue

            source_stat["errors"].extend(result.errors)
            source_stat["fetched"] = len(result.offers)
            # Même détection qu'un diagnostic manuel (python -m app.cli sources),
            # mais sur les offres déjà récupérées — jamais une deuxième requête
            # réseau : une source qui réussit à vide (champ manquant sur toutes
            # les offres) est sinon invisible pendant le scan quotidien.
            champs_vides = champs_vides_sur_toutes_les_offres(
                [asdict(o) for o in result.offers], CHAMPS_ATTENDUS
            )
            if champs_vides:
                source_stat["champs_vides"] = champs_vides

            for raw in result.offers:
                if not raw.title or not raw.source_id:
                    continue
                existing_id = known_ids.get((raw.source, str(raw.source_id)))
                if existing_id:
                    existing = db.get(Offer, existing_id)
                    existing.last_seen_at = local_now()
                    existing.still_online = True
                    enrichir_description(existing, raw, profile_dict)
                    source_stat["seen"] += 1
                    continue

                twin = find_twin(
                    db, raw.title, raw.company,
                    fingerprints=fingerprints, company_index=company_index,
                )
                if twin:
                    # Même offre déjà connue via une autre source : on note la piste
                    # supplémentaire sans créer de doublon.
                    twin.last_seen_at = local_now()
                    twin.still_online = True
                    # L'autre source apporte souvent une description plus
                    # complète : même traitement que sur la source d'origine.
                    enrichir_description(twin, raw, profile_dict)
                    others = list(twin.other_sources or [])
                    entry = {"source": raw.source, "url": raw.url}
                    if raw.url and entry not in others and raw.url != twin.url:
                        others.append(entry)
                        twin.other_sources = others
                    source_stat["seen"] += 1
                    continue

                offer = Offer(
                    fingerprint=fingerprint(raw.title, raw.company),
                    source=raw.source,
                    source_id=str(raw.source_id),
                    title=raw.title[:300],
                    company=(raw.company or "")[:200],
                    location=(raw.location or "")[:200],
                    description=raw.description or "",
                    url=raw.url or "",
                    contract_type=(raw.contract_type or "")[:60],
                    salary_text=(raw.salary_text or "")[:200],
                    remote=bool(raw.remote),
                    published_at=raw.published_at,
                )
                rescore_offer(offer, profile_dict)
                offer.status_history = [
                    {"status": "nouvelle", "date": local_now().isoformat(), "par": "scan"}
                ]
                db.add(offer)
                db.flush()
                known_ids[(offer.source, offer.source_id)] = offer.id
                fingerprints.setdefault(offer.fingerprint, offer.id)
                new_key = normalize(offer.company or "")
                if len(new_key) >= 3:
                    company_index.setdefault(new_key, []).append((offer.id, offer.title))
                source_stat["new"] += 1

            db.commit()
            stats[connector.name] = source_stat

        # Marque hors-ligne les offres non revues depuis 15 jours (sans toucher
        # au statut) — uniquement pour les sources qui ont RÉELLEMENT ramené des
        # offres. Une source qui répond « 200 OK, 0 offre » parce que son format
        # a changé n'a rien balayé : sans cette exigence, toutes ses offres —
        # bien en ligne — se seraient signalées « plus en ligne » au 15e jour.
        swept_sources = [
            name for name, s in stats.items()
            if not s.get("skipped") and s.get("fetched", 0) > 0
        ]
        if swept_sources:
            cutoff = local_now() - timedelta(days=15)
            db.query(Offer).filter(
                Offer.last_seen_at < cutoff,
                Offer.still_online.is_(True),
                Offer.source.in_(swept_sources),
            ).update({"still_online": False}, synchronize_session=False)
            db.commit()

        # Descriptions complètes des meilleures offres arrivées en extrait —
        # AVANT l'affinage IA, pour que l'avis porte sur l'annonce entière.
        enrichissement = enrichir_offres_courtes(
            db, profile_dict,
            sources={
                c.name for c in ALL_CONNECTORS
                if getattr(c, "description_sur_la_page", False) and enabled.get(c.name, True)
            },
        )

        # Affinage IA (session locale Claude Code) des meilleures offres sans avis.
        # Pas de filtre sur la date de collecte : une offre enrichie (avis IA remis
        # à zéro) redevient candidate au prochain scan ; le volume reste borné par
        # ai_max_offers_per_scan, les mieux notées d'abord.
        ai_refined = 0
        if cli_available():
            candidates = (
                db.query(Offer)
                .filter(
                    Offer.ai_score.is_(None),
                    Offer.score >= settings.ai_min_rule_score,
                    Offer.status.notin_(STATUTS_CLOS),
                )
                .order_by(Offer.score.desc())
                .limit(settings.ai_max_offers_per_scan)
                .all()
            )
            profile_row = db.get(Profile, 1)
            ai_debut = time.monotonic()
            for offer in candidates:
                if time.monotonic() - ai_debut > AI_BUDGET_SECONDES:
                    logger.warning(
                        "Affinage IA interrompu (budget de temps dépassé) : %d offre(s) "
                        "affinée(s) sur %d — les autres seront reprises au prochain scan.",
                        ai_refined, len(candidates),
                    )
                    break
                verdict = ai_score_offer(offer_to_scoring_dict(offer), profile_row.cv_text)
                if verdict is None:
                    break  # CLI indisponible ou en échec : on n'insiste pas.
                offer.ai_score, offer.ai_reason = verdict
                offer.final_score = combined_score(offer.score, offer.ai_score)
                ai_refined += 1
            db.commit()

        run.finished_at = local_now()
        run.status = "termine"
        run.source_stats = stats
        run.new_count = sum(s.get("new", 0) for s in stats.values())
        run.seen_count = sum(s.get("seen", 0) for s in stats.values())
        run.error_count = sum(len(s.get("errors", [])) for s in stats.values())
        if ai_refined:
            stats["_ia"] = {"label": "Affinage IA (Claude local)", "refined": ai_refined}
        if enrichissement["tentees"] or enrichissement["interrompu"]:
            stats["_enrichissement"] = {"label": "Descriptions complétées", **enrichissement}
        run.source_stats = stats
        db.commit()

        from .journal import log_event

        log_event(db, "scan", f"Scan {trigger} terminé : {run.new_count} nouvelle(s) offre(s), "
                              f"{run.seen_count} déjà connue(s), {run.error_count} erreur(s) de source.")
        return run
    except Exception:
        run.finished_at = local_now()
        run.status = "erreur"
        db.commit()
        raise
    finally:
        _current_scan.update({"running": False})


def run_full_scan(db: Session, trigger: str, send_email: bool):
    """Pipeline complet scan → digest → email éventuel.

    Point d'entrée unique du scan manuel (routeur), du scan quotidien
    (scheduler) et de la CLI : toute étape ajoutée ici profite aux trois.
    Renvoie (ScanRun, Digest, email_envoyé).
    """
    from .digest import build_digest, send_digest_email
    from .sauvegarde import sauvegarde_automatique

    run = run_scan(db, trigger=trigger)
    # Sauvegarde du jour (au plus une par jour, ne lève jamais) : ici et pas
    # dans le planificateur, pour que la tâche planifiée Windows (CLI), le
    # scan quotidien de l'appli ouverte et le scan manuel en profitent tous —
    # qui ne lance que des scans manuels a autant besoin d'être protégé.
    sauvegarde_automatique(db)
    # Le scan a pu durer vingt minutes (affinage IA) : ce que cette session a
    # chargé au début est peut-être périmé (statut changé entre-temps depuis
    # l'interface). Sans cela, l'email annonçait « à relancer » une offre
    # postulée à l'instant — le filtre SQL voyait la ligne fraîche, le contenu
    # lisait l'objet ancien.
    db.expire_all()
    digest = build_digest(db)
    sent = send_digest_email(db, digest) if send_email else False
    return run, digest, sent


def rescore_all(db: Session) -> int:
    """Recalcule le score règles de toutes les offres (après modification du profil)."""
    profile = db.get(Profile, 1)
    profile_dict = profile_to_dict(profile)
    count = 0
    for offer in db.query(Offer).all():
        rescore_offer(offer, profile_dict)
        count += 1
    db.commit()
    return count
