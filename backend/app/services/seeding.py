"""Initialisation de la base : crée le profil de Cédric au premier lancement."""
from __future__ import annotations

import json
import logging

from sqlalchemy.orm import Session

from ..config import SEED_DIR
from ..connectors.base import ANCIENNES_REQUETES_PAR_DEFAUT, DEFAULT_QUERIES
from ..models import Profile, local_now
from .cv_parser import extract_skills
from .scoring import SCORING_VERSION

logger = logging.getLogger("jobfinder.seed")


def mettre_a_niveau_requetes(profile: Profile) -> bool:
    """Remplace les anciennes requêtes par défaut par les nouvelles. Vrai si modifié.

    Le seed a écrit les requêtes d'origine dans chaque base existante : changer
    `DEFAULT_QUERIES` seul ne changerait donc rien pour une installation déjà
    faite. On ne touche qu'à un profil dont la liste est EXACTEMENT celle
    d'origine — la moindre personnalisation est un choix de l'utilisateur et
    reste intacte. Idempotent : une fois mises à niveau, les requêtes ne
    correspondent plus à l'ancienne liste.
    """
    if list(profile.search_queries or []) != ANCIENNES_REQUETES_PAR_DEFAUT:
        return False
    profile.search_queries = list(DEFAULT_QUERIES)
    return True


def mettre_a_niveau_scores(db: Session, profile: Profile) -> int | None:
    """Recalcule toutes les offres si le barème a changé depuis leur scoring.

    Renvoie le nombre d'offres recalculées, ou None s'il n'y avait rien à faire.
    Les avis IA sont conservés (voir `rescore_offer`) ; aucun statut n'est touché.
    """
    from .scan import rescore_all   # import tardif : scan importe ce module-ci indirectement
    from .scoring import SCORING_VERSION

    if (profile.scoring_version or 0) >= SCORING_VERSION:
        return None
    recalculees = rescore_all(db)
    profile.scoring_version = SCORING_VERSION
    db.commit()
    logger.info("Barème en version %d : %d offre(s) recalculée(s)", SCORING_VERSION, recalculees)
    return recalculees


def ensure_profile(db: Session) -> Profile:
    profile = db.get(Profile, 1)
    if profile:
        mettre_a_niveau_scores(db, profile)
        if mettre_a_niveau_requetes(profile):
            db.commit()
            logger.info("Requêtes de scan par défaut mises à niveau (intitulés français ajoutés)")
        return profile

    seed_path = SEED_DIR / "profile_seed.json"
    letter_path = SEED_DIR / "lettre_type.txt"
    data: dict = {}
    if seed_path.exists():
        data = json.loads(seed_path.read_text(encoding="utf-8"))

    cv_text = data.get("cv_text", "")
    profile = Profile(
        id=1,
        full_name=data.get("full_name", ""),
        email=data.get("email", ""),
        cv_filename=data.get("cv_filename", ""),
        cv_text=cv_text,
        cv_updated_at=local_now() if cv_text else None,
        letter_template=letter_path.read_text(encoding="utf-8") if letter_path.exists() else "",
        target_titles=data.get("target_titles", []),
        skills=extract_skills(cv_text) if cv_text else [],
        location_label=data.get("location_label", "Lyon et alentours"),
        location_keywords=data.get("location_keywords", []),
        radius_km=data.get("radius_km", 40),
        remote_ok=data.get("remote_ok", True),
        contracts=data.get("contracts", ["CDI"]),
        min_salary=data.get("min_salary"),
        sector_bonus=data.get("sector_bonus", []),
        excluded_keywords=data.get("excluded_keywords", []),
        scan_hour=data.get("scan_hour", "07:30"),
        sources_enabled=data.get("sources_enabled", {}),
        search_queries=data.get("search_queries"),
        scoring_version=SCORING_VERSION,   # base neuve : rien à recalculer
    )
    db.add(profile)
    db.commit()
    logger.info("Profil initialisé depuis le seed (%s)", profile.full_name)
    return profile
