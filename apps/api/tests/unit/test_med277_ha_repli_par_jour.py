"""MED-277, choix de la courbe ou du relevé quotidien pour chaque jour exporté vers Home Assistant."""

import logging
from collections.abc import AsyncIterator, Iterable
from datetime import date, datetime, time, timedelta, tzinfo
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.adapters.enedis_format import v5_to_2026
from src.models.client_mode import ConsumptionData, DataGranularity, ProductionData
from src.models.tempo_day import TempoColor, TempoDay
from src.services.exporters import home_assistant
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.tariff import TariffProfile
from src.services.sync import SyncService

PDL = "12345678901234"
PARIS = ZoneInfo("Europe/Paris")
NIGHT = [(22 * 60, 6 * 60)]
HEURES_CREUSES = (*range(6), 22, 23)
HEURES_PLEINES = range(6, 22)
JOURNEE = range(24)
Modele = type[ConsumptionData] | type[ProductionData]
Serie = list[dict[str, Any]]


def decembre(jour: int) -> date:
    return date(2026, 12, jour)


@pytest.fixture(autouse=True)
def horloge(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    maintenant = datetime.combine(getattr(request, "param", decembre(19)), time(8), tzinfo=PARIS)

    class DateFigee(date):
        @classmethod
        def today(cls) -> date:
            return maintenant.date()

    class DateHeureFigee(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:
            return maintenant.astimezone(tz) if tz else maintenant.replace(tzinfo=None)

    monkeypatch.setattr(home_assistant, "date", DateFigee)
    monkeypatch.setattr(home_assistant, "datetime", DateHeureFigee)


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'repli.db'}")
    try:
        async with engine.begin() as conn:
            for modele in (ConsumptionData, ProductionData, TempoDay):
                await conn.run_sync(modele.__table__.create)
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            yield session
    finally:
        await engine.dispose()


def daily_records(db: AsyncSession, jours: list[date], modele: Modele, wh: str = "7200") -> list[dict[str, Any]]:
    response = {
        "meter_reading": {
            "usage_point_id": PDL,
            "start": min(jours).isoformat(),
            "end": (max(jours) + timedelta(days=1)).isoformat(),
            "reading_type": {"unit": "Wh"},
            "interval_reading": [{"value": wh, "date": jour.isoformat()} for jour in jours],
        }
    }
    grandeur = "PROD" if modele is ProductionData else "CONS"
    converted = v5_to_2026(response, grandeur_metier=grandeur, grandeur_physique="EA", pas="P1D")
    records = SyncService(db)._parse_meter_reading(converted, PDL, DataGranularity.DAILY)
    assert len(records) == len(jours)
    assert all(set(record["raw_data"]) == {"v", "d"} for record in records)
    return records


def ajouter_courbe(
    db: AsyncSession, jour: date, heures: Iterable[int] = JOURNEE, modele: Modele = ConsumptionData, pas: int = 30
) -> None:
    for heure in heures:
        for minute in range(0, 60, pas):
            debut = f"{heure:02d}:{minute:02d}"
            db.add(modele(
                usage_point_id=PDL, date=jour, granularity=DataGranularity.DETAILED, interval_start=debut,
                value=100, source="myelectricaldata", raw_data={"v": "100", "d": f"{jour} {debut}:00", "p": f"PT{pas}M"},
            ))


async def ajouter_quotidiens(
    db: AsyncSession, jours: list[date], modele: Modele = ConsumptionData, wh: str = "7200"
) -> None:
    db.add_all([modele(**record) for record in daily_records(db, jours, modele, wh)])
    await db.commit()


def exporter_for(profile: str = "BASE") -> HomeAssistantExporter:
    exporter = HomeAssistantExporter({"mqtt_broker": "mqtt.local"})
    plages = NIGHT if profile == "HC_HP" else None
    exporter._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile(profile), plages, None))  # type: ignore[method-assign]
    return exporter


async def serie_base(db: AsyncSession, modele: Modele = ConsumptionData) -> Serie:
    exporter = exporter_for()
    if modele is ProductionData:
        return await exporter._get_production_statistics(db, PDL)
    return (await exporter._get_consumption_statistics_by_tariff(db, PDL, since_date=None))["base"]


