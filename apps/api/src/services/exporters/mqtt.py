"""Generic MQTT Exporter

Exports electricity data to any MQTT broker with configurable topic structure.
Unlike the Home Assistant exporter, this uses simple topic-based publishing
without the HA-specific discovery protocol.

Topics publiés par run_full_export (export planifié et bouton « Lancer l'export ») :
    {topic_prefix}/{pdl}/consumption/stats   (+ {yesterday,this_week,this_month,this_year}_{hp,hc}_kwh
                                              pour un contrat à heures creuses avec données détaillées)
    {topic_prefix}/{pdl}/production/stats
    {topic_prefix}/{pdl}/power/stats
    {topic_prefix}/{pdl}/consumption/daily     (case export_consumption : 31 derniers jours, kWh)
    {topic_prefix}/{pdl}/production/daily      (case export_production : 31 derniers jours, kWh)
    {topic_prefix}/{pdl}/consumption/detailed  (case export_detailed : dernier jour de courbe avant
    {topic_prefix}/{pdl}/production/detailed    aujourd'hui à Paris, kWh par créneau)
    {topic_prefix}/tempo/today
    {topic_prefix}/tempo/tomorrow
    {topic_prefix}/tempo/remaining
    {topic_prefix}/zen_flex/today       (EDF Zen Flex : ECO, SOBRIETE, BONUS ou UNKNOWN)
    {topic_prefix}/zen_flex/tomorrow
    {topic_prefix}/zen_flex/remaining   (jours Sobriété et Éco restants de l'année civile)
    {topic_prefix}/ecowatt/today
    {topic_prefix}/status

Case décochée : message vide RETENU sur ses topics à chaque export (efface la valeur retenue). PDL production
seule : consumption/{stats,daily,detailed} et power/stats vidés (#234, MED-173). MED-168, issue #224.
"""

from __future__ import annotations

import json
import logging
import ssl
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import aiomqtt
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..edf_zen_flex import zen_flex_year_balance
from .analysis_period import analysis_year_window, load_analysis_period
from .base import BaseExporter
from .tariff import declared_interval_minutes, infer_interval_minutes, slot_wh

logger = logging.getLogger(__name__)

PARIS = ZoneInfo("Europe/Paris")

# Quotidien publié : les N derniers jours présents en base (un message retenu republié à chaque export)
DAILY_DAYS = 31

# Tempo quotas per season (EDF contract limits)
TEMPO_QUOTAS = {
    "BLUE": 300,
    "WHITE": 43,
    "RED": 22,
}


def _color_name(color: Any) -> str:
    """Couleur Tempo en texte (TempoColor.BLUE → "BLUE"), sérialisable en JSON"""
    return str(getattr(color, "value", color))


