# Alterna

**Fichier scraper** : `apps/api/src/services/price_scrapers/alterna_scraper.py`

## Sources

| Offre | URL | Type |
|-------|-----|------|
| Mon électricité française | `https://www.alterna-energie.fr/tarifs-electricite-francaise` | Redirection vers le PDF en vigueur |
| Mon électricité du coin | `https://www.alterna-energie.fr/tarifs-electricite-locale` | Redirection vers le PDF en vigueur |

Ces adresses sont stables. Ne pas enregistrer l'adresse du PDF lui-même (`cdn.prod.website-files.com`) : elle change à
chaque grille et l'ancienne reste en ligne, donc lisible mais périmée.

## Offres lues

| Offre | Type | Puissances |
|-------|------|------------|
| Mon électricité française, prix fixe 1 an | `BASE`, `HC_HP` | 3 à 36 kVA |
| Mon électricité du coin, prix fixe 1 an | `BASE`, `HC_HP` | 3 à 36 kVA |

Non lues : l'offre Heures Super Creuses (six prix, sans type au catalogue) et l'offre indexée, qui porte le même nom que
l'offre à prix fixe. Un document sans la mention « Offre à prix fixe » est refusé.

## Lecture

- Le PDF a une page hors taxes, puis une page « Tarifs TTC - applicables au 01/09/2026 » : seule la seconde est lue.
- Ligne : puissance, abonnement et prix Base, puis abonnement, prix HP et prix HC. Exemple : `6 17,66 0,1919 17,66 0,2054 0,1528`.
