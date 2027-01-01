"""Logging configuration for FastAPI application."""

# Logs INFO+ also kept in Valkey for the admin page: one capped list per level (MED-89)
import json
import logging
import os
import queue
import re
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote_plus
from zoneinfo import ZoneInfo

import httpx

from .config import settings

if TYPE_CHECKING:
    from .services.cache import CacheService

# Log directory and file
LOG_DIR = Path("/logs")
LOG_FILE = LOG_DIR / "app.log"

# Redis TTL for logs: 24 hours (renewed on each new line of the level)
LOG_RETENTION_SECONDS = 24 * 60 * 60

# Redis key of the capped list of a level: logs:<level>
LOG_KEY_PREFIX = "logs:"
LOG_LEVELS = ("debug", "info", "warning", "error", "critical")


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, default)))
    except ValueError:
        return default


# Max entries kept per level: info is chatty, warning/error are rare and worth a longer history
LOG_MAX_ENTRIES_PER_LEVEL = _env_int("LOG_MAX_ENTRIES_PER_LEVEL", 1000)
LOG_MAX_ENTRIES_BY_LEVEL = {
    "warning": _env_int("LOG_MAX_ENTRIES_WARNING", 5000),
    "error": _env_int("LOG_MAX_ENTRIES_ERROR", 5000),
    "critical": _env_int("LOG_MAX_ENTRIES_ERROR", 5000),
}

# Pending lines waiting for the writer thread; beyond, new lines are dropped (Valkey slow or down)
LOG_QUEUE_SIZE = 10000


def log_list_key(level: str) -> str:
    """Valkey key of the list holding the logs of a level."""
    return f"{LOG_KEY_PREFIX}{level.strip().lower()}"


def max_entries_for(level: str) -> int:
    """Cap of the list of a level."""
    return LOG_MAX_ENTRIES_BY_LEVEL.get(level.strip().lower(), LOG_MAX_ENTRIES_PER_LEVEL)


def store_log_entry(
    client: Any,
    level: str,
    entry_json: str,
    max_entries: int | None = None,
    ttl: int = LOG_RETENTION_SECONDS,
) -> None:
    """Push a log entry at the head of its level list, capped and with a TTL, in one round trip."""
    key = log_list_key(level)
    cap = max_entries if max_entries is not None else max_entries_for(level)
    pipe = client.pipeline(transaction=False)
    pipe.lpush(key, entry_json)
    pipe.ltrim(key, 0, cap - 1)
    pipe.expire(key, ttl)
    pipe.execute()


REDACTED = "***"
_URL_CREDENTIALS = re.compile(r"(?<=://)[^\s/?#]+@")
_POSTGRES_DETAIL = re.compile(r"(?<=DETAIL:)[^\n]+")
_ASYNCPG_VALUE = re.compile(r"(invalid input for query argument \$\d+[^:\n]*:)[^\n]+")


def mask_text(text: str) -> str:
    """Retire d'une ligne ou d'une trace ce qu'une exception recopie d'elle-même (MED-288).

    Au formatage, donc pour tous les loggers : « utilisateur:motdepasse@ » des URL (les erreurs httpx citent l'URL
    appelée, l'adresse d'un export peut porter ses identifiants), le DETAIL de PostgreSQL, qui cite la ligne
    refusée, client_secret compris, et la valeur qu'asyncpg refuse d'encoder (une liste à la place d'un texte :
    adresse mail ou jeton reçu d'un client, MED-331). hide_parameters ne voit aucun des deux derniers.
    """
    if "://" in text and "@" in text:
        text = _URL_CREDENTIALS.sub(f"{REDACTED}@", text)
    if "DETAIL:" in text:
        text = _POSTGRES_DETAIL.sub(f"  {REDACTED}", text)
    if "invalid input for query argument" in text:
        text = _ASYNCPG_VALUE.sub(rf"\1 {REDACTED}", text)
    return text


