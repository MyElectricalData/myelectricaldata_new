---
sidebar_position: 3
---

# Logs

## Vue d'ensemble

L'interface de logs permet de consulter l'activité du système et de diagnostiquer les problèmes.

**Accès** : `/admin/logs` (nécessite le rôle administrateur)

---

## Types de logs

### Logs d'activité utilisateur

| Événement | Description |
|-----------|-------------|
| `user.login` | Connexion réussie |
| `user.login_failed` | Échec de connexion |
| `user.logout` | Déconnexion |
| `user.signup` | Création de compte |
| `user.password_change` | Changement de mot de passe |
| `user.consent_granted` | Consentement Enedis accordé |
| `user.consent_revoked` | Consentement Enedis révoqué |

### Logs d'accès API

| Événement | Description |
|-----------|-------------|
| `api.consumption.read` | Lecture de consommation |
| `api.production.read` | Lecture de production |
| `api.contract.read` | Lecture de contrat |
| `api.load_curve.read` | Lecture courbe de charge |

### Logs système

| Événement | Description |
|-----------|-------------|
| `system.token_refresh` | Refresh token Enedis |
| `system.token_expired` | Token expiré |
| `system.cache_miss` | Donnée non en cache |
| `system.cache_hit` | Donnée trouvée en cache |
| `system.rate_limit` | Limite atteinte |
| `system.scraper_run` | Exécution scraper offres |

### Logs d'erreur

| Événement | Description |
|-----------|-------------|
| `error.enedis_api` | Erreur API Enedis |
| `error.rte_api` | Erreur API RTE |
| `error.database` | Erreur base de données |
| `error.cache` | Erreur cache Valkey |

### Niveaux conservés dans l'interface (MED-216)

Les logs applicatifs de la page `/admin/logs` viennent de listes Valkey plafonnées, une par niveau. Depuis MED-216, le handler n'y envoie plus les lignes d'accès HTTP (`uvicorn.access`) ni les niveaux INFO et inférieurs : aux rafales de clients ils coûtaient ~13 % du CPU de la passerelle. La liste INFO reste donc vide ; WARNING, ERROR et CRITICAL sont conservés. Les lignes d'accès et les INFO restent sur la sortie standard des pods (`kubectl logs`).

### Refus Enedis de la passerelle (MED-280)

