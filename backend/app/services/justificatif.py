"""Justificatif de recherche d'emploi (PDF) — actes de recherche sur une période.

France Travail demande de pouvoir justifier ses démarches. Ce document liste
les candidatures envoyées, les relances et les entretiens tels qu'ils ont été
suivis dans l'application, avec la date de chaque acte, puis les démarches du
marché caché (prises de contact réseau, cabinets, candidatures spontanées)
tirées de l'historique des pistes.
"""
from __future__ import annotations

import io
from datetime import date, datetime

from sqlalchemy.orm import Session, load_only

from ..models import PISTE_CANAUX, PISTE_INTERACTIONS, PISTE_TYPES, Offer, Piste, Profile, local_now
from .textutils import parse_iso_dt

# Libellés des actes, dans l'ordre de priorité d'affichage d'une même journée.
ACTES = {"postulee": "Candidature envoyée", "relancee": "Relance", "entretien": "Entretien"}


def actes_de_recherche(db: Session, depuis: date, jusqu_a: date) -> list[dict]:
    """Liste datée des démarches, la plus récente d'abord."""
    debut = datetime.combine(depuis, datetime.min.time())
    fin = datetime.combine(jusqu_a, datetime.max.time())
    actes: list[dict] = []

    for offer in db.query(Offer).options(load_only(
        Offer.id, Offer.title, Offer.company, Offer.source,
        Offer.status_history, Offer.interviews,
    )).all():
        commun = {
            "entreprise": offer.company or "Entreprise non précisée",
            "poste": offer.title,
            "source": offer.source,
        }
        # Les entretiens fichés font foi : ils portent la date et le format réels.
        jours_dentretien = set()
        for entretien in offer.interviews or []:
            quand = parse_iso_dt(entretien.get("date"))
            if quand and debut <= quand <= fin:
                jours_dentretien.add(quand.date())
                detail = entretien.get("format") or ""
                actes.append({
                    **commun, "date": quand,
                    "acte": ACTES["entretien"] + (f" ({detail})" if detail else ""),
                })

        for entree in offer.status_history or []:
            statut = entree.get("statut") or entree.get("status")
            if statut not in ACTES:
                continue
            quand = parse_iso_dt(entree.get("date"))
            if not quand or not (debut <= quand <= fin):
                continue
            # Un entretien noté seulement par un changement de statut compte
            # aussi — sauf s'il est déjà fiché le même jour (même acte).
            if statut == "entretien" and quand.date() in jours_dentretien:
                continue
            actes.append({**commun, "date": quand, "acte": ACTES[statut]})

    actes.sort(key=lambda a: a["date"], reverse=True)
    return actes


def demarches_reseau(db: Session, depuis: date, jusqu_a: date) -> list[dict]:
    """Démarches réseau et candidatures spontanées de la période, la plus récente d'abord.

    Source : les INTERACTIONS de l'historique des pistes (prise de contact,
    échange, relance, candidature spontanée). Un simple changement de statut
    n'est pas une démarche. Bornes inclusives, comme `actes_de_recherche`.

    Le nom de la personne contactée n'est volontairement PAS repris : le
    document part chez un tiers (France Travail), l'organisation suffit à
    justifier la démarche.
    """
    debut = datetime.combine(depuis, datetime.min.time())
    fin = datetime.combine(jusqu_a, datetime.max.time())
    demarches: list[dict] = []

    for piste in db.query(Piste).options(load_only(
        Piste.id, Piste.organisation, Piste.type_organisation, Piste.canal, Piste.historique,
    )).all():
        for entree in piste.historique or []:
            libelle = PISTE_INTERACTIONS.get(entree.get("interaction"))
            if not libelle:
                continue
            quand = parse_iso_dt(entree.get("date"))
            if not quand or not (debut <= quand <= fin):
                continue
            demarches.append({
                "date": quand,
                "acte": libelle,
                "organisation": piste.organisation,
                "type": PISTE_TYPES.get(piste.type_organisation, ""),
                "canal": PISTE_CANAUX.get(piste.canal, ""),
            })

    demarches.sort(key=lambda d: d["date"], reverse=True)
    return demarches


def resume_reseau(demarches: list[dict]) -> str:
    """« Prise de contact : 3 · Candidature spontanée : 1 » — décompte par type de démarche."""
    comptes = {libelle: 0 for libelle in PISTE_INTERACTIONS.values()}
    for demarche in demarches:
        comptes[demarche["acte"]] += 1
    return " · ".join(f"{libelle} : {nombre}" for libelle, nombre in comptes.items() if nombre)