class LocalTimeFormatter(logging.Formatter):
    """Custom formatter that uses Europe/Paris timezone and centers the level name."""

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        """Format time with Europe/Paris timezone."""
        dt = datetime.fromtimestamp(record.created, tz=ZoneInfo("Europe/Paris"))
        if datefmt:
            return dt.strftime(datefmt)
        return dt.isoformat()

    def format(self, record: logging.LogRecord) -> str:
        """Format the record with perfectly centered level name."""
        # Custom centering to ensure true symmetry
        levelname = record.levelname
        width = 10
        total_padding = width - len(levelname)

        # Split padding evenly, but put extra space on the LEFT for odd numbers
        # This makes WARNING look centered: "  WARNING  " (2 left, 2 right)
        left_padding = (total_padding + 1) // 2  # Round up
        right_padding = total_padding // 2  # Round down

        record.levelname = " " * left_padding + levelname + " " * right_padding
        return mask_text(super().format(record))


class SQLAlchemyFilter(logging.Filter):
    """Filter to exclude SQLAlchemy query logs unless DEBUG_SQL is enabled."""

    def __init__(self, debug_sql: bool = False):
        super().__init__()
        self.debug_sql = debug_sql

    def filter(self, record: logging.LogRecord) -> bool:
        # If DEBUG_SQL is True, allow all logs
        if self.debug_sql:
            return True

        # Filter out SQLAlchemy query logs (engine, pool, orm)
        if (
            record.name.startswith("sqlalchemy.engine")
            or record.name.startswith("sqlalchemy.pool")
            or record.name.startswith("sqlalchemy.orm")
        ):
            return False

        return True


# MED-288 : paramètres d'URL dont la valeur donne un accès (jeton, code OAuth, lien de mot de passe oublié…).
# `email` (MED-331) : aucune route ne l'attend dans l'URL, mais un client peut l'y mettre par erreur. De même, une
# valeur qui contient « @ » est masquée quelle que soit sa clé (adresse saisie à la place d'un identifiant).
SENSITIVE_QUERY_KEYS = frozenset(
    {"access_token", "refresh_token", "token", "code", "state", "client_secret", "api_key", "password", "email"}
)
_SLACK_HOST = "hooks.slack.com"
# « ? » d'une URL passée en paramètre, encodé ou non : /login?redirect=/oauth/callback%3Fcode%3D…
_NESTED_QUERY = re.compile(r"(?:\?|%(?:25)*3f).*", re.IGNORECASE | re.DOTALL)


def _redact_pair(pair: str) -> str:
    key, equals, value = pair.partition("=")
    if equals and (unquote_plus(key).lower() in SENSITIVE_QUERY_KEYS or "@" in unquote_plus(value)):
        return f"{key}={REDACTED}"
    return _NESTED_QUERY.sub(f"?{REDACTED}", pair)


def _host(url: str) -> str:
    """Hôte d'une URL, sans identifiants ni port (urlsplit lève sur une URL mal formée)."""
    authority = url.partition("://")[2].partition("/")[0]
    return authority.rpartition("@")[2].partition(":")[0].lower()


def redact_url(url: str) -> str:
    """URL (ou chemin) sans ses valeurs sensibles : paramètres et chemin d'un webhook Slack."""
    base, question, query = url.partition("?")
    scheme, separator, rest = base.partition("://")
    if separator:
        host, _, path = rest.partition("/")
        if path and _host(base) in (_SLACK_HOST, _host(settings.SLACK_WEBHOOK_URL)):
            base = f"{scheme}://{host}/{REDACTED}"  # le chemin du webhook EST le secret
    if question:
        query = "&".join(map(_redact_pair, query.split("&")))
    return f"{base}{question}{query}"


