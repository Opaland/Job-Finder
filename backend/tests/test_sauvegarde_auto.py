"""Sauvegarde automatique quotidienne : rotation, intégrité, une par jour, jamais bloquante (issue #76)."""
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import app.services.sauvegarde as sauvegarde_module
import app.services.scan as scan_module
from app.config import DATA_DIR, ROOT_DIR, settings
from app.connectors.base import ConnectorResult, RawOffer
from app.models import ActivityLog, Offer
from app.services.sauvegarde import (
    PREFIXE_ECHEC,
    SauvegardeInvalide,
    dossier_sauvegardes,
    etat_sauvegardes,
    horodatage_du_nom,
    sauvegarde_automatique,
    sauvegardes_a_garder,
    sauvegardes_automatiques,
    verifier_integrite,
)

LUNDI = datetime(2026, 11, 2, 7, 31, 5)  # un lundi : début de semaine ISO


def _jours(n, depart=LUNDI):
    """n horodatages quotidiens consécutifs, du plus récent (depart) au plus ancien."""
    return [depart - timedelta(days=i) for i in range(n)]


@pytest.fixture()
def dossier(tmp_path, monkeypatch):
    # Deux niveaux à créer : un dossier synchronisé tout neuf n'existe pas encore.
    chemin = tmp_path / "disque-externe" / "mes-sauvegardes"
    monkeypatch.setattr(settings, "backup_dir", str(chemin))
    return chemin


def _journal(db):
    return [m for (m,) in db.query(ActivityLog.message)
            .filter(ActivityLog.kind == "sauvegarde").order_by(ActivityLog.id)]


# --- Rotation (fonction pure) -------------------------------------------------

def test_rotation_liste_vide():
    assert sauvegardes_a_garder([]) == set()


def test_rotation_garde_tout_jusqu_a_sept_quotidiennes():
    jours = _jours(7)
    assert sauvegardes_a_garder(jours) == set(jours)


def test_rotation_huitieme_jour_la_plus_ancienne_ne_survit_que_si_elle_represente_sa_semaine():
    # Depuis un lundi : J (semaine A), J-1…J-7 (semaine B, dimanche → lundi),
    # J-8 (semaine C). Les 7 quotidiennes couvrent J…J-6 ; J-7 (lundi de la
    # semaine B) n'est pas la plus récente de sa semaine : supprimée. J-8 est
    # seule dans la sienne : gardée comme hebdomadaire.
    jours = _jours(9)
    gardees = sauvegardes_a_garder(jours)
    assert jours[7] not in gardees
    assert jours[8] in gardees
    assert gardees == set(jours[:7]) | {jours[8]}


def test_rotation_borne_exacte_du_nombre_de_quotidiennes():
    jours = _jours(30)
    assert set(jours[:3]) <= sauvegardes_a_garder(jours, quotidiennes=3, semaines=0)
    assert sauvegardes_a_garder(jours, quotidiennes=3, semaines=0) == set(jours[:3])
    assert sauvegardes_a_garder(jours, quotidiennes=0, semaines=0) == set()


def test_rotation_une_par_semaine_sur_huit_semaines_pas_neuf():
    # 100 jours de sauvegardes quotidiennes depuis un lundi.
    jours = _jours(100)
    gardees = sauvegardes_a_garder(jours)
    hebdomadaires = sorted(gardees - set(jours[:7]), reverse=True)
    # Semaine 1 = le lundi de départ (déjà dans les quotidiennes), semaine 2 =
    # son dimanche J-1 (idem) ; restent les dimanches des semaines 3 à 8.
    assert hebdomadaires == [LUNDI - timedelta(days=1 + 7 * k) for k in range(1, 7)]
    assert len(gardees) == 13
    # La 8e semaine (dimanche J-43) est gardée, la 9e (dimanche J-50) ne l'est plus.
    assert LUNDI - timedelta(days=43) in gardees
    assert LUNDI - timedelta(days=50) not in gardees


def test_rotation_garde_la_plus_recente_de_chaque_semaine():
    samedi, mercredi = datetime(2026, 10, 24, 7, 30), datetime(2026, 10, 21, 7, 30)
    gardees = sauvegardes_a_garder([LUNDI, samedi, mercredi], quotidiennes=1, semaines=8)
    assert gardees == {LUNDI, samedi}


def test_rotation_semaines_comptees_parmi_celles_qui_ont_une_sauvegarde():
    # PC éteint trois mois : les anciennes hebdomadaires ne disparaissent pas
    # au premier scan du retour.
    anciennes = [LUNDI - timedelta(days=90 + 7 * k) for k in range(3)]
    gardees = sauvegardes_a_garder([LUNDI, *anciennes], quotidiennes=1)
    assert gardees == {LUNDI, *anciennes}


