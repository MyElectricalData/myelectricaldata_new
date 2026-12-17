"""Contrat des statistiques et de la liste des clients en administration."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from src.models import Base, User, UserClientVersion
from src.routers import admin


@pytest.fixture
async def contexte(monkeypatch):
    monkeypatch.setattr(admin, "APP_VERSION", "2.50.0")
    monkeypatch.setattr(admin.cache_service, "redis_client", None)
    monkeypatch.setattr(admin.rate_limiter, "get_usage_stats", AsyncMock(return_value={}))
    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with moteur.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(moteur, expire_on_commit=False)() as session:
        yield session, moteur
    await moteur.dispose()


def utilisateur(i):
    return User(
        email=f"med249-{i}@example.test",
        hashed_password="hash",
        client_id=f"med249-id-{i}",
        client_secret=f"med249-secret-{i}",
        is_active=True,
    )


def client(user, famille, version, date):
    return UserClientVersion(
        user_id=user.id,
        family=famille,
        version=version,
        user_agent=f"{famille}/{version}",
        first_seen=date,
        last_seen=date,
    )


async def test_liste_et_tri(contexte):
    session, _ = contexte
    a, b = utilisateur(1), utilisateur(2)
    session.add_all([a, b])
    await session.flush()
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    session.add_all(
        [client(a, "MyElectricalData-Client", "1.0", t), client(a, "HomeAssistant", "2.50.0", t + timedelta(days=1))]
    )
    await session.commit()
    data = (await admin.list_users(current_user=a, db=session)).data["users"]
    lignes = {u["id"]: u["clients"] for u in data}
    assert lignes[b.id] == []
    assert [x["family"] for x in lignes[a.id]] == ["HomeAssistant", "MyElectricalData-Client"]
    assert lignes[a.id][0]["up_to_date"] is True and lignes[a.id][0]["ambiguous"] is False
    assert lignes[a.id][0]["comparable"] is False  # HomeAssistant : sa version n'est pas celle de la passerelle
    assert lignes[a.id][1]["up_to_date"] is False and lignes[a.id][1]["ambiguous"] is True
    assert lignes[a.id][1]["comparable"] is True
    assert (
        datetime.fromisoformat(lignes[a.id][0]["last_seen"].replace("Z", "+00:00")).date()
        == (t + timedelta(days=1)).date()
    )


@pytest.mark.parametrize("nombre", [1, 20])
async def test_une_requete_clients(contexte, nombre):
    session, moteur = contexte
    users = [utilisateur(i) for i in range(nombre)]
    session.add_all(users)
    await session.flush()
    t = datetime.now(timezone.utc)
    session.add_all([client(u, famille, "1", t) for u in users for famille in ("Client", "Autre")])
    await session.commit()
    requetes = []

    def compter(conn, cursor, statement, parameters, context, executemany):
        if "user_client_versions" in statement.lower():
            requetes.append(statement)

    event.listen(moteur.sync_engine, "before_cursor_execute", compter)
    try:
        await admin.list_users(current_user=users[0], db=session)
        assert len(requetes) == 1
    finally:
        event.remove(moteur.sync_engine, "before_cursor_execute", compter)


async def test_statistiques(contexte):
    session, _ = contexte
    a, b, c = [utilisateur(i) for i in range(3)]
    session.add_all([a, b, c])
    await session.flush()
    t = datetime.now(timezone.utc)
    session.add_all(
        [
            client(a, "MyElectricalData-Client", "2.49.2", t),
            client(a, "HomeAssistant", "2024.12.1", t),
            client(b, "MyElectricalData-Client", "2.49.2", t),
            client(c, "MyElectricalData-Client", "1.0", t),
        ]
    )
    await session.commit()
    data = (await admin.get_global_stats(current_user=a, db=session)).data
    assert "total_users" in data
    assert data["client_versions"] == {
        "latest": "2.50.0",
        "days": None,
        "families": [
            {
                "family": "MyElectricalData-Client",
                "users": 3,
                "versions": [
                    {"version": "2.49.2", "users": 2, "up_to_date": False, "ambiguous": False, "comparable": True},
                    {"version": "1.0", "users": 1, "up_to_date": False, "ambiguous": True, "comparable": True},
                ],
            },
            {
                "family": "HomeAssistant",
                "users": 1,
                "versions": [
                    {"version": "2024.12.1", "users": 1, "up_to_date": False, "ambiguous": False, "comparable": False}
                ],
            },
        ],
    }


async def test_statistiques_versions_de_la_plus_recente_a_la_plus_ancienne(contexte):
    """L'ordre suit le numéro de version, pas le nombre de comptes ni l'ordre alphabétique (2.9 < 2.50)."""
    session, _ = contexte
    users = [utilisateur(i) for i in range(6)]
    session.add_all(users)
    await session.flush()
    t = datetime.now(timezone.utc)
    versions = ["2.9.0", "2.9.0", "2.9.0", "", "2.50.1", "2.50.0"]
    session.add_all([client(u, "MyElectricalData-Client", v, t) for u, v in zip(users, versions)])
    await session.commit()
    data = (await admin.get_global_stats(current_user=users[0], db=session)).data
    (famille,) = data["client_versions"]["families"]
    assert [(v["version"], v["users"]) for v in famille["versions"]] == [
        ("2.50.1", 1),
        ("2.50.0", 1),
        ("2.9.0", 3),
        ("", 1),
    ]


async def test_statistiques_vides(contexte):
    session, _ = contexte
    data = (await admin.get_global_stats(current_user=utilisateur(99), db=session)).data
    assert "total_users" in data
    assert data["client_versions"] == {"latest": "2.50.0", "days": None, "families": []}


async def test_statistiques_clients_vus_depuis_n_jours(contexte):
    """client_days ne garde que les lignes vues dans la fenêtre ; sans lui, tout (comportement d'avant)."""
    session, _ = contexte
    a, b, c = [utilisateur(i) for i in range(3)]
    session.add_all([a, b, c])
    await session.flush()
    now = datetime.now(timezone.utc)
    session.add_all(
        [
            client(a, "MyElectricalData-Client", "2.53.0", now - timedelta(hours=2)),
            client(b, "MyElectricalData-Client", "2.22.0", now - timedelta(days=10)),
            client(c, "HomeAssistant", "2026.1.0", now - timedelta(days=60)),
        ]
    )
    await session.commit()

    def vues(data):
        return {(f["family"], v["version"]) for f in data["families"] for v in f["versions"]}

    tout = (await admin.get_global_stats(current_user=a, db=session)).data["client_versions"]
    assert tout["days"] is None and len(vues(tout)) == 3
    sept = (await admin.get_global_stats(current_user=a, db=session, client_days=7)).data["client_versions"]
    assert sept["days"] == 7
    assert vues(sept) == {("MyElectricalData-Client", "2.53.0")}
    assert sept["families"][0]["users"] == 1
    trente = (await admin.get_global_stats(current_user=a, db=session, client_days=30)).data["client_versions"]
    assert vues(trente) == {("MyElectricalData-Client", "2.53.0"), ("MyElectricalData-Client", "2.22.0")}


def test_client_days_borne():
    """Paramètre de requête borné (1 à 365 jours) : FastAPI rejette le reste en 422."""
    route = next(r for r in admin.router.routes if getattr(r, "path", "") == "/admin/stats")
    params = {p.name: p for p in route.dependant.query_params}
    assert "client_days" in params
    champ = params["client_days"].field_info
    bornes = {type(m).__name__: m for m in champ.metadata}
    assert bornes["Ge"].ge == 1 and bornes["Le"].le == 365

