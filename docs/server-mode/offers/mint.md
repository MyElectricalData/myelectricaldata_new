# Mint Énergie

**Fichier scraper** : `apps/api/src/services/price_scrapers/mint_scraper.py`

## Sources

| Offre | URL | Type |
|-------|-----|------|
| Online & Green | `https://doc.mint-energie.com/MintEnergie/MINT_ENERGIE_Fiche_Tarifs_21912_ONLINE_GREEN.pdf` | PDF |
| Classic & Green | `https://doc.mint-energie.com/MintEnergie/MINT_ENERGIE_Fiche_Tarifs_23012_CLASSIC_GREEN.pdf` | PDF |
| Smart & Green | `https://doc.mint-energie.com/MintEnergie/MINT_ENERGIE_Fiche_Tarifs_23224_SMART_GREEN.pdf` | PDF |

## Offres lues

| Offre | Prix | Type | Puissances |
|-------|------|------|------------|
| Online & Green | indexé sur le tarif réglementé | `BASE`, `HC_HP` | 3 à 36 kVA (HC dès 6 kVA) |
| Classic & Green | fixe 1 an | `BASE`, `HC_HP` | 3 à 36 kVA (HC dès 6 kVA) |
| Smart & Green | fixe 2 ans | `BASE`, `HC_HP` | 3 à 36 kVA (HC dès 6 kVA) |

## Lecture

- L'offre est reconnue au titre du document (« Offre ONLINE & GREEN »), pas à son adresse.
- Date : « Grille tarifaire applicable au 01/08/2026 ».
- Une ligne par puissance : abonnement HT et TTC, Base à gauche, HP/HC à droite.
- Le prix du kWh est écrit une fois pour plusieurs puissances, dans une cellule fusionnée. Online & Green a deux prix en
  Base : l'un pour 3 et 6 kVA, l'autre à partir de 9 kVA. Le rattachement est décrit dans le [README](./README.md).
