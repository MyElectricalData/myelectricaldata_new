"""VictoriaMetrics Exporter

Full-featured exporter to VictoriaMetrics time-series database.
Uses the InfluxDB line protocol for easy data insertion.

Metrics exported:
- electricity_consumption{usage_point_id, granularity} value_wh, value_kwh
- electricity_production{usage_point_id, granularity} value_wh, value_kwh
- electricity_stats{usage_point_id, direction, period, tempo_color} value_wh, value_kwh, value_euro
- tempo_color{date} color
- tempo_days{color} total, remaining
- ecowatt_level{day} value
"""

import asyncio
import logging
import math
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Any, Optional

import httpx
from sqlalchemy import String, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .base import BaseExporter

logger = logging.getLogger(__name__)

# Tempo quotas per season (EDF contract limits)
TEMPO_QUOTAS = {
    "BLUE": 300,   # 300 jours/an
    "WHITE": 43,   # 43 jours/an
    "RED": 22,     # 22 jours/an
}


# Raw export (MED-233): batches of 5000 lines (InfluxDB recommendation), a pause between two batches, and a
# cursor set back by a margin for the clocks of the application and the database
BATCH_SIZE = 5000
BATCH_PAUSE_SECONDS = 0.25
CURSOR_MARGIN = timedelta(minutes=5)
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


