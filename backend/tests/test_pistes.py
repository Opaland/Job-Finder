"""Pistes : suivi du marché caché (réseau, cabinets, approche directe, spontanées)."""
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text

from app.database import ensure_schema
from app.models import (
    PISTE_CANAUX, PISTE_INTERACTIONS, PISTE_STATUT_LABELS, PISTE_STATUTS, PISTE_TYPES,
    ActivityLog, Offer, Piste, local_now,
)
from app.services.justificatif import demarches_reseau, resume_reseau
from app.services.pistes import (
    DELAI_RELANCE_JOURS, DELAI_REPRISE_JOURS, noter_interaction, pistes_a_traiter,
)

MAINTENANT = datetime(2026, 6, 15, 9, 30)


def _piste(db, *, statut="contacte", jours=None, type_organisation="editeur",
           organisation="Éditeur Exemple SAS", **champs):
    """Piste dont la dernière interaction date de `jours` jours avant MAINTENANT."""
    quand = MAINTENANT - timedelta(days=jours) if jours is not None else None
    piste = Piste(
        organisation=organisation, type_organisation=type_organisation, statut=statut,
        derniere_interaction=quand,
        historique=[{"date": (quand or MAINTENANT).isoformat(), "statut": statut}],
        created_at=quand or MAINTENANT,
        **champs,
    )
    db.add(piste)
    db.commit()
    return piste


def _offre(db, source_id="o1", **champs):
    offer = Offer(fingerprint=f"fp-{source_id}", source="manuelle", source_id=source_id,
                  title=champs.pop("title", "Test Manager"), company=champs.pop("company", "ACME"),
                  final_score=80.0, **champs)
    db.add(offer)
    db.commit()
    return offer


# --- Constantes ---------------------------------------------------------------

def test_statuts_et_libelles_coherents():
    assert PISTE_STATUTS == [
        "a_contacter", "contacte", "echange", "besoin_identifie", "en_process", "dormant", "clos"]
    assert list(PISTE_STATUT_LABELS) == PISTE_STATUTS
    assert PISTE_STATUT_LABELS["echange"] == "Échange eu"


@pytest.mark.parametrize("nom_js, reference", [
    ("PISTE_STATUT_LABELS", PISTE_STATUT_LABELS),
    ("PISTE_TYPES", PISTE_TYPES),
    ("PISTE_CANAUX", PISTE_CANAUX),
    ("PISTE_INTERACTIONS", PISTE_INTERACTIONS),
])
def test_miroirs_frontend_identiques(nom_js, reference):
    """Une source par langage : les tables d'api.js doivent rester celles de models.py."""
    api_js = (Path(__file__).resolve().parent.parent.parent
              / "frontend" / "src" / "api.js").read_text(encoding="utf-8")
    bloc = re.search(rf"export const {nom_js} = \{{(.*?)\}}", api_js, re.DOTALL).group(1)
    paires = dict(re.findall(r"(\w+):\s*'((?:[^'\\]|\\.)*)'", bloc))
    assert paires == reference
    assert list(paires) == list(reference)   # même ordre d'affichage


def test_delais_metier():
    """Seuils intouchables sans demande explicite : 10 jours (relance), 75 jours (reprise)."""
    assert DELAI_RELANCE_JOURS == 10
    assert DELAI_REPRISE_JOURS == 75


# --- CRUD -----------------------------------------------------------------------

