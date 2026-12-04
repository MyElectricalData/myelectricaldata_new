---
name: api-docs
id: api-docs
path: /api-docs
description: Documentation interactive de l'API avec Swagger UI
mode_client: false
mode_server: true
menu: Aide (onglet Documentation API)
---

# Documentation de l'API

Page affichant la **documentation interactive de l'API** avec l'interface Swagger UI.

Elle se rejoint par l'entrée « Aide » de la barre latérale puis l'onglet « Documentation API » de `HelpTabs` (onglets communs à `/faq`, `/api-docs` et `/api-docs/auth`).

## Features

| Feature                    | Statut |
| -------------------------- | ------ |
| Interface Swagger UI       | FAIT   |
| Organisation par categorie | FAIT   |
| Authentification JWT       | FAIT   |
| Test des endpoints         | FAIT   |
| Schemas de donnees         | FAIT   |
| Theme sombre               | FAIT   |
| Spec filtree par appelant  | FAIT   |

## Fichiers

| Type    | Fichier                           |
| ------- | --------------------------------- |
| Page    | `apps/web/src/pages/ApiDocs.tsx`  |
| Onglets | `apps/web/src/components/HelpTabs.tsx` |
| Backend | `apps/api/src/main.py` (route `/openapi.json`), `apps/api/src/services/openapi_filter.py`, `apps/api/src/middleware/access.py` |

## Details implementation

### Interface Swagger UI (FAIT)

   - Documentation des endpoints API **accessibles à l'appelant** (voir « Spec filtrée par appelant »)
   - Interface interactive pour tester les requêtes
   - Schémas de données détaillés
   - Exemples de requêtes/réponses

### Organisation par categories (FAIT)

   - **Accounts** : Gestion des comptes utilisateurs
   - **PDL** : Gestion des Points De Livraison
   - **Enedis** : Récupération des données de consommation
   - **Energy** : Offres et fournisseurs d'énergie
   - **Tempo** : Données TEMPO
   - **EcoWatt** : Données EcoWatt
   - **OAuth** : Authentification Enedis
   - **Admin**, **Roles**, **Admin - RTE APIs** : administration, visibles seulement des comptes qui y ont accès

### Spec filtrée par appelant (FAIT)

   - `GET /api/openapi.json` (que chargent aussi `/api/docs` et `/api/redoc`) ne renvoie que les opérations dont toutes les gardes laissent passer l'appelant : la doc ne montre que ce qui ne répondra pas 403
   - Appelant lu comme les gardes le font (cookie `access_token`, sinon Bearer JWT ou clé API) ; jeton absent, invalide, expiré ou compte supprimé = vue anonyme, jamais d'erreur
   - Anonyme et utilisateur ordinaire : mêmes routes (publiques et « utilisateur connecté »), jamais l'administration. Modérateur et rôle admin : routes de leur rôle. `ADMIN_EMAILS` : tout, sauf les 9 routes qui exigent la colonne `is_admin` (`/admin/roles*`, rafraîchissement EcoWatt) tant que la colonne n'est pas posée (elle l'est à chaque démarrage pour les comptes déjà inscrits). Compte démo : routes `require_not_demo` cachées
   - Réponse `Cache-Control: private, no-store` et `Vary: Cookie, Authorization` : la spec varie selon l'appelant
   - Limites : Swagger UI charge la spec avant toute autorisation, donc « Authorize » par clé API sans cookie ne change pas la liste ; en mode client, une route dont le refus vient de la passerelle distante (`/sync/shared-pdls`) reste visible
   - La sécurité reste aux gardes : cacher une route n'est pas la protéger

### Authentification (FAIT)

   - Bouton "Authorize" pour s'authentifier
   - Support des tokens JWT
   - Authentification automatique si déjà connecté

### Test des endpoints (FAIT)

   - Bouton "Try it out" sur chaque endpoint
   - Remplissage des paramètres
   - Exécution de la requête
   - Affichage de la réponse (JSON, status code, headers)

### Schemas de donnees (FAIT)
   - Documentation de tous les modèles
   - Types de données
   - Champs obligatoires/optionnels
   - Exemples de valeurs

### Personnalisation (FAIT)

- Theme sombre adapte au design de l'application
- Logo et titre personnalises
- CSS custom pour l'integration visuelle

## Notes importantes

- La documentation est générée automatiquement depuis les annotations FastAPI
- Les exemples sont basés sur les schémas Pydantic du backend
- L'authentification est requise pour tester certains endpoints
- La documentation est toujours à jour avec le code backend, et propre à l'appelant (voir ci-dessus)
