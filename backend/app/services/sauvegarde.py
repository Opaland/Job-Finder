"""Sauvegarde et restauration de la base SQLite.

Sprint 49 : logique extraite de `routers/stats.py`, qui n'a par ailleurs rien
à voir avec des statistiques — ce fichier grossissait sans rapport avec son
propos.
"""
from __future__ import annotations

import logging
import os
import re
import sqlite3
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from ..config import DATA_DIR, ROOT_DIR, settings
from ..database import ensure_schema, engine
from ..models import ActivityLog, local_now

logger = logging.getLogger("jobfinder.sauvegarde")

# Colonnes sans lesquelles une base restaurée rendrait l'application inutilisable.
COLONNES_INDISPENSABLES = {"id", "fingerprint", "source", "source_id", "title", "collected_at"}
COPIES_DE_SECURITE_GARDEES = 3


# --- Sauvegarde automatique (issue #76) ---
# Motif STRICT des fichiers que ce mécanisme crée : la rotation ne supprime
# jamais rien d'autre — ni une sauvegarde téléchargée à la main et rangée là,
# ni une copie de sécurité « avant_restauration_… ».
MOTIF_AUTO = re.compile(r"^jobfinder_auto_(\d{4}-\d{2}-\d{2}_\d{6})\.db$")
FORMAT_HORODATAGE = "%Y-%m-%d_%H%M%S"
QUOTIDIENNES_GARDEES = 7
SEMAINES_GARDEES = 8
# Au-delà, la dernière sauvegarde est signalée en alerte dans l'interface.
AGE_ALERTE = timedelta(days=3)
# Type d'événement du journal, et préfixe qui distingue un échec d'une réussite
# (`etat_sauvegardes` relit la dernière entrée pour savoir comment la dernière
# tentative s'est terminée — pas de colonne ni de fichier d'état à maintenir).
KIND_JOURNAL = "sauvegarde"
PREFIXE_ECHEC = "Sauvegarde automatique en échec"


class SauvegardeInvalide(Exception):
    """Fichier téléversé refusé — message français affichable tel quel dans l'UI."""


def creer_sauvegarde(db_path: str) -> bytes:
    """Copie cohérente de la base SQLite (API backup, sûre même en cours d'écriture)."""
    src = sqlite3.connect(db_path)
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        tmp_path = tmp.name
    try:
        dest = sqlite3.connect(tmp_path)
        with dest:
            src.backup(dest)
        dest.close()
        return Path(tmp_path).read_bytes()
    finally:
        src.close()
        Path(tmp_path).unlink(missing_ok=True)


