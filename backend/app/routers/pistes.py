"""Pistes : suivi du marché caché (réseau, cabinets, approche directe, spontanées)."""
import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, load_only

from ..database import get_db
from ..models import (
    PISTE_CANAUX, PISTE_INTERACTIONS, PISTE_STATUT_LABELS, PISTE_STATUTS, PISTE_TYPES,
    Offer, Piste, local_now,
)
from ..schemas import PisteCreate, PisteInteraction, PisteOut, PisteUpdate
from ..services.journal import log_event
from ..services.pistes import noter_interaction, noter_statut, pistes_a_traiter
from ..services.textutils import naif

router = APIRouter(prefix="/api/pistes", tags=["pistes"])

# Champs texte courts : nettoyés (strip) et bornés à la taille de leur colonne.
CHAMPS_TEXTE = {
    "personne_nom": 120, "personne_role": 120, "personne_telephone": 40, "origine": 120,
}
SCHEMAS_REFUSES = re.compile(r"^(javascript|data|vbscript|file|mailto|tel):", re.IGNORECASE)


def _liste(valeurs) -> str:
    return ", ".join(valeurs)


def _organisation(valeur: str | None) -> str:
    propre = (valeur or "").strip()
    if not propre:
        raise HTTPException(400, "L'organisation est obligatoire : indique l'entreprise ou le cabinet visé.")
    return propre[:200]


def _type(valeur: str) -> str:
    if valeur not in PISTE_TYPES:
        raise HTTPException(
            400, f"Type d'organisation inconnu : « {valeur} ». Types possibles : {_liste(PISTE_TYPES)}.")
    return valeur


def _canal(valeur: str) -> str:
    valeur = (valeur or "").strip()
    if valeur and valeur not in PISTE_CANAUX:
        raise HTTPException(
            400, f"Canal inconnu : « {valeur} ». Canaux possibles : {_liste(PISTE_CANAUX)} (ou vide).")
    return valeur


def _statut(valeur: str) -> str:
    if valeur not in PISTE_STATUTS:
        raise HTTPException(
            400, f"Statut de piste inconnu : « {valeur} ». Statuts possibles : {_liste(PISTE_STATUTS)}.")
    return valeur


def _lien(valeur: str) -> str:
    """Adresse web cliquable sans danger : http(s) uniquement, « https:// » ajouté si absent."""
    propre = (valeur or "").strip()
    if not propre:
        return ""
    if propre.lower().startswith(("http://", "https://")):
        return propre
    if "://" in propre or SCHEMAS_REFUSES.match(propre):
        raise HTTPException(
            400, "Le lien doit être une adresse web (https://…), par exemple l'adresse du profil LinkedIn.")
    return f"https://{propre}"


def _email(valeur: str) -> str:
    propre = (valeur or "").strip()
    if propre and ("@" not in propre or " " in propre):
        raise HTTPException(400, f"L'adresse email « {propre} » n'est pas valide (il manque le « @ » ?).")
    return propre[:200]


def _offres_liees(db: Session, ids: list[int]) -> list[int]:
    uniques = list(dict.fromkeys(ids))
    if not uniques:
        return []
    connues = {row[0] for row in db.query(Offer.id).filter(Offer.id.in_(uniques)).all()}
    inconnues = [str(i) for i in uniques if i not in connues]
    if inconnues:
        raise HTTPException(
            400, f"Offre(s) introuvable(s) : {_liste(inconnues)}. Choisis des offres présentes dans le suivi.")
    return uniques


def _sorties(db: Session, pistes: list[Piste]) -> list[dict]:
    """Pistes sérialisées, chacune avec le résumé de ses offres liées (`offres`).

    Les offres de toutes les pistes sont chargées en UNE requête, colonnes
    légères seulement — jamais de requête dans la boucle.
    """
    ids = {i for p in pistes for i in (p.offres_liees or [])}
    offres = {}
    if ids:
        for o in db.query(Offer).options(
            load_only(Offer.id, Offer.title, Offer.company, Offer.status)
        ).filter(Offer.id.in_(ids)).all():
            offres[o.id] = {"id": o.id, "title": o.title, "company": o.company, "status": o.status}
    sorties = []
    for piste in pistes:
        sortie = PisteOut.model_validate(piste).model_dump(mode="json")
        sortie["offres"] = [offres[i] for i in (piste.offres_liees or []) if i in offres]
        sorties.append(sortie)
    return sorties


def _piste(db: Session, piste_id: int) -> Piste:
    piste = db.get(Piste, piste_id)
    if not piste:
        raise HTTPException(404, "Piste introuvable — elle a peut-être été supprimée. Recharge la page.")
    return piste


@router.get("")
def list_pistes(statut: str | None = None, db: Session = Depends(get_db)):
    query = db.query(Piste)
    if statut:
        query = query.filter(Piste.statut == _statut(statut))
    return _sorties(db, query.order_by(Piste.updated_at.desc(), Piste.id.desc()).all())


@router.get("/a-traiter")
def a_traiter(db: Session = Depends(get_db)):
    """Actions datées dues + relances suggérées (lecture seule, voir services/pistes.py)."""
    return pistes_a_traiter(db, local_now())