def justificatif_pdf(db: Session, depuis: date, jusqu_a: date) -> bytes:
    """Rend le justificatif en PDF (A4, une ligne par démarche)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    profile = db.get(Profile, 1)
    actes = actes_de_recherche(db, depuis, jusqu_a)
    reseau = demarches_reseau(db, depuis, jusqu_a)
    resume = {libelle: 0 for libelle in ACTES.values()}
    for acte in actes:
        cle = acte["acte"].split(" (")[0]
        resume[cle] = resume.get(cle, 0) + 1

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    largeur, hauteur = A4
    marge = 18 * mm
    y = hauteur - marge

    def ligne(texte: str, taille: int = 10, gras: bool = False, saut: float = 5.5 * mm):
        nonlocal y
        if y < marge + 15 * mm:          # page suivante
            pdf.showPage()
            y = hauteur - marge
        pdf.setFont("Helvetica-Bold" if gras else "Helvetica", taille)
        pdf.drawString(marge, y, texte)
        y -= saut

    ligne("Justificatif de recherche d'emploi", 16, gras=True, saut=9 * mm)
    ligne((profile.full_name if profile else "") or "", 11, gras=True)
    if profile and profile.email:
        ligne(profile.email, 9)
    ligne(f"Période du {depuis.strftime('%d/%m/%Y')} au {jusqu_a.strftime('%d/%m/%Y')}", 10)
    ligne(f"Document établi le {local_now().strftime('%d/%m/%Y')} — {len(actes) + len(reseau)} démarche(s)", 9,
          saut=8 * mm)

    detail = " · ".join(f"{libelle} : {nombre}" for libelle, nombre in resume.items() if nombre)
    if detail:
        ligne(detail, 10, gras=True, saut=8 * mm)

    if not actes and not reseau:
        ligne("Aucune démarche enregistrée sur cette période.", 10)
    elif actes:
        pdf.setFont("Helvetica-Bold", 9)
        pdf.drawString(marge, y, "Date")
        pdf.drawString(marge + 25 * mm, y, "Démarche")
        pdf.drawString(marge + 68 * mm, y, "Entreprise")
        pdf.drawString(marge + 118 * mm, y, "Poste")
        y -= 2 * mm
        pdf.line(marge, y, largeur - marge, y)
        y -= 5 * mm

        for acte in actes:
            if y < marge + 15 * mm:
                pdf.showPage()
                y = hauteur - marge
            pdf.setFont("Helvetica", 9)
            pdf.drawString(marge, y, acte["date"].strftime("%d/%m/%Y"))
            pdf.drawString(marge + 25 * mm, y, acte["acte"][:26])
            pdf.drawString(marge + 68 * mm, y, acte["entreprise"][:30])
            pdf.drawString(marge + 118 * mm, y, acte["poste"][:38])
            y -= 5 * mm

    if reseau:
        y -= 4 * mm
        ligne("Démarches réseau et candidatures spontanées", 12, gras=True, saut=6 * mm)
        ligne(resume_reseau(reseau), 10, gras=True, saut=8 * mm)
        pdf.setFont("Helvetica-Bold", 9)
        pdf.drawString(marge, y, "Date")
        pdf.drawString(marge + 25 * mm, y, "Démarche")
        pdf.drawString(marge + 68 * mm, y, "Organisation")
        pdf.drawString(marge + 118 * mm, y, "Type · canal")
        y -= 2 * mm
        pdf.line(marge, y, largeur - marge, y)
        y -= 5 * mm

        for demarche in reseau:
            if y < marge + 15 * mm:
                pdf.showPage()
                y = hauteur - marge
            pdf.setFont("Helvetica", 9)
            pdf.drawString(marge, y, demarche["date"].strftime("%d/%m/%Y"))
            pdf.drawString(marge + 25 * mm, y, demarche["acte"][:26])
            pdf.drawString(marge + 68 * mm, y, demarche["organisation"][:30])
            detail = " · ".join(v for v in (demarche["type"], demarche["canal"]) if v)
            pdf.drawString(marge + 118 * mm, y, detail[:38])
            y -= 5 * mm

    pdf.setFont("Helvetica-Oblique", 8)
    pdf.drawString(marge, marge - 4 * mm,
                   "Extrait du suivi personnel de recherche d'emploi (application Job Finder).")
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()
