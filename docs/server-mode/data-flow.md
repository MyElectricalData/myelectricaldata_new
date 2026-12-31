---
sidebar_position: 6
---

# Flux de Données

## Vue d'ensemble

```
Frontend (React)
    ↓
API Gateway (FastAPI)
    ├─→ User Authentication
    │   ├─ POST /accounts/signup
    │   ├─ POST /accounts/login
    │   └─ POST /accounts/token
    │
    ├─→ PDL Management
    │   ├─ GET /pdl/
    │   ├─ POST /pdl/
    │   └─ DELETE /pdl/{id}
    │
    ├─→ Consumption/Production Data
    │   ├─ GET /enedis/consumption/daily/{pdl}
    │   ├─ GET /enedis/consumption/detail/{pdl}
    │   ├─ GET /enedis/production/daily/{pdl}
    │   └─ GET /enedis/production/detail/{pdl}
    │
    └─→ Contract Info
        ├─ GET /enedis/contract/{pdl}
        ├─ GET /enedis/address/{pdl}
        ├─ GET /enedis/customer/{pdl}
        └─ GET /enedis/contact/{pdl}

Database (PostgreSQL)
├─ Users (with client_id, client_secret)
├─ PDLs (Points de Livraison)
├─ Tokens (Enedis OAuth tokens)
├─ Roles & Permissions
└─ Email/Password Reset Tokens

Cache Layer (Redis)
├─ consumption:daily:{pdl}:{date}
├─ consumption:reading_type:{pdl}
├─ rate_limit:{user_id}:cached:{date}
├─ rate_limit:{user_id}:no_cache:{date}
└─ rate_limit_warned:{user_id}:{cached|no_cache}:{date}   (first refusal of the day logged once)

Enedis API (Sandbox/Production)
├─ OAuth2 endpoints
├─ Daily/Detail consumption data
├─ Production data
├─ Contract/Address/Customer/Contact info
└─ Usage points list
```

---

## Database Schema (Simplified)

```
users
├─ id (UUID)
├─ email (unique)
├─ hashed_password
├─ client_id (unique)
├─ client_secret
├─ email_verified (bool)
├─ debug_mode (bool)
├─ is_active (bool)
├─ role_id (FK → roles)
└─ created_at, updated_at

pdls
├─ id (UUID)
├─ usage_point_id (14 digits, indexed)
├─ user_id (FK → users)
├─ name (optional)
├─ has_consumption (bool)
├─ has_production (bool)
├─ subscribed_power (int)
├─ activation_date
├─ oldest_available_data_date
└─ display_order

tokens
├─ id (UUID)
├─ user_id (FK → users, nullable for global)
├─ usage_point_id (indexed)
├─ access_token
├─ refresh_token
├─ token_type
├─ expires_at
└─ scope

roles
├─ id (UUID)
├─ name (unique)
├─ display_name
└─ permissions (list)
```

---

## Authentication Flow

```
1. SIGNUP
   POST /accounts/signup
   ├─ Input: email, password, optional captcha_token
   ├─ Create User with hashed password
   ├─ Generate unique client_id, client_secret
   ├─ Return client_id, client_secret (for API)
   └─ Send verification email (if required)

2. LOGIN
   POST /accounts/login
   ├─ Input: email, password
   ├─ Verify password (bcrypt)
   ├─ Create JWT token (exp: 30 days)
   └─ Return access_token

3. TOKEN (OAuth2 Client Credentials)
   POST /accounts/token
   ├─ Input: client_id, client_secret (form or Basic Auth)
   ├─ Create JWT token (exp: 30 days)
   └─ Return access_token, token_type="bearer"

4. API CALLS
   GET /pdl/ (with Bearer token)
   ├─ Authorization: Bearer {jwt_token}
   ├─ Or: Authorization: Bearer {client_secret}
   └─ Middleware decodes token → extracts user.id
```

---

## Enedis API Integration

