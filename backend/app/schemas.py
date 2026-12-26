"""Schémas Pydantic de l'API."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_validator


class OfferSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source: str
    title: str
    company: str
    location: str
    contract_type: str
    salary_text: str
    remote: bool
    url: str
    published_at: datetime | None
    collected_at: datetime
    still_online: bool
    score: float
    ai_score: float | None
    final_score: float
    # Faux tant que la source n'a donné qu'un extrait (voir models.DESCRIPTION_COMPLETE_MIN).
    description_complete: bool | None = None
    status: str
    favorite: bool
    next_action_date: datetime | None = None
    checklist: dict = {}


class OfferDetail(OfferSummary):
    description: str
    score_breakdown: list
    ai_reason: str
    notes: str
    cover_letter: str
    interview_prep: str | None
    gap_analysis: str | None
    next_action_note: str | None
    other_sources: list
    interviews: list
    letter_versions: list
    ats_reformulation: str | None
    status_history: list
    last_seen_at: datetime
    # Issue #43 : signal faible, jamais une fusion — voir services/proches.py.
    offres_proches: list = []


class InterviewIn(BaseModel):
    """Entretien planifié ou passé, rattaché à une offre."""

    date: datetime
    format: str = ""          # visio, téléphone, sur site…
    interlocuteur: str = ""
    notes: str = ""


class InterviewReport(BaseModel):
    """Compte-rendu rempli après l'entretien."""

    compte_rendu: str | None = None
    ressenti: str | None = None       # bon, mitige, mauvais
    suite: str | None = None          # ce que le recruteur a annoncé
    relance_le: datetime | None = None  # cale la prochaine action sur cette date


class SimulationEchange(BaseModel):
    question: str = ""
    reponse: str = ""


class SimulationTour(BaseModel):
    """Historique de la simulation d'entretien envoyé à chaque tour."""

    echange: list[SimulationEchange] = []


class ManualOffer(BaseModel):
    """Offre ajoutée à la main (annonce collée)."""

    url: str | None = None
    title: str | None = None
    company: str | None = None
    location: str | None = None
    raw_text: str | None = None


class OfferUpdate(BaseModel):
    status: str | None = None
    # Avec status="relancee" sur une offre DÉJÀ relancée : consigne une relance
    # de plus dans l'historique (sans cela, la demande ne changeait rien).
    nouvelle_relance: bool = False
    checklist: dict | None = None
    notes: str | None = None
    favorite: bool | None = None
    cover_letter: str | None = None
    interview_prep: str | None = None
    # None explicite = effacer l'action (distingué de « non fourni » via model_fields_set).
    next_action_date: datetime | None = None
    next_action_note: str | None = None


class ProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    full_name: str
    email: str
    cv_filename: str
    cv_text: str
    cv_updated_at: datetime | None
    letter_template: str
    target_titles: list
    skills: list
    location_label: str
    location_keywords: list
    radius_km: int
    remote_ok: bool
    contracts: list
    min_salary: int | None
    sector_bonus: list
    excluded_keywords: list
    scan_hour: str
    sources_enabled: dict
    scoring_weights: dict | None
    weekly_goal: int
    saved_searches: list = []
    search_queries: list | None


class ProfileUpdate(BaseModel):
    full_name: str | None = None
    email: str | None = None
    letter_template: str | None = None
    target_titles: list | None = None
    skills: list | None = None
    location_label: str | None = None
    location_keywords: list | None = None
    radius_km: int | None = None
    remote_ok: bool | None = None
    contracts: list | None = None
    min_salary: int | None = None
    sector_bonus: list | None = None
    excluded_keywords: list | None = None
    scan_hour: str | None = None
    sources_enabled: dict | None = None
    scoring_weights: dict[str, float] | None = None
    weekly_goal: int | None = None
    search_queries: list[str] | None = None
    saved_searches: list | None = None

    @field_validator("scoring_weights")
    @classmethod
    def _poids_positifs(cls, value):
        if value is None:
            return None
        return {k: max(0.0, v) for k, v in value.items()}


class ScanRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    started_at: datetime
    finished_at: datetime | None
    trigger: str
    status: str
    source_stats: dict
    new_count: int
    seen_count: int
    error_count: int


class DigestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    date: str
    created_at: datetime
    payload: dict
    email_sent: bool


class PisteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organisation: str
    type_organisation: str
    personne_nom: str
    personne_role: str
    personne_lien: str
    personne_email: str
    personne_telephone: str
    origine: str
    canal: str
    statut: str
    derniere_interaction: datetime | None
    next_action_date: datetime | None
    next_action_note: str | None
    notes: str
    offres_liees: list
    historique: list
    created_at: datetime
    updated_at: datetime


class PisteCreate(BaseModel):
    """Seule l'organisation est obligatoire : une piste se note en dix secondes."""

    organisation: str
    type_organisation: str = "autre"
    personne_nom: str = ""
    personne_role: str = ""
    personne_lien: str = ""
    personne_email: str = ""
    personne_telephone: str = ""
    origine: str = ""
    canal: str = ""
    statut: str = "a_contacter"
    derniere_interaction: datetime | None = None
    next_action_date: datetime | None = None
    next_action_note: str | None = None
    notes: str = ""
    offres_liees: list[int] = []


class PisteUpdate(BaseModel):
    organisation: str | None = None
    type_organisation: str | None = None
    personne_nom: str | None = None
    personne_role: str | None = None
    personne_lien: str | None = None
    personne_email: str | None = None
    personne_telephone: str | None = None
    origine: str | None = None
    canal: str | None = None
    statut: str | None = None
    # None explicite = effacer (distingué de « non fourni » via model_fields_set).
    derniere_interaction: datetime | None = None
    next_action_date: datetime | None = None
    next_action_note: str | None = None
    notes: str | None = None
    offres_liees: list[int] | None = None


class PisteInteraction(BaseModel):
    """Interaction enregistrée d'un clic (« Message envoyé », « Échange eu »…).

    `statut` n'est appliqué que s'il est fourni : c'est alors une décision de
    l'utilisateur portée par le même clic, jamais une déduction du serveur.
    """

    type: str = "message"
    texte: str = ""
    date: datetime | None = None
    statut: str | None = None
