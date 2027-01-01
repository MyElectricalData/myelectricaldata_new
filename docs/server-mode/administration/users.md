---
sidebar_position: 1
---

# Utilisateurs

## Vue d'ensemble

L'interface d'administration des utilisateurs permet de gérer les comptes, les rôles et les permissions.

**Accès** : `/admin/users` (nécessite le rôle administrateur)

---

## Liste des utilisateurs

La page affiche tous les utilisateurs avec :

| Colonne | Description |
|---------|-------------|
| Email | Adresse email (identifiant unique) |
| Statut | Actif / Inactif |
| Rôle | Admin / Utilisateur |
| PDL | Nombre de PDL associés |
| Clients | Outils vus sur le compte (famille et version, ex. `MyElectricalData-Client 2.50.1`, `HomeAssistant 2024.12.1`), avec un repère « à jour » ou « obsolète » |
| Consentement | Statut du consentement Enedis |
| Créé le | Date de création du compte |

### Filtres disponibles

- **Statut** : Tous / Actifs / Inactifs
- **Rôle** : Tous / Admin / Utilisateur
- **Consentement** : Tous / Avec / Sans
- **Client** : Tous / À mettre à jour (obsolète ou indéterminée) / Version obsolète / Indéterminée (1.9.0 à 2.0.0) / À jour / Aucun client vu. Mêmes règles que les pastilles de la colonne Clients : un compte qui n'a que HomeAssistant ou un script n'est jamais « à mettre à jour »
- **Recherche** : Par email

### Colonne Clients

La passerelle note, pour chaque compte, la famille et la version de l'outil qui l'appelle avec son `client_secret` (ou avec le JWT obtenu par `POST /accounts/token` et envoyé en `Authorization: Bearer`, cas de Home Assistant) : premier jeton du `User-Agent` (`MyElectricalData-Client/2.50.1`, `HomeAssistant/2024.12.1`, `curl/8.4.0`…). Un compte qui utilise plusieurs outils a une ligne par famille. Les navigateurs sont ignorés, de même que les connexions par cookie (session web). La répartition globale par outil et par version, de la plus récente à la plus ancienne, est dans l'onglet **Statistiques** de l'administration, avec l'historique quotidien des versions par outil.

- **À jour** : comparaison à la version de la passerelle. Pour `MyElectricalData-Client`, une version égale ou plus récente est à jour (le client peut avoir un correctif d'avance) ; les autres familles ne sont pas comparables (leur numéro est celui de l'outil, pas de la passerelle) et s'affichent en gris, jamais « obsolètes ».
- **Non comparable** : `HomeAssistant`, scripts et autres outils, dont le numéro de version n'est pas celui de la passerelle.
- **Indéterminée** : `MyElectricalData-Client/1.0` est envoyé tel quel par toutes les versions du client local de 1.9.0 à 2.0.0 (numéro codé en dur, corrigé en 2.0.1). Elles font les mêmes appels sans aucun en-tête propre, donc la passerelle ne peut pas les distinguer. Toutes sont antérieures à 2.0.1 : ces comptes sont à mettre à jour. Le client V1 (`myelectricaldata_import`) n'est pas concerné : il n'appelle pas cette passerelle.
- **HomeAssistant** : la version est celle de Home Assistant, pas celle de l'intégration.
- La mise à jour est approximative : une écriture au plus par heure et par couple compte/famille, sauf changement de version.

---

## Actions sur un utilisateur

### Voir les détails

Cliquer sur un utilisateur pour voir :

- Informations du compte
- Liste des PDL associés
- Historique des connexions
- Quotas d'utilisation

### Modifier le rôle

```
Utilisateur → Actions → Modifier le rôle
```

Rôles disponibles :
- **Utilisateur** : Accès standard aux fonctionnalités
- **Administrateur** : Accès aux pages d'administration, sauf les actions réservées à `ADMIN_EMAILS` (voir « Créer un utilisateur »)

### Désactiver / Activer

```
Utilisateur → Actions → Désactiver
```

Un utilisateur désactivé :
- Ne peut plus se connecter
- Ses données sont conservées
- Peut être réactivé à tout moment

### Réinitialiser le mot de passe

```
Utilisateur → Actions → Réinitialiser le mot de passe
```

Envoie au propriétaire du compte un lien, valable 1 heure, pour choisir un nouveau mot de passe. Un nouvel envoi annule le lien précédent, même si le mail ne part pas : dans ce cas la page le signale, et il faut renvoyer le lien. Le mot de passe actuel reste valable tant que le propriétaire n'en a pas choisi un autre, et un compte désactivé le reste.

### Supprimer

```
Utilisateur → Actions → Supprimer
```

⚠️ **Attention** : La suppression est définitive et inclut :
- Le compte utilisateur
- Tous les PDL associés
- Tous les tokens OAuth2
- Toutes les données en cache

