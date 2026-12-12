#!/usr/bin/env bash
# Résumé d'un scan Trivy dans le résumé du run GitHub Actions (rapport seul : sort toujours 0).
#   trivy-report.sh <fichier SARIF>
# Environnement : SCAN (libellé), SCAN_OUTCOME et UPLOAD_OUTCOME (outcome des étapes scan et envoi),
# CATEGORY (catégorie SARIF dans l'onglet Security).
# Un échec technique (scan ou envoi) lève un ::warning visible dans l'onglet du run et le résumé.
set -uo pipefail

SARIF="${1:?fichier SARIF}"
SCAN="${SCAN:-trivy}"
SUMMARY="${GITHUB_STEP_SUMMARY:-/dev/stdout}"

if [ "${SCAN_OUTCOME:-}" != "success" ] || [ ! -s "$SARIF" ]; then
  echo "::warning title=Trivy ${SCAN}::scan en échec technique (outcome=${SCAN_OUTCOME:-absent}), aucun résultat : relancer le job"
  {
    echo "### ⚠️ Trivy ${SCAN} : échec technique"
    echo ""
    echo "Le scan n'a rien produit (outcome \`${SCAN_OUTCOME:-absent}\`, base Trivy injoignable ?)."
    echo "Le run reste vert : les scans sont en rapport seul. Relancer le job pour obtenir le rapport."
    echo ""
  } >> "$SUMMARY"
  exit 0
fi

total=$(jq '[.runs[].results[]] | length' "$SARIF")
# La sévérité Trivy est portée par les tags de la règle (CRITICAL, HIGH, MEDIUM, LOW, UNKNOWN)
by_sev=$(jq -r '
  .runs[] | (.tool.driver.rules // []) as $rules | .results[]
  | ($rules[.ruleIndex].properties.tags // [])
  | map(select(IN("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN"))) | (.[0] // "UNKNOWN")
' "$SARIF" | sort | uniq -c | awk '{printf "| %s | %s |\n", $2, $1}')
fixable=$(jq '[.runs[].results[] | select(.message.text | test("Fixed Version: [^\\n ]"))] | length' "$SARIF")
top=$(jq -r '.runs[].results[].ruleId' "$SARIF" | sort | uniq -c | sort -rn | head -10 \
  | awk '{printf "| `%s` | %s |\n", $2, $1}')

case "${UPLOAD_OUTCOME:-}" in
  success) upload="envoyé dans l'onglet Security, catégorie \`${CATEGORY:-?}\`" ;;
  failure)
    upload="⚠️ envoi SARIF en échec (catégorie \`${CATEGORY:-?}\`)"
    echo "::warning title=Trivy ${SCAN}::envoi SARIF en échec, résultats absents de l'onglet Security" ;;
  *) upload="non envoyé (PR de fork ou Dependabot : jeton en lecture seule)" ;;
esac

{
  echo "### Trivy ${SCAN} : ${total} alerte(s)"
  echo ""
  echo "Rapport seul, ne bloque rien. SARIF ${upload}."
  if [ "$total" -gt 0 ]; then
    echo ""
    echo "Dont ${fixable} avec une version corrigée disponible."
    echo ""
    echo "| Sévérité | Alertes |"
    echo "|----------|---------|"
    echo "$by_sev"
    echo ""
    echo "| Règle (10 plus fréquentes) | Alertes |"
    echo "|----------------------------|---------|"
    echo "$top"
  fi
  echo ""
} >> "$SUMMARY"
exit 0
