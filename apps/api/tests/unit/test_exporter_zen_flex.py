"""Capteurs Zen Flex aujourd'hui / demain : Home Assistant (Discovery) et MQTT générique (MED-27)

Même logique que Tempo : un jour absent du calendrier est « inconnu », jamais « Éco » par défaut.
"""

import json
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.models.base import Base
from src.models.zen_flex_day import ZenFlexDay, ZenFlexDayType
from src.services.edf_zen_flex import zen_flex_year_balance
from src.services.exporters import home_assistant, mqtt
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.mqtt import MQTTExporter

NOW = datetime(2025, 12, 15, 14, 30)
TODAY = NOW.date()
TOMORROW = TODAY + timedelta(days=1)


class FrozenDate(date):
    @classmethod
    def today(cls) -> date:
        return TODAY


class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None) -> datetime:  # type: ignore[override]
        return NOW


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in (home_assistant, mqtt):
        monkeypatch.setattr(module, "date", FrozenDate)
        monkeypatch.setattr(module, "datetime", FrozenDatetime)


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[ZenFlexDay.__table__]))
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def add_days(db: AsyncSession, days: dict[date, ZenFlexDayType]) -> None:
    for day, day_type in days.items():
        db.add(ZenFlexDay(id=day.isoformat(), date=day, day_type=day_type, raw_value="test"))
    await db.commit()


# =============================================================================
# Home Assistant (MQTT Discovery)
# =============================================================================


def make_ha_exporter() -> HomeAssistantExporter:
    exporter = HomeAssistantExporter.__new__(HomeAssistantExporter)
    exporter.config = {}
    exporter.prefix = "myelectricaldata"
    exporter.discovery_prefix = "homeassistant"
    return exporter


async def ha_messages(db: AsyncSession) -> dict[str, Any]:
    """Exporte Zen Flex et rend {topic: payload} des messages publiés"""
    client = MagicMock()
    client.publish = AsyncMock()
    count = await make_ha_exporter()._export_zen_flex(client, db)
    assert count == 4
    return {c.args[0]: c.kwargs.get("payload") for c in client.publish.await_args_list}


async def test_ha_publishes_zen_flex_today_and_tomorrow(db: AsyncSession) -> None:
    await add_days(db, {TODAY: ZenFlexDayType.ECO, TOMORROW: ZenFlexDayType.SOBRIETE})
    messages = await ha_messages(db)

    base = "homeassistant/sensor/myelectricaldata_edf"
    assert messages[f"{base}/zen_flex_today/state"] == "ECO"
    assert messages[f"{base}/zen_flex_tomorrow/state"] == "SOBRIETE"

    config = json.loads(messages[f"{base}/zen_flex_tomorrow/config"])
    assert config["uniq_id"] == "myelectricaldata_zen_flex_tomorrow"
    assert config["default_entity_id"] == "sensor.myelectricaldata_zen_flex_tomorrow"
    assert config["device"]["name"] == "EDF Zen Flex"

    attributes = json.loads(messages[f"{base}/zen_flex_tomorrow/attributes"])
    assert attributes["date"] == TOMORROW.isoformat()
    assert attributes["day_type_fr"] == "Sobriété"


async def test_ha_unknown_day_is_not_eco(db: AsyncSession) -> None:
    await add_days(db, {TODAY: ZenFlexDayType.BONUS})
    messages = await ha_messages(db)
    base = "homeassistant/sensor/myelectricaldata_edf"
    assert messages[f"{base}/zen_flex_today/state"] == "BONUS"
    assert messages[f"{base}/zen_flex_tomorrow/state"] == "unknown"


def full_year(until: date, sobriete: set[date] = frozenset(), bonus: set[date] = frozenset()) -> dict[date, ZenFlexDayType]:  # type: ignore[assignment]
    """Calendrier du 1er janvier à `until` inclus, Éco sauf jours donnés"""
    first = date(until.year, 1, 1)
    days = [first + timedelta(days=n) for n in range((until - first).days + 1)]
    return {
        d: ZenFlexDayType.SOBRIETE if d in sobriete else ZenFlexDayType.BONUS if d in bonus else ZenFlexDayType.ECO
        for d in days
    }


