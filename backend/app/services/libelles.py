"""Libellés affichables des sources d'offres (email, statistiques).

Les connecteurs portent leur propre libellé : une seule source de vérité côté
backend. S'y ajoutent les sources sans connecteur — l'ajout à la main, et
Free-Work dont des offres peuvent subsister en base.
"""
from __future__ import annotations

from ..connectors import ALL_CONNECTORS

SOURCE_LABELS: dict[str, str] = {c.name: c.label for c in ALL_CONNECTORS} | {
    "manuelle": "Ajout manuel",
    "freework": "Free-Work",
}


def libelle_source(code: str | None) -> str:
    """Nom lisible d'une source ; le code brut si elle est inconnue."""
    return SOURCE_LABELS.get(code or "", code or "")
