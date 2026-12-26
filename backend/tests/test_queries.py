"""Tests des requêtes de scan configurables."""
from app.connectors.base import DEFAULT_QUERIES, profile_queries


def test_defauts_si_rien_configure():
    assert profile_queries({}) == DEFAULT_QUERIES
    assert profile_queries({"search_queries": []}) == DEFAULT_QUERIES
    assert profile_queries({"search_queries": ["  ", ""]}) == DEFAULT_QUERIES


def test_requetes_du_profil_prioritaires():
    profile = {"search_queries": ["test automation", " QA lead "]}
    assert profile_queries(profile) == ["test automation", "QA lead"]


def test_valeurs_non_texte_ignorees():
    profile = {"search_queries": ["QA", 42, None, {"x": 1}]}
    assert profile_queries(profile) == ["QA"]


def test_les_connecteurs_utilisent_les_requetes_du_profil():
    """Les deux connecteurs sans clé construisent leurs recherches depuis le
    profil. `recherches()` et `payloads()` sont des fonctions pures : plus
    besoin de bouchonner un client HTTP pour lire ce qui part."""
    from app.connectors.apec import ApecConnector
    from app.connectors.hellowork import HelloWorkConnector

    profil = {"search_queries": ["automatisation des tests", "QA santé"]}

    urls = [url for _, url in HelloWorkConnector.recherches(profil)]
    assert any("automatisation+des+tests" in u for u in urls)
    assert any("QA+sant" in u for u in urls)
    assert not any("test+manager" in u for u in urls)      # défauts non utilisés

    motscles = [p["motsCles"] for p in ApecConnector.payloads(profil)]
    assert "automatisation des tests" in motscles
    assert "QA santé" in motscles
    assert "test manager" not in motscles


# --- Budget de requêtes et mise à niveau des défauts --------------------------

def test_aucune_requete_du_profil_n_est_ignoree_en_silence():
    """Avant : HelloWork tronquait à 3 et l'APEC à 4 — la 5e requête du profil
    n'était envoyée nulle part, sans que rien ne le dise."""
    from app.connectors.apec import ApecConnector
    from app.connectors.base import REQUETES_MAX
    from app.connectors.freework import FreeWorkConnector
    from app.connectors.hellowork import HelloWorkConnector

    requetes = [f"requete {i}" for i in range(REQUETES_MAX)]
    profil = {"search_queries": requetes}

    apec = [p["motsCles"] for p in ApecConnector.payloads(profil)]
    hellowork = [libelle for libelle, _ in HelloWorkConnector.recherches(profil)]
    freework = [libelle for libelle, _ in FreeWorkConnector.recherches(profil)]
    for requete in requetes:
        assert requete in apec
        assert f"{requete} / Lyon" in hellowork
        assert f"{requete} / Auvergne-Rhône-Alpes" in freework


def test_au_dela_du_budget_les_requetes_en_trop_sont_coupees():
    from app.connectors.base import REQUETES_MAX, requetes_locales, requetes_teletravail

    profil = {"search_queries": [f"q{i}" for i in range(REQUETES_MAX + 2)]}
    assert requetes_locales(profil) == [f"q{i}" for i in range(REQUETES_MAX)]
    assert requetes_teletravail(profil) == ["q0", "q1"]


def test_les_defauts_tiennent_dans_le_budget_et_commencent_par_le_francais():
    from app.connectors.base import REQUETES_MAX

    assert len(DEFAULT_QUERIES) <= REQUETES_MAX
    assert DEFAULT_QUERIES[0] == "test manager"
    for attendue in ("responsable recette", "responsable qualification", "qualité logicielle", "assurance qualité"):
        assert attendue in DEFAULT_QUERIES


def test_le_seed_porte_les_memes_requetes_que_les_defauts():
    import json

    from app.config import SEED_DIR

    seed = json.loads((SEED_DIR / "profile_seed.json").read_text(encoding="utf-8"))
    assert seed["search_queries"] == DEFAULT_QUERIES


