"""Scan quotidien automatique (APScheduler), à l'heure choisie dans le profil.

Le scan tourne tant que l'application est lancée. Pour un scan sans interface,
`python -m app.cli scan` peut aussi être planifié via le Planificateur de
tâches Windows (voir README).
"""
from __future__ import annotations

import logging
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from ..config import settings
from ..database import SessionLocal
from ..models import Profile
from .verrou import ScanDejaEnCours

logger = logging.getLogger("jobfinder.scheduler")

_scheduler: BackgroundScheduler | None = None
JOB_ID = "scan_quotidien"
JOB_RAPPEL = "rappel_veille"
# Heure d'envoi du rappel de la veille (fin de journée, pour préparer demain).
HEURE_RAPPEL = (18, 0)


def _daily_job():
    from .emailer import smtp_configured
    from .journal import log_event
    from .scan import run_full_scan

    db = SessionLocal()
    try:
        logger.info("Scan quotidien : démarrage")
        _, _, sent = run_full_scan(db, trigger="quotidien", send_email=True)
        logger.info("Scan quotidien terminé (email envoyé : %s)", sent)
        if smtp_configured() and not sent:
            # L'appli reste ouverte : pas de code de sortie qu'un Planificateur
            # verrait, donc le journal (onglet Activité) est le seul endroit où
            # ça peut se voir — sans lui, l'absence d'email passe pour « rien de
            # nouveau aujourd'hui » plutôt que pour une panne d'envoi.
            log_event(db, "scan", "Scan quotidien terminé, mais l'email du digest n'a pas pu être envoyé.")
    except ScanDejaEnCours as exc:
        logger.warning("Scan quotidien ignoré : %s", exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Scan quotidien en erreur")
        log_event(db, "scan", f"Scan quotidien en erreur : {exc}")
    finally:
        db.close()


def _rappel_job():
    from .rappels import envoyer_rappel_une_fois

    db = SessionLocal()
    try:
        # « Une fois » : le scan planifié du matin (CLI) a pu l'envoyer déjà.
        envoye = envoyer_rappel_une_fois(db)
        logger.info("Rappel de la veille : %s", "envoyé" if envoye else "rien à envoyer")
    except Exception:  # noqa: BLE001
        logger.exception("Rappel de la veille en erreur")
    finally:
        db.close()


def _parse_hour(value: str) -> tuple[int, int]:
    try:
        hour_s, minute_s = value.strip().split(":")
        hour, minute = int(hour_s), int(minute_s)
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except (ValueError, AttributeError):
        pass
    return 7, 30


def start_scheduler():
    global _scheduler
    db = SessionLocal()
    try:
        profile = db.get(Profile, 1)
        scan_hour = profile.scan_hour if profile else settings.scan_hour
    finally:
        db.close()

    hour, minute = _parse_hour(scan_hour or settings.scan_hour)
    _scheduler = BackgroundScheduler(timezone=ZoneInfo(settings.timezone))
    _scheduler.add_job(
        _daily_job,
        CronTrigger(hour=hour, minute=minute),
        id=JOB_ID,
        replace_existing=True,
    )
    _scheduler.add_job(
        _rappel_job,
        CronTrigger(hour=HEURE_RAPPEL[0], minute=HEURE_RAPPEL[1]),
        id=JOB_RAPPEL,
        replace_existing=True,
    )
    _scheduler.start()
    logger.info("Scan quotidien programmé à %02d:%02d (%s)", hour, minute, settings.timezone)
    logger.info("Rappel de la veille programmé à %02d:%02d", *HEURE_RAPPEL)


def reschedule(scan_hour: str):
    """Reprogramme le scan quotidien (après changement de l'heure dans le profil)."""
    if _scheduler is None:
        return
    hour, minute = _parse_hour(scan_hour)
    _scheduler.add_job(
        _daily_job,
        CronTrigger(hour=hour, minute=minute),
        id=JOB_ID,
        replace_existing=True,
    )
    logger.info("Scan quotidien reprogrammé à %02d:%02d", hour, minute)


def next_run_time() -> str | None:
    if _scheduler is None:
        return None
    job = _scheduler.get_job(JOB_ID)
    if job and job.next_run_time:
        return job.next_run_time.isoformat()
    return None


def stop_scheduler():
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
