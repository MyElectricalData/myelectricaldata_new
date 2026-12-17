"""Micro-cache (Valkey) de GET /api/pdl, par compte, pour les appelants client_secret (MED-240).

Rafale de 07:00Z du 16/12 : /api/pdl 385 requêtes lentes sur 486 et 34 x 500, pools PG pleins. Les clients < 2.30
listent leurs PDL à chaque synchro ; servie depuis Valkey, la liste ne prend aucune connexion PG.

- Réservé aux requêtes authentifiées par client_secret (``request.state.auth_method``) : le front web (JWT)
  lit toujours la base, une invalidation oubliée ne peut pas lui montrer une liste périmée.
- TTL court (TTL_SECONDS) : borne toute écriture que l'invalidation ne voit pas (mises à jour en masse
  d'energy_offers, synchro, routes admin d'un autre compte).
- Invalidation par compte : ``invalidate`` incrémente la version du compte (``pdl:list:ver:<id>``), qui fait
  partie de la clé. Un calcul lancé avant l'invalidation écrit sous l'ancienne version : jamais relu.
- Valkey absent ou en erreur : pas de cache, lecture directe en base, sans erreur.
"""

from .cache import cache_service

PREFIX = "pdl:list"
TTL_SECONDS = 15
# La version survit largement aux entrées (TTL_SECONDS) ; à son expiration elle repart de 0 sans entrée vivante
VERSION_TTL_SECONDS = 86_400


def _version_key(user_id: object) -> str:
    return f"{PREFIX}:ver:{user_id}"


def _entry_key(user_id: object, version: str) -> str:
    return f"{PREFIX}:{user_id}:v{version}"


async def read(user_id: object) -> tuple[str | None, bytes | None]:
    """(version lue, corps JSON en cache ou None). Version None = pas de cache possible (Valkey absent ou KO)."""
    client = cache_service.redis_client
    if client is None:
        return None, None
    try:
        raw = await client.get(_version_key(user_id))
        version = raw.decode() if isinstance(raw, bytes) else str(raw or 0)
        body = await client.get(_entry_key(user_id, version))
    except Exception as e:
        cache_service.warn_valkey("lecture liste PDL", e, PREFIX)
        return None, None
    return version, body if isinstance(body, bytes) else None


async def store(user_id: object, version: str | None, body: bytes) -> None:
    """Range la liste calculée sous la version lue AVANT le calcul."""
    client = cache_service.redis_client
    if client is None or version is None:
        return
    try:
        await client.setex(_entry_key(user_id, version), TTL_SECONDS, body)
    except Exception as e:
        cache_service.warn_valkey("écriture liste PDL", e, PREFIX)


async def invalidate(user_id: object) -> None:
    """À appeler APRÈS le commit d'une écriture qui change la liste des PDL du compte."""
    client = cache_service.redis_client
    if client is None:
        return
    try:
        await client.incr(_version_key(user_id))
        await client.expire(_version_key(user_id), VERSION_TTL_SECONDS)
    except Exception as e:
        cache_service.warn_valkey("invalidation liste PDL", e, PREFIX)
