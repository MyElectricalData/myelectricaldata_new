"""Inscription et connexion sur le routeur des comptes."""

import os
import subprocess
import sys
from http.cookies import SimpleCookie
from pathlib import Path
from unittest.mock import ANY, AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from src.models import Base, User
from src.routers import accounts

IDENTIFIANTS = {"email": "test@example.com", "password": "Essai123456"}


@pytest.fixture
async def contexte(monkeypatch):
    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with moteur.begin() as connexion:
        await connexion.run_sync(Base.metadata.create_all)
    fabrique = async_sessionmaker(moteur, expire_on_commit=False)

    async def session_locale():
        async with fabrique() as session:
            yield session

    app = FastAPI()
    app.include_router(accounts.router)
    app.dependency_overrides[accounts.get_db] = session_locale
    envoi = AsyncMock()
    monkeypatch.setattr(accounts.email_service, "send_verification_email", envoi)
    monkeypatch.setattr(accounts.settings, "REQUIRE_CAPTCHA", False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, envoi, fabrique
    await moteur.dispose()


async def test_signup(contexte):
    client, envoi, _ = contexte
    reponse = await client.post("/accounts/signup", json=IDENTIFIANTS)
    assert reponse.status_code == 201
    corps = reponse.json()
    assert corps["success"] is True
    assert "client_id" in corps["data"]
    assert "client_secret" in corps["data"]
    envoi.assert_awaited_once_with(IDENTIFIANTS["email"], ANY)


async def test_signup_duplicate_email(contexte):
    client, envoi, fabrique = contexte
    premiere = await client.post("/accounts/signup", json=IDENTIFIANTS)
    assert premiere.json()["success"] is True
    doublon = await client.post("/accounts/signup", json=IDENTIFIANTS)
    assert doublon.status_code == 201
    assert doublon.json()["success"] is False
    assert doublon.json()["error"]["code"] == "USER_EXISTS"
    async with fabrique() as session:
        assert await session.scalar(select(func.count()).select_from(User)) == 1
    envoi.assert_awaited_once_with(IDENTIFIANTS["email"], ANY)


async def test_login(contexte):
    client, _, _ = contexte
    inscription = await client.post("/accounts/signup", json=IDENTIFIANTS)
    assert inscription.json()["success"] is True
    reponse = await client.post("/accounts/login", json=IDENTIFIANTS)
    assert reponse.status_code == 200
    assert reponse.json()["success"] is True
    cookie = SimpleCookie(reponse.headers["set-cookie"])["access_token"]
    assert cookie["httponly"]
    assert cookie.value
    assert cookie.value not in reponse.text
    assert "access_token" not in reponse.json()["data"]


@pytest.mark.parametrize("existant", [False, True], ids=["compte-inconnu", "mauvais-mot-de-passe"])
async def test_login_invalid_credentials(contexte, existant):
    client, _, _ = contexte
    if existant:
        inscription = await client.post("/accounts/signup", json=IDENTIFIANTS)
        assert inscription.json()["success"] is True
    reponse = await client.post("/accounts/login", json={**IDENTIFIANTS, "password": "Autre123456"})
    assert reponse.status_code == 200
    assert reponse.json()["success"] is False
    assert reponse.json()["error"]["code"] == "INVALID_CREDENTIALS"
    assert "set-cookie" not in reponse.headers


SONDE_SERVEUR = """
import asyncio
from httpx import ASGITransport, AsyncClient
from src.main import app

async def sonde():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for chemin in ("/accounts/signup", "/accounts/login"):
            print("STATUT", chemin, (await client.post(chemin, json={})).status_code)

asyncio.run(sonde())
"""


@pytest.mark.parametrize(("serveur", "statut"), [("true", 400), ("false", 404)], ids=["serveur", "client"])
def test_routes_montees_en_mode_serveur_seulement(serveur, statut):
    """`src.main` choisit ses routeurs à l'import : sous-processus. Un corps vide est refusé si la route existe."""
    termine = subprocess.run(
        [sys.executable, "-c", SONDE_SERVEUR], cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "SERVER_MODE": serveur, "DEBUG": "true"}, capture_output=True, text=True, timeout=120,
    )
    assert termine.returncode == 0, termine.stderr[-2000:]
    lignes = [ligne for ligne in termine.stdout.splitlines() if ligne.startswith("STATUT")]
    assert lignes == [f"STATUT /accounts/{route} {statut}" for route in ("signup", "login")]
