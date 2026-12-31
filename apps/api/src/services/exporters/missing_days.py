"""Jours absents du panneau Énergie de Home Assistant : classement et messages (MED-328, issues #302 et #287)

Un import peut réussir alors que des jours manquent : absents de la base locale, ou arrivés en base après un import qui
avait déjà dépassé leur date (le mode Différentiel ne revient jamais en arrière). Ce module dit lesquels, et pourquoi.
"""

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, NamedTuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

# Profondeur du contrôle : l'historique qu'Enedis peut rendre
CONTROL_DAYS = 1095
# Jusqu'à J-3, Enedis peut encore publier le jour ; la synchro ne le confirme jamais vide plus tôt
PENDING_DAYS = 3
# Au-delà, un message ne liste plus toutes ses plages (l'alternance de jours présents et absents en ferait des centaines)
MAX_RANGES = 10

DATA_TYPE_LABELS = {"consumption": "consommation", "production": "production"}


@dataclass(frozen=True)
class DayReport:
    """Jours à signaler pour un PDL et un type de donnée, triés. Un jour présent partout n'y figure pas"""

    # Ni en base ni dans Home Assistant, sans explication
    missing: tuple[date, ...] = ()
    # En base, absents de Home Assistant et antérieurs à sa dernière heure ou au point de reprise : seul un import Complet
    # les y mettrait
    full_import: tuple[date, ...] = ()
    # En base et exportables, sans aucun jour plus récent dans Home Assistant : l'import vient de les envoyer, en vain
    not_written: tuple[date, ...] = ()
    # Absents de la base mais récents : Enedis peut encore les publier
    pending: tuple[date, ...] = ()
    # Absents de la base, confirmés sans mesure par la passerelle
    confirmed_empty: tuple[date, ...] = ()
    # En base, mais l'exporteur ne sait pas encore les classer (calendrier Tempo, Zen Flex…)
    withheld: tuple[date, ...] = ()
    # Présents dans Home Assistant seulement : un import Complet les perdrait
    erased_by_full_import: tuple[date, ...] = ()

    @property
    def incomplete(self) -> bool:
        """Vrai s'il manque vraiment des jours, s'il faut un import Complet ou si Home Assistant a refusé des jours"""
        return bool(self.missing or self.full_import or self.not_written)


class LocalDays(NamedTuple):
    """Ce que la base locale sait des jours d'un PDL, pour un type de donnée"""

    base: set[date]
    confirmed_empty: set[date]


async def read_base_days(db: AsyncSession, pdl: str, model: Any) -> set[date]:
    """Jours en base d'un PDL, relevé quotidien ou courbe (`model` : ConsumptionData ou ProductionData)"""
    return set((await db.execute(select(model.date).where(model.usage_point_id == pdl).distinct())).scalars())


async def read_local_days(db: AsyncSession, pdl: str, *, has_consumption: bool) -> dict[str, LocalDays]:
    """Jours en base (relevé quotidien ou courbe) et jours confirmés vides, par type de donnée à contrôler

    La consommation d'un PDL production seule n'est pas contrôlée, ni la production d'un PDL qui n'en a pas.
    Les marqueurs sont lus sans leur délai de revérification (EMPTY_DAY_RETRY) : passé ce délai, un jour vide
    passerait pour manquant jusqu'à la synchro suivante.
    """
    from ...models.client_mode import ConfirmedEmptyDay, ConsumptionData, DataGranularity, ProductionData
    from ...models.pdl import PDL

    models: dict[str, Any] = {"consumption": ConsumptionData} if has_consumption else {}
    if (await db.execute(select(PDL.id).where(PDL.usage_point_id == pdl, PDL.has_production.is_(True)))).first():
        models["production"] = ProductionData

    local_days: dict[str, LocalDays] = {}
    for data_type, model in models.items():
        empty = await db.execute(
            select(ConfirmedEmptyDay.day).where(
                ConfirmedEmptyDay.usage_point_id == pdl,
                ConfirmedEmptyDay.data_type == data_type,
                ConfirmedEmptyDay.granularity == DataGranularity.DAILY.value,
            )
        )
        local_days[data_type] = LocalDays(await read_base_days(db, pdl, model), set(empty.scalars()))
    return local_days