def test_rotation_meme_numero_de_semaine_de_deux_annees_differentes():
    s1_2026, s1_2025 = datetime(2026, 1, 1, 7, 0), datetime(2025, 1, 1, 7, 0)
    assert sauvegardes_a_garder([s1_2026, s1_2025], quotidiennes=0) == {s1_2026, s1_2025}


def test_rotation_doublons_d_horodatage_comptes_une_fois():
    jours = _jours(8)
    assert sauvegardes_a_garder(jours + jours, semaines=0) == set(jours[:7])


# --- Motif de nom strict -------------------------------------------------------

@pytest.mark.parametrize("nom", [
    "avant_restauration_2026-11-02_073105.db",
    "jobfinder_sauvegarde_2026-11-02_0731.db",
    "jobfinder_auto_2026-11-02_073105.db.partiel",
    "jobfinder_auto_2026-11-02_073105.db.bak",
    "copie de jobfinder_auto_2026-11-02_073105.db",
    "jobfinder_auto_2026-13-45_073105.db",
    "jobfinder_auto_2026-11-02.db",
    "jobfinder.db",
])
def test_seuls_les_fichiers_du_mecanisme_sont_reconnus(nom):
    assert horodatage_du_nom(nom) is None


def test_horodatage_lu_dans_le_nom():
    assert horodatage_du_nom("jobfinder_auto_2026-11-02_073105.db") == LUNDI


def test_liste_triee_de_la_plus_recente_a_la_plus_ancienne_et_dossier_absent(tmp_path):
    assert sauvegardes_automatiques(tmp_path / "absent") == []
    for h in (LUNDI - timedelta(days=2), LUNDI, LUNDI - timedelta(days=1)):
        (tmp_path / f"jobfinder_auto_{h:%Y-%m-%d_%H%M%S}.db").write_bytes(b"x")
    (tmp_path / "jobfinder_auto_2026-11-01_073105.db.d").mkdir()
    (tmp_path / "jobfinder_auto_2026-10-01_073105.db").mkdir()  # un dossier n'est pas une sauvegarde
    assert [h for h, _ in sauvegardes_automatiques(tmp_path)] == _jours(3)


# --- Dossier -------------------------------------------------------------------

def test_dossier_par_defaut_relatif_et_absolu(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "backup_dir", "")
    assert dossier_sauvegardes() == DATA_DIR / "sauvegardes"
    monkeypatch.setattr(settings, "backup_dir", "  ")
    assert dossier_sauvegardes() == DATA_DIR / "sauvegardes"
    monkeypatch.setattr(settings, "backup_dir", "ailleurs/copies")
    assert dossier_sauvegardes() == ROOT_DIR / "ailleurs" / "copies"
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "abs"))
    assert dossier_sauvegardes() == tmp_path / "abs"


# --- Intégrité -----------------------------------------------------------------

def test_integrite_base_saine_renvoie_le_nombre_d_offres(db, dossier):
    db.add(Offer(fingerprint="fp1", source="fake", source_id="1", title="Test Manager"))
    db.commit()
    assert verifier_integrite(Path(db.get_bind().url.database)) == 1


def test_integrite_refuse_un_fichier_qui_n_est_pas_une_base(tmp_path):
    faux = tmp_path / "faux.db"
    faux.write_bytes(b"pas une base sqlite du tout" * 200)
    with pytest.raises(SauvegardeInvalide, match="illisible"):
        verifier_integrite(faux)


def test_integrite_refuse_une_base_sans_table_offers(tmp_path):
    vide = tmp_path / "vide.db"
    sqlite3.connect(vide).close()
    with pytest.raises(SauvegardeInvalide, match="illisible"):
        verifier_integrite(vide)


def test_integrite_refuse_une_base_aux_pages_corrompues(db, tmp_path):
    for i in range(400):
        db.add(Offer(fingerprint=f"fp{i}", source="fake", source_id=str(i),
                     title=f"Offre {i}", description="x" * 2000))
    db.commit()
    contenu = bytearray(Path(db.get_bind().url.database).read_bytes())
    # Écrase des pages entières au milieu du fichier (l'en-tête reste valide).
    milieu = len(contenu) // 2 // 4096 * 4096
    contenu[milieu:milieu + 4096 * 20] = b"\xff" * (4096 * 20)
    abimee = tmp_path / "abimee.db"
    abimee.write_bytes(bytes(contenu))
    with pytest.raises(SauvegardeInvalide):
        verifier_integrite(abimee)