def test_cycle_de_vie_complet(client, db):
    cree = client.post("/api/pistes", json={
        "organisation": "  Éditeur Exemple SAS ", "type_organisation": "editeur",
        "personne_nom": " Camille Exemple ", "personne_role": "Directrice qualité",
        "personne_lien": "linkedin.com/in/camille-exemple", "personne_email": "camille@exemple.fr",
        "origine": "Ancienne collègue", "canal": "linkedin", "notes": "Rencontrée au meetup.",
    })
    assert cree.status_code == 201
    piste = cree.json()
    assert piste["organisation"] == "Éditeur Exemple SAS"
    assert piste["personne_nom"] == "Camille Exemple"
    assert piste["personne_lien"] == "https://linkedin.com/in/camille-exemple"
    assert piste["statut"] == "a_contacter"
    assert piste["derniere_interaction"] is None
    assert [e["statut"] for e in piste["historique"]] == ["a_contacter"]
    assert piste["offres"] == []

    pid = piste["id"]
    assert client.get(f"/api/pistes/{pid}").json()["organisation"] == "Éditeur Exemple SAS"
    assert len(client.get("/api/pistes").json()) == 1

    maj = client.patch(f"/api/pistes/{pid}", json={
        "statut": "contacte", "next_action_date": "2026-07-01", "next_action_note": " Rappeler ",
    }).json()
    assert maj["statut"] == "contacte"
    assert maj["next_action_date"].startswith("2026-07-01")
    assert maj["next_action_note"] == "Rappeler"
    assert [e["statut"] for e in maj["historique"]] == ["a_contacter", "contacte"]
    # Le reste n'a pas bougé.
    assert maj["personne_role"] == "Directrice qualité" and maj["notes"] == "Rencontrée au meetup."

    assert client.delete(f"/api/pistes/{pid}").json() == {"deleted": True}
    assert client.get("/api/pistes").json() == []
    assert client.get(f"/api/pistes/{pid}").status_code == 404


def test_filtre_par_statut(client, db):
    _piste(db, statut="contacte", organisation="A")
    _piste(db, statut="dormant", organisation="B")
    assert [p["organisation"] for p in client.get("/api/pistes?statut=dormant").json()] == ["B"]
    refus = client.get("/api/pistes?statut=inconnu")
    assert refus.status_code == 400 and "Statuts possibles" in refus.json()["detail"]


def test_patch_efface_la_prochaine_action_avec_un_null_explicite(client, db):
    piste = _piste(db, next_action_date=MAINTENANT, next_action_note="Rappeler")
    # Champ absent : rien ne change.
    inchange = client.patch(f"/api/pistes/{piste.id}", json={"notes": "x"}).json()
    assert inchange["next_action_date"] is not None and inchange["next_action_note"] == "Rappeler"
    efface = client.patch(f"/api/pistes/{piste.id}",
                          json={"next_action_date": None, "next_action_note": None}).json()
    assert efface["next_action_date"] is None and efface["next_action_note"] is None


def test_meme_statut_n_ajoute_pas_de_ligne_d_historique(client, db):
    piste = _piste(db, statut="contacte")
    maj = client.patch(f"/api/pistes/{piste.id}", json={"statut": "contacte", "origine": "Meetup"}).json()
    assert len(maj["historique"]) == 1
    assert db.query(ActivityLog).count() == 0


def test_offres_liees_resolues_et_verifiees(client, db):
    offre = _offre(db, title="QA Lead", company="ACME")
    cree = client.post("/api/pistes", json={
        "organisation": "ACME", "offres_liees": [offre.id, offre.id]}).json()
    assert cree["offres_liees"] == [offre.id]          # dédoublonné
    assert cree["offres"] == [{"id": offre.id, "title": "QA Lead", "company": "ACME", "status": "nouvelle"}]

    refus = client.patch(f"/api/pistes/{cree['id']}", json={"offres_liees": [offre.id, 9999]})
    assert refus.status_code == 400
    assert "9999" in refus.json()["detail"]
    assert client.get(f"/api/pistes/{cree['id']}").json()["offres_liees"] == [offre.id]

    vide = client.patch(f"/api/pistes/{cree['id']}", json={"offres_liees": []}).json()
    assert vide["offres_liees"] == [] and vide["offres"] == []


# --- Validations ----------------------------------------------------------------

@pytest.mark.parametrize("charge, attendu", [
    ({"organisation": "   "}, "organisation est obligatoire"),
    ({"organisation": "X", "type_organisation": "banque"}, "Type d'organisation inconnu"),
    ({"organisation": "X", "canal": "fax"}, "Canal inconnu"),
    ({"organisation": "X", "statut": "gagne"}, "Statut de piste inconnu"),
    ({"organisation": "X", "personne_email": "camille.exemple.fr"}, "n'est pas valide"),
    ({"organisation": "X", "personne_lien": "javascript:alert(1)"}, "adresse web"),
    ({"organisation": "X", "personne_lien": "ftp://exemple.fr/cv"}, "adresse web"),
    ({"organisation": "X", "offres_liees": [42]}, "introuvable"),
])
def test_creation_refusee_avec_une_phrase_actionnable(client, db, charge, attendu):
    resp = client.post("/api/pistes", json=charge)
    assert resp.status_code == 400
    assert attendu in resp.json()["detail"]
    assert db.query(Piste).count() == 0


