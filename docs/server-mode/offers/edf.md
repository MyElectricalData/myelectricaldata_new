# EDF - Electricite de France

**Fichier scraper**: `apps/api/src/services/price_scrapers/edf_scraper.py`

## Description

EDF est le fournisseur historique d'electricite en France. Le scraper recupere les tarifs reglementes (Tarif Bleu) et cinq offres de marche.

## URLs Sources

| Offre | URL | Type |
|-------|-----|------|
| Tarif Bleu | `https://particulier.edf.fr/content/dam/2-Actifs/Documents/Offres/Grille_prix_Tarif_Bleu.pdf` | PDF |
| Zen Week-End | `https://particulier.edf.fr/content/dam/2-Actifs/Documents/Offres/grille-prix-zen-week-end.pdf` | PDF |
| Zen Week-End Plus | `https://particulier.edf.fr/content/dam/2-Actifs/Documents/Offres/grille-prix-zen-week-end-plus.pdf` | PDF |
| Vert électrique | `https://particulier.edf.fr/content/dam/2-Actifs/Documents/Offres/grille-prix-vert-electrique.pdf` | PDF |
| Zen Online | `https://particulier.edf.fr/content/dam/2-Actifs/Documents/Offres/grille-prix-zen-online.pdf` | PDF |
| Zen Fixe (2 ans) | `https://particulier.edf.fr/content/dam/2-Actifs/Documents/Offres/Grille-prix-zen-fixe.pdf` (G majuscule) | PDF |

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

Hors option Flex, le tarif reduit vaut les samedis, dimanches et jours feries nationaux (CGV d'EDF), pour Zen Week-End
comme pour Zen Week-End Plus.

### Zen Week-End Plus (Marche)

`BASE_WEEKEND` et `HC_WEEKEND`, a partir de 6 kVA. Le tarif reduit vaut aussi un jour choisi. Le catalogue n'a
qu'un prix reduit : la grille est refusee si le jour choisi n'est plus au prix du week-end.

### Vert electrique, Zen Online, Zen Fixe (Marche)

`BASE` a partir de 3 kVA, `HC_HP` a partir de 6 kVA.

## Methode de scraping

### Parsing PDF Tarif Bleu

1. Lit la date de la grille dans le document (« Applicable au 1er août 2026 ») : sans elle, la grille est refusée
2. Lit le texte ligne par ligne, d'après la position des caractères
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

### Garde-fou des grilles EDF

Une grille EDF est refusée (`GrilleInattendueError`, aucun prix tiré de ce document, les autres sont lus) notamment si :

- la date de la grille est absente ou illisible ;
- une ligne de tarif a un autre nombre de valeurs ;
- une puissance est inconnue ou en double ;
- une option n'a aucune ligne ;
- les intitulés des colonnes (heures pleines et creuses, couleurs, jours) ont changé d'ordre.

La cause est affichée à l'écran d'administration. Si EDF a changé sa grille : relever la nouvelle dans les
échantillons (étapes de [Ajouter un fournisseur](./README.md#ajouter-un-fournisseur)), puis adapter le lecteur.

Une grille refusée ou introuvable, comme une puissance absente du PDF, est nommée dans l'aperçu (« Lecture
partielle »). Ses offres y sont rangées dans « Non suivies » : elles restent ouvertes et ne peuvent pas être fermées
par la synchronisation. La lecture EDF n'échoue en entier que si aucun document n'est exploitable.

### Parsing PDF Zen Week-End

Structure avec 2 tableaux cote a cote:
- Option Week-End: `power subscription heures_semaine weekend`
- Option HC/HP+WE: `power subscription hp_sem hc_sem hp_we hc_we`
- Option Flex, à la suite: `power subscription hc_eco hp_eco hc_sobriete hp_sobriete`

Date : « Applicable à compter du 15 septembre 2026 ».

### Parsing PDF Zen Fixe

- Le prix du kWh est ecrit une fois pour plusieurs puissances, au milieu de sa cellule. Le rattachement est decrit dans le
  [README](./README.md).
- La reference imprimee de bas en haut dans la marge se melange aux lignes du tableau : `read_document()` ecarte les
  caracteres qui commencent avant 32 points.
- EDF vend aussi, sous le meme nom et par telephone, une offre a prix fixe **3 ans** a d'autres prix
  (`Documents/Prix/grille-prix-zen-fixe50.pdf`, 21/10/2026). Sa grille annonce sa duree sous le titre : elle est refusee.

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

### Source des grilles reglementees

Une migration (MED-300) a donne leur source aux grilles du Tarif Bleu et de Tempo dont la puissance, le jour de debut et
les prix sont exactement ceux du fichier de donnees. Elle ne change ni prix, ni `offer_url`, ni date de mise a jour.

| Grilles | Adresse | Lue le |
|---------|---------|--------|
| depuis le 01/08/2026 | PDF d'EDF | 26/12/2026 |
| avant le 01/08/2026 | copie de web.archive.org de chaque periode | 25/12/2026 |

L'empreinte d'une grille passee n'est donnee que si l'adresse d'archive, relue, rend bien le fichier lu ce jour-la.
Sinon elle vaut `null`.

### Au prochain changement de tarif

Aucune migration n'est a ecrire. Cloturer l'ancienne grille la veille (23:59:59, heure de Paris) et ajouter la nouvelle au
jour du changement (minuit), sans modifier les prix de l'ancienne : les jours passes gardent ainsi leur prix. Un trou ou un
chevauchement entre deux grilles fausse les jours concernes.

## Validation

- Tous les champs requis presents
- Prix de souscription > 0
- Prix en heures creuses jamais superieur au prix en heures pleines
- Puissance dans [3, 6, 9, 12, 15, 18, 24, 30, 36]

## Notes

- Tarifs reglementes fixes par la CRE
- Mise a jour 2 fois par an (1er fevrier et 1er aout)
- Les prix incluent toutes taxes (TTC)
