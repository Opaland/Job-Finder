"""Moteur de classement des offres par rapport au profil.

Le score (0-100) est déterministe et explicable. Il est ensuite éventuellement
affiné par l'IA locale (Claude Code CLI) pour les meilleures offres.

Barème :
  - Adéquation du poste (titre)        : 0 à 40
  - Compétences en commun avec le CV   : 0 à 25 (neutralisé si la description
    est un simple extrait : les cinq autres critères sont alors repondérés sur 100)
  - Niveau / séniorité                 : 0 à 10
  - Localisation (Lyon / remote)       : 0 à 15
  - Type de contrat                    : 0 à 5
  - Secteur déjà pratiqué              : 0 à 5

Un poste clairement hors QA ou junior/stage voit son score plafonné.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .marche import montants_annuels
from .textutils import contains_word, normalize

# Version du barème. À INCRÉMENTER à chaque changement qui modifie les scores :
# au démarrage suivant, toutes les offres déjà en base sont recalculées
# (services/seeding.py) — sans cela elles gardent leur ancien score jusqu'à ce
# que l'utilisateur pense à cliquer « Recalculer » dans son profil.
#   2 — 27/12/2026 : critère compétences neutralisé sur un extrait, intitulés
#       français, intitulés ambigus, géographie par code de département.
SCORING_VERSION = 2

# Titres qui correspondent au métier actuel de Cédric : score maximal.
CORE_TITLES = [
    "test manager", "qa manager", "qa lead", "lead qa", "test lead", "lead test",
    "responsable test", "responsable des tests", "responsable qa",
    "responsable qualite logicielle", "responsable qualite logiciel",
    "responsable recette", "responsable de la recette", "responsable ivvq",
    "responsable pole test", "responsable du pole test",
    "responsable equipe test", "responsable de l equipe test",
    "head of qa", "directeur qa", "director qa", "manager qa",
    "directeur qualite logicielle", "directeur test", "directeur du test",
    "directeur des tests", "directeur du testing", "quality engineering manager",
    "test center", "tcoe", "coach test", "coach qa",
]

# Postes QA proches mais pas identiques au poste actuel.
NEAR_TITLES = [
    "qa engineer", "ingenieur qa", "qa automation",
    "testeur", "test analyst", "analyste de test", "analyste test",
    "consultant test", "consultant qa", "expert test", "expert qa",
    "release manager", "sdet", "test automation",
    "pilote de test", "pilote des tests", "pilote test", "pilote de recette",
    "chef de projet test", "chef de projet recette",
    "coordinateur de test", "coordinateur des tests", "coordinateur test",
    "coordinateur recette", "coordinateur de recette",
    "coordinatrice de test", "coordinatrice des tests", "coordinatrice recette",
    "practice manager test", "practice manager qa",
]

# Intitulés AMBIGUS : ils désignent aussi bien la qualité / la validation
# industrielles (usine ISO 9001, pharmacie, électronique, automatisme) que la
# QA logicielle. Ils ne valent leur palier que si l'offre porte au moins un
# indice logiciel (SOFTWARE_HINTS) — y compris quand ils viennent des titres
# visés du profil. Mesuré avant cette règle : un « Quality Manager » d'usine à
# Lyon valait 84 (pépite), un « Ingénieur test et validation électronique » 66.
AMBIGUOUS_CORE_TITLES = [
    "quality manager", "quality assurance manager", "head of quality",
    "responsable qualite", "responsable assurance qualite",
    "responsable validation", "responsable qualification",
    "responsable de la qualification", "responsable homologation",
]
AMBIGUOUS_NEAR_TITLES = [
    "ingenieur test", "ingenieur de test", "ingenieur validation",
    "ingenieur qualification", "quality engineer", "quality assurance",
    "automaticien", "automation engineer", "chef de projet qualification",
]
_AMBIGUS = frozenset(AMBIGUOUS_CORE_TITLES + AMBIGUOUS_NEAR_TITLES)

# Ce qui prouve qu'on parle de logiciel. Volontairement absents, car présents
# dans des annonces industrielles : « informatique » (« maîtrise de l'outil
# informatique »), « recette » seul (agroalimentaire), « api » (principe actif
# en pharmacie), « web » (« notre site web »), « qa » (assurance qualité pharma).
SOFTWARE_HINTS = [
    "logiciel", "logicielle", "software", "applicatif", "applicative",
    "application web", "applications web", "application mobile", "applications mobiles",
    "systeme d information", "systemes d information", "dsi", "saas", "devops",
    "ci/cd", "agile", "scrum", "sprint", "backlog", "product owner", "user story",
    "developpeur", "developer", "testeur", "tester", "istqb", "test automation",
    "qa automation", "non-regression", "non regression", "recette fonctionnelle",
    "recette applicative", "recette utilisateur", "cahier de recette", "uat",
    "selenium", "cypress", "playwright", "postman", "jira",
]

# Indices QA génériques (dans le titre ou la description).
QA_HINTS = [
    "qa", "test", "testing", "qualite logicielle", "quality assurance", "recette",
    "homologation", "ivvq", "quality engineering", "qe",
]
# Mots courants hors logiciel (« qualification des équipements », « validation
# des procédés ») : indices QA seulement DANS LE TITRE et seulement si l'offre
# porte un indice logiciel. Jamais depuis la seule description — sinon toute
# annonce de développeur parlant de « validation » échapperait au plafond.
CONTEXTUAL_QA_HINTS = ["qualification", "validation"]

MANAGEMENT_HINTS = [
    "management", "manager", "encadrement", "pilotage", "equipe", "team lead",
    "leadership", "gouvernance", "strategie de test", "roadmap", "recrutement",
]

JUNIOR_FLAGS = ["junior", "stage", "stagiaire", "alternance", "alternant", "apprenti", "apprentissage", "internship", "intern "]

REMOTE_HINTS = [
    "full remote", "100% remote", "100 % remote", "full-remote", "teletravail complet",
    "teletravail total", "remote", "teletravail",
]

# Pondérations par défaut (modifiables dans Profil & CV). Le score final est
# toujours ramené sur 100, quel que soit le total des pondérations.
DEFAULT_WEIGHTS = {
    "titre": 40,
    "competences": 25,
    "seniorite": 10,
    "localisation": 15,
    "contrat": 5,
    "secteur": 5,
}
# Barème interne de chaque critère (l'échelle sur laquelle les fonctions notent).
_BASE_MAX = dict(DEFAULT_WEIGHTS)


@dataclass
class ScoreResult:
    score: float = 0.0
    breakdown: list[dict] = field(default_factory=list)

    def add(self, label: str, points: float, maximum: float, detail: str):
        # Le score additionne les points TELS QU'AFFICHÉS (une décimale) : le
        # détail somme ainsi exactement au score, même quand la repondération
        # (critère neutralisé, pondérations personnalisées) donne des parts
        # qui ne tombent pas rond.
        affiche = round(points, 1)
        self.breakdown.append({"label": label, "points": affiche, "max": maximum, "detail": detail})
        self.score += affiche


# Sous ce nombre de caractères, une description est un extrait, pas une
# annonce : HelloWork ne donne souvent qu'une ligne (« CDI · Lyon - 69 »),
# l'APEC tronque à 283 caractères. Une annonce réelle qui énumère un
# environnement technique dépasse toujours ce seuil (~60 mots). En dessous, on
# ne peut ni juger les compétences ni trancher un intitulé ambigu.
_DESCRIPTION_TROP_COURTE = 400


def _has_software_hint(text_norm: str) -> bool:
    return any(contains_word(text_norm, h) for h in SOFTWARE_HINTS)


def _title_score(title_norm: str, desc_norm: str, target_titles: list[str]) -> tuple[float, str]:
    logiciel = _has_software_hint(title_norm + " " + desc_norm)
    ambigu = None
    paliers = [
        (40, [normalize(x) for x in target_titles] + CORE_TITLES + AMBIGUOUS_CORE_TITLES,
         "Intitulé « {} » : c'est le métier que tu exerces déjà."),
        (26, NEAR_TITLES + AMBIGUOUS_NEAR_TITLES, "Intitulé proche de ton métier ({})."),
    ]
    for points, titres, phrase in paliers:
        for t in titres:
            if not t or not contains_word(title_norm, t):
                continue
            if t in _AMBIGUS and not logiciel:
                ambigu = ambigu or t
                continue
            return points, phrase.format(t)
    if ambigu and len(desc_norm) >= _DESCRIPTION_TROP_COURTE:
        return 0, (
            f"Intitulé « {ambigu} » mais aucun indice logiciel dans l'offre : "
            "poste de qualité / validation industrielle, pas de QA logicielle."
        )
    if any(contains_word(title_norm, h) for h in QA_HINTS) or (
        logiciel and any(contains_word(title_norm, h) for h in CONTEXTUAL_QA_HINTS)
    ):
        return 16, "Le titre mentionne le test / la QA sans être un poste de management."
    if ambigu:
        return 6, (
            f"Intitulé « {ambigu} » ambigu (qualité industrielle ou logicielle ?) : "
            "description trop courte pour trancher."
        )
    if any(contains_word(desc_norm, h) for h in QA_HINTS):
        return 6, "Le poste n'est pas un poste QA, mais la description parle de test/qualité."
    return 0, "Poste hors du domaine QA/test."


def _skills_score(desc_norm: str, title_norm: str, skills: list[str]) -> tuple[float, str]:
    text = title_norm + " " + desc_norm
    hits = [s for s in skills if contains_word(text, s)]
    # Rendement décroissant : 1 compétence = ~5 pts, 4 = ~15, 9+ = 25.
    points = min(25.0, 25.0 * math.sqrt(len(hits)) / 3.0)
    if hits:
        shown = ", ".join(hits[:8]) + ("…" if len(hits) > 8 else "")
        return points, f"{len(hits)} compétence(s) de ton CV citée(s) : {shown}"
    return 0, "Aucune compétence de ton CV citée dans l'offre."


def _seniority_score(title_norm: str, desc_norm: str) -> tuple[float, str, bool]:
    junior = any(h in title_norm for h in JUNIOR_FLAGS)
    if junior:
        return 0, "Poste junior / stage / alternance : en dessous de ton niveau.", True
    text = title_norm + " " + desc_norm
    mgmt_hits = sum(1 for h in MANAGEMENT_HINTS if contains_word(text, h))
    senior = contains_word(text, "senior") or contains_word(text, "confirme") or contains_word(text, "expert")
    if mgmt_hits >= 2:
        return 10, "Dimension management/pilotage explicite : aligné avec tes 15 ans d'expérience.", False
    if mgmt_hits == 1 or senior:
        return 7, "Poste senior ou avec une part de pilotage.", False
    return 4, "Niveau non précisé dans l'offre.", False


# --- Géographie -----------------------------------------------------------
# Le département du Rhône, et ceux du bassin (au-delà du rayon souhaité, mais
# dans la région). Mêmes départements que la recherche APEC (connectors/apec.py).
_DEPARTEMENT_LOCAL = "69"
_DEPARTEMENTS_REGION = frozenset({"69", "01", "38", "42"})
# Un nom de département ne compte que s'il est un MOT ENTIER du libellé
# (« Lyon, Rhône », « Bourg-en-Bresse - Ain ») : « Bouches-du-Rhône »,
# « Loire-Atlantique » ou « Haute-Loire » n'en sont pas.
_NOMS_DEPARTEMENTS = {"rhone": "69", "ain": "01", "isere": "38", "loire": "42"}
# La région entière : acceptable, mais pas au niveau de Lyon (elle va
# d'Aurillac à Annecy). Retirée du libellé avant toute autre lecture, pour que
# « rhone » n'y soit jamais lu comme le département.
_REGION = re.compile(r"auvergne[ -]rhone[ -]alpes|rhone[ -]alpes|auvergne")
# Régions dont le nom contient celui d'un département du bassin, en mots séparés.
_FAUSSES_LOIRE = re.compile(r"pays de la loire|val de loire")
# « Lyon 03 », « Paris 1er », « Marseille 13e » : un arrondissement, pas un
# code de département (« Paris 01 - 75 » n'est pas dans l'Ain).
_ARRONDISSEMENT = re.compile(r"\b(lyon|paris|marseille) \d{1,2}(?:er|eme|e)?(?![a-z0-9])")
_CODE_POSTAL = re.compile(r"(?<![a-z0-9])(\d{2})\d{3}(?![a-z0-9])")
_CODE_DEPARTEMENT = re.compile(r"(?<![a-z0-9])(\d{2})(?![a-z0-9])")
# Mots-clés du profil qui sont aussi un département hors région : ils ne
# désignent la ville que s'ils sont le premier mot du libellé (« Vienne »,
# « Vienne (38) », « 38 - Vienne »), jamais derrière une autre ville
# (« Poitiers - Vienne »). Le libellé arrive normalisé : virgules et
# parenthèses ont déjà disparu, seuls les mots restent.
_VILLES_HOMONYMES_D_UN_DEPARTEMENT = frozenset({"vienne"})
# Communes du bassin d'emploi lyonnais que les sources nomment souvent sans
# code de département. Reconnues quel que soit le profil : les mots-clés de
# Cédric vivent dans sa base, pas dans le seed — une correction du seed seul
# ne changerait rien pour lui.
COMMUNES_BASSIN_LYONNAIS = [normalize(c) for c in (
    "Villefranche-sur-Saône", "Marcy-l'Étoile", "Bourgoin-Jallieu", "Saint-Quentin-Fallavier",
    "L'Isle-d'Abeau", "Genas", "Décines", "Champagne-au-Mont-d'Or", "La Tour-de-Salvagny",
    "Sainte-Foy-lès-Lyon", "Corbas", "Saint-Genis-Laval", "Vénissieux", "Villeurbanne",
)]


def _lire_lieu(location_norm: str) -> tuple[str, list[str], set[str], bool]:
    """Lit un libellé de lieu normalisé : (texte sans région, mots, codes de
    département, région Auvergne-Rhône-Alpes citée ?)."""
    lieu, regions = _REGION.subn(" ", _FAUSSES_LOIRE.sub(" ", location_norm))
    lieu = _ARRONDISSEMENT.sub(r"\1", lieu)
    codes = set(_CODE_POSTAL.findall(lieu)) | set(_CODE_DEPARTEMENT.findall(lieu))
    mots = [m for m in lieu.split() if m != "-" and not m.isdigit()]
    codes |= {_NOMS_DEPARTEMENTS[m] for m in mots if m in _NOMS_DEPARTEMENTS}
    return lieu, mots, codes, regions > 0


def _est_local(lieu: str, mots: list[str], codes: set[str], location_keywords: list[str]) -> bool:
    if _DEPARTEMENT_LOCAL in codes:
        return True
    if codes and not codes & _DEPARTEMENTS_REGION:
        # Le code tranche : « Vienne (86) », « Saint-Priest (07) » ne sont pas ici.
        return False
    for mot in [normalize(k) for k in location_keywords if k] + COMMUNES_BASSIN_LYONNAIS:
        if mot.isdigit() or mot in _NOMS_DEPARTEMENTS:
            continue  # lus exactement plus haut, jamais comme fragment
        if mot in _VILLES_HOMONYMES_D_UN_DEPARTEMENT:
            if mots[:1] == [mot]:
                return True
            continue
        if contains_word(lieu, mot):
            return True
    return False


def _location_score(
    location_norm: str, desc_norm: str, title_norm: str,
    location_keywords: list[str], remote_ok: bool, remote_flag: bool,
) -> tuple[float, str]:
    lieu, mots, codes, region = _lire_lieu(location_norm)
    text = location_norm + " " + desc_norm + " " + title_norm
    remote = remote_flag or any(h in text for h in [normalize(r) for r in REMOTE_HINTS[:6]])
    partial_remote = any(contains_word(text, h) for h in ["teletravail", "remote", "hybride"])
    if _est_local(lieu, mots, codes, location_keywords):
        return 15, "Poste dans ta zone (Lyon et alentours)."
    if remote and remote_ok:
        return 13, "Poste en télétravail complet : compatible avec ta recherche."
    if region or codes & _DEPARTEMENTS_REGION:
        return 8, "Poste dans la région Auvergne-Rhône-Alpes (au-delà du rayon souhaité)."
    if partial_remote and remote_ok:
        return 6, "Télétravail partiel mentionné, mais poste hors de ta zone."
    if not location_norm:
        return 5, "Localisation non précisée dans l'offre."
    return 1, "Poste hors de ta zone géographique, sans télétravail complet."


def _contract_score(contract_norm: str, desc_norm: str, contracts: list[str]) -> tuple[float, str]:
    wanted = [normalize(c) for c in contracts]
    text = contract_norm + " " + desc_norm
    if contains_word(text, "cdi") and any("cdi" in w for w in wanted):
        return 5, "CDI : correspond à ta recherche."
    if any(contains_word(text, k) for k in ["freelance", "independant", "portage", "mission"]) and any(
        w in ("freelance", "freelance / portage", "portage", "independant") or "freelance" in w for w in wanted
    ):
        return 5, "Mission freelance / portage : correspond à ta recherche."
    if contains_word(text, "cdd") or contains_word(text, "interim"):
        return 2, "CDD/intérim : pas ton premier choix."
    if not contract_norm:
        return 3, "Type de contrat non précisé."
    return 2, "Type de contrat différent de ta recherche."


def _sector_score(text_norm: str, sector_bonus: list[str]) -> tuple[float, str]:
    hits = [s for s in sector_bonus if contains_word(text_norm, normalize(s))]
    if hits:
        return 5, f"Secteur que tu connais déjà : {', '.join(hits[:4])}."
    return 2, "Secteur nouveau pour toi (ta recherche reste ouverte à tous les secteurs)."


# --- Type d'employeur (informatif, 0 point) ---------------------------------
# Noms sans ambiguïté seulement (« Open », « Smile », « Spring » sont aussi des
# mots courants : écartés), cherchés dans le NOM de l'entreprise.
ESN_NAMES = [
    "capgemini", "sopra steria", "sogeti", "atos", "cgi", "alten", "altran", "akkodis",
    "aubay", "inetum", "devoteam", "apside", "astek", "ausy", "extia", "hardis",
    "econocom", "expleo", "scalian", "amaris", "alteca", "onepoint", "accenture",
    "infotel", "neosoft", "neo-soft", "viveris", "solutec", "celad", "kereval",
    "all4test", "acial", "davidson", "modis", "sii",
]
RECRUITER_NAMES = [
    "michael page", "page personnel", "hays", "robert walters", "expectra", "randstad",
    "adecco", "manpower", "externatic", "fed it", "kicklox", "lhh",
]
ESN_HINTS = ["esn", "ssii", "entreprise de services du numerique", "societe de services"]
RECRUITER_HINTS = ["cabinet de recrutement", "cabinet de conseil en recrutement"]
INTERMEDIARY_HINTS = [
    "pour notre client", "pour l un de nos clients", "pour un de nos clients",
    "chez notre client", "chez l un de nos clients", "pour le compte de notre client",
]


def _employer_type(company_norm: str, desc_norm: str) -> str | None:
    """Qui publie l'annonce ? None quand rien ne permet de le dire.

    Jamais pénalisant : une mission en ESN ou un poste confié à un cabinet
    reste une offre à regarder — mais Cédric lit l'annonce autrement (client
    final inconnu, intermédiaire dans la négociation).
    """
    for noms, indices, verdict in (
        (ESN_NAMES, [], "ESN (société de services) : le poste est probablement chez un client"),
        (RECRUITER_NAMES, [], "Cabinet de recrutement : l'employeur final n'est pas l'annonceur"),
        ([], ESN_HINTS, "ESN (société de services) : le poste est probablement chez un client"),
        ([], RECRUITER_HINTS, "Cabinet de recrutement : l'employeur final n'est pas l'annonceur"),
        ([], INTERMEDIARY_HINTS, "Intermédiaire (ESN ou cabinet) : le poste est chez un client"),
    ):
        trouve = next((n for n in noms if contains_word(company_norm, n)), None) or next(
            (i for i in indices if contains_word(desc_norm, i)), None)
        if trouve:
            return f"{verdict} — repéré par « {trouve} »."
    return None


def score_offer(offer: dict, profile: dict) -> ScoreResult:
    """Calcule le score d'une offre (dict normalisé) contre le profil (dict).

    Chaque critère note sur son barème interne, puis est mis à l'échelle des
    pondérations du profil ; le total est ramené sur 100.
    """
    res = ScoreResult()
    weights = {**DEFAULT_WEIGHTS, **{k: v for k, v in (profile.get("scoring_weights") or {}).items() if k in DEFAULT_WEIGHTS}}

    title_norm = normalize(offer.get("title", ""))
    desc_norm = normalize(offer.get("description", ""))
    # Description trop courte pour juger les compétences : le critère sort du
    # barème (pondération 0) et les cinq autres se partagent les 100 points.
    # Le noter 0 faisait mesurer au score la longueur du texte : le même
    # « Test Manager, Lyon, CDI » valait 69 en extrait et ~99 en annonce complète.
    skills_neutralized = len(desc_norm) < _DESCRIPTION_TROP_COURTE
    if skills_neutralized:
        weights["competences"] = 0
    total_weight = sum(weights.values()) or 1
    # Chaque critère est ramené à sa part sur 100 : le détail affiché somme
    # toujours au score final, quel que soit le total des pondérations.
    scale = 100.0 / total_weight

    def add_weighted(key: str, label: str, pts: float, why: str):
        share = weights[key] * scale
        scaled = pts * share / _BASE_MAX[key] if _BASE_MAX[key] else 0
        res.add(label, scaled, round(share, 1), why)

    location_norm = normalize(offer.get("location", ""))
    contract_norm = normalize(offer.get("contract_type", ""))
    company_norm = normalize(offer.get("company", ""))
    # Le nom d'entreprise en fait partie : les mots-clés exclus (« une entreprise
    # à éviter ») et les secteurs bonus doivent le voir même s'il n'est pas
    # répété dans le descriptif.
    full_norm = " ".join([title_norm, desc_norm, location_norm, company_norm])

    excluded = [normalize(k) for k in profile.get("excluded_keywords", []) if k]
    excluded_hit = next((k for k in excluded if k and contains_word(full_norm, k)), None)

    pts, why = _title_score(title_norm, desc_norm, profile.get("target_titles", []))
    add_weighted("titre", "Adéquation du poste", pts, why)
    qa_score = pts

    pts, why = _skills_score(desc_norm, title_norm, profile.get("skills", []))
    if skills_neutralized:
        why = (
            f"Description trop courte ({len(desc_norm)} caractères) pour juger les compétences : "
            "critère neutralisé, les autres critères sont repondérés sur 100."
            + (f" {why}" if pts else "")
        )
    add_weighted("competences", "Compétences du CV", pts, why)

    pts, why, is_junior = _seniority_score(title_norm, desc_norm)
    add_weighted("seniorite", "Niveau / séniorité", pts, why)

    pts, why = _location_score(
        location_norm, desc_norm, title_norm,
        profile.get("location_keywords", []), profile.get("remote_ok", True),
        bool(offer.get("remote")),
    )
    add_weighted("localisation", "Localisation", pts, why)

    pts, why = _contract_score(contract_norm, desc_norm, profile.get("contracts", []))
    add_weighted("contrat", "Contrat", pts, why)

    pts, why = _sector_score(full_norm, profile.get("sector_bonus", []))
    add_weighted("secteur", "Secteur", pts, why)

    # Plafonds : hors QA ou junior, l'offre reste listée mais ne peut pas être bien classée.
    if qa_score == 0:
        res.score = min(res.score, 20)
        res.breakdown.append(
            {"label": "Plafond", "points": 0, "max": 0,
             "detail": "Score plafonné à 20 : poste hors QA/test."}
        )
    elif is_junior:
        res.score = min(res.score, 30)
        res.breakdown.append(
            {"label": "Plafond", "points": 0, "max": 0,
             "detail": "Score plafonné à 30 : poste junior/stage/alternance."}
        )
    if excluded_hit:
        res.score = min(res.score, 10)
        res.breakdown.append(
            {"label": "Mot-clé exclu", "points": 0, "max": 0,
             "detail": f"Score plafonné à 10 : contient « {excluded_hit} » (mot-clé exclu dans ton profil)."}
        )

    employeur = _employer_type(company_norm, desc_norm)
    if employeur:
        res.breakdown.append({"label": "Type d'employeur", "points": 0, "max": 0, "detail": employeur})

    # Signalé, jamais pénalisé : une fourchette affichée est souvent
    # négociable, et l'absence de salaire (la majorité des offres) n'est pas
    # en soi un signal négatif — seul un chiffre affiché clairement sous le
    # minimum souhaité est digne d'être signalé.
    min_salary = profile.get("min_salary")
    if min_salary:
        montants = montants_annuels(offer.get("salary_text", ""))
        if montants and max(montants) < min_salary:
            res.breakdown.append({
                "label": "Salaire", "points": 0, "max": 0,
                "detail": (
                    f"Salaire affiché ({max(montants):,} €) sous ton minimum "
                    f"souhaité ({min_salary:,} €)."
                ).replace(",", " "),
            })

    res.score = round(min(100.0, max(0.0, res.score)), 1)
    return res


def combined_score(rule_score: float, ai_score: float | None) -> float:
    """Score final : moyenne règles/IA quand l'IA a donné un avis."""
    if ai_score is None:
        return round(rule_score, 1)
    return round(0.5 * rule_score + 0.5 * ai_score, 1)
