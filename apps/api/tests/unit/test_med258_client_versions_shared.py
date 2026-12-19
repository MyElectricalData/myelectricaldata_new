"""MED-258 : dédoublonnage des versions entre workers et borne des écritures en base."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.requests import Request

from src.models import Base, UserClientVersion, database
from src.services import client_versions as cv
from src.services.cache import cache_service


class FauxValkey:
    def __init__(self):
        self.cles = {}
        self.appels = []
        self.px = {}

    async def set(self, name, value, ex=None, px=None, nx=False, **kw):
        if px is not None:
            self.px[name] = px
            ex = -(-px // 1000)  # durée en secondes, arrondie au-dessus
        self.appels.append(("set", name, nx, ex))
        if nx and name in self.cles:
            return None
        self.cles[name] = (value, ex)
        return True

    async def get(self, name):
        self.appels.append(("get", name))
        return self.cles.get(name, (None, None))[0]

    async def delete(self, *names):
        self.appels.append(("delete", *names))
        return sum(self.cles.pop(name, None) is not None for name in names)


@pytest.fixture
async def contexte(monkeypatch):
    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with moteur.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    fabrique = async_sessionmaker(moteur, expire_on_commit=False)
    monkeypatch.setattr(database, "async_session_maker", fabrique)
    valkey = FauxValkey()
    monkeypatch.setattr(cache_service, "redis_client", valkey)
    requetes = []

    def journaliser(conn, cursor, statement, parameters, context, executemany):
        requetes.append(statement)

    event.listen(moteur.sync_engine, "before_cursor_execute", journaliser)
    try:
        yield fabrique, valkey, requetes
    finally:
        await moteur.dispose()


@pytest.fixture(autouse=True)
async def throttle(contexte):
    cv.reset_throttle()
    yield
    await cv.drain()


def capturer(uid="u1", ua="Client/1"):
    requete = Request({
        "type": "http", "method": "GET", "path": "/", "query_string": b"", "headers": [(b"user-agent", ua.encode())]
    })
    cv.capture_client_version(requete, SimpleNamespace(id=uid))


def insertions(requetes):
    return sum(sql.lower().startswith("insert into user_client_versions ") for sql in requetes)


async def lignes(fabrique):
    async with fabrique() as session:
        return (await session.scalars(select(UserClientVersion))).all()


async def test_deux_workers(contexte):
    _, valkey, requetes = contexte
    capturer()
    await cv.drain()
    cv.reset_throttle()
    capturer()
    await cv.drain()

    cle = "client_version:u1:Client:1"
    assert insertions(requetes) == 1, "le second worker a réécrit la version"
    assert valkey.appels.count(("set", cle, True, 3600)) == 2, "chaque worker doit tenter le SET NX EX"
    assert valkey.cles[cle][1] == 3600, "la clé doit expirer après une heure"


async def test_changement_version(contexte):
    fabrique, _, requetes = contexte
    for ua in ("Client/1", "Client/2"):
        capturer(ua=ua)
        await cv.drain()
    assert insertions(requetes) == 2
    assert [ligne.version for ligne in await lignes(fabrique)] == ["2"]

    cv.reset_throttle()
    capturer(ua="Client/2")
    await cv.drain()
    assert insertions(requetes) == 2, "le second worker a réécrit la nouvelle version"


@pytest.mark.parametrize("panne", ["absent", "exception"])
async def test_valkey_indisponible_garde_le_throttle(contexte, monkeypatch, panne):
    _, valkey, requetes = contexte
    if panne == "absent":
        monkeypatch.setattr(cache_service, "redis_client", None)
    else:
        monkeypatch.setattr(valkey, "set", AsyncMock(side_effect=ConnectionError("Valkey indisponible")))
    capturer()
    await cv.drain()
    assert insertions(requetes) == 0, "aucune écriture sans réservation Valkey"
    assert cv.should_record("u1", cv.parse_client_ua("Client/1")) is False, "le throttle local doit rester actif"


async def test_echec_pg_libere_la_cle(contexte, monkeypatch):
    _, valkey, _ = contexte
    cle = "client_version:u1:Client:1"

    def panne():
        raise RuntimeError("base indisponible")

    monkeypatch.setattr(database, "async_session_maker", panne)
    capturer()
    await cv.drain()
    assert ("set", cle, True, 3600) in valkey.appels, "réservation Valkey absente"
    assert ("delete", cle) in valkey.appels and cle not in valkey.cles, "réservation non libérée après échec"
    assert cv.should_record("u1", cv.parse_client_ua("Client/1")) is True, "la capture doit pouvoir être retentée"


async def test_file_pleine(contexte):
    fabrique, valkey, _ = contexte
    capacite = cv.WRITE_QUEUE_MAX
    utilisateurs = {f"u{i}" for i in range(capacite + 20)}
    for i in range(capacite + 20):
        capturer(f"u{i}")
    await cv.drain()

    ecrites = await lignes(fabrique)
    assert len(ecrites) == capacite, "la rafale doit remplir la file jusqu'à sa borne"
    info = cv.parse_client_ua("Client/1")
    retentes = {uid for uid in utilisateurs if cv.should_record(uid, info)}
    assert len(retentes) == 20
    assert retentes == utilisateurs - {ligne.user_id for ligne in ecrites}
    attendues = {f"client_version:{ligne.user_id}:{ligne.family}:{ligne.version}" for ligne in ecrites}
    assert {cle for cle in valkey.cles if cle.startswith("client_version:")} == attendues
    assert {appel[1] for appel in valkey.appels if appel[0] == "set"} == attendues, "réservation pour une capture perdue"


async def test_un_seul_ecrivain(contexte, monkeypatch):
    fabrique, _, _ = contexte
    actives = maximum = 0

    @asynccontextmanager
    async def session_comptee():
        nonlocal actives, maximum
        async with fabrique() as session:
            actives += 1
            maximum = max(maximum, actives)
            try:
                await asyncio.sleep(0.01)
                yield session
            finally:
                actives -= 1

    monkeypatch.setattr(database, "async_session_maker", session_comptee)
    for i in range(10):
        capturer(f"u{i}")
    await cv.drain()
    assert maximum == 1, "plusieurs sessions d'écriture ouvertes simultanément"
    assert len(await lignes(fabrique)) == 10, "les dix captures doivent être écrites"


async def test_capture_sans_io_synchrone(contexte):
    _, valkey, requetes = contexte
    capturer()
    assert valkey.appels == [], "Valkey appelé avant de rendre la main"
    assert requetes == [], "requête SQL exécutée avant de rendre la main"


async def test_reservation_alignee_sur_la_capture(contexte, monkeypatch):
    """Revue MED-258 : la clé expire une heure après la CAPTURE, pas après l'écriture retardée par la file."""
    fabrique, valkey, requetes = contexte
    horloge = [1000.0]
    monkeypatch.setattr(cv, "_clock", lambda: horloge[0])
    cle = "client_version:u1:Client:1"

    capturer()  # capture à t = 1000 s, l'écrivain ne part qu'au prochain await
    horloge[0] = 1005.0  # la file a retardé la réservation de 5 s
    await cv.drain()
    assert insertions(requetes) == 1
    assert valkey.px[cle] == 3_595_000, "la clé doit expirer à capture + 1 h, en même temps que le throttle"

    # Une heure après la capture : le throttle laisse passer ET la clé a expiré (Valkey l'aurait retirée).
    valkey.cles.pop(cle)
    horloge[0] = 4600.0
    capturer()
    await cv.drain()
    assert insertions(requetes) == 2, "l'appel de l'heure suivante doit être écrit, pas reporté d'une heure"


def test_reservation_minimale():
    assert cv._shared_ttl_ms(None) == 3_600_000
    ancienne = cv._clock() - 10 * 3600
    assert cv._shared_ttl_ms(ancienne) == 1000, "une capture très ancienne garde une réservation d'une seconde"
