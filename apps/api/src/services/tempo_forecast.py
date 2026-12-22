"""
Service de prévision Tempo basé sur l'algorithme RTE officiel

L'algorithme RTE utilise la consommation nette normalisée comparée à deux seuils :
- Seuil_Blanc+Rouge = A - B.JourTempo - C.StockRestant(Blanc+Rouge)
- Seuil_Rouge = A' - B'.JourTempo - C'.StockRestant(Rouge)

Où :
- Consommation nette = Consommation nationale - (Production solaire + Production éolienne)
- Consommation nette normalisée = (Consommation nette - 46050) / 2160

Paramètres calibrés (source RTE) :
- Blanc+Rouge : A=4, B=0.015, C=0.026
- Rouge : A'=3.15, B'=0.01, C'=0.031

Référence : Documentation RTE - Création de l'algorithme Tempo
https://www.services-rte.com/files/live/sites/services-rte/files/pdf/20160106_Methode_de_choix_des_jours_Tempo.pdf
"""

import logging
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from ..config import settings

logger = logging.getLogger(__name__)

# Paramètres calibrés par RTE (source: documentation officielle)
PARAMS_BLANC_ROUGE = {"A": 4.0, "B": 0.015, "C": 0.026}
PARAMS_ROUGE = {"A": 3.15, "B": 0.01, "C": 0.031}

# Normalisation officielle RTE 2016 (MED-238) : normalized = (conso_nette - 46050) / 2160.
# Les seuils RTE (A - B·JourTempo - C·Stock) sont exprimés dans cette unité : l'ancienne
# normalisation empirique (55000/8000, MED-235) écrasait d'un facteur ~3,7 le poids des seuils,
# donc du stock restant et de l'avancée de la saison. Le décalage de niveau de la consommation
# depuis 2016 est absorbé par la constante a des calibrations ci-dessous.
NORMALIZATION_OFFSET = 46050  # MW
NORMALIZATION_SCALE = 2160  # MW

# Paramètres de correction de température (source: document RTE 2016)
# γ est la sensibilité de la consommation à la température
# κ est la moyenne du quantile 30% de la température moyenne journalière
GAMMA = -0.1176  # Coefficient de correction température
KAPPA = 8.3042  # Température moyenne quantile 30% (°C)

# Quotas annuels Tempo
QUOTA_BLEU = 300
QUOTA_BLANC = 43
QUOTA_ROUGE = 22
TOTAL_DAYS = 365

# Probabilités calibrées (MED-235, #278 ; recalibrées en MED-238 pour la normalisation RTE) :
# régressions logistiques ajustées par apps/api/scripts/tempo_fit.py sur le rejeu
# (scripts/tempo_backtest.py) de la saison 2025-2026 (couleurs publiées, éCO2mix), mesurées
# hors échantillon sur 2026-2027. Elles remplacent les barèmes écrits à la main
# (zone bleue plafonnée à 95 %), qui ne battaient pas la climatologie en hiver.
#   P(non bleu)          = σ(a + b·(conso_norm - seuil_blanc_rouge) + c·samedi)
#   P(rouge | non bleu)  = σ(a + b·(conso_norm - seuil_rouge) + c·5·stock_rouge/jours_jusqu'au_31_mars)
# Deux jeux : avec production solaire/éolienne prévue (J+1, API RTE D-1) ou sans (J+2 à J+6).
CALIBRATION_NON_BLUE = {True: (-0.426, 0.46, -0.922), False: (-2.839, 0.448, -0.736)}
CALIBRATION_RED_SHARE = {True: (-10.211, 0.895, 4.186), False: (-18.147, 1.32, 4.404)}

# Journée Tempo (MED-238) : la consommation est moyennée de START h le jour J à START h le
# lendemain, comme RTE (06 h - 06 h) ; 0 = jour civil (avant MED-238, gardé pour le rejeu).
TEMPO_DAY_START_HOUR = 6
# Priorité des sources de consommation pour un même horodatage : la plus récente d'abord
CONSUMPTION_SOURCE_PRIORITY = ("D-1", "D-2", "WEEKLY")
# Heures du jour lui-même (6 h-24 h) couvertes par des valeurs, exigées pour calculer une journée
# Tempo (MED-238) : la nuit, avant publication RTE, D-1 n'a qu'un point et D-2 est vide ; sans ce
# seuil, J+2 était moyenné sur les seules heures 0-6 h du lendemain (6 points de nuit, biais vers
# le bleu). Couverture comptée en quarts d'heure, d'après end_date (une heure si elle manque).
MIN_TEMPO_DAY_HOURS = 12
COVERAGE_SLOT = timedelta(minutes=15)

# Types de production retranchés de la consommation (conso nette RTE)
GENERATION_TYPES = ("SOLAR", "WIND_ONSHORE", "WIND_OFFSHORE")

# Jours exclus du rouge par la CRE (décision du 21/10/2026) à partir de cette date : 24 et 31 décembre
CHRISTMAS_RED_EXCLUSION_START = date(2026, 11, 1)

# Version du modèle de prévision (MED-238) : enregistrée avec chaque prévision émise
# (table tempo_forecast_records) pour mesurer la justesse réelle version par version.
# À INCRÉMENTER à chaque changement de constante (normalisation, seuils, calibrations,
# règles de calendrier) : sinon les mesures de deux modèles différents se mélangent.
MODEL_VERSION = "2026.12.21.2"

# Couleurs publiées par RTE (MED-235) : ordre des probabilités bleu, blanc, rouge
PUBLISHED_COLORS = ("BLUE", "WHITE", "RED")
PUBLISHED_FORECAST_TYPE = "RTE_PUBLISHED"


