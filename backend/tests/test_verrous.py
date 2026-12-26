"""Les deux verrous de dépendances doivent figer les MÊMES versions.

`requirements-lock.txt` est ce que l'appli déployée installe (Dockerfile,
installer-linux.sh, start.bat) ; `requirements-dev-lock.txt` est ce que la CI
installe pour lancer les tests. Si les deux divergent, la CI teste une version
et l'appli en tourne une autre — et rien ne le dit.

Constaté le 26/12/2026 : Dependabot ne met à jour que le premier fichier. Ses
PR passaient au vert en CI… qui n'installait pas la version qu'elles
montaient (idna 3.20 déployé contre 3.21 testé, opentelemetry-api idem).
Remède : régénérer LES DEUX verrous (commandes dans CLAUDE.md).
"""
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
EPINGLE = re.compile(r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]*\])?==([^\s\\]+)", re.MULTILINE)


def versions(nom: str) -> dict[str, str]:
    return {
        paquet.lower().replace("_", "-"): version
        for paquet, version in EPINGLE.findall((BACKEND / nom).read_text(encoding="utf-8"))
    }


def test_le_verrou_de_dev_fige_les_memes_versions_que_celui_de_l_appli():
    appli, dev = versions("requirements-lock.txt"), versions("requirements-dev-lock.txt")
    assert len(appli) > 20, "verrou de l'appli illisible"
    ecarts = {
        paquet: (version, dev.get(paquet))
        for paquet, version in appli.items() if dev.get(paquet) != version
    }
    assert not ecarts, (
        f"Verrous divergents (appli, dev) : {ecarts} — régénère les DEUX fichiers "
        f"avec pip-compile sous Python 3.11 (voir CLAUDE.md)."
    )


def test_pytest_reste_hors_du_verrou_de_l_appli():
    """Issue #57 : l'appli déployée n'embarque pas de framework de test."""
    assert "pytest" in versions("requirements-dev-lock.txt")
    assert "pytest" not in versions("requirements-lock.txt")