def test_modification_refusee_ne_change_rien(client, db):
    piste = _piste(db, organisation="Cabinet Exemple")
    for charge in ({"organisation": ""}, {"organisation": None}, {"statut": "gagne"},
                   {"canal": "fax"}, {"type_organisation": "banque"},
                   {"personne_email": "pas un email"}):
        assert client.patch(f"/api/pistes/{piste.id}", json=charge).status_code == 400, charge
    intact = client.get(f"/api/pistes/{piste.id}").json()
    assert intact["organisation"] == "Cabinet Exemple" and intact["statut"] == "contacte"


def test_lien_https_conserve_et_lien_vide_accepte(client, db):
    a = client.post("/api/pistes", json={"organisation": "X", "personne_lien": "HTTPS://exemple.fr/p"}).json()
    assert a["personne_lien"] == "HTTPS://exemple.fr/p"
    b = client.post("/api/pistes", json={"organisation": "Y", "personne_lien": "  "}).json()
    assert b["personne_lien"] == ""


def test_piste_inconnue_404_partout(client, db):
    for appel in (client.get("/api/pistes/999"), client.patch("/api/pistes/999", json={}),
                  client.delete("/api/pistes/999"), client.post("/api/pistes/999/interaction", json={})):
        assert appel.status_code == 404
        assert "introuvable" in appel.json()["detail"]


# --- Interaction rapide -----------------------------------------------------------

def test_interaction_en_un_clic_met_a_jour_date_et_historique_sans_toucher_au_statut(client, db):
    piste = _piste(db, statut="a_contacter")
    avant = local_now()
    resp = client.post(f"/api/pistes/{piste.id}/interaction", json={"type": "message"})
    assert resp.status_code == 200
    corps = resp.json()
    assert corps["statut"] == "a_contacter"                    # jamais déduit par le serveur
    assert datetime.fromisoformat(corps["derniere_interaction"]) >= avant.replace(microsecond=0)
    assert corps["historique"][-1]["interaction"] == "message"
    assert corps["historique"][-1]["texte"] == ""
    assert len(corps["historique"]) == 2


def test_interaction_avec_statut_explicite_trace_les_deux(client, db):
    piste = _piste(db, statut="contacte")
    corps = client.post(f"/api/pistes/{piste.id}/interaction", json={
        "type": "echange", "texte": " Café, besoin QA en septembre ", "statut": "echange"}).json()
    assert corps["statut"] == "echange"
    assert [(e.get("interaction"), e.get("statut")) for e in corps["historique"][-2:]] == [
        ("echange", None), (None, "echange")]
    assert corps["historique"][-2]["texte"] == "Café, besoin QA en septembre"
    journal = db.query(ActivityLog).one()
    assert journal.kind == "piste"
    assert "Contacté → Échange eu" in journal.message and "échange" in journal.message


def test_interaction_refusee(client, db):
    piste = _piste(db, statut="contacte", jours=3)
    inconnu = client.post(f"/api/pistes/{piste.id}/interaction", json={"type": "pigeon"})
    assert inconnu.status_code == 400 and "Types possibles" in inconnu.json()["detail"]
    demain = (local_now() + timedelta(days=1)).isoformat()
    futur = client.post(f"/api/pistes/{piste.id}/interaction", json={"type": "message", "date": demain})
    assert futur.status_code == 400 and "futur" in futur.json()["detail"]
    mauvais_statut = client.post(f"/api/pistes/{piste.id}/interaction",
                                 json={"type": "message", "statut": "gagne"})
    assert mauvais_statut.status_code == 400
    db.refresh(piste)
    assert len(piste.historique) == 1 and piste.statut == "contacte"