def easter_sunday(year: int) -> date:
    """Dimanche de Pâques (algorithme de Meeus/Jones/Butcher)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    lv = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * lv) // 451
    month = (h + lv - 7 * m + 114) // 31
    day = (h + lv - 7 * m + 114) % 31 + 1
    return date(year, month, day)


def is_red_excluded_day(day: date) -> bool:
    """Jour jamais rouge (MED-238) : férié national, ou 24/31 décembre depuis le 1er novembre 2026 (CRE).

    Seul le rouge est exclu : un férié peut être blanc (1er janvier 2026).
    """
    easter = easter_sunday(day.year)
    holidays = {
        date(day.year, 1, 1),
        easter + timedelta(days=1),  # lundi de Pâques
        date(day.year, 5, 1),
        date(day.year, 5, 8),
        easter + timedelta(days=39),  # Ascension
        easter + timedelta(days=50),  # lundi de Pentecôte
        date(day.year, 7, 14),
        date(day.year, 8, 15),
        date(day.year, 11, 1),
        date(day.year, 11, 11),
        date(day.year, 12, 25),
    }
    if day in holidays:
        return True
    return day >= CHRISTMAS_RED_EXCLUSION_START and day.month == 12 and day.day in (24, 31)


# Tunnel mensuel des jours rouges (MED-270, #278) : délibération CRE 2026-189 du 21/10/2026,
# figure 1 p. 6. Cumul de rouges de la saison à la FIN de chaque mois : (minimum, maximum).
# La courbe guide (1/6/16/21/22) n'est pas encore utilisée (lot 2).
RED_TUNNEL: dict[int, tuple[int, int]] = {11: (0, 3), 12: (6, 6), 1: (13, 19), 2: (20, 22), 3: (22, 22)}
RED_TUNNEL_START = date(2026, 11, 1)


def red_candidates(
    year: int, month: int, after: date | None = None, published: dict[str, str] | None = None
) -> list[date]:
    """Jours du mois où un rouge peut encore tomber, dans l'ordre chronologique (MED-270).

    Jours ouvrés (lundi-vendredi) hors fériés et 24/31 décembre ; avec ``after``, seulement les
    jours strictement postérieurs ; un jour dont la couleur est publiée (``published``,
    YYYY-MM-DD -> couleur) n'est plus à tirer.
    """
    published = published or {}
    day = date(year, month, 1)
    days: list[date] = []
    while day.month == month:
        if (
            day.weekday() < 5
            and not is_red_excluded_day(day)
            and (after is None or day > after)
            and day.isoformat() not in published
        ):
            days.append(day)
        day += timedelta(days=1)
    return days


def red_tunnel_status(
    target_date: date,
    certain_reds: int,
    candidates: list[date],
    published: bool = False,
    reds_upper: int | None = None,
) -> dict[str, Any]:
    """État du tunnel mensuel des rouges pour un jour (MED-270).

    ``certain_reds`` : rouges CERTAINS de la saison jusqu'à la fin du mois de ``target_date``
    hors candidats incertains du mois (comptés, publiés même plus loin dans le mois, forcés) ;
    un rouge seulement prédit n'y entre jamais. ``reds_upper`` : borne haute du même cumul quand
    des jours incertains du mois précédent sont dans l'horizon (défaut : ``certain_reds``) ; le
    maximum se compare à la borne basse, le minimum à la borne haute. ``candidates`` : candidats
    encore à tirer dans le mois de ``target_date`` (jours incertains compris, jours déjà forcés
    retirés).

    États : ``None`` hors tunnel, ``published`` (couleur publiée, elle prime), ``not_candidate``
    (week-end, férié, 24/31 décembre), ``excluded`` (maximum du mois atteint), ``forced`` (il faut
    un rouge sur chacun des candidats restants), ``open`` sinon.
    """
    bounds = RED_TUNNEL.get(target_date.month) if target_date >= RED_TUNNEL_START else None
    if bounds is None:
        return {
            "red_tunnel_state": None,
            "red_required_month": None,
            "red_allowed_month": None,
            "red_candidates_month": None,
            "red_last_candidate": None,
            "red_threshold_stock": None,
        }
    minimum, maximum = bounds
    required = max(0, minimum - (certain_reds if reds_upper is None else reds_upper))
    allowed = max(0, maximum - certain_reds)
    if published:
        state = "published"
    elif target_date not in candidates:
        state = "not_candidate"
    elif allowed <= 0:
        state = "excluded"
    elif len(candidates) <= required:
        state = "forced"
    else:
        state = "open"
    return {
        "red_tunnel_state": state,
        "red_required_month": required,
        "red_allowed_month": allowed,
        "red_candidates_month": len(candidates),
        "red_last_candidate": bool(candidates) and candidates[-1] == target_date,
        "red_threshold_stock": None,
    }


def red_threshold_stock(red_remaining: int, allowed_month: int, month_candidates: int, season_candidates: int) -> int:
    """Stock rouge du seuil RTE dans le tunnel (MED-270, décision B de la pilote MED-135).

    La formule de seuil rapporte le stock à l'horizon de la SAISON : le stock autorisé du mois y
    entre au taux du mois ramené à la saison (autorisé x candidats de la saison / candidats du
    mois), plafonné au stock de la saison. Le mois ne pèse donc que s'il est plus rare que la
    saison ; un stock mensuel brut ferait paraître rare un mois qui ne l'est pas (rejeu 2026-2027 :
    rouges réels des 07 et 08/12 nettement baissés).
    """
    equivalent = round(allowed_month * season_candidates / max(1, month_candidates))
    return max(0, min(red_remaining, equivalent))


def distribute_reds(weights: dict[date, float], required: int) -> dict[date, float]:
    """Répartit ``required`` rouges (en %) sur des jours, au prorata de leurs poids (MED-271).

    Chaque jour est plafonné à 100 % ; l'excédent d'un jour plafonné se reverse sur les autres.
    Poids tous nuls (ou négligeables) : répartition uniforme.
    """
    result: dict[date, float] = {}
    free = dict(weights)
    total = 100.0 * min(required, len(weights))
    while free and total > 0:
        weight_sum = sum(max(0.0, w) for w in free.values())
        if weight_sum < 1e-12:
            shares = {day: total / len(free) for day in free}
        else:
            shares = {day: total * max(0.0, w) / weight_sum for day, w in free.items()}
        capped = [day for day, share in shares.items() if share >= 100.0]
        if not capped:
            result.update(shares)
            return result
        for day in capped:
            result[day] = 100.0
            total -= 100.0
            del free[day]
    result.update({day: 0.0 for day in free})
    return result


def round_tenths_keeping_sum(values: dict[date, float]) -> dict[date, float]:
    """Arrondit au dixième en gardant la somme arrondie (plus forts restes, MED-271).

    Arrondir chaque jour seul donne 33,4 + 33,3 + 33,2 = 99,9 au lieu de 100,0 (revue Codex
    rv-ylyjkm5b) : les dixièmes manquants vont aux jours dont la partie coupée est la plus grande.
    """
    tenths = {day: value * 10.0 for day, value in values.items()}
    floors = {day: math.floor(value + 1e-9) for day, value in tenths.items()}
    missing = round(sum(tenths.values())) - sum(floors.values())
    by_remainder = sorted(tenths, key=lambda day: (floors[day] - tenths[day], day))
    for day in by_remainder[: max(0, missing)]:
        floors[day] += 1
    return {day: floors[day] / 10.0 for day in values}


def rebalance_red(prob_blue: float, prob_white: float, prob_red: float) -> tuple[float, float, float]:
    """Impose P(rouge) à un jour et répartit le reste entre bleu et blanc au prorata (MED-271)."""
    prob_red = max(0.0, min(100.0, prob_red))
    rest = 100.0 - prob_red
    others = prob_blue + prob_white
    white = rest * prob_white / others if others > 0 else 0.0
    prob_red = round(prob_red, 1)
    prob_white = round(white, 1)
    return round(100.0 - prob_white - prob_red, 1), prob_white, prob_red


def red_sum_overrides(forecasts: list[Any], raw_red_by_day: dict[date, float]) -> dict[date, float]:
    """P(rouge) à imposer pour tenir l'invariant de somme du tunnel (MED-271).

    Pour chaque mois du tunnel dont le cumul de fin de mois est fixé (rouges requis = rouges
    autorisés > 0) et dont TOUS les candidats restants sont des jours ``open`` de l'horizon, la
    somme des P(rouge) de ces jours doit valoir 100 x rouges requis. Mois précédent incertain :
    requis et autorisés diffèrent (bornes haute et basse), rien n'est imposé.
    """
    by_month: dict[tuple[int, int], list[Any]] = {}
    for forecast in forecasts:
        if forecast.factors.get("red_tunnel_state") == "open":
            day = date.fromisoformat(forecast.date)
            by_month.setdefault((day.year, day.month), []).append(forecast)
    overrides: dict[date, float] = {}
    for open_days in by_month.values():
        first = open_days[0].factors
        required = first["red_required_month"]
        fixed = all(
            f.factors["red_required_month"] == required and f.factors["red_allowed_month"] == required
            for f in open_days
        )
        all_in_horizon = open_days[-1].factors["red_last_candidate"] and len(open_days) == first[
            "red_candidates_month"
        ]
        if not (fixed and required > 0 and all_in_horizon):
            continue
        weights = {date.fromisoformat(f.date): raw_red_by_day.get(date.fromisoformat(f.date), 0.0) for f in open_days}
        overrides.update(round_tenths_keeping_sum(distribute_reds(weights, required)))
    return overrides


def tempo_day_of(start: str, start_hour: int) -> str:
    """Journée Tempo (YYYY-MM-DD) d'un horodatage RTE : jour J de start_hour h à start_hour h le lendemain."""
    moment = datetime.fromisoformat(start)
    if moment.tzinfo is not None:
        moment = moment.astimezone(ZoneInfo("Europe/Paris"))
    return (moment - timedelta(hours=start_hour)).date().isoformat()


