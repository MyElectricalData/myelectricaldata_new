"""Préférence locale : modèle, validation et persistance des routes client."""

from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import JSON
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.middleware import get_current_user
from src.models import User
from src.models.database import get_db
from src.routers.accounts_client import router


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(User.__table__.create)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        user = User(email="local@example.test", hashed_password="x", client_id="local", client_secret="x")
        db.add(user)
        await db.commit()
        app = FastAPI()
        app.include_router(router)

        async def current_user():
            await db.refresh(user)
            return user

        async def database():
            yield db

        app.dependency_overrides[get_current_user] = current_user
        app.dependency_overrides[get_db] = database
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
            yield http
    await engine.dispose()


def test_user_analysis_period_column():
    column = User.__table__.columns.get("analysis_period")
    assert column is not None, "colonne analysis_period absente"
    assert isinstance(column.type, JSON)
    assert column.nullable
    assert column.default is None or column.default.arg is None


async def test_get_default_and_put_delete_persist(client):
    response = await client.get("/accounts/analysis-period")
    assert response.status_code == 200
    body = response.json()  # enveloppe APIResponse : error et timestamp toujours présents
    assert (body["success"], body["data"]) == (True, {"analysis_period": None})
    period = {"preset": "custom", "custom_date": {"day": 13, "month": 10}}
    assert (await client.put("/accounts/analysis-period", json=period)).status_code == 200
    assert (await client.get("/accounts/analysis-period")).json()["data"]["analysis_period"] == period
    assert (await client.delete("/accounts/analysis-period")).status_code == 200
    assert (await client.get("/accounts/analysis-period")).json()["data"]["analysis_period"] is None


@pytest.mark.parametrize("payload", [
    {"preset": "unknown"},
    {"preset": "custom", "custom_date": None},
    {"preset": "custom", "custom_date": {"day": 1, "month": 0}},
    {"preset": "custom", "custom_date": {"day": 1, "month": 13}},
], ids=["preset", "missing-date", "month-zero", "month-thirteen"])
async def test_invalid_period_rejected(client, payload):
    assert (await client.put("/accounts/analysis-period", json=payload)).status_code == 422


@pytest.mark.parametrize("payload,expected", [
    ({"preset": "custom", "custom_date": {"day": 31, "month": 9}}, {"preset": "custom", "custom_date": {"day": 30, "month": 9}}),
    ({"preset": "custom", "custom_date": {"day": 30, "month": 2}}, {"preset": "custom", "custom_date": {"day": 28, "month": 2}}),
    ({"preset": "rolling", "custom_date": {"day": 13, "month": 10}}, {"preset": "rolling", "custom_date": None}),
    ({"preset": "calendar", "custom_date": {"day": 13, "month": 10}}, {"preset": "calendar", "custom_date": None}),
    ({"preset": "tempo", "custom_date": {"day": 13, "month": 10}}, {"preset": "tempo", "custom_date": None}),
], ids=["september", "february", "rolling", "calendar", "tempo"])
async def test_normalization_is_persisted(client, payload, expected):
    assert (await client.put("/accounts/analysis-period", json=payload)).status_code == 200
    assert (await client.get("/accounts/analysis-period")).json()["data"]["analysis_period"] == expected
