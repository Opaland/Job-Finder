"""Construction du point quotidien (digest) : nouvelles offres classées + état des lieux."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, load_only

from ..models import (
    STATUS_LABELS,
    STATUTS_ACTIFS,
    STATUTS_CANDIDATURE,
    STATUTS_CLOS,
    STATUTS_EN_ATTENTE,
    STATUTS_NON_TRAITES,
    Digest,
    Offer,
    Profile,
    ScanRun,
    local_now,
)
from .diagnostic import sources_en_panne
from .echeances import offres_avec_interview_dans
from .emailer import send_email, smtp_configured, texte_html as _txt
from .libelles import libelle_source
from .pistes import pistes_a_traiter
from .textutils import parse_iso_dt

logger = logging.getLogger("jobfinder.digest")


# Colonnes lues par `_offer_brief` : les requêtes du digest ne chargent jamais
# les colonnes lourdes (description, lettre, fiches IA) qu'elles ne renvoient pas.
COLONNES_BRIEF = (
    Offer.id, Offer.title, Offer.company, Offer.location, Offer.contract_type,
    Offer.source, Offer.url, Offer.final_score, Offer.ai_reason, Offer.remote,
)


def _brief_only(*colonnes_en_plus):
    """Option `load_only` des colonnes du brief, plus celles demandées."""
    return load_only(*COLONNES_BRIEF, *colonnes_en_plus)


def _offer_brief(offer: Offer) -> dict:
    return {
        "id": offer.id,
        "title": offer.title,
        "company": offer.company,
        "location": offer.location,
        "contract_type": offer.contract_type,
        "source": offer.source,
        "url": offer.url,
        "final_score": offer.final_score,
        "ai_reason": offer.ai_reason,
        "remote": offer.remote,
    }


# Une candidature « postulée » ou « relancée » sans changement depuis ce délai
# est signalée comme à relancer.
RELAUNCH_AFTER_DAYS = 7

# Au-delà de ce nombre de relances déjà faites, ou de ce délai sans le moindre
# changement, une candidature n'est plus proposée « à relancer » : elle passe
# dans « sans réponse — à classer ? ». C'est une SUGGESTION — le statut n'est
# jamais modifié ici, seul l'utilisateur classe une offre.
MAX_RELANCES = 2
SANS_REPONSE_APRES_JOURS = 30

# Fenêtre des « nouvelles offres » du digest. 24 h pile : le digest est bâti
# juste après le scan quotidien, donc tout ce qui a été collecté la veille au
# même moment figurait déjà dans le digest de la veille. L'ancienne marge de
# 26 h recomptait chaque matin les offres du scan de la veille (objet de
# l'email et compteur doublés).
FENETRE_NOUVELLES_HEURES = 24

# Une « pépite » : offre ouverte non traitée dont le score atteint ce seuil ET
# dont le score est CONFIRMÉ — annonce complète, ou avis de l'IA.
#
# Historique : 85 à l'origine, abaissé à 80 le 16/10/2026 (issue #41) parce
# qu'une description tronquée plafonnait le score vers 69. Depuis le barème
# version 2 (27/12/2026), le critère « compétences » est neutralisé sur un
# extrait : un simple « Test Manager · Lyon · CDI » de 283 caractères atteint
# 90 sans que rien n'ait été lu de l'annonce. Remonter le seuil aurait de
# nouveau exclu les vraies bonnes offres ; on exige plutôt une preuve — une
# pépite reste un signal rare, et un extrait prometteur reste visible en tête
# du Top 10 et du tri du matin, où l'enrichissement ou l'IA peut le confirmer.
GEM_SCORE = 80


# Une offre disparue du site ne se suggère plus (pépite, top, focus) : on ne
# peut plus y postuler. `isnot(False)` : une ligne ancienne sans valeur reste
# considérée en ligne. Une candidature déjà envoyée, elle, reste suivie.
_ENCORE_EN_LIGNE = Offer.still_online.isnot(False)


# Le score d'un simple extrait n'est qu'une présomption (titre, lieu, contrat).
SCORE_CONFIRME = or_(Offer.description_complete, Offer.ai_score.isnot(None))


def gems(db: Session) -> list[Offer]:
    """Les meilleures offres pas encore traitées — à regarder en priorité."""
    return (
        db.query(Offer)
        .options(_brief_only())
        .filter(
            Offer.final_score >= GEM_SCORE,
            SCORE_CONFIRME,
            Offer.status.in_(STATUTS_NON_TRAITES),
            _ENCORE_EN_LIGNE,
        )
        .order_by(Offer.final_score.desc())
        .limit(10)
        .all()
    )


def debut_de_semaine() -> datetime:
    """Lundi 00h00 de la semaine en cours.

    Une seule définition de « la semaine » pour toute l'application : le
    tableau de bord affichait côte à côte un objectif compté depuis lundi et un
    bilan compté sur 7 jours glissants, face au même objectif. Chaque lundi
    matin, le bilan montrait encore les candidatures de la semaine passée — et
    un ✅ mensonger.
    """
    maintenant = local_now()
    return (maintenant - timedelta(days=maintenant.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )


def applications_this_week(db: Session) -> int:
    """Candidatures envoyées depuis lundi — LE comptage, partout dans l'appli.

    Une candidature = une offre dont le PREMIER passage à un statut de
    STATUTS_CANDIDATURE (postulée, mais aussi directement entretien…) date de
    cette semaine ; elle compte une fois. Une relance cette semaine d'une
    candidature de la semaine passée n'en est pas une nouvelle. Une offre
    revenue à un statut non traité (clic par erreur, corrigé) ne compte pas.
    L'objectif hebdomadaire et le bilan de la semaine affichaient deux
    comptages différents (« 3 / 5 » et « 4 / 5 ») sur deux cartes voisines.
    """
    monday = debut_de_semaine()
    count = 0
    # Seule la colonne d'historique est lue : inutile de matérialiser les offres.
    for (history,) in db.query(Offer.status_history).filter(
        Offer.status.notin_(STATUTS_NON_TRAITES)
    ).all():
        envoi = next(
            (e for e in history or [] if e.get("status") in STATUTS_CANDIDATURE), None
        )
        if envoi is None:
            continue
        applied = parse_iso_dt(envoi.get("date"))
        if applied is not None and applied >= monday:
            count += 1
    return count


def _last_status_change(offer: Offer) -> datetime | None:
    history = offer.status_history or []
    if not history:
        return None
    return parse_iso_dt(history[-1].get("date"))


def classer_en_attente(db: Session) -> tuple[list[Offer], list[Offer]]:
    """(à relancer, sans réponse) parmi les candidatures envoyées, la plus ancienne d'abord.

    Sans changement depuis RELAUNCH_AFTER_DAYS jours, une candidature est à
    relancer — sauf si elle a déjà été relancée MAX_RELANCES fois, ou si rien
    n'a bougé depuis SANS_REPONSE_APRES_JOURS jours : insister n'a alors plus
    de sens, elle est proposée « à classer ». Aucun statut n'est modifié.
    """
    maintenant = local_now()
    cutoff = maintenant - timedelta(days=RELAUNCH_AFTER_DAYS)
    abandon = maintenant - timedelta(days=SANS_REPONSE_APRES_JOURS)
    candidates = (
        db.query(Offer)
        .options(_brief_only(Offer.status, Offer.status_history))
        .filter(Offer.status.in_(STATUTS_EN_ATTENTE))
        .all()
    )
    a_relancer: list[tuple[datetime, Offer]] = []
    sans_reponse: list[tuple[datetime, Offer]] = []
    for offer in candidates:
        changed = _last_status_change(offer)
        if changed is None or changed > cutoff:
            continue
        relances = sum(1 for e in offer.status_history if e.get("status") == "relancee")
        epuisee = offer.status == "relancee" and relances >= MAX_RELANCES
        (sans_reponse if epuisee or changed <= abandon else a_relancer).append((changed, offer))
    return tuple(
        [offer for _, offer in sorted(liste, key=lambda paire: (paire[0], paire[1].id))]
        for liste in (a_relancer, sans_reponse)
    )


def offers_to_relaunch(db: Session) -> list[Offer]:
    """Candidatures à relancer maintenant, la plus ancienne d'abord."""
    return classer_en_attente(db)[0]


