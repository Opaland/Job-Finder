"""Rappels de la veille : entretien ou action datée prévus demain.

Le digest du matin dit ce qu'il y a à faire aujourd'hui ; ce rappel-ci part la
veille, pour laisser le temps de préparer un entretien.

Deux déclencheurs, un seul email : l'appli web l'envoie à 18 h si elle tourne,
et le scan planifié du matin (`python -m app.cli scan`, donc `scan.bat`)
l'envoie aussi — sinon, sans l'appli ouverte, il ne partait jamais. Les deux
passent par `envoyer_rappel_une_fois()`, qui mémorise chaque envoi dans le
journal d'activité : le même contenu pour la même date ne part pas deux fois,
mais une échéance ajoutée dans la journée pour demain redéclenche l'envoi à 18 h.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, time, timedelta

from sqlalchemy.orm import Session, load_only

from ..models import STATUTS_CLOS, ActivityLog, Offer, local_now
from .echeances import offres_avec_interview_dans
from .emailer import send_email, smtp_configured, texte_html as _txt
from .journal import log_event

logger = logging.getLogger("jobfinder.rappels")


def echeances_de_demain(db: Session) -> dict:
    """Entretiens et actions datées prévus demain."""
    demain = (local_now() + timedelta(days=1)).date()
    debut, fin = datetime.combine(demain, time.min), datetime.combine(demain, time.max)

    entretiens = sorted((
        {
            "titre": offer.title,
            "entreprise": offer.company or "Entreprise non précisée",
            "url": offer.url,
            "heure": quand.strftime("%H:%M"),
            "format": entretien.get("format", ""),
            "interlocuteur": entretien.get("interlocuteur", ""),
            "fiche_prete": bool((offer.interview_prep or "").strip()),
        }
        for offer, entretien, quand in offres_avec_interview_dans(
            db, debut, fin, Offer.title, Offer.company, Offer.url, Offer.interview_prep,
        )
    ), key=lambda e: e["heure"])

    # Une offre refusée ou fermée ne mérite plus de rappel.
    actions = [
        {
            "titre": offer.title,
            "entreprise": offer.company or "Entreprise non précisée",
            "url": offer.url,
            "note": offer.next_action_note or "Action prévue",
        }
        for offer in db.query(Offer).options(load_only(
            Offer.id, Offer.title, Offer.company, Offer.url, Offer.next_action_date, Offer.next_action_note,
        )).filter(Offer.status.notin_(STATUTS_CLOS), Offer.next_action_date.isnot(None)).all()
        if offer.next_action_date.date() == demain
    ]

    return {"date": demain.isoformat(), "entretiens": entretiens, "actions": actions}


def rappel_html(echeances: dict) -> str:
    """Email court : ce qui attend demain, et ce qui n'est pas encore prêt."""
    def bloc_entretien(e: dict) -> str:
        alerte = "" if e["fiche_prete"] else (
            " <span style='color:#bc4c00'>— fiche de préparation non générée</span>"
        )
        details = " · ".join(x for x in (e["format"], e["interlocuteur"]) if x)
        return (
            f"<li style='margin-bottom:8px'><b>{e['heure']}</b> — "
            f"<a href='{_txt(e['url'])}'>{_txt(e['titre'])}</a> chez <b>{_txt(e['entreprise'])}</b>"
            f"{f' ({_txt(details)})' if details else ''}{alerte}</li>"
        )

    parties = ["<html><body style=\"font-family:Segoe UI,Arial,sans-serif;color:#1f2328;max-width:640px\">",
               "<h2>Demain dans ta recherche</h2>"]
    if echeances["entretiens"]:
        parties.append(f"<h3 style='color:#1a7f37'>🗣️ Entretien(s) ({len(echeances['entretiens'])})</h3><ul>")
        parties.extend(bloc_entretien(e) for e in echeances["entretiens"])
        parties.append("</ul>")
    if echeances["actions"]:
        parties.append(f"<h3 style='color:#0969da'>🗓️ Action(s) prévue(s) ({len(echeances['actions'])})</h3><ul>")
        parties.extend(
            f"<li><b>{_txt(a['note'])}</b> — <a href='{_txt(a['url'])}'>{_txt(a['titre'])}</a> "
            f"({_txt(a['entreprise'])})</li>"
            for a in echeances["actions"]
        )
        parties.append("</ul>")
    parties.append("<p style='color:#57606a;font-size:12px'>Rappel envoyé la veille par Job Finder.</p>")
    parties.append("</body></html>")
    return "".join(parties)


def envoyer_rappel(db: Session, echeances: dict | None = None) -> bool:
    """Envoie le rappel s'il y a quelque chose demain ET que le SMTP est configuré.

    `echeances` évite de reparcourir les offres quand l'appelant les a déjà.
    """
    echeances = echeances_de_demain(db) if echeances is None else echeances
    if not echeances["entretiens"] and not echeances["actions"]:
        return False
    if not smtp_configured():
        logger.info("Rappel de la veille : SMTP non configuré, envoi ignoré.")
        return False

    nombre = len(echeances["entretiens"]) + len(echeances["actions"])
    sujet = "Job Finder — demain : "
    if echeances["entretiens"]:
        sujet += f"{len(echeances['entretiens'])} entretien(s)"
        if echeances["actions"]:
            sujet += f" et {len(echeances['actions'])} action(s)"
    else:
        sujet += f"{nombre} action(s) prévue(s)"

    try:
        send_email(sujet, rappel_html(echeances))
        return True
    except Exception:  # noqa: BLE001 — un rappel raté ne casse rien
        logger.exception("Envoi du rappel de la veille impossible")
        return False


# Type d'événement du journal d'activité qui sert de mémoire des envois.
KIND_RAPPEL = "rappel"


def _reference(echeances: dict) -> str:
    """Empreinte courte du contenu du rappel (date + entretiens + actions)."""
    contenu = json.dumps(echeances, sort_keys=True, ensure_ascii=False)
    return "réf. " + hashlib.sha1(contenu.encode("utf-8")).hexdigest()[:10]


def rappel_deja_envoye(db: Session, echeances: dict) -> bool:
    """Ce rappel précis (même date, même contenu) est-il déjà parti ?"""
    return db.query(ActivityLog.id).filter(
        ActivityLog.kind == KIND_RAPPEL,
        ActivityLog.message.contains(_reference(echeances), autoescape=True),
    ).first() is not None


def envoyer_rappel_une_fois(db: Session) -> bool:
    """Envoie le rappel de la veille s'il n'est pas déjà parti. True si envoyé maintenant.

    Idempotent : appelable par le scan du matin ET par l'appli web à 18 h sans
    double email. Un envoi raté n'est pas mémorisé — il sera retenté au
    prochain appel.
    """
    echeances = echeances_de_demain(db)
    if rappel_deja_envoye(db, echeances):
        logger.info("Rappel de la veille : déjà envoyé pour le %s.", echeances["date"])
        return False
    if not envoyer_rappel(db, echeances):
        return False
    demain = datetime.fromisoformat(echeances["date"])
    log_event(
        db, KIND_RAPPEL,
        f"Rappel de la veille envoyé pour le {demain:%d/%m/%Y} : "
        f"{len(echeances['entretiens'])} entretien(s), {len(echeances['actions'])} action(s). "
        f"[{_reference(echeances)}]",
    )
    return True
