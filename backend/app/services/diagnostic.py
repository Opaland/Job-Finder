"""Diagnostic des sources d'emploi : que ramène réellement chaque connecteur ?

Écrit pour la validation V1. Le danger d'un connecteur n'est pas qu'il plante —
c'est qu'il réussisse à vide : la source répond, le scan se termine, et l'offre
arrive sans entreprise ni description parce qu'un champ a été renommé. Un scan
normal affiche « 0 nouvelle offre » et tout a l'air normal.

Ce module répond à trois questions par source, en une commande :
  1. la source répond-elle (et sinon, pourquoi, en français) ;
  2. combien d'offres, et à quoi ressemble la première ;
  3. **quels champs sont vides sur TOUTES les offres** — la signature d'un
     mapping cassé, invisible autrement.

`--brut` fige en plus les réponses réelles sur le disque : c'est la matière
première des fixtures de non-régression réclamées par V1.
"""
from __future__ import annotations

import logging
from contextlib import nullcontext
from dataclasses import asdict
from pathlib import Path

from sqlalchemy.orm import Session

from ..connectors import ALL_CONNECTORS
from ..connectors.base import AUCUNE_OFFRE, capture_reponses, resume_erreur
from ..models import Profile, ScanRun

logger = logging.getLogger("jobfinder.diagnostic")

# Champs d'une RawOffer dont l'absence généralisée trahit un mapping cassé.
CHAMPS_ATTENDUS = ["title", "company", "location", "description", "url", "source_id"]
# Manquent légitimement chez certaines sources : signalés pour information, jamais
# comme une alerte. `remote` n'y figure pas : c'est un booléen, et « aucune offre
# en télétravail » est un résultat normal, pas un champ absent.
CHAMPS_FACULTATIFS = ["contract_type", "salary_text", "published_at"]


def _vide(valeur) -> bool:
    """Un champ « vide » au sens du diagnostic : None ou chaîne blanche.

    `False` n'est pas vide — sans quoi `remote` serait signalé à chaque scan
    d'une recherche lyonnaise sans télétravail.
    """
    if valeur is None:
        return True
    return isinstance(valeur, str) and not valeur.strip()


def champs_vides_sur_toutes_les_offres(offres: list[dict], champs: list[str]) -> list[str]:
    """Champs d'une liste de `RawOffer` (en dict) vides sur TOUTES les offres.

    Fonction pure, séparée de `diagnostiquer_source` : le scan quotidien a
    déjà les offres en main (son propre `connector.fetch()`) et ne doit pas
    refaire une requête réseau par source juste pour ce contrôle — ça
    doublerait la charge sur des sites déjà sujets au blocage anti-robot
    (APEC, WTTJ).
    """
    if not offres:
        return []
    return [champ for champ in champs if all(_vide(o.get(champ)) for o in offres)]


def diagnostiquer_source(connector, profile: dict) -> dict:
    """Interroge une source et décrit ce qu'elle a renvoyé.

    Ne lève jamais : comme `fetch()`, tout part dans `erreurs`.
    """
    resultat = {
        "source": connector.name,
        "label": connector.label,
        "configure": connector.is_configured(),
        "offres": 0,
        "erreurs": [],
        "champs_vides": [],
        "champs_facultatifs_vides": [],
        "exemple": None,
    }
    try:
        reponse = connector.fetch(profile)
    except Exception as exc:  # noqa: BLE001 — un connecteur ne doit jamais lever
        logger.exception("Connecteur %s en erreur pendant le diagnostic", connector.name)
        resultat["erreurs"].append(f"Exception inattendue : {resume_erreur(exc)}")
        return resultat

    resultat["erreurs"] = list(reponse.errors)
    resultat["offres"] = len(reponse.offers)
    if not reponse.offers:
        return resultat

    offres = [asdict(o) for o in reponse.offers]
    resultat["exemple"] = offres[0]
    resultat["champs_vides"] = champs_vides_sur_toutes_les_offres(offres, CHAMPS_ATTENDUS)
    resultat["champs_facultatifs_vides"] = champs_vides_sur_toutes_les_offres(offres, CHAMPS_FACULTATIFS)
    return resultat


def diagnostiquer(
    profile: dict,
    sources: list[str] | None = None,
    capture: Path | None = None,
) -> list[dict]:
    """Diagnostic de toutes les sources (ou seulement de celles nommées).

    `capture` : dossier où figer les réponses brutes — un sous-dossier par
    source, sinon les réponses des six connecteurs se mélangent et ne servent
    plus de fixtures relisibles.
    """
    connecteurs = [c for c in ALL_CONNECTORS if not sources or c.name in sources]
    resultats = []
    for connecteur in connecteurs:
        contexte = capture_reponses(capture / connecteur.name) if capture else nullcontext()
        with contexte:
            resultats.append(diagnostiquer_source(connecteur, profile))
    return resultats


