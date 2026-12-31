# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

MyElectricalData is a secure API gateway that enables French individuals to access their Linky electricity data through professional Enedis APIs. The system acts as an intermediary, handling OAuth2 consent, caching, and rate limiting.

**Architecture**: Monorepo with FastAPI backend (`apps/api/`) and React/Vite frontend (`apps/web/`)

## Modes d'exécution

**IMPORTANT : Ce projet supporte DEUX modes. Le mode Client est le défaut. Voir `.claude/rules/modes.md` pour les règles détaillées.**

| Mode        | Description                                                   | Docker Compose              | Ports     | Défaut |
| ----------- | ------------------------------------------------------------- | --------------------------- | --------- | ------ |
| **Client**  | Installation locale, mono-user, API MyElectricalData, exports | `docker-compose.yml`        | 8100/8181 | ✅     |
| **Serveur** | Gateway complet avec admin, multi-users, Enedis direct        | `docker-compose.server.yml` | 8000/8081 |        |

Les deux modes peuvent tourner en parallèle. Documentation mode client : `docs/local-client/`

Installation client recommandée : `docker-compose.client.yml`, une seule image `client` (nginx + API dans un conteneur, port 8100 seul, voir `apps/client/`). `docker-compose.yml` et `docker-compose.sqlite.yml` (deux conteneurs, API sur 8181) restent pour les installations existantes. Test de fumée : `scripts/smoke-client-image.sh`.

## Development Commands

### Root Makefile (Recommended)

```bash
# Development
make dev              # Start development with hot-reload watching
make up               # Start all services
make down             # Stop all services
make restart          # Restart all services

# Backend
make backend-logs     # Show backend logs
make backend-restart  # Restart backend only
make watch            # Start backend file watcher
make stop-watch       # Stop backend file watcher

# Database
make db-shell            # Access PostgreSQL shell
make db-backup           # Backup database
make migrate             # Apply all pending migrations
make migrate-downgrade   # Rollback last migration
make migrate-history     # Show migration history
make migrate-current     # Show current migration revision
make migrate-revision    # Generate a new migration (autogenerate)
make migrate-stamp       # Stamp database with current revision

# Maintenance
make logs             # Show all logs
make ps               # Show running containers
make clean            # Clean temporary files
make rebuild          # Rebuild all containers
make help             # Show all available commands
```

**Access Points (Client Mode - Default):**

- Frontend: <http://localhost:8100>
- Backend API: <http://localhost:8181>
- API Docs: <http://localhost:8181/docs>
- pgAdmin: <http://localhost:5051>

**Access Points (Server Mode):**

- Frontend: <http://localhost:8000>
- Backend API: <http://localhost:8081>
- API Docs: <http://localhost:8081/docs>
- pgAdmin: <http://localhost:5050>

### Docker (Manual Alternative)

```bash
# Start client mode services (default)
docker compose up -d

# View logs
docker compose logs -f backend-client
docker compose logs -f frontend-client

# Stop services
docker compose down

# Start server mode services
docker compose -f docker-compose.server.yml up -d
```

### Backend (apps/api/)

