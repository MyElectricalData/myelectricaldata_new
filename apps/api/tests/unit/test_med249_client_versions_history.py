"""MED-249 lot 3 : historique quotidien agrégé des versions de clients (aucune donnée par compte)."""

from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import Base, User, UserClientVersion
from src.models.client_version_daily import ClientVersionDaily
from src.routers import admin
from src.services import client_version_history as hist
from src.services import scheduler

MAINTENANT = datetime(2026, 12, 17, 15, 0, tzinfo=timezone.utc)
JOUR = MAINTENANT.date()


@pytest.fixture
async def session():
    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with moteur.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(moteur, expire_on_commit=False)() as s:
        yield s
    await moteur.dispose()


async def comptes(session, n):
    users = [
        User(email=f"h{i}@example.test", hashed_password="h", client_id=f"h{i}", client_secret=f"s{i}", is_active=True)
        for i in range(n)
    ]
    session.add_all(users)
    await session.flush()
    return users


def vu(user, famille, version, quand):
    return UserClientVersion(
        user_id=user.id, family=famille, version=version, user_agent=f"{famille}/{version}", first_seen=quand, last_seen=quand
    )


async def lignes(session, jour=None):
    q = select(ClientVersionDaily.day, ClientVersionDaily.family, ClientVersionDaily.version, ClientVersionDaily.users)
    if jour is not None:
        q = q.where(ClientVersionDaily.day == jour)
    return sorted(tuple(r) for r in (await session.execute(q)).all())


async def test_instantane_compte_les_comptes_vus_dans_la_journee(session):
    a, b, c, d = await comptes(session, 4)
    session.add_all(
        [
            vu(a, "MyElectricalData-Client", "2.53.0", MAINTENANT - timedelta(hours=1)),
            vu(b, "MyElectricalData-Client", "2.53.0", MAINTENANT.replace(hour=0, minute=0)),  # minuit UTC inclus
            vu(c, "HomeAssistant", "2026.12.2", MAINTENANT - timedelta(hours=3)),
            vu(d, "MyElectricalData-Client", "2.22.0", MAINTENANT - timedelta(days=1)),  # hier : pas aujourd'hui
        ]
    )
    await session.commit()
    assert await hist.snapshot_day(session, now=MAINTENANT) == 2
    assert await lignes(session) == [
        (JOUR, "HomeAssistant", "2026.12.2", 1),
        (JOUR, "MyElectricalData-Client", "2.53.0", 2),
    ]


async def test_instantane_idempotent_et_mis_a_jour_dans_la_journee(session):
    a, b = await comptes(session, 2)
    session.add_all([vu(a, "MyElectricalData-Client", "2.52.1", MAINTENANT - timedelta(hours=2))])
    await session.commit()
    await hist.snapshot_day(session, now=MAINTENANT)
    await hist.snapshot_day(session, now=MAINTENANT)
    assert await lignes(session) == [(JOUR, "MyElectricalData-Client", "2.52.1", 1)]
    # le compte passe en 2.53.0 dans la journée, un autre apparaît : la ligne du jour suit, sans doublon
    ligne = (await session.execute(select(UserClientVersion))).scalar_one()
    ligne.version = "2.53.0"
    session.add(vu(b, "MyElectricalData-Client", "2.53.0", MAINTENANT))
    await session.commit()
    await hist.snapshot_day(session, now=MAINTENANT + timedelta(minutes=10))
    assert await lignes(session) == [(JOUR, "MyElectricalData-Client", "2.53.0", 2)]


async def test_jours_passes_intacts_et_purge(session):
    (a,) = await comptes(session, 1)
    hier, vieux = JOUR - timedelta(days=1), JOUR - timedelta(days=hist.RETENTION_DAYS + 1)
    session.add_all(
        [
            ClientVersionDaily(day=hier, family="MyElectricalData-Client", version="2.52.1", users=5),
            ClientVersionDaily(day=vieux, family="MyElectricalData-Client", version="2.0.1", users=9),
            vu(a, "MyElectricalData-Client", "2.53.0", MAINTENANT),
        ]
    )
    await session.commit()
    await hist.snapshot_day(session, now=MAINTENANT)
    assert await lignes(session) == [
        (hier, "MyElectricalData-Client", "2.52.1", 5),  # le compte a été revu aujourd'hui : hier reste figé
        (JOUR, "MyElectricalData-Client", "2.53.0", 1),
    ]


async def test_historique_par_famille(session):
    session.add_all(
        [
            ClientVersionDaily(day=JOUR - timedelta(days=40), family="MyElectricalData-Client", version="2.40.0", users=3),
            ClientVersionDaily(day=JOUR - timedelta(days=1), family="MyElectricalData-Client", version="2.9.0", users=4),
            ClientVersionDaily(day=JOUR - timedelta(days=1), family="MyElectricalData-Client", version="2.52.1", users=7),
            ClientVersionDaily(day=JOUR, family="MyElectricalData-Client", version="2.53.0", users=2),
            ClientVersionDaily(day=JOUR, family="HomeAssistant", version="2026.12.2", users=30),
        ]
    )
    await session.commit()
    data = await hist.history(session, "MyElectricalData-Client", days=30, today=JOUR)
    assert data == {
        "family": "MyElectricalData-Client",
        "days": 30,
        "versions": ["2.53.0", "2.52.1", "2.9.0"],  # de la plus récente à la plus ancienne
        "points": [
            {"day": (JOUR - timedelta(days=1)).isoformat(), "versions": {"2.9.0": 4, "2.52.1": 7}},
            {"day": JOUR.isoformat(), "versions": {"2.53.0": 2}},
        ],
    }


async def test_route_historique(session):
    session.add(ClientVersionDaily(day=date.today(), family="HomeAssistant", version="2026.12.2", users=3))
    await session.commit()
    rep = await admin.get_client_versions_history(current_user=None, db=session, family="HomeAssistant")
    assert rep.success and rep.data["days"] == 30
    assert rep.data["points"][-1]["versions"] == {"2026.12.2": 3}


def test_route_historique_bornee():
    route = next(r for r in admin.router.routes if getattr(r, "path", "") == "/admin/client-versions/history")
    params = {p.name: p for p in route.dependant.query_params}
    bornes = {type(m).__name__: m for m in params["days"].field_info.metadata}
    assert bornes["Ge"].ge == 1 and bornes["Le"].le == hist.RETENTION_DAYS


def test_tache_du_leader():
    assert "snapshot_client_versions_task" in scheduler.start_background_tasks.__code__.co_names
