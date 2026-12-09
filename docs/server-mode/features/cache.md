# Feature: Cache Enedis

## Contexte

Les API Enedis sont soumises à un quota strict de 5 appels par seconde. Sans mécanisme de mise en cache, chaque requête utilisateur traverserait la passerelle jusqu'à Enedis, risquant de saturer rapidement la limite et de provoquer des erreurs de rate limit.

## Objectifs

- Réduire le nombre d'appels directs vers Enedis en stockant temporairement les réponses courantes.
- Garantir le respect des quotas Enedis (5 requêtes/seconde) et éviter les blocages côté fournisseur.
- Préserver des temps de réponse stables pour les utilisateurs, même lors de pics de trafic.

## Principes de fonctionnement

- Mise en cache des réponses Enedis sur les points de livraison pour une durée configurable.
- Invalidation ciblée dès qu'une donnée doit être rafraîchie (expiration ou action utilisateur explicite).
- Chiffrement des données en cache avec la clé API propre à l'utilisateur afin de conserver l'isolation des données.

## Critères d'acceptation

- Le système limite les appels sortants à Enedis à maximum 5 par seconde en s'appuyant sur le cache.
- Chaque réponse servie depuis le cache respecte les règles d'expiration définies.
- Une route ou un outil d'administration permet de purger ou d'invalider le cache pour un utilisateur donné.
- Les données en cache sont chiffrées au repos et ne sont lisibles que via la clé API de l'utilisateur.

## Implémentation

### Configuration

- **`REDIS_URL`** : URL de connexion à Valkey (protocole Redis compatible, ex: `redis://valkey:6379/0`)
- **`CACHE_TTL_SECONDS`** : Durée de vie du cache (défaut: 86400 = 24h)
- **`REDIS_MAX_CONNECTIONS`** : Taille du pool de connexions Valkey, bloquant (défaut: 256). Une commande attend une connexion libre au lieu d'échouer en rafale (MED-164)
- **`REDIS_POOL_TIMEOUT_SECONDS`** : Attente maximale d'une connexion libre (défaut: 5) ; au-delà, lecture = cache miss, écriture non faite, sans erreur pour l'appelant
- **`ENEDIS_RATE_LIMIT`** : Limite de requêtes/seconde vers Enedis, par processus (défaut: 5)
- **`ENEDIS_HOURLY_LIMIT`** : Plafond d'appels par heure UTC et par API Enedis, partagé par tous les processus dans Valkey (défaut: 1000, `0` = aucun plafond). Enedis refuse au-delà avec des 429 jusqu'à l'heure pleine suivante (MED-131)
- **`ENEDIS_LOAD_CURVE_HOURLY_SHARE`** : Part de ce plafond réservée aux courbes de charge (défaut: 0.3, `0` ou `1` = pas de budget séparé) : un premier import de plusieurs semaines est étalé sur plusieurs heures et ne vide pas l'heure des autres mesures
- **`ENEDIS_429_PAUSE_SECONDS`** : Pause après un 429 d'Enedis qui n'annonce pas d'heure de reprise (défaut: 60 ; sinon `Retry-After` ou « Call threshold allowed on HH:MM:SS », plafonnée à 2 h)
- **`ENEDIS_QUEUE_MAX_WAIT`** : Attente maximale dans la file du 5/s (défaut: 5 s, `0` = file sans borne). Au-delà, l'appel est refusé tout de suite (MED-176)
- **`ENEDIS_REQUEST_BUDGET`** : Budget de la requête HTTP entière devant cette file (défaut: 6 s, `0` = désactivé) : le temps déjà passé par la requête compte avec l'attente estimée (MED-176)
- **`ENEDIS_QUEUE_RETRY_JITTER`** : Gigue maximale ajoutée à `retry_at` d'un refus de file, pour étaler la reprise des clients (défaut: 30 s)
- **`OAUTH_CALLBACK_HOURLY_LIMIT`** : Callbacks de consentement OAuth par heure et par utilisateur (défaut: 5, `0` = sans limite). Chaque callback fait 2 appels Enedis hors file ; au-delà, redirection `consent_error=rate_limited` (MED-176)

Sur le chart Helm serveur, les quatre premiers réglages d'Enedis sont sous `config.enedisRateLimits` (`perSecond`, `hourly`, `loadCurveShare`, `pauseAfter429Seconds`).

### Plafond horaire Enedis (MED-131)

Le compteur (`enedis:quota:<AAAAMMJJHH>:<api>`, TTL 2 h) est consulté AVANT chaque appel Enedis (OAuth exclu). Au plafond, la passerelle ne rappelle pas Enedis : elle répond `ENEDIS_RATE_LIMITED` (HTTP 200, comme le quota par compte) ou `PARTIAL_DATA` avec les jours en cache, et `error.retry_at` donne l'heure de reprise, `error.reason` la cause (`hourly_limit`, `load_curve_budget`, `enedis_429`, `queue_full`). Un vrai 429 d'Enedis arme une pause jusqu'à son heure de reprise, aucun appel ne part avant. Valkey indisponible : repli en mémoire à partir de la dernière valeur connue, jamais de coupure du service.

### File du 5/s bornée (MED-176)