def test_interaction_antidatee_ne_fait_pas_reculer_la_derniere_interaction(db):
    piste = _piste(db, jours=2)
    reference = piste.derniere_interaction
    noter_interaction(piste, "echange", "oubli de saisie", MAINTENANT - timedelta(days=20))
    assert piste.derniere_interaction == reference
    assert len(piste.historique) == 2
    noter_interaction(piste, "message", "", MAINTENANT)
    assert piste.derniere_interaction == MAINTENANT
    with pytest.raises(ValueError):
        noter_interaction(piste, "pigeon", "", MAINTENANT)


def test_interaction_datee_aujourd_hui_acceptee(client, db):
    piste = _piste(db, statut="contacte")
    resp = client.post(f"/api/pistes/{piste.id}/interaction",
                       json={"type": "candidature_spontanee", "date": local_now().isoformat()})
    assert resp.status_code == 200


# --- Journal ----------------------------------------------------------------------

def test_journal_trace_creation_statut_et_suppression(client, db):
    pid = client.post("/api/pistes", json={"organisation": "Cabinet Exemple",
                                           "type_organisation": "cabinet"}).json()["id"]
    client.patch(f"/api/pistes/{pid}", json={"statut": "contacte"})
    client.delete(f"/api/pistes/{pid}")
    entrees = client.get("/api/journal?kind=piste").json()
    messages = [e["message"] for e in reversed(entrees)]
    assert messages == [
        "Piste ajoutée : « Cabinet Exemple » (Cabinet de recrutement).",
        "Piste « Cabinet Exemple » : À contacter → Contacté.",
        "Piste supprimée : « Cabinet Exemple ».",
    ]


# --- Suggestions : relance à 10 jours ----------------------------------------------

@pytest.mark.parametrize("jours, attendu", [(9, False), (10, True), (11, True)])
def test_relance_suggeree_a_partir_de_10_jours(db, jours, attendu):
    piste = _piste(db, statut="contacte", jours=jours, personne_nom="Camille Exemple")
    suggestions = pistes_a_traiter(db, MAINTENANT)
    assert bool(suggestions) is attendu
    if attendu:
        s = suggestions[0]
        assert s["motif"] == "relance" and s["piste_id"] == piste.id and s["jours"] == jours
        assert s["libelle"] == (f"Relancer Camille Exemple (Éditeur Exemple SAS) — "
                                f"contacté il y a {jours} jours, sans nouvelle")
        assert s["echeance"] is None and s["note"] == ""
        assert s["organisation"] == "Éditeur Exemple SAS" and s["personne"] == "Camille Exemple"
        assert s["statut"] == "contacte" and s["type_organisation"] == "editeur"


def test_relance_comptee_en_jours_calendaires(db):
    """Contacté le 5 à 23 h, consulté le 15 à 9 h 30 : 10 jours au calendrier."""
    piste = _piste(db, statut="contacte", jours=0)
    piste.derniere_interaction = datetime(2026, 6, 5, 23, 0)
    db.commit()
    assert [s["jours"] for s in pistes_a_traiter(db, MAINTENANT)] == [10]


def test_une_seule_relance_suggeree(client, db):
    piste = _piste(db, statut="contacte", jours=12)
    assert pistes_a_traiter(db, MAINTENANT)[0]["motif"] == "relance"

    noter_interaction(piste, "relance", "", MAINTENANT)
    db.commit()
    assert pistes_a_traiter(db, MAINTENANT) == []
    # Même des semaines plus tard, sans nouvelle : on ne harcèle pas.
    assert pistes_a_traiter(db, MAINTENANT + timedelta(days=40)) == []


def test_relance_de_nouveau_possible_apres_un_nouveau_passage_a_contacte(db):
    """Relancé, échange, puis recontacté : c'est un nouveau cycle."""
    piste = _piste(db, statut="contacte", jours=60)
    noter_interaction(piste, "relance", "", MAINTENANT - timedelta(days=50))
    piste.historique = [*piste.historique,
                        {"date": (MAINTENANT - timedelta(days=40)).isoformat(), "statut": "echange"},
                        {"date": (MAINTENANT - timedelta(days=12)).isoformat(), "statut": "contacte"}]
    piste.derniere_interaction = MAINTENANT - timedelta(days=12)
    db.commit()
    assert [s["motif"] for s in pistes_a_traiter(db, MAINTENANT)] == ["relance"]