```
GLOBAL CLIENT CREDENTIALS FLOW
1. Get global token (machine-to-machine)
   POST {ENEDIS_BASE_URL}/oauth2/v3/token
   ├─ client_id, client_secret (from config)
   ├─ grant_type: "client_credentials"
   └─ Returns: access_token, expires_in

2. Use token for all API calls (Data Connect 2026, ENEDIS_API_MODE=auto|new|legacy)
   GET {ENEDIS_BASE_URL}/mesure_synchrone_auto/v2/consommation_quotidienne
   ├─ Query: pointId, dateDebut, dateFin (fin exclue)
   ├─ Header: Authorization: Bearer {access_token}
   └─ Returns: {idPrm, periode, grandeur: [{grandeurMetier, unite, points: [{v, d, p}]}]}
   Mode auto : repli sur la v5 (metering_data_*) sur une erreur 5xx ou réseau seulement,
   réponse convertie au format 2026 (adapters/enedis_format.py). Pas de repli sur 401,
   403, 404 ni 429 : la v5 partage le client_id et le quota, la rejouer doublerait les
   appels refusés (MED-115).
   Batch /consumption/detail/batch et /production/detail/batch : le premier refus 401,
   403 ou 429 arrête la boucle (ni compteur d'échec ni plage blacklistée). Réponse
   PARTIAL_DATA avec les jours déjà en cache, sinon ENEDIS_RATE_LIMITED (429) ou
   ENEDIS_ACCESS_DENIED (401/403).
   Routes quotidiennes (/consumption/daily, /production/daily, /power) et /consumption|production/detail :
   les trous de cache sont regroupés en UNE plage par appel (365 jours au plus, sans franchir un jour
   refusé en 400) au lieu d'un appel par trou ; un 400 sur une plage regroupée la scinde en trous
   séparés, un 5xx non. Le premier refus 401, 403 ou 429 arrête aussi ces routes (MED-131).

RATE LIMITING
├─ 5 calls per 1.25 s (ENEDIS_RATE_LIMIT / ENEDIS_RATE_WINDOW), ONE shared token bucket in Valkey for all pods (MED-174)
├─ queue of that 5/s bounded (ENEDIS_QUEUE_MAX_WAIT 5 s, request budget 6 s): beyond, immediate ENEDIS_RATE_LIMITED
│  (reason queue_full, retry_at spread by jitter), no hourly quota consumed (MED-176)
├─ 1000 requests/hour per Enedis API, shared via Valkey (ENEDIS_HOURLY_LIMIT, MED-131)
├─ last 3 days (J-3 to J-1) first (MED-190): history calls are refused (history_budget) once the hour reaches
│  1000 - ENEDIS_RECENT_HOURLY_RESERVE (default 300, 500 in production since MED-217); recent calls may use the whole hour
├─ no history at all during UTC peak hours (MED-228, ENEDIS_PEAK_HOURS_UTC, default 4-8): the morning client
│  syncs get the whole hourly cap, history is refused until the end of the window (load_curve_budget for load
│  curves, understood by clients since 2.17; history_budget for daily and max power)
├─ history load curves capped to 30 % of that hour (ENEDIS_LOAD_CURVE_HOURLY_SHARE), recent ones are not counted there
├─ 50 requests/day uncached per user
├─ 1000 requests/day with cache per user
└─ Admin users: unlimited
```

---

## Data Caching Strategy

