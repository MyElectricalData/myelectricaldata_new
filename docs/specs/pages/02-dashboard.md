---
name: dashboard
id: dashboard
path: /dashboard
description: Tableau de bord principal pour gérer les Points De Livraison (PDL)
mode_client: true
mode_server: true
menu: Tableau de bord
---

# Tableau de bord

Tableau de bord principal pour gérer les Points De Livraison (PDL) et accéder aux données Enedis.

## Features

| Feature                              | Statut | Mode           |
| ------------------------------------ | ------ | -------------- |
| Liste des PDL actifs/inactifs        | FAIT   | Serveur+Client |
| Consentement Enedis                  | FAIT   | Serveur        |
| Synchronisation gateway              | FAIT   | Client         |
| Drag & drop pour réorganiser les PDL | FAIT   | Serveur+Client |
| Recherche PDL par nom ou numéro      | FAIT   | Serveur+Client |
| Tri personnalisé/date/nom/numéro     | FAIT   | Serveur+Client |
| Activation/désactivation des PDL     | FAIT   | Serveur+Client |
| Liaison PDL consommation-production  | FAIT   | Serveur+Client |
| Sélection offre tarifaire par PDL    | FAIT   | Serveur+Client |
| Offre aux prix saisis à la main      | FAIT   | Client         |
| Configuration heures creuses         | FAIT   | Serveur+Client |
| Heures creuses saisonnières          | FAIT   | Serveur+Client |
| Jours entièrement HC                 | FAIT   | Serveur+Client |
| Mode démo avec données fictives      | FAIT   | Serveur        |
| Onboarding tour guidé                | FAIT   | Serveur        |
| Raccourcis clavier                   | FAIT   | Serveur+Client |
| Notifications toast                  | FAIT   | Serveur+Client |

## Raccourcis clavier

| Touche           | Action                  |
| ---------------- | ----------------------- |
| `C`              | Consentement Enedis     |
| `Shift+?`        | Afficher les raccourcis |
| `Ctrl+K`/`Cmd+K` | Rechercher un PDL       |
| `Escape`         | Fermer les modals       |

## Fichiers

| Type       | Fichier                                     |
| ---------- | ------------------------------------------- |
| Page       | `apps/web/src/pages/Dashboard.tsx`          |
| Composants | `apps/web/src/components/PDLCard.tsx`       |
|            | `apps/web/src/components/OfferSelector.tsx` |
|            | `apps/web/src/components/PDLDetails.tsx`    |
| API        | `apps/web/src/api/pdl.ts`                   |
|            | `apps/web/src/api/oauth.ts`                 |
| Backend    | `apps/api/src/routers/pdl.py`               |
|            | `apps/api/src/routers/oauth.py`             |

---

## API Endpoints

### Activation/Désactivation PDL

```http
PATCH /api/pdl/{pdl_id}/active
Content-Type: application/json

{ "is_active": true }
```

### Liaison PDL Production

```http
PATCH /api/pdl/{pdl_id}/link-production
Content-Type: application/json

{ "linked_production_pdl_id": "uuid" | null }
```

**Validations :**

- PDL source : `has_consumption = true`
- PDL cible : `has_production = true`
- Même utilisateur
- Pas d'auto-liaison

### Sélection Offre Tarifaire

```http
PATCH /api/pdl/{pdl_id}/offer
Content-Type: application/json

{ "selected_offer_id": "uuid" | null }
```

### Offre aux prix saisis (mode client)

```http
POST   /api/energy/custom-offers
PUT    /api/energy/custom-offers/{offer_id}
DELETE /api/energy/custom-offers/{offer_id}
Content-Type: application/json

{
  "name": "Mon offre",
  "offer_type": "BASE" | "HC_HP",
  "power_kva": 6 | null,
  "subscription_price": 18.36,
  "base_price": 0.2082,
  "hc_price": 0.1493,
  "hp_price": 0.1885
}
```

