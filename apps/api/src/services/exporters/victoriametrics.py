"""VictoriaMetrics Exporter

Full-featured exporter to VictoriaMetrics time-series database.
Uses the InfluxDB line protocol for easy data insertion.

Metrics exported:
- electricity_consumption{usage_point_id, granularity} value_wh, value_kwh ; granularity=detailed adds
  energy_wh, energy_kwh (real energy of the slot) and power_w (average power, also what value_wh holds there,
  kept for existing dashboards), MED-257
- electricity_production{usage_point_id, granularity} same fields
- electricity_stats{usage_point_id, direction, period, tempo_color} value_wh, value_kwh, value_euro
- electricity_hchp{usage_point_id} hc_wh, hp_wh, hc_kwh, hp_kwh : one point per curve slot, at the timestamp of
  electricity_consumption{granularity=detailed}, split pro rata of the off-peak minutes (MED-253, #284)
- electricity_hchp_stats{usage_point_id, period} hc_wh, hp_wh, hc_kwh, hp_kwh : yesterday, this_week, this_month,
  this_year (analysis period), same figures as Home Assistant and MQTT
- tempo_color{date} color
- tempo_days{color} total, remaining
- ecowatt_level{day} value
"""

import asyncio
import dataclasses
import hashlib
import json
import logging
import math
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Collection
from itertools import groupby
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any, Optional

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .base import BaseExporter
from .ejp_rule import EjpRanges
from .offer_rules import OfferRanges
from .tariff import (
    TariffProfile,
    declared_interval_minutes,
    infer_interval_minutes,
    is_unknown_day,
    offpeak_slot_fraction,
    slot_wh,
)
from .tempo_balance import tempo_season_balance

logger = logging.getLogger(__name__)

# Raw export (MED-233): batches of 5000 lines (InfluxDB recommendation), a pause between two batches, and a
# cursor set back by a margin for the clocks of the application and the database
BATCH_SIZE = 5000
BATCH_PAUSE_SECONDS = 0.25
CURSOR_MARGIN = timedelta(minutes=5)
# Key of export_state set by every successful pass since the offer rules (MED-311), cf. known_before_offer_rules
OFFER_RULES_KEY = "offer_rules"
# Same for the EJP rule (issue #299), and days left out of electricity_hchp per PDL, missing from the EJP calendar:
# day -> cursor of the pass that left it out first (its older slots were sent before), None when none was sent
EJP_RULE_KEY = "ejp_rule"
EJP_PENDING_KEY = "ejp_pending"
# Relecture VictoriaMetrics (MED-259) : fenêtre commune au listage (start) et aux
# rollups PromQL. Sans elle, le listage ne rend que les noms vus depuis la veille
# et la requête instantanée ne voit pas un point de plusieurs jours. 30 ans couvrent
# tout historique Linky exportable, même sur une VM à -retentionPeriod long : VM ne
# parcourt que les partitions qui existent, la fenêtre au-delà de la rétention est gratuite.
VM_READ_WINDOW_DAYS = 30 * 365
VM_READ_WINDOW_SECONDS = VM_READ_WINDOW_DAYS * 86400
# Lectures de valeurs encadrées par deux lectures d'horodatages : un export concurrent
# qui ajoute un point entre les deux se voit, et la lecture est rejouée.
VM_READ_ATTEMPTS = 3
_sleep = asyncio.sleep


def _parse_export_state(state: Any) -> tuple[datetime | None, set[str]]:
    """Cursor and known series of config["export_state"]; unreadable = no state (whole history sent again)"""
    if not isinstance(state, dict) or not isinstance(state.get("series"), list):
        return None, set()
    try:
        cursor = datetime.fromisoformat(state["cursor"])
    except (KeyError, TypeError, ValueError):
        return None, set()
    if cursor.tzinfo is None:
        cursor = cursor.replace(tzinfo=UTC)
    return cursor, {series for series in state["series"] if isinstance(series, str)}


def same_target(old: dict[str, Any] | None, new: dict[str, Any] | None) -> bool:
    """Same write target (url and database): the cursor of export_state only holds for the target it was sent to"""
    old, new = old or {}, new or {}
    return (
        str(old.get("url") or "").rstrip("/") == str(new.get("url") or "").rstrip("/")
        and (old.get("database") or "myelectricaldata") == (new.get("database") or "myelectricaldata")
    )


async def store_export_state(db: AsyncSession, config: Any, export_state: dict[str, Any] | None) -> None:
    """Merge the export_state of a pass into config.config, as a NEW dict (JSON column change tracking)

    The row is read again first: a PUT saved during the pass (a first pass can last) is kept, and the state is
    dropped if that PUT changed the target. The caller commits.
    """
    if export_state is None:
        return
    sent_to = dict(config.config or {})
    await db.refresh(config)
    current = config.config or {}
    if not same_target(sent_to, current):
        logger.info("[VM] Target changed during the export: cursor not stored")
        return
    config.config = {**current, "export_state": export_state}


def hchp_fingerprint(profile: TariffProfile, ranges: list[tuple[int, int]]) -> str:
    """Stable fingerprint of what the HC/HP split depends on (MED-253)

    Stored in export_state ("<pdl>:hchp:<fingerprint>"): new off-peak ranges, seasons or full off-peak days give
    another key, and the whole curve history is split again. SeasonalRanges is a list: its seasons are read
    explicitly, and every list of ranges is sorted (the same minutes written in another order are the same split).
    Its fingerprint_base replaces its usual ranges: MED-318 corrected the fallback of a meter without any range, and
    only what comes next is corrected, the history already sent must not leave again.
    sha256 of a sorted JSON, never hash() (salted per process: history sent again at each restart).

    An offer with its own rule (OfferRanges, MED-311) adds a key, and ONLY such an offer: a payload changed for
    everyone would send every history again. Hours fixed by the offer do not depend on the meter.
    EJP: one constant key. A day added to its calendar must not send the whole history again (cf. EJP_PENDING_KEY).
    """
    if isinstance(ranges, EjpRanges):
        return hashlib.sha256(b"ejp").hexdigest()[:16]
    if isinstance(ranges, OfferRanges):
        rule = json.dumps(dataclasses.asdict(ranges.rule), sort_keys=True)
        meter = "" if ranges.rule.fixed_hours else hchp_fingerprint(profile, ranges.weekday)
        return hashlib.sha256(f"{rule}|{meter}".encode()).hexdigest()[:16]
    payload = {
        "ranges": sorted(list(r) for r in getattr(ranges, "fingerprint_base", ranges)),
        "summer": sorted(list(r) for r in getattr(ranges, "summer", [])),
        "winter": sorted(list(r) for r in getattr(ranges, "winter", [])),
        "since": str(getattr(ranges, "since", None) or ""),
        "weekend": profile.weekend_offpeak,
        "full_days": sorted(profile.full_offpeak_days),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]


def known_before_offer_rules(
    export_state: Any, known_series: set[str], pdl: str, ranges: list[tuple[int, int]]
) -> bool:
    """First pass after the update that brought the offer rules (MED-311): is the HC/HP history already sent?

    The user chose to correct what comes next only: on VictoriaMetrics every old point sent again is a duplicate.
    True when the state has the fingerprint this PDL had before its offer rule. Only for a state written before the
    update (no OFFER_RULES_KEY): later, the same fingerprint means a real change of offer, whose history is sent again.
    Same choice for the EJP rule, with its own key.
    """
    return (
        isinstance(ranges, (OfferRanges, EjpRanges))
        and isinstance(export_state, dict)
        and not export_state.get(EJP_RULE_KEY if isinstance(ranges, EjpRanges) else OFFER_RULES_KEY)
        and f"{pdl}:hchp:{hchp_fingerprint(ranges.meter_profile, ranges.meter)}" in known_series
    )


class VictoriaMetricsWriteError(Exception):
    """The target answered but refused the test write"""


def _pending_ejp_days(export_state: Any, pdl: str) -> dict[date, datetime | None]:
    """Days of EJP_PENDING_KEY for this PDL, with the instant since when their slots are unsent"""
    pending = export_state.get(EJP_PENDING_KEY) if isinstance(export_state, dict) else None
    days = pending.get(pdl) if isinstance(pending, dict) else None
    return {
        date.fromisoformat(day): datetime.fromisoformat(since) if since else None for day, since in (days or {}).items()
    }


def _day_runs(days: dict[date, datetime | None]) -> list[tuple[date, date, datetime | None]]:
    """Consecutive days of the same instant grouped into (first, last, since) periods"""
    runs: list[tuple[date, date, datetime | None]] = []
    for day, since in sorted(days.items(), key=lambda item: item[0]):
        if runs and day - runs[-1][1] == timedelta(days=1) and since == runs[-1][2]:
            runs[-1] = (runs[-1][0], day, since)
        else:
            runs.append((day, day, since))
    return runs