def total(serie: Serie) -> float:
    return sum(point["state"] for point in serie)


def verifier_jour(
    serie: Serie, jour: date, heures: Iterable[int], kwh_par_heure: float | dict[int, float] | list[float]
) -> None:
    """Vérifie chaque heure locale, son énergie (unique, par heure ou par point) et l'absence de doublon dans la série."""
    points = []
    for point in serie:
        debut = datetime.fromisoformat(point["start"]).astimezone(PARIS)
        if debut.date() == jour:
            points.append((debut.time(), point["state"]))
    heures = list(heures)
    assert [horaire for horaire, _ in points] == [time(heure) for heure in heures], f"Heures exportées le {jour}"
    if isinstance(kwh_par_heure, list):
        attendu = kwh_par_heure
    elif isinstance(kwh_par_heure, dict):
        attendu = [kwh_par_heure[h] for h in heures]
    else:
        attendu = [kwh_par_heure] * len(heures)
    assert [valeur for _, valeur in points] == pytest.approx(attendu)
    instants = [datetime.fromisoformat(point["start"]) for point in serie]
    assert len(set(instants)) == len(instants), "Deux statistiques au même instant"


def verifier_cumul(serie: Serie, initial: float = 0.0) -> None:
    cumul = initial
    for point in serie:
        cumul += point["state"]
        assert point["sum"] == pytest.approx(cumul)


@pytest.mark.parametrize("modele", [ConsumptionData, ProductionData], ids=["consommation", "production"])
async def test_jours_sans_courbe(db: AsyncSession, modele: Modele, caplog: pytest.LogCaptureFixture) -> None:
    """Les 10 et 11 gardent leur courbe, les quotidiens des 12 et 13 complètent l'export."""
    for jour in (10, 11):
        ajouter_courbe(db, decembre(jour), modele=modele)
    await ajouter_quotidiens(db, [decembre(j) for j in range(10, 14)], modele)

    with caplog.at_level(logging.INFO, logger=home_assistant.logger.name):
        serie = await serie_base(db, modele)

    assert len(serie) == 96
    for jour in range(10, 14):
        verifier_jour(serie, decembre(jour), JOURNEE, 0.1 if jour <= 11 else 0.3)
    assert total(serie) == pytest.approx(19.2)
    verifier_cumul(serie)
    assert serie[-1]["sum"] == pytest.approx(19.2)
    if modele is ConsumptionData:
        infos = [r.getMessage() for r in caplog.records if r.name == home_assistant.logger.name and r.levelno == logging.INFO]
        assert any(f"Using 96 detailed records for {PDL}" in message for message in infos)
        assert any(f"Using 2 daily records for {PDL}" in message for message in infos)


def matin_mesure_apres_midi_complete(kwh_apres_midi: float) -> dict[int, float]:
    return {h: 0.1 if h < 12 else kwh_apres_midi for h in JOURNEE}


@pytest.mark.parametrize("modele", [ConsumptionData, ProductionData], ids=["consommation", "production"])
async def test_courbe_partielle_avec_quotidien(db: AsyncSession, modele: Modele) -> None:
    """Le 11 garde ses douze heures de courbe, le reste du quotidien (7,2 - 1,2 kWh) couvre l'après-midi."""
    ajouter_courbe(db, decembre(10), modele=modele)
    ajouter_courbe(db, decembre(11), range(12), modele)
    await ajouter_quotidiens(db, [decembre(j) for j in (10, 11, 12)], modele)

    serie = await serie_base(db, modele)
    assert len(serie) == 72
    verifier_jour(serie, decembre(10), JOURNEE, 0.1)
    verifier_jour(serie, decembre(11), JOURNEE, matin_mesure_apres_midi_complete(0.5))
    verifier_jour(serie, decembre(12), JOURNEE, 0.3)
    assert total(serie) == pytest.approx(16.8)
    verifier_cumul(serie)


