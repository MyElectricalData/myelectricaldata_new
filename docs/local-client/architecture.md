# Architecture Mode Client

## Vue d'ensemble

Le mode client adopte une architecture simplifiée par rapport au mode serveur, avec un focus sur le stockage local et les exports.

```
┌───────────────────────────────────────────────────────────────────────────────┐
│                           MODE CLIENT - ARCHITECTURE                          │
├───────────────────────────────────────────────────────────────────────────────┤
│                                                                               │
│                        ┌─────────────────────────┐                            │
│                        │      FRONTEND           │                            │
│                        │   React / Vite          │                            │
│                        │   :8100 (dev)           │                            │
│                        └───────────┬─────────────┘                            │
│                                    │                                          │
│                                    ▼                                          │
│                        ┌─────────────────────────┐                            │
│                        │      BACKEND            │                            │
│                        │   FastAPI               │                            │
│                        │   :8181                 │                            │
│                        └───────────┬─────────────┘                            │
│                                    │                                          │
│              ┌─────────────────────┼─────────────────────┐                    │
│              │                     │                     │                    │
│              ▼                     ▼                     ▼                    │
│   ┌─────────────────┐   ┌─────────────────┐   ┌─────────────────┐             │
│   │ API Adapter     │   │ SQLite / PG     │   │ Exporter        │             │
│   │ v2.myelectrical │   │ (stockage local)│   │ Service         │             │
│   │ data.fr         │   │ :5433           │   │                 │             │
│   └────────┬────────┘   └────────┬────────┘   └────────┬────────┘             │
│            │                     │                     │                      │
│            │                     │         ┌───────────┴───────────┐          │
│            │                     │         │           │           │          │
│            ▼                     │         ▼           ▼           ▼          │
│   ┌─────────────────┐            │  ┌──────────┐ ┌──────────┐ ┌──────────┐    │
│   │ API Gateway     │            │  │ Home     │ │ MQTT     │ │ Victoria │    │
│   │ MyElectricalData│            │  │ Assistant│ │ Broker   │ │ Metrics  │    │
│   │ (distant)       │            │  └──────────┘ └──────────┘ └──────────┘    │
│   └─────────────────┘            │                                            │
│                                  │                       ┌──────────┐         │
│                                  │                       │ Jeedom   │         │
│                                  │                       └──────────┘         │
│                                  │                                            │
│   Scheduler (APScheduler)        │                                            │
│   ━━━━━━━━━━━━━━━━━━━━━━━        │                                            │
│   • Sync quotidien des données   │                                            │
│   • Export automatique           │                                            │
│   • Nettoyage cache              │                                            │
│                                  │                                            │
└──────────────────────────────────┴────────────────────────────────────────────┘
```

---

## Composants

### Frontend (React/Vite)

Mode client spécifique :

- **Pas de page d'accueil** : Redirection directe vers `/dashboard`
- **Pas de routes admin** : Supprimées du routeur
- **Pas d'authentification locale** : Utilise le token API stocké
- **Nouvelle page `/export`** : Configuration des destinations d'export

```typescript
// Routes mode client
const routes = [
  { path: '/', redirect: '/dashboard' },
  { path: '/dashboard', component: Dashboard },
  { path: '/consumption', component: ConsumptionKwh },
  { path: '/consumption/euro', component: ConsumptionEuro },
  { path: '/production', component: Production },
  { path: '/bilan', component: Bilan },
  { path: '/contribute', component: Contribute },
  { path: '/tempo', component: Tempo },
  { path: '/ecowatt', component: Ecowatt },
  { path: '/export', component: Export },  // Nouveau
];
```

### Backend (FastAPI)

#### Structure des routers

```python
# Mode client - routers inclus
from routers import (
    pdl,           # Lecture PDL via API distante
    consumption,   # Sync + lecture données locales
    production,    # Sync + lecture données locales
    tempo,         # Sync + lecture données locales
    ecowatt,       # Sync + lecture données locales
    contribute,    # Envoi contributions vers API distante
    export,        # Configuration et exécution exports
    sync,          # Synchronisation manuelle
)

# Mode client - routers EXCLUS
# - accounts (pas de gestion users locale)
# - admin (pas d'administration)
# - enedis (pas d'accès direct Enedis)
```

#### API Adapter

Nouveau service pour communiquer avec l'API MyElectricalData :

```python
# apps/api/src/adapters/myelectricaldata.py

class MyElectricalDataAdapter:
    """Client pour l'API MyElectricalData v2"""

    BASE_URL = "https://www.v2.myelectricaldata.fr/api"

    async def get_pdls(self) -> list[PDL]:
        """Récupère les PDL autorisés pour ce client"""

    async def get_consumption_daily(
        self, pdl: str, start: date, end: date
    ) -> list[ConsumptionReading]:
        """Récupère la consommation journalière"""

    async def get_production_daily(
        self, pdl: str, start: date, end: date
    ) -> list[ProductionReading]:
        """Récupère la production journalière"""

    async def get_tempo(self, start: date, end: date) -> list[TempoDay]:
        """Récupère le calendrier Tempo"""

    async def get_ecowatt(self, start: date, end: date) -> list[EcowattSignal]:
        """Récupère les signaux EcoWatt"""

    async def post_contribution(self, contribution: Contribution) -> bool:
        """Envoie une contribution"""
```

### Conteneurs

Avec Docker Compose, le client tourne au choix :

