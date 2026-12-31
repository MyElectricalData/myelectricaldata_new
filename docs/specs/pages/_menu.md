# Ordre du menu latéral

Ce document définit l'ordre d'affichage des éléments dans le menu de navigation gauche.

## Structure du menu

### Section principale (Navigation)

| #   | Route               | Label           | Icône        | Mode    |
| --- | ------------------- | --------------- | ------------ | ------- |
| 1   | `/dashboard`        | Tableau de bord | `Home`       | Tous    |
| 2   | `/consumption_*`    | Consommation    | `TrendingUp` | Tous    |
| 2.1 | `/consumption_kwh`  | → En kWh        | `TrendingUp` | Tous    |
| 2.2 | `/consumption_euro` | → En €          | `Euro`       | Tous    |
| 3   | `/production`       | Production      | `Sun`        | Tous    |
| 4   | `/balance`          | Bilan           | `Scale`      | Tous    |
| 5   | `/simulator`        | Simulateur      | `Calculator` | Tous    |
| 6   | `/contribute`       | Contribuer      | `Users`      | Serveur (badge compteur) |
| 7   | `/tempo`            | Tempo           | `Calendar`   | Tous    |
| 8   | `/ecowatt`          | EcoWatt         | `Zap`        | Tous    |
| 9   | `/france`           | France          | `Activity`   | Tous    |

### Section Administration (Mode Serveur, Admin uniquement)

| #    | Route                  | Label             | Notes               |
| ---- | ---------------------- | ----------------- | ------------------- |
| 10   | `/admin`               | Administration    | `Shield`            |
| 10.1 | `/admin`               | → Tableau de bord |                     |
| 10.2 | `/admin/stats`         | → Statistiques    |                     |
| 10.3 | `/admin/users`         | → Utilisateurs    |                     |
| 10.4 | `/admin/rte`           | → API RTE         |                     |
| 10.5 | `/admin/tempo`         | → Tempo           |                     |
| 10.6 | `/admin/ecowatt`       | → EcoWatt         |                     |
| 10.7 | `/admin/contributions` | → Contributions   | Badge avec compteur |
| 10.8 | `/admin/offers`        | → Offres          |                     |
| 10.9 | `/admin/roles`         | → Rôles           |                     |
| 10.10 | `/admin/announcements` | → Messages        | Administrateurs seulement |
| 10.11 | `/admin/logs`          | → Logs            |                     |
| 11   | -                      | Vider le cache    | `Trash2` (rouge)    |

### Section Exports (Mode Client uniquement)

| #   | Route              | Label           | Icône      |
| --- | ------------------ | --------------- | ---------- |
| 9   | `/home-assistant`  | Home Assistant  | `Home`     |
| 10  | `/mqtt`            | MQTT            | `Radio`    |
| 11  | `/victoriametrics` | VictoriaMetrics | `Database` |

### Section Bas de page

| #   | Route       | Label             | Icône            | Mode    |
| --- | ----------- | ----------------- | ---------------- | ------- |
| -   | -           | Faire un don      | `Heart` (rose)   | Serveur |
| -   | `/faq`      | Aide              | `HelpCircle`     | Tous    |
| -   | -           | Passerelle (lien externe vers `www.v2.myelectricaldata.fr/dashboard`) | `ExternalLink` | Client |
| -   | `/settings` | Mon compte        | `UserCircle`     | Serveur |
| -   | `/preferences` | Préférences    | `SlidersHorizontal` | Client |
| -   | -           | Déconnexion       | `LogOut` (rouge) | Serveur |

### Entrée Aide

Une seule entrée « Aide » regroupe l'aide : elle ouvre `/faq` et reste active sur `/faq` et `/api-docs*` (porte `data-tour="nav-api-docs"` sur le menu desktop). Ces pages affichent la barre d'onglets `HelpTabs` sous l'en-tête : FAQ Enedis (`/faq`), Documentation API (`/api-docs`), Authentification (`/api-docs/auth`), puis Docs Serveur ou Docs Client (lien externe vers la documentation du mode courant, nouvel onglet). Les URL des pages ne changent pas.

Le thème (clair, sombre, système) ne se règle plus dans la barre : carte « Thème » (`ThemeSettings`) dans Mon compte (`/settings`, mode serveur) et dans Préférences (`/preferences`, mode client).

## Fichier source

Le menu est implémenté dans [Layout.tsx](../../apps/web/src/components/Layout.tsx).

## Règles de modification

1. **Ordre figé** : L'ordre défini ici doit être respecté dans `Layout.tsx`
2. **Icônes** : Toutes les icônes viennent de `lucide-react`
3. **Mode** : Vérifier `isServerMode` ou `isClientMode` pour les éléments conditionnels
4. **Sous-menus** (Consommation, Admin) :
   - **Menu déplié et menu mobile** : le libellé est un bouton (`aria-expanded`) qui bascule le sous-menu sans naviguer. Le sous-menu est ouvert d'office sur une page enfant (`/consumption_*`, `/admin*`). Consommation se referme en quittant ses pages, Administration reste comme avant (ouverture automatique seulement).
   - **Menu réduit (desktop)** : aucun sous-menu ni flyout (un flyout absolu dans la `nav` en `overflow-y: auto` provoque un défilement horizontal et se fait rogner). Consommation est remplacée par ses deux entrées « En kWh » et « En € » (`title` et `aria-label`, état actif sur le lien) ; Administration devient une seule icône vers la première page que l'utilisateur a le droit de voir (`/admin`, `/admin/users`, `/admin/contributions`, `/admin/offers`, `/admin/roles`, repli `/admin/tempo`), la navigation interne passant par les onglets de la section Admin.
5. **Badges** : Les compteurs (contributions) sont mis à jour toutes les 30 secondes

## Séparateurs visuels

| Position         | Contexte                                                    |
| ---------------- | ----------------------------------------------------------- |
| Avant Admin      | Sépare les pages utilisateur de l'administration            |
| Avant Exports    | Mode client : sépare les pages de visualisation des exports |
| Avant Aide       | Mode serveur : sépare le bouton de don de l'aide            |
| Avant Mon compte | Sépare l'aide des actions utilisateur                       |
