"""Commandes en ligne : scan et digest sans interface (pour le Planificateur de tâches Windows).

Usage :
    python -m app.cli scan       # scan complet + digest + email si configuré + rappel de la veille
    python -m app.cli digest     # (re)construit le digest du jour + email si configuré
    python -m app.cli rappel     # rappel des entretiens/actions de demain (jamais deux fois le même)
    python -m app.cli sources    # diagnostic : ce que chaque source renvoie vraiment
    python -m app.cli sources --brut   # + fige les réponses brutes dans data/diagnostic/
    python -m app.cli port 8000  # vérifie que le port est libre avant de démarrer (start.bat)
"""
import socket
import sys
from datetime import timedelta
from pathlib import Path

from .config import DATA_DIR
from .database import SessionLocal, engine, ensure_schema_avec_verrou
from .models import Profile, ScanRun, local_now
from .services.digest import build_digest, send_digest_email
from .services.emailer import smtp_configured
from .services.rappels import envoyer_rappel_une_fois
from .services.sauvegarde import etat_sauvegardes
from .services.scan import profile_to_dict, run_full_scan
from .services.seeding import ensure_profile
from .services.verrou import ScanDejaEnCours

# Un scan ignoré parce qu'un autre processus tient déjà le verrou est normal
# (chevauchement bref entre l'interface et la tâche planifiée) — mais si AUCUN
# scan n'a réussi depuis plus longtemps que ça, le verrou est probablement
# resté bloqué (processus planté sans libérer le fichier) et ça doit se voir.
VERROU_BLOQUE_DEPUIS = timedelta(hours=36)


def _signaler_scan_ignore(db, exc: Exception) -> None:
    dernier = (
        db.query(ScanRun)
        .filter(ScanRun.status == "termine")
        .order_by(ScanRun.finished_at.desc())
        .first()
    )
    silence = local_now() - dernier.finished_at if dernier else None
    if silence is None or silence > VERROU_BLOQUE_DEPUIS:
        depuis = "aucun scan n'a jamais réussi" if dernier is None else (
            f"le dernier scan réussi date du {dernier.finished_at:%d/%m/%Y %H:%M}"
        )
        print(
            f"ERREUR : scan ignoré ({exc}) et {depuis} — le verrou de scan "
            "(data/scan.lock) est probablement resté bloqué par un processus "
            "planté plutôt que par un scan en cours légitime.",
            file=sys.stderr,
        )
        sys.exit(1)
    print(f"Scan ignoré : {exc}")


def _rappel_de_la_veille(db) -> None:
    """Rappel des échéances de demain, sans jamais faire échouer la commande.

    L'appli web l'envoie à 18 h — mais seulement si elle tourne. La tâche
    planifiée du matin l'envoie donc aussi : Cédric est prévenu la veille dès
    07h25, et `envoyer_rappel_une_fois` garantit qu'il ne le reçoit pas une
    seconde fois à 18 h (sauf échéance ajoutée entre-temps).
    """
    try:
        envoye = envoyer_rappel_une_fois(db)
    except Exception as exc:  # noqa: BLE001 — un rappel raté ne doit pas masquer le résultat du scan
        print(f"Rappel de la veille impossible : {exc}", file=sys.stderr)
        return
    print("Rappel de la veille : envoyé." if envoye
          else "Rappel de la veille : rien à envoyer (rien demain, déjà envoyé, ou email non configuré).")


def _afficher_sauvegarde(db) -> None:
    """Trace de la sauvegarde du jour dans data/scan-quotidien.log.

    Un échec s'affiche mais ne change pas le code de sortie : le scan, lui, a
    réussi — l'alerte est dans l'onglet Sources & réglages et dans le journal.
    """
    etat = etat_sauvegardes(db)
    if etat["echec"]:
        print(f"ATTENTION : {etat['echec']}", file=sys.stderr)
    elif etat["derniere"]:
        print(f"Sauvegarde automatique : {etat['nombre']} conservée(s) dans {etat['dossier']} "
              f"(dernière : {etat['derniere'].replace('T', ' ')}).")


def port_libre(port: int, hote: str = "127.0.0.1") -> bool:
    """Peut-on écouter sur ce port ? (vrai essai d'écoute, refermé aussitôt)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as essai:
        try:
            essai.bind((hote, port))
        except OSError:
            return False
    return True


def _verifier_port(arguments: list[str]) -> None:
    """Sans ce contrôle, uvicorn s'arrête sur un « [Errno 10048] » en anglais
    que rien ne relie à sa cause la plus fréquente : l'appli tourne déjà."""
    try:
        port = int(arguments[0]) if arguments else 8000
    except ValueError:
        print(f"ERREUR : « {arguments[0]} » n'est pas un numéro de port.", file=sys.stderr)
        sys.exit(2)
    if port_libre(port):
        return
    print(
        f"ERREUR : le port {port} est déjà utilisé. Job Finder tourne probablement déjà "
        f"dans une autre fenêtre : ouvre simplement http://127.0.0.1:{port} dans ton "
        "navigateur. Sinon, ferme le programme qui occupe ce port, puis relance.",
        file=sys.stderr,
    )
    sys.exit(1)


def main():
    command = sys.argv[1] if len(sys.argv) > 1 else "scan"
    if command == "port":
        # Avant toute ouverture de la base : ce contrôle ne doit rien toucher.
        _verifier_port(sys.argv[2:])
        return
    ensure_schema_avec_verrou(engine)
    db = SessionLocal()
    try:
        ensure_profile(db)
        if command == "scan":
            try:
                try:
                    run, digest, sent = run_full_scan(db, trigger="quotidien", send_email=True)
                except ScanDejaEnCours as exc:
                    _signaler_scan_ignore(db, exc)
                    return
                print(f"Scan terminé : {run.new_count} nouvelle(s) offre(s), {run.error_count} erreur(s).")
                print(f"Digest du {digest.date} construit (email envoyé : {sent}).")
                _afficher_sauvegarde(db)
                if smtp_configured() and not sent:
                    print(
                        "ERREUR : l'email du digest n'a pas pu être envoyé alors que le SMTP "
                        "est configuré — voir les logs pour la cause exacte.",
                        file=sys.stderr,
                    )
                    sys.exit(1)
            finally:
                # Quel que soit le sort du scan (réussi, ignoré, email en échec) :
                # le rappel de la veille ne dépend pas de lui.
                _rappel_de_la_veille(db)
        elif command == "rappel":
            _rappel_de_la_veille(db)
        elif command == "sources":
            from .services.diagnostic import diagnostiquer, rapport_texte

            profil = profile_to_dict(db.get(Profile, 1))
            # Un dossier horodaté par exécution : deux diagnostics successifs ne
            # mélangent pas leurs captures.
            dossier = (
                Path(DATA_DIR) / "diagnostic" / local_now().strftime("%Y-%m-%d_%H%M%S")
                if "--brut" in sys.argv else None
            )
            print("Diagnostic des sources — interrogation en cours…\n")
            print(rapport_texte(diagnostiquer(profil, capture=dossier)))
            if dossier:
                print(f"\nRéponses brutes enregistrées dans {dossier}")
        elif command == "digest":
            digest = build_digest(db)
            sent = send_digest_email(db, digest)
            print(f"Digest du {digest.date} construit (email envoyé : {sent}).")
        else:
            print(__doc__)
            sys.exit(1)
    finally:
        db.close()


if __name__ == "__main__":
    main()