- **en un conteneur** (`docker-compose.client.yml`, image `client`, recommandé) : tini (PID 1) lance
  un superviseur qui démarre l'API (migrations Alembic puis uvicorn sur `127.0.0.1:8000`, jamais
  exposé) et nginx sur le port 80. nginx sert le front et transmet `/api` tel quel à l'API (qui a
  `root_path="/api"`), sans mise en tampon pour l'export en SSE. Si l'un des deux processus
  s'arrête, le superviseur arrête l'autre et le conteneur sort en erreur : Docker le relance
  (`restart: unless-stopped`) au lieu de laisser nginx répondre 502. Le `HEALTHCHECK` de l'image
  interroge nginx puis `/ping` de l'API sur la boucle locale (pas `/api/ping` : avec `ALLOWED_HOSTS`
  renseigné, la sonde, qui se présente en `127.0.0.1`, serait refusée) ;
- **en deux conteneurs** (`docker-compose.sqlite.yml`, `docker-compose.yml`, images `frontend` et
  `backend`) : le nginx du frontend transmet `/api` au service `backend` (`API_PROXY_URL`).

Les deux images nginx partagent `apps/web/runtime-config.sh`, qui écrit `env.js` et le proxy `/api`
au démarrage, ainsi que `apps/web/nginx.conf` : les fichiers hachés de `/assets/` sont servis avec
`Cache-Control: public, max-age=31536000, immutable` (et leur version `.gz` précompilée quand
l'image la contient, ce qui est le cas de l'image `frontend` seulement), tandis que `index.html`, `env.js` et
les routes du front restent en `no-cache` pour qu'une mise à jour soit vue au chargement suivant.
nginx n'ajoute aucun `Cache-Control` aux réponses de `/api`. Le chart Helm garde deux pods (`frontend`, `backend`), l'ingress routant `/api`.

### Base de données locale

Le client tourne sur **SQLite** (un fichier, `docker-compose.client.yml`, `docker-compose.sqlite.yml` ou chart sans PostgreSQL) ou
sur **PostgreSQL** ; la passerelle (mode serveur) reste sur PostgreSQL. Le même code sert les deux
bases :

- **schéma** : en SQLite, le premier `alembic upgrade head` crée le schéma depuis les modèles puis
  pose la tête Alembic ; les révisions suivantes s'appliquent en mode batch (`render_as_batch`).
  Toute nouvelle migration doit donc passer sur les deux bases ;
- **upserts** (`services/upsert.py`) : contrainte nommée en PostgreSQL ; colonnes en SQLite, avec un
  index unique partiel `WHERE interval_start IS NULL` pour les lignes quotidiennes, à la place de
  `NULLS NOT DISTINCT` ;
- **PostgreSQL antérieur à 15** (MED-103, issue #201) : `NULLS NOT DISTINCT` n'existe pas, la contrainte
  `uq_<table>` reste un `UNIQUE` simple et ne bloque pas les lignes quotidiennes (`interval_start` NULL).
  Deux synchronisations simultanées doublaient alors les journées, d'où des consommations annuelles x2.
  La migration `b8d1f3a5c7e9` purge ces doublons (garde la ligne la plus récente) puis pose l'index unique
  partiel `uq_<table>_daily`, comme en SQLite ; elle ne fait rien sous PostgreSQL 15+. Sans cible
  d'upsert, la synchronisation remplace les journées sous un verrou transactionnel par table
  (`pg_advisory_xact_lock`). En lecture, `_get_energy_data` ne rend qu'une ligne par `(date, interval_start)`,
  la plus récente, ce qui protège aussi une base non encore migrée ;
- **heure répétée du passage à l'heure d'hiver** (limite connue, MED-268, non corrigée) : la clé unique des
  courbes porte `interval_start` en `HH:MM` (`String(5)`). Le dernier dimanche d'octobre, Enedis rend 02:00 et
  02:30 deux fois (été puis hiver) ; à la synchronisation, l'upsert fusionne les deux occurrences en une ligne.
  Les exports Home Assistant, MQTT et VictoriaMetrics/InfluxDB perdent donc une demi-heure par horodatage
  répété, soit l'énergie de ces demi-heures (1,7 kWh au plus mesuré le 26/10/2025 sur deux PDL, davantage
  sous une plus forte puissance), et l'interface du client, qui lit la base locale, voit 48 points
  ce jour-là (au pas de 30 min). Le front de la passerelle (mode serveur), lui, garde les 50 points. Corriger
  exigerait une migration de la clé unique sur les deux bases : jugé disproportionné (P3) ;
- **dates** : le type `TZDateTime` rend en SQLite des dates avec fuseau (UTC), comme PostgreSQL ;
- **connexion** (`config/sqlite.py`) : journal WAL, `busy_timeout` de 30 s, clés étrangères actives.

#### Schéma mode client

