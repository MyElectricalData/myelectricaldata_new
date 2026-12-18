"""Issue #241 : « 504 à la régénération du client_secret » (MED-141).

Cause mesurée en prod : `delete_pattern` fait un `SCAN` sans `count` (10 clés par aller-retour
dans Valkey). Sur ~317 000 clés, un motif prend ~65 s, soit plus que le `proxy-read-timeout`
nginx (60 s) : l'utilisateur voit un 504 alors que le handler continue, commit le nouveau
secret après coup, et le client local garde un secret mort.

Ce que ces tests figent :
- `delete_pattern` demande des pages de 1000 clés, pas de 10 ;
- une purge qui vise plusieurs motifs (un PDL, trois motifs ; un compte, N PDL) ne parcourt
  le keyspace qu'UNE fois ;
- `regenerate_secret` et `DELETE /accounts/me` commitent AVANT toute purge et répondent sans
  l'attendre (la purge passe en tâche de fond).

Les tests ne supposent aucun nom d'API du correctif : ils observent le faux Valkey (appels
SCAN et `count`) et l'ordre des événements commit / purge, via de vrais routeurs FastAPI.
"""

import asyncio
import math
from fnmatch import fnmatchcase
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from src.middleware import get_current_user, require_not_demo
from src.models.database import get_db
from src.routers import accounts, enedis
from src.services import cache_service
from src.services.cache import CacheService

PDL_A = "11111111111111"
PDL_B = "22222222222222"
PDL_AUTRE = "99999999999999"

# Page de SCAN visée par le correctif. Le défaut de Valkey (10) donne 65 s par motif sur la prod.
SCAN_COUNT_MIN = 1000
# Taille du keyspace simulé : assez gros pour que 10 clés par page ne passe pas inaperçu.
BRUIT = 5000


def budget_un_passage(n_cles: int) -> int:
    """Aller-retours SCAN d'un seul parcours du keyspace avec des pages de SCAN_COUNT_MIN."""
    return math.ceil(n_cles / SCAN_COUNT_MIN)


class FakeValkey:
    """Valkey minimal : keyspace, SCAN paginé par `count`, DELETE, journal d'événements.

    `round_trips` compte les allers-retours qu'un vrai SCAN ferait : tout le keyspace est
    parcouru à raison de `count` clés par appel (10 par défaut), quel que soit le motif.
    `gate` bloque le parcours tant qu'il n'est pas levé (purge « lente »).
    """

    def __init__(self, keys: list[str], events: list[str], gate: asyncio.Event | None = None) -> None:
        self.keys = set(keys)
        self.events = events
        self.gate = gate
        self.scans: list[dict[str, Any]] = []
        self.round_trips = 0

    def scan_iter(self, match: str = "*", count: int | None = None):  # type: ignore[no-untyped-def]
        return self._scan(match, count)

    async def _scan(self, match: str, count: int | None):  # type: ignore[no-untyped-def]
        self.events.append("scan")
        self.scans.append({"match": match, "count": count})
        self.round_trips += math.ceil(max(len(self.keys), 1) / (count or 10))
        if self.gate is not None:
            await self.gate.wait()
        for key in sorted(self.keys):
            if fnmatchcase(key, match):
                yield key.encode()

    async def delete(self, *keys: bytes | str) -> int:
        self.events.append("delete")
        names = {k.decode() if isinstance(k, bytes) else k for k in keys}
        gone = names & self.keys
        self.keys -= gone
        return len(gone)


class FakeDb:
    """Session minimale : PDL du compte, commit et delete journalisés."""

    def __init__(self, pdls: list[str], events: list[str]) -> None:
        self.pdls = [SimpleNamespace(usage_point_id=p) for p in pdls]
        self.events = events
        self.commit = AsyncMock(side_effect=lambda: events.append("commit"))
        self.delete = AsyncMock()

    async def execute(self, statement):  # type: ignore[no-untyped-def]
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: self.pdls))


def cles_du_keyspace() -> list[str]:
    """Clés de cache de deux PDL du compte, d'un PDL étranger, et du bruit pour la taille."""
    mesures = [
        f"consumption:detail:{PDL_A}:2026-01-01",
        f"production:daily:{PDL_A}:2026-01-01",
        f"{PDL_A}:contract",
        f"{PDL_A}:consumption_daily:end:2026-01-31:start:2026-01-01",
        f"{PDL_B}:contract",
        f"{PDL_B}:consumption_daily:end:2026-01-31:start:2026-01-01",
    ]
    etrangers = [f"consumption:detail:{PDL_AUTRE}:2026-01-01", f"{PDL_AUTRE}:contract", "logs:list:error"]
    bruit = [f"bruit:{i}" for i in range(BRUIT)]
    return mesures + etrangers + bruit