- Mode client uniquement (404 en mode serveur), refusé en mode démo.
- `base_price` est requis pour `BASE`, `hc_price` et `hp_price` pour `HC_HP` ; les prix sans objet pour le type choisi sont effacés.
- Les offres sont rangées sous le fournisseur réservé `custom-offers` (« Mes prix (saisie manuelle) »), créé au premier enregistrement. La synchronisation avec la passerelle, qui supprime les offres absentes à distance, ignore ce fournisseur et ses offres.
- `PUT` et `DELETE` ne touchent que ces offres (`NOT_FOUND` pour une offre de la passerelle). `DELETE` retire l'offre des PDL qui l'avaient sélectionnée.

### Réorganisation PDL

```http
PATCH /api/pdl/reorder
Content-Type: application/json

{ "orders": [{ "id": "uuid", "order": 0 }, ...] }
```

---

## Interface utilisateur

### Carte PDL (PDLCard)

Chaque PDL affiche :

- Nom personnalisé ou numéro PDL
- Puissance souscrite (kVA)
- Heures creuses configurées
- Statut actif/inactif
- Offre tarifaire sélectionnée

**Actions disponibles :**

| Action    | Icône   | Description                   |
| --------- | ------- | ----------------------------- |
| Détails   | Info    | Voir contrat et adresse       |
| Sync      | Refresh | Synchroniser avec Enedis      |
| Activer   | Eye     | Activer/désactiver le PDL     |
| Supprimer | Trash   | Supprimer (avec confirmation) |

### Sélecteur d'offre tarifaire

3 sélecteurs en cascade :

1. **Fournisseur** : EDF, Enercoop, TotalEnergies...
2. **Type** : Base, HC/HP, Tempo, EJP, Weekend, Saisonnier
3. **Offre** : Nom spécifique

**Types d'offres et prix :**

| Type     | Prix affichés                        |
| -------- | ------------------------------------ |
| BASE     | Prix kWh unique                      |
| HC_HP    | Heures Pleines, Heures Creuses       |
| TEMPO    | Bleu HP/HC, Blanc HP/HC, Rouge HP/HC |
| EJP      | Jours normaux, Jours de pointe       |
| WEEKEND  | Semaine HP/HC, Week-end HP/HC        |
| SEASONAL | Hiver HP/HC, Été HP/HC, Pointe       |

### Saisie de ses propres prix (mode client)

Sous le sélecteur, le lien **« Mon offre n'est pas dans la liste : saisir mes prix »** (composant `CustomOfferForm`) ouvre un formulaire pour un contrat absent de la base des offres (grille souscrite avant la grille actuelle, offre locale…) :

- nom de l'offre, option tarifaire (Base ou Heures Creuses / Pleines), puissance souscrite (celle du PDL par défaut) ;
- abonnement en €/mois et prix du kWh TTC ; la virgule décimale est acceptée.

À l'enregistrement, l'offre est créée puis sélectionnée sur le PDL : la page Consommation (€), le simulateur et les exports l'utilisent comme les autres offres. Quand l'offre sélectionnée est une offre saisie, le lien devient **« Modifier mes prix »** et le formulaire propose aussi **« Supprimer cette offre »**. Masqué en mode serveur et en mode démo.

### Origine de la puissance et des heures creuses (mode client)

Sous chacun des deux champs, le composant `ContractSourceNotice` dit si la valeur est une saisie suivie partout, ou si les exports suivent une autre valeur, celle d'Enedis (MED-295, #293). Textes et boutons : [interface du client](../../local-client/interface.md).

