"""Home Assistant Exporter via MQTT Discovery

Full-featured Home Assistant exporter using MQTT Discovery for proper entity registration.
This allows entities to have unique_id, device grouping, and full HA UI management.

Compatible with the original MyElectricalData entity structure:
- Topics: myelectricaldata_rte/, myelectricaldata_edf/, myelectricaldata_consumption/, etc.
- Devices: RTE Tempo, EDF Tempo, EDF Zen Flex, RTE EcoWatt, Linky {pdl}

Entities created:
- RTE Tempo device:
  - sensor.myelectricaldata_tempo_today (today's color)
  - sensor.myelectricaldata_tempo_tomorrow (tomorrow's color)
- EDF Tempo device:
  - sensor.myelectricaldata_tempo_info (contract info)
  - sensor.myelectricaldata_tempo_days_{blue,white,red} (days count per color)
  - sensor.myelectricaldata_tempo_price_{blue_hp,blue_hc,white_hp,white_hc,red_hp,red_hc}
- EDF Zen Flex device:
  - sensor.myelectricaldata_zen_flex_today (ECO, SOBRIETE, BONUS ou unknown)
  - sensor.myelectricaldata_zen_flex_tomorrow
  - sensor.myelectricaldata_zen_flex_remaining_{sobriete,eco} (jours restants de l'année civile)
- RTE EcoWatt device:
  - sensor.myelectricaldata_ecowatt_j0 (today)
  - sensor.myelectricaldata_ecowatt_j1 (tomorrow)
  - sensor.myelectricaldata_ecowatt_j2 (day after tomorrow)
- Linky {pdl} device:
  - sensor.myelectricaldata_linky_{pdl}_consumption
  - sensor.myelectricaldata_linky_{pdl}_production
  - sensor.myelectricaldata_linky_{pdl}_consumption_history (31 last days as attributes)
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import ssl
from collections import defaultdict
from collections.abc import Awaitable, Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, time, timedelta
from functools import partial
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

import aiomqtt
import websockets
from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...models.zen_flex_day import ZenFlexDayType
from ..edf_zen_flex import OFFER_START as ZEN_FLEX_OFFER_START
from ..edf_zen_flex import zen_flex_year_balance
from ..regulated_tariff import (
    REGULATED_NAME,
    REGULATED_PRICE_FIELDS,
    REGULATED_PROVIDER,
    grid_for_day,
    load_regulated_grids,
    paris_noon,
)
from .analysis_period import analysis_previous_window, analysis_year_window, load_analysis_period
from .base import BaseExporter
from .ejp_rule import EjpRanges, is_ejp
from .missing_days import DayReport, LocalDays, classify_days, read_base_days, read_local_days, report_messages
from .offer_rules import (
    OfferRanges,
    OfferRule,
    PeakCalendar,
    has_mobile_peak,
    needs_provider,
    offer_rule_of,
    peak_season_start,
)
from .tariff import (
    has_periods,
    infer_interval_minutes,
    interval_minutes,
    interval_wh,
    is_offpeak,
    is_unknown_day,
    is_zen_flex_offer,
    offpeak_fraction,
    offpeak_slot_fraction,
    season_of,
    slot_wh,
    tariff_profile,
    usual_ranges,
)
from .tempo_balance import TempoBalance, tempo_season, tempo_season_balance

logger = logging.getLogger(__name__)


def _in_force_at(at: datetime) -> list[Any]:
    """Filtres d'une grille du catalogue en vigueur à l'instant `at`

    Une grille close est inactive mais garde sa date de fin : elle vaut encore pour le passé (MED-284). Une grille
    inactive sans date de fin a été retirée. Une grille publiée en avance attend sa date.
    """
    from ...models.energy_provider import EnergyOffer

    return [
        or_(EnergyOffer.is_active.is_(True), EnergyOffer.valid_to.is_not(None)),
        or_(EnergyOffer.valid_from.is_(None), EnergyOffer.valid_from <= at),
        or_(EnergyOffer.valid_to.is_(None), EnergyOffer.valid_to >= at),
    ]


def tarif_bleu_fallback_query(pricing_option: str, power_kva: int | None, at: datetime | None = None):
    """Tarif Bleu de repli pour un PDL sans offre choisie : la grille EDF en vigueur à `at` (maintenant par défaut)

    Plusieurs lignes portent le nom « Tarif Bleu » (historique, ancienne grille désactivée par la
    migration f4a9c1d7b3e5) : sans filtre ni tri, limit(1) pouvait retenir un ancien prix.
    """
    from ...models.energy_provider import EnergyOffer, EnergyProvider

    query = (
        select(EnergyOffer)
        .join(EnergyProvider, EnergyProvider.id == EnergyOffer.provider_id)
        .where(EnergyProvider.name == REGULATED_PROVIDER)
        .where(EnergyOffer.name == REGULATED_NAME)
        .where(EnergyOffer.offer_type == pricing_option)
        .where(*_in_force_at(at or datetime.now(UTC)))
        .where(*(getattr(EnergyOffer, field) > 0 for field in REGULATED_PRICE_FIELDS.get(pricing_option, ())))
    )
    if power_kva:
        query = query.where(EnergyOffer.power_kva == power_kva)
    return query.order_by(EnergyOffer.valid_from.desc().nulls_last()).limit(1)


def edf_tempo_catalogue_query(power_kva: int | None = None, at: datetime | None = None):
    """Offre EDF Tempo en vigueur dans le catalogue local, pour un PDL Tempo sans offre choisie (#236)

    Fournisseur EDF, en vigueur à `at` (_in_force_at) et les 6 prix renseignés : tout est filtré AVANT le
    limit(1), sinon une ligne récente mais incomplète masquerait la grille complète. Pas de filtre sur le nom (le
    scraper EDF nomme ses offres Tempo « Tarif Bleu », les contributions « Tempo »). Les prix Tempo ne dépendent pas
    de la puissance : la plus récente gagne, la puissance du PDL ne sert qu'à départager deux grilles de même date.
    `at` = instant pour lequel la grille doit être en vigueur (maintenant par défaut) : le coût d'un jour passé suit
    la grille de ce jour, pas celle d'aujourd'hui.
    """
    from ...models.energy_provider import EnergyOffer, EnergyProvider

    query = (
        select(EnergyOffer)
        .join(EnergyProvider, EnergyProvider.id == EnergyOffer.provider_id)
        .where(EnergyProvider.name == REGULATED_PROVIDER)
        .where(func.upper(EnergyOffer.offer_type).contains("TEMPO"))
        .where(*_in_force_at(at or datetime.now(UTC)))
        .where(*(getattr(EnergyOffer, f"tempo_{key}") > 0 for key in TEMPO_PRICES))
    )
    order = [EnergyOffer.valid_from.desc().nulls_last()]
    if power_kva:
        order.append(case((EnergyOffer.power_kva == power_kva, 0), else_=1))
    return query.order_by(*order).limit(1)


def _tempo_grid_prices(offer: Any) -> dict[str, float]:
    """Les 6 prix Tempo d'une offre (EUR/kWh), {} s'il en manque un"""
    prices = {key: float(getattr(offer, f"tempo_{key}", None) or 0) for key in TEMPO_PRICES}
    return prices if all(prices.values()) else {}


def _is_zen_flex(offer: Any) -> bool:
    return is_zen_flex_offer(offer.offer_type, offer.name)


def _zen_flex_price_seasons(offer: Any) -> tuple[str, str] | None:
    """Champs de prix Éco et Sobriété d'une offre Zen Flex : ("summer", "winter") ou ("winter", "summer")

    Les prix Éco et Sobriété sont rangés dans *_winter / *_summer, mais dans un sens qui dépend de la
    source : Sobriété dans *_winter pour les offres de la passerelle (contributions), Éco dans *_winter
    pour le scraper EDF. Rend (saison Éco, saison Sobriété), ou None si on ne peut pas trancher : le
    coût est alors omis plutôt que faux.
    """
    # Le HP Sobriété est par construction le plus cher (0,72 contre 0,21 €/kWh en 2026) : il tranche
    hp_winter, hp_summer = offer.hp_price_winter, offer.hp_price_summer
    if not hp_winter or not hp_summer or hp_winter == hp_summer:
        return None
    return ("summer", "winter") if hp_winter > hp_summer else ("winter", "summer")


def _day_price(
    offer: Any,
    tariff_tag: str,
    day: date,
    zen_flex_day: ZenFlexDayType | None = None,
    *,
    rule: OfferRule | None = None,
    peak: bool = False,
) -> float | None:
    """Prix du kWh d'une série base / hc / hp pour un jour donné (hors Tempo)

    Mêmes prix que la page Euro (weekendDayPrices et seasonalDayPrices), cf. offer_rules. `rule` : règle de l'offre
    chez son fournisseur, celle d'un fournisseur inconnu par défaut. `peak` : jour de pointe de Pointe Mobile.

    - EDF Zen Flex (ZEN_FLEX, ou SEASONAL nommée « Option Flex ») : prix Sobriété les jours Sobriété,
      prix Éco les jours Éco et Bonus ; aucun prix pour un jour absent du calendrier
    - SEASONAL : prix d'hiver (novembre-mars) ou d'été (avril-octobre), prix de pointe aux heures pleines d'un
      jour de pointe, prix des heures creuses pour tout un jour réduit (FlexiWatt 2 saisons)
    - offre de week-end : samedi, dimanche et, selon le fournisseur, jour férié au prix de week-end, ou à défaut au
      prix de base ou des heures creuses. Ce jour est entièrement creux : hp_price_weekend n'est jamais lu
    - EJP : prix des heures normales pour la série hc, de la pointe pour la série hp
    - autres offres : prix unique de la série
    """
    option = (offer.offer_type or "").strip().upper()
    if _is_zen_flex(offer):
        seasons = _zen_flex_price_seasons(offer)
        if seasons is None or zen_flex_day is None:
            return None
        eco, sobriete = seasons
        # Jour Bonus : facturé au prix Éco (la remise éventuelle n'est pas modélisée)
        season = sobriete if zen_flex_day == ZenFlexDayType.SOBRIETE else eco
        price = getattr(offer, f"{tariff_tag}_price_{season}", None)
    elif option == "SEASONAL":
        if rule and rule.is_reduced(day):
            tariff_tag = "hc"
        price = getattr(offer, f"{tariff_tag}_price_{season_of(day)}", None)
        if peak and tariff_tag == "hp":
            price = offer.peak_day_price
    elif is_ejp(option):
        price = {"hc": offer.ejp_normal, "hp": offer.ejp_peak}.get(tariff_tag)
    else:
        rule = rule or offer_rule_of(option, offer.name, None)
        if rule and rule.is_reduced(day):
            tariff_tag = "hc" if tariff_tag == "hp" else tariff_tag
            price = getattr(offer, f"{tariff_tag}_price_weekend", None) or getattr(offer, f"{tariff_tag}_price", None)
        else:
            price = getattr(offer, f"{tariff_tag}_price", None)
    return float(price) if price else None


# Zen Flex : libellés et icônes par type de jour (état « unknown » : mdi:help-circle, « Inconnu »)
ZEN_FLEX_DAY_LABELS_FR = {"ECO": "Éco", "SOBRIETE": "Sobriété", "BONUS": "Bonus"}
ZEN_FLEX_ICONS = {"ECO": "mdi:leaf", "SOBRIETE": "mdi:home-alert", "BONUS": "mdi:gift"}

# Zen Flex : séries du panneau Énergie par type de jour (option energy_zen_flex_day_types), et leur nom affiché
ZEN_FLEX_SERIES = {
    f"{day_type.value.lower()}_{period}": f"Zen Flex {ZEN_FLEX_DAY_LABELS_FR[day_type.value]} {period.upper()}"
    for day_type in ZenFlexDayType
    for period in ("hc", "hp")
}

# EDF Tempo (EUR/kWh TTC), grille réglementée en vigueur au 2026-08-01
# Dernier repli seulement : l'offre choisie sur le PDL, puis l'offre EDF Tempo en vigueur du catalogue
# (edf_tempo_catalogue_query) passent avant. À mettre à jour à chaque mouvement du tarif réglementé.
# Format: {color}_{period} where period is HP (heures pleines) or HC (heures creuses)
TEMPO_PRICES = {
    "blue_hc": 0.1356,   # Jour Bleu HC
    "blue_hp": 0.1654,   # Jour Bleu HP
    "white_hc": 0.1536,  # Jour Blanc HC
    "white_hp": 0.1921,  # Jour Blanc HP
    "red_hc": 0.1615,    # Jour Rouge HC
    "red_hp": 0.7295,    # Jour Rouge HP
}

# Tempo price display names
TEMPO_PRICE_NAMES = {
    "blue_hc": "Blue HC",
    "blue_hp": "Blue HP",
    "white_hc": "White HC",
    "white_hp": "White HP",
    "red_hc": "Red HC",
    "red_hp": "Red HP",
}

# Journée Tempo (MED-195, issue #261) : elle va de 6 h à 6 h, heure de Paris ; HC de 22 h à 6 h.
TEMPO_TZ = ZoneInfo("Europe/Paris")
TEMPO_DAY_START_HOUR = 6
TEMPO_OFFPEAK_START_HOUR = 22
# Derniers jours de relevés qu'un import complet peut laisser à la reprise, le temps que le calendrier EJP arrive
EJP_TAIL_DAYS = 2
# Un seul export Tempo à la fois (revue MED-195) : un export commencé juste avant 6 h ou 22 h publierait
# sinon ses valeurs d'avant la bascule APRÈS celles du job de borne. `now` étant lu sous le verrou, le
# dernier entré publie l'état le plus récent.
_TEMPO_EXPORT_LOCK = asyncio.Lock()


def _hhmm(value: str | None) -> str | None:
    """Heure d'un relevé ramenée à HH:MM ("13:00:00" -> "13:00"), None si absente ou illisible (25:61)."""
    if not value:
        return None
    parts = value.split(":")
    if len(parts) < 2 or not all(part.isdigit() for part in parts[:2]):
        return None
    hour, minute = int(parts[0]), int(parts[1])
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def _paris_time(now: datetime) -> datetime:
    """Heure de Paris d'un instant ; un datetime naïf est déjà lu comme heure de Paris."""
    return now.replace(tzinfo=TEMPO_TZ) if now.tzinfo is None else now.astimezone(TEMPO_TZ)


def tempo_day_at(now: datetime) -> date:
    """Jour Tempo en vigueur à cet instant : avant 6 h (Paris), c'est encore celui de la veille."""
    local = _paris_time(now)
    day = local.date()
    return day - timedelta(days=1) if local.hour < TEMPO_DAY_START_HOUR else day


def tempo_period_at(now: datetime) -> str:
    """Période tarifaire Tempo à cet instant : « HC » de 22 h à 6 h (Paris), « HP » sinon."""
    hour = _paris_time(now).hour
    return "HC" if hour >= TEMPO_OFFPEAK_START_HOUR or hour < TEMPO_DAY_START_HOUR else "HP"


# Groupes de capteurs facultatifs (issue #209) : option de la config → topics (sans le préfixe
# d'entité) publiés par ce groupe. Une option à false retire ces entités de Home Assistant
# (configuration de découverte vide). Absentes de la config : groupes exportés comme avant.
OPTIONAL_SENSOR_GROUPS: dict[str, tuple[str, ...]] = {
    "export_rte_tempo": ("rte/tempo_today", "rte/tempo_tomorrow"),
    "export_edf_tempo": (
        "edf/tempo_info",
        "edf/tempo_color_current",
        "edf/tempo_days_blue",
        "edf/tempo_days_white",
        "edf/tempo_days_red",
        "edf/tempo_price_blue_hp",
        "edf/tempo_price_blue_hc",
        "edf/tempo_price_white_hp",
        "edf/tempo_price_white_hc",
        "edf/tempo_price_red_hp",
        "edf/tempo_price_red_hc",
    ),
    "export_zen_flex": (
        "edf/zen_flex_today",
        "edf/zen_flex_tomorrow",
        "edf/zen_flex_remaining_sobriete",
        "edf/zen_flex_remaining_eco",
    ),
}

# Noms affichés des entités (option entity_language, « fr » par défaut). Seul le nom change :
# unique_id, entity_id suggéré et états restent identiques, en français comme en anglais.
# L'anglais reprend les noms historiques de l'export.
ENTITY_NAMES: dict[str, dict[str, str]] = {
    "fr": {
        "consumption": "Consommation",
        "production": "Production",
        "consumption_last": "Consommation {days} derniers jours",
        "production_last": "Production {days} derniers jours",
        "consumption_period": "Consommation {period} {tariff}",
        "today": "Aujourd'hui",
        "tomorrow": "Demain",
        "ecowatt_j0": "Aujourd'hui",
        "ecowatt_j1": "Demain",
        "ecowatt_j2": "Après-demain",
        "tempo_days_blue": "Jours bleus",
        "tempo_days_white": "Jours blancs",
        "tempo_days_red": "Jours rouges",
        "zen_flex_remaining_sobriete": "Jours Sobriété restants",
        "zen_flex_remaining_eco": "Jours Éco restants",
        "tempo_info": "Infos Tempo",
        "tempo_color_current": "Couleur en cours",
        "tempo_price": "Prix {color} {tariff}",
        "cost": "Coût",
        "cost_tariff": "Coût {tariff}",
        "max_power": "Puissance max",
        "max_power_over": "Dépassement puissance souscrite",
    },
    "en": {
        "consumption": "consumption",
        "production": "production",
        "consumption_last": "consumption last{days}day",
        "production_last": "production last{days}day",
        "consumption_period": "consumption {period} {tariff}",
        "today": "Today",
        "tomorrow": "Tomorrow",
        "ecowatt_j0": "j0",
        "ecowatt_j1": "j1",
        "ecowatt_j2": "j2",
        "tempo_days_blue": "Days Blue",
        "tempo_days_white": "Days White",
        "tempo_days_red": "Days Red",
        "zen_flex_remaining_sobriete": "Sobriété Days Remaining",
        "zen_flex_remaining_eco": "Éco Days Remaining",
        "tempo_info": "Tempo Info",
        "tempo_color_current": "Current Color",
        "tempo_price": "Price {color} {tariff}",
        "cost": "cost",
        "cost_tariff": "cost {tariff}",
        "max_power": "max power",
        "max_power_over": "max power over subscribed",
    },
}
# Mots insérés dans les noms : période des capteurs HP/HC, couleur et tarif des prix Tempo
ENTITY_WORDS: dict[str, dict[str, str]] = {
    "fr": {
        "yesterday": "hier", "this_week": "semaine", "this_month": "mois", "this_year": "année",
        "hc": "HC", "hp": "HP", "blue": "bleu", "white": "blanc", "red": "rouge",
    },
    "en": {
        "yesterday": "yesterday", "this_week": "this week", "this_month": "this month", "this_year": "this year",
        "hc": "hc", "hp": "hp", "blue": "Blue", "white": "White", "red": "Red",
    },
}

# Software version for device info
SOFTWARE_VERSION = "1.8.0"


def _ha_version_at_least(version: str | None, major: int, minor: int) -> bool:
    """Vrai si la version de Home Assistant est >= major.minor (version inconnue : vrai)."""
    parts = str(version or "").split(".")
    try:
        return (int(parts[0]), int(parts[1])) >= (major, minor)
    except (IndexError, ValueError):
        return True


def _with_statistics_metadata(metadata: dict[str, Any], ha_version: str | None) -> dict[str, Any]:
    """Complète les métadonnées envoyées à recorder/import_statistics.

    Home Assistant 2025.11 a ajouté mean_type et unit_class : leur absence est
    dépréciée et sera refusée à partir de 2026.11. Les versions antérieures
    rejettent ces clés, elles ne sont donc ajoutées qu'à partir de 2025.11.
    """
    if not _ha_version_at_least(ha_version, 2025, 11):
        return metadata
    md = dict(metadata)
    # StatisticMeanType : 0 = aucune moyenne, 1 = moyenne arithmétique
    md.setdefault("mean_type", 1 if md.get("has_mean") else 0)
    if "unit_class" not in md:
        unit = md.get("unit_of_measurement")
        md["unit_class"] = "energy" if unit in ("Wh", "kWh", "MWh") else None
    return md


# Lecture puis réécriture de ExportConfig.config, un écrivain à la fois jusqu'au commit : deux fermetures simultanées, ou
# une fermeture pendant un export, feraient réapparaître un avertissement fermé ou en perdraient un nouveau
_series_changes_lock = asyncio.Lock()


async def store_series_changes(db: AsyncSession, config: Any, changes: dict[str, str] | None) -> None:
    """Garde les changements de séries d'un import dans config.config, jusqu'à leur fermeture dans la page

    Même règle que store_export_state (VictoriaMetrics) : la ligne est relue d'abord, un réglage enregistré pendant
    l'import est gardé, et la config est un NOUVEAU dict (suivi des colonnes JSON). Committe, sous le verrou.
    """
    if not changes:
        return
    async with _series_changes_lock:
        await db.refresh(config)
        current = config.config or {}
        config.config = {**current, "series_changes": {**(current.get("series_changes") or {}), **changes}}
        await db.commit()


async def close_series_change(db: AsyncSession, config: Any, usage_point_id: str) -> dict[str, str]:
    """Ferme l'avertissement d'un PDL et rend ceux qui restent (cf. store_series_changes)"""
    async with _series_changes_lock:
        await db.refresh(config)
        current = config.config or {}
        remaining = {pdl: text for pdl, text in (current.get("series_changes") or {}).items() if pdl != usage_point_id}
        config.config = {**current, "series_changes": remaining}
        await db.commit()
    return remaining


def energy_target(config: dict[str, Any]) -> tuple[str, str]:
    """Où l'import Énergie écrit : l'adresse de Home Assistant et le préfixe des séries"""
    return (config.get("ha_url") or "").rstrip("/"), config.get("statistic_id_prefix", "myelectricaldata")


def has_missing_days(config: dict[str, Any] | None) -> bool:
    """Le dernier import Énergie a-t-il signalé des jours manquants ou un import Complet nécessaire ? (MED-328)

    Lu dans le constat gardé, pas dans le résultat du passage : un export MQTT seul ne doit pas repasser l'export en
    succès complet. Sans objet quand le panneau Énergie est désactivé ou n'a plus d'adresse : aucun import ne
    remplacerait plus ce constat.
    """
    config = config or {}
    imported = config.get("energy_enabled", True) and config.get("ha_url") and config.get("ha_token")
    return bool(imported and (config.get("day_report") or {}).get("warnings"))


def _without_pdls(report: dict[str, Any], pdls: Collection[str]) -> dict[str, Any]:
    """Constat sans les messages qui citent un de ces PDL ; les messages généraux restent"""
    kept = {
        key: [message for message in report.get(key) or [] if not any(pdl in message for pdl in pdls)]
        for key in ("warnings", "notices")
    }
    return {**report, **kept}


def _set_day_report(config: Any, report: dict[str, Any]) -> None:
    """Pose le constat, ou le retire s'il est vide ; le statut du dernier export suit, sauf s'il porte une erreur"""
    updated = {key: value for key, value in (config.config or {}).items() if key != "day_report"}
    if report["warnings"] or report["notices"]:
        updated["day_report"] = report
    config.config = updated
    if config.last_export_status in ("success", "partial") and not config.last_export_error:
        config.last_export_status = "partial" if has_missing_days(updated) else "success"


async def store_day_report(db: AsyncSession, config: Any, result: dict[str, Any] | None) -> None:
    """Garde le constat des jours d'un import Énergie réussi dans config.config, à la place du précédent (MED-328)

    Un export planifié ne laisse ses avertissements que dans les logs : la page Home Assistant affiche ce constat.
    Import absent ou en échec : l'ancien reste. Plus rien à signaler : la clé disparaît. Même règle de relecture que
    store_series_changes. Le statut du dernier export suit, sauf s'il porte une erreur : après un import Complet lancé
    seul, la page ne doit plus annoncer un export incomplet.
    """
    if not result or not result.get("success") or "day_report" not in result:
        return
    report = {"at": datetime.now(UTC).isoformat(), **result["day_report"]}
    async with _series_changes_lock:
        await db.refresh(config)
        # Partage retiré après le calcul du constat : ses messages ne reviennent pas derrière la purge (MED-330)
        if shared := set(result.get("shared_pdls") or ()):
            from ...models.pdl import PDL

            present = await db.execute(select(PDL.usage_point_id).where(PDL.usage_point_id.in_(shared)))
            report = _without_pdls(report, shared - set(present.scalars()))
        _set_day_report(config, report)
        await db.commit()


async def forget_pdls(db: AsyncSession, pdls: Collection[str]) -> None:
    """Retire des configurations Home Assistant ce qui cite des PDL partagés purgés (MED-330)

    Constat des jours (MED-328) et changements de séries (MED-293). À appeler APRÈS le commit de la purge : attendre ce
    verrou avec une écriture en cours bloquerait SQLite contre l'écrivain qui le tient (MED-194). Committe.
    """
    if not pdls:
        return
    from ...models.client_mode import ExportConfig, ExportType

    async with _series_changes_lock:
        query = select(ExportConfig).where(ExportConfig.export_type == ExportType.HOME_ASSISTANT)
        for config in (await db.execute(query.execution_options(populate_existing=True))).scalars().all():
            current = config.config or {}
            changes = current.get("series_changes") or {}
            if any(pdl in changes for pdl in pdls):
                kept = {pdl: text for pdl, text in changes.items() if pdl not in pdls}
                config.config = {**current, "series_changes": kept}
            report = current.get("day_report")
            if report and (cleaned := _without_pdls(report, pdls)) != report:
                _set_day_report(config, cleaned)
        await db.commit()


async def store_next_energy_export(db: AsyncSession, config: Any, at: datetime) -> None:
    """Pose l'échéance Énergie sur la configuration RELUE (cf. store_series_changes)

    La réécrire depuis la copie d'avant l'export rétablirait le constat d'un PDL purgé entre-temps (MED-330).
    """
    async with _series_changes_lock:
        await db.refresh(config)
        config.config = {**(config.config or {}), "next_energy_export_at": at.isoformat()}
        await db.commit()


class _ExportRecord(NamedTuple):
    """Relevé retenu pour l'export Energy Dashboard, jour par jour (MED-277)

    Courbe (detailed) : un créneau, énergie selon son pas, posé à l'heure de interval_start.
    Quotidien : énergie `wh` (le quotidien, ou son reste après une courbe partielle) répartie à parts
    égales sur les heures locales `hours` du jour, (heure, fold) : le jour de 25 heures porte (2, 0),
    02:00 CEST, puis (2, 1), 02:00 CET.
    """

    record: Any
    detailed: bool
    hours: tuple[tuple[int, int], ...] = ()
    wh: float = 0.0


class HomeAssistantExporter(BaseExporter):
    """Home Assistant exporter using MQTT Discovery

    Configuration:
        mqtt_broker: MQTT broker hostname
        mqtt_port: MQTT broker port (default: 1883)
        mqtt_username: MQTT username (optional)
        mqtt_password: MQTT password (optional)
        mqtt_use_tls: Use TLS for MQTT connection (default: False)
        entity_prefix: Entity ID prefix (default: myelectricaldata)
        discovery_prefix: HA discovery topic prefix (default: homeassistant)

    Creates entities with proper unique_id and device grouping under "MyElectricalData".
    """

    # Version de Home Assistant, lue dans le message auth_ok à chaque connexion WebSocket
    # (None tant qu'aucune connexion n'a eu lieu : traitée comme une version récente)
    _ha_version: str | None = None
    # Remis à neuf à chaque import, absents avant (cf. _warn et _note_accepted_days) : avertissements du résultat, et jours
    # des lots acceptés par Home Assistant, par statistique
    _export_warnings: list[str]
    _accepted_days: dict[str, set[date]]
    # Home Assistant a-t-il des séries de PDL absents de cet export ? Un import Complet les effacerait aussi
    _foreign_series: bool = False
    # Plus grosse réponse acceptée (défaut de websockets : 1 Mio). Trois ans d'heures Tempo d'un PDL pèsent 1,5 Mo
    # (mesuré, MED-328) et l'historique de Home Assistant n'a pas de limite de durée
    _WS_MAX_SIZE: int = 64 * 1024 * 1024
    # Délai maximal de chaque lecture de l'historique pour le contrôle des jours (0,05 s par PDL mesuré sur 3 ans)
    _HISTORY_TIMEOUT_S: int = 60
    # Délai maximal de la poignée de main WebSocket du test de connexion (MED-169)
    _WS_TEST_TIMEOUT_S: float = 30
    # Les deux suivants sont remplacés par un nouveau dict avant toute écriture, jamais modifiés au niveau de la classe.
    # Heures UTC de chaque statistique dans la fenêtre récente, lues par get_last_statistic_dates
    _recent_hours: dict[str, set[datetime]] = {}
    # Valeur de chaque heure UTC lue dans HA par statistique, au-delà de la fenêtre récente compris (None : non rendue)
    _written_values: dict[str, dict[datetime, float | None]] = {}
    # Changements de séries à annoncer dès que HA accepte une heure (cf. _confirm_series_change) :
    # préfixe des nouvelles séries -> (PDL, message)
    _pending_series_changes: dict[str, tuple[str, str]] = {}
    # PDL partagé en cours d'import (MED-330) : rend son numéro s'il vient d'être retiré ; None = PDL du compte
    _share_gone: Callable[[], Awaitable[set[str]]] | None = None

    def _validate_config(self) -> None:
        """Validate Home Assistant configuration

        Le broker MQTT est facultatif (MED-169) : une config du seul Energy Dashboard (URL et jeton HA)
        doit se construire. Sans broker, MQTT Discovery est sauté (voir _mqtt_skip_reason).
        """
        # Le front enregistre "" quand le champ est vide : traité comme absent
        self.broker: str | None = str(self.config.get("mqtt_broker") or "").strip() or None
        self.port = self.config.get("mqtt_port", 1883)
        self.username = self.config.get("mqtt_username")
        self.password = self.config.get("mqtt_password")
        self.use_tls = self.config.get("mqtt_use_tls", False)
        # Préfixe vide (configs enregistrées avant sa validation) : valeur par défaut plutôt qu'un export bloqué
        self.prefix: str = self.config.get("entity_prefix") or "myelectricaldata"
        if re.search(r"[\s/#+]", self.prefix):
            raise ValueError(f"Invalid entity_prefix {self.prefix!r}: no spaces, '/', '#' or '+'")
        self.discovery_prefix: str = self.config.get("discovery_prefix", "homeassistant")
        # Langue des noms affichés des entités : fr (défaut) ou en (noms historiques)
        language = str(self.config.get("entity_language") or "fr").lower()
        self.entity_language: str = language if language in ENTITY_NAMES else "fr"

    def _entity_name(self, key: str, **values: Any) -> str:
        """Nom affiché d'une entité dans la langue choisie (option entity_language)"""
        return ENTITY_NAMES[getattr(self, "entity_language", "fr")][key].format(**values)

    def _entity_word(self, key: str) -> str:
        """Mot traduit (période, tarif ou couleur) pour composer un nom d'entité"""
        return ENTITY_WORDS[getattr(self, "entity_language", "fr")].get(key, key.replace("_", " "))

    def _get_device_rte_tempo(self) -> dict[str, Any]:
        """Get device info for RTE Tempo

        Original MyElectricalData device structure:
        - identifiers: "rte_tempo"
        - name: "RTE Tempo"
        - model: "RTE"
        """
        return {
            "identifiers": ["rte_tempo"],
            "name": "RTE Tempo",
            "manufacturer": "MyElectricalData",
            "model": "RTE",
            "sw_version": SOFTWARE_VERSION,
        }

    def _get_device_edf_tempo(self) -> dict[str, Any]:
        """Get device info for EDF Tempo (prices and days count)

        Original MyElectricalData device structure:
        - identifiers: "edf_tempo"
        - name: "EDF Tempo"
        - model: "EDF"
        """
        return {
            "identifiers": ["edf_tempo"],
            "name": "EDF Tempo",
            "manufacturer": "MyElectricalData",
            "model": "EDF",
            "sw_version": SOFTWARE_VERSION,
        }

    def _get_device_edf_zen_flex(self) -> dict[str, Any]:
        """Appareil EDF Zen Flex (calendrier Éco / Sobriété / Bonus de l'offre Zen Week-End Option Flex)"""
        return {
            "identifiers": ["edf_zen_flex"],
            "name": "EDF Zen Flex",
            "manufacturer": "MyElectricalData",
            "model": "EDF",
            "sw_version": SOFTWARE_VERSION,
        }

    def _get_device_rte_ecowatt(self) -> dict[str, Any]:
        """Get device info for RTE EcoWatt

        Original MyElectricalData device structure:
        - identifiers: "rte_ecowatt"
        - name: "RTE EcoWatt"
        - model: "RTE"
        """
        return {
            "identifiers": ["rte_ecowatt"],
            "name": "RTE EcoWatt",
            "manufacturer": "MyElectricalData",
            "model": "RTE",
            "sw_version": SOFTWARE_VERSION,
        }

    def _get_device_linky(self, pdl: str) -> dict[str, Any]:
        """Get device info for a Linky meter (per PDL)

        Original MyElectricalData device structure:
        - identifiers: "{pdl}"
        - name: "Linky {pdl}"
        - model: "linky {pdl}"

        Args:
            pdl: The usage point ID (PDL number)
        """
        return {
            "identifiers": [pdl],
            "name": f"Linky {pdl}",
            "manufacturer": "MyElectricalData",
            "model": f"linky {pdl}",
            "sw_version": SOFTWARE_VERSION,
        }

    # Legacy compatibility
    def _get_device_info(self, pdl: str | None = None) -> dict[str, Any]:
        """Legacy method - use specific device methods instead"""
        if pdl:
            return self._get_device_linky(pdl)
        else:
            # Default to RTE Tempo for global sensors
            return self._get_device_rte_tempo()

    async def _get_mqtt_client(self) -> aiomqtt.Client:
        """Create and return an MQTT client

        Returns:
            Configured aiomqtt.Client instance
        """
        if not self.broker:
            raise ValueError("Broker MQTT non configuré : renseignez l'hôte du broker pour utiliser MQTT Discovery")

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
        """Tester les services configurés : broker MQTT et/ou API WebSocket de Home Assistant (MED-169)

        MQTT est testé s'il est activé avec un broker, l'Energy Dashboard s'il est activé avec URL et jeton.

        Returns:
            True si chaque service testé répond

        Raises:
            ValueError si aucun des deux n'est configuré, Exception si une connexion échoue
        """
        test_mqtt = self._mqtt_skip_reason(True) is None
        test_energy = self._energy_skip_reason(True) is None
        if not test_mqtt and not test_energy:
            raise ValueError(
                "Rien à tester : MQTT Discovery est désactivé ou sans broker, "
                "et l'Energy Dashboard est désactivé ou sans URL et jeton Home Assistant"
            )

        if test_mqtt:
            async with await self._get_mqtt_client() as client:
                # Publish a test message
                await client.publish(
                    f"{self.prefix}/status",
                    payload="online",
                    retain=True,
                )
                logger.info(f"[HA-MQTT] Connected to MQTT broker: {self.broker}:{self.port}")

        if test_energy:
            await self._ws_check_auth()
            logger.info(f"[HA-WS] Authentifié sur Home Assistant {self._ha_version or '(version inconnue)'}")

        return True

    async def export_consumption(
        self,
        usage_point_id: str,
        data: list[dict[str, Any]],
        granularity: str,
    ) -> int:
        """Export consumption data to Home Assistant via MQTT Discovery

        Args:
            usage_point_id: PDL number
            data: List of consumption records
            granularity: 'daily' or 'detailed'

        Returns:
            Number of records exported
        """
        if not data:
            return 0

        total_kwh = sum(r.get("value", 0) for r in data) / 1000
        latest = data[-1] if data else None

        unique_id = f"{self.prefix}_{usage_point_id}_consumption_{granularity}"
        state_topic = f"{self.prefix}/{usage_point_id}/consumption/{granularity}"

        # Discovery config
        discovery_config = {
            "unique_id": unique_id,
            "name": f"Consommation {usage_point_id} ({granularity})",
            "state_topic": state_topic,
            "unit_of_measurement": "kWh",
            "device_class": "energy",
            "state_class": "total_increasing",
            "value_template": "{{ value_json.value }}",
            "json_attributes_topic": state_topic,
            "device": self._get_device_info(usage_point_id),
        }

        # State payload
        state_payload = {
            "value": round(total_kwh, 2),
            "usage_point_id": usage_point_id,
            "granularity": granularity,
            "records_count": len(data),
            "last_update": latest.get("date") if latest else None,
        }

        async with await self._get_mqtt_client() as client:
            # Publish discovery config
            # Format: homeassistant/sensor/{node_id}/{object_id}/config
            object_id = f"{usage_point_id}_consumption_{granularity}"
            await client.publish(
                f"{self.discovery_prefix}/sensor/{self.prefix}/{object_id}/config",
                payload=json.dumps(discovery_config),
                retain=True,
            )
            # Publish state
            await client.publish(
                state_topic,
                payload=json.dumps(state_payload),
                retain=True,
            )

        logger.info(f"[HA-MQTT] Exported consumption for {usage_point_id}: {len(data)} records, {total_kwh:.2f} kWh")
        return len(data)

    async def export_production(
        self,
        usage_point_id: str,
        data: list[dict[str, Any]],
        granularity: str,
    ) -> int:
        """Export production data to Home Assistant via MQTT Discovery

        Args:
            usage_point_id: PDL number
            data: List of production records
            granularity: 'daily' or 'detailed'

        Returns:
            Number of records exported
        """
        if not data:
            return 0

        total_kwh = sum(r.get("value", 0) for r in data) / 1000
        latest = data[-1] if data else None

        unique_id = f"{self.prefix}_{usage_point_id}_production_{granularity}"
        state_topic = f"{self.prefix}/{usage_point_id}/production/{granularity}"

        discovery_config = {
            "unique_id": unique_id,
            "name": f"Production {usage_point_id} ({granularity})",
            "state_topic": state_topic,
            "unit_of_measurement": "kWh",
            "device_class": "energy",
            "state_class": "total_increasing",
            "value_template": "{{ value_json.value }}",
            "json_attributes_topic": state_topic,
            "device": self._get_device_info(usage_point_id),
        }

        state_payload = {
            "value": round(total_kwh, 2),
            "usage_point_id": usage_point_id,
            "granularity": granularity,
            "records_count": len(data),
            "last_update": latest.get("date") if latest else None,
        }

        async with await self._get_mqtt_client() as client:
            # Format: homeassistant/sensor/{node_id}/{object_id}/config
            object_id = f"{usage_point_id}_production_{granularity}"
            await client.publish(
                f"{self.discovery_prefix}/sensor/{self.prefix}/{object_id}/config",
                payload=json.dumps(discovery_config),
                retain=True,
            )
            await client.publish(
                state_topic,
                payload=json.dumps(state_payload),
                retain=True,
            )

        logger.info(f"[HA-MQTT] Exported production for {usage_point_id}: {len(data)} records, {total_kwh:.2f} kWh")
        return len(data)

    # =========================================================================
    # FULL EXPORT METHOD
    # =========================================================================

    async def run_full_export(
        self,
        db: AsyncSession,
        usage_point_ids: list[str],
        run_mqtt: bool = True,
        run_energy: bool = True,
    ) -> dict[str, Any]:
        """Run full Home Assistant export via MQTT Discovery

        This method exports comprehensive data:
        - Consumption/Production statistics (daily, monthly, yearly)
        - Tempo information (colors, remaining days)
        - EcoWatt signals

        All entities are created with unique_id and grouped under device "MyElectricalData".

        Args:
            db: Database session
            usage_point_ids: List of PDL numbers to export
            run_mqtt: Exécuter la partie MQTT Discovery (pour le scheduler)
            run_energy: Exécuter la partie Energy Dashboard (pour le scheduler)

        Returns:
            Export results summary
        """
        from ..statistics import StatisticsService
        stats = StatisticsService(db)

        # Flags de la config (préférences utilisateur) combinés avec les flags d'appel (contrôle scheduler)
        energy_enabled = self.config.get("energy_enabled", True) and run_energy

        results: dict[str, Any] = {
            "consumption": 0,
            "production": 0,
            "linky_card": 0,
            "max_power": 0,
            "cost": 0,
            "tempo": 0,
            "zen_flex": 0,
            "ecowatt": 0,
            "errors": [],
        }

        # MQTT activé et broker renseigné (sinon sauté, avec erreur si rien d'autre n'est configuré)
        mqtt_enabled = self._mqtt_will_run(run_mqtt, results["errors"])

        if mqtt_enabled:
            async with await self._get_mqtt_client() as client:
                # Publish online status
                await client.publish(
                    f"{self.prefix}/status",
                    payload="online",
                    retain=True,
                )

                # Global exports (not PDL-specific)
                try:
                    count = await self._export_tempo_groups(client, db, usage_point_ids)
                    results["tempo"] = count
                except Exception as e:
                    logger.error(f"[HA-MQTT] Tempo export failed: {e}")
                    results["errors"].append(f"tempo: {str(e)}")

                try:
                    count = await self._export_zen_flex_group(client, db)
                    results["zen_flex"] = count
                except Exception as e:
                    logger.error(f"[HA-MQTT] Zen Flex export failed: {e}")
                    results["errors"].append(f"zen_flex: {str(e)}")

                try:
                    count = await self._export_ecowatt(client, db)
                    results["ecowatt"] = count
                except Exception as e:
                    logger.error(f"[HA-MQTT] EcoWatt export failed: {e}")
                    results["errors"].append(f"ecowatt: {str(e)}")

                # PDL production seule : aucun capteur de consommation, ceux d'avant sont retirés (#234)
                no_consumption = await self._pdls_without_consumption(db, usage_point_ids)

                # Per-PDL exports (content-card-linky compatible)
                for pdl in usage_point_ids:
                    try:
                        if pdl in no_consumption:
                            await self._clear_consumption_entities(client, pdl)
                        else:
                            # Sensor principal compatible content-card-linky (consommation)
                            count = await self._export_linky_card_stats(
                                client, stats, db, pdl, "consumption"
                            )
                            results["consumption"] += count
                            results["linky_card"] += count

                            # Statistiques de consommation agrégées (7j, 14j, 30j)
                            count_c_stats = await self._export_consumption_stats(client, stats, pdl, include_main=False)
                            results["consumption"] += count_c_stats

                            # Capteurs HP/HC (contrats à heures creuses)
                            results["consumption"] += await self._export_hp_hc_sensors(client, db, pdl)

                            # Puissance maximale
                            count_mp = await self._export_max_power_sensor(client, stats, db, pdl)
                            results["max_power"] = results.get("max_power", 0) + count_mp

                            # Coûts
                            count_cost = await self._export_cost_sensors(client, stats, db, pdl)
                            results["cost"] = results.get("cost", 0) + count_cost

                        # Sensor production (si applicable)
                        count = await self._export_linky_card_stats(
                            client, stats, db, pdl, "production"
                        )
                        results["production"] += count
                        results["linky_card"] += count

                        # Statistiques de production agrégées (7j, 14j, 30j)
                        count_p_stats = await self._export_production_stats(client, stats, pdl, include_main=False)
                        results["production"] += count_p_stats

                    except Exception as e:
                        logger.error(f"[HA-MQTT] Export failed for PDL {pdl}: {e}")
                        results["errors"].append(f"{pdl}: {str(e)}")

        if mqtt_enabled:
            logger.info(f"[HA-MQTT] Full export completed: {results}")

        # Import sauté : en donner la raison (issue #177). Une passe planifiée du seul Energy
        # Dashboard (run_mqtt=False) activée mais sans URL ou jeton est une erreur, pas un succès.
        skip_reason = self._energy_skip_reason(run_energy)
        if skip_reason:
            if run_mqtt or not self.config.get("energy_enabled", True):
                logger.info(f"[HA-WS] Import Energy Dashboard ignoré : {skip_reason}")
            else:
                logger.warning(f"[HA-WS] Import Energy Dashboard ignoré : {skip_reason}")
                results["errors"].append(f"energy_dashboard: {skip_reason}")

        # Import automatique vers le Energy Dashboard si activé et configuré
        if energy_enabled and self._has_websocket_config():
            try:
                # Lire les paramètres ED depuis la config
                ed_sync_delay = self.config.get("sync_delay_ms", 500)
                ed_chunk_size = self.config.get("chunk_size", 2000)
                ed_incremental = self.config.get("incremental_import", True)
                logger.info(f"[HA-WS] Lancement de l'import vers Energy Dashboard (incremental={ed_incremental}, chunk={ed_chunk_size}, delay={ed_sync_delay}ms)")
                ws_results = await self.import_statistics(
                    db, usage_point_ids,
                    clear_first=not ed_incremental,
                    sync_delay_ms=ed_sync_delay,
                    chunk_size=ed_chunk_size,
                    incremental=ed_incremental,
                )
                results["energy_dashboard"] = ws_results
                if ws_results.get("success"):
                    logger.info(
                        f"[HA-WS] Import Energy Dashboard réussi: "
                        f"{ws_results.get('consumption', 0)} conso, "
                        f"{ws_results.get('cost', 0)} coût, "
                        f"{ws_results.get('production', 0)} prod"
                    )
                else:
                    logger.warning(f"[HA-WS] Import Energy Dashboard échoué: {ws_results.get('message')}")
                    results["errors"].append(f"energy_dashboard: {ws_results.get('message')}")
            except Exception as e:
                logger.error(f"[HA-WS] Import Energy Dashboard échoué: {e}")
                results["errors"].append(f"energy_dashboard: {str(e)}")

        return results

    async def run_full_export_with_progress(
        self,
        db: AsyncSession,
        usage_point_ids: list[str],
        progress_callback,
        run_mqtt: bool = True,
        run_energy: bool = True,
    ) -> dict[str, Any]:
        """Run full export avec callback de progression pour chaque étape

        Étapes :
        1. Connexion MQTT
        2. Export Tempo
        3. Export EcoWatt
        4. Export par PDL (consommation + production)
        5. Import Energy Dashboard (si WebSocket configuré)

        Args:
            db: Database session
            usage_point_ids: List of PDL numbers
            progress_callback: async callable(event: dict) pour signaler la progression
            run_mqtt: Exécuter la partie MQTT Discovery (pour le scheduler)
            run_energy: Exécuter la partie Energy Dashboard (pour le scheduler)
        """
        from ..statistics import StatisticsService
        stats = StatisticsService(db)

        # Flags de la config (préférences utilisateur) combinés avec les flags d'appel (contrôle scheduler)
        errors: list[str] = []
        mqtt_enabled = self._mqtt_will_run(run_mqtt, errors)
        energy_enabled = self.config.get("energy_enabled", True) and run_energy
        has_ws = energy_enabled and self._has_websocket_config()
        skip_reason = self._energy_skip_reason(run_energy)
        if skip_reason:
            logger.info(f"[HA-WS] Import Energy Dashboard ignoré : {skip_reason}")

        # Calcul du nombre total d'étapes
        mqtt_steps = (4 + len(usage_point_ids)) if mqtt_enabled else 0
        energy_step = 1 if has_ws else 0
        total_steps = mqtt_steps + energy_step
        if total_steps == 0:
            total_steps = 1  # Éviter division par zéro
        current_step = 0

        results: dict[str, Any] = {
            "consumption": 0,
            "production": 0,
            "linky_card": 0,
            "max_power": 0,
            "cost": 0,
            "tempo": 0,
            "zen_flex": 0,
            "ecowatt": 0,
            "errors": errors,
        }

        async def emit(message: str, status: str = "running"):
            nonlocal current_step
            current_step += 1
            percent = min(int(current_step / total_steps * 100), 100)
            await progress_callback({
                "event_type": "progress",
                "step": current_step,
                "total_steps": total_steps,
                "percent": percent,
                "message": message,
                "status": status,
                **{k: v for k, v in results.items() if k != "errors"},
            })

        # Partie MQTT Discovery
        if mqtt_enabled:
            await emit("Connexion au broker MQTT...")

            async with await self._get_mqtt_client() as client:
                await client.publish(f"{self.prefix}/status", payload="online", retain=True)

                # Tempo
                try:
                    count = await self._export_tempo_groups(client, db, usage_point_ids)
                    results["tempo"] = count
                    await emit(f"Tempo exporté ({count} entités)")
                except Exception as e:
                    logger.error(f"[HA-MQTT] Tempo export failed: {e}")
                    results["errors"].append(f"tempo: {str(e)}")
                    await emit(f"Tempo : erreur ({e})", "warning")

                # Zen Flex
                try:
                    count = await self._export_zen_flex_group(client, db)
                    results["zen_flex"] = count
                    await emit(f"Zen Flex exporté ({count} entités)")
                except Exception as e:
                    logger.error(f"[HA-MQTT] Zen Flex export failed: {e}")
                    results["errors"].append(f"zen_flex: {str(e)}")
                    await emit(f"Zen Flex : erreur ({e})", "warning")

                # EcoWatt
                try:
                    count = await self._export_ecowatt(client, db)
                    results["ecowatt"] = count
                    await emit(f"EcoWatt exporté ({count} entités)")
                except Exception as e:
                    logger.error(f"[HA-MQTT] EcoWatt export failed: {e}")
                    results["errors"].append(f"ecowatt: {str(e)}")
                    await emit(f"EcoWatt : erreur ({e})", "warning")

                # PDL production seule : aucun capteur de consommation, ceux d'avant sont retirés (#234)
                no_consumption = await self._pdls_without_consumption(db, usage_point_ids)

                # Par PDL
                for pdl in usage_point_ids:
                    try:
                        count_c = count_mp = count_cost = 0
                        if pdl in no_consumption:
                            await self._clear_consumption_entities(client, pdl)
                        else:
                            count_c = await self._export_linky_card_stats(client, stats, db, pdl, "consumption")
                            results["consumption"] += count_c
                            results["linky_card"] += count_c

                            count_c_stats = await self._export_consumption_stats(client, stats, pdl, include_main=False)
                            results["consumption"] += count_c_stats
                            count_c += count_c_stats

                            count_hp_hc = await self._export_hp_hc_sensors(client, db, pdl)
                            results["consumption"] += count_hp_hc
                            count_c += count_hp_hc

                            count_mp = await self._export_max_power_sensor(client, stats, db, pdl)
                            results["max_power"] = results.get("max_power", 0) + count_mp

                            count_cost = await self._export_cost_sensors(client, stats, db, pdl)
                            results["cost"] = results.get("cost", 0) + count_cost

                        count_p = await self._export_linky_card_stats(client, stats, db, pdl, "production")
                        results["production"] += count_p
                        results["linky_card"] += count_p

                        count_p_stats = await self._export_production_stats(client, stats, pdl, include_main=False)
                        results["production"] += count_p_stats
                        count_p += count_p_stats

                        await emit(f"PDL {pdl} exporté ({count_c} conso, {count_cost} coût, {count_mp} pmax, {count_p} prod)")
                    except Exception as e:
                        logger.error(f"[HA-MQTT] Export failed for PDL {pdl}: {e}")
                        results["errors"].append(f"{pdl}: {str(e)}")
                        await emit(f"PDL {pdl} : erreur ({e})", "warning")

        # Partie Energy Dashboard (avec progression granulaire)
        if has_ws:
            try:
                await emit("Import vers Energy Dashboard...")

                # Relayer les événements de progression ED vers le callback principal
                async def ed_progress_callback(event: dict) -> None:
                    await progress_callback({
                        "event_type": "energy_dashboard_progress",
                        "step": event.get("step", 0),
                        "total_steps": event.get("total_steps", 0),
                        "percent": event.get("percent", 0),
                        "message": event.get("message", ""),
                        "ed_consumption": event.get("consumption", 0),
                        "ed_cost": event.get("cost", 0),
                        "ed_production": event.get("production", 0),
                    })

                # Lire les paramètres ED depuis la config
                ed_sync_delay = self.config.get("sync_delay_ms", 500)
                ed_chunk_size = self.config.get("chunk_size", 2000)
                ed_incremental = self.config.get("incremental_import", True)

                ws_results = await self.import_statistics_with_progress(
                    db, usage_point_ids,
                    clear_first=not ed_incremental,
                    progress_callback=ed_progress_callback,
                    sync_delay_ms=ed_sync_delay,
                    chunk_size=ed_chunk_size,
                    incremental=ed_incremental,
                )
                results["energy_dashboard"] = ws_results
                if ws_results.get("success"):
                    logger.info("[HA-WS] Import Energy Dashboard réussi")
                else:
                    results["errors"].append(f"energy_dashboard: {ws_results.get('message')}")
            except Exception as e:
                logger.error(f"[HA-WS] Import Energy Dashboard échoué: {e}")
                results["errors"].append(f"energy_dashboard: {str(e)}")

        logger.info(f"[HA-MQTT] Full export with progress completed: {results}")
        return results

    async def _clear_consumption_entities(self, client: aiomqtt.Client, pdl: str) -> int:
        """Retire de Home Assistant les entités de consommation d'un PDL production seule (#234)

        Consommation (principale et 7, 14, 30 jours), HP/HC, puissance maximale (et son capteur binaire de
        dépassement) et coût : configuration de découverte, état et attributs vidés par un message vide
        retenu, plus la copie que les versions précédentes retenaient sous "homeassistant/" quand le
        préfixe est personnalisé. Sans état gardé, rejoué à chaque export : sans effet si rien n'existe.
        Renvoie le nombre d'entités visées.
        """
        topics = [
            f"{self.prefix}_consumption/{pdl}",
            *[f"{self.prefix}_consumption_last_{days}_day/{pdl}" for days in (7, 14, 30)],
            *[
                f"{self.prefix}_consumption_{period}_{tariff}/{pdl}"
                for period in ("yesterday", "this_week", "this_month", "this_year")
                for tariff in ("hp", "hc")
            ],
            f"{self.prefix}_max_power/{pdl}",
            f"{self.prefix}_cost/{pdl}",
            *[f"{self.prefix}_cost_{tariff}/{pdl}" for tariff in ("hp", "hc")],
        ]
        for topic in topics:
            for kind in ("config", "state", "attributes"):
                await client.publish(f"{self.discovery_prefix}/sensor/{topic}/{kind}", payload=b"", retain=True)
            if self.discovery_prefix != "homeassistant":
                await client.publish(f"homeassistant/sensor/{topic}/config", payload=b"", retain=True)
        # Capteur binaire de dépassement de la puissance souscrite (cf. _publish_binary_sensor)
        await client.publish(
            f"{self.discovery_prefix}/binary_sensor/{self.prefix}/linky_{pdl}_max_power_over/config",
            payload=b"",
            retain=True,
        )
        await client.publish(
            f"{self.discovery_prefix}/binary_sensor/{self.prefix}_max_power_over/{pdl}/state",
            payload=b"",
            retain=True,
        )
        logger.info(f"[HA-MQTT] PDL {pdl} sans consommation : {len(topics) + 1} entités de consommation retirées")
        return len(topics) + 1

    async def _publish_sensor_old_format(
        self,
        client: aiomqtt.Client,
        topic: str,
        name: str,
        unique_id: str,
        device: dict[str, Any],
        state: Any,
        attributes: dict[str, Any] | None = None,
        unit: str | None = None,
        device_class: str | None = None,
        state_class: str | None = None,
        icon: str | None = None,
    ) -> None:
        """Publish a sensor via MQTT Discovery using old MyElectricalData format

        Original format from MyElectricalData:
        - Discovery config: {discovery_prefix}/sensor/{topic}/config
        - State topic: {discovery_prefix}/sensor/{topic}/state
        - Attributes topic: {discovery_prefix}/sensor/{topic}/attributes

        Args:
            client: MQTT client
            topic: Topic path (e.g., "myelectricaldata_rte/tempo_today")
            name: Display name for the entity
            unique_id: Unique ID for the entity (e.g., "myelectricaldata_tempo_today")
            device: Device info dict
            state: Current state value
            attributes: Additional attributes (optional)
            unit: Unit of measurement (optional)
            device_class: HA device class (optional)
            state_class: HA state class (optional)
            icon: MDI icon (optional)
        """
        # Base paths
        config_topic = f"{self.discovery_prefix}/sensor/{topic}/config"
        state_topic = f"{self.discovery_prefix}/sensor/{topic}/state"
        attributes_topic = f"{self.discovery_prefix}/sensor/{topic}/attributes"

        # Build discovery config
        discovery_config: dict[str, Any] = {
            "name": name,
            "uniq_id": unique_id,
            # entity_id suggéré à la première découverte (sinon HA le dérive du nom de l'appareil,
            # ex. sensor.linky_<pdl>_consumption) ; sans effet sur une entité déjà enregistrée.
            # default_entity_id pour HA >= 2025.10, object_id pour les versions antérieures
            # (déprécié puis retiré en 2026.4, ignoré sans avertissement quand les deux sont présents)
            "default_entity_id": f"sensor.{unique_id}",
            "object_id": unique_id,
            "stat_t": state_topic,
            "json_attr_t": attributes_topic,
            "device": device,
        }

        if unit:
            discovery_config["unit_of_meas"] = unit
        if device_class:
            discovery_config["dev_cla"] = device_class
        if state_class:
            discovery_config["stat_cla"] = state_class
        if icon:
            discovery_config["ic"] = icon

        # Publish discovery config (retained)
        await client.publish(
            config_topic,
            payload=json.dumps(discovery_config),
            retain=True,
        )

        # Préfixe personnalisé : vider la copie que les versions précédentes retenaient sous
        # "homeassistant/" (message vide retenu = suppression). Ne jamais le faire avec le préfixe
        # par défaut, ce serait la config qu'on vient de publier.
        if self.discovery_prefix != "homeassistant":
            await client.publish(f"homeassistant/sensor/{topic}/config", payload=b"", retain=True)

        # Publish state (retained) - simple value, not JSON
        state_str = str(state) if state is not None else ""
        await client.publish(
            state_topic,
            payload=state_str,
            retain=True,
        )

        # Publish attributes (retained) - JSON object
        if attributes:
            await client.publish(
                attributes_topic,
                payload=json.dumps(attributes),
                retain=True,
            )

    # Keep the old method for compatibility but marked as deprecated
    async def _publish_sensor(
        self,
        client: aiomqtt.Client,
        unique_id: str,
        name: str,
        state_topic: str,
        state: Any,
        attributes: dict[str, Any],
        device: dict[str, Any],
        unit: str | None = None,
        device_class: str | None = None,
        state_class: str | None = None,
        icon: str | None = None,
        entity_category: str | None = None,
    ) -> None:
        """Publish a sensor via MQTT Discovery (legacy method, use _publish_sensor_old_format)"""
        # Build discovery config
        discovery_config: dict[str, Any] = {
            "unique_id": unique_id,
            "name": name,
            "state_topic": state_topic,
            "value_template": "{{ value_json.state }}",
            "json_attributes_topic": state_topic,
            "device": device,
        }

        if unit:
            discovery_config["unit_of_measurement"] = unit
        if device_class:
            discovery_config["device_class"] = device_class
        if state_class:
            discovery_config["state_class"] = state_class
        if icon:
            discovery_config["icon"] = icon
        if entity_category:
            discovery_config["entity_category"] = entity_category

        # Build state payload
        state_payload = {
            "state": state,
            **attributes,
        }

        # Publish discovery config (retained)
        object_id = unique_id.replace(f"{self.prefix}_", "", 1) if unique_id.startswith(f"{self.prefix}_") else unique_id
        await client.publish(
            f"{self.discovery_prefix}/sensor/{self.prefix}/{object_id}/config",
            payload=json.dumps(discovery_config),
            retain=True,
        )

        # Publish state (retained)
        await client.publish(
            state_topic,
            payload=json.dumps(state_payload),
            retain=True,
        )

    async def _publish_binary_sensor(
        self,
        client: aiomqtt.Client,
        unique_id: str,
        name: str,
        state_topic: str,
        is_on: bool,
        attributes: dict[str, Any],
        device: dict[str, Any],
        device_class: str | None = None,
        icon: str | None = None,
    ) -> None:
        """Publish a binary sensor via MQTT Discovery

        Args:
            client: MQTT client
            unique_id: Unique ID for the entity
            name: Display name
            state_topic: Topic for state updates
            is_on: Whether the binary sensor is on
            attributes: Additional attributes
            device: Device info dict
            device_class: HA device class (optional)
            icon: MDI icon (optional)
        """
        discovery_config: dict[str, Any] = {
            "unique_id": unique_id,
            "name": name,
            "state_topic": state_topic,
            "value_template": "{{ value_json.state }}",
            "payload_on": "ON",
            "payload_off": "OFF",
            "json_attributes_topic": state_topic,
            "device": device,
        }

        if device_class:
            discovery_config["device_class"] = device_class
        if icon:
            discovery_config["icon"] = icon

        state_payload = {
            "state": "ON" if is_on else "OFF",
            **attributes,
        }

        # Format: homeassistant/binary_sensor/{node_id}/{object_id}/config
        object_id = unique_id.replace(f"{self.prefix}_", "", 1) if unique_id.startswith(f"{self.prefix}_") else unique_id
        await client.publish(
            f"{self.discovery_prefix}/binary_sensor/{self.prefix}/{object_id}/config",
            payload=json.dumps(discovery_config),
            retain=True,
        )

        await client.publish(
            state_topic,
            payload=json.dumps(state_payload),
            retain=True,
        )

    # =========================================================================
    # CONSUMPTION/PRODUCTION STATISTICS
    # =========================================================================

    async def _export_consumption_stats(
        self,
        client: aiomqtt.Client,
        stats: Any,
        pdl: str,
        include_main: bool = True,
    ) -> int:
        """Export consumption statistics for a PDL via MQTT Discovery (old format)

        Creates entities under Linky {pdl} device:
        - sensor.myelectricaldata_linky_{pdl}_consumption (daily value with history in attributes)
        - sensor.myelectricaldata_linky_{pdl}_consumption_last7day (last 7 days total)
        - sensor.myelectricaldata_linky_{pdl}_consumption_last14day (last 14 days total)
        - sensor.myelectricaldata_linky_{pdl}_consumption_last30day (last 30 days total)

        include_main=False : agrégats seuls, le capteur principal étant publié par
        _export_linky_card_stats (même topic et même unique_id).
        """
        today = date.today()
        yesterday = today - timedelta(days=1)
        count = 0
        device = self._get_device_linky(pdl)

        if include_main:
            # Get yesterday's consumption (most recent complete day)
            yesterday_wh = await stats.get_day_total(pdl, yesterday, "consumption")
            yesterday_kwh = round(yesterday_wh / 1000, 2)

            # Get last N days history for attributes
            history = {}
            for i in range(1, 32):  # Last 31 days
                day = today - timedelta(days=i)
                day_wh = await stats.get_day_total(pdl, day, "consumption")
                history[day.isoformat()] = round(day_wh / 1000, 2)

            # Main consumption sensor with history in attributes
            await self._publish_sensor_old_format(
                client,
                topic=f"{self.prefix}_consumption/{pdl}",
                name=self._entity_name("consumption"),
                unique_id=f"{self.prefix}_linky_{pdl}_consumption",
                device=device,
                state=yesterday_kwh,
                attributes={
                    "pdl": pdl,
                    "date": yesterday.isoformat(),
                    "value_wh": yesterday_wh,
                    "history": history,
                    "last_updated": datetime.now().isoformat(),
                },
                unit="kWh",
                device_class="energy",
                state_class="total",
                icon="mdi:lightning-bolt",
            )
            count += 1

        # Last N days aggregates
        for days_count in [7, 14, 30]:
            total_kwh = 0.0
            for i in range(1, days_count + 1):
                day = today - timedelta(days=i)
                day_wh = await stats.get_day_total(pdl, day, "consumption")
                total_kwh += day_wh / 1000

            await self._publish_sensor_old_format(
                client,
                topic=f"{self.prefix}_consumption_last_{days_count}_day/{pdl}",
                name=self._entity_name("consumption_last", days=days_count),
                unique_id=f"{self.prefix}_linky_{pdl}_consumption_last{days_count}day",
                device=device,
                state=round(total_kwh, 2),
                attributes={
                    "pdl": pdl,
                    "days": days_count,
                    "start_date": (today - timedelta(days=days_count)).isoformat(),
                    "end_date": yesterday.isoformat(),
                },
                unit="kWh",
                device_class="energy",
                state_class="total",
                icon="mdi:chart-line",
            )
            count += 1

        logger.debug(f"[HA-MQTT] Exported consumption stats for {pdl}: {count} sensors")
        return count

    async def _export_hp_hc_sensors(
        self,
        client: aiomqtt.Client,
        db: AsyncSession,
        pdl: str,
    ) -> int:
        """Publie les 8 capteurs HP/HC d'un PDL via MQTT Discovery

        sensor.myelectricaldata_linky_{pdl}_consumption_{yesterday,this_week,this_month,this_year}_{hp,hc}
        Rien pour un contrat BASE ou sans donnée détaillée (cf. BaseExporter._get_hp_hc_summary).
        """
        hp_hc = await self._get_hp_hc_summary(db, pdl, date.today())
        if not hp_hc:
            return 0

        device = self._get_device_linky(pdl)
        for key, value_kwh in hp_hc.items():
            sensor_key = key.removesuffix("_kwh")
            await self._publish_sensor_old_format(
                client,
                topic=f"{self.prefix}_consumption_{sensor_key}/{pdl}",
                name=self._entity_name(
                    "consumption_period",
                    period=self._entity_word(sensor_key.rsplit("_", 1)[0]),
                    tariff=self._entity_word(sensor_key.rsplit("_", 1)[1]),
                ),
                unique_id=f"{self.prefix}_linky_{pdl}_consumption_{sensor_key}",
                device=device,
                state=value_kwh,
                attributes={"pdl": pdl, "last_updated": datetime.now().isoformat()},
                unit="kWh",
                device_class="energy",
                state_class="total",
                icon="mdi:weather-night" if sensor_key.endswith("_hc") else "mdi:white-balance-sunny",
            )
        return len(hp_hc)

    async def _export_production_stats(
        self,
        client: aiomqtt.Client,
        stats: Any,
        pdl: str,
        include_main: bool = True,
    ) -> int:
        """Export production statistics for a PDL via MQTT Discovery (old format)

        Creates entities under Linky {pdl} device:
        - sensor.myelectricaldata_linky_{pdl}_production (daily value with history in attributes)
        - sensor.myelectricaldata_linky_{pdl}_production_last7day (last 7 days total)
        - sensor.myelectricaldata_linky_{pdl}_production_last14day (last 14 days total)
        - sensor.myelectricaldata_linky_{pdl}_production_last30day (last 30 days total)

        include_main=False : agrégats seuls, le capteur principal étant publié par
        _export_linky_card_stats (même topic et même unique_id).
        """
        today = date.today()
        yesterday = today - timedelta(days=1)
        count = 0
        device = self._get_device_linky(pdl)

        # Check if PDL has production data
        from ...models.pdl import PDL
        result = await stats.db.execute(
            select(PDL.has_production).where(PDL.usage_point_id == pdl)
        )
        has_production = result.scalar_one_or_none()

        if not has_production:
            logger.debug(f"[HA-MQTT] PDL {pdl} has no production, skipping")
            return 0

        if include_main:
            # Get yesterday's production (most recent complete day)
            yesterday_wh = await stats.get_day_total(pdl, yesterday, "production")
            yesterday_kwh = round(yesterday_wh / 1000, 2)

            # Get last N days history for attributes
            history = {}
            for i in range(1, 32):  # Last 31 days
                day = today - timedelta(days=i)
                day_wh = await stats.get_day_total(pdl, day, "production")
                history[day.isoformat()] = round(day_wh / 1000, 2)

            # Main production sensor with history in attributes
            await self._publish_sensor_old_format(
                client,
                topic=f"{self.prefix}_production/{pdl}",
                name=self._entity_name("production"),
                unique_id=f"{self.prefix}_linky_{pdl}_production",
                device=device,
                state=yesterday_kwh,
                attributes={
                    "pdl": pdl,
                    "date": yesterday.isoformat(),
                    "value_wh": yesterday_wh,
                    "history": history,
                    "last_updated": datetime.now().isoformat(),
                },
                unit="kWh",
                device_class="energy",
                state_class="total",
                icon="mdi:solar-power",
            )
            count += 1

        # Last N days aggregates
        for days_count in [7, 14, 30]:
            total_kwh = 0.0
            for i in range(1, days_count + 1):
                day = today - timedelta(days=i)
                day_wh = await stats.get_day_total(pdl, day, "production")
                total_kwh += day_wh / 1000

            await self._publish_sensor_old_format(
                client,
                topic=f"{self.prefix}_production_last_{days_count}_day/{pdl}",
                name=self._entity_name("production_last", days=days_count),
                unique_id=f"{self.prefix}_linky_{pdl}_production_last{days_count}day",
                device=device,
                state=round(total_kwh, 2),
                attributes={
                    "pdl": pdl,
                    "days": days_count,
                    "start_date": (today - timedelta(days=days_count)).isoformat(),
                    "end_date": yesterday.isoformat(),
                },
                unit="kWh",
                device_class="energy",
                state_class="total",
                icon="mdi:solar-power-variant",
            )
            count += 1

        logger.debug(f"[HA-MQTT] Exported production stats for {pdl}: {count} sensors")
        return count

    # =========================================================================
    # CONTENT-CARD-LINKY EXPORT
    # =========================================================================

    @staticmethod
    def _same_day_last_year(day: date) -> date:
        """Même jour l'an dernier ; un 29 février devient le 28"""
        if day.month == 2 and day.day == 29:
            return date(day.year - 1, 2, 28)
        return day.replace(year=day.year - 1)

    @classmethod
    def _current_month_last_year_range(cls, today: date, yesterday: date) -> tuple[date, date]:
        """Même période du mois courant l'an dernier : du 1er au même jour que `yesterday`.

        `yesterday` est le dernier jour qui a des données, pas forcément `today - 1` :
        le miroir garde donc le même nombre de jours que la période courante. Le 1er du
        mois (aucun jour écoulé), les deux plages sont inversées et valent 0 (#244).
        """
        return date(today.year - 1, today.month, 1), cls._same_day_last_year(yesterday)

    @staticmethod
    def _previous_week_range(today: date, yesterday: date) -> tuple[date, date]:
        """Mêmes jours de la semaine précédente : lundi-7 à `yesterday`-7.

        Compare la semaine en cours (lundi à `yesterday`) aux mêmes jours de la semaine
        d'avant, au lieu de la semaine précédente complète. Le lundi, les deux plages
        sont inversées et valent 0.
        """
        monday = today - timedelta(days=today.weekday())
        return monday - timedelta(days=7), yesterday - timedelta(days=7)

    @staticmethod
    def _previous_year_range(today: date) -> tuple[date, date]:
        """Année civile précédente complète : 1er janvier au 31 décembre de l'an dernier"""
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)

    @staticmethod
    def _previous_period_range(year_start: date) -> tuple[date, date]:
        """Période complète précédant celle qui commence à `year_start` (MED-38) : du même jour un an avant à la veille

        Au 1er janvier (aucune préférence), c'est l'année civile précédente, comme _previous_year_range.
        """
        return analysis_previous_window(year_start, year_start)[0], year_start - timedelta(days=1)

    @staticmethod
    def _safe_evolution(current: float, previous: float) -> float:
        """Calcule le pourcentage d'évolution, retourne 0 si previous est 0"""
        if previous == 0:
            return 0.0
        return round((current - previous) / previous * 100, 1)

    async def _export_linky_card_stats(
        self,
        client: aiomqtt.Client,
        stats: Any,
        db: AsyncSession,
        pdl: str,
        direction: str = "consumption",
    ) -> int:
        """Export un sensor compatible content-card-linky via MQTT Discovery

        Crée un sensor unique par PDL avec ~35 attributs :
        statistiques comparatives, historique journalier, HP/HC, coûts,
        puissance max, couleurs Tempo.

        Args:
            client: Client MQTT connecté
            stats: StatisticsService
            db: Session DB
            pdl: Numéro de PDL
            direction: 'consumption' ou 'production'

        Returns:
            Nombre de sensors publiés (1 si OK, 0 si erreur)
        """
        from ...models.pdl import PDL
        from ...models.tempo_day import TempoDay

        # Pour la production, vérifier que le PDL en a
        if direction == "production":
            result = await db.execute(
                select(PDL.has_production).where(PDL.usage_point_id == pdl)
            )
            has_production = result.scalar_one_or_none()
            if not has_production:
                logger.debug(f"[HA-MQTT] PDL {pdl} has no production, skipping linky-card")
                return 0

        # Les données Enedis sont disponibles au mieux à J-1
        # On requête jusqu'à hier, puis on identifie le dernier jour avec des données
        today = date.today()
        max_date = today - timedelta(days=1)  # J-1 au mieux

        # Configuration
        nb_days = self.config.get("linky_card_days", 31)

        # Récupérer les prix depuis l'offre sélectionnée du PDL
        from ...models.energy_provider import EnergyOffer
        offer_result = await db.execute(
            select(EnergyOffer)
            .join(PDL, PDL.selected_offer_id == EnergyOffer.id)
            .where(PDL.usage_point_id == pdl)
        )
        offer_row = offer_result.scalars().first()
        # Type de l'offre CHOISIE, avant le repli Tarif Bleu (qui suit l'option du PDL)
        chosen_offer_type = offer_row.offer_type if offer_row else None

        if not offer_row:
            # Fallback : chercher le Tarif Bleu correspondant au contrat du PDL
            pdl_info = await db.execute(
                select(PDL.pricing_option, PDL.subscribed_power)
                .where(PDL.usage_point_id == pdl)
            )
            pdl_row = pdl_info.first()
            if pdl_row and pdl_row.pricing_option:
                pricing_option = pdl_row.pricing_option
                power_kva = pdl_row.subscribed_power
                # Chercher une offre Tarif Bleu qui matche le type et la puissance
                fallback_result = await db.execute(tarif_bleu_fallback_query(pricing_option, power_kva))
                offer_row = fallback_result.scalars().first()

        # Tarif réglementé (MED-284) : grilles successives, chaque jour de la carte est au prix de la sienne
        grids = await load_regulated_grids(db, offer_row) if offer_row else []
        # Règle du fournisseur et jours de pointe, comme la page Euro (MED-311)
        offer_rule = await self._offer_rule(db, offer_row)
        # Offre saisonnière : prix du jour en consommation seule, la carte de production reste sans coût
        seasonal_prices = offer_row is not None and offer_row.offer_type == "SEASONAL" and direction == "consumption"
        oldest_date = today - timedelta(days=nb_days)
        peak_calendar = await self._peak_calendar(db, offer_row, offer_rule, oldest_date) if seasonal_prices else None

        def kwh_prices_of(day: date) -> tuple[float, float, float]:
            """Prix du kWh (unique, HC, HP) d'un jour, 0 si inconnu"""
            offer = grid_for_day(grids, day) or offer_row
            if not offer:
                # Fallback sur la config d'export
                return (
                    self.config.get("kwh_price", 0.0),
                    self.config.get("kwh_price_hc", 0.0),
                    self.config.get("kwh_price_hp", 0.0),
                )
            base = float(offer.base_price or 0)
            # Offre à prix unique : le même prix pour les heures creuses et pleines (week-end compris)
            if not has_periods(offer.offer_type) and base > 0:
                base = _day_price(offer, "base", day, rule=offer_rule) or base
                return base, base, base
            if _is_zen_flex(offer) or (offer.offer_type == "SEASONAL" and not seasonal_prices):
                # Zen Flex : prix par type de jour, non portés par la carte
                return base, float(offer.hc_price or 0), float(offer.hp_price or 0)
            if peak_calendar and peak_calendar.is_pending(day):
                return 0.0, 0.0, 0.0
            peak = peak_calendar is not None and peak_calendar.is_peak(day)
            hc, hp = (_day_price(offer, tag, day, rule=offer_rule, peak=peak) or 0.0 for tag in ("hc", "hp"))
            return base, hc, hp

        device = self._get_device_linky(pdl)

        # Récupérer les infos contrat (plages HC, puissance souscrite, week-end creux)
        tariff_info, offpeak_ranges, subscribed_power_kva = await self._get_pdl_contract_info(db, pdl)
        weekend_offpeak = tariff_info.weekend_offpeak
        full_days = tariff_info.full_offpeak_days

        # Tempo : l'offre n'a ni hc_price ni hp_price mais 6 prix (couleur × HC/HP). Chaque demi-heure
        # est comptée au prix de la couleur de son jour Tempo (6 h → 6 h), sinon les coûts restent à -1
        # Offre à prix unique sur des séries Tempo (issue #294) : ce prix pour toutes les périodes, cf. kwh_prices_of
        tempo_prices: dict[str, float] = {}
        tempo_grids = grids
        if (
            direction == "consumption"
            and tariff_info.family == "TEMPO"
            and (chosen_offer_type is None or has_periods(chosen_offer_type) or not any(kwh_prices_of(max_date)))
        ):
            prices = await self._get_pdl_prices(db, pdl)
            if all(prices.get(f"{c}_{p}") for c in ("blue", "white", "red") for p in ("hc", "hp")):
                tempo_prices = prices
                if offer_row and offer_row.offer_type == "TEMPO":
                    # Jour sans grille connue : prix de l'offre choisie, comme la page Euros, pas ceux de la veille
                    tempo_prices = _tempo_grid_prices(offer_row) or prices
                else:
                    # Aucune offre Tempo choisie : grilles successives du catalogue EDF
                    catalogue_offer = (await db.execute(edf_tempo_catalogue_query(subscribed_power_kva))).scalars().first()
                    tempo_grids = await load_regulated_grids(db, catalogue_offer) if catalogue_offer else []

        def tempo_prices_of(day: date) -> dict[str, float]:
            grid = grid_for_day(tempo_grids, day)
            return _tempo_grid_prices(grid) if grid else tempo_prices

        # =====================================================================
        # BATCH QUERIES (minimiser les allers-retours DB)
        # =====================================================================

        # 1. Totaux journaliers pour les N derniers jours (jusqu'à J-1 max)
        daily_totals = await stats.get_daily_totals_range(
            pdl, oldest_date, max_date, direction
        )

        # 2. Données détaillées 30min (pour HP/HC + puissance max)
        detailed_records = await stats.get_detailed_range(
            pdl, oldest_date, max_date, direction
        )

        # 3. Puissance maximale atteinte (PMA, VA) de chaque jour : la vraie PMA prime sur la courbe, dont
        # les valeurs sont des puissances MOYENNES sur 30 min (issue #285). Consommation seule
        max_power_history: dict[date, dict[str, Any]] = (
            await stats.get_max_power_history(pdl, oldest_date, max_date)
            if direction == "consumption"
            else {}
        )

        # 4. Couleurs Tempo pour les N derniers jours
        tempo_colors: dict[str, str] = {}
        result = await db.execute(
            select(TempoDay.id, TempoDay.color)
            # La veille du premier jour aussi : de 0 h à 6 h, c'est sa couleur qui compte
            .where(TempoDay.id >= (oldest_date - timedelta(days=1)).isoformat())
            .where(TempoDay.id <= max_date.isoformat())
        )
        for row in result.all():
            tempo_colors[row[0]] = row[1].value

        # Identifier le dernier jour avec des données disponibles
        if daily_totals:
            yesterday = max(daily_totals.keys())
        else:
            yesterday = max_date
        day_before = yesterday - timedelta(days=1)

        # =====================================================================
        # CALCUL HP/HC ET PUISSANCE MAX PAR JOUR (en mémoire)
        # =====================================================================

        # Grouper les données détaillées par jour
        detailed_by_day: dict[date, list[tuple[str | None, int, int | None]]] = defaultdict(list)
        seen_slots: set[tuple[date, str]] = set()
        for d, interval_start, value, step_minutes in detailed_records:
            # Un même créneau enregistré sous deux écritures ("08:00" et "08:00:00", relevés v5 puis
            # Data Connect 2026) n'est compté qu'une fois : sinon HC + HP valent le double du total
            if interval_start:
                slot = ":".join(part.zfill(2) for part in interval_start.split(":")[:2])
                if (d, slot) in seen_slots:
                    continue
                seen_slots.add((d, slot))
            detailed_by_day[d].append((interval_start, value, step_minutes))

        has_detailed = len(detailed_records) > 0
        # HP/HC seulement pour un contrat à heures creuses : des plages Enedis peuvent rester
        # en base après un passage en BASE (cf. routers/pdl.py)
        has_offpeak = tariff_info.family != "BASE" and (len(offpeak_ranges) > 0 or weekend_offpeak or bool(full_days))

        # Calculer HP/HC et max power pour chaque jour
        daily_hp: dict[date, int] = {}   # Wh
        daily_hc: dict[date, int] = {}   # Wh
        daily_mp: dict[date, float] = {}  # kW
        daily_mp_time: dict[date, str | None] = {}
        daily_mp_over: dict[date, bool] = {}
        # Tempo : coûts HC et HP du jour (EUR), absents si une couleur Tempo du jour manque
        daily_tempo_cost: dict[date, tuple[float, float]] = {}

        for day_date, intervals in detailed_by_day.items():
            # Jour absent du calendrier EJP : ni heures normales ni pointe, donc ni ventilation ni coût
            unknown_split = is_unknown_day(offpeak_ranges, day_date)
            hp_wh = 0
            hc_wh = 0
            # Pas déduit des horaires du jour, sur les seuls relevés qui ne déclarent pas le leur : repli
            # pour ceux-là (le matin à 30 min sans pas déclaré ne doit pas prendre le 10 min de l'après-midi)
            day_minutes = infer_interval_minutes(start for start, _, step in intervals if not step)
            max_power_kw = 0.0
            max_time: str | None = None
            cost_hc_eur = 0.0
            cost_hp_eur = 0.0
            tempo_known = bool(tempo_prices) and has_offpeak
            # La couleur suit la journée de 6 h à 6 h, la grille de prix le jour civil
            day_tempo_prices = tempo_prices_of(day_date) if tempo_known else {}

            for interval_start, value, step_minutes in intervals:
                # Les valeurs DETAILED sont en W (puissance moyenne sur le créneau) :
                # énergie = W × durée du créneau (30 min : W / 2, 15 min : W / 4, 10 min : W / 6).
                # Pas de CHAQUE relevé : un jour de bascule mélange 30 min et 10 min (MED-58)
                slot_minutes = step_minutes or day_minutes
                wh = slot_wh(value, slot_minutes)

                # HP/HC, au prorata des minutes si une plage HC commence ou finit dans le créneau
                fraction = (
                    offpeak_slot_fraction(day_date, interval_start, offpeak_ranges, weekend_offpeak, slot_minutes, full_days) or 0.0
                    if has_offpeak
                    else 0.0
                )
                hc_wh += wh * fraction
                hp_wh += wh * (1 - fraction)

                if tempo_known:
                    # Jour Tempo de 6 h à 6 h : avant 6 h, la couleur est celle de la veille
                    hour = int(interval_start[:2]) if interval_start and interval_start[:2].isdigit() else None
                    tempo_day = day_date - timedelta(days=1) if hour is not None and hour < 6 else day_date
                    color = tempo_colors.get(tempo_day.isoformat())
                    if hour is None or not color:
                        tempo_known = False
                    else:
                        cost_hc_eur += wh * fraction / 1000 * day_tempo_prices[f"{color.lower()}_hc"]
                        cost_hp_eur += wh * (1 - fraction) / 1000 * day_tempo_prices[f"{color.lower()}_hp"]

                # Puissance max (W → kW)
                power_kw = value / 1000
                if power_kw > max_power_kw:
                    max_power_kw = power_kw
                    max_time = interval_start

            if not unknown_split:
                daily_hp[day_date] = int(hp_wh)
                daily_hc[day_date] = int(hc_wh)
            if tempo_known:
                daily_tempo_cost[day_date] = (cost_hc_eur, cost_hp_eur)
            # Repli sur la courbe : un jour avec PMA est écrasé juste après
            daily_mp[day_date] = round(max_power_kw, 2)
            daily_mp_time[day_date] = _hhmm(max_time)
            daily_mp_over[day_date] = (
                max_power_kw > subscribed_power_kva
                if subscribed_power_kva
                else False
            )

        # PMA relevée (VA → kVA) : prioritaire, y compris pour un PDL sans courbe souscrite (#211)
        for day_date, reading in max_power_history.items():
            daily_mp[day_date] = round(float(reading["kva"]), 2)
            daily_mp_time[day_date] = _hhmm(reading.get("time"))
            # Comparaison en VA : "kva" est déjà arrondi (6 001 VA -> 6.0) et masquerait un petit dépassement
            daily_mp_over[day_date] = (
                int(reading["va"]) > subscribed_power_kva * 1000 if subscribed_power_kva else False
            )

        # =====================================================================
        # ATTRIBUTS "HIER" (= dernier jour avec des données)
        # =====================================================================

        yesterday_wh = daily_totals.get(yesterday, 0)
        yesterday_kwh = round(yesterday_wh / 1000, 2)
        day2_wh = daily_totals.get(day_before, 0)
        day2_kwh = round(day2_wh / 1000, 2)
        yesterday_evolution = self._safe_evolution(yesterday_kwh, day2_kwh)

        # HP/HC d'hier
        if has_detailed and has_offpeak and yesterday in daily_hp:
            yesterday_hp_kwh = round(daily_hp[yesterday] / 1000, 2)
            yesterday_hc_kwh = round(daily_hc[yesterday] / 1000, 2)
        else:
            yesterday_hp_kwh = -1
            yesterday_hc_kwh = -1

        # Coût journalier (HC*prix_HC + HP*prix_HP si dispo, sinon total*prix_base)
        kwh_price, kwh_price_hc, kwh_price_hp = kwh_prices_of(yesterday)
        if yesterday in daily_tempo_cost:
            daily_cost = round(sum(daily_tempo_cost[yesterday]), 2)
        elif yesterday_hc_kwh != -1 and yesterday_hp_kwh != -1 and (kwh_price_hc > 0 or kwh_price_hp > 0):
            daily_cost = round(yesterday_hc_kwh * kwh_price_hc + yesterday_hp_kwh * kwh_price_hp, 2)
        elif kwh_price > 0:
            daily_cost = round(yesterday_kwh * kwh_price, 2)
        else:
            daily_cost = 0

        # =====================================================================
        # ATTRIBUTS "SEMAINE"
        # =====================================================================

        # Semaine courante : lundi → hier
        monday = today - timedelta(days=today.weekday())
        current_week_wh = await stats.get_date_range_total(
            pdl, monday, yesterday, direction
        )
        current_week_kwh = round(current_week_wh / 1000, 2)

        # Semaine dernière : lundi-1 → dimanche-1
        prev_monday = monday - timedelta(days=7)
        prev_sunday = monday - timedelta(days=1)
        last_week_wh = await stats.get_date_range_total(
            pdl, prev_monday, prev_sunday, direction
        )
        last_week_kwh = round(last_week_wh / 1000, 2)

        # Évolution : mêmes jours de la semaine précédente (lundi-7 → hier-7), pas la
        # semaine complète, sinon un mardi (données jusqu'au lundi) compare 1 jour à 7 (#244)
        same_days_start, same_days_end = self._previous_week_range(today, yesterday)
        last_week_same_days_wh = await stats.get_date_range_total(
            pdl, same_days_start, same_days_end, direction
        )
        last_week_same_days_kwh = round(last_week_same_days_wh / 1000, 2)

        current_week_evolution = self._safe_evolution(current_week_kwh, last_week_same_days_kwh)

        # =====================================================================
        # ATTRIBUTS "MOIS COURANT"
        # =====================================================================

        first_of_month = date(today.year, today.month, 1)
        current_month_wh = await stats.get_date_range_total(
            pdl, first_of_month, yesterday, direction
        )
        current_month_kwh = round(current_month_wh / 1000, 2)

        # Même période A-1 : du 1er au même jour que hier, pas le mois entier (#244)
        month_ly_start, month_ly_end = self._current_month_last_year_range(today, yesterday)
        current_month_ly_wh = await stats.get_date_range_total(
            pdl, month_ly_start, month_ly_end, direction
        )
        current_month_ly_kwh = round(current_month_ly_wh / 1000, 2)

        current_month_evolution = self._safe_evolution(
            current_month_kwh, current_month_ly_kwh
        )

        # =====================================================================
        # ATTRIBUTS "MOIS PRECEDENT"
        # =====================================================================

        if today.month == 1:
            prev_month, prev_month_year = 12, today.year - 1
        else:
            prev_month, prev_month_year = today.month - 1, today.year

        last_month_wh = await stats.get_month_total(
            pdl, prev_month_year, prev_month, direction
        )
        last_month_kwh = round(last_month_wh / 1000, 2)

        last_month_ly_wh = await stats.get_month_total(
            pdl, prev_month_year - 1, prev_month, direction
        )
        last_month_ly_kwh = round(last_month_ly_wh / 1000, 2)

        monthly_evolution = self._safe_evolution(last_month_kwh, last_month_ly_kwh)

        # =====================================================================
        # ATTRIBUTS "ANNEE"
        # =====================================================================

        # « Année » = période d'analyse enregistrée dans l'interface (MED-38) : année civile sans préférence,
        # sinon du dernier jour de référence (1er septembre, date personnalisée…) jusqu'à hier
        first_of_year, _ = analysis_year_window(await load_analysis_period(db, pdl), today)
        current_year_wh = await stats.get_date_range_total(
            pdl, first_of_year, yesterday, direction
        )
        current_year_kwh = round(current_year_wh / 1000, 2)

        # Même période A-1
        first_of_year_ly, yesterday_ly = analysis_previous_window(first_of_year, yesterday)
        current_year_ly_wh = await stats.get_date_range_total(
            pdl, first_of_year_ly, yesterday_ly, direction
        )
        current_year_ly_kwh = round(current_year_ly_wh / 1000, 2)

        yearly_evolution = self._safe_evolution(current_year_kwh, current_year_ly_kwh)

        # Période précédente complète (année civile A-1 sans préférence) : un an avant le début, jusqu'à la veille
        last_year_start, last_year_end = self._previous_period_range(first_of_year)
        last_year_wh = await stats.get_date_range_total(
            pdl, last_year_start, last_year_end, direction
        )
        last_year_kwh = round(last_year_wh / 1000, 2)

        # =====================================================================
        # PEAK/OFFPEAK PERCENT (année courante)
        # =====================================================================

        # Un jour absent du calendrier EJP : part non disponible, un pourcentage partiel passerait pour complet
        year_days = (first_of_year + timedelta(days=n) for n in range((yesterday - first_of_year).days + 1))
        if has_detailed and has_offpeak and not any(is_unknown_day(offpeak_ranges, day) for day in year_days):
            hp_year_wh, hc_year_wh = await stats.get_hp_hc_year_total(
                pdl, today.year, offpeak_ranges, direction, weekend_offpeak, full_days,
                start_date=first_of_year, end_date=yesterday,
            )
            total_year_hp_hc = hp_year_wh + hc_year_wh
            peak_offpeak_percent = (
                round(hp_year_wh / total_year_hp_hc * 100, 1)
                if total_year_hp_hc > 0
                else 0
            )
        else:
            peak_offpeak_percent = -1

        # =====================================================================
        # HISTORIQUE JOURNALIER (daily, dailyweek, dailyweek_*)
        # =====================================================================

        # Construire les listes pour les N derniers jours
        # daily : array, oldest first, -1 si manquant
        # dailyweek* : comma-separated, newest first, -1 si manquant
        daily_array = []  # oldest first
        dates_newest_first = []  # pour dailyweek*
        costs_newest = []
        hc_newest = []
        hp_newest = []
        cost_hc_newest = []
        cost_hp_newest = []
        mp_newest = []
        mp_over_newest = []
        mp_time_newest = []
        tempo_newest = []

        # Boucler du plus ancien au dernier jour avec données (yesterday)
        # pour ne pas inclure de jours sans données en fin de liste
        history_start = yesterday - timedelta(days=nb_days - 1)
        current_day = history_start
        while current_day <= yesterday:
            day = current_day
            current_day += timedelta(days=1)
            day_wh = daily_totals.get(day)
            kwh_price, kwh_price_hc, kwh_price_hp = kwh_prices_of(day)

            if day_wh is not None:
                day_kwh = round(day_wh / 1000, 2)
                daily_array.append(day_kwh)
            else:
                day_kwh = -1
                daily_array.append(-1)

            # Les listes newest-first sont construites en ajoutant au début
            dates_newest_first.append(f"{day.isoformat()}T00:00:00")

            # HP/HC par jour
            if has_detailed and has_offpeak and day in daily_hp:
                hp_kwh = round(daily_hp[day] / 1000, 2)
                hc_kwh = round(daily_hc[day] / 1000, 2)
                hc_newest.append(str(hc_kwh))
                hp_newest.append(str(hp_kwh))
                # Coûts HP/HC (-1 : prix inconnu)
                cost_hc: float | None = None
                cost_hp: float | None = None
                day_cost: float | None = None
                if day in daily_tempo_cost:
                    # Tempo : prix de la couleur de chaque demi-heure
                    cost_hc, cost_hp = daily_tempo_cost[day]
                    day_cost = cost_hc + cost_hp
                else:
                    if kwh_price_hc > 0:
                        cost_hc = hc_kwh * kwh_price_hc
                    if kwh_price_hp > 0:
                        cost_hp = hp_kwh * kwh_price_hp
                    # Coût total du jour (HC*prix_HC + HP*prix_HP)
                    if kwh_price_hc > 0 or kwh_price_hp > 0:
                        day_cost = hc_kwh * kwh_price_hc + hp_kwh * kwh_price_hp
                    elif kwh_price > 0:
                        day_cost = day_kwh * kwh_price
                for target, value in ((cost_hc_newest, cost_hc), (cost_hp_newest, cost_hp), (costs_newest, day_cost)):
                    target.append(str(round(value, 2)) if value is not None else "-1")
            else:
                hc_newest.append("-1")
                hp_newest.append("-1")
                cost_hc_newest.append("-1")
                cost_hp_newest.append("-1")
                # Coût total avec prix base (fallback sans données détaillées)
                if day_kwh != -1 and kwh_price > 0:
                    costs_newest.append(str(round(day_kwh * kwh_price, 2)))
                else:
                    costs_newest.append("-1")

            # Puissance max
            if day in daily_mp:
                mp_newest.append(str(daily_mp[day]))
                mp_over_newest.append(str(daily_mp_over[day]).lower())
                if daily_mp_time[day]:
                    mp_time_newest.append(
                        f"{day.isoformat()}T{daily_mp_time[day]}:00"
                    )
                else:
                    mp_time_newest.append("-1")
            else:
                mp_newest.append("-1")
                mp_over_newest.append("-1")
                mp_time_newest.append("-1")

            # Couleur Tempo
            tempo_color = tempo_colors.get(day.isoformat(), None)
            tempo_newest.append(tempo_color if tempo_color else "-1")

        # Inverser les listes newest-first (on a construit oldest-first)
        dates_newest_first.reverse()
        costs_newest.reverse()
        hc_newest.reverse()
        hp_newest.reverse()
        cost_hc_newest.reverse()
        cost_hp_newest.reverse()
        mp_newest.reverse()
        mp_over_newest.reverse()
        mp_time_newest.reverse()
        tempo_newest.reverse()

        # =====================================================================
        # CONSTRUCTION DES ATTRIBUTS
        # =====================================================================

        type_compteur = "consommation" if direction == "consumption" else "production"

        linky_attributes: dict[str, Any] = {
            # Meta
            "typeCompteur": type_compteur,
            "serviceEnedis": "myElectricalData",
            "unit_of_measurement": "kWh",
            "friendly_name": f"Linky {pdl}",
            # Hier
            "yesterday": yesterday_kwh,
            "day_2": day2_kwh,
            "yesterday_evolution": yesterday_evolution,
            "yesterday_HC": yesterday_hc_kwh,
            "yesterday_HP": yesterday_hp_kwh,
            "daily_cost": daily_cost,
            # Semaine
            "current_week": current_week_kwh,
            "last_week": last_week_kwh,
            "current_week_evolution": current_week_evolution,
            # Mois courant
            "current_month": current_month_kwh,
            "current_month_last_year": current_month_ly_kwh,
            "current_month_evolution": current_month_evolution,
            # Mois précédent
            "last_month": last_month_kwh,
            "last_month_last_year": last_month_ly_kwh,
            "monthly_evolution": monthly_evolution,
            # Année
            "current_year": current_year_kwh,
            "current_year_last_year": current_year_ly_kwh,
            "yearly_evolution": yearly_evolution,
            "last_year": last_year_kwh,
            # HP/HC
            "peak_offpeak_percent": peak_offpeak_percent,
            # Historique journalier (newest-first, comme dailyweek)
            "daily": list(reversed(daily_array)),
            "dailyweek": ",".join(dates_newest_first),
            "dailyweek_cost": ",".join(costs_newest),
            "dailyweek_costHC": ",".join(cost_hc_newest),
            "dailyweek_costHP": ",".join(cost_hp_newest),
            "dailyweek_HC": ",".join(hc_newest),
            "dailyweek_HP": ",".join(hp_newest),
            "dailyweek_MP": ",".join(mp_newest),
            "dailyweek_MP_over": ",".join(mp_over_newest),
            "dailyweek_MP_time": ",".join(mp_time_newest),
            "dailyweek_Tempo": ",".join(tempo_newest),
            # Erreur / version
            "errorLastCall": "",
            "versionUpdateAvailable": False,
            "versionGit": "",
        }

        # =====================================================================
        # PUBLICATION MQTT
        # =====================================================================

        topic_dir = "consumption" if direction == "consumption" else "production"
        await self._publish_sensor_old_format(
            client,
            topic=f"{self.prefix}_{topic_dir}/{pdl}",
            name=self._entity_name(topic_dir),
            unique_id=f"{self.prefix}_linky_{pdl}_{topic_dir}",
            device=device,
            state=yesterday_kwh,
            attributes=linky_attributes,
            unit="kWh",
            device_class="energy",
            state_class="total",
            icon="mdi:lightning-bolt" if direction == "consumption" else "mdi:solar-power",
        )

        logger.info(
            f"[HA-MQTT] Exported linky-card {direction} for {pdl}: "
            f"yesterday={yesterday_kwh}kWh, {nb_days} days history, tarif={tariff_info.family}, "
            f"plages HC={len(offpeak_ranges)}, courbe 30 min={'oui' if has_detailed else 'non'}"
        )
        return 1

    # =========================================================================
    # MAX POWER / COST (capteurs MQTT Discovery)
    # =========================================================================

    async def _export_max_power_sensor(
        self,
        client: aiomqtt.Client,
        stats: Any,
        db: AsyncSession,
        pdl: str,
    ) -> int:
        """Publie les capteurs de puissance maximale d'un PDL via MQTT Discovery."""
        today = date.today()
        yesterday = today - timedelta(days=1)
        device = self._get_device_linky(pdl)

        # Puissance saisie par l'utilisateur, sinon celle d'Enedis (ContractData), sinon celle du PDL
        _, _, subscribed_power_kva = await self._get_pdl_contract_info(db, pdl)

        history_start = today - timedelta(days=31)
        mp_history = await stats.get_max_power_history(pdl, history_start, yesterday)

        latest_date = yesterday if yesterday in mp_history else (max(mp_history.keys()) if mp_history else None)

        if not latest_date:
            logger.debug(f"[HA-MQTT] Pas de données de puissance max pour PDL {pdl}")
            return 0

        va = mp_history[latest_date]["va"]
        kva = mp_history[latest_date]["kva"]
        event_time = mp_history[latest_date]["time"]

        is_over = (kva > subscribed_power_kva) if subscribed_power_kva else False
        ratio_percent = round((kva / subscribed_power_kva) * 100, 1) if subscribed_power_kva else None

        history_va = {d.isoformat(): data["va"] for d, data in sorted(mp_history.items())}
        history_kva = {d.isoformat(): data["kva"] for d, data in sorted(mp_history.items())}

        count = 0

        # Capteur principal : puissance max (VA)
        await self._publish_sensor_old_format(
            client,
            topic=f"{self.prefix}_max_power/{pdl}",
            name=self._entity_name("max_power"),
            unique_id=f"{self.prefix}_linky_{pdl}_max_power",
            device=device,
            state=va,
            attributes={
                "pdl": pdl,
                "date": latest_date.isoformat(),
                "event_time": event_time,
                "value_va": va,
                "value_kva": kva,
                "subscribed_power_kva": subscribed_power_kva,
                "is_over_subscribed": is_over,
                "load_ratio_percent": ratio_percent,
                "history_va": history_va,
                "history_kva": history_kva,
                "last_updated": datetime.now().isoformat(),
            },
            unit="VA",
            device_class="apparent_power",
            state_class="measurement",
            icon="mdi:gauge",
        )
        count += 1

        # Capteur binaire : dépassement puissance souscrite
        if subscribed_power_kva:
            await self._publish_binary_sensor(
                client,
                unique_id=f"{self.prefix}_linky_{pdl}_max_power_over",
                name=self._entity_name("max_power_over"),
                state_topic=f"{self.discovery_prefix}/binary_sensor/{self.prefix}_max_power_over/{pdl}/state",
                is_on=is_over,
                attributes={
                    "pdl": pdl,
                    "date": latest_date.isoformat(),
                    "value_kva": kva,
                    "value_va": va,
                    "subscribed_power_kva": subscribed_power_kva,
                    "load_ratio_percent": ratio_percent,
                    "last_updated": datetime.now().isoformat(),
                    "icon": "mdi:flash-alert" if is_over else "mdi:flash-outline",
                },
                device=device,
                device_class="problem",
                icon="mdi:flash-alert" if is_over else "mdi:flash-outline",
            )
            count += 1

        return count

    async def _offer_rule(self, db: AsyncSession, offer: Any) -> OfferRule | None:
        """Règle de l'offre chez son fournisseur (offer_rules) ; aucune requête pour un type d'offre qui n'en a pas"""
        from ...models.energy_provider import EnergyProvider

        if offer is None or not needs_provider(offer.offer_type, offer.name):
            return None
        provider_name = (
            await db.execute(select(EnergyProvider.name).where(EnergyProvider.id == offer.provider_id))
        ).scalar_one_or_none()
        return offer_rule_of(offer.offer_type, offer.name, provider_name)

    async def _has_mobile_peak(self, db: AsyncSession, pdl: str) -> bool:
        """L'offre choisie pour ce PDL a-t-elle l'option Pointe Mobile ?"""
        from ...models.energy_provider import EnergyOffer
        from ...models.pdl import PDL

        offer = (
            await db.execute(
                select(EnergyOffer)
                .join(PDL, PDL.selected_offer_id == EnergyOffer.id)
                .where(PDL.usage_point_id == pdl, EnergyOffer.peak_day_price > 0)
            )
        ).scalars().first()
        return offer is not None and has_mobile_peak(await self._offer_rule(db, offer), offer.peak_day_price)

    async def _peak_calendar(
        self, db: AsyncSession, offer: Any, rule: OfferRule | None, first_day: date
    ) -> PeakCalendar | None:
        """Jours de pointe depuis la saison de `first_day`, None pour une offre sans Pointe Mobile"""
        from ...models.tempo_day import TempoDay

        if not has_mobile_peak(rule, getattr(offer, "peak_day_price", None)):
            return None
        # Par identifiant (AAAA-MM-JJ) : TempoDay.date n'a pas le même fuseau sur la passerelle et dans le client
        rows = await db.execute(
            select(TempoDay.id, TempoDay.color).where(TempoDay.id >= peak_season_start(first_day).isoformat())
        )
        return PeakCalendar({date.fromisoformat(day): color.value for day, color in rows.all()})

    async def _get_pdl_prices(self, db: AsyncSession, pdl: str, day: date | None = None) -> dict[str, float]:
        """Récupère les tarifs (en EUR/kWh) d'un PDL pour un jour (hier par défaut) selon le contrat et l'offre

        Hors Tempo, le prix suit les règles des statistiques long terme (_day_price) : saison de l'offre
        SEASONAL, prix week-end, jour Éco / Sobriété de Zen Flex. Une offre au tarif réglementé prend la
        grille en vigueur ce jour-là (MED-284), à défaut l'offre choisie. Une offre à prix unique donne ce prix à
        toutes les séries du PDL (hc / hp, six couleurs) quand l'option garde sa ventilation (issue #294). {} si l'offre
        choisie (Zen Flex, Pointe Mobile) n'a pas de prix pour ce jour, calendrier absent : un prix de repli serait faux.
        De même pour un PDL en EJP dont le jour est inconnu, ou sans offre EJP chiffrée ni prix saisis.
        """
        from ...models.energy_provider import EnergyOffer
        from ...models.pdl import PDL

        day = day or date.today() - timedelta(days=1)
        profile, ranges, subscribed_power_kva = await self._get_pdl_contract_info(db, pdl)
        if is_unknown_day(ranges, day):
            # Heures normales ou pointe (2,4 fois plus chère) : pas de coût tant que le calendrier EJP manque
            return {}

        # 1. Vérifier si le PDL a une offre sélectionnée
        pdl_result = await db.execute(
            select(PDL).where(PDL.usage_point_id == pdl)
        )
        pdl_record = pdl_result.scalar_one_or_none()

        offer = None
        if pdl_record and pdl_record.selected_offer_id:
            offer_result = await db.execute(
                select(EnergyOffer).where(EnergyOffer.id == pdl_record.selected_offer_id)
            )
            offer = offer_result.scalar_one_or_none()
            if offer:
                offer = grid_for_day(await load_regulated_grids(db, offer), day) or offer

        prices: dict[str, float] = {}
        # Grille du catalogue en vigueur au milieu du jour calculé (heure de Paris) : valid_to d'une
        # ancienne grille est la dernière seconde de la veille de la suivante (end_of_day) et valid_from
        # la minuit de Paris, la fin de journée UTC retiendrait donc déjà la nouvelle grille le dernier
        # jour de l'ancienne
        tariff_at = paris_noon(day)

        if offer:
            family = tariff_profile(offer.offer_type).family
            if family == "TEMPO":
                # Offre choisie incomplète : même repli que _get_tempo_prices (grille complète du catalogue),
                # un dictionnaire partiel empêcherait le calcul des coûts Tempo
                prices = _tempo_grid_prices(offer)
            else:
                zen_flex_day = None
                rule = await self._offer_rule(db, offer)
                peak_calendar = await self._peak_calendar(db, offer, rule, day)
                if peak_calendar and peak_calendar.is_pending(day):
                    # Couleur Tempo pas encore connue : jour de pointe ou non, le prix peut tripler
                    return {}
                peak = peak_calendar is not None and peak_calendar.is_peak(day)
                if _is_zen_flex(offer):
                    zen_flex_day = (await self._get_zen_flex_days(db, day, day)).get(day)
                if family == "HC_HP":
                    for tag in ("hc", "hp"):
                        price = _day_price(offer, tag, day, zen_flex_day, rule=rule, peak=peak)
                        if price:
                            prices[tag] = price
                elif price := _day_price(offer, "base", day, rule=rule):
                    prices = dict.fromkeys(self._profile_tariff_tags(profile), price)
                if not prices and _is_zen_flex(offer):
                    # Jour Zen Flex inconnu : aucun repli, un autre prix serait faux
                    return {}

        # 2. Fallback pour TEMPO : offre EDF Tempo en vigueur du catalogue, sinon la grille codée en dur.
        if not prices and profile.family == "TEMPO":
            prices, _ = await self._get_catalogue_tempo_prices(db, subscribed_power_kva, tariff_at)

        # 3. Fallback pour HC_HP ou BASE : recherche Tarif Bleu en base
        if not prices:
            # Offre choisie sans prix : sa famille ; sans offre : l'option du PDL
            pricing_option = (not offer and pdl_record and pdl_record.pricing_option) or profile.family
            offer_row = (
                await db.execute(tarif_bleu_fallback_query(pricing_option, subscribed_power_kva, tariff_at))
            ).scalars().first()
            if offer_row is None:
                # Jour hors de l'historique du catalogue : grille courante, plutôt qu'un prix codé en dur
                offer_row = (
                    await db.execute(tarif_bleu_fallback_query(pricing_option, subscribed_power_kva))
                ).scalars().first()
            if offer_row:
                if isinstance(ranges, EjpRanges):
                    prices = {tag: price for tag in ("hc", "hp") if (price := _day_price(offer_row, tag, day))}
                elif profile.family == "HC_HP":
                    if getattr(offer_row, "hc_price", None):
                        prices["hc"] = float(offer_row.hc_price)
                    if getattr(offer_row, "hp_price", None):
                        prices["hp"] = float(offer_row.hp_price)
                elif getattr(offer_row, "base_price", None):
                    prices["base"] = float(offer_row.base_price)

        # 4. Fallback sur la configuration exporter
        if not prices:
            cfg_base = float(self.config.get("kwh_price", 0.0) or 0.0)
            cfg_hc = float(self.config.get("kwh_price_hc", 0.0) or 0.0)
            cfg_hp = float(self.config.get("kwh_price_hp", 0.0) or 0.0)
            if profile.family == "HC_HP" and (cfg_hc > 0 or cfg_hp > 0):
                prices["hc"] = cfg_hc
                prices["hp"] = cfg_hp
            elif cfg_base > 0:
                prices["base"] = cfg_base

        # 5. Valeurs par défaut réglementées si toujours rien, sauf en EJP : celles des heures creuses seraient fausses
        if not prices and not isinstance(ranges, EjpRanges):
            if profile.family == "TEMPO":
                prices, _ = await self._get_catalogue_tempo_prices(db, subscribed_power_kva, tariff_at)
            elif profile.family == "HC_HP":
                prices["hc"] = 0.2068
                prices["hp"] = 0.2700
            else:
                prices["base"] = 0.2516

        return prices

    async def _has_full_detailed_day(self, db: AsyncSession, pdl: str, day: date) -> bool:
        """Vrai si les relevés DETAILED de `day` couvrent 23 heures au moins (jour court du changement d'heure)

        Couverture en minutes, selon le pas de chaque relevé (PT10M, PT15M, PT30M…) : un nombre de lignes
        fixe prendrait une demi-journée en PT15M pour une journée complète. Sans relevé détaillé,
        _get_consumption_statistics_by_tariff répartit le total journalier sur 24 heures (value / 24) :
        le découpage HP/HC, et la couleur Tempo par heure, y sont fictifs.
        """
        from ...models.client_mode import ConsumptionData, DataGranularity

        result = await db.execute(
            select(ConsumptionData.interval_start, ConsumptionData.raw_data)
            .where(ConsumptionData.usage_point_id == pdl)
            .where(ConsumptionData.granularity == DataGranularity.DETAILED)
            .where(ConsumptionData.date == day)
        )
        return self._is_full_detailed_day(result.all())

    @staticmethod
    def _is_full_detailed_day(rows: Iterable[tuple[str | None, dict | None]]) -> bool:
        """Vrai si les relevés DETAILED d'un jour, (interval_start, raw_data), couvrent 23 heures au moins

        Créneaux dédupliqués par heure de début : les 50 demi-heures du jour de 25 heures (heure d'hiver)
        sont stockées sur 48 créneaux distincts. Minutes selon le pas de chaque relevé (MED-189).
        """
        covered = {start: interval_minutes(raw_data) for start, raw_data in rows if start}
        return sum(covered.values()) >= 23 * 60

    @staticmethod
    def _local_hours(day: date) -> tuple[tuple[int, int], ...]:
        """Heures locales (Paris) qui existent ce jour-là, (heure, fold) : 23 en mars, 25 en octobre

        L'heure 2 du dernier dimanche de mars n'existe pas : 02:00 et 03:00 y donneraient le même instant
        UTC, deux statistiques HA au même `start`. Celle du dernier dimanche d'octobre existe deux fois :
        (2, 0) = 02:00 CEST et (2, 1) = 02:00 CET, sans quoi 01:00 UTC resterait sans statistique.
        """
        tz = ZoneInfo("Europe/Paris")
        hours = []
        for hour in range(24):
            start = datetime.combine(day, time(hour), tzinfo=tz)
            if start.astimezone(UTC).astimezone(tz).hour == hour:
                hours.append((hour, 0))
                if start.replace(fold=1).utcoffset() != start.utcoffset():
                    hours.append((hour, 1))
        return tuple(hours)

    @classmethod
    def _select_records_by_day(
        cls, detailed: Sequence[Any], daily: Sequence[Any]
    ) -> tuple[list[_ExportRecord], int, int, int, list[Any]]:
        """Relevés retenus pour l'export, jour par jour (MED-277)

        - courbe couvrant la journée (23 h au moins, règle de _has_full_detailed_day) : la courbe seule,
          le quotidien du même jour est ignoré (sinon compté deux fois) ;
        - pas de courbe, un quotidien : le quotidien réparti sur les heures locales du jour ;
        - courbe partielle (quota, courbe non publiée, trous) et un quotidien : la courbe garde ses
          heures, le RESTE du quotidien (quotidien - courbe) est réparti sur les heures sans courbe. Le
          total du jour vaut le quotidien quel que soit le moment de l'export : une courbe partielle déjà
          exportée puis complétée en incrémental donne le même cumul qu'un import Complet. Reste nul ou
          négatif (courbe >= quotidien : arrondis Enedis, quotidien corrigé après coup) : la courbe seule,
          jamais d'énergie négative, jour rendu pour être loggé ;
        - courbe partielle sans quotidien : la courbe seule (jamais de données jetées).

        Avant MED-277, une seule ligne de courbe dans la fenêtre faisait ignorer tous les quotidiens :
        les jours sans courbe (courbe arrêtée à J-5, relevé quotidien jusqu'à J-1) n'étaient pas exportés.

        Returns:
            (relevés retenus triés par date, nb de relevés détaillés retenus, nb de quotidiens retenus, nb
            de jours à courbe partielle complétée par le quotidien, jours à courbe partielle >= quotidien).
            La granularité vient de la requête qui a lu le relevé : un quotidien ne passe jamais par
            interval_wh (MED-189)
        """
        detailed_by_day: dict[Any, list[Any]] = {}
        for record in detailed:
            detailed_by_day.setdefault(record.date, []).append(record)
        daily_by_day: dict[Any, list[Any]] = {}
        for record in daily:
            daily_by_day.setdefault(record.date, []).append(record)

        selected: list[_ExportRecord] = []
        n_detailed = n_daily = partial_completed = 0
        curve_over_daily: list[Any] = []
        for day in sorted(detailed_by_day.keys() | daily_by_day.keys()):
            curve = detailed_by_day.get(day, [])
            day_daily = daily_by_day.get(day, [])
            full_curve = bool(curve) and cls._is_full_detailed_day((r.interval_start, r.raw_data) for r in curve)
            daily_wh = sum(cls._record_wh(record, False) for record in day_daily if record.value)
            curve_wh = sum(cls._record_wh(record, True) for record in curve if record.value)
            local_hours = cls._local_hours(day)
            if curve and (not day_daily or full_curve or daily_wh <= curve_wh):
                selected.extend(_ExportRecord(record, True) for record in curve)
                n_detailed += len(curve)
                if day_daily and not full_curve:
                    curve_over_daily.append(day)
                continue
            if curve:
                selected.extend(_ExportRecord(record, True) for record in curve)
                n_detailed += len(curve)
                partial_completed += 1
                covered = {(int(r.interval_start[:2]), 0) for r in curve if r.interval_start}
                # Courbe présente à toutes les heures sans en couvrir 23 (pas de 15 min épars) : le reste
                # va sur toute la journée plutôt que d'être perdu. La courbe, stockée par heure d'horloge,
                # tombe sur 02:00 CEST le jour de 25 heures : 02:00 CET reçoit sa part du reste
                hours = tuple(h for h in local_hours if h not in covered) or local_hours
            else:
                hours = local_hours
            selected.append(_ExportRecord(day_daily[0], False, hours, daily_wh - curve_wh))
            n_daily += len(day_daily)
        return selected, n_detailed, n_daily, partial_completed, curve_over_daily

    @staticmethod
    def _record_wh(record: Any, detailed: bool) -> float:
        """Énergie du relevé en Wh, selon sa granularité (MED-189, #251)

        Journalier : valeur déjà en Wh, prise telle quelle. Son raw_data ({"v", "d"} au format 2026)
        ne déclare pas de pas : y appliquer le défaut PT30M la divisait par 2.
        Détaillé : puissance moyenne (W) sur le pas déclaré (p ou interval_length, PT30M par défaut).
        """
        if not detailed:
            return float(record.value)
        return interval_wh(record.value, record.raw_data)

    @staticmethod
    def _log_curve_over_daily(pdl: str, days: Sequence[Any], kind: str) -> None:
        """Jours à courbe partielle >= quotidien (MED-277) : la courbe seule, reste ramené à 0, loggé"""
        if days:
            shown = ", ".join(str(day) for day in days[:5]) + ("…" if len(days) > 5 else "")
            logger.warning(
                f"[HA-WS] {pdl}: {len(days)} days with a {kind} partial curve at or above the daily reading "
                f"({shown}): curve kept alone, no remainder exported"
            )

    async def _yesterday_tempo_cost(
        self, db: AsyncSession, pdl: str, prices: dict[str, float], yesterday: date
    ) -> tuple[float, dict[str, float]] | None:
        """Coût Tempo d'hier, heure par heure : couleur du jour Tempo (6h-6h) et période HP/HC.

        Réutilise le découpage des statistiques long terme (_get_consumption_statistics_by_tariff).
        None si la journée n'a pas tous ses relevés détaillés (données journalières seules : heures
        fictives), si la couleur n'est pas encore publiée ou si un tarif n'a pas de prix : un coût
        moyen serait faux.
        """
        if not await self._has_full_detailed_day(db, pdl, yesterday):
            return None
        by_tariff = await self._get_consumption_statistics_by_tariff(
            db, pdl, since_date=datetime.combine(yesterday - timedelta(days=1), datetime.min.time())
        )
        day = yesterday.isoformat()
        kwh_by_tag: dict[str, float] = {}
        hours: set[str] = set()
        for tag, rows in by_tariff.items():
            for row in rows:
                if row["start"][:10] == day:
                    kwh_by_tag[tag] = kwh_by_tag.get(tag, 0.0) + row["state"]
                    hours.add(row["start"])
        # Journée complète : 23 heures au changement d'heure de printemps
        if len(hours) < 23:
            return None
        if any(prices.get(tag) is None for tag, kwh in kwh_by_tag.items() if kwh > 0):
            return None
        cost = round(sum(kwh * prices.get(tag, 0.0) for tag, kwh in kwh_by_tag.items()), 2)
        return cost, {tag: round(kwh, 3) for tag, kwh in kwh_by_tag.items() if kwh > 0}

    async def _export_cost_sensors(
        self,
        client: aiomqtt.Client,
        stats: Any,
        db: AsyncSession,
        pdl: str,
    ) -> int:
        """Publie les capteurs de coût via MQTT Discovery sous l'appareil Linky {pdl}

        Un capteur n'est publié que si son coût est calculable : HP/HC seulement avec la ventilation
        d'hier, Tempo (capteur global seul) seulement avec la couleur et le détail horaire d'hier.
        """
        device = self._get_device_linky(pdl)
        profile, ranges, _ = await self._get_pdl_contract_info(db, pdl)
        today = date.today()
        yesterday = today - timedelta(days=1)
        prices = await self._get_pdl_prices(db, pdl, yesterday)
        if not prices:
            logger.info(f"[HA-MQTT] {pdl}: pas de prix pour le {yesterday} (offre {profile.family}), capteurs de coût non publiés")
            return 0

        yesterday_wh = await stats.get_day_total(pdl, yesterday, "consumption")
        yesterday_kwh = round(yesterday_wh / 1000, 2)

        yesterday_cost: float | None = None
        yesterday_cost_by_tariff: dict[str, float] = {}
        extra_attributes: dict[str, Any] = {}

        if profile.family == "TEMPO":
            tempo = await self._yesterday_tempo_cost(db, pdl, prices, yesterday)
            if tempo is not None:
                yesterday_cost, extra_attributes["kwh_by_tariff"] = tempo
        elif profile.family == "HC_HP":
            # Ventilation fiable seulement avec tous les relevés détaillés d'hier : sinon les totaux
            # HP/HC d'hier valent 0 (ou ne couvrent qu'une partie de la journée)
            hp_hc_summary = (
                await self._get_hp_hc_summary(db, pdl, today)
                if await self._has_full_detailed_day(db, pdl, yesterday)
                else None
            )
            if hp_hc_summary:
                yesterday_hp_kwh = hp_hc_summary.get("yesterday_hp_kwh", 0.0)
                yesterday_hc_kwh = hp_hc_summary.get("yesterday_hc_kwh", 0.0)
                yesterday_cost_by_tariff["hp"] = round(yesterday_hp_kwh * prices.get("hp", 0.0), 2)
                yesterday_cost_by_tariff["hc"] = round(yesterday_hc_kwh * prices.get("hc", 0.0), 2)
                yesterday_cost = round(yesterday_cost_by_tariff["hp"] + yesterday_cost_by_tariff["hc"], 2)
            elif isinstance(ranges, EjpRanges):
                # Sans courbe : un jour sans aucune heure de pointe est tout entier au prix normal. Avec de la pointe,
                # pas de coût : le total au prix de pointe serait faux de plus du double
                if not ranges.has_peak(yesterday) and prices.get("hc"):
                    yesterday_cost = round(yesterday_kwh * prices["hc"], 2)
            else:
                # Sans ventilation HP/HC : total au prix HP, signalé comme estimé, sans capteurs par tarif
                yesterday_cost = round(yesterday_kwh * prices.get("hp", prices.get("base", 0.0)), 2)
                extra_attributes["estimated"] = True
        else:
            yesterday_cost = round(yesterday_kwh * prices.get("base", 0.2516), 2)

        if yesterday_cost is None:
            logger.info(f"[HA-MQTT] {pdl}: coût d'hier non calculable ({profile.family}), capteurs de coût non publiés")
            return 0

        count = 0

        # 1. Capteur de coût principal global
        await self._publish_sensor_old_format(
            client,
            topic=f"{self.prefix}_cost/{pdl}",
            name=self._entity_name("cost"),
            unique_id=f"{self.prefix}_linky_{pdl}_cost",
            device=device,
            state=yesterday_cost,
            attributes={
                "pdl": pdl,
                "daily_cost": yesterday_cost,
                "yesterday_cost": yesterday_cost,
                "yesterday_kwh": yesterday_kwh,
                "pricing_option": profile.family,
                "currency": "EUR",
                **extra_attributes,
                "last_updated": datetime.now().isoformat(),
            },
            unit="EUR",
            device_class="monetary",
            # Sans state_class : l'état est le coût de la VEILLE (il monte et descend), le recorder en
            # déduirait une somme fausse. Le coût long terme est importé en statistiques externes
            # <prefix>:cost_<pdl>[_<tarif>] (import_statistics)
            icon="mdi:currency-eur",
        )
        count += 1

        # 2. Capteurs HP/HC, seulement avec la ventilation d'hier
        for tag, c_yesterday in yesterday_cost_by_tariff.items():
            await self._publish_sensor_old_format(
                client,
                topic=f"{self.prefix}_cost_{tag}/{pdl}",
                name=self._entity_name("cost_tariff", tariff=self._entity_word(tag)),
                unique_id=f"{self.prefix}_linky_{pdl}_cost_{tag}",
                device=device,
                state=c_yesterday,
                attributes={
                    "pdl": pdl,
                    "tariff": tag.upper(),
                    "price_kwh": prices.get(tag, 0.0),
                    "daily_cost": c_yesterday,
                    "currency": "EUR",
                    "last_updated": datetime.now().isoformat(),
                },
                unit="EUR",
                device_class="monetary",
                icon="mdi:currency-eur",
            )
            count += 1

        logger.debug(f"[HA-MQTT] Exported {count} cost sensors for PDL {pdl}")
        return count

    # =========================================================================
    # TEMPO EXPORT (Old MyElectricalData format)
    # =========================================================================

    def _group_enabled(self, option: str) -> bool:
        """Groupe de capteurs facultatif exporté ? (option absente = oui, comme avant l'issue #209)"""
        return bool(self.config.get(option, True))

    async def _remove_sensors(self, client: aiomqtt.Client, option: str) -> int:
        """Retire de Home Assistant les entités d'un groupe désactivé (issue #209)

        Un message vide retenu sur le topic de configuration fait supprimer l'entité par Home Assistant ;
        les topics d'état et d'attributs sont vidés aussi pour ne rien laisser sur le broker.
        Sans effet si les entités n'existent pas : peut être rejoué à chaque export.
        """
        count = 0
        for path in OPTIONAL_SENSOR_GROUPS[option]:
            device, key = path.split("/", 1)
            topic = f"{self.prefix}_{device}/{key}"
            for kind in ("config", "state", "attributes"):
                await client.publish(f"{self.discovery_prefix}/sensor/{topic}/{kind}", payload=b"", retain=True)
            if self.discovery_prefix != "homeassistant":
                await client.publish(f"homeassistant/sensor/{topic}/config", payload=b"", retain=True)
            count += 1
        return count

    async def _export_tempo_groups(
        self,
        client: aiomqtt.Client,
        db: AsyncSession,
        usage_point_ids: list[str] | None = None,
        now: datetime | None = None,
    ) -> int:
        """Capteurs Tempo selon les options export_rte_tempo et export_edf_tempo (issue #209)

        Retourne le nombre d'entités publiées ; les groupes désactivés sont retirés de Home Assistant.
        """
        rte = self._group_enabled("export_rte_tempo")
        edf = self._group_enabled("export_edf_tempo")
        for option, enabled in (("export_rte_tempo", rte), ("export_edf_tempo", edf)):
            if not enabled:
                removed = await self._remove_sensors(client, option)
                logger.debug(f"[HA-MQTT] {option}=false : {removed} entités retirées")
        if not (rte or edf):
            return 0
        async with _TEMPO_EXPORT_LOCK:
            return await self._export_tempo(client, db, usage_point_ids, rte=rte, edf=edf, now=now)

    async def run_tempo_export(
        self, db: AsyncSession, usage_point_ids: list[str], now: datetime | None = None
    ) -> int:
        """Republier les seuls capteurs Tempo (MED-195) : à 6 h et 22 h, la couleur en vigueur et le prix
        courant changent sans attendre l'export MQTT planifié. Retourne le nombre d'entités publiées
        (0 si MQTT Discovery est désactivé ou sans broker)."""
        reason = self._mqtt_skip_reason(True)
        if reason is not None:
            logger.debug(f"[HA-MQTT] Export Tempo ignoré : {reason}")
            return 0
        async with await self._get_mqtt_client() as client:
            return await self._export_tempo_groups(client, db, usage_point_ids, now=now)

    async def _export_zen_flex_group(self, client: aiomqtt.Client, db: AsyncSession) -> int:
        """Capteurs Zen Flex selon l'option export_zen_flex (issue #209)"""
        if not self._group_enabled("export_zen_flex"):
            removed = await self._remove_sensors(client, "export_zen_flex")
            logger.debug(f"[HA-MQTT] export_zen_flex=false : {removed} entités retirées")
            return 0
        return await self._export_zen_flex(client, db)

    async def _export_tempo(
        self,
        client: aiomqtt.Client,
        db: AsyncSession,
        usage_point_ids: list[str] | None = None,
        rte: bool = True,
        edf: bool = True,
        now: datetime | None = None,
    ) -> int:
        """Export Tempo information via MQTT Discovery (old MyElectricalData format)

        Creates entities under two devices:

        RTE Tempo device (myelectricaldata_rte/):
        - sensor.myelectricaldata_tempo_today
        - sensor.myelectricaldata_tempo_tomorrow

        EDF Tempo device (myelectricaldata_edf/):
        - sensor.myelectricaldata_tempo_info (prix courant en EUR/kWh, couleur et période en attributs)
        - sensor.myelectricaldata_tempo_color_current (couleur en vigueur, de 6 h à 6 h)
        - sensor.myelectricaldata_tempo_days_blue
        - sensor.myelectricaldata_tempo_days_white
        - sensor.myelectricaldata_tempo_days_red
        - sensor.myelectricaldata_tempo_price_blue_hp
        - sensor.myelectricaldata_tempo_price_blue_hc
        - sensor.myelectricaldata_tempo_price_white_hp
        - sensor.myelectricaldata_tempo_price_white_hc
        - sensor.myelectricaldata_tempo_price_red_hp
        - sensor.myelectricaldata_tempo_price_red_hc

        « Aujourd'hui » est la journée Tempo en vigueur à `now` (heure de Paris, maintenant par défaut) :
        de 0 h à 6 h, c'est encore la veille (MED-195, issue #261).
        """
        from ...models.tempo_day import TempoDay

        now = now or datetime.now(TEMPO_TZ)
        today = tempo_day_at(now)
        period = tempo_period_at(now)
        tomorrow = today + timedelta(days=1)
        count = 0

        device_rte = self._get_device_rte_tempo()
        device_edf = self._get_device_edf_tempo()

        today_str = today.isoformat()
        tomorrow_str = tomorrow.isoformat()

        # =====================================================================
        # RTE TEMPO: Today's and Tomorrow's color
        # =====================================================================

        # Today's color
        result = await db.execute(
            select(TempoDay).where(TempoDay.id == today_str)
        )
        today_tempo = result.scalar_one_or_none()
        today_color = today_tempo.color.value if today_tempo else "Inconnu"

        if rte:
            await self._publish_sensor_old_format(
                client,
                topic=f"{self.prefix}_rte/tempo_today",
                name=self._entity_name("today"),
                unique_id=f"{self.prefix}_tempo_today",
                device=device_rte,
                state=today_color,
                attributes={
                    "date": today_str,
                    "color_fr": self._get_tempo_color_fr(today_color),
                },
                icon=self._get_tempo_icon(today_color),
            )
            count += 1

        # Tomorrow's color
        result = await db.execute(
            select(TempoDay).where(TempoDay.id == tomorrow_str)
        )
        tomorrow_tempo = result.scalar_one_or_none()
        tomorrow_color = tomorrow_tempo.color.value if tomorrow_tempo else "Inconnu"

        if rte:
            await self._publish_sensor_old_format(
                client,
                topic=f"{self.prefix}_rte/tempo_tomorrow",
                name=self._entity_name("tomorrow"),
                unique_id=f"{self.prefix}_tempo_tomorrow",
                device=device_rte,
                state=tomorrow_color,
                attributes={
                    "date": tomorrow_str,
                    "color_fr": self._get_tempo_color_fr(tomorrow_color),
                },
                icon=self._get_tempo_icon(tomorrow_color),
            )
            count += 1

        if not edf:
            logger.debug(f"[HA-MQTT] Exported Tempo: {count} sensors (EDF Tempo désactivé)")
            return count

        # =====================================================================
        # EDF TEMPO: Days count per color
        # =====================================================================

        season_start, season_end = tempo_season(today)
        season_start_str = season_start.isoformat()
        season_end_str = season_end.isoformat()

        # Days count per color (consumed + remaining)
        days_data: dict[str, TempoBalance] = {}

        for color, balance in (await tempo_season_balance(db, today)).items():
            color_name = color.value.lower()
            days_data[color_name] = balance

            # Publish days_{color} sensor
            await self._publish_sensor_old_format(
                client,
                topic=f"{self.prefix}_edf/tempo_days_{color_name}",
                name=self._entity_name(f"tempo_days_{color_name}"),
                unique_id=f"{self.prefix}_tempo_days_{color_name}",
                device=device_edf,
                state=balance["used"],
                attributes={
                    **balance,
                    "season_start": season_start_str,
                    "season_end": season_end_str,
                },
                unit="jours",
                icon=self._get_tempo_icon(color.value),
            )
            count += 1

        # =====================================================================
        # EDF TEMPO: Info sensor (prix courant, comme en V1) et couleur en vigueur
        # =====================================================================

        prices, price_source = await self._get_tempo_prices(db, usage_point_ids or [])
        known = today_tempo is not None
        # Couleur inconnue : "None", que Home Assistant lit comme unknown (un message vide retenu
        # effacerait l'état du broker, "Inconnu" n'est pas un nombre pour un capteur à unité)
        current_price = prices.get(f"{today_color.lower()}_{period.lower()}") if known else None
        await self._publish_sensor_old_format(
            client,
            topic=f"{self.prefix}_edf/tempo_info",
            name=self._entity_name("tempo_info"),
            unique_id=f"{self.prefix}_tempo_info",
            device=device_edf,
            state=current_price if current_price is not None else "None",
            attributes={
                "color": today_color if known else None,
                "period": period,
                "tempo_day": today_str,
                "price_source": price_source.get("source"),
                "today": today_color,
                "tomorrow": tomorrow_color,
                "season_start": season_start_str,
                "season_end": season_end_str,
                # content-card-linky affiche ces attributs tels quels : format V1 « restants / quota »
                # (restants = quota - passés - déjà connus)
                "days_blue": self._tempo_days_text(days_data.get("blue", {})),
                "days_white": self._tempo_days_text(days_data.get("white", {})),
                "days_red": self._tempo_days_text(days_data.get("red", {})),
                # Détails complets pour usage avancé
                "days_blue_detail": days_data.get("blue", {}),
                "days_white_detail": days_data.get("white", {}),
                "days_red_detail": days_data.get("red", {}),
            },
            unit="EUR/kWh",
            icon="mdi:information",
        )
        count += 1

        await self._publish_sensor_old_format(
            client,
            topic=f"{self.prefix}_edf/tempo_color_current",
            name=self._entity_name("tempo_color_current"),
            unique_id=f"{self.prefix}_tempo_color_current",
            device=device_edf,
            state=today_color if known else "None",
            attributes={
                "tempo_day": today_str,
                "color_fr": self._get_tempo_color_fr(today_color),
                "period": period,
            },
            icon=self._get_tempo_icon(today_color),
        )
        count += 1

        # =====================================================================
        # EDF TEMPO: Price sensors
        # =====================================================================

        for price_key, price_value in prices.items():
            price_name = TEMPO_PRICE_NAMES.get(price_key, price_key)

            await self._publish_sensor_old_format(
                client,
                topic=f"{self.prefix}_edf/tempo_price_{price_key}",
                name=self._entity_name(
                    "tempo_price",
                    color=self._entity_word(price_key.split("_")[0]),
                    tariff=self._entity_word(price_key.split("_")[1]).upper(),
                ),
                unique_id=f"{self.prefix}_tempo_price_{price_key}",
                device=device_edf,
                state=price_value,
                attributes={
                    "price_type": price_key,
                    "name": price_name,
                    **price_source,
                },
                unit="EUR/kWh",
                icon="mdi:currency-eur",
            )
            count += 1

        logger.debug(f"[HA-MQTT] Exported Tempo: {count} sensors")
        return count

    async def _get_tempo_prices(
        self, db: AsyncSession, usage_point_ids: list[str]
    ) -> tuple[dict[str, float], dict[str, Any]]:
        """Prix Tempo publiés : offre TEMPO sélectionnée sur un des PDL exportés, sinon offre EDF Tempo
        en vigueur du catalogue, sinon TEMPO_PRICES."""
        from ...models.energy_provider import EnergyOffer
        from ...models.pdl import PDL

        if usage_point_ids:
            today = _paris_time(datetime.now(UTC)).date()
            result = await db.execute(
                select(EnergyOffer)
                .join(PDL, PDL.selected_offer_id == EnergyOffer.id)
                .where(PDL.usage_point_id.in_(usage_point_ids))
                .order_by(PDL.usage_point_id)
            )
            for offer in result.scalars().all():
                if tariff_profile(offer.offer_type).family != "TEMPO":
                    continue
                # PDL resté sur une ancienne grille réglementée : prix de la grille d'aujourd'hui (MED-284)
                offer = grid_for_day(await load_regulated_grids(db, offer), today) or offer
                prices = {key: getattr(offer, f"tempo_{key}") for key in TEMPO_PRICES}
                if all(value is not None for value in prices.values()):
                    return {key: float(value) for key, value in prices.items()}, {
                        "source": "selected_offer",
                        "offer_name": offer.name,
                    }
                logger.warning(f"[HA-MQTT] Offre Tempo '{offer.name}' incomplète, offre EDF du catalogue publiée")

        return await self._get_catalogue_tempo_prices(db)

    async def _get_catalogue_tempo_prices(
        self, db: AsyncSession, power_kva: int | None = None, at: datetime | None = None
    ) -> tuple[dict[str, float], dict[str, Any]]:
        """Prix de l'offre EDF Tempo du catalogue local en vigueur à `at`, sinon la grille courante (jour hors de
        l'historique), sinon TEMPO_PRICES (dernier repli)"""
        offer = (await db.execute(edf_tempo_catalogue_query(power_kva, at))).scalars().first()
        if offer is None and at is not None:
            offer = (await db.execute(edf_tempo_catalogue_query(power_kva))).scalars().first()
        if offer is None:
            return dict(TEMPO_PRICES), {"source": "default"}
        # float() : les colonnes Numeric rendent des Decimal
        return {key: float(getattr(offer, f"tempo_{key}")) for key in TEMPO_PRICES}, {
            "source": "regulated_offer",
            "offer_name": offer.name,
        }

    def _get_tempo_color_fr(self, color: str) -> str:
        """Get French name for Tempo color"""
        names = {
            "BLUE": "Bleu",
            "WHITE": "Blanc",
            "RED": "Rouge",
            "UNKNOWN": "Inconnu",
            "Inconnu": "Inconnu",
        }
        return names.get(color, "Inconnu")

    def _get_tempo_icon(self, color: str) -> str:
        """Get MDI icon for Tempo color"""
        icons = {
            "BLUE": "mdi:calendar-check",
            "WHITE": "mdi:calendar-alert",
            "RED": "mdi:calendar-remove",
            "UNKNOWN": "mdi:calendar-question",
            "Inconnu": "mdi:calendar-question",
        }
        return icons.get(color, "mdi:calendar")

    # =========================================================================
    # ECOWATT EXPORT (Old MyElectricalData format)
    # =========================================================================

    async def _export_zen_flex(self, client: aiomqtt.Client, db: AsyncSession) -> int:
        """Export du calendrier EDF Zen Flex via MQTT Discovery (appareil EDF Zen Flex)

        - sensor.{prefix}_zen_flex_today
        - sensor.{prefix}_zen_flex_tomorrow
        - sensor.{prefix}_zen_flex_remaining_sobriete
        - sensor.{prefix}_zen_flex_remaining_eco

        État : ECO, SOBRIETE, BONUS, ou unknown pour un jour absent du calendrier (jamais ECO par défaut).
        Jours restants : cf. zen_flex_year_balance (année civile), unknown si un jour passé manque.
        """
        from ...models.zen_flex_day import ZenFlexDay

        # Jour civil de Paris, pas celui du conteneur (UTC par défaut) : le décompte repart le 1er janvier
        today = _paris_time(datetime.now(UTC)).date()
        device = self._get_device_edf_zen_flex()
        count = 0

        for key, day in (("today", today), ("tomorrow", today + timedelta(days=1))):
            name = self._entity_name(key)
            result = await db.execute(select(ZenFlexDay).where(ZenFlexDay.id == day.isoformat()))
            row = result.scalar_one_or_none()
            day_type = row.day_type.value if row else "unknown"

            await self._publish_sensor_old_format(
                client,
                topic=f"{self.prefix}_edf/zen_flex_{key}",
                name=name,
                unique_id=f"{self.prefix}_zen_flex_{key}",
                device=device,
                state=day_type,
                attributes={"date": day.isoformat(), "day_type_fr": ZEN_FLEX_DAY_LABELS_FR.get(day_type, "Inconnu")},
                icon=ZEN_FLEX_ICONS.get(day_type, "mdi:help-circle"),
            )
            count += 1

        year_days = await self._get_zen_flex_days(db, today.replace(month=1, day=1), today.replace(month=12, day=31))
        for kind, balance in zen_flex_year_balance(year_days, today).items():
            remaining = balance["remaining"]
            await self._publish_sensor_old_format(
                client,
                topic=f"{self.prefix}_edf/zen_flex_remaining_{kind}",
                name=self._entity_name(f"zen_flex_remaining_{kind}"),
                unique_id=f"{self.prefix}_zen_flex_remaining_{kind}",
                device=device,
                # Inconnu : « None », lu comme unknown par Home Assistant (un message vide effacerait l'état)
                state="None" if remaining is None else remaining,
                attributes=balance,
                unit="jours",
                icon=ZEN_FLEX_ICONS[kind.upper()],
            )
            count += 1

        return count

    @staticmethod
    def _tempo_days_text(days: Mapping[str, Any]) -> str:
        """Jours Tempo restants au format V1 de content-card-linky : « 288 / 300 »."""
        return f"{days.get('remaining', 0)} / {days.get('quota', 0)}"

    async def _export_ecowatt(self, client: aiomqtt.Client, db: AsyncSession) -> int:
        """Export EcoWatt information via MQTT Discovery (old MyElectricalData format)

        Creates entities under RTE EcoWatt device:
        - sensor.myelectricaldata_ecowatt_j0 (today)
        - sensor.myelectricaldata_ecowatt_j1 (tomorrow)
        - sensor.myelectricaldata_ecowatt_j2 (day after tomorrow)
        """
        from ...models.ecowatt import EcoWatt

        today = date.today()
        now = datetime.now()
        current_hour = now.hour
        count = 0

        device = self._get_device_rte_ecowatt()

        # Day names for j0, j1, j2 (lowercase for consistency with entity_id convention)
        days = [
            ("j0", today, "Aujourd'hui"),
            ("j1", today + timedelta(days=1), "Demain"),
            ("j2", today + timedelta(days=2), "Après-demain"),
        ]

        for day_name, day_date, day_label in days:
            # Get EcoWatt data for this day
            result = await db.execute(
                select(EcoWatt)
                .where(func.date(EcoWatt.periode) == day_date)
                .order_by(EcoWatt.generation_datetime.desc())
                .limit(1)
            )
            ecowatt = result.scalar_one_or_none()

            if ecowatt:
                # Overall day value
                day_value = ecowatt.dvalue
                message = ecowatt.message or ""

                # For today, also include current hour value
                hour_values = ecowatt.values or []
                current_hour_value = None
                if day_name == "j0" and current_hour < len(hour_values):
                    current_hour_value = hour_values[current_hour]

                # Build forecast dict for content-card-linky
                # Format V1 attendu : {"00 h": 1, "01 h": 1, ..., "23 h": 1}. La carte en tire les
                # classes CSS `ecowatt-00` à `ecowatt-23` qui donnent la largeur de chaque case.
                forecast = {}
                for i, val in enumerate(hour_values):
                    forecast[f"{i:02d} h"] = val if val is not None else "Pas de valeur"

                # Build attributes with hourly breakdown
                attributes = {
                    "date": day_date.isoformat(),
                    "day_label": day_label,
                    "message": message,
                    "level_name": self._get_ecowatt_level_name(day_value),
                    "forecast": forecast,
                    "hourly_values": hour_values,
                }
                if current_hour_value is not None:
                    attributes["current_hour"] = current_hour
                    attributes["current_hour_value"] = current_hour_value

                # Use day_value as state (1=Normal, 2=Tendu, 3=Critique)
                await self._publish_sensor_old_format(
                    client,
                    topic=f"{self.prefix}_rte/ecowatt_{day_name}",
                    name=self._entity_name(f"ecowatt_{day_name}"),
                    unique_id=f"{self.prefix}_ecowatt_{day_name}",
                    device=device,
                    state=day_value,
                    attributes=attributes,
                    icon=self._get_ecowatt_icon(day_value),
                )
                count += 1
            else:
                # No data available for this day
                await self._publish_sensor_old_format(
                    client,
                    topic=f"{self.prefix}_rte/ecowatt_{day_name}",
                    name=self._entity_name(f"ecowatt_{day_name}"),
                    unique_id=f"{self.prefix}_ecowatt_{day_name}",
                    device=device,
                    state="unknown",
                    attributes={
                        "date": day_date.isoformat(),
                        "day_label": day_label,
                        "message": "Données non disponibles",
                    },
                    icon="mdi:help-circle",
                )
                count += 1

        logger.debug(f"[HA-MQTT] Exported EcoWatt: {count} sensors")
        return count

    def _get_ecowatt_icon(self, level: int) -> str:
        """Get MDI icon for EcoWatt level"""
        icons = {
            1: "mdi:check-circle",
            2: "mdi:alert",
            3: "mdi:alert-octagon",
        }
        return icons.get(level, "mdi:help-circle")

    def _get_ecowatt_level_name(self, level: int) -> str:
        """Get human-readable name for EcoWatt level"""
        names = {
            1: "Normal",
            2: "Tendu",
            3: "Critique",
        }
        return names.get(level, "Inconnu")

    # =========================================================================
    # READ METRICS
    # =========================================================================

    async def read_metrics(self, usage_point_ids: list[str] | None = None) -> dict[str, Any]:
        """Read metrics from Home Assistant via MQTT retained messages

        Subscribes to the state topics and reads retained messages to get
        the current state of all exported entities.

        Args:
            usage_point_ids: Optional list of PDL numbers to filter

        Returns:
            Dict with metrics organized by entity type
        """
        import asyncio

        # Sans MQTT effectif, rien à lire : la page HA appelle cette lecture à chaque chargement (MED-169)
        skip_reason = self._mqtt_skip_reason(True)
        if skip_reason:
            return {
                "success": False,
                "message": f"Lecture MQTT impossible : {skip_reason}",
                "metrics": [],
                "errors": [skip_reason],
                "broker": f"{self.broker}:{self.port}" if self.broker else None,
                "entity_prefix": self.prefix,
            }

        metrics: list[dict[str, Any]] = []
        errors: list[str] = []
        # Mapping topic_base → unique_id (rempli par les messages config)
        topic_to_unique_id: dict[str, str] = {}

        try:
            # Topics à lire - on s'abonne aux topics HA Discovery
            # Format: {discovery_prefix}/sensor/{topic_path}/state
            # Les topics publiés sont:
            #   - homeassistant/sensor/{self.prefix}_rte/tempo_today/state
            #   - homeassistant/sensor/{self.prefix}_edf/tempo_days_blue/state
            #   - homeassistant/sensor/{self.prefix}_consumption/{pdl}/state
            #   etc.
            topics_to_read = [
                f"{self.discovery_prefix}/sensor/{self.prefix}_rte/#",
                f"{self.discovery_prefix}/sensor/{self.prefix}_edf/#",
                f"{self.discovery_prefix}/sensor/{self.prefix}_consumption/#",
                f"{self.discovery_prefix}/sensor/{self.prefix}_consumption_last_7_day/#",
                f"{self.discovery_prefix}/sensor/{self.prefix}_consumption_last_14_day/#",
                f"{self.discovery_prefix}/sensor/{self.prefix}_consumption_last_30_day/#",
                f"{self.discovery_prefix}/sensor/{self.prefix}_production/#",
                f"{self.discovery_prefix}/sensor/{self.prefix}_production_last_7_day/#",
                f"{self.discovery_prefix}/sensor/{self.prefix}_production_last_14_day/#",
                f"{self.discovery_prefix}/sensor/{self.prefix}_production_last_30_day/#",
                *(
                    f"{self.discovery_prefix}/sensor/{self.prefix}_consumption_{period}_{tariff}/#"
                    for period in ("yesterday", "this_week", "this_month", "this_year")
                    for tariff in ("hp", "hc")
                ),
                # Fallback pour le préfixe personnalisé
                f"{self.discovery_prefix}/sensor/{self.prefix}/#",
            ]

            # Compteur pour détecter quand on a fini de recevoir les messages retained
            last_message_time = asyncio.get_event_loop().time()
            idle_timeout = 0.5  # 500ms sans nouveau message = on a tout reçu

            # Collecter tous les messages bruts d'abord
            raw_messages: list[tuple[str, Any, str, str | None]] = []  # (topic, value, msg_type, pdl)

            async with await self._get_mqtt_client() as client:
                # S'abonner aux topics d'état
                for topic_pattern in topics_to_read:
                    await client.subscribe(topic_pattern)

                # Attendre les messages retenus avec un timeout global de 5 secondes
                try:
                    async with asyncio.timeout(5.0):
                        async for message in client.messages:
                            current_time = asyncio.get_event_loop().time()
                            last_message_time = current_time

                            topic = str(message.topic)
                            try:
                                payload = message.payload.decode("utf-8")
                                # Ignorer les payloads vides (messages de suppression)
                                if not payload:
                                    continue

                                # Déterminer le type de message (config, state, attributes)
                                topic_parts = topic.split("/")
                                msg_type = topic_parts[-1] if topic_parts else "unknown"

                                # Parser comme JSON si possible
                                try:
                                    value = json.loads(payload)
                                except json.JSONDecodeError:
                                    # Le state est souvent une valeur simple (pas JSON)
                                    value = payload

                                # Extraire le PDL du topic si présent
                                pdl = None
                                for part in topic_parts:
                                    if part.isdigit() and len(part) == 14:
                                        pdl = part
                                        break

                                # Filtrer par PDL si demandé
                                if usage_point_ids and pdl and pdl not in usage_point_ids:
                                    continue

                                raw_messages.append((topic, value, msg_type, pdl))

                            except Exception as e:
                                errors.append(f"Erreur parsing {topic}: {str(e)}")

                            # Vérifier si on est en idle (pas de nouveau message depuis idle_timeout)
                            await asyncio.sleep(0.01)  # Petit délai pour permettre d'autres messages
                            if asyncio.get_event_loop().time() - last_message_time > idle_timeout:
                                break

                except asyncio.TimeoutError:
                    # Timeout global atteint - c'est normal si le broker met du temps
                    pass

            # Phase 1 : Traiter les messages config pour construire le mapping topic_base → unique_id
            for topic, value, msg_type, pdl in raw_messages:
                if msg_type == "config" and isinstance(value, dict):
                    topic_parts = topic.split("/")
                    topic_base = "/".join(topic_parts[:-1]) if len(topic_parts) > 1 else topic
                    unique_id = value.get("uniq_id") or value.get("unique_id")
                    if unique_id:
                        topic_to_unique_id[topic_base] = unique_id

            # Phase 2 : Traiter tous les messages avec le mapping complet
            for topic, value, msg_type, pdl in raw_messages:
                topic_parts = topic.split("/")
                topic_base = "/".join(topic_parts[:-1]) if len(topic_parts) > 1 else topic

                # Construire le nom de l'entité à partir du topic (fallback)
                # Format: homeassistant/sensor/myelectricaldata_rte/tempo_today/state
                # On veut: myelectricaldata_rte_tempo_today (avec underscore, pas slash)
                entity_path = "_".join(topic_parts[2:-1]) if len(topic_parts) > 3 else topic.replace("/", "_")

                if msg_type == "config":
                    # Message de découverte - contient les métadonnées
                    if isinstance(value, dict):
                        entity_name = value.get("name", entity_path)
                        unique_id = value.get("uniq_id") or value.get("unique_id", entity_path)
                        unit = value.get("unit_of_meas") or value.get("unit_of_measurement")
                        device_class = value.get("dev_cla") or value.get("device_class")
                        icon = value.get("ic") or value.get("icon")
                        device = value.get("device", {})

                        category = self._categorize_ha_topic(topic)

                        metrics.append({
                            "entity": unique_id,
                            "name": entity_name,
                            "topic": topic,
                            "msg_type": "config",
                            "category": category,
                            "pdl": pdl,
                            "unit": unit,
                            "device_class": device_class,
                            "icon": icon,
                            "device": device.get("name") if device else None,
                            "raw_config": value,
                        })
                elif msg_type == "state":
                    # Message d'état - valeur actuelle
                    # Utiliser le unique_id si on l'a trouvé via le config
                    entity_id = topic_to_unique_id.get(topic_base, entity_path)
                    category = self._categorize_ha_topic(topic)

                    metrics.append({
                        "entity": entity_id,
                        "topic": topic,
                        "msg_type": "state",
                        "category": category,
                        "pdl": pdl,
                        "state": value,
                    })
                elif msg_type == "attributes":
                    # Attributs additionnels
                    # Utiliser le unique_id si on l'a trouvé via le config
                    entity_id = topic_to_unique_id.get(topic_base, entity_path)
                    category = self._categorize_ha_topic(topic)

                    metrics.append({
                        "entity": entity_id,
                        "topic": topic,
                        "msg_type": "attributes",
                        "category": category,
                        "pdl": pdl,
                        "attributes": value if isinstance(value, dict) else {"value": value},
                    })

            logger.info(f"[HA-MQTT] Read {len(metrics)} entity states")

            return {
                "success": True,
                "message": f"{len(metrics)} entités lues depuis Home Assistant",
                "metrics": metrics,
                "errors": errors,
                "broker": f"{self.broker}:{self.port}",
                "entity_prefix": self.prefix,
            }

        except Exception as e:
            error_msg = str(e)
            logger.error(f"[HA-MQTT] Failed to read metrics: {e}")

            # Message d'erreur plus explicite selon le type d'erreur
            if "timed out" in error_msg.lower() or "timeout" in error_msg.lower():
                user_message = (
                    f"Impossible de se connecter au broker MQTT ({self.broker}:{self.port}). "
                    "Vérifiez que le broker est accessible depuis le conteneur Docker."
                )
            elif "connection refused" in error_msg.lower():
                user_message = f"Connexion refusée par le broker MQTT ({self.broker}:{self.port})"
            elif "authentication" in error_msg.lower() or "not authorized" in error_msg.lower():
                user_message = "Authentification MQTT échouée. Vérifiez le nom d'utilisateur et le mot de passe."
            else:
                user_message = f"Erreur de lecture: {error_msg}"

            return {
                "success": False,
                "message": user_message,
                "metrics": [],
                "errors": [error_msg],
                "broker": f"{self.broker}:{self.port}",
                "entity_prefix": self.prefix,
            }

    def _categorize_ha_topic(self, topic: str) -> str:
        """Categorize a Home Assistant topic

        New format topics (old MyElectricalData structure):
        - {discovery_prefix}/sensor/myelectricaldata_rte/tempo_today/state
        - {discovery_prefix}/sensor/myelectricaldata_rte/tempo_tomorrow/state
        - {discovery_prefix}/sensor/myelectricaldata_rte/ecowatt_j0/state
        - {discovery_prefix}/sensor/myelectricaldata_edf/tempo_days_blue/state
        - {discovery_prefix}/sensor/myelectricaldata_edf/tempo_price_blue_hp/state
        - {discovery_prefix}/sensor/myelectricaldata_consumption/{pdl}/state
        - {discovery_prefix}/sensor/myelectricaldata_production/{pdl}/state
        """
        topic_lower = topic.lower()
        p = self.prefix.lower()

        # RTE Tempo sensors
        if f"{p}_rte/tempo_today" in topic_lower:
            return "Tempo Aujourd'hui"
        elif f"{p}_rte/tempo_tomorrow" in topic_lower:
            return "Tempo Demain"

        # RTE EcoWatt sensors
        elif f"{p}_rte/ecowatt_j0" in topic_lower:
            return "EcoWatt Aujourd'hui"
        elif f"{p}_rte/ecowatt_j1" in topic_lower:
            return "EcoWatt Demain"
        elif f"{p}_rte/ecowatt_j2" in topic_lower:
            return "EcoWatt J+2"

        # EDF Tempo sensors
        elif f"{p}_edf/tempo_days_" in topic_lower:
            if "blue" in topic_lower:
                return "Tempo Jours Bleus"
            elif "white" in topic_lower:
                return "Tempo Jours Blancs"
            elif "red" in topic_lower:
                return "Tempo Jours Rouges"
            return "Tempo Jours"
        elif f"{p}_edf/tempo_price_" in topic_lower:
            return "Tempo Prix"
        elif f"{p}_edf/tempo_info" in topic_lower:
            return "Tempo Info"
        elif f"{p}_edf/tempo_color_current" in topic_lower:
            return "Tempo Couleur en cours"

        # EDF Zen Flex sensors
        elif f"{p}_edf/zen_flex_today" in topic_lower:
            return "Zen Flex Aujourd'hui"
        elif f"{p}_edf/zen_flex_tomorrow" in topic_lower:
            return "Zen Flex Demain"
        elif f"{p}_edf/zen_flex_remaining_" in topic_lower:
            return "Zen Flex Jours restants"

        # Consumption sensors
        elif f"{p}_consumption_last_" in topic_lower:
            if "7" in topic_lower:
                return "Conso 7 derniers jours"
            elif "14" in topic_lower:
                return "Conso 14 derniers jours"
            elif "30" in topic_lower:
                return "Conso 30 derniers jours"
            return "Conso Période"
        elif f"{p}_consumption_" in topic_lower and ("_hp/" in topic_lower or "_hc/" in topic_lower):
            return "Conso HC" if "_hc/" in topic_lower else "Conso HP"
        elif f"{p}_consumption/" in topic_lower:
            return "Conso Journalière"

        # Production sensors
        elif f"{p}_production_last_" in topic_lower:
            if "7" in topic_lower:
                return "Prod 7 derniers jours"
            elif "14" in topic_lower:
                return "Prod 14 derniers jours"
            elif "30" in topic_lower:
                return "Prod 30 derniers jours"
            return "Prod Période"
        elif f"{p}_production/" in topic_lower:
            return "Prod Journalière"

        # Legacy format fallback
        parts = topic_lower.split("/")

        # Données globales Tempo (pas liées à un PDL)
        # Ex: myelectricaldata/tempo/today, myelectricaldata/tempo/tomorrow
        if "/tempo/" in topic_lower and not any(p.isdigit() and len(p) == 14 for p in parts):
            if "today" in topic_lower:
                return "Tempo Aujourd'hui"
            elif "tomorrow" in topic_lower:
                return "Tempo Demain"
            elif "remaining" in topic_lower or "days" in topic_lower:
                return "Tempo Jours Restants"
            elif "price" in topic_lower:
                return "Tempo Prix"
            else:
                return "Tempo"

        # Données globales EcoWatt
        if "/ecowatt/" in topic_lower:
            if "current" in topic_lower or "/j0/" in topic_lower:
                return "EcoWatt Aujourd'hui"
            elif "next" in topic_lower or "/j1/" in topic_lower:
                return "EcoWatt Demain"
            elif "/j2/" in topic_lower:
                return "EcoWatt J+2"
            elif "alert" in topic_lower:
                return "Alerte EcoWatt"
            else:
                return "EcoWatt"

        # Consommation par PDL
        if "/consumption/" in topic_lower:
            # Détecter le type de statistique
            if "/annual/" in topic_lower:
                # Sous-catégories par couleur Tempo ou base
                if "/tempo/" in topic_lower:
                    # Extraire la couleur du topic
                    if "blue" in topic_lower:
                        return "Conso Annuelle Tempo Bleu"
                    elif "white" in topic_lower:
                        return "Conso Annuelle Tempo Blanc"
                    elif "red" in topic_lower:
                        return "Conso Annuelle Tempo Rouge"
                    else:
                        return "Conso Annuelle Tempo"
                elif "/base/" in topic_lower or "/hc/" in topic_lower or "/hp/" in topic_lower:
                    return "Conso Annuelle Base"
                else:
                    return "Conso Annuelle"
            elif "/linear/" in topic_lower:
                if "/tempo/" in topic_lower:
                    if "blue" in topic_lower:
                        return "Conso Linéaire Tempo Bleu"
                    elif "white" in topic_lower:
                        return "Conso Linéaire Tempo Blanc"
                    elif "red" in topic_lower:
                        return "Conso Linéaire Tempo Rouge"
                    else:
                        return "Conso Linéaire Tempo"
                else:
                    return "Conso Linéaire"
            elif "/daily/" in topic_lower or "yesterday" in topic_lower:
                return "Conso Journalière"
            elif "/monthly/" in topic_lower:
                return "Conso Mensuelle"
            elif "/current/" in topic_lower or "/today/" in topic_lower:
                return "Conso Aujourd'hui"
            else:
                return "Consommation"

        # Production par PDL
        if "/production/" in topic_lower:
            if "/annual/" in topic_lower:
                return "Prod Annuelle"
            elif "/linear/" in topic_lower:
                return "Prod Linéaire"
            elif "/daily/" in topic_lower or "yesterday" in topic_lower:
                return "Prod Journalière"
            elif "/monthly/" in topic_lower:
                return "Prod Mensuelle"
            elif "/current/" in topic_lower or "/today/" in topic_lower:
                return "Prod Aujourd'hui"
            else:
                return "Production"

        # Statut du compteur
        if "/status" in topic_lower:
            return "Statut Compteur"

        # Contrat
        if "/contract" in topic_lower:
            return "Contrat"

        # Adresse
        if "/address" in topic_lower:
            return "Adresse"

        return "Autre"

    def _build_entity_name(self, topic: str) -> str:
        """Build a human-readable entity name from topic"""
        # Remove prefix and clean up
        parts = topic.replace(self.prefix, "").strip("/").split("/")

        # Build name from parts
        name_parts = []
        for part in parts:
            # Skip PDL in name (will be shown separately)
            if part.isdigit() and len(part) == 14:
                continue
            # Capitalize and replace underscores
            name_parts.append(part.replace("_", " ").title())

        return " - ".join(name_parts) if name_parts else topic

    # =========================================================================
    # HOME ASSISTANT WEBSOCKET API
    # =========================================================================

    def _has_websocket_config(self) -> bool:
        """Check if WebSocket configuration is available"""
        return bool(self.config.get("ha_url") and self.config.get("ha_token"))

    def _energy_skip_reason(self, run_energy: bool) -> str | None:
        """Raison pour laquelle l'import Energy Dashboard demandé n'aura pas lieu (None s'il a lieu)"""
        if not run_energy:
            return None
        if not self.config.get("energy_enabled", True):
            return "Energy Dashboard désactivé dans la configuration de l'export"
        missing = [label for key, label in (("ha_url", "URL"), ("ha_token", "jeton")) if not self.config.get(key)]
        if missing:
            return f"{' et '.join(missing)} Home Assistant manquant{'s' if len(missing) > 1 else ''} dans la configuration de l'export"
        return None

    def _mqtt_skip_reason(self, run_mqtt: bool) -> str | None:
        """Raison pour laquelle MQTT Discovery demandé n'aura pas lieu (None s'il a lieu, MED-169)"""
        if not run_mqtt:
            return None
        if not self.config.get("mqtt_enabled", True):
            return "MQTT Discovery désactivé dans la configuration de l'export"
        if not self.broker:
            return "broker MQTT manquant dans la configuration de l'export"
        return None

    def _mqtt_will_run(self, run_mqtt: bool, errors: list[str]) -> bool:
        """Dire si la partie MQTT tourne ; sinon journaliser pourquoi (MED-169)

        Broker manquant alors que MQTT est coché (cas par défaut du formulaire) : simple information si
        l'Energy Dashboard est configuré (utilisateur Energy seul, y compris aux passes MQTT planifiées),
        erreur sinon, pour ne pas rendre un succès vide.
        """
        reason = self._mqtt_skip_reason(run_mqtt)
        if reason is None:
            return run_mqtt
        if self.config.get("mqtt_enabled", True) and self._energy_skip_reason(True) is not None:
            logger.warning(f"[HA-MQTT] Export MQTT ignoré : {reason}")
            errors.append(f"mqtt: {reason}")
        else:
            logger.info(f"[HA-MQTT] Export MQTT ignoré : {reason}")
        return False

    async def _ws_check_auth(self) -> None:
        """Ouvrir l'API WebSocket de Home Assistant et s'authentifier, sans rien envoyer d'autre (MED-169)

        Sert au test de connexion ; les poignées de main des imports restent les leurs. Bornée par
        _WS_TEST_TIMEOUT_S : open_timeout ne couvre que l'ouverture, et un serveur muet ferait sinon
        attendre le bouton « Tester » sans fin.
        """
        try:
            async with asyncio.timeout(self._WS_TEST_TIMEOUT_S):
                async with self._ws_connect() as ws:
                    auth_req = json.loads(await ws.recv())
                    if auth_req.get("type") != "auth_required":
                        raise ConnectionError(f"Réponse inattendue de Home Assistant : {auth_req.get('type')!r}")

                    await ws.send(json.dumps({"type": "auth", "access_token": self.config.get("ha_token")}))
                    auth_result = json.loads(await ws.recv())
        except TimeoutError as e:
            raise TimeoutError(
                f"Home Assistant n'a pas répondu à l'authentification WebSocket en {self._WS_TEST_TIMEOUT_S} s"
            ) from e

        self._ha_version = auth_result.get("ha_version") or self._ha_version
        if auth_result.get("type") != "auth_ok":
            raise PermissionError(
                f"Authentification Home Assistant refusée : {auth_result.get('message', 'erreur inconnue')}"
            )

    def _get_ws_url(self) -> str:
        """Get WebSocket URL from HA URL

        Converts http(s)://host:port to ws(s)://host:port/api/websocket
        """
        ha_url = self.config.get("ha_url", "").rstrip("/")
        if ha_url.startswith("https://"):
            return ha_url.replace("https://", "wss://") + "/api/websocket"
        else:
            return ha_url.replace("http://", "ws://") + "/api/websocket"

    def _ws_connect(self) -> websockets.connect:
        """Créer une connexion WebSocket avec des timeouts adaptés aux opérations longues

        Désactive les pings automatiques car HA peut mettre du temps à répondre
        lors des opérations lourdes (clear_statistics, import_statistics).
        """
        ws_url = self._get_ws_url()
        return websockets.connect(
            ws_url,
            ping_interval=None,  # Désactiver les pings auto (HA ne répond pas pendant les imports lourds)
            ping_timeout=None,
            close_timeout=30,
            open_timeout=30,
            max_size=self._WS_MAX_SIZE,
        )

    async def _ws_send_and_receive(
        self,
        ws: websockets.WebSocketClientProtocol,
        message: dict[str, Any],
        msg_id: int,
        timeout: int = 300,
    ) -> dict[str, Any]:
        """Send a WebSocket message and wait for response

        Args:
            ws: WebSocket connection
            message: Message to send (without id)
            msg_id: Message ID to use
            timeout: Timeout en secondes (défaut: 300s = 5 min)

        Returns:
            Response message
        """
        message["id"] = msg_id
        await ws.send(json.dumps(message))

        # Wait for response with matching ID (avec timeout)
        try:
            async with asyncio.timeout(timeout):
                while True:
                    response = json.loads(await ws.recv())
                    if response.get("id") == msg_id:
                        return response
        except TimeoutError:
            logger.error(f"[HA-WS] Timeout ({timeout}s) waiting for response to msg_id={msg_id}, type={message.get('type')}")
            return {"success": False, "error": {"message": f"Timeout après {timeout}s"}}

    @staticmethod
    def _total_cost_series(cost_by_tariff: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
        """Série horaire du coût total, tous tarifs confondus, cumulée depuis le début de la période lue

        La somme d'une heure est celle des cumuls de chaque tarif à cette heure (le dernier émis pour un
        tarif sans ligne à cette heure). Tri chronologique sur la date, pas sur la chaîne : à l'heure
        d'hiver, 02:00+02:00 précède 02:00+01:00.
        """
        rows_by_start: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for tariff_tag, cost_stats in cost_by_tariff.items():
            for stat in cost_stats:
                rows_by_start.setdefault(stat["start"], []).append((tariff_tag, stat))

        sums: dict[str, float] = {}
        series: list[dict[str, Any]] = []
        for start in sorted(rows_by_start, key=datetime.fromisoformat):
            rows = rows_by_start[start]
            for tariff_tag, stat in rows:
                sums[tariff_tag] = stat["sum"]
            series.append({
                "start": start,
                "state": round(sum(stat["state"] for _, stat in rows), 4),
                "sum": round(sum(sums.values()), 4),
            })
        return series

    async def _cost_series_for_import(
        self,
        db: AsyncSession,
        prefix: str,
        pdl: str,
        consumption_hours: dict[str, list[dict[str, Any]]],
        init_cost: dict[str, float],
        last_cost: dict[str, datetime],
        last_sums_raw: dict[str, float],
        last_dates_raw: dict[str, str],
        old_cost_hours: Collection[datetime] = frozenset(),
    ) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
        """(séries de coût par tarif, série du coût total), chacune prolongeant SON point de reprise

        Le coût total est construit sur les séries complètes de la période relue, avant leur coupe aux
        points de reprise des tarifs : une série totale absente (première fois) ou en retard (import
        précédent en échec) rattrape ses heures même quand les tarifs sont à jour.
        """
        cost_full = await self._get_cost_statistics_by_tariff(db, pdl, consumption_hours)
        moved = self._hours_in_other_period(pdl, "cost", last_cost, consumption_hours)
        cost_by_tariff = {
            tag: self._continue_series(
                stats, last_cost.get(tag), init_cost.get(tag, 0.0), digits=4,
                written={*old_cost_hours, *moved.get(tag, ())},
            )
            for tag, stats in cost_full.items()
        }
        total_cost = self._continue_series(
            self._total_cost_series(cost_full),
            self._total_cost_resume(prefix, pdl, last_dates_raw),
            last_sums_raw.get(f"{prefix}:cost_{pdl}", 0.0),
            digits=4,
        )
        return cost_by_tariff, total_cost

    async def _import_total_cost_statistics(
        self,
        ws: websockets.WebSocketClientProtocol,
        prefix: str,
        pdl: str,
        total_cost_stats: list[dict[str, Any]],
        msg_id: int,
        chunk_size: int,
        sync_delay_ms: int,
    ) -> tuple[int, list[str]]:
        """Coût total tous tarifs, statistique externe <prefix>:cost_<pdl> : (msg_id suivant, erreurs)

        Statistique externe et non celle du capteur sensor.<prefix>_linky_<pdl>_cost : le recorder
        compilerait lui-même la somme d'un capteur à state_class, à partir de son état (le coût de la
        veille, qui monte et descend). `total_cost_stats` ne porte que les heures postérieures au point
        de reprise de la série (cf. _cost_series_for_import).
        """
        if not total_cost_stats:
            return msg_id, []
        _, msg_id, errors = await self._import_stats_in_chunks(
            ws,
            total_cost_stats,
            {
                "has_mean": False,
                "has_sum": True,
                "statistic_id": f"{prefix}:cost_{pdl}",
                "name": f"Coût {pdl}",
                "source": prefix,
                "unit_of_measurement": "EUR",
            },
            msg_id_start=msg_id,
            chunk_size=chunk_size,
            sync_delay_ms=sync_delay_ms,
        )
        return msg_id, errors

    @staticmethod
    def _total_cost_resume(prefix: str, pdl: str, last_dates_raw: dict[str, str]) -> datetime | None:
        """Point de reprise de la série du coût total <prefix>:cost_<pdl>, None sans historique"""
        date_str = last_dates_raw.get(f"{prefix}:cost_{pdl}")
        try:
            return datetime.fromisoformat(date_str) if date_str else None
        except ValueError:
            return None

    async def _share_removed(self) -> bool:
        """Le PDL partagé en cours d'import vient-il d'être retiré (MED-330) ? Ses lots restants ne partent plus."""
        return self._share_gone is not None and bool(await self._share_gone())

    async def _import_stats_in_chunks(
        self,
        ws: websockets.WebSocketClientProtocol,
        stats: list[dict[str, Any]],
        metadata: dict[str, Any],
        msg_id_start: int,
        chunk_size: int = 2000,
        sync_delay_ms: int = 500,
        chunk_callback: Any = None,
    ) -> tuple[int, int, list[str]]:
        """Import statistics in chunks to avoid WebSocket timeouts

        Args:
            ws: WebSocket connection
            stats: List of statistics to import (can be empty to just create the entity)
            metadata: Metadata for the statistic (has_mean, has_sum, statistic_id, name, source, unit)
            msg_id_start: Starting message ID
            chunk_size: Number of records per chunk (default 500 = ~20 days of hourly data)
            sync_delay_ms: Delay in milliseconds between chunks to let HA ingest data (default 10s)
            chunk_callback: Optional async callback(imported_count, total_stats) appelé après chaque chunk

        Returns:
            Tuple of (total_imported, next_msg_id, errors)
        """
        total_imported = 0
        errors: list[str] = []
        msg_id = msg_id_start
        metadata = _with_statistics_metadata(metadata, self._ha_version)

        # Si stats est vide, envoyer quand même pour créer l'entité dans HA
        if not stats:
            if await self._share_removed():
                return 0, msg_id, errors
            response = await self._ws_send_and_receive(
                ws,
                {
                    "type": "recorder/import_statistics",
                    "metadata": metadata,
                    "stats": [],
                },
                msg_id=msg_id,
            )
            msg_id += 1

            if response.get("success", True):
                logger.debug(f"[HA-WS] Created empty statistic for {metadata.get('statistic_id')}")
            else:
                error = response.get("error", {}).get("message", "Unknown error")
                errors.append(f"{metadata.get('statistic_id')} (empty): {error}")
                logger.warning(f"[HA-WS] Failed to create empty statistic: {error}")

            # Délai même pour les stats vides si demandé
            if sync_delay_ms > 0:
                await asyncio.sleep(sync_delay_ms / 1000)

            return 0, msg_id, errors

        # Split stats into chunks
        for i in range(0, len(stats), chunk_size):
            if await self._share_removed():
                logger.info(f"[HA-WS] {metadata.get('statistic_id')} : partage retiré, suite non envoyée")
                break
            chunk = stats[i:i + chunk_size]

            response = await self._ws_send_and_receive(
                ws,
                {
                    "type": "recorder/import_statistics",
                    "metadata": metadata,
                    "stats": chunk,
                },
                msg_id=msg_id,
            )
            msg_id += 1

            if response.get("success", True):
                total_imported += len(chunk)
                self._confirm_series_change(metadata["statistic_id"])
                self._note_accepted_days(metadata["statistic_id"], chunk)
                logger.info(
                    f"[HA-WS] Imported chunk {i//chunk_size + 1}: "
                    f"{len(chunk)} stats for {metadata.get('statistic_id')}"
                )
                # Notifier la progression par chunk
                if chunk_callback:
                    await chunk_callback(total_imported, len(stats))
            else:
                error = response.get("error", {}).get("message", "Unknown error")
                errors.append(f"{metadata.get('statistic_id')} chunk {i//chunk_size + 1}: {error}")
                logger.error(f"[HA-WS] Chunk import failed for {metadata.get('statistic_id')}: {error}")

            # Délai entre les chunks pour laisser HA ingérer les données
            if sync_delay_ms > 0:
                await asyncio.sleep(sync_delay_ms / 1000)

        return total_imported, msg_id, errors

    async def list_statistics(self, prefix: str = "myelectricaldata") -> dict[str, Any]:
        """List all statistics IDs in Home Assistant matching prefix

        Uses WebSocket API: recorder/list_statistic_ids

        Args:
            prefix: Filter statistics by this prefix

        Returns:
            Dict with list of statistic_ids
        """
        if not self._has_websocket_config():
            return {
                "success": False,
                "message": "Configuration WebSocket manquante (ha_url, ha_token)",
                "statistic_ids": [],
            }

        token = self.config.get("ha_token")

        try:
            async with self._ws_connect() as ws:
                # Wait for auth_required
                auth_req = json.loads(await ws.recv())
                if auth_req.get("type") != "auth_required":
                    return {"success": False, "message": "Unexpected HA response", "statistic_ids": []}

                # Authenticate
                await ws.send(json.dumps({"type": "auth", "access_token": token}))
                auth_result = json.loads(await ws.recv())

                self._ha_version = auth_result.get("ha_version") or self._ha_version
                if auth_result.get("type") != "auth_ok":
                    return {
                        "success": False,
                        "message": f"Authentification échouée: {auth_result.get('message', 'Unknown error')}",
                        "statistic_ids": [],
                    }

                # List statistic IDs
                response = await self._ws_send_and_receive(
                    ws,
                    {"type": "recorder/list_statistic_ids"},
                    msg_id=1,
                )

                if not response.get("success", True):
                    return {
                        "success": False,
                        "message": response.get("error", {}).get("message", "Unknown error"),
                        "statistic_ids": [],
                    }

                # Filter by prefix
                all_stats = response.get("result", [])
                filtered = [
                    s for s in all_stats
                    if s.get("statistic_id", "").startswith(f"{prefix}:")
                ]

                logger.info(f"[HA-WS] Found {len(filtered)} statistics with prefix '{prefix}'")

                return {
                    "success": True,
                    "message": f"{len(filtered)} statistiques trouvées",
                    "statistic_ids": [s.get("statistic_id") for s in filtered],
                    "details": filtered,
                }

        except Exception as e:
            logger.error(f"[HA-WS] Failed to list statistics: {e}")
            return {
                "success": False,
                "message": f"Erreur de connexion: {str(e)}",
                "statistic_ids": [],
            }

    # Fenêtre de la première lecture des statistiques ; au-delà, recherche sur l'historique mensuel
    RECENT_WINDOW_DAYS = 30

    def _now(self) -> datetime:
        return datetime.now(ZoneInfo("Europe/Paris"))

    def _warn(self, message: str) -> None:
        """Avertissement de l'import en cours : dans les logs et dans le résultat (clé `warnings`)"""
        logger.warning(f"[HA-WS] {message}")
        warnings = getattr(self, "_export_warnings", None)
        if warnings is not None:
            warnings.append(message)

    async def get_last_statistic_dates(
        self,
        usage_point_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Point de reprise de chaque statistique pour l'import différentiel

        Uses WebSocket API: recorder/statistics_during_period. Le point de reprise d'une série est sa
        dernière ligne HA et la somme de cette ligne : l'import n'écrit que les heures suivantes, en
        prolongeant cette somme. Les heures déjà écrites ne sont jamais réécrites : une heure que le
        builder ne produirait plus (passage du quotidien au détaillé, plages HC modifiées) garderait
        son ancienne somme au milieu d'une série réécrite. Une série sans ligne récente est cherchée sur
        l'historique mensuel. La lecture échoue si cette recherche échoue ou si une ligne n'a pas de
        somme : une série sans point de reprise repartirait de 0.

        Args:
            usage_point_ids: PDL importés : les séries des autres PDL sont ignorées (None = toutes)

        Returns:
            Dict with:
            - success: bool
            - message: str
            - last_dates: Dict[statistic_id, isoformat] - point de reprise de chaque série
            - last_sums: Dict[statistic_id, float] - somme HA au point de reprise
            - oldest_date: isoformat | None - le plus ancien point de reprise
        """

        def failure(message: str) -> dict[str, Any]:
            return {"success": False, "message": message, "last_dates": {}, "last_sums": {}, "oldest_date": None}

        if not self._has_websocket_config():
            return failure("Configuration WebSocket manquante (ha_url, ha_token)")

        prefix = self.config.get("statistic_id_prefix", "myelectricaldata")

        # First, list all statistics with our prefix
        list_result = await self.list_statistics(prefix)
        if not list_result.get("success"):
            return failure(list_result.get("message", "Failed to list statistics"))

        statistic_ids = list_result.get("statistic_ids", [])
        if usage_point_ids is not None:
            statistic_ids = [
                stat_id for stat_id in statistic_ids if self._statistic_belongs_to(prefix, stat_id, usage_point_ids)
            ]
        if not statistic_ids:
            return {
                "success": True,
                "message": "Aucune statistique existante - import complet requis",
                "last_dates": {},
                "last_sums": {},
                "oldest_date": None,
            }

        token = self.config.get("ha_token")
        tz_paris = ZoneInfo("Europe/Paris")

        try:
            async with self._ws_connect() as ws:
                # Auth
                auth_req = json.loads(await ws.recv())
                if auth_req.get("type") != "auth_required":
                    return failure("Unexpected HA response")

                await ws.send(json.dumps({"type": "auth", "access_token": token}))
                auth_result = json.loads(await ws.recv())

                self._ha_version = auth_result.get("ha_version") or self._ha_version
                if auth_result.get("type") != "auth_ok":
                    return failure(f"Authentification échouée: {auth_result.get('message', 'Unknown error')}")

                # Hourly statistics of the recent window
                start_time = (self._now() - timedelta(days=self.RECENT_WINDOW_DAYS)).isoformat()
                response = await self._ws_send_and_receive(
                    ws,
                    {
                        "type": "recorder/statistics_during_period",
                        "start_time": start_time,
                        "statistic_ids": statistic_ids,
                        "period": "hour",
                    },
                    msg_id=1,
                )
                if not response.get("success", True):
                    return failure(response.get("error", {}).get("message", "Unknown error"))

                last_dates: dict[str, datetime] = {}
                last_sums: dict[str, float] = {}
                self._recent_hours = {}
                self._written_values = self._values_by_statistic(response.get("result") or {}, tz_paris)
                for stat_id, rows in self._rows_by_statistic(response.get("result") or {}, tz_paris).items():
                    self._set_resume_point(stat_id, rows[-1], last_dates, last_sums)
                    self._recent_hours[stat_id] = {start.astimezone(UTC) for start, _ in rows}

                # Series without a point in the window (TEMPO red from April to October, PDL whose sync
                # stopped): without their last sum they would restart at 0. Their date counts in
                # oldest_date, so the database is read back far enough
                missing = [stat_id for stat_id in statistic_ids if stat_id not in last_dates]
                if missing:
                    error = await self._resume_points_beyond_window(
                        ws, missing, last_dates, last_sums, tz_paris, statistic_ids
                    )
                    if error:
                        logger.error(f"[HA-WS] {error}")
                        return failure(error)

                without_sum = sorted(stat_id for stat_id in last_dates if stat_id not in last_sums)
                if without_sum:
                    error = f"Somme absente dans Home Assistant pour {without_sum} : la série repartirait de 0"
                    logger.error(f"[HA-WS] {error}")
                    return failure(error)

                oldest_date = min(last_dates.values()) if last_dates else None
                logger.info(
                    f"[HA-WS] Found resume points for {len(last_dates)}/{len(statistic_ids)} statistics. "
                    f"Oldest: {oldest_date.isoformat() if oldest_date else 'None'}"
                )
                return {
                    "success": True,
                    "message": f"Dernières dates récupérées pour {len(last_dates)} statistiques",
                    "last_dates": {k: v.isoformat() for k, v in last_dates.items()},
                    "last_sums": last_sums,
                    "oldest_date": oldest_date.isoformat() if oldest_date else None,
                }

        except Exception as e:
            logger.error(f"[HA-WS] Failed to get last statistic dates: {e}")
            return failure(f"Erreur: {str(e)}")

    @staticmethod
    def _statistic_belongs_to(prefix: str, stat_id: str, usage_point_ids: list[str]) -> bool:
        return any(
            stat_id.startswith((f"{prefix}:consumption_{pdl}_", f"{prefix}:cost_{pdl}_"))
            or stat_id in (f"{prefix}:cost_{pdl}", f"{prefix}:production_{pdl}")
            for pdl in usage_point_ids
        )

    @staticmethod
    def _parse_ha_timestamp(value: Any, tz: ZoneInfo) -> datetime | None:
        """`start` / `end` de recorder/statistics_during_period : epoch (ms depuis HA 2023, détecté
        au-delà de l'an 3000 en secondes) ou chaîne ISO"""
        if isinstance(value, (int, float)):
            ts = value / 1000 if value > 32503680000 else value
            return datetime.fromtimestamp(ts, tz=tz)
        try:
            return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None

    @classmethod
    def _rows_by_statistic(
        cls, result_data: dict[str, Any], tz: ZoneInfo
    ) -> dict[str, list[tuple[datetime, float | None]]]:
        """(début, somme) de chaque ligne d'une réponse statistics_during_period, dans l'ordre"""
        rows_by_id: dict[str, list[tuple[datetime, float | None]]] = {}
        for stat_id, entries in result_data.items():
            if not entries or not isinstance(entries, list):
                continue
            rows: list[tuple[datetime, float | None]] = []
            for entry in entries:
                start = cls._parse_ha_timestamp(entry.get("start"), tz)
                if start is None:
                    logger.warning(f"[HA-WS] Could not parse timestamp for {stat_id}: {entry.get('start')}")
                    continue
                try:
                    total = float(entry["sum"]) if entry.get("sum") is not None else None
                except (TypeError, ValueError):
                    logger.warning(f"[HA-WS] Could not parse sum for {stat_id}: {entry.get('sum')}")
                    total = None
                rows.append((start, total))
            if rows:
                rows_by_id[stat_id] = sorted(rows, key=lambda row: row[0])
        return rows_by_id

    @classmethod
    def _values_by_statistic(
        cls, result_data: dict[str, Any], tz: ZoneInfo
    ) -> dict[str, dict[datetime, float | None]]:
        """Valeur propre à chaque heure UTC (`state`) d'une réponse statistics_during_period, None si absente"""
        values: dict[str, dict[datetime, float | None]] = {}
        for stat_id, entries in result_data.items():
            hours = values.setdefault(stat_id, {})
            for entry in entries or ():
                if start := cls._parse_ha_timestamp(entry.get("start"), tz):
                    state = entry.get("state")
                    hours[start.astimezone(UTC)] = float(state) if isinstance(state, (int, float)) else None
        return values

    @staticmethod
    def _set_resume_point(
        stat_id: str,
        point: tuple[datetime, float | None],
        last_dates: dict[str, datetime],
        last_sums: dict[str, float],
    ) -> None:
        last_dates[stat_id] = point[0]
        if point[1] is not None:
            last_sums[stat_id] = point[1]

    @staticmethod
    def _other_period_ids(statistic_ids: Collection[str]) -> set[str]:
        """Pour chaque série hc (ou hp), l'autre période : sa consommation, et son coût pour une série de coût"""
        others: set[str] = set()
        for stat_id in statistic_ids:
            if match := re.fullmatch(r"(.+:)(consumption|cost)_([^_]+)_(hc|hp)", stat_id):
                prefix, category, pdl, tag = match.groups()
                other = "hp" if tag == "hc" else "hc"
                others |= {f"{prefix}{kind}_{pdl}_{other}" for kind in {category, "consumption"}}
        return others

    async def _resume_points_beyond_window(
        self,
        ws: websockets.WebSocketClientProtocol,
        statistic_ids: list[str],
        last_dates: dict[str, datetime],
        last_sums: dict[str, float],
        tz: ZoneInfo,
        known_ids: Collection[str],
    ) -> str | None:
        """Dernière heure et dernière somme de séries absentes de la fenêtre récente ; rend l'erreur

        Le dernier mois de chaque série vient de l'historique mensuel (HA agrège côté serveur, la
        réponse n'a que quelques lignes par série), puis la dernière heure exacte d'une requête horaire
        sur ce mois, une requête par mois de départ : une série arrêtée depuis longtemps n'alourdit pas
        celle d'une série arrêtée récemment. Une série absente de l'historique mensuel n'a jamais eu de
        ligne (création à vide) : elle part de 0. `known_ids` : toutes les séries des PDL importés.
        """
        known_ids = set(known_ids)
        monthly = await self._ws_send_and_receive(
            ws,
            {
                "type": "recorder/statistics_during_period",
                "start_time": datetime(2010, 1, 1, tzinfo=tz).isoformat(),
                "statistic_ids": statistic_ids,
                "period": "month",
                "types": ["sum"],
            },
            msg_id=2,
        )
        if not monthly.get("success", True):
            return f"Recherche mensuelle impossible pour {len(statistic_ids)} statistiques : {monthly.get('error')}"

        ids_by_month: dict[datetime, list[str]] = defaultdict(list)
        for stat_id, months in self._rows_by_statistic(monthly.get("result") or {}, tz).items():
            ids_by_month[months[-1][0]].append(stat_id)

        for msg_id, (month_start, ids) in enumerate(sorted(ids_by_month.items()), start=3):
            hourly = await self._ws_send_and_receive(
                ws,
                {
                    "type": "recorder/statistics_during_period",
                    "start_time": month_start.isoformat(),
                    # Avec l'autre période : ses heures d'avant la fenêtre récente servent à _hours_in_other_period
                    "statistic_ids": sorted({*ids, *self._other_period_ids(ids)} & known_ids),
                    "period": "hour",
                },
                msg_id=msg_id,
            )
            if not hourly.get("success", True):
                return f"Recherche horaire depuis {month_start.date()} impossible pour {ids} : {hourly.get('error')}"

            rows_by_id = self._rows_by_statistic(hourly.get("result") or {}, tz)
            for stat_id, values in self._values_by_statistic(hourly.get("result") or {}, tz).items():
                self._written_values[stat_id] = values | self._written_values.get(stat_id, {})
            for stat_id in ids:
                rows = rows_by_id.get(stat_id)
                if not rows:
                    return f"Aucune heure de {stat_id} depuis {month_start.date()} malgré son historique mensuel"
                self._set_resume_point(stat_id, rows[-1], last_dates, last_sums)

        found = [stat_id for stat_id in statistic_ids if stat_id in last_dates]
        logger.info(f"[HA-WS] {len(found)}/{len(statistic_ids)} statistics resumed beyond the recent window: {found}")
        return None

    @staticmethod
    def _extract_per_pdl_state(
        prefix: str,
        pdl: str,
        last_sums_raw: dict[str, float],
        last_dates_raw: dict[str, str],
    ) -> tuple[dict[str, float], dict[str, float], float, dict[str, datetime], dict[str, datetime], datetime | None]:
        """Répartit les points de reprise (statistic_id → somme, date) d'un PDL par catégorie

        Chaque série a son propre point de reprise : la consommation et le coût d'un même tarif ne
        s'arrêtent pas forcément à la même heure (import interrompu, jour Zen Flex rattrapé, offre
        choisie après coup).

        Returns:
            (init_consumption_sums, init_cost_sums, init_production_sum,
             last_dates_by_consumption_tariff, last_dates_by_cost_tariff, last_date_production)
        """
        consumption_prefix = f"{prefix}:consumption_{pdl}_"
        cost_prefix = f"{prefix}:cost_{pdl}_"
        production_id = f"{prefix}:production_{pdl}"

        init_consumption: dict[str, float] = {}
        init_cost: dict[str, float] = {}
        init_production = 0.0
        last_dates_consumption: dict[str, datetime] = {}
        last_dates_cost: dict[str, datetime] = {}
        last_date_production: datetime | None = None

        for stat_id, sum_v in last_sums_raw.items():
            if stat_id.startswith(consumption_prefix):
                init_consumption[stat_id[len(consumption_prefix):]] = sum_v
            elif stat_id.startswith(cost_prefix):
                init_cost[stat_id[len(cost_prefix):]] = sum_v
            elif stat_id == production_id:
                init_production = sum_v

        for stat_id, date_str in last_dates_raw.items():
            try:
                parsed = datetime.fromisoformat(date_str)
            except (TypeError, ValueError):
                continue
            if stat_id.startswith(consumption_prefix):
                last_dates_consumption[stat_id[len(consumption_prefix):]] = parsed
            elif stat_id.startswith(cost_prefix):
                last_dates_cost[stat_id[len(cost_prefix):]] = parsed
            elif stat_id == production_id:
                last_date_production = parsed

        return (
            init_consumption, init_cost, init_production, last_dates_consumption, last_dates_cost, last_date_production
        )

    @staticmethod
    def _continue_series(
        stats: list[dict[str, Any]],
        resume: datetime | None = None,
        initial_sum: float = 0.0,
        digits: int = 3,
        written: Collection[datetime] = (),
    ) -> list[dict[str, Any]]:
        """Heures postérieures au point de reprise, la somme prolongeant celle de HA à ce point

        `stats` est une série complète (somme cumulée depuis 0 sur la période lue) : la somme émise est
        initial_sum + (somme de l'heure - somme au point de reprise). La différence de deux cumuls
        arrondis ne cumule pas les arrondis des `state` (ex. un relevé quotidien découpé en 24).
        `written` : heures UTC déjà dans les séries d'un ancien découpage (cf. _old_split_hours) ou dans l'autre période
        (cf. _hours_in_other_period), ni réécrites ni sommées.
        """
        base = previous = 0.0
        continued: list[dict[str, Any]] = []
        for stat in stats:
            start = datetime.fromisoformat(stat["start"])
            if resume is not None and start <= resume:
                base = stat["sum"]
            elif start.astimezone(UTC) in written:
                base += stat["sum"] - previous
            else:
                continued.append({**stat, "sum": round(initial_sum + stat["sum"] - base, digits)})
            previous = stat["sum"]
        return continued

    def _hours_in_other_period(
        self, pdl: str, category: str, points: dict[str, datetime], hours: dict[str, list[dict[str, Any]]]
    ) -> dict[str, set[datetime]]:
        """Heures UTC à ne pas écrire dans hc (ou hp) : leur énergie est déjà entière dans l'autre série (MED-311)

        Chaque série reprend à SA dernière heure. Quand la répartition change (nouvelle règle d'une offre, plages
        modifiées), une heure rangée hier en HP peut passer en HC, après le point de reprise de HC : elle serait
        comptée deux fois. Sa présence dans l'autre série ne suffit pas à l'écarter : une heure à cheval (plage
        23h32-5h32) a une part dans chacune, et la part refusée par HA doit être rattrapée. Pour elle, l'énergie déjà
        écrite tranche : plus proche de l'heure entière que de la part de l'autre série selon la répartition actuelle, elle est
        complète. Le coût se décide sur cette énergie aussi, jamais en euros : les prix changent avec la règle.

        `points` : points de reprise de la catégorie, vides pour un import complet (rien n'est à écarter).
        `hours` : séries de consommation de la période relue, selon la répartition actuelle.
        """
        if not points or not {"hc", "hp"} <= hours.keys():
            return {}
        prefix = self.config.get("statistic_id_prefix", "myelectricaldata")
        kwh = {
            tag: {datetime.fromisoformat(stat["start"]).astimezone(UTC): stat["state"] for stat in hours[tag]}
            for tag in ("hc", "hp")
        }
        complete: dict[str, set[datetime]] = {}
        for tag, other in (("hc", "hp"), ("hp", "hc")):
            exported = self._written_values.get(f"{prefix}:{category}_{pdl}_{other}", {})
            energy = self._written_values.get(f"{prefix}:consumption_{pdl}_{other}", {})
            complete[tag] = set()
            for hour in exported.keys() & kwh[tag].keys():
                share = kwh[other].get(hour, 0.0)
                written = energy.get(hour)
                if written is None or hour not in kwh[other]:
                    # Heure que la répartition actuelle ne donne pas à l'autre série : elle vient de l'ancienne, entière,
                    # même si son énergie a changé depuis (courbe arrivée après le relevé quotidien)
                    whole = share == 0 and written != 0
                else:
                    whole = abs(written - share - kwh[tag][hour]) < abs(written - share)
                if whole:
                    complete[tag].add(hour)
        return complete

    def _zen_flex_by_day_type(self, profile: Any) -> bool:
        """Six séries type de jour × HC/HP pour ce PDL ? Offre Zen Flex et option energy_zen_flex_day_types

        Désactivée par défaut : les séries hc / hp déjà choisies dans le panneau Énergie restent alimentées.
        """
        return bool(profile.zen_flex and self.config.get("energy_zen_flex_day_types", False))

    def _profile_tariff_tags(self, profile: Any) -> set[str]:
        """Séries de consommation (et de coût) du profil tarifaire actuel"""
        if self._zen_flex_by_day_type(profile):
            return set(ZEN_FLEX_SERIES)
        if profile.family == "TEMPO":
            return {f"{color}_{period}" for color in ("blue", "white", "red") for period in ("hc", "hp")}
        if profile.family == "HC_HP":
            return {"hc", "hp"}
        return {"base"}

    def _other_split(self, profile: Any, tags: Iterable[str]) -> set[str]:
        """Parmi `tags`, les séries d'un autre découpage que l'actuel (base ou hc / hp après un passage en Tempo…)

        Offre Zen Flex : hc / hp et les six séries par type de jour ne sont pas deux découpages étrangers, le
        passage de l'un à l'autre a ses propres règles de reprise (_resume_after_switch, _incremental_since).
        """
        known = self._profile_tariff_tags(profile)
        if profile.zen_flex:
            known |= {"hc", "hp", *ZEN_FLEX_SERIES}
        return set(tags) - known

    def _old_split_end(self, pdl: str, category: str, points: dict[str, datetime]) -> datetime:
        """Heure jusqu'à laquelle un ancien découpage est complet dans HA, d'après ses points de reprise

        Sa dernière heure, sauf si une période (HC ou HP) s'arrête plus tôt : lot refusé par HA, ou simple week-end
        entièrement creux. Les deux ne se distinguent que par les heures écrites (_old_split_hours) : la reprise part
        alors de la période en retard. Au-delà de la fenêtre lue heure par heure : la dernière heure.
        """
        last = max(points, key=lambda tag: points[tag])
        splits = ({"hc", "hp"}, set(ZEN_FLEX_SERIES), set(TEMPO_PRICES))
        split = next((tags for tags in splits if last in tags), {last})
        by_period: dict[str, tuple[datetime, str]] = {}
        for tag in split & points.keys():
            period = tag.rsplit("_", 1)[-1]
            by_period[period] = max(by_period.get(period, (points[tag], tag)), (points[tag], tag))
        end, tag = min(by_period.values())
        prefix = self.config.get("statistic_id_prefix", "myelectricaldata")
        return end if f"{prefix}:{category}_{pdl}_{tag}" in self._recent_hours else points[last]

    async def _old_split_hours(
        self, db: AsyncSession, pdl: str, category: str, points: dict[str, datetime]
    ) -> set[datetime]:
        """Heures UTC déjà écrites dans un autre découpage, à ne pas réécrire au premier import du découpage actuel

        Vide ensuite : une série qui a ses propres points reprend à son dernier (cf. _resume_after_switch).
        """
        if not points:
            return set()
        profile, _, _ = await self._get_pdl_contract_info(db, pdl)
        if self._profile_tariff_tags(profile) & points.keys():
            return set()
        prefix = self.config.get("statistic_id_prefix", "myelectricaldata")
        return {
            hour
            for tag in self._other_split(profile, points)
            for hour in self._recent_hours.get(f"{prefix}:{category}_{pdl}_{tag}", ())
        }

    async def _resume_after_switch(
        self, db: AsyncSession, pdl: str, last_consumption: dict[str, datetime], last_cost: dict[str, datetime]
    ) -> tuple[dict[str, datetime], dict[str, datetime]]:
        """Points de reprise (consommation, coût) après un changement de découpage, sans heure comptée deux fois

        La base est relue depuis le début du jour de reprise : sans plancher, une série encore sans point
        réécrirait les heures de ce jour déjà exportées dans l'ancien découpage. Le plancher vaut aussi aux
        imports suivants, pour une couleur Tempo vue plus tard.

        - Autre découpage (base, hc / hp, Tempo, issue #294) : la dernière heure de l'ancien, toutes séries
          confondues, car les plages changent aussi. Au premier import, l'heure où l'ancien est encore complet
          (_old_split_end), ses heures écrites ensuite étant écartées une à une (_old_split_hours). Retour à un
          découpage déjà exporté : ses séries rattrapent la période depuis leur dernier point, une série sans point
          part alors du plus avancé d'entre eux.
        - Séries Zen Flex par type de jour après hc / hp : la dernière heure de la même période. Option coupée puis
          réactivée, hc / hp a rattrapé la période d'avant : le plancher est alors la dernière heure des séries par
          type de jour, pour qu'un type apparu entre-temps retrouve ses heures.

        À appliquer APRÈS _incremental_since : ce ne sont pas des heures écrites, elles ne datent pas la relecture.
        """
        if not (last_consumption or last_cost):
            return last_consumption, last_cost
        profile, _, _ = await self._get_pdl_contract_info(db, pdl)
        tags = self._profile_tariff_tags(profile)
        by_day_type = self._zen_flex_by_day_type(profile)

        def with_floors(category: str, points: dict[str, datetime]) -> dict[str, datetime]:
            own = [point for tag, point in points.items() if tag in tags]
            floors: dict[str, datetime] = {}
            others = {tag: points[tag] for tag in self._other_split(profile, points)}
            if others:
                last = max(others.values())
                floors = dict.fromkeys(tags, min(last, max(own)) if own else self._old_split_end(pdl, category, others))
                if own and max(own) > last:
                    # Bascule faite : un point écrit avant la fin de l'ancien découpage (heure rattrapée) ne fait pas
                    # repartir sa série avant cette fin, les heures suivantes y sont déjà
                    points = {tag: max(point, last) if tag in tags else point for tag, point in points.items()}
            if by_day_type:
                floors |= {
                    tag: min([points[period], max(own)]) if own else points[period]
                    for tag in ZEN_FLEX_SERIES
                    if (period := tag.rsplit("_", 1)[-1]) in points
                }
            return {**floors, **points}

        return with_floors("consumption", last_consumption), with_floors("cost", last_cost)

    async def _split_changed(self, db: AsyncSession, pdl: str, last_consumption: dict[str, datetime]) -> bool:
        """Import différentiel : le découpage actuel succède-t-il à un autre, plus avancé que lui dans HA ?

        Pas seulement « aucune série actuelle » : un export passé entre le choix d'une offre et une synchro a pu en
        écrire quelques heures (issue #294).
        """
        if not last_consumption:
            return False
        profile, _, _ = await self._get_pdl_contract_info(db, pdl)
        others = [last_consumption[tag] for tag in self._other_split(profile, last_consumption)]
        own = [point for tag, point in last_consumption.items() if tag in self._profile_tariff_tags(profile)]
        return bool(others) and (not own or max(others) > max(own))

    async def _splits_replaced_by_full_import(self, db: AsyncSession, usage_point_ids: list[str]) -> set[str]:
        """PDL dont un import complet remplace les séries par un autre découpage, lu dans HA AVANT l'effacement

        Même règle que l'import différentiel (_split_changed) : quelques points du découpage actuel ne cachent pas un
        panneau Énergie resté sur l'autre, et un changement déjà annoncé ne l'est pas deux fois.
        Lecture en échec : aucun. L'import continue, seul l'avertissement manque.
        """
        prefix = self.config.get("statistic_id_prefix", "myelectricaldata")
        last_dates_raw = (await self.get_last_statistic_dates(usage_point_ids)).get("last_dates") or {}
        return {
            pdl
            for pdl in usage_point_ids
            if await self._split_changed(db, pdl, self._extract_per_pdl_state(prefix, pdl, {}, last_dates_raw)[3])
        }

    def _warn_series_change(self, prefix: str, pdl: str, tags: Iterable[str], *, full: bool) -> None:
        """Avertit que le panneau Énergie de Home Assistant pointe sur d'anciennes séries (issue #294)

        Une fois par changement. Gardé à part (clé `series_changes`), pour rester affiché dans la page Home
        Assistant jusqu'à sa fermeture : un import planifié ne laisse ses avertissements que dans les logs.
        Import différentiel : retenu jusqu'à la première heure acceptée par HA (_confirm_series_change), les nouvelles
        séries n'existent pas avant. Import complet : tout de suite, les anciennes séries sont déjà effacées.
        """
        names = ", ".join(f"{prefix}:consumption_{pdl}_{tag}" for tag in sorted(tags))
        message = (
            f"{pdl} : l'offre choisie change les séries du panneau Énergie. Nouvelles séries de consommation : {names} "
            f"(et {prefix}:cost_{pdl}_… pour les coûts). Dans Home Assistant, Paramètres > Tableaux de bord > Énergie, "
            "sélectionnez-les à la place des anciennes, sans garder les deux. "
        ) + (
            "Les anciennes séries ont été effacées, l'historique est dans les nouvelles"
            if full
            else "Les anciennes séries gardent leur historique mais ne sont plus alimentées. Pour reprendre tout "
            "l'historique et ses coûts dans les nouvelles, relancer un import Complet, qui efface les anciennes"
        )
        if full:
            self._publish_series_change(pdl, message)
        else:
            self._pending_series_changes[f"{prefix}:consumption_{pdl}_"] = (pdl, message)

    def _publish_series_change(self, pdl: str, message: str) -> None:
        self._warn(message)
        self._series_changes[pdl] = message

    def _confirm_series_change(self, statistic_id: str) -> None:
        """HA vient d'accepter des heures de cette série : l'avertissement en attente de son PDL devient vrai"""
        for series_prefix in [p for p in self._pending_series_changes if statistic_id.startswith(p)]:
            self._publish_series_change(*self._pending_series_changes.pop(series_prefix))

    @staticmethod
    async def _has_consumption_records(db: AsyncSession, pdl: str) -> bool:
        """Au moins un relevé de consommation du PDL en base ? Même à 0, il donne des heures à l'export"""
        from ...models.client_mode import ConsumptionData

        result = await db.execute(select(ConsumptionData.id).where(ConsumptionData.usage_point_id == pdl).limit(1))
        return result.first() is not None

    async def _incremental_since(
        self,
        db: AsyncSession,
        pdl: str,
        last_consumption: dict[str, datetime],
        last_cost: dict[str, datetime],
        last_production: datetime | None,
        last_total_cost: datetime | None = None,
        has_consumption: bool = True,
    ) -> datetime | None:
        """Date de relecture de la base pour un PDL : le plus ancien point de reprise de SES séries

        Seules comptent les séries du profil tarifaire actuel, le coût total et la production : une
        série d'un ancien profil (hc/hp après un passage en Tempo) ne fait pas relire toute la base à
        chaque import. Des coûts par tarif sans coût total (séries d'avant ce coût, ou import du total
        en échec dès le premier) : tout l'historique est relu, pour que le total rattrape le sien.
        Des relevés de consommation en base mais aucune heure dans HA, dans aucun découpage (calendrier Tempo ou
        Zen Flex encore inconnu à l'import complet) : tout est relu aussi, sinon la production, seule à avoir
        avancé, ferait perdre l'historique de consommation. Jamais pour un PDL production seule (`has_consumption`
        faux), dont les points de consommation sont écartés par l'appelant. Pointe Mobile sans aucun coût dans HA
        (calendrier Tempo vide aux imports précédents) : tout est relu, pour chiffrer l'historique déjà exporté.
        Aucune série de consommation du profil actuel dans HA, mais celles d'un autre découpage (premier import après
        un changement) : la relecture ne part jamais après leur dernière heure complète, sinon une production plus avancée
        ferait sauter les jours d'entre-deux. Option energy_zen_flex_day_types :
        - activée après hc / hp : chacune de ces deux séries compte, consommation et coût (cf. _resume_after_switch) ;
        - coupée sans que hc / hp aient jamais existé : tout est relu, elles reçoivent l'historique des six séries.
        None : tout l'historique est importé.
        """
        if not (last_consumption or last_cost or last_production):
            return None
        if has_consumption and not last_consumption and await self._has_consumption_records(db, pdl):
            return None
        profile, ranges, _ = await self._get_pdl_contract_info(db, pdl)
        if (
            last_consumption
            and not last_cost
            and last_total_cost is None
            and isinstance(ranges, OfferRanges)
            and ranges.rule.two_seasons
            and await self._has_mobile_peak(db, pdl)
        ):
            return None
        tags = self._profile_tariff_tags(profile)
        first_switch = bool(last_consumption) and not tags & last_consumption.keys()
        if first_switch and profile.zen_flex and tags == {"hc", "hp"} and ZEN_FLEX_SERIES.keys() & last_consumption.keys():
            return None
        if first_switch and self._zen_flex_by_day_type(profile):
            tags |= {"hc", "hp"}
        cost_points = [d for tag, d in last_cost.items() if tag in tags]
        if cost_points and last_total_cost is None:
            return None
        points = [d for tag, d in last_consumption.items() if tag in tags] + cost_points
        if last_total_cost is not None:
            points.append(last_total_cost)
        if last_production is not None:
            points.append(last_production)
        if points and first_switch:
            # Ancien découpage en retard, en consommation ou en coût (lots refusés par HA) : rattrapé
            points.append(self._old_split_end(pdl, "consumption", last_consumption))
            if last_cost:
                points.append(self._old_split_end(pdl, "cost", last_cost))
        return min(points) if points else None

    async def clear_statistics(self, statistic_ids: list[str] | None = None) -> dict[str, Any]:
        """Clear statistics from Home Assistant

        Uses WebSocket API: recorder/clear_statistics

        Args:
            statistic_ids: List of statistic IDs to clear (None = all with prefix)

        Returns:
            Dict with operation result
        """
        if not self._has_websocket_config():
            return {
                "success": False,
                "message": "Configuration WebSocket manquante (ha_url, ha_token)",
            }

        prefix = self.config.get("statistic_id_prefix", "myelectricaldata")

        # If no specific IDs provided, get all with prefix
        if statistic_ids is None:
            list_result = await self.list_statistics(prefix)
            if not list_result.get("success"):
                return list_result
            statistic_ids = list_result.get("statistic_ids", [])

        if not statistic_ids:
            return {
                "success": True,
                "message": "Aucune statistique à supprimer",
                "cleared_count": 0,
            }

        token = self.config.get("ha_token")

        try:
            async with self._ws_connect() as ws:
                # Auth
                auth_req = json.loads(await ws.recv())
                if auth_req.get("type") != "auth_required":
                    return {"success": False, "message": "Unexpected HA response"}

                await ws.send(json.dumps({"type": "auth", "access_token": token}))
                auth_result = json.loads(await ws.recv())

                self._ha_version = auth_result.get("ha_version") or self._ha_version
                if auth_result.get("type") != "auth_ok":
                    return {
                        "success": False,
                        "message": f"Authentification échouée: {auth_result.get('message', 'Unknown error')}",
                    }

                # Clear statistics
                response = await self._ws_send_and_receive(
                    ws,
                    {
                        "type": "recorder/clear_statistics",
                        "statistic_ids": statistic_ids,
                    },
                    msg_id=1,
                )

                if not response.get("success", True):
                    return {
                        "success": False,
                        "message": response.get("error", {}).get("message", "Unknown error"),
                    }

                logger.info(f"[HA-WS] Cleared {len(statistic_ids)} statistics")

                return {
                    "success": True,
                    "message": f"{len(statistic_ids)} statistiques supprimées",
                    "cleared_count": len(statistic_ids),
                    "statistic_ids": statistic_ids,
                }

        except Exception as e:
            logger.error(f"[HA-WS] Failed to clear statistics: {e}")
            return {
                "success": False,
                "message": f"Erreur: {str(e)}",
            }

    async def _pdls_without_calendar(self, db: AsyncSession, usage_point_ids: list[str]) -> set[str]:
        """PDL dont un import complet n'écrirait ni consommation ni coût, faute de calendrier local (MED-286)

        - Tempo : aucune couleur connue (cf. _get_consumption_statistics_by_tariff). Un calendrier non vide mais
          arrêté avant le premier relevé n'est pas traité ici : l'effacement reste entier ;
        - Zen Flex par type de jour : jour du premier relevé absent du calendrier. Un relevé d'avant l'offre
          (compté en Éco) ou un trou plus tard n'en font pas partie : l'import écrit alors une partie des heures,
          qui compteraient deux fois à côté d'un historique conservé ;
        - EJP : jour du premier relevé inconnu, calendrier vide et au moins un relevé d'hiver, ou trou qui arrêterait
          l'import plus de EJP_TAIL_DAYS avant le dernier relevé, après avoir effacé la suite.
        """
        from ...models.client_mode import ConsumptionData
        from ...models.tempo_day import TempoDay

        tempo_pdls: set[str] = set()
        waiting: set[str] = set()
        for pdl in usage_point_ids:
            profile, ranges, _ = await self._get_pdl_contract_info(db, pdl)
            if profile.family == "TEMPO":
                tempo_pdls.add(pdl)
            elif isinstance(ranges, EjpRanges):
                days = (
                    await db.execute(select(ConsumptionData.date).where(ConsumptionData.usage_point_id == pdl).distinct())
                ).scalars().all()
                stop = min(filter(ranges.is_pending, days), default=None)  # L'import s'arrêterait à ce jour
                if stop and (stop == min(days) or not ranges.calendar or (max(days) - stop).days > EJP_TAIL_DAYS):
                    waiting.add(pdl)
            elif self._zen_flex_by_day_type(profile):
                first = (
                    await db.execute(select(func.min(ConsumptionData.date)).where(ConsumptionData.usage_point_id == pdl))
                ).scalar()
                if first and first >= ZEN_FLEX_OFFER_START and not await self._get_zen_flex_days(db, first, first):
                    waiting.add(pdl)
        if tempo_pdls and (await db.execute(select(TempoDay.id).limit(1))).first() is None:
            waiting |= tempo_pdls
        return waiting

    def _without_preserved(self, pdl: str, hours: dict[str, list[dict[str, Any]]]) -> dict[str, list[dict[str, Any]]]:
        """Heures à importer pour un PDL dont l'historique vient d'être épargné : aucune (MED-286)

        Le calendrier peut se remplir entre l'effacement et la lecture (synchro en parallèle), ou n'avoir qu'un trou
        (EJP) : écrire ces heures à côté de l'historique conservé en compterait deux fois.
        """
        if not any(hours.values()):
            return hours
        self._warn(
            f"{pdl} : calendrier incomplet au début de l'import, ni consommation ni coût importés. L'historique déjà "
            "présent dans Home Assistant est conservé. Relancer un import Complet une fois le calendrier synchronisé"
        )
        return {}

    async def _clear_for_full_import(self, not_rewritten: set[str]) -> dict[str, Any]:
        """Efface les statistiques du préfixe avant un import complet, sauf la consommation et le coût des PDL
        de not_rewritten : l'import ne les réécrit pas, les effacer en détruirait l'historique

        not_rewritten : PDL production seule (#234) et PDL sans calendrier Tempo, Zen Flex ou EJP (MED-286).
        Sans aucun des deux, c'est l'effacement du préfixe entier.
        """
        if not not_rewritten:
            return await self.clear_statistics()
        prefix = self.config.get("statistic_id_prefix", "myelectricaldata")
        listing = await self.list_statistics(prefix)
        if not listing.get("success"):
            return listing
        # Motif des séries d'un PDL : celui de _statistic_belongs_to (consommation et coût par tarif, coût total,
        # production). Seule la production de ces PDL est effacée, l'import la réécrit ; le reste est épargné.
        # Une liste vide est sans effet (clear_statistics n'efface le préfixe entier que pour None)
        pdls = list(not_rewritten)
        rewritten = {f"{prefix}:production_{pdl}" for pdl in pdls}
        return await self.clear_statistics(
            [
                stat_id
                for stat_id in listing.get("statistic_ids", [])
                if stat_id in rewritten or not self._statistic_belongs_to(prefix, stat_id, pdls)
            ]
        )

    async def _read_incremental_state(
        self, usage_point_ids: list[str]
    ) -> tuple[str | None, dict[str, float], dict[str, str], datetime | None]:
        """État HA de l'import différentiel : (erreur, sommes, dates de reprise, plus ancien point)

        Une erreur de lecture arrête l'import différentiel : se replier sur un import complet
        réécrirait tout depuis 0 par-dessus les séries existantes, sans les supprimer. Sans aucune
        statistique, le plus ancien point est None et l'import devient complet.
        """
        result = await self.get_last_statistic_dates(usage_point_ids=usage_point_ids)
        if not result.get("success"):
            error = f"Lecture des statistiques Home Assistant impossible, import différentiel interrompu : {result.get('message')}"
            logger.error(f"[HA-WS] {error}")
            return error, {}, {}, None
        oldest = result.get("oldest_date")
        return (
            None,
            result.get("last_sums") or {},
            result.get("last_dates") or {},
            datetime.fromisoformat(oldest) if oldest else None,
        )

    async def _read_exported_days(self, usage_point_ids: list[str]) -> dict[str, set[date]] | None:
        """Jours (Paris) déjà présents dans chaque série de consommation et de production, None si illisibles (MED-328)

        À appeler AVANT l'effacement d'un import complet : les anciennes versions de Home Assistant effacent en
        arrière-plan, une lecture faite juste après y verrait encore l'ancien historique (cf. _forget_cleared).
        Lecture par heure, sur tout l'historique : par jour, Home Assistant découperait selon SON fuseau et
        pourrait cacher un trou d'un jour. Une requête par PDL, pour borner la taille des réponses.
        """
        prefix = self.config.get("statistic_id_prefix", "myelectricaldata")
        tz_paris = ZoneInfo("Europe/Paris")
        try:
            async with asyncio.timeout(self._HISTORY_TIMEOUT_S):
                listing = await self.list_statistics(prefix)
        except TimeoutError:
            logger.warning("[HA-WS] Séries de Home Assistant illisibles pour le contrôle des jours : délai dépassé")
            return None
        if not listing.get("success"):
            return None
        self._foreign_series = any(
            stat_id.startswith((f"{prefix}:consumption_", f"{prefix}:production_"))
            and not self._statistic_belongs_to(prefix, stat_id, usage_point_ids)
            for stat_id in listing.get("statistic_ids", [])
        )
        ids_by_pdl = {
            pdl: [
                stat_id
                for stat_id in listing.get("statistic_ids", [])
                if stat_id.startswith(f"{prefix}:consumption_{pdl}_") or stat_id == f"{prefix}:production_{pdl}"
            ]
            for pdl in usage_point_ids
        }
        ids_by_pdl = {pdl: ids for pdl, ids in ids_by_pdl.items() if ids}
        exported: dict[str, set[date]] = {}
        if not ids_by_pdl:
            return exported
        try:
            async with self._ws_connect() as ws:
                # open_timeout ne couvre que l'ouverture : un serveur muet retiendrait l'import
                async with asyncio.timeout(self._WS_TEST_TIMEOUT_S):
                    await ws.recv()  # auth_required
                    await ws.send(json.dumps({"type": "auth", "access_token": self.config.get("ha_token")}))
                    if json.loads(await ws.recv()).get("type") != "auth_ok":
                        return None
                for msg_id, ids in enumerate(ids_by_pdl.values(), start=1):
                    response = await self._ws_send_and_receive(
                        ws,
                        {
                            "type": "recorder/statistics_during_period",
                            "start_time": datetime(2010, 1, 1, tzinfo=tz_paris).isoformat(),
                            "statistic_ids": ids,
                            "period": "hour",
                            "types": ["state"],
                        },
                        msg_id=msg_id,
                        timeout=self._HISTORY_TIMEOUT_S,
                    )
                    if not response.get("success", True):
                        logger.warning(f"[HA-WS] Historique illisible pour le contrôle des jours : {response.get('error')}")
                        return None
                    for stat_id, rows in (response.get("result") or {}).items():
                        starts = (self._parse_ha_timestamp(row.get("start"), tz_paris) for row in rows)
                        exported[stat_id] = {start.astimezone(tz_paris).date() for start in starts if start}
        except Exception as e:
            logger.warning(f"[HA-WS] Historique illisible pour le contrôle des jours : {e}")
            return None
        return exported

    async def _read_local_days(self, db: AsyncSession, pdl: str, has_consumption: bool) -> dict[str, LocalDays] | None:
        """Jours en base d'un PDL (cf. read_local_days), None si illisibles : le PDL est signalé, l'import continue"""
        try:
            return await read_local_days(db, pdl, has_consumption=has_consumption)
        except Exception as e:
            logger.warning(f"[HA-WS] {pdl} : jours en base illisibles : {e}")
            return None

    @staticmethod
    def _forget_cleared(exported: dict[str, set[date]] | None, clear_result: dict[str, Any]) -> None:
        """Retire les séries que Home Assistant vient d'effacer ; un effacement refusé ne retire rien"""
        for stat_id in clear_result.get("statistic_ids") or () if clear_result.get("success") else ():
            if exported:
                exported.pop(stat_id, None)

    def _note_accepted_days(self, statistic_id: str, stats: list[dict[str, Any]]) -> None:
        """Jours d'un lot accepté par Home Assistant, qui l'écrit en différé : le relire aussitôt les manquerait"""
        accepted = getattr(self, "_accepted_days", None)
        if accepted is not None:
            accepted.setdefault(statistic_id, set()).update(self._days_of(stats))

    @staticmethod
    def _days_of(stats: Iterable[dict[str, Any]]) -> set[date]:
        """Jours d'une série produite par l'exporteur (`start` à l'heure de Paris)"""
        return {date.fromisoformat(day) for day in {stat["start"][:10] for stat in stats}}

    async def _full_import_consumption_days(self, db: AsyncSession, pdl: str) -> set[date]:
        """Jours de consommation qu'un import Complet écrirait

        Relus depuis le début : un trou du calendrier arrête l'export pour tous les jours qui le suivent.
        """
        # Relecture de contrôle : ses avertissements de calendrier sont ceux de l'import, déjà donnés
        warnings, self._export_warnings = self._export_warnings, []
        try:
            hours = await self._get_consumption_statistics_by_tariff(db, pdl)
        finally:
            self._export_warnings = warnings
        return {day for stats in hours.values() for day in self._days_of(stats)}

    async def _report_days(
        self,
        db: AsyncSession,
        results: dict[str, Any],
        exported: dict[str, set[date]] | None,
        checks: dict[str, tuple[dict[str, LocalDays] | None, set[date], datetime | None]],
        shared: set[str],
    ) -> None:
        """Complète le résultat d'un import avec les jours qui manquent dans Home Assistant (MED-328)

        Dernier geste d'un import déjà écrit : un contrôle en échec est signalé, il ne fait pas échouer l'import.
        """
        # Liste (le résultat part en JSON) des partagés du début : store_day_report en a besoin (MED-330)
        results["shared_pdls"] = sorted(shared)
        try:
            await self._fill_day_report(db, results, exported, checks, shared)
        except Exception as e:
            logger.exception("[HA-WS] Contrôle des jours manquants en échec")
            message = f"Vérification des jours manquants impossible : {e}"
            self._warn(message)
            results.update(incomplete=True, notices=[], day_report={"warnings": [message], "notices": []})

    def _days_in_ha(self, exported: dict[str, set[date]], data_type: str, pdl: str) -> set[date]:
        """Jours d'un PDL dans Home Assistant après l'import, toutes séries confondues"""
        series = f"{self.config.get('statistic_id_prefix', 'myelectricaldata')}:{data_type}_{pdl}"
        return {
            day
            for source in (exported, self._accepted_days)
            for stat_id, stat_days in source.items()
            if stat_id == series or stat_id.startswith(f"{series}_")
            for day in stat_days
        }

    async def _fill_day_report(
        self,
        db: AsyncSession,
        results: dict[str, Any],
        exported: dict[str, set[date]] | None,
        checks: dict[str, tuple[dict[str, LocalDays] | None, set[date], datetime | None]],
        shared: set[str],
    ) -> None:
        """Écrit le constat des jours dans le résultat de l'import

        `missing_days` (dates par PDL et type), `notices`, `incomplete` et `day_report`, le constat à garder pour la page.
        Jamais dans `errors` : l'import a réussi.

        Ce qui n'a pas pu être vérifié est un avertissement et rend l'import incomplet : le constat remplace le précédent,
        une alerte encore vraie disparaîtrait sinon derrière un succès.

        `checks` : par PDL, (jours en base, jours produits par l'import, date depuis laquelle la base a été relue).
        `shared` : PDL partagés au début de l'import, écartés du constat s'ils ont été retirés depuis.
        """
        from ...models.client_mode import ProductionData

        today = self._now().date()
        unverified: list[str] = []
        if exported is None:
            unverified.append(
                "Vérification de l'historique de Home Assistant impossible : les jours présents en base mais absents du "
                "panneau Énergie n'ont pas pu être recherchés"
            )
        reports: dict[str, dict[str, DayReport]] = {}
        # Jours d'avant la relecture supposés exportables, faute d'absent : à recalculer avant de conseiller un Complet
        assumed: dict[str, tuple[LocalDays, set[date]]] = {}
        for pdl, (local_days, produced, since) in checks.items():
            if local_days is None:
                unverified.append(f"{pdl} : vérification des jours manquants impossible, base locale illisible")
                continue
            reports[pdl] = {}
            for data_type, days in local_days.items():
                in_ha = None if exported is None else self._days_in_ha(exported, data_type, pdl)
                producible = days.base
                if data_type == "consumption":
                    producible = produced
                    if since is not None:
                        # Un Différentiel ne calcule que les heures depuis `since`
                        older = {day for day in days.base if day < since.date()}
                        if in_ha is None or older <= in_ha:
                            producible = produced | older
                            if in_ha is not None:
                                assumed[pdl] = (days, in_ha)
                        else:
                            producible = await self._full_import_consumption_days(db, pdl)
                reports[pdl][data_type] = classify_days(
                    today=today, base_days=days.base, producible_days=producible,
                    empty_days=days.confirmed_empty, ha_days=in_ha, sent_since=since.date() if since else None,
                )

        # Un Complet va être conseillé : compter tout ce qu'il effacerait sans pouvoir le réécrire
        lost_production = 0
        if exported is not None and any(r.full_import for by_type in reports.values() for r in by_type.values()):
            for pdl, (days, in_ha) in assumed.items():
                reports[pdl]["consumption"] = classify_days(
                    today=today, base_days=days.base,
                    producible_days=await self._full_import_consumption_days(db, pdl),
                    empty_days=days.confirmed_empty, ha_days=in_ha,
                )
            for pdl, by_type in reports.items():
                # Production d'un PDL qui n'en a plus : pas contrôlée, mais effacée comme les autres
                if "production" not in by_type and (old := self._days_in_ha(exported, "production", pdl)):
                    lost_production += len(old - await read_base_days(db, pdl, ProductionData))

        # Partage retiré pendant l'import ou ce contrôle : sa base est purgée, ses jours non envoyés ne manquent pas
        # (MED-330). Écarté ici, après les relectures, et avant de compter ce qu'un Complet effacerait
        for pdl in await self._removed_shares(db, shared):
            reports.pop(pdl, None)

        # Un Complet épargnerait l'historique de ces PDL sans rien y écrire (calendrier tarifaire incomplet, cf.
        # _pdls_without_calendar) : ni à conseiller, ni à compter dans ce qu'il effacerait (MED-322)
        for pdl in await self._pdls_without_calendar(db, list(reports)):
            if report := reports[pdl].get("consumption"):
                reports[pdl]["consumption"] = replace(
                    report,
                    full_import=(),
                    withheld=tuple(sorted({*report.withheld, *report.full_import})),
                    erased_by_full_import=(),
                )

        total_erased = lost_production + sum(
            len(r.erased_by_full_import) for by_type in reports.values() for r in by_type.values()
        )
        warnings: list[str] = [*unverified]
        notices: list[str] = []
        for pdl, by_type in reports.items():
            for data_type, report in by_type.items():
                found = report_messages(
                    pdl, data_type, report, total_erased - len(report.erased_by_full_import), self._foreign_series
                )
                warnings += found[0]
                notices += found[1]
        for message in warnings:
            self._warn(message)
        for message in notices:
            logger.info(f"[HA-WS] {message}")
        results["missing_days"] = {
            pdl: {
                data_type: {key: [day.isoformat() for day in days] for key, days in asdict(report).items()}
                for data_type, report in by_type.items()
            }
            for pdl, by_type in reports.items()
        }
        results["notices"] = notices
        results["incomplete"] = bool(warnings)
        results["day_report"] = {"warnings": warnings, "notices": notices}

    async def import_statistics(
        self,
        db: AsyncSession,
        usage_point_ids: list[str],
        clear_first: bool = True,
        sync_delay_ms: int = 500,
        chunk_size: int = 2000,
        incremental: bool = False,
    ) -> dict[str, Any]:
        """Import consumption/production statistics to Home Assistant Energy Dashboard

        Uses WebSocket API: recorder/import_statistics

        Args:
            db: Database session
            usage_point_ids: List of PDL numbers
            clear_first: Clear existing statistics before import (ignored if incremental=True)
            sync_delay_ms: Delay in ms between imports to let HA ingest data (default 10s)
            chunk_size: Number of records per chunk (default 500)
            incremental: If True, only import new data since last import (faster)

        Returns:
            Dict with import results
        """
        if not self._has_websocket_config():
            return {
                "success": False,
                "message": "Configuration WebSocket manquante (ha_url, ha_token)",
            }

        prefix = self.config.get("statistic_id_prefix", "myelectricaldata")

        # Incremental mode: resume point (date and HA sum) of each statistic, see _read_incremental_state
        since_date: datetime | None = None
        last_sums_raw: dict[str, float] = {}
        last_dates_raw: dict[str, str] = {}
        if incremental:
            error, last_sums_raw, last_dates_raw, since_date = await self._read_incremental_state(usage_point_ids)
            if error:
                return {"success": False, "message": error, "consumption": 0, "production": 0, "cost": 0, "errors": [error]}
            if since_date:
                logger.info(f"[HA-WS] Incremental mode: oldest resume point {since_date}")
            else:
                # No existing data for these PDLs: full import, WITHOUT clearing (clear_statistics would
                # delete the series of every PDL of the prefix, including those not imported here)
                logger.info("[HA-WS] No existing statistics found, performing full import")
                incremental = False
                clear_first = False

        # PDL production seule : ni séries de consommation ni coût importés (#234), et l'effacement d'un import
        # complet les épargne (l'historique que l'import ne réécrit plus)
        no_consumption = await self._pdls_without_consumption(db, usage_point_ids)
        # PDL dont l'effacement a épargné l'historique, faute de calendrier : cf. _without_preserved
        preserved: set[str] = set()
        # PDL dont l'import complet change les séries, lus avant l'effacement : cf. _warn_series_change
        replaced: set[str] = set()
        # Jours déjà dans Home Assistant, lus avant l'effacement : cf. _report_days
        exported_days = await self._read_exported_days(usage_point_ids)
        day_checks: dict[str, tuple[dict[str, LocalDays] | None, set[date], datetime | None]] = {}

        # Optionally clear existing statistics (disabled for incremental mode)
        if clear_first and not incremental:
            preserved = await self._pdls_without_calendar(db, usage_point_ids)
            replaced = await self._splits_replaced_by_full_import(db, usage_point_ids)
            clear_result = await self._clear_for_full_import(no_consumption | preserved)
            if not clear_result.get("success"):
                logger.warning(f"[HA-WS] Failed to clear statistics: {clear_result.get('message')}")
            self._forget_cleared(exported_days, clear_result)

        token = self.config.get("ha_token")

        self._export_warnings = []
        self._series_changes: dict[str, str] = {}
        self._pending_series_changes = {}
        self._accepted_days = {}
        results = {
            "consumption": 0,
            "production": 0,
            "cost": 0,
            "errors": [],
            "warnings": self._export_warnings,
            "series_changes": self._series_changes,
        }

        try:
            async with self._ws_connect() as ws:
                # Auth
                auth_req = json.loads(await ws.recv())
                if auth_req.get("type") != "auth_required":
                    return {"success": False, "message": "Unexpected HA response", **results}

                await ws.send(json.dumps({"type": "auth", "access_token": token}))
                auth_result = json.loads(await ws.recv())

                self._ha_version = auth_result.get("ha_version") or self._ha_version
                if auth_result.get("type") != "auth_ok":
                    return {
                        "success": False,
                        "message": f"Authentification échouée: {auth_result.get('message', 'Unknown error')}",
                        **results,
                    }

                msg_id = 1

                # Mapping for human-readable tariff names
                tariff_names = {
                    "base": "BASE",
                    "hc": "Heures Creuses",
                    "hp": "Heures Pleines",
                    "blue_hc": "TEMPO Bleu HC",
                    "blue_hp": "TEMPO Bleu HP",
                    "white_hc": "TEMPO Blanc HC",
                    "white_hp": "TEMPO Blanc HP",
                    "red_hc": "TEMPO Rouge HC",
                    "red_hp": "TEMPO Rouge HP",
                    **ZEN_FLEX_SERIES,
                }

                # Import statistics for each PDL
                mode_str = "incremental" if incremental else "full"
                logger.info(f"[HA-WS] Processing {len(usage_point_ids)} PDLs ({mode_str} mode): {usage_point_ids}")
                shared = await self._shared_pdls(db, usage_point_ids)
                for pdl in usage_point_ids:
                    self._share_gone = partial(self._removed_shares, db, {pdl}) if pdl in shared else None
                    (
                        init_consumption, init_cost, init_production, last_consumption, last_cost, last_production
                    ) = self._extract_per_pdl_state(prefix, pdl, last_sums_raw, last_dates_raw)
                    has_consumption = pdl not in no_consumption
                    if not has_consumption:
                        # PDL production seule (#234) : ses anciennes séries de consommation et de coût restent
                        # dans HA, intactes, mais ne comptent plus pour le point de reprise
                        last_consumption, last_cost = {}, {}
                    # Each PDL reads the database back from the oldest resume point of ITS series
                    pdl_since = await self._incremental_since(
                        db, pdl, last_consumption, last_cost, last_production,
                        self._total_cost_resume(prefix, pdl, last_dates_raw) if has_consumption else None,
                        has_consumption=has_consumption,
                    )
                    split_changed = pdl in replaced or await self._split_changed(db, pdl, last_consumption)
                    old_hours = await self._old_split_hours(db, pdl, "consumption", last_consumption)
                    old_cost_hours = await self._old_split_hours(db, pdl, "cost", last_cost)
                    last_consumption, last_cost = await self._resume_after_switch(db, pdl, last_consumption, last_cost)

                    # Get consumption data by tariff
                    logger.info(f"[HA-WS] Getting consumption data for PDL {pdl}" + (f" (since {pdl_since})" if pdl_since else ""))
                    # Jours en base lus AVANT les heures : un relevé arrivé entre les deux ne passe pas pour retenu
                    local_days = await self._read_local_days(db, pdl, has_consumption)
                    # Consumption read WITHOUT filter: the cost series has its own resume point
                    consumption_hours = (
                        await self._get_consumption_statistics_by_tariff(db, pdl, pdl_since) if has_consumption else {}
                    )
                    if pdl in preserved:
                        consumption_hours = self._without_preserved(pdl, consumption_hours)
                    produced_days = {day for stats in consumption_hours.values() for day in self._days_of(stats)}
                    day_checks[pdl] = (local_days, produced_days, pdl_since)
                    moved_hours = self._hours_in_other_period(pdl, "consumption", last_consumption, consumption_hours)
                    consumption_by_tariff = {
                        tag: self._continue_series(
                            stats, last_consumption.get(tag), init_consumption.get(tag, 0.0),
                            written=old_hours | moved_hours.get(tag, set()),
                        )
                        for tag, stats in consumption_hours.items()
                    }
                    if split_changed and any(consumption_by_tariff.values()):
                        self._warn_series_change(prefix, pdl, consumption_by_tariff, full=not incremental)
                    logger.info(f"[HA-WS] Got {len(consumption_by_tariff)} tariff buckets for {pdl}: {list(consumption_by_tariff.keys())}")

                    for tariff_tag, stats in consumption_by_tariff.items():
                        # Import même si stats est vide pour créer l'entité dans HA
                        # Build statistic_id: myelectricaldata:consumption_{pdl}_{tariff}
                        statistic_id = f"{prefix}:consumption_{pdl}_{tariff_tag}"
                        tariff_name = tariff_names.get(tariff_tag, tariff_tag.upper())

                        # Import in chunks to avoid WebSocket timeout
                        imported, msg_id, chunk_errors = await self._import_stats_in_chunks(
                            ws,
                            stats,
                            {
                                "has_mean": False,
                                "has_sum": True,
                                "statistic_id": statistic_id,
                                "name": f"Consommation {pdl} {tariff_name}",
                                "source": prefix,
                                "unit_of_measurement": "kWh",
                            },
                            msg_id_start=msg_id,
                            chunk_size=chunk_size,
                            sync_delay_ms=sync_delay_ms,
                        )
                        results["consumption"] += imported
                        results["errors"].extend(chunk_errors)
                        if imported > 0:
                            logger.debug(f"[HA-WS] Imported {imported} consumption stats for {pdl} {tariff_tag}")

                    # Get cost data from consumption and energy offer prices
                    logger.info(f"[HA-WS] Calculating costs for PDL {pdl}")
                    cost_by_tariff, total_cost = (
                        await self._cost_series_for_import(
                            db, prefix, pdl, consumption_hours, init_cost, last_cost, last_sums_raw, last_dates_raw,
                            old_cost_hours,
                        )
                        if has_consumption
                        else ({}, [])
                    )

                    for tariff_tag, cost_stats in cost_by_tariff.items():
                        # Import même si cost_stats est vide pour créer l'entité dans HA
                        # Build statistic_id: myelectricaldata:cost_{pdl}_{tariff}
                        statistic_id = f"{prefix}:cost_{pdl}_{tariff_tag}"
                        tariff_name = tariff_names.get(tariff_tag, tariff_tag.upper())

                        # Import in chunks to avoid WebSocket timeout
                        imported, msg_id, chunk_errors = await self._import_stats_in_chunks(
                            ws,
                            cost_stats,
                            {
                                "has_mean": False,
                                "has_sum": True,
                                "statistic_id": statistic_id,
                                "name": f"Coût {pdl} {tariff_name}",
                                "source": prefix,
                                "unit_of_measurement": "EUR",
                            },
                            msg_id_start=msg_id,
                            chunk_size=chunk_size,
                            sync_delay_ms=sync_delay_ms,
                        )
                        results["cost"] += imported
                        results["errors"].extend(chunk_errors)
                        if imported > 0:
                            logger.debug(f"[HA-WS] Imported {imported} cost stats for {pdl} {tariff_tag}")

                    msg_id, cost_errors = await self._import_total_cost_statistics(
                        ws, prefix, pdl, total_cost, msg_id, chunk_size, sync_delay_ms
                    )
                    results["errors"].extend(cost_errors)

                    # Get production data (production has no tariff distinction)
                    # Import même si vide pour créer l'entité dans HA
                    production_stats = await self._get_production_statistics(
                        db, pdl, pdl_since, initial_sum=init_production, last_date=last_production
                    )
                    statistic_id = f"{prefix}:production_{pdl}"

                    # Import in chunks to avoid WebSocket timeout
                    imported, msg_id, chunk_errors = await self._import_stats_in_chunks(
                        ws,
                        production_stats,
                        {
                            "has_mean": False,
                            "has_sum": True,
                            "statistic_id": statistic_id,
                            "name": f"Production {pdl}",
                            "source": prefix,
                            "unit_of_measurement": "kWh",
                        },
                        msg_id_start=msg_id,
                        chunk_size=chunk_size,
                        sync_delay_ms=sync_delay_ms,
                    )
                    results["production"] += imported
                    results["errors"].extend(chunk_errors)
                    if imported > 0:
                        logger.debug(f"[HA-WS] Imported {imported} production stats for {pdl}")

                logger.info(f"[HA-WS] Import completed: {results['consumption']} consumption, {results['cost']} cost, {results['production']} production")
                await self._report_days(db, results, exported_days, day_checks, shared)

                return {
                    "success": True,
                    "message": f"Import terminé: {results['consumption']} conso, {results['cost']} coût, {results['production']} prod",
                    **results,
                }

        except Exception as e:
            logger.error(f"[HA-WS] Failed to import statistics: {e}")
            return {
                "success": False,
                "message": f"Erreur: {str(e)}",
                **results,
            }

    async def import_statistics_with_progress(
        self,
        db: AsyncSession,
        usage_point_ids: list[str],
        clear_first: bool = True,
        progress_callback: Any = None,
        sync_delay_ms: int = 500,
        chunk_size: int = 2000,
        incremental: bool = False,
    ) -> dict[str, Any]:
        """Import statistics with progress callback for SSE streaming

        Same as import_statistics but calls progress_callback at each step.

        Args:
            db: Database session
            usage_point_ids: List of PDL numbers
            clear_first: Clear existing statistics before import (ignored if incremental=True)
            progress_callback: Async callback(event_dict) called at each step
            sync_delay_ms: Delay in ms between imports to let HA ingest data (default 10s)
            chunk_size: Number of statistics records per WebSocket message (default 500)
            incremental: If True, only import new data since last import (faster)

        Returns:
            Dict with import results
        """
        if not self._has_websocket_config():
            return {
                "success": False,
                "message": "Configuration WebSocket manquante (ha_url, ha_token)",
            }

        prefix = self.config.get("statistic_id_prefix", "myelectricaldata")

        # Helper pour envoyer les événements de progression
        async def emit_progress(
            step: int,
            total_steps: int,
            message: str,
            consumption: int = 0,
            cost: int = 0,
            production: int = 0,
        ) -> None:
            if progress_callback:
                await progress_callback({
                    "event_type": "progress",
                    "step": step,
                    "total_steps": total_steps,
                    "percent": round(step * 100 / total_steps) if total_steps > 0 else 0,
                    "message": message,
                    "consumption": consumption,
                    "cost": cost,
                    "production": production,
                })

        # Incremental mode: resume point (date and HA sum) of each statistic, see _read_incremental_state
        since_date: datetime | None = None
        last_sums_raw: dict[str, float] = {}
        last_dates_raw: dict[str, str] = {}
        if incremental:
            error, last_sums_raw, last_dates_raw, since_date = await self._read_incremental_state(usage_point_ids)
            if error:
                return {"success": False, "message": error, "consumption": 0, "production": 0, "cost": 0, "errors": [error]}
            if since_date:
                logger.info(f"[HA-WS] Incremental mode: oldest resume point {since_date}")
            else:
                # No existing data for these PDLs: full import, WITHOUT clearing (clear_statistics would
                # delete the series of every PDL of the prefix, including those not imported here)
                logger.info("[HA-WS] No existing statistics found, performing full import")
                incremental = False
                clear_first = False

        # Le total d'étapes est recalculé dynamiquement après chargement des tarifs
        num_pdls = len(usage_point_ids)
        # Estimation initiale : 2 (clear+auth) + 4 par PDL (lecture conso + 2 tarifs + calcul coût + 2 coûts + prod)
        total_steps = 2 + (num_pdls * 7)
        current_step = 0

        # PDL production seule : ni séries de consommation ni coût importés (#234), et l'effacement d'un import
        # complet les épargne (l'historique que l'import ne réécrit plus)
        no_consumption = await self._pdls_without_consumption(db, usage_point_ids)
        # PDL dont l'effacement a épargné l'historique, faute de calendrier : cf. _without_preserved
        preserved: set[str] = set()
        # PDL dont l'import complet change les séries, lus avant l'effacement : cf. _warn_series_change
        replaced: set[str] = set()
        # Jours déjà dans Home Assistant, lus avant l'effacement : cf. _report_days
        exported_days = await self._read_exported_days(usage_point_ids)
        day_checks: dict[str, tuple[dict[str, LocalDays] | None, set[date], datetime | None]] = {}

        # Step 1: Clear si demandé (disabled for incremental mode)
        if clear_first and not incremental:
            await emit_progress(current_step, total_steps, "Suppression des anciennes statistiques...")
            preserved = await self._pdls_without_calendar(db, usage_point_ids)
            replaced = await self._splits_replaced_by_full_import(db, usage_point_ids)
            clear_result = await self._clear_for_full_import(no_consumption | preserved)
            if not clear_result.get("success"):
                logger.warning(f"[HA-WS] Failed to clear statistics: {clear_result.get('message')}")
            self._forget_cleared(exported_days, clear_result)
        elif incremental:
            await emit_progress(current_step, total_steps, f"Mode incrémental: import depuis {since_date.date() if since_date else 'N/A'}...")
        current_step += 1

        token = self.config.get("ha_token")

        self._export_warnings = []
        self._series_changes = {}
        self._pending_series_changes = {}
        self._accepted_days = {}
        results: dict[str, Any] = {
            "consumption": 0,
            "production": 0,
            "cost": 0,
            "errors": [],
            "warnings": self._export_warnings,
            "series_changes": self._series_changes,
        }

        try:
            async with self._ws_connect() as ws:
                # Step 2: Auth
                await emit_progress(current_step, total_steps, "Connexion à Home Assistant...")
                auth_req = json.loads(await ws.recv())
                if auth_req.get("type") != "auth_required":
                    return {"success": False, "message": "Unexpected HA response", **results}

                await ws.send(json.dumps({"type": "auth", "access_token": token}))
                auth_result = json.loads(await ws.recv())

                self._ha_version = auth_result.get("ha_version") or self._ha_version
                if auth_result.get("type") != "auth_ok":
                    return {
                        "success": False,
                        "message": f"Authentification échouée: {auth_result.get('message', 'Unknown error')}",
                        **results,
                    }
                current_step += 1

                msg_id = 2

                # Noms des tarifs pour l'affichage
                tariff_names = {
                    "base": "Base",
                    "hc": "Heures Creuses",
                    "hp": "Heures Pleines",
                    "blue_hc": "Bleu HC",
                    "blue_hp": "Bleu HP",
                    "white_hc": "Blanc HC",
                    "white_hp": "Blanc HP",
                    "red_hc": "Rouge HC",
                    "red_hp": "Rouge HP",
                    **ZEN_FLEX_SERIES,
                }

                shared = await self._shared_pdls(db, usage_point_ids)
                for pdl_idx, pdl in enumerate(usage_point_ids):
                    self._share_gone = partial(self._removed_shares, db, {pdl}) if pdl in shared else None
                    (
                        init_consumption, init_cost, init_production, last_consumption, last_cost, last_production
                    ) = self._extract_per_pdl_state(prefix, pdl, last_sums_raw, last_dates_raw)
                    has_consumption = pdl not in no_consumption
                    if not has_consumption:
                        # PDL production seule (#234) : ses anciennes séries de consommation et de coût restent
                        # dans HA, intactes, mais ne comptent plus pour le point de reprise
                        last_consumption, last_cost = {}, {}
                    # Each PDL reads the database back from the oldest resume point of ITS series
                    pdl_since = await self._incremental_since(
                        db, pdl, last_consumption, last_cost, last_production,
                        self._total_cost_resume(prefix, pdl, last_dates_raw) if has_consumption else None,
                        has_consumption=has_consumption,
                    )
                    split_changed = pdl in replaced or await self._split_changed(db, pdl, last_consumption)
                    old_hours = await self._old_split_hours(db, pdl, "consumption", last_consumption)
                    old_cost_hours = await self._old_split_hours(db, pdl, "cost", last_cost)
                    last_consumption, last_cost = await self._resume_after_switch(db, pdl, last_consumption, last_cost)

                    # Callback de progression par chunk : affiche le nb importé / total en temps réel
                    async def make_chunk_cb(category: str, label: str):
                        base = results[category]
                        async def cb(imported_in_tariff: int, total_in_tariff: int):
                            # Afficher le compteur temporaire (base + en cours)
                            tmp = dict(results)
                            tmp[category] = base + imported_in_tariff
                            await emit_progress(
                                current_step, total_steps,
                                f"{label} ({imported_in_tariff}/{total_in_tariff})",
                                tmp["consumption"], tmp["cost"], tmp["production"]
                            )
                        return cb

                    # Étape: Lecture des données de consommation
                    await emit_progress(
                        current_step, total_steps,
                        f"PDL {pdl_idx + 1}/{num_pdls}: Lecture consommation...",
                        results["consumption"], results["cost"], results["production"]
                    )
                    # Jours en base lus AVANT les heures : un relevé arrivé entre les deux ne passe pas pour retenu
                    local_days = await self._read_local_days(db, pdl, has_consumption)
                    # Consumption read WITHOUT filter: the cost series has its own resume point
                    consumption_hours = (
                        await self._get_consumption_statistics_by_tariff(db, pdl, pdl_since) if has_consumption else {}
                    )
                    if pdl in preserved:
                        consumption_hours = self._without_preserved(pdl, consumption_hours)
                    produced_days = {day for stats in consumption_hours.values() for day in self._days_of(stats)}
                    day_checks[pdl] = (local_days, produced_days, pdl_since)
                    moved_hours = self._hours_in_other_period(pdl, "consumption", last_consumption, consumption_hours)
                    consumption_by_tariff = {
                        tag: self._continue_series(
                            stats, last_consumption.get(tag), init_consumption.get(tag, 0.0),
                            written=old_hours | moved_hours.get(tag, set()),
                        )
                        for tag, stats in consumption_hours.items()
                    }
                    if split_changed and any(consumption_by_tariff.values()):
                        self._warn_series_change(prefix, pdl, consumption_by_tariff, full=not incremental)
                    current_step += 1

                    # Recalculer total_steps pour ce PDL maintenant qu'on connaît le nb de tarifs
                    # Pour ce PDL : N tarifs conso + 1 calcul coût + N tarifs coût + 1 prod = 2N + 2
                    n_tariffs = len(consumption_by_tariff)
                    # Ajuster l'estimation (on avait compté 7, on met le vrai chiffre)
                    total_steps += (2 * n_tariffs + 2) - 7  # Différence entre réel et estimé

                    # Import consommation par tarif
                    for tariff_tag, stats in consumption_by_tariff.items():
                        tariff_name = tariff_names.get(tariff_tag, tariff_tag.upper())
                        current_message = f"PDL {pdl_idx + 1}/{num_pdls}: Import conso {tariff_name}..."
                        await emit_progress(
                            current_step, total_steps,
                            current_message,
                            results["consumption"], results["cost"], results["production"]
                        )

                        chunk_cb = await make_chunk_cb("consumption", current_message)
                        statistic_id = f"{prefix}:consumption_{pdl}_{tariff_tag}"
                        imported, msg_id, chunk_errors = await self._import_stats_in_chunks(
                            ws,
                            stats,
                            {
                                "has_mean": False,
                                "has_sum": True,
                                "statistic_id": statistic_id,
                                "name": f"Consommation {pdl} {tariff_name}",
                                "source": prefix,
                                "unit_of_measurement": "kWh",
                            },
                            msg_id_start=msg_id,
                            chunk_size=chunk_size,
                            sync_delay_ms=sync_delay_ms,
                            chunk_callback=chunk_cb,
                        )
                        results["consumption"] += imported
                        results["errors"].extend(chunk_errors)
                        current_step += 1

                    # Calcul et import des coûts
                    await emit_progress(
                        current_step, total_steps,
                        f"PDL {pdl_idx + 1}/{num_pdls}: Calcul des coûts...",
                        results["consumption"], results["cost"], results["production"]
                    )
                    cost_by_tariff, total_cost = (
                        await self._cost_series_for_import(
                            db, prefix, pdl, consumption_hours, init_cost, last_cost, last_sums_raw, last_dates_raw,
                            old_cost_hours,
                        )
                        if has_consumption
                        else ({}, [])
                    )
                    current_step += 1

                    for tariff_tag, cost_stats in cost_by_tariff.items():
                        tariff_name = tariff_names.get(tariff_tag, tariff_tag.upper())
                        current_message = f"PDL {pdl_idx + 1}/{num_pdls}: Import coût {tariff_name}..."
                        await emit_progress(
                            current_step, total_steps,
                            current_message,
                            results["consumption"], results["cost"], results["production"]
                        )

                        chunk_cb = await make_chunk_cb("cost", current_message)
                        statistic_id = f"{prefix}:cost_{pdl}_{tariff_tag}"
                        imported, msg_id, chunk_errors = await self._import_stats_in_chunks(
                            ws,
                            cost_stats,
                            {
                                "has_mean": False,
                                "has_sum": True,
                                "statistic_id": statistic_id,
                                "name": f"Coût {pdl} {tariff_name}",
                                "source": prefix,
                                "unit_of_measurement": "EUR",
                            },
                            msg_id_start=msg_id,
                            chunk_size=chunk_size,
                            sync_delay_ms=sync_delay_ms,
                            chunk_callback=chunk_cb,
                        )
                        results["cost"] += imported
                        results["errors"].extend(chunk_errors)
                        current_step += 1

                    msg_id, cost_errors = await self._import_total_cost_statistics(
                        ws, prefix, pdl, total_cost, msg_id, chunk_size, sync_delay_ms
                    )
                    results["errors"].extend(cost_errors)

                    # Production
                    current_message = f"PDL {pdl_idx + 1}/{num_pdls}: Import production..."
                    await emit_progress(
                        current_step, total_steps,
                        current_message,
                        results["consumption"], results["cost"], results["production"]
                    )
                    production_stats = await self._get_production_statistics(
                        db, pdl, pdl_since, initial_sum=init_production, last_date=last_production
                    )
                    chunk_cb = await make_chunk_cb("production", current_message)
                    statistic_id = f"{prefix}:production_{pdl}"
                    imported, msg_id, chunk_errors = await self._import_stats_in_chunks(
                        ws,
                        production_stats,
                        {
                            "has_mean": False,
                            "has_sum": True,
                            "statistic_id": statistic_id,
                            "name": f"Production {pdl}",
                            "source": prefix,
                            "unit_of_measurement": "kWh",
                        },
                        msg_id_start=msg_id,
                        chunk_size=chunk_size,
                        sync_delay_ms=sync_delay_ms,
                        chunk_callback=chunk_cb,
                    )
                    results["production"] += imported
                    results["errors"].extend(chunk_errors)
                    current_step += 1

                logger.info(f"[HA-WS] Import completed: {results['consumption']} consumption, {results['cost']} cost, {results['production']} production")
                await self._report_days(db, results, exported_days, day_checks, shared)

                return {
                    "success": True,
                    "message": f"Import terminé: {results['consumption']} conso, {results['cost']} coût, {results['production']} prod",
                    **results,
                }

        except Exception as e:
            logger.error(f"[HA-WS] Failed to import statistics with progress: {e}")
            return {
                "success": False,
                "message": f"Erreur: {str(e)}",
                **results,
            }

    async def _get_consumption_statistics_by_tariff(
        self,
        db: AsyncSession,
        pdl: str,
        since_date: datetime | None = None,
        initial_sums: dict[str, float] | None = None,
        last_dates_by_tariff: dict[str, datetime] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """Get consumption statistics grouped by tariff type for Energy Dashboard

        Returns statistics in the format expected by recorder/import_statistics,
        separated by tariff (BASE, HC, HP, TEMPO colors, or Zen Flex day types).

        Based on the original MyElectricalData implementation:
        https://github.com/MyElectricalData/myelectricaldata_import/blob/main/src/models/export_home_assistant_ws.py

        Args:
            db: Database session
            pdl: Usage point ID
            since_date: Only include records after this date (for incremental import).
                The OLDEST last date across all statistics, since records are fetched per PDL.
            initial_sums: Per-tariff starting sums (kWh) already in HA. In incremental mode the
                series continues from them instead of restarting at 0.
            last_dates_by_tariff: Per-tariff last hour already in HA. Hours at or before it are
                skipped for that tariff (already exported), even when since_date is older.

        Returns:
            Dict of tariff_tag -> list of statistics records
            Example: {"base": [...], "hc": [...], "hp": [...]}
            or for TEMPO: {"blue_hc": [...], "blue_hp": [...], "white_hc": [...], ...}
            or for Zen Flex (option energy_zen_flex_day_types): {"eco_hc": [...], "sobriete_hp": [...], ...}
        """
        from datetime import timedelta
        from zoneinfo import ZoneInfo

        from ...models.client_mode import ConsumptionData, DataGranularity
        from ...models.tempo_day import TempoColor, TempoDay

        tz_paris = ZoneInfo("Europe/Paris")
        initial_sums = initial_sums or {}
        last_dates_by_tariff = last_dates_by_tariff or {}

        # 1. Profil tarifaire et plages HC (offre choisie, puis option du PDL, cf. _get_pdl_contract_info)
        profile, contract_ranges, _ = await self._get_pdl_contract_info(db, pdl)
        # Aucune plage connue : 22h-6h, ou aucune heure creuse hors des jours cochés entièrement creux
        parsed_offpeak = usual_ranges(contract_ranges, profile.full_offpeak_days)
        logger.info(
            f"[HA-WS] PDL {pdl}: tariff={profile}, offpeak_ranges={contract_ranges}, since_date={since_date}"
        )

        # 2. Courbe (30 min) et relevés quotidiens, choisis jour par jour (MED-277) : courbe quand elle
        # couvre la journée, sinon quotidien (ou son reste après une courbe partielle) réparti sur les heures
        # locales sans courbe. Filtre since_date en import incrémental
        detailed_query = (
            select(ConsumptionData)
            .where(ConsumptionData.usage_point_id == pdl)
            .where(ConsumptionData.granularity == DataGranularity.DETAILED)
        )
        if since_date:
            detailed_query = detailed_query.where(ConsumptionData.date >= since_date.date())
        detailed_query = detailed_query.order_by(ConsumptionData.date, ConsumptionData.interval_start)

        detailed_result = await db.execute(detailed_query)
        detailed_records = detailed_result.scalars().all()

        daily_query = (
            select(ConsumptionData)
            .where(ConsumptionData.usage_point_id == pdl)
            .where(ConsumptionData.granularity == DataGranularity.DAILY)
        )
        if since_date:
            daily_query = daily_query.where(ConsumptionData.date >= since_date.date())
        daily_query = daily_query.order_by(ConsumptionData.date)

        daily_result = await db.execute(daily_query)
        daily_records = daily_result.scalars().all()

        records, n_detailed, n_daily, partial_completed, curve_over_daily = self._select_records_by_day(
            detailed_records, daily_records
        )
        since_suffix = f" (since {since_date.date()})" if since_date else ""
        if n_detailed:
            logger.info(f"[HA-WS] Using {n_detailed} detailed records for {pdl}" + since_suffix)
        if n_daily:
            logger.info(
                f"[HA-WS] Using {n_daily} daily records for {pdl}" + since_suffix
                + (f", {partial_completed} days with a partial curve" if partial_completed else "")
            )
        self._log_curve_over_daily(pdl, curve_over_daily, "consumption")

        if not records:
            logger.info(f"[HA-WS] No records found for {pdl}")
            return {}

        # 3. For TEMPO, load the color calendar
        tempo_colors: dict[str, TempoColor] = {}
        if profile.family == "TEMPO":
            tempo_result = await db.execute(select(TempoDay))
            for day in tempo_result.scalars().all():
                # Store by date string YYYY-MM-DD
                day_str = day.date.strftime("%Y-%m-%d") if hasattr(day.date, 'strftime') else str(day.date)[:10]
                tempo_colors[day_str] = day.color
        first_known_tempo = min(tempo_colors) if tempo_colors else None
        last_known_tempo = max(tempo_colors) if tempo_colors else None
        tempo_holes: set[str] = set()

        def tempo_color(tempo_date: Any) -> Any:
            """Couleur du jour. None pour un jour postérieur au dernier jour connu (pas encore publié :
            l'export s'y arrête) et pour tous les jours d'un calendrier vide (pas encore synchronisé : rien
            n'est exporté, MED-286). Bleu, comme avant, pour un jour antérieur au calendrier (historique) ou
            manquant en son milieu (jamais rattrapé : client éteint, la synchro ne relit que la saison
            courante), avec un avertissement dans ce second cas"""
            date_str = tempo_date.strftime("%Y-%m-%d")
            if date_str in tempo_colors:
                return tempo_colors[date_str]
            if last_known_tempo is None or date_str > last_known_tempo:
                return None
            if first_known_tempo is not None and date_str > first_known_tempo:
                tempo_holes.add(date_str)
            return TempoColor.BLUE

        # 3 bis. Zen Flex par type de jour : calendrier Éco / Sobriété / Bonus
        zen_flex_by_day_type = self._zen_flex_by_day_type(profile)
        zen_flex_days: dict[date, ZenFlexDayType] = {}
        if zen_flex_by_day_type:
            record_days = [record.date for record, *_ in records]
            zen_flex_days = await self._get_zen_flex_days(db, min(record_days), max(record_days))

        def zen_flex_day_type(day: date) -> ZenFlexDayType | None:
            """Type du jour. Éco pour un jour antérieur au lancement de l'offre (historique, sans coût).
            None pour un jour absent du calendrier depuis : pas encore synchronisé, l'export s'y arrête"""
            return zen_flex_days.get(day) or (ZenFlexDayType.ECO if day < ZEN_FLEX_OFFER_START else None)

        # 3 ter. EJP : jours dont la répartition n'est pas connue. D'avant le calendrier d'EDF, ils sont sautés ; ensuite,
        # l'export s'y arrête, comme pour une couleur Tempo pas encore publiée
        ejp_ranges = contract_ranges if isinstance(contract_ranges, EjpRanges) else None
        ejp_lost: set[date] = set()

        # 4. Initialize stats buckets based on pricing option
        stats_by_tariff: dict[str, list[dict[str, Any]]] = {}
        cumulative_by_tariff: dict[str, float] = {}

        if profile.family == "TEMPO":
            # 6 buckets: blue_hc, blue_hp, white_hc, white_hp, red_hc, red_hp
            for color in ["blue", "white", "red"]:
                for period in ["hc", "hp"]:
                    key = f"{color}_{period}"
                    stats_by_tariff[key] = []
                    cumulative_by_tariff[key] = 0.0
        elif zen_flex_by_day_type:
            # 6 buckets: eco_hc, eco_hp, sobriete_hc, sobriete_hp, bonus_hc, bonus_hp
            for key in ZEN_FLEX_SERIES:
                stats_by_tariff[key] = []
                cumulative_by_tariff[key] = 0.0
        elif profile.family == "HC_HP":
            # 2 buckets: hc, hp
            stats_by_tariff["hc"] = []
            stats_by_tariff["hp"] = []
            cumulative_by_tariff["hc"] = 0.0
            cumulative_by_tariff["hp"] = 0.0
        else:
            # BASE: 1 bucket
            stats_by_tariff["base"] = []
            cumulative_by_tariff["base"] = 0.0

        # TEMPO : première heure (date, heure) dont la couleur n'est pas encore publiée (après le dernier
        # jour connu, ou dès la première heure si le calendrier est vide). L'export s'y arrête pour toutes
        # les séries : l'heure n'est pas rangée en bleu par défaut (elle serait recomptée dans sa vraie couleur ensuite), et aucune série ne la dépasse
        # (elle serait perdue). Même règle pour un jour Zen Flex absent du calendrier
        unknown_color_from: tuple[Any, int] | None = None

        # 7. Process each record
        # Home Assistant requires hourly data (timestamps at XX:00:00)
        # For detailed (30-min) data, we aggregate by hour
        # Key: (tariff_tag, date, hour, fold) -> value_kwh ; fold 1 = 02:00 CET du jour de 25 heures
        hourly_aggregation: dict[tuple[str, Any, int, int], float] = {}

        # Granularité propre à chaque relevé : courbe et quotidien se côtoient dans la même fenêtre (MED-277)
        for record, use_detailed, spread_hours, spread_wh in records:
            if ejp_ranges is not None and ejp_ranges.is_unknown(record.date):
                if not ejp_ranges.is_pending(record.date):
                    ejp_lost.add(record.date)
                elif unknown_color_from is None or (record.date, 0) < unknown_color_from:
                    unknown_color_from = (record.date, 0)
                continue
            if use_detailed:
                value_wh = self._record_wh(record, True) if record.value else 0
            else:
                value_wh = spread_wh
            value_kwh = value_wh / 1000

            # Parse time
            if use_detailed and record.interval_start:
                # Parse interval_start (e.g., "14:30")
                hour, minute = map(int, record.interval_start.split(":")[:2])
            else:
                # Daily data: split into 24 hourly entries
                hour, minute = 0, 0

            # Determine tariff tag: TEMPO by hour, HC/HP by the exact start of the slot
            # (contract ranges can start on the half hour, e.g. 22:30-06:30)
            if profile.family == "TEMPO":
                # TEMPO logic: 6h-22h = HP, 22h-6h = HC
                # For data between 00:00 and 06:00, the color is from the previous day
                if 6 <= hour < 22:
                    period = "hp"
                    tempo_date = record.date
                else:
                    period = "hc"
                    # Between 00:00 and 06:00, color is from previous day
                    if hour < 6:
                        tempo_date = record.date - timedelta(days=1)
                    else:
                        tempo_date = record.date

                color = tempo_color(tempo_date)
                if color is None:
                    if unknown_color_from is None or (record.date, hour) < unknown_color_from:
                        unknown_color_from = (record.date, hour)
                    continue
                color_name = color.value.lower() if hasattr(color, 'value') else str(color).lower()
                tariff_tag = f"{color_name}_{period}"

            elif profile.family == "HC_HP":
                # Zen Flex par type de jour : jour civil entier, comme le prix du jour (cf. _day_price)
                day_prefix = ""
                if zen_flex_by_day_type:
                    day_type = zen_flex_day_type(record.date)
                    if day_type is None:
                        if unknown_color_from is None or (record.date, 0) < unknown_color_from:
                            unknown_color_from = (record.date, 0)
                        continue
                    day_prefix = f"{day_type.value.lower()}_"
                # HC/HP : plages du contrat (week-end entier en HC pour les offres week-end).
                # Créneau détaillé : réparti au prorata des minutes (plage 23h32-5h32 sur un pas de 30 min)
                if use_detailed:
                    minutes = interval_minutes(record.raw_data)
                    fraction = offpeak_fraction(record.date, hour * 60 + minute, minutes, parsed_offpeak, profile.weekend_offpeak, profile.full_offpeak_days)
                    for part_tag, part in (("hc", fraction), ("hp", 1 - fraction)):
                        if part > 0:
                            key = (f"{day_prefix}{part_tag}", record.date, hour, 0)
                            hourly_aggregation[key] = hourly_aggregation.get(key, 0) + value_kwh * part
                    continue
                tariff_tag = "hc" if is_offpeak(record.date, hour, minute, parsed_offpeak, profile.weekend_offpeak, profile.full_offpeak_days) else "hp"
            else:
                # BASE
                tariff_tag = "base"

            # Aggregate by hour
            if use_detailed:
                # Aggregate 30-min slots into hourly
                key = (tariff_tag, record.date, hour, 0)
                hourly_aggregation[key] = hourly_aggregation.get(key, 0) + value_kwh
            else:
                # Daily data: equal hourly entries over the local hours to fill (23 on the spring-forward
                # day, 25 on the fall-back day, only the hours without curve after a partial curve: MED-277)
                # This provides granularity for tariff-based separation
                hourly_value = value_kwh / len(spread_hours)
                for h, fold in spread_hours:
                    # Re-determine tariff for each hour
                    if profile.family == "TEMPO":
                        if 6 <= h < 22:
                            h_period = "hp"
                            h_tempo_date = record.date
                        else:
                            h_period = "hc"
                            if h < 6:
                                h_tempo_date = record.date - timedelta(days=1)
                            else:
                                h_tempo_date = record.date
                        h_color = tempo_color(h_tempo_date)
                        if h_color is None:
                            if unknown_color_from is None or (record.date, h) < unknown_color_from:
                                unknown_color_from = (record.date, h)
                            continue
                        h_color_name = h_color.value.lower() if hasattr(h_color, 'value') else str(h_color).lower()
                        h_tariff_tag = f"{h_color_name}_{h_period}"
                    elif profile.family == "HC_HP":
                        h_period = "hc" if is_offpeak(record.date, h, 0, parsed_offpeak, profile.weekend_offpeak, profile.full_offpeak_days) else "hp"
                        h_tariff_tag = f"{day_prefix}{h_period}"
                    else:
                        h_tariff_tag = "base"

                    key = (h_tariff_tag, record.date, h, fold)
                    hourly_aggregation[key] = hourly_aggregation.get(key, 0) + hourly_value

        # 7. Build final statistics from hourly aggregation
        # Sort by (date, hour) to maintain chronological order
        sorted_keys = sorted(hourly_aggregation.keys(), key=lambda k: (k[1], k[2], k[3]))
        if tempo_holes:
            holes = sorted(tempo_holes)
            self._warn(
                f"{pdl} : {len(holes)} jours absents du calendrier Tempo ({', '.join(holes[:5])}"
                f"{'…' if len(holes) > 5 else ''}), comptés en bleu"
            )
        if ejp_lost:
            self._warn(
                f"{pdl} : {len(ejp_lost)} jours d'hiver d'avant novembre 2019 ({min(ejp_lost)} au {max(ejp_lost)}) non "
                "exportés, EDF ne publie pas leurs jours EJP"
            )
        if unknown_color_from is not None:
            sorted_keys = [k for k in sorted_keys if (k[1], k[2]) < unknown_color_from]
            if ejp_ranges is not None:
                self._warn(
                    f"{pdl} : {unknown_color_from[0]} ou sa veille absent du calendrier EJP, export de la consommation et "
                    "du coût arrêté avant ce jour (reprise au prochain import, une fois le calendrier synchronisé)"
                )
            elif zen_flex_by_day_type:
                self._warn(
                    f"{pdl} : {unknown_color_from[0]} absent du calendrier Zen Flex, export de la consommation "
                    "arrêté avant ce jour (reprise au prochain import)"
                    + ("" if sorted_keys or since_date else
                       ". L'historique déjà présent dans Home Assistant est conservé. Relancer un import Complet une "
                       "fois le calendrier Zen Flex synchronisé")
                )
            elif not tempo_colors:
                self._warn(
                    f"{pdl} : calendrier Tempo vide, ni consommation ni coût importés. L'historique déjà présent dans "
                    "Home Assistant est conservé. Relancer un import Complet une fois le calendrier Tempo synchronisé"
                )
            else:
                logger.warning(
                    f"[HA-WS] {pdl}: couleur Tempo inconnue le {unknown_color_from[0]} à {unknown_color_from[1]}h, "
                    "export arrêté avant cette heure (reprise au prochain import)"
                )

        for tariff_tag, record_date, hour, fold in sorted_keys:
            value_kwh = hourly_aggregation[(tariff_tag, record_date, hour, fold)]

            # Build datetime at the start of the hour (fold 1: second 02:00 of the fall-back day, UTC+1)
            start_dt = datetime.combine(record_date, datetime.min.time().replace(hour=hour, minute=0, second=0))
            start_dt = start_dt.replace(tzinfo=tz_paris, fold=fold)

            # Ensure bucket exists (safety)
            if tariff_tag not in stats_by_tariff:
                stats_by_tariff[tariff_tag] = []
                cumulative_by_tariff[tariff_tag] = 0.0

            # Update cumulative and add stat
            cumulative_by_tariff[tariff_tag] += value_kwh

            stats_by_tariff[tariff_tag].append({
                "start": start_dt.isoformat(),
                "state": round(value_kwh, 3),
                "sum": round(cumulative_by_tariff[tariff_tag], 3),
            })

        # Log summary
        for tag, stats in stats_by_tariff.items():
            if stats:
                logger.debug(f"[HA-WS] {pdl} {tag}: {len(stats)} records, total={cumulative_by_tariff[tag]:.2f} kWh")

        # Incremental mode: each series continues from its own resume point (hours already in HA
        # skipped, sum continuing HA's): since_date is the oldest point of all series of the PDL
        if initial_sums or last_dates_by_tariff:
            return {
                tag: self._continue_series(stats, last_dates_by_tariff.get(tag), initial_sums.get(tag, 0.0))
                for tag, stats in stats_by_tariff.items()
            }
        return stats_by_tariff

    async def _get_cost_statistics_by_tariff(
        self,
        db: AsyncSession,
        pdl: str,
        consumption_by_tariff: dict[str, list[dict[str, Any]]],
        initial_sums: dict[str, float] | None = None,
        last_dates_by_tariff: dict[str, datetime] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """Calculate cost statistics from consumption data and energy offer prices

        Uses the PDL's selected_offer to get the tariff prices, then multiplies
        consumption by price for each tariff bucket. A regulated tariff (Tarif Bleu, Tempo)
        is priced day by day with the grid in force that day.

        Args:
            db: Database session
            pdl: Usage point ID
            consumption_by_tariff: Consumption stats from _get_consumption_statistics_by_tariff(),
                NOT filtered: the cost series has its own resume point
            initial_sums: Per-tariff cost sums (EUR) already in HA at the resume point
            last_dates_by_tariff: Per-tariff resume point of the COST series (incremental mode): it
                may differ from the consumption one (interrupted import, Zen Flex day caught up later,
                offer selected afterwards)

        Returns:
            Dict of tariff_tag -> list of cost statistics in EUR
            Example: {"blue_hc": [{start, state, sum}, ...], ...}
        """
        initial_sums = initial_sums or {}
        last_dates_by_tariff = last_dates_by_tariff or {}

        from ...models.energy_provider import EnergyOffer
        from ...models.pdl import PDL

        # Get PDL with selected offer
        pdl_result = await db.execute(
            select(PDL).where(PDL.usage_point_id == pdl)
        )
        pdl_record = pdl_result.scalar_one_or_none()

        if not pdl_record or not pdl_record.selected_offer_id:
            logger.warning(f"[HA-WS] PDL {pdl} has no selected_offer_id, cannot calculate costs")
            return {}

        # Get the energy offer
        offer_result = await db.execute(
            select(EnergyOffer).where(EnergyOffer.id == pdl_record.selected_offer_id)
        )
        offer = offer_result.scalar_one_or_none()

        if not offer:
            logger.warning(f"[HA-WS] Energy offer {pdl_record.selected_offer_id} not found")
            return {}

        # Prix du kWh par série et par jour (Decimal → float). Tempo : prix fixe par couleur ;
        # autres offres : prix pouvant dépendre de la saison ou du week-end (cf. _day_price)
        family = tariff_profile(offer.offer_type).family

        # Tarif réglementé (MED-284) : grille en vigueur chaque jour civil, cherchée une fois par jour. Un jour sans
        # grille connue garde l'offre choisie : un seul prix absent supprimerait toute la série de coût
        grids = await load_regulated_grids(db, offer)
        offers_by_day: dict[date, EnergyOffer] = {}

        def offer_of(day: date) -> EnergyOffer:
            if day not in offers_by_day:
                offers_by_day[day] = grid_for_day(grids, day) or offer
            return offers_by_day[day]

        # Règle du fournisseur et jours de pointe (MED-311). Pointe Mobile : le coût s'arrête, toutes séries ensemble,
        # au premier jour d'hiver sans couleur Tempo connue. Une série qui le dépasserait ne serait jamais chiffrée
        rule = await self._offer_rule(db, offer)
        stat_days = {date.fromisoformat(stat["start"][:10]) for stats in consumption_by_tariff.values() for stat in stats}
        peak_calendar = await self._peak_calendar(db, offer, rule, min(stat_days, default=date.today()))
        if peak_calendar:
            pending = min((day for day in stat_days if peak_calendar.is_pending(day)), default=None)
            if pending:
                self._warn(
                    f"{pdl} : couleur Tempo du {pending} inconnue, coût de Pointe Mobile arrêté avant ce jour "
                    "(rattrapé au prochain import, une fois le calendrier Tempo synchronisé)"
                )
                consumption_by_tariff = {
                    tag: [stat for stat in stats if date.fromisoformat(stat["start"][:10]) < pending]
                    for tag, stats in consumption_by_tariff.items()
                }
            missing_colors = sorted(day.isoformat() for day in stat_days if peak_calendar.is_missing(day))
            if missing_colors:
                self._warn(
                    f"{pdl} : {len(missing_colors)} jours absents du calendrier Tempo ({', '.join(missing_colors[:5])}"
                    f"{'…' if len(missing_colors) > 5 else ''}), comptés sans pointe pour Pointe Mobile"
                )

        def is_peak(day: date) -> bool:
            return peak_calendar is not None and peak_calendar.is_peak(day)

        if family == "TEMPO":

            def price_of(tariff_tag: str, day: date) -> float | None:
                price = getattr(offer_of(day), f"tempo_{tariff_tag}", None)
                return float(price) if price else None
        elif family == "BASE":

            def price_of(tariff_tag: str, day: date) -> float | None:
                # Prix unique pour toutes les séries : base, ou hc / hp et couleurs d'une option gardée (issue #294)
                return _day_price(offer_of(day), "base", day, rule=rule)
        else:
            tags = ("hc", "hp")
            if _is_zen_flex(offer):
                # Séries par type de jour (option energy_zen_flex_day_types) : même prix du jour
                tags = (*tags, *ZEN_FLEX_SERIES)
            # Zen Flex : type de chaque jour (Éco / Sobriété / Bonus) lu dans le calendrier synchronisé
            zen_flex_days: dict[date, ZenFlexDayType] = {}
            if _is_zen_flex(offer):
                if stat_days:
                    # Tout le calendrier jusqu'au dernier jour : son PREMIER jour sépare l'avant-lancement
                    # de l'offre (sans coût) d'un jour manquant en cours de rattrapage (le coût s'y arrête)
                    zen_flex_days = await self._get_zen_flex_days(db, date(2000, 1, 1), max(stat_days))

            def price_of(tariff_tag: str, day: date) -> float | None:
                if tariff_tag not in tags:
                    return None
                # eco_hp, sobriete_hp, bonus_hp → hp : le type du jour vient du calendrier
                return _day_price(
                    offer_of(day), tariff_tag.rsplit("_", 1)[-1], day, zen_flex_days.get(day), rule=rule, peak=is_peak(day)
                )

        # Calculate cost for each tariff bucket
        cost_by_tariff: dict[str, list[dict[str, Any]]] = {}

        zen_flex_priced = family == "HC_HP" and _is_zen_flex(offer) and _zen_flex_price_seasons(offer) is not None

        for tariff_tag, consumption_stats in consumption_by_tariff.items():
            # stat["start"] est l'heure locale (Europe/Paris) : ses 10 premiers caractères donnent le jour.
            # Série vide (aucun jour rouge, pas de nouvelle donnée) : gardée si l'offre a un prix, l'import
            # crée alors la statistique dans HA
            days = [date.fromisoformat(stat["start"][:10]) for stat in consumption_stats]
            if zen_flex_priced and tariff_tag in tags:
                # Zen Flex : les jours d'avant le début du calendrier (avant le lancement de l'offre) restent
                # sans coût. Un jour absent APRÈS son début est en cours de rattrapage : le coût s'arrête à ce
                # jour, sinon la série le dépasserait et il ne serait jamais chiffré
                day_prices = [price_of(tariff_tag, day) for day in days]
                first_known = min(zen_flex_days) if zen_flex_days else None
                missing = sorted({day for day, price in zip(days, day_prices) if price is None})
                pending = [day for day in missing if first_known is not None and day > first_known]
                if missing:
                    logger.warning(
                        f"[HA-WS] {pdl} {tariff_tag} : {len(missing)} jours absents du calendrier Zen Flex "
                        f"({missing[0]} → {missing[-1]}), sans coût"
                        + (f", coût arrêté au {pending[0]} (rattrapage)" if pending else "")
                    )
                    kept = [
                        (stat, price) for stat, price, day in zip(consumption_stats, day_prices, days)
                        if price is not None and (not pending or day < pending[0])
                    ]
                    consumption_stats = [stat for stat, _ in kept]
                    day_prices = [price for _, price in kept]
            else:
                day_prices = [price_of(tariff_tag, day) for day in days or [date.today()]]
                if None in day_prices:
                    logger.debug(f"[HA-WS] No price for tariff {tariff_tag}, skipping cost calculation")
                    continue

            cost_stats = []
            cumulative_cost = 0.0

            for stat, price_per_kwh in zip(consumption_stats, day_prices):
                # stat has: start, state (kWh for this period), sum (cumulative kWh)
                consumption_kwh = stat["state"]
                cost_eur = consumption_kwh * price_per_kwh
                cumulative_cost += cost_eur

                cost_stats.append({
                    "start": stat["start"],
                    "state": round(cost_eur, 4),  # Cost in EUR for this hour
                    "sum": round(cumulative_cost, 4),  # Cumulative cost
                })

            if initial_sums or last_dates_by_tariff:
                cost_stats = self._continue_series(
                    cost_stats, last_dates_by_tariff.get(tariff_tag), initial_sums.get(tariff_tag, 0.0), digits=4
                )
            cost_by_tariff[tariff_tag] = cost_stats
            logger.debug(f"[HA-WS] {pdl} cost {tariff_tag}: {len(cost_stats)} records, total={cumulative_cost:.2f} EUR")

        if consumption_by_tariff and not cost_by_tariff:
            logger.warning(f"[HA-WS] No prices found in offer '{offer.name}' ({offer.offer_type})")
        else:
            logger.info(f"[HA-WS] Costs from offer '{offer.name}' ({offer.offer_type}): {sorted(cost_by_tariff)}")

        return cost_by_tariff

    async def _get_zen_flex_days(self, db: AsyncSession, start: date, end: date) -> dict[date, ZenFlexDayType]:
        """Calendrier Zen Flex connu entre `start` et `end` inclus"""
        from ...models.zen_flex_day import ZenFlexDay

        result = await db.execute(select(ZenFlexDay).where(ZenFlexDay.date >= start, ZenFlexDay.date <= end))
        return {date.fromisoformat(str(row.id)): ZenFlexDayType(row.day_type) for row in result.scalars().all()}

    async def _get_production_statistics(
        self,
        db: AsyncSession,
        pdl: str,
        since_date: datetime | None = None,
        initial_sum: float = 0.0,
        last_date: datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Get production statistics for Energy Dashboard

        Returns statistics in the format expected by recorder/import_statistics.
        Day by day (MED-277): the curve when it covers the day, otherwise the daily reading
        (or what remains of it after a partial curve) spread over the hours without curve (see
        _select_records_by_day).

        Args:
            db: Database session
            pdl: Usage point ID
            since_date: Only include records after this date (for incremental import)
            initial_sum: Starting sum (kWh) already in HA, for incremental mode
            last_date: Last hour already in HA: hours at or before it are skipped

        Returns:
            List of statistics records [{start, state, sum}, ...]
        """
        from zoneinfo import ZoneInfo

        from ...models.client_mode import ProductionData, DataGranularity

        tz_paris = ZoneInfo("Europe/Paris")

        # Courbe et quotidien, choisis jour par jour comme pour la consommation (MED-277)
        try:
            detailed_query = (
                select(ProductionData)
                .where(ProductionData.usage_point_id == pdl)
                .where(ProductionData.granularity == DataGranularity.DETAILED)
            )
            if since_date:
                detailed_query = detailed_query.where(ProductionData.date >= since_date.date())
            detailed_query = detailed_query.order_by(ProductionData.date, ProductionData.interval_start)

            detailed_result = await db.execute(detailed_query)
            detailed_records = detailed_result.scalars().all()

            daily_query = (
                select(ProductionData)
                .where(ProductionData.usage_point_id == pdl)
                .where(ProductionData.granularity == DataGranularity.DAILY)
            )
            if since_date:
                daily_query = daily_query.where(ProductionData.date >= since_date.date())
            daily_query = daily_query.order_by(ProductionData.date)

            daily_result = await db.execute(daily_query)
            daily_records = daily_result.scalars().all()
        except Exception:
            return []

        records, n_detailed, n_daily, partial_completed, curve_over_daily = self._select_records_by_day(
            detailed_records, daily_records
        )
        since_suffix = f" (since {since_date.date()})" if since_date else ""
        if n_detailed:
            logger.debug(f"[HA-WS] Using {n_detailed} detailed production records for {pdl}" + since_suffix)
        if n_daily:
            logger.debug(
                f"[HA-WS] Using {n_daily} daily production records for {pdl}" + since_suffix
                + (f", {partial_completed} days with a partial curve" if partial_completed else "")
            )
        self._log_curve_over_daily(pdl, curve_over_daily, "production")

        if not records:
            return []

        # Build statistics with cumulative sum
        # Home Assistant requires hourly data (timestamps at XX:00:00)
        # For detailed (30-min) data, aggregate by hour
        # Key: (date, hour, fold) -> value_kwh ; fold 1 = 02:00 CET du jour de 25 heures
        hourly_aggregation: dict[tuple[Any, int, int], float] = {}

        for record, use_detailed, spread_hours, spread_wh in records:
            if use_detailed:
                value_kwh = (self._record_wh(record, True) if record.value else 0) / 1000
                hour = int(record.interval_start.split(":")[0]) if record.interval_start else 0
                key = (record.date, hour, 0)
                hourly_aggregation[key] = hourly_aggregation.get(key, 0) + value_kwh
            else:
                # Daily data: equal hourly entries over the local hours to fill (MED-277)
                hourly_value = spread_wh / 1000 / len(spread_hours)
                for h, fold in spread_hours:
                    key = (record.date, h, fold)
                    hourly_aggregation[key] = hourly_aggregation.get(key, 0) + hourly_value

        # Build final statistics sorted by time
        stats = []
        cumulative_kwh = 0.0
        sorted_keys = sorted(hourly_aggregation.keys())

        for record_date, hour, fold in sorted_keys:
            # Build datetime at the start of the hour (fold 1: second 02:00 of the fall-back day, UTC+1)
            start_dt = datetime.combine(record_date, datetime.min.time().replace(hour=hour, minute=0, second=0))
            start_dt = start_dt.replace(tzinfo=tz_paris, fold=fold)

            value_kwh = hourly_aggregation[(record_date, hour, fold)]
            cumulative_kwh += value_kwh

            stats.append({
                "start": start_dt.isoformat(),
                "state": round(value_kwh, 3),
                "sum": round(cumulative_kwh, 3),
            })

        # Incremental mode: hours already in HA skipped, sum continuing HA's (same rule as consumption)
        if initial_sum or last_date is not None:
            return self._continue_series(stats, last_date, initial_sum)
        return stats