def _brief_attente(offer: Offer) -> dict:
    """Brief d'une candidature en attente, avec le nombre de jours sans changement."""
    return {
        **_offer_brief(offer),
        "status": offer.status,
        "jours_attente": (local_now() - _last_status_change(offer)).days,
    }


def next_interviews(db: Session, jours: int = 21) -> list[dict]:
    """Entretiens à venir (aujourd'hui inclus), le plus proche d'abord."""
    debut = local_now().replace(hour=0, minute=0, second=0, microsecond=0)
    fin = debut + timedelta(days=jours)
    a_venir = [
        {
            **_offer_brief(offer),
            "status": offer.status,
            "date": quand.isoformat(),
            "format": entretien.get("format", ""),
            "interlocuteur": entretien.get("interlocuteur", ""),
            "aujourdhui": quand.date() == debut.date(),
        }
        for offer, entretien, quand in offres_avec_interview_dans(db, debut, fin, *COLONNES_BRIEF)
    ]
    a_venir.sort(key=lambda e: e["date"])
    return a_venir


def actions_due(db: Session) -> list[dict]:
    """Actions datées arrivées à échéance (aujourd'hui inclus), les plus urgentes d'abord."""
    end_of_today = local_now().replace(hour=23, minute=59, second=59, microsecond=0)
    start_of_today = local_now().replace(hour=0, minute=0, second=0, microsecond=0)
    offers = (
        db.query(Offer)
        .options(_brief_only(Offer.status, Offer.next_action_date, Offer.next_action_note))
        # Une offre refusée ou fermée n'a plus d'action « en retard » (même
        # règle que le rappel de la veille, rappels.py).
        .filter(
            Offer.status.notin_(STATUTS_CLOS),
            Offer.next_action_date.isnot(None),
            Offer.next_action_date <= end_of_today,
        )
        .order_by(Offer.next_action_date)
        .all()
    )
    return [
        {
            **_offer_brief(o),
            "status": o.status,
            "action_date": o.next_action_date.isoformat(),
            "action_note": o.next_action_note or "",
            "overdue": o.next_action_date < start_of_today,
        }
        for o in offers
    ]