def test_un_message_ou_un_echange_ne_vaut_pas_relance(db):
    piste = _piste(db, statut="contacte", jours=30)
    noter_interaction(piste, "message", "", MAINTENANT - timedelta(days=11))
    db.commit()
    assert [s["motif"] for s in pistes_a_traiter(db, MAINTENANT)] == ["relance"]


def test_relance_cherchee_depuis_le_DERNIER_passage_a_contacte(db):
    """Vieille relance d'un cycle précédent, puis recontacté et un message : à relancer."""
    piste = _piste(db, statut="contacte", jours=11)
    j = lambda n: (MAINTENANT - timedelta(days=n)).isoformat()   # noqa: E731
    piste.historique = [
        {"date": j(90), "statut": "contacte"},
        {"date": j(80), "interaction": "relance", "texte": ""},
        {"date": j(60), "statut": "echange"},
        {"date": j(11), "statut": "contacte"},
        {"date": j(11), "interaction": "message", "texte": ""},
    ]
    db.commit()
    assert [s["motif"] for s in pistes_a_traiter(db, MAINTENANT)] == ["relance"]


def test_historique_sans_passage_a_contacte_ou_vide(db):
    """Données saisies hors parcours normal : tout l'historique compte, rien ne plante."""
    relancee = _piste(db, organisation="Relancée", statut="contacte", jours=12)
    relancee.historique = [
        {"date": (MAINTENANT - timedelta(days=13)).isoformat(), "interaction": "relance", "texte": ""},
        {"date": (MAINTENANT - timedelta(days=12)).isoformat(), "interaction": "message", "texte": ""},
    ]
    vide = _piste(db, organisation="Sans historique", statut="contacte", jours=12)
    vide.historique = []
    db.commit()
    assert [s["organisation"] for s in pistes_a_traiter(db, MAINTENANT)] == ["Sans historique"]


@pytest.mark.parametrize("statut", ["a_contacter", "echange", "besoin_identifie", "en_process", "clos"])
def test_pas_de_relance_hors_statut_contacte(db, statut):
    _piste(db, statut=statut, jours=30)
    assert pistes_a_traiter(db, MAINTENANT) == []


def test_contacte_sans_date_d_interaction_se_rabat_sur_la_creation(db):
    piste = _piste(db, statut="contacte")
    piste.created_at = MAINTENANT - timedelta(days=10)
    db.commit()
    assert [s["motif"] for s in pistes_a_traiter(db, MAINTENANT)] == ["relance"]


# --- Suggestions : reprise de contact à 75 jours -------------------------------------

@pytest.mark.parametrize("jours, attendu", [(74, False), (75, True), (76, True)])
def test_piste_dormante_a_reprendre_a_partir_de_75_jours(db, jours, attendu):
    _piste(db, statut="dormant", jours=jours)
    suggestions = pistes_a_traiter(db, MAINTENANT)
    assert bool(suggestions) is attendu
    if attendu:
        assert suggestions[0]["motif"] == "reprise" and suggestions[0]["jours"] == jours
        assert suggestions[0]["libelle"] == (
            f"Reprendre contact avec Éditeur Exemple SAS — aucun échange depuis {jours} jours")


@pytest.mark.parametrize("jours, attendu", [(74, False), (75, True), (76, True)])
@pytest.mark.parametrize("type_organisation", ["cabinet", "transition"])
def test_cabinet_a_reprendre_a_partir_de_75_jours(db, jours, attendu, type_organisation):
    _piste(db, statut="echange", jours=jours, type_organisation=type_organisation)
    assert [s["motif"] for s in pistes_a_traiter(db, MAINTENANT)] == (["reprise"] if attendu else [])


def test_reprise_seulement_pour_dormant_ou_intermediaire(db):
    _piste(db, statut="echange", jours=200, type_organisation="esn")
    _piste(db, statut="clos", jours=200, type_organisation="cabinet")
    _piste(db, statut="a_contacter", jours=200, type_organisation="cabinet")   # jamais approché
    assert pistes_a_traiter(db, MAINTENANT) == []