def _month_bounds(day: date) -> tuple[date, date]:
    """Premier et dernier jour du mois civil de day."""
    start = day.replace(day=1)
    return start, (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)


class VictoriaMetricsExporter(BaseExporter):
    """Full-featured VictoriaMetrics exporter

    Configuration:
        url: VictoriaMetrics URL (e.g., http://vm:8428)
        database: Database/tenant name (default: myelectricaldata)
        username: Basic auth username (optional)
        password: Basic auth password (optional)
        export_consumption: Export consumption data (default: True)
        export_production: Export production data (default: True)
        export_tempo: Export Tempo data (default: True)
        export_ecowatt: Export EcoWatt data (default: True)
        export_stats: Export aggregated statistics (default: True)

    Uses the InfluxDB line protocol endpoint for easy data insertion.
    """

    def _validate_config(self) -> None:
        """Validate VictoriaMetrics configuration"""
        if not self.config.get("url"):
            raise ValueError("VictoriaMetrics URL is required")

        self.url = self.config["url"].rstrip("/")
        self.database = self.config.get("database", "myelectricaldata")
        self.username = self.config.get("username")
        self.password = self.config.get("password")

        # Feature toggles
        self.export_consumption_enabled = self.config.get("export_consumption", True)
        self.export_production_enabled = self.config.get("export_production", True)
        self.export_tempo_enabled = self.config.get("export_tempo", True)
        self.export_ecowatt_enabled = self.config.get("export_ecowatt", True)
        self.export_stats_enabled = self.config.get("export_stats", True)

    def _get_auth(self) -> Optional[httpx.BasicAuth]:
        """Get basic auth if configured"""
        if self.username and self.password:
            return httpx.BasicAuth(self.username, self.password)
        return None

    async def test_connection(self) -> bool:
        """Test that the target accepts writes (VictoriaMetrics, InfluxDB 1.8, InfluxDB 2.x)

        Sends an EMPTY line protocol write to the same endpoint, database and
        credentials as the real export. The target authenticates the request and
        resolves the database (or bucket) without storing anything, so the status
        matches the one a real write would get. ``GET /health`` only proved that
        the service answered: InfluxDB 2.x without a token said ok, then refused
        every write with 401.

        Returns:
            True if the target accepts writes

        Raises:
            VictoriaMetricsWriteError: write refused (HTTP status, actionable French message)
            httpx.RequestError: target unreachable
        """
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                f"{self.url}/write",
                params={"db": self.database},
                content=b"",
                headers={"Content-Type": "text/plain"},
                auth=self._get_auth(),
            )

        if not response.is_success:
            raise VictoriaMetricsWriteError(self._write_refused_message(response.status_code))

        logger.info(f"[VM] Write accepted by {self.url} (db={self.database})")
        return True

    def _write_refused_message(self, status: int) -> str:
        """Explain a refused test write in French, with the fix for each target"""
        if status in (401, 403):
            return (
                f"écriture refusée (HTTP {status}) : identifiants refusés. "
                "InfluxDB 2.x : mettre un jeton API avec droit d'écriture sur le bucket "
                "dans le champ mot de passe (nom d'utilisateur quelconque). "
                "InfluxDB 1.8 ou VictoriaMetrics : vérifier l'utilisateur et le mot de passe."
            )
        if status == 404:
            return (
                f"écriture refusée (HTTP 404) : base « {self.database} » introuvable, "
                f"ou {self.url}/write n'existe pas. "
                f"InfluxDB 1.8 : créer la base (CREATE DATABASE \"{self.database}\"). "
                "InfluxDB 2.x : le champ base doit porter le nom exact d'un bucket existant. "
                "Vérifier aussi l'URL : adresse du service seule, sans chemin (ex. http://hote:8428), "
                "le chemin /write est ajouté automatiquement."
            )
        return f"écriture refusée (HTTP {status}) par {self.url}/write."

    def _to_line_protocol(
        self,
        measurement: str,
        tags: dict[str, str],
        fields: dict[str, Any],
        timestamp_ns: int,
    ) -> str:
        """Convert data to InfluxDB line protocol format

        Format: measurement,tag1=val1,tag2=val2 field1=val1,field2=val2 timestamp

        Args:
            measurement: Measurement name
            tags: Tag key-value pairs
            fields: Field key-value pairs
            timestamp_ns: Timestamp in nanoseconds

        Returns:
            Line protocol string
        """
        # Tags
        tag_str = ",".join(f"{k}={v}" for k, v in sorted(tags.items()))
        if tag_str:
            tag_str = "," + tag_str

        # Fields
        field_parts = []
        for k, v in fields.items():
            if isinstance(v, bool):
                field_parts.append(f"{k}={str(v).lower()}")
            elif isinstance(v, int):
                field_parts.append(f"{k}={v}i")
            elif isinstance(v, float):
                field_parts.append(f"{k}={v}")
            elif isinstance(v, str):
                field_parts.append(f'{k}="{v}"')
        field_str = ",".join(field_parts)

        return f"{measurement}{tag_str} {field_str} {timestamp_ns}"

    async def export_consumption(
        self,
        usage_point_id: str,
        data: list[dict[str, Any]],
        granularity: str,
    ) -> int:
        """Export consumption records given by the caller (BaseExporter contract)

        The planned and manual exports go through run_full_export (MED-233); this entry point only
        shares its sender (batches of BATCH_SIZE lines, one HTTP client).

        Returns:
            Number of records exported
        """
        return await self._export_records("consumption", usage_point_id, data, granularity)

    async def export_production(
        self,
        usage_point_id: str,
        data: list[dict[str, Any]],
        granularity: str,
    ) -> int:
        """Export production records given by the caller (BaseExporter contract), see export_consumption"""
        return await self._export_records("production", usage_point_id, data, granularity)

    async def _export_records(
        self,
        direction: str,
        usage_point_id: str,
        data: list[dict[str, Any]],
        granularity: str,
    ) -> int:
        lines = []
        for record in data:
            date_str = record.get("date", "")
            try:
                if isinstance(date_str, str):
                    dt = datetime.fromisoformat(date_str.replace(" ", "T").replace("Z", "+00:00"))
                else:
                    dt = datetime.combine(date_str, datetime.min.time())
                timestamp_ns = int(dt.timestamp() * 1e9)
            except (ValueError, AttributeError):
                continue
            # Pas connu seulement s'il est déclaré : sans lui, power_w seul, pas d'énergie inventée sur 30 min (MED-257)
            minutes = declared_interval_minutes(record.get("raw_data")) if granularity == "detailed" else None
            lines.append(self._raw_line(
                direction, usage_point_id, granularity, record.get("value", 0), timestamp_ns, minutes
            ))

        if lines:
            await self._send_lines(lines)
            logger.info(f"[VM] Exported {direction} for {usage_point_id}: {len(lines)} records")
        return len(lines)

    def _raw_line(
        self,
        direction: str,
        usage_point_id: str,
        granularity: str,
        value: int,
        timestamp_ns: int,
        minutes: int | None = None,
    ) -> str:
        """Raw point: value_wh/value_kwh as stored (a detailed curve holds W there, kept for existing dashboards)

        A detailed slot (MED-257) adds power_w, the average power, always an integer (a field changing type
        rejects the whole batch on InfluxDB 1.8). minutes (its step), when known, adds energy_wh/energy_kwh, the
        real energy of the slot (W x step / 60, same as Home Assistant, MQTT and HC/HP), always floats: without
        a known step, no energy invented on 30 min.
        """
        fields: dict[str, Any] = {"value_wh": value, "value_kwh": value / 1000}
        if minutes is not None:
            energy_wh = float(slot_wh(value or 0, minutes))
            fields.update(energy_wh=energy_wh, energy_kwh=energy_wh / 1000)
        if granularity == "detailed":
            fields["power_w"] = int(value or 0)
        return self._to_line_protocol(
            measurement=f"electricity_{direction}",
            tags={"usage_point_id": usage_point_id, "granularity": granularity},
            fields=fields,
            timestamp_ns=timestamp_ns,
        )

    # =========================================================================
    # FULL EXPORT METHOD
    # =========================================================================

    async def run_full_export(
        self,
        db: AsyncSession,
        usage_point_ids: list[str],
        *,
        export_consumption: bool | None = None,
        export_production: bool | None = None,
        export_detailed: bool | None = None,
        export_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run the VictoriaMetrics export for all PDLs: the only path of the button and the scheduler (MED-233)

        Raw consumption/production (daily, and detailed when enabled) is incremental:
        - a series (pdl:direction:granularity) absent from export_state sends its whole history
          (first pass, PDL added, box ticked);
        - a known series sends only the records written since the cursor (updated_at), old days
          filled backwards by the sync included.
        Aggregated statistics, Tempo and EcoWatt (timestamped now) are recomputed at each pass.

        export_consumption/production/detailed: columns of the export configuration; None falls back
        on the JSON flags of the configuration (default True), kept for direct callers.

        The returned export_state carries the new cursor (start of the pass minus CURSOR_MARGIN) and the
        enabled series. It only moves when the whole raw data was built and sent: a failure gives back
        export_state unchanged, and the next pass sends the same records again (InfluxDB replaces a rewritten point;
        VictoriaMetrics keeps a copy unless started with -dedup.minScrapeInterval, measured in MED-233).
        """
        from ..statistics import StatisticsService

        with_consumption_data = self._flag(export_consumption, self.export_consumption_enabled)
        with_production_data = self._flag(export_production, self.export_production_enabled)
        with_detailed = self._flag(export_detailed, True)

        started_at = datetime.now(UTC)
        cursor, known_series = _parse_export_state(export_state)

        stats = StatisticsService(db)
        results: dict[str, Any] = {
            "consumption": 0,
            "production": 0,
            "hchp": 0,
            "stats": 0,
            "tempo": 0,
            "ecowatt": 0,
            "batches": 0,
            "errors": [],
            "export_state": export_state,
        }

        lines: list[str] = []
        now_ns = int(datetime.now().timestamp() * 1e9)
        raw_ok = True
        enabled_series: list[str] = []
        ejp_pending: dict[str, dict[str, str | None]] = {}

        # Global exports (not PDL-specific)
        if self.export_ecowatt_enabled:
            try:
                ecowatt_lines = await self._build_ecowatt_lines(db, now_ns)
                lines.extend(ecowatt_lines)
                results["ecowatt"] = len(ecowatt_lines)
            except Exception as e:
                logger.error(f"[VM] EcoWatt export failed: {e}")
                results["errors"].append(f"ecowatt: {str(e)}")

        if self.export_tempo_enabled:
            try:
                tempo_lines = await self._build_tempo_global_lines(db, now_ns)
                lines.extend(tempo_lines)
                results["tempo"] += len(tempo_lines)
            except Exception as e:
                logger.error(f"[VM] Tempo global export failed: {e}")
                results["errors"].append(f"tempo_global: {str(e)}")

        # PDL production seule : ni consommation brute, ni stats ni Tempo de consommation (#234, MED-173)
        no_consumption = await self._pdls_without_consumption(db, usage_point_ids)

        # Lines, counts and series kept per PDL until the sending
        shared = await self._shared_pdls(db, usage_point_ids)
        blocks: dict[str, tuple[list[str], Counter[str], list[str]]] = {}

        # Per-PDL exports
        for pdl in usage_point_ids:
            pdl_lines, counts, pdl_series = blocks[pdl] = ([], Counter(), [])
            with_consumption = pdl not in no_consumption

            # Raw data: an error here holds the cursor back (its records would be skipped for good)
            for series in self._raw_series(pdl, with_consumption_data and with_consumption,
                                           with_production_data, with_detailed):
                pdl_series.append(series)
                _, direction, granularity = series.split(":")
                since = cursor if series in known_series else None
                try:
                    async for chunk in self._iter_raw_lines(db, pdl, direction, granularity, since=since):
                        pdl_lines.extend(chunk)
                        counts[direction] += len(chunk)
                except Exception as e:
                    raw_ok = False
                    logger.error(f"[VM] Raw {series} export failed: {e}")
                    results["errors"].append(f"{series}: {str(e)}")

            # HC/HP split of the curve (MED-253): incremental like the raw data, an error holds the cursor back
            if with_consumption_data and with_consumption and with_detailed:
                try:
                    tariff = await self._hchp_tariff(db, pdl)
                    if tariff:
                        key = f"{pdl}:hchp:{hchp_fingerprint(*tariff)}"
                        pdl_series.append(key)
                        known = key in known_series or known_before_offer_rules(export_state, known_series, pdl, tariff[1])
                        since = cursor if known else None
                        # Days missing from the EJP calendar at a previous pass: every unsent slot, once they are known
                        pending = _pending_ejp_days(export_state, pdl) if since else {}
                        waiting = {day: unsent for day, unsent in pending.items() if is_unknown_day(tariff[1], day)}
                        ready = {day: unsent for day, unsent in pending.items() if day not in waiting}
                        for start, end, unsent in _day_runs(ready):
                            async for chunk in self._iter_hchp_lines(db, pdl, *tariff, since=unsent, start=start, end=end):
                                pdl_lines.extend(chunk)
                                counts["hchp"] += len(chunk)
                        skipped: set[date] = set()
                        async for chunk in self._iter_hchp_lines(
                            db, pdl, *tariff, since=since, exclude=pending, skipped=skipped
                        ):
                            pdl_lines.extend(chunk)
                            counts["hchp"] += len(chunk)
                        waiting.update(dict.fromkeys(skipped, since))
                        if waiting:
                            ejp_pending[pdl] = {
                                day.isoformat(): unsent.isoformat() if unsent else None
                                for day, unsent in sorted(waiting.items(), key=lambda item: item[0])
                            }
                            logger.warning(
                                f"[VM] {pdl}: {len(waiting)} days missing from the EJP calendar left out of electricity_hchp "
                                f"({min(waiting)} -> {max(waiting)}), sent once they are known"
                            )
                except Exception as e:
                    raw_ok = False
                    logger.error(f"[VM] HC/HP export failed for {pdl}: {e}")
                    results["errors"].append(f"{pdl}:hchp: {str(e)}")

            # Statistics and Tempo: an error is reported but does not hold the cursor back
            try:
                # Période d'analyse (MED-177) : lue une fois par PDL, partagée par les deux séries this_year
                year_window = None
                if self.export_stats_enabled or (self.export_tempo_enabled and with_consumption):
                    year_window = await self._this_year_window(db, pdl)

                # Aggregated statistics
                if self.export_stats_enabled:
                    directions = ("consumption", "production") if with_consumption else ("production",)
                    stats_lines = await self._build_stats_lines(stats, pdl, now_ns, directions, year_window)
                    if with_consumption:
                        stats_lines += await self._build_hchp_stats_lines(db, pdl, now_ns)
                    pdl_lines.extend(stats_lines)
                    counts["stats"] += len(stats_lines)

                # Tempo consumption by color
                if self.export_tempo_enabled and with_consumption:
                    tempo_consumption_lines = await self._build_tempo_consumption_lines(
                        stats, pdl, now_ns, year_window
                    )
                    pdl_lines.extend(tempo_consumption_lines)
                    counts["tempo"] += len(tempo_consumption_lines)

            except Exception as e:
                logger.error(f"[VM] Export failed for PDL {pdl}: {e}")
                results["errors"].append(f"{pdl}: {str(e)}")

        # Everything leaves at the end of the pass: nothing of a shared PDL removed (and purged) meanwhile (MED-330)
        try:
            removed = await self._removed_shares(db, shared)
        except Exception as e:
            removed, raw_ok = shared, False
            logger.error(f"[VM] Shared PDLs not checked before sending, left out of this pass: {e}")
            results["errors"].append(f"shared: {str(e)}")
        for pdl, (pdl_lines, counts, pdl_series) in blocks.items():
            if pdl in removed:
                logger.info(f"[VM] {pdl}: shared PDL removed during the export, {len(pdl_lines)} metrics not sent")
                continue
            lines.extend(pdl_lines)
            enabled_series.extend(pdl_series)
            for key, count in counts.items():
                results[key] += count

        # Send everything through one HTTP client, in batches of BATCH_SIZE lines
        if lines:
            try:
                await self._send_lines(lines, **self._drop_between_batches(db, shared, lines, removed))
                results["batches"] = math.ceil(len(lines) / BATCH_SIZE)
                logger.info(f"[VM] Sent {len(lines)} metrics in {results['batches']} batch(es)")
            except Exception as e:
                raw_ok = False
                logger.error(f"[VM] Failed to send metrics: {e}")
                results["errors"].append(f"send: {str(e)}")

        if raw_ok:
            results["export_state"] = {
                "cursor": (started_at - CURSOR_MARGIN).isoformat(),
                # A share removed during the sending leaves the cursor too, as one removed before it
                "series": sorted(series for series in enabled_series if series.split(":")[0] not in removed),
                OFFER_RULES_KEY: True,
                EJP_RULE_KEY: True,
            }
            # Nothing to catch up for a share removed: it leaves with its series
            if pending_days := {pdl: days for pdl, days in ejp_pending.items() if pdl not in removed}:
                results["export_state"][EJP_PENDING_KEY] = pending_days

        logger.info(
            f"[VM] Full export completed: raw consumption={results['consumption']} "
            f"production={results['production']} hchp={results['hchp']} stats={results['stats']} tempo={results['tempo']} "
            f"ecowatt={results['ecowatt']} batches={results['batches']} errors={len(results['errors'])}"
        )
        return results

    async def run_backfill(
        self,
        db: AsyncSession,
        usage_point_ids: list[str],
        *,
        start: date | None = None,
        end: date | None = None,
        export_consumption: bool = True,
        export_production: bool = True,
        export_detailed: bool = True,
        hchp_only: bool = False,
    ) -> dict[str, Any]:
        """Send the raw history of a period again (MED-233), whatever the cursor

        start/end None: from the first to the last record in base. Raw data only (statistics, Tempo
        and EcoWatt are timestamped now and belong to run_full_export). The cursor of run_full_export
        is neither read nor moved: the caller keeps export_state as it is.
        hchp_only: the HC/HP split only (MED-253), to rebuild electricity_hchp after deleting it on
        VictoriaMetrics without sending the raw curve again (a point sent twice is a duplicate there).
        Days missing from the EJP calendar are reported as an error: nothing sends them later.
        """
        results: dict[str, Any] = {"consumption": 0, "production": 0, "hchp": 0, "batches": 0, "errors": []}
        lines: list[str] = []
        no_consumption = await self._pdls_without_consumption(db, usage_point_ids)

        shared = await self._shared_pdls(db, usage_point_ids)
        blocks: dict[str, tuple[list[str], Counter[str]]] = {}

        for pdl in usage_point_ids:
            pdl_lines, counts = blocks[pdl] = ([], Counter())
            raw_series = [] if hchp_only else self._raw_series(
                pdl, export_consumption and pdl not in no_consumption, export_production, export_detailed
            )
            for series in raw_series:
                _, direction, granularity = series.split(":")
                try:
                    async for chunk in self._iter_raw_lines(db, pdl, direction, granularity, start=start, end=end):
                        pdl_lines.extend(chunk)
                        counts[direction] += len(chunk)
                except Exception as e:
                    logger.error(f"[VM] Backfill {series} failed: {e}")
                    results["errors"].append(f"{series}: {str(e)}")

            # HC/HP split of the same period (MED-253), with the current off-peak ranges
            if export_consumption and export_detailed and pdl not in no_consumption:
                try:
                    tariff = await self._hchp_tariff(db, pdl)
                    if tariff:
                        skipped: set[date] = set()
                        async for chunk in self._iter_hchp_lines(db, pdl, *tariff, start=start, end=end, skipped=skipped):
                            pdl_lines.extend(chunk)
                            counts["hchp"] += len(chunk)
                        if skipped:
                            message = (
                                f"{pdl} : heures normales et de pointe non envoyées pour {len(skipped)} jour(s) absent(s) du "
                                f"calendrier EJP ({min(skipped)} au {max(skipped)}), rattrapage à relancer une fois le "
                                "calendrier synchronisé"
                            )
                            logger.warning(f"[VM] {message}")
                            results["errors"].append(message)
                except Exception as e:
                    logger.error(f"[VM] Backfill HC/HP failed for {pdl}: {e}")
                    results["errors"].append(f"{pdl}:hchp: {str(e)}")

        # Same rule as run_full_export: nothing of a shared PDL removed meanwhile (MED-330)
        try:
            removed = await self._removed_shares(db, shared)
        except Exception as e:
            removed = shared
            logger.error(f"[VM] Shared PDLs not checked before sending, left out of this backfill: {e}")
            results["errors"].append(f"shared: {str(e)}")
        for pdl, (pdl_lines, counts) in blocks.items():
            if pdl in removed:
                logger.info(f"[VM] {pdl}: shared PDL removed during the backfill, {len(pdl_lines)} metrics not sent")
                continue
            lines.extend(pdl_lines)
            for key, count in counts.items():
                results[key] += count

        if lines:
            try:
                await self._send_lines(lines, **self._drop_between_batches(db, shared, lines, removed))
                results["batches"] = math.ceil(len(lines) / BATCH_SIZE)
            except Exception as e:
                logger.error(f"[VM] Backfill send failed: {e}")
                results["errors"].append(f"send: {str(e)}")

        logger.info(
            f"[VM] Backfill {start or 'début'} → {end or 'fin'} completed: consumption={results['consumption']} "
            f"production={results['production']} hchp={results['hchp']} batches={results['batches']} errors={len(results['errors'])}"
        )
        return results

    @staticmethod
    def _flag(value: bool | None, default: bool) -> bool:
        return default if value is None else bool(value)

    @staticmethod
    def _raw_series(pdl: str, with_consumption: bool, with_production: bool, with_detailed: bool) -> list[str]:
        """Raw series pdl:direction:granularity enabled for a PDL"""
        directions = [d for d, enabled in (("consumption", with_consumption), ("production", with_production)) if enabled]
        granularities = ["daily", "detailed"] if with_detailed else ["daily"]
        return [f"{pdl}:{direction}:{granularity}" for direction in directions for granularity in granularities]

    async def _this_year_window(self, db: AsyncSession, usage_point_id: str) -> tuple[date, date] | None:
        """Fenêtre `this_year` selon la période d'analyse du propriétaire du PDL (MED-177).

        None = aucune préférence enregistrée : année civile, appels d'avant inchangés, pour ne pas changer le
        sens de `period="this_year"` des tableaux Grafana existants. Sinon, du début de période à hier inclus
        (même fenêtre que Home Assistant et MQTT, MED-38).
        """
        from .analysis_period import analysis_year_window, load_analysis_period

        period = await load_analysis_period(db, usage_point_id)
        if not period:
            return None
        return analysis_year_window(period, date.today())

    def _drop_between_batches(
        self, db: AsyncSession, shared: set[str], lines: list[str], removed: set[str]
    ) -> dict[str, Any]:
        """Extra argument of _send_lines for a pass holding shared PDLs (MED-330), nothing without one

        A share removed (and purged) while the batches leave loses its lines not sent yet; its PDL joins `removed`.
        `lines` is shortened in place: what the caller counts afterwards is what left.
        """
        if not shared:
            return {}

        async def drop(sent: int) -> None:
            gone = await self._removed_shares(db, shared - removed)
            if not gone:
                return
            removed.update(gone)
            tags = [f"usage_point_id={pdl}" for pdl in gone]
            before = len(lines)
            lines[sent:] = [line for line in lines[sent:] if not any(tag in line for tag in tags)]
            logger.info(f"[VM] Shared PDL removed during the sending, {before - len(lines)} metrics not sent")

        return {"before_batch": drop}

    async def _send_lines(self, lines: list[str], before_batch: Callable[[int], Awaitable[None]] | None = None) -> None:
        """Send lines in batches of BATCH_SIZE through ONE HTTP client, pausing between batches (MED-233)

        BATCH_SIZE follows the InfluxDB recommendation (5000 lines per write); the pause spares the target
        during a first pass that sends years of curve. The first refused batch raises: the rest is not sent.
        before_batch(number of lines sent) runs after each pause and may shorten what is left of `lines`.
        """
        async with httpx.AsyncClient(timeout=30.0) as client:
            sent = 0
            while sent < len(lines):
                if sent:
                    await _sleep(BATCH_PAUSE_SECONDS)
                    if before_batch:
                        await before_batch(sent)
                        if sent >= len(lines):
                            break
                response = await client.post(
                    f"{self.url}/write",
                    params={"db": self.database},
                    content="\n".join(lines[sent : sent + BATCH_SIZE]),
                    headers={"Content-Type": "text/plain"},
                    auth=self._get_auth(),
                )
                response.raise_for_status()
                sent += BATCH_SIZE

    # =========================================================================
    # DATA LINES BUILDERS
    # =========================================================================

    @staticmethod
    def _slot_timestamp_ns(day: date, interval_start: str | None) -> int:
        """Timestamp of a raw record (naive datetime of the process, as since MED-233); ValueError if unreadable"""
        if interval_start:
            hour, minute = map(int, interval_start.split(":"))
            dt = datetime.combine(day, datetime.min.time().replace(hour=hour, minute=minute))
        else:
            dt = datetime.combine(day, datetime.min.time())
        return int(dt.timestamp() * 1e9)

    @staticmethod
    def _period_conditions(model: Any, start: date | None, end: date | None) -> list[Any]:
        conditions = []
        if start is not None:
            conditions.append(model.date >= start)
        if end is not None:
            conditions.append(model.date <= end)
        return conditions

    async def _iter_month_rows(
        self, db: AsyncSession, model: Any, conditions: list[Any], columns: list[Any]
    ) -> AsyncIterator[list[Any]]:
        """Rows (columns) matching conditions, one civil month per query, ordered by date then interval_start

        Columns only (not the entity, whose raw_data JSON would be loaded for ~52 000 rows of curve), and
        one short query per month: SQLite keeps no read lock between two months (MED-233).
        """
        first, last = (await db.execute(select(func.min(model.date), func.max(model.date)).where(*conditions))).one()
        if first is None:
            return

        month = first.replace(day=1)
        while month <= last:
            month_end = _month_bounds(month)[1]
            rows = (
                await db.execute(
                    select(*columns)
                    .where(*conditions, model.date >= month, model.date <= month_end)
                    .order_by(model.date, model.interval_start)
                )
            ).all()
            if rows:
                yield list(rows)
            month = month_end + timedelta(days=1)

    async def _iter_raw_lines(
        self,
        db: AsyncSession,
        usage_point_id: str,
        direction: str,
        granularity: str,
        *,
        since: datetime | None = None,
        start: date | None = None,
        end: date | None = None,
    ) -> AsyncIterator[list[str]]:
        """Line protocol of one raw series, one civil month per query (MED-233)

        since: records written (updated_at) since this instant only; None = whole history.
        start/end: bounds of the period (inclusive), None = open.
        """
        from ...models.client_mode import ConsumptionData, DataGranularity, ProductionData

        model = ProductionData if direction == "production" else ConsumptionData
        if granularity == "detailed":
            # Curve (MED-257): the step of each slot gives its real energy, so the slots go through the same
            # walk as HC/HP (raw_data loaded, step inferred from whole days)
            async for slots in self._iter_curve_slots(db, model, usage_point_id, since=since, start=start, end=end):
                chunk = []
                for day, interval_start, value, minutes in slots:
                    try:
                        timestamp_ns = self._slot_timestamp_ns(day, interval_start)
                    except ValueError as e:
                        logger.debug(f"[VM] Skip {usage_point_id} {day} {interval_start}: {e}")
                        continue
                    chunk.append(self._raw_line(direction, usage_point_id, granularity, value, timestamp_ns, minutes))
                if chunk:
                    yield chunk
            return

        # Daily: already Wh, and its raw_data has no step (#251): never converted
        conditions = [
            model.usage_point_id == usage_point_id,
            model.granularity == DataGranularity(granularity),
            *self._period_conditions(model, start, end),
        ]
        if since is not None:
            conditions.append(model.updated_at >= since)

        columns = [model.date, model.interval_start, model.value]
        async for rows in self._iter_month_rows(db, model, conditions, columns):
            chunk = []
            for day, interval_start, value in rows:
                try:
                    timestamp_ns = self._slot_timestamp_ns(day, interval_start)
                except ValueError as e:
                    logger.debug(f"[VM] Skip {usage_point_id} {day} {interval_start}: {e}")
                    continue
                chunk.append(self._raw_line(direction, usage_point_id, granularity, value, timestamp_ns))
            if chunk:
                yield chunk

    # =========================================================================
    # HC/HP (MED-253, #284)
    # =========================================================================

    async def _hchp_tariff(
        self, db: AsyncSession, usage_point_id: str
    ) -> tuple[TariffProfile, list[tuple[int, int]]] | None:
        """Profile and CURRENT off-peak ranges of a PDL, None when nothing can be split (same guard as HA and MQTT)

        BASE, or neither off-peak range nor full off-peak day: no HC/HP series at all.
        """
        profile, ranges, _ = await self._get_pdl_contract_info(db, usage_point_id)
        if profile.family == "BASE" or (
            not ranges and not profile.weekend_offpeak and not profile.full_offpeak_days
        ):
            return None
        return profile, ranges

    async def _iter_hchp_lines(
        self,
        db: AsyncSession,
        usage_point_id: str,
        profile: TariffProfile,
        ranges: list[tuple[int, int]],
        *,
        since: datetime | None = None,
        start: date | None = None,
        end: date | None = None,
        exclude: Collection[date] = (),
        skipped: set[date] | None = None,
    ) -> AsyncIterator[list[str]]:
        """electricity_hchp lines: one point per curve slot, at the timestamp of the raw detailed point

        The curve holds an average power (W) over the slot: energy = W x step / 60, the step being the one
        Enedis declares (raw_data "p", like Home Assistant and MQTT), else inferred from the interval_start of
        the whole day (30 min by default for HA and MQTT, wrong for an hourly curve imported without step).
        The energy is split pro rata of
        the off-peak minutes of the slot (23:32-05:32 on a 30 min curve: 28/30 and 2/30), with the CURRENT
        ranges for the whole history, like V1, Home Assistant and MQTT. Both fields are always written, 0
        included, as floats (an int then a float is a field type conflict for InfluxDB 1.8).

        since: only the slots written since this instant, but the step is still inferred from every slot of
        their days (a lone slot of an hourly curve would otherwise fall back to 30 min).
        exclude: days not sent. skipped: receives the days the EJP calendar can still bring, left out.
        """
        from ...models.client_mode import ConsumptionData

        async for slots in self._iter_curve_slots(
            db, ConsumptionData, usage_point_id, since=since, start=start, end=end
        ):
            chunk = []
            for day, interval_start, value, minutes in slots:
                if day in exclude:
                    continue
                if skipped is not None and isinstance(ranges, EjpRanges) and ranges.is_pending(day):
                    skipped.add(day)
                fraction = offpeak_slot_fraction(
                    day, interval_start, ranges, profile.weekend_offpeak, minutes, profile.full_offpeak_days
                )
                if fraction is None:
                    continue
                try:
                    timestamp_ns = self._slot_timestamp_ns(day, interval_start)
                except ValueError as e:
                    logger.debug(f"[VM] Skip HC/HP {usage_point_id} {day} {interval_start}: {e}")
                    continue
                wh = slot_wh(value or 0, minutes)
                chunk.append(self._hchp_line(
                    "electricity_hchp", {"usage_point_id": usage_point_id},
                    wh * fraction, wh * (1 - fraction), timestamp_ns,
                ))
            if chunk:
                yield chunk

    async def _iter_curve_slots(
        self,
        db: AsyncSession,
        model: Any,
        usage_point_id: str,
        *,
        since: datetime | None = None,
        start: date | None = None,
        end: date | None = None,
    ) -> AsyncIterator[list[tuple[date, str | None, int, int]]]:
        """Slots (day, interval_start, value in W, step in minutes) of a detailed curve, one civil month per query

        Step: the one Enedis declares (raw_data "p"), else inferred from the interval_start of the whole day
        (30 min when the day has a single slot). Shared by the raw detailed points and the HC/HP split (MED-257).

        since: only the slots written since this instant, but their whole days are read so the step is still
        inferred from every slot (a lone fresh slot of an hourly curve would otherwise fall back to 30 min).
        """
        from ...models.client_mode import DataGranularity

        base = [
            model.usage_point_id == usage_point_id,
            model.granularity == DataGranularity.DETAILED,
            *self._period_conditions(model, start, end),
        ]
        columns = [model.date, model.interval_start, model.value, model.raw_data]
        conditions = list(base)
        if since is not None:
            fresh = model.updated_at >= since
            conditions.append(model.date.in_(select(model.date).where(*base, fresh)))
            columns.append(fresh.label("fresh"))

        async for rows in self._iter_month_rows(db, model, conditions, columns):
            slots = []
            for day, day_rows in groupby(rows, key=lambda row: row[0]):
                day_slots = list(day_rows)
                inferred = infer_interval_minutes(row[1] for row in day_slots)
                for row in day_slots:
                    if since is not None and not row[4]:
                        continue
                    _, interval_start, value, raw_data = row[:4]
                    slots.append((day, interval_start, value, declared_interval_minutes(raw_data) or inferred))
            if slots:
                yield slots

    def _hchp_line(self, measurement: str, tags: dict[str, str], hc_wh: float, hp_wh: float, timestamp_ns: int) -> str:
        hc_wh, hp_wh = float(hc_wh), float(hp_wh)
        return self._to_line_protocol(
            measurement=measurement,
            tags=tags,
            fields={"hc_wh": hc_wh, "hp_wh": hp_wh, "hc_kwh": hc_wh / 1000, "hp_kwh": hp_wh / 1000},
            timestamp_ns=timestamp_ns,
        )

    async def _build_hchp_stats_lines(self, db: AsyncSession, usage_point_id: str, now_ns: int) -> list[str]:
        """electricity_hchp_stats lines: HC/HP totals of yesterday, this week, this month and this year

        Same figures as Home Assistant and MQTT (BaseExporter._get_hp_hc_summary, kWh rounded to 2 decimals,
        "this_year" = analysis period). Nothing for BASE, without off-peak range or without curve.
        A separate measurement: a tariff tag on electricity_stats would double a sum by (direction).
        """
        summary = await self._get_hp_hc_summary(db, usage_point_id, date.today())
        if not summary:
            return []
        return [
            self._hchp_line(
                "electricity_hchp_stats", {"usage_point_id": usage_point_id, "period": period},
                summary[f"{period}_hc_kwh"] * 1000, summary[f"{period}_hp_kwh"] * 1000, now_ns,
            )
            for period in ("yesterday", "this_week", "this_month", "this_year")
        ]

    async def _build_stats_lines(
        self,
        stats: Any,
        usage_point_id: str,
        now_ns: int,
        directions: tuple[str, ...] = ("consumption", "production"),
        year_window: tuple[date, date] | None = None,
    ) -> list[str]:
        """Build InfluxDB lines for aggregated statistics (directions : sans consumption pour un PDL production seule)

        year_window : fenêtre de la période d'analyse pour `this_year` (MED-177), None = année civile.

        this_year, this_month et this_week comptent, comme Home Assistant, un jour sans relevé DAILY mais à courbe
        complète (#238, MED-197) : la veille arrive souvent en courbe avant son quotidien.
        """
        lines = []
        today = date.today()
        year_start, year_end = year_window or (date(today.year, 1, 1), date(today.year, 12, 31))
        month_start, month_end = _month_bounds(today)
        week_start = today - timedelta(days=today.weekday())
        week_end = week_start + timedelta(days=6)

        for direction in directions:
            # This Year
            year_total = await stats.get_date_range_total(usage_point_id, year_start, year_end, direction)
            lines.append(self._to_line_protocol(
                measurement="electricity_stats",
                tags={"usage_point_id": usage_point_id, "direction": direction, "period": "this_year"},
                fields={"value_wh": year_total, "value_kwh": year_total / 1000},
                timestamp_ns=now_ns,
            ))

            # This Month
            month_total = await stats.get_date_range_total(usage_point_id, month_start, month_end, direction)
            lines.append(self._to_line_protocol(
                measurement="electricity_stats",
                tags={"usage_point_id": usage_point_id, "direction": direction, "period": "this_month"},
                fields={"value_wh": month_total, "value_kwh": month_total / 1000},
                timestamp_ns=now_ns,
            ))

            # This Week
            week_total = await stats.get_date_range_total(usage_point_id, week_start, week_end, direction)
            lines.append(self._to_line_protocol(
                measurement="electricity_stats",
                tags={"usage_point_id": usage_point_id, "direction": direction, "period": "this_week"},
                fields={"value_wh": week_total, "value_kwh": week_total / 1000},
                timestamp_ns=now_ns,
            ))

            # Linear stats (year, year-1, year-2, year-3)
            for years_back in range(4):
                year_label = "year" if years_back == 0 else f"year_{years_back}"
                linear_total = await stats.get_linear_year_total(usage_point_id, years_back, direction)
                lines.append(self._to_line_protocol(
                    measurement="electricity_linear",
                    tags={"usage_point_id": usage_point_id, "direction": direction, "offset": year_label},
                    fields={"value_wh": linear_total, "value_kwh": linear_total / 1000},
                    timestamp_ns=now_ns,
                ))

        return lines

    # =========================================================================
    # TEMPO LINES BUILDERS
    # =========================================================================

    async def _build_tempo_global_lines(self, db: AsyncSession, now_ns: int) -> list[str]:
        """Build InfluxDB lines for global Tempo data"""
        from ...models.tempo_day import TempoDay

        lines = []
        today = date.today()
        tomorrow = today + timedelta(days=1)

        # Color map for numeric values (for graphing)
        color_values = {"BLUE": 1, "WHITE": 2, "RED": 3, "UNKNOWN": 0}

        # Today's color
        today_str = today.isoformat()
        result = await db.execute(select(TempoDay).where(TempoDay.id == today_str))
        today_tempo = result.scalar_one_or_none()

        today_color = today_tempo.color.value if today_tempo else "UNKNOWN"
        lines.append(self._to_line_protocol(
            measurement="tempo_color",
            tags={"day": "today"},
            fields={"color": today_color, "color_value": color_values.get(today_color, 0)},
            timestamp_ns=now_ns,
        ))

        # Tomorrow's color
        tomorrow_str = tomorrow.isoformat()
        result = await db.execute(select(TempoDay).where(TempoDay.id == tomorrow_str))
        tomorrow_tempo = result.scalar_one_or_none()

        tomorrow_color = tomorrow_tempo.color.value if tomorrow_tempo else "UNKNOWN"
        lines.append(self._to_line_protocol(
            measurement="tempo_color",
            tags={"day": "tomorrow"},
            fields={"color": tomorrow_color, "color_value": color_values.get(tomorrow_color, 0)},
            timestamp_ns=now_ns,
        ))

        # Saison Tempo : `total` = jours jusqu'à aujourd'hui inclus, `remaining` déduit aussi demain s'il est annoncé
        for color, days in (await tempo_season_balance(db, today)).items():
            total = days["used"] + (1 if today_color == color.value else 0)
            lines.append(self._to_line_protocol(
                measurement="tempo_days",
                tags={"color": color.value},
                fields={"total": total, "remaining": days["remaining"], "quota": days["quota"]},
                timestamp_ns=now_ns,
            ))

        return lines

    async def _build_tempo_consumption_lines(
        self,
        stats: Any,
        usage_point_id: str,
        now_ns: int,
        year_window: tuple[date, date] | None = None,
    ) -> list[str]:
        """Build InfluxDB lines for consumption by Tempo color

        year_window : fenêtre de la période d'analyse pour `this_year` (MED-177), None = année civile.
        Un jour pris sur la courbe (#238, MED-197) compte pour la couleur de sa date civile.
        """
        lines = []
        today = date.today()
        year_start, year_end = year_window or (date(today.year, 1, 1), date(today.year, 12, 31))

        # This Year by Tempo color
        year_totals = await stats.get_tempo_range_totals(
            usage_point_id, year_start, year_end, "consumption", curve_fallback=True
        )
        for color, value in year_totals.items():
            lines.append(self._to_line_protocol(
                measurement="electricity_tempo",
                tags={"usage_point_id": usage_point_id, "color": color, "period": "this_year"},
                fields={"value_wh": value, "value_kwh": value / 1000},
                timestamp_ns=now_ns,
            ))

        # This Month by Tempo color
        month_totals = await stats.get_tempo_range_totals(
            usage_point_id, *_month_bounds(today), "consumption", curve_fallback=True
        )
        for color, value in month_totals.items():
            lines.append(self._to_line_protocol(
                measurement="electricity_tempo",
                tags={"usage_point_id": usage_point_id, "color": color, "period": "this_month"},
                fields={"value_wh": value, "value_kwh": value / 1000},
                timestamp_ns=now_ns,
            ))

        return lines

    # =========================================================================
    # ECOWATT LINES BUILDER
    # =========================================================================

    async def _build_ecowatt_lines(self, db: AsyncSession, now_ns: int) -> list[str]:
        """Build InfluxDB lines for EcoWatt signals"""
        from ...models.ecowatt import EcoWatt

        lines = []
        today = date.today()

        for day_offset, day_label in enumerate(["j0", "j1", "j2"]):
            target_date = today + timedelta(days=day_offset)

            result = await db.execute(
                select(EcoWatt)
                .where(func.date(EcoWatt.periode) == target_date)
                .order_by(EcoWatt.generation_datetime.desc())
                .limit(1)
            )
            ecowatt = result.scalar_one_or_none()

            if ecowatt:
                lines.append(self._to_line_protocol(
                    measurement="ecowatt",
                    tags={"day": day_label, "date": target_date.isoformat()},
                    fields={"level": ecowatt.dvalue},
                    timestamp_ns=now_ns,
                ))

                # Hourly details
                if ecowatt.values:
                    for hour, value in enumerate(ecowatt.values):
                        lines.append(self._to_line_protocol(
                            measurement="ecowatt_hourly",
                            tags={"day": day_label, "hour": str(hour)},
                            fields={"level": value},
                            timestamp_ns=now_ns,
                        ))

        return lines

    # =========================================================================
    # READ METRICS
    # =========================================================================

    # Mesures écrites par l'export, préfixe -> catégorie affichée
    # Ordre utile : le premier préfixe qui correspond gagne (electricity_hchp_stats avant electricity_hchp)
    CATEGORY_MAPPING = {
        "electricity_hchp_stats": "Heures creuses / pleines (statistiques)",
        "electricity_hchp": "Heures creuses / pleines",
        "electricity_consumption": "Consommation",
        "electricity_production": "Production",
        "electricity_stats": "Statistiques",
        "electricity_linear": "Statistiques Linéaires",
        "electricity_tempo": "Tempo Consommation",
        "tempo_color": "Tempo Couleur",
        "tempo_days": "Tempo Jours",
        "ecowatt_level": "EcoWatt",
        "ecowatt_hourly": "EcoWatt Horaire",
    }

    @classmethod
    def _category_for(cls, name: str) -> str:
        for prefix, category in cls.CATEGORY_MAPPING.items():
            if name.startswith(prefix):
                return category
        return "Autre"

    @staticmethod
    def _is_global(name: str) -> bool:
        """Séries sans usage_point_id (Tempo, EcoWatt) : jamais filtrées par PDL"""
        return name.startswith(("tempo_", "ecowatt"))

    @staticmethod
    def _pdl_filter(usage_point_ids: list[str] | None) -> list[str] | None:
        """PDL à garder : None = pas de filtre ; [] = aucune série par PDL.

        Une liste vide (PDL configurés supprimés, aucun PDL actif) ou dont tous les
        identifiants sont écartés ne lève jamais le filtre : sinon la relecture rendrait
        les séries de tous les PDL de la base. PDL = 14 chiffres, seuls des identifiants
        alphanumériques entrent dans la regex (PromQL comme InfluxQL).
        """
        if usage_point_ids is None:
            return None
        return [p for p in usage_point_ids if p.isalnum()]

    def _read_result(
        self,
        success: bool,
        message: str,
        target: str,
        metrics: list[dict[str, Any]] | None = None,
        errors: list[str] | None = None,
    ) -> dict[str, Any]:
        """Enveloppe commune de read_metrics, identique en succès et en échec"""
        return {
            "success": success,
            "message": message,
            "target": target,
            "metrics": metrics or [],
            "errors": errors or [],
            "url": self.url,
            "database": self.database,
        }

    def _read_refused_message(self, status: int, target: str) -> str:
        """Expliquer une relecture refusée, avec le geste à faire"""
        if status in (401, 403):
            if target == "influxdb":
                return (
                    f"lecture refusée (HTTP {status}) : identifiants refusés par InfluxDB. "
                    "InfluxDB 2.x : mettre dans le champ mot de passe un jeton API avec droit "
                    "de lecture sur le bucket (nom d'utilisateur quelconque, non vide). "
                    "InfluxDB 1.8 : vérifier l'utilisateur et le mot de passe."
                )
            return (
                f"lecture refusée (HTTP {status}) : identifiants refusés. "
                "Vérifier l'utilisateur et le mot de passe de VictoriaMetrics."
            )
        return f"lecture refusée (HTTP {status}) par {self.url}."

    def _unreadable_listing_message(self, detail: str) -> str:
        """Listage illisible : jamais un succès silencieux"""
        if "/insert/" in self.url:
            return (
                f"relecture impossible ({detail}) : l'URL vise vminsert, qui n'accepte que les écritures. "
                "La relecture passe par vmselect (ex. http://vmselect:8481/select/0/prometheus) : "
                "vérifier les données dans vmselect ou Grafana."
            )
        return (
            f"relecture impossible ({detail}) : {self.url} ne répond pas comme VictoriaMetrics "
            "(liste des métriques illisible) ni comme InfluxDB (en-tête X-Influxdb-Version absent, "
            "un proxy l'a peut-être retiré). Vérifier l'URL : adresse du service seule, sans chemin."
        )

    async def read_metrics(self, usage_point_ids: list[str] | None = None) -> dict[str, Any]:
        """Read back the metrics stored at the target (VictoriaMetrics, InfluxDB 1.8, InfluxDB 2.x)

        The target is told apart by the ``X-Influxdb-Version`` header of the
        listing answer (VictoriaMetrics never sends it; InfluxDB 1.8 answers the
        listing with 404 and 2.x with its HTML UI, both with the header).
        VictoriaMetrics is read with PromQL, InfluxDB with InfluxQL (``/query``,
        same database or bucket, same credentials).

        Never a silent success: no metric and at least one error, an unreadable
        listing or a refused read give ``success: False`` with a French message.

        Args:
            usage_point_ids: Optional list of PDL numbers to filter

        Returns:
            Dict with success, message, target, metrics, errors, url, database
        """
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                listing = await client.get(
                    f"{self.url}/api/v1/label/__name__/values",
                    # VictoriaMetrics ne liste par défaut que les noms vus depuis la veille
                    params={"start": str(int(datetime.now(UTC).timestamp()) - VM_READ_WINDOW_SECONDS)},
                    auth=self._get_auth(),
                )
        except httpx.RequestError as e:
            logger.warning(f"[VM] Read: {self.url} unreachable: {e}")
            return self._read_result(
                False,
                f"relecture impossible : {self.url} injoignable ({e.__class__.__name__}).",
                "victoriametrics",
                errors=[str(e) or e.__class__.__name__],
            )

        influx_version = listing.headers.get("X-Influxdb-Version")
        if influx_version:
            return await self._read_influx_metrics(influx_version, usage_point_ids)

        if listing.status_code in (401, 403):
            message = self._read_refused_message(listing.status_code, "victoriametrics")
            return self._read_result(False, message, "victoriametrics", errors=[message])

        available: list[str] | None = None
        if listing.status_code == 200:
            try:
                payload = listing.json()
                data = payload.get("data") if isinstance(payload, dict) else None
                if isinstance(data, list):
                    available = [str(name) for name in data]
            except ValueError:
                available = None
        if available is None:
            detail = f"HTTP {listing.status_code}" + ("" if listing.status_code != 200 else ", réponse non JSON")
            message = self._unreadable_listing_message(detail)
            logger.warning(f"[VM] Read: unreadable listing from {self.url} ({detail})")
            return self._read_result(False, message, "victoriametrics", errors=[message])

        return await self._read_victoriametrics_metrics(available, usage_point_ids)

    async def _read_victoriametrics_metrics(
        self, available: list[str], usage_point_ids: list[str] | None
    ) -> dict[str, Any]:
        """PromQL read of the listed metrics (VictoriaMetrics names: <measurement>_<field>)"""
        metrics: list[dict[str, Any]] = []
        errors: list[str] = []
        pdls = self._pdl_filter(usage_point_ids)
        queries = [
            name for name in available
            # Préférer kWh pour la lisibilité : les _wh sont écartés si leur _kwh existe
            if not (name.endswith("_wh") and f"{name[:-3]}_kwh" in available)
            # Filtre PDL vide : aucune série par PDL à relire
            and not (pdls == [] and not self._is_global(name))
        ]
        logger.info(f"[VM] Found {len(queries)} metrics to query")

        window = f"[{VM_READ_WINDOW_DAYS}d]"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:

                async def vector(query: str) -> list[dict[str, Any]]:
                    """Instant vector of one rollup; ValueError carries the reason"""
                    response = await client.get(
                        f"{self.url}/api/v1/query",
                        params={"query": query},
                        auth=self._get_auth(),
                    )
                    if response.status_code != 200:
                        raise ValueError(f"Erreur {response.status_code}")
                    data = response.json()
                    if data.get("status") != "success":
                        raise ValueError(f"Réponse en échec : {data.get('error', data.get('status'))}")
                    return list(data.get("data", {}).get("result", []))

                def series_key(labels: dict[str, Any]) -> tuple[tuple[str, str], ...]:
                    # Les rollups retirent __name__ : appariement sur les autres labels
                    return tuple(sorted((str(k), str(v)) for k, v in labels.items() if k != "__name__"))

                for base_query in queries:
                    try:
                        if pdls and not self._is_global(base_query):
                            selector = f'{base_query}{{usage_point_id=~"{"|".join(pdls)}"}}'
                        else:
                            selector = base_query

                        # Valeur ET horodatage du dernier point de la fenêtre : une requête
                        # instantanée rendrait l'heure de l'évaluation, pas celle du point.
                        # Les deux rollups sont deux lectures : les valeurs sont encadrées par
                        # deux lectures d'horodatages, une série dont l'horodatage a bougé entre
                        # les deux (export concurrent) est relue, jamais appariée à tort.
                        async def stamp_map(sel: str = selector) -> dict[tuple[tuple[str, str], ...], Any]:
                            stamps: dict[tuple[tuple[str, str], ...], Any] = {}
                            for result in await vector(f"tlast_over_time({sel}{window})"):
                                stamp_tuple = result.get("value", [])
                                if len(stamp_tuple) >= 2:
                                    stamps[series_key(result.get("metric", {}))] = stamp_tuple[1]
                            return stamps

                        before = await stamp_map()
                        for _attempt in range(VM_READ_ATTEMPTS):
                            values = await vector(f"last_over_time({selector}{window})")
                            stamp_by_key = await stamp_map()
                            unstable = {
                                key for key in before.keys() | stamp_by_key.keys()
                                if before.get(key) != stamp_by_key.get(key)
                            }
                            if not unstable:
                                break
                            before = stamp_by_key

                        unmatched = 0
                        skipped_unstable = 0
                        for result in values:
                            labels = result.get("metric", {})
                            value_tuple = result.get("value", [])
                            if len(value_tuple) < 2:
                                continue
                            key = series_key(labels)
                            if key in unstable:
                                skipped_unstable += 1
                                continue
                            stamp = stamp_by_key.get(key)
                            if stamp is None:
                                unmatched += 1
                                continue
                            value = value_tuple[1]
                            metrics.append({
                                "name": base_query,
                                "category": self._category_for(base_query),
                                "pdl": labels.get("usage_point_id"),
                                "value": float(value) if value != "NaN" else None,
                                "timestamp": datetime.fromtimestamp(float(stamp)).isoformat(),
                                "tags": {k: v for k, v in labels.items() if k != "__name__"},
                            })
                        if unmatched:
                            errors.append(f"Horodatage introuvable pour {unmatched} série(s) de {base_query}")
                        if skipped_unstable:
                            errors.append(
                                f"Lecture instable (export en cours) pour {skipped_unstable} série(s) de {base_query}"
                            )
                    except httpx.RequestError as e:
                        errors.append(f"Erreur requête {base_query}: {e.__class__.__name__} {e}")
                    except (ValueError, TypeError, AttributeError) as e:
                        errors.append(f"Réponse illisible pour {base_query}: {e}")
        except Exception as e:
            logger.exception(f"[VM] Failed to read metrics from {self.url}")
            errors.append(str(e) or e.__class__.__name__)

        logger.info(f"[VM] Read {len(metrics)} metrics from VictoriaMetrics ({len(errors)} errors)")
        return self._finish_read(metrics, errors, "victoriametrics", "VictoriaMetrics")

    def _finish_read(
        self, metrics: list[dict[str, Any]], errors: list[str], target: str, label: str
    ) -> dict[str, Any]:
        """Règle de succès : 0 métrique avec au moins une erreur = échec"""
        if not metrics and errors:
            return self._read_result(
                False,
                f"aucune métrique relue depuis {label} : {len(errors)} erreur(s), "
                f"la première : {errors[0]}",
                target,
                errors=errors,
            )
        message = f"{len(metrics)} métriques lues depuis {label}"
        if errors:
            message += f" ({len(errors)} erreur(s) partielle(s))"
        return self._read_result(True, message, target, metrics, errors)

    # ----- InfluxDB (InfluxQL) -----

    @staticmethod
    def _influx_ident(name: str) -> str:
        """Identifiant InfluxQL entre guillemets doubles"""
        return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'

    def _influx_error_message(self, error: str) -> str:
        if "database not found" in error:
            return (
                f"relecture refusée par InfluxDB : base « {self.database} » introuvable ({error}). "
                "InfluxDB 2.x : le champ base doit porter le nom exact du bucket. "
                f"InfluxDB 1.8 : créer la base (CREATE DATABASE \"{self.database}\")."
            )
        return f"relecture refusée par InfluxDB (base « {self.database} ») : {error}"

    async def _influx_query(self, client: httpx.AsyncClient, query: str) -> list[dict[str, Any]]:
        """POST /query (InfluxQL), une instruction ; lève _InfluxReadError avec un message clair"""
        response = await client.post(
            f"{self.url}/query",
            data={"db": self.database, "q": query, "epoch": "ms"},
            auth=self._get_auth(),
        )
        if response.status_code in (401, 403):
            raise _InfluxReadError(self._read_refused_message(response.status_code, "influxdb"), fatal=True)
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            raise _InfluxReadError(
                f"relecture InfluxDB : réponse illisible (HTTP {response.status_code}) de {self.url}/query.",
                fatal=True,
            )
        top_error = payload.get("error")
        if top_error or response.status_code != 200:
            raise _InfluxReadError(
                self._influx_error_message(str(top_error or f"HTTP {response.status_code}")), fatal=True
            )
        results = payload.get("results")
        # InfluxDB rend toujours au moins {"results": [{"statement_id": 0}]} : sans cela,
        # ce n'est pas une base vide mais une réponse illisible (proxy, autre service)
        if not isinstance(results, list) or not results or not isinstance(results[0], dict):
            raise _InfluxReadError(
                f"relecture InfluxDB : réponse sans résultat (HTTP {response.status_code}) de {self.url}/query.",
                fatal=True,
            )
        first = results[0]
        if first.get("error"):
            error = str(first["error"])
            raise _InfluxReadError(self._influx_error_message(error), fatal="database not found" in error)
        series = first.get("series") or []
        return [s for s in series if isinstance(s, dict)]

    async def _read_influx_metrics(
        self, version: str, usage_point_ids: list[str] | None
    ) -> dict[str, Any]:
        """InfluxQL read: last point of each series, one metric per numeric field"""
        label = f"InfluxDB {version.lstrip('v')}"
        metrics: list[dict[str, Any]] = []
        errors: list[str] = []
        pdls = self._pdl_filter(usage_point_ids)

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                try:
                    series = await self._influx_query(client, "SHOW MEASUREMENTS")
                    measurements = [
                        str(row[0]) for s in series for row in (s.get("values") or []) if row
                    ]
                    if not measurements:
                        # SHOW MEASUREMENTS sur une base inconnue rend un résultat vide SANS erreur
                        # (mesuré sur 1.8.10 et 2.10.3) ; un SELECT, lui, rend « database not found »
                        await self._influx_query(client, 'SELECT * FROM "electricity_consumption" LIMIT 1')
                    # Filtre PDL vide : aucune série par PDL à relire (jamais tout le contenu de la base)
                    per_pdl = [] if pdls == [] else [m for m in measurements if not self._is_global(m)]
                    global_ = [m for m in measurements if self._is_global(m)]

                    statements = []
                    if per_pdl:
                        where = ""
                        if pdls:
                            where = f" WHERE \"usage_point_id\" =~ /^({'|'.join(pdls)})$/"
                        statements.append(
                            f"SELECT * FROM {','.join(map(self._influx_ident, per_pdl))}{where} "
                            "GROUP BY * ORDER BY time DESC LIMIT 1"
                        )
                    if global_:
                        # Aucune mention du tag PDL ici : ces séries n'en ont pas
                        statements.append(
                            f"SELECT * FROM {','.join(map(self._influx_ident, global_))} "
                            "GROUP BY * ORDER BY time DESC LIMIT 1"
                        )

                    for statement in statements:
                        try:
                            for s in await self._influx_query(client, statement):
                                metrics.extend(self._influx_series_metrics(s))
                        except _InfluxReadError as e:
                            if e.fatal:
                                raise
                            errors.append(str(e))
                except _InfluxReadError as e:
                    errors.append(str(e))
                    if not metrics:
                        return self._read_result(False, str(e), "influxdb", errors=errors)
        except httpx.RequestError as e:
            errors.append(f"relecture impossible : {self.url}/query injoignable ({e.__class__.__name__} {e}).")

        logger.info(f"[VM] Read {len(metrics)} metrics from {label} ({len(errors)} errors)")
        return self._finish_read(metrics, errors, "influxdb", label)

    def _influx_series_metrics(self, series: dict[str, Any]) -> list[dict[str, Any]]:
        """Une série InfluxQL (GROUP BY *) -> métriques de même forme que VictoriaMetrics"""
        measurement = str(series.get("name", ""))
        columns = series.get("columns") or []
        rows = series.get("values") or []
        if not rows or "time" not in columns:
            return []
        row = rows[0]
        # GROUP BY * remplit d'une chaîne vide les tags absents de la série
        tags = {k: str(v) for k, v in (series.get("tags") or {}).items() if v not in (None, "")}
        epoch_ms = row[columns.index("time")]
        try:
            timestamp = datetime.fromtimestamp(float(epoch_ms) / 1000, tz=timezone.utc).isoformat()
        except (TypeError, ValueError):
            timestamp = str(epoch_ms)

        fields = {c: row[i] for i, c in enumerate(columns) if c != "time" and i < len(row)}
        result = []
        for field, value in fields.items():
            if field.endswith("_wh") and f"{field[:-3]}_kwh" in fields:
                continue
            # Champs texte (couleur Tempo) ou vides : pas une valeur numérique
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            name = f"{measurement}_{field}"
            result.append({
                "name": name,
                # Sur le nom complet : la mesure « ecowatt » (champ level) donne ecowatt_level
                "category": self._category_for(name),
                "pdl": tags.get("usage_point_id"),
                "value": float(value),
                "timestamp": timestamp,
                "tags": tags,
            })
        return result


class _InfluxReadError(Exception):
    """InfluxQL read refused; fatal = stop the whole read (auth, unknown database)"""

    def __init__(self, message: str, fatal: bool = False) -> None:
        super().__init__(message)
        self.fatal = fatal
