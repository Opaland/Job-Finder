"""Pistes du marché caché : suggestions de relance et enregistrement des interactions.

Un poste de Test Manager se joue largement hors annonces (réseau, cabinets,
approche directe). Ce module ne tient PAS un CRM : il répond à une seule
question — « qui dois-je contacter aujourd'hui ? ».

Règle absolue, la même que pour les offres : rien ici ne change un statut de
son propre chef. `pistes_a_traiter()` ne fait que SUGGÉRER ; elle n'écrit rien.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session, load_only

from ..models import PISTE_INTERACTIONS, Piste, local_now
from .textutils import parse_iso_dt

# Seuils métier — à ne pas modifier sans demande explicite de l'utilisateur.
DELAI_RELANCE_JOURS = 10    # « contacté » resté sans nouvelle : relancer (une fois)
DELAI_REPRISE_JOURS = 75    # piste dormante ou cabinet : reprendre contact

# Ordre d'affichage : ce que l'utilisateur a lui-même planifié passe d'abord.
MOTIFS = ["action", "relance", "reprise"]

# Intermédiaires : on n'y « relance » pas une candidature, on reste dans leur
# vivier — d'où un rappel périodique tant que la piste n'est pas close.
TYPES_INTERMEDIAIRES = ("cabinet", "transition")


def qui(piste: Piste) -> str:
    """« Personne (Organisation) », ou l'organisation seule."""
    if piste.personne_nom:
        return f"{piste.personne_nom} ({piste.organisation})"
    return piste.organisation


def _dernier_passage(piste: Piste, statut: str) -> tuple[int, datetime | None]:
    """(index, date) de la dernière entrée d'historique passant à `statut`, sinon (-1, None)."""
    historique = piste.historique or []
    for index in range(len(historique) - 1, -1, -1):
        if historique[index].get("statut") == statut:
            return index, parse_iso_dt(historique[index].get("date"))
    return -1, None


def deja_relancee(piste: Piste) -> bool:
    """Une relance a-t-elle été enregistrée depuis le dernier passage à « contacté » ?

    On ne suggère qu'UNE relance : insister davantage auprès d'un contact qui ne
    répond pas dessert la recherche. À l'utilisateur de décider de la suite
    (dormant, clos) — jamais à l'application.
    """
    index, _ = _dernier_passage(piste, "contacte")
    return any(e.get("interaction") == "relance" for e in (piste.historique or [])[index + 1:])


def _jours_depuis(reference: datetime, maintenant: datetime) -> int:
    """Écart en jours CALENDAIRES : une interaction notée hier soir date d'hier."""
    return (maintenant.date() - reference.date()).days