```
PERIOD: end is EXCLUDED, like Enedis dateFin
   [start, end[ ; end is capped to today (Paris), so end=today serves up to J-1
   (the web front keeps inclusive dates in its UI and sends end + 1 day)

USE_CACHE: true by default on every Enedis route (MED-43). A caller that sends nothing
   (self-hosted container <= 2.1.x, third-party script) goes through the cache and the
   with-cache quota (1000/day) ; use_cache=false fetches fresh data from Enedis and
   counts against the no-cache quota (50/day). The first refused call of the day logs
   one WARNING "[RATE LIMIT] Quota journalier ... atteint" per user and quota type.
   Containers >= 2.2.0 send use_cache on measure routes only : their contract and
   address calls are now served from the gateway cache (up to 24 hours old).

GRANULAR DAILY CACHING
1. User requests: GET /consumption/daily/12345678901234?start=2024-01-01&end=2025-01-01&use_cache=true

2. Check cache day-by-day:
   for each date in [start, end[:
       if cached_data[date] exists:
           add to results
       else:
           add to missing_dates

3. If missing_dates:
       group consecutive dates into ranges [first, last + 1[
       fetch each range from Enedis (dateFin excluded)
       cache each date individually
       cache_key = f"consumption:daily:{pdl}:{date}"

4. Return combined cached + fresh data

   With use_cache=true (MED-191) this route shares the per-day logic of /power below (empty
   marker, Enedis 404, refused ranges, unit in consumption:reading_type:{pdl}) ; J-1 and J-2
   keep the default 24 hours (no 3 hours : it would only add Enedis calls at the morning peak).
   use_cache=false and the demo account (secret = encryption key) keep the previous behaviour.

MAX POWER (/power), same per-day logic:
   cache_key = f"consumption:max_power:{pdl}:{date}"
   J-1 and J-2 cached 3 hours (Enedis may still correct them), older days 24 hours
   a recent day without a point (not yet published) is never cached ;
   an older day without a point (meter off) is cached as an empty marker for 7 days
   (EMPTY_DAY_TTL_SECONDS), so that a hole in the Enedis data is asked once a week, not at every sync
   unit cached in consumption:max_power_unit:{pdl}

PRODUCTION (/production/daily, /production/detail), same per-day logic as /power:
   daily:  cache_key = f"production:daily:{pdl}:{date}", unit in production:reading_type:{pdl}
   detail: cache_key = f"production:detail:daily:{pdl}:{date}", shared with /production/detail/batch
           = {readings, expected_count, interval_length, count}
           a day is served from cache at 90 % of expected_count, or as-is when older than J-2
           (same rule and empty marker honoured by the batch) ; a recent incomplete day is
           refetched, and served as cached if Enedis fails
   J-1 and J-2 cached 3 hours, older days 24 hours, recent missing day never cached,
   older missing day cached as an empty marker for 7 days
   an Enedis 404 on /consumption/daily, /power and /production/daily (cache on) is read as a
   range without any measure (issue #253, Enedis answers 404 "La sous-ressource demandée n
   existe pas" for a hole of several days) : a success with no point and no error, log INFO
   "[NO DATA]" instead of ENEDIS_ERROR, and the missing days older than J-2 are marked as
   empty for 7 days. A recent day (J-1, J-2) is never marked. Caveat : a systemic 404 (resource
   renamed or removed by Enedis) would also be remembered empty for 7 days without any error ;
   the safety net is the 404 per hour counters of the [ENEDIS STATS] log
   an Enedis business error returned as a dict (ADAM-ERR0123, before meter activation)
   is an error for the whole range : its days are never marked empty, but the exact
   range is remembered 24 hours ({prefix}:{pdl}:error:{start}:{end}) so that a client
   resyncing the same windows does not call Enedis each time
   an HTTP 400 refusal of a range (load curve without history, history limit) is never
   remembered when the range ends on J-1 or J-2 (v5 refuses an end date that is not
   before the current date, which changes at midnight). For an older range refused
   because the period is unavailable (ADAM-ERR0191 no subscribed service for the period,
   ADAM-DC-0016 start before the history limit) and spanning several days, its last day
   is requested alone (a single-day range is marked without probe) : refused too, every day of the range is
   marked refused for 7 days ({prefix}:{pdl}:rejected:{date}), so that the sliding
   windows of a local client (recomputed from J-731 each day) are served without
   calling Enedis ; accepted (range across the meter activation), another error, or
   another 400 code (ADAM-ERR0061 unauthorized requester, fixed by a new consent), only
   the exact range is remembered 24 hours, so that no valid day is hidden.
   403, 429 and server errors are never remembered ; a 404 is never remembered on /production/detail,
   nor for J-1 and J-2 (not yet published) on the other routes (see the 404 rule above)

CONSUMPTION DETAIL (/consumption/detail), per-day cache shared with /consumption/detail/batch:
   cache_key = f"consumption:detail:daily:{pdl}:{date}"
           = {readings, expected_count, interval_length, count}
   expected_count follows the meter step (PT10M 144, PT15M 96, PT30M 48), same 90 %
   rule as production detail ; a recent incomplete day is refetched whole (never merged
   with its cached part, no duplicates) and served as cached if Enedis fails
   J-1 and J-2 cached 3 hours, older days 24 hours
   Enedis business errors and HTTP 400 refusals (ADAM-ERR0123, ADAM-ERR0191, ADAM-DC-0016) follow
   the production rules above : returned to the client as ENEDIS_ERROR with the Enedis code in
   the message (a local client recognises ADAM-ERR0191 there), range remembered 24 hours
   or refused days 7 days, nothing read or written with use_cache=false

CACHE TTL: 86400 seconds (24 hours)
ENCRYPTION: user.client_secret
```

