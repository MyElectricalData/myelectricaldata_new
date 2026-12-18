---
name: simulator
id: simulator
path: /simulator
description: Comparateur automatique des offres d'electricite
mode_client: false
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
| **2025**         | 1er janvier au 31 decembre (ou J-1 si annee en cours)  | Toujours visible               |
| **2024**         | Annee complete 2024                                    | Toujours visible               |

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

### Informations additionnelles (FAIT)

- Consommation totale sur période
- Économies potentielles
- Bloc d'information toujours visible

## Calcul de l'abonnement (#279)

Code : `apps/web/src/utils/simulatorSubscription.ts` (`billedMonthsFromDays`, `describeSubscriptionPeriod`).

- **Mois facturés** : somme, pour chaque jour couvert par des données, de `1 / nombre de jours de son mois calendaire` (et non plus `jours / 30,44`). Une année complète vaut exactement 12 mois, bissextile comprise ; une année glissante sans trou (365 ou 366 jours, du J au J-1 un an plus tard) vaut 12 mois pile.
- **Période courte ou trouée** : le nombre réel de mois est utilisé et affiché tel quel (ex. 41 jours = 1,35 mois). Les jours sans données ne sont pas comblés ni extrapolés à l'année.
- **Arrondi** : le coût est calculé sur les mois arrondis au centième, pour que « prix mensuel × N mois » affiché retombe exactement sur le montant.
- **Libellés** : « × 12 mois » et « €/an » (écran et PDF) seulement quand la période vaut 12 mois ; sinon « × 1,35 mois », « € » et « sur la période (N jours) ». Le prix mensuel s'affiche avec 2 à 5 décimales (`subscription_price` est un `Numeric(10, 5)`), zéros inutiles retirés.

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
2. **BASE_WEEKEND** : Différencié semaine/week-end
3. **HC_HP** : Selon config PDL
4. **HC_NUIT_WEEKEND** : 23h-6h + week-end
5. **HC_WEEKEND** : Week-end + heures PDL
6. **SEASONAL** : Hiver/Été avec jours de pointe
7. **TEMPO** : 3 couleurs (Bleu/Blanc/Rouge)
8. **EJP** : 22 jours de pointe/an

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