def pistes_a_traiter(db: Session, maintenant: datetime | None = None) -> list[dict]:
    """Les pistes qui demandent une action aujourd'hui — au plus une ligne par piste.

    Trois motifs, par ordre de priorité :
      - « action »  : la prochaine action datée par l'utilisateur est due
        (aujourd'hui ou en retard) ;
      - « reprise » : piste dormante, ou intermédiaire déjà approché (cabinet de
        recrutement, management de transition), sans interaction depuis
        DELAI_REPRISE_JOURS ;
      - « relance » : piste « contacté » sans interaction depuis
        DELAI_RELANCE_JOURS, tant qu'aucune relance n'a été enregistrée.

    Une piste close n'apparaît jamais. Une prochaine action planifiée dans le
    futur fait taire les suggestions : l'utilisateur a déjà décidé de la suite.
    Fonction en lecture seule : aucun statut, aucune date n'est modifié.

    Chaque élément : {piste_id, organisation, personne, type_organisation,
    statut, motif, libelle, jours, echeance, note} — `jours` = jours écoulés
    depuis la dernière interaction (relance/reprise) ou jours de retard
    (action) ; `echeance` = date ISO de l'action prévue, sinon None.
    """
    maintenant = maintenant or local_now()
    fin_de_journee = maintenant.replace(hour=23, minute=59, second=59, microsecond=999999)

    pistes = (
        db.query(Piste)
        .options(load_only(
            Piste.id, Piste.organisation, Piste.type_organisation, Piste.personne_nom,
            Piste.statut, Piste.derniere_interaction, Piste.next_action_date,
            Piste.next_action_note, Piste.historique, Piste.created_at,
        ))
        .filter(Piste.statut != "clos")
        .all()
    )

    resultat: list[dict] = []
    for piste in pistes:
        commun = {
            "piste_id": piste.id,
            "organisation": piste.organisation,
            "personne": piste.personne_nom,
            "type_organisation": piste.type_organisation,
            "statut": piste.statut,
            "echeance": None,
            "note": "",
        }
        echeance = piste.next_action_date
        if echeance is not None:
            if echeance <= fin_de_journee:
                retard = (maintenant.date() - echeance.date()).days
                note = (piste.next_action_note or "").strip()
                libelle = f"{note or 'Action prévue'} — {qui(piste)}"
                if retard > 0:
                    libelle += f" (en retard de {retard} j)"
                resultat.append({
                    **commun, "motif": "action", "libelle": libelle, "jours": retard,
                    "echeance": echeance.isoformat(), "note": note,
                })
            continue   # action à venir : l'utilisateur a déjà décidé, pas de suggestion

        # `created_at` n'est jamais vide : la référence existe toujours.
        reference = piste.derniere_interaction or piste.created_at

        if piste.statut == "dormant" or (
            piste.type_organisation in TYPES_INTERMEDIAIRES and piste.statut != "a_contacter"
        ):
            reference_reprise = reference
            if piste.statut == "dormant":
                # Mise en sommeil aujourd'hui ≠ à reprendre aujourd'hui : le
                # délai court depuis le plus récent des deux événements.
                _, mise_en_sommeil = _dernier_passage(piste, "dormant")
                if mise_en_sommeil and mise_en_sommeil > reference_reprise:
                    reference_reprise = mise_en_sommeil
            jours = _jours_depuis(reference_reprise, maintenant)
            if jours >= DELAI_REPRISE_JOURS:
                resultat.append({
                    **commun, "motif": "reprise", "jours": jours,
                    "libelle": f"Reprendre contact avec {qui(piste)} — aucun échange depuis {jours} jours",
                })
                continue

        if piste.statut == "contacte" and not deja_relancee(piste):
            jours = _jours_depuis(reference, maintenant)
            if jours >= DELAI_RELANCE_JOURS:
                resultat.append({
                    **commun, "motif": "relance", "jours": jours,
                    "libelle": f"Relancer {qui(piste)} — contacté il y a {jours} jours, sans nouvelle",
                })

    # Actions dues d'abord (la plus ancienne en tête), puis les suggestions,
    # la plus longue attente en tête.
    resultat.sort(key=lambda e: (MOTIFS.index(e["motif"]), -e["jours"], e["piste_id"]))
    return resultat


def noter_statut(piste: Piste, statut: str, quand: datetime) -> None:
    """Applique un statut CHOISI PAR L'UTILISATEUR et le consigne dans l'historique."""
    piste.statut = statut
    # Nouvelle liste : SQLAlchemy ne détecte pas la mutation d'un JSON en place.
    piste.historique = [*(piste.historique or []), {"date": quand.isoformat(), "statut": statut}]


def noter_interaction(piste: Piste, type_interaction: str, texte: str, quand: datetime) -> None:
    """Ajoute une ligne d'historique et avance la date de dernière interaction.

    Une interaction saisie après coup (datée d'avant la dernière connue) entre
    dans l'historique sans faire reculer `derniere_interaction`.
    """
    if type_interaction not in PISTE_INTERACTIONS:
        raise ValueError(f"Type d'interaction inconnu : {type_interaction}")
    piste.historique = [
        *(piste.historique or []),
        {"date": quand.isoformat(), "interaction": type_interaction, "texte": texte.strip()},
    ]
    if piste.derniere_interaction is None or quand > piste.derniere_interaction:
        piste.derniere_interaction = quand