async def test_courbe_partielle_deja_exportee_puis_quotidien(db: AsyncSession) -> None:
    """Revue Codex : le matin du 11 est déjà dans HA ; le quotidien arrivé ensuite complète la journée à 7,2 kWh.

    Avec le quotidien réparti sur 24 h à la place de la courbe, la reprise après 11 h n'ajoutait que
    12 x 0,3 = 3,6 kWh : la journée valait 4,8 kWh en différentiel contre 7,2 kWh en import Complet.
    """
    ajouter_courbe(db, decembre(11), range(12))
    await ajouter_quotidiens(db, [decembre(11)])
    reprise = datetime(2026, 12, 11, 11, tzinfo=PARIS)

    serie = (await exporter_for()._get_consumption_statistics_by_tariff(
        db, PDL, since_date=datetime(2026, 12, 11, tzinfo=PARIS),
        initial_sums={"base": 500.0}, last_dates_by_tariff={"base": reprise},
    ))["base"]
    verifier_jour(serie, decembre(11), range(12, 24), 0.5)
    verifier_cumul(serie, 500.0)
    assert 1.2 + total(serie) == pytest.approx(7.2)


async def test_courbe_partielle_superieure_au_quotidien(db: AsyncSession) -> None:
    """Courbe du 11 (1,2 kWh) au-dessus de son quotidien (1 kWh) : la courbe seule, aucun reste négatif."""
    ajouter_courbe(db, decembre(11), range(12))
    await ajouter_quotidiens(db, [decembre(11)], wh="1000")

    serie = await serie_base(db)
    verifier_jour(serie, decembre(11), range(12), 0.1)
    assert total(serie) == pytest.approx(1.2)


@pytest.mark.parametrize("modele", [ConsumptionData, ProductionData], ids=["consommation", "production"])
async def test_courbe_partielle_sans_quotidien(db: AsyncSession, modele: Modele) -> None:
    """Sans quotidien le 11, les douze heures disponibles sont conservées avant le repli du 12."""
    ajouter_courbe(db, decembre(10), modele=modele)
    ajouter_courbe(db, decembre(11), range(12), modele)
    await ajouter_quotidiens(db, [decembre(10), decembre(12)], modele)

    serie = await serie_base(db, modele)
    assert len(serie) == 60
    verifier_jour(serie, decembre(10), JOURNEE, 0.1)
    verifier_jour(serie, decembre(11), range(12), 0.1)
    verifier_jour(serie, decembre(12), JOURNEE, 0.3)
    assert total(serie) == pytest.approx(10.8)


async def test_couverture_selon_le_pas_de_chaque_releve(db: AsyncSession) -> None:
    """48 relevés couvrant 18 h déclenchent le complément quotidien, le jour suivant sans données reste vide."""
    ajouter_courbe(db, decembre(10), range(12), pas=30)
    ajouter_courbe(db, decembre(10), range(12, 18), pas=15)
    await ajouter_quotidiens(db, [decembre(10), decembre(12)])

    serie = await serie_base(db)
    assert len(serie) == 48
    verifier_jour(serie, decembre(10), JOURNEE, {h: 0.1 if h < 18 else 0.9 for h in JOURNEE})
    verifier_jour(serie, decembre(12), JOURNEE, 0.3)
    assert total(serie) == pytest.approx(14.4)


@pytest.mark.parametrize("horloge", [date(2027, 3, 30)], indirect=True)
async def test_jour_de_23_heures(db: AsyncSession) -> None:
    """Les 46 demi-heures du passage à l'heure d'été suffisent pour préférer la courbe."""
    jour = date(2027, 3, 28)
    heures = [h for h in JOURNEE if h != 2]
    ajouter_courbe(db, jour, heures)
    lendemain = date(2027, 3, 29)
    await ajouter_quotidiens(db, [jour, lendemain])

    serie = await serie_base(db)
    assert len(serie) == 47
    verifier_jour(serie, jour, heures, 0.1)
    verifier_jour(serie, lendemain, JOURNEE, 0.3)
    assert total(serie) == pytest.approx(2.3 + 7.2)


