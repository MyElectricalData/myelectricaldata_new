---
sidebar_position: 2
---

# Architecture Mode Serveur

## Vue d'ensemble

Le mode serveur adopte une architecture complète avec authentification, cache distribué et accès direct aux APIs Enedis/RTE.

```
┌───────────────────────────────────────────────────────────────────────────────┐
│                           MODE SERVEUR - ARCHITECTURE                         │
├───────────────────────────────────────────────────────────────────────────────┤
│                                                                               │
│                        ┌─────────────────────────┐                            │
│                        │      FRONTEND           │                            │
│                        │   React / Vite          │                            │
│                        │   :8000 (prod)          │                            │
│                        └───────────┬─────────────┘                            │
│                                    │                                          │
│                                    ▼                                          │
│                        ┌─────────────────────────┐                            │
│                        │      BACKEND            │                            │
│                        │   FastAPI               │                            │
│                        │   :8081                 │                            │
│                        └───────────┬─────────────┘                            │
│                                    │                                          │
│              ┌─────────────────────┼─────────────────────┐                    │
│              │                     │                     │                    │
│              ▼                     ▼                     ▼                    │
│   ┌─────────────────┐   ┌─────────────────┐   ┌─────────────────┐             │
│   │ Enedis Adapter  │   │ PostgreSQL      │   │ Valkey Cache    │             │
│   │ (DataHub API)   │   │ (utilisateurs,  │   │ (données Enedis │             │
│   │                 │   │  tokens, config)│   │  chiffrées)     │             │
│   └────────┬────────┘   └────────┬────────┘   └────────┬────────┘             │
│            │                     │                     │                      │
│            ▼                     │                     │                      │
│   ┌─────────────────┐            │         ┌──────────┴──────────┐            │
│   │ Enedis DataHub  │            │         │                     │            │
│   │ (API distante)  │            │         ▼                     ▼            │
│   └─────────────────┘            │  ┌───────────┐       ┌───────────┐         │
│                                  │  │ Fernet    │       │ SHA256    │         │
│   ┌─────────────────┐            │  │ Encryption│       │ Key Deriv │         │
│   │ RTE APIs        │            │  └───────────┘       └───────────┘         │
│   │ Tempo / EcoWatt │            │                                            │
│   └─────────────────┘            │                                            │
│                                  │                                            │
│   Background Tasks (APScheduler) │                                            │
│   ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━  │                                            │
│   • Refresh tokens Enedis        │                                            │
│   • Update Tempo calendar        │                                            │
│   • Update EcoWatt signals       │                                            │
│   • Cleanup expired cache        │                                            │
│                                  │                                            │
└──────────────────────────────────┴────────────────────────────────────────────┘
```

---

## Composants

### Frontend (React/Vite)

Pages spécifiques au mode serveur :

- **Page d'accueil (Landing)** : Présentation et call-to-action inscription
- **Inscription/Connexion** : Authentification JWT
- **Routes admin** : Gestion complète du système
- **Paramètres utilisateur** : Gestion compte et tokens
- **Simulateur** : Comparaison d'offres tarifaires

```typescript
// Routes mode serveur
const routes = [
  { path: '/', component: Landing },
  { path: '/signup', component: Signup },
  { path: '/login', component: Login },
  { path: '/dashboard', component: Dashboard },
  { path: '/consumption', component: ConsumptionKwh },
  { path: '/consumption/euro', component: ConsumptionEuro },
  { path: '/production', component: Production },
  { path: '/bilan', component: Bilan },
  { path: '/contribute', component: Contribute },
  { path: '/tempo', component: Tempo },
  { path: '/ecowatt', component: Ecowatt },
  { path: '/france', component: France },
  { path: '/simulator', component: Simulator },
  { path: '/faq', component: FAQ },
  { path: '/settings', component: Settings },
  // Routes admin
  { path: '/admin', component: AdminDashboard },
  { path: '/admin/stats', component: AdminStats },
  { path: '/admin/users', component: AdminUsers },
  { path: '/admin/roles', component: AdminRoles },
  { path: '/admin/pdl', component: AdminPDL },
  { path: '/admin/offers', component: AdminOffers },
  { path: '/admin/tempo', component: AdminTempo },
  { path: '/admin/ecowatt', component: AdminEcowatt },
  { path: '/admin/contributions', component: AdminContributions },
  { path: '/admin/announcements', component: AdminAnnouncements },
  { path: '/admin/logs', component: AdminLogs },
];
```