def test_integrite_refuse_un_index_incoherent_et_dit_lequel(tmp_path):
    """Base lisible mais incohérente : seul `PRAGMA integrity_check` la démasque."""
    chemin = tmp_path / "incoherente.db"
    con = sqlite3.connect(chemin)
    con.execute("CREATE TABLE offers (id INTEGER PRIMARY KEY, a TEXT, b TEXT)")
    con.execute("CREATE INDEX idx_a ON offers(a)")
    con.executemany("INSERT INTO offers (a, b) VALUES (?, ?)", [(f"a{i}", f"b{i}") for i in range(5)])
    con.commit()
    # L'index dit désormais porter sur `b` alors que ses pages contiennent `a`.
    con.execute("PRAGMA writable_schema=ON")
    con.execute("UPDATE sqlite_master SET sql = 'CREATE INDEX idx_a ON offers(b)' WHERE name = 'idx_a'")
    con.commit()
    con.close()
    with pytest.raises(SauvegardeInvalide, match="corrompue.*idx_a") as exc:
        verifier_integrite(chemin)
    assert " ; " in str(exc.value)  # plusieurs anomalies, toutes citées


# --- sauvegarde_automatique ------------------------------------------------------

def test_cree_une_sauvegarde_restaurable_et_la_journalise(db, dossier):
    db.add(Offer(fingerprint="fp1", source="fake", source_id="1", title="Test Manager"))
    db.commit()
    resultat = sauvegarde_automatique(db, maintenant=LUNDI)
    assert resultat == {"etat": "creee", "fichier": "jobfinder_auto_2026-11-02_073105.db",
                        "offres": 1, "conservees": 1}
    fichier = dossier / resultat["fichier"]
    con = sqlite3.connect(fichier)
    assert con.execute("SELECT title FROM offers").fetchall() == [("Test Manager",)]
    con.close()
    assert [f.name for f in dossier.iterdir()] == [resultat["fichier"]]  # aucun .partiel oublié
    (message,) = _journal(db)
    assert message.startswith("Sauvegarde automatique créée : jobfinder_auto_2026-11-02_073105.db")
    assert "1 offres" in message and "1 conservée(s)" in message
    assert not message.startswith(PREFIXE_ECHEC)


def test_au_plus_une_sauvegarde_par_jour(db, dossier):
    assert sauvegarde_automatique(db, maintenant=LUNDI)["etat"] == "creee"
    assert sauvegarde_automatique(db, maintenant=LUNDI + timedelta(hours=9)) == {"etat": "deja_faite"}
    assert len(list(dossier.iterdir())) == 1
    assert len(_journal(db)) == 1  # le second passage ne bruite pas le journal
    # Le lendemain, même à l'heure près, une nouvelle est faite.
    assert sauvegarde_automatique(db, maintenant=LUNDI + timedelta(days=1))["etat"] == "creee"
    assert len(list(dossier.iterdir())) == 2


def test_la_rotation_ne_touche_qu_aux_fichiers_du_mecanisme(db, dossier):
    dossier.mkdir(parents=True)
    for h in _jours(40, depart=LUNDI - timedelta(days=1)):
        (dossier / f"jobfinder_auto_{h:%Y-%m-%d_%H%M%S}.db").write_bytes(b"ancienne")
    etrangers = [
        "avant_restauration_2025-01-01_120000.db",
        "jobfinder_sauvegarde_2025-01-01_1200.db",
        "jobfinder_auto_2025-01-01_120000.db.bak",
        "notes.txt",
    ]
    for nom in etrangers:
        (dossier / nom).write_bytes(b"a ne jamais supprimer")

    resultat = sauvegarde_automatique(db, maintenant=LUNDI)

    restants = {f.name for f in dossier.iterdir()}
    assert set(etrangers) <= restants
    automatiques = [h for h, _ in sauvegardes_automatiques(dossier)]
    assert set(automatiques) == sauvegardes_a_garder(_jours(41))
    assert resultat["conservees"] == len(automatiques) == len(restants) - len(etrangers)
    assert len(automatiques) < 41


