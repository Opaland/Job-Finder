"""Export iCalendar (.ics) des entretiens et des actions datées.

L'appli est locale : le téléphone ne la voit pas quand le PC est éteint. Un
entretien noté ici doit pouvoir vivre dans le VRAI agenda (Google, Outlook,
téléphone) — on y importe ce fichier. Texte pur, format RFC 5545, aucune
dépendance.

Heures « flottantes » (sans fuseau) : toutes les heures de l'application sont
des heures locales naïves (models.local_now) et l'agenda qui importe le fichier
est sur le même fuseau que son utilisateur.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.orm import Session, load_only

from ..models import STATUTS_CLOS, Offer, Piste, local_now
from .pistes import qui as qui_piste
from .textutils import parse_iso_dt

DUREE_ENTRETIEN = timedelta(hours=1)
LARGEUR_MAX = 75   # octets par ligne, RFC 5545 §3.1


def _echappe(texte: str) -> str:
    """Texte d'une propriété : antislash, point-virgule, virgule et retours échappés."""
    return (
        (texte or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
        .replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")
    )


def _pliee(ligne: str) -> list[str]:
    """Replie une ligne à 75 OCTETS (pas caractères) sans couper un caractère UTF-8."""
    morceaux, courant, taille = [], "", 0
    for caractere in ligne:
        poids = len(caractere.encode("utf-8"))
        limite = LARGEUR_MAX if not morceaux else LARGEUR_MAX - 1   # l'espace de continuation
        if taille + poids > limite:
            morceaux.append(courant)
            courant, taille = "", 0
        courant += caractere
        taille += poids
    morceaux.append(courant)
    return [morceaux[0]] + [" " + m for m in morceaux[1:]]


def _evenement(uid: str, debut: datetime, titre: str, description: str, cree: datetime,
               lieu: str = "", journee: bool = False) -> list[str]:
    lignes = ["BEGIN:VEVENT", f"UID:{uid}@jobfinder.local", f"DTSTAMP:{cree:%Y%m%dT%H%M%S}"]
    if journee:
        lignes += [f"DTSTART;VALUE=DATE:{debut:%Y%m%d}",
                   f"DTEND;VALUE=DATE:{debut + timedelta(days=1):%Y%m%d}"]
    else:
        lignes += [f"DTSTART:{debut:%Y%m%dT%H%M%S}",
                   f"DTEND:{debut + DUREE_ENTRETIEN:%Y%m%dT%H%M%S}"]
    lignes.append(f"SUMMARY:{_echappe(titre)}")
    if lieu:
        lignes.append(f"LOCATION:{_echappe(lieu)}")
    if description:
        lignes.append(f"DESCRIPTION:{_echappe(description)}")
    lignes.append("END:VEVENT")
    return lignes


def agenda_ics(db: Session, maintenant: datetime | None = None) -> str:
    """Le calendrier des entretiens à venir et des actions datées non échues.

    Sont exportés : les entretiens à partir d'aujourd'hui (une heure chacun),
    la prochaine action de chaque offre NON close et celle de chaque piste NON
    close (« Piste : … »), à partir d'aujourd'hui (événement sur la journée si
    elle n'a pas d'heure). Le passé n'est pas
    exporté : réimporter le fichier ne doit pas repeupler l'agenda d'hier.
    Les UID sont stables : un second import met à jour au lieu de doubler.
    """
    maintenant = maintenant or local_now()
    aujourd_hui = maintenant.replace(hour=0, minute=0, second=0, microsecond=0)
    lignes = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Job Finder//Recherche d'emploi//FR",
        "CALSCALE:GREGORIAN", "METHOD:PUBLISH", "X-WR-CALNAME:Job Finder",
    ]
    offres = (
        db.query(Offer)
        .options(load_only(
            Offer.title, Offer.company, Offer.url, Offer.status,
            Offer.interviews, Offer.next_action_date, Offer.next_action_note,
        ))
        .order_by(Offer.id).all()
    )
    for offre in offres:
        qui = f"{offre.title} — {offre.company}" if offre.company else offre.title
        for entretien in offre.interviews or []:
            quand = parse_iso_dt(entretien.get("date"))
            if quand is None or quand < aujourd_hui:
                continue
            details = [
                f"Format : {entretien['format']}" if entretien.get("format") else "",
                f"Interlocuteur : {entretien['interlocuteur']}" if entretien.get("interlocuteur") else "",
                entretien.get("notes") or "",
                offre.url or "",
            ]
            lignes += _evenement(
                f"offre-{offre.id}-entretien-{quand:%Y%m%dT%H%M}", quand,
                f"Entretien : {qui}", "\n".join(d for d in details if d), maintenant,
                lieu=entretien.get("format") or "",
            )
        action = offre.next_action_date
        if action and action >= aujourd_hui and offre.status not in STATUTS_CLOS:
            sans_heure = (action.hour, action.minute) == (0, 0)
            note = (offre.next_action_note or "").strip() or "Action à faire"
            lignes += _evenement(
                f"offre-{offre.id}-action", action, f"{note} : {qui}",
                offre.url or "", maintenant, journee=sans_heure,
            )
    pistes = (
        db.query(Piste)
        .options(load_only(
            Piste.organisation, Piste.personne_nom, Piste.statut,
            Piste.next_action_date, Piste.next_action_note,
        ))
        .filter(Piste.statut != "clos", Piste.next_action_date >= aujourd_hui)
        .order_by(Piste.id).all()
    )
    for piste in pistes:
        action = piste.next_action_date
        note = (piste.next_action_note or "").strip() or "Action à faire"
        lignes += _evenement(
            f"piste-{piste.id}-action", action, f"Piste : {note} — {qui_piste(piste)}",
            "", maintenant, journee=(action.hour, action.minute) == (0, 0),
        )
    lignes.append("END:VCALENDAR")
    return "\r\n".join(pli for ligne in lignes for pli in _pliee(ligne)) + "\r\n"
