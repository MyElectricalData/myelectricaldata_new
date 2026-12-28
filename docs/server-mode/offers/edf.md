# EDF - Electricite de France

**Fichier scraper**: `apps/api/src/services/price_scrapers/edf_scraper.py`

## Description

EDF est le fournisseur historique d'electricite en France. Le scraper recupere les tarifs reglementes (Tarif Bleu) et les offres de marche (Zen Week-End).

## URLs Sources

| Offre | URL | Type |
|-------|-----|------|
| Tarif Bleu | `https://particulier.edf.fr/content/dam/2-Actifs/Documents/Offres/Grille_prix_Tarif_Bleu.pdf` | PDF |
| Zen Week-End | `https://particulier.edf.fr/content/dam/2-Actifs/Documents/Offres/grille-prix-zen-week-end.pdf` | PDF |

## Types d'offres

### Tarif Bleu (Reglemente)

| Type | Code | Description |
|------|------|-------------|
| Base | `BASE` | Prix unique toute la journee |
| Heures Creuses | `HC_HP` | 2 tarifs selon les heures |
| Tempo | `TEMPO` | 6 tarifs (Bleu/Blanc/Rouge x HC/HP) |

### Zen Week-End (Marche)

| Type | Code | Description |
|------|------|-------------|
| Option Week-End | `BASE_WEEKEND` | Tarif reduit le week-end |
| HC/HP + WE | `HC_WEEKEND` | HC/HP avec tarif week-end |
| Flex | `SEASONAL` (nom « Zen Week-End - Option Flex ») ou `ZEN_FLEX` | 345 jours Eco + 20 jours Sobriete ; convention unique (scraper, formulaires, prompt IA) : Eco dans `*_summer`, Sobriete dans `*_winter` ; reconnue par le type `ZEN_FLEX` ou le nom « Option Flex » ; calendrier des jours : route `/zen-flex` |

## Methode de scraping

### Parsing PDF Tarif Bleu

1. Telecharge le PDF via `httpx`
2. Extrait le texte avec `pdfplumber`
3. Parse les sections "Option Base", "Option Heures Creuses", "Option Tempo"
4. Extrait les prix en centimes et convertit en euros

Les tableaux Base et Heures Creuses sont côte à côte et n'ont pas forcément les mêmes puissances. Le nombre de
valeurs d'une ligne dit ce qu'elle porte :

| Valeurs | Contenu | Exemple (grille du 01/08/2026) |
|---------|---------|--------------------------------|
| 3 | Base : puissance, abonnement, prix | `36 53,88 19,85` |
| 4 | Heures Creuses : puissance, abonnement, HP, HC | `36 53,88 21,42 15,89` |
| 7 | Base, puis Heures Creuses | `9 19,88 19,85 6 15,86 21,42 15,89` |
| 8 | Tempo : puissance, abonnement, puis HC et HP bleu, blanc, rouge | `6 15,80 13,56 16,54 15,36 19,21 16,15 72,95` |

### Garde-fou de la grille Tarif Bleu

Tout le scraping EDF échoue (`GrilleInattendueError`, aucune offre rendue, catalogue intact) si :

- une ligne de tarif a un autre nombre de valeurs ;
- une puissance est inconnue ou en double ;
- une option (Base, Heures Creuses, Tempo) n'a aucune ligne.

Le motif s'affiche dans Admin > Offres. Si EDF a changé sa grille : ajouter son texte aux fixtures
(`apps/api/tests/fixtures/edf_2026/`), puis adapter le lecteur.

Non couvert : une puissance entièrement absente du PDF, ou un PDF Tarif Bleu introuvable ou illisible alors que
celui de Zen Week-End est lu (résultat partiel). L'aperçu montre alors ces offres comme absentes du site : elles restent
ouvertes tant que l'admin ne les coche pas.

### Parsing PDF Zen Week-End