Sur les routes de mesure (quotidien, courbe, puissance, batch), un refus décidé par la passerelle elle-même (plafond horaire, budget des courbes ou de l'historique, heures de pointe, file pleine, appels en vol du compte, pause après un 429) n'écrit plus de ligne propre au refus, ni dans `/admin/logs` ni sur la sortie standard ; la ligne d'accès HTTP de la requête reste sur la sortie standard. Une ligne par refus coûtait 10 % du CPU d'un refus, et la moitié des requêtes d'une rafale sont des refus.

Il se lit dans la synthèse horaire `[ENEDIS STATS]` et dans la liste Valkey `enedis:stats:hourly` (voir [Cache Enedis](../features/cache.md)) ; la ligne `[ENEDIS QUEUE]`, qui regroupe les refus de la file, reste écrite. Un refus venu d'Enedis (403, 429) reste journalisé : après un 429, seuls les appels refusés pendant la pause qu'il déclenche sont silencieux.

### Valeurs sensibles jamais écrites (MED-288)

Aucun secret, jeton, code OAuth ni mot de passe ne doit apparaître dans un journal, même tronqué. Pour dire qu'une valeur est là, écrire « présent » ou « absent ».

| Où | Protection |
|----|------------|
| Lignes d'accès (`uvicorn.access`, et `uvicorn.error` pour les WebSocket) et appels sortants (`httpx`) | Valeur des paramètres `access_token`, `refresh_token`, `token`, `code`, `state`, `client_secret`, `api_key`, `password` et `email`, toute valeur de paramètre contenant `@`, paramètres d'une URL passée en paramètre (`redirect=…`) et chemin du webhook Slack (`hooks.slack.com` ou l'hôte de `SLACK_WEBHOOK_URL`) remplacés par `***` |
| Toutes les lignes, traces comprises | Identifiants d'une URL (`http://utilisateur:motdepasse@hôte`), `DETAIL` d'une erreur PostgreSQL, qui cite la ligne refusée, et valeur citée par `invalid input for query argument`, remplacés par `***` |
| Bibliothèques tierces | Niveau INFO au moins : à DEBUG, `websockets` écrit les trames (jeton Home Assistant), `uvicorn` les cookies d'une connexion WebSocket, `httpcore` les cookies, `aiosqlite` les paramètres SQL. Le DEBUG de l'application (`src`) reste dans `/logs/app.log` |
| Erreurs SQL | La requête sans ses valeurs (`hide_parameters`). Avec `DEBUG_SQL=true`, elles sont aussi masquées |
| nginx (front, image client) | Journal d'accès : chemin sans ses paramètres, Referer remplacé par `-`. Proxy `/api` : erreurs au niveau `crit` seulement, car nginx y cite l'URL et le Referer entiers. La cause d'un backend muet (502, 504) se lit à la fin de la ligne d'accès : `upstream_addr`, `upstream_status`, `upstream_connect_time`, `upstream_response_time` ([dépannage](../../local-client/installation/docker.md#dépannage)) |
| Console du navigateur | Ni mot de passe, ni jeton, ni code OAuth, même en mode debug |

Le test `apps/api/tests/unit/test_med288_journaux_sans_secret.py` échoue si une valeur sensible revient, ou si un appel de journalisation cite une variable au nom sensible. Pour la console du navigateur : `apps/web/src/pages/__tests__/console-sans-secret.test.tsx`.

### Adresses mail jamais écrites (MED-331)

Une adresse mail est une donnée personnelle : aucune ligne de journal de la passerelle n'en cite. Un compte y est désigné par son identifiant interne (`user.id`), une adresse de `ADMIN_EMAILS` par son rang dans la liste (`1/2`). Les traces d'administration (`[ADMIN_ACCESS]`, `[ADMIN_FETCH]`, `[IMPERSONATION]`) portent l'identifiant de l'administrateur, et celui du compte quand un seul est visé.

- **Pas de masque automatique** : le formateur n'efface pas les adresses, la règle est de ne pas les écrire. Le test de MED-288 cité plus haut échoue si un appel de journalisation cite une variable `email`, `emails`, `*_email` ou `*_emails` ; `test_med331_journaux_sans_adresse.py` le vérifie sur les routes de compte, l'impersonation, le callback Enedis, le dépôt et le traitement par lot des contributions, et les notifications.
- **Valeur reçue d'un client** : ne jamais recopier un corps de requête, un en-tête ou le texte d'une erreur HTTP, qui peuvent porter une adresse sous un nom de variable que le test ne reconnaît pas. Une contribution est citée par son identifiant, son contenu se lit en base ; un `X-Impersonate-User-Id` ou un identifiant du callback Enedis qui n'a pas la forme attendue s'écrit `(malformed id)`. Dans un lot de contributions, un identifiant inconnu de la base est remplacé par son rang (`2/3`).
- **« Mot de passe oublié » sur un compte inconnu** : une ligne INFO sans adresse, sur la sortie standard et dans `/logs/app.log`, pas dans `/admin/logs`. Une faute de frappe n'est pas une erreur du service.
- **Mail non parti** : `[EMAIL]` donne le motif en ERROR (code HTTP de Mailgun ou type d'erreur réseau), puis une ligne WARNING de la route appelante nomme le compte (`[SIGNUP]`, `[RESEND_VERIFICATION]`, `[FORGOT_PASSWORD]`, `[CONTRIBUTION]`, `[ADMIN CREATE USER]`, `[ADMIN RESET PASSWORD]`).

Restent hors de portée de ces protections les journaux d'un ingress ou d'un proxy placé devant l'application, à configurer de son côté.

---

## Interface de consultation

### Filtres disponibles

| Filtre | Options |
|--------|---------|
| **Niveau** | Un ou plusieurs niveaux |
| **Module** | Un ou plusieurs modules Python (`src.routers.accounts`…) |
| **Recherche** | Texte du message, par exemple l'identifiant d'un compte. Une adresse mail ne donne rien |

### Colonnes affichées

| Colonne | Description |
|---------|-------------|
| Timestamp | Horodatage précis |
| Niveau | Niveau de log |
| Module | Module Python qui a écrit la ligne |
| Message | Texte de la ligne ; un compte y figure par son identifiant interne |

---

## Export des logs

La page `/admin/logs` n'a pas d'export intégré : ni CSV, ni JSON. Le détail d'une ligne reste
consultable par « Voir le JSON complet ».

Pour conserver ou analyser les logs au-delà de 24 heures, passer par la sortie standard du
backend (Loki par exemple), décrite ci-dessous.

---

## Stockage et rétention des logs

Les logs applicatifs de niveau INFO et plus sont écrits sur la sortie standard, dans `/logs/app.log`, et dans Valkey pour la page `/admin/logs`.

Dans Valkey, chaque niveau a **une liste** (`logs:info`, `logs:warning`, `logs:error`, `logs:critical`), la ligne la plus récente en tête. Chaque nouvelle ligne est ajoutée puis la liste est rognée à son plafond, et son TTL de 24 heures est renouvelé : la mémoire utilisée par les logs reste bornée quel que soit le débit.

| Niveau | Plafond par défaut | Variable d'environnement |
|--------|--------------------|--------------------------|
| Info (et Debug) | 1000 lignes | `LOG_MAX_ENTRIES_PER_LEVEL` |
| Warning | 5000 lignes | `LOG_MAX_ENTRIES_WARNING` |
| Error et Critical | 5000 lignes | `LOG_MAX_ENTRIES_ERROR` |

Une liste dont le niveau n'a plus rien écrit depuis 24 heures expire. L'historique long terme passe par la sortie standard (Loki, voir plus bas), pas par Valkey.

### Purge manuelle

```
Admin → Logs → Vider les logs
```

`DELETE /api/admin/logs/clear` (option `level`) supprime les listes par niveau, sans parcourir le keyspace Valkey. Les clés `logs:<niveau>:<horodatage>` d'avant ce format (une clé par ligne) expiraient sous 24 h et ne sont plus supprimées (aucune en production). ⚠️ Cette action est irréversible.

---

## Latence par route (logs d'accès de l'ingress)

Pour chercher une lenteur ou une rafale, `apps/api/scripts/ingress_stats.py` calcule le nombre d'appels et les latences (p50, p95, max) par route et par minute, depuis les logs d'accès d'ingress-nginx (format par défaut) :

```bash
kubectl -n ingress-controller logs <pod> --since=30m | python3 apps/api/scripts/ingress_stats.py - --by minute
python3 apps/api/scripts/ingress_stats.py access.log --by route --route /api/generation-forecast --json
```

Les routes sont normalisées (PDL, dates, e-mails et identifiants remplacés) et la sortie n'affiche jamais l'IP, le User-Agent ni la query string. Les minutes sont en UTC (21:00 à Paris = 20:00Z en hiver). L'ingress ne garde que quelques dizaines de minutes de logs : relever la mesure juste après la rafale.

## Alertes

### Alertes configurables

| Alerte | Seuil par défaut |
|--------|------------------|
| Erreurs API Enedis | > 10/heure |
| Erreurs API RTE | > 5/heure |
| Échecs de connexion | > 20/heure (même IP) |
| Tokens expirés | Immédiat |
| Quotas dépassés | Immédiat |

### Canaux de notification

- **Email** : Notification à `ADMIN_EMAILS`
- **Webhook** : POST vers URL configurée

### Configuration des alertes

```bash
# Variables d'environnement
ALERT_EMAIL_ENABLED=true
ALERT_WEBHOOK_URL=https://example.com/webhook
ALERT_ENEDIS_ERROR_THRESHOLD=10
ALERT_LOGIN_FAILURE_THRESHOLD=20
```

---

## Métriques

### Dashboard système

```
Admin → Dashboard
```

Métriques affichées :
- Utilisateurs actifs (24h)
- Requêtes API (24h)
- Taux de cache hit
- Erreurs (24h)
- Tokens à expirer (7j)

### Graphiques

- **Requêtes par heure** : Histogramme des appels API
- **Cache hit ratio** : Évolution du taux de cache
- **Erreurs par type** : Répartition des erreurs
- **Connexions** : Connexions réussies/échouées

---

## API Endpoints

### Lister les logs

```bash
GET /api/admin/logs
GET /api/admin/logs?level=error
GET /api/admin/logs?user_id=xxx
GET /api/admin/logs?action=user.login
GET /api/admin/logs?start=2024-01-01&end=2024-01-31
```

### Métriques

```bash
GET /api/admin/metrics
GET /api/admin/metrics/requests?period=24h
GET /api/admin/metrics/cache?period=7d
```

### Santé système

```bash
GET /api/health
GET /api/health/detailed  # Admin uniquement
```

---

## Intégration externe

### Prometheus

Endpoint métriques compatible Prometheus :

```bash
GET /metrics
```

Métriques exposées :
- `myelectricaldata_requests_total`
- `myelectricaldata_cache_hits_total`
- `myelectricaldata_cache_misses_total`
- `myelectricaldata_errors_total`
- `myelectricaldata_active_users`

### Grafana

Dashboard pré-configuré disponible :

```
docs/monitoring/grafana-dashboard.json
```

Import via Grafana → Dashboards → Import.

### Loki

Pour l'agrégation de logs avec Loki, configurer le driver Docker :

```yaml
# docker-compose.override.yml
services:
  backend:
    logging:
      driver: loki
      options:
        loki-url: "http://loki:3100/loki/api/v1/push"
        labels: "app=myelectricaldata,service=backend"
```