async def test_ha_publishes_remaining_days_of_civil_year(db: AsyncSession) -> None:
    """2025 au 15/12, demain annoncé Sobriété ; les jours de 2024 ne comptent pas"""
    sobriete = {date(2025, 1, 6), date(2025, 1, 7), date(2025, 11, 20), TOMORROW}
    await add_days(db, {date(2024, 12, 30): ZenFlexDayType.SOBRIETE, date(2024, 12, 31): ZenFlexDayType.SOBRIETE})
    await add_days(db, full_year(TOMORROW, sobriete, {date(2025, 6, 2)}))
    messages = await ha_messages(db)

    base = "homeassistant/sensor/myelectricaldata_edf"
    # 15 jours à venir (17 au 31/12), 16 jours Sobriété non utilisés : plafonnés aux jours à venir
    assert messages[f"{base}/zen_flex_remaining_sobriete/state"] == "15"
    assert messages[f"{base}/zen_flex_remaining_eco/state"] == "0"
    config = json.loads(messages[f"{base}/zen_flex_remaining_sobriete/config"])
    assert config["uniq_id"] == "myelectricaldata_zen_flex_remaining_sobriete"
    assert config["unit_of_meas"] == "jours"
    assert config["device"]["name"] == "EDF Zen Flex"
    assert json.loads(messages[f"{base}/zen_flex_remaining_sobriete/attributes"]) == {
        "remaining": 15, "used": 3, "reserved_known_days": 1, "quota": 20, "year": 2025, "missing_days": 0,
    }


async def test_ha_remaining_days_unknown_when_calendar_has_a_hole(db: AsyncSession) -> None:
    days = full_year(TODAY)
    del days[date(2025, 2, 3)]
    await add_days(db, days)
    messages = await ha_messages(db)
    base = "homeassistant/sensor/myelectricaldata_edf"
    for kind in ("sobriete", "eco"):
        assert messages[f"{base}/zen_flex_remaining_{kind}/state"] == "None"
        assert json.loads(messages[f"{base}/zen_flex_remaining_{kind}/attributes"])["missing_days"] == 1


