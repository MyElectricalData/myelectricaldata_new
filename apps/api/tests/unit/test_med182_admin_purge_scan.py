"""MED-182 : les parcours SCAN des routes admin doivent rester sous le timeout nginx.

Avec 10 clés par page ou un parcours par motif et par PDL, le keyspace de production
prend trop de temps à parcourir. Les purges restent synchrones et leurs compteurs exacts.
Le faux Valkey mesure les allers-retours indépendamment des lectures et des suppressions.
"""

import math
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from types import SimpleNamespace
from typing import Any

import pytest
from redis.exceptions import RedisError

from src.logging_config import LOG_LEVELS, log_list_key
from src.routers import admin

SCAN_COUNT_MIN = 1000
PDLS = ("11111111111111", "22222222222222", "33333333333333")
AUTRE = "99999999999999"


def budget_un_passage(n_cles: int) -> int:
    return math.ceil(n_cles / SCAN_COUNT_MIN)


class FakeValkey:
    """SCAN simule le coût du keyspace entier, même lorsque MATCH filtre les résultats."""

    def __init__(self, values: dict[str, str | bytes]) -> None:
        self.values = dict(values)
        self.scans: list[dict[str, Any]] = []
        self.round_trips = 0
        self.reads = 0
        self.fail_scan = False
        self.fail_delete = False

    @property
    def keys(self) -> set[str]:
        return set(self.values)

    def scan_iter(self, match: str = "*", count: int | None = None):  # type: ignore[no-untyped-def]
        return self._scan(match, count)

    async def _scan(self, match: str, count: int | None):  # type: ignore[no-untyped-def]
        self.scans.append({"match": match, "count": count})
        self.round_trips += math.ceil(max(len(self.values), 1) / (count or 10))
        if self.fail_scan:
            raise RedisError("scan indisponible")
        for key in sorted(self.values):
            if fnmatchcase(key, match):
                yield key.encode()

    async def delete(self, *keys: str | bytes) -> int:
        if self.fail_delete:
            raise RedisError("delete indisponible")
        names = {key.decode() if isinstance(key, bytes) else key for key in keys}
        deleted = names & self.keys
        for key in deleted:
            del self.values[key]
        return len(deleted)

    async def get(self, key: str | bytes) -> str | bytes | None:
        self.reads += 1
        return self.values.get(key.decode() if isinstance(key, bytes) else key)

    async def mget(self, keys: Any, *args: Any) -> list[str | bytes | None]:
        items = (keys, *args) if args or isinstance(keys, (str, bytes)) else keys
        return [await self.get(key) for key in items]


class FakeDb:
    def __init__(self, user: Any = None) -> None:
        self.user = user
        self.pdls = [SimpleNamespace(id=f"id-{p}", usage_point_id=p, name=f"nom-{p}") for p in PDLS]

    async def execute(self, statement: Any) -> Any:
        return SimpleNamespace(
            scalar_one_or_none=lambda: self.user,
            scalar=lambda: 0,
            scalars=lambda: SimpleNamespace(all=lambda: self.pdls),
            all=lambda: [],  # GROUP BY des versions de clients (MED-249)
        )


@pytest.fixture
def contexte(monkeypatch: pytest.MonkeyPatch) -> tuple[FakeValkey, FakeDb, Any]:
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    values: dict[str, str | bytes] = {f"bruit:{i}": "x" for i in range(5000)}
    for pdl in (*PDLS, AUTRE):
        for genre in ("consumption", "production"):
            for type_ in ("daily", "detail"):
                for jour in ("01", "02"):
                    values[f"{genre}:{type_}:{pdl}:2026-01-{jour}"] = "x"
        for genre in ("blacklist", "fail"):
            values[f"enedis:{genre}:{pdl}:2026-01-01"] = "x"
    values.update(
        {
            f"consumption:detail:daily:{PDLS[0]}:2026-01-01": "x",
            f"consumption:reading_type:{PDLS[0]}": "x",
            f"consumption:max_power:{PDLS[0]}:2026-01-01": "x",
            f"consumption:max_power_unit:{PDLS[0]}": "x",
            f"production:detail:daily:{PDLS[0]}:2026-01-01": "x",
            f"production:reading_type:{PDLS[0]}": "x",
            f"consumption:yearly:{PDLS[0]}:2026": "x",
            f"production:yearly:{PDLS[0]}:2026": "x",
            f"rate_limit:u1:/ping:cached:{today}": b"3",
            f"rate_limit:u1:/ping:no_cache:{today}": "2",
            f"rate_limit:u2:/contract:cached:{today}": "5",
            f"rate_limit:u2:/contract:no_cache:{today}": b"7",
            "rate_limit:u1:/ping:cached:2000-01-01": "99",
            "autre:cle": "x",
        }
    )
    for level in LOG_LEVELS[:3]:
        values[log_list_key(level)] = "liste"
    fake = FakeValkey(values)
    monkeypatch.setattr(admin.cache_service, "redis_client", fake)
    user = SimpleNamespace(id="cible", email="cible@example.test", admin_data_sharing=True)
    return fake, FakeDb(user), SimpleNamespace(id="admin", email="admin@example.test")


ROUTES = ["user-cache", "blacklist", "consumption", "production", "all", "stats", "cache-stats", "logs"]