def test_mise_en_sommeil_recente_repousse_la_reprise(db):
    """Passée « dormant » hier après 100 jours de silence : pas à reprendre dès aujourd'hui."""
    piste = _piste(db, statut="contacte", jours=100)
    noter_interaction(piste, "relance", "", MAINTENANT - timedelta(days=90))
    piste.statut = "dormant"
    piste.historique = [*piste.historique,
                        {"date": (MAINTENANT - timedelta(days=1)).isoformat(), "statut": "dormant"}]
    db.commit()
    assert pistes_a_traiter(db, MAINTENANT) == []
    plus_tard = pistes_a_traiter(db, MAINTENANT + timedelta(days=74))
    assert [(s["motif"], s["jours"]) for s in plus_tard] == [("reprise", 75)]


def test_interaction_posterieure_a_la_mise_en_sommeil_fait_reference(db):
    """Dormante depuis 100 jours mais un échange il y a 10 jours : rien à reprendre."""
    piste = _piste(db, statut="dormant", jours=10)
    piste.historique = [{"date": (MAINTENANT - timedelta(days=100)).isoformat(), "statut": "dormant"}]
    db.commit()
    assert pistes_a_traiter(db, MAINTENANT) == []
    assert [s["jours"] for s in pistes_a_traiter(db, MAINTENANT + timedelta(days=65))] == [75]


def test_cabinet_contacte_sans_nouvelle_relance_puis_reprise_une_seule_ligne(db):
    piste = _piste(db, statut="contacte", jours=12, type_organisation="cabinet")
    assert [s["motif"] for s in pistes_a_traiter(db, MAINTENANT)] == ["relance"]
    piste.derniere_interaction = MAINTENANT - timedelta(days=80)
    db.commit()
    assert [s["motif"] for s in pistes_a_traiter(db, MAINTENANT)] == ["reprise"]


def test_reprise_revient_apres_chaque_cycle(db):
    """Rester dans le vivier d'un cabinet : le rappel revient 75 jours après chaque contact."""
    piste = _piste(db, statut="echange", jours=80, type_organisation="cabinet")
    noter_interaction(piste, "message", "", MAINTENANT)
    db.commit()
    assert pistes_a_traiter(db, MAINTENANT) == []
    assert [s["motif"] for s in pistes_a_traiter(db, MAINTENANT + timedelta(days=75))] == ["reprise"]


# --- Suggestions : prochaines actions datées ------------------------------------------

def test_action_due_aujourd_hui_et_en_retard_mais_pas_demain(db):
    aujourd_hui = _piste(db, organisation="A", statut="echange",
                         next_action_date=MAINTENANT.replace(hour=18), next_action_note="Envoyer le CV")
    en_retard = _piste(db, organisation="B", statut="besoin_identifie", personne_nom="Sam Exemple",
                       next_action_date=MAINTENANT - timedelta(days=3))
    _piste(db, organisation="C", statut="echange", next_action_date=MAINTENANT + timedelta(days=1))

    resultat = pistes_a_traiter(db, MAINTENANT)
    assert [(s["piste_id"], s["motif"], s["jours"]) for s in resultat] == [
        (en_retard.id, "action", 3), (aujourd_hui.id, "action", 0)]
    assert resultat[0]["libelle"] == "Action prévue — Sam Exemple (B) (en retard de 3 j)"
    assert resultat[0]["note"] == ""
    assert resultat[1]["libelle"] == "Envoyer le CV — A"
    assert resultat[1]["note"] == "Envoyer le CV"
    assert resultat[1]["echeance"] == MAINTENANT.replace(hour=18).isoformat()


def test_action_due_en_fin_de_journee_et_pas_a_minuit_passe(db):
    _piste(db, organisation="A", statut="echange", next_action_date=datetime(2026, 6, 15, 23, 59, 59, 999999))
    _piste(db, organisation="B", statut="echange", next_action_date=datetime(2026, 6, 16, 0, 0, 0))
    assert [s["organisation"] for s in pistes_a_traiter(db, MAINTENANT)] == ["A"]