@router.post("", status_code=201)
def create_piste(payload: PisteCreate, db: Session = Depends(get_db)):
    maintenant = local_now()
    piste = Piste(
        organisation=_organisation(payload.organisation),
        type_organisation=_type(payload.type_organisation),
        personne_lien=_lien(payload.personne_lien),
        personne_email=_email(payload.personne_email),
        canal=_canal(payload.canal),
        derniere_interaction=naif(payload.derniere_interaction) if payload.derniere_interaction else None,
        next_action_date=naif(payload.next_action_date) if payload.next_action_date else None,
        next_action_note=(payload.next_action_note or "").strip() or None,
        notes=payload.notes,
        offres_liees=_offres_liees(db, payload.offres_liees),
        historique=[],
        **{champ: getattr(payload, champ).strip()[:taille] for champ, taille in CHAMPS_TEXTE.items()},
    )
    noter_statut(piste, _statut(payload.statut), maintenant)
    db.add(piste)
    db.commit()
    log_event(db, "piste", f"Piste ajoutée : « {piste.organisation} » "
                           f"({PISTE_TYPES[piste.type_organisation]}).")
    return _sorties(db, [piste])[0]


@router.get("/{piste_id}")
def get_piste(piste_id: int, db: Session = Depends(get_db)):
    return _sorties(db, [_piste(db, piste_id)])[0]


@router.patch("/{piste_id}")
def update_piste(piste_id: int, payload: PisteUpdate, db: Session = Depends(get_db)):
    piste = _piste(db, piste_id)
    fournis = payload.model_fields_set
    ancien_statut = piste.statut

    if "organisation" in fournis:
        piste.organisation = _organisation(payload.organisation)
    if payload.type_organisation is not None:
        piste.type_organisation = _type(payload.type_organisation)
    if payload.personne_lien is not None:
        piste.personne_lien = _lien(payload.personne_lien)
    if payload.personne_email is not None:
        piste.personne_email = _email(payload.personne_email)
    if payload.canal is not None:
        piste.canal = _canal(payload.canal)
    for champ, taille in CHAMPS_TEXTE.items():
        valeur = getattr(payload, champ)
        if valeur is not None:
            setattr(piste, champ, valeur.strip()[:taille])
    if payload.notes is not None:
        piste.notes = payload.notes
    if payload.offres_liees is not None:
        piste.offres_liees = _offres_liees(db, payload.offres_liees)
    if "derniere_interaction" in fournis:
        piste.derniere_interaction = (
            naif(payload.derniere_interaction) if payload.derniere_interaction else None)
    if "next_action_date" in fournis:
        piste.next_action_date = naif(payload.next_action_date) if payload.next_action_date else None
    if "next_action_note" in fournis:
        piste.next_action_note = (payload.next_action_note or "").strip() or None
    if payload.statut is not None and _statut(payload.statut) != ancien_statut:
        noter_statut(piste, payload.statut, local_now())

    db.commit()
    if piste.statut != ancien_statut:
        log_event(db, "piste", f"Piste « {piste.organisation} » : "
                               f"{PISTE_STATUT_LABELS[ancien_statut]} → {PISTE_STATUT_LABELS[piste.statut]}.")
    return _sorties(db, [piste])[0]


@router.post("/{piste_id}/interaction")
def add_interaction(piste_id: int, payload: PisteInteraction, db: Session = Depends(get_db)):
    """« Message envoyé », « J'ai eu un échange aujourd'hui »… en un clic.

    Met à jour la dernière interaction et l'historique. Le statut ne bouge que
    si l'appel le demande explicitement (`statut`) — choix de l'utilisateur.
    """
    piste = _piste(db, piste_id)
    if payload.type not in PISTE_INTERACTIONS:
        raise HTTPException(
            400, f"Type d'interaction inconnu : « {payload.type} ». "
                 f"Types possibles : {_liste(PISTE_INTERACTIONS)}.")
    maintenant = local_now()
    quand = naif(payload.date) if payload.date else maintenant
    if quand.date() > maintenant.date():
        raise HTTPException(
            400, "Une interaction ne peut pas être datée dans le futur — "
                 "pour un rendez-vous à venir, utilise la prochaine action.")
    ancien_statut = piste.statut
    nouveau_statut = _statut(payload.statut) if payload.statut is not None else ancien_statut

    noter_interaction(piste, payload.type, payload.texte, quand)
    if nouveau_statut != ancien_statut:
        noter_statut(piste, nouveau_statut, maintenant)
    db.commit()

    message = (f"Interaction enregistrée pour la piste « {piste.organisation} » : "
               f"{PISTE_INTERACTIONS[payload.type].lower()}")
    if nouveau_statut != ancien_statut:
        message += f" ({PISTE_STATUT_LABELS[ancien_statut]} → {PISTE_STATUT_LABELS[nouveau_statut]})"
    log_event(db, "piste", message + ".")
    return _sorties(db, [piste])[0]


@router.delete("/{piste_id}")
def delete_piste(piste_id: int, db: Session = Depends(get_db)):
    piste = _piste(db, piste_id)
    organisation = piste.organisation
    db.delete(piste)
    db.commit()
    log_event(db, "piste", f"Piste supprimée : « {organisation} ».")
    return {"deleted": True}