class UrlSecretsFilter(logging.Filter):
    """Masque les valeurs sensibles des URL que uvicorn (accès HTTP et WebSocket) et httpx (appels sortants) écrivent.

    Posé sur ces trois loggers seulement : aucune autre ligne ne paie son coût. Il ne doit jamais lever, une
    exception ici remonterait à la requête en cours.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self._redact(arg) for arg in record.args)
        return True

    @staticmethod
    def _redact(arg: object) -> object:
        if isinstance(arg, httpx.URL):
            return redact_url(str(arg))
        if isinstance(arg, str) and ("?" in arg or "://" in arg):
            return redact_url(arg)
        return arg


# Une seule instance : addFilter ignore un filtre déjà posé, setup_logging peut donc être rappelé
_URL_SECRETS_FILTER = UrlSecretsFilter()


class RedisLogHandler(logging.Handler):
    """Handler that stores logs in Valkey, one capped list per level, through a single writer thread."""

    def __init__(self, cache_service: "CacheService", redis_url: str) -> None:
        super().__init__()
        self.cache_service = cache_service
        self.redis_url = redis_url
        self._queue: queue.Queue[tuple[str, str] | None] = queue.Queue(maxsize=LOG_QUEUE_SIZE)
        self._client: Any = None
        self._writer = threading.Thread(target=self._write_loop, name="redis_log", daemon=True)
        self._writer.start()

    def _connect(self) -> Any:
        """Open the Valkey connection once, reused for every line (sync client: no event loop per line)."""
        if self._client is None:
            import redis

            self._client = redis.Redis.from_url(
                self.redis_url,
                decode_responses=False,
                socket_connect_timeout=1,  # Fast timeout
                socket_timeout=1,
            )
        return self._client

    def _write_loop(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                level, entry_json = item
                store_log_entry(self._connect(), level, entry_json)
            except Exception:
                # Silently ignore errors (Valkey down): the line stays in stdout and the log file
                pass
            finally:
                self._queue.task_done()

    def emit(self, record: logging.LogRecord) -> None:
        """Queue the log record for the writer thread (never blocks the caller)."""
        if not self.cache_service.redis_client:
            return
        # MED-216 : aux rafales, pousser chaque ligne d'accès et chaque INFO vers Valkey coûtait ~13 % du CPU
        # du process (et des écritures Valkey) : seuls WARNING et plus y vont (page admin Logs) ; stdout inchangé.
        if record.levelno <= logging.INFO or record.name == "uvicorn.access":
            return

        try:
            # Filter out HTTP request logs for specific endpoints to avoid recursion
            message = mask_text(record.getMessage())
            # Match HTTP method patterns like "GET /admin/logs", "POST /admin/logs", etc.
            http_patterns = [
                'GET /admin/logs', 'POST /admin/logs', 'PUT /admin/logs', 'DELETE /admin/logs',
                'PATCH /admin/logs', 'HEAD /admin/logs', 'OPTIONS /admin/logs',
                'GET /ping', 'POST /ping', 'HEAD /ping'
            ]
            if any(pattern in message for pattern in http_patterns):
                return

            # Get original levelname (strip whitespace if formatter added it)
            original_levelname = record.levelname.strip()

            # Create simple formatted message without modifying record
            dt = datetime.fromtimestamp(record.created, tz=ZoneInfo("Europe/Paris"))

            # Create log entry with just the raw message (no timestamp, level, or logger prefix)
            log_entry = {
                "timestamp": dt.isoformat(),
                "level": original_levelname,
                "logger": record.name,
                "message": message,  # Store only the raw log message
                "pathname": record.pathname,
                "lineno": record.lineno,
                "funcName": record.funcName,
            }

            # Add exception info if available
            if record.exc_info:
                log_entry["exception"] = mask_text(logging.Formatter().formatException(record.exc_info))

            self._queue.put_nowait((original_levelname, json.dumps(log_entry)))

        except Exception:
            # Silently ignore errors (queue full included) to avoid breaking the application
            pass

    def flush(self) -> None:
        """Wait until every queued line has been written (or dropped)."""
        if self._writer.is_alive():
            self._queue.join()

    def close(self) -> None:
        """Stop the writer thread after the pending lines, then close the connection."""
        try:
            if self._writer.is_alive():
                self._queue.put(None, timeout=1)
                self._writer.join(timeout=2)
            if self._client is not None:
                self._client.close()
        except Exception:
            pass
        finally:
            super().close()


def setup_logging(debug_sql: bool = False, cache_service: "CacheService | None" = None, redis_url: str | None = None) -> None:
    """Configure logging to write to file, stdout, and Redis.

    Args:
        debug_sql: If True, show SQLAlchemy query logs. If False, hide them.
        cache_service: Cache service instance for Redis logging. If None, Redis logging is disabled.
        redis_url: Redis URL for log storage. Required if cache_service is provided.
    """
    # Create log directory if it doesn't exist
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    # Define log format with centered levelname before module name
    # The levelname is centered to 10 characters in the LocalTimeFormatter.format() method
    log_format = "%(asctime)s - %(levelname)s - %(name)s - %(message)s"
    date_format = "%Y-%m-%d %H:%M:%S"

    # Create formatters with local timezone
    formatter = LocalTimeFormatter(log_format, datefmt=date_format)

    # Create SQL filter
    sql_filter = SQLAlchemyFilter(debug_sql=debug_sql)

    # File handler - writes to /logs/app.log
    file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(sql_filter)

    # Console handler - writes to stdout
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)
    console_handler.addFilter(sql_filter)

    # MED-288 : INFO pour tout ce qui n'est pas listé dans app_loggers. À DEBUG, les bibliothèques écrivaient dans
    # app.log les trames WebSocket (jeton Home Assistant), les en-têtes de réponse (cookies) et les paramètres SQL.
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    # Remove existing handlers to avoid duplicates
    root_logger.handlers.clear()

    # Add file and console handlers
    root_logger.addHandler(file_handler)
    root_logger.addHandler(console_handler)

    # Add Redis handler if cache service is available
    if cache_service and cache_service.redis_client and redis_url:
        redis_handler = RedisLogHandler(cache_service, redis_url)
        redis_handler.setLevel(logging.INFO)  # Only store INFO and above in Redis
        # Use a simple formatter for Redis (no centered levelname)
        redis_formatter = logging.Formatter(log_format, datefmt=date_format)
        redis_handler.setFormatter(redis_formatter)
        redis_handler.addFilter(sql_filter)
        root_logger.addHandler(redis_handler)

    # Configure all application loggers to propagate to root. uvicorn reste à INFO (MED-288) : à DEBUG, uvicorn.error
    # écrit la poignée de main WebSocket, cookie de session compris, même quand la connexion est refusée.
    app_loggers = {
        "src": logging.DEBUG,
        "uvicorn": logging.INFO,
        "uvicorn.access": logging.INFO,
        "uvicorn.error": logging.INFO,
        "fastapi": logging.DEBUG,
        "sqlalchemy": logging.DEBUG,
    }

    for logger_name, level in app_loggers.items():
        logger = logging.getLogger(logger_name)
        logger.handlers.clear()
        logger.setLevel(level)
        logger.propagate = True

    # uvicorn.error porte les lignes « WebSocket /chemin?… » que uvicorn.access ne voit pas
    for logger_name in ("uvicorn.access", "uvicorn.error", "httpx"):
        logging.getLogger(logger_name).addFilter(_URL_SECRETS_FILTER)

    # MED-164 : à DEBUG, SQLAlchemy fabrique un LogRecord par requête et par ligne de résultat, que
    # sql_filter jette ensuite (environ 6 % du temps actif de la boucle mesuré par py-spy en prod).
    # Sans DEBUG_SQL, seuls ses avertissements et erreurs sont produits.
    if not debug_sql:
        logging.getLogger("sqlalchemy").setLevel(logging.WARNING)

    debug_status = "enabled" if debug_sql else "disabled"
    redis_status = "enabled" if (cache_service and cache_service.redis_client) else "disabled"
    logging.info(
        "Logging configured - writing to %s, stdout, and Redis (SQL queries: %s, Redis logs: %s)",
        LOG_FILE,
        debug_status,
        redis_status,
    )
