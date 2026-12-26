# Job Finder — guide pour Claude Code

Application **locale et mono-utilisateur** de recherche d'emploi QA pour Cédric Moretti
(Test Manager / QA Lead, Lyon). Backend FastAPI + SQLite, frontend React/Vite, français partout
(UI, messages, commits, commentaires).

## Commandes

```bash
# Backend (depuis backend/) — Windows : remplacer par venv\Scripts\python
python -m pytest tests/ -q              # tests (obligatoire avant tout push)
python -m uvicorn app.main:app --port 8000
python -m app.cli scan                  # scan + digest + rappel de la veille, sans interface
python -m app.cli rappel                # rappel des échéances de demain (idempotent)
python -m app.cli sources               # diagnostic des sources (OK / SUSPECT / KO)
python -m app.cli sources --brut        # + fige les réponses dans data/diagnostic/

# Frontend (depuis frontend/)
npm run dev                             # dev avec proxy /api -> :8000
npm run build                           # build servi par FastAPI (frontend/dist)
VITE_DEMO=1 npx vite build --base=/Job-Finder/demo/ --outDir=dist-demo   # build démo Pages

# Régénérer les verrous Python après avoir changé requirements*.txt — toujours
# avec Python 3.11 (comme la CI et l'image Docker), sinon les empreintes divergent.
# requirements.txt = dépendances de l'appli (Dockerfile, installer-linux.sh, start.bat).
# requirements-dev.txt = + pytest, pour lancer les tests (CI uniquement ; jamais
# dans l'appli déployée, voir issue #57).
pip install pip-tools
pip-compile --generate-hashes --output-file=backend/requirements-lock.txt backend/requirements.txt
pip-compile --generate-hashes --output-file=backend/requirements-dev-lock.txt backend/requirements-dev.txt
```

`start.bat` (racine) fait l'installation complète sous Windows ; `scan.bat` est fait pour le
Planificateur de tâches ; `installer-tache-quotidienne.bat` enregistre la tâche quotidienne
(modèle `tache-quotidienne.xml`, réveil du PC en veille à 07h25).

`deploiement/installer-linux.sh` + `job-finder.service` : installation sans Docker sur Raspberry Pi / vieux PC (venv, build, service systemd). `Dockerfile` + `docker-compose.yml` : déploiement NAS Synology x86 (README §9). L'image reproduit
l'arborescence du dépôt (`/app/backend`, `/app/frontend/dist`, `/app/data` en volume) — `config.py`
déduit la racine depuis `backend/app/`, ne pas casser cette hiérarchie. Sans la CLI `claude` dans
l'image (défaut), les routes IA renvoient leur 503 français et le scan saute l'affinage.

## Garde-fous qualité

- `bash scripts/verif.sh` (Windows : `scripts\verif.bat`) = syntaxe + tests + build + build
  démo, la même chose que la CI. `--rapide` : syntaxe + tests seulement. Un hook
  (`.claude/hooks/verif-avant-git.sh`) la lance automatiquement et **bloque** commit (rapide)
  et push (complet) si elle est rouge.
- `backend/tests/test_sources_reelles.py` appelle **vraiment** apec.fr, hellowork.com et la
  CLI `claude` (~25 s). Aucun client HTTP bouchonné dans toute la suite : ce qui se vérifie
  sans réseau passe par les fonctions pures `ApecConnector.payloads()` /
  `HelloWorkConnector.recherches()` et par la page réelle figée dans `tests/fixtures/`.
  Une source injoignable fait **ignorer** le test (avec la raison) ; une source qui répond
  mal le fait **échouer**.