def restaurer(content: bytes, db_path: Path) -> dict:
    """Remplace la base par une sauvegarde téléversée (copie de sécurité créée avant)."""
    if not content.startswith(b"SQLite format 3\x00"):
        raise SauvegardeInvalide(
            "Ce fichier n'est pas une base SQLite — choisis un fichier .db issu du bouton de sauvegarde.")

    # Validation du contenu avant de toucher à quoi que ce soit.
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        tmp.write(content)
        tmp_path = tmp.name
    try:
        check = sqlite3.connect(tmp_path)
        try:
            tables = {row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"offers", "profile"} <= tables:
                raise SauvegardeInvalide(
                    "Cette base n'est pas une sauvegarde Job Finder (tables offres/profil absentes).")
            # Les noms de tables ne suffisent pas : une base étrangère ayant par
            # hasard une table « offers » était acceptée, migrée, et laissait
            # toutes les pages en erreur 500 sans issue depuis l'interface.
            colonnes = {row[1] for row in check.execute("PRAGMA table_info(offers)")}
            manquantes = COLONNES_INDISPENSABLES - colonnes
            if manquantes:
                raise SauvegardeInvalide(
                    "Cette base a bien une table « offers » mais pas le bon format "
                    f"(colonnes manquantes : {', '.join(sorted(manquantes))}). "
                    "Choisis un fichier issu du bouton de sauvegarde de l'application.",
                )
            offer_count = check.execute("SELECT COUNT(*) FROM offers").fetchone()[0]
        except sqlite3.DatabaseError:
            raise SauvegardeInvalide("Fichier SQLite illisible ou corrompu — restauration annulée.")
        finally:
            check.close()

        # Copie de sécurité de la base actuelle, puis restauration via l'API
        # backup de SQLite : le remplacement se fait page à page sous verrou
        # d'écriture, une requête concurrente voit toujours une base cohérente
        # (jamais un fichier à moitié écrit).
        # Précision à la microseconde : deux restaurations tombant dans la même
        # seconde (test automatisé, ou utilisateur impatient qui reclique vite)
        # ne doivent jamais produire le même nom et donc s'écraser l'une l'autre.
        safety_name = f"avant_restauration_{local_now().strftime('%Y-%m-%d_%H%M%S_%f')}.db"
        if db_path.exists():
            current = sqlite3.connect(db_path)
            safety = sqlite3.connect(db_path.parent / safety_name)
            try:
                with safety:
                    current.backup(safety)
            finally:
                safety.close()
                current.close()

        src = sqlite3.connect(tmp_path)
        dest = sqlite3.connect(db_path)
        try:
            with dest:
                src.backup(dest)
        finally:
            dest.close()
            src.close()
    finally:
        Path(tmp_path).unlink(missing_ok=True)

    # Les copies de sécurité contiennent CV, lettres et notes : n'en garder que
    # quelques-unes évite d'en semer indéfiniment dans data/ (et dans les
    # sauvegardes du NAS, qui les répliquent chacune).
    copies = sorted(db_path.parent.glob("avant_restauration_*.db"), reverse=True)
    for vieille in copies[COPIES_DE_SECURITE_GARDEES:]:
        vieille.unlink(missing_ok=True)

    # Purge les connexions du pool puis migre la base restaurée si elle vient
    # d'une version antérieure de l'application.
    engine.dispose()
    ensure_schema(engine)

    from .journal import log_event
    from .seeding import ensure_profile

    # Session liée au moteur qu'on vient de migrer, et non à SessionLocal :
    # ce sont deux objets distincts, et n'importe quel écart entre les deux
    # ferait travailler la suite sur une autre base que celle restaurée.
    with Session(bind=engine) as session:
        # Une sauvegarde peut venir d'une base sans ligne de profil (table créée
        # mais jamais amorcée) : sans elle, toute l'application renverrait des 500.
        ensure_profile(session)
        log_event(session, "restauration",
                  f"Base restaurée depuis une sauvegarde ({offer_count} offres) — copie de sécurité : {safety_name}.")

    return {
        "restored": True,
        "offers": offer_count,
        "safety_copy": safety_name,
    }


# --- Sauvegarde automatique ---------------------------------------------------

def dossier_sauvegardes() -> Path:
    """Dossier des sauvegardes automatiques (réglage `BACKUP_DIR` du .env).

    Un chemin relatif part de la racine du projet, comme `data/` lui-même —
    pas du dossier courant, qui diffère entre start.bat, scan.bat et systemd.
    """
    brut = (settings.backup_dir or "").strip()
    if not brut:
        return DATA_DIR / "sauvegardes"
    chemin = Path(brut).expanduser()
    return chemin if chemin.is_absolute() else ROOT_DIR / chemin


def horodatage_du_nom(nom: str) -> datetime | None:
    """Date portée par le nom d'une sauvegarde automatique, None pour tout autre fichier."""
    correspondance = MOTIF_AUTO.match(nom)
    if not correspondance:
        return None
    try:
        return datetime.strptime(correspondance.group(1), FORMAT_HORODATAGE)
    except ValueError:  # ex. « 2026-13-45 » : bon motif, date impossible
        return None