def test_un_fichier_impossible_a_supprimer_ne_fait_pas_echouer_la_sauvegarde(db, dossier, monkeypatch):
    dossier.mkdir(parents=True)
    for h in _jours(20, depart=LUNDI - timedelta(days=1)):
        (dossier / f"jobfinder_auto_{h:%Y-%m-%d_%H%M%S}.db").write_bytes(b"ancienne")
    # J-9 : un samedi, ni dans les 7 quotidiennes ni la plus récente de sa semaine.
    verrouille = f"jobfinder_auto_{LUNDI - timedelta(days=9):%Y-%m-%d_%H%M%S}.db"
    vrai_unlink = Path.unlink

    def unlink(self, *args, **kwargs):
        if self.name == verrouille:
            raise PermissionError(13, "fichier utilisé par un autre processus")
        return vrai_unlink(self, *args, **kwargs)

    with monkeypatch.context() as contexte:
        contexte.setattr(Path, "unlink", unlink)
        resultat = sauvegarde_automatique(db, maintenant=LUNDI)

    assert resultat["etat"] == "creee"
    attendues = sauvegardes_a_garder(_jours(21))
    presentes = {h for h, _ in sauvegardes_automatiques(dossier)}
    assert presentes == attendues | {LUNDI - timedelta(days=9)}
    assert resultat["conservees"] == len(attendues) + 1


def test_une_copie_corrompue_ne_chasse_aucune_bonne_sauvegarde(db, dossier, monkeypatch):
    dossier.mkdir(parents=True)
    anciennes = _jours(12, depart=LUNDI - timedelta(days=1))
    for h in anciennes:
        (dossier / f"jobfinder_auto_{h:%Y-%m-%d_%H%M%S}.db").write_bytes(b"bonne")
    monkeypatch.setattr(sauvegarde_module, "creer_sauvegarde", lambda chemin: b"SQLite format 3\x00" + b"\x00" * 50)

    resultat = sauvegarde_automatique(db, maintenant=LUNDI)

    assert resultat["etat"] == "echec"
    # Rien de supprimé (la rotation n'a pas tourné), rien d'ajouté, pas de .partiel.
    assert sorted(h for h, _ in sauvegardes_automatiques(dossier)) == sorted(anciennes)
    assert len(list(dossier.iterdir())) == 12
    (message,) = _journal(db)
    assert message.startswith(PREFIXE_ECHEC)
    assert "mes-sauvegardes" in message


def test_dossier_inutilisable_ne_leve_pas_et_se_voit(db, dossier):
    dossier.parent.mkdir()
    dossier.write_text("un fichier à la place du dossier")
    resultat = sauvegarde_automatique(db, maintenant=LUNDI)
    assert resultat["etat"] == "echec"
    assert resultat["erreur"].startswith(PREFIXE_ECHEC)
    assert _journal(db) == [resultat["erreur"]]


def test_base_introuvable_ne_cree_pas_de_sauvegarde_vide(db, dossier, monkeypatch):
    monkeypatch.setattr(sauvegarde_module, "_chemin_de_la_base", lambda session: Path(dossier / "absente.db"))
    resultat = sauvegarde_automatique(db, maintenant=LUNDI)
    assert resultat["etat"] == "echec" and "base introuvable" in resultat["erreur"]
    assert sauvegardes_automatiques(dossier) == []
    assert not (dossier / "absente.db").exists()
    monkeypatch.setattr(sauvegarde_module, "_chemin_de_la_base", lambda session: None)
    assert "base introuvable" in sauvegarde_automatique(db, maintenant=LUNDI)["erreur"]


def test_base_en_memoire_n_a_pas_de_fichier():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    with Session(bind=create_engine("sqlite://")) as session:
        assert sauvegarde_module._chemin_de_la_base(session) is None
    with Session(bind=create_engine("sqlite:///:memory:")) as session:
        assert sauvegarde_module._chemin_de_la_base(session) is None


# --- Branchement dans le scan ----------------------------------------------------

class _Source:
    name, label, needs_key = "fake", "Fake", False

    def is_configured(self):
        return True

    def fetch(self, profile):
        return ConnectorResult(offers=[RawOffer(source="fake", source_id="1", title="Test Manager", company="ACME")])


@pytest.fixture()
def scan_pret(monkeypatch):
    monkeypatch.setattr(scan_module, "cli_available", lambda: False)
    monkeypatch.setattr(scan_module, "ALL_CONNECTORS", [_Source()])


@pytest.mark.parametrize("trigger", ["quotidien", "manuel"])
def test_un_scan_complet_reussi_produit_la_sauvegarde_du_jour(db, dossier, scan_pret, trigger):
    scan_module.run_full_scan(db, trigger=trigger, send_email=False)
    (unique,) = sauvegardes_automatiques(dossier)
    # La sauvegarde est prise APRÈS le scan : elle contient l'offre du jour.
    assert verifier_integrite(unique[1]) == 1
    scan_module.run_full_scan(db, trigger=trigger, send_email=False)
    assert len(sauvegardes_automatiques(dossier)) == 1


