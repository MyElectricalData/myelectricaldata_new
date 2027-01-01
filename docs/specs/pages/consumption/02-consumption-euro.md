---
name: consumption-euro
id: consumption-euro
path: /consumption_euro
description: Visualisez et analysez le coût de votre consommation en euros
mode_client: true
mode_server: true
menu: Consommation
tab: <logo euro> Euro
---

# Page Consommation Euro

**Route:** `/consumption_euro`

## Description

Page permettant aux utilisateurs de **visualiser leur consommation électrique convertie en euros** selon les tarifs de leur fournisseur d'énergie. Supporte les options tarifaires BASE, HC/HP, TEMPO, EJP, saisonnières et à tarif de week-end.

## État d'implémentation

### Statut : ✅ Implémentée

La page est entièrement fonctionnelle avec toutes les fonctionnalités principales.

---

## Fonctionnalités

### 1. Prérequis et états

#### 1.1 État sans données

- Affiche un message invitant l'utilisateur à récupérer ses données via le bouton "Récupérer" du header
- Bloc informatif avec les étapes : Récupérer → Sélectionner offre → Visualiser

#### 1.2 État sans offre sélectionnée

- **Sélecteur d'offre intégré** : L'utilisateur peut directement choisir son offre tarifaire depuis la page
- Sélection en cascade : Fournisseur → Type d'offre → Offre spécifique
- Filtrage automatique par puissance souscrite du PDL
- Désactivé en mode démo avec message explicatif

#### 1.3 Auto-chargement démo

- Détection automatique du compte démo
- Chargement automatique des données si non présentes en cache
- Suivi du PDL pour éviter les rechargements inutiles

### 2. Statistiques de coûts

#### 2.1 Cartes de synthèse (`EuroCostCards`)

- Coût total sur la période
- Coût moyen mensuel
- Coût moyen journalier
- Évolution par rapport à l'année précédente

Calcul (`useConsumptionEuroCalcs`) :

- Deux périodes selon le réglage « Période d'analyse » (MED-38, `analysisPeriodBlocks`) : la période en cours,
  jusqu'au jour du dernier relevé, et la période précédente, en jours calendaires entiers. En année glissante, ce
  sont deux périodes de 365 jours (MED-127). L'évolution affichée compare le coût moyen par jour couvert.
- Les moyennes se calculent sur les **jours couverts** par des données (`days`, somme des jours avec au moins un
  relevé), pas sur le nombre de mois du calendrier : une période du 14 novembre au 13 novembre touche 13 mois mais
  n'en représente que 12. `avgDailyCost = totalCost / days`, `avgMonthlyCost = avgDailyCost × 365,25 / 12`
  (mois moyen de 30,44 jours), `avgMonthlyKwh` de même.
- Limite connue : un jour compte entier dès qu'il porte un relevé, même si sa courbe est incomplète (coupure de
  collecte). Les jours livrés par Enedis sont entiers ; un trou intra-journalier sous-estime légèrement la moyenne.
  Même convention que le prorata de l'abonnement (`daysWithData / jours du mois`).
- La carte affiche « Sur N jours (x mois) » ; l'équivalent en mois n'apparaît qu'à partir d'un mois couvert.
- Dès 300 jours couverts, elle ajoute l'équivalent d'une mensualisation en 11 prélèvements
  (`avgDailyCost × 365,25 / 11`).

#### 2.2 Section pliable/dépliable

- Persistance de l'état d'expansion

### 3. Carte de tarification (`OfferPricingCard`)

- Affichage du nom du fournisseur et de l'offre
- Logo du fournisseur (via Clearbit API)
- Détail des prix par tranche (BASE, HP, HC, TEMPO)
- Offre saisonnière (MED-304) : prix d'hiver, d'été et de jour de pointe, avec ce qui fixe les heures creuses
  (compteur ou Enercoop) et la mention des jours de pointe estimés
- Offre à tarif de week-end (MED-306) : prix de semaine et de week-end, jours concernés et ce qui fixe les heures
  creuses ; OHM : heures creuses par défaut ; Zen Week-End Plus : jour choisi
  compté seulement s'il est coché entièrement creux sur le compteur (`HC_WEEKEND`), jamais en `BASE_WEEKEND`
