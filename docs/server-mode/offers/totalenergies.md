# TotalEnergies

**Fichier scraper** : `apps/api/src/services/price_scrapers/totalenergies_scraper.py`

## Sources

| Offre | URL | Type |
|-------|-----|------|
| Essentielle | `https://www.totalenergies.fr/fileadmin/Digital/Documents-contractuels/GT/grille-tarifaire-offre-essentielle-souscrite-a-partir-du-03-03-2022-particuliers.pdf` | PDF |
| Online (ancienne offre) | `https://www.totalenergies.fr/fileadmin/Digital/Documents-contractuels/GT/grille-tarifaire-online-particuliers.pdf` | PDF |

Les huit autres sont sous
`https://www.totalenergies.fr/fileadmin/Digital/Groupe/PDF/Documents_contractuels/Particuliers/Tarifs_TotalEnergies/fr/` :

| Offre au catalogue | Document |
|--------------------|----------|
| Verte Fixe Electricité | `grille-tarifaire-verte-fixe-particuliers.pdf` |
| Standard Fixe Electricité | `grille-tarifaire-standard-fixe-particuliers.pdf` |
| Fixe 2 ans Electricité | `grille-tarifaire-fixe-2ans-particuliers.pdf` |
| Fixe 3 ans Electricité | `grille-tarifaire-fixe-3ans-particuliers.pdf` |
| Heures Eco Electricité | `grille-tarifaire-heures-eco-particuliers.pdf` |
| Spéciale Electricité | `grille-tarifaire-speciale-particuliers.pdf` |
| Access | `grille-tarifaire-access-particuliers.pdf` |
| Charge'Heures | `grille-tarifaire-charge-heures-particuliers.pdf` |

## Offres lues

| Offre | Prix | Type | Puissances |
|-------|------|------|------------|
| Essentielle, Online, Heures Eco, Spéciale, Access | indexé sur le tarif réglementé | `BASE`, `HC_HP` | 3 à 36 kVA (HC dès 6 kVA) |
| Verte Fixe, Standard Fixe | fixe 1 an | `BASE`, `HC_HP` | 3 à 36 kVA (HC dès 6 kVA) |
| Fixe 2 ans, Fixe 3 ans | fixe 2 ou 3 ans | `BASE`, `HC_HP` | 3 à 36 kVA (HC dès 6 kVA) |
| Charge'Heures | révisable | `HC_HP` | 6 à 36 kVA |

Toutes les puissances sont reprises, y compris les intermédiaires réservées aux compteurs Linky (4, 5, 7 kVA…).

## Lecture

- L'offre et la date viennent du titre : « Offre Verte Fixe - 18 déc. 2026 ». C'est la date d'édition du document, la seule
  qu'il porte. Le titre d'Access ne la nomme pas (« Offre - 1 déc. 2026 ») : elle est reconnue à ses intitulés.
- Base et Heures Creuses sont côte à côte, à des puissances **différentes** sur une même ligne. Le nombre de colonnes dit
  de quelle option il s'agit :

| Offre | Base | Heures Creuses |
|-------|------|----------------|
| Essentielle, Online | 7 : abonnement HT, TTC, tarif réglementé HT, TTC, remise, prix HT, **TTC** | 12 : abonnement, puis HP et HC de même forme |
| Les quatre offres fixes | 4 : abonnement HT, TTC, prix HT, **TTC** | 6 : abonnement, puis HP et HC HT et TTC |
| Heures Eco, Spéciale, Access | 6 : abonnement HT, TTC, tarif réglementé HT, TTC, prix HT, **TTC** | 10 : abonnement, puis HP et HC de même forme |
| Charge'Heures | aucune | 8 : abonnement, puis HP, HC et Heures Super Creuses HT et TTC |

- Heures Eco, option Base : les intitulés ne disent pas laquelle des deux colonnes est l'offre. Elles portent
  aujourd'hui le même prix ; si elles diffèrent un jour, la grille est refusée et l'offre passe en « Non suivies ».
- Le prix des Heures Super Creuses de Charge'Heures n'est pas repris : le catalogue ne sait pas le représenter.
