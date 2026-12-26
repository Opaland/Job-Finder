"""Tests de app.cli : la tâche planifiée doit signaler ses pannes, pas juste réussir en silence.

Avant correction : un échec d'envoi d'email ou un verrou de scan occupé (qu'il
s'agisse d'un chevauchement normal ou d'un verrou resté bloqué) sortaient tous
les deux en code 0 — invisibles pour le Planificateur de tâches Windows.
"""
from datetime import timedelta

import pytest

from app import cli
from app.models import ScanRun, local_now


def _scan_termine(db, il_y_a: timedelta) -> ScanRun:
    run = ScanRun(status="termine", finished_at=local_now() - il_y_a)
    db.add(run)
    db.commit()
    return run


def test_verrou_occupe_apres_un_scan_recent_est_juste_ignore(db, capsys):
    """Chevauchement normal (scan réussi il y a 2h) : pas une alerte."""
    _scan_termine(db, timedelta(hours=2))
    cli._signaler_scan_ignore(db, RuntimeError("Un scan est déjà en cours ailleurs"))
    assert "ignoré" in capsys.readouterr().out


def test_verrou_occupe_sans_scan_reussi_depuis_longtemps_est_une_erreur(db, capsys):
    """Aucun scan réussi depuis 5 jours : le verrou est probablement resté bloqué."""
    _scan_termine(db, timedelta(days=5))
    with pytest.raises(SystemExit) as exc:
        cli._signaler_scan_ignore(db, RuntimeError("Un scan est déjà en cours ailleurs"))
    assert exc.value.code == 1
    assert "bloqué" in capsys.readouterr().err


def test_verrou_occupe_sans_aucun_scan_jamais_reussi_est_une_erreur(db, capsys):
    """Aucune ligne ScanRun « terminé » du tout : même traitement, pas de crash sur None."""
    with pytest.raises(SystemExit) as exc:
        cli._signaler_scan_ignore(db, RuntimeError("Un scan est déjà en cours ailleurs"))
    assert exc.value.code == 1
    assert "jamais réussi" in capsys.readouterr().err


def test_email_non_envoye_avec_smtp_configure_echoue(db, monkeypatch, capsys):
    """Le scan réussit mais l'email échoue, SMTP pourtant configuré : code ≠ 0."""
    run = ScanRun(status="termine", new_count=3, error_count=0)
    digest = type("DigestFactice", (), {"date": "2026-10-08"})()

    monkeypatch.setattr(cli, "ensure_schema_avec_verrou", lambda engine: None)
    monkeypatch.setattr(cli, "run_full_scan", lambda db, trigger, send_email: (run, digest, False))
    monkeypatch.setattr(cli, "smtp_configured", lambda: True)
    monkeypatch.setattr(cli, "SessionLocal", lambda: db)
    monkeypatch.setattr(cli.sys, "argv", ["app.cli", "scan"])

    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    assert "email" in capsys.readouterr().err.lower()


def test_email_non_envoye_sans_smtp_configure_est_normal(db, monkeypatch, capsys):
    """SMTP non configuré (cas courant hors poste de Cédric) : pas d'échec pour autant."""
    run = ScanRun(status="termine", new_count=3, error_count=0)
    digest = type("DigestFactice", (), {"date": "2026-10-08"})()

    monkeypatch.setattr(cli, "ensure_schema_avec_verrou", lambda engine: None)
    monkeypatch.setattr(cli, "run_full_scan", lambda db, trigger, send_email: (run, digest, False))
    monkeypatch.setattr(cli, "smtp_configured", lambda: False)
    monkeypatch.setattr(cli, "SessionLocal", lambda: db)
    monkeypatch.setattr(cli.sys, "argv", ["app.cli", "scan"])

    cli.main()  # ne lève pas
    assert "email envoyé : False" in capsys.readouterr().out


# --- Rappel de la veille sans l'appli web (26/12) ---------------------------

def _cli_sur(db, monkeypatch, *argv):
    monkeypatch.setattr(cli, "ensure_schema_avec_verrou", lambda engine: None)
    monkeypatch.setattr(cli, "SessionLocal", lambda: db)
    monkeypatch.setattr(cli.sys, "argv", ["app.cli", *argv])


def test_commande_rappel_envoie_une_seule_fois(db, monkeypatch, capsys):
    appels = []
    _cli_sur(db, monkeypatch, "rappel")
    monkeypatch.setattr(cli, "envoyer_rappel_une_fois", lambda db: appels.append(1) or len(appels) == 1)

    cli.main()
    assert "Rappel de la veille : envoyé." in capsys.readouterr().out
    cli.main()
    assert "rien à envoyer" in capsys.readouterr().out
    assert len(appels) == 2


def test_le_scan_planifie_envoie_aussi_le_rappel(db, monkeypatch, capsys):
    """scan.bat tourne sans l'appli web : sans cela, le rappel de 18 h ne part jamais."""
    run = ScanRun(status="termine", new_count=0, error_count=0)
    digest = type("DigestFactice", (), {"date": "2026-12-26"})()
    appels = []
    _cli_sur(db, monkeypatch, "scan")
    monkeypatch.setattr(cli, "run_full_scan", lambda db, trigger, send_email: (run, digest, True))
    monkeypatch.setattr(cli, "envoyer_rappel_une_fois", lambda db: appels.append(1) or True)

    cli.main()
    assert appels == [1]
    assert "Rappel de la veille : envoyé." in capsys.readouterr().out


def test_le_rappel_part_meme_si_l_email_du_digest_a_echoue(db, monkeypatch, capsys):
    run = ScanRun(status="termine", new_count=0, error_count=0)
    digest = type("DigestFactice", (), {"date": "2026-12-26"})()
    appels = []
    _cli_sur(db, monkeypatch, "scan")
    monkeypatch.setattr(cli, "run_full_scan", lambda db, trigger, send_email: (run, digest, False))
    monkeypatch.setattr(cli, "smtp_configured", lambda: True)
    monkeypatch.setattr(cli, "envoyer_rappel_une_fois", lambda db: appels.append(1) or False)

    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1          # l'échec du digest reste signalé
    assert appels == [1]


def test_le_rappel_part_meme_si_le_scan_est_ignore(db, monkeypatch, capsys):
    _scan_termine(db, timedelta(hours=2))
    appels = []
    _cli_sur(db, monkeypatch, "scan")

    def scan_occupe(db, trigger, send_email):
        raise RuntimeError("Un scan est déjà en cours ailleurs")

    monkeypatch.setattr(cli, "run_full_scan", scan_occupe)
    monkeypatch.setattr(cli, "envoyer_rappel_une_fois", lambda db: appels.append(1) or False)
    cli.main()
    assert appels == [1]


def test_un_rappel_qui_plante_ne_fait_pas_echouer_le_scan(db, monkeypatch, capsys):
    run = ScanRun(status="termine", new_count=0, error_count=0)
    digest = type("DigestFactice", (), {"date": "2026-12-26"})()
    _cli_sur(db, monkeypatch, "scan")
    monkeypatch.setattr(cli, "run_full_scan", lambda db, trigger, send_email: (run, digest, True))

    def rappel_casse(db):
        raise ValueError("base illisible")

    monkeypatch.setattr(cli, "envoyer_rappel_une_fois", rappel_casse)
    cli.main()  # ne lève pas
    assert "Rappel de la veille impossible" in capsys.readouterr().err