Le 5/s vers Enedis passe par une file FIFO propre à chaque processus. Sans borne, une rafale de clients à l'heure pile (plusieurs centaines de comptes à veille non cachée) la remplissait pour plusieurs minutes : les requêtes attendaient jusqu'au timeout de l'ingress (499 et 504), et un appel dont le client était déjà parti partait quand même chez Enedis. Désormais, avant de prendre une place, la passerelle estime son attente : si elle dépasse `ENEDIS_QUEUE_MAX_WAIT`, ou si le temps déjà écoulé depuis l'arrivée de la requête (authentification, attente d'une connexion PostgreSQL) plus cette attente dépasse `ENEDIS_REQUEST_BUDGET`, l'appel est refusé sans dormir et sans consommer le plafond horaire. Le client reçoit la même réponse que pour le plafond horaire : `ENEDIS_RATE_LIMITED` (HTTP 200), `error.reason = queue_full`, `error.retry_at` = maintenant + attente estimée + gigue (0 à `ENEDIS_QUEUE_RETRY_JITTER` s), ou `PARTIAL_DATA` avec les jours en cache. Cela vaut pour les mesures, contrat, adresse, identité et contact. Une place abandonnée (client parti) est rendue. Le jeton client et les deux appels du callback OAuth restent hors borne (un consentement n'est jamais refusé pour file pleine), le callback étant lui-même limité par utilisateur (`OAUTH_CALLBACK_HOURLY_LIMIT`). Les vieux clients (2.22 et 1.0) ne lisent pas `retry_at` et réessaient à l'heure suivante.

Limite connue : la borne agit avant l'appel Enedis, pas pendant. La latence réelle d'Enedis (jusqu'au timeout httpx de 30 s) et l'attente dans uvicorn avant l'application restent hors budget. Les deux réglages de budget ne sont pas exposés dans le chart Helm (défauts du code, variables d'environnement).

Mesure durable (les logs de prod tournent en moins de 2 h 30) : une ligne WARNING `[ENEDIS STATS]` par heure écoulée et par processus (par API : appels par statut HTTP, `short_circuit` = appels évités, `gateway_total` = compteur de l'heure), et `[ENEDIS 429]` avec les en-têtes de réponse et le corps du premier 429 de l'heure. La liste WARNING des logs Valkey garde 5000 lignes.

### Activation par défaut (`use_cache`)

Le paramètre `use_cache` vaut `true` par défaut sur toutes les routes Enedis de la passerelle (MED-43) : un appelant qui ne l'envoie pas (conteneur local <= 2.1.x, script tiers) est servi par le cache et compte sur le quota avec cache. Pour forcer des données fraîches chez Enedis, envoyer `use_cache=false` explicitement : l'appel compte alors sur le quota sans cache. Le front et les conteneurs >= 2.2.0 envoient le paramètre eux-mêmes sur les routes de mesures. Les conteneurs appellent en revanche contrat et adresse sans `use_cache` : ces deux routes, aux données quasi statiques, sont désormais servies par le cache passerelle (jusqu'à 24 h de retard, même pour un rafraîchissement forcé côté conteneur).

### Rate Limiting utilisateurs

En plus du rate limiting Enedis, chaque utilisateur dispose de quotas journaliers distincts :

- **`USER_DAILY_LIMIT_NO_CACHE`** : Quota pour les requêtes sans cache (défaut: 50/jour)
  - Consommé lorsque la donnée n'est pas en cache ou expirée
  - Effectue un appel réel vers l'API Enedis

- **`USER_DAILY_LIMIT_WITH_CACHE`** : Quota pour les requêtes avec cache (défaut: 1000/jour)
  - Consommé par chaque appel avec `use_cache=true` (défaut), servi ou non depuis le cache
  - Seuls les jours absents du cache partent chez Enedis

Le premier refus du jour d'un quota est journalisé une seule fois par utilisateur et par type de quota (`WARNING [RATE LIMIT] Quota journalier ... atteint`, marqueur `rate_limit_warned:{user_id}:{type}:{date}`) ; les refus suivants ne le sont pas.

### Clés Valkey/Redis

Format des clés de cache :
```
cache:{user_id}:{pdl}:{endpoint}:{params_hash}
```

Format des clés de rate limiting utilisateur :
```
user:{user_id}:daily_no_cache    # Compteur requêtes sans cache
user:{user_id}:daily_with_cache  # Compteur requêtes avec cache
```

Les compteurs expirent automatiquement à minuit UTC (TTL calculé).

### Headers de réponse

Chaque réponse API inclut :
- **`X-Cache-Status`** : `HIT` ou `MISS` selon si la donnée vient du cache
- **`X-RateLimit-Limit`** : Quota journalier applicable (50 ou 1000)
- **`X-RateLimit-Remaining`** : Nombre de requêtes restantes
- **`X-RateLimit-Reset`** : Timestamp de réinitialisation (minuit UTC)

### Chiffrement

Les données en cache sont chiffrées avec **Fernet** (chiffrement symétrique) :
- Clé de chiffrement : Dérivée du `client_secret` de l'utilisateur
- Garantit que seul l'utilisateur peut déchiffrer ses données
- Suppression automatique du cache à la suppression du compte

### Purge du cache

- **Suppression de compte** : Purge automatique de toutes les clés `cache:{user_id}:*`
- **Suppression de PDL** : Purge des clés `cache:{user_id}:{pdl}:*`
- **Reset admin** : Les administrateurs peuvent réinitialiser les compteurs de quota (pas le cache lui-même)