- `python scripts/revue_ia.py` — revue du diff par la session Claude locale (check-list du
  projet, sortie JSON en français). `node scripts/smoke_ui.mjs` — parcours navigateur des
  9 onglets (Playwright). `python scripts/mesures.py [n]` — chronomètre les opérations
  coûteuses sur n offres générées (alerte au-delà d'une seconde).
  `python scripts/mutation.py [modules]` — test de mutation : injecte des fautes
  plausibles et vérifie que la suite les attrape. Repères actuels (Sprint 61, complétés
  le 07/12 ; scoring remesuré le 26/12 après recalibrage) : scoring 97 % (124/128 — 4
  mutants équivalents vérifiés à la main : ligne 383
  `sum(weights.values()) or 1` muté en `or 2` — avec `scoring_weights` tous à 0, le
  barème s'annule quel que soit son dénominateur de repli ; ligne 390 `if _BASE_MAX[key]
  else 0` muté en `else 1` — `_BASE_MAX[key]` ne vaut jamais 0 pour les six critères
  réels, son repli ne s'exécute jamais ; ligne 473 `min(100.0, …)` muté en
  `min(101.0, …)` — jamais atteint, chaque critère étant déjà plafonné à son propre
  maximum, la somme des parts repondérées valant 100 par construction ; ligne 473
  `round(…, 1)` muté en `round(…, 2)` — indifférent depuis que le score additionne les
  points déjà arrondis à une décimale du détail), textutils 94 %
  (16/17 — 1 mutant équivalent vérifié à la main : ligne 93 `titles_similar`, le `or`
  de `not ca or not cb` muté en `and` — avec un seul intitulé vide, retombe sur `False`
  de toute façon via `difflib.SequenceMatcher`, dont le ratio avec une chaîne vide est
  toujours 0),
  diagnostic 100 %, verrou 100 %, scan 96 % (80/83 — 3 mutants équivalents vérifiés à
  la main, dont un confirmé par test manuel : SQLAlchemy réabsorbe un `None` explicite
  dans le défaut `""` de la colonne, ce qui rend `raw.description or ""` indifférent à
  `and`), digest 92 % (96/104 — 8 mutants équivalents vérifiés à la main : deux
  retours anticipés de `daily_focus` redondants avec le garde propre de `push()`, et
  `COUNT(*) or 0`/`> 0` déjà garanti par SQLAlchemy ou par un garde englobant qui ne
  laisse jamais passer la valeur qui distinguerait la mutation), justificatif 18 % (le
  contenu réel est couvert ; la quasi-totalité des survivants porte sur la mise en page
  du PDF — hors de proportion avec l'enjeu, voir le commentaire dans
  test_justificatif.py), marche 91 % (91/100 — 9 mutants équivalents vérifiés à la
  main : limites de plausibilité salariale qui retombent de toute façon hors bornes
  dans les deux cas, `title`/`description` jamais `None` en pratique, `or 0` déjà
  garanti ailleurs), sauvegarde 90 % (47/52 — 5 équivalents ; mesuré depuis l'audit complet du 12/12, qui y a
  corrigé 2 vrais trous : la purge des copies de sécurité ne vérifiait pas que les
  copies gardées sont les plus RÉCENTES, et l'assertion de test comparait leur nombre
  à la constante du code testé ; module étendu le 26/12 avec la sauvegarde
  automatique — mutants équivalents vérifiés à la main : `delete=False`→`True` sur le
  fichier temporaire de `creer_sauvegarde` et des `unlink(missing_ok=True)`→`False`
  sur des fichiers qui existent toujours à cet endroit, ou dont l'erreur est de toute
  façon absorbée par le `except OSError` voisin). Un survivant =
  une ligne cassable sans que rien ne le signale — les neuf modules du projet sont
  désormais mesurés, chaque survivant restant documenté comme équivalent (preuve à
  la main, pas une excuse).
- Skills projet : `/verif` (vérification + correction jusqu'au vert), `/revue` (agent
  `revue-jobfinder` + revue IA, applique les correctifs), `/smoke` (test navigateur réel).
- **Panel de relecteurs** (`.claude/agents/`), à lancer en parallèle pour un audit large —
  chacun ne rend que des constats, aucun ne modifie de fichier : `chasseur-de-bugs`
  (défauts de correction), `avocat-de-cedric` (pièges d'usage, chiffres trompeurs),
  `gardien-des-donnees` (intégrité, fuites, dépôt public), `relecteur-de-tests` (ce que
  les tests prouvent vraiment), `architecte-du-code` (structure, code mort, dette),
  `ergonome-de-l-interface` (parcours, états vides, accessibilité, mobile),
  `exploitant-de-la-machine` (démarrage, tâche planifiée, sauvegardes, pannes silencieuses),
  `recruteur-lyonnais` (le seul qui juge la raison d'être : est-ce que ça aide vraiment à
  décrocher le poste ?). Hors panel, à lancer seul : `chasseur-de-tetes` (juge le marché
  caché et le module Pistes). **Coûteux** (8 agents en parallèle, ~100k tokens chacun) : réservé à
  un audit explicitement demandé comme global/complet, pas le réflexe par défaut pour vérifier
  un point précis — voir « Discipline de consommation » ci-dessous.
- Les règles détaillées vivent dans `.claude/rules/` (backend, frontend, qualité) : helpers
  partagés à réutiliser, règle absolue du scan, heures locales, simulation démo obligatoire.

## Discipline de consommation (tokens)

Cédric est sur l'abonnement Claude Pro, **sans clé API Anthropic séparée** : les sessions
Claude Code (développement) ET les appels IA de l'application elle-même
(`services/claude_ai.py`, via la CLI locale `claude`) tirent sur le **même quota hebdomadaire**.
Un usage mal réparti épuise ce quota avant la fin de la semaine.

- **Panel de 8 relecteurs** : le lancer en entier coûte ~800k tokens par passe (vérifié :
  deux passes complètes lors de l'audit du 30/09–02/10). Ne le relancer en entier que sur
  demande explicite d'« audit complet » ou équivalent — espacé d'au moins plusieurs semaines.
  Pour vérifier un point précis, un seul agent ciblé (ou une investigation directe au
  Grep/Read/Bash, sans agent) suffit presque toujours.
- **Sessions longues** : proposer `/compact` entre deux sujets sans rapport (ex. fin d'un
  audit avant d'attaquer un sprint) plutôt que de laisser le contexte s'accumuler — chaque
  tour d'une conversation très longue renvoie tout l'historique au modèle.
- **IA de l'application** (`ai_max_offers_per_scan`, `ai_min_rule_score` dans `config.py`) :
  chaque offre affinée au scan quotidien renvoie le CV complet (~1 600 tokens) à Claude.
  Ne pas remonter ces réglages sans mesurer l'effet sur le quota partagé — ils ont été
  resserrés une fois (15→8 offres, seuil 45→55) précisément pour cette raison.
- **Automatisation (hooks/Routines)** : préférer un hook (déterministe, coût nul) à un agent
  pour toute vérification mécanique répétée. Préférer la demande explicite à une Routine
  planifiée récurrente pour les audits larges : une Routine qui se déclenche sans besoin
  réel est justement le genre de dépense qu'on cherche à éviter.

## Architecture

- `backend/app/connectors/` — un fichier par site d'emploi (France Travail, Adzuna, JSearch,
  WTTJ, APEC, HelloWork, Free-Work). **État réel au dernier relevé** : Free-Work répond sans clé (API JSON publique, annonces entières) ; APEC (~181 offres) et HelloWork
  (~57) répondent sans clé ; WTTJ est en panne (403, clé Algolia publique invalide et plus
  exposée par le site) ; les trois autres attendent leurs clés dans `.env`. L'APEC tronque
  ses descriptions à 283 caractères et refuse la page de détail (401) — ce n'est pas un bug
  du connecteur, ne pas « réparer ». Contrat : `fetch(profile) -> ConnectorResult` ; un connecteur ne doit
  JAMAIS lever au-delà de son résultat (les erreurs vont dans `result.errors`, formatées avec
  `resume_erreur()` — jamais `str(exc)` brut, illisible dans l'UI). `capture_reponses()`
  (connectors/base.py) fige les réponses réelles pour en faire des fixtures.
- `backend/app/services/diagnostic.py` — « que renvoie vraiment chaque source ? ». Détecte la
  source qui *réussit à vide* (champ manquant sur toutes les offres), invisible pendant un scan.
- `backend/app/services/sauvegarde.py` — sauvegarde/restauration. `sauvegarde_automatique()` est
  appelée par `run_full_scan()` après chaque scan réussi : au plus une par jour, dans
  `settings.backup_dir` (défaut `data/sauvegardes`, `BACKUP_DIR` du .env), vérifiée
  (`PRAGMA integrity_check`) AVANT la rotation (7 quotidiennes + 1/semaine sur 8 semaines,
  fonction pure `sauvegardes_a_garder()`). Elle ne lève jamais (échec → journal d'activité, type
  `sauvegarde`, relu par `etat_sauvegardes()` pour l'alerte de l'onglet Sources) et la rotation ne
  touche que les fichiers au motif strict `MOTIF_AUTO`.
- `sources_en_panne()` (services/diagnostic.py) — panne durable = 3 scans terminés consécutifs en
  échec (erreurs et 0 offre) d'une source activée ; exposée par `/api/sources` (`en_panne`) et par
  la clé `sources_en_panne` du digest (tableau de bord + email).
- `backend/app/services/scoring.py` — score 0-100 déterministe et expliqué (breakdown en
  français). Toute modification doit passer par `rescore_offer()` (services/scan.py), utilisé par
  le scan, le recalcul global et l'enrichissement.
  `SCORING_VERSION` (scoring.py) est à **incrémenter à chaque changement qui modifie les
  scores** : au démarrage suivant, `mettre_a_niveau_scores()` (seeding.py) recalcule toutes
  les offres en base. Une pépite (`digest.gems`, `estPepite` côté front) = score ≥
  `GEM_SCORE` ET score confirmé (annonce ≥ 400 caractères ou avis IA).
- `backend/app/services/claude_ai.py` — IA via la CLI locale `claude` (session Claude Code de
  l'utilisateur, AUCUNE clé API Anthropic). Toujours prévoir le fallback CLI absente.
- `backend/app/services/rappels.py` — rappel de la veille (entretiens/actions de demain). Deux
  déclencheurs : l'appli web à 18 h (`scheduler.py`) et `cli scan`/`cli rappel` (donc `scan.bat`
  à 07h25) ; tous passent par `envoyer_rappel_une_fois()`, qui mémorise l'envoi dans le journal
  d'activité (type `rappel`, empreinte du contenu) — pas de nouvelle colonne, pas de doublon.
  La route `POST /api/digests/reminder` reste un envoi forcé (test manuel).
- `backend/app/services/digest.py` — digest + email du matin. `applications_this_week()` est LE
  comptage des candidatures de la semaine (jauge ET bilan) ; `classer_en_attente()` sépare
  « à relancer » de « sans réponse — à classer ? » (2 relances ou 30 j de silence : suggestion,
  jamais de changement de statut) ; une offre non traitée hors ligne n'est plus suggérée.
- `backend/app/services/scan.py` — orchestration. Règle absolue : **un scan ne ferme, ne
  supprime ni ne change jamais le statut d'une offre** ; disparition à la source =
  `still_online=False` seulement.
- `backend/app/services/pistes.py` + `routers/pistes.py` — « Pistes », le marché caché (réseau,
  cabinets, approche directe, candidatures spontanées). `pistes_a_traiter(db, maintenant)` ne
  fait que SUGGÉRER (action datée due, relance à 10 j une seule fois, reprise à 75 j pour une
  piste dormante ou un cabinet) : même règle que le scan, aucun statut ne change sans
  l'utilisateur. Les interactions de l'historique alimentent le justificatif France Travail
  (`demarches_reseau()`). Pas un CRM : le but est la prochaine action.
  Mutation (`python scripts/mutation.py pistes`) : 95 % (40/42 — 2 équivalents vérifiés à la
  main : `>` → `>=` ne fait que réaffecter une date égale à elle-même).
- `backend/seed/` — profil initial (CV, lettre type) chargé au premier démarrage.
- `frontend/src/demoApi.js` + `demoData.json` — mode démo GitHub Pages (`VITE_DEMO=1`), API
  simulée en mémoire ; toute nouvelle route API doit y être simulée ou renvoyer le message
  « disponible uniquement dans l'appli locale ».
- `data/` — SQLite + uploads, jamais versionné.

## Déploiement / CI

- `.github/workflows/ci.yml` — pytest + build frontend à chaque push. Installe le backend
  depuis `backend/requirements-dev-lock.txt` (`pip install --require-hashes`) : versions et
  empreintes figées, pas celles du jour d'une borne basse (issue #56) ; ce verrou inclut
  pytest, absent de `requirements-lock.txt` (celui de l'appli déployée — Dockerfile,
  installer-linux.sh, start.bat — qui n'a aucune raison d'embarquer un framework de test,
  issue #57). Régénérer les deux verrous après tout changement de `requirements*.txt`
  (commandes dans la section Commandes ci-dessus) ; le frontend a toujours son
  `package-lock.json`, installé par `npm ci`.
- `.github/workflows/pages.yml` — construit accueil (`site/`) + démo et pousse sur la branche
  `gh-pages` (ne pas utiliser actions/deploy-pages : le token n'a pas les droits d'activation).
  Site : https://opaland.github.io/Job-Finder/
- `.github/dependabot.yml` — pip hebdomadaire (backend), npm hebdomadaire groupé en une PR
  (frontend), docker hebdomadaire (images de base du `Dockerfile`), github-actions mensuel.

## Conventions

- Pas d'authentification ni de durcissement sécurité : app strictement locale (choix assumé de
  l'utilisateur) — ne pas exposer sur Internet.
- Statuts d'offre : voir `OFFER_STATUSES` (models.py) ; seul l'utilisateur change un statut.
- Les messages d'erreur API sont des phrases françaises actionnables (affichées telles quelles
  dans l'UI).
- Données personnelles (CV, lettre) : elles font partie du projet, dépôt public assumé par
  l'utilisateur — ne pas en ajouter de nouvelles sans son accord.
