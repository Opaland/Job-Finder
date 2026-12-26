"""Connecteur Free-Work (API JSON publique du site free-work.com, sans clé).

Free-Work est le jobboard des métiers de l'IT, très fourni en ESN et en
missions — c'est-à-dire là où se trouve une bonne part des postes de test en
région lyonnaise. Contrairement à HelloWork et à l'APEC, la réponse porte la
description COMPLÈTE de l'annonce et le profil recherché : le scoring et l'IA
ont enfin de la matière.

Tout ce qui suit a été relevé sur l'API réelle le 26/12/2026 :

- sans en-tête `Accept: application/json`, la réponse est une enveloppe Hydra
  (`{"hydra:member": [...]}`) ; avec, une simple liste. Les deux sont lues ;
- le lieu se filtre par `locationKeys`, une clé « pays~région~département~ville ».
  Seul le niveau RÉGION a répondu correctement (`fr~auvergne-rhone-alpes~~` :
  14 offres pour « testeur ») : la clé de ville `…~rhone~lyon` et la clé de
  département `…~rhone~` renvoient 0 offre, alors même que des offres portent
  ces clés. Le scoring se charge ensuite de classer Lyon devant Grenoble ;
- `page=2` renvoie la même page : pas de pagination exploitable, on demande
  donc 50 résultats d'un coup (une recherche régionale en ramène rarement plus
  de 20) ;
- le champ `job` (rubrique métier) est rempli n'importe comment — un « Test
  Manager » y est classé « Community manager ». Il ne sert QU'À fabriquer
  l'adresse publique de l'annonce, jamais à qualifier l'offre.
"""
from __future__ import annotations

import html as html_lib
from urllib.parse import urlencode

from bs4 import BeautifulSoup

from .base import (
    Connector, ConnectorResult, RawOffer,
    aucune_offre, dedupe_raw, parse_published, requetes_locales, requetes_teletravail,
    resume_erreur,
)

SEARCH_URL = "https://www.free-work.com/api/job_postings"
# Vérifié le 26/12/2026 : cette forme répond 200 ; l'ancienne
# (« /fr/tech-it/<métier>/job-mission/<annonce> ») y redirige.
DETAIL_URL = "https://www.free-work.com/fr/tech-it/job-mission/{metier}/{annonce}"
REGION_LYON = "fr~auvergne-rhone-alpes~~"
RESULTATS_PAR_REQUETE = 50

# Libellés de contrat de l'API → ceux que le scoring reconnaît.
CONTRATS_FREEWORK = {
    "permanent": "CDI",
    "contractor": "Freelance",
    "fixed-term": "CDD",
    "apprenticeship": "Alternance",
    "internship": "Stage",
}


def _texte(fragment: str | None) -> str:
    """Texte lisible d'un fragment HTML de l'API (« <p>Besoin d&#039;un… »)."""
    if not fragment:
        return ""
    texte = BeautifulSoup(fragment, "html.parser").get_text("\n", strip=True)
    return html_lib.unescape(texte).strip()