# Ce que les routes de compte purgent : les réponses entières (`{pdl}:*`), comme avant MED-141
# (les mesures `consumption:*:{pdl}` ne sont purgées que par DELETE /enedis/cache/{pdl}).
CLES_DU_COMPTE = {k for k in cles_du_keyspace() if k.startswith((f"{PDL_A}:", f"{PDL_B}:"))}


def make_user() -> SimpleNamespace:
    return SimpleNamespace(
        id="moi",
        email="moi@test",
        client_id="cli_moi",
        client_secret="ancien-secret",
        debug_mode=False,
    )


def make_app(db: FakeDb, user: SimpleNamespace) -> FastAPI:
    app = FastAPI()
    app.include_router(accounts.router)
    app.include_router(enedis.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_not_demo] = lambda: user
    return app


@pytest.fixture
def events() -> list[str]:
    return []


@pytest.fixture
def valkey(monkeypatch: pytest.MonkeyPatch, events: list[str]) -> FakeValkey:
    fake = FakeValkey(cles_du_keyspace(), events)
    monkeypatch.setattr(cache_service, "redis_client", fake)
    return fake


async def appel(app: FastAPI, method: str, path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, path)


async def appel_asgi_brut(
    app: FastAPI, method: str, path: str, reponse_envoyee: asyncio.Event, statut: list[int]
) -> None:
    """Appel ASGI qui signale le dernier octet de la réponse, avant la fin de l'application.

    httpx attend la fin de l'application (tâches de fond comprises) pour rendre la réponse : il
    ne peut pas dire si la réponse est partie AVANT la purge. Ici, `reponse_envoyee` est levé
    dès que le corps est entièrement envoyé, ce que nginx appelle « répondre ».
    """
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [(b"host", b"test")],
        "scheme": "http",
        "server": ("test", 80),
        "client": ("127.0.0.1", 1),
    }
    requete_donnee = False

    async def receive() -> dict[str, Any]:
        nonlocal requete_donnee
        if not requete_donnee:
            requete_donnee = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()  # pas de déconnexion simulée
        raise AssertionError("inatteignable")

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            statut.append(message["status"])
        elif message["type"] == "http.response.body" and not message.get("more_body"):
            reponse_envoyee.set()

    await app(scope, receive, send)


# --- delete_pattern : pages de SCAN -------------------------------------------------------


async def test_delete_pattern_scanne_par_pages_de_1000(valkey: FakeValkey) -> None:
    service = CacheService()
    service.redis_client = valkey  # type: ignore[assignment]

    supprimes = await service.delete_pattern(f"{PDL_A}:*")

    assert supprimes == 2
    assert [s["count"] for s in valkey.scans], "aucun SCAN lancé"
    assert all((s["count"] or 0) >= SCAN_COUNT_MIN for s in valkey.scans), (
        f"SCAN sans count suffisant (défaut Valkey = 10 clés par page) : {valkey.scans}"
    )
    assert valkey.round_trips <= budget_un_passage(len(cles_du_keyspace()))
    assert f"{PDL_B}:contract" in valkey.keys, "ne supprime que les clés du motif"


# --- DELETE /enedis/cache/{pdl} : trois motifs, un seul passage ---------------------------