```sql
-- Configuration locale
CREATE TABLE config (
    key VARCHAR(255) PRIMARY KEY,
    value JSONB NOT NULL,
    updated_at TIMESTAMP DEFAULT NOW()
);

-- Données de consommation (stockage indéfini)
CREATE TABLE consumption_daily (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    usage_point_id VARCHAR(14) NOT NULL,
    date DATE NOT NULL,
    value_wh INTEGER NOT NULL,
    quality VARCHAR(20),
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(usage_point_id, date)
);

-- Données de production (stockage indéfini)
CREATE TABLE production_daily (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    usage_point_id VARCHAR(14) NOT NULL,
    date DATE NOT NULL,
    value_wh INTEGER NOT NULL,
    quality VARCHAR(20),
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(usage_point_id, date)
);

-- Calendrier Tempo
CREATE TABLE tempo_calendar (
    date DATE PRIMARY KEY,
    color VARCHAR(10) NOT NULL,  -- BLEU, BLANC, ROUGE
    created_at TIMESTAMP DEFAULT NOW()
);

-- Signaux EcoWatt
CREATE TABLE ecowatt_signals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    date DATE NOT NULL,
    hour INTEGER NOT NULL,  -- 0-23
    level INTEGER NOT NULL,  -- 1, 2, 3
    message TEXT,
    created_at TIMESTAMP DEFAULT NOW(),
    UNIQUE(date, hour)
);

-- Configuration exports
CREATE TABLE export_configs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    type VARCHAR(50) NOT NULL,  -- home_assistant, mqtt, victoriametrics, jeedom
    enabled BOOLEAN DEFAULT false,
    config JSONB NOT NULL,
    last_export_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- Historique exports
CREATE TABLE export_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    export_config_id UUID REFERENCES export_configs(id),
    status VARCHAR(20) NOT NULL,  -- success, error
    records_exported INTEGER,
    error_message TEXT,
    started_at TIMESTAMP NOT NULL,
    completed_at TIMESTAMP
);

-- Index pour les requêtes fréquentes
CREATE INDEX idx_consumption_pdl_date ON consumption_daily(usage_point_id, date);
CREATE INDEX idx_production_pdl_date ON production_daily(usage_point_id, date);
CREATE INDEX idx_tempo_date ON tempo_calendar(date);
CREATE INDEX idx_ecowatt_date ON ecowatt_signals(date);
```

---

## Flux de données

### Stratégie "Local-First"

Le mode client utilise une stratégie **local-first** pour minimiser les appels API :

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                       STRATÉGIE LOCAL-FIRST                                 │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  Frontend demande données (ex: consommation 01/01 → 31/01)                  │
│    │                                                                        │
│    ▼                                                                        │
│  ┌─────────────────────────────────────────────────────────────────────┐    │
│  │  1. VÉRIFIER POSTGRESQL LOCAL                                       │    │
│  │     - Chercher données existantes dans la plage demandée            │    │
│  │     - Identifier les "trous" (plages manquantes)                    │    │
│  └─────────────────────────────────────────────────────────────────────┘    │
│    │                                                                        │
│    ▼                                                                        │
│  ┌─────────────────────────────────────────────────────────────────────┐    │
│  │  2. FETCH UNIQUEMENT LES TROUS                                      │    │
│  │     - Si données complètes : retourner directement                  │    │
│  │     - Si trous : appeler gateway pour chaque plage manquante        │    │
│  └─────────────────────────────────────────────────────────────────────┘    │
│    │                                                                        │
│    ▼                                                                        │
│  ┌─────────────────────────────────────────────────────────────────────┐    │
│  │  3. COMBINER ET RETOURNER                                           │    │
│  │     - Fusionner données locales + données gateway                   │    │
│  │     - Trier par date                                                │    │
│  │     - Retourner au frontend                                         │    │
│  └─────────────────────────────────────────────────────────────────────┘    │
│                                                                             │
│  Exemple concret :                                                          │
│  - Demande : 01/01 → 31/01                                                  │
│  - Local : 01/01 → 15/01 (15 jours)                                         │
│  - Trous : 16/01 → 31/01 (16 jours)                                         │
│  - Gateway appelé UNIQUEMENT pour 16/01 → 31/01                             │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