def daily_focus(
    db: Session,
    todo: list[dict] | None = None,
    gem_list: list[Offer] | None = None,
    relaunch: list[Offer] | None = None,
) -> list[dict]:
    """Les 3 actions du jour qui comptent, par priorité décroissante.

    1. L'action datée échue la plus ancienne · 2. La meilleure pépite non
    traitée · 3. La relance due la plus ancienne · 4. À défaut, postuler à la
    meilleure offre en attente. Une même offre n'apparaît qu'une fois.
    Les listes déjà calculées par l'appelant sont réutilisées telles quelles.
    """
    todo = actions_due(db) if todo is None else todo
    gem_list = gems(db) if gem_list is None else gem_list
    relaunch = offers_to_relaunch(db) if relaunch is None else relaunch

    focus: list[dict] = []
    used: set[int] = set()

    def push(kind: str, label: str, brief: dict):
        if brief["id"] in used or len(focus) >= 3:
            return
        used.add(brief["id"])
        focus.append({"type": kind, "label": label, **brief})

    for action in todo:
        note = action["action_note"] or "Action prévue"
        prefix = "En retard : " if action["overdue"] else "Aujourd'hui : "
        push("action", prefix + note, action)
        if len(focus) >= 3:
            return focus

    for gem in gem_list[:1]:
        brief = _offer_brief(gem)
        push("pepite", f"Étudie cette pépite (score {brief['final_score']:.0f})", brief)

    for offer in relaunch[:1]:
        push("relance", "Relance cette candidature restée sans réponse", _offer_brief(offer))

    if len(focus) < 3:
        best_waiting = (
            db.query(Offer)
            .options(_brief_only())
            .filter(Offer.status.in_(STATUTS_NON_TRAITES), _ENCORE_EN_LIGNE)
            .order_by(Offer.final_score.desc())
            .first()
        )
        if best_waiting:
            push("objectif", "Avance vers ton objectif : postule à cette offre", _offer_brief(best_waiting))

    return focus


