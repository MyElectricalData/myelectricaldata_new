"""Client local de décembre avec passerelle en mémoire et catalogue à prix connus."""

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.config import settings
from src.models import PDL, Base, EnergyOffer, EnergyProvider, User
from src.models.client_mode import ConsumptionData, ContractData, DataGranularity
from src.models.tempo_day import TempoColor, TempoDay
from src.routers.pdl import PDLUpdateSelectedOffer, update_pdl_selected_offer
from src.services import statistics, sync
from src.services.custom_offers import CUSTOM_PROVIDER_ID
from src.services.exporters import home_assistant, victoriametrics
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.statistics import StatisticsService

PRM = "12345678901234"
PARIS = ZoneInfo("Europe/Paris")
TODAY = date(2026, 12, 15)
DAYS = tuple(TODAY - timedelta(days=i) for i in range(9, 0, -1))
PLAGES = {"ranges": ["23:00-07:00"]}
TEMPO = {"blue_hc": 0.1, "blue_hp": 0.2, "white_hc": 0.3, "white_hp": 0.4, "red_hc": 0.5, "red_hp": 0.6}

# Option annoncée, offre sélectionnée, option effective après synchronisation.
CAS = [
    *((option, "TEMPO", "TEMPO") for option in ("BASE", "HC_HP", None, "TEMPO", "BTINFMU4")),
    *((option, "HC_HP", "HC_HP") for option in ("BASE", "TEMPO", "HC_HP")),
    ("HC_HP", "HC_NUIT_WEEKEND", "HC_NUIT_WEEKEND"),
    ("HC_HP", "BASE", "HC_HP"),
    ("TEMPO", "BASE", "TEMPO"),
    ("HC_HP", "BASE_WEEKEND", "HC_HP"),
    ("BASE", "BASE", "BASE"),
    ("HC_HP", "saisie", "BASE"),
    *((option, None, option) for option in ("BASE", "HC_HP", "TEMPO")),
]
CROISEMENTS = pytest.mark.parametrize(
    "option,offre,profil", [pytest.param(*cas, id=f"{cas[0] or 'absente'}-offre-{cas[1] or 'aucune'}") for cas in CAS]
)


def couleur(jour: date) -> str:
    return ("blue", "red", "white")[(DAYS[-1] - jour).days % 3]


def puissance(heure: int) -> int:
    return {22: 2000, 6: 3000}.get(heure, 1000)


async def releves(db: AsyncSession, jour: date, heures: range = range(24), *, quotidien: bool = True) -> None:
    champs = {"usage_point_id": PRM, "date": jour}
    if quotidien:
        db.add(ConsumptionData(**champs, granularity=DataGranularity.DAILY, value=27000))
    for heure in heures:
        for minute in (0, 30):
            db.add(
                ConsumptionData(
                    **champs,
                    granularity=DataGranularity.DETAILED,
                    interval_start=f"{heure:02}:{minute:02}",
                    value=puissance(heure),
                    raw_data={"p": "PT30M"},
                )
            )
    await db.commit()


def tarif_horaire(jour: date, heure: int, profil: str, offre: str | None, *, carte: bool = False) -> tuple[str, float]:
    """Prix et série attendus à l'heure civile, y compris au changement de couleur à 6 h.

    Les six séries Tempo de Home Assistant (et le capteur de coût qui les relit) sont toujours découpées à 22 h-6 h.
    La carte Linky, le résumé et VictoriaMetrics (`carte`) suivent les plages du PDL, sauf offre Tempo choisie.
    """
    creuse = heure < 7 or heure >= 23
    if (offre if carte else profil) == "TEMPO":
        creuse = heure < 6 or heure >= 22
    if profil == "HC_NUIT_WEEKEND":
        # Nuit de l'offre, 23 h-6 h, et non celle du compteur (MED-311)
        creuse = heure < 6 or heure >= 23 or jour.weekday() >= 5
    periode = "hc" if creuse else "hp"
    tag = "base" if profil == "BASE" else periode
    if profil == "TEMPO":
        tag = f"{couleur(jour - timedelta(days=int(heure < 6)))}_{periode}"
    if offre in ("BASE", "saisie", "BASE_WEEKEND") or profil == "BASE":
        prix = 0.15 if offre == "BASE_WEEKEND" and jour.weekday() >= 5 else 0.25
    elif profil == "TEMPO":
        prix = TEMPO[tag]
    else:
        prix = 0.2 if creuse else 0.3
    return tag, prix


class DateFixe(date):
    @classmethod
    def today(cls) -> date:
        return TODAY


class Horloge(datetime):
    instant = datetime.combine(TODAY, time(12), PARIS)

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:
        return cls.instant.astimezone(tz) if tz else cls.instant.replace(tzinfo=None)