### Backend (FastAPI)

#### Structure des routers

```python
# Mode serveur - tous les routers
from routers import (
    accounts,      # Inscription, connexion, gestion compte
    admin,         # Administration système
    pdl,           # CRUD PDL complet
    enedis,        # Accès direct API Enedis
    consumption,   # Données de consommation
    production,    # Données de production
    tempo,         # Calendrier Tempo (API RTE)
    ecowatt,       # Signaux EcoWatt (API RTE)
    consumption_france,  # Consommation nationale
    generation_forecast, # Prévisions production
    contribute,    # Contributions utilisateurs
    simulator,     # Simulateur de tarifs
    energy_offers, # Gestion offres tarifaires
)
```

#### Enedis Adapter

Service pour communiquer avec l'API Enedis DataHub :

```python
# apps/api/src/adapters/enedis.py

class EnedisAdapter:
    """Client pour l'API Enedis DataHub"""

    BASE_URL = "https://ext.prod.api.enedis.fr"

    async def get_consumption_daily(
        self, pdl: str, start: date, end: date, token: str
    ) -> list[ConsumptionReading]:
        """Récupère la consommation journalière"""

    async def get_consumption_load_curve(
        self, pdl: str, start: date, end: date, token: str
    ) -> list[LoadCurveReading]:
        """Récupère la courbe de charge (30 min)"""

    async def get_production_daily(
        self, pdl: str, start: date, end: date, token: str
    ) -> list[ProductionReading]:
        """Récupère la production journalière"""

    async def get_contract(self, pdl: str, token: str) -> Contract:
        """Récupère les informations du contrat"""

    async def get_addresses(self, pdl: str, token: str) -> Address:
        """Récupère les adresses du PDL"""
```

#### Rate Limiting

Protection contre les abus et respect des quotas Enedis :

```python
# Adapter-level rate limiting
RATE_LIMIT = 5  # requêtes par seconde
DAILY_QUOTA = 10000  # requêtes par heure

# User-level quotas
UNCACHED_DAILY_LIMIT = 50    # requêtes non-cachées par jour
CACHED_DAILY_LIMIT = 1000    # requêtes cachées par jour
```

### Base de données PostgreSQL

#### Schéma mode serveur

