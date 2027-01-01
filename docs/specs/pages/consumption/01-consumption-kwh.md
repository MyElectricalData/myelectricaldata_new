---
name: consumption-kwh
id: consumption-kwh
path: /consumption_kwh
description: Visualisez et analysez votre consommation électrique en kWh
mode_client: true
mode_server: true
menu: Consommation
tab: <logo thunder> kWh
---

# Section Consommation

## Structure des routes

La section Consommation utilise un **sous-menu avec deux onglets** :

| Route               | Description                      | Statut     |
| ------------------- | -------------------------------- | ---------- |
| `/consumption`      | Redirige vers `/consumption_kwh` | Redirect   |
| `/consumption_kwh`  | Consommation en kWh              | Implémenté |
| `/consumption_euro` | Consommation en euros            | Implémenté |

## Architecture

```
apps/web/src/
├── components/
│   └── ConsumptionTabs.tsx          # Sous-menu onglets kWh/Euro
├── pages/
│   ├── ConsumptionKwh/              # Page kWh (complete)
│   │   ├── index.tsx
│   │   ├── components/
│   │   ├── hooks/
│   │   └── types/
│   └── ConsumptionEuro/             # Page Euro (placeholder)
│       └── index.tsx
```

## Documentation détaillée

- **Page kWh** : Voir `consumption-kwh.md` pour les spécifications complètes
- **Page Euro** : Voir `consumption-euro.md` pour les spécifications à venir

---

# Page Consommation kWh

**Route:** `/consumption_kwh`

## Description

Page permettant aux utilisateurs de **visualiser et analyser leur consommation électrique en kWh** récupérée depuis l'API Enedis.

**Important:** Garde la structure des fonctionnalités : elle définit l'ordre souhaité, les différents blocs et leurs regroupements.

## Etat d'implementation actuel

### Fonctionnalites completes (100%)

#### 1. Sélection du PDL ✅

- Liste déroulante multi-PDL fonctionnelle
- Message d'information pour données limitées (oldest_available_data_date)
- Auto-sélection du premier PDL actif au chargement

#### 2. Récupération des données ✅

- Bouton "Récupérer l'historique" opérationnel
- Bouton "Vider cache" (admin uniquement) avec modal de confirmation
- Auto-chargement depuis cache (React Query + localStorage + IndexedDB + Redis)
- Indicateurs de progression détaillés pour 3 types :
  - Données quotidiennes (cache granulaire par jour)
  - Puissance maximale (cache granulaire par jour)
  - Données détaillées (cache ultra-granulaire par timestamp 30min)
- Gestion intelligente des erreurs avec retry logic (ADAM-ERR0123)

#### 3. Statistiques de consommation ✅

- **Consommation par année** ✅ : graphiques avec comparaison mensuelle, export JSON (lignes 2180-2363)
- **Répartition HC/HP par année** ✅ : camemberts avec onglets, totaux HC/HP, message d'info, export JSON (lignes 2026-2167)

#### 4. Courbe annuelle ✅

- Graphique de consommation annuelle (lignes 2733-2962)
- Toggle comparaison année N vs N-1
- Mode sombre adaptatif
- Export JSON

#### 5. Courbe de charge détaillée ✅

- **Graphique détaillé** ✅ : intervalle PT30M/PT15M, navigation semaine/jour, toggles comparaison (lignes 2370-3000)
- **Calendrier de navigation** ✅ : calendrier visuel CSS adaptatif, blocage hors plages disponibles (lignes 2483-2705)
- **3 raccourcis** ✅ : Aujourd'hui / Semaine dernière / Il y a un an (lignes 2620-2650)
- **Consommation HC/HP mensuelle** ✅ : graphiques en barres par mois/année, onglets, comparaison N-1, export JSON (lignes 3051-3330)
- Exports JSON disponibles pour toutes les sections

#### 6. Pics de puissance maximale ✅

- Graphiques par année glissante (365 jours) (lignes 3332-3406)
- Ligne de référence puissance souscrite
- Message informatif dépassements Linky
- Conversion W → kW automatique
- Export JSON

#### 7. Gestion du cache ✅

- Cache granulaire jour par jour (daily)
- Cache ultra-granulaire timestamp par timestamp (detail - PT30M/PT15M)
- Invalidation intelligente
- Support React Query + localStorage + IndexedDB + Redis