@pytest.mark.parametrize("horloge", [date(2027, 3, 30)], indirect=True)
@pytest.mark.parametrize("modele", [ConsumptionData, ProductionData], ids=["consommation", "production"])
async def test_quotidien_seul_le_jour_de_23_heures(db: AsyncSession, modele: Modele) -> None:
    """Revue Codex : le quotidien du 28 mars 2027 couvre ses 23 heures locales, sans deux points à 01:00 UTC."""
    jour, lendemain = date(2027, 3, 28), date(2027, 3, 29)
    heures = [h for h in JOURNEE if h != 2]
    ajouter_courbe(db, lendemain, modele=modele)
    await ajouter_quotidiens(db, [jour], modele)

    serie = await serie_base(db, modele)
    assert len(serie) == 47
    verifier_jour(serie, jour, heures, round(7.2 / 23, 3))
    verifier_jour(serie, lendemain, JOURNEE, 0.1)
    assert total(serie) == pytest.approx(7.2 + 2.4, abs=0.01)
    assert serie[22]["sum"] == pytest.approx(7.2)
    assert serie[-1]["sum"] == pytest.approx(7.2 + 2.4)


@pytest.mark.parametrize("horloge", [date(2026, 10, 27)], indirect=True)
async def test_jour_de_25_heures(db: AsyncSession) -> None:
    """Les 48 créneaux distincts stockés au passage à l'heure d'hiver suffisent pour garder la courbe."""
    jour, lendemain = date(2026, 10, 25), date(2026, 10, 26)
    ajouter_courbe(db, jour)
    await ajouter_quotidiens(db, [jour, lendemain])

    serie = await serie_base(db)
    assert len(serie) == 48
    verifier_jour(serie, jour, JOURNEE, 0.1)
    verifier_jour(serie, lendemain, JOURNEE, 0.3)
    assert total(serie) == pytest.approx(2.4 + 7.2)


async def test_repli_en_heures_creuses_et_pleines(db: AsyncSession) -> None:
    """La courbe du 10 et le quotidien du 11 suivent la plage creuse de 22 h à 6 h."""
    ajouter_courbe(db, decembre(10))
    await ajouter_quotidiens(db, [decembre(10), decembre(11)])

    stats = await exporter_for("HC_HP")._get_consumption_statistics_by_tariff(db, PDL)
    for jour, valeur in [(10, 0.1), (11, 0.3)]:
        verifier_jour(stats["hc"], decembre(jour), HEURES_CREUSES, valeur)
        verifier_jour(stats["hp"], decembre(jour), HEURES_PLEINES, valeur)
    assert total(stats["hc"]) == pytest.approx(0.8 + 2.4)
    assert total(stats["hp"]) == pytest.approx(1.6 + 4.8)


async def test_repli_tempo_a_six_heures(db: AsyncSession) -> None:
    """Le quotidien du 11 reste rouge avant 6 h, puis passe en blanc pour les heures pleines et creuses."""
    for j, couleur in [(9, TempoColor.BLUE), (10, TempoColor.RED), (11, TempoColor.WHITE)]:
        jour = decembre(j)
        db.add(TempoDay(id=jour.isoformat(), date=datetime.combine(jour, time.min), color=couleur))
    ajouter_courbe(db, decembre(10))
    await ajouter_quotidiens(db, [decembre(10), decembre(11)])

    stats = await exporter_for("TEMPO")._get_consumption_statistics_by_tariff(db, PDL)
    assert sum(map(len, stats.values())) == 48
    verifier_jour(stats["blue_hc"], decembre(10), range(6), 0.1)
    verifier_jour(stats["red_hp"], decembre(10), HEURES_PLEINES, 0.1)
    verifier_jour(stats["red_hc"], decembre(10), (22, 23), 0.1)
    verifier_jour(stats["red_hc"], decembre(11), range(6), 0.3)
    verifier_jour(stats["white_hp"], decembre(11), HEURES_PLEINES, 0.3)
    verifier_jour(stats["white_hc"], decembre(11), (22, 23), 0.3)