async def test_delete_cache_trois_motifs_en_un_seul_passage(
    valkey: FakeValkey, events: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(enedis, "verify_pdl_ownership", AsyncMock(return_value=True))
    app = make_app(FakeDb([PDL_A], events), make_user())

    reponse = await appel(app, "DELETE", f"/enedis/cache/{PDL_A}")

    assert reponse.status_code == 200
    data = reponse.json()["data"]
    assert data["deleted_keys"] == 4, data
    assert not {k for k in valkey.keys if PDL_A in k and PDL_AUTRE not in k}, "reste des clés du PDL"
    assert f"consumption:detail:{PDL_AUTRE}:2026-01-01" in valkey.keys, "clé d'un autre PDL supprimée"
    assert f"{PDL_B}:contract" in valkey.keys
    assert all((s["count"] or 0) >= SCAN_COUNT_MIN for s in valkey.scans), valkey.scans
    assert valkey.round_trips <= budget_un_passage(len(cles_du_keyspace())), (
        f"{valkey.round_trips} aller-retours SCAN pour trois motifs : un seul passage attendu "
        f"({budget_un_passage(len(cles_du_keyspace()))} au plus)"
    )


async def test_delete_cache_commit_avant_purge(
    valkey: FakeValkey, events: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """La transaction de lecture du propriétaire doit être terminée avant le SCAN Valkey."""
    def verifier(*args):
        events.append("ownership")
        return True

    monkeypatch.setattr(enedis, "verify_pdl_ownership", AsyncMock(side_effect=verifier))
    app = make_app(FakeDb([PDL_A], events), make_user())

    reponse = await appel(app, "DELETE", f"/enedis/cache/{PDL_A}")

    assert reponse.status_code == 200
    assert {"ownership", "commit", "scan"}.issubset(events), f"étape manquante dans la purge : {events}"
    assert events.index("ownership") < events.index("commit") < events.index("scan"), f"ordre de purge incorrect : {events}"


async def test_delete_cache_acces_refuse_sans_scan(
    valkey: FakeValkey, events: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un refus de propriété doit interrompre la purge avant tout parcours du cache."""
    monkeypatch.setattr(enedis, "verify_pdl_ownership", AsyncMock(return_value=False))
    app = make_app(FakeDb([], events), make_user())

    reponse = await appel(app, "DELETE", f"/enedis/cache/{PDL_A}")

    assert reponse.json()["error"]["code"] == "ACCESS_DENIED", "le compte ne possède pas ce PDL"
    assert "scan" not in events, "la purge a parcouru le cache malgré le refus"


# --- regenerate_secret / suppression de compte : commit d'abord, réponse sans attendre ----

ROUTES_AVEC_PURGE = [
    pytest.param("POST", "/accounts/regenerate-secret", id="regenerate-secret"),
    pytest.param("DELETE", "/accounts/me", id="suppression-de-compte"),
]


@pytest.mark.parametrize(("method", "path"), ROUTES_AVEC_PURGE)
async def test_commit_avant_toute_purge(valkey: FakeValkey, events: list[str], method: str, path: str) -> None:
    app = make_app(FakeDb([PDL_A, PDL_B], events), make_user())

    reponse = await appel(app, method, path)

    assert reponse.status_code == 200
    assert "commit" in events and "scan" in events, events
    assert events.index("commit") < events.index("scan"), (
        f"la purge démarre avant le commit : {events}. Un 504 pendant la purge laisse alors le "
        "secret (ou le compte) changé après coup, sans que l'utilisateur le sache"
    )


@pytest.mark.parametrize(("method", "path"), ROUTES_AVEC_PURGE)
async def test_repond_sans_attendre_la_purge(
    monkeypatch: pytest.MonkeyPatch, events: list[str], method: str, path: str
) -> None:
    gate = asyncio.Event()
    lente = FakeValkey(cles_du_keyspace(), events, gate=gate)
    monkeypatch.setattr(cache_service, "redis_client", lente)
    db = FakeDb([PDL_A, PDL_B], events)
    app = make_app(db, make_user())
    reponse_envoyee = asyncio.Event()
    statut: list[int] = []

    tache = asyncio.create_task(appel_asgi_brut(app, method, path, reponse_envoyee, statut))
    try:
        try:
            await asyncio.wait_for(reponse_envoyee.wait(), timeout=2)
            repondu = True
        except TimeoutError:
            repondu = False
        evenements_a_la_reponse = list(events)
    finally:
        gate.set()  # libère la purge, que la réponse soit partie ou non
        await asyncio.wait_for(tache, timeout=10)

    assert repondu, "la réponse attend la fin de la purge (nginx coupe à 60 s : 504)"
    assert statut == [200]
    assert "commit" in evenements_a_la_reponse, evenements_a_la_reponse
    # la purge n'est pas abandonnée : elle finit après la réponse et vide les clés du compte
    assert not (lente.keys & CLES_DU_COMPTE), f"purge incomplète : {sorted(lente.keys & CLES_DU_COMPTE)}"
    assert f"{PDL_AUTRE}:contract" in lente.keys, "clé d'un autre compte supprimée"


async def test_regenerate_secret_rend_le_nouveau_secret(valkey: FakeValkey, events: list[str]) -> None:
    user = make_user()
    app = make_app(FakeDb([PDL_A, PDL_B], events), user)

    reponse = await appel(app, "POST", "/accounts/regenerate-secret")

    corps = reponse.json()
    assert corps["success"] is True
    assert user.client_secret != "ancien-secret"
    assert corps["data"] == {"client_id": "cli_moi", "client_secret": user.client_secret}


async def test_regenerate_secret_un_seul_passage_pour_tous_les_pdl(valkey: FakeValkey, events: list[str]) -> None:
    app = make_app(FakeDb([PDL_A, PDL_B], events), make_user())

    await appel(app, "POST", "/accounts/regenerate-secret")

    assert all((s["count"] or 0) >= SCAN_COUNT_MIN for s in valkey.scans), valkey.scans
    assert valkey.round_trips <= budget_un_passage(len(cles_du_keyspace())), (
        f"{valkey.round_trips} aller-retours SCAN pour 2 PDL : un seul passage attendu "
        f"({budget_un_passage(len(cles_du_keyspace()))} au plus)"
    )
    assert not (valkey.keys & CLES_DU_COMPTE)
