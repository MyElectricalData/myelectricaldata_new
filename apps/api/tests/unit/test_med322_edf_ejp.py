"""MED-322, calendrier EDF EJP par saison, transport httpx simulé et SQLite en mémoire."""

import logging
from collections.abc import AsyncIterator, Iterator
from datetime import date, timedelta

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.models.base import Base
from src.models.ejp_day import EjpDay
from src.services.edf_ejp import EDFEjpService

TODAY = date(2026, 1, 15)
SAISONS = [(date(annee, 11, 1), date(annee + 1, 3, 31)) for annee in range(2019, 2026)]


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with moteur.begin() as connexion:
            await connexion.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[EjpDay.__table__]))
        async with async_sessionmaker(moteur, expire_on_commit=False)() as session:
            yield session
    finally:
        await moteur.dispose()


def jours(debut: date, fin: date) -> Iterator[date]:
    for i in range((fin - debut).days + 1):
        yield debut + timedelta(days=i)


def bornes(requete: httpx.Request) -> tuple[date, date]:
    params = requete.url.params
    return date.fromisoformat(params["dateApplicationBorneInf"]), date.fromisoformat(params["dateApplicationBorneSup"])


class FakeEDF:
    """EDF annonce NON_EJP par défaut, même pour les jours futurs encore inconnus."""

    def __init__(self, calendrier: dict[date, str] | None = None, *, refus: bool = False) -> None:
        self.calendrier = calendrier or {}
        self.refus = refus
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.refus:
            return httpx.Response(403, html="<!DOCTYPE html><title>Accès refusé</title>")
        if not request.headers.get("application-origine-controlee") or not request.headers.get("situation-usage"):
            return httpx.Response(400, json={"errors": ["En-têtes manquants"]})

        calendrier = [
            {"dateApplication": jour.isoformat(), "statut": self.calendrier.get(jour, "NON_EJP")}
            for jour in jours(*bornes(request))
        ]
        option = {"option": "EJP", "calendrier": calendrier}
        return httpx.Response(200, json={"errors": [], "content": {"options": [option]}})

    def service(self) -> EDFEjpService:
        return EDFEjpService(transport=httpx.MockTransport(self.handler))


async def test_une_requete_par_saison_depuis_novembre_2019(db: AsyncSession) -> None:
    edf = FakeEDF()
    resultat = await edf.service().update_ejp_cache(db, today=TODAY)
    assert resultat["errors"] == []
    assert sorted(bornes(r) for r in edf.requests) == SAISONS
    for requete in edf.requests:
        assert requete.method == "GET"
        assert requete.url.copy_with(query=None) == httpx.URL(
            "https://api-commerce.edf.fr/commerce/activet/v1/calendrier-jours-effacement"
        )
        assert requete.url.params["option"] == "EJP"
        assert requete.url.params["identifiantConsommateur"] == "src"
        assert requete.headers["application-origine-controlee"]
        assert requete.headers["situation-usage"]


async def test_cache_jusqua_aujourdhui_inclus(db: AsyncSession) -> None:
    """Le NON_EJP renvoyé pour demain ne doit pas figer son tarif."""
    edf = FakeEDF({TODAY: "EJP"})
    await edf.service().update_ejp_cache(db, today=TODAY)
    lignes = (await db.execute(select(EjpDay))).scalars().all()
    assert {ligne.date for ligne in lignes} == {
        jour for debut, fin in SAISONS for jour in jours(debut, min(fin, TODAY))
    }
    for ligne in lignes:
        assert ligne.id == ligne.date.isoformat()
        assert ligne.is_peak is (ligne.date == TODAY)


async def test_hors_periode_ejp_ignore(db: AsyncSession) -> None:
    """Même dans la plage demandée, ce statut ne vaut pas NON_EJP."""
    hier = TODAY - timedelta(days=1)
    edf = FakeEDF({hier: "HORS_PERIODE_EJP"})
    await edf.service().update_ejp_cache(db, today=TODAY)
    assert await db.get(EjpDay, TODAY.isoformat()) is not None
    assert await db.get(EjpDay, hier.isoformat()) is None


async def test_refus_html_arrete_la_passe(db: AsyncSession, caplog: pytest.LogCaptureFixture) -> None:
    edf = FakeEDF(refus=True)
    with caplog.at_level(logging.WARNING):
        resultat = await edf.service().update_ejp_cache(db, today=TODAY)
    assert isinstance(resultat["errors"], list) and resultat["errors"]
    assert len(edf.requests) == 1
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


@pytest.mark.parametrize(
    "aujourdhui,attendues",
    [(TODAY, [SAISONS[-1]]), (date(2026, 7, 15), [])],
    ids=["saison en cours uniquement", "aucun appel en juillet"],
)
async def test_historique_complet(db: AsyncSession, aujourdhui: date, attendues: list[tuple[date, date]]) -> None:
    for debut, fin in SAISONS:
        for jour in jours(debut, min(fin, aujourdhui)):
            db.add(EjpDay(id=jour.isoformat(), date=jour, is_peak=False))
    await db.commit()

    edf = FakeEDF()
    resultat = await edf.service().update_ejp_cache(db, today=aujourdhui)
    assert resultat["errors"] == []
    assert [bornes(r) for r in edf.requests] == attendues


async def test_refus_repete_signale_une_seule_fois(db: AsyncSession, caplog: pytest.LogCaptureFixture) -> None:
    """Un refus qui dure n'écrit pas un avertissement par heure ; une réussite réarme le signalement"""
    edf = FakeEDF(refus=True)
    service = edf.service()
    with caplog.at_level(logging.WARNING):
        for refus in (True, True, False, True):
            edf.refus = refus
            await service.update_ejp_cache(db, today=TODAY)
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 2