def sauvegardes_automatiques(dossier: Path) -> list[tuple[datetime, Path]]:
    """Sauvegardes automatiques du dossier, de la plus récente à la plus ancienne.

    La date vient du NOM, pas de la date de modification du fichier : celle-ci
    change dès qu'un outil de synchronisation recopie le dossier.
    """
    if not dossier.is_dir():
        return []
    trouvees = []
    for fichier in dossier.iterdir():
        horodatage = horodatage_du_nom(fichier.name)
        if horodatage is not None and fichier.is_file():
            trouvees.append((horodatage, fichier))
    return sorted(trouvees, reverse=True)


def sauvegardes_a_garder(
    horodatages: list[datetime],
    quotidiennes: int = QUOTIDIENNES_GARDEES,
    semaines: int = SEMAINES_GARDEES,
) -> set[datetime]:
    """Rotation, fonction pure : quelles sauvegardes conserver ?

    Les `quotidiennes` plus récentes, plus la plus récente de chacune des
    `semaines` dernières semaines (ISO, lundi-dimanche) qui en comptent une.
    Les semaines se comptent parmi celles qui ONT une sauvegarde, pas depuis
    aujourd'hui : un PC éteint trois mois ne voit pas ses hebdomadaires
    disparaître au premier scan du retour.
    """
    tries = sorted(set(horodatages), reverse=True)
    garder = set(tries[:quotidiennes])
    semaines_vues: list[tuple[int, int]] = []
    for horodatage in tries:
        semaine = tuple(horodatage.isocalendar())[:2]
        if semaine in semaines_vues:
            continue
        if len(semaines_vues) >= semaines:
            break
        semaines_vues.append(semaine)
        garder.add(horodatage)
    return garder


def verifier_integrite(chemin: Path) -> int:
    """Contrôle qu'un fichier est une base Job Finder saine ; renvoie son nombre d'offres.

    Lève `SauvegardeInvalide` sinon. `PRAGMA integrity_check` relit toutes les
    pages : c'est ce qui distingue une copie complète d'un fichier tronqué par
    un disque plein, qu'un simple `SELECT COUNT(*)` peut ne pas voir.
    """
    try:
        connexion = sqlite3.connect(chemin)
        try:
            verdict = [ligne[0] for ligne in connexion.execute("PRAGMA integrity_check")]
            if verdict != ["ok"]:
                raise SauvegardeInvalide(
                    f"la copie produite est corrompue (contrôle d'intégrité SQLite : {' ; '.join(verdict) or 'aucune réponse'})")
            return connexion.execute("SELECT COUNT(*) FROM offers").fetchone()[0]
        finally:
            connexion.close()
    except sqlite3.DatabaseError as exc:
        raise SauvegardeInvalide(f"la copie produite est illisible ({exc})") from exc


def _chemin_de_la_base(db: Session) -> Path | None:
    """Fichier SQLite derrière la session (None pour une base en mémoire)."""
    nom = db.get_bind().url.database
    if not nom or nom == ":memory:":
        return None
    return Path(nom)


def _appliquer_rotation(dossier: Path) -> int:
    """Supprime les sauvegardes automatiques sorties de la rotation ; renvoie le nombre restant.

    Un fichier qui refuse de partir (tenu par l'outil de synchronisation, par
    exemple) est laissé pour la prochaine fois : la sauvegarde du jour, elle,
    est faite et vérifiée — ce n'est pas un échec.
    """
    presentes = sauvegardes_automatiques(dossier)
    garder = sauvegardes_a_garder([horodatage for horodatage, _ in presentes])
    restantes = len(presentes)
    for horodatage, fichier in presentes:
        if horodatage in garder:
            continue
        try:
            fichier.unlink()
            restantes -= 1
        except OSError:
            logger.warning("Rotation des sauvegardes : %s n'a pas pu être supprimé", fichier.name)
    return restantes


