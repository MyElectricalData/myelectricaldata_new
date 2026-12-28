# ALPIQ

**Fichier scraper** : `apps/api/src/services/price_scrapers/alpiq_scraper.py`

## Source

| Offre | URL | Type |
|-------|-----|------|
| Électricité Sérénité | `https://particuliers.alpiq.fr/grille-tarifaire/particuliers/gtr_elec_part.pdf` | PDF |

« Électricité Stable » n'est pas lue : le `robots.txt` du site n'autorise que ce document. Elle reste au catalogue,
tenue par les contributions.

## Offres lues

| Offre | Type | Puissances |
|-------|------|------------|
| Électricité Sérénité | `BASE` | 3 à 30 kVA |
| Électricité Sérénité | `HC_HP` | 6 à 30 kVA |

## Lecture

- Date : « Valable à compter du 01/11/2026 ».
- Une ligne par puissance, de 3 à 36 kVA : abonnement HT et TTC. Seules les puissances du catalogue sont reprises.
- Le prix du kWh est écrit une fois pour plusieurs puissances, dans une cellule fusionnée : tarif réglementé HT et TTC
  (barrés), puis ALPIQ HT et TTC. Le rattachement aux puissances est décrit dans le [README](./README.md).
- **36 kVA n'est pas lu** : le PDF imprime deux nombres l'un sur l'autre sur cette ligne. L'aperçu le signale.
