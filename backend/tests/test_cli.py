"""Tests de app.cli : la tâche planifiée doit signaler ses pannes, pas juste réussir en silence.

Avant correction : un échec d'envoi d'email ou un verrou de scan occupé (qu'il
s'agisse d'un chevauchement normal ou d'un verrou resté bloqué) sortaient tous
les deux en code 0 — invisibles pour le Planificateur de tâches Windows.
"""
from datetime import timedelta

import pytest

from app.services.verrou import ScanDejaEnCours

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
        raise ScanDejaEnCours("Un scan est déjà en cours ailleurs")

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


# --- Sauvegarde automatique : trace dans le journal de la tâche planifiée --------

def _scan_factice(monkeypatch):
    run = ScanRun(status="termine", new_count=3, error_count=0)
    digest = type("DigestFactice", (), {"date": "2026-10-08"})()
    monkeypatch.setattr(cli, "run_full_scan", lambda db, trigger, send_email: (run, digest, False))
    monkeypatch.setattr(cli, "smtp_configured", lambda: False)
    monkeypatch.setattr(cli, "ensure_schema_avec_verrou", lambda engine: None)
    monkeypatch.setattr(cli, "ensure_profile", lambda db: None)
    monkeypatch.setattr("sys.argv", ["cli", "scan"])


def test_le_scan_cli_trace_la_sauvegarde_du_jour(db, monkeypatch, capsys):
    from app.services.sauvegarde import sauvegarde_automatique

    sauvegarde_automatique(db)
    _scan_factice(monkeypatch)
    monkeypatch.setattr(cli, "SessionLocal", lambda: db)
    cli.main()
    sortie = capsys.readouterr()
    assert "Sauvegarde automatique : 1 conservée(s)" in sortie.out
    assert sortie.err == ""


def test_une_sauvegarde_en_echec_s_affiche_sans_faire_echouer_le_scan(db, monkeypatch, capsys):
    import app.services.sauvegarde as sauvegarde_module

    monkeypatch.setattr(sauvegarde_module, "creer_sauvegarde",
                        lambda chemin: (_ for _ in ()).throw(OSError("disque plein")))
    sauvegarde_module.sauvegarde_automatique(db)
    _scan_factice(monkeypatch)
    monkeypatch.setattr(cli, "SessionLocal", lambda: db)
    cli.main()  # pas de SystemExit : le scan a réussi
    sortie = capsys.readouterr()
    assert "ATTENTION : Sauvegarde automatique en échec" in sortie.err and "disque plein" in sortie.err


# --- Port déjà pris au démarrage (start.bat) --------------------------------------

def test_port_occupe_donne_un_message_francais_et_un_code_d_erreur(monkeypatch, capsys):
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupant:
        occupant.bind(("127.0.0.1", 0))
        occupant.listen(1)
        port = occupant.getsockname()[1]
        assert cli.port_libre(port) is False
        monkeypatch.setattr("sys.argv", ["cli", "port", str(port)])
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 1
        erreur = capsys.readouterr().err
        assert f"le port {port} est déjà utilisé" in erreur and f"http://127.0.0.1:{port}" in erreur
    # Libéré : le même contrôle passe, sans rien afficher ni toucher à la base.
    assert cli.port_libre(port) is True
    monkeypatch.setattr(cli, "ensure_schema_avec_verrou",
                        lambda engine: (_ for _ in ()).throw(AssertionError("la base ne doit pas être ouverte")))
    cli.main()
    assert capsys.readouterr().err == ""


def test_port_invalide_est_refuse_proprement(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["cli", "port", "huit-mille"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    assert "numéro de port" in capsys.readouterr().err


def test_une_vraie_erreur_n_est_plus_rapportee_comme_un_scan_ignore(db, monkeypatch, capsys):
    """Seul « un autre scan tourne » vaut scan ignoré (code 0). Toute autre
    RuntimeError était avalée de la même façon : ni digest, ni email, ni alerte."""
    _scan_termine(db, timedelta(hours=2))
    appels = []
    _cli_sur(db, monkeypatch, "scan")

    def scan_casse(db, trigger, send_email):
        raise RuntimeError("panne réelle")

    monkeypatch.setattr(cli, "run_full_scan", scan_casse)
    monkeypatch.setattr(cli, "envoyer_rappel_une_fois", lambda db: appels.append(1) or False)
    with pytest.raises(RuntimeError, match="panne réelle"):
        cli.main()
    assert "Scan ignoré" not in capsys.readouterr().out
    assert appels == [1]          # le rappel de la veille part quand même
