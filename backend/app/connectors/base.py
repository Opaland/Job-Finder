"""Socle commun des connecteurs de sites d'emploi.

Chaque connecteur renvoie une liste de RawOffer normalisées. Un connecteur qui
échoue (clé absente, site indisponible, format changé) ne bloque jamais le scan :
l'erreur est enregistrée dans les statistiques du scan.
"""
from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import httpx

from ..services.textutils import naif

logger = logging.getLogger("jobfinder.connecteurs")

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "fr-FR,fr;q=0.9",
}


@dataclass
class RawOffer:
    source: str
    source_id: str
    title: str
    company: str = ""
    location: str = ""
    description: str = ""
    url: str = ""
    contract_type: str = ""
    salary_text: str = ""
    remote: bool = False
    published_at: datetime | None = None


@dataclass
class ConnectorResult:
    offers: list[RawOffer] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def parse_published(value) -> datetime | None:
    """Date de publication ISO d'une API (suffixe Z accepté), en heure de Paris.

    Les heures de l'application sont toutes naïves (voir models.local_now) :
    `naif()` CONVERTIT vers Europe/Paris avant de retirer le fuseau. Retirer le
    fuseau sans convertir décalait les dates de 2 heures — l'APEC répond en
    « +0000 » — et faisait changer de jour toute offre publiée après 22 h UTC,
    donc changer de place dans le tri « les plus récentes ».
    """
    if not value:
        return None
    try:
        return naif(datetime.fromisoformat(str(value).replace("Z", "+00:00")))
    except ValueError:
        return None


# Requêtes par défaut, utilisées quand le profil n'en définit pas.
#
# Les intitulés FRANÇAIS passent devant : mesuré sur HelloWork le 12/12/2026,
# « quality assurance » ramenait 5 offres contre 132 pour « assurance qualité »,
# et une offre pertinente (« Ingénieur Assurance Qualité - Software R&D »)
# manquait à l'appel. Les DSI, mutuelles, industriels et acteurs de la santé
# lyonnais parlent de « recette » et de « qualification », pas de « QA ».
DEFAULT_QUERIES = [
    "test manager", "responsable recette", "responsable qualification",
    "qualité logicielle", "QA", "assurance qualité", "testeur", "quality assurance",
]
# Les défauts d'AVANT le 26/12/2026, tels que le seed les a écrits dans le
# profil de chaque base existante. Sert uniquement à reconnaître un profil
# jamais personnalisé pour le mettre à niveau (services/seeding.py).
ANCIENNES_REQUETES_PAR_DEFAUT = ["test manager", "QA", "responsable test", "testeur", "quality assurance"]

# Budget de requêtes par scan pour une source SANS clé. Avant, chaque connecteur
# tronquait la liste à sa façon (3 pour HelloWork, 4 pour l'APEC) : la cinquième
# requête du profil n'était envoyée NULLE PART, et rien dans l'écran Profil ne
# le disait. Une seule borne, affichée telle quelle dans l'interface.
REQUETES_MAX = 8
# Variantes « télétravail complet », nationales : les deux premières suffisent
# (le télétravail intégral reste rare sur ces postes).
REQUETES_TELETRAVAIL_MAX = 2


def profile_queries(profile: dict) -> list[str]:
    """Requêtes de scan du profil, ou les défauts si rien n'est configuré."""
    queries = [q.strip() for q in (profile.get("search_queries") or []) if isinstance(q, str) and q.strip()]
    return queries or list(DEFAULT_QUERIES)


def requetes_locales(profile: dict) -> list[str]:
    """Les requêtes réellement envoyées autour de Lyon par une source sans clé."""
    return profile_queries(profile)[:REQUETES_MAX]


def requetes_teletravail(profile: dict) -> list[str]:
    """Les requêtes déclinées en recherche nationale « télétravail complet »."""
    return profile_queries(profile)[:REQUETES_TELETRAVAIL_MAX]


# Ce que veut dire un code HTTP, du point de vue de l'utilisateur.
EXPLICATIONS_HTTP = {
    401: "authentification refusée — si cette source utilise une clé, vérifie-la dans le .env",
    403: "accès refusé par le site (blocage anti-robot, ou domaine non autorisé par ton réseau)",
    404: "adresse introuvable — l'API de la source a probablement changé",
    429: "quota dépassé — trop de requêtes, réessaie plus tard",
    500: "le site est en panne", 502: "le site est en panne",
    503: "site en maintenance ou surchargé", 504: "le site n'a pas répondu à temps",
}


# Préfixe des messages « la source a répondu, mais je n'en tire rien ». Ce n'est
# pas une panne : c'est un format qui a changé, et c'est le cas le plus sournois
# (le scan se termine normalement). Le diagnostic s'appuie sur ce préfixe pour
# le distinguer d'un échec réseau — d'où une constante plutôt qu'une phrase libre.
AUCUNE_OFFRE = "Aucune offre extraite"


