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
- **`ENEDIS_RATE_LIMIT`** : Appels vers Enedis par fenêtre, pour TOUTE la passerelle quel que soit le nombre de pods : un seul seau à jetons partagé dans Valkey (défaut: 5, MED-174)
- **`ENEDIS_RATE_WINDOW`** : Durée de cette fenêtre en secondes (défaut: 1.25, soit 5 appels par 1,25 s = 4 appels/s en moyenne). Marge contre la gigue d'émission : les appels d'un créneau partent ensemble et une boucle chargée les retarde de 40 à 130 ms, ce qui faisait arriver jusqu'à 8 appels en 1,0 s chez Enedis (limite réelle : 5/s) avec la fenêtre de 1 s. `1.0` rend l'ancien comportement, sans marge (MED-174)
- **`ENEDIS_HOURLY_LIMIT`** : Plafond d'appels par heure UTC et par API Enedis, partagé par tous les processus dans Valkey (défaut: 1000, `0` = aucun plafond). Enedis refuse au-delà avec des 429 jusqu'à l'heure pleine suivante (MED-131)
- **`ENEDIS_LOAD_CURVE_HOURLY_SHARE`** : Part de ce plafond ouverte aux courbes de charge HISTORIQUES (défaut: 0.3, `0` ou `1` = pas de budget séparé) : un premier import de plusieurs semaines est étalé sur plusieurs heures et ne vide pas l'heure des autres mesures. Les courbes récentes (J-3 à J-1) n'y sont pas comptées
- **`ENEDIS_RECENT_DAYS`** : Un appel de mesure est « récent » si sa fin (exclue, jour de Paris) dépasse aujourd'hui moins ce nombre de jours, soit s'il couvre J-3 à J-1 (défaut: 3, `0` = aucune distinction). Les appels sans dates (contrat, adresse) sont récents (MED-190)
- **`ENEDIS_RECENT_HOURLY_RESERVE`** : Part du plafond horaire réservée aux appels récents (défaut: 300, 500 en prod depuis MED-217, hors de `]0, ENEDIS_HOURLY_LIMIT[` = pas de réserve). L'historique est refusé (`history_budget`) dès que le total de l'heure atteint `ENEDIS_HOURLY_LIMIT - réserve` ; le récent passe jusqu'au plafond. Un refus est compensé (décrément) pour ne pas gonfler le compteur (MED-190)
- **`ENEDIS_PEAK_HOURS_UTC`** : Heures de pointe UTC où TOUT l'historique est refusé (défaut: `4-8`, « début-fin », fin exclue ; une fenêtre peut passer minuit, `22-2` ; vide, illisible ou début = fin = pas de fenêtre). Refus `load_curve_budget` pour une courbe (`retry_at` = fin de la fenêtre), `history_budget` pour le reste (`retry_at` = heure suivante), compté `refused_peak_hours` dans la synthèse horaire (MED-228)
- **`ENEDIS_429_PAUSE_SECONDS`** : Pause après un 429 d'Enedis qui n'annonce pas d'heure de reprise (défaut: 60 ; sinon `Retry-After` ou « Call threshold allowed on HH:MM:SS », plafonnée à 2 h)
- **`ENEDIS_FALLBACK_RATE`** : Appels par fenêtre ET PAR PROCESSUS quand Valkey est indisponible (défaut: 2, à garder sous `ENEDIS_RATE_LIMIT` divisé par le nombre de pods : 2 pods = 4 appels par 1,25 s au plus) (MED-174)
- **`ENEDIS_USER_MAX_INFLIGHT`** : Appels Enedis simultanés d'un même utilisateur, par processus (défaut: 4, `0` = sans plafond). Au-delà, refus immédiat `ENEDIS_RATE_LIMITED` (`reason = user_inflight`) (MED-174)
- **`LEADER_RETRY_SECONDS`** : Avec plusieurs pods, un seul exécute les tâches de fond (verrou PostgreSQL) ; les autres retentent l'élection à ce rythme (défaut: 5 s) (MED-174)
- **`ENEDIS_QUEUE_MAX_WAIT`** : Attente maximale dans la file du 5/s (défaut: 5 s, `0` = file sans borne). Au-delà, l'appel est refusé tout de suite (MED-176)
- **`ENEDIS_REQUEST_BUDGET`** : Budget de la requête HTTP entière devant cette file (défaut: 6 s, `0` = désactivé) : le temps déjà passé par la requête compte avec l'attente estimée (MED-176)
- **`ENEDIS_QUEUE_RETRY_JITTER`** : Gigue maximale ajoutée à `retry_at` d'un refus de file, pour étaler la reprise des clients (défaut: 30 s)
- **`OAUTH_CALLBACK_HOURLY_LIMIT`** : Callbacks de consentement OAuth par heure et par utilisateur (défaut: 5, `0` = sans limite). Chaque callback fait 2 appels Enedis hors file ; au-delà, redirection `consent_error=rate_limited` (MED-176)