---

## Demo Account Implementation

```
DEMO ACCOUNT
├─ Email: demo@myelectricaldata.fr
├─ Password: demo
├─ email_verified: True (skip verification)
├─ debug_mode: True (verbose logging)
└─ client_id/secret: Generated

DEMO PDLs (3)
├─ 04004253849200  Résidence principale            6 kVA  consumption
├─ 04004253849201  Maison avec panneaux solaires   9 kVA  consumption + production
└─ 04004253849202  Résidence secondaire            3 kVA  consumption (seasonal)
```

For this account, `apps/api/src/adapters/demo_adapter.py` replaces the Enedis
adapter. No Enedis call is made.

**Measures** are generated on each call, not read from the demo cache. A given
PDL and day always give the same values, across restarts. Units are those of
Enedis, in integer values:

| Measure | Unit | Step |
|---------|------|------|
| Daily consumption and production | `Wh` | `P1D` |
| Load curve (mean power of the slot) | `W` | `PT30M` |
| Max power | `VA` | one point per day |

Timestamps are Paris local time without offset (`2026-07-15 18:00:00`), at the
start of the slot. A day has 48 slots, 46 or 50 when the clocks change.

The API keeps its usual cache for the demo account too; `use_cache=false`
bypasses it.

**Contract and address** are read from Redis (`demo:contract:{pdl}`,
`demo:address:{pdl}`), with default values when the cache is empty.

The generation script also writes `demo:consumption:daily:{pdl}` and
`demo:production:daily:{pdl}`: the adapter does not read them.

---

## File Structure

```
apps/api/
├─ src/
│  ├─ models/
│  │  ├─ user.py         <- User model
│  │  ├─ pdl.py          <- PDL (meter) model
│  │  ├─ token.py        <- Enedis token storage
│  │  ├─ database.py     <- DB connection setup
│  │  └─ ...
│  │
│  ├─ routers/
│  │  ├─ accounts.py     <- Signup, Login, Token
│  │  ├─ pdl.py          <- PDL CRUD operations
│  │  ├─ enedis.py       <- Consumption/Production data
│  │  ├─ admin.py        <- User management
│  │  └─ ...
│  │
│  ├─ adapters/
│  │  └─ enedis.py       <- Enedis API wrapper
│  │
│  ├─ middleware/
│  │  ├─ auth.py         <- Authentication
│  │  └─ admin.py        <- Admin checks
│  │
│  ├─ services/
│  │  ├─ cache.py        <- Redis caching
│  │  ├─ email.py        <- Email sending
│  │  ├─ rate_limiter.py <- Rate limiting
│  │  └─ ...
│  │
│  ├─ utils/
│  │  └─ auth.py         <- Password hashing, JWT
│  │
│  ├─ schemas/
│  │  ├─ requests.py     <- Input validation
│  │  └─ responses.py    <- Response models
│  │
│  └─ main.py            <- FastAPI app setup
│
├─ scripts/
│  ├─ seed_edf_offers.py
│  ├─ import_github_offers.py
│  └─ generate_demo_account.py
│
├─ migrations/           <- Alembic DB migrations
└─ tests/
```