def build_digest(db: Session, for_date: str | None = None) -> Digest:
    """Construit (ou reconstruit) le digest du jour."""
    date_str = for_date or local_now().strftime("%Y-%m-%d")
    since = local_now() - timedelta(hours=FENETRE_NOUVELLES_HEURES)

    new_offers = (
        db.query(Offer)
        .options(_brief_only(Offer.collected_at))
        # Une offre déjà refusée ou fermée n'est plus une nouveauté à regarder.
        .filter(Offer.collected_at >= since, Offer.status.notin_(STATUTS_CLOS))
        .order_by(Offer.final_score.desc())
        .all()
    )
    top_overall = (
        db.query(Offer)
        .options(_brief_only(Offer.status))
        .filter(
            Offer.status.notin_(STATUTS_CLOS),
            # Hors ligne ET pas encore traitée : plus rien à en faire.
            or_(_ENCORE_EN_LIGNE, Offer.status.notin_(STATUTS_NON_TRAITES)),
        )
        .order_by(Offer.final_score.desc())
        .limit(10)
        .all()
    )
    status_counts = dict(
        db.query(Offer.status, func.count(Offer.id)).group_by(Offer.status).all()
    )
    last_run = db.query(ScanRun).order_by(ScanRun.id.desc()).first()
    to_follow = (
        db.query(Offer)
        .options(_brief_only(Offer.status))
        .filter(Offer.status.in_(STATUTS_ACTIFS))
        .order_by(Offer.final_score.desc())
        .all()
    )
    # Calculées une seule fois, réutilisées par le payload ET le focus du jour.
    todo = actions_due(db)
    gem_list = gems(db)
    relaunch, sans_reponse = classer_en_attente(db)

    payload = {
        "date": date_str,
        "new_count": len(new_offers),
        "new_offers": [_offer_brief(o) for o in new_offers[:25]],
        "top_overall": [_offer_brief(o) for o in top_overall],
        "status_counts": {k: status_counts.get(k, 0) for k in STATUS_LABELS},
        "total_offers": db.query(func.count(Offer.id)).scalar() or 0,
        "to_follow": [
            {**_offer_brief(o), "status": o.status} for o in to_follow[:15]
        ],
        "to_follow_total": len(to_follow),
        "to_relaunch": [_brief_attente(o) for o in relaunch],
        "sans_reponse": [_brief_attente(o) for o in sans_reponse],
        "gems": [_offer_brief(o) for o in gem_list],
        "todo_today": todo,
        "interviews": next_interviews(db),
        "focus": daily_focus(db, todo=todo, gem_list=gem_list, relaunch=relaunch),
        "weekly": {
            "goal": (db.get(Profile, 1).weekly_goal if db.get(Profile, 1) else 5) or 0,
            "sent": applications_this_week(db),
        },
        "last_scan": {
            "id": last_run.id,
            "finished_at": last_run.finished_at.isoformat() if last_run and last_run.finished_at else None,
            "trigger": last_run.trigger,
            "new_count": last_run.new_count,
            "error_count": last_run.error_count,
            "source_stats": last_run.source_stats,
        } if last_run else None,
        "sources_en_panne": sources_en_panne(db),
        # Marché caché : contacts à relancer, actions réseau dues (module Pistes).
        "pistes_a_traiter": pistes_a_traiter(db),
    }

    digest = db.query(Digest).filter(Digest.date == date_str).one_or_none()
    if digest:
        digest.payload = payload
        digest.created_at = local_now()
    else:
        digest = Digest(date=date_str, payload=payload)
        db.add(digest)
    try:
        db.commit()
    except IntegrityError:
        # L'interface et le scan ont créé le digest du jour au même instant :
        # l'autre a gagné, on met le sien à jour au lieu de perdre l'email.
        db.rollback()
        digest = db.query(Digest).filter(Digest.date == date_str).one()
        digest.payload = payload
        digest.created_at = local_now()
        db.commit()
    return digest