### Synchronisation des données

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         FLUX DE SYNCHRONISATION                             │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  1. DÉMARRAGE / SYNC MANUEL                                                 │
│  ━━━━━━━━━━━━━━━━━━━━━━━━━━                                                 │
│                                                                             │
│  Client                  Backend                 API Distante               │
│    │                        │                        │                      │
│    │  POST /sync            │                        │                      │
│    │───────────────────────>│                        │                      │
│    │                        │  GET /pdl              │                      │
│    │                        │───────────────────────>│                      │
│    │                        │<───────────────────────│                      │
│    │                        │                        │                      │
│    │                        │  Pour chaque PDL :     │                      │
│    │                        │  ✓ Vérifier has_production                    │
│    │                        │  GET /consumption      │                      │
│    │                        │───────────────────────>│                      │
│    │                        │<───────────────────────│                      │
│    │                        │  GET /production       │                      │
│    │                        │  (seulement si         │                      │
│    │                        │   has_production=true) │                      │
│    │                        │───────────────────────>│                      │
│    │                        │<───────────────────────│                      │
│    │                        │                        │                      │
│    │                        │  INSERT/UPDATE         │                      │
│    │                        │  Base locale           │                      │
│    │                        │                        │                      │
│    │  200 OK (summary)      │                        │                      │
│    │<───────────────────────│                        │                      │
│                                                                             │
│                                                                             │
│  2. SYNC AUTOMATIQUE (Scheduler)                                            │
│  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━                                            │
│                                                                             │
│  APScheduler:                                                               │
│    • Sync données : toutes les 30 min                                       │
│    • Sync Tempo : toutes les heures (7h-23h) si J+1 inconnu et lu (#272)    │
│    • Sync Zen Flex : toutes les 15 min (6h-23h) si J+1 inconnu ou trou,     │
│      et lu par un export ou un PDL (#272)                                   │
│    • Sync EJP : toutes les 15 min (6h-23h) si un jour manque et lu (#299)   │
│    • Sync EcoWatt : 17h (quotidien), 12h15 (vendredi), fallback horaire     │
│    • Exports : selon configuration utilisateur                              │
│                                                                             │
│  IMPORTANT : En mode client, le scheduler utilise SyncService               │
│  pour récupérer Tempo/EcoWatt/Zen Flex depuis la gateway (ni RTE ni EDF)    │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

#### PDL en production seule

Un PDL dont `has_consumption` est à faux ne demande à la passerelle ni la consommation quotidienne, ni la
courbe de charge, ni la puissance max : la synchro affiche `skipped (no consumption)` pour ces types, comme
elle le fait pour la production d'un PDL sans `has_production`. Un PDL absent de la base locale garde la
consommation active (valeur par défaut du modèle). L'export Home Assistant suit le même réglage (voir
[Intégration Home Assistant](integrations/home-assistant.md#pdl-en-production-seule)), comme les exports
[MQTT](integrations/mqtt.md#pdl-en-production-seule) et
[VictoriaMetrics / InfluxDB](integrations/victoriametrics.md#pdl-en-production-seule). Un export planifié
sans liste de PDL prend tous ceux qui ont des données de consommation ou de production : un PDL en
production seule, qui n'a plus de consommation locale, y reste donc pour sa production.

#### Courbe de charge non souscrite (ADAM-ERR0191)

Certains PDL n'ont pas de courbe de charge (pas de 30 minutes) chez Enedis : par exemple la production d'un
contrat en revente totale (CRAE), où Enedis ne collecte que l'index quotidien. Enedis répond alors
`ADAM-ERR0191` (« aucun service souscrit ACCES à la donnée pour la période demandée »).

- La courbe de charge (consommation et production) est demandée **de la semaine la plus récente à la plus
  ancienne**.
- À la première semaine en `ADAM-ERR0191`, la synchro s'arrête : les semaines plus anciennes ne sont pas
  demandées.
- La date est mémorisée dans le statut de synchro (`error_message`, constatée à `last_error_at`). Pendant
  **7 jours**, la synchro ne demande que les semaines postérieures, puis elle réessaie, au cas où la collecte
  aurait été activée chez Enedis.
- Les données quotidiennes ne sont pas concernées.
- Le client reconnaît le refus au code `ADAM-ERR0191` dans l'erreur `ENEDIS_ERROR` renvoyée par la
  passerelle. Pour la consommation, une passerelle antérieure à ce correctif répondait `NO_DATA` sans le
  code Enedis : la consommation y reste redemandée à chaque synchro.
- La passerelle mémorise elle aussi les jours refusés pendant 7 jours (avec son cache) : un nouvel essai du
  client avant ce délai ne rappelle pas Enedis.

**Limite connue : la semaine à cheval sur la souscription.** Enedis refuse en bloc une semaine qui commence
avant la date de souscription. Le client la classe alors entière comme non souscrite, et ses derniers jours,
pourtant souscrits, ne sont jamais récupérés : les nouveaux essais redécoupent les semaines au même rythme et
retombent sur la même. Selon l'alignement, de 0 à 6 jours au début de la courbe sont ainsi perdus, pour une
requête par semaine. Le reste de l'historique souscrit n'est pas touché.

Sans ce mécanisme, les ~104 semaines des deux dernières années étaient redemandées à chaque synchro et
épuisaient le quota journalier de la passerelle, ce qui bloquait aussi les autres PDL du compte.

#### Refus bref de la passerelle sur le contrat ou l'adresse (#277)

Le contrat et l'adresse sont des métadonnées rafraîchies au plus une fois toutes les 24 h. Un refus **bref** de la
passerelle (HTTP 200 + `ENEDIS_RATE_LIMITED`, `reason: queue_full` ou `user_inflight`, ou sans raison avec une
reprise à moins de 60 s : le seau 5/s est saturé un instant, ce n'est pas un quota) ne suspend plus le PDL : la
métadonnée est reportée (`contract: deferred: …`, `last_sync_at` inchangé, retentée à la prochaine synchro) et le
quotidien, la courbe, la puissance max et la production sont demandés normalement. Avant ce correctif (constaté
en 2.22.0 et encore présent en 2.38.0), ce refus posait `rate_limited` : le PDL était sauté, et chaque synchro planifiée pouvait
s'arrêter au contrat sans rien écrire. Un refus **long** garde le blocage : `RATE_LIMIT_EXCEEDED` (quota du compte,
minuit UTC), `ENEDIS_RATE_LIMITED` avec `reason: hourly_limit` ou `enedis_429`, ou une reprise à plus de 60 s. Une
raison explicite l'emporte toujours sur la distance de reprise (un `hourly_limit` reçu à hh:59:30 reste un quota).
Limite connue : un `queue_full` reçu sur une **mesure** (et non sur le contrat ou l'adresse) pose toujours
`rate_limited` (délestage voulu de la file, MED-176) jusqu'à son `retry_at`, sauf si le réessai ci-dessous est allumé.

#### Historique ancien refusé par le budget de la passerelle (#249, MED-243)

En local-first, les jours récents déjà en base ne sont pas redemandés : seul un vieux jour manquant (ex. un trou de
janvier 2025) part à la passerelle, et il est refusé par le budget d'historique (`reason: history_budget` ou
`load_curve_budget`, MED-190, MED-228). Comme rien d'autre n'était demandé, la mesure restait en `failed` alors que la
courbe récente était à jour. Désormais, un refus **différé** (`DEFERRED_REASONS`) sur un bloc **entièrement ancien**
(fin exclue <= J-3, la même coupure que la passerelle) garde le statut de la mesure (`success`), consigne
« Historique différé (budget de la passerelle) : <plage> » dans `error_message` et pose `next_sync_at` au prochain
passage planifié : le jour est redemandé aux synchros suivantes, refusé tant que le budget n'est pas rouvert. Même règle
pour le quotidien, la courbe, la puissance max et la production (`_sync_energy_data`, `_sync_consumption_max_power`).
Restent en `failed` : un refus sans raison ou `hourly_limit` (quota), le quota du compte, et un bloc qui touche J-3 à J-1
(courbe refusée aux heures de pointe, MED-228). Le statut dit si la synchro échoue, `oldest_data_date` et
`newest_data_date` disent ce qui est en base. Livré dans l'image client : les clients restés sur une version antérieure
gardent l'ancien statut.

#### Réessai unique d'une mesure après un refus bref (MED-232)

Avec `SYNC_SHORT_REFUSAL_RETRY=true` (faux par défaut), un refus bref sur une **mesure** (quotidien, courbe, puissance
max, production : `queue_full`, `user_inflight`, ou sans raison avec une reprise à moins de 60 s) n'abandonne plus le
passage tout de suite : `_fetch_with_short_retry` attend la reprise annoncée (au plus 60 s) plus une gigue de 0 à 2 s,
puis refait le même appel, morceau par morceau. Le budget est d'**un seul réessai par passage** (`sync_all`, ou
`sync_pdl` lancé seul), tous PDL et toutes mesures confondus : le passage s'allonge d'au plus ~62 s, sans boucle. Le
`rollback()` précède l'attente, aucune transaction d'écriture SQLite n'est tenue pendant le sommeil (MED-194). Un
second refus, un budget épuisé ou un refus non éligible gardent le comportement précédent (`rate_limited`, fin du
passage). Ne sont jamais réessayés : `hourly_limit`, `enedis_429`, `RATE_LIMIT_EXCEEDED`, les budgets différés, et un
`ENEDIS_RATE_LIMITED` sans raison dont la reprise est **estimée** par le client à l'heure pleine (passerelle d'avant
MED-131, même reçu à hh:59:30). Journal : `[SYNC] Refus bref (<raison>) pour <PDL> <mesure>, réessai unique dans N s`,
et `short_refusal_retry` dans le bilan de `sync_all`. Coupé par défaut parce qu'au pic du matin (04-08 h UTC) les
`queue_full` et le plafond horaire coïncident : le réessai y ajouterait de la demande sans gain. À n'allumer qu'avec le
levier d'étalement retenu par MED-228.

#### Trous de données Enedis (quotidien, production, puissance max)

Enedis n'a parfois aucune mesure pour une plage ancienne (compteur éteint, historique absent) et répond
alors 404 « La sous-ressource demandée n'existe pas » (issue #253). Sans mémoire, la synchro redemandait
chaque trou à la passerelle à chaque passage (`[SYNC] consumption/daily … 3 plage(s) manquante(s)`), ce qui
consommait le quota du compte.

- La passerelle rend ce 404 comme un **succès sans point** (voir `docs/server-mode/data-flow.md`) : le client
  ne lit donc jamais le texte « Not Found ».
- Le client mémorise un jour dans la table `confirmed_empty_days` (PDL, type : `consumption`, `production` ou
  `max_power`, granularité, jour, date de contrôle) quand le morceau demandé est un **succès, sans erreur et à
  zéro point**, pour les jours **strictement plus vieux que J-3**. Une réponse partielle (au moins un point) ou
  en erreur ne marque rien.
- Pendant **7 jours**, ces jours comptent comme présents : ils sont exclus des plages manquantes du quotidien
  et de la puissance max. Ensuite le trou est redemandé une fois, puis remplacé (revalidation sans doublon).
- La marge J-3 évite de figer un jour qu'Enedis publie encore : `date.today()` suit le fuseau du client
  (souvent UTC) alors que la passerelle compte J-2 à Paris.
- La courbe de charge n'est pas concernée (elle a son propre mécanisme, ADAM-ERR0191 ci-dessus). Les données
  d'un PDL supprimé sont purgées avec ses jours confirmés vides.

**Pages d'affichage** (MED-202) : les routes du mode client (`routers/enedis_client.py`) lisent la même table,
en **lecture seule**, par `LocalDataService` (`services/local_data.py`, qui porte la requête commune
`confirmed_empty_days_query` et la durée `EMPTY_DAY_RETRY`, importées par `services/sync.py`). Un jour marqué
depuis moins de 7 jours n'est plus demandé à la passerelle pour la consommation et la production quotidiennes
(`/consumption/daily`, `/production/daily`), ni pour la puissance max (`/consumption/max_power`, `/power`, marqueurs
`max_power`). Une plage entièrement marquée est servie depuis la base locale (`_from_local_cache` vrai, aucun appel,
donc aucun quota décompté). Seule la synchronisation écrit les marqueurs : une route d'affichage concurrente d'une
synchro ne peut pas lever d'erreur d'unicité. La courbe de charge (`detail`, batch) est inchangée, tout comme
`use_cache=False` (rafraîchissement forcé). Les jours J-1 à J-3 ne sont jamais marqués, donc toujours redemandés.

### Export des données

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           FLUX D'EXPORT                                     │
├─────────────────────────────────────────────────────────────────────────────┤
│                                                                             │
│  1. CONFIGURATION (UI)                                                      │
│                                                                             │
│  Page /export                                                               │
│    │                                                                        │
│    │  Configurer Home Assistant                                             │
│    │  • URL: http://homeassistant.local:8123                                │
│    │  • Token: eyJ...                                                       │
│    │  • Entités à créer                                                     │
│    │                                                                        │
│    │  POST /export/config                                                   │
│    │────────────────────────>│                                              │
│    │                         │  Valider config                              │
│    │                         │  Sauvegarder en BDD                          │
│    │  200 OK                 │                                              │
│    │<────────────────────────│                                              │
│                                                                             │
│                                                                             │
│  2. EXPORT AUTOMATIQUE (post-sync)                                          │
│                                                                             │
│  Sync Job termine                                                           │
│    │                                                                        │
│    │  Pour chaque export_config enabled:                                    │
│    │    │                                                                   │
│    │    │  ExporterService.export(config)                                   │
│    │    │                                                                   │
│    │    │  ┌─ HomeAssistantExporter                                         │
│    │    │  │   POST /api/states/sensor.{pdl}_consumption                    │
│    │    │  │                                                                │
│    │    │  ├─ MQTTExporter                                                  │
│    │    │  │   PUBLISH myelectricaldata/{pdl}/consumption                   │
│    │    │  │                                                                │
│    │    │  ├─ VictoriaMetricsExporter                                       │
│    │    │  │   POST /write?db=<base> (line protocol InfluxDB)               │
│    │    │  │                                                                │
│    │    │  └─ JeedomExporter                                                │
│    │    │      POST /core/api/jeeApi.php                                    │
│    │    │                                                                   │
│    │  Log résultat dans export_logs                                         │
│                                                                             │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## Différences clés avec le mode serveur

| Aspect | Mode Serveur | Mode Client |
|--------|--------------|-------------|
| **Source données** | Enedis API direct | API MyElectricalData |
| **Authentification** | JWT + OAuth2 Enedis | Token API pré-configuré |
| **Stockage** | Cache Valkey (24h) | Base locale (indéfini) |
| **Users** | Multi-utilisateurs | Mono-utilisateur |
| **Administration** | Complète (UI admin) | Aucune |
| **Rate limiting** | 5 req/s + quotas | Géré par API distante |
| **Exports** | Non | Home Assistant, MQTT, etc. |
| **Page d'accueil** | Landing page | Redirection /dashboard |

---

## Services

### Exporter Service

```python
# apps/api/src/services/exporter.py

class ExporterService:
    """Orchestrateur des exports"""

    exporters = {
        'home_assistant': HomeAssistantExporter,
        'mqtt': MQTTExporter,
        'victoriametrics': VictoriaMetricsExporter,
        'jeedom': JeedomExporter,
    }

    async def export_all(self, data: ExportData) -> list[ExportResult]:
        """Exporte vers toutes les destinations activées"""

    async def export_to(
        self, destination: str, data: ExportData
    ) -> ExportResult:
        """Exporte vers une destination spécifique"""

    async def test_connection(
        self, destination: str, config: dict
    ) -> ConnectionTestResult:
        """Teste la connexion à une destination"""
```

### Sync Service

```python
# apps/api/src/services/sync.py

class SyncService:
    """Service de synchronisation avec l'API distante"""

    async def sync_all(self) -> SyncResult:
        """Synchronise toutes les données"""

    async def sync_consumption(
        self, pdl: str, start: date, end: date
    ) -> int:
        """Synchronise la consommation et retourne le nombre de jours"""

    async def sync_production(
        self, pdl: str, start: date, end: date
    ) -> int:
        """Synchronise la production"""

    async def sync_tempo(self) -> int:
        """Synchronise le calendrier Tempo"""

    async def sync_ecowatt(self) -> int:
        """Synchronise les signaux EcoWatt"""
```

### PDL partagés avec l'admin

Un compte admin de la passerelle peut copier dans son client local les PDL que des utilisateurs lui partagent (`admin_data_sharing`), pour tester le client avec des données réelles. Le choix est explicite, PDL par PDL (routes `GET|POST|DELETE /sync/shared-pdls[/{pdl}]`).

| Étape | Comportement |
|-------|--------------|
| Liste | `GET /admin/shared-pdls` à la passerelle (chaque entrée porte `owner_id` et `owner_email`). Réservé aux admins : un compte ordinaire reçoit 403. Elle n'est lue que si un PDL a été coché ou que le panneau s'affiche |
| Choix | La ligne locale du PDL porte `shared_owner_id` (migration Alembic `add_shared_owner_to_pdls`, SQLite et PostgreSQL). Un PDL du compte (déjà dans `GET /pdl`) ne peut pas être coché (409), un PDL absent de la liste non plus (404) |
| Appels | Chaque appel `/enedis/…/<PDL>` d'un PDL partagé part avec `X-Impersonate-User-Id: <owner_id>`. Les PDL du compte, les contributions et toute autre route n'envoient jamais l'en-tête |
| Quota | Les appels sont comptés sur le compte **admin** à la passerelle. Le quota par compte atteint (HTTP 200 + `RATE_LIMIT_EXCEEDED`) bloque la synchro jusqu'à minuit UTC comme pour un PDL propre, sans appel admin ni purge. Le plafond horaire d'Enedis (`ENEDIS_RATE_LIMITED`, MED-131) la suspend jusqu'à `retry_at` (heure pleine suivante si la passerelle ne l'annonce pas), et un budget d'historique épuisé (`reason: history_budget`, MED-190 : l'historique ancien cède la place aux J-3 à J-1) ou de courbes de charge historiques (`reason: load_curve_budget`) reporte seulement la mesure concernée (`deferred:`), jamais le reste de la synchro ni le PDL. Les blocs de quotidien, courbe et puissance max sont demandés du plus récent au plus ancien |
| Retrait du partage | Quand la passerelle ne liste plus un PDL coché, `sync_all` le **purge** (ligne PDL et mesures) : les données d'un tiers ne restent pas chez l'admin après le retrait de son consentement |
| Retrait pendant un passage | Purge par décochage ou par retrait du partage, même règle (MED-330). La synchro revérifie et verrouille le PDL avant chaque écriture (`_lock_shared_pdl`), les pages avant d'écrire contrat, adresse et mesures : rien n'est réécrit après la purge, et le passage de ce PDL s'arrête (`skipped (PDL retiré)`) sans toucher aux autres. Les exports Home Assistant Energy et VictoriaMetrics / InfluxDB cessent d'envoyer entre deux lots ; le capteur Home Assistant ou MQTT en cours de publication part avec les valeurs déjà lues |
| Configuration d'export | Après le commit de la purge, le constat des jours manquants et les changements de séries perdent les lignes du PDL (`forget_pdls`). `ExportConfig.config` est réécrite en entier : les écritures de l'exporteur Home Assistant et du planificateur la relisent sous `_series_changes_lock`, sinon elles rétabliraient ce qui vient d'être effacé. L'enregistrement des réglages (`PUT`) ne prend pas ce verrou : s'il tombe pendant la purge, il peut rétablir les lignes retirées |
| Garde-fous | Une liste illisible (`SharedPdlsUnreadableError`, réponse 200 sans `pdls`) ne purge jamais rien ; la liste propre du compte (`GET /pdl`) suit la même règle (`UsagePointsUnreadableError`, MED-215 : jamais une liste vide à la place, volet partagé sauté à ce passage) ; un PDL redevenu propre pendant la synchro est requalifié, pas purgé |

Côté passerelle, `get_impersonation_context` accepte un admin par `is_admin`, rôle `admin` **ou** `ADMIN_EMAILS` (MED-112) : c'est `ADMIN_EMAILS` qui ouvre `/admin/shared-pdls`, il doit donc ouvrir aussi l'impersonation, sinon les appels retomberaient sur le compte de l'admin. Le consentement `admin_data_sharing` du propriétaire reste exigé.

---

## Scheduler

Le mode client utilise APScheduler pour les tâches planifiées. **Important** : le scheduler client utilise exclusivement `SyncService` pour récupérer les données depuis la gateway (pas d'appel direct aux APIs RTE).

```python
# apps/api/src/scheduler.py

class SyncScheduler:
    """Scheduler pour le mode client uniquement"""

    def start(self):
        # Sync données PDL : au démarrage, toutes les 30 min de 6h à 9h30 (publication de J-1
        # par Enedis ; chaque PDL à partir de son créneau du matin, 6h à 8h30, MED-228), puis 12h et 18h ; une seule sync à la fois (verrou, partagé avec
        # POST /sync/trigger) ; coalesce + misfire_grace_time de 25 min : un passage en retard est
        # rattrapé une seule fois (SYNC_JOB_OPTIONS) ; fuseau = TZ du conteneur.
        # Les passages « au démarrage » (ici et plus bas) partent après un délai aléatoire de 0 à 5 min
        # (STARTUP_JITTER_SECONDS, MED-171) et les crons sont retardés de 0 à 10 min (MED-164) ;
        # la liste des PDL n'est relue sur la passerelle qu'une fois par heure au plus (PDL_LIST_MAX_AGE)
        self._scheduler.add_job(self._run_sync, next_run_time=_startup_run_time())
        self._scheduler.add_job(self._run_sync, trigger=CronTrigger(hour="6-9", minute="*/30"))
        self._scheduler.add_job(self._run_sync, trigger=CronTrigger(hour="12,18", minute=0))

        # Sync Tempo : toutes les heures de 7h à 23h (et au démarrage),
        # uniquement si la couleur de demain est inconnue et qu'un lecteur planifié
        # (export HA, MQTT, VictoriaMetrics, PDL Tempo) s'en sert (issue #272)
        self._scheduler.add_job(self._run_tempo_sync, trigger=CronTrigger(minute=0, hour="7-23"))

        # Capteurs Tempo Home Assistant (MED-195) : republiés à 6h et 22h Europe/Paris (changement
        # de journée Tempo et de période HP/HC), sans gigue, et une minute après le démarrage pour
        # rattraper une borne manquée pendant un arrêt ; indépendant de TZ
        self._scheduler.add_job(
            self._run_tempo_boundary_exports,
            trigger=CronTrigger(hour="6,22", minute=0, timezone="Europe/Paris"),
            id="export_tempo_boundaries",
        )

        # Sync EcoWatt :
        # - 17h00 quotidien (publication RTE)
        # - 12h15 vendredi (publication anticipée)
        # - 8h30 et 20h30 (et au démarrage) si J+3 incomplet
        self._scheduler.add_job(self._run_ecowatt_sync, trigger=CronTrigger(hour=17, minute=0))
        self._scheduler.add_job(self._run_ecowatt_sync, trigger=CronTrigger(day_of_week="fri", hour=12, minute=15))
        self._scheduler.add_job(self._run_ecowatt_sync_if_incomplete, trigger=CronTrigger(hour="8,20", minute=30))

        # Consommation France (8h, 14h, 20h) et prévisions de production (9h, 21h),
        # au démarrage seulement si la dernière sync a plus de 6 h / 12 h

        # Exports planifiés : vérification chaque minute, et relance après chaque sync PDL
        self._scheduler.add_job(
            self._run_scheduled_exports,
            trigger=IntervalTrigger(minutes=1),
        )

    async def _run_tempo_sync(self):
        """Sync Tempo via SyncService (gateway, pas RTE direct)"""
        sync_service = SyncService(db)
        await sync_service.sync_tempo()

    async def _run_ecowatt_sync(self):
        """Sync EcoWatt via SyncService (gateway, pas RTE direct)"""
        sync_service = SyncService(db)
        await sync_service.sync_ecowatt()
```

### Différence Serveur vs Client

| Job | Mode Serveur | Mode Client |
|-----|--------------|-------------|
| Tempo sync | `rte_service.update_tempo_cache()` (API RTE) | `sync_service.sync_tempo()` (gateway) |
| EcoWatt sync | `rte_service.update_ecowatt_cache()` (API RTE) | `sync_service.sync_ecowatt()` (gateway) |
| PDL sync | N/A | `sync_service.sync_all()` (gateway) |
| Exports | N/A | `_run_scheduled_exports()` |

### Relevés lus par les pages (quotidien et courbe de charge)

Quand une page ou un appel à l'API locale lit à la passerelle des relevés que la base ne couvre pas (ou avec
`use_cache=false`), le client **les écrit aussi en base** : un upsert par PDL, jour et début d'intervalle, donc
jamais deux lignes pour un même créneau, même si la synchro passe ensuite. L'export Home Assistant, qui relit la
base, voit ces jours sans attendre la synchro. Cela vaut en consommation comme en production, pour les routes
`/daily` (MED-325, issue #302), `/detail` (MED-325) et `/detail/batch` (MED-192, issue #265).

- La synchro planifiée reste la source principale. Ces écritures ne touchent pas son statut
  (`GET /sync/status/{pdl}`) : une panne de synchro reste visible, une page affichée ne la masque pas.
- Les longues plages s'écrivent par lots de 1 000 lignes (limite de paramètres SQL), avec un seul commit : une
  plage lue d'un bloc est écrite en entier ou pas du tout.
- Le PDL est revérifié et verrouillé juste avant l'écriture : un partage retiré pendant l'attente de la
  passerelle a purgé ses relevés, rien n'est réécrit.
- Une écriture ratée est journalisée (`Points lus à la passerelle non écrits en base`) et n'empêche ni
  d'afficher les points lus, ni d'écrire les blocs suivants.
- Limite assumée : un jour écrit en partie par une page compte comme présent pour la synchro et pour la lecture
  locale, qui jugent un jour sur l'existence d'au moins une ligne. Enedis livre la courbe d'un jour en bloc.

### Rafraîchissement automatique du navigateur (mode client)

Le scheduler remplit la base locale, mais les pages n'affichent que le cache React Query du navigateur (IndexedDB), rempli par `fetchAllData` (bouton « Récupérer »). En mode client, le hook `useClientAutoRefresh` (monté dans `PageHeader`) relance cette récupération seul, sans toast :

- **Quand** : au chargement, toutes les 30 min, et au retour de visibilité de l'onglet (les minuteries sont suspendues en arrière-plan, mobile surtout).
- **Condition** : cache du PDL vide, ou signature de synchro différente de celle mémorisée. La signature se lit dans `GET /sync/status/{pdl}` : plage `oldest_data_date..newest_data_date` de chaque type de synchro, PDL de production lié compris. `last_sync_at` est écarté, il change à chaque passage du scheduler même sans donnée nouvelle.
- **Mémorisation** : `sessionStorage` (clé `myelectricaldata-sync-signature:<pdl>`), par onglet, car chaque onglet a son cache en mémoire. Elle n'est écrite qu'après une récupération réussie ; un rechargement pendant la récupération la refait donc à l'ouverture suivante.
- **Limites assumées** : une correction Enedis à l'intérieur de la plage déjà connue n'est reprise qu'à la prochaine avancée de `newest_data_date` ou au clic « Récupérer » ; en démo, comportement inchangé.
- **Mode serveur** : aucune récupération automatique (elle consommerait les quotas Enedis de la passerelle à chaque ouverture).

---

## Variables d'environnement spécifiques

```bash
# Le mode client est le défaut (pas de variable à définir)
# Pour le mode serveur, il faut définir SERVER_MODE=true

# Credentials API MyElectricalData
MED_API_URL=https://www.v2.myelectricaldata.fr/api
MED_CLIENT_ID=cli_xxxxxxxxxxxxx
MED_CLIENT_SECRET=xxxxxxxxxxxxxxxx

# Base de données locale : un fichier SQLite...
DATABASE_URL=sqlite+aiosqlite:////app/data/myelectricaldata.db
# ...ou PostgreSQL (port différent du mode serveur)
# DATABASE_URL=postgresql+asyncpg://client:password@postgres-client:5432/client

# Pas de Valkey nécessaire (stockage en base locale)
# REDIS_URL non défini

# Exports (optionnel)
HOMEASSISTANT_URL=http://homeassistant.local:8123
MQTT_BROKER=mqtt://localhost:1883
JEEDOM_URL=http://jeedom.local
```