def test_retard_d_un_jour_annonce(db):
    _piste(db, organisation="A", statut="echange", next_action_date=MAINTENANT - timedelta(days=1))
    assert pistes_a_traiter(db, MAINTENANT)[0]["libelle"] == "Action prévue — A (en retard de 1 j)"


def test_action_planifiee_prime_sur_les_suggestions(db):
    """Une ligne par piste. Action à venir : l'utilisateur a déjà décidé, on se tait."""
    _piste(db, organisation="Due", statut="contacte", jours=30, next_action_date=MAINTENANT)
    _piste(db, organisation="Future", statut="contacte", jours=30,
           next_action_date=MAINTENANT + timedelta(days=5))
    _piste(db, organisation="Dormante future", statut="dormant", jours=120,
           next_action_date=MAINTENANT + timedelta(days=5))
    assert [(s["organisation"], s["motif"]) for s in pistes_a_traiter(db, MAINTENANT)] == [("Due", "action")]


def test_piste_close_jamais_proposee(db):
    _piste(db, statut="clos", jours=30, next_action_date=MAINTENANT - timedelta(days=1))
    assert pistes_a_traiter(db, MAINTENANT) == []


def test_ordre_actions_puis_relances_puis_reprises(db):
    _piste(db, organisation="Reprise", statut="dormant", jours=90)
    _piste(db, organisation="Relance 12", statut="contacte", jours=12)
    _piste(db, organisation="Relance 20", statut="contacte", jours=20)
    _piste(db, organisation="Action", statut="echange", next_action_date=MAINTENANT)
    assert [s["organisation"] for s in pistes_a_traiter(db, MAINTENANT)] == [
        "Action", "Relance 20", "Relance 12", "Reprise"]


def test_les_suggestions_ne_modifient_jamais_rien(client, db):
    """Règle absolue : seul l'utilisateur change un statut — ni la fonction ni la route n'écrivent."""
    _piste(db, organisation="A", statut="contacte", jours=400)
    _piste(db, organisation="B", statut="dormant", jours=400, type_organisation="cabinet")
    _piste(db, organisation="C", statut="echange", next_action_date=MAINTENANT - timedelta(days=300))

    def photo():
        db.expire_all()
        return [(p.statut, p.derniere_interaction, p.next_action_date, p.historique, p.updated_at)
                for p in db.query(Piste).order_by(Piste.id).all()]

    avant = photo()
    assert len(pistes_a_traiter(db, MAINTENANT + timedelta(days=500))) == 3
    assert len(pistes_a_traiter(db)) == 3            # `maintenant` par défaut : l'heure locale
    resp = client.get("/api/pistes/a-traiter")
    assert resp.status_code == 200 and len(resp.json()) == 3
    assert {s["motif"] for s in resp.json()} == {"action", "relance", "reprise"}
    assert photo() == avant
    assert db.query(ActivityLog).count() == 0


def test_a_traiter_vide_sans_piste(client, db):
    assert client.get("/api/pistes/a-traiter").json() == []


# --- Justificatif France Travail --------------------------------------------------------

def test_demarches_reseau_sur_la_periode(db):
    piste = _piste(db, statut="contacte", organisation="Cabinet Exemple",
                   type_organisation="cabinet", canal="linkedin", personne_nom="Sam Exemple")
    noter_interaction(piste, "message", "", datetime(2026, 6, 2, 10, 0))
    noter_interaction(piste, "relance", "", datetime(2026, 6, 13, 10, 0))
    noter_interaction(piste, "echange", "", datetime(2026, 4, 1, 10, 0))         # hors période
    autre = _piste(db, statut="a_contacter", organisation="Client Exemple", type_organisation="client_final")
    noter_interaction(autre, "candidature_spontanee", "", datetime(2026, 6, 10, 8, 0))
    db.commit()

    demarches = demarches_reseau(db, datetime(2026, 6, 1).date(), datetime(2026, 6, 15).date())
    assert [(d["date"].day, d["acte"], d["organisation"]) for d in demarches] == [
        (13, "Relance", "Cabinet Exemple"),
        (10, "Candidature spontanée", "Client Exemple"),
        (2, "Prise de contact", "Cabinet Exemple"),
    ]
    assert demarches[0]["type"] == "Cabinet de recrutement" and demarches[0]["canal"] == "LinkedIn"
    assert demarches[1]["type"] == "Client final / DSI" and demarches[1]["canal"] == ""
    # Le document part chez un tiers : le nom de la personne contactée n'y figure pas.
    assert all("Sam Exemple" not in str(d) for d in demarches)
    assert resume_reseau(demarches) == "Prise de contact : 1 · Relance : 1 · Candidature spontanée : 1"