_JOURS = ("lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim.")


def _quand_entretien(entretien: dict) -> str:
    """« aujourd'hui à 14:30 » ou « mar. 29/12 à 09:00 » (date brute si illisible)."""
    quand = parse_iso_dt(entretien.get("date"))
    if quand is None:
        return str(entretien.get("date") or "")
    if entretien.get("aujourdhui"):
        return f"Aujourd'hui à {quand:%H:%M}"
    return f"{_JOURS[quand.weekday()]} {quand:%d/%m} à {quand:%H:%M}"


def sujet_digest(payload: dict) -> str:
    """Objet de l'email : ce qui demande une action, le plus urgent d'abord.

    « 1 entretien aujourd'hui · 2 actions · 1 pépite · 3 relances · 4 nouvelles »
    — seuls les segments non nuls apparaissent.
    """
    def segment(nombre: int, singulier: str, pluriel: str) -> str | None:
        return f"{nombre} {singulier if nombre == 1 else pluriel}" if nombre else None

    segments = [
        segment(sum(1 for e in payload.get("interviews") or [] if e.get("aujourdhui")),
                "entretien aujourd'hui", "entretiens aujourd'hui"),
        segment(len(payload.get("todo_today") or []), "action", "actions"),
        segment(len(payload.get("pistes_a_traiter") or []), "piste réseau", "pistes réseau"),
        segment(len(payload.get("gems") or []), "pépite", "pépites"),
        segment(len(payload.get("to_relaunch") or []), "relance", "relances"),
        segment(payload.get("new_count") or 0, "nouvelle", "nouvelles"),
    ]
    contenu = " · ".join(s for s in segments if s)
    return f"Job Finder — {contenu or 'rien de nouveau ce ' + str(payload.get('date', 'matin'))}"


def _alerte_pannes_html(payload: dict) -> str:
    """Ligne d'alerte de l'email : sources en panne durable (vide s'il n'y en a pas)."""
    return "".join(
        f"<p style='color:#cf222e;font-weight:bold;margin-top:0'>⚠️ {_txt(p['label'])} en panne depuis "
        f"{p['scans']} scans (depuis le {_txt(p['depuis'])}) : {_txt(p['derniere_erreur'])} — {_txt(p['conseil'])}.</p>"
        for p in payload.get("sources_en_panne") or []
    )


