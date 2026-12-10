---
name: settings
id: settings
path: /settings
description: Gestion des parametres de compte et preferences
mode_client: false
mode_server: true
menu: Parametres
---

# Page Parametres

Page permettant aux utilisateurs de **gérer leurs paramètres de compte** et leurs préférences.

## Features

| Feature                                         | Statut |
| ----------------------------------------------- | ------ |
| Statistiques utilisation API                    | FAIT   |
| Informations du compte                          | FAIT   |
| Identifiants API                                | FAIT   |
| Modification mot de passe                       | FAIT   |
| Selection theme                                 | FAIT   |
| Token API (JWT)                                 | FAIT   |
| Deconnexion                                     | FAIT   |
| Suppression compte                              | FAIT   |
| Personnalisation de la plage de date par défaut | FAIT   |

## Fichiers

| Type    | Fichier                                       |
| ------- | --------------------------------------------- |
| Page    | `apps/web/src/pages/Settings.tsx`             |
| API     | `apps/web/src/api/accounts.ts`                |
| Hooks   | `apps/web/src/hooks/useAuth.ts`               |
| Store   | `apps/web/src/stores/datePreferencesStore.ts` |
| Thème   | `apps/web/src/components/ThemeSettings.tsx`   |
| Hook    | `apps/web/src/hooks/useDefaultDateRange.ts`   |
| Backend | `apps/api/src/routers/accounts.py`            |

## Details implementation

**Important:** Crée les différents blocs dans l'ordre suivant.

### Statistiques d'utilisation de l'API (FAIT)

- Nombre d'appels avec cache (limit + barre de progression)
- Nombre d'appels sans cache (limit + barre de progression)
- Compteurs quotidiens réinitialisés à minuit UTC
- Affichage de la date actuelle des compteurs
- Rafraîchissement automatique toutes les 30 secondes

### Informations du compte (FAIT)

- Affichage de l'email
- Affichage de l'ID utilisateur (UID)
- Statut du compte (actif/inactif)
- Date de création du compte

### Identifiants API (FAIT)

- Affichage du client_id avec bouton de copie
- Gestion du client_secret avec un bouton pour le régénérer
- ⚠️ Le client_secret n'est jamais stocké ni affiché. Vous l'avez reçu lors de la création de votre compte.
- Avertissement : régénérer invalide l'ancien secret et supprime le cache (le secret est enregistré avant la réponse, la purge du cache se termine ensuite en tâche de fond)

### Modification du mot de passe (FAIT)

- Formulaire de changement de mot de passe
- Validation de l'ancien mot de passe
- Confirmation du nouveau mot de passe
- Messages de succès/erreur

### Theme (FAIT)

- Sélection du thème (clair/sombre/système)
- Application immédiate du thème choisi
- Carte partagée `ThemeSettings`, aussi affichée dans Préférences (`/preferences`) en mode client ; la barre latérale n'a plus de bouton Mode clair / Mode sombre

### Token d'API (FAIT)

- Bouton pour copier le token de session actuel
- Permet d'appeler les API directement (pour développeurs)
- Avertissement sur la durée de vie limitée du token
- Message de sécurité (ne pas partager le token)

### Deconnexion (FAIT)

- Bouton de déconnexion

### Gestion du compte - Zone dangereuse (FAIT)

- Option de suppression du compte (avec confirmation)

## Notes importantes

- Les modifications de mot de passe nécessitent l'ancien mot de passe pour plus de sécurité
- Le token d'API a une durée de vie limitée (généralement 24h) et ne doit jamais être partagé
- La suppression du compte est irréversible et nécessite une confirmation
- Le thème est persistant et stocké dans le localStorage

### Période d'analyse (FAIT)

Section `AnalysisPeriodSettings`, partagée entre « Mon compte » (mode serveur) et « Préférences » (mode client).
Elle fixe la période de référence des cartes, courbes et comparaisons annuelles (MED-29, MED-38).

**Presets disponibles :**

| Preset             | Période                                                          | Libellé       |
| ------------------ | ---------------------------------------------------------------- | ------------- |
| Année Tempo        | Du 1er septembre au 31 août (défaut)                             | `2025-2026`   |
| Année glissante    | Un an en arrière de la dernière date disponible                  | année de fin  |
| Année calendaire   | Du 1er janvier au 31 décembre                                    | `2026`        |
| Date personnalisée | Du jour/mois choisi au même jour moins un, l'année suivante      | `2025-2026`   |

**Calcul (helper unique `analysisPeriodBlocks`, `utils/historyRange.ts`) :**

- Blocs du plus récent au plus ancien, autant que l'historique en contient (MED-64), disjoints et contigus ; le bloc
  en cours s'arrête à la dernière date disponible. Chaque bloc porte la même plage un an avant (comparaison N-1 à
  durée égale, 29 février ramené au 28).
- Bornes à minuit UTC, fins incluses, relevés comparés par jour (`isDayInRange`).
- Un jour personnalisé invalide pour son mois est ramené au dernier jour valide (31/09 → 30/09).
- L'aperçu de la section finit à la dernière consommation disponible du PDL (cache `consumptionDaily`), hier à
  défaut (`analysisReferenceDate`), comme les pages.

**Pages utilisant cette préférence :**

- Consommation kWh : cartes et courbe annuelles, répartition HC/HP annuelle et mensuelle
- Consommation Euro : période en cours et période précédente
- Production : cartes et courbe annuelles
- Bilan : tableau annuel et comparaison mensuelle
- Le tableau de bord (liste des PDL) n'est pas concerné ; le Simulateur garde sa propre lecture du preset

Le choix est stocké dans le navigateur (`date-preferences-storage`). En mode client, chaque choix EXPLICITE
(clic sur un preset, changement de jour ou de mois) est aussi envoyé à `PUT /accounts/analysis-period` et rangé
dans `users.analysis_period` (JSON, NULL par défaut) : les exports Home Assistant (attributs annuels de la carte
Linky, `this_year_hp/hc`), MQTT (`this_year_*`) et VictoriaMetrics / InfluxDB (`period="this_year"` de
`electricity_stats` et `electricity_tempo`, MED-177) en tirent leur « année » (`services/exporters/analysis_period.py`).
NULL = rien choisi : année civile, comportement d'avant. `GET` lit, `DELETE` remet NULL. Le mois, la semaine, les
fenêtres de 12 mois (`electricity_linear`) et la saison Tempo (`tempo_days`, 01/09 au 31/08) restent hors préférence.
