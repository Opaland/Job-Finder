#!/bin/bash
# Hook PreToolUse (Bash) : bloque un `git commit` si les tests sont rouges, et un
# `git push` si tests OU builds sont rouges — la CI ne doit jamais découvrir un
# problème que ce hook pouvait attraper. Exit 2 = bloquant pour Claude Code.
#
# Ne se déclenche que sur un VRAI verbe git : une commande qui ne fait que
# mentionner « git push » (grep, echo, message de commit) passe sans vérification.
set -u

ENTREE="$(cat)"
RACINE="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"

# Extraction fiable de la commande (jq si présent, sinon Python — toujours
# disponible ici, c'est un projet Python). Jamais de sed glouton : il avalerait
# les autres champs du JSON.
if command -v jq >/dev/null 2>&1; then
  CMD="$(printf '%s' "$ENTREE" | jq -r '.tool_input.command // empty' 2>/dev/null)"
else
  for PY in python3 python py; do
    command -v "$PY" >/dev/null 2>&1 || continue
    CMD="$(printf '%s' "$ENTREE" | "$PY" -c \
      'import json,sys; print(json.load(sys.stdin).get("tool_input",{}).get("command",""))' 2>/dev/null)"
    break
  done
fi
[ -z "${CMD:-}" ] && exit 0

# Le verbe git doit être en début de commande ou après un séparateur de shell.
verbe_git() {
  printf '%s' "$CMD" | grep -Eq "(^|[;&|]|&&|\|\|)[[:space:]]*git[[:space:]]+$1([[:space:]]|$)"
}

if verbe_git push; then
  MODE=complet
elif verbe_git commit; then
  MODE=rapide
else
  exit 0
fi

# Vérifier l'arbre OÙ le commit a lieu, pas toujours le dépôt principal : un
# agent qui travaille dans un arbre de travail git (.claude/worktrees/…) faisait
# vérifier le dépôt principal — son commit passait ou cassait selon l'état d'un
# AUTRE arbre, et les suites lancées en parallèle s'y marchaient dessus.
# Constaté le 27/12/2026. Le dossier courant de la commande est dans l'entrée.
if command -v jq >/dev/null 2>&1; then
  DOSSIER="$(printf '%s' "$ENTREE" | jq -r '.cwd // empty' 2>/dev/null)"
fi
# « cd <dossier> && git commit » : c'est ce dossier-là qui compte.
CD_CIBLE="$(printf '%s' "$CMD" | sed -nE 's/^[[:space:]]*cd[[:space:]]+"?([^"&;|]+)"?[[:space:]]*(&&|;).*/\1/p' | sed -E 's/[[:space:]]+$//')"
[ -n "$CD_CIBLE" ] && [ -d "$CD_CIBLE" ] && DOSSIER="$CD_CIBLE"
if [ -n "${DOSSIER:-}" ] && [ -d "$DOSSIER" ]; then
  ARBRE="$(git -C "$DOSSIER" rev-parse --show-toplevel 2>/dev/null)"
  [ -n "$ARBRE" ] && [ -f "$ARBRE/scripts/verif.sh" ] && RACINE="$ARBRE"
fi

# Un journal par arbre : deux vérifications simultanées ne s'écrasent plus.
JOURNAL="/tmp/jf_verif_$(printf '%s' "$RACINE" | cksum | cut -d' ' -f1).log"
if [ "$MODE" = rapide ]; then
  bash "$RACINE/scripts/verif.sh" --rapide >"$JOURNAL" 2>&1
else
  bash "$RACINE/scripts/verif.sh" >"$JOURNAL" 2>&1
fi
CODE=$?

if [ $CODE -ne 0 ]; then
  {
    echo "Vérification Job Finder en échec ($MODE) — commit/push bloqué. Dernières lignes :"
    echo "(arbre vérifié : $RACINE)"
    tail -15 "$JOURNAL"
    echo "Corrige puis relance (bash scripts/verif.sh pour le détail complet)."
  } >&2
  exit 2
fi
exit 0