- Règle unique dans `services/effective_contract.py` : une saisie marquée l'emporte, sinon les pages lisent le PDL et les exports `ContractData`.
- La marque vit dans la clé `manual` de `offpeak_hours`, transportée par la passerelle : `{"subscribed_power": {"at": "2026-12-29", "value": 6, "enedis": 9}, "offpeak_hours": {"at": "2026-12-29", "value": [[1200, 480]]}}` (plages en minutes). Elle ne vaut que si le PDL porte encore `value`.
- `PATCH /pdl/{id}/contract` marque un champ modifié ; `keep: ["subscribed_power"]` marque la valeur en place sans la changer. Le client envoie toujours `manual`, même vide : sans cette clé, la passerelle prendrait un retour à Enedis pour une saisie.
- `GET /pdl` : la passerelle rend `manual` tel quel ; le client le retire et rend `contract_sources` (`source`, `since`, `enedis`, `enedis_changed`, `differs`).
- PDL partagé : message sans bouton. Offre Tempo ou Zen Flex : rien sous les heures creuses. Mode serveur : rien.

### Heures creuses saisonnières

Sous les plages d'heures creuses, le bloc **« Heures creuses saisonnières »** (composant `SeasonalOffpeakEditor`) suit la réforme des heures creuses (TURPE 7) : plages d'**hiver** (1er novembre → 31 mars) et d'**été** (1er avril → 31 octobre), à partir d'une date.