Sur le chart Helm serveur (2.0.1), `ENEDIS_RATE_LIMIT`, le plafond horaire, la part des courbes et la pause après 429 sont sous `config.enedisRateLimits` (`perSecond`, `hourly`, `loadCurveShare`, `recentDays`, `recentHourlyReserve`, `pauseAfter429Seconds`) ; `ENEDIS_RATE_WINDOW`, `ENEDIS_FALLBACK_RATE` et `ENEDIS_USER_MAX_INFLIGHT` ne sont pas exposés (défauts du code, variables d'environnement). Sur ce chart, `perSecond` vaut pour la passerelle entière, plus par pod.

### Plafond horaire Enedis (MED-131)

Le compteur (`enedis:quota:<AAAAMMJJHH>:<api>`, TTL 2 h) est consulté AVANT chaque appel Enedis (OAuth exclu). Au plafond, la passerelle ne rappelle pas Enedis : elle répond `ENEDIS_RATE_LIMITED` (HTTP 200, comme le quota par compte) ou `PARTIAL_DATA` avec les jours en cache, et `error.retry_at` donne l'heure de reprise, `error.reason` la cause (`hourly_limit`, `history_budget`, `load_curve_budget`, `enedis_429`, `queue_full`). Un vrai 429 d'Enedis arme une pause jusqu'à son heure de reprise, aucun appel ne part avant. Valkey indisponible : repli en mémoire à partir de la dernière valeur connue, jamais de coupure du service.

**Réserve des jours récents (MED-190).** Quotidien, courbe et puissance max partagent un seul compteur de 1000/h (API `mesure_synchrone_auto`) : les imports d'historique l'épuisaient en début d'heure et les J-1 n'arrivaient plus. Un appel qui couvre J-3 à J-1 est « récent », les autres « historique ». L'historique est refusé (`history_budget`, `retry_at` = heure suivante) dès que le total atteint `1000 - ENEDIS_RECENT_HOURLY_RESERVE` ; le récent passe jusqu'à 1000. La synthèse horaire `[ENEDIS STATS]` détaille `admitted_recent`, `admitted_history` et `refused_<raison>` : c'est elle qui sert à régler la réserve (ConfigMap, sans release). En production la réserve est à 500 depuis MED-217 (le pic de 06 h UTC du 12/12 avait admis 675 récents et 325 historiques, avec 180 récents refusés en `hourly_limit` à 300) : le chart épinglé en 2.0.1 ne transmet pas la clé, la valeur est posée comme variable d'environnement du conteneur backend par le postRenderer du HelmRelease (vps_apps), à retirer au bump du chart qui la porte. Preuve : `admitted_history` <= 500 au pic et `refused_hourly_limit` en baisse (0 tant que le total reste sous 1000). Côté client, `history_budget` et `load_curve_budget` reportent la mesure (`deferred`) sans suspendre le PDL, et les blocs sont demandés du plus récent au plus ancien : un client sans ce correctif lit encore `history_budget` comme un refus de quota et suspend le PDL jusqu'à l'heure suivante.

**Heures de pointe (MED-228).** Mesure du 13/12 (2 pods, `mesure_synchrone_auto`) : de 04 à 07 h UTC (7-10 h Paris, synchros du matin des clients en `TZ` UTC), les jours récents saturent seuls le plafond (05 h : 695 récents admis et 599 refusés en `hourly_limit`) alors que ~305 appels d'historique par heure restent admis, plafonnés par le budget des courbes et non par la réserve. Pendant `ENEDIS_PEAK_HOURS_UTC` (défaut `4-8`), l'historique est donc refusé en entier, avant toute lecture ou incrément des compteurs (`acquire`, `precheck` et `recheck`). Le refus garde une raison que les clients reportent sans suspendre le PDL (ils n'en lisent pas le `retry_at`) : `load_curve_budget` pour une courbe, la seule que les clients 2.17 à 2.36 diffèrent (ils liraient `history_budget` comme un refus de quota et suspendraient le PDL jusqu'à 08 h UTC ; ~170 courbes d'historique à 05 h le 14/12), `history_budget` pour le quotidien et la puissance max d'historique (une quarantaine d'appels à 05 h), avec un `retry_at` à l'heure suivante : ces mêmes clients suspendent toute leur synchro jusqu'au `retry_at` d'un tel refus, au plus une heure comme avant MED-228, jamais jusqu'à la fin de la fenêtre (revue Codex). Les routes de courbe non-batch (`/consumption/detail`, `/production/detail`) demandent leurs plages manquantes du plus récent au plus ancien, comme le quotidien et le batch : un vieux trou refusé en pointe ne masque plus J-1. Il se compte à part dans la synthèse (`refused_peak_hours`, ni `refused_history_budget` ni `refused_load_curve_budget`). Effet attendu : ~300 appels par heure rendus aux récents de 04 à 08 h UTC, au prix d'environ 1200 appels d'historique par jour (~16 %) tant que le budget des courbes plafonne aussi les heures creuses. Preuve : `admitted_history` à 0 et `refused_peak_hours` > 0 de 04 à 07 h dans `enedis:stats:hourly`, `refused_hourly_limit` en baisse.

### File du 5/s bornée (MED-176)

Le 5/s vers Enedis passe par une file FIFO ; depuis MED-174 son débit est le seau partagé de Valkey (voir plus bas), la file de chaque processus n'attend que les créneaux déjà accordés. Sans borne, une rafale de clients à l'heure pile (plusieurs centaines de comptes à veille non cachée) la remplissait pour plusieurs minutes : les requêtes attendaient jusqu'au timeout de l'ingress (499 et 504), et un appel dont le client était déjà parti partait quand même chez Enedis. Désormais, avant de prendre une place, la passerelle estime son attente : si elle dépasse `ENEDIS_QUEUE_MAX_WAIT`, ou si le temps déjà écoulé depuis l'arrivée de la requête (authentification, attente d'une connexion PostgreSQL) plus cette attente dépasse `ENEDIS_REQUEST_BUDGET`, l'appel est refusé sans dormir et sans consommer le plafond horaire. Le client reçoit la même réponse que pour le plafond horaire : `ENEDIS_RATE_LIMITED` (HTTP 200), `error.reason = queue_full`, `error.retry_at` = maintenant + attente estimée + gigue (0 à `ENEDIS_QUEUE_RETRY_JITTER` s), ou `PARTIAL_DATA` avec les jours en cache. Cela vaut pour les mesures, contrat, adresse, identité et contact. Une place abandonnée (client parti) est rendue. Le jeton client et les deux appels du callback OAuth restent hors borne (un consentement n'est jamais refusé pour file pleine), le callback étant lui-même limité par utilisateur (`OAUTH_CALLBACK_HOURLY_LIMIT`). Les vieux clients (2.22 et 1.0) ne lisent pas `retry_at` et réessaient à l'heure suivante.

Limite connue : la borne agit avant l'appel Enedis, pas pendant. La latence réelle d'Enedis (jusqu'au timeout httpx de 30 s) et l'attente dans uvicorn avant l'application restent hors budget. Les deux réglages de budget ne sont pas exposés dans le chart Helm (défauts du code, variables d'environnement).

Mesure durable (les logs de prod tournent en moins de 2 h 30) : une ligne WARNING `[ENEDIS STATS]` par heure écoulée et par processus (par API : appels par statut HTTP, `short_circuit` = appels évités par le quota ou une pause, `refused_queue_full` et `refused_user_inflight` = refus de la file et du plafond d'appels en vol, comptés à part depuis MED-280, `gateway_total` = compteur de l'heure), et `[ENEDIS 429]` avec les en-têtes de réponse et le corps du premier 429 de l'heure. La liste WARNING des logs Valkey garde 5000 lignes et tourne elle aussi en moins de 3 h : les synthèses du pic du matin (04-07 h UTC) étaient perdues avant 10 h Paris.

**Synthèse horaire durable (MED-217).** À chaque changement d'heure, chaque processus pousse aussi sa synthèse dans la liste Valkey `enedis:stats:hourly` (LPUSH puis LTRIM à `STATS_HISTORY_MAX` = 672 entrées, environ 14 jours à 2 pods), la plus récente en tête. Une entrée est un JSON `{"hour", "host", "pid", "apis": {<api>: {<compteurs>, "gateway_total"}}}` ; `host` est le nom du pod (`pid` vaut 1 sur tous les pods). Une seule liste, réécrite chaque heure, reste récente pour l'éviction `allkeys-lru` de Valkey. Une panne Valkey à l'écriture est journalisée et n'arrête rien. La ligne `[ENEDIS STATS]` porte aussi `host=` et reste unique par processus et par heure : la bascule d'heure ne se dédouble plus quand plusieurs appels arrivent ensemble (course corrigée en MED-217).

```bash
kubectl -n myelectricaldata exec sts/myelectricaldata-valkey -- valkey-cli LRANGE enedis:stats:hourly 0 47
```

### Plusieurs pods : seau partagé, verrous, repli (MED-174)

Un process Python ne tient qu'un cœur : à l'heure pile la rafale des clients (plusieurs milliers de requêtes en 4 min) saturait le pod unique (60 à 130 % d'un cœur). La passerelle tourne maintenant à plusieurs pods (`backend.replicaCount`), ce qui suppose quatre choses :

- **Un seul seau à jetons pour Enedis** : un script Lua atomique dans Valkey (`enedis:admission:slots`) accorde les créneaux de TOUS les pods, `ENEDIS_RATE_LIMIT` appels par `ENEDIS_RATE_WINDOW` secondes. Un refus de file (`queue_full`) ne consomme ni créneau ni quota horaire. Dans un même pod, des appels identiques et simultanés d'un même utilisateur ne partent qu'une fois chez Enedis (déduplication), les autres attendent son résultat ; le nombre d'appels en vol par utilisateur est plafonné (`ENEDIS_USER_MAX_INFLIGHT`, par pod).
- **Un seul exécutant des tâches de fond** : alembic (`pg_advisory_lock` 174001), `init_db` et les seeds (174002) et les tâches périodiques (élection d'un leader, reprise en 4 à 5 s si le leader meurt) tournent sous verrou PostgreSQL. Deux pods qui démarrent ensemble ne se marchent plus dessus : sur une base neuve, l'un joue les migrations, l'autre n'en joue aucune. Le verrou est tenu par SESSION : il vaut entre les process d'un même pod (`UVICORN_WORKERS` > 1, MED-216) comme entre pods, un seul process sur tous est leader (prouvé sur 2 pods x 3 workers).
- **Époque du cache de réponses partagée** : l'invalidation faite sur un pod est vue par les autres en 1 à 2 s.
- **Un budget de connexions PostgreSQL** : chaque PROCESS ouvre jusqu'à `DB_POOL_SIZE + DB_MAX_OVERFLOW` (10 + 20 par défaut) connexions plus une de verrou, donc N pods x W workers x 30 au défaut sur les 100 (`max_connections`) du serveur, moins les autres clients (budget et exemple à 3 workers : [helm](../installation/helm.md#plusieurs-pods-backend-med-174)). Avec `maxSurge` à 0 dans la stratégie du Deployment, une mise à jour ne dépasse jamais N pods. Le pool d'un process s'épuise quand le CPU est saturé (une requête garde sa connexion pendant l'attente du CPU) : l'erreur est un 500 `QueuePool limit`, à surveiller. Depuis MED-240, une requête ne garde plus sa connexion pendant une attente qui ne touche pas la base : la dépendance `get_db` est déclarée `scope="function"` (FastAPI 0.121 ou plus), la session se ferme à la fin de la route et non après l'envoi de la réponse, et les routes `/api/enedis/*` et `/api/ecowatt/forecast` valident leur transaction de lecture avant la file Enedis (5 appels par seconde), l'appel HTTP ou l'attente Valkey. Au pic du matin de la 2.48.0, 60 à 82 % des connexions étaient « idle in transaction » et les pools étaient pleins (132 connexions sur 2 pods x 3 workers) ; sur le banc de MED-240, le correctif divise les erreurs `QueuePool limit` par 5 (61 contre 302) mais ne retire qu'environ 20 % des connexions ouvertes en transaction : la limite CPU de PostgreSQL reste le facteur limitant tant qu'elle est à 1 (relevé de la rafale du 15/12 : PostgreSQL bridé dans 60 à 70 % des périodes de 100 ms pendant le pic). Le renouvellement du jeton Enedis global se fait une seule fois par process (les requêtes simultanées partagent la même tâche) et l'écrit sur sa propre session.

### Plusieurs workers par pod et cache d'authentification (MED-216)

Même avec plusieurs pods, un process par pod saturait son cœur aux rafales (requêtes de 10 à 60 s, sondes en échec). Deux changements :

- **`UVICORN_WORKERS`** : plusieurs process uvicorn par pod (chart : `backend.workers`), voir le budget de connexions ci-dessus.
- **Cache de l'authentification par `client_secret`** (MED-216, MED-240), pour les requêtes de LECTURE seulement (GET, HEAD) : toute écriture relit la ligne. Premier niveau : l'utilisateur authentifié est gardé 5 s en mémoire du process (clé : SHA-256 du secret, jamais le secret). Second niveau, partagé par tous les workers et pods : `auth:user:<HMAC-SHA256(SECRET_KEY, secret)>` dans Valkey, profil JSON chiffré par Fernet avec une clé dérivée du secret (ni le secret, ni son SHA-256, ni le hash du mot de passe), TTL `AUTH_CACHE_SHARED_TTL_SECONDS` (2100 s, plus que les 30 min entre deux rafales), prolongé à chaque hit valide : un client revient à chaque rafale suivante sans lecture SQL. Une invalidation immédiate dans tous les process et pods passe par une époque Valkey (`auth:epoch:<id utilisateur>` et `auth:epoch`), incrémentée après le commit d'un secret régénéré, d'un compte désactivé ou supprimé, d'un rôle changé, d'une adresse vérifiée, du partage avec les administrateurs ou du mode debug ; chaque niveau compare l'époque stockée à l'époque courante (un GET Valkey). Une époque absente (évincée sous `allkeys-lru`) est recréée avec une graine neuve, jamais 0 : une éviction ne fait que des ratés. Valkey indisponible : pas de cache, lecture PostgreSQL, jamais de refus à cause du cache. Limite acceptée : si l'incrément de l'époque échoue deux fois au moment d'une mutation (Valkey joignable en lecture mais pas en écriture), l'ancienne copie partagée reste valide jusqu'à son TTL (log ERROR `[AUTH_CACHE]`). Prouvé (MED-216) sur 2 pods x 3 workers avec un vrai Valkey : après chacune de ces mutations, 0 réponse 200 pour l'ancien secret sur 180 rejeux répartis sur les 2 pods (moins d'une demi-seconde). Les issues du cache (hit local, hit partagé, client froid servi par SQL, secret inconnu, causes et durées par palier) sont comptées par minute UTC dans `auth_cache:stats:<AAAAMMJJHHMM>` (MED-240, détail dans `architecture.md`) : un client froid est un `sql_found_absent`.
- **Logs applicatifs** : le handler Valkey (page admin Logs) n'envoie plus les lignes d'accès (`uvicorn.access`) ni les niveaux INFO et inférieurs, qui coûtaient ~13 % du CPU aux rafales ; WARNING et au-dessus sont gardés, stdout est inchangé.

**Valkey indisponible (mode dégradé)** : chaque pod retombe sur un limiteur local de `ENEDIS_FALLBACK_RATE` appels par fenêtre. Limite connue, acceptée : à la bascule, les créneaux déjà réservés dans le seau partagé (jusqu'à 5 s d'avance) partent encore pendant que les pods accordent leur repli, d'où jusqu'à 8 appels reçus par Enedis en 1,0 s pendant UNE fenêtre (mesuré, 2 pods) ; en panne établie, 3 au plus. Par ailleurs, le quota par compte et par jour (`rate_limiter.increment_and_check`) lit Valkey sans garde : pendant la panne, les routes Enedis répondent 500 avant d'atteindre l'admission (hors périmètre de MED-174, antérieur).

Preuve (banc `med174-proof`, Valkey et PostgreSQL réels, faux Enedis qui horodate la réception) : 3 pods, 1050 requêtes en 30 s, à vide et sous 12 boucles CPU, jamais plus de 5 appels reçus en 0,9 s ni en 1,0 s, attente maximale 5,1 s, compteur horaire égal aux appels reçus. La passerelle d'avant (1 pod) recevait 15 à 17 appels en 1,0 s dans le même scénario.

### Lecture groupée des jours (MED-280)

Les jours en cache d'une plage (`{préfixe}:{pdl}:{jour}`) et les marqueurs de jours rejetés se lisent par `MGET`, 32 clés au plus par commande (`MGET_BATCH`), et non plus un `GET` par jour : une courbe de 7 jours refusée faisait 15 allers-retours. Une valeur absente, illisible ou chiffrée avec une autre clé vaut un jour absent, sans toucher aux autres.

**Contrainte de déploiement** : ces clés n'ont pas de hash tag, elles tombent donc dans des slots différents. Valkey doit rester en mode non cluster (serveur seul, réplication ou sentinel). En mode cluster, `MGET` échouerait en `CROSSSLOT` ; l'erreur est avalée comme une panne de lecture, et le cache Enedis serait toujours vide, sans aucune réponse 500 (seule trace : `[CACHE] lecture Valkey impossible`). Une ACL qui retire `mget` aurait le même effet.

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