async def test_reprise_incrementale_par_tarif(db: AsyncSession) -> None:
    """Après la dernière heure de chaque série du 14, les quotidiens du 15 au 18 prolongent son cumul."""
    for j in range(10, 15):
        ajouter_courbe(db, decembre(j))
    await ajouter_quotidiens(db, [decembre(j) for j in range(10, 19)])
    initiaux = {"hc": 1000.0, "hp": 2000.0}
    dernieres = {"hc": datetime(2026, 12, 14, 23, tzinfo=PARIS), "hp": datetime(2026, 12, 14, 21, tzinfo=PARIS)}

    stats = await exporter_for("HC_HP")._get_consumption_statistics_by_tariff(
        db, PDL, since_date=datetime(2026, 12, 14, 16, tzinfo=PARIS),
        initial_sums=initiaux, last_dates_by_tariff=dernieres,
    )
    assert sum(map(len, stats.values())) == 96
    for tarif, heures, kwh in [("hc", HEURES_CREUSES, 9.6), ("hp", HEURES_PLEINES, 19.2)]:
        serie = stats[tarif]
        for j in range(15, 19):
            verifier_jour(serie, decembre(j), heures, 0.3)
        assert all(datetime.fromisoformat(point["start"]) > dernieres[tarif] for point in serie)
        verifier_cumul(serie, initiaux[tarif])
        assert total(serie) == pytest.approx(kwh)
    assert total(stats["hc"]) + total(stats["hp"]) == pytest.approx(28.8)


async def test_import_complet_avec_historique_quotidien(db: AsyncSession) -> None:
    """L'import complet remonte au premier quotidien, quatorze jours avant la première courbe."""
    for j in range(15, 19):
        ajouter_courbe(db, decembre(j))
    await ajouter_quotidiens(db, [decembre(j) for j in range(1, 19)])

    serie = await serie_base(db)
    assert len(serie) == 432
    for j in range(1, 19):
        verifier_jour(serie, decembre(j), JOURNEE, 0.3 if j < 15 else 0.1)
    assert total(serie) == pytest.approx(110.4)


# Verify MED-277, cas limites demandés par la pilote MED-135 : (a) reste nul ou négatif, (b) jour de 25 heures


def verifier_sans_recul(serie: Serie, initial: float = 0.0) -> None:
    """Aucune énergie négative, cumul jamais en recul (ni sous la somme de reprise HA)."""
    assert all(point["state"] >= 0 for point in serie)
    sommes = [initial, *(point["sum"] for point in serie)]
    assert sommes == sorted(sommes), "Le cumul HA recule"


def messages_reste_negatif(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage() for r in caplog.records
        if r.name == home_assistant.logger.name and "partial curve at or above the daily reading" in r.getMessage()
    ]


@pytest.mark.parametrize("modele", [ConsumptionData, ProductionData], ids=["consommation", "production"])
@pytest.mark.parametrize("wh", ["1000", "1200"], ids=["courbe-au-dessus", "courbe-egale"])
async def test_reste_nul_ou_negatif_journalise(
    db: AsyncSession, modele: Modele, wh: str, caplog: pytest.LogCaptureFixture
) -> None:
    """(a) Courbe partielle du 11 (1,2 kWh) au-dessus ou à égalité de son quotidien : la courbe seule, reste 0, loggé."""
    ajouter_courbe(db, decembre(11), range(12), modele)
    await ajouter_quotidiens(db, [decembre(11)], modele, wh=wh)
    await ajouter_quotidiens(db, [decembre(12)], modele)

    with caplog.at_level(logging.INFO, logger=home_assistant.logger.name):
        serie = await serie_base(db, modele)

    verifier_jour(serie, decembre(11), range(12), 0.1)
    verifier_jour(serie, decembre(12), JOURNEE, 0.3)
    verifier_sans_recul(serie)
    verifier_cumul(serie)
    assert total(serie) == pytest.approx(1.2 + 7.2)
    messages = messages_reste_negatif(caplog)
    assert len(messages) == 1 and "2026-12-11" in messages[0]