@dataclass
class Client:
    db: AsyncSession
    user: User
    pdl: PDL
    contrat: ContractData
    service: sync.SyncService
    adapter: MagicMock

    async def choisir(self, offre: str | None) -> None:
        resultat = await update_pdl_selected_offer(
            self.pdl.id, PDLUpdateSelectedOffer(selected_offer_id=offre), self.user, self.db
        )
        assert resultat.success, resultat
        await self.verifier_plages()

    async def synchroniser(self, option: str | None, partage: bool = False, identifiant: str = PRM) -> None:
        distant = {"usage_point_id": identifiant, "pricing_option": option, "subscribed_power": 9, "offpeak_hours": PLAGES}
        if partage:
            self.pdl.shared_owner_id = "proprietaire"
            await self.db.commit()
            self.adapter.get_shared_pdls.return_value = [dict(distant, owner_id="proprietaire")]
            resultat = await self.service.sync_shared_pdls(set())
            assert resultat["synced"] == [identifiant]
        else:
            self.adapter.get_usage_points.return_value = {"usage_points": [distant]}
            await self.service.sync_pdl_list(self.user.id)
        await self.db.refresh(self.pdl)

    async def verifier_plages(self) -> None:
        for ligne in (self.pdl, self.contrat):
            await self.db.refresh(ligne)
            assert ligne.offpeak_hours == {"ranges": ["23:00-07:00"]}


@pytest.fixture(name="client")
async def client_local(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Client]:
    sync.invalidate_pdl_list_cache()
    monkeypatch.setattr(settings, "SERVER_MODE", False)
    for module in (home_assistant, statistics, victoriametrics):
        monkeypatch.setattr(module, "date", DateFixe)
        monkeypatch.setattr(module, "datetime", Horloge)
    monkeypatch.setattr(sync, "datetime", Horloge)
    adapter = MagicMock(get_usage_points=AsyncMock(), get_shared_pdls=AsyncMock())
    monkeypatch.setattr(sync, "get_med_adapter", lambda: adapter)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            user = User(id="client", email="client@example.invalid", hashed_password="x", client_id="id", client_secret="x")
            db.add_all([user, EnergyProvider(id="edf", name="EDF"), EnergyProvider(id=CUSTOM_PROVIDER_ID, name="Mes prix")])
            await db.flush()
            tarifs = {
                "TEMPO": {f"tempo_{tag}": prix for tag, prix in TEMPO.items()},
                "BASE": {"base_price": 0.25},
                "saisie": {"base_price": 0.25},
                "BASE_WEEKEND": {"base_price": 0.25, "base_price_weekend": 0.15},
                "HC_HP": {"hc_price": 0.2, "hp_price": 0.3},
                "HC_NUIT_WEEKEND": {"hc_price": 0.2, "hp_price": 0.3},
            }
            for offre, prix in tarifs.items():
                db.add(
                    EnergyOffer(
                        id=offre,
                        provider_id=CUSTOM_PROVIDER_ID if offre == "saisie" else "edf",
                        name="Tarif Bleu" if offre in ("BASE", "HC_HP") else offre,
                        offer_type="BASE" if offre == "saisie" else offre,
                        subscription_price=10,
                        power_kva=9,
                        **prix,
                    )
                )
            await db.flush()
            pdl = PDL(
                id="pdl", user_id=user.id, usage_point_id=PRM, subscribed_power=9, pricing_option="HC_HP", offpeak_hours=PLAGES
            )
            contrat = ContractData(usage_point_id=PRM, subscribed_power=9, pricing_option="BTINFMU4", offpeak_hours=PLAGES)
            db.add_all([pdl, contrat])
            for jour in (DAYS[0] - timedelta(days=1), *DAYS):
                db.add(
                    TempoDay(
                        id=jour.isoformat(), date=datetime.combine(jour, time(), UTC), color=TempoColor(couleur(jour).upper())
                    )
                )
            await db.commit()
            yield Client(db, user, pdl, contrat, sync.SyncService(db), adapter)
    finally:
        sync.invalidate_pdl_list_cache()
        await engine.dispose()


Series = dict[str, list[dict[str, Any]]]


@dataclass
class Mesures:
    carte: dict[str, Any]
    capteurs: dict[str, float]
    resume: dict[str, float] | None
    lignes: list[str]
    conso: Series
    cout: Series


async def mesurer(db: AsyncSession) -> Mesures:
    ha = HomeAssistantExporter({})
    stats = StatisticsService(db)
    mqtt = MagicMock(publish=AsyncMock())
    await ha._export_linky_card_stats(mqtt, stats, db, PRM)
    attributs = [
        json.loads(appel.kwargs["payload"]) for appel in mqtt.publish.await_args_list if appel.args[0].endswith("/attributes")
    ]
    carte = next((bloc for bloc in attributs if "dailyweek_HC" in bloc), {})
    mqtt.publish.reset_mock()
    await ha._export_cost_sensors(mqtt, stats, db, PRM)
    capteurs = {
        appel.args[0].removeprefix("homeassistant/sensor/myelectricaldata_").removesuffix(f"/{PRM}/state"): float(
            appel.kwargs["payload"]
        )
        for appel in mqtt.publish.await_args_list
        if appel.args[0].endswith("/state")
    }
    resume = await ha._get_hp_hc_summary(db, PRM, TODAY)
    vm = victoriametrics.VictoriaMetricsExporter({"url": "http://example.invalid"})
    lignes = await vm._build_hchp_stats_lines(db, PRM, 1)
    conso = await ha._get_consumption_statistics_by_tariff(db, PRM)
    return Mesures(carte, capteurs, resume, lignes, conso, await ha._get_cost_statistics_by_tariff(db, PRM, conso))