def verdict(resultat: dict) -> tuple[str, str]:
    """(état, explication en français) d'une source diagnostiquée.

    L'état vaut « ok », « suspect » ou « ko » — « suspect » est le cas qui
    compte : la source a répondu, mais ce qu'elle renvoie est inexploitable.
    """
    if not resultat["configure"]:
        # Le connecteur nomme lui-même les variables manquantes : plus utile
        # qu'un message générique.
        detail = resultat["erreurs"][0] if resultat["erreurs"] else "clé absente du .env"
        return "ko", f"Source non configurée — {detail}"
    # Un connecteur qui n'a rien extrait le signale lui-même : ce n'est pas une
    # panne, et ça ne doit pas être classé avec les échecs réseau.
    pannes = [e for e in resultat["erreurs"] if AUCUNE_OFFRE not in e]
    if pannes and not resultat["offres"]:
        return "ko", pannes[0]
    if not resultat["offres"]:
        precision = next((e for e in resultat["erreurs"] if AUCUNE_OFFRE in e), "")
        return "suspect", (
            "La source a répondu sans erreur mais n'a renvoyé aucune offre : "
            "requête trop restrictive, ou format de réponse changé."
            + (f" ({precision})" if precision else "")
        )
    if resultat["champs_vides"]:
        return "suspect", (
            "Champs vides sur toutes les offres : "
            + ", ".join(resultat["champs_vides"])
            + " — le mapping du connecteur ne correspond plus à la réponse."
        )
    if resultat["erreurs"]:
        return "ok", f"{resultat['offres']} offre(s), mais {len(resultat['erreurs'])} erreur(s) partielle(s)."
    return "ok", f"{resultat['offres']} offre(s), tous les champs essentiels remplis."


ETIQUETTES = {"ok": "[ OK      ]", "suspect": "[ SUSPECT ]", "ko": "[ KO      ]"}


def rapport_texte(resultats: list[dict]) -> str:
    """Rapport lisible dans un terminal (et copiable dans une conversation)."""
    lignes = []
    compte = {"ok": 0, "suspect": 0, "ko": 0}

    for resultat in resultats:
        etat, explication = verdict(resultat)
        compte[etat] += 1
        lignes.append(f"{ETIQUETTES[etat]} {resultat['label']}")
        lignes.append(f"             {explication}")

        exemple = resultat["exemple"]
        if exemple:
            lignes.append(f"             1re offre : « {exemple['title']} »"
                          f" — {exemple['company'] or 'ENTREPRISE VIDE'}"
                          f" — {exemple['location'] or 'LIEU VIDE'}")
            description = (exemple.get("description") or "").strip()
            lignes.append(f"             description : {len(description)} caractère(s)"
                          + ("  ← vide, l'IA et le score n'auront rien à lire" if not description else ""))
            if resultat["champs_facultatifs_vides"]:
                lignes.append("             champs facultatifs absents : "
                              + ", ".join(resultat["champs_facultatifs_vides"]))
        # Le verdict reprend déjà la première erreur : on n'affiche que les suivantes.
        for erreur in resultat["erreurs"][1:3]:
            lignes.append(f"             ! {erreur}")
        if len(resultat["erreurs"]) > 3:
            lignes.append(f"             … et {len(resultat['erreurs']) - 3} autre(s) erreur(s)")
        lignes.append("")

    lignes.append(f"Bilan : {compte['ok']} source(s) OK, {compte['suspect']} suspecte(s), "
                  f"{compte['ko']} en échec.")
    if compte["suspect"]:
        lignes.append("Une source « suspecte » est le cas à traiter en priorité : elle ne fait pas de "
                      "bruit, elle fait juste manquer des offres.")
    return "\n".join(lignes)


# --- Panne durable (issue #76) -------------------------------------------------

# Nombre de scans CONSÉCUTIFS en échec à partir duquel une source n'est plus
# « en erreur passagère » mais « en panne » : trois, pour qu'un site
# indisponible un matin ne déclenche rien.
SEUIL_PANNE = 3
# Portée de l'historique relu (même borne que `dernier_resultat` de /api/sources).
SCANS_OBSERVES = 120
CONSEIL_PANNE = "désactive cette source dans Sources & réglages ou corrige sa clé"


def scan_en_echec(source_stat: dict | None) -> bool | None:
    """Ce scan compte-t-il comme un échec de la source ?

    `True` : des erreurs ET aucune offre. `False` : la source a fonctionné.
    `None` : ce scan ne dit rien d'elle (absente, désactivée ce jour-là, clé
    non renseignée) — il ne rallonge ni n'interrompt une série d'échecs.
    """
    if not source_stat or source_stat.get("skipped") or source_stat.get("configured") is False:
        return None
    return bool(source_stat.get("errors")) and not source_stat.get("fetched", 0)


def sources_en_panne(db: Session, seuil: int = SEUIL_PANNE, runs: list | None = None) -> list[dict]:
    """Sources activées dont les `seuil` derniers scans (ou plus) ont tous échoué.

    Distingue la panne installée (WTTJ et sa clé Algolia refusée) de l'erreur
    d'un matin. Une source désactivée n'y figure jamais : la désactiver est
    précisément l'une des deux façons de traiter l'alerte.

    `runs` : scans terminés déjà chargés, du plus récent au plus ancien —
    évite une seconde requête à l'appelant qui les a en main.
    """
    profil = db.get(Profile, 1)
    activees = (profil.sources_enabled or {}) if profil else {}
    if runs is None:
        runs = (
            db.query(ScanRun)
            .filter(ScanRun.status == "termine")
            .order_by(ScanRun.id.desc())
            .limit(SCANS_OBSERVES)
            .all()
        )

    pannes = []
    for connecteur in ALL_CONNECTORS:
        if not activees.get(connecteur.name, True):
            continue
        echecs = 0
        debut = None
        derniere_erreur = ""
        for run in runs:
            source_stat = (run.source_stats or {}).get(connecteur.name)
            etat = scan_en_echec(source_stat)
            if etat is None:
                continue
            if not etat:
                break
            if echecs == 0:
                derniere_erreur = source_stat["errors"][0]
            echecs += 1
            debut = run.started_at
        if echecs >= seuil:
            pannes.append({
                "name": connecteur.name,
                "label": connecteur.label,
                "scans": echecs,
                "depuis": debut.strftime("%d/%m"),
                "derniere_erreur": derniere_erreur,
                "conseil": CONSEIL_PANNE,
            })
    return pannes