def digest_html(payload: dict) -> str:
    """Rendu HTML de l'email quotidien."""
    def rows(offers: list[dict]) -> str:
        if not offers:
            return "<tr><td colspan='4' style='padding:8px;color:#888'>Rien à signaler</td></tr>"
        out = []
        for o in offers:
            # Seuils alignés à la main avec scoreColor() (frontend/src/api.js) —
            # un email HTML ne peut pas importer le code du frontend.
            badge_color = "#1a7f37" if o["final_score"] >= 70 else ("#9a6700" if o["final_score"] >= 45 else "#57606a")
            remote = " · télétravail" if o.get("remote") else ""
            out.append(
                f"<tr>"
                f"<td style='padding:6px 8px;white-space:nowrap'><b style='color:{badge_color}'>{o['final_score']:.0f}</b></td>"
                f"<td style='padding:6px 8px'><a href='{_txt(o['url'])}'>{_txt(o['title'])}</a><br>"
                f"<span style='color:#57606a'>{_txt(o['company'])} — {_txt(o['location'])}{remote}</span></td>"
                f"<td style='padding:6px 8px'>{_txt(o.get('contract_type'))}</td>"
                f"<td style='padding:6px 8px'>{_txt(libelle_source(o['source']))}</td>"
                f"</tr>"
            )
        return "".join(out)

    counts = payload.get("status_counts", {})
    counts_html = " · ".join(
        f"{STATUS_LABELS.get(k, k)} : <b>{v}</b>" for k, v in counts.items() if v
    ) or "Aucune offre pour l'instant"

    scan = payload.get("last_scan") or {}
    errors = scan.get("error_count", 0)
    scan_line = (
        f"Dernier scan : {scan.get('new_count', 0)} nouvelle(s) offre(s), {errors} erreur(s) de source."
        if scan else "Aucun scan effectué pour l'instant."
    )

    def ligne_entretien(e: dict) -> str:
        details = " · ".join(x for x in (e.get("format"), e.get("interlocuteur")) if x)
        return (
            f"<li style='margin-bottom:6px'><b>{_txt(_quand_entretien(e))}</b> — "
            f"<a href='{_txt(e['url'])}'>{_txt(e['title'])}</a> "
            f"<span style='color:#57606a'>— {_txt(e['company'])}"
            f"{f' ({_txt(details)})' if details else ''}</span></li>"
        )

    return f"""
<html><body style="font-family:Segoe UI,Arial,sans-serif;color:#1f2328;max-width:760px">
<h2 style="margin-bottom:2px">Job Finder — point du {payload['date']}</h2>
<p style="color:#57606a;margin-top:0">{scan_line}</p>
{_alerte_pannes_html(payload)}

{f'''<h3 style="color:#1a7f37">🗣️ Entretiens à venir ({len(payload["interviews"])})</h3>
<ul style="margin-top:4px">{"".join(ligne_entretien(e) for e in payload["interviews"])}</ul>''' if payload.get("interviews") else ''}

{f'''<h3>🎯 Focus du jour</h3>
<ol style="margin-top:4px">{''.join(
    f"<li style='margin-bottom:6px'><b>{_txt(f['label'])}</b><br>"
    f"<a href='{_txt(f['url'])}'>{_txt(f['title'])}</a> <span style='color:#57606a'>— {_txt(f['company'])}</span></li>"
    for f in payload["focus"]
)}</ol>''' if payload.get("focus") else ''}

{f'''<h3 style="color:#0969da">🗓️ À faire aujourd'hui ({len(payload["todo_today"])})</h3>
<table style="border-collapse:collapse;width:100%" border="0">{''.join(
    f"<tr><td style='padding:6px 8px;white-space:nowrap'>{'⚠️ en retard' if a['overdue'] else 'aujourd’hui'}</td>"
    f"<td style='padding:6px 8px'><b>{_txt(a['action_note'] or 'Action prévue')}</b><br>"
    f"<a href='{_txt(a['url'])}'>{_txt(a['title'])}</a> <span style='color:#57606a'>— {_txt(a['company'])}</span></td></tr>"
    for a in payload["todo_today"]
)}</table>''' if payload.get("todo_today") else ''}

{f'''<h3>🤝 Réseau à entretenir ({len(payload["pistes_a_traiter"])})</h3>
<ul style="margin-top:4px">{"".join(f"<li style='margin-bottom:4px'>{_txt(p['libelle'])}</li>" for p in payload["pistes_a_traiter"])}</ul>''' if payload.get("pistes_a_traiter") else ''}

{f'''<h3 style="color:#1a7f37">💎 Pépites à regarder en priorité ({len(payload["gems"])})</h3>
<p style="color:#57606a;margin-top:0">Score ≥ {GEM_SCORE} sur une annonce complète ou confirmé par l'IA, pas encore traitées.</p>
<table style="border-collapse:collapse;width:100%" border="0">{rows(payload["gems"])}</table>''' if payload.get("gems") else ''}

{f'''<p><b>Objectif de la semaine :</b> {payload["weekly"]["sent"]} / {payload["weekly"]["goal"]} candidature(s) envoyée(s){' ✅' if payload["weekly"]["sent"] >= payload["weekly"]["goal"] > 0 else ''}</p>''' if payload.get("weekly", {}).get("goal") else ''}

<h3>Nouvelles offres ({payload['new_count']})</h3>
<table style="border-collapse:collapse;width:100%" border="0">{rows(payload.get('new_offers', []))}</table>

<h3>Top 10 des offres ouvertes</h3>
<table style="border-collapse:collapse;width:100%" border="0">{rows(payload.get('top_overall', []))}</table>

{f'''<h3 style="color:#bc4c00">Candidatures à relancer ({len(payload["to_relaunch"])})</h3>
<p style="color:#57606a;margin-top:0">Postulées ou relancées il y a plus de {RELAUNCH_AFTER_DAYS} jours, sans changement depuis.</p>
<table style="border-collapse:collapse;width:100%" border="0">{rows(payload["to_relaunch"])}</table>''' if payload.get("to_relaunch") else ''}

{f'''<h3 style="color:#57606a">Sans réponse — à classer ? ({len(payload["sans_reponse"])})</h3>
<p style="color:#57606a;margin-top:0">Déjà relancées {MAX_RELANCES} fois, ou sans nouvelles depuis plus de {SANS_REPONSE_APRES_JOURS} jours. Rien n'est classé automatiquement : à toi de décider.</p>
<table style="border-collapse:collapse;width:100%" border="0">{rows(payload["sans_reponse"])}</table>''' if payload.get("sans_reponse") else ''}

<h3>État des lieux</h3>
<p>{counts_html}</p>
<p style="color:#57606a">Total : {payload.get('total_offers', 0)} offre(s) suivie(s). Aucune offre n'est jamais fermée automatiquement.</p>

<p style="color:#57606a;font-size:12px">Ouvre l'application pour classer, annoter et générer tes lettres de motivation.</p>
</body></html>
"""


