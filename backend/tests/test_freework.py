"""Parsing de l'API Free-Work, sur une VRAIE réponse capturée le 26/12/2026.

Même règle que pour HelloWork : aucun client bouchonné. La fixture est la
réponse réelle de `…/api/job_postings?searchKeywords=testeur&locationKeys=
fr~auvergne-rhone-alpes~~` ; ce qui dépend du réseau vit dans
test_sources_reelles.py.
"""
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from app.connectors import ALL_CONNECTORS
from app.connectors.freework import FreeWorkConnector, _texte
from app.services.scoring import score_offer

ANNONCES = json.loads(
    (Path(__file__).resolve().parent / "fixtures" / "freework_recherche.json").read_text(encoding="utf-8")
)


@pytest.fixture(scope="module")
def offres():
    return [FreeWorkConnector()._parse(item) for item in ANNONCES]


def par_titre(offres, debut):
    return next(o for o in offres if o.title.startswith(debut))


def test_le_connecteur_est_branche_sur_le_scan():
    assert "freework" in [c.name for c in ALL_CONNECTORS]


def test_toutes_les_annonces_de_la_reponse_sont_lues(offres):
    assert len(offres) == 6 and all(offres)


def test_les_titres_et_entreprises_sont_exacts(offres):
    assert [(o.title, o.company) for o in offres] == [
        (item["title"], item["company"]["name"]) for item in ANNONCES
    ]
    assert offres[0].title == "Testeur QA fonctionnel et automatisation (H/F)"
    assert all(o.company for o in offres)


def test_le_lieu_est_le_libelle_court(offres):
    assert offres[0].location == "Villeurbanne (69)"


def test_la_description_est_du_texte_complet_sans_balise_ni_entite(offres):
    """La raison d'être de cette source : de la matière pour le scoring et l'IA."""
    for offre in offres:
        assert len(offre.description) > 300, offre.title
        assert "<p>" not in offre.description and "&#039;" not in offre.description
        assert "&amp;" not in offre.description


def test_le_profil_recherche_et_les_competences_sont_joints_a_la_description(offres):
    avec_profil = [i for i, item in enumerate(ANNONCES) if item.get("candidateProfile")]
    assert avec_profil, "la fixture doit contenir au moins une annonce avec profil"
    for i in avec_profil:
        assert "Profil recherché" in offres[i].description
    avec_competences = [i for i, item in enumerate(ANNONCES) if item.get("skills")]
    for i in avec_competences:
        assert ANNONCES[i]["skills"][0]["name"] in offres[i].description


def test_le_contrat_met_le_cdi_en_tete(offres):
    assert offres[0].contract_type == "CDI"
    mixte = par_titre(offres, "Testeur QA technico fonctionnel")
    assert mixte.contract_type == "CDI / Freelance"


def test_contrat_inconnu_laisse_vide_plutot_qu_invente():
    assert FreeWorkConnector._contrat(["mystere"]) == ""
    assert FreeWorkConnector._contrat(None) == ""
    assert FreeWorkConnector._contrat(["contractor"]) == "Freelance"
    assert FreeWorkConnector._contrat(["fixed-term", "permanent"]) == "CDI / CDD"


def test_le_salaire_porte_son_unite(offres):
    assert offres[0].salary_text == "30k-36k € / an"
    mixte = par_titre(offres, "Testeur QA technico fonctionnel")
    assert mixte.salary_text == "40k-45k € / an · 320-350 € / jour"
    assert FreeWorkConnector._salaire({}) == ""


def test_le_lien_pointe_vers_la_page_publique_de_l_annonce(offres):
    for offre, item in zip(offres, ANNONCES):
        assert offre.url == (
            f"https://www.free-work.com/fr/tech-it/job-mission/{item['job']['slug']}/{item['slug']}"
        )


def test_la_date_de_publication_est_lue(offres):
    for offre, item in zip(offres, ANNONCES):
        assert offre.published_at is not None
        assert offre.published_at.strftime("%Y-%m-%d") == item["publishedAt"][:10]
        assert offre.published_at.tzinfo is None  # heures naïves, comme partout