Structure avec 2 tableaux cote a cote:
- Option Week-End: `power subscription heures_semaine weekend`
- Option HC/HP+WE: `power subscription hp_sem hc_sem hp_we hc_we`

## Puissances supportees

3, 6, 9, 12, 15, 18, 24, 30, 36 kVA

> **Note**: Option Heures Creuses disponible à partir de 3 kVA (grille du 01/08/2026), Tempo à partir de 6 kVA

## Historique des grilles reglementees

Le cout d'un jour passe suit la grille du Tarif Bleu ou de Tempo en vigueur ce jour-la (page Euros et export Home
Assistant). Le catalogue garde donc les grilles passees, inactives : elles ne sont jamais proposees comme offres courantes.

| Periode | Contenu |
|---------|---------|
| 01/08/2023 - 31/01/2024 | ajoutee par migration |
| 01/02/2024 - 31/10/2024 | ajoutee par migration |
| 01/11/2024 - 31/01/2025 | ajoutee par migration : abonnement seul (CTA), prix du kWh inchanges |
| 01/02/2025 - 31/07/2025 | ajoutee par migration |
| 01/08/2025 - 31/01/2026 | deja au catalogue, dates recalees |
| 01/02/2026 - 31/07/2026 | ajoutee par migration |
| depuis le 01/08/2026 | grille courante, jamais touchee par la migration |

- **Donnees** : `apps/api/alembic/data/edf_tarifs_reglementes.json`, avec l'adresse de chaque grille publiee par EDF.
- **Prix retenus** : ceux publies par EDF, donc factures. Ils sont recoupes en test avec l'historique de la CRE
  (abonnement HT et prix du kWh), la CTA et la TVA. La CRE ne montre pas la hausse d'abonnement du 01/11/2024.
- **Puissances** : 3 a 36 kVA en Base, 6 a 36 kVA en Heures Creuses et Tempo. L'option Base de 18 a 36 kVA, fermee aux
  nouveaux clients mais encore facturee aux anciens, est publiee par EDF et absente des donnees de la CRE.
- **Mode client** : la migration n'ecrit rien ; les grilles arrivent par la synchronisation du catalogue.

### Au prochain changement de tarif

Aucune migration n'est a ecrire. Cloturer l'ancienne grille la veille (23:59:59, heure de Paris) et ajouter la nouvelle au
jour du changement (minuit), sans modifier les prix de l'ancienne : les jours passes gardent ainsi leur prix. Un trou ou un
chevauchement entre deux grilles fausse les jours concernes.

## Donnees de fallback

Constantes `FALLBACK_PRICES` du scraper, jamais servies : un scraping EDF en échec ne rend aucune offre.

Prix TTC mis a jour au 1er aout 2025 (-3.17% sur le kWh).

### BASE (exemple 6 kVA)

| Champ | Valeur |
|-------|--------|
| Abonnement | 12.44 EUR/mois |
| Prix kWh | 0.1952 EUR |

### HC/HP (exemple 6 kVA)

| Champ | Valeur |
|-------|--------|
| Abonnement | 16.13 EUR/mois |
| Prix HP | 0.2068 EUR |
| Prix HC | 0.1586 EUR |

### TEMPO (exemple 6 kVA)

| Champ | Valeur |
|-------|--------|
| Abonnement | 12.94 EUR/mois |
| Bleu HC | 0.1296 EUR |
| Bleu HP | 0.1609 EUR |
| Blanc HC | 0.1486 EUR |
| Blanc HP | 0.1894 EUR |
| Rouge HC | 0.1568 EUR |
| Rouge HP | 0.7562 EUR |

## Validation

- Tous les champs requis presents
- Prix de souscription > 0
- Prix kWh dans plages attendues
- Puissance dans [3, 6, 9, 12, 15, 18, 24, 30, 36]

## Notes

- Tarifs reglementes fixes par la CRE
- Mise a jour 2 fois par an (1er fevrier et 1er aout)
- Les prix incluent toutes taxes (TTC)