async def appeler(route: str, db: FakeDb, utilisateur: Any) -> Any:
    if route == "user-cache":
        return await admin.clear_user_cache(user_id="cible", current_user=utilisateur, db=db)
    if route == "blacklist":
        return await admin.clear_user_blacklist(user_id="cible", current_user=utilisateur, db=db)
    if route == "consumption":
        return await admin.clear_all_consumption_cache(current_user=utilisateur, db=db)
    if route == "production":
        return await admin.clear_all_production_cache(current_user=utilisateur, db=db)
    if route == "all":
        return await admin.clear_all_cache(current_user=utilisateur, db=db)
    if route == "stats":
        # Les utilisateurs des compteurs n'ont pas besoin de détails pour les totaux.
        db.user = None
        return await admin.get_global_stats(current_user=utilisateur, db=db)
    if route == "cache-stats":
        return await admin.get_user_cache_stats(user_id="cible", current_user=utilisateur, db=db)
    return await admin.clear_logs(level=None, current_user=utilisateur)


def attendues(route: str, keys: set[str]) -> set[str]:
    user_patterns = [
        f"{genre}:{type_}:{pdl}:*"
        for pdl in PDLS
        for genre in ("consumption", "production")
        for type_ in ("detail", "detail:daily", "daily")
    ]
    user_patterns += [f"consumption:max_power:{pdl}:*" for pdl in PDLS]
    user_patterns += [f"{genre}:reading_type:{pdl}" for pdl in PDLS for genre in ("consumption", "production")]
    user_patterns += [f"consumption:max_power_unit:{pdl}" for pdl in PDLS]
    patterns = {
        "user-cache": user_patterns,
        "blacklist": [f"enedis:{genre}:{pdl}:*" for pdl in PDLS for genre in ("blacklist", "fail")],
        "consumption": [
            f"consumption:{genre}:*" for genre in ("detail", "daily", "yearly", "max_power", "max_power_unit")
        ],
        "production": [f"production:{genre}:*" for genre in ("detail", "daily", "yearly")],
        "all": [
            f"{genre}:{type_}:*"
            for genre, types in (
                ("consumption", ("detail", "daily", "yearly", "max_power", "max_power_unit")),
                ("production", ("detail", "daily", "yearly")),
            )
            for type_ in types
        ],
        "logs": [log_list_key(level) for level in LOG_LEVELS],
    }
    return {key for key in keys if any(fnmatchcase(key, pattern) for pattern in patterns[route])}


def verifier_comportement(route: str, response: Any, initial: set[str], fake: FakeValkey) -> None:
    assert response.success is True, response
    if route == "stats":
        assert response.data["today_api_calls"] == {"cached": 8, "no_cache": 9, "total": 17}
        assert response.data["endpoint_stats"]["/ping"] == {"cached": 3, "no_cache": 2, "total": 5}
        assert response.data["endpoint_stats"]["/contract"] == {"cached": 5, "no_cache": 7, "total": 12}
        assert fake.keys == initial
    elif route == "cache-stats":
        assert response.data["pdl_count"] == 3
        assert response.data["cache_stats"] == [
            {
                "pdl_id": f"id-{pdl}",
                "usage_point_id": pdl,
                "name": f"nom-{pdl}",
                "consumption_daily": 2,
                "consumption_detail": 2,
                "production_daily": 2,
                "production_detail": 2,
            }
            for pdl in PDLS
        ]
        assert fake.keys == initial
    else:
        deleted = attendues(route, initial)
        assert deleted
        field = "deleted_count" if route == "logs" else "deleted_keys"
        assert response.data[field] == len(deleted)
        assert fake.keys == initial - deleted


class TestComportement:
    @pytest.mark.parametrize("route", ROUTES)
    async def test_resultats_exacts(self, contexte: tuple[FakeValkey, FakeDb, Any], route: str) -> None:
        fake, db, utilisateur = contexte
        initial = fake.keys
        response = await appeler(route, db, utilisateur)
        verifier_comportement(route, response, initial, fake)

    @pytest.mark.parametrize("operation", ["scan", "delete"])
    async def test_panne_valkey_logs(self, contexte: tuple[FakeValkey, FakeDb, Any], operation: str) -> None:
        fake, db, utilisateur = contexte
        # Une erreur DELETE est toujours observable, même si le parcours legacy disparaît.
        if operation == "scan":
            fake.fail_scan = True
        else:
            fake.fail_delete = True
        response = await appeler("logs", db, utilisateur)
        if operation == "scan" and not fake.scans:
            assert response.success is True
        else:
            assert response.success is False
            assert response.error.code == "LOG_CLEAR_ERROR"


class TestUnSeulParcours:
    @pytest.mark.parametrize("route", ROUTES)
    async def test_scan_borne(self, contexte: tuple[FakeValkey, FakeDb, Any], route: str) -> None:
        fake, db, utilisateur = contexte
        initial = fake.keys
        response = await appeler(route, db, utilisateur)
        verifier_comportement(route, response, initial, fake)
        if route != "logs":
            assert fake.scans, "aucun SCAN observé"
        assert len(fake.scans) <= 1, f"{len(fake.scans)} parcours SCAN : {fake.scans}"
        assert all((scan["count"] or 0) >= SCAN_COUNT_MIN for scan in fake.scans), fake.scans
        assert fake.round_trips <= budget_un_passage(len(initial)) + 1, fake.round_trips