def classify_days(
    *,
    today: date,
    base_days: Collection[date],
    producible_days: Collection[date],
    empty_days: Collection[date],
    ha_days: Collection[date] | None,
    sent_since: date | None = None,
) -> DayReport:
    """Classe chaque jour, du premier jour en base (3 ans au plus) jusqu'à hier

    Args:
        today: Jour courant, heure de Paris
        base_days: Jours qui ont un relevé en base, quotidien ou courbe
        producible_days: Jours pour lesquels l'exporteur produit au moins une heure
        empty_days: Jours confirmés sans mesure
        ha_days: Jours présents dans Home Assistant après l'import, None si la lecture a échoué
        sent_since: Premier jour envoyé par un import différentiel, None si tout l'historique l'a été
    """
    present = {day for day in ha_days or () if day < today}
    # Le jour courant compte ici : une heure de ce matin suffit pour que le Différentiel ne revienne plus sur hier
    last_present = max(ha_days, default=None) if ha_days else None
    erased = tuple(sorted(present - set(producible_days)))
    if not base_days:
        return DayReport(erased_by_full_import=erased)

    found: dict[str, list[date]] = {
        key: [] for key in ("missing", "full_import", "not_written", "pending", "confirmed_empty", "withheld")
    }
    day = max(min(base_days), today - timedelta(days=CONTROL_DAYS))
    while day < today:
        if day in present:
            pass
        elif day in base_days:
            if day not in producible_days:
                found["withheld"].append(day)
            elif last_present is not None and day < last_present:
                found["full_import"].append(day)
            elif ha_days is not None:
                # Jamais envoyé (production arrivée après coup, quand la consommation est déjà à jour) : relancer un
                # Différentiel n'y changerait rien
                unsent = sent_since is not None and day < sent_since
                found["full_import" if unsent else "not_written"].append(day)
        elif day >= today - timedelta(days=PENDING_DAYS):
            found["pending"].append(day)
        elif day in empty_days:
            found["confirmed_empty"].append(day)
        else:
            found["missing"].append(day)
        day += timedelta(days=1)
    return DayReport(erased_by_full_import=erased, **{key: tuple(days) for key, days in found.items()})


def _day_ranges(days: Iterable[date]) -> list[str]:
    """Plages de jours consécutifs, en toutes lettres"""
    ranges: list[tuple[date, date]] = []
    for day in sorted(set(days)):
        if ranges and day - ranges[-1][1] == timedelta(days=1):
            ranges[-1] = (ranges[-1][0], day)
        else:
            ranges.append((day, day))
    return [
        f"le {start:%d/%m/%Y}" if start == end else f"du {start:%d/%m/%Y} au {end:%d/%m/%Y}" for start, end in ranges
    ]


def format_day_ranges(days: Iterable[date], limit: int | None = None) -> str:
    """« du 08/12/2026 au 21/12/2026, le 24/12/2026 » ; au-delà de `limit` plages, les suivantes sont comptées"""
    ranges = _day_ranges(days)
    hidden = len(ranges) - limit if limit else 0
    if hidden <= 0:
        return ", ".join(ranges)
    return f"{', '.join(ranges[:limit])} et {hidden} autre{'s' if hidden > 1 else ''} plage{'s' if hidden > 1 else ''}"


def _count(days: Collection[date]) -> str:
    return f"{len(days)} jour{'s' if len(days) > 1 else ''}"


def report_messages(
    pdl: str, data_type: str, report: DayReport, erased_elsewhere: int = 0, foreign_series: bool = False
) -> tuple[list[str], list[str]]:
    """(avertissements, informations) d'un constat, en français

    `erased_elsewhere` : jours que seul Home Assistant a encore dans les AUTRES séries. L'import Complet efface toutes les
    séries du préfixe : le conseiller pour un PDL sans dire ce que les autres y perdraient serait un piège.
    `foreign_series` : Home Assistant a aussi des séries de PDL absents de cet export, que rien ne reconstruirait.
    """
    label = DATA_TYPE_LABELS[data_type]

    def message(days: Collection[date], text: str) -> str:
        return f"{pdl} : {text.format(count=_count(days), label=label, days=format_day_ranges(days, MAX_RANGES))}"

    warnings: list[str] = []
    if report.missing:
        warnings.append(
            message(report.missing, "il manque {count} de {label} dans la base locale et dans Home Assistant ({days})")
        )
    if report.full_import:
        text = (
            "{count} de {label} en base locale mais absent" + ("s" if len(report.full_import) > 1 else "")
            + " de Home Assistant ({days}). Le mode Différentiel ne revient pas en arrière : seul un import Complet "
            + ("les" if len(report.full_import) > 1 else "l'") + " ajoutera. "
        )
        if report.missing:
            text += "Attendez d'abord que la synchronisation ait récupéré les jours manquants, pour n'en lancer qu'un seul. "
        lost = [_count(report.erased_by_full_import) + " de {label}"] if report.erased_by_full_import else []
        if erased_elsewhere:
            lost.append(f"{erased_elsewhere} jour{'s' if erased_elsewhere > 1 else ''} d'autres séries")
        if lost:
            text += f"Attention, il effacerait {' et '.join(lost)} que la base locale ne peut pas reconstruire. "
        if foreign_series:
            text += "Il effacerait aussi les séries des PDL qui ne font pas partie de cet export. "
        warnings.append(message(report.full_import, text.rstrip()))

    if report.not_written:
        warnings.append(
            message(
                report.not_written,
                "{count} de {label} en base locale, mais pas enregistré"
                + ("s" if len(report.not_written) > 1 else "")
                + " par Home Assistant pendant cet import ({days}). Relancez un import ; si le message revient, "
                + "consultez les journaux du client.",
            )
        )

    notices: list[str] = []
    if report.pending:
        notices.append(message(report.pending, "{count} de {label} en attente chez Enedis ({days})"))
    if report.confirmed_empty:
        notices.append(message(report.confirmed_empty, "{count} de {label} sans mesure chez Enedis ({days})"))
    if report.withheld:
        notices.append(
            message(
                report.withheld,
                "{count} de {label} en base locale, pas encore exportable"
                + ("s" if len(report.withheld) > 1 else "")
                + " faute de calendrier tarifaire à jour ({days})",
            )
        )
    return warnings, notices
