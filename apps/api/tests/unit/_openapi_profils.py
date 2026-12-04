"""Fixtures et outils communs aux tests de visibilité OpenAPI."""

import re
from contextlib import contextmanager

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.config import settings
from src.main import app
from src.models import Base, Role, User
from src.models.database import get_db
from src.models.seed import init_default_roles_and_permissions
from src.services.openapi_filter import documented_routes
from src.utils.auth import create_access_token

METHODES = {"get", "post", "put", "patch", "delete", "trace"}
PROFILS = ("user", "visitor", "moderator", "role_admin", "admin_email", "admin_column", "demo")


def operations(spec):
    return {(m.upper(), chemin) for chemin, item in spec["paths"].items()
            for m in item if m.lower() in METHODES}


def routes_documentees():
    # Même parcours que le filtre : en FastAPI 0.165+, `app.routes` ne voit pas les routeurs inclus
    return documented_routes(app)


def chemin_reel(chemin):
    return re.sub(r"\{[^}]+\}", "123", chemin)


@contextmanager
def handlers_remplaces():
    async def stub(**_):
        raise HTTPException(status_code=418)

    routes = routes_documentees()
    originaux = [(route, route.dependant.call) for route in routes]
    try:
        for route, _ in originaux:
            route.dependant.call = stub
        yield
    finally:
        for route, appel in originaux:
            route.dependant.call = appel


@pytest.fixture
async def contexte(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_EMAILS", "boss@example.org")
    monkeypatch.setattr(settings, "REQUIRE_EMAIL_VERIFICATION", False)
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        await init_default_roles_and_permissions(db)
        roles = {r.name: r.id for r in (await db.execute(select(Role))).scalars()}
        users = {}
        for nom in PROFILS:
            email = {"admin_email": "boss@example.org", "demo": "demo@myelectricaldata.fr"}.get(nom, f"{nom}@example.org")
            user = User(email=email, hashed_password="x", client_id=f"client-{nom}", client_secret=f"secret-{nom}",
                        email_verified=True, is_admin=nom == "admin_column",
                        role_id=roles.get({"role_admin": "admin"}.get(nom, nom)))
            db.add(user)
            users[nom] = user
        await db.commit()
        tokens = {nom: create_access_token({"sub": user.id}) for nom, user in users.items()}

    async def base_test():
        async with sessions() as db:
            yield db

    ancien_override = app.dependency_overrides.get(get_db)
    ancien_schema = app.openapi_schema
    app.dependency_overrides[get_db] = base_test
    host = settings.allowed_hosts[0]
    host = host.replace("*", "test")
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"http://{host}") as client:
            assert (await client.get("/ping")).status_code == 200
            assert (await client.get("/openapi.json")).status_code == 200
            yield client, tokens, users
    finally:
        if ancien_override is None:
            app.dependency_overrides.pop(get_db, None)
        else:
            app.dependency_overrides[get_db] = ancien_override
        app.openapi_schema = ancien_schema
        await engine.dispose()


def entetes(tokens, profil):
    return {"Authorization": f"Bearer {tokens[profil]}"} if profil != "anonymous" else {}


async def spec_pour(contexte, profil):
    client, tokens, _ = contexte
    reponse = await client.get("/openapi.json", headers=entetes(tokens, profil))
    assert reponse.status_code == 200
    return reponse.json()