---

## Créer un utilisateur

Un utilisateur s'inscrit lui-même (`/signup`), ou un administrateur crée son compte avec le bouton **Créer un utilisateur** : adresse email et, au besoin, rôle.

L'administrateur ne choisit ni ne voit de mot de passe. Le compte est créé actif, et son propriétaire reçoit par mail un lien, valable 1 heure, pour choisir le sien. Tant qu'il ne l'a pas fait, personne ne peut se connecter à ce compte.

- **Lien expiré** : le propriétaire utilise « Mot de passe oublié », ou l'administrateur renvoie un lien avec **Réinitialiser le mot de passe**.
- **Mail non parti** (Mailgun non configuré ou en erreur) : le compte est créé quand même, et la page le signale. Corriger la configuration `MAILGUN_*`, puis renvoyer le lien.

Pour créer un administrateur, choisir le rôle Administrateur à la création, ou modifier ensuite le rôle du compte. Ce rôle ne suffit pas pour tout : créer un utilisateur, l'activer ou le désactiver, lui envoyer un lien de mot de passe et le supprimer restent réservés aux adresses de la variable d'environnement `ADMIN_EMAILS`.

Pour un administrateur complet, ajouter son adresse à `ADMIN_EMAILS` :
```bash
ADMIN_EMAILS=admin@example.com,admin2@example.com
```

---

## Gestion des PDL

### Voir les PDL d'un utilisateur

```
Utilisateur → Détails → Onglet PDL
```

Affiche :
- Numéro PDL (14 chiffres)
- Alias (nom personnalisé)
- Production activée (oui/non)
- Statut du token Enedis

### Ajouter un PDL manuellement

```
Admin → PDL → Ajouter un PDL
```

Rattache un PDL à un utilisateur sans passer par le retour OAuth2. Cas typique : le titulaire a donné son
consentement chez Enedis (mail de confirmation reçu), mais la redirection vers la passerelle n'a jamais eu lieu
(page Enedis en erreur, par exemple `erreur_partage_donnees`), donc aucun PDL n'a été créé (issue #273).

Endpoint : `POST /api/pdl/admin/add` (permission `users`), corps `{ user_email, usage_point_id, name?, skip_consent_check? }`.

Contrôles, dans l'ordre :

1. **Unicité du PRM** sur toute la base, avant tout appel Enedis. Un PRM déjà rattaché à un autre compte n'est
   jamais déplacé (`PDL_LINKED_ELSEWHERE`, le compte n'est pas nommé) ; déjà rattaché au même compte : `PDL_EXISTS`.
2. **Consentement** : lecture du contrat (`situation_contrat`, `synth_contrat`, `comptage`) avec le jeton de
   l'application. Un seul appel Enedis, sans données d'identité du titulaire ; le contrat lu renseigne le PDL
   créé (puissance souscrite, heures creuses, date de mise en service ; production si le contrat porte une
  injection).

| Réponse d'Enedis à la sonde | Code rendu | PDL créé |
|---|---|---|
| Contrat lu | (succès) | oui, contrat appliqué |
| 403 `900908` (API non souscrite par l'application) | `ENEDIS_API_NOT_SUBSCRIBED` | non |
| Autres 4xx (403, 404...) | `CONSENT_NOT_FOUND` | non |
| 401, 429, quota local, 5xx, délai dépassé | `ENEDIS_UNAVAILABLE` | non |

Les refus sont rendus en HTTP 201 avec `success: false` (convention `APIResponse`).

`skip_consent_check: true` (case « Ne pas vérifier le consentement » de la page) crée le PDL même si la sonde
échoue. La case se décoche dès que le compte cible ou le PRM change. À réserver au cas où Enedis est indisponible et le consentement déjà prouvé autrement (mail de
confirmation d'Enedis transmis en privé) : un PRM n'est pas secret, il figure sur les factures.

⚠️ Ne jamais demander à un utilisateur de publier son PRM dans une issue publique : le recevoir en privé.

---

## Quotas et limites

### Quotas par défaut

| Métrique | Limite |
|----------|--------|
| Requêtes non-cachées/jour | 50 |
| Requêtes cachées/jour | 1000 |
| PDL maximum | 10 |

### Voir l'utilisation

```
Utilisateur → Détails → Onglet Quotas
```

Affiche :
- Requêtes du jour (cache hit / miss)
- Historique sur 7 jours
- Alertes si proche de la limite

---

## Logs d'activité

### Voir les logs d'un utilisateur

```
Utilisateur → Détails → Onglet Activité
```

Événements tracés :
- Connexions (succès/échec)
- Modifications de compte
- Consentements OAuth2
- Erreurs API

### Export des logs

Il n'y a pas d'export des logs d'un utilisateur (ni CSV, ni autre format). Les logs se consultent
dans la page [Logs](./logs.md) de l'administration.