```sql
-- Utilisateurs
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL,
    hashed_password VARCHAR(255) NOT NULL,
    client_id VARCHAR(255) UNIQUE NOT NULL,
    client_secret VARCHAR(255) NOT NULL,
    is_active BOOLEAN DEFAULT true,
    is_admin BOOLEAN DEFAULT false,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- Points de Livraison (PDL)
CREATE TABLE pdls (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    usage_point_id VARCHAR(14) UNIQUE NOT NULL,
    alias VARCHAR(255),
    has_production BOOLEAN DEFAULT false,
    subscribed_power INTEGER,
    created_at TIMESTAMP DEFAULT NOW()
);

-- Tokens OAuth2 Enedis
CREATE TABLE tokens (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    pdl_id UUID REFERENCES pdls(id) ON DELETE CASCADE,
    access_token TEXT NOT NULL,
    refresh_token TEXT NOT NULL,
    expires_at TIMESTAMP NOT NULL,
    created_at TIMESTAMP DEFAULT NOW()
);

-- Rôles utilisateurs
CREATE TABLE roles (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(50) UNIQUE NOT NULL,
    permissions JSONB NOT NULL DEFAULT '[]'
);

-- Association user-rôles
CREATE TABLE user_roles (
    user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    role_id UUID REFERENCES roles(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, role_id)
);

-- Fournisseurs d'énergie
CREATE TABLE energy_providers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(255) NOT NULL,
    slug VARCHAR(255) UNIQUE NOT NULL,
    website VARCHAR(255),
    logo_url VARCHAR(255),
    scraper_urls JSONB DEFAULT '{}',
    is_active BOOLEAN DEFAULT true
);

-- Offres tarifaires
CREATE TABLE energy_offers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    provider_id UUID REFERENCES energy_providers(id),
    name VARCHAR(255) NOT NULL,
    pricing_type VARCHAR(50) NOT NULL,  -- BASE, HCHP, TEMPO
    prices JSONB NOT NULL,
    subscription_price DECIMAL(10,4),
    is_active BOOLEAN DEFAULT true,
    created_at TIMESTAMP DEFAULT NOW()
);

-- Contributions utilisateurs
CREATE TABLE contributions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    type VARCHAR(50) NOT NULL,
    data JSONB NOT NULL,
    status VARCHAR(20) DEFAULT 'pending',
    created_at TIMESTAMP DEFAULT NOW()
);

-- Logs d'activité
CREATE TABLE activity_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    action VARCHAR(100) NOT NULL,
    details JSONB,
    ip_address INET,
    created_at TIMESTAMP DEFAULT NOW()
);

-- Index
CREATE INDEX idx_pdls_user_id ON pdls(user_id);
CREATE INDEX idx_tokens_user_id ON tokens(user_id);
CREATE INDEX idx_tokens_expires_at ON tokens(expires_at);
CREATE INDEX idx_contributions_status ON contributions(status);
CREATE INDEX idx_activity_logs_user_id ON activity_logs(user_id);
CREATE INDEX idx_activity_logs_created_at ON activity_logs(created_at);
```

---

## Cache Valkey

### Stratégie de cache

Le mode serveur utilise un cache distribué Valkey avec chiffrement des données utilisateur :

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           STRATÉGIE DE CACHE                                │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  Clé de cache : consumption:daily:{pdl}:{date}                              │
│  TTL : 24 heures                                                            │
│  Chiffrement : Fernet (AES-128-CBC + HMAC-SHA256)                           │
│                                                                             │
│  Dérivation de clé :                                                        │
│  ┌─────────────────────────────────────────────────────────────────────┐    │
│  │  user.client_secret ──► SHA256 ──► Base64 ──► Fernet Key           │    │
│  └─────────────────────────────────────────────────────────────────────┘    │
│                                                                             │
│  Flux de lecture :                                                          │
│  1. Générer la clé de cache                                                 │
│  2. Chercher dans Valkey                                                    │
│  3. Si trouvé : déchiffrer avec client_secret                               │
│  4. Si non trouvé : appeler Enedis, chiffrer, stocker                       │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Données publiques vs privées

```python
# Données utilisateur : TOUJOURS chiffrer
await cache_service.get(key, current_user.client_secret)
await cache_service.set(key, data, current_user.client_secret)

# Données publiques (Tempo, EcoWatt) : sans chiffrement
await cache_service.get_raw(key)
await cache_service.set_raw(key, value)
```

### Cache de réponse des routes publiques coûteuses (MED-164)

`GET /generation-forecast` (prévisions de production RTE) met le **corps JSON** de sa réponse dans Valkey, sans chiffrement (donnée publique) :

