"""Export .ics : ce qui part dans le vrai agenda, et sous quelle forme."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import Offer
from app.services.agenda import _echappe, _pliee, agenda_ics

MAINTENANT = datetime(2026, 12, 27, 10, 30)


@pytest.fixture()
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/agenda.db")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()


def _offre(db, n=1, **champs):
    base = dict(fingerprint=f"fp{n}", source="manuelle", source_id=str(n), title="Test Manager",
                company="ACME", url="https://exemple.invalid/1", status="entretien")
    base.update(champs)
    offre = Offer(**base)
    db.add(offre)
    db.commit()
    return offre


def _evenements(ics: str) -> list[str]:
    return [bloc for bloc in ics.split("BEGIN:VEVENT")[1:]]


def test_calendrier_vide_reste_un_fichier_valide(db):
    ics = agenda_ics(db, MAINTENANT)
    assert ics.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n")
    assert ics.endswith("END:VCALENDAR\r\n")
    assert "VEVENT" not in ics


def test_un_entretien_a_venir_devient_un_evenement_d_une_heure(db):
    offre = _offre(db, interviews=[{"date": "2026-12-29T14:00:00", "format": "Visio Teams",
                                    "interlocuteur": "Mme Durand, DSI", "notes": "Préparer la démo"}])
    (evenement,) = _evenements(agenda_ics(db, MAINTENANT))
    assert "DTSTART:20261229T140000\r\n" in evenement
    assert "DTEND:20261229T150000\r\n" in evenement
    assert "SUMMARY:Entretien : Test Manager — ACME\r\n" in evenement
    assert "LOCATION:Visio Teams\r\n" in evenement
    assert "Interlocuteur : Mme Durand\\, DSI" in evenement
    assert f"UID:offre-{offre.id}-entretien-20261229T1400@jobfinder.local" in evenement


def test_le_passe_n_est_pas_exporte_mais_ce_matin_si(db):
    _offre(db, interviews=[
        {"date": "2026-12-26T23:59:00", "format": "hier"},
        {"date": "2026-12-27T00:00:00", "format": "ce matin, déjà passé"},
    ])
    evenements = _evenements(agenda_ics(db, MAINTENANT))
    assert len(evenements) == 1 and "ce matin" in evenements[0]


def test_action_sans_heure_sur_la_journee_et_avec_heure_a_l_heure(db):
    _offre(db, 1, status="postulee", next_action_date=datetime(2026, 12, 30), next_action_note="Relancer")
    _offre(db, 2, status="postulee", next_action_date=datetime(2026, 12, 30, 9, 15), next_action_note="")
    jour, heure = _evenements(agenda_ics(db, MAINTENANT))
    assert "DTSTART;VALUE=DATE:20261230\r\n" in jour and "DTEND;VALUE=DATE:20261231\r\n" in jour
    assert "SUMMARY:Relancer : Test Manager — ACME" in jour
    assert "DTSTART:20261230T091500\r\n" in heure
    assert "SUMMARY:Action à faire : Test Manager — ACME" in heure


@pytest.mark.parametrize("statut", ["refusee", "fermee"])
def test_l_action_d_une_offre_close_n_est_pas_exportee(db, statut):
    _offre(db, status=statut, next_action_date=datetime(2026, 12, 30))
    assert "VEVENT" not in agenda_ics(db, MAINTENANT)


def test_action_echue_non_exportee(db):
    _offre(db, status="postulee", next_action_date=MAINTENANT - timedelta(days=1))
    assert "VEVENT" not in agenda_ics(db, MAINTENANT)


def test_offre_sans_entreprise(db):
    _offre(db, company="", interviews=[{"date": "2026-12-29T14:00:00"}])
    assert "SUMMARY:Entretien : Test Manager\r\n" in agenda_ics(db, MAINTENANT)


def test_date_illisible_ignoree_sans_planter(db):
    _offre(db, interviews=[{"date": "bientôt"}, {"format": "sans date"}])
    assert "VEVENT" not in agenda_ics(db, MAINTENANT)


def test_echappement_rfc5545():
    assert _echappe("a;b,c\\d\ne\r\nf") == "a\\;b\\,c\\\\d\\ne\\nf"
    assert _echappe(None) == ""


def test_les_lignes_sont_repliees_a_75_octets_sans_couper_un_accent():
    ligne = "DESCRIPTION:" + "é" * 100
    plis = _pliee(ligne)
    assert len(plis) > 1
    assert all(len(p.encode("utf-8")) <= 75 for p in plis)
    assert all(p.startswith(" ") for p in plis[1:])
    assert "".join([plis[0]] + [p[1:] for p in plis[1:]]) == ligne
    assert _pliee("COURT") == ["COURT"]


def test_aucune_ligne_du_fichier_ne_depasse_75_octets(db):
    _offre(db, title="Responsable qualification logicielle et validation des systèmes d'information santé",
           interviews=[{"date": "2026-12-29T14:00:00", "notes": "à préparer : " + "démonstration, " * 30}])
    ics = agenda_ics(db, MAINTENANT)
    assert all(len(l.encode("utf-8")) <= 75 for l in ics.split("\r\n"))


# --- Pistes : la prochaine action datée d'une piste part aussi dans l'agenda ---

def _piste(db, **champs):
    from app.models import Piste

    base = dict(organisation="Éditeur Exemple SAS", statut="echange")
    base.update(champs)
    piste = Piste(**base)
    db.add(piste)
    db.commit()
    return piste


def test_action_datee_d_une_piste_devient_un_evenement_piste(db):
    piste = _piste(db, personne_nom="Camille Exemple",
                   next_action_date=datetime(2026, 12, 29, 0, 0), next_action_note="Proposer un café")
    avec_heure = _piste(db, organisation="Cabinet Exemple",
                        next_action_date=datetime(2026, 12, 30, 9, 15))
    # Lignes dépliées (RFC 5545 : « CRLF + espace » = suite de la ligne précédente).
    journee, horaire = _evenements(agenda_ics(db, MAINTENANT).replace("\r\n ", ""))
    assert "SUMMARY:Piste : Proposer un café — Camille Exemple (Éditeur Exemple SAS)\r\n" in journee
    assert "DTSTART;VALUE=DATE:20261229\r\n" in journee
    assert "DTEND;VALUE=DATE:20261230\r\n" in journee
    assert f"UID:piste-{piste.id}-action@jobfinder.local" in journee
    # Sans note : libellé par défaut ; avec une heure : événement d'une heure.
    assert "SUMMARY:Piste : Action à faire — Cabinet Exemple\r\n" in horaire
    assert "DTSTART:20261230T091500\r\n" in horaire
    assert f"UID:piste-{avec_heure.id}-action@jobfinder.local" in horaire


def test_piste_close_passee_ou_sans_action_n_est_pas_exportee(db):
    _piste(db, organisation="Close", statut="clos", next_action_date=datetime(2026, 12, 29))
    _piste(db, organisation="Passée", next_action_date=datetime(2026, 12, 26, 23, 59))
    _piste(db, organisation="Sans action")
    _piste(db, organisation="Aujourd'hui", next_action_date=datetime(2026, 12, 27, 0, 0))
    (evenement,) = _evenements(agenda_ics(db, MAINTENANT))
    assert "Aujourd'hui" in evenement
