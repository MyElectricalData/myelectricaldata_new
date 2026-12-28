"""Montage HTTP et base isolée pour les tests MED-287."""

import importlib
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import bcrypt
import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

import src
from src.config import settings
from src.models import Base, EmailVerificationToken, PasswordResetToken, User
from src.models.database import get_db, make_engine
from src.routers import accounts
from src.services import auth_cache, auth_cache_stats, cache_service

EMAIL = "compte@example.com"
MDP = "MotDePasse123"
CLIENT = "client-med287"
SECRET = "secret-med287"
RESET = "jeton-reinitialisation"
BEARER = {"authorization": f"Bearer {SECRET}"}


@pytest.fixture(scope="module")
def application():
    # La collecte peut avoir déjà importé src.main en mode client.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings, "SERVER_MODE", True)
        patch.setattr(settings, "ALLOWED_HOSTS", "test")
        patch.setattr(src, "main", None, raising=False)
        patch.setitem(sys.modules, "src.main", None)
        del sys.modules["src.main"]
        yield importlib.import_module("src.main").app


@pytest.fixture(params=["sqlite", "postgres"])
def url_base(request):
    if request.param == "postgres":
        return request.getfixturevalue("postgres_url")
    return "sqlite+aiosqlite:///:memory:"


@dataclass
class Banc:
    http: httpx.AsyncClient
    engine: AsyncEngine
    sessions: async_sessionmaker

    async def poster(self, route, *, headers=None, **champs):
        return await self.http.post(
            "/accounts/" + route, content=json.dumps(champs, ensure_ascii=True).encode("ascii"),
            headers={"content-type": "application/json", **(headers or {})},
        )


@pytest.fixture
async def banc(url_base, application, monkeypatch):
    monkeypatch.setattr(settings, "REQUIRE_CAPTCHA", False)
    monkeypatch.setattr(settings, "REQUIRE_EMAIL_VERIFICATION", False)
    monkeypatch.setattr(accounts, "email_service", AsyncMock(spec=accounts.email_service))
    monkeypatch.setattr(cache_service, "redis_client", None)
    monkeypatch.setattr(auth_cache, "auth_cache", {})
    auth_cache_stats.reset()
    engine = make_engine(url_base)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def session():
        async with sessions() as db:
            yield db

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
        async with sessions() as db:
            user = User(email=EMAIL, client_id=CLIENT, client_secret=SECRET, is_active=True, email_verified=True,
                        hashed_password=bcrypt.hashpw(MDP.encode(), bcrypt.gensalt(rounds=4)).decode())
            db.add(user)
            await db.flush()
            fin = datetime.now(UTC) + timedelta(hours=1)
            db.add_all([PasswordResetToken(user_id=user.id, token=RESET, expires_at=fin),
                        EmailVerificationToken(user_id=user.id, token="verification", expires_at=fin)])
            await db.commit()
        monkeypatch.setitem(application.dependency_overrides, get_db, session)
        transport = httpx.ASGITransport(app=application, raise_app_exceptions=False)
        # Un navigateur ne déclenche pas l'écriture asynchrone de la version client.
        async with httpx.AsyncClient(transport=transport, base_url="http://test", headers={"user-agent": "Mozilla/5.0"}) as http:
            yield Banc(http, engine, sessions)
    finally:
        auth_cache_stats.reset()
        await engine.dispose()


def corps(reponse):
    """Compare aussi la présence et le format de l'horodatage, variable entre deux requêtes."""
    donnees = reponse.json()
    if "timestamp" in donnees:
        datetime.fromisoformat(donnees["timestamp"])
        donnees["timestamp"] = "<horodatage>"
    return donnees


def meme_reponse(reponse, temoin):
    assert reponse.status_code == temoin.status_code, (reponse.text, temoin.text)
    assert corps(reponse) == corps(temoin), (reponse.text, temoin.text)