def coverage_slots(start: str, end: str | None) -> set[datetime]:
    """Quarts d'heure (UTC) couverts par une valeur RTE de start à end (une heure si end manque ou est illisible)."""
    begin = datetime.fromisoformat(start)
    if begin.tzinfo is None:
        begin = begin.replace(tzinfo=ZoneInfo("Europe/Paris"))
    stop = begin + timedelta(hours=1)
    if end:
        try:
            parsed = datetime.fromisoformat(end)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=ZoneInfo("Europe/Paris"))
            if parsed > begin:
                stop = parsed
        except ValueError:
            pass
    begin = begin.astimezone(ZoneInfo("UTC"))
    stop = stop.astimezone(ZoneInfo("UTC"))
    slot = begin.replace(minute=begin.minute - begin.minute % 15, second=0, microsecond=0)
    slots = set()
    while slot < stop:
        slots.add(slot)
        slot += COVERAGE_SLOT
    return slots


def is_whole_day_value(value: dict[str, Any]) -> bool:
    """Valeur RTE qui couvre une journée entière (end_date - start_date >= 20 h)."""
    end = value.get("end_date")
    if not end:
        return False
    try:
        span = datetime.fromisoformat(end) - datetime.fromisoformat(value["start_date"])
    except (TypeError, ValueError):
        return False
    return span >= timedelta(hours=20)


def tempo_day_key(day: Any) -> str:
    """Date YYYY-MM-DD d'un TempoDay : son id, sinon sa date (datetime avant date)."""
    day_id = getattr(day, "id", None)
    if isinstance(day_id, str) and len(day_id) == 10:
        return day_id
    value = day.date
    if isinstance(value, datetime):
        return value.astimezone(ZoneInfo("Europe/Paris")).date().isoformat() if value.tzinfo else value.date().isoformat()
    return value.isoformat()


def tempo_day_color(day: Any) -> str:
    """Couleur d'un TempoDay sous forme de chaîne (enum ou chaîne)."""
    return str(getattr(day.color, "value", day.color))


def split_season_days(days: Any, reference_date: date) -> tuple[dict[str, int], dict[str, str]]:
    """Sépare les jours Tempo connus en stock consommé et couleurs déjà publiées.

    - comptes : jours de la saison de ``reference_date``, du 1er septembre à la date de
      référence INCLUSE (même règle pour la route et le scheduler, MED-235) ;
    - publiés : jours strictement postérieurs à la date de référence (J+1 publié vers 11 h).
    """
    season_start = (
        date(reference_date.year, 9, 1) if reference_date.month >= 9 else date(reference_date.year - 1, 9, 1)
    ).isoformat()
    ref = reference_date.isoformat()
    counts = dict.fromkeys(PUBLISHED_COLORS, 0)
    published: dict[str, str] = {}
    for day in days:
        key, color = tempo_day_key(day), tempo_day_color(day)
        if color not in counts:
            continue
        if season_start <= key <= ref:
            counts[color] += 1
        elif key > ref:
            published[key] = color
    return counts, published


@dataclass
class ConsumptionForecast:
    """Prévision de consommation pour un jour"""

    date: str  # YYYY-MM-DD
    consumption_mw: float  # Consommation nationale prévue (MW)
    solar_mw: float  # Production solaire prévue (MW)
    wind_mw: float  # Production éolienne prévue (MW)
    net_consumption: float  # Consommation nette (MW)
    normalized_consumption: float  # Consommation nette normalisée
    forecast_type: str  # Type de prévision (D-1, D-2, WEEKLY, ESTIMATED)


@dataclass
class TempoDayForecast:
    """Prévision Tempo pour un jour"""

    date: str  # YYYY-MM-DD
    day_in_season: int  # Jour dans la saison Tempo (1-365)
    probability_blue: float  # Probabilité jour bleu (0-100)
    probability_white: float  # Probabilité jour blanc (0-100)
    probability_red: float  # Probabilité jour rouge (0-100)
    most_likely: str  # Couleur la plus probable (BLUE, WHITE, RED)
    confidence: str  # Niveau de confiance (high, medium, low)
    threshold_white_red: float  # Seuil blanc+rouge calculé
    threshold_red: float  # Seuil rouge calculé
    normalized_consumption: float | None  # Consommation nette normalisée (si disponible)
    forecast_type: str  # Type de données (RTE_FORECAST, HISTORICAL, ESTIMATED)
    factors: dict  # Facteurs explicatifs


