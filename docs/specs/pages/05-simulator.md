---
name: simulator
id: simulator
path: /simulator
description: Comparateur automatique des offres d'electricite
mode_client: true
mode_server: true
menu: Simulateur
---

# Simulateur

Page permettant de **comparer automatiquement toutes les offres d'électricité** en utilisant les données de consommation réelles sur 12 mois.

## Features

| Feature                     | Statut |
| --------------------------- | ------ |
| Selection PDL et filtrage   | FAIT   |
| Selecteur de periode        | FAIT   |
| Recuperation donnees 365j   | FAIT   |
| Tableau comparatif          | FAIT   |
| Details expandables         | FAIT   |
| Export PDF                  | FAIT   |
| Informations additionnelles | FAIT   |
| Support 8 types d'offres    | FAIT   |
| Cache partage               | FAIT   |
| Alerte couverture partielle | FAIT   |

## Fichiers

| Type       | Fichier                                       |
| ---------- | --------------------------------------------- |
| Page       | `apps/web/src/pages/Simulator.tsx`            |
| Composants | `apps/web/src/pages/Simulator/components/`    |
| Periode    | `apps/web/src/components/PeriodSelector.tsx`  |
| API        | `apps/web/src/api/enedis.ts`, `energy.ts`     |
| Backend    | `apps/api/src/routers/enedis.py`, `energy.py` |

## Details implementation

### Selection PDL et filtrage (FAIT)

- Sélection du PDL (si plusieurs actifs)
- Filtrage automatique selon puissance souscrite
- Bouton "Lancer la simulation"

### Selecteur de periode (FAIT)

Composant `PeriodSelector` reutilisable permettant de choisir la plage de dates pour la simulation.

**Raccourcis** :

| Raccourci        | Comportement                                           | Condition d'affichage          |
| ---------------- | ------------------------------------------------------ | ------------------------------ |
| **Mon profil**   | Plage calculee depuis `datePreferencesStore`            | Masque si profil = `rolling`   |
| **Glissant**     | 365 derniers jours (J-1 a J-365)                       | Toujours visible               |
| **Annees**       | Une annee civile par annee presente dans le cache (`year:N`, 1er janvier au 31 decembre, ou dernier jour couvert si annee en cours) | Seulement les annees qui ont des jours couverts (un trou au milieu n'ajoute pas l'annee) |

Les annees ne sont plus codees en dur (2024, 2025) : elles viennent de la plage reelle du cache (`apps/web/src/utils/simulatorPeriod.ts`, `availableSimulationYears`).

Le raccourci "Mon profil" affiche le label du preset entre parentheses (ex: "Mon profil (Annee Tempo)").

**Selection personnalisee** :

- Deux calendriers `DayPicker` independants (date debut / date fin)
- Navigation par dropdowns mois/annee (pas de fleches)
- Locale francaise avec mois capitalises
- Dates futures desactivees (limite a J-1)
- Dates sans donnees en cache grisees via `availableDates`
- Date minimum basee sur `oldest_available_data_date` ou `activation_date` du PDL

**Initialisation depuis le profil utilisateur** :

Au montage, le selecteur lit le preset configure dans `datePreferencesStore` (page Parametres) :

| Preset profil  | Periode initiale du simulateur |
| -------------- | ------------------------------ |
| `rolling`      | Raccourci "Annee glissante"    |
| `calendar`     | Raccourci "Mon profil"         |
| `tempo`        | Raccourci "Mon profil"         |
| `custom` (j/m) | Raccourci "Mon profil"         |

Les raccourcis restent disponibles pour changer de periode apres initialisation.

**Comportement** :

- Changement de periode relance automatiquement la simulation si deja executee
- Retour au mode "Glissant" par defaut si dates personnalisees non definies
- Le `periodLabel` s'affiche dans la barre de progression et les resultats

### Recuperation des donnees (FAIT)

- Chargement données horaires sur 365 jours
- Par périodes de 7 jours avec chevauchement
- Barre de progression détaillée
- Cache React Query (staleTime: 7 jours)

### Resultats de simulation (FAIT)

- Tableau comparatif classé par coût total
- Pour chaque offre : Rang, fournisseur, type, coûts détaillés, écarts
- Badges d'alerte (avertissements, tarifs anciens)
- Highlight meilleure offre (fond vert)

### Details expandables (FAIT)

- Répartition consommation par type
- Calculs détaillés : kWh × prix = coût
- Grille tarifaire complète
- Messages d'avertissement

### Export PDF (FAIT)