class FreeWorkConnector(Connector):
    name = "freework"
    label = "Free-Work"
    needs_key = False

    @staticmethod
    def _contrat(codes) -> str:
        """« CDI / Freelance » — une annonce Free-Work propose souvent les deux.

        Le CDI passe en tête : c'est le contrat recherché, et le scoring lit ce
        libellé. Un code inconnu est laissé de côté plutôt qu'inventé.
        """
        libelles = [CONTRATS_FREEWORK[c] for c in (codes or []) if c in CONTRATS_FREEWORK]
        return " / ".join(sorted(set(libelles), key=lambda l: (l != "CDI", l)))

    @staticmethod
    def _salaire(item: dict) -> str:
        """« 55k-60k € / an · 320-350 € / jour » — l'unité n'est pas dans l'API.

        Sans elle, « 320-350 € » passerait pour un salaire annuel dérisoire dans
        les fourchettes observées de l'onglet Marché.
        """
        morceaux = []
        if item.get("annualSalary"):
            morceaux.append(f"{item['annualSalary']} / an")
        if item.get("dailySalary"):
            morceaux.append(f"{item['dailySalary']} / jour")
        # L'API sépare le montant du symbole par une espace insécable.
        return " · ".join(morceaux).replace("\u00a0", " ")

    def _parse(self, item: dict) -> RawOffer | None:
        identifiant = str(item.get("id") or "").strip()
        titre = (item.get("title") or "").strip()
        if not identifiant or not titre:
            return None
        lieu = item.get("location") or {}
        entreprise = item.get("company") or {}
        description = _texte(item.get("description"))
        profil = _texte(item.get("candidateProfile"))
        if profil:
            description = f"{description}\n\nProfil recherché\n{profil}".strip()
        competences = [s.get("name", "") for s in (item.get("skills") or []) if s.get("name")]
        if competences:
            description = f"{description}\n\nCompétences : {', '.join(competences)}".strip()

        metier = ((item.get("job") or {}).get("slug") or "").strip()
        annonce = (item.get("slug") or "").strip()
        url = DETAIL_URL.format(metier=metier, annonce=annonce) if metier and annonce else ""
        return RawOffer(
            source=self.name,
            source_id=identifiant,
            title=titre,
            company=(entreprise.get("name") or "").strip(),
            location=(lieu.get("shortLabel") or lieu.get("label") or "").strip(),
            description=description,
            url=url,
            contract_type=self._contrat(item.get("contracts")),
            salary_text=self._salaire(item),
            remote=item.get("remoteMode") == "full",
            published_at=parse_published(item.get("publishedAt")),
        )

    @staticmethod
    def recherches(profile: dict) -> list[tuple[str, str]]:
        """Les URL interrogées, sans rien appeler : (libellé, URL).

        Fonction pure, donc vérifiable sans réseau ET sans client bouchonné.
        """
        def url(**params) -> str:
            return f"{SEARCH_URL}?{urlencode({**params, 'itemsPerPage': RESULTATS_PAR_REQUETE})}"

        return [
            (f"{kw} / Auvergne-Rhône-Alpes", url(searchKeywords=kw, locationKeys=REGION_LYON))
            for kw in requetes_locales(profile)
        ] + [
            # Recherche nationale en télétravail complet : pas de lieu, c'est
            # volontaire. Les offres hors de France sont écartées à la lecture.
            (f"{kw} / télétravail complet", url(searchKeywords=kw, remoteMode="full"))
            for kw in requetes_teletravail(profile)
        ]

    @staticmethod
    def _annonces(data) -> list[dict]:
        """La liste des annonces, que la réponse soit une liste ou une enveloppe Hydra."""
        if isinstance(data, dict):
            data = data.get("hydra:member") or []
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    def fetch(self, profile: dict) -> ConnectorResult:
        result = ConnectorResult()
        with self.client() as client:
            for libelle, url in self.recherches(profile):
                try:
                    resp = client.get(url, headers={"Accept": "application/json"})
                    resp.raise_for_status()
                    for item in self._annonces(resp.json()):
                        # La recherche télétravail est mondiale (« Maroc » relevé
                        # le 26/12/2026) : seules les offres françaises sont gardées.
                        pays = ((item.get("location") or {}).get("countryCode") or "FR").upper()
                        if pays != "FR":
                            continue
                        offer = self._parse(item)
                        if offer:
                            result.offers.append(offer)
                except Exception as exc:  # noqa: BLE001
                    result.errors.append(f"Recherche « {libelle} » : {resume_erreur(exc)}")

        result.offers = dedupe_raw(result.offers)
        if not result.offers and not result.errors:
            result.errors.append(aucune_offre("le format de l'API Free-Work a peut-être changé."))
        return result