def sauvegarde_automatique(db: Session, maintenant: datetime | None = None) -> dict:
    """Sauvegarde quotidienne de la base, appelée après chaque scan réussi.

    Au plus UNE par jour. Ne lève JAMAIS : un scan réussi ne doit pas passer
    pour raté parce que le dossier de sauvegarde est plein ou débranché —
    l'échec part dans le journal d'activité et ressort en alerte dans
    « Sources & réglages ».

    Renvoie `{"etat": "creee" | "deja_faite" | "echec", ...}`.
    """
    from .journal import log_event

    maintenant = maintenant or local_now()
    partiel: Path | None = None
    try:
        dossier = dossier_sauvegardes()
        dossier.mkdir(parents=True, exist_ok=True)
        if any(h.date() == maintenant.date() for h, _ in sauvegardes_automatiques(dossier)):
            return {"etat": "deja_faite"}

        source = _chemin_de_la_base(db)
        # sqlite3.connect() CRÉE un fichier absent : sans ce contrôle, une base
        # introuvable produirait une « sauvegarde » vide.
        if source is None or not source.is_file():
            raise SauvegardeInvalide(f"base introuvable ({source})")

        nom = f"jobfinder_auto_{maintenant.strftime(FORMAT_HORODATAGE)}.db"
        # Écrite sous un nom provisoire (hors motif), vérifiée, PUIS renommée et
        # seulement alors la rotation tourne : une copie corrompue ne prend
        # jamais la place d'une bonne et n'en chasse aucune.
        partiel = dossier / f"{nom}.partiel"
        partiel.write_bytes(creer_sauvegarde(str(source)))
        offres = verifier_integrite(partiel)
        os.replace(partiel, dossier / nom)
        gardees = _appliquer_rotation(dossier)
    except Exception as exc:  # noqa: BLE001 — ne jamais faire échouer le scan
        logger.exception("Sauvegarde automatique en échec")
        message = f"{PREFIXE_ECHEC} : {exc} — vérifie le dossier {_dossier_affiche()} (espace disque, droits, disque branché)."
        log_event(db, "sauvegarde", message)
        return {"etat": "echec", "erreur": message}
    finally:
        if partiel is not None:
            try:
                partiel.unlink(missing_ok=True)
            except OSError:
                pass

    log_event(db, "sauvegarde",
              f"Sauvegarde automatique créée : {nom} ({offres} offres, {gardees} conservée(s) dans {_dossier_affiche()}).")
    return {"etat": "creee", "fichier": nom, "offres": offres, "conservees": gardees}


def _dossier_affiche() -> str:
    """Dossier tel qu'on le montre : relatif au projet quand il est dedans (« data/sauvegardes »)."""
    dossier = dossier_sauvegardes()
    try:
        return dossier.relative_to(ROOT_DIR).as_posix()
    except ValueError:
        return str(dossier)


def etat_sauvegardes(db: Session, maintenant: datetime | None = None) -> dict:
    """Ce que l'interface affiche : dernière sauvegarde automatique, nombre, dossier, alerte."""
    maintenant = maintenant or local_now()
    dossier = dossier_sauvegardes()
    presentes = sauvegardes_automatiques(dossier)
    derniere = presentes[0][0] if presentes else None

    dernier_evenement = (
        db.query(ActivityLog.message)
        .filter(ActivityLog.kind == KIND_JOURNAL)
        .order_by(ActivityLog.id.desc())
        .first()
    )
    echec = (
        dernier_evenement[0]
        if dernier_evenement and dernier_evenement[0].startswith(PREFIXE_ECHEC)
        else None
    )
    perimee = derniere is not None and maintenant - derniere > AGE_ALERTE
    return {
        "dossier": _dossier_affiche(),
        # Même disque que la base : protège d'une fausse manœuvre, pas d'une
        # panne de disque — l'interface le dit tant que c'est le cas.
        "meme_disque": DATA_DIR in (dossier, *dossier.parents),
        "nombre": len(presentes),
        "derniere": derniere.isoformat() if derniere else None,
        "perimee": perimee,
        "echec": echec,
        "alerte": bool(echec) or perimee,
    }
