---
name: admin_announcements
id: announcements
path: /admin/announcements
description: Messages d'information affiches en bandeau dans les clients et sur le site
mode_client: false
mode_server: true
menu: Administration
subMenu: Messages
tab: Messages
---

# Messages d'information

Fichiers : `apps/web/src/pages/Admin/Announcements.tsx` (administration), `apps/web/src/components/AnnouncementBanner.tsx` et `AnnouncementCard.tsx` (bandeau, deux modes)

## Features

| Feature                          | Statut |
| -------------------------------- | ------ |
| Creation, modification           | FAIT   |
| Desactivation, suppression       | FAIT   |
| Apercu et nombre de comptes vises | FAIT  |
| Bandeau dans les deux modes      | FAIT   |

## Details implementation

### Principe (FAIT, MED-317)

Rien n'est envoye : ni notification ni mail. Le client et le site lisent les messages et les affichent. La passerelle decide seule du ciblage, car la logique d'un client installe ne se corrige plus.

### Formulaire (FAIT)

- Titre (120 caracteres), texte brut (1000 caracteres, retours a la ligne gardes), lien facultatif en `https://` seulement.
- **Clients avant la version** : vide = tout le monde. `2.70` et `2.70.0` sont identiques, un suffixe est ignore (`2.70.0rc1` = `2.70.0`). La version `1.0` (clients 1.9.0 a 2.0.0) est toujours visee, une version illisible jamais.
- **Debut** (inclus) et **fin** (exclue), facultatifs, saisis a l'heure du navigateur.
- **Actif** est decoche par defaut : rien ne s'affiche avant un choix volontaire.
- Le nombre de comptes vises s'affiche avant l'enregistrement : comptes actifs, ou comptes dont le client a ete vu depuis 30 jours quand une version est visee.

### Gravite et fermeture (FAIT)

| Gravite          | Couleur | Fermeture                      |
| ---------------- | ------- | ------------------------------ |
| `info`           | Bleu    | Definitive                     |
| `warning`        | Jaune   | Revient apres 7 jours          |
| `end_of_support` | Rouge   | Impossible                     |

La fermeture est memorisee dans le navigateur (`localStorage`), par message et revision (`utils/announcementDismissal.ts`). Modifier titre, texte, gravite ou lien augmente la revision et reaffiche le message ; changer la version visee, les dates ou l'etat actif ne le fait pas. Une gravite inconnue s'affiche en information.

### Bandeau (FAIT)

- En haut de la colonne de contenu de `Layout`, au-dessus de l'en-tete, le plus grave d'abord. Il defile avec la page, l'en-tete reste colle.
- Aucun etat de chargement ni d'erreur : une panne vaut « aucun message ».
- Relu toutes les heures, exclu du cache persistant de 7 jours (`utils/queryPersistence.ts`).
- Site : non demande sans compte connecte, le 401 renverrait vers `/login`.

### Delais

| Lecteur          | Cache                                            |
| ---------------- | ------------------------------------------------ |
| Passerelle       | 60 s (Valkey), vide a chaque ecriture            |
| Client installe  | 3 h apres une lecture reussie, 10 min apres une panne |
| Navigateur       | 15 min, relecture chaque heure                   |

**Retirer un message** : le desactiver. Il disparait des clients en quelques heures au plus.

### Limites

- Un client anterieur a la 2.72.0 n'affiche pas le bandeau : seul le site touche ces comptes.
- La passerelle garde une seule version par compte : deux clients sous le meme compte se remplacent (site et compte vises seulement, chaque client lit selon sa propre version).
- Les images anterieures a la 2.72.0 annoncent la version **precedente** (le job `docker` de `release.yml` construisait le commit d'avant `chore(release)`). Le seuil se compare a la version **annoncee** :

| Images a viser     | Seuil a saisir                                                                                     |
| ------------------ | -------------------------------------------------------------------------------------------------- |
| avant X < 2.72.0   | la version publiee juste avant X (images avant 2.26.0 : saisir `2.25.0`, l'image 2.26.0 l'annonce) |
| avant X >= 2.72.0  | X                                                                                                  |

## Permissions requises

- **API** : `ADMIN_EMAILS` (`require_admin`), pas les moderateurs.
- **Interface** : ressource `announcements`, qu'aucun role ne porte (administrateurs seulement).

## API utilisee

- `GET /announcements/client` : sans authentification, d'apres le `User-Agent` (`MyElectricalData-Client/<version>`)
- `GET /announcements` : site connecte, avec `client_version` ; en mode client, relais de la precedente
- `GET|POST /admin/announcements`, `PUT|DELETE /admin/announcements/{id}` : le `PUT` remplace tout le message
- `GET /admin/announcements/audience?before_version=<version>` : `{accounts}`