def test_changement_de_statut_seul_n_est_pas_une_demarche(db):
    _piste(db, statut="contacte", jours=0)        # historique : une seule ligne de statut
    aujourd_hui = MAINTENANT.date()
    assert demarches_reseau(db, aujourd_hui - timedelta(days=30), aujourd_hui) == []
    assert resume_reseau([]) == ""


def test_demarches_reseau_bornes_inclusives(db):
    piste = _piste(db, statut="contacte")
    depuis, jusqu_a = datetime(2026, 1, 5).date(), datetime(2026, 1, 20).date()
    noter_interaction(piste, "message", "", datetime.combine(depuis, datetime.min.time()))
    noter_interaction(piste, "echange", "", datetime.combine(jusqu_a, datetime.max.time()))
    noter_interaction(piste, "relance", "", datetime(2026, 1, 4, 23, 59, 59))
    noter_interaction(piste, "relance", "", datetime(2026, 1, 21, 0, 0, 0))
    db.commit()
    assert [d["acte"] for d in demarches_reseau(db, depuis, jusqu_a)] == ["Échange", "Prise de contact"]


def test_justificatif_pdf_avec_seulement_des_demarches_reseau(client, db):
    """Aucune candidature sur annonce, mais du réseau : le PDF sort quand même."""
    pid = client.post("/api/pistes", json={"organisation": "Éditeur Exemple SAS"}).json()["id"]
    client.post(f"/api/pistes/{pid}/interaction", json={"type": "candidature_spontanee"})
    aujourd_hui = local_now().date()
    assert len(demarches_reseau(db, aujourd_hui - timedelta(days=30), aujourd_hui)) == 1
    resp = client.get("/api/exports/justificatif.pdf")
    assert resp.status_code == 200 and resp.content.startswith(b"%PDF")


# --- Export CSV ---------------------------------------------------------------------------

def test_export_csv_des_pistes(client, db):
    _piste(db, organisation="=Cabinet Exemple", type_organisation="cabinet", statut="dormant",
           canal="telephone", personne_nom="Sam Exemple", jours=3,
           next_action_date=datetime(2026, 7, 1), next_action_note="Rappeler", notes="a;b")
    resp = client.get("/api/exports/pistes.csv")
    assert resp.status_code == 200
    assert "job_finder_pistes.csv" in resp.headers["content-disposition"]
    lignes = resp.text.lstrip("\ufeff").splitlines()
    assert lignes[0].startswith("organisation;type;personne;")
    # Formule neutralisée (Excel l'exécuterait), libellés lisibles, dates françaises.
    assert lignes[1].startswith("'=Cabinet Exemple;Cabinet de recrutement;Sam Exemple;")
    assert ";Téléphone;Dormant;12/06/2026;01/07/2026;Rappeler;" in lignes[1]
    assert lignes[1].endswith('"a;b"')


# --- Migration : les données existantes sont préservées --------------------------------------

def test_base_anterieure_sans_table_pistes_migree_sans_perte(tmp_path):
    moteur = create_engine(f"sqlite:///{tmp_path}/ancienne.db")
    ensure_schema(moteur)
    with moteur.begin() as conn:
        conn.execute(text("DROP TABLE pistes"))
        conn.execute(text(
            "INSERT INTO contacts (company, name, role, email, phone, notes, created_at, updated_at) "
            "VALUES ('ACME', 'Claire', '', '', '', '', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"))
    assert "pistes" not in inspect(moteur).get_table_names()

    ensure_schema(moteur)
    assert "pistes" in inspect(moteur).get_table_names()
    with moteur.begin() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM contacts")).scalar() == 1
        assert conn.execute(text("SELECT COUNT(*) FROM pistes")).scalar() == 0
