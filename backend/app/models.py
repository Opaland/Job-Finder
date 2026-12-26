from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, column_property, mapped_column

from .config import settings
from .database import Base


def local_now() -> datetime:
    """Heure locale (Europe/Paris), naïve.

    Application mono-utilisateur locale : stockage, comparaisons et affichage
    travaillent tous dans ce même référentiel — ce qu'affichent l'interface et
    les emails est donc directement l'heure du poste.
    """
    return datetime.now(ZoneInfo(settings.timezone)).replace(tzinfo=None)


# Statuts possibles d'une offre. Une offre n'est JAMAIS fermée automatiquement :
# seul l'utilisateur peut passer une offre en "refusee" ou "fermee".
OFFER_STATUSES = [
    "nouvelle",
    "vue",
    "a_postuler",
    "postulee",
    "relancee",
    "entretien",
    "refusee",
    "fermee",
]

# Groupes de statuts partagés par le scan, le digest et les statistiques.
STATUTS_NON_TRAITES = ["nouvelle", "vue", "a_postuler"]  # pas encore de candidature envoyée
STATUTS_EN_ATTENTE = ["postulee", "relancee"]  # candidature envoyée, réponse attendue
STATUTS_CLOS = ["refusee", "fermee"]  # sorties du pipeline (décision de l'utilisateur)
# Candidatures en cours de traitement : à préparer, envoyées ou en entretien.
STATUTS_ACTIFS = ["a_postuler", "postulee", "relancee", "entretien"]
# Statuts qui prouvent qu'une candidature a bien été envoyée (le refus aussi).
# À chercher dans l'historique, pas dans le statut courant : une offre postulée
# puis classée reste une candidature envoyée.
STATUTS_CANDIDATURE = ["postulee", "relancee", "entretien", "refusee"]
# Statuts qui valent réponse de l'entreprise.
STATUTS_REPONSE = ["entretien", "refusee"]

# Étapes de la checklist de candidature (ordre d'affichage).
CHECKLIST_ETAPES = {
    "cv_adapte": "CV adapté",
    "lettre_prete": "Lettre prête",
    "envoyee": "Candidature envoyée",
    "relancee": "Relancée",
}

# Libellés affichés (une seule copie côté backend ; le frontend a la sienne dans api.js).
STATUS_LABELS = {
    "nouvelle": "Nouvelle",
    "vue": "Vue",
    "a_postuler": "À postuler",
    "postulee": "Postulée",
    "relancee": "Relancée",
    "entretien": "Entretien",
    "refusee": "Refusée",
    "fermee": "Fermée",
}

# --- Pistes : le marché caché (réseau, cabinets, approche directe) -----------
# Statuts d'une piste. Même règle que pour les offres : seul l'utilisateur
# change un statut — les relances ne sont que SUGGÉRÉES (services/pistes.py).
PISTE_STATUTS = [
    "a_contacter",
    "contacte",
    "echange",
    "besoin_identifie",
    "en_process",
    "dormant",
    "clos",
]

# Libellés affichés — miroir dans frontend/src/api.js (une source par langage,
# égalité vérifiée par tests/test_pistes.py).
PISTE_STATUT_LABELS = {
    "a_contacter": "À contacter",
    "contacte": "Contacté",
    "echange": "Échange eu",
    "besoin_identifie": "Besoin identifié",
    "en_process": "En process",
    "dormant": "Dormant",
    "clos": "Clos",
}

PISTE_TYPES = {
    "editeur": "Éditeur de logiciels",
    "client_final": "Client final / DSI",
    "esn": "ESN",
    "pure_player_test": "Pure player du test",
    "cabinet": "Cabinet de recrutement",
    "transition": "Management de transition",
    "autre": "Autre",
}

PISTE_CANAUX = {
    "linkedin": "LinkedIn",
    "email": "Email",
    "telephone": "Téléphone",
    "rencontre": "Rencontre",
}

# Interactions enregistrables d'un clic. Chacune est une démarche de recherche
# d'emploi : elles alimentent le justificatif France Travail.
PISTE_INTERACTIONS = {
    "message": "Prise de contact",
    "echange": "Échange",
    "relance": "Relance",
    "candidature_spontanee": "Candidature spontanée",
}


