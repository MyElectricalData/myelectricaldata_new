# TotalEnergies

**Fichier scraper** : `apps/api/src/services/price_scrapers/totalenergies_scraper.py`

## Sources

| Offre | URL | Type |
|-------|-----|------|
| Essentielle | `https://www.totalenergies.fr/fileadmin/Digital/Documents-contractuels/GT/grille-tarifaire-offre-essentielle-souscrite-a-partir-du-03-03-2022-particuliers.pdf` | PDF |
| Verte Fixe | `https://www.totalenergies.fr/fileadmin/Digital/Documents-contractuels/GT/grille-tarifaire-verte-fixe-particuliers.pdf` | PDF |

## Offres lues

| Offre | Prix | Type | Puissances |
|-------|------|------|------------|
| Essentielle | indexé sur le tarif réglementé | `BASE`, `HC_HP` | 3 à 36 kVA (HC dès 6 kVA) |
| Verte Fixe | fixe 1 an | `BASE`, `HC_HP` | 3 à 36 kVA (HC dès 6 kVA) |

## Lecture

- L'offre et la date viennent du titre : « Offre Verte Fixe - 18 déc. 2026 ». C'est la date d'édition du document, la seule
  qu'il porte.
- Base et Heures Creuses sont côte à côte, à des puissances **différentes** sur une même ligne. Le nombre de colonnes dit
  de quelle option il s'agit :

| Offre | Base | Heures Creuses |
|-------|------|----------------|
| Essentielle | 7 : abonnement HT, TTC, tarif réglementé HT, TTC, remise, prix HT, **TTC** | 12 : abonnement, puis HP et HC de même forme |
| Verte Fixe | 4 : abonnement HT, TTC, prix HT, **TTC** | 6 : abonnement, puis HP et HC HT et TTC |

- Les puissances intermédiaires, réservées aux compteurs Linky (4, 5, 7 kVA…), sont lues mais pas reprises.