def test_un_profil_jamais_personnalise_recoit_les_nouvelles_requetes():
    from app.connectors.base import ANCIENNES_REQUETES_PAR_DEFAUT
    from app.models import Profile
    from app.services.seeding import mettre_a_niveau_requetes

    profil = Profile(id=1, search_queries=list(ANCIENNES_REQUETES_PAR_DEFAUT))
    assert mettre_a_niveau_requetes(profil) is True
    assert profil.search_queries == DEFAULT_QUERIES
    # Idempotent : un second passage ne touche plus à rien.
    assert mettre_a_niveau_requetes(profil) is False


def test_un_profil_personnalise_garde_ses_requetes():
    from app.connectors.base import ANCIENNES_REQUETES_PAR_DEFAUT
    from app.models import Profile
    from app.services.seeding import mettre_a_niveau_requetes

    for personnalise in (
        ANCIENNES_REQUETES_PAR_DEFAUT + ["test automation"],   # un ajout
        ANCIENNES_REQUETES_PAR_DEFAUT[:-1],                    # un retrait
        list(reversed(ANCIENNES_REQUETES_PAR_DEFAUT)),         # un réordonnancement
        [], None,
    ):
        profil = Profile(id=1, search_queries=personnalise)
        assert mettre_a_niveau_requetes(profil) is False
        assert profil.search_queries == personnalise


def test_la_mise_a_niveau_est_appliquee_au_demarrage():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.connectors.base import ANCIENNES_REQUETES_PAR_DEFAUT
    from app.database import Base
    from app.models import Profile
    from app.services.seeding import ensure_profile

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    db.add(Profile(id=1, cv_text="cv", search_queries=list(ANCIENNES_REQUETES_PAR_DEFAUT)))
    db.commit()
    ensure_profile(db)
    db.expire_all()
    assert db.get(Profile, 1).search_queries == DEFAULT_QUERIES
    db.close()


# --- Recalcul automatique quand le barème change ------------------------------

def _base_avec_offre(version):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database import Base
    from app.models import Offer, Profile

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    db.add(Profile(id=1, cv_text="cv", target_titles=["test manager"], location_keywords=["lyon"],
                   contracts=["CDI"], scoring_version=version))
    db.add(Offer(fingerprint="f", source="apec", source_id="1", title="Test Manager", company="ACME",
                 location="Lyon", contract_type="CDI", description="CDI", score=1.0, final_score=1.0,
                 ai_score=90.0, ai_reason="avis conservé", status="postulee"))
    db.commit()
    return db


def test_un_bareme_plus_recent_fait_recalculer_les_offres_au_demarrage():
    from app.models import Offer, Profile
    from app.services.scoring import SCORING_VERSION
    from app.services.seeding import ensure_profile

    db = _base_avec_offre(SCORING_VERSION - 1)
    ensure_profile(db)
    offre = db.query(Offer).one()
    assert offre.score > 50                                   # n'est plus le « 1.0 » périmé
    assert offre.ai_score == 90.0 and offre.ai_reason == "avis conservé"
    assert offre.status == "postulee"                         # jamais un statut
    assert db.get(Profile, 1).scoring_version == SCORING_VERSION


def test_un_bareme_a_jour_ne_recalcule_rien():
    from app.models import Offer
    from app.services.scoring import SCORING_VERSION
    from app.services.seeding import ensure_profile, mettre_a_niveau_scores

    db = _base_avec_offre(SCORING_VERSION)
    ensure_profile(db)
    assert db.query(Offer).one().score == 1.0
    from app.models import Profile
    assert mettre_a_niveau_scores(db, db.get(Profile, 1)) is None


def test_un_profil_cree_par_le_seed_part_a_la_version_courante(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.database import Base
    from app.services.scoring import SCORING_VERSION
    from app.services.seeding import ensure_profile

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    assert ensure_profile(db).scoring_version == SCORING_VERSION