class Offer(Base):
    __tablename__ = "offers"
    __table_args__ = (UniqueConstraint("source", "source_id", name="uq_source_offer"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(40), index=True)
    source_id: Mapped[str] = mapped_column(String(200))

    title: Mapped[str] = mapped_column(String(300))
    company: Mapped[str] = mapped_column(String(200), default="")
    location: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(Text, default="")
    contract_type: Mapped[str] = mapped_column(String(60), default="")
    salary_text: Mapped[str] = mapped_column(String(200), default="")
    remote: Mapped[bool] = mapped_column(Boolean, default=False)

    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=local_now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=local_now)
    still_online: Mapped[bool] = mapped_column(Boolean, default=True)

    score: Mapped[float] = mapped_column(Float, default=0.0)
    score_breakdown: Mapped[list] = mapped_column(JSON, default=list)
    ai_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    ai_reason: Mapped[str] = mapped_column(Text, default="")
    final_score: Mapped[float] = mapped_column(Float, default=0.0, index=True)

    status: Mapped[str] = mapped_column(String(20), default="nouvelle", index=True)
    status_history: Mapped[list] = mapped_column(JSON, default=list)
    favorite: Mapped[bool] = mapped_column(Boolean, default=False)
    notes: Mapped[str] = mapped_column(Text, default="")
    cover_letter: Mapped[str] = mapped_column(Text, default="")
    interview_prep: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Prochaine action décidée par l'utilisateur (relance, entretien…), datée.
    next_action_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_action_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Analyse d'écart CV ↔ offre générée par l'IA (compétences manquantes, conseils ATS).
    gap_analysis: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Reformulation ATS du CV pour cette offre (générée par l'IA).
    ats_reformulation: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Versions successives de la lettre : [{date, texte, par}] (la plus récente en tête).
    letter_versions: Mapped[list] = mapped_column(JSON, default=list)

    # Checklist de candidature : {cv_adapte, lettre_prete, envoyee, relancee} -> bool.
    checklist: Mapped[dict] = mapped_column(JSON, default=dict)

    # Entretiens passés et à venir : [{date, format, interlocuteur, notes}].
    interviews: Mapped[list] = mapped_column(JSON, default=list)

    other_sources: Mapped[list] = mapped_column(JSON, default=list)

    # Date de la tentative AUTOMATIQUE de récupération de la description
    # complète au scan (une seule par offre : voir scan.enrichir_offres_courtes).
    enrichment_tried_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


# Longueur à partir de laquelle une description est une annonce et non un
# extrait — même valeur que scoring._DESCRIPTION_TROP_COURTE (un test le
# vérifie) : en dessous, le critère « compétences » n'a pas pu être noté.
DESCRIPTION_COMPLETE_MIN = 400

# Calculée en SQL : la liste des offres peut la renvoyer sans charger la
# description elle-même. Sert à la définition d'une pépite (digest.gems).
Offer.description_complete = column_property(
    func.length(Offer.description) >= DESCRIPTION_COMPLETE_MIN
)


class Profile(Base):
    """Profil unique de l'utilisateur (une seule ligne, id=1)."""

    __tablename__ = "profile"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    full_name: Mapped[str] = mapped_column(String(120), default="")
    email: Mapped[str] = mapped_column(String(120), default="")

    cv_filename: Mapped[str] = mapped_column(String(300), default="")
    cv_text: Mapped[str] = mapped_column(Text, default="")
    cv_updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    letter_template: Mapped[str] = mapped_column(Text, default="")

    target_titles: Mapped[list] = mapped_column(JSON, default=list)
    skills: Mapped[list] = mapped_column(JSON, default=list)
    location_label: Mapped[str] = mapped_column(String(200), default="Lyon et alentours")
    location_keywords: Mapped[list] = mapped_column(JSON, default=list)
    radius_km: Mapped[int] = mapped_column(Integer, default=40)
    remote_ok: Mapped[bool] = mapped_column(Boolean, default=True)
    contracts: Mapped[list] = mapped_column(JSON, default=list)
    min_salary: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sector_bonus: Mapped[list] = mapped_column(JSON, default=list)
    excluded_keywords: Mapped[list] = mapped_column(JSON, default=list)

    scan_hour: Mapped[str] = mapped_column(String(5), default="07:30")
    sources_enabled: Mapped[dict] = mapped_column(JSON, default=dict)
    # Pondérations du score (voir services/scoring.py DEFAULT_WEIGHTS) ; None = défauts.
    scoring_weights: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Objectif de candidatures envoyées par semaine (jauge du tableau de bord).
    weekly_goal: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    # Recherches sauvegardées : [{nom, filtres}] rappelées d'un clic dans la liste.
    saved_searches: Mapped[list] = mapped_column(JSON, default=list)
    # Requêtes envoyées aux sites d'emploi à chaque scan ; None/vide = défauts des connecteurs.
    search_queries: Mapped[list | None] = mapped_column(JSON, nullable=True)

    # Version du barème avec laquelle les offres en base ont été scorées
    # (voir scoring.SCORING_VERSION) : en retard, tout est recalculé au démarrage.
    scoring_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    updated_at: Mapped[datetime] = mapped_column(DateTime, default=local_now, onupdate=local_now)


class Contact(Base):
    """Contact recruteur/RH, rattaché à une entreprise (mini-CRM)."""

    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company: Mapped[str] = mapped_column(String(200), index=True)
    name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(120), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(40), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=local_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=local_now, onupdate=local_now)


