#!/usr/bin/env bash
# Sortie du contrôle des grilles : SEUL endroit qui sait où part le signalement.
#   publish.sh previous <fichier>            écrit le dernier rapport publié (fichier absent s'il n'y en a pas)
#   publish.sh send <rapport> <true|false>   publie le rapport, notifie seulement si la liste a changé
# Changer de destination (Slack, par exemple) = réécrire ce fichier et les droits du workflow, rien d'autre.
set -euo pipefail

LABEL=catalogue-grilles
TITLE="Catalogue : grilles à vérifier"

case "${CATALOGUE_WATCH_OUTPUT:-}" in
  issue) ;;
  "")
    # Destination non choisie : le contrôle tourne, son rapport reste dans le résumé du passage
    [ "$1" = send ] && cat "$2" >> "$GITHUB_STEP_SUMMARY"
    echo "::notice::Aucune issue (variable de dépôt CATALOGUE_WATCH_OUTPUT absente), le rapport est dans le résumé du passage"
    exit 0
    ;;
  *)
    echo "::error::CATALOGUE_WATCH_OUTPUT inconnue : « issue », ou variable absente"
    exit 1
    ;;
esac

# Seul un mainteneur pose un label : l'issue d'un inconnu ne peut pas être prise pour la nôtre
open_issue() {
  gh issue list --label "$LABEL" --state open --limit 1 --json number --jq '.[0].number // empty'
}

case "$1" in
  previous)
    number=$(open_issue)
    if [ -n "$number" ]; then
      gh issue view "$number" --json body --jq .body > "$2"
    fi
    ;;
  send)
    cat "$2" >> "$GITHUB_STEP_SUMMARY"
    number=$(open_issue)
    if [ -n "$number" ]; then
      # Commentaire d'abord : s'il échoue, l'ancien rapport reste et le changement sera signalé au passage suivant
      if [ "$3" = true ]; then
        gh issue comment "$number" --body "La liste des grilles à vérifier a changé, voir la description à jour."
      fi
      gh issue edit "$number" --body-file "$2"
    elif [ "$3" = true ]; then
      gh label create "$LABEL" --force --description "Contrôle hebdomadaire des grilles du catalogue"
      gh issue create --title "$TITLE" --label "$LABEL" --body-file "$2"
    fi
    ;;
  *)
    echo "usage : publish.sh previous|send" >&2
    exit 2
    ;;
esac