class TempoForecastService:
    """Service de prévision Tempo utilisant les APIs RTE"""

    def __init__(self) -> None:
        self.base_url = settings.RTE_BASE_URL
        self.client_id = settings.RTE_CLIENT_ID
        self.client_secret = settings.RTE_CLIENT_SECRET
        self.token_url = f"{self.base_url}/token/oauth/"
        # API Consumption v1 - Prévisions de consommation
        self.consumption_url = f"{self.base_url}/open_api/consumption/v1/short_term"
        self.weekly_forecast_url = f"{self.base_url}/open_api/consumption/v1/weekly_forecasts"
        # API Generation Forecast v3 - Prévisions de production
        self.generation_forecast_url = f"{self.base_url}/open_api/generation_forecast/v3/forecasts"
        self._access_token: str | None = None
        self._token_expires_at: datetime | None = None

    async def _get_access_token(self) -> str:
        """Obtenir un token OAuth2 pour les APIs RTE"""
        from datetime import UTC

        if self._access_token and self._token_expires_at:
            if datetime.now(UTC) < self._token_expires_at:
                return self._access_token

        async with httpx.AsyncClient() as client:
            response = await client.post(
                self.token_url,
                data={"grant_type": "client_credentials"},
                auth=(self.client_id, self.client_secret),
            )
            response.raise_for_status()
            data = response.json()

            self._access_token = data["access_token"]
            expires_in = data.get("expires_in", 3600)
            self._token_expires_at = datetime.now(UTC) + timedelta(seconds=expires_in - 300)

            return self._access_token

    async def fetch_consumption_forecast(
        self, start_date: date, end_date: date
    ) -> list[dict[str, Any]]:
        """
        Récupérer les prévisions de consommation depuis l'API RTE Consumption

        L'API short_term supporte :
        - D-1 : prévision pour J+1 (demain)
        - D-2 : prévision pour J+2 (après-demain)

        Args:
            start_date: Date de début (utilisé pour déterminer les jours à récupérer)
            end_date: Date de fin

        Returns:
            Liste des prévisions de consommation (D-1 et D-2)
        """
        token = await self._get_access_token()
        paris_tz = ZoneInfo("Europe/Paris")
        from datetime import time

        results: list[dict[str, Any]] = []

        # Récupérer D-1 (J+1) et D-2 (J+2)
        forecast_configs = [
            ("D-1", date.today() + timedelta(days=1)),
            ("D-2", date.today() + timedelta(days=2)),
        ]

        async with httpx.AsyncClient(timeout=30.0) as client:
            for forecast_type, target_date in forecast_configs:
                next_day = target_date + timedelta(days=1)
                start_dt = datetime.combine(target_date, time(0, 0, 0)).replace(tzinfo=paris_tz)
                end_dt = datetime.combine(next_day, time(0, 0, 0)).replace(tzinfo=paris_tz)

                logger.info(f"[RTE] Fetching consumption forecast {forecast_type} for {target_date}")

                try:
                    response = await client.get(
                        self.consumption_url,
                        params={
                            "type": forecast_type,
                            "start_date": start_dt.isoformat(),
                            "end_date": end_dt.isoformat(),
                        },
                        headers={
                            "Authorization": f"Bearer {token}",
                            "Accept": "application/json",
                        },
                    )

                    if response.status_code == 200:
                        data = response.json()
                        entries = data.get("short_term", [])
                        logger.info(
                            f"[RTE] Consumption forecast {forecast_type} received: {len(entries)} entries"
                        )
                        results.extend(entries)
                    else:
                        logger.warning(
                            f"[RTE] Consumption API {forecast_type} error: {response.status_code}"
                        )
                except Exception as e:
                    logger.warning(f"[RTE] Error fetching consumption {forecast_type}: {e}")

        return results

    async def fetch_weekly_forecast(self) -> list[dict[str, Any]]:
        """
        Récupérer les prévisions hebdomadaires (J+3 à J+9) depuis l'API RTE

        Returns:
            Liste des prévisions hebdomadaires
        """
        token = await self._get_access_token()

        logger.info("[RTE] Fetching weekly consumption forecast")

        async with httpx.AsyncClient() as client:
            response = await client.get(
                self.weekly_forecast_url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                },
            )

            if response.status_code != 200:
                logger.warning(f"[RTE] Weekly forecast API error: {response.status_code} - {response.text}")
                return []

            data = response.json()
            return data.get("weekly_forecasts", [])

    async def fetch_generation_forecast(
        self, start_date: date, end_date: date
    ) -> list[dict[str, Any]]:
        """
        Récupérer les prévisions de production (solaire, éolien) depuis l'API RTE Generation Forecast v2

        L'API fournit des prévisions D-3, D-2, D-1 et intraday en MW.

        Args:
            start_date: Date de début
            end_date: Date de fin

        Returns:
            Liste des prévisions de production
        """
        token = await self._get_access_token()
        paris_tz = ZoneInfo("Europe/Paris")

        # API v3 Generation Forecast : seul D-1 est disponible
        # L'API RTE ne fournit les prévisions de production (solaire, éolien)
        # que pour J+1 (demain) avec le type D-1.
        # Les types D-2 et D-3 retournent systématiquement 400 Bad Request.
        from datetime import time

        logger.info(f"[RTE] Fetching generation forecast from {start_date} to {end_date}")

        results: list[dict[str, Any]] = []

        # Production types à récupérer
        prod_types = ["SOLAR", "WIND_ONSHORE", "WIND_OFFSHORE"]

        # Seul J+1 (D-1) est disponible pour les prévisions de production
        tomorrow = date.today() + timedelta(days=1)

        # Vérifier si J+1 est dans la plage demandée
        if start_date <= tomorrow <= end_date:
            current_date = tomorrow
            forecast_type = "D-1"
            start_dt = datetime.combine(current_date, time(0, 0, 0)).replace(tzinfo=paris_tz)
            end_dt = datetime.combine(current_date + timedelta(days=1), time(0, 0, 0)).replace(tzinfo=paris_tz)

            for prod_type in prod_types:
                try:
                    async with httpx.AsyncClient() as client:
                        response = await client.get(
                            self.generation_forecast_url,
                            params={
                                "start_date": start_dt.isoformat(),
                                "end_date": end_dt.isoformat(),
                                "production_type": prod_type,
                                "type": forecast_type,
                            },
                            headers={
                                "Authorization": f"Bearer {token}",
                                "Accept": "application/json",
                            },
                            timeout=30.0,
                        )

                        if response.status_code == 200:
                            data = response.json()
                            forecasts = data.get("forecasts", [])
                            for forecast in forecasts:
                                forecast["production_type"] = prod_type
                                results.append(forecast)
                        elif response.status_code != 400:
                            # Log uniquement les erreurs autres que 400 (données non disponibles)
                            logger.warning(
                                f"[RTE] Generation forecast error for {prod_type} ({forecast_type}): "
                                f"{response.status_code}"
                            )
                except Exception as e:
                    logger.warning(f"[RTE] Error fetching {prod_type} ({forecast_type}): {e}")

        logger.info(f"[RTE] Generation forecast: received {len(results)} total forecast(s)")

        return results

    def get_season_start(self, target_date: date) -> date:
        """Retourne la date de début de la saison Tempo pour une date donnée"""
        if target_date.month >= 9:
            return date(target_date.year, 9, 1)
        else:
            return date(target_date.year - 1, 9, 1)

    def get_day_in_season(self, target_date: date) -> int:
        """Calcule le numéro du jour dans la saison Tempo (1 = 1er septembre)"""
        season_start = self.get_season_start(target_date)
        return (target_date - season_start).days + 1

    def calculate_thresholds(
        self, day_in_season: int, white_remaining: int, red_remaining: int
    ) -> tuple[float, float]:
        """
        Calcule les seuils selon les formules RTE officielles

        Args:
            day_in_season: Numéro du jour dans la saison (1-365)
            white_remaining: Jours blancs restants
            red_remaining: Jours rouges restants

        Returns:
            Tuple (seuil_blanc_rouge, seuil_rouge)
        """
        blanc_rouge_remaining = white_remaining + red_remaining

        # Formule RTE : Seuil = A - B.JourTempo - C.StockRestant
        seuil_blanc_rouge = (
            PARAMS_BLANC_ROUGE["A"]
            - PARAMS_BLANC_ROUGE["B"] * day_in_season
            - PARAMS_BLANC_ROUGE["C"] * blanc_rouge_remaining
        )

        seuil_rouge = (
            PARAMS_ROUGE["A"]
            - PARAMS_ROUGE["B"] * day_in_season
            - PARAMS_ROUGE["C"] * red_remaining
        )

        return seuil_blanc_rouge, seuil_rouge

    def normalize_consumption(self, net_consumption_mw: float) -> float:
        """
        Normalise la consommation nette selon la formule RTE

        Args:
            net_consumption_mw: Consommation nette en MW

        Returns:
            Consommation nette normalisée (sans unité)
        """
        return (net_consumption_mw - NORMALIZATION_OFFSET) / NORMALIZATION_SCALE

    def is_in_red_calendar(self, target_date: date) -> bool:
        """
        Vérifie si la date est dans le calendrier rouge (1er nov - 31 mars)
        Les jours rouges ne peuvent être tirés que du 1er novembre au 31 mars, jamais un jour
        férié ni, depuis le 1er novembre 2026, le 24 ou le 31 décembre (MED-238).
        """
        return target_date.month in [11, 12, 1, 2, 3] and not is_red_excluded_day(target_date)

    def is_in_white_calendar(self, target_date: date, is_weekend: bool) -> bool:
        """
        Vérifie si la date est dans le calendrier blanc.
        Les jours blancs peuvent être tirés toute l'année, sauf le dimanche.
        """
        # Dimanche = weekday() == 6
        return target_date.weekday() != 6

    def calculate_probabilities(
        self,
        normalized_consumption: float | None,
        threshold_white_red: float,
        threshold_red: float,
        day_in_season: int,
        is_winter: bool,
        is_weekend: bool,
        blue_remaining: int,
        white_remaining: int,
        red_remaining: int,
        is_sunday: bool = False,
        target_date: date | None = None,
        has_generation: bool = False,
        raw_red: bool = False,
    ) -> tuple[float, float, float]:
        """
        Calcule les probabilités de chaque couleur selon l'algorithme RTE officiel.

        Référence : Document RTE "Méthode de choix des jours Tempo" (page 5)

        L'algorithme RTE compare la consommation nette normalisée à deux seuils :
        1. Si Conso > Seuil_Blanc+Rouge :
           - Si Conso > Seuil_Rouge ET dans Calendrier_rouge → ROUGE
           - Sinon si dans Calendrier_blanc → BLANC
           - Sinon → BLEU
        2. Sinon → BLEU

        Avec une consommation prévue, les probabilités viennent d'une régression logistique
        calibrée sur les couleurs publiées (MED-235, voir CALIBRATION_NON_BLUE) ; sans
        consommation, d'une estimation par les quotas restants.

        ``raw_red`` (MED-271) : avec une consommation prévue, rend les trois parts NON arrondies
        (poids de la répartition des rouges du mois, et rapport bleu/blanc du rééquilibrage).

        Returns:
            Tuple (prob_blue, prob_white, prob_red) en pourcentages
        """
        days_remaining = max(1, TOTAL_DAYS - day_in_season)
        # MED-235 : la date cible vient de l'appelant (rejeu, date de référence), jamais de
        # date.today() ; à défaut, saison de la date du jour (ancien comportement).
        if target_date is None:
            target_date = self.get_season_start(date.today()) + timedelta(days=day_in_season - 1)
        is_sunday = target_date.weekday() == 6

        # ══════════════════════════════════════════════════════════════════════
        # CONTRAINTE ABSOLUE N°1 : Les dimanches sont TOUJOURS 100% bleu
        # Les jours blancs ne peuvent pas être tirés le dimanche (règle RTE)
        # ══════════════════════════════════════════════════════════════════════
        if is_sunday:
            return 100.0, 0.0, 0.0

        # Vérifier les contraintes calendaires
        in_red_calendar = self.is_in_red_calendar(target_date) and not is_weekend
        in_white_calendar = self.is_in_white_calendar(target_date, is_weekend)

        # CONTRAINTE ABSOLUE N°2 : Les weekends (samedi) ne peuvent JAMAIS être rouges
        can_be_red = in_red_calendar and red_remaining > 0 and not is_weekend
        can_be_white = in_white_calendar and white_remaining > 0

        if normalized_consumption is not None:
            return self._calibrated_probabilities(
                normalized_consumption,
                threshold_white_red,
                threshold_red,
                target_date,
                red_remaining,
                can_be_white,
                can_be_red,
                has_generation,
                raw_red=raw_red,
            )

        else:
            # ══════════════════════════════════════════════════════════════════
            # Estimation sans données RTE : utilise les quotas restants
            # ══════════════════════════════════════════════════════════════════

            # Probabilités de base selon les quotas restants
            if days_remaining > 0:
                prob_blue = (blue_remaining / days_remaining) * 100
                prob_white = (white_remaining / days_remaining) * 100 if can_be_white else 0
                prob_red = (red_remaining / days_remaining) * 100 if can_be_red else 0
            else:
                prob_blue, prob_white, prob_red = 82.2, 11.8, 6.0

            # Ajustements saisonniers
            if is_winter and can_be_red:
                # En hiver, les jours rouge/blanc sont plus probables
                if prob_blue > 55:
                    transfer = min(30, prob_blue - 55)
                    prob_blue -= transfer
                    prob_white += transfer * 0.55
                    prob_red += transfer * 0.45
            elif not is_winter:
                # Hors période rouge, transférer rouge vers bleu
                if prob_red > 0:
                    prob_blue += prob_red * 0.8
                    prob_white += prob_red * 0.2
                    prob_red = 0

            # Weekends (samedi) : jamais rouge, probabilité bleu plus élevée
            # Observation Selectra 17/01/2026 : ~71% bleu, ~30% blanc pour un samedi
            if is_weekend:
                if prob_red > 0:
                    prob_blue += prob_red * 0.7
                    prob_white += prob_red * 0.3
                    prob_red = 0
                # Boost bleu significatif pour les samedis (RTE les évite pour blanc/rouge)
                if prob_blue < 70:
                    deficit = 70 - prob_blue
                    prob_blue = 70
                    prob_white = max(0, prob_white - deficit)

        # ══════════════════════════════════════════════════════════════════════
        # Contraintes finales de stock
        # ══════════════════════════════════════════════════════════════════════
        if red_remaining <= 0 and prob_red > 0:
            prob_blue += prob_red * 0.5
            prob_white += prob_red * 0.5
            prob_red = 0

        if white_remaining <= 0 and prob_white > 0:
            prob_blue += prob_white
            prob_white = 0

        # Contrainte calendaire finale : pas de rouge hors nov-mars ou weekend
        if (not in_red_calendar or is_weekend) and prob_red > 0:
            prob_blue += prob_red * 0.8
            prob_white += prob_red * 0.2
            prob_red = 0

        # ══════════════════════════════════════════════════════════════════════
        # Normalisation finale (total = 100%)
        # ══════════════════════════════════════════════════════════════════════
        total = prob_blue + prob_white + prob_red
        if total > 0:
            prob_blue = round((prob_blue / total) * 100, 1)
            prob_white = round((prob_white / total) * 100, 1)
            prob_red = round(100 - prob_blue - prob_white, 1)
        else:
            prob_blue, prob_white, prob_red = 82.2, 11.8, 6.0

        # ══════════════════════════════════════════════════════════════════════
        # Ajustement samedi APRÈS normalisation (Selectra: ~71% bleu, ~30% blanc)
        # Le samedi est traité différemment car RTE évite de l'utiliser pour blanc
        # ══════════════════════════════════════════════════════════════════════
        if is_weekend and not is_sunday:
            # Samedi : boost vers bleu (~70%), reste en blanc (~30%)
            if prob_blue < 70:
                transfer = min(70 - prob_blue, prob_white)
                prob_blue += transfer
                prob_white -= transfer
            # S'assurer que le total reste 100%
            prob_red = max(0, 100.0 - prob_blue - prob_white)

        return max(0, prob_blue), max(0, prob_white), max(0, prob_red)

    def _calibrated_probabilities(
        self,
        normalized_consumption: float,
        threshold_white_red: float,
        threshold_red: float,
        target_date: date,
        red_remaining: int,
        can_be_white: bool,
        can_be_red: bool,
        has_generation: bool,
        raw_red: bool = False,
    ) -> tuple[float, float, float]:
        """Probabilités calibrées sur les couleurs publiées (MED-235, #278).

        P(non bleu) d'après l'écart au seuil blanc+rouge (et le samedi), puis la part du rouge
        d'après l'écart au seuil rouge et la pression du stock rouge jusqu'au 31 mars. Les
        contraintes de calendrier et de stock restent absolues.
        """
        import math

        def sigma(z: float) -> float:
            return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))

        a, b, c = CALIBRATION_NON_BLUE[has_generation]
        is_saturday = 1.0 if target_date.weekday() == 5 else 0.0
        p_non_blue = sigma(a + b * (normalized_consumption - threshold_white_red) + c * is_saturday)

        red_share = 0.0
        if can_be_red:
            march_end = date(target_date.year if target_date.month <= 3 else target_date.year + 1, 3, 31)
            pressure = red_remaining / max(1, (march_end - target_date).days)
            ra, rb, rc = CALIBRATION_RED_SHARE[has_generation]
            red_share = sigma(ra + rb * (normalized_consumption - threshold_red) + rc * 5 * pressure)
        if not can_be_white:
            # Plus de blanc possible : la part non bleue va au rouge s'il est permis, sinon au bleu
            red_share = 1.0 if can_be_red else 0.0
            if not can_be_red:
                p_non_blue = 0.0

        if raw_red:
            # Parts NON arrondies (MED-271) : une part rouge arrondie à 0,0 sur tous les candidats
            # n'aurait plus rien à répartir, et une part blanche arrondie à 0,0 perdrait son
            # rapport au bleu lors du rééquilibrage (revue Codex rv-ylyjkm5b)
            return 100.0 * (1.0 - p_non_blue), 100.0 * p_non_blue * (1.0 - red_share), 100.0 * p_non_blue * red_share
        prob_red = round(100.0 * p_non_blue * red_share, 1)
        prob_white = round(100.0 * p_non_blue * (1.0 - red_share), 1)
        prob_blue = round(100.0 - prob_white - prob_red, 1)
        return prob_blue, prob_white, prob_red

    def get_confidence_level(
        self,
        prob_blue: float,
        prob_white: float,
        prob_red: float,
        days_ahead: int,
        has_consumption_data: bool,
        is_sunday: bool = False,
    ) -> str:
        """Détermine le niveau de confiance de la prédiction (MED-235, #278).

        « high » est réservé aux certitudes : dimanche (jamais blanc ni rouge) et couleur
        publiée par RTE (posée par get_forecasts). Une prévision reste au mieux « medium »,
        d'après la calibration mesurée par scripts/tempo_backtest.py : à J+1, une couleur
        donnée à 80 % ou plus s'est vérifiée 9 fois sur 10 ; de J+2 à J+6, seules les
        prévisions à 90 % ou plus le sont (sous 90 %, moins d'une fois sur deux en hiver).
        """
        if is_sunday:
            return "high"
        if not has_consumption_data:
            return "low"

        max_prob = max(prob_blue, prob_white, prob_red)
        if days_ahead <= 1:
            return "medium" if max_prob >= 80 else "low"
        return "medium" if max_prob >= 90 else "low"

    async def get_forecasts(
        self,
        days_ahead: int,
        blue_used: int,
        white_used: int,
        red_used: int,
        reference_date: date | None = None,
        published_colors: dict[str, str] | None = None,
    ) -> list[TempoDayForecast]:
        """
        Génère les prévisions Tempo pour les N prochains jours

        Args:
            days_ahead: Nombre de jours à prévoir (max 6)
            blue_used: Jours bleus déjà utilisés cette saison
            white_used: Jours blancs déjà utilisés cette saison
            red_used: Jours rouges déjà utilisés cette saison
            reference_date: Date de référence (défaut: aujourd'hui)
            published_colors: Couleurs déjà publiées par RTE après la date de référence
                (YYYY-MM-DD -> BLUE/WHITE/RED). Un jour publié sort à 100 % de sa couleur
                (MED-235, #278) et décompte le stock des jours suivants.

        Returns:
            Liste de prévisions TempoDayForecast (J+1 à J+6)
        """
        # Limite à 6 jours : au-delà, les données RTE (weekly_forecast) deviennent
        # trop incertaines et l'API ne fournit pas de prévisions éoliennes
        days_ahead = min(days_ahead, 6)

        if reference_date is None:
            reference_date = date.today()

        # Quotas restants
        blue_remaining = max(0, QUOTA_BLEU - blue_used)
        white_remaining = max(0, QUOTA_BLANC - white_used)
        red_remaining = max(0, QUOTA_ROUGE - red_used)
        initial_quotas = (blue_remaining, white_remaining, red_remaining)

        # Récupérer les prévisions de consommation RTE
        end_date = reference_date + timedelta(days=days_ahead)
        consumption_data: dict[str, dict[str, Any]] = {}
        generation_data: dict[str, dict[str, float]] = {}

        # Consommation par horodatage, avec sa source (une seule valeur gardée par horodatage :
        # la source la plus prioritaire, D-1 avant D-2 avant l'hebdomadaire)
        consumption_points: dict[str, tuple[int, str, float, bool, str | None]] = {}

        def add_consumption(source: str, value: dict[str, Any]) -> None:
            rank = CONSUMPTION_SOURCE_PRIORITY.index(source) if source in CONSUMPTION_SOURCE_PRIORITY else 99
            current = consumption_points.get(value["start_date"])
            if current is None or rank < current[0]:
                consumption_points[value["start_date"]] = (
                    rank, source, value.get("value", 0), is_whole_day_value(value), value.get("end_date")
                )
        # date -> type de production -> horodatage -> MW (doublons d'horodatage écrasés)
        daily_generation_values: dict[str, dict[str, dict[str, float]]] = {}

        try:
            # Prévisions court terme (D-1, D-2) - valeurs horaires en MW
            short_term = await self.fetch_consumption_forecast(reference_date, end_date)
            for forecast in short_term:
                forecast_type = forecast.get("type", "UNKNOWN")
                for value in forecast.get("values", []):
                    add_consumption(forecast_type, value)

            # Prévisions hebdomadaires (J+3 à J+9) - valeurs horaires en MW
            weekly = await self.fetch_weekly_forecast()
            for forecast in weekly:
                for value in forecast.get("values", []):
                    add_consumption("WEEKLY", value)

            # Prévisions de production (solaire, éolien) - valeurs horaires en MW
            generation = await self.fetch_generation_forecast(reference_date, end_date)
            for forecast in generation:
                prod_type = forecast.get("production_type", "")
                if prod_type not in GENERATION_TYPES:
                    continue
                for value in forecast.get("values", []):
                    dt = datetime.fromisoformat(value["start_date"])
                    date_key = dt.strftime("%Y-%m-%d")
                    by_type = daily_generation_values.setdefault(date_key, {})
                    by_type.setdefault(prod_type, {})[value["start_date"]] = value.get("value", 0)

            # MOYENNE de consommation sur la journée Tempo (méthode RTE, page 2 : « consommation
            # nette moyenne journalière, sur des journées de type Tempo (06h - 06h) », MED-238).
            # Journées de 23 h ou 25 h : moyenne des points présents. La journée J+1 prend ses
            # heures 0-6 h de J+2 dans la prévision D-2, publiée le jour du calcul. Type affiché :
            # source majoritaire de la journée.
            by_day: dict[str, list[tuple[str, float]]] = {}
            # Heures 0-6 h de chaque jour civil (valeurs horaires) : fin de la journée Tempo de la veille
            nights: dict[str, list[tuple[str, float]]] = {}
            # Couverture du jour lui-même : quarts d'heure de 6 h-24 h couverts (start_date à
            # end_date), ou valeur journalière ; une journée faite de la seule nuit du lendemain, ou
            # de quelques points épars, n'est pas calculée.
            own_slots: dict[str, set[datetime]] = {}
            whole_days: set[str] = set()
            for start, (_, source, mw, whole_day, end) in consumption_points.items():
                # Une valeur journalière (pas d'un jour) garde son jour civil : décalée de 6 h,
                # elle tomberait sur la veille
                day_key = tempo_day_of(start, 0 if whole_day else TEMPO_DAY_START_HOUR)
                by_day.setdefault(day_key, []).append((source, mw))
                civil_day = tempo_day_of(start, 0)
                if whole_day:
                    whole_days.add(day_key)
                elif civil_day != day_key:
                    nights.setdefault(civil_day, []).append((source, mw))
                else:
                    own_slots.setdefault(day_key, set()).update(coverage_slots(start, end))
            # Nuit du lendemain sans valeur horaire (source suivante journalière, ou absente) :
            # persistance de la nuit du jour même, comme le rejeu, plutôt qu'une moyenne sur 6 h-24 h
            # seulement, sans les heures creuses (biais vers le blanc et le rouge).
            for date_key, points in by_day.items():
                next_day = (date.fromisoformat(date_key) + timedelta(days=1)).isoformat()
                if next_day not in nights and date_key in nights:
                    points.extend(nights[date_key])
            for date_key, points in by_day.items():
                covered = len(own_slots.get(date_key, ())) * COVERAGE_SLOT
                if date_key not in whole_days and covered < timedelta(hours=MIN_TEMPO_DAY_HOURS):
                    continue
                sources = [source for source, _ in points]
                consumption_data[date_key] = {
                    "forecast_type": max(set(sources), key=sources.count),
                    "consumption_mw": sum(mw for _, mw in points) / len(points),
                }

            # Production : moyenne du jour CIVIL (l'API D-1 ne couvre que 00-24 h de J+1). Sur la
            # journée Tempo, le solaire est nul la nuit et l'éolien de 0-6 h est pris par persistance.
            # Production moyenne journalière PAR TYPE, puis somme des types (MED-238) :
            # l'éolien terrestre et en mer étaient moyennés ensemble, soit environ la moitié de
            # l'éolien total, alors que le calibrage (rejeu) se fait sur l'éolien total.
            for date_key, by_type in daily_generation_values.items():
                averages = {
                    prod_type: sum(points.values()) / len(points) for prod_type, points in by_type.items() if points
                }
                generation_data[date_key] = {
                    "solar": averages.get("SOLAR", 0.0),
                    "wind": averages.get("WIND_ONSHORE", 0.0) + averages.get("WIND_OFFSHORE", 0.0),
                }

        except Exception as e:
            logger.warning(f"[TEMPO FORECAST] Error fetching RTE data: {e}")

        def run_days(
            red_overrides: dict[date, float],
        ) -> tuple[list[TempoDayForecast], dict[date, float]]:
            """Une passe sur l'horizon. ``red_overrides`` : P(rouge) imposée à des jours ``open``
            (invariant de somme du tunnel, MED-271). Rend les prévisions et la part rouge NON
            arrondie des jours ``open`` (poids de la répartition)."""
            blue_remaining, white_remaining, red_remaining = initial_quotas
            forecasts = []
            raw_red_by_day: dict[date, float] = {}

            # Tunnel mensuel des rouges (MED-270) : cumul des rouges CERTAINS (comptés, publiés,
            # forcés plus tôt dans la boucle), candidats de chaque mois comptés après la référence.
            forced_days: set[date] = set()
            month_candidates: dict[tuple[int, int], list[date]] = {}
            published_reds = [
                date.fromisoformat(key)
                for key, color in (published_colors or {}).items()
                if color == "RED" and key > reference_date.isoformat()
            ]

            def candidates_of(year: int, month: int) -> list[date]:
                if (year, month) not in month_candidates:
                    month_candidates[(year, month)] = red_candidates(
                        year, month, after=reference_date, published=published_colors
                    )
                return [d for d in month_candidates[(year, month)] if d not in forced_days]

            def tunnel_reds(target: date) -> tuple[int, int]:
                """Bornes basse et haute des rouges de la saison jusqu'à la fin du mois de ``target``,
                hors candidats incertains de ce mois (revue Codex rv-ha43l3oi n° 2 et 3)."""
                month_start = target.replace(day=1)
                month_end = (month_start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
                in_month = sum(month_start <= d <= month_end for d in published_reds)
                in_month += sum(d >= month_start for d in forced_days)
                # Rouges certains jusqu'à la fin du mois précédent : comptés, publiés, forcés
                before = red_used + sum(d < month_start for d in published_reds)
                before += sum(d < month_start for d in forced_days)
                previous = (month_start - timedelta(days=1)).replace(day=1)
                previous_bounds = RED_TUNNEL.get(previous.month) if previous >= RED_TUNNEL_START else None
                if previous_bounds is None or reference_date >= month_start:
                    return before + in_month, before + in_month
                # Jours incertains du mois précédent dans l'horizon : sa borne de fin de mois encadre
                # le cumul au début de ce mois
                uncertain = len(candidates_of(previous.year, previous.month))
                lower = max(before, previous_bounds[0])
                upper = max(lower, min(previous_bounds[1], before + uncertain))
                return lower + in_month, upper + in_month

            for i in range(1, days_ahead + 1):
                target_date = reference_date + timedelta(days=i)
                date_key = target_date.isoformat()
                day_in_season = self.get_day_in_season(target_date)

                # Période hivernale et type de jour
                is_winter = target_date.month in [11, 12, 1, 2, 3]
                is_weekend = target_date.weekday() >= 5
                is_sunday = target_date.weekday() == 6  # Dimanche = weekday 6

                published = (published_colors or {}).get(date_key)
                is_published = published in PUBLISHED_COLORS
                month_key = (target_date.year, target_date.month)
                candidates = candidates_of(*month_key)
                reds_lower, reds_upper = tunnel_reds(target_date)
                tunnel = red_tunnel_status(
                    target_date, reds_lower, candidates, published=is_published, reds_upper=reds_upper
                )
                tunnel_state = tunnel["red_tunnel_state"]
                # Stock rouge du jour. Exclu par le maximum du mois : plus de rouge possible
                # (can_be_red False). Ouvert : le tunnel permet encore un rouge certain, un rouge
                # seulement prédit plus tôt ne doit pas vider le stock (revue Codex n° 4).
                if tunnel_state == "excluded":
                    red_stock_for_day = 0
                elif tunnel_state == "open":
                    red_stock_for_day = max(red_remaining, 1)
                else:
                    red_stock_for_day = red_remaining
                if tunnel_state is not None:
                    # Candidats restants de la saison : ceux du mois, puis ceux des mois suivants jusqu'à mars
                    season_candidates = len(candidates)
                    year, month = month_key
                    while month != 3:
                        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
                        season_candidates += len(candidates_of(year, month))
                    tunnel["red_threshold_stock"] = red_threshold_stock(
                        red_stock_for_day, tunnel["red_allowed_month"], len(candidates), season_candidates
                    )

                # Calcul des seuils. Dans le tunnel, le stock du seuil rouge est borné par ce que le
                # mois autorise encore, au taux ramené à la saison (red_threshold_stock) ; le seuil
                # blanc+rouge garde le stock de la saison.
                threshold_white_red, threshold_red = self.calculate_thresholds(
                    day_in_season, white_remaining, red_remaining
                )
                if tunnel_state is not None:
                    _, threshold_red = self.calculate_thresholds(
                        day_in_season, white_remaining, tunnel["red_threshold_stock"]
                    )

                # Calcul de la consommation nette normalisée si données disponibles
                normalized_consumption = None
                forecast_type = "ESTIMATED"

                if date_key in consumption_data:
                    cons = consumption_data[date_key]["consumption_mw"]
                    gen = generation_data.get(date_key, {"solar": 0, "wind": 0})
                    net_consumption = cons - gen["solar"] - gen["wind"]
                    normalized_consumption = self.normalize_consumption(net_consumption)
                    forecast_type = consumption_data[date_key]["forecast_type"]

                    logger.debug(
                        f"[TEMPO] {date_key}: conso_nette={net_consumption:.0f}MW, "
                        f"normalisée={normalized_consumption:.2f}"
                    )

                if is_published:
                    # Couleur publiée par RTE : elle prime sur toute prévision et toute règle
                    # de calendrier (MED-235, #278).
                    prob_blue, prob_white, prob_red = (
                        100.0 if published == color else 0.0 for color in PUBLISHED_COLORS
                    )
                    most_likely = str(published)
                    confidence = "high"
                    forecast_type = PUBLISHED_FORECAST_TYPE
                elif tunnel_state == "forced":
                    # Il faut un rouge sur chacun des candidats restants du mois : rouge certain
                    prob_blue, prob_white, prob_red = 0.0, 0.0, 100.0
                    most_likely = "RED"
                    confidence = "high"
                else:
                    # Calcul des probabilités
                    probability_args = (
                        normalized_consumption,
                        threshold_white_red,
                        threshold_red,
                        day_in_season,
                        is_winter,
                        is_weekend,
                        blue_remaining,
                        white_remaining,
                        red_stock_for_day,
                        is_sunday,
                    )
                    has_generation = date_key in generation_data
                    prob_blue, prob_white, prob_red = self.calculate_probabilities(
                        *probability_args, target_date=target_date, has_generation=has_generation
                    )
                    if tunnel_state == "open":
                        raw_blue, raw_white, raw_red_by_day[target_date] = self.calculate_probabilities(
                            *probability_args, target_date=target_date, has_generation=has_generation, raw_red=True
                        )
                        if target_date in red_overrides:
                            # Rapport bleu/blanc pris avant arrondi (revue Codex rv-ylyjkm5b)
                            prob_blue, prob_white, prob_red = rebalance_red(
                                raw_blue, raw_white, red_overrides[target_date]
                            )

                    # Couleur la plus probable
                    probs = {"BLUE": prob_blue, "WHITE": prob_white, "RED": prob_red}
                    most_likely = max(probs, key=lambda x: probs[x])

                    # Niveau de confiance
                    # Dimanches = "high" car c'est une contrainte RTE absolue (100% bleu)
                    confidence = self.get_confidence_level(
                        prob_blue, prob_white, prob_red, i, normalized_consumption is not None, is_sunday
                    )

                # Facteurs explicatifs ; entrées du calcul gardées pour l'historique (MED-238)
                consumption = consumption_data.get(date_key, {}).get("consumption_mw")
                generation_day = generation_data.get(date_key)
                factors = {
                    "is_winter": is_winter,
                    "is_weekend": is_weekend,
                    "days_remaining_in_season": TOTAL_DAYS - day_in_season,
                    "blue_remaining": blue_remaining,
                    "white_remaining": white_remaining,
                    "red_remaining": red_remaining,
                    "has_rte_data": normalized_consumption is not None,
                    "consumption_mw": round(consumption, 1) if consumption is not None else None,
                    "solar_mw": round(generation_day["solar"], 1) if generation_day is not None else None,
                    "wind_mw": round(generation_day["wind"], 1) if generation_day is not None else None,
                    "has_generation": generation_day is not None,
                    **tunnel,
                }
                if tunnel_state == "open" and target_date in red_overrides:
                    factors["red_month_normalized"] = True

                forecast = TempoDayForecast(
                    date=date_key,
                    day_in_season=day_in_season,
                    probability_blue=prob_blue,
                    probability_white=prob_white,
                    probability_red=prob_red,
                    most_likely=most_likely,
                    confidence=confidence,
                    threshold_white_red=round(threshold_white_red, 3),
                    threshold_red=round(threshold_red, 3),
                    normalized_consumption=(
                        round(normalized_consumption, 3) if normalized_consumption is not None else None
                    ),
                    forecast_type=forecast_type,
                    factors=factors,
                )

                forecasts.append(forecast)

                # Rouges certains pour le tunnel : publiés (published_reds) ou forcés, jamais
                # seulement prédits
                if tunnel_state == "forced":
                    forced_days.add(target_date)

                # Mise à jour des quotas pour le jour suivant
                if most_likely == "BLUE":
                    blue_remaining = max(0, blue_remaining - 1)
                elif most_likely == "WHITE":
                    white_remaining = max(0, white_remaining - 1)
                elif most_likely == "RED":
                    red_remaining = max(0, red_remaining - 1)

            return forecasts, raw_red_by_day

        # Invariant de somme du tunnel (MED-271) : quand le cumul de fin de mois est fixé
        # (rouges requis = rouges autorisés) et que tous les candidats restants du mois sont dans
        # l'horizon, leurs P(rouge) se partagent exactement les rouges requis. Seconde passe
        # seulement si une retouche est due : les quotas des jours suivants suivent la couleur
        # retouchée.
        forecasts, raw_red_by_day = run_days({})
        overrides = red_sum_overrides(forecasts, raw_red_by_day)
        if overrides:
            forecasts, _ = run_days(overrides)
        return forecasts


# Singleton
tempo_forecast_service = TempoForecastService()


FORECAST_CACHE_TTL_SECONDS = 4 * 3600
FORECAST_MAX_DAYS = 6


# Mode client : publications connues quand la réponse de la passerelle a été mise en cache
# (champ privé, retiré avant de répondre ; MED-235, revue Codex rv-eeh8hh59)
PUBLISHED_AT_FETCH_KEY = "_published_at_fetch"


def forecast_cache_key(current_date: date, days: int) -> str:
    """Clé de cache d'une réponse /tempo/forecast (partagée par la route et le scheduler).

    MODEL_VERSION y figure (MED-271) : une montée de version du modèle invalide d'elle-même
    les prévisions déjà en cache, sans purge de Valkey ; les clés de l'ancienne version
    expirent avec leur TTL (FORECAST_CACHE_TTL_SECONDS). Pendant un déploiement progressif,
    chaque version de pod lit et écrit sa propre clé.
    """
    return f"tempo:forecast:{MODEL_VERSION}:{current_date.isoformat()}:{days}"


async def load_season_days(db: Any, current_date: date, days: int) -> tuple[dict[str, int], dict[str, str]]:
    """Lit les jours Tempo de la saison et de l'horizon, et les sépare (stock, publiés).

    Bornes larges d'un jour : ``TempoDay.date`` est minuit heure de Paris, soit la veille en
    UTC ; le tri fin se fait sur l'id YYYY-MM-DD par ``split_season_days``.
    """
    from .rte import rte_service

    paris = ZoneInfo("Europe/Paris")
    season = tempo_forecast_service.get_season_start(current_date) - timedelta(days=1)
    start = datetime(season.year, season.month, season.day, tzinfo=paris)
    last = current_date + timedelta(days=days + 1)
    end = datetime(last.year, last.month, last.day, tzinfo=paris)
    tempo_days = await rte_service.get_tempo_days(db, start, end)
    return split_season_days(tempo_days, current_date)


def serialize_forecast(f: TempoDayForecast) -> dict[str, Any]:
    return {
        "date": f.date,
        "day_in_season": f.day_in_season,
        "probability_blue": f.probability_blue,
        "probability_white": f.probability_white,
        "probability_red": f.probability_red,
        "most_likely": f.most_likely,
        "confidence": f.confidence,
        "threshold_white_red": f.threshold_white_red,
        "threshold_red": f.threshold_red,
        "normalized_consumption": f.normalized_consumption,
        "forecast_type": f.forecast_type,
        "factors": f.factors,
    }


async def build_forecast_payload(
    counts: dict[str, int], published: dict[str, str], current_date: date, days: int
) -> dict[str, Any]:
    """Calcule la réponse /tempo/forecast (mode serveur), commune à la route et au scheduler."""
    season_start = tempo_forecast_service.get_season_start(current_date)
    # Toujours l'horizon complet, puis les `days` premiers jours : l'invariant de somme du tunnel
    # dépend des candidats présents dans l'horizon, un même jour aurait sinon une probabilité qui
    # change avec `days`, et l'historique (clé jour, date de calcul, version) garderait la
    # dernière écrite (MED-271, revue Codex rv-ylyjkm5b)
    forecasts = await tempo_forecast_service.get_forecasts(
        days_ahead=max(days, FORECAST_MAX_DAYS),
        blue_used=counts["BLUE"],
        white_used=counts["WHITE"],
        red_used=counts["RED"],
        reference_date=current_date,
        published_colors=published,
    )
    return {
        "season": f"{season_start.year}/{season_start.year + 1}",
        "season_stats": {
            "blue_used": counts["BLUE"],
            "blue_remaining": QUOTA_BLEU - counts["BLUE"],
            "white_used": counts["WHITE"],
            "white_remaining": QUOTA_BLANC - counts["WHITE"],
            "red_used": counts["RED"],
            "red_remaining": QUOTA_ROUGE - counts["RED"],
        },
        "forecasts": [serialize_forecast(f) for f in forecasts[:days]],
        "algorithm_info": {
            "description": "Algorithme basé sur les seuils RTE officiels",
            "params_blanc_rouge": dict(PARAMS_BLANC_ROUGE),
            "params_rouge": dict(PARAMS_ROUGE),
            "formula_blanc_rouge": "Seuil = A - B × JourTempo - C × StockRestant(Blanc+Rouge)",
            "formula_rouge": "Seuil = A' - B' × JourTempo - C' × StockRestant(Rouge)",
        },
        "cached_at": datetime.now(ZoneInfo("UTC")).isoformat(),
        "cache_ttl_hours": FORECAST_CACHE_TTL_SECONDS // 3600,
    }


def matches_published(payload: dict[str, Any], published: dict[str, str]) -> bool:
    """Vrai si chaque jour publié de la réponse y figure déjà en couleur RTE publiée.

    Une réponse calculée avant la publication de J+1 (vers 11 h) ne l'est pas : elle doit
    être recalculée, pour J+1 comme pour le stock des jours suivants (MED-235, #278).
    """
    for forecast in payload.get("forecasts") or []:
        color = published.get(forecast.get("date"))
        if color and (
            forecast.get("forecast_type") != PUBLISHED_FORECAST_TYPE or forecast.get("most_likely") != color
        ):
            return False
    return True


def apply_published_colors(payload: dict[str, Any], published: dict[str, str]) -> dict[str, Any]:
    """Recouvre une réponse (passerelle en mode client) par les couleurs publiées connues."""
    forecasts = []
    for forecast in payload.get("forecasts") or []:
        color = published.get(forecast.get("date"))
        if color in PUBLISHED_COLORS:
            forecast = {
                **forecast,
                "probability_blue": 100.0 if color == "BLUE" else 0.0,
                "probability_white": 100.0 if color == "WHITE" else 0.0,
                "probability_red": 100.0 if color == "RED" else 0.0,
                "most_likely": color,
                "confidence": "high",
                "forecast_type": PUBLISHED_FORECAST_TYPE,
            }
        forecasts.append(forecast)
    return {**payload, "forecasts": forecasts}