- PDF multi-pages professionnel
- Page 1 : Résumé + Top 10
- Pages suivantes : Détails complets (1 page/offre)
- Footer avec pagination et branding
- Police Helvetica : aucun émoji ni caractère hors Windows-1252 dans un `pdf.text` (testé sur chaque type d'offre) ; les textes libres (nom du compteur, offre, fournisseur) passent par `pdfText`

### Informations additionnelles (FAIT)

- Consommation totale sur période
- Économies potentielles
- Bloc d'information toujours visible

## Prix utilisés : ceux d'aujourd'hui (choix, MED-310)

Le simulateur sert à choisir une offre maintenant : chacune est chiffrée avec sa grille actuelle, appliquée à toute la
consommation passée, tarif réglementé compris. Seule exception : l'offre actuelle de l'utilisateur, ajoutée au
classement même close, garde les prix de sa grille (marquée « Périmée »). La page Euro répond à une autre question, « qu'ai-je payé ? », et
applique au tarif réglementé la grille en vigueur chaque jour (MED-284). Au tarif réglementé les deux montants
diffèrent donc, et c'est voulu : appliquer des grilles passées à une partie des offres seulement fausserait la
comparaison avec celles qui n'ont pas d'historique.

La page et les deux PDF le disent à l'utilisateur (`utils/simulatorNotices.ts`).

## Calcul de l'abonnement (#279)

Code : `apps/web/src/utils/simulatorSubscription.ts` (`billedMonthsFromDays`, `describeSubscriptionPeriod`).

- **Mois facturés** : somme, pour chaque jour couvert par des données, de `1 / nombre de jours de son mois calendaire` (et non plus `jours / 30,44`). Une année complète vaut exactement 12 mois, bissextile comprise ; une année glissante sans trou (365 ou 366 jours, du J au J-1 un an plus tard) vaut 12 mois pile.
- **Période courte ou trouée** : le nombre réel de mois est utilisé et affiché tel quel (ex. 41 jours = 1,35 mois). Les jours sans données ne sont pas comblés ni extrapolés à l'année.
- **Arrondi** : le coût est calculé sur les mois arrondis au centième, pour que « prix mensuel × N mois » affiché retombe exactement sur le montant.
- **Libellés** : « × 12 mois » et « €/an » (écran et PDF) seulement quand la période vaut 12 mois ; sinon « × 1,35 mois », « € » et « sur la période (N jours) ». Le prix mensuel s'affiche avec 2 à 5 décimales (`subscription_price` est un `Numeric(10, 5)`), zéros inutiles retirés.

### Periode initiale, bornes et premier acces (MED-264, #286)

Code : `apps/web/src/utils/simulatorPeriod.ts` (`cacheDayRange`, `resolveInitialPeriod`, `simulationMinDate`), `simulatorCatalog.ts` (`shouldSyncOfferCatalog`).

- **Source des bornes : le cache de consommation**, seule donnee que le calcul lit (en client local il part de la donnee locale la plus ancienne, via le statut de synchro). `minDate` du calendrier = premier jour du cache, replis `oldest_available_data_date` puis `activation_date`. `CoverageWarning` garde `oldest_available_data_date` (sa phrase « Enedis ne fournit pas de donnees avant... »).
- **Periode initiale** : la preference de l'utilisateur si elle contient des jours couverts, sinon les 12 derniers mois finissant au dernier jour couvert, avec une mention visible (`simulator-period-fallback`).
- **Selecteur accessible avant le premier resultat** des que le cache a des donnees (historique court, erreur, aucune periode par defaut) ; choisir une periode relance le calcul, y compris pendant un calcul en cours (rejoue a la fin).
- **Catalogue vide en mode client** : la page lance `POST sync/energy-offers/now` une seule fois par visite (bandeau d'attente), relance toutes les 3 s si une copie est deja en cours (`skipped`, 20 essais) en relisant le catalogue avant chaque relance. Jamais en mode serveur (la route `sync/*` n'y existe pas), jamais si la lecture du catalogue a echoue.

## Changement d'heure et doublons (MED-268)

Enedis horodate la courbe en heure locale sans décalage. Le jour du passage à l'heure d'hiver, 02:00 et 02:30 arrivent deux fois (été puis hiver) : la journée compte **50 demi-heures**, et son énergie est la somme des 50. Le jour du passage à l'heure d'été, 46 demi-heures, rien à faire. Au pas de 15 min, 100 et 92 points (quatre horodatages répétés) : la règle porte sur l'heure 02:xx, pas sur le nombre de points.

- `dedupeReadings` (`utils/enedisMeasure.ts`) dédoublonne sur (date, rang d'occurrence) dans l'ordre d'arrivée, le premier gagne : une date une fois, sauf 02:xx le dernier dimanche d'octobre, deux fois. Utilisée par les deux chargements de la courbe (`useUnifiedDataFetch`, `useConsumptionFetch`) et par le simulateur.
- `mergeMeasures` (réponse partielle ajoutée au cache) fusionne **par lot** : pour chaque horodatage, le lot qui en porte le plus gagne (à égalité, la réponse neuve). Jamais l'addition, qui compterait deux fois la même occurrence d'été.
- `consumptionPointsFromMeasures` (`utils/simulatorReadings.ts`) convertit les relevés en Wh et applique cette déduplication avant les calculs. Avant MED-268, la déduplication sur la seule date jetait la 2e occurrence : l'énergie de ces demi-heures (1,7 kWh au plus mesuré le 26/10/2025 sur deux PDL).
- Passerelle (`/consumption/detail/batch`, `/production/detail/batch`) : un jour partiel du cache est relu ET redemandé à Enedis. `_fresh_then_cached` (`apps/api/src/routers/enedis.py`) sert les points frais et ne garde du cache que les horodatages que la réponse fraîche n'a pas : sans ce filtre, la valeur périmée suivait la fraîche au même horodatage, et le jour du passage à l'heure d'hiver une 02:00 d'été en double passait pour la 02:00 d'hiver.

## Alerte de couverture partielle (#279, MED-255)

Code : `apps/web/src/utils/simulatorCoverage.ts` (`computeSimulatorCoverage`, `describeSimulatorCoverage`), bandeau `apps/web/src/pages/Simulator/components/CoverageWarning.tsx`.

Le simulateur calcule sur les seuls jours présents en cache. `handleSimulation` compare la plage demandée (année glissante, année Tempo, année civile, période libre : tous les modes) aux jours qui ont au moins un relevé, et garde le résultat (`simulationCoverage`) avec les offres calculées.

- **Pas de donnée du tout** : erreur « Aucune donnée en cache pour la période … » (inchangé).
- **Couverture partielle** : bandeau ambre au-dessus des résultats (plage réellement couverte, « N jours sur M », jours manquants au début / en cours de période / en fin), lien vers la page Consommation quand des jours restent récupérables, mention de `oldest_available_data_date` quand les jours manquants la précèdent.
- **Tolérance de fin** : les 3 derniers jours manquants (`COVERAGE_TRAILING_TOLERANCE_DAYS`, retard de livraison Enedis, marge J-3 du client) ne déclenchent pas le bandeau, seulement si la FIN de la plage est récente (au plus 6 jours avant le jour courant) : une année passée à qui manquent ses derniers jours est signalée. Un jour isolé manquant en cours de période est compté, sans erreur.
- **Texte « À propos de cette simulation »** et exports PDF : plage réellement couverte (premier et dernier jour avec relevés), pas la plage demandée ; les PDF lisent la couverture enregistrée avec le résultat, pas les dates du sélecteur. Le PDF comparatif porte l'encadré d'avertissement quand la couverture est partielle.
- Cohérent avec l'abonnement ci-dessus, déjà proratisé sur les jours couverts : le bandeau explique pourquoi on voit N mois au lieu de 12.

## Types d'offres supportées

1. **BASE** : Tarif unique
2. **BASE_WEEKEND** : Prix de semaine et prix de week-end, voir [Offres à tarif de week-end](#offres-à-tarif-de-week-end-med-306)
3. **HC_HP** : Selon config PDL, voir [Heures creuses du compteur](#heures-creuses-du-compteur-med-310)
4. **HC_NUIT_WEEKEND** : Week-end entier en heures creuses ; en semaine 23h-6h, ou heures du PDL chez OHM
5. **HC_WEEKEND** : Week-end entier en heures creuses, heures PDL en semaine
6. **SEASONAL** : Hiver (novembre à mars) / Été (avril à octobre), heures creuses du compteur, jours de pointe éventuels approchés par tous les jours rouges Tempo, au jour civil et en entier. Calcul pur dans `apps/web/src/utils/simulatorSeasonal.ts`, dont les règles d'un jour (saison lue sur le jour du relevé et non dans le fuseau du navigateur, heures creuses, pointe) servent aussi à la page Consommation (€) (MED-304). Les heures creuses de FlexiWatt 2 saisons et des offres de week-end sont aussi celles de la page Consommation (kWh), par `apps/web/src/utils/offerOffpeak.ts` (MED-313). **Exception Enercoop « FlexiWatt 2 saisons »** (MED-303, `isEnercoopTwoSeasonsOffer` : fournisseur Enercoop, ou nom normalisé, car le libellé publié change ; l'offre fermée « 2 saisons HP/HC », distincte, garde les heures du compteur) :
   - heures creuses de l'offre, pas du compteur : 0h-7h et 13h-16h en semaine l'hiver, 11h-17h en semaine l'été, week-ends et 11 jours fériés nationaux entiers (`frenchHolidays.ts`, Alsace-Moselle non modélisée) ;
   - option « Pointe Mobile » : prix de pointe sur les seules heures pleines des 15 premiers jours rouges Tempo de chaque saison, comptés depuis le 1er novembre même si la période s'ouvre plus tard (`seasonColorsFetchStart`). C'est une approximation, signalée à l'écran et dans la fiche PDF de l'offre (le PDF global ne donne que le libellé et le nombre de jours) : Enercoop ne publie pas ses jours. Son maximum de 3 jours consécutifs n'est pas modélisé
7. **TEMPO** : 3 couleurs (Bleu/Blanc/Rouge), sur la **journee Tempo de 6 h a 6 h** (heure de Paris, comme l'export Home Assistant) : un releve avant 06:00 (heure de debut de l'intervalle) prend la couleur de la veille, heures creuses fixes 22 h-6 h. Les couleurs sont demandees au plus tard des la veille du premier jour de la plage (`seasonColorsFetchStart`), sinon la premiere nuit rendrait l'offre non chiffrable. Les bornes de `/api/tempo/days` (et `/api/tempo`, `/api/tempo/week`) sont **inclusives sur le jour civil** (`TempoDay.id`, `rte_service.get_tempo_days`) : avant MED-267, le portail, qui stocke `TempoDay.date` a minuit heure de Paris (la veille en UTC), excluait le premier jour demande et rendait toutes les offres Tempo non chiffrables (le mode client, a minuit UTC, n'etait pas touche). Calcul pur dans `apps/web/src/utils/simulatorCalendar.ts` (`tempoDayOf`, `aggregateTempoConsumption`, `tempoEnergyCost`), sur la chaine de l'horodatage, sans fuseau du navigateur (MED-267). L'EJP et les offres saisonnieres a jour de pointe restent au jour civil
8. **EJP** (MED-322, issue #299) : heures normales et heures de pointe, sans heures creuses. La pointe va de 7 h à 1 h le lendemain les jours EJP publiés par EDF (`GET /ejp/days`, 22 au plus par saison), au prorata des minutes ; plus d'estimation par les jours rouges Tempo. Calcul pur dans `apps/web/src/utils/ejp.ts`, partagé avec les pages Consommation (kWh et €). Un jour d'hiver absent du calendrier, ou dont la veille l'est, rend l'offre non chiffrable. La Pointe Mobile d'Enercoop, elle, reste approchée par les jours rouges Tempo.

### Heures creuses du compteur (MED-310)

Les offres `HC_HP`, `SEASONAL` (hors FlexiWatt 2 saisons et Zen Flex) et, en semaine, `HC_WEEKEND` et OHM suivent les heures creuses du PDL avec la **règle de la page Consommation (€)** (`offpeakRangesResolver`, `offpeakFraction`) : saisons, jours cochés entièrement creux, toutes les plages d'une même chaîne, et relevé à cheval sur une plage réparti au prorata des minutes. Au pas de 60 min, une plage à la demi-heure est donc une estimation.

- `meterOffpeakShare` (`apps/web/src/utils/simulatorOffpeak.ts`) calcule la part creuse de chaque relevé **une seule fois**, puis la sert à toutes les offres : ne pas appeler `offpeakFraction` dans la boucle des offres.
- Sans plage lisible : 22h-6h. Sans plage mais avec des jours cochés : heures pleines hors de ces jours.
- Tempo, Zen Flex, les offres FlexiWatt d'Enercoop, Base et EJP ne lisent jamais ces réglages. Un samedi ou un dimanche coché ne s'ajoute pas au prix de week-end.
- Avant MED-310, les jours cochés étaient ignorés, les minutes aussi (22h30 lu 22h), et seule la première plage d'une chaîne comptait. Une seule plage à l'heure pile, sans jour coché, donne le même résultat qu'avant.
- Parité vérifiée sur la page réelle par `pages/__tests__/Simulator.offpeakParity.test.tsx`.

### Offres à tarif de week-end (MED-306)

Calcul pur dans `apps/web/src/utils/simulatorWeekend.ts` (`weekendRuleOf`, `computeWeekendCost`), dont la règle sert aussi à la page Consommation (€). Elle dépend du **fournisseur et du type** : `HC_NUIT_WEEKEND` couvre Enercoop et OHM, qui n'ont pas la même. Le nom du fournisseur est comparé sans accent, casse, ponctuation ni « énergie » final (« OHM », « Ohm Énergie »).

| Offre | Type | Semaine | Jours entiers au prix réduit | Source |
| --- | --- | --- | --- | --- |
| EDF Zen Week-End et Week-End Plus | `BASE_WEEKEND` | prix unique | samedi, dimanche, fériés nationaux | CGV en ligne le 30/12/2026 |
| EDF Zen Week-End et Week-End Plus | `HC_WEEKEND` | heures creuses du compteur | samedi, dimanche, fériés nationaux | mêmes CGV |
| Engie Happy Week-end | `BASE_WEEKEND` | prix unique | samedi, dimanche, fériés | page commerciale d'octobre 2026, conditions générales non lues |
| Enercoop FlexiWatt Nuit & Week-end | `HC_NUIT_WEEKEND` | creux 23h-6h | samedi, dimanche, fériés | annexe tarifaire d'août 2026, note 3 |
| OHM Week-end | `HC_NUIT_WEEKEND` | heures creuses du compteur | samedi 0h à dimanche 23h59, fériés non cités | grille du 04/09/2026, notes 2 et 3 |
| Autre fournisseur | selon le type | compteur, ou 23h-6h pour `HC_NUIT_WEEKEND` et l'ancien type `WEEKEND` | samedi, dimanche | aucune |

- Jour lu sur la chaîne du jour de Paris, jamais dans le fuseau du navigateur ; fériés nationaux de `frenchHolidays.ts` (Alsace-Moselle non modélisée).
- Sans prix de week-end : prix de base, ou prix des heures creuses.
- Limites : le jour de semaine choisi avec Zen Week-End Plus n'est compté qu'en `HC_WEEKEND`, et s'il est coché entièrement creux sur le compteur ; sinon le coût est surestimé ; OHM peut fixer d'autres heures creuses que celles du compteur.
- Nouvelle offre de ce type : vérifier les fériés et les heures creuses dans les textes du fournisseur, puis ajouter une ligne à `PROVIDER_RULES`.

### Offres non chiffrables (jours sans couleur, MED-264, #286)

Code : `simulatorRanking.ts` (`partitionSimulationResults`, `offerUncoloredDays`), `simulatorCalendar.ts`.

Un jour sans couleur Tempo ne se replie plus en Bleu (ancien kWh/3). Une offre **TEMPO** (au moins un jour Tempo 6 h-6 h de la plage sans couleur, veille du premier jour comprise) ou **SEASONAL a jour de pointe** (au moins un jour de saison sans couleur) ou **EJP** (au moins un jour absent du calendrier EJP) est **non chiffrable** : sortie du classement, listee a part avec le nombre de jours sans couleur (`simulator-unpriceable`), avertissement visible en tete, exclue de la meilleure offre, des rangs, de la synthese et du PDF (une ligne la mentionne). Si plus aucune offre n'est chiffrable : erreur « Aucune offre chiffrable... ».

## Optimisations

- **Cache partagé** avec /consumption (évite appels redondants)
- **Auto-lancement** si cache présent (≥2/3 périodes)
- Récupération intelligente avec vérification cache
- Lazy loading des détails expandables

## Notes importantes

- Données par périodes de 7 jours (pas mois)
- Cache 7 jours (pas 24h)
- Filtrage automatique selon puissance PDL
- Couleurs TEMPO en temps réel (API RTE)
- Support complet mode sombre

## Design moderne

### Boutons modernisés

La page utilise le composant `ModernButton` pour une expérience utilisateur améliorée :

**Bouton principal "Lancer la simulation"** :

- Variant : `primary` avec gradient bleu
- Taille : `lg` (large) avec `fullWidth`
- États : Loading avec spinner animé
- Icône : Calculator (masquée pendant le loading)

**Bouton "Exporter en PDF"** :

- Variant : `gradient` (bleu → indigo → violet)
- Taille : `sm` (compact)
- Icône : FileDown à gauche
- Affichage conditionnel (seulement si résultats disponibles)

### Avantages du design

- **Glassmorphism** : Effet de transparence avec backdrop-blur
- **Gradients animés** : Shine effect au hover
- **Performance** : Animations GPU-accelerated
- **Accessibilité** : Support complet des attributs ARIA
- **Dark mode** : Variantes optimisées pour mode sombre
- **Responsive** : Adapté mobile avec boutons full-width

Voir documentation complète : `docs/design/components/07-buttons.md`
