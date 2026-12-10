"""Local Data Service for Client Mode

This service queries the local database (PostgreSQL or SQLite) for cached energy data.
It implements a "local-first" strategy:
1. Check local database for requested data
2. Identify missing date ranges ("holes")
3. Only fetch missing data from gateway
4. Return combined results

This dramatically reduces API calls to the gateway.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Select, select, and_, union
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.enedis_format import address_v5_to_2026, build_measure, contract_v5_to_2026, extract_points
from ..services.enedis_contract import offpeak_hours_to_text, parse_address, parse_contract
from ..services.upsert import conflict_target, dialect_insert
from ..models.client_mode import (
    ConfirmedEmptyDay,
    ConsumptionData,
    ProductionData,
    ContractData,
    AddressData,
    DataGranularity,
    MaxPowerData,
    SyncStatus,
)

logger = logging.getLogger(__name__)

# Trou Enedis (issue #253, MED-191) : jour quotidien confirmé sans mesure, revérifié après EMPTY_DAY_RETRY.
# Partagé avec la synchro (sync.py importe ce module, jamais l'inverse) : la synchro pose les marqueurs
# (jamais plus récents que J-3), les routes d'affichage les lisent seulement (MED-202).
EMPTY_DAY_RETRY = timedelta(days=7)


def confirmed_empty_days_query(usage_point_id: str, data_type: str, start: date, end: date) -> Select[tuple[date]]:
    """Jours de [start, end[ confirmés sans mesure depuis moins de EMPTY_DAY_RETRY (quotidien seulement).

    Requête à unir à celle des jours présents : une seule lecture de la base. `data_type` vaut
    consumption, production ou max_power ; la courbe n'a pas de marqueurs (ADAM-ERR0191 à part).
    """
    return select(ConfirmedEmptyDay.day).where(
        ConfirmedEmptyDay.usage_point_id == usage_point_id,
        ConfirmedEmptyDay.data_type == data_type,
        ConfirmedEmptyDay.granularity == DataGranularity.DAILY.value,
        ConfirmedEmptyDay.day >= start,
        ConfirmedEmptyDay.day < end,
        ConfirmedEmptyDay.checked_at > datetime.now(UTC) - EMPTY_DAY_RETRY,
    )


def _latest_per_key(records: Iterable[Any]) -> list[Any]:
    """Une ligne par (date, interval_start), la dernière mise à jour (MED-103, issue #201).

    Sous PostgreSQL < 15, la contrainte uq_<table> laisse passer deux lignes quotidiennes
    (interval_start NULL) pour un même jour : les deux copies doubleraient le total. La plus récente
    porte la dernière valeur envoyée par Enedis, corrections comprises. L'ordre d'entrée est conservé.
    """
    latest: dict[tuple[Any, Any], Any] = {}
    for rec in records:
        key = (rec.date, rec.interval_start)
        kept = latest.get(key)
        if kept is None or _freshness(rec) > _freshness(kept):
            latest[key] = rec
    return list(latest.values())


def _freshness(rec: Any) -> tuple[datetime, datetime]:
    oldest = datetime.min.replace(tzinfo=UTC)
    return (_aware(rec.updated_at) or oldest, _aware(rec.created_at) or oldest)


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


class LocalDataService:
    """Service for querying locally cached energy data"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_consumption_daily(
        self,
        usage_point_id: str,
        start_date: date,
        end_date: date,
    ) -> tuple[list[dict[str, Any]], list[tuple[date, date]]]:
        """Get daily consumption from local database.

        Returns:
            Tuple of:
            - List of consumption records found locally
            - List of (start, end) date ranges missing locally
        """
        return await self._get_energy_data(
            model=ConsumptionData,
            usage_point_id=usage_point_id,
            start_date=start_date,
            end_date=end_date,
            granularity=DataGranularity.DAILY,
        )

    async def get_consumption_detail(
        self,
        usage_point_id: str,
        start_date: date,
        end_date: date,
    ) -> tuple[list[dict[str, Any]], list[tuple[date, date]]]:
        """Get detailed consumption (30-min intervals) from local database."""
        return await self._get_energy_data(
            model=ConsumptionData,
            usage_point_id=usage_point_id,
            start_date=start_date,
            end_date=end_date,
            granularity=DataGranularity.DETAILED,
        )

    async def get_production_daily(
        self,
        usage_point_id: str,
        start_date: date,
        end_date: date,
    ) -> tuple[list[dict[str, Any]], list[tuple[date, date]]]:
        """Get daily production from local database."""
        return await self._get_energy_data(
            model=ProductionData,
            usage_point_id=usage_point_id,
            start_date=start_date,
            end_date=end_date,
            granularity=DataGranularity.DAILY,
        )

    async def get_production_detail(
        self,
        usage_point_id: str,
        start_date: date,
        end_date: date,
    ) -> tuple[list[dict[str, Any]], list[tuple[date, date]]]:
        """Get detailed production (30-min intervals) from local database."""
        return await self._get_energy_data(
            model=ProductionData,
            usage_point_id=usage_point_id,
            start_date=start_date,
            end_date=end_date,
            granularity=DataGranularity.DETAILED,
        )

    async def get_contract(self, usage_point_id: str) -> dict[str, Any] | None:
        """Get contract data from local database."""
        result = await self.db.execute(
            select(ContractData).where(ContractData.usage_point_id == usage_point_id)
        )
        contract = result.scalar_one_or_none()

        if contract is None:
            return None

        # Contrat agrégé Data Connect 2026, tel que reçu de la passerelle si possible
        raw = contract_v5_to_2026(contract.raw_data) if isinstance(contract.raw_data, dict) else {}
        offpeak = contract.offpeak_hours
        if "situation_contrat" in raw:
            data = dict(raw)
            # comptage_auto indisponible lors de la dernière synchro : plages HC gardées en base
            if not data.get("comptage") and offpeak:
                data["comptage"] = {"relais": {"plageHeuresCreuses": offpeak_hours_to_text(offpeak)}}
        else:
            data = {
                "situation_contrat": [
                    {
                        "segment": contract.segment,
                        "subscribed_power": (
                            {"value": str(contract.subscribed_power), "unit": "kVA"} if contract.subscribed_power else None
                        ),
                    }
                ],
                "synthese_contrat": {},
                "comptage": {"relais": {"plageHeuresCreuses": offpeak_hours_to_text(offpeak)}} if offpeak else None,
            }
        data["_cached"] = True
        data["_cached_at"] = contract.updated_at.isoformat() if contract.updated_at else None
        return data

    async def get_address(self, usage_point_id: str) -> dict[str, Any] | None:
        """Get address data from local database."""
        result = await self.db.execute(
            select(AddressData).where(AddressData.usage_point_id == usage_point_id)
        )
        address = result.scalar_one_or_none()

        if address is None:
            return None

        # Adresse au format donnees_generales_auto, telle que reçue de la passerelle si possible
        raw = address.raw_data if isinstance(address.raw_data, dict) else {}
        if "address" in raw:
            data = dict(raw)
        else:
            postal_code_city = " ".join(part for part in (address.postal_code, address.city) if part)
            data = {
                "address": {
                    "number_street_name": address.street,
                    "postal_code_city": postal_code_city or None,
                    "insee_code": address.insee_code,
                }
            }
        data["_cached"] = True
        data["_cached_at"] = address.updated_at.isoformat() if address.updated_at else None
        return data

    async def save_contract(self, usage_point_id: str, data: dict[str, Any]) -> None:
        """Save contract data to local database."""
        # Extract contract info from gateway response
        contract_info = self._extract_contract_from_response(data, usage_point_id)
        if not contract_info:
            return

        # Check if exists
        result = await self.db.execute(
            select(ContractData).where(ContractData.usage_point_id == usage_point_id)
        )
        existing = result.scalar_one_or_none()

        if existing:
            # Un champ absent (comptage indisponible…) ne remplace pas la valeur en base
            for field in ("subscribed_power", "offpeak_hours", "segment"):
                if contract_info.get(field) is not None:
                    setattr(existing, field, contract_info[field])
            existing.raw_data = _unwrap(data)
            existing.last_sync_at = datetime.now()
        else:
            contract = ContractData(
                usage_point_id=usage_point_id,
                subscribed_power=contract_info.get("subscribed_power"),
                offpeak_hours=contract_info.get("offpeak_hours"),
                segment=contract_info.get("segment"),
                raw_data=_unwrap(data),
                last_sync_at=datetime.now(),
            )
            self.db.add(contract)

        await self.db.commit()

    async def save_address(self, usage_point_id: str, data: dict[str, Any]) -> None:
        """Save address data to local database."""
        # Extract address info from gateway response
        address_info = self._extract_address_from_response(data, usage_point_id)
        if not address_info:
            return

        # Check if exists
        result = await self.db.execute(
            select(AddressData).where(AddressData.usage_point_id == usage_point_id)
        )
        existing = result.scalar_one_or_none()

        if existing:
            existing.street = address_info.get("street")
            existing.postal_code = address_info.get("postal_code")
            existing.city = address_info.get("city")
            existing.country = address_info.get("country")
            existing.insee_code = address_info.get("insee_code")
            existing.latitude = address_info.get("latitude")
            existing.longitude = address_info.get("longitude")
            existing.raw_data = _unwrap(data)
            existing.last_sync_at = datetime.now()
        else:
            address = AddressData(
                usage_point_id=usage_point_id,
                street=address_info.get("street"),
                postal_code=address_info.get("postal_code"),
                city=address_info.get("city"),
                country=address_info.get("country"),
                insee_code=address_info.get("insee_code"),
                latitude=address_info.get("latitude"),
                longitude=address_info.get("longitude"),
                raw_data=_unwrap(data),
                last_sync_at=datetime.now(),
            )
            self.db.add(address)

        await self.db.commit()

    async def _get_energy_data(
        self,
        model: type[ConsumptionData | ProductionData],
        usage_point_id: str,
        start_date: date,
        end_date: date,
        granularity: DataGranularity,
    ) -> tuple[list[dict[str, Any]], list[tuple[date, date]]]:
        """Generic method to get energy data from local database.

        Returns:
            Tuple of:
            - List of records found locally (formatted for API response)
            - List of (start, end) date ranges that are missing
        """
        # Query local data
        result = await self.db.execute(
            select(model).where(
                and_(
                    model.usage_point_id == usage_point_id,
                    model.granularity == granularity,
                    model.date >= start_date,
                    model.date < end_date,  # end_date is exclusive
                )
            ).order_by(model.date, model.interval_start)
        )
        records = _latest_per_key(result.scalars().all())

        # Format records for API response
        if granularity == DataGranularity.DAILY:
            formatted = [{"v": str(rec.value), "d": rec.date.isoformat()} for rec in records]
        else:  # DETAILED
            formatted = [
                {
                    "v": str(rec.value),
                    "d": f"{rec.date.isoformat()} {rec.interval_start}:00" if rec.interval_start else rec.date.isoformat(),
                    "p": _interval_of(rec.raw_data),
                }
                for rec in records
            ]

        # Find missing date ranges
        missing_ranges = await self._find_missing_ranges(
            model=model,
            usage_point_id=usage_point_id,
            start_date=start_date,
            end_date=end_date,
            granularity=granularity,
        )

        data_type = "consumption" if model == ConsumptionData else "production"
        if formatted:
            logger.info(
                f"[{usage_point_id}] Found {len(formatted)} local {data_type} records "
                f"({granularity.value}) from {start_date} to {end_date}"
            )
        if missing_ranges:
            logger.info(
                f"[{usage_point_id}] Missing {len(missing_ranges)} date ranges for {data_type} "
                f"({granularity.value}): {missing_ranges}"
            )

        return formatted, missing_ranges

    async def _find_missing_ranges(
        self,
        model: type[ConsumptionData | ProductionData],
        usage_point_id: str,
        start_date: date,
        end_date: date,
        granularity: DataGranularity,
    ) -> list[tuple[date, date]]:
        """Find date ranges that are missing from local database.

        For daily granularity, checks each day.
        For detailed granularity, checks if any data exists for each day.

        Returns list of (start, end) tuples representing missing ranges.
        """
        # Get distinct dates that have data
        query: Select[tuple[date]] = select(model.date).distinct().where(
            and_(
                model.usage_point_id == usage_point_id,
                model.granularity == granularity,
                model.date >= start_date,
                model.date < end_date,
            )
        )
        if granularity == DataGranularity.DAILY:
            # Trous Enedis confirmés par la synchro (MED-202) : ne pas les redemander à la passerelle
            data_type = "production" if model is ProductionData else "consumption"
            query = union(query, confirmed_empty_days_query(usage_point_id, data_type, start_date, end_date))
        result = await self.db.execute(query)
        existing_dates = {row[0] for row in result.fetchall()}

        # Generate all dates in range
        all_dates = set()
        current = start_date
        while current < end_date:
            all_dates.add(current)
            current += timedelta(days=1)

        # Find missing dates
        missing_dates = sorted(all_dates - existing_dates)

        if not missing_dates:
            return []

        # Group consecutive missing dates into ranges
        ranges: list[tuple[date, date]] = []
        range_start = missing_dates[0]
        range_end = missing_dates[0]

        for d in missing_dates[1:]:
            if d == range_end + timedelta(days=1):
                # Consecutive - extend range
                range_end = d
            else:
                # Gap - save current range and start new one
                # end is exclusive, so add 1 day
                ranges.append((range_start, range_end + timedelta(days=1)))
                range_start = d
                range_end = d

        # Don't forget the last range
        ranges.append((range_start, range_end + timedelta(days=1)))

        return ranges

    async def get_max_power(
        self,
        usage_point_id: str,
        start_date: date,
        end_date: date,
    ) -> tuple[list[dict[str, Any]], list[tuple[date, date]]]:
        """Puissance max quotidienne locale sur [start_date, end_date[ : points 2026 et plages manquantes."""
        result = await self.db.execute(
            select(MaxPowerData)
            .where(
                and_(
                    MaxPowerData.usage_point_id == usage_point_id,
                    MaxPowerData.date >= start_date,
                    MaxPowerData.date < end_date,
                )
            )
            .order_by(MaxPowerData.date)
        )
        rows = result.scalars().all()
        points = [
            {"v": str(row.value), "d": f"{row.date.isoformat()} {row.interval_start or '00:00'}:00"}
            for row in rows
        ]
        # Trous Enedis confirmés par la synchro (MED-202), marqueurs propres à la puissance max
        empty = await self.db.execute(confirmed_empty_days_query(usage_point_id, "max_power", start_date, end_date))
        covered = {row.date for row in rows} | set(empty.scalars())
        return points, _missing_ranges(start_date, end_date, covered)

    async def save_max_power(self, records: list[dict[str, Any]]) -> None:
        """Upsert de la puissance max sur (usage_point_id, date)"""
        if not records:
            return
        stmt = dialect_insert(self.db, MaxPowerData).values(records)
        stmt = stmt.on_conflict_do_update(
            **conflict_target(self.db, "uq_max_power_data", ("usage_point_id", "date")),
            set_={
                "interval_start": stmt.excluded.interval_start,
                "value": stmt.excluded.value,
                "raw_data": stmt.excluded.raw_data,
                "updated_at": datetime.now(UTC),
            },
        )
        await self.db.execute(stmt)
        await self.db.commit()

    async def get_sync_status(
        self,
        usage_point_id: str,
        data_type: str,
        granularity: DataGranularity,
    ) -> SyncStatus | None:
        """Get sync status for a specific data type and granularity."""
        result = await self.db.execute(
            select(SyncStatus).where(
                and_(
                    SyncStatus.usage_point_id == usage_point_id,
                    SyncStatus.data_type == data_type,
                    SyncStatus.granularity == granularity,
                )
            )
        )
        return result.scalar_one_or_none()

    def _extract_contract_from_response(
        self, data: dict[str, Any], usage_point_id: str
    ) -> dict[str, Any] | None:
        """Extract contract info from gateway response (Data Connect 2026, ou v5 converti)."""
        try:
            contract = contract_v5_to_2026(_unwrap(data))
            if "situation_contrat" not in contract:
                return None
            parsed = parse_contract(contract)
            return {
                "subscribed_power": parsed["subscribed_power"],
                "offpeak_hours": parsed["offpeak_hours"],
                "segment": parsed["segment"],
            }
        except (KeyError, ValueError, TypeError, AttributeError) as e:
            logger.warning(f"Failed to extract contract: {e}")

        return None

    def _extract_address_from_response(
        self, data: dict[str, Any], usage_point_id: str
    ) -> dict[str, Any] | None:
        """Extract address info from gateway response (Data Connect 2026, ou v5 converti)."""
        try:
            address = address_v5_to_2026(_unwrap(data))
            if "address" not in address:
                return None
            return {**parse_address(address), "latitude": None, "longitude": None}
        except (KeyError, ValueError, TypeError, AttributeError) as e:
            logger.warning(f"Failed to extract address: {e}")

        return None


def _missing_ranges(
    start_date: date,
    end_date: date,
    existing_dates: set[date],
    force_refresh_from: date | None = None,
) -> list[tuple[date, date]]:
    """Regroupe les dates absentes de [start_date, end_date[ en plages (start, end) à end exclu.

    Les dates >= force_refresh_from sont redemandées même si elles existent déjà.
    """
    if force_refresh_from is not None:
        existing_dates = {d for d in existing_dates if d < force_refresh_from}

    ranges: list[tuple[date, date]] = []
    current = start_date
    while current < end_date:
        if current in existing_dates:
            current += timedelta(days=1)
            continue
        range_start = current
        while current < end_date and current not in existing_dates:
            current += timedelta(days=1)
        ranges.append((range_start, current))
    return ranges


def _split_power_datetime(date_str: str) -> tuple[str, str]:
    """Découpe l'horodatage d'un pic de puissance en (YYYY-MM-DD, HH:MM)."""
    for sep in ("T", " "):
        if sep in date_str:
            day_part, time_part = date_str.split(sep, 1)
            return day_part[:10], time_part[:5] if len(time_part) >= 5 else "00:00"
    return date_str[:10], "00:00"


def parse_max_power_points(response: Any, usage_point_id: str) -> list[dict[str, Any]]:
    """Points PMA Data Connect 2026 (une passerelle v5 est convertie) en lignes max_power_data.

    `d` est l'heure réelle du pic ; garde la valeur la plus haute de chaque jour (VA).
    """
    by_day: dict[date, dict[str, Any]] = {}
    for reading in extract_points(_unwrap(response)):
        day_str, hhmm = _split_power_datetime(str(reading.get("d", "")))
        try:
            day = date.fromisoformat(day_str)
            value = int(float(reading.get("v")))
        except (TypeError, ValueError):
            continue
        current = by_day.get(day)
        if current is None or value > current["value"]:
            by_day[day] = {
                "usage_point_id": usage_point_id,
                "date": day,
                "interval_start": hhmm,
                "value": value,
                "source": "myelectricaldata",
                "raw_data": reading,
            }
    return [by_day[d] for d in sorted(by_day)]


def _unwrap(data: Any) -> Any:
    """Réponse de la passerelle : {success, data} → data"""
    if isinstance(data, dict) and "data" in data and "success" in data:
        return data["data"]
    return data


def _interval_of(raw_data: Any) -> str:
    """Pas d'un point détaillé stocké : `p` (2026) ou `interval_length` (v5), PT30M par défaut"""
    if isinstance(raw_data, dict):
        return str(raw_data.get("p") or raw_data.get("interval_length") or "PT30M")
    return "PT30M"


def format_daily_response(
    usage_point_id: str,
    start: str,
    end: str,
    readings: list[dict[str, Any]],
    from_cache: bool = False,
    grandeur_metier: str = "CONS",
) -> dict[str, Any]:
    """Mesures quotidiennes (Wh) au format Data Connect 2026."""
    response = build_measure(
        usage_point_id, start, end, readings, grandeur_metier=grandeur_metier, grandeur_physique="EA", unite="Wh", pas="P1D"
    )
    response["_from_local_cache"] = from_cache
    return response


def format_detail_response(
    usage_point_id: str,
    start: str,
    end: str,
    readings: list[dict[str, Any]],
    from_cache: bool = False,
    grandeur_metier: str = "CONS",
) -> dict[str, Any]:
    """Courbe de charge (W) au format Data Connect 2026."""
    response = build_measure(
        usage_point_id, start, end, readings, grandeur_metier=grandeur_metier, grandeur_physique="PA", unite="W"
    )
    response["_from_local_cache"] = from_cache
    return response
