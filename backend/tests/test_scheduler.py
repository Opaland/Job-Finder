"""Scan quotidien automatique (scheduler.py) : aucun test ne couvrait jusqu'ici
le pont entre le réglage `scan_hour` du profil et le cron réel, ni la
reprogrammation après changement de l'heure — une panne ici est totalement
silencieuse (le scan ne se déclenche jamais, ou à la mauvaise heure, sans
aucune erreur visible avant plusieurs jours sans digest)."""
import pytest

from app.services import scheduler


def test_parse_hour_valide():
    assert scheduler._parse_hour("07:30") == (7, 30)
    assert scheduler._parse_hour("23:59") == (23, 59)
    assert scheduler._parse_hour("00:00") == (0, 0)


@pytest.mark.parametrize("valeur", [
    "pas une heure", "25:00", "10:60", "-1:30", "730", "", "7:30:00", None,
])
def test_parse_hour_retombe_sur_le_defaut_si_invalide(valeur):
    assert scheduler._parse_hour(valeur) == (7, 30)


@pytest.fixture()
def scheduler_arrete():
    """Garantit qu'aucun scheduler réel ne reste démarré entre les tests."""
    yield
    scheduler.stop_scheduler()


def test_start_scheduler_programme_le_job_a_lheure_du_profil(db, monkeypatch, scheduler_arrete):
    from app.models import Profile

    profil = db.get(Profile, 1)
    profil.scan_hour = "09:15"
    db.commit()
    monkeypatch.setattr(scheduler, "SessionLocal", lambda: db)
    # SessionLocal() est appelé puis .close() : la fixture `db` reste utilisable
    # après dans ce test (session SQLite en mémoire-sur-fichier, pas un mock).
    monkeypatch.setattr(db, "close", lambda: None)

    scheduler.start_scheduler()

    job = scheduler._scheduler.get_job(scheduler.JOB_ID)
    assert (job.trigger.fields[5].expressions[0].first, job.trigger.fields[6].expressions[0].first) == (9, 15)


def test_reschedule_change_bien_lheure_du_job(db, monkeypatch, scheduler_arrete):
    monkeypatch.setattr(scheduler, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    scheduler.start_scheduler()

    scheduler.reschedule("18:45")

    job = scheduler._scheduler.get_job(scheduler.JOB_ID)
    assert (job.trigger.fields[5].expressions[0].first, job.trigger.fields[6].expressions[0].first) == (18, 45)


def test_reschedule_sans_scheduler_demarre_ne_leve_pas():
    scheduler._scheduler = None
    scheduler.reschedule("09:00")  # ne doit rien lever (appli pas encore démarrée)


def test_next_run_time_absent_sans_scheduler():
    scheduler._scheduler = None
    assert scheduler.next_run_time() is None


def test_next_run_time_present_apres_demarrage(db, monkeypatch, scheduler_arrete):
    monkeypatch.setattr(scheduler, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    scheduler.start_scheduler()

    assert scheduler.next_run_time() is not None


def test_stop_scheduler_efface_letat():
    scheduler._scheduler = None
    scheduler.stop_scheduler()  # idempotent, même sans scheduler démarré
    assert scheduler._scheduler is None
