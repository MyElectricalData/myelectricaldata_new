import secrets
from typing import Literal, Self

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", case_sensitive=True)

    # Database
    DATABASE_URL: str = "sqlite+aiosqlite:///./data/myelectricaldata.db"
    POSTGRES_PASSWORD: str = "changeme"
    # Pool PostgreSQL (MED-115) : les défauts SQLAlchemy (5 + 10, attente 30 s) saturaient en prod
    # pendant les rattrapages d'historique et faisaient attendre les routes légères jusqu'au timeout.
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_TIMEOUT: float = 10.0
    DB_POOL_RECYCLE: int = 1800

    @property
    def database_type(self) -> str:
        """Auto-detect database type from DATABASE_URL"""
        if "postgresql" in self.DATABASE_URL:
            return "postgresql"
        return "sqlite"

    # Redis Cache
    REDIS_URL: str = "redis://localhost:6379/0"
    CACHE_TTL_SECONDS: int = 86400
    AUTH_CACHE_SHARED_TTL_SECONDS: int = 2100
    # Pool Valkey du cache (MED-164) : bloquant, une commande attend une connexion libre au lieu d'échouer.
    # redis-py 8.x plafonne sinon le pool à 100 et lève MaxConnectionsError pendant les rafales des clients.
    REDIS_MAX_CONNECTIONS: int = 256
    # Attente maximale d'une connexion libre ; au-delà, lecture = « cache miss », écriture = non mise en cache
    REDIS_POOL_TIMEOUT_SECONDS: float = 5.0
    # Délais de lecture et de connexion des commandes Valkey (MED-174) : explicites, car redis-py 6.4 (verrou)
    # n'en pose aucun et un Valkey gelé bloquait alors indéfiniment la requête
    REDIS_SOCKET_TIMEOUT: float = 5.0
    REDIS_SOCKET_CONNECT_TIMEOUT: float = 5.0

    # Enedis API
    ENEDIS_CLIENT_ID: str = ""
    ENEDIS_CLIENT_SECRET: str = ""
    ENEDIS_ENVIRONMENT: Literal["sandbox", "production"] = "sandbox"
    ENEDIS_REDIRECT_URI: str = "http://localhost:3000/oauth/callback"
    # Data Connect 2026 : "new" = API 2026 seules, "legacy" = API v5 seules,
    # "auto" = API 2026 avec repli sur la v5 tant qu'elle répond (réponses toujours au format 2026)
    ENEDIS_API_MODE: Literal["legacy", "new", "auto"] = "auto"
    # Version de la page de consentement : v1 (retour usage_point_id) ou v2 (retour autorisation_id)
    ENEDIS_AUTHORIZE_VERSION: Literal["v1", "v2"] = "v1"
    ENEDIS_AUTHORIZE_URL: str = ""  # Surcharge complète de l'URL authorize (vide = déduite)

    # RTE API (for Tempo Calendar)
    RTE_CLIENT_ID: str = ""
    RTE_CLIENT_SECRET: str = ""
    RTE_BASE_URL: str = "https://digital.iservices.rte-france.com"

    # ===========================================
    # SERVER MODE CONFIGURATION
    # ===========================================
    # By default, the app runs in CLIENT MODE:
    # - Connects to MyElectricalData API (not Enedis directly)
    # - Stores data permanently in PostgreSQL
    # - Enables export features (Home Assistant, MQTT, etc.)
    # - Sync runs at startup, every 30 min from 6h to 9h30, then at 12h and 18h
    #
    # When SERVER_MODE=True, the app runs as a multi-user gateway:
    # - Direct access to Enedis API
    # - Uses Valkey (Redis) for caching
    # - Admin features, user management, OAuth consent flow

    SERVER_MODE: bool = False

    @property
    def CLIENT_MODE(self) -> bool:
        """Returns True if running in client mode (not server mode).

        Client mode is the default. Server mode requires SERVER_MODE=True.
        """
        return not self.SERVER_MODE

    # MyElectricalData API credentials (required in client mode, i.e. SERVER_MODE=False)
    MED_API_URL: str = "https://www.v2.myelectricaldata.fr/api"
    MED_CLIENT_ID: str = ""      # Your client_id from MyElectricalData
    MED_CLIENT_SECRET: str = ""  # Your client_secret from MyElectricalData

    # API Security
    # SECRET_KEY is required in production (no default value for security)
    # In DEBUG mode, a random key is generated if not provided
    SECRET_KEY: str = ""
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 43200

    # Rate Limiting
    # Appels Enedis par seconde pour TOUTE la passerelle : créneaux partagés dans Valkey (MED-174)
    ENEDIS_RATE_LIMIT: int = 5
    # Fenêtre de ce plafond (MED-174) : ENEDIS_RATE_LIMIT appels par ENEDIS_RATE_WINDOW secondes. Au-delà de 1 s,
    # marge contre la gigue d'émission : les appels d'un créneau partent ensemble et la boucle chargée les retarde
    # de 40 à 130 ms. Sonde multi-process (3 pods, réception horodatée) : 1,0 s = jusqu'à 8 appels reçus en une
    # seconde ; 1,25 s = jamais plus de 5, même sous charge CPU, pour 4 appels/s en moyenne. 1,0 = sans marge
    ENEDIS_RATE_WINDOW: float = 1.25
    # Attente maximale dans la file du 5/s (MED-176) : au-delà, refus immédiat ENEDIS_RATE_LIMITED (queue_full)
    # au lieu de faire attendre la requête jusqu'au timeout de l'ingress. 0 = file sans borne
    ENEDIS_QUEUE_MAX_WAIT: float = 5.0
    # Gigue ajoutée au retry_at d'un refus de file, pour étaler la reprise des clients (secondes)
    ENEDIS_QUEUE_RETRY_JITTER: float = 30.0
    # Budget de la requête HTTP entière devant la file (MED-176) : un appel est refusé (queue_full) si le temps
    # déjà passé par la requête (auth, attente d'une connexion PG) + l'attente estimée dans la file + un bloc
    # de la fenêtre du 5/s dépasse ce budget. Laisse la place à l'appel Enedis sous les 10 s. 0 = désactivé
    ENEDIS_REQUEST_BUDGET: float = 6.0
    # Callbacks OAuth par heure et par utilisateur (MED-176) : chacun fait 2 appels Enedis hors borne de file
    # (jeton client + subscribed_services). 5/h = 10 appels Enedis par compte, 1 % du plafond horaire. 0 = sans limite
    OAUTH_CALLBACK_HOURLY_LIMIT: int = 5
    # Repli si Valkey est en panne : débit PAR PROCESSUS, à garder sous ENEDIS_RATE_LIMIT / nombre de pods (MED-174).
    # Limite connue : à la bascule, les créneaux déjà réservés dans le seau partagé partent encore pendant que les
    # pods accordent leur repli (jusqu'à 8 appels reçus en 1,0 s pendant une fenêtre, mesuré à 2 pods)
    ENEDIS_FALLBACK_RATE: int = 2
    # Appels Enedis en vol par utilisateur et par processus (MED-174, 0 = sans plafond)
    ENEDIS_USER_MAX_INFLIGHT: int = 4
    # Plusieurs pods (MED-174) : un seul exécute les tâches de fond ; les autres retentent l'élection à ce rythme
    LEADER_RETRY_SECONDS: float = 5.0
    # Plafond horaire Enedis par API, partagé par toute la passerelle (MED-131) : 0 = pas de plafond
    ENEDIS_HOURLY_LIMIT: int = 1000
    # Part du plafond horaire ouverte aux courbes de charge HISTORIQUES (0 ou 1 = pas de budget séparé) ; les
    # courbes récentes n'y sont pas comptées (MED-190)
    ENEDIS_LOAD_CURVE_HOURLY_SHARE: float = 0.3
    # Appels de mesure récents (MED-190) : ceux dont la fin exclue dépasse aujourd'hui (Paris) moins ce nombre de
    # jours, donc qui couvrent J-3, J-2 ou J-1 (0 = pas de distinction, tout est récent)
    ENEDIS_RECENT_DAYS: int = 3
    # Part du plafond horaire que l'historique ne peut pas prendre (MED-190) : l'historique est refusé dès que le
    # total de l'heure atteint ENEDIS_HOURLY_LIMIT - cette réserve ; hors de ]0, limite[ = pas de réserve
    ENEDIS_RECENT_HOURLY_RESERVE: int = 300
    # Heures de pointe UTC où l'historique est refusé en entier (MED-228), « début-fin », fin exclue : "4-8" laisse
    # tout le plafond de 4 h à 8 h UTC aux jours récents (synchro du matin des clients). Une fenêtre peut passer
    # minuit ("22-2") ; vide, illisible ou début = fin : pas de fenêtre
    ENEDIS_PEAK_HOURS_UTC: str = "4-8"
    # Pause après un 429 d'Enedis sans heure de reprise annoncée
    ENEDIS_429_PAUSE_SECONDS: int = 60
    # Client (MED-232) : sur un refus bref de la passerelle pour une mesure (queue_full, user_inflight, reprise
    # annoncée à moins de 60 s), attendre la reprise puis réessayer UNE fois par passage avant d'abandonner le
    # passage. Faux par défaut : au pic du matin (14/12, 04-07 h UTC) les queue_full dépassaient 65 % des appels
    # admis et le plafond horaire était atteint, un réessai y ajoutait de la demande sans gain
    SYNC_SHORT_REFUSAL_RETRY: bool = False
    USER_DAILY_LIMIT_NO_CACHE: int = 50
    USER_DAILY_LIMIT_WITH_CACHE: int = 1000

    # Application
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8000
    DEBUG: bool = False
    DEBUG_SQL: bool = False

    # URLs
    FRONTEND_URL: str = "http://localhost:3000"
    BACKEND_URL: str = "http://localhost:8000"

    # Hosts accepted in the Host header (TrustedHostMiddleware), comma separated, `*.domain` allowed.
    # Empty: every host in client mode (self-hosted, reached by LAN IP or a personal domain),
    # the myelectricaldata.fr gateway hosts in server mode.
    ALLOWED_HOSTS: str = ""

    @property
    def allowed_hosts(self) -> list[str]:
        hosts = [host.strip() for host in self.ALLOWED_HOSTS.split(",") if host.strip()]
        if hosts:
            return hosts
        if self.CLIENT_MODE:
            return ["*"]
        return [
            "myelectricaldata.fr",
            "*.myelectricaldata.fr",
            "localhost",
            "127.0.0.1",
            "backend",
            "backend-client",  # Client mode Docker service name
            "host.docker.internal",  # Allow client mode to connect to server mode locally
        ]

    # Cookie settings
    COOKIE_SECURE: bool = False  # Set True in production (HTTPS only)
    COOKIE_SAMESITE: Literal["lax", "strict", "none"] = "lax"
    COOKIE_DOMAIN: str = ""  # Empty = browser uses current host. If set (e.g. ".example.com"), must match frontend domain

    # Mailgun Email
    MAILGUN_API_KEY: str = ""
    MAILGUN_DOMAIN: str = ""
    MAILGUN_FROM_EMAIL: str = "MyElectricalData <noreply@myelectricaldata.fr>"
    MAILGUN_API_BASE_URL: str = "https://api.mailgun.net/v3"  # or https://api.eu.mailgun.net/v3 for EU
    REQUIRE_EMAIL_VERIFICATION: bool = False

    # Cloudflare Turnstile
    TURNSTILE_SECRET_KEY: str = ""
    REQUIRE_CAPTCHA: bool = False

    # Admin
    ADMIN_EMAILS: str = ""

    # Slack Notifications
    SLACK_WEBHOOK_URL: str = ""
    SLACK_NOTIFICATIONS_ENABLED: bool = False

    def is_admin(self, email: str) -> bool:
        """Check if an email is in the admin list"""
        if not self.ADMIN_EMAILS:
            return False
        admin_list = [e.strip() for e in self.ADMIN_EMAILS.split(",")]
        return email.lower() in [e.lower() for e in admin_list]

    @property
    def enedis_base_url(self) -> str:
        if self.ENEDIS_ENVIRONMENT == "sandbox":
            return "https://gw.ext.prod-sandbox.api.enedis.fr"
        return "https://gw.ext.prod.api.enedis.fr"

    @property
    def enedis_authorize_url(self) -> str:
        if self.ENEDIS_AUTHORIZE_URL:
            return self.ENEDIS_AUTHORIZE_URL
        version = self.ENEDIS_AUTHORIZE_VERSION
        if self.ENEDIS_ENVIRONMENT == "production":
            return f"https://mon-compte-particulier.enedis.fr/dataconnect/{version}/oauth2/authorize"
        return f"{self.enedis_base_url}/dataconnect/{version}/oauth2/authorize"

    @model_validator(mode="after")
    def validate_secret_key(self) -> Self:
        """Validate SECRET_KEY configuration.

        - Production (DEBUG=False): SECRET_KEY is required and must be secure
        - Development (DEBUG=True): Generate a random key if not provided (with warning)
        - Client Mode (SERVER_MODE=False): Generate a random key if not provided (local installation)
        """
        insecure_patterns = ["dev-", "changeme", "secret", "password", "test", "example"]

        if not self.SECRET_KEY:
            if self.DEBUG or not self.SERVER_MODE:
                # Generate random key for development or client mode (will change on restart)
                object.__setattr__(self, "SECRET_KEY", secrets.token_urlsafe(32))
                import warnings
                mode_desc = "client mode" if not self.SERVER_MODE else "development"
                warnings.warn(
                    f"SECRET_KEY not configured - using random key for {mode_desc} "
                    "(sessions will be invalidated on restart). "
                    "Set SECRET_KEY environment variable for persistent sessions.",
                    UserWarning,
                    stacklevel=2,
                )
            else:
                raise ValueError(
                    "SECRET_KEY environment variable is required in production (DEBUG=False). "
                    "Generate a secure key with: python -c \"import secrets; print(secrets.token_urlsafe(32))\""
                )
        elif any(pattern in self.SECRET_KEY.lower() for pattern in insecure_patterns):
            if not self.DEBUG:
                raise ValueError(
                    "SECRET_KEY appears to be insecure (contains common patterns). "
                    "Generate a secure key with: python -c \"import secrets; print(secrets.token_urlsafe(32))\""
                )
            else:
                import warnings
                warnings.warn(
                    "SECRET_KEY appears to be insecure. Use a strong random key in production.",
                    UserWarning,
                    stacklevel=2,
                )

        return self


settings = Settings()