class MQTTExporter(BaseExporter):
    """Generic MQTT exporter with configurable topics

    Configuration:
        broker: MQTT broker hostname
        port: MQTT broker port (default: 1883)
        username: MQTT username (optional)
        password: MQTT password (optional)
        use_tls: Use TLS for MQTT connection (default: False)
        topic_prefix: Topic prefix (default: myelectricaldata)
        qos: Quality of Service level (default: 0)
        retain: Retain messages on broker (default: True)
    """

    def _validate_config(self) -> None:
        """Validate MQTT configuration"""
        if not self.config.get("broker"):
            raise ValueError("MQTT broker hostname is required")

        self.broker = self.config["broker"]
        self.port = self.config.get("port", 1883)
        self.username = self.config.get("username")
        self.password = self.config.get("password")
        self.use_tls = self.config.get("use_tls", False)
        self.topic_prefix = self.config.get("topic_prefix", "myelectricaldata")
        self.qos = self.config.get("qos", 0)
        self.retain = self.config.get("retain", True)

    async def _get_mqtt_client(self) -> aiomqtt.Client:
        """Create and return an MQTT client"""
        tls_context = None
        if self.use_tls:
            tls_context = ssl.create_default_context()

        return aiomqtt.Client(
            hostname=self.broker,
            port=self.port,
            username=self.username,
            password=self.password,
            tls_context=tls_context,
        )

    async def test_connection(self) -> bool:
        """Test connection to MQTT broker

        Returns:
            True if connection successful

        Raises:
            Exception if connection fails
        """
        async with await self._get_mqtt_client() as client:
            # Publish a test message
            await client.publish(
                f"{self.topic_prefix}/status",
                payload=json.dumps({"status": "online", "timestamp": datetime.now().isoformat()}),
                qos=self.qos,
                retain=self.retain,
            )
            logger.info(f"[MQTT] Connected to broker: {self.broker}:{self.port}")
            return True

    async def export_consumption(
        self,
        usage_point_id: str,
        data: list[dict[str, Any]],
        granularity: str,
    ) -> int:
        """Publie TOUTES les lignes reçues en un seul message sur {prefix}/{pdl}/consumption/{granularity}

        Méthode de l'interface BaseExporter, NON appelée par l'export MQTT : run_full_export publie le quotidien
        et la courbe en fenêtre bornée (31 jours, dernier jour de courbe), pas l'historique entier (MED-168).

        Args:
            usage_point_id: PDL number
            data: List of consumption records
            granularity: 'daily' or 'detailed'

        Returns:
            Number of records exported
        """
        if not data:
            return 0

        topic = f"{self.topic_prefix}/{usage_point_id}/consumption/{granularity}"
        payload = json.dumps({
            "pdl": usage_point_id,
            "granularity": granularity,
            "records": len(data),
            "data": data,
            "timestamp": datetime.now().isoformat(),
        })

        async with await self._get_mqtt_client() as client:
            await client.publish(topic, payload=payload, qos=self.qos, retain=self.retain)

        logger.info(f"[MQTT] Published {len(data)} {granularity} consumption records for {usage_point_id}")
        return len(data)

    async def export_production(
        self,
        usage_point_id: str,
        data: list[dict[str, Any]],
        granularity: str,
    ) -> int:
        """Publie TOUTES les lignes reçues en un seul message sur {prefix}/{pdl}/production/{granularity}

        Méthode de l'interface BaseExporter, NON appelée par l'export MQTT : cf. export_consumption (MED-168).

        Args:
            usage_point_id: PDL number
            data: List of production records
            granularity: 'daily' or 'detailed'

        Returns:
            Number of records exported
        """
        if not data:
            return 0

        topic = f"{self.topic_prefix}/{usage_point_id}/production/{granularity}"
        payload = json.dumps({
            "pdl": usage_point_id,
            "granularity": granularity,
            "records": len(data),
            "data": data,
            "timestamp": datetime.now().isoformat(),
        })

        async with await self._get_mqtt_client() as client:
            await client.publish(topic, payload=payload, qos=self.qos, retain=self.retain)

        logger.info(f"[MQTT] Published {len(data)} {granularity} production records for {usage_point_id}")
        return len(data)

    async def run_full_export(
        self,
        db: AsyncSession,
        usage_point_ids: list[str],
        export_consumption: bool = True,
        export_production: bool = True,
        export_detailed: bool = False,
    ) -> dict[str, Any]:
        """Export complet : agrégats, quotidien et courbe par PDL, Tempo, Zen Flex, EcoWatt, statut

        Par PDL : consumption/stats, production/stats et power/stats (toujours), puis le quotidien et la
        courbe selon les cases de la configuration (cf. docstring du module).

        Args:
            db: Database session
            usage_point_ids: List of PDL numbers to export
            export_consumption: publier <pdl>/consumption/daily (sinon le vider)
            export_production: publier <pdl>/production/daily (sinon le vider)
            export_detailed: publier <pdl>/consumption/detailed et <pdl>/production/detailed (sinon les vider)
            (défauts = ceux des colonnes ExportConfig)

        Returns:
            Export results with counts (messages de données publiés, vidages non comptés)
        """
        results: dict[str, Any] = {
            "consumption": 0,
            "production": 0,
            "tempo": 0,
            "zen_flex": 0,
            "ecowatt": 0,
            "consumption_daily": 0,
            "production_daily": 0,
            "consumption_detailed": 0,
            "production_detailed": 0,
            "errors": [],
        }
        # « Aujourd'hui » à Paris, pas la date du serveur (TZ=UTC dans l'image : 0 h-2 h à Paris = la veille)
        today = datetime.now(PARIS).date()

        async with await self._get_mqtt_client() as client:
            # PDL production seule : ni consommation ni puissance max (#234, MED-173)
            no_consumption = await self._pdls_without_consumption(db, usage_point_ids)

            # Export consumption/production for each PDL
            for pdl in usage_point_ids:
                if pdl in no_consumption:
                    # À part : un broker qui refuse le message vide retenu ne coupe pas la production
                    try:
                        await self._clear_consumption_topics(client, pdl)
                    except Exception as e:
                        logger.warning(f"[MQTT] Clearing consumption topics failed for PDL {pdl}: {e}")
                        results["errors"].append(f"PDL {pdl} (clear consumption): {str(e)}")

                try:
                    # Export consumption stats
                    stats = None if pdl in no_consumption else await self._get_consumption_stats(db, pdl)
                    if stats:
                        topic = f"{self.topic_prefix}/{pdl}/consumption/stats"
                        await client.publish(
                            topic,
                            payload=json.dumps(stats),
                            qos=self.qos,
                            retain=self.retain,
                        )
                        results["consumption"] += 1

                    # Export production stats
                    prod_stats = await self._get_production_stats(db, pdl)
                    if prod_stats:
                        topic = f"{self.topic_prefix}/{pdl}/production/stats"
                        await client.publish(
                            topic,
                            payload=json.dumps(prod_stats),
                            qos=self.qos,
                            retain=self.retain,
                        )
                        results["production"] += 1

                    # Export max power stats
                    mp_stats = None if pdl in no_consumption else await self._get_max_power_stats(db, pdl)
                    if mp_stats:
                        topic = f"{self.topic_prefix}/{pdl}/power/stats"
                        await client.publish(
                            topic,
                            payload=json.dumps(mp_stats),
                            qos=self.qos,
                            retain=self.retain,
                        )
                        results["max_power"] = results.get("max_power", 0) + 1

                    # Quotidien et courbe (MED-168) ; la conso d'un PDL production seule est vidée plus haut
                    series = [
                        ("consumption", "daily", export_consumption),
                        ("consumption", "detailed", export_detailed),
                        ("production", "daily", export_production),
                        ("production", "detailed", export_detailed),
                    ]
                    for direction, granularity, enabled in series:
                        if direction == "consumption" and pdl in no_consumption:
                            continue
                        # Une série en échec ne bloque pas les suivantes du PDL (ni leurs vidages de case décochée)
                        try:
                            await self._publish_series(client, db, pdl, direction, granularity, enabled, today, results)
                        except Exception as e:
                            logger.error(f"[MQTT] Error exporting {direction}/{granularity} of PDL {pdl}: {e}")
                            results["errors"].append(f"PDL {pdl} {direction}/{granularity}: {str(e)}")

                except Exception as e:
                    logger.error(f"[MQTT] Error exporting PDL {pdl}: {e}")
                    results["errors"].append(f"PDL {pdl}: {str(e)}")

            # Export Tempo data
            try:
                tempo_data = await self._get_tempo_data(db)
                if tempo_data:
                    # Today
                    await client.publish(
                        f"{self.topic_prefix}/tempo/today",
                        payload=json.dumps(tempo_data.get("today", {})),
                        qos=self.qos,
                        retain=self.retain,
                    )
                    # Tomorrow
                    await client.publish(
                        f"{self.topic_prefix}/tempo/tomorrow",
                        payload=json.dumps(tempo_data.get("tomorrow", {})),
                        qos=self.qos,
                        retain=self.retain,
                    )
                    # Remaining days
                    await client.publish(
                        f"{self.topic_prefix}/tempo/remaining",
                        payload=json.dumps(tempo_data.get("remaining", {})),
                        qos=self.qos,
                        retain=self.retain,
                    )
                    results["tempo"] += 1
            except Exception as e:
                logger.error(f"[MQTT] Error exporting Tempo: {e}")
                results["errors"].append(f"Tempo: {str(e)}")

            # Export Zen Flex data
            try:
                zen_flex_data = await self._get_zen_flex_data(db)
                for key in ("today", "tomorrow", "remaining"):
                    await client.publish(
                        f"{self.topic_prefix}/zen_flex/{key}",
                        payload=json.dumps(zen_flex_data[key]),
                        qos=self.qos,
                        retain=self.retain,
                    )
                results["zen_flex"] += 1
            except Exception as e:
                logger.error(f"[MQTT] Error exporting Zen Flex: {e}")
                results["errors"].append(f"Zen Flex: {str(e)}")

            # Export EcoWatt data
            try:
                ecowatt_data = await self._get_ecowatt_data(db)
                if ecowatt_data:
                    await client.publish(
                        f"{self.topic_prefix}/ecowatt/today",
                        payload=json.dumps(ecowatt_data),
                        qos=self.qos,
                        retain=self.retain,
                    )
                    results["ecowatt"] += 1
            except Exception as e:
                logger.error(f"[MQTT] Error exporting EcoWatt: {e}")
                results["errors"].append(f"EcoWatt: {str(e)}")

            # Update status
            await client.publish(
                f"{self.topic_prefix}/status",
                payload=json.dumps({
                    "status": "online",
                    "last_export": datetime.now().isoformat(),
                    "pdls_exported": len(usage_point_ids),
                }),
                qos=self.qos,
                retain=self.retain,
            )

        return results

    async def _clear_consumption_topics(self, client: aiomqtt.Client, pdl: str) -> None:
        """Vide les topics de consommation et de puissance max d'un PDL production seule (MED-173, MED-168)

        Message vide RETENU, quelle que soit l'option retain : c'est ce qui efface sur le broker le message
        retenu par une version antérieure (sans retain, le vide ne remplacerait rien). Sans état gardé,
        rejoué à chaque export : sans effet si rien n'était retenu. Comme _clear_consumption_entities (HA).
        Quotidien et courbe de conso compris, quelles que soient les cases de la configuration.
        """
        for suffix in ("consumption/stats", "power/stats", "consumption/daily", "consumption/detailed"):
            await client.publish(f"{self.topic_prefix}/{pdl}/{suffix}", payload=b"", qos=self.qos, retain=True)

    async def _publish_series(
        self,
        client: aiomqtt.Client,
        db: AsyncSession,
        pdl: str,
        direction: str,
        granularity: str,
        enabled: bool,
        today: date,
        results: dict[str, Any],
    ) -> None:
        """Publie {prefix}/{pdl}/{direction}/{granularity} (quotidien ou courbe), ou le vide si sa case est décochée

        Case décochée : message vide RETENU (cf. _clear_consumption_topics). Case cochée sans donnée en base :
        rien n'est publié. Seuls les messages de données sont comptés dans results.
        """
        from ...models.client_mode import ConsumptionData, ProductionData

        topic = f"{self.topic_prefix}/{pdl}/{direction}/{granularity}"
        if not enabled:
            await client.publish(topic, payload=b"", qos=self.qos, retain=True)
            return

        model = ConsumptionData if direction == "consumption" else ProductionData
        if granularity == "daily":
            payload = await self._get_daily_series(db, model, pdl)
        else:
            payload = await self._get_detailed_series(db, model, pdl, today)
        if payload:
            await client.publish(topic, payload=json.dumps(payload), qos=self.qos, retain=self.retain)
            results[f"{direction}_{granularity}"] += 1

    async def _get_daily_series(self, db: AsyncSession, model: Any, pdl: str) -> dict[str, Any] | None:
        """Les DAILY_DAYS derniers jours présents en base (kWh = Wh / 1000, 3 décimales), du plus ancien au plus récent

        `model` : ConsumptionData ou ProductionData. Pas de fenêtre calendaire : un jour manquant n'est pas
        comblé, et un PDL à 3 jours de données en publie 3.
        """
        from ...models.client_mode import DataGranularity

        result = await db.execute(
            select(model.date, model.value)
            .where(model.usage_point_id == pdl, model.granularity == DataGranularity.DAILY)
            .order_by(model.date.desc())
            .limit(DAILY_DAYS)
        )
        rows = result.all()
        if not rows:
            return None

        days = [{"date": day.isoformat(), "value_kwh": round(value / 1000, 3)} for day, value in reversed(rows)]
        return {
            "pdl": pdl,
            "unit": "kWh",
            "last_date": days[-1]["date"],
            "last_value_kwh": days[-1]["value_kwh"],
            "days": days,
        }

    async def _get_detailed_series(self, db: AsyncSession, model: Any, pdl: str, today: date) -> dict[str, Any] | None:
        """Courbe de charge du dernier jour disponible STRICTEMENT avant `today` (jour de Paris), en kWh par créneau

        Les valeurs de courbe en base sont des puissances moyennes (W) : énergie du créneau = W x pas / 60.
        Pas lu dans raw_data (p, interval_length), sinon déduit des horaires ; jamais supposé. Le jour du passage à
        l'heure d'été garde ses 46 créneaux (en octobre, la contrainte unique sur interval_start ne laisse pas plus de
        48 horaires distincts). `start` = interval_start de la base (début du créneau, "HH:MM").
        """
        from ...models.client_mode import DataGranularity

        detailed = (model.usage_point_id == pdl, model.granularity == DataGranularity.DETAILED)
        result = await db.execute(select(func.max(model.date)).where(*detailed, model.date < today))
        last_day = result.scalar()
        if last_day is None:
            return None

        result = await db.execute(
            select(model.interval_start, model.value, model.raw_data).where(*detailed, model.date == last_day)
        )
        rows = sorted((row for row in result.all() if row.interval_start), key=lambda row: row.interval_start)
        if not rows:
            return None

        minutes = next(
            (declared for row in rows if (declared := declared_interval_minutes(row.raw_data))), None
        ) or infer_interval_minutes(row.interval_start for row in rows)
        return {
            "pdl": pdl,
            "unit": "kWh",
            "date": last_day.isoformat(),
            "interval_minutes": minutes,
            "points": [
                {
                    "start": row.interval_start,
                    # Pas propre au créneau s'il est déclaré (import V1 : pas mêlés), sinon celui de la journée
                    "value_kwh": round(
                        slot_wh(row.value, declared_interval_minutes(row.raw_data) or minutes) / 1000, 3
                    ),
                }
                for row in rows
            ],
        }

    async def _get_max_power_stats(self, db: AsyncSession, pdl: str) -> dict[str, Any] | None:
        """Get max power statistics for a PDL"""
        from ...services.statistics import StatisticsService

        stats = StatisticsService(db)
        today = date.today()
        yesterday = today - timedelta(days=1)

        # Puissance saisie par l'utilisateur, sinon celle d'Enedis (ContractData), sinon celle du PDL
        _, _, subscribed_power_kva = await self._get_pdl_contract_info(db, pdl)

        history = await stats.get_max_power_history(pdl, today - timedelta(days=31), yesterday)
        if not history:
            return None

        latest_date = yesterday if yesterday in history else max(history.keys())
        latest = history[latest_date]

        return {
            "pdl": pdl,
            "date": latest_date.isoformat(),
            "event_time": latest["time"],
            "value_va": latest["va"],
            "value_kva": latest["kva"],
            "subscribed_power_kva": subscribed_power_kva,
            "is_over_subscribed": (latest["kva"] > subscribed_power_kva) if subscribed_power_kva else False,
            "load_ratio_percent": round((latest["kva"] / subscribed_power_kva) * 100, 1) if subscribed_power_kva else None,
            "history": {d.isoformat(): v["va"] for d, v in sorted(history.items())},
            "history_kva": {d.isoformat(): v["kva"] for d, v in sorted(history.items())},
        }

    async def _get_consumption_stats(self, db: AsyncSession, pdl: str) -> dict[str, Any] | None:
        """Get consumption statistics for a PDL"""
        from ...models.client_mode import ConsumptionData, DataGranularity

        today = date.today()
        # « Année » = période d'analyse enregistrée (MED-38), année civile sans préférence
        year_start, _ = analysis_year_window(await load_analysis_period(db, pdl), today)
        month_start = date(today.year, today.month, 1)
        week_start = today - timedelta(days=today.weekday())
        yesterday = today - timedelta(days=1)

        stats = {"pdl": pdl, "timestamp": datetime.now().isoformat()}

        # Yesterday consumption
        stmt = select(func.sum(ConsumptionData.value)).where(
            ConsumptionData.usage_point_id == pdl,
            ConsumptionData.date == yesterday,
            ConsumptionData.granularity == DataGranularity.DAILY,
        )
        result = await db.execute(stmt)
        yesterday_wh = result.scalar()
        stats["yesterday_kwh"] = round(yesterday_wh / 1000, 2) if yesterday_wh else 0

        # This month
        stmt = select(func.sum(ConsumptionData.value)).where(
            ConsumptionData.usage_point_id == pdl,
            ConsumptionData.date >= month_start,
            ConsumptionData.granularity == DataGranularity.DAILY,
        )
        result = await db.execute(stmt)
        month_wh = result.scalar()
        stats["this_month_kwh"] = round(month_wh / 1000, 2) if month_wh else 0

        # This year
        stmt = select(func.sum(ConsumptionData.value)).where(
            ConsumptionData.usage_point_id == pdl,
            ConsumptionData.date >= year_start,
            ConsumptionData.granularity == DataGranularity.DAILY,
        )
        result = await db.execute(stmt)
        year_wh = result.scalar()
        stats["this_year_kwh"] = round(year_wh / 1000, 2) if year_wh else 0

        # This week
        stmt = select(func.sum(ConsumptionData.value)).where(
            ConsumptionData.usage_point_id == pdl,
            ConsumptionData.date >= week_start,
            ConsumptionData.granularity == DataGranularity.DAILY,
        )
        result = await db.execute(stmt)
        week_wh = result.scalar()
        stats["this_week_kwh"] = round(week_wh / 1000, 2) if week_wh else 0

        # HP/HC : contrats à heures creuses, à partir des données détaillées (30 min)
        hp_hc = await self._get_hp_hc_summary(db, pdl, today)
        if hp_hc:
            stats.update(hp_hc)

        return stats if any(v for k, v in stats.items() if k.endswith("_kwh")) else None

    async def _get_production_stats(self, db: AsyncSession, pdl: str) -> dict[str, Any] | None:
        """Get production statistics for a PDL"""
        from ...models.client_mode import DataGranularity, ProductionData

        today = date.today()
        # « Année » = période d'analyse enregistrée (MED-38), année civile sans préférence
        year_start, _ = analysis_year_window(await load_analysis_period(db, pdl), today)
        month_start = date(today.year, today.month, 1)
        yesterday = today - timedelta(days=1)

        stats = {"pdl": pdl, "timestamp": datetime.now().isoformat()}

        # Yesterday production
        stmt = select(func.sum(ProductionData.value)).where(
            ProductionData.usage_point_id == pdl,
            ProductionData.date == yesterday,
            ProductionData.granularity == DataGranularity.DAILY,
        )
        result = await db.execute(stmt)
        yesterday_wh = result.scalar()
        if not yesterday_wh:
            return None  # No production data
        stats["yesterday_kwh"] = round(yesterday_wh / 1000, 2)

        # This month
        stmt = select(func.sum(ProductionData.value)).where(
            ProductionData.usage_point_id == pdl,
            ProductionData.date >= month_start,
            ProductionData.granularity == DataGranularity.DAILY,
        )
        result = await db.execute(stmt)
        month_wh = result.scalar()
        stats["this_month_kwh"] = round(month_wh / 1000, 2) if month_wh else 0

        # This year
        stmt = select(func.sum(ProductionData.value)).where(
            ProductionData.usage_point_id == pdl,
            ProductionData.date >= year_start,
            ProductionData.granularity == DataGranularity.DAILY,
        )
        result = await db.execute(stmt)
        year_wh = result.scalar()
        stats["this_year_kwh"] = round(year_wh / 1000, 2) if year_wh else 0

        return stats

    async def _get_tempo_data(self, db: AsyncSession) -> dict[str, Any] | None:
        """Get Tempo data"""
        from ...models.tempo_day import TempoDay

        today = date.today()
        tomorrow = today + timedelta(days=1)

        # TempoDay.id est la date au format YYYY-MM-DD (même clé que l'exporteur Home Assistant)
        # Get today's color
        stmt = select(TempoDay).where(TempoDay.id == today.isoformat())
        result = await db.execute(stmt)
        today_row = result.scalar_one_or_none()

        # Get tomorrow's color
        stmt = select(TempoDay).where(TempoDay.id == tomorrow.isoformat())
        result = await db.execute(stmt)
        tomorrow_row = result.scalar_one_or_none()

        if not today_row and not tomorrow_row:
            return None

        # Calculate remaining days for current season
        # Tempo season: Sept 1 to Aug 31
        month = today.month
        season_start = date(today.year if month >= 9 else today.year - 1, 9, 1)
        season_end = date(today.year + 1 if month >= 9 else today.year, 8, 31)

        # Count used days by color
        stmt = select(TempoDay.color, func.count(TempoDay.id)).where(
            TempoDay.id >= season_start.isoformat(),
            TempoDay.id <= today.isoformat(),
        ).group_by(TempoDay.color)
        result = await db.execute(stmt)
        used = {_color_name(row[0]): row[1] for row in result.all()}

        remaining = {
            "blue": TEMPO_QUOTAS["BLUE"] - used.get("BLUE", 0),
            "white": TEMPO_QUOTAS["WHITE"] - used.get("WHITE", 0),
            "red": TEMPO_QUOTAS["RED"] - used.get("RED", 0),
        }

        return {
            "today": {
                "color": _color_name(today_row.color) if today_row else "UNKNOWN",
                "date": today.isoformat(),
            },
            "tomorrow": {
                "color": _color_name(tomorrow_row.color) if tomorrow_row else "UNKNOWN",
                "date": tomorrow.isoformat(),
            },
            "remaining": remaining,
            "season": f"{season_start.year}/{season_end.year}",
        }

    async def _get_zen_flex_data(self, db: AsyncSession) -> dict[str, Any]:
        """Calendrier EDF Zen Flex d'aujourd'hui et de demain (UNKNOWN pour un jour absent) et jours restants

        Jours restants : même calcul que l'exporteur Home Assistant (zen_flex_year_balance), null si un jour
        passé de l'année manque au calendrier.
        Toujours publié : un message retenu de la veille ne doit pas survivre à une synchro en panne.
        """
        from ...models.zen_flex_day import ZenFlexDay

        # Jour civil de Paris, pas celui du conteneur (UTC par défaut)
        today = datetime.now(PARIS).date()
        # Toute l'année civile, et demain même le 31 décembre
        stmt = select(ZenFlexDay).where(ZenFlexDay.id >= date(today.year, 1, 1).isoformat())
        known = {date.fromisoformat(str(row.id)): row.day_type for row in (await db.execute(stmt)).scalars().all()}

        def day_payload(day: date) -> dict[str, str]:
            return {"day_type": known[day].value if day in known else "UNKNOWN", "date": day.isoformat()}

        return {
            "today": day_payload(today),
            "tomorrow": day_payload(today + timedelta(days=1)),
            "remaining": {kind: b["remaining"] for kind, b in zen_flex_year_balance(known, today).items()},
        }

    async def _get_ecowatt_data(self, db: AsyncSession) -> dict[str, Any] | None:
        """Get EcoWatt data"""
        from ...models.ecowatt import EcoWatt

        today = date.today()
        now = datetime.now()

        # Get today's signal (un signal par jour, `periode` = minuit du jour prévu)
        stmt = (
            select(EcoWatt)
            .where(func.date(EcoWatt.periode) == today)
            .order_by(EcoWatt.generation_datetime.desc())
            .limit(1)
        )
        result = await db.execute(stmt)
        signal = result.scalar_one_or_none()

        if not signal:
            return None

        # Parse hourly values if available (24 valeurs, index = heure)
        hourly_values = signal.values or []
        current_level = signal.dvalue
        current_hour = now.hour

        # Get current hour level if available
        if hourly_values and len(hourly_values) > current_hour:
            current_level = hourly_values[current_hour]

        # Get next hour level
        next_hour_level = None
        if hourly_values and len(hourly_values) > current_hour + 1:
            next_hour_level = hourly_values[current_hour + 1]

        return {
            "date": today.isoformat(),
            "level": current_level,
            "level_label": {1: "Vert", 2: "Orange", 3: "Rouge"}.get(current_level, "Inconnu"),
            "next_hour_level": next_hour_level,
            "message": signal.message,
            "timestamp": datetime.now().isoformat(),
        }

    async def read_metrics(self, usage_point_ids: list[str] | None = None) -> dict[str, Any]:
        """Read metrics from MQTT broker

        Note: MQTT doesn't support reading back messages unless they are retained.
        This connects to the broker and subscribes to topics to read retained messages.

        Args:
            usage_point_ids: Optional list of PDL numbers to filter

        Returns:
            Dict with metrics read from broker
        """
        metrics: list[dict[str, Any]] = []
        errors: list[str] = []

        try:
            # Topics to subscribe to
            topics = [
                f"{self.topic_prefix}/+/consumption/+",
                f"{self.topic_prefix}/+/production/+",
                f"{self.topic_prefix}/+/power/+",
                f"{self.topic_prefix}/tempo/#",
                f"{self.topic_prefix}/zen_flex/#",
                f"{self.topic_prefix}/ecowatt/#",
                f"{self.topic_prefix}/status",
            ]

            async with await self._get_mqtt_client() as client:
                # Subscribe to all topics
                for topic in topics:
                    await client.subscribe(topic, qos=self.qos)

                # Read retained messages (wait up to 2 seconds)
                import asyncio
                try:
                    async with asyncio.timeout(2.0):
                        async for message in client.messages:
                            topic_str = str(message.topic)
                            try:
                                payload = json.loads(message.payload.decode())
                            except Exception:
                                payload = message.payload.decode()

                            # Determine category from topic
                            category = "Autre"
                            pdl = None
                            if "/consumption/" in topic_str:
                                category = "Consommation"
                                parts = topic_str.split("/")
                                if len(parts) >= 2:
                                    pdl = parts[1]
                            elif "/production/" in topic_str:
                                category = "Production"
                                parts = topic_str.split("/")
                                if len(parts) >= 2:
                                    pdl = parts[1]
                            elif "/tempo" in topic_str:
                                category = "Tempo"
                            elif "/zen_flex" in topic_str:
                                category = "Zen Flex"
                            elif "/ecowatt" in topic_str:
                                category = "EcoWatt"
                            elif "/status" in topic_str:
                                category = "Statut"

                            # Filter by PDL if specified
                            if usage_point_ids and pdl and pdl not in usage_point_ids:
                                continue

                            metrics.append({
                                "category": category,
                                "topic": topic_str,
                                "value": payload,
                                "pdl": pdl,
                                "retained": True,
                            })
                except asyncio.TimeoutError:
                    pass  # Expected - we just want to read retained messages

            return {
                "success": True,
                "message": f"Lu {len(metrics)} message(s) depuis le broker",
                "metrics": metrics,
                "errors": errors,
                "broker": f"{self.broker}:{self.port}",
                "topic_prefix": self.topic_prefix,
            }

        except Exception as e:
            logger.error(f"[MQTT] Failed to read metrics: {e}")
            return {
                "success": False,
                "message": f"Erreur de connexion: {str(e)}",
                "metrics": [],
                "errors": [str(e)],
                "broker": f"{self.broker}:{self.port}",
            }