**Package Manager**: `uv` (Astral's fast Python package manager)

**Using Makefile** (from `apps/api/` directory):

```bash
make sync             # Install/sync dependencies (alias: make install)
make run              # Run development server
make test             # Run all tests with coverage
make test-unit        # Run unit tests only
make test-integration # Run integration tests only
make lint             # Run ruff + mypy
make format           # Format code with black + ruff --fix
make clean            # Clean cache files
```

**Manual Commands** (without Makefile):

```bash
# Install dependencies
uv sync

# Run locally (without Docker)
uv run uvicorn src.main:app --reload --host 0.0.0.0 --port 8000

# Run tests
uv run pytest
uv run pytest tests/test_specific.py  # Single file
uv run pytest tests/test_file.py::test_function  # Single test

# Linting
uv run ruff check src tests
uv run mypy src

# Formatting
uv run black src tests
uv run ruff check --fix src tests
```

**Database Migration (Alembic):**

```bash
# Auto-detect: SQLite (default) or PostgreSQL based on DATABASE_URL
# SQLite: sqlite+aiosqlite:///./data/myelectricaldata.db
# PostgreSQL: postgresql+asyncpg://user:pass@postgres:5432/db

# Apply all pending migrations (client mode - default)
docker compose exec backend-client alembic upgrade head

# Rollback last migration
docker compose exec backend-client alembic downgrade -1

# Show migration history
docker compose exec backend-client alembic history

# Generate a new migration (after modifying models)
docker compose exec backend-client alembic revision --autogenerate -m "Description"

# For existing databases, stamp with current revision
docker compose exec backend-client alembic stamp head

# Server mode migrations
docker compose -f docker-compose.server.yml exec backend alembic upgrade head

# Local development (from apps/api/)
cd apps/api
uv run alembic upgrade head
uv run alembic revision --autogenerate -m "Description"
```

**Client mode on SQLite (MED-65):** the local client runs on SQLite (`docker-compose.sqlite.yml`, recommended for new installs, or the client chart with `postgres.enabled=false`) or PostgreSQL; the server (gateway) stays on PostgreSQL. Rules:

- A fresh SQLite database is created from the models (`create_all`) then stamped at the Alembic head (`alembic/env.py`): the models must always describe the final schema.
- Every new migration must also run on SQLite (`render_as_batch=True`): no PostgreSQL-only DDL without a dialect guard.
- Upserts go through `services/upsert.py` (named constraint on PostgreSQL, columns plus the partial index `uq_<table>_daily` on SQLite); timezone-aware columns use `TZDateTime`.
- Parity tests: `tests/integration/test_client_sqlite.py` (set `TEST_POSTGRES_URL` to also run the PostgreSQL side, on a throwaway database).

### Frontend (apps/web/)

```bash
# Install dependencies
npm install

# Development server (standalone, without Docker)
npm run dev  # Runs on http://localhost:3000

# Build for production
npm run build

# Type checking
npm run build  # Includes tsc check

# Linting
npm run lint

# Tests
npm test                 # Run all tests
npm run test:ui          # Interactive UI
npm run test:coverage    # Generate coverage report
```

## Architecture & Key Concepts

### Authentication Flow

1. **User Signup** → Creates account with `client_id`/`client_secret` (OAuth2 Client Credentials)
2. **Login** → JWT token (30-day expiration) stored in localStorage
3. **Enedis Consent** → User authorizes at account level (not per-PDL)
4. **PDL Detection** → All user's PDLs automatically retrieved from Enedis after consent
5. **API Access** → Use `client_id`/`client_secret` for API calls

### Data Flow

```text
User → Frontend (React) → Backend (FastAPI) → Adapter → Enedis API
                              ↓
                          Cache (Valkey)
                              ↓
                          Database (SQLite/PostgreSQL)
```

### Backend Structure (`apps/api/src/`)

- **`adapters/`**: Enedis API wrapper with rate limiting (5 req/sec)
- **`routers/`**: FastAPI endpoints (accounts, pdl, enedis, admin, energy_offers)
- **`models/`**: SQLAlchemy models (User, PDL, Token, Role, EnergyProvider, EnergyOffer)
- **`middleware/`**: Auth verification, admin checks. Les gardes (`require_admin`, `require_admin_flag`, `require_permission`, `require_action`, `require_not_demo`) déclarent leur exigence dans `middleware/access.py` et tranchent par `can_access`, que `services/openapi_filter.py` rappelle pour filtrer la doc API : `/openapi.json`, `/docs` et `/redoc` ne montrent que les routes qui ne renverraient pas 403 à l'appelant (spec en `Cache-Control: private, no-store`, anonyme = jamais d'administration). Protéger une route par une de ces gardes en `Depends`, jamais par un test inline (`current_user.is_admin`, `role.name`…) : il ne serait pas caché de la doc (un test unitaire échoue sur toute route `/admin` sans exigence reconnue). Le filtre parcourt les routes par `documented_routes` (`fastapi.routing.iter_route_contexts`, dont le `dependant` combine les dépendances du routeur ; repli `app.routes` en 0.118) : l'image est installée sans `uv.lock`, FastAPI y est plus récent que celui du verrou, donc jouer ces tests sous les deux versions (`SERVER_MODE=true DEBUG=true SECRET_KEY=<aléatoire>`)
- **`services/`**: Cache (Valkey with Fernet encryption), email, rate limiter, **price scrapers**
- **`schemas/`**: Pydantic request/response validation
- **`config/`**: Settings with auto-detection of database type