async def test_reste_negatif_en_reprise_ne_recule_pas(db: AsyncSession, caplog: pytest.LogCaptureFixture) -> None:
    """(a) Le matin du 11 (1,2 kWh) est déjà dans HA, le quotidien corrigé arrive à 1 kWh : rien de retiré."""
    ajouter_courbe(db, decembre(11), range(12))
    await ajouter_quotidiens(db, [decembre(11)], wh="1000")
    await ajouter_quotidiens(db, [decembre(12)])
    reprise = datetime(2026, 12, 11, 11, tzinfo=PARIS)

    with caplog.at_level(logging.INFO, logger=home_assistant.logger.name):
        serie = (await exporter_for()._get_consumption_statistics_by_tariff(
            db, PDL, since_date=datetime(2026, 12, 11, tzinfo=PARIS),
            initial_sums={"base": 500.0}, last_dates_by_tariff={"base": reprise},
        ))["base"]

    assert all(datetime.fromisoformat(point["start"]) > reprise for point in serie)
    verifier_jour(serie, decembre(11), [], 0.0)
    verifier_jour(serie, decembre(12), JOURNEE, 0.3)
    verifier_sans_recul(serie, 500.0)
    verifier_cumul(serie, 500.0)
    assert serie[-1]["sum"] == pytest.approx(507.2)
    assert len(messages_reste_negatif(caplog)) == 1


HEURES_25 = [0, 1, 2, 2, *range(3, 24)]


def verifier_heures_utc_continues(serie: Serie, jour: date, n: int) -> None:
    """Les n heures du jour local se suivent en UTC, sans trou ni doublon."""
    debuts = sorted(
        datetime.fromisoformat(p["start"]).astimezone(ZoneInfo("UTC")) for p in serie
        if datetime.fromisoformat(p["start"]).astimezone(PARIS).date() == jour
    )
    assert len(debuts) == n
    assert all(b - a == timedelta(hours=1) for a, b in zip(debuts, debuts[1:], strict=False)), "Trou dans les heures UTC"


@pytest.mark.parametrize("horloge", [date(2026, 10, 27)], indirect=True)
@pytest.mark.parametrize("modele", [ConsumptionData, ProductionData], ids=["consommation", "production"])
async def test_quotidien_seul_le_jour_de_25_heures(db: AsyncSession, modele: Modele) -> None:
    """(b) Le quotidien du 25 octobre 2026 couvre ses 25 heures, 02:00 CEST puis 02:00 CET, sans doublon ni trou."""
    jour, lendemain = date(2026, 10, 25), date(2026, 10, 26)
    ajouter_courbe(db, lendemain, modele=modele)
    await ajouter_quotidiens(db, [jour], modele)

    serie = await serie_base(db, modele)
    assert len(serie) == 49
    verifier_jour(serie, jour, HEURES_25, round(7.2 / 25, 3))
    verifier_heures_utc_continues(serie, jour, 25)
    assert [p["start"][-6:] for p in serie[2:4]] == ["+02:00", "+01:00"]
    verifier_jour(serie, lendemain, JOURNEE, 0.1)
    verifier_sans_recul(serie)
    assert serie[24]["sum"] == pytest.approx(7.2)
    assert serie[-1]["sum"] == pytest.approx(7.2 + 2.4)


@pytest.mark.parametrize("horloge", [date(2026, 10, 27)], indirect=True)
async def test_courbe_partielle_le_jour_de_25_heures(db: AsyncSession) -> None:
    """(b) Courbe stockée de 0 h à 12 h (l'heure 2 une seule fois) : le reste va sur 02:00 CET et l'après-midi."""
    jour = date(2026, 10, 25)
    ajouter_courbe(db, jour, range(12))
    await ajouter_quotidiens(db, [jour])

    serie = await serie_base(db)
    assert len(serie) == 25
    reste = round((7.2 - 1.2) / 13, 3)
    verifier_jour(serie, jour, HEURES_25, [0.1] * 3 + [reste] + [0.1] * 9 + [reste] * 12)
    verifier_heures_utc_continues(serie, jour, 25)
    verifier_sans_recul(serie)
    assert serie[-1]["sum"] == pytest.approx(7.2)