#### 8. Bloc d'information ✅

- Visible en permanence, même sans données chargées
- Détails sur l'API Enedis, cache, limites, disponibilité J-1

---

## Fonctionnalités principales (ordre d'affichage cible)

### 1. Sélection du PDL (Point de Livraison)

#### 1.1 Liste déroulante ✅

- Proposer un sélecteur de PDL lorsque l'utilisateur en possède plusieurs
- Afficher un message d'information si le PDL dispose de données limitées

#### 1.2 Récupération des données ✅

- Bouton "Récupérer l'historique" pour charger les données
- En mode client, la récupération se lance aussi seule (cache vide ou nouvelle synchro du backend, puis toutes les 30 min, cf. `local-client/architecture.md`) ; en mode serveur, elle reste manuelle
- Si l'utilisateur est administrateur, ajouter un bouton pour vider le cache (navigateur + Redis)
- Charger automatiquement les données depuis le cache lorsqu'elles sont disponibles
- Afficher des indicateurs de progression pour trois types de données :
  - Données quotidiennes (3 ans par pas d'un an maximum)
  - Puissance maximale (3 ans par pas d'un an maximum)
  - Données détaillées (2 ans par pas d'une semaine maximum)
  - Mode client : la plage demandée remonte jusqu'à la donnée locale la plus ancienne du PDL (`oldest_data_date` de
    `GET /sync/status/{pdl}`), au-delà de ces fenêtres, par morceaux de 365 jours ; la passerelle n'est sollicitée que
    dans la fenêtre Enedis (MED-64)
- Bilan de la récupération (MED-137, issue #235) : « Données mises en cache avec succès ! » n'est annoncé que si
  toutes les séries sont complètes. La passerelle peut rendre une courbe partielle (`success: true` avec
  `error.code = PARTIAL_DATA`, `retry_at`, `reason`) ou un refus d'Enedis (`ENEDIS_RATE_LIMITED`, `ACCESS_DENIED`) :
  - série partielle : avertissement « récupération incomplète (reçu : N jours, M points) » avec l'heure de reprise
    en heure locale, les jours reçus sont gardés, la série reste en état `error` (pas de succès affiché) ;
  - série refusée : avertissement (quota, heure de reprise) ou erreur, le cache n'est pas touché ;
  - bilan final : tout complet = succès ; une partie écrite = information « Historique incomplet : <séries> » ;
    rien d'écrit = avertissement final « Aucune donnée récupérée (<séries>) », sans mention de mise en cache ;
  - une réponse partielle s'ajoute à la série déjà en cache (`mergeMeasures`), elle ne la remplace jamais : un
    historique plus long déjà persisté n'est pas réduit. Le même hook sert la page Production.
  Un premier import de courbe de charge est volontairement étalé sur plusieurs heures par la passerelle (budget
  de courbes, MED-131) : l'avertissement est alors le comportement normal, pas une panne.

### 2. Statistiques de consommation

#### 2.1 Consommation par année ✅

- Afficher la consommation annuelle avec graphiques
- Proposer une comparaison mensuelle sur plusieurs années
- Fournir un bouton d'export en JSON
- ✅ **L'export d'une carte contient les relevés de son total** (MED-319) : total et export partagent les bornes de `analysisPeriodBlocks` et le filtre `isDayInRange`, dans tous les réglages de période (glissante, calendaire, Tempo, personnalisée). La somme des `value_wh` exportés égale `consommation_wh`, et aucun jour n'est dans deux cartes. Les dates des cartes (`formatPeriodDay`) ne dépendent pas du fuseau du navigateur

#### 2.2 Répartition HC/HP par année ✅

- ✅ **Camemberts** du ratio HC/HP par période d'analyse via des onglets (réglage « Période d'analyse », MED-38)
- ✅ **Visible dès que le PDL a des plages HC, option Base comprise** (MED-231, #274, comme en V1) : un PDL en Base qui a des plages HC renseignées garde le bloc, précédé de la mention « Votre PDL est en option Base : cette répartition est une estimation si vous passiez en HC/HP » (`BaseEstimateNotice`), pour ne pas laisser croire que le PDL est déjà en HC/HP. Sans plages HC, le bloc reste masqué en HC/HP et en Base, sauf offre Zen Flex (ci-dessous). En Base, il faut au moins une plage **lisible**, habituelle ou saisonnière, ou un jour coché entièrement HC (`hasOffpeakRanges` de `utils/offpeakHours.ts`, MED-230) : `{"ranges": []}` ou une chaîne de contrat illisible (`{"default": "..."}`) masquent le bloc, car le calcul retomberait sur le défaut 22h-6h alors que la mention annonce les plages du PDL
- ✅ **Libellé des onglets = libellé des cartes annuelles** (MED-184, `periodLabel` de `hcHpByYear`, issu de `analysisPeriodBlocks`) : `2026-2027` pour une période à cheval sur deux années (date personnalisée, Tempo), `2026` en année calendaire, année de fin en année glissante. Avec moins de 3 périodes, le titre porte ce libellé et la plage de dates passe en sous-titre. `year` reste la plage de dates (clé React, export JSON, qui gagne `periodLabel`)
- ✅ **Tempo sans plage HC remontée : repli sur 22 h-6 h** (MED-236, suite de #274) : les heures creuses Tempo étant fixées au niveau national, un PDL en option Tempo dont Enedis ne remonte aucune plage habituelle lisible (`offpeak_hours` à `null`, `{"ranges": []}` ou chaîne de contrat illisible ; les saisons et jours entièrement HC sont ignorés en Tempo) garde le bloc, calculé sur 22 h-6 h et précédé de la mention « Répartition sur 22 h-6 h, les heures creuses Tempo par défaut : aucune plage d'heures creuses n'a été remontée par Enedis pour ce PDL » (`TempoDefaultOffpeakNotice`). Le repli est **calculé, jamais écrit** dans `pdl.offpeak_hours` : une saisie de l'utilisateur ou une plage Enedis passe toujours devant, sans mention, et un changement d'offre ne laisse aucune plage fantôme. Helper unique `effectiveOffpeakHours(config, option)` et `isTempoOffpeakFallback` (`utils/offpeakHours.ts`), appliqué par le hook `useConsumptionCalcs`, les deux blocs HC/HP, le déclencheur de `index.tsx` et la courbe de charge. HC/HP et Base sans plage restent masqués
- ✅ **Offre Zen Flex : grille EDF 13h-18h et 20h-8h** (MED-237) : quand l'offre choisie pour le PDL (`selected_offer_id`, jamais l'offre de comparaison) est EDF Zen Week-End Option Flex (`isZenFlexOffer` : type `ZEN_FLEX` ou nom contenant « Option Flex », les offres de prod étant `SEASONAL`), la répartition suit les heures creuses fixées par EDF, comme la page Euro et les exports (`exporters/base.py`) : les `hc_schedules` de l'offre s'ils portent au moins une plage lisible, sinon `ZEN_FLEX_DEFAULT_OFFPEAK` (13h-18h et 20h-8h), tous les jours, samedi et dimanche compris. Les plages Enedis, les saisons et les jours cochés entièrement HC du PDL sont ignorés (`ignoresPdlSeasons`), et le bloc s'affiche même pour un PDL en option Base ou sans plage. Mention « Répartition sur 13h-18h et 20h-8h, les heures creuses fixées par EDF pour l'Option Flex… » (`ZenFlexOffpeakNotice`), à la place des mentions Base et Tempo ; elle cite les plages réellement appliquées (`formatOffpeakRanges`), donc celles des `hc_schedules` lisibles de l'offre le cas échéant. Une chaîne qui porte plusieurs plages (« 13:00-18:00, 20:00-08:00 », « HC (2H30-6H30;13H00-15H00) ») est lue en entier par `parseOffpeakHours`, comme les exports (`finditer` de `tariff.py`) ; avant la revue de MED-237, seule la première plage était lue, sur toutes les pages. **Priorité** de `effectiveOffpeakHours(config, option, offer)` : offre Zen Flex, puis repli Tempo 22 h-6 h, puis plages du PDL. L'offre est lue dans le catalogue **avec historique** (`useSelectedOffer`, `offersWithHistoryQueryOptions`, cache partagé avec la page Euro) : une grille close reste reconnue (MED-67). `useKwhOffpeak` est la source unique du déclencheur de `index.tsx`, des blocs et de la courbe ; le catalogue pouvant arriver après les relevés, l'offre fait partie des dépendances des calculs (`useConsumptionCalcs`, prop `selectedOffer`)
- ✅ **Offres qui imposent leurs heures creuses : FlexiWatt 2 saisons et offres de week-end** (MED-313) : voir [la règle](#heures-creuses-imposées-par-loffre-med-313). Le bloc s'affiche même sans plage remontée par Enedis, avec la règle pour seule mention (`OfferOffpeakNotice`, ni Base ni Tempo)
- ✅ Affichage des **totaux HC/HP** et pourcentages
- ✅ **Blocs recalculés à l'arrivée de la courbe** (MED-239) : « Récupérer » sur un navigateur vierge écrit la courbe détaillée dans le cache après le premier rendu, hors de la fenêtre de sondage de l'auto-chargement (10 x 500 ms) ; `hcHpByYear` et `monthlyHcHpByYear` (`useConsumptionCalcs`) lisent ce cache par `findAll` et ont donc `detailData` dans leurs dépendances, sans quoi les blocs annuel et mensuel restaient absents jusqu'au rechargement
- ✅ Message d'information complet :
  > _Le total HC/HP peut différer légèrement de la "Consommation par année". Cette différence provient d'une simulation basée sur les plages horaires HC/HP, car Enedis ne fournit pas ces données détaillées. Enedis transmet les données par paliers de 30 minutes : quand le passage heures creuses/heures pleines intervient au milieu d'un intervalle (plages en 23h32-5h32 par exemple), l'intervalle est réparti au prorata des minutes passées en heures creuses, comme dans les exports Home Assistant. La section "Consommation par année" est la plus précise et correspond à la base de facturation de votre fournisseur._
- ✅ Export JSON disponible

### 3. Courbe annuelle ✅

- Afficher la courbe annuelle de consommation
- Permettre la comparaison année par année

### 4. Courbe de charge détaillée

#### 4.1 Courbe de charge détaillée ✅

- ✅ Afficher la courbe des données par intervalle transmis par Enedis
- ✅ Proposer une navigation par semaine et par jour (onglets de 7 jours) avec des contrôles gauche/droite pour parcourir les semaines
  - Boutons de jour adaptatifs : affichage sur 2 lignes (date complète + puissance)
  - Responsive : nombre de jours visible calculé dynamiquement selon la largeur d'écran
- ✅ **Calendrier** respectant le CSS du site et empêchant la navigation en dehors des plages présentes en cache
  - Alignement des jours corrigé pour calendrier français (lundi en première colonne)
  - Sélection de date intelligente : navigation vers la bonne semaine puis sélection automatique du jour
  - Les jours sélectionnables et la date annoncée au clic sont ceux des relevés (heure de Paris), quel que soit le fuseau du navigateur (MED-319)
- ✅ **Trois raccourcis** au même niveau que le calendrier pour naviguer rapidement :
  - Aujourd'hui
  - Semaine dernière
  - Il y a un an
- ✅ Comparer avec l'année et la semaine précédentes lorsqu'elles sont disponibles
  - Chargement automatique depuis le cache React Query (batch data)
  - Jours comparés calculés depuis le **jour affiché** (`comparedDays` de `utils/historyRange.ts`, MED-319), jamais depuis le rang de l'onglet : un jour manquant ne décale plus la comparaison
  - Jour comparé absent du cache : bouton grisé et ligne « Semaine -1 : aucune courbe pour le 22/12/2026 ». Un 29 février n'a pas d'« Année -1 » : « le 29/02/2027 n'existe pas », sans repli sur un jour voisin
- ✅ **Export JSON de la courbe** (MED-319) : `time` et `date` à l'heure de Paris, `datetime` = instant réel en UTC (`parisInstant` de `utils/zenFlex.ts`), quel que soit le fuseau du navigateur ; le jour du passage à l'heure d'hiver, les deux relevés de 02:00 ont deux `datetime` distincts. `apiDatetime` reste la date reçue
- ✅ **Heures creuses du contrat** (MED-136, #216) : pour un contrat HC/HP, les plages HC sont ombrées sur la courbe (une zone par suite de créneaux HC, la zone va jusqu'à la fin du dernier créneau : 00:00 à 06:00 et non 05:30) et les kWh HC / HP du jour s'affichent sous chaque onglet de jour (répartition au prorata des minutes passées en HC). Sans plages HC (BASE, HC/HP sans plage, production) : ni zone ni répartition. Un PDL Tempo sans plage remontée reçoit les zones 22 h-6 h (deux zones : 00:00 à 06:00 et 22:00 à 24:00, MED-236). Une offre Zen Flex reçoit les zones de la grille EDF, week-end compris, même en option Base (00:00 à 08:00, 13:00 à 18:00 et 20:00 à 24:00, MED-237). Une offre qui impose ses heures creuses reçoit ses propres zones, jour par jour (prop `offerOffpeakRangesAt`), et la légende dit « heures creuses de votre offre » (MED-313)
- ✅ Export JSON disponible

#### 4.2 Consommation HC/HP par mois ✅

- ✅ **Graphique en barres** présentant les HC/HP par mois et par année
- ✅ **Visible en option Base avec plages HC** (MED-231, #274) : même règle et même mention d'estimation que la répartition par année (2.2) ; un PDL Tempo sans plage remontée est calculé sur 22 h-6 h avec la mention de repli (MED-236) ; une offre Zen Flex sur la grille EDF avec sa mention (MED-237) ; une offre qui impose ses heures creuses sur sa règle, avec la même mention que la répartition par année (MED-313)
- ✅ **Fenêtre glissante** (MED-136, #216) : chaque onglet est une fenêtre de 12 mois qui peut être à cheval sur deux années civiles (ex. 4 nov. 2025 → 4 nov. 2026) ; l'axe est chronologique, libellé avec l'année (« nov. 2025 », « nov. 2026 »), et les deux mois de novembre restent deux barres distinctes. La comparaison aligne les fenêtres par rang de mois (clé `monthKey` YYYY-MM) et l'infobulle indique le vrai mois de chaque fenêtre comparée
- ✅ **Onglets** dédiés pour chaque période d'analyse (MED-38) ; la période en cours d'un preset à date de début est gardée (sa plage de dates, entamée, le signale), l'onglet sélectionné par défaut est la dernière fenêtre complète
- ✅ **Libellé des onglets = libellé des cartes annuelles** (MED-207, `year` de `monthlyHcHpByYear`, issu de `analysisPeriodBlocks`) : `2026-2027` pour une période à cheval sur deux années, `2026` en année calendaire, année de fin en année glissante. Avec moins de 3 périodes, le titre porte ce libellé et la plage de dates (UTC) passe en sous-titre ; plus de « 12 mois » ni de « En cours » dans le titre, la fin de la plage dit si la période est entamée
- ✅ Comparaison avec l'année précédente si disponible
- ✅ Détection automatique des heures creuses et heures pleines
- ✅ Export JSON disponible

### 5. Pics de puissance maximale ✅

- Afficher les graphiques des pics de puissance par année
- Dessiner une ligne de référence indiquant la puissance souscrite
- Fournir des informations sur les dépassements autorisés par le Linky
  > _ℹ️ Note : ces graphiques affichent les pics de puissance maximale atteints chaque jour sur les 3 dernières années. La ligne violette en pointillés représente votre puissance souscrite (12 kVA). Le compteur Linky autorise des dépassements temporaires de cette limite ; un pic ponctuel au-dessus de cette ligne ne provoquera donc pas nécessairement de disjonction. En revanche, des dépassements réguliers ou prolongés augmentent le risque de disjonction._

### 6. Bloc d'information ✅

- ✅ Le bloc reste visible même sans données chargées ; il détaille :
  - Les données sont récupérées depuis l'API Enedis Data Connect
  - L'endpoint utilisé est `consumption/daily` (relevés quotidiens)
  - Les données sont mises en cache pour optimiser les performances
  - Récupération automatique de 1095 jours d'historique (limite maximale Enedis) ; en mode client, tout l'historique
    déjà en base locale est affiché en plus
  - Les données Enedis ne sont disponibles qu'en J-1 (hier)

---

## Technologies utilisées

- React avec TypeScript
- React Query pour la gestion du cache et des requêtes API
- Recharts pour les graphiques
- Tailwind CSS pour le style
- Support du mode sombre
- lucide-react pour les icônes
- react-hot-toast pour les notifications

## Design visuel

### Couleurs des sections

Chaque section utilise une icône colorée distinctive :

| Section                      | Icône         | Couleur                  |
| ---------------------------- | ------------- | ------------------------ |
| Statistiques de consommation | ⚡ Zap        | Ambre (`amber-500`)      |
| Graphiques de consommation   | 📊 BarChart3  | Émeraude (`emerald-500`) |
| Courbe de charge détaillée   | 📈 LineChart  | Indigo (`indigo-500`)    |
| Pics de puissance maximale   | 📉 TrendingUp | Rouge (`red-500`)        |

### Cartes statistiques annuelles

Les cartes `YearlyStatCards` utilisent des gradients colorés rotatifs :

1. **Bleu → Indigo** : `from-blue-50 to-indigo-100`
2. **Émeraude → Teal** : `from-emerald-50 to-teal-100`
3. **Violet → Violet** : `from-purple-50 to-violet-100`
4. **Ambre → Orange** : `from-amber-50 to-orange-100`

Chaque carte affiche :

- Icône Zap colorée
- Année et période (dates)
- Consommation en kWh
- Comparaison année précédente (tendance haut/bas)

### Sélecteurs d'années (tabs)

Les sélecteurs d'années utilisent les mêmes couleurs que les graphiques associés :

**Style actif :**

```css
background-color: rgba(couleur, 0.125);
border-color: couleur;
color: couleur;
```

**Style inactif :**

```css
text-gray-400 border-gray-700
hover:text-gray-200 hover:border-gray-600
```

**Couleurs par composant :**

| Composant        | Couleurs des tabs                                                              |
| ---------------- | ------------------------------------------------------------------------------ |
| AnnualCurve      | `#3B82F6` (bleu), `#10B981` (émeraude), `#F59E0B` (ambre), `#8B5CF6` (violet)  |
| PowerPeaks       | `#EF4444` (rouge), `#F59E0B` (ambre), `#10B981` (émeraude), `#8B5CF6` (violet) |
| MonthlyHcHp      | Nuances de bleu (`#3B82F6`, `#93C5FD`, `#60A5FA`, `#2563EB`)                   |
| HcHpDistribution | Nuances de bleu (`#60A5FA`, `#3B82F6`, `#93C5FD`, `#2563EB`)                   |

### Camembert HC/HP

Le camembert de répartition HC/HP utilise des couleurs semi-transparentes :

- **Heures Creuses (HC)** : `rgba(96, 165, 250, 0.6)` (bleu-400 avec 60% opacité)
- **Heures Pleines (HP)** : `rgba(251, 146, 60, 0.6)` (orange-400 avec 60% opacité)

### Graphiques avec gradients

Les conteneurs de graphiques utilisent des gradients subtils :

| Composant         | Gradient                      |
| ----------------- | ----------------------------- |
| YearlyConsumption | `from-sky-50 to-blue-100`     |
| AnnualCurve       | `from-teal-50 to-emerald-100` |
| MonthlyHcHp       | `from-indigo-50 to-cyan-100`  |
| PowerPeaks        | `from-red-50 to-orange-100`   |

## Fichiers lies

- **Frontend** : `apps/web/src/pages/ConsumptionKwh/` (dossier avec composants)
- **Tabs** : `apps/web/src/components/ConsumptionTabs.tsx`
- **API** : `apps/web/src/api/enedis.ts`, `apps/web/src/api/pdl.ts`
- **Types** : `apps/web/src/types/api.ts`
- **Backend** : `apps/api/src/routers/enedis.py`, `apps/api/src/routers/pdl.py`
- **Utils** : `apps/web/src/utils/offpeakHours.ts` (parsing plages HC/HP), `apps/web/src/utils/offerOffpeak.ts` (heures creuses imposées par l'offre)

## Notes techniques importantes

### Cache granulaire

- **Daily data** : 1 clé cache par jour (`consumption:daily:{pdl}:{date}`)
- **Detail data** : 1 clé cache par jour (`consumption:detail:daily:{pdl}:{date}`), partagée par `/consumption/detail` et `/consumption/detail/batch`, nombre de points attendus selon le pas du compteur (PT10M, PT15M, PT30M)
- **Reading type** : Stocké séparément (`consumption:reading_type:{pdl}`)

### Calculs par période ✅

- « Consommation par année » reste en année glissante, à partir de la dernière date disponible
- Cartes et courbe annuelles, HC/HP annuel et mensuel suivent le réglage « Période d'analyse » (MED-29, MED-38),
  helper `analysisPeriodBlocks` (voir `../22-settings.md`)
- Exemple glissant : dernière donnée au 23/10/2025, la période 2025 couvre du 24/10/2024 au 23/10/2025
- La plage de dates est affichée dans l'UI

### Heures creuses imposées par l'offre (MED-313)

`offerOffpeakRule(offer)` (`utils/offerOffpeak.ts`) est appelée par cette page et par la page Euro : mêmes kWh HC et HP
sur les deux, et dans les exports du client.

| Offre | Week-end | Jours fériés | Semaine |
| --- | --- | --- | --- |
| Enercoop FlexiWatt 2 saisons | creux | creux | 0h-7h et 13h-16h de novembre à mars, 11h-17h d'avril à octobre |
| Enercoop FlexiWatt Nuit & Week-end | creux | creux | 23h-6h |
| EDF Zen Week-End HC/HP (`HC_WEEKEND`) | creux | creux | heures creuses du compteur |
| OHM Week-end | creux | comme la semaine | heures creuses du compteur |

- La règle des offres de week-end dépend du **nom du fournisseur** (`useSelectedOffer` ajoute `providerName`). Tant que les
  fournisseurs ne sont pas chargés, la règle générale du type d'offre s'applique (sans jour férié), puis la répartition est
  refaite à leur arrivée. S'ils restent introuvables (`providerName` à `null`), la mention dit que la règle est la générale.
- FlexiWatt 2 saisons est reconnue par son seul nom, jours fériés compris, sans attendre les fournisseurs. Une autre offre
  `SEASONAL` d'Enercoop suit le compteur jusqu'à leur arrivée.
- **Semaine au compteur** : la saisie du compteur est lue telle quelle (`meterOffpeakHours`), saisons et jours cochés
  compris. Sans aucune plage ni jour coché, 22h-6h est supposé, et la mention le dit. De même pour une seule partie de
  l'année : saison laissée vide, ou jours d'avant la date de début, quand aucune plage habituelle ne prend le relais.
- **Sans règle** : Zen Flex et Tempo gardent leur grille. Une offre au prix unique du jour (`BASE_WEEKEND`) n'a ni heures
  creuses ni heures pleines : sa répartition suit le compteur.
- **Écart connu, option Pointe Mobile** : la page Euro écarte les jours d'hiver dont la couleur Tempo est inconnue, qu'elle
  ne peut pas chiffrer. Cette page les garde. Les kWh sont les mêmes dès que le calendrier Tempo est complet.
- **Écart connu, option Tempo au compteur avec une offre HC/HP sans règle propre** : sans plage habituelle, cette page
  suppose 22h-6h et ignore les jours cochés et les saisons (`effectiveOffpeakHours`). La page Euro et les exports les
  appliquent.
- **Exports** : même répartition que cette page hors écarts ci-dessus, repli compris (MED-318, `usual_ranges` de
  `exporters/tariff.py`). Seule différence voulue : pour une offre HC/HP ordinaire sans plage ni jour coché,
  MQTT, les capteurs et VictoriaMetrics ne publient aucune ventilation, et seul le panneau Énergie de Home Assistant
  suppose 22h-6h.

### Jour et heure de Paris (MED-313)

Répartitions HC/HP, courbe détaillée et ses comparaisons (celles de la page Production aussi, MED-319) lisent le jour et l'heure de Paris (`zenFlexDateKey`, `zenFlexClock`), jamais ceux
du navigateur : `getHours` et `getMonth` classaient mal des relevés depuis un autre fuseau. Les libellés de mois et le rang
des mois sont calculés en UTC à partir de `YYYY-MM`. Le jour du passage à l'heure d'hiver, le second passage à 2 h suit le
premier sur la courbe et dans son export, et un créneau comparé (S-1, A-1) garde sa durée quand l'heure affichée saute
ou recule (`resamplePowerKw`, MED-319). Les pics de puissance, les raccourcis « Semaine dernière » et « Il y a un an »
et les autres sélecteurs de dates suivent encore le fuseau du navigateur ; les jours proposés par le calendrier de la
courbe détaillée, non (MED-319).

### Gestion des intervalles Enedis ✅

- Parsing dynamique des intervalles ISO8601 : `PT30M`, `PT15M`, etc.
- Conversion automatique des unités (W → Wh → kWh)
- **Important** : Les valeurs Enedis sont des **fins d'intervalle**
  - Si tu reçois `11h30`, la valeur couvre `11h00 → 11h30`
  - Si tu reçois `23/10/2025 00h00`, elle correspond à `22/10/2025 23h30 → 23/10/2025 00h00`
  - Le backend (`shift_points_to_interval_start`, `apps/api/src/adapters/enedis_format.py`) soustrait l'intervalle de chaque point : le front reçoit déjà des heures de DÉBUT d'intervalle et ne décale plus rien lui-même (MED-24)
- **Pas variable dans une même courbe** : un compteur reconfiguré (PT30M → PT10M) ou le passage en PT15M mélange des pas dans une même réponse. Chaque relevé compte pour SON `interval_length` (`readingEnergyWh` dans `apps/web/src/utils/enedisMeasure.ts`), jamais pour celui du premier point (MED-24)
- L'unité est dynamique : `data.meter_reading.reading_type.unit` (W, Wh, kWh, VA...)

### Retry logic ADAM-ERR0123 ✅

- Détection automatique des erreurs "data anterior to meter activation"
- Mise à jour de `oldest_available_data_date` dans la base PDL
- Retry avec dates ajustées

### Limites API Enedis

- **Daily endpoint** : max 3 ans (1095 jours)
- **Detail endpoint** : max 2 ans (730 jours)
- **Max power** : max 3 ans (1095 jours)
- Données disponibles uniquement en J-1 (hier)

---

## Architecture actuelle du dossier ConsumptionKwh

### Structure (refactorisee)

```
apps/web/src/pages/ConsumptionKwh/
├── index.tsx                           # Page principale
├── components/
│   ├── AnnualCurve.tsx                # Courbe annuelle avec sélecteurs colorés
│   ├── BaseEstimateNotice.tsx         # Mention d'estimation HC/HP pour un PDL en Base
│   ├── DataFetchSection.tsx           # Section recuperation donnees
│   ├── HcHpDistribution.tsx           # Repartition HC/HP (camemberts)
│   ├── InfoBlock.tsx                  # Bloc d'information
│   ├── LoadingProgress.tsx            # Indicateurs de progression
│   ├── ModernButton.tsx               # Bouton moderne
│   ├── MonthlyHcHp.tsx                # HC/HP mensuel (barres)
│   ├── OfferOffpeakNotice.tsx         # Mention de la règle d'heures creuses de l'offre (week-end, 2 saisons)
│   ├── PDLSelector.tsx                # Selecteur PDL
│   ├── PowerPeaks.tsx                 # Pics de puissance avec sélecteurs colorés
│   ├── TempoDefaultOffpeakNotice.tsx  # Mention du repli 22 h-6 h pour un PDL Tempo sans plage HC
│   ├── ZenFlexOffpeakNotice.tsx       # Mention de la grille EDF 13h-18h et 20h-8h (offre Zen Flex)
│   ├── YearlyConsumption.tsx          # Comparaison mensuelle avec gradient
│   └── YearlyStatCards.tsx            # Cartes annuelles avec gradients colorés
├── hooks/
│   ├── useConsumptionCalcs.ts         # Calculs consommation
│   ├── useConsumptionData.ts          # Gestion donnees
│   ├── useConsumptionFetch.ts         # Fetch API
│   ├── useKwhOffpeak.ts               # Heures creuses de la page (Zen Flex, Tempo, règle de l'offre, plages du PDL)
│   └── useSelectedOffer.ts            # Offre choisie du PDL et son fournisseur (catalogue avec historique)
└── types/
    └── consumption.types.ts           # Types TypeScript
```

---

## Statut : Implementation complete

Toutes les fonctionnalites specifiees sont implementees et operationnelles.

Le code a ete refactorise en composants modulaires pour une meilleure maintenabilite.

### Pages associées

- **Page Euro** : Voir `02-consumption-euro.md` pour les spécifications de la page `/consumption_euro`

---

## Structure des données d'API

Le routeur de l'API Enedis est disponible ici :

`./apps/api/src/routers/enedis.py`

### Endpoints principaux

- `GET /enedis/consumption/daily/{pdl}` : Données quotidiennes (max 3 ans)
- `GET /enedis/consumption/detail/{pdl}` : Données détaillées PT30M/PT15M (max 2 ans)
- `GET /enedis/power/{pdl}` : Puissance maximale (max 3 ans)
- `DELETE /enedis/cache/{pdl}` : Vider cache Redis