class Piste(Base):
    """Piste du marché caché : une organisation ciblée et, souvent, une personne.

    Volontairement PAS un CRM : le but est la prochaine action. Distinct de
    `Contact` (recruteur rattaché à l'entreprise d'une offre publiée).
    """

    __tablename__ = "pistes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    organisation: Mapped[str] = mapped_column(String(200), index=True)
    type_organisation: Mapped[str] = mapped_column(String(30), default="autre")

    personne_nom: Mapped[str] = mapped_column(String(120), default="")
    personne_role: Mapped[str] = mapped_column(String(120), default="")
    personne_lien: Mapped[str] = mapped_column(Text, default="")   # ex. profil LinkedIn
    personne_email: Mapped[str] = mapped_column(String(200), default="")
    personne_telephone: Mapped[str] = mapped_column(String(40), default="")

    # D'où vient le contact : ancien collègue, meetup, cooptation… (texte libre).
    origine: Mapped[str] = mapped_column(String(120), default="")
    canal: Mapped[str] = mapped_column(String(20), default="")      # clé de PISTE_CANAUX ou vide

    statut: Mapped[str] = mapped_column(String(20), default="a_contacter", index=True)
    derniere_interaction: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Mêmes noms que sur Offer : `actionDue()` (frontend/src/api.js) sert aux deux.
    next_action_date: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_action_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")

    # Offres existantes rattachées à cette piste : [id, …].
    offres_liees: Mapped[list] = mapped_column(JSON, default=list)
    # [{date, statut}] pour un changement de statut,
    # [{date, interaction, texte}] pour une interaction (clé de PISTE_INTERACTIONS).
    historique: Mapped[list] = mapped_column(JSON, default=list)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=local_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=local_now, onupdate=local_now)


class ScanRun(Base):
    __tablename__ = "scan_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=local_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    trigger: Mapped[str] = mapped_column(String(20), default="manuel")  # manuel | quotidien
    status: Mapped[str] = mapped_column(String(20), default="en_cours")  # en_cours | termine | erreur
    source_stats: Mapped[dict] = mapped_column(JSON, default=dict)
    new_count: Mapped[int] = mapped_column(Integer, default=0)
    seen_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)


class ActivityLog(Base):
    """Journal des événements de l'application (traçabilité)."""

    __tablename__ = "activity_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=local_now, index=True)
    kind: Mapped[str] = mapped_column(String(30), index=True)
    message: Mapped[str] = mapped_column(Text)
    offer_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Digest(Base):
    __tablename__ = "digests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    date: Mapped[str] = mapped_column(String(10), unique=True)  # AAAA-MM-JJ
    created_at: Mapped[datetime] = mapped_column(DateTime, default=local_now)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    email_sent: Mapped[bool] = mapped_column(Boolean, default=False)


class WeeklyReview(Base):
    """Bilan hebdomadaire commenté par l'IA locale — jusqu'ici jamais persisté :
    perdu au changement d'onglet, retrouvable seulement en relançant l'IA."""

    __tablename__ = "weekly_reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=local_now, index=True)
    resume: Mapped[dict] = mapped_column(JSON, default=dict)
    bilan: Mapped[str] = mapped_column(Text, default="")