def test_le_scan_reussit_meme_si_la_sauvegarde_echoue(db, dossier, scan_pret, monkeypatch):
    def disque_plein(chemin):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(sauvegarde_module, "creer_sauvegarde", disque_plein)
    run, digest, envoye = scan_module.run_full_scan(db, trigger="quotidien", send_email=False)
    assert run.status == "termine" and run.new_count == 1
    assert digest is not None and envoye is False
    (message,) = _journal(db)
    assert message.startswith(PREFIXE_ECHEC) and "No space left" in message


def test_un_scan_en_erreur_ne_declenche_pas_de_sauvegarde(db, dossier, scan_pret, monkeypatch):
    def scan_casse(session, trigger):
        raise ValueError("scan cassé")

    monkeypatch.setattr(scan_module, "run_scan", scan_casse)
    with pytest.raises(ValueError):
        scan_module.run_full_scan(db, trigger="quotidien", send_email=False)
    assert not dossier.exists()


# --- État affiché ----------------------------------------------------------------

def test_etat_sans_aucune_sauvegarde_n_alerte_pas(db, dossier):
    etat = etat_sauvegardes(db, maintenant=LUNDI)
    assert etat == {"dossier": str(dossier), "meme_disque": False, "nombre": 0,
                    "derniere": None, "perimee": False, "echec": None, "alerte": False}


def test_etat_apres_une_sauvegarde(db, dossier):
    sauvegarde_automatique(db, maintenant=LUNDI - timedelta(days=1))
    sauvegarde_automatique(db, maintenant=LUNDI)
    etat = etat_sauvegardes(db, maintenant=LUNDI + timedelta(hours=1))
    assert etat["nombre"] == 2
    assert etat["derniere"] == "2026-11-02T07:31:05"
    assert etat["alerte"] is False and etat["perimee"] is False and etat["echec"] is None


def test_etat_alerte_au_dela_de_trois_jours_pas_a_trois_jours_pile(db, dossier):
    sauvegarde_automatique(db, maintenant=LUNDI)
    pile = etat_sauvegardes(db, maintenant=LUNDI + timedelta(days=3))
    assert pile["perimee"] is False and pile["alerte"] is False
    apres = etat_sauvegardes(db, maintenant=LUNDI + timedelta(days=3, seconds=1))
    assert apres["perimee"] is True and apres["alerte"] is True and apres["echec"] is None


def test_etat_alerte_si_la_derniere_tentative_a_echoue_puis_se_leve(db, dossier, monkeypatch):
    sauvegarde_automatique(db, maintenant=LUNDI)
    vraie = sauvegarde_module.creer_sauvegarde
    monkeypatch.setattr(sauvegarde_module, "creer_sauvegarde",
                        lambda chemin: (_ for _ in ()).throw(OSError("disque débranché")))
    sauvegarde_automatique(db, maintenant=LUNDI + timedelta(days=1))
    etat = etat_sauvegardes(db, maintenant=LUNDI + timedelta(days=1, hours=1))
    assert etat["alerte"] is True and etat["perimee"] is False
    assert etat["echec"].startswith(PREFIXE_ECHEC) and "disque débranché" in etat["echec"]
    assert etat["nombre"] == 1  # la bonne d'hier est toujours là

    monkeypatch.setattr(sauvegarde_module, "creer_sauvegarde", vraie)
    assert sauvegarde_automatique(db, maintenant=LUNDI + timedelta(days=2))["etat"] == "creee"
    etat = etat_sauvegardes(db, maintenant=LUNDI + timedelta(days=2, hours=1))
    assert etat["echec"] is None and etat["alerte"] is False


def test_etat_dossier_affiche_relatif_au_projet_et_meme_disque(db, monkeypatch):
    monkeypatch.setattr(settings, "backup_dir", "")
    etat = etat_sauvegardes(db, maintenant=LUNDI)
    assert etat["dossier"] == "data/sauvegardes" and etat["meme_disque"] is True
    monkeypatch.setattr(settings, "backup_dir", str(DATA_DIR))
    assert etat_sauvegardes(db, maintenant=LUNDI)["meme_disque"] is True


def test_api_sources_expose_l_etat_des_sauvegardes(client, db, dossier):
    sauvegarde_automatique(db)
    etat = client.get("/api/sources").json()["sauvegardes"]
    assert etat["nombre"] == 1 and etat["alerte"] is False and etat["derniere"]
    assert set(etat) == {"dossier", "meme_disque", "nombre", "derniere", "perimee", "echec", "alerte"}