def aucune_offre(precision: str) -> str:
    return f"{AUCUNE_OFFRE} : {precision}"


def resume_erreur(exc: Exception) -> str:
    """Phrase française courte pour une erreur réseau d'un connecteur.

    `str(httpx.HTTPStatusError)` tient sur deux lignes et renvoie vers une page
    MDN en anglais : illisible dans l'onglet Sources, qui affiche ces messages
    tels quels. Tous les connecteurs passent par ici.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return f"HTTP {code} — {EXPLICATIONS_HTTP.get(code, 'réponse inattendue du site')}"
    if isinstance(exc, httpx.TimeoutException):
        return "délai dépassé — le site n'a pas répondu dans les temps"
    if isinstance(exc, httpx.TransportError):
        return "connexion impossible — réseau, DNS ou site injoignable"
    return str(exc).splitlines()[0][:200]


# Capture des réponses brutes : dossier cible, ou None (comportement normal).
# Tous les connecteurs passent par Connector.client() — un seul point d'accroche
# suffit donc à figer ce que les sources renvoient vraiment, sans les modifier.
_dossier_capture: Path | None = None


@contextmanager
def capture_reponses(dossier: Path):
    """Enregistre dans `dossier` chaque réponse HTTP reçue par les connecteurs.

    Sert à constituer des fixtures à partir de vraies réponses (validation V1) :
    les tests des connecteurs ne tournent aujourd'hui que sur des payloads écrits
    à la main d'après la documentation des API.

    C'est l'appelant qui nomme le dossier — un par exécution, sinon deux
    diagnostics successifs mélangeraient leurs captures.
    """
    global _dossier_capture
    dossier.mkdir(parents=True, exist_ok=True)
    precedent = _dossier_capture
    _dossier_capture = dossier
    try:
        yield dossier
    finally:
        _dossier_capture = precedent


# Une capture est faite pour être relue, jointe à un rapport de bug, partagée.
# Rien de secret ne doit y figurer : Adzuna passe ses clés dans l'URL et France
# Travail renvoie un jeton dans le corps de la réponse d'authentification.
PARAMS_SENSIBLES = frozenset({
    "app_id", "app_key", "api_key", "apikey", "key", "token", "access_token",
    "client_id", "client_secret", "secret", "password",
})
MASQUE = "MASQUE"

_CHAMPS_SECRETS = re.compile(
    r'("(?:access_?token|refresh_?token|id_?token|api_?key|client_?secret|apikey)"\s*:\s*")[^"]*(")',
    re.IGNORECASE,
)
# « Authorization: Bearer xxx » recopié dans un corps de réponse.
_JETONS_A_LEXECUTION = re.compile(rb"(Bearer\s+)[A-Za-z0-9._\-]{8,}", re.IGNORECASE)


def _url_masquee(url: httpx.URL) -> str:
    """URL sans ses paramètres sensibles, pour le fichier descriptif."""
    base = f"{url.scheme}://{url.host}{url.path}"
    items = url.params.multi_items()
    if not items:
        return base
    query = "&".join(
        f"{cle}={MASQUE if cle.lower() in PARAMS_SENSIBLES else valeur}" for cle, valeur in items
    )
    return f"{base}?{query}"


def _valeurs_sensibles() -> list[bytes]:
    """Les secrets réellement configurés, du plus long au plus court.

    Masquer par NOM de champ ne suffit pas : une page d'erreur HTML qui recopie
    l'URL appelée, un JSON d'erreur, une réponse text/plain contenant un
    « Bearer … » laissaient passer la clé. On efface donc les valeurs elles-mêmes,
    quel que soit le format de la réponse.
    """
    from ..config import settings

    champs = (
        "ft_client_id", "ft_client_secret", "adzuna_app_id", "adzuna_app_key",
        "rapidapi_key", "wttj_algolia_api_key", "smtp_user", "smtp_password",
    )
    valeurs = {str(getattr(settings, champ, "") or "") for champ in champs}
    # En dessous de 8 caractères, le risque de masquer du texte anodin dépasse
    # le gain (et aucune clé d'API réelle n'est si courte).
    return sorted((v.encode("utf-8") for v in valeurs if len(v) >= 8), key=len, reverse=True)


def _corps_masque(reponse: httpx.Response) -> bytes:
    """Corps de réponse, secrets effacés — quel que soit le type de contenu."""
    contenu = reponse.content
    for secret in _valeurs_sensibles():
        contenu = contenu.replace(secret, MASQUE.encode("utf-8"))
    # Jetons obtenus à l'exécution (donc absents de la configuration).
    contenu = _JETONS_A_LEXECUTION.sub(rf"\1{MASQUE}".encode("utf-8"), contenu)
    if "json" in reponse.headers.get("content-type", ""):
        try:
            contenu = _CHAMPS_SECRETS.sub(rf"\1{MASQUE}\2", contenu.decode("utf-8")).encode("utf-8")
        except UnicodeDecodeError:
            pass
    return contenu


def _extension(reponse: httpx.Response) -> str:
    type_contenu = reponse.headers.get("content-type", "")
    if "json" in type_contenu:
        return "json"
    if "html" in type_contenu:
        return "html"
    return "txt"


def _enregistrer_reponse(reponse: httpx.Response) -> None:
    """Hook httpx : écrit la réponse sur le disque. N'échoue jamais le scan."""
    if _dossier_capture is None:
        return
    try:
        # Les hooks de réponse sont appelés avant la lecture du corps.
        reponse.read()
        url = reponse.request.url
        nom = re.sub(r"[^a-zA-Z0-9_-]+", "-", f"{url.host}{url.path}").strip("-")[:80]
        # Pas de with_suffix ici : « algolia.net-1-indexes » se ferait amputer
        # de tout ce qui suit le dernier point.
        rang = len(list(_dossier_capture.glob("*.meta.txt")))
        base = _dossier_capture / f"{rang:02d}-{nom}"
        base.with_name(f"{base.name}.{_extension(reponse)}").write_bytes(_corps_masque(reponse))
        base.with_name(f"{base.name}.meta.txt").write_text(
            f"{reponse.request.method} {_url_masquee(url)}\n"
            f"HTTP {reponse.status_code}\n"
            f"content-type: {reponse.headers.get('content-type', '')}\n"
            f"{len(reponse.content)} octets\n"
            f"(clés et jetons remplacés par « {MASQUE} » — capture destinée à être partagée)\n",
            encoding="utf-8",
        )
    except Exception:  # noqa: BLE001 — une capture ratée ne casse pas un scan
        logger.exception("Capture de la réponse brute impossible")