- clé `generation_forecast:response:<production_type>:<forecast_type>:<début>:<fin>` (`*` pour un filtre absent), TTL de 300 s ;
- sans paramètre (le cas des clients auto-hébergés, dont la synchronisation tombe toutes à l'heure pile), les dates par défaut valent « minuit UTC du jour, plus 3 jours » : **une seule clé par jour** pour tout le parc ;
- **un seul calcul par clé** : les requêtes simultanées partagent la même tâche asyncio (dans le process, pas entre workers, voir plus bas), y compris quand le client qui l'a lancée se déconnecte. Le calcul ouvre sa propre session de base ;
- une erreur n'est jamais mise en cache ; sans Valkey, chaque requête calcule comme avant ;
- `POST /generation-forecast/refresh` vide le cache, et un calcul démarré avant ce vidage n'écrit plus sa réponse périmée ;
- chaque vrai calcul laisse une ligne `[GENERATION FORECAST] calcul (cache miss) …` dans les logs : c'est la preuve qu'une rafale n'en a déclenché qu'un.

Limite connue : plusieurs workers uvicorn ou plusieurs réplicas partageraient le cache Valkey mais pas la tâche en cours, chacun calculerait une fois ; il faudrait alors un verrou Valkey.

`GET /tempo/days`, `GET /zen-flex/days` et `GET /ecowatt/forecast` suivent le même modèle (`SharedResponseCache`, `services/response_cache.py`), avec deux différences :

- le corps est **compressé en gzip une seule fois par calcul** et gardé tel quel dans Valkey (clés `tempo:days:response:e<époque>:<début>:<fin>` et `zen_flex:days:response:e<époque>:<début>:<fin>`, TTL de 300 s) ; il est servi compressé (`Content-Encoding: gzip`, `Vary: Accept-Encoding`) à un client qui l'accepte, décompressé sinon ;
- `POST /tempo/refresh`, `POST /zen-flex/refresh` et l'invalidation d'EcoWatt n'effacent pas de clés (un `SCAN` de Valkey coûtait 65 s en prod, MED-141) : ils incrémentent une **époque** comprise dans la clé, les anciennes entrées expirent seules. L'époque est propre au process, comme la tâche en cours.

`GET /ecowatt/forecast` (MED-240, clé `ecowatt:forecast:response:e<époque>:<jour>:<jours demandés>`, TTL de 300 s, `services/ecowatt_forecast_cache.py`) existe parce qu'au :00 et au :30 du matin les clients < 2.30, qui ne se mettent pas à jour, demandent tous la même prévision au même instant : un seul calcul par jour et par horizon. Le jour fait partie de la clé (la fenêtre glisse à minuit sans attendre le TTL). L'époque est incrémentée à chaque mise à jour des signaux : rafraîchissement manuel (`POST /ecowatt/refresh`), rafraîchissements admin et admin RTE, planificateur horaire RTE et synchronisation EcoWatt d'un client qui crée ou modifie un signal.

`GET /consumption-france` (MED-240, rafale de 07:00Z, clé `consumption_france:response:…`, TTL de 120 s, `services/consumption_france_cache.py`) suit le même modèle. Sans paramètre, la fenêtre par défaut (24 h avant, 24 h après) est **arrondie à la minute** : toutes les requêtes d'une même minute partagent une clé, donc un seul calcul par minute (au pire un par worker sur cache froid, 6 en production) au lieu d'une lecture de ~48 h de mesures RTE par client. Le calcul ouvre sa propre session de base (il peut survivre à la requête qui l'a lancé), une erreur n'est jamais mise en cache, et l'invalidation (incrément de l'époque) suit chaque écriture de la consommation nationale : mise à jour RTE (`update_consumption_france_cache`) et synchronisation d'un client.

Dans les deux cas, la connexion PostgreSQL est rendue (commit de la lecture) avant l'attente Valkey : une transaction ouverte pendant une attente réseau était ce qui remplissait les pools aux :00 et :30.

Les clés portent les dates demandées par le client : un client qui envoie des dates inhabituelles crée sa propre entrée, qui vit 300 s. Leur nombre est borné par la mémoire de Valkey (`maxmemory` avec éviction `allkeys-lru` sur le déploiement de production).

Chaque vrai calcul laisse une ligne `[TEMPO] calcul (cache miss) …`, `[ZEN_FLEX] calcul (cache miss) …`, `[ECOWATT] calcul (cache miss) …` ou `[CONSUMPTION_FRANCE] calcul (cache miss) …`.

`GET /energy/offers` sans `provider_id` (MED-74, clé `energy_offers:response:e<époque>:current` ou `…:history`, TTL de 300 s, `services/offer_list_cache.py`) suit le même modèle, avec une relecture exacte : une offre écrite doit se voir à l'appel suivant dans tous les process. L'époque partagée y est donc relue à **chaque** appel, et c'est un marqueur aléatoire plutôt qu'un compteur, pour qu'une clé perdue par Valkey (redémarrage, éviction) ne ramène pas une ancienne liste. L'invalidation suit le commit de chaque écriture du catalogue et supprime les deux listes de l'ancien marqueur. Si le marqueur ne peut pas être lu, la requête recalcule la liste sans utiliser Valkey. Une écriture faite pendant une panne de Valkey est publiée à la prochaine lecture du process qui l'a faite ; d'ici là, les autres peuvent servir l'ancienne liste, au plus 300 s. Chaque vrai calcul laisse une ligne `[OFFERS] calcul (cache miss) …`.

#### Pool de connexions Valkey

Le pool par défaut de redis-py 8.x est plafonné à 100 connexions et lève `MaxConnectionsError` au-delà : pendant une rafale de clients, chaque lecture en trop devenait un « cache miss » silencieux, donc un recalcul. Le cache utilise un pool **bloquant** (MED-164) : une commande attend une connexion libre au lieu d'échouer.

- **`REDIS_MAX_CONNECTIONS`** : taille du pool (défaut : 256) ;
- **`REDIS_POOL_TIMEOUT_SECONDS`** : attente maximale d'une connexion libre (défaut : 5). Au-delà, une lecture vaut « cache miss » et une écriture n'est pas faite : la requête est servie, sans erreur.

Un échec Valkey (panne, pool saturé) est journalisé en `WARNING [CACHE] … Valkey impossible`, **une ligne par opération et par fenêtre de 10 s**, avec le nombre d'échecs tus depuis la ligne précédente. Quelques lignes pendant une rafale sont un signal ; aucune ligne en régime normal est l'état attendu.

### Logs applicatifs

Valkey garde aussi les logs INFO et plus pour la page d'administration `/admin/logs`, en clair (aucune donnée Enedis chiffrée dedans) : une liste par niveau (`logs:<niveau>`), plafonnée (1000 lignes en info, 5000 en warning et error) et expirant 24 heures après la dernière ligne. Un seul thread écrit, sur une connexion réutilisée ; la page lit les listes sans balayer le keyspace. Détail : [Logs](./administration/logs.md).

---

## Flux d'authentification

### Authentification par `client_secret` (MED-216, MED-240)

Pour GET et HEAD, la passerelle consulte le cache local du processus (5 s), puis le cache partagé entre workers et pods dans Valkey. Si aucune copie valide ne répond ou si Valkey est indisponible, elle consulte PostgreSQL. Les écritures relisent toujours le compte en base.

La clé `auth:user:<hex>` utilise le HMAC-SHA256 du secret client avec `settings.SECRET_KEY` comme clé. Fernet chiffre le profil JSON et son époque avec une clé dérivée du secret client. Valkey ne reçoit ni le secret, ni son empreinte SHA-256, ni le hash du mot de passe. Le réglage `AUTH_CACHE_SHARED_TTL_SECONDS` fixe la durée de vie partagée à 2 100 s par défaut (35 min), prolongée à chaque hit valide : sans cela, des clients qui n'envoient que des GET toutes les 30 min reliraient leur compte en base une rafale sur deux (copie lue à la rafale suivante sans être prolongée, puis expirée).

Après validation en base d'une modification du compte, la passerelle incrémente `auth:epoch`, puis `auth:epoch:<id>`. Chaque niveau rejette une copie dont l'époque utilisateur a changé ou est illisible. Une clé d'époque absente (jamais écrite, ou évincée : Valkey tourne en `allkeys-lru` en production) est recréée avec une graine neuve (`SET NX`, horodatage en nanosecondes), jamais relue comme 0, et l'incrément d'une mutation passe par la même graine : une éviction ne peut que provoquer des ratés, jamais rendre valide la copie d'un secret révoqué. Une lecture Valkey en échec sur la copie partagée envoie la requête directement à PostgreSQL, sans seconde attente du pool Valkey. Si l'époque globale change pendant la lecture SQL, la passerelle ne publie la ligne dans aucun des deux caches. Si l'incrément échoue deux fois (Valkey joignable en lecture mais pas en écriture), la copie partagée reste valide jusqu'à son TTL : limite acceptée, signalée par un log ERROR `[AUTH_CACHE]`.

Chaque authentification par secret client est comptée par minute UTC, sans aucune donnée de compte (`services/auth_cache_stats.py`) : issue finale (`hit_local`, `hit_shared`, `sql_found`, `sql_none`), cause du passage en base croisée avec l'issue (`<issue>_write`, `<issue>_absent` : `sql_found_absent` pour un client froid servi, `sql_none_absent` pour un secret inconnu, `<issue>_epoch`, `<issue>_unreadable`, `<issue>_valkey_down`) et durée de l'authentification par palier (`t_<issue>_lt100ms`, `_lt1s`, `_lt5s`, `_ge5s`, attentes Valkey et pool PostgreSQL comprises). Les compteurs restent en mémoire du worker pendant la minute : une authentification de la minute suivante, passé sa seconde 20 (donc pas au pic des rafales de :00 et :30), ou de toute minute ultérieure, à n'importe quelle seconde, confie les précédentes à une tâche non attendue, qui les ajoute (`HINCRBY`, expiration 2 jours) au hash `auth_cache:stats:<AAAAMMJJHHMM>`, commun à tous les workers et pods, et écrit une ligne `[AUTH_CACHE] stats`. À l'arrêt du worker, les minutes encore en mémoire sont vidées avant la fermeture de Valkey. Aucun accès Valkey n'est ajouté sur le chemin de la requête ; un vidage en échec est abandonné.

### OAuth2 Enedis

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                        FLUX OAUTH2 ENEDIS                                   │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  1. INSCRIPTION                                                             │
│  ━━━━━━━━━━━━━                                                              │
│  Utilisateur ──► Créer compte ──► Recevoir client_id/client_secret          │
│                                                                             │
│  2. CONSENTEMENT                                                            │
│  ━━━━━━━━━━━━━━                                                             │
│  Utilisateur         Backend              Enedis                            │
│       │                  │                   │                              │
│       │  Click consent   │                   │                              │
│       │─────────────────>│                   │                              │
│       │                  │  Redirect to      │                              │
│       │<─────────────────│  Enedis auth      │                              │
│       │                  │                   │                              │
│       │  Login Enedis    │                   │                              │
│       │─────────────────────────────────────>│                              │
│       │                  │                   │                              │
│       │  Authorize app   │                   │                              │
│       │─────────────────────────────────────>│                              │
│       │                  │                   │                              │
│       │  Redirect with   │                   │                              │
│       │<─────────────────────────────────────│                              │
│       │  code            │                   │                              │
│       │                  │                   │                              │
│       │  Callback        │                   │                              │
│       │─────────────────>│  Exchange code    │                              │
│       │                  │─────────────────>│                              │
│       │                  │<─────────────────│                              │
│       │                  │  access_token     │                              │
│       │                  │  refresh_token    │                              │
│       │                  │                   │                              │
│       │  200 OK          │  Store tokens     │                              │
│       │<─────────────────│  in PostgreSQL    │                              │
│                                                                             │
│  3. DÉTECTION PDL                                                           │
│  ━━━━━━━━━━━━━━━━                                                           │
│  Après consentement, le backend récupère automatiquement                    │
│  tous les PDL autorisés pour cet utilisateur                                │
│                                                                             │
│  4. REFRESH TOKEN                                                           │
│  ━━━━━━━━━━━━━━━━                                                           │
│  Tâche planifiée : refresh automatique avant expiration                     │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## Scheduler (Tâches planifiées)

Le mode serveur utilise APScheduler pour les tâches de fond :

```python
# apps/api/src/main.py

def start_background_tasks():
    """Démarré uniquement en mode serveur"""

    # Refresh des tokens Enedis (avant expiration)
    scheduler.add_job(
        refresh_expiring_tokens,
        trigger=IntervalTrigger(hours=1),
    )

    # Mise à jour calendrier Tempo
    # - Toutes les 15 min (6h-23h)
    # - Uniquement si J+1 inconnu
    scheduler.add_job(
        rte_service.update_tempo_cache,
        trigger=CronTrigger(minute="*/15", hour="6-23"),
    )

    # Mise à jour EcoWatt
    # - 17h00 quotidien (publication RTE)
    # - 12h15 vendredi (anticipation week-end)
    # - Fallback horaire si J+3 incomplet
    scheduler.add_job(
        rte_service.update_ecowatt_cache,
        trigger=CronTrigger(hour=17, minute=0),
    )
    scheduler.add_job(
        rte_service.update_ecowatt_cache,
        trigger=CronTrigger(day_of_week="fri", hour=12, minute=15),
    )

    # Calendrier EDF Zen Flex (services/edf_zen_flex.py)
    # - Toutes les 10 min : J et J+1, puis rattrapage de l'historique par lots de 30 jours
    asyncio.create_task(refresh_zen_flex_cache_task())

    # Nettoyage cache expiré
    scheduler.add_job(
        cleanup_expired_cache,
        trigger=IntervalTrigger(hours=6),
    )

    # Mise à jour offres tarifaires (scrapers)
    scheduler.add_job(
        scraper_service.update_all_offers,
        trigger=CronTrigger(hour=2, minute=0),  # 2h du matin
    )
```

---

## Variables d'environnement

```bash
# Mode serveur activé
SERVER_MODE=true

# Base de données
DATABASE_URL=postgresql+asyncpg://user:pass@postgres:5432/myelectricaldata

# Cache Valkey
REDIS_URL=redis://valkey:6379/0

# Credentials Enedis (requis)
ENEDIS_CLIENT_ID=your-client-id
ENEDIS_CLIENT_SECRET=your-client-secret
ENEDIS_ENVIRONMENT=production  # ou sandbox

# Credentials RTE (optionnel)
RTE_CLIENT_ID=your-rte-client-id
RTE_CLIENT_SECRET=your-rte-client-secret

# JWT
SECRET_KEY=your-jwt-secret-key
ACCESS_TOKEN_EXPIRE_DAYS=30

# Admin
ADMIN_EMAILS=admin@example.com,admin2@example.com

# URLs
FRONTEND_URL=https://myelectricaldata.fr
BACKEND_URL=https://api.myelectricaldata.fr
```

---

## Différences clés avec le mode client

| Aspect | Mode Serveur | Mode Client |
|--------|--------------|-------------|
| **Source données** | Enedis API direct | API MyElectricalData |
| **Authentification** | JWT + OAuth2 Enedis | Token API pré-configuré |
| **Stockage** | Cache Valkey (24h) | PostgreSQL (indéfini) |
| **Users** | Multi-utilisateurs | Mono-utilisateur |
| **Administration** | Complète (UI admin) | Aucune |
| **Rate limiting** | 5 req/s + quotas | Géré par API distante |
| **Exports** | Non | Home Assistant, MQTT, etc. |
| **Page d'accueil** | Landing page | Redirection /dashboard |
| **Simulateur** | Oui | Oui (calcul dans le navigateur, contribution sur la passerelle) |
| **FAQ** | Oui | Non |
