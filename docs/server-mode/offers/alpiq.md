# ALPIQ

**Fichier scraper** : `apps/api/src/services/price_scrapers/alpiq_scraper.py`

## Source

| Offre | URL | Type |
|-------|-----|------|
| Électricité Sérénité | `https://particuliers.alpiq.fr/grille-tarifaire/particuliers/gtr_elec_part.pdf` | PDF |

« Électricité Stable », « Eco », « Référence » et « Horizon » ne sont pas lues : le `robots.txt` du site n'autorise que ce
document, qui ne nomme que Sérénité. Elles restent au catalogue, tenues par les contributions, et l'aperçu les range dans
« Non suivies ».

## Offres lues

| Offre | Type | Puissances |
|-------|------|------------|
| Électricité Sérénité | `BASE` | toutes, de 3 à 35 kVA |
| Électricité Sérénité | `HC_HP` | toutes, de 6 à 35 kVA |

## Lecture

- Date : « Valable à compter du 01/11/2026 ».
- Une ligne par puissance, de 3 à 36 kVA : abonnement HT et TTC. Toutes sont reprises.
- Le prix du kWh est écrit une fois pour plusieurs puissances, dans une cellule fusionnée : tarif réglementé HT et TTC
  (barrés), puis ALPIQ HT et TTC. Le rattachement aux puissances est décrit dans le [README](./README.md).
- **36 kVA n'est pas lu** : le PDF imprime deux nombres l'un sur l'autre sur cette ligne. L'aperçu le signale.