def send_digest_email(db: Session, digest: Digest) -> bool:
    """Envoie le digest par email si le SMTP est configuré. Renvoie True si envoyé."""
    if not smtp_configured():
        return False
    try:
        send_email(sujet_digest(digest.payload), digest_html(digest.payload))
        digest.email_sent = True
        db.commit()
        return True
    except Exception:  # noqa: BLE001
        logger.exception("Envoi de l'email du digest impossible")
        return False


def resume_semaine(db: Session) -> dict:
    """Chiffres de la semaine en cours, matière première du bilan IA.

    Même fenêtre que l'objectif hebdomadaire (depuis lundi) : les deux sont
    affichés l'un sous l'autre au tableau de bord.
    """
    debut = debut_de_semaine()
    nouvelles = db.query(func.count(Offer.id)).filter(Offer.collected_at >= debut).scalar() or 0

    relances = entretiens_passes = 0
    for (historique,) in db.query(Offer.status_history).all():
        for entree in historique or []:
            quand = parse_iso_dt(entree.get("date"))
            if quand is None or quand < debut:
                continue
            if entree.get("status") == "relancee":
                relances += 1
            elif entree.get("status") == "entretien":
                entretiens_passes += 1

    entretiens_a_venir = len(next_interviews(db))
    a_relancer, sans_reponse = classer_en_attente(db)
    profile = db.get(Profile, 1)
    return {
        "objectif_hebdo": (profile.weekly_goal if profile else 5) or 0,
        # Même comptage que la jauge d'objectif du digest (`weekly.sent`).
        "candidatures_envoyees": applications_this_week(db),
        "relances": relances,
        "entretiens_obtenus": entretiens_passes,
        "entretiens_a_venir": entretiens_a_venir,
        "nouvelles_offres_collectees": nouvelles,
        "pepites_en_attente": len(gems(db)),
        "relances_en_retard": len(a_relancer),
        "sans_reponse_a_classer": len(sans_reponse),
        "actions_en_retard": sum(1 for a in actions_due(db) if a["overdue"]),
    }