RETRIES_RESEAU = 2


def client_http(timeout: int = 30) -> httpx.Client:
    """Le client HTTP du projet — un seul, pour les connecteurs ET l'enrichissement.

    Deux besoins que httpx ne sait pas satisfaire ensemble :

    - `retries` (nouvelles tentatives sur les erreurs de CONNEXION seulement,
      jamais sur un 4xx/5xx reçu, pour ne pas aggraver un blocage anti-robot)
      n'existe que sur un transport construit à la main ;
    - la lecture de HTTPS_PROXY / no_proxy, elle, n'a lieu QUE si httpx fabrique
      son transport lui-même — passer `transport=` la désactive entièrement.

    Passer par `mounts` prend les deux : httpx ajoute ses propres montages
    déduits de l'environnement (le proxy, et les exclusions de no_proxy montées
    en direct), et notre transport sert de recours pour tout le reste.
    Précédemment le proxy était relu à la main dans un `transport=` : les
    exclusions de no_proxy sautaient, et TOUT partait au proxy — y compris ce
    qui devait rester en direct. (`retries` est de toute façon ignoré par httpx
    dès qu'un proxy est utilisé : il ne passe pas l'option à httpcore.HTTPProxy.)
    """
    return httpx.Client(
        headers=DEFAULT_HEADERS,
        timeout=timeout,
        follow_redirects=True,
        mounts={"all://": httpx.HTTPTransport(retries=RETRIES_RESEAU)},
        event_hooks={"response": [_enregistrer_reponse]},
    )


class Connector:
    """Interface d'un connecteur. `name` est l'identifiant technique, `label` le nom affiché."""

    name = "base"
    label = "Base"
    needs_key = False
    # Vrai si la source ne livre qu'un extrait ET que la page publique de
    # l'offre porte l'annonce entière, lisible sans navigateur : le scan va
    # alors la chercher (services/scan.py, `enrichir_offres_courtes`). Faux
    # pour l'APEC, dont la page de détail ne rend que son bandeau de cookies.
    description_sur_la_page = False

    def is_configured(self) -> bool:
        return True

    def fetch(self, profile: dict) -> ConnectorResult:  # pragma: no cover - interface
        raise NotImplementedError

    def client(self) -> httpx.Client:
        return client_http()


def dedupe_raw(offers: list[RawOffer]) -> list[RawOffer]:
    """Dédoublonne par (source, source_id) au sein d'un même connecteur."""
    seen: set[tuple[str, str]] = set()
    out = []
    for offer in offers:
        key = (offer.source, offer.source_id)
        if key in seen:
            continue
        seen.add(key)
        out.append(offer)
    return out