- Puissance souscrite
- **Comparaison d'offres** : Possibilité de comparer avec une autre offre compatible
- Tarif réglementé (MED-284) : la carte montre la grille en vigueur aujourd'hui et précise que les coûts suivent le prix de chaque jour
- EJP (issue #299), limite connue : l'EJP n'est pas traité comme un tarif réglementé à grilles successives. Le prix de
  l'offre choisie s'applique à tous les jours, y compris ceux d'avant sa grille (avant le 1er août 2026 pour la grille
  actuelle)

### 4. Graphiques (`EuroYearlyChart`)

- Graphique en barres des coûts mensuels
- Support du mode sombre
- Comparaison visuelle N vs N-1 (si données disponibles)
- Mois présent deux fois (MED-308, `euroMonths.ts`) : une période coupée en cours de mois (année glissante, date
  personnalisée) touche deux fois le même mois du calendrier. L'axe devient chronologique, avec 13 points, et ce mois
  en a deux, nommés avec l'année de chaque période (« déc. 2025 / 2024 » puis « déc. 2026 / 2025 »), ou « (fin) » et
  « (début) » quand un historique court y montre deux parties du même mois. Les périodes sont
  alignées à un an d'écart. L'infobulle donne le mois exact et les jours couverts de chaque point. Les barres, le détail
  HC/HP, le tableau et la courbe du détail mensuel partagent ces lignes : leur somme est le total de la période.
  Sans mois double (année Tempo, calendaire), l'axe garde ses 12 mois de janvier à décembre

### 5. Détail mensuel (`EuroMonthlyBreakdown`)

- Tableau détaillé mois par mois
- Répartition HC/HP pour les offres concernées
- Comparaison avec l'année précédente
- Bloc « Taxes et contributions (estimation) » (`EuroTaxBreakdown`) dans le détail de chaque période :
  énergie HT, accise sur l'électricité, abonnement HT (CTA comprise) et TVA, avec leur part du total TTC.
  Taux du mois des prix de l'offre ; taux du mois consommé au tarif réglementé (MED-284)

### 6. Bloc informatif (`InfoBlock`)

- Explication du fonctionnement des calculs
- Pliable/dépliable (auto-déplié si pas de données)

---

## Architecture

```
apps/web/src/pages/ConsumptionEuro/
├── index.tsx                           # Page principale avec états et logique
├── components/
│   ├── EuroCostCards.tsx              # Cartes statistiques (total, moyenne, évolution)
│   ├── EuroYearlyChart.tsx            # Graphique des coûts mensuels
│   ├── EuroMonthlyBreakdown.tsx       # Tableau détaillé par mois
│   ├── euroMonths.ts                  # Lignes par mois communes à la courbe, aux barres et au tableau (MED-308)
│   ├── EuroTaxBreakdown.tsx           # Détail des taxes comprises dans le total
│   ├── OfferPricingCard.tsx           # Détail de l'offre + comparaison
│   ├── RegulatedGridNotice.tsx        # Jours chiffrés sans grille réglementée connue
│   └── InfoBlock.tsx                  # Bloc informatif
├── hooks/
│   ├── useConsumptionDetailCache.ts   # Relevés détaillés du cache, suivis par abonnement (MED-181) ; s'appuie sur hooks/useDetailCache.ts, partagé avec la page Production (MED-185)
│   ├── useConsumptionEuroCalcs.ts     # Calculs des coûts (HC/HP, TEMPO, BASE, saisonnières, week-end)
│   └── useEuroOffers.ts               # Offres, fournisseurs, offre du PDL (même close), comparateur
└── types/
    └── euro.types.ts                  # Types TypeScript (YearlyCost, etc.)
```

### Composant partagé

- `apps/web/src/components/OfferSelector.tsx` : Sélecteur d'offre en cascade (utilisé aussi dans PDLCard)

---

## Flux de données

### Sources de données

