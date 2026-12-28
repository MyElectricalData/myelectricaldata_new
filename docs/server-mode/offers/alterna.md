# Alterna

**Fichier scraper** : `apps/api/src/services/price_scrapers/alterna_scraper.py`

## Sources

| Offre | URL | Type |
|-------|-----|------|
| Mon électricité française fixe 1 an | `https://www.alterna-energie.fr/tarifs-electricite-francaise` | Redirection vers le PDF en vigueur |
| Mon électricité française indexée | `https://www.alterna-energie.fr/tarifs-electricite-francaise-indexe` | Redirection vers le PDF en vigueur |
| Mon électricité du coin | `https://www.alterna-energie.fr/tarifs-electricite-locale` | Redirection vers le PDF en vigueur |

Ces adresses sont stables. Ne pas enregistrer l'adresse du PDF lui-même (`cdn.prod.website-files.com`) : elle change à
chaque grille et l'ancienne reste en ligne, donc lisible mais périmée.

## Offres lues

| Offre | Type | Puissances |
|-------|------|------------|
| Mon électricité française fixe 1 an | `BASE`, `HC_HP` | 3 à 36 kVA |
| Mon électricité française indexée | `BASE`, `HC_HP` | 3 à 36 kVA |
| Mon électricité du coin, prix fixe 1 an | `BASE`, `HC_HP` | 3 à 36 kVA |

Non lue : l'offre Heures Super Creuses (six prix, sans type au catalogue).

Les grilles fixe et indexée de « Mon électricité française » ont le même titre et, au 01/09/2026, les mêmes prix. Seule la
ligne « Offre à prix fixe… » ou « Offre indexée… » les distingue : sans elle, ou avec les deux, le document est refusé.

## Lecture

- Le PDF a une page hors taxes, puis une page « Tarifs TTC - applicables au 01/09/2026 » : seule la seconde est lue.
- La date peut être seule sur la ligne qui suit « applicables au ».
- Ligne : puissance, abonnement et prix Base, puis abonnement, prix HP et prix HC. Exemple : `6 17,66 0,1919 17,66 0,2054 0,1528`.