- Enregistrées dans la clé `seasons` de `offpeak_hours` : `{"ranges": [...], "seasons": {"since": "2026-11-01", "winter": ["22:00-06:00"], "summer": ["02:00-06:00", "11:00-15:00"]}}`.
- Conservées par la synchronisation (passerelle ou contrat Enedis) et par la modification des plages habituelles ; `"seasons": null` les retire.
- Avant la date de début, et pour une saison sans plage, les plages habituelles s'appliquent : l'historique garde ses anciennes heures creuses. Sans plage habituelle non plus : 22h-6h, ou heures pleines si des jours sont cochés entièrement HC (MED-318, même règle côté web et exports).
- Utilisées par les pages Consommation (kWh et €, dont la courbe détaillée), le simulateur et les exports (`exporters/tariff.py`, statistiques des capteurs Home Assistant comprises) pour les options heures pleines / heures creuses. Sans effet avec Tempo (22h-6h toute l'année, hors réforme), avec la grille fournisseur Zen Flex et avec une offre Base, sauf pour la répartition HC/HP de la page Consommation (kWh), qui reste affichée en option Base comme une estimation (MED-231, #274 ; voir `consumption/01-consumption-kwh.md`, 2.2).
- Exception au simulateur et à la page Consommation (€) : les offres « FlexiWatt 2 saisons » d'Enercoop ont leurs propres heures creuses, ni les plages du PDL, ni les saisons, ni les jours entièrement HC ne s'y appliquent (MED-303 et MED-304, voir `05-simulator.md` et `consumption/02-consumption-euro.md`).
- Saison et date de début lues au **jour de Paris** du relevé : jour de l'API côté web (`offpeakRangesResolver(offpeak_hours)("2026-04-01T00:00:00")`), date du relevé côté exports (`SeasonalRanges.for_day`), quel que soit le fuseau du navigateur ou du serveur.
- Simulateur : même règle que la page Consommation (€), minutes, plages multiples et jours entièrement HC compris (MED-310, voir `05-simulator.md`). Une heure hors de toutes les plages lues est HP : le repli 22h-6h ne sert que sans plage lisible ni jour coché.

### Jours entièrement HC

Section **« Jours entièrement HC »** du même composant (`SeasonalOffpeakEditor`), hors du bloc saisons : elle s'enregistre seule et sans plage saisonnière (PR #268 de bombhey, suite MED-230).

- Mise en forme (MED-250) : bloc « Jours entièrement en heures creuses » (`data-tour="pdl-offpeak-full-days"`), titre avec icône `CalendarDays` 16 comme « Heures creuses saisonnières », cases Lun à Dim dans un cadre (4 colonnes en mobile, 7 au-delà). Plus de bouton « Enregistrer les jours » : la liste est enregistrée seule.
- Enregistrement auto : 500 ms après le dernier clic (une seule requête pour des clics rapprochés), liste triée calculée sur le nouvel état, plages habituelles du PDL renvoyées avec (`merge_offpeak_hours` ne conserve pas `ranges` quand la clé manque). Les envois passent par un `scope` de mutation TanStack Query (`pdl-full-offpeak-days-<pdl>`) : exécutés dans l'ordre, un ancien ne peut pas écraser le récent. Démonter la carte pendant l'attente ENVOIE le choix en attente. Échec : toast d'erreur, et les cases reviennent aux jours enregistrés seulement si l'envoi raté est le dernier choix.

- Enregistrés dans la clé `full_offpeak_weekdays` de `offpeak_hours` (0 = lundi … 6 = dimanche) : `{"ranges": [...], "full_offpeak_weekdays": [2]}`. Le front envoie `[]` pour tout décocher (une clé absente restaurerait l'ancienne valeur dans `merge_offpeak_hours`).
- Conservés par la synchronisation (`merge_offpeak_hours`) comme `seasons`. Les saisies saisons et jours sont indépendantes : enregistrer l'une ne réinitialise pas l'autre en cours de saisie.
- Un jour coché prime sur les saisons, les plages habituelles et `weekend_offpeak` : `TariffProfile.is_full_offpeak_day`, `is_offpeak` et `offpeak_fraction` (`exporters/tariff.py`). Pour un créneau qui déborde minuit, la partie du jour de début suit ce jour, la suite suit le lendemain (corrige aussi dimanche vers lundi de `weekend_offpeak`).
- Sans plage et avec des jours cochés, la ventilation HP/HC des exports existe (`has_offpeak` de `home_assistant.py`, garde de `_get_hp_hc_summary` de `base.py`) : HC les jours cochés, HP le reste du temps. Côté web, `offpeakRangesResolver` renvoie alors une plage `00:00-00:00` (jamais HC) au lieu du défaut 22h-6h. Même règle côté exports depuis MED-318, panneau Énergie et saisons non saisies compris (`usual_ranges` et `NEVER_OFFPEAK_RANGES` d'`exporters/tariff.py`).
- `hasOffpeakRanges` compte les jours cochés : un PDL en Base qui n'a que des jours cochés garde la répartition HC/HP de la page Consommation (kWh), avec la mention d'estimation (MED-231).
- Sans effet avec Tempo (`ignoreSeasons` côté web, grille fournisseur côté backend) et avec Zen Flex.
- Limite assumée : le résolveur web ne donne les plages que d'un seul jour, un créneau de plus de 30 min qui commence à 23h30 ne déborde donc pas sur le lendemain côté web (les relevés Enedis PT30M n'en produisent pas) ; le backend, lui, le gère.

### Liaison Consommation-Production

Permet de lier un PDL de production (panneaux solaires) à un PDL de consommation pour :

- Graphiques combinés consommation/production
- Calcul d'autoconsommation
- Bilan énergétique net

**Conditions d'affichage du sélecteur :**

- PDL avec `has_consumption = true`
- PDL sans production (`has_production = false`)
- Au moins un PDL de production existe

---

## Modes d'exécution

### Mode Serveur

- Bouton consentement Enedis (logo bleu)
- Onboarding tour guidé pour nouveaux utilisateurs
- Mode démo avec données fictives
- Bouton admin "Ajouter PDL"

### Mode Client

- Bouton "Synchroniser" pour récupérer les PDL depuis la gateway
- Sync automatique des offres d'énergie au chargement
- Refresh périodique des offres (24h)
- Pas d'onboarding ni de bouton d'aide

---

## Notes techniques

- Champ `is_active` : boolean, défaut `true`, NOT NULL
- Champ `linked_production_pdl_id` : nullable, FK avec `ON DELETE SET NULL`
- Drag & drop : mise à jour optimiste avec retour haptique
- Cache PDL : `staleTime` 30s, pas de persistence IndexedDB
- Cache offres : `staleTime` 5min
