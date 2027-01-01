---
name: admin_users
id: users
path: /admin/users
description: Gestion des utilisateurs de la plateforme
mode_client: false
mode_server: true
menu: Administration
subMenu: Utilisateurs
tab: Utilisateurs
---

# Utilisateurs

Fichier : `apps/web/src/pages/Admin/Users.tsx`

## Features

| Feature                | Statut |
| ---------------------- | ------ |
| Liste des utilisateurs | FAIT   |
| Recherche et filtrage  | FAIT   |
| Actions utilisateurs   | FAIT   |
| Creation utilisateur   | FAIT   |
| Statistiques           | FAIT   |
| Versions des clients   | FAIT   |

## Details implementation

### Liste des utilisateurs (FAIT)

Tableau avec colonnes :

- Email
- Client ID
- Role
- Statut (actif/inactif)
- Mode debug (oui/non)
- Clients (MED-249) : famille et version de chaque outil vu sur le compte, pastille a jour / obsolete / indeterminee / non comparable (hors `MyElectricalData-Client`)
- Date de creation
- Actions

### Recherche et filtrage (FAIT)

- Barre de recherche par email
- Filtre par role (admin, user, etc.)
- Filtre par statut (actif/inactif)
- Filtre par client (MED-249) : a mettre a jour, obsolete, indeterminee (1.9.0 a 2.0.0), a jour, aucun client ; meme classement que les pastilles (`clientVersionState`, `clientVersionStatus.ts`)
- Tri par colonne

### Actions sur les utilisateurs (FAIT)

- Activer/Desactiver un utilisateur
- Modifier le role
- Activer/Desactiver mode debug
- Reinitialiser le mot de passe (MED-336) : envoie au proprietaire un lien valable 1 heure, le mot de passe actuel reste valable tant qu'il n'en a pas choisi un autre ; le meme bouton renvoie un lien expire
- Supprimer (avec confirmation)

### Creation d'utilisateur (FAIT)

- Formulaire de creation rapide
- Attribution d'un role
- Aucun mot de passe choisi ni vu par l'administrateur (MED-336) : le compte est cree actif, et son proprietaire choisit le mot de passe par un lien recu par mail, valable 1 heure
- Adresse deja prise, adresse invalide ou role disparu : message en francais, la fenetre reste ouverte avec la saisie
- Mail non parti : le compte est cree, un avertissement invite a renvoyer le lien par « Reinitialiser le mot de passe »

### Statistiques (FAIT)

- Nombre total d'utilisateurs
- Utilisateurs actifs
- Administrateurs
- Crees ce mois

## Permissions requises

- **Role** : Administrateur
- **Permission** : `users:manage`

## Technologies

- React avec TypeScript
- React Query pour mutations et cache
- Tailwind CSS + dark mode

## API utilisee

- `GET /admin/users` : Liste des utilisateurs, avec `clients[]` par utilisateur (`family`, `version`, `last_seen`, `up_to_date`, `ambiguous`, `comparable`, table `user_client_versions`)
- `POST /admin/users` : Creer un utilisateur, corps `{ email, role_id? }`, reponse `{ user_id, email_sent }` ; refus `USER_EXISTS`, `ROLE_NOT_FOUND`, 422 si l'adresse est invalide
- `PUT /admin/users/{id}` : Modifier un utilisateur
- `DELETE /admin/users/{id}` : Supprimer un utilisateur
- `POST /admin/users/{id}/reset-password` : Envoyer un lien de choix du mot de passe, reponse `{ user_id, email_sent }`

## Notes

- La desactivation ne supprime pas les donnees
- Les modifications sont immediates
- Les actions sensibles necessitent confirmation
