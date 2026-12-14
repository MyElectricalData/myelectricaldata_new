"""MED-240 : la session de get_db est rendue dès la fin de la route, avant l'envoi de la réponse.

Depuis FastAPI 0.118, la sortie d'une dépendance `yield` (scope « request » par défaut) s'exécute APRÈS l'envoi de la
réponse : la session restait `idle in transaction` après le dernier SELECT, pendant la sérialisation et l'envoi
(banc de la rafale : ~85 sessions idle in transaction après les correctifs A et B). `Depends(get_db, scope="function")`
la ferme au retour de la route. Exception voulue : les flux SSE d'export lisent et écrivent la session APRÈS le
return (générateur de StreamingResponse), ils gardent le scope « request ».

Observation au point de consommation : ordre réel des événements ASGI (`http.response.start`) et de la fermeture de
la session, sur les vraies routes.
"""

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.middleware import get_current_user
from src.models import Base, User
from src.models.database import get_db, make_engine

# Routes dont le générateur SSE utilise la session de la requête après le return
ROUTES_SSE = {
    "/export/configs/{config_id}/run/stream",
    "/export/configs/{config_id}/ha-statistics/import/stream",
}


def scopes_de_get_db(dependant: Any) -> set[str | None]:
    trouves: set[str | None] = set()
    for sub in dependant.dependencies:
        if sub.call is get_db:
            trouves.add(sub.scope)
        trouves |= scopes_de_get_db(sub)
    return trouves


def toutes_les_routes() -> list[APIRoute]:
    """Routes de TOUS les routeurs (modes client et serveur confondus) et routes propres à l'application."""
    import importlib
    import pkgutil

    import src.routers
    from src.main import app

    routes: list[Any] = [r for r in app.routes if isinstance(r, APIRoute)]
    for info in pkgutil.iter_modules(src.routers.__path__):
        module = importlib.import_module(f"src.routers.{info.name}")
        router = getattr(module, "router", None)
        if router is not None:
            routes.extend(r for r in router.routes if isinstance(r, APIRoute))
    return routes


def test_toutes_les_routes_rendent_la_session_avant_la_reponse_sauf_les_flux_sse():
    garde_request: set[str] = set()
    sans_scope_function: list[str] = []
    routes = toutes_les_routes()
    assert len(routes) > 150, f"{len(routes)} routes seulement : la garde ne voit pas tous les routeurs"
    for route in routes:
        if not isinstance(route, APIRoute):
            continue
        scopes = scopes_de_get_db(route.dependant)
        if not scopes:
            continue
        if scopes == {"function"}:
            continue
        if route.path in ROUTES_SSE and scopes <= {"request", None}:
            garde_request.add(route.path)
        else:
            sans_scope_function.append(f"{route.path} {sorted(map(str, scopes))}")
    assert not sans_scope_function, "get_db tenu jusqu'à l'envoi de la réponse : " + ", ".join(sans_scope_function)
    assert garde_request == ROUTES_SSE, "les flux SSE doivent garder la session après le return"


@pytest.fixture
async def maker(tmp_path) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'med240-scope.db'}")
    try:
        async with engine.begin() as connexion:
            await connexion.run_sync(Base.metadata.create_all)
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


def app_observee(router: Any, maker: async_sessionmaker[AsyncSession], evenements: list[str], user: Any = None):
    app = FastAPI()
    app.include_router(router, prefix="/api")

    async def db_observee() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            try:
                yield session
            finally:
                evenements.append("session fermee")

    app.dependency_overrides[get_db] = db_observee
    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user

    async def asgi(scope, receive, send):
        async def send_observe(message):
            if message["type"] == "http.response.start":
                evenements.append("reponse envoyee")
            if message["type"] == "http.response.body" and not message.get("more_body"):
                evenements.append("fin du corps")
            await send(message)

        await app(scope, receive, send_observe)

    return asgi


async def test_une_route_ordinaire_ferme_la_session_avant_d_envoyer_la_reponse(maker):
    from src.routers import pdl

    evenements: list[str] = []
    user = SimpleNamespace(id="u1", email="a@test", is_admin=False)
    transport = httpx.ASGITransport(app=app_observee(pdl.router, maker, evenements, user))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        reponse = await client.get("/api/pdl")
    assert reponse.status_code == 200
    assert evenements.index("session fermee") < evenements.index("reponse envoyee"), evenements


async def test_le_flux_sse_d_export_garde_la_session_jusqu_a_la_fin_du_flux(maker, monkeypatch):
    from src.models.client_mode import ExportConfig, ExportType
    from src.models.pdl import PDL
    from src.routers import export
    from src.services.exporters import home_assistant

    async with maker() as db:
        db.add(User(id="u1", email="a@test", hashed_password="x", client_id="cid", client_secret="s" * 64))
        db.add(PDL(user_id="u1", usage_point_id="12345678901234", is_active=True))
        db.add(ExportConfig(id="c1", name="HA", export_type=ExportType.HOME_ASSISTANT, config={}, is_enabled=True,
                            usage_point_ids=None))
        await db.commit()

    evenements: list[str] = []

    async def export_complet(self, db, usage_point_ids, progress_callback):
        await asyncio.sleep(0.05)
        evenements.append("export avec la session de la requete")
        return {"consumption": 1, "errors": []}

    monkeypatch.setattr(home_assistant.HomeAssistantExporter, "__init__", lambda self, config: None)
    monkeypatch.setattr(home_assistant.HomeAssistantExporter, "run_full_export_with_progress", export_complet)
    transport = httpx.ASGITransport(app=app_observee(export.router, maker, evenements))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        reponse = await client.get("/api/export/configs/c1/run/stream")
    assert "event: complete" in reponse.text, reponse.text
    assert evenements.index("export avec la session de la requete") < evenements.index("session fermee"), evenements
    async with maker() as db:
        cfg = await db.get(ExportConfig, "c1")
        assert cfg is not None and cfg.last_export_status == "success", "la mise à jour du statut doit aboutir"
