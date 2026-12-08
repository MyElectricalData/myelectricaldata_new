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

### Personnalisation de la plage de date par défaut (FAIT)

Section permettant à l'utilisateur de choisir la plage de dates utilisée par défaut sur les pages avec un sélecteur de date (Consommation, Production, Bilan, etc.).

**Presets disponibles :**

| Preset          | Description                                        |
| --------------- | -------------------------------------------------- |
| Année glissante | De la même date il y a un an jusqu'à hier (défaut) |
| Année en cours  | Du 1er janvier de l'année en cours jusqu'à hier    |
| 6 derniers mois | Les 6 derniers mois jusqu'à hier                   |
| 3 derniers mois | Les 3 derniers mois jusqu'à hier                   |
| Ce mois-ci      | Du 1er du mois en cours jusqu'à hier               |
| Cette semaine   | Du lundi de cette semaine jusqu'à hier             |

**Implémentation technique :**

- Store Zustand avec persist : `datePreferencesStore.ts`
- Hook utilitaire : `useDefaultDateRange.ts`
- Calcul dynamique des dates selon le preset sélectionné
- Aperçu en temps réel de la plage calculée
- Persistance dans localStorage

**Pages utilisant cette préférence :**

- Consommation kWh (`ConsumptionKwh/index.tsx`)
- Consommation Euro (`ConsumptionEuro/index.tsx`)
- Production (`Production/index.tsx`)
- Bilan (`Balance/index.tsx`)
