"""Base Exporter Class

Abstract base class for all exporters.
"""

import logging
import dataclasses
from abc import ABC, abstractmethod
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .analysis_period import analysis_year_window, load_analysis_period
from .ejp_rule import EjpRanges, is_ejp
from .offer_rules import apply_offer_rule, offer_rule_of
from .tariff import (
    DEFAULT_OFFPEAK_RANGES,
    ZEN_FLEX_OFFPEAK_RANGES,
    SeasonalRanges,
    TariffProfile,
    effective_option,
    hp_hc_window_start,
    is_tempo,
    is_unknown_day,
    is_zen_flex_offer,
    parse_full_offpeak_days,
    parse_offpeak_ranges,
    summarize_hp_hc_kwh,
    tariff_profile,
    usual_ranges,
    with_seasons,
)

logger = logging.getLogger(__name__)


async def pdls_without_consumption(db: AsyncSession, usage_point_ids: list[str]) -> set[str]:
    """PDL production seule (has_consumption=False) parmi usage_point_ids (#234, MED-173)

    Un PDL absent de la base garde le défaut du modèle (consommation active), comme la synchro.
    Garde commune aux exports Home Assistant, MQTT et VictoriaMetrics, et au chemin per-PDL du planificateur.
    """
    if not usage_point_ids:
        return set()
    from ...models.pdl import PDL

    result = await db.execute(
        select(PDL.usage_point_id).where(PDL.usage_point_id.in_(usage_point_ids), PDL.has_consumption.is_(False))
    )
    return set(result.scalars().all())