### Frontend Structure (`apps/web/src/`)

- **`pages/`**: Route components (Dashboard, Consumption, Settings, etc.)
- **`components/`**: Reusable UI components (Layout, PDLCard, etc.)
- **`api/`**: Axios clients for backend endpoints
- **`stores/`**: Zustand state management (auth, theme)
- **`hooks/`**: Custom React hooks
- **`types/`**: TypeScript interfaces

### Cache Strategy

**Granular daily caching**: Each day is cached individually, not entire date ranges

- Cache key pattern: `consumption:daily:{pdl}:{date}`
- Reading several days: use `cached_days` (router) or `cache_service.get_many` (`MGET`, batches of 32), never a loop of `get` (MED-280). Requires a non-cluster Valkey
- Encryption: User's `client_secret` as key (GDPR compliance)
- TTL: 24 hours
- Rate limiting: 50 req/day uncached, 1000 req/day cached per user

**Offer list cache** (gateway): `GET /energy/offers` without `provider_id` is cached gzip-encoded in Valkey (300 s). Any new code that writes to `energy_offers` must call `invalidate_offers_cache()` right after its `commit()`, never before (`docs/server-mode/offers/README.md`).

### Database Models

Key relationships:

- **User** → has many PDLs (cascade delete)
- **User** → has many Tokens (cascade delete)
- **PDL** → has `usage_point_id` (14-digit Enedis identifier)
- **Token** → stores Enedis OAuth tokens (per PDL or global)
- **EnergyProvider** → has many EnergyOffers (with `scraper_urls` JSON field)
- **EnergyOffer** → belongs to EnergyProvider (with `is_active` flag)

### Energy Provider Scrapers

**Automatic price scraping system** for energy providers:

- **5 providers read from their public PDFs**: EDF, TotalEnergies, Mint Énergie, Alterna, ALPIQ (the others rely on contributions)
- **Dynamic URLs**: `scraper_urls` JSON field, editable via admin interface; NULL = the scraper's `DEFAULT_URLS`
- **Provider logos**: Via Clearbit Logo API (`https://logo.clearbit.com/{domain}`)
- **No hardcoded price**: an unexpected document is refused on its own, the others are read; what is missing is named in `unread`
- **Single download point** (`safe_download.py`): public IP required at every hop, internal addresses refused
- **Preview then apply**: the apply route only writes the previewed plan; new or missing offers need an explicit choice, an offer whose grid was not read is « non suivie » and cannot be closed (`offer_sync_plan.py`)
- **Admin interface**: `/admin/offers` with logo display, URL management, preview/apply actions

**Scraper types**:

- PDF parsing, line by line from the characters' position; no hardcoded price
- 902 offers read across 5 providers

See `docs/server-mode/features/energy-providers-scrapers.md` for detailed documentation.

## Design System

**Regles critiques** : `.claude/rules/design.md` (injecte automatiquement pour `apps/web/**`)

**Documentation complete** : `docs/specs/design/`

**Pour toute modification UI** : Utiliser l'agent `frontend-specialist`

**Verification** : `/check_design` ou `docs/specs/design/checklist.md`

## Agent System

Project uses specialized Claude Code agents defined in `.claude/agents/`:

- **`frontend-specialist.md`**: React/TypeScript, must check `@docs/design` before UI work
- **`backend-specialist.md`**: Python/FastAPI, must follow API design rules
- **`enedis-specialist.md`**: Expert API Enedis Data Connect, must check `@docs/external-apis/enedis-api` before any Enedis integration
- **`devops-specialist.md`**: Kubernetes/Helm for deployment

When agents generate code:

- **Frontend**: Must pass `npm run lint` (ESLint + TypeScript)
- **Backend**: Must follow PEP 8, include type hints

## Testing Strategy

**Coverage Targets** (from `docs/features-spec/rules/testing.md`):

- Backend business logic: ≥80%
- API endpoints: ≥75%
- Frontend components: ≥65%
- E2E critical flows: Mandatory (signup → consent → API keys)

**Backend Tests**:

- Mock Enedis API calls except for contract tests
- Validate request/response schemas match `docs/features-spec/rules/api-design.json`
- Test cache hit/miss, encryption, quota enforcement
- Test cascade delete (account → PDLs, tokens, cache)

**Frontend Tests**:

- User interactions (forms, consent flow, CRUD PDL)
- Loading/error states on all views
- Dark mode persistence and contrast
- Responsive snapshots at key breakpoints

## Environment Configuration

**Backend** (`.env.api`):

```bash
DATABASE_URL=sqlite+aiosqlite:///./data/myelectricaldata.db  # or postgresql+asyncpg://...
REDIS_URL=redis://redis:6379/0
ENEDIS_CLIENT_ID=your-client-id
ENEDIS_CLIENT_SECRET=your-secret
ENEDIS_ENVIRONMENT=sandbox  # or production
SECRET_KEY=your-jwt-secret
ADMIN_EMAILS=admin@example.com  # Comma-separated
```

**Frontend** (`.env`):

```bash
VITE_API_BASE_URL=/api  # In Docker, or http://localhost:8081 for local
```

## Common Workflows

### Adding a New API Endpoint

1. Define Pydantic schemas in `apps/api/src/schemas/`
2. Create/extend router in `apps/api/src/routers/`
3. Add business logic in services if needed
4. Update OpenAPI schema reference if applicable
5. Write integration tests
6. Update frontend TypeScript types in `apps/web/src/types/api.ts`
7. Create API client method in `apps/web/src/api/`

### Adding a New Page

1. Create component in `apps/web/src/pages/`
2. Follow design checklist: `docs/specs/design/checklist.md`
3. Add route in `apps/web/src/App.tsx`
4. Add navigation link in `apps/web/src/components/Layout.tsx` if needed
5. Ensure `pt-6` on root container and H1 icon pattern
6. Implement dark mode variants

### Creating Demo Account

```bash
# Server mode only (demo accounts are for the gateway)
docker compose -f docker-compose.server.yml exec backend python scripts/generate_demo_account.py
# Creates: demo@myelectricaldata.fr / demo, with 3 PDLs
# Measures are generated on the fly by src/adapters/demo_adapter.py (Wh, W, VA)
```

See `docs/server-mode/demo/` for detailed implementation guide.

## Production Deployment

- Uses Caddy reverse proxy (automatic HTTPS)
- Frontend served as static files from Nginx
- Backend runs with Uvicorn
- PostgreSQL recommended over SQLite
- Valkey required for caching

Deployment docs:
- Server mode: `docs/server-mode/installation/docker.md`
- Client mode: `docs/local-client/installation/docker.md`

## Documentation Structure

All docs now in `docs/`:

- `docs/local-client/`: Client mode documentation (installation, integrations, exports)
- `docs/server-mode/`: Server mode documentation (installation, administration, architecture, features)
- `docs/specs/pages/`: Page-specific guides for Claude (UI implementation guidelines)
- `docs/features-spec/`: Common features specifications (cache, database)
- `docs/specs/design/`: UI design system with component guidelines
- `docs/server-mode/demo/`: Demo account implementation
- `docs/external-apis/`: External APIs documentation (Enedis, RTE)

## Security Considerations

- User data isolation: Every endpoint verifies PDL ownership
- Cache encryption: Fernet with user's `client_secret`
- OAuth tokens: Automatic refresh before expiration
- Cascade delete: Account deletion purges all user data
- Rate limiting: Adapter-level (5 req/s) + user quotas

See `apps/api/SECURITY.md` for detailed security model.

CI : Trivy scanne dépendances, secrets, chart Helm et images (`.github/workflows/security.yml`, job `scan-image` de `release.yml`), en rapport seul (onglet Security, SARIF). Réglages : `trivy.yaml`, `.trivyignore`. Voir `docs/server-mode/administration/security-ci.md`.

## Key Files to Reference

- `docs/features-spec/rules/api-design.json`: API response format standard
- `docs/features-spec/rules/testing.md`: Testing requirements
- `docs/specs/design/checklist.md`: UI compliance checklist
- `.claude/agents/*.md`: Agent-specific instructions
- `.claude/rules/modes.md`: Règles pour les modes serveur/client
- `docs/local-client/`: Documentation complète du mode client