class VictoriaMetricsWriteError(Exception):
    """The target answered but refused the test write"""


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
            lines.append(self._raw_line(direction, usage_point_id, granularity, record.get("value", 0), timestamp_ns))

        if lines:
            await self._send_lines(lines)
            logger.info(f"[VM] Exported {direction} for {usage_point_id}: {len(lines)} records")
        return len(lines)

    def _raw_line(self, direction: str, usage_point_id: str, granularity: str, value: int, timestamp_ns: int) -> str:
        return self._to_line_protocol(
            measurement=f"electricity_{direction}",
            tags={"usage_point_id": usage_point_id, "granularity": granularity},
            fields={"value_wh": value, "value_kwh": value / 1000},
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

        # Per-PDL exports
        for pdl in usage_point_ids:
            with_consumption = pdl not in no_consumption

            # Raw data: an error here holds the cursor back (its records would be skipped for good)
            for series in self._raw_series(pdl, with_consumption_data and with_consumption,
                                           with_production_data, with_detailed):
                enabled_series.append(series)
                _, direction, granularity = series.split(":")
                since = cursor if series in known_series else None
                try:
                    async for chunk in self._iter_raw_lines(db, pdl, direction, granularity, since=since):
                        lines.extend(chunk)
                        results[direction] += len(chunk)
                except Exception as e:
                    raw_ok = False
                    logger.error(f"[VM] Raw {series} export failed: {e}")
                    results["errors"].append(f"{series}: {str(e)}")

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
                    lines.extend(stats_lines)
                    results["stats"] += len(stats_lines)

                # Tempo consumption by color
                if self.export_tempo_enabled and with_consumption:
                    tempo_consumption_lines = await self._build_tempo_consumption_lines(
                        stats, pdl, now_ns, year_window
                    )
                    lines.extend(tempo_consumption_lines)
                    results["tempo"] += len(tempo_consumption_lines)

            except Exception as e:
                logger.error(f"[VM] Export failed for PDL {pdl}: {e}")
                results["errors"].append(f"{pdl}: {str(e)}")

        # Send everything through one HTTP client, in batches of BATCH_SIZE lines
        if lines:
            try:
                await self._send_lines(lines)
                results["batches"] = math.ceil(len(lines) / BATCH_SIZE)
                logger.info(f"[VM] Sent {len(lines)} metrics in {results['batches']} batch(es)")
            except Exception as e:
                raw_ok = False
                logger.error(f"[VM] Failed to send metrics: {e}")
                results["errors"].append(f"send: {str(e)}")

        if raw_ok:
            results["export_state"] = {
                "cursor": (started_at - CURSOR_MARGIN).isoformat(),
                "series": sorted(enabled_series),
            }

        logger.info(
            f"[VM] Full export completed: raw consumption={results['consumption']} "
            f"production={results['production']} stats={results['stats']} tempo={results['tempo']} "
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
    ) -> dict[str, Any]:
        """Send the raw history of a period again (MED-233), whatever the cursor

        start/end None: from the first to the last record in base. Raw data only (statistics, Tempo
        and EcoWatt are timestamped now and belong to run_full_export). The cursor of run_full_export
        is neither read nor moved: the caller keeps export_state as it is.
        """
        results: dict[str, Any] = {"consumption": 0, "production": 0, "batches": 0, "errors": []}
        lines: list[str] = []
        no_consumption = await self._pdls_without_consumption(db, usage_point_ids)

        for pdl in usage_point_ids:
            for series in self._raw_series(pdl, export_consumption and pdl not in no_consumption,
                                           export_production, export_detailed):
                _, direction, granularity = series.split(":")
                try:
                    async for chunk in self._iter_raw_lines(db, pdl, direction, granularity, start=start, end=end):
                        lines.extend(chunk)
                        results[direction] += len(chunk)
                except Exception as e:
                    logger.error(f"[VM] Backfill {series} failed: {e}")
                    results["errors"].append(f"{series}: {str(e)}")

        if lines:
            try:
                await self._send_lines(lines)
                results["batches"] = math.ceil(len(lines) / BATCH_SIZE)
            except Exception as e:
                logger.error(f"[VM] Backfill send failed: {e}")
                results["errors"].append(f"send: {str(e)}")

        logger.info(
            f"[VM] Backfill {start or 'début'} → {end or 'fin'} completed: consumption={results['consumption']} "
            f"production={results['production']} batches={results['batches']} errors={len(results['errors'])}"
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

    async def _send_lines(self, lines: list[str]) -> None:
        """Send lines in batches of BATCH_SIZE through ONE HTTP client, pausing between batches (MED-233)

        BATCH_SIZE follows the InfluxDB recommendation (5000 lines per write); the pause spares the target
        during a first pass that sends years of curve. The first refused batch raises: the rest is not sent.
        """
        async with httpx.AsyncClient(timeout=30.0) as client:
            for i in range(0, len(lines), BATCH_SIZE):
                if i:
                    await _sleep(BATCH_PAUSE_SECONDS)
                response = await client.post(
                    f"{self.url}/write",
                    params={"db": self.database},
                    content="\n".join(lines[i : i + BATCH_SIZE]),
                    headers={"Content-Type": "text/plain"},
                    auth=self._get_auth(),
                )
                response.raise_for_status()

    # =========================================================================
    # DATA LINES BUILDERS
    # =========================================================================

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
        Columns only (not the entity, whose raw_data JSON would be loaded for ~52 000 rows of curve), and
        one short query per month: SQLite keeps no read lock between two months.
        """
        from ...models.client_mode import ConsumptionData, DataGranularity, ProductionData

        model = ProductionData if direction == "production" else ConsumptionData
        conditions = [
            model.usage_point_id == usage_point_id,
            model.granularity == DataGranularity(granularity),
        ]
        if since is not None:
            conditions.append(model.updated_at >= since)
        if start is not None:
            conditions.append(model.date >= start)
        if end is not None:
            conditions.append(model.date <= end)

        first, last = (await db.execute(select(func.min(model.date), func.max(model.date)).where(*conditions))).one()
        if first is None:
            return

        month = first.replace(day=1)
        while month <= last:
            month_end = _month_bounds(month)[1]
            rows = (
                await db.execute(
                    select(model.date, model.interval_start, model.value)
                    .where(*conditions, model.date >= month, model.date <= month_end)
                    .order_by(model.date, model.interval_start)
                )
            ).all()
            chunk = []
            for day, interval_start, value in rows:
                try:
                    if interval_start:
                        hour, minute = map(int, interval_start.split(":"))
                        dt = datetime.combine(day, datetime.min.time().replace(hour=hour, minute=minute))
                    else:
                        dt = datetime.combine(day, datetime.min.time())
                except ValueError as e:
                    logger.debug(f"[VM] Skip {usage_point_id} {day} {interval_start}: {e}")
                    continue
                chunk.append(self._raw_line(direction, usage_point_id, granularity, value, int(dt.timestamp() * 1e9)))
            if chunk:
                yield chunk
            month = month_end + timedelta(days=1)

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
        from ...models.tempo_day import TempoDay, TempoColor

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

        # Tempo season stats (Sept 1 to Aug 31)
        if today.month >= 9:
            season_start = date(today.year, 9, 1)
        else:
            season_start = date(today.year - 1, 9, 1)

        season_start_str = season_start.isoformat()

        for color in TempoColor:
            result = await db.execute(
                select(func.count(TempoDay.id))
                .where(TempoDay.id >= season_start_str)
                .where(TempoDay.id <= today_str)
                .where(cast(TempoDay.color, String) == color.value)
            )
            total = result.scalar() or 0
            quota = TEMPO_QUOTAS.get(color.value, 0)
            remaining = max(0, quota - total)

            lines.append(self._to_line_protocol(
                measurement="tempo_days",
                tags={"color": color.value},
                fields={"total": total, "remaining": remaining, "quota": quota},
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

    async def read_metrics(self, usage_point_ids: list[str] | None = None) -> dict[str, Any]:
        """Read metrics from VictoriaMetrics

        Uses the PromQL query API to retrieve current metric values.

        Args:
            usage_point_ids: Optional list of PDL numbers to filter

        Returns:
            Dict with metrics organized by measurement
        """
        metrics: list[dict[str, Any]] = []
        errors: list[str] = []

        # Liste des requêtes à exécuter
        # Note: VictoriaMetrics transforme le line protocol en ajoutant le nom du champ
        # Ex: electricity_stats value_kwh=1.5 → electricity_stats_value_kwh
        # On récupère dynamiquement les métriques disponibles pour ne pas rater des données

        # Mapping des préfixes vers les catégories
        category_mapping = {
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

        # Récupérer toutes les métriques disponibles
        queries = []
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"{self.url}/api/v1/label/__name__/values",
                    auth=self._get_auth(),
                )
                if response.status_code == 200:
                    data = response.json()
                    available_metrics = data.get("data", [])

                    for metric_name in available_metrics:
                        # Trouver la catégorie correspondante
                        category = "Autre"
                        for prefix, cat in category_mapping.items():
                            if metric_name.startswith(prefix):
                                category = cat
                                break

                        # Ne garder que les métriques pertinentes (pas les doublons _wh/_kwh)
                        # Préférer kWh pour la lisibilité
                        if metric_name.endswith("_wh") and f"{metric_name[:-3]}_kwh" in available_metrics:
                            continue  # Skip les _wh si _kwh existe

                        queries.append({"query": metric_name, "category": category})

                    logger.info(f"[VM] Found {len(queries)} metrics to query")
        except Exception as e:
            logger.warning(f"[VM] Could not list metrics, using defaults: {e}")
            # Fallback aux métriques connues si la liste échoue
            queries = [
                {"query": "electricity_stats_value_kwh", "category": "Statistiques"},
                {"query": "electricity_linear_value_kwh", "category": "Statistiques Linéaires"},
                {"query": "electricity_tempo_value_kwh", "category": "Tempo Consommation"},
                {"query": "tempo_color_color", "category": "Tempo Couleur"},
                {"query": "tempo_color_color_value", "category": "Tempo Couleur (numérique)"},
                {"query": "tempo_days_total", "category": "Tempo Jours"},
                {"query": "tempo_days_remaining", "category": "Tempo Jours"},
                {"query": "tempo_days_quota", "category": "Tempo Jours"},
                {"query": "ecowatt_level", "category": "EcoWatt"},
                {"query": "ecowatt_hourly_level", "category": "EcoWatt Horaire"},
            ]

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                for q in queries:
                    try:
                        # Construire la requête PromQL
                        base_query = q["query"]

                        # Certaines métriques n'ont pas de label usage_point_id (globales)
                        is_global = base_query.startswith(("tempo_", "ecowatt"))

                        if usage_point_ids and not is_global:
                            # Filtrer par PDL pour les métriques non-globales
                            pdl_filter = "|".join(usage_point_ids)
                            query = f'{base_query}{{usage_point_id=~"{pdl_filter}"}}'
                        else:
                            query = base_query

                        response = await client.get(
                            f"{self.url}/api/v1/query",
                            params={"query": query},
                            auth=self._get_auth(),
                        )

                        if response.status_code == 200:
                            data = response.json()
                            if data.get("status") == "success":
                                results = data.get("data", {}).get("result", [])
                                for result in results:
                                    metric_labels = result.get("metric", {})
                                    value_tuple = result.get("value", [])

                                    if len(value_tuple) >= 2:
                                        timestamp, value = value_tuple

                                        # Extraire le PDL des labels
                                        pdl = metric_labels.get("usage_point_id")

                                        # Construire le nom de la métrique
                                        metric_name = metric_labels.get("__name__", q["query"])
                                        tags = {k: v for k, v in metric_labels.items() if k != "__name__"}

                                        metrics.append({
                                            "name": metric_name,
                                            "category": q["category"],
                                            "pdl": pdl,
                                            "value": float(value) if value != "NaN" else None,
                                            "timestamp": datetime.fromtimestamp(float(timestamp)).isoformat(),
                                            "tags": tags,
                                        })
                        else:
                            errors.append(f"Erreur {response.status_code} pour {q['query']}")

                    except Exception as e:
                        errors.append(f"Erreur requête {q['query']}: {str(e)}")

            logger.info(f"[VM] Read {len(metrics)} metrics from VictoriaMetrics")

            return {
                "success": True,
                "message": f"{len(metrics)} métriques lues depuis VictoriaMetrics",
                "metrics": metrics,
                "errors": errors,
                "url": self.url,
                "database": self.database,
            }

        except Exception as e:
            logger.error(f"[VM] Failed to read metrics: {e}")
            return {
                "success": False,
                "message": f"Erreur de connexion: {str(e)}",
                "metrics": [],
                "errors": [str(e)],
            }