class BaseExporter(ABC):
    """Abstract base class for data exporters

    All exporters must implement:
    - test_connection(): Verify the connection to the target
    - export_consumption(): Export consumption data
    - export_production(): Export production data
    """

    def __init__(self, config: dict[str, Any]) -> None:
        """Initialize exporter with configuration

        Args:
            config: Type-specific configuration dict
        """
        self.config = config
        self._validate_config()

    @abstractmethod
    def _validate_config(self) -> None:
        """Validate the configuration

        Raises:
            ValueError if configuration is invalid
        """
        pass

    @abstractmethod
    async def test_connection(self) -> bool:
        """Test the connection to the export target

        Returns:
            True if connection successful

        Raises:
            Exception if connection fails
        """
        pass

    @abstractmethod
    async def export_consumption(
        self,
        usage_point_id: str,
        data: list[dict[str, Any]],
        granularity: str,
    ) -> int:
        """Export consumption data

        Args:
            usage_point_id: PDL number
            data: List of consumption records
            granularity: 'daily' or 'detailed'

        Returns:
            Number of records exported
        """
        pass

    @abstractmethod
    async def export_production(
        self,
        usage_point_id: str,
        data: list[dict[str, Any]],
        granularity: str,
    ) -> int:
        """Export production data

        Args:
            usage_point_id: PDL number
            data: List of production records
            granularity: 'daily' or 'detailed'

        Returns:
            Number of records exported
        """
        pass

    async def _shared_pdls(self, db: AsyncSession, usage_point_ids: list[str]) -> set[str]:
        """PDL partagés (MED-112) parmi usage_point_ids : retirés, leurs données sont purgées (MED-330)"""
        if not usage_point_ids:
            return set()
        from ...models.pdl import PDL

        result = await db.execute(
            select(PDL.usage_point_id).where(PDL.usage_point_id.in_(usage_point_ids), PDL.shared_owner_id.is_not(None))
        )
        return set(result.scalars().all())

    async def _pdls_without_consumption(self, db: AsyncSession, usage_point_ids: list[str]) -> set[str]:
        """PDL production seule parmi usage_point_ids : cf. pdls_without_consumption"""
        return await pdls_without_consumption(db, usage_point_ids)

    async def _removed_shares(self, db: AsyncSession, shared: set[str]) -> set[str]:
        """PDL de `shared` (partagés au début du passage) absents de la base : retirés et purgés entre-temps (MED-330)

        Un PDL du compte peut n'avoir aucune ligne locale (#234) : il n'est jamais dans `shared`, donc jamais écarté.
        """
        if not shared:
            return set()
        from ...models.pdl import PDL

        result = await db.execute(select(PDL.usage_point_id).where(PDL.usage_point_id.in_(shared)))
        return shared - set(result.scalars().all())

    async def _get_pdl_contract_info(
        self, db: AsyncSession, pdl: str
    ) -> tuple[TariffProfile, list[tuple[int, int]], int | None]:
        """Récupère le profil tarifaire, les plages HC et la puissance souscrite d'un PDL

        - Profil : règle unique de tariff.effective_option (issue #294), l'offre choisie dans le client,
          puis PDL.pricing_option (option de la passerelle). ContractData.pricing_option n'est qu'un repli :
          en mode client, il porte le code d'acheminement Enedis (distribution_tariff, ex. BTINFMUDT), pas
          l'option fournisseur.
        - Plages HC et puissance : saisie marquée de l'utilisateur, sinon ContractData (cache contrat Enedis du
          mode client), sinon PDL : règle unique de effective_contract.effective_values (MED-295).
          Plages lues quel que soit leur format de stockage (cf. tariff.parse_offpeak_ranges).
        - Offre choisie EDF Zen Flex : plages HC de la grille fournisseur (hc_schedules de l'offre,
          sinon 13h-18h et 20h-8h), pas celles du contrat Enedis, et profil HC/HP quelle que soit
          l'option du PDL (le week-end Zen Flex a aussi ses heures pleines).
        - Offre Tempo choisie : 22h-6h, les heures creuses de l'option Tempo, quelles que soient les plages
          enregistrées (lecture seule, elles ne sont pas modifiées). Option Tempo sans offre Tempo : les plages
          enregistrées, 22h-6h s'il n'y en a pas.
        - Offre choisie avec une règle de fournisseur (week-end, jours fériés, heures creuses fixées par l'offre) :
          plages du jour de offer_rules.OfferRanges, comme la page Euro (MED-311). Sans offre choisie, aucun
          fournisseur n'est connu : l'option du PDL et ses plages.
        - Aucune plage connue ni jour coché entièrement creux : 22h-6h pour une offre de week-end aux heures du compteur,
          comme les pages (MED-318) ; liste vide pour un HC/HP ordinaire, l'appelant décide (tariff.usual_ranges).
        - EJP (offre choisie ou option du PDL) : heures normales et de pointe du calendrier d'EDF (ejp_rule.EjpRanges),
          jamais les heures creuses, saisons ou jours cochés du compteur (issue #299).

        Returns:
            Tuple (profil tarifaire, plages HC en minutes, subscribed_power_kva)
        """
        from ...models.client_mode import ContractData
        from ...models.energy_provider import EnergyOffer, EnergyProvider
        from ...models.pdl import PDL
        from ..custom_offers import is_custom_provider
        from ..effective_contract import effective_values

        result = await db.execute(
            select(PDL.pricing_option, PDL.offpeak_hours, PDL.subscribed_power, PDL.selected_offer_id).where(
                PDL.usage_point_id == pdl
            )
        )
        pdl_data = result.first()
        result = await db.execute(
            select(ContractData.pricing_option, ContractData.offpeak_hours, ContractData.subscribed_power).where(
                ContractData.usage_point_id == pdl
            )
        )
        contract = result.first()

        subscribed_power, offpeak_ranges = effective_values(
            pdl_data.subscribed_power if pdl_data else None,
            pdl_data.offpeak_hours if pdl_data else None,
            contract.subscribed_power if contract else None,
            contract.offpeak_hours if contract else None,
        )
        # Jours entièrement creux : saisis dans le client, Enedis ne les fournit pas
        full_days = parse_full_offpeak_days(pdl_data.offpeak_hours) if pdl_data else frozenset()

        offer = None
        selected_offer_id = getattr(pdl_data, "selected_offer_id", None) if pdl_data else None
        if selected_offer_id:
            result = await db.execute(
                select(
                    EnergyOffer.offer_type,
                    EnergyOffer.name,
                    EnergyOffer.hc_schedules,
                    EnergyOffer.provider_id,
                    EnergyProvider.name.label("provider_name"),
                )
                .outerjoin(EnergyProvider, EnergyProvider.id == EnergyOffer.provider_id)
                .where(EnergyOffer.id == selected_offer_id)
            )
            offer = result.first()

        # Option résolue AVANT tariff_profile : un code d'acheminement remplacé par l'offre choisie
        # ne doit pas journaliser « non reconnue … export en BASE » alors que l'export suit l'offre.
        pricing_option = effective_option(
            pdl_data.pricing_option if pdl_data else None,
            offer.offer_type if offer else None,
            contract.pricing_option if contract else None,
            custom_offer=is_custom_provider(getattr(offer, "provider_id", None)),
        )
        profile = tariff_profile(pricing_option)

        if offer and is_zen_flex_offer(offer.offer_type, offer.name):
            offpeak_ranges = parse_offpeak_ranges(offer.hc_schedules)
            if not offpeak_ranges:
                if offer.hc_schedules:
                    logger.warning(f"[EXPORT] PDL {pdl} : hc_schedules illisible ({offer.hc_schedules!r}), grille Zen Flex EDF")
                offpeak_ranges = ZEN_FLEX_OFFPEAK_RANGES
            profile = dataclasses.replace(tariff_profile("ZEN_FLEX"), zen_flex=True)

        if profile.family == "TEMPO" and (not offpeak_ranges or (offer and is_tempo(offer.offer_type))):
            offpeak_ranges = list(DEFAULT_OFFPEAK_RANGES)

        # Heures creuses saisonnières saisies dans le client (clé « seasons » du PDL), sauf grilles
        # fournisseur : Tempo (22h-6h toute l'année, hors réforme des heures creuses) et Zen Flex
        zen_flex = offer is not None and is_zen_flex_offer(offer.offer_type, offer.name)
        if pdl_data and profile.family == "HC_HP" and not zen_flex:
            offpeak_ranges = with_seasons(offpeak_ranges, pdl_data.offpeak_hours)

        # Jours entièrement creux saisis dans le client : mêmes exclusions que les saisons (grilles
        # fournisseur fixes de Tempo et Zen Flex, une journée Tempo ne devient jamais HC entière)
        if profile.family == "HC_HP" and not zen_flex:
            profile = dataclasses.replace(profile, full_offpeak_days=full_days)
            if offer:
                rule = offer_rule_of(offer.offer_type, offer.name, getattr(offer, "provider_name", None))
                profile, offpeak_ranges = apply_offer_rule(rule, profile, offpeak_ranges)
            # Week-end creux sans plage ni jour coché (OHM) : 22h-6h en semaine, comme les pages (MED-318). Un HC/HP
            # ordinaire garde sa liste vide : rien ne dit alors quand il est creux, et aucune ventilation n'est publiée.
            if profile.weekend_offpeak and not offpeak_ranges and not profile.full_offpeak_days:
                offpeak_ranges = SeasonalRanges(
                    usual_ranges(offpeak_ranges, profile.full_offpeak_days), fingerprint_base=offpeak_ranges
                )
            if is_ejp(pricing_option):
                from ..edf_ejp import load_ejp_calendar

                offpeak_ranges = EjpRanges(await load_ejp_calendar(db), offpeak_ranges, profile)
                profile = tariff_profile(pricing_option)
        return profile, offpeak_ranges, subscribed_power

    async def _get_hp_hc_summary(self, db: AsyncSession, pdl: str, today: date) -> dict[str, float] | None:
        """Totaux HP/HC (kWh) d'hier, de la semaine, du mois et de l'année d'un PDL

        None pour un contrat BASE, sans plage HC (ni week-end creux, ni jour entièrement creux), ou sans donnée détaillée
        (30 min) : la ventilation HP/HC n'est pas calculable à partir des seuls totaux journaliers. None aussi en EJP
        tant qu'un jour de la période manque au calendrier : un total partiel passerait pour complet.
        """
        from ...models.client_mode import ConsumptionData, DataGranularity

        profile, offpeak_ranges, _ = await self._get_pdl_contract_info(db, pdl)
        if profile.family == "BASE" or (
            not offpeak_ranges and not profile.weekend_offpeak and not profile.full_offpeak_days
        ):
            return None
        # « Année » = période d'analyse enregistrée (MED-38), année civile sans préférence
        year_start, _ = analysis_year_window(await load_analysis_period(db, pdl), today)

        result = await db.execute(
            select(
                ConsumptionData.date,
                ConsumptionData.interval_start,
                ConsumptionData.value,
                ConsumptionData.raw_data,
            ).where(
                ConsumptionData.usage_point_id == pdl,
                ConsumptionData.date >= hp_hc_window_start(today, year_start),
                ConsumptionData.granularity == DataGranularity.DETAILED,
            )
        )
        detailed = result.all()
        if not detailed:
            return None
        unknown = sorted({row.date for row in detailed if is_unknown_day(offpeak_ranges, row.date)})
        if unknown:
            logger.warning(
                f"[EXPORT] PDL {pdl} : {len(unknown)} jours absents du calendrier EJP depuis le {unknown[0]}, "
                "totaux heures normales et de pointe non publiés"
            )
            return None
        return summarize_hp_hc_kwh(
            detailed,
            today,
            offpeak_ranges,
            profile.weekend_offpeak,
            full_days=profile.full_offpeak_days,
            year_start=year_start,
        )

    async def close(self) -> None:
        """Close any open connections"""
        pass

    async def read_metrics(self, usage_point_ids: list[str] | None = None) -> dict[str, Any]:
        """Read metrics from the export destination

        Retrieves the current state of exported metrics from the target system.
        This allows users to verify what data has been sent and is currently stored.

        Args:
            usage_point_ids: Optional list of PDL numbers to filter metrics

        Returns:
            Dict containing:
            - success: bool indicating if read was successful
            - metrics: list of metric objects with name, value, timestamp, etc.
            - errors: list of any errors encountered
            - timestamp: when the read was performed

        Note:
            Not all exporters support reading back metrics. Those that don't
            should return success=False with an appropriate message.
        """
        return {
            "success": False,
            "message": "La lecture des métriques n'est pas supportée pour cet exporteur",
            "metrics": [],
            "errors": [],
        }