def test_teletravail_complet_seulement():
    base = dict(ANNONCES[0])
    assert FreeWorkConnector()._parse({**base, "remoteMode": "full"}).remote is True
    assert FreeWorkConnector()._parse({**base, "remoteMode": "partial"}).remote is False
    assert FreeWorkConnector()._parse({**base, "remoteMode": None}).remote is False


def test_annonce_sans_identifiant_ou_sans_titre_ecartee():
    assert FreeWorkConnector()._parse({**ANNONCES[0], "id": None}) is None
    assert FreeWorkConnector()._parse({**ANNONCES[0], "title": "  "}) is None


def test_annonce_minimale_ne_plante_pas():
    offre = FreeWorkConnector()._parse({"id": 1, "title": "Test Manager"})
    assert (offre.company, offre.location, offre.url, offre.description) == ("", "", "", "")


def test_texte_html():
    assert _texte("<p>Besoin d&#039;un Test Manager</p><p>Enjeux : <br />Pilotage</p>") == (
        "Besoin d'un Test Manager\nEnjeux :\nPilotage"
    )
    assert _texte(None) == ""


def test_enveloppe_hydra_et_liste_simple():
    lire = FreeWorkConnector._annonces
    assert lire(ANNONCES) == ANNONCES
    assert lire({"hydra:member": ANNONCES[:2]}) == ANNONCES[:2]
    assert lire({"hydra:description": "erreur"}) == []
    assert lire("n'importe quoi") == []


# --- Les recherches envoyées (fonction pure) ---------------------------------

def test_les_recherches_filtrent_par_region_et_non_par_ville():
    """La clé de ville renvoie 0 offre sur l'API réelle : seule la région marche."""
    recherches = FreeWorkConnector.recherches({"search_queries": ["test manager", "QA"]})
    regionales = [parse_qs(urlparse(u).query) for libelle, u in recherches if "Rhône" in libelle]
    assert [r["searchKeywords"] for r in regionales] == [["test manager"], ["QA"]]
    assert all(r["locationKeys"] == ["fr~auvergne-rhone-alpes~~"] for r in regionales)
    assert all(r["itemsPerPage"] == ["50"] for r in regionales)


def test_les_recherches_teletravail_n_ont_pas_de_lieu():
    recherches = FreeWorkConnector.recherches({"search_queries": ["test manager", "QA", "testeur"]})
    distance = [parse_qs(urlparse(u).query) for libelle, u in recherches if "télétravail" in libelle]
    assert len(distance) == 2
    assert all(r["remoteMode"] == ["full"] and "locationKeys" not in r for r in distance)


def test_le_budget_de_requetes_regionales_est_celui_du_projet():
    from app.connectors.base import REQUETES_MAX

    recherches = FreeWorkConnector.recherches({"search_queries": [f"q{i}" for i in range(REQUETES_MAX + 3)]})
    assert len([1 for libelle, _ in recherches if "Rhône" in libelle]) == REQUETES_MAX


# --- Bout en bout avec le scoring --------------------------------------------

def test_une_annonce_free_work_donne_de_la_matiere_au_scoring(offres):
    """Avec HelloWork (description de 20 caractères), le critère Compétences
    vaut 0. Ici la description réelle doit en rapporter."""
    profil = {
        "target_titles": ["test manager", "qa lead"],
        "skills": ["selenium", "jira", "cypress", "api", "agile", "automatisation", "recette", "sql"],
        "location_keywords": ["lyon", "villeurbanne", "69"],
        "contracts": ["CDI", "Freelance / Portage"],
        "remote_ok": True,
    }
    o = offres[0]
    resultat = score_offer(
        {"title": o.title, "company": o.company, "location": o.location,
         "description": o.description, "contract_type": o.contract_type,
         "salary_text": o.salary_text, "remote": o.remote},
        profil,
    )
    competences = next(l for l in resultat.breakdown if l["label"] == "Compétences du CV")
    assert competences["points"] > 0