---

## Key Utilities

```python
# Password hashing (bcrypt)
get_password_hash(password: str) -> str
verify_password(plain: str, hashed: str) -> bool

# JWT tokens
create_access_token(data: dict) -> str
decode_access_token(token: str) -> dict

# Client credentials
generate_client_id() -> str        # "cli_xxx..."
generate_client_secret() -> str    # Random 64-char string

# Rate limiting
async rate_limiter.increment_and_check(user_id, use_cache) -> (bool, int, int)

# Caching
async cache_service.get(key, encryption_key) -> value
async cache_service.set(key, value, encryption_key) -> None
async cache_service.delete(key) -> None
```

---

## Environment Variables (Key)

```
DATABASE_URL=postgresql+asyncpg://myelectricaldata:<password>@<host>:5432/myelectricaldata
REDIS_URL=redis://localhost:6379/0
CACHE_TTL_SECONDS=86400

ENEDIS_ENVIRONMENT=sandbox|production
ENEDIS_CLIENT_ID=<your-client-id>
ENEDIS_CLIENT_SECRET=<your-secret>
ENEDIS_REDIRECT_URI=http://localhost:3000/oauth/callback
ENEDIS_API_MODE=auto|new|legacy          (Data Connect 2026, défaut auto)
ENEDIS_AUTHORIZE_VERSION=v1|v2           (page de consentement, défaut v1)
ENEDIS_AUTHORIZE_URL=<url>               (surcharge, optionnelle)

SECRET_KEY=<jwt-signing-key>
ACCESS_TOKEN_EXPIRE_MINUTES=43200 (30 days)

FRONTEND_URL=http://localhost:3000
BACKEND_URL=http://localhost:8000

DEBUG=true|false
DEBUG_SQL=true|false

REQUIRE_EMAIL_VERIFICATION=true|false
REQUIRE_CAPTCHA=true|false

ADMIN_EMAILS=admin@example.com,admin2@example.com
```

---

## Testing the Demo Account

```bash
# 1. Create demo account (PostgreSQL and Valkey must be running)
cd apps/api
PYTHONPATH=. python scripts/generate_demo_account.py

# Output (excerpt):
# ✅ User created:
#    Email: demo@myelectricaldata.fr
#    Client ID: cli_abc123...
#    Client Secret: def456...

# 2. Get access token
curl -X POST http://localhost:8000/api/accounts/token \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "grant_type=client_credentials&client_id=cli_abc123...&client_secret=def456..."

# Response:
# {"access_token": "eyJ...", "token_type": "bearer"}

# 3. List PDLs
curl http://localhost:8000/api/pdl/ \
  -H "Authorization: Bearer eyJ..."

# Response:
# {
#   "success": true,
#   "data": [
#     {"usage_point_id": "04004253849200", "name": "Résidence principale", ...},
#     {"usage_point_id": "04004253849201", "name": "Maison avec panneaux solaires", ...},
#     {"usage_point_id": "04004253849202", "name": "Résidence secondaire", ...}
#   ]
# }

# 4. Get daily consumption (end date excluded, values in Wh)
curl "http://localhost:8000/api/enedis/consumption/daily/04004253849200?start=2026-01-01&end=2026-01-03" \
  -H "Authorization: Bearer eyJ..." -H "X-MED-Format: 2026"

# Response:
# {
#   "success": true,
#   "data": {
#     "idPrm": "04004253849200",
#     "periode": {"dateDebut": "2026-01-01", "dateFin": "2026-01-03"},
#     "grandeur": [
#       {
#         "grandeurMetier": "CONS",
#         "grandeurPhysique": "EA",
#         "unite": "Wh",
#         "points": [{"v": "26429", "d": "2026-01-01"}, {"v": "27178", "d": "2026-01-02"}]
#       }
#     ],
#     "pas": "P1D"
#   }
# }
```