1. **Consommation détaillée** (depuis cache React Query)
   - Clé : `['consumptionDetail', pdl]`
   - Données demi-horaires ou horaires
   - Séparation HC/HP via les plages horaires du PDL, au prorata des minutes quand une plage commence ou finit dans un créneau de 30 min

2. **Offres tarifaires** (depuis API, historique compris)
   - Clé : `['energy-offers', 'with-history']`, définie une seule fois dans `apps/web/src/api/energyQueries.ts` (`offersWithHistoryQueryOptions`)
   - Appel `energyApi.getOffers(undefined, true)` : sans `include_history`, l'API ne rend que les offres actives et non expirées, et un PDL dont l'offre est close (`valid_to` passé ou `is_active` faux) perdrait son calcul en euros (MED-67)
   - Le cache contient toujours un `EnergyOffer[]`, partagé avec le Simulateur, `OfferSelector` et la contribution : toute lecture passe par `offersWithHistoryQueryOptions()`, jamais par un `queryFn` écrit à la main (une forme différente sous la même clé casserait l'autre page)

3. **Fournisseurs** (depuis API)
   - Clé : `['energy-providers']`, même règle (`providersQueryOptions`)
   - Noms et logos des fournisseurs

### Offre close du PDL

- `isOfferExpired` (`apps/web/src/utils/offers.ts`) : close = désactivée ou `valid_to` passé, même règle que le filtre de l'API
- `OfferPricingCard` affiche sous le nom de l'offre le badge « Offre close depuis le JJ/MM/AAAA · changer d'offre » (date en UTC, lien vers `/dashboard`), sauf si une offre de comparaison est choisie
- Le comparateur ne liste que les offres en cours de même puissance, plus l'offre du PDL (« Actuelle ») même close

### Tarif réglementé : une grille par jour (MED-284)

- Règle dans `apps/web/src/utils/regulatedTariff.ts`, identique côté API (`services/regulated_tariff.py`) : fournisseur
  EDF et (« Tarif Bleu » de type `BASE` ou `HC_HP`, ou type `TEMPO`)
- Grilles successives : même fournisseur, même type, même puissance. Une grille close reste valable pour le passé ; une
  grille désactivée sans date de fin, incomplète ou de durée nulle est écartée
- Grille d'un jour : celle en vigueur à midi, heure de Paris ; la plus récente en cas de chevauchement. La couleur Tempo
  suit la journée de 6 h à 6 h, la grille le jour civil
- Abonnement : même prorata (jours avec relevés / jours du mois), chaque jour à l'abonnement de sa grille
- Jour sans grille connue : prix de l'offre choisie, signalé par `RegulatedGridNotice` et dans les exports JSON
  (`unknownGridDays`)
- `selected_offer_id` n'est jamais modifié. Un PDL resté sur une ancienne grille n'affiche plus « Offre close » si une
  grille est en vigueur, et le comparateur ne propose pas les autres grilles de la même offre
- L'offre de comparaison suit la même règle si elle est réglementée ; offres de marché et saisies : grille unique
- Le simulateur, lui, chiffre les offres à la grille d'aujourd'hui (sauf l'offre actuelle close, qui garde la sienne) :
  choix voulu, les deux pages ne répondent pas à la même question (voir [la spécification du simulateur](../05-simulator.md#prix-utilisés--ceux-daujourdhui-choix-med-310))
- Le simulateur ne change pas : il classe les offres à leurs prix actuels

4. **Configuration PDL**
   - `selected_offer_id` : ID de l'offre sélectionnée
   - `subscribed_power` : Puissance souscrite (pour filtrage)
   - `offpeak_hours` : Plages heures creuses

### Mutations

- `pdlApi.updateSelectedOffer(pdlId, offerId)` : Mise à jour de l'offre sélectionnée

---

## Calculs des coûts

Le hook `useConsumptionEuroCalcs` effectue les calculs selon le type d'offre :

```typescript
// BASE
cost = consumption_kwh * price_base;

// HC/HP
cost = consumption_hc * price_hc + consumption_hp * price_hp;

// TEMPO (6 prix différents)
cost = sum(
  consumption_blue_hc * price_blue_hc +
    consumption_blue_hp * price_blue_hp +
    consumption_white_hc * price_white_hc +
    consumption_white_hp * price_white_hp +
    consumption_red_hc * price_red_hc +
    consumption_red_hp * price_red_hp,
);
```

Heure et jour de chaque relevé (MED-269) : tout est lu à l'**heure de Paris**, quel que soit le fuseau du
navigateur (`zenFlexClock` et `zenFlexDateKey`, `utils/zenFlex.ts`). Le découpage HC/HP (plages du PDL, grille
Zen Flex) en dépend pour toutes les offres. En Tempo, la couleur est celle du **jour Tempo**, de 6 h à 6 h
(`tempoDayOf`, `utils/simulatorCalendar.ts`, comme le simulateur et l'export Home Assistant) : un relevé de 0 h
à 6 h prend la couleur de la veille, donc la nuit qui suit un jour Rouge est facturée au tarif HC Rouge.
`tempo/days` est demandé dès la veille du premier jour de la plus ancienne période analysée à relevés
(`tempoColorsFetchStart`, MED-273) pour colorer les relevés de 0 h à 6 h de ce premier jour, jusqu'à aujourd'hui.
Avant MED-269, le jour retenu était le jour UTC du relevé (`toISOString`) et l'heure celle du navigateur ; avant
MED-273, la fenêtre était fixe (aujourd'hui moins 2 ans), donc un cache arrêté tôt (dernier relevé en janvier
2025) laissait des jours sans couleur, facturés en Bleu sans avertissement.

Relevés en double (MED-308, `dedupeLots`, `utils/enedisMeasure.ts`) : quand plusieurs lots du cache se recouvrent, le
lot qui porte le plus d'occurrences d'un horodatage gagne, le premier à égalité ; une date impossible est écartée. Quand
les relevés reçus portent les deux occurrences de l'heure répétée du passage à l'heure d'hiver (02:xx, dernier dimanche
d'octobre), elle compte deux fois, comme au simulateur, quel que soit le fuseau du navigateur. La base du client local
n'en garde qu'une (limite connue, `docs/local-client/architecture.md`). La répartition HC/HP de la page Consommation
kWh suit la même règle.

Jours Tempo sans couleur (MED-273, comme le simulateur, MED-264) : un relevé dont le jour Tempo n'a pas de couleur
(trou du serveur, requête `tempo/days` en échec ou `success: false`) n'est **plus facturé en Bleu**. Il est
non chiffrable : exclu des euros, des kWh et des jours couverts (l'abonnement au prorata et les moyennes portent
sur les seuls jours chiffrés). `YearlyCost.tempoUncoloredDays` (avec `tempoUncoloredFirstDay` et
`tempoUncoloredLastDay`) les compte, et le bandeau ambre `TempoUncoloredNotice` (au-dessus des sections de la page)
en donne le nombre et la plage, en précisant que ces jours sont aussi absents des kWh de la page (écart avec la
page Consommation kWh). Tant que les couleurs ne sont pas arrivées, rien n'est calculé (état « Calcul des coûts
en cours… », jamais de chiffres faux). Une période dont aucun jour n'est chiffré garde ses lignes à 0 et masque
les comparaisons (cartes, variation annuelle, graphique annuel), sans division par zéro. Les offres sans
couleur Tempo ni prix de jour de pointe n'attendent pas `tempo/days` (requête inactive).

### Offres saisonnières (MED-304)

Type `SEASONAL` hors Zen Flex. La règle est celle du simulateur (`utils/simulatorSeasonal.ts`, MED-303), appelée par
les deux pages : sur les mêmes relevés, elles donnent le même coût de l'énergie.

- **Saison** : au jour civil de Paris de chaque relevé, hiver du 1er novembre au 31 mars, été du 1er avril au
  31 octobre (`seasonOf`). Un prix d'été absent prend celui de l'hiver. Avant MED-304, le prix d'hiver s'appliquait
  toute l'année
- **Heures creuses** : celles du compteur (saisons du PDL comprises), sauf les offres « 2 saisons » d'Enercoop
  (`isEnercoopTwoSeasonsOffer`) qui ont les leurs (`enercoopOffpeakRanges`) : 0h-7h et 13h-16h l'hiver, 11h-17h l'été,
  week-ends et jours fériés nationaux entiers
- **Jours de pointe** (`peak_day_price` renseigné, option Pointe Mobile) : estimés par les jours rouges Tempo, au jour
  civil. Enercoop : les 15 premiers de chaque saison, heures pleines seules, comptés sur tout le calendrier chargé
  depuis le 1er novembre (`seasonColorsFetchStart`), jours sans relevé compris. Les kWh de pointe restent comptés en HP
- **Jour sans couleur** : de novembre à mars, exclu et signalé par `TempoUncoloredNotice`, comme en Tempo ; l'été, il
  est chiffré normalement
- Écarts connus avec le simulateur : abonnement (prorata des jours couverts ici), prix d'été absent (compté zéro au
  simulateur, aucune offre du catalogue concernée), relevés datés avec un décalage horaire comme ceux du compte de
  démonstration (ramenés à l'heure de Paris ici, lus tels quels au simulateur)
- Limite commune aux deux pages : un jour rouge absent du calendrier Tempo avant le premier relevé n'entre pas dans le
  quota d'Enercoop, et un 16e jour rouge peut alors être chiffré au prix de pointe sans signalement

### Offres à tarif de week-end (MED-306)

Types `BASE_WEEKEND`, `HC_WEEKEND`, `HC_NUIT_WEEKEND` (et l'ancien `WEEKEND`). La règle est celle du simulateur
(`utils/simulatorWeekend.ts`), appelée par les deux pages ; tableau par fournisseur et sources dans
[la spécification du simulateur](../05-simulator.md#offres-à-tarif-de-week-end-med-306). Avant MED-306, le prix de semaine
s'appliquait tous les jours, avec les heures creuses du compteur.

- **Jours au prix réduit** : samedi et dimanche entiers, plus les fériés nationaux chez EDF, Engie et Enercoop, au jour
  civil de Paris. Ils comptent entièrement en HC, sauf en `BASE_WEEKEND` où la répartition HC/HP reste celle du compteur
- **Prix relevé par relevé**, comme en Tempo : les totaux du mois gardent le prix de chaque jour
- Écarts connus avec le simulateur : les mêmes que pour les offres saisonnières (abonnement). Une offre `HC_HP` à
  prix de week-end serait chiffrée avec ce prix au simulateur et sans lui ici : aucune au catalogue le 30/12/2026

Les heures creuses imposées par l'offre (FlexiWatt 2 saisons et offres de week-end) viennent de `offerOffpeakRule`
(`utils/offerOffpeak.ts`), partagée avec la page Consommation kWh : une nouvelle règle d'heures creuses se pose là, pas
dans le hook de cette page, sinon les deux pages ne donnent plus les mêmes kWh HC et HP
([détail](01-consumption-kwh.md#heures-creuses-imposées-par-loffre-med-313)).

### Taxes incluses

Les prix des offres sont en TTC et incluent :

- TURPE (acheminement)
- Accise sur l'électricité (ex-TICFE / CSPE) et CTA
- TVA : 20 % sur la consommation ; sur l'abonnement, 5,5 % jusqu'au 31 juillet 2025 puis 20 % depuis le 1er août 2025

### Détail des taxes (`utils/electricityTaxes.ts`)

Le bloc `EuroTaxBreakdown` retrouve, mois par mois, ce que contient le total TTC (rien n'est ajouté) :

```typescript
consommationHT = consommationTTC / 1.2
moisTaux = offerPriceMonth(offre) ?? mois  // valid_from, à défaut price_updated_at de l'offre, au jour de Paris (MED-335)
accise = kWh * acciseRate(moisTaux)      // tarif légal « ménages » en vigueur à cette date
energieHT = consommationHT - accise      // fourniture et acheminement
abonnementHT = abonnementTTC / (1 + subscriptionVatRate(moisTaux))  // 5,5 % avant 2025-08, 20 % ensuite
TVA = (consommationTTC - consommationHT) + (abonnementTTC - abonnementHT)
```

Les taux suivent la date des prix de l'offre, pas le mois consommé : la page applique le prix actuel de l'offre
à toute la période, et ce prix TTC contient l'accise et la TVA d'abonnement de sa date. Retirer le taux d'un mois
ancien (1 €/MWh en 2023, TVA d'abonnement à 5,5 % avant août 2025) gonflerait l'énergie HT et l'abonnement HT.
Sans date connue sur l'offre, chaque mois garde son propre taux.

L'énergie HT peut être négative si le prix TTC de l'offre est inférieur à l'accise TTC (heures gratuites) :
elle s'affiche telle quelle pour que les lignes redonnent le total, seule la barre de répartition est bornée à 0.

Tarifs d'accise (€/kWh HT) : 0,0225 (2016), 0,001 (février 2022), 0,021 (février 2024), 0,0337 (février 2025),
0,02998 (août 2025), 0,03085 (février 2026), 0,03062 (août 2026). Les taux suivants s'ajoutent dans `ACCISE_RATES`.

La CTA est calculée sur la part fixe du TURPE, absente des données d'offre : elle reste comprise dans l'abonnement HT.

---

## États visuels

### Loading states

1. **Initialisation** : Écran vide pendant 100ms
2. **Chargement depuis cache** : `LoadingOverlay` avec `LoadingPlaceholder`
3. **Suivi du cache par abonnement** (MED-181, remplace l'ancien sondage de 5 s) : `useConsumptionDetailCache(pdl)` s'abonne au `QueryCache` et renvoie les relevés `['consumptionDetail', pdl, ...]` (préfixe de clé). Événements pris en compte : `updated`, `removed`, et `added` si la requête porte déjà des données (cache persisté restauré par `hydrate`). La page en tire `hasDataInCache`, le calcul des coûts en dépend : un « Récupérer » lancé à tout moment, et chaque lot d'une récupération progressive, actualisent l'écran sans changer de page. L'instantané est lié à son PDL (aucun rendu n'expose les relevés du PDL précédent)

### Dark mode

- Détection automatique via MutationObserver sur `document.documentElement`
- Passage du flag `isDarkMode` aux composants graphiques

---

## Workflow utilisateur

1. **Navigation** vers `/consumption_euro`
2. **Si pas de données** : Message d'invitation + bouton "Récupérer" dans le header
3. **Si pas d'offre** : Sélecteur d'offre intégré à la page
4. **Si données + offre** : Affichage complet des statistiques et graphiques
5. **Optionnel** : Comparaison avec une autre offre via `OfferPricingCard`

---

## APIs backend utilisées

| Endpoint                | Méthode  | Description                            |
| ----------------------- | -------- | -------------------------------------- |
| `GET /pdls`             | Query    | Liste des PDLs avec offre sélectionnée |
| `GET /energy-providers` | Query    | Liste des fournisseurs                 |
| `GET /energy/offers?include_history=true` | Query | Liste des offres tarifaires, closes comprises |
| `PUT /pdls/{id}/offer`  | Mutation | Mise à jour de l'offre sélectionnée    |

---

## Fichiers liés

- **Frontend** : `apps/web/src/pages/ConsumptionEuro/`
- **Composant partagé** : `apps/web/src/components/OfferSelector.tsx`
- **API offres** : `apps/api/src/routers/energy_offers.py`
- **API PDL** : `apps/api/src/routers/pdl.py`
- **Types** : `apps/web/src/types/api.ts`

---

## Notes techniques

### Cache React Query - staleTime

La requête `['pdls']` utilise un `staleTime: 30 * 1000` (30 secondes) pour garantir que les modifications de fournisseur faites dans le Dashboard sont immédiatement visibles sur cette page sans nécessiter de refresh manuel.

```typescript
const { data: pdlsData } = useQuery({
  queryKey: ["pdls"],
  queryFn: async () => {
    /* ... */
  },
  staleTime: 30 * 1000, // Important pour la synchronisation fournisseur
});
```

Voir [Troubleshooting - Sync Fournisseur staleTime](/docs/troubleshooting/pdl-provider-sync-staletime.md) pour plus de détails.