async def test_ha_uses_paris_day_at_new_year(db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    """31/12 à 23 h 30 UTC : déjà le 1er janvier à Paris, le décompte est celui de la nouvelle année"""

    class NewYear(datetime):
        @classmethod
        def now(cls, tz=None) -> datetime:  # type: ignore[override]
            return datetime(2026, 12, 31, 23, 30, tzinfo=UTC)

    monkeypatch.setattr(home_assistant, "datetime", NewYear)
    await add_days(db, {date(2027, 1, 1): ZenFlexDayType.ECO})
    messages = await ha_messages(db)
    base = "homeassistant/sensor/myelectricaldata_edf"
    assert messages[f"{base}/zen_flex_today/state"] == "ECO"
    assert messages[f"{base}/zen_flex_remaining_sobriete/state"] == "20"
    assert messages[f"{base}/zen_flex_remaining_eco/state"] == "344"


def balance(days: dict[date, ZenFlexDayType], today: date) -> tuple[int | None, int | None]:
    result = zen_flex_year_balance(days, today)
    return result["sobriete"]["remaining"], result["eco"]["remaining"]


def test_balance_mid_year_bonus_counts_as_eco() -> None:
    today = date(2025, 4, 16)  # 106e jour
    days = full_year(today, {date(2025, 1, 6), date(2025, 1, 7)}, {date(2025, 3, 18)})
    result = zen_flex_year_balance(days, today)
    assert balance(days, today) == (18, 365 - 106 - 18)
    assert result["eco"]["used"] + result["eco"]["reserved_known_days"] + result["eco"]["remaining"] == 345
    assert result["eco"]["bonus_days"] == 1


def test_balance_restarts_on_january_first() -> None:
    before = full_year(date(2027, 1, 1)) | full_year(date(2026, 12, 31), {date(2026, 12, 30)})
    assert balance({}, date(2027, 1, 1)) == (20, 345)
    assert balance(before, date(2027, 1, 1)) == (20, 344)


def test_balance_leap_year() -> None:
    result = zen_flex_year_balance({}, date(2028, 1, 1))
    assert (result["eco"]["quota"], result["eco"]["remaining"]) == (346, 346)


def test_balance_quota_reached() -> None:
    """Situation réelle du 29/12/2026 : 20e jour Sobriété annoncé pour le lendemain, un jour Éco à venir"""
    sobriete = {date(2026, 1, 5) + timedelta(days=n) for n in range(19)} | {date(2026, 12, 30)}
    assert balance(full_year(date(2026, 12, 30), sobriete), date(2026, 12, 29)) == (0, 1)


def test_balance_today_unpublished_is_not_a_hole() -> None:
    today = date(2025, 4, 16)
    assert balance(full_year(today - timedelta(days=1)), today) == (20, 365 - 105 - 20)


def test_ha_read_metrics_categorizes_zen_flex() -> None:
    exporter = make_ha_exporter()
    base = "homeassistant/sensor/myelectricaldata_edf"
    assert exporter._categorize_ha_topic(f"{base}/zen_flex_today/state") == "Zen Flex Aujourd'hui"
    assert exporter._categorize_ha_topic(f"{base}/zen_flex_remaining_eco/state") == "Zen Flex Jours restants"
    assert exporter._categorize_ha_topic(f"{base}/zen_flex_tomorrow/state") == "Zen Flex Demain"


# =============================================================================
# MQTT générique
# =============================================================================


def make_mqtt_exporter() -> MQTTExporter:
    exporter = MQTTExporter.__new__(MQTTExporter)
    exporter.config = {}
    return exporter


async def test_mqtt_zen_flex_data(db: AsyncSession) -> None:
    await add_days(db, {TODAY: ZenFlexDayType.SOBRIETE, TOMORROW: ZenFlexDayType.ECO})
    data = await make_mqtt_exporter()._get_zen_flex_data(db)
    assert data == {
        "today": {"day_type": "SOBRIETE", "date": TODAY.isoformat()},
        "tomorrow": {"day_type": "ECO", "date": TOMORROW.isoformat()},
        "remaining": {"sobriete": None, "eco": None},  # calendrier de l'année incomplet
    }
    json.dumps(data)


async def test_mqtt_zen_flex_unknown_tomorrow(db: AsyncSession) -> None:
    await add_days(db, {TODAY: ZenFlexDayType.ECO})
    data = await make_mqtt_exporter()._get_zen_flex_data(db)
    assert data is not None
    assert data["tomorrow"] == {"day_type": "UNKNOWN", "date": TOMORROW.isoformat()}


async def test_mqtt_zen_flex_without_calendar(db: AsyncSession) -> None:
    """Toujours publié : un message retenu de la veille ne doit pas survivre à une synchro en panne"""
    data = await make_mqtt_exporter()._get_zen_flex_data(db)
    assert data == {
        "today": {"day_type": "UNKNOWN", "date": TODAY.isoformat()},
        "tomorrow": {"day_type": "UNKNOWN", "date": TOMORROW.isoformat()},
        "remaining": {"sobriete": None, "eco": None},
    }


async def test_mqtt_remaining_matches_home_assistant(db: AsyncSession) -> None:
    """Même décompte que les capteurs Home Assistant, demain annoncé compris"""
    sobriete = {date(2025, 1, 6) + timedelta(days=n) for n in range(11)} | {TOMORROW}
    await add_days(db, full_year(TOMORROW, sobriete))
    data = await make_mqtt_exporter()._get_zen_flex_data(db)
    assert data["remaining"] == {"sobriete": 8, "eco": 7}

    messages = await ha_messages(db)
    base = "homeassistant/sensor/myelectricaldata_edf"
    for kind, remaining in data["remaining"].items():
        assert messages[f"{base}/zen_flex_remaining_{kind}/state"] == str(remaining)


async def test_mqtt_last_sobriete_day_is_deducted_when_announced(db: AsyncSession) -> None:
    """19 jours passés : il en reste 1, puis 0 dès que demain est annoncé Sobriété"""
    sobriete = {date(2025, 1, 6) + timedelta(days=n) for n in range(19)}
    await add_days(db, full_year(TODAY, sobriete))
    base = "homeassistant/sensor/myelectricaldata_edf"
    data = await make_mqtt_exporter()._get_zen_flex_data(db)
    assert data["remaining"]["sobriete"] == 1
    assert (await ha_messages(db))[f"{base}/zen_flex_remaining_sobriete/state"] == "1"

    await add_days(db, {TOMORROW: ZenFlexDayType.SOBRIETE})
    data = await make_mqtt_exporter()._get_zen_flex_data(db)
    assert data["remaining"] == {"sobriete": 0, "eco": 15}

    messages = await ha_messages(db)
    for kind, remaining in data["remaining"].items():
        assert messages[f"{base}/zen_flex_remaining_{kind}/state"] == str(remaining)


async def test_new_year_announcement_is_published_but_excluded_from_balance(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch,
) -> None:
    class NewYearsEve(datetime):
        @classmethod
        def now(cls, tz=None) -> datetime:  # type: ignore[override]
            return datetime(2026, 12, 31, 12, tzinfo=UTC).astimezone(tz)

    for module in (home_assistant, mqtt):
        monkeypatch.setattr(module, "datetime", NewYearsEve)
    # Le 31 décembre reste à attribuer, même si le 1er janvier est déjà connu.
    sobriete = {date(2026, 1, 5) + timedelta(days=n) for n in range(19)}
    await add_days(db, full_year(date(2026, 12, 30), sobriete) | {date(2027, 1, 1): ZenFlexDayType.SOBRIETE})

    data = await make_mqtt_exporter()._get_zen_flex_data(db)
    assert data["tomorrow"] == {"day_type": "SOBRIETE", "date": "2027-01-01"}
    assert data["remaining"] == {"sobriete": 1, "eco": 0}

    messages = await ha_messages(db)
    base = "homeassistant/sensor/myelectricaldata_edf"
    assert messages[f"{base}/zen_flex_tomorrow/state"] == "SOBRIETE"
    assert json.loads(messages[f"{base}/zen_flex_tomorrow/attributes"])["date"] == "2027-01-01"
    assert messages[f"{base}/zen_flex_remaining_sobriete/state"] == "1"


async def test_mqtt_uses_paris_day_at_new_year(db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    """31/12 à 23 h 30 UTC : déjà le 1er janvier à Paris"""

    class NewYear(datetime):
        @classmethod
        def now(cls, tz=None) -> datetime:  # type: ignore[override]
            return datetime(2026, 12, 31, 23, 30, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(mqtt, "datetime", NewYear)
    await add_days(db, {date(2026, 12, 31): ZenFlexDayType.SOBRIETE, date(2027, 1, 1): ZenFlexDayType.ECO})
    data = await make_mqtt_exporter()._get_zen_flex_data(db)
    assert data["today"] == {"day_type": "ECO", "date": "2027-01-01"}
    assert data["remaining"] == {"sobriete": 20, "eco": 344}


async def test_ha_zen_flex_follows_entity_prefix(db: AsyncSession) -> None:
    """Préfixe d'entités paramétrable (MED-17) : topics, unique_id et catégorie le suivent"""
    await add_days(db, {TODAY: ZenFlexDayType.SOBRIETE})
    exporter = make_ha_exporter()
    exporter.prefix = "maison"
    client = MagicMock()
    client.publish = AsyncMock()
    await exporter._export_zen_flex(client, db)
    messages = {c.args[0]: c.kwargs.get("payload") for c in client.publish.await_args_list}

    base = "homeassistant/sensor/maison_edf"
    assert messages[f"{base}/zen_flex_today/state"] == "SOBRIETE"
    assert json.loads(messages[f"{base}/zen_flex_today/config"])["uniq_id"] == "maison_zen_flex_today"
    assert not any("myelectricaldata" in topic for topic in messages)
    assert exporter._categorize_ha_topic(f"{base}/zen_flex_tomorrow/state") == "Zen Flex Demain"
