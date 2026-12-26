"""Configuration de l'application, chargée depuis le fichier .env à la racine du projet."""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Racine du dépôt (Job-Finder/)
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT_DIR / "data"
SEED_DIR = Path(__file__).resolve().parent.parent / "seed"
FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Base de données ---
    db_path: str = str(DATA_DIR / "jobfinder.db")

    # --- Sauvegardes automatiques (une par jour, après le scan) ---
    # Par défaut à côté de la base — donc sur le MÊME disque : pour survivre à
    # une panne de disque, pointer un dossier synchronisé (OneDrive, NAS, clé).
    # Chemin absolu, ou relatif à la racine du projet.
    backup_dir: str = str(DATA_DIR / "sauvegardes")

    # --- France Travail (francetravail.io) ---
    ft_client_id: str = ""
    ft_client_secret: str = ""

    # --- Adzuna (developer.adzuna.com) ---
    adzuna_app_id: str = ""
    adzuna_app_key: str = ""

    # --- JSearch via RapidAPI (rapidapi.com) : couvre LinkedIn / Indeed / Glassdoor ---
    rapidapi_key: str = ""

    # --- Welcome to the Jungle (clé Algolia publique, récupérable via F12 sur le site) ---
    wttj_algolia_app_id: str = "CSEKHVMS53"
    wttj_algolia_api_key: str = ""

    # --- Email quotidien (mot de passe d'application Gmail conseillé) ---
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    digest_email_to: str = "ced.moretti@gmail.com"

    # --- IA locale via Claude Code CLI ---
    # "auto" : utilise la CLI claude si elle est trouvée sur le poste ; "off" : désactivé.
    ai_mode: str = "auto"
    claude_cli: str = "claude"
    # Nombre max d'offres affinées par l'IA à chaque scan (les mieux classées d'abord).
    # Resserré de 15 à 8 : chaque offre renvoie le CV complet (~1600 tokens) à la
    # CLI claude locale, qui tire sur le MÊME quota hebdomadaire que les sessions
    # de développement (pas de clé API séparée) — voir CLAUDE.md, « Discipline
    # de consommation ».
    ai_max_offers_per_scan: int = 8
    # Score minimal (règles) pour qu'une offre soit soumise à l'affinage IA.
    # Remonté de 45 à 55 pour la même raison : ne garder que les offres déjà
    # de bon niveau, où l'avis IA a le plus de valeur ajoutée.
    ai_min_rule_score: int = 55

    # --- Descriptions complètes ---
    # HelloWork ne donne qu'une carte de 20 caractères : le scan ouvre la page
    # des meilleures offres pour en lire l'annonce entière. Borné, parce que
    # chaque page est une requête de plus vers un site qui limite les robots.
    enrich_max_per_scan: int = 15
    # En dessous, l'offre est hors sujet (plafonds « hors QA » à 20 et
    # « junior » à 30 du scoring) : inutile d'aller lire sa page.
    enrich_min_score: int = 35

    # --- Scan quotidien ---
    scan_hour: str = "07:30"  # heure locale Europe/Paris
    timezone: str = "Europe/Paris"


settings = Settings()
DATA_DIR.mkdir(parents=True, exist_ok=True)
(DATA_DIR / "uploads").mkdir(parents=True, exist_ok=True)
