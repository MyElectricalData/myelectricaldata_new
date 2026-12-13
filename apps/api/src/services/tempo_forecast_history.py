"""Historique des prévisions Tempo émises et justesse mesurée (MED-238).

- ``record_forecasts`` : écrit les prévisions d'un calcul de /tempo/forecast (mode serveur, route et
  scheduler). Upsert sur (jour du calcul, jour visé, version) : plusieurs workers et pods écrivent
  en même temps, le dernier calcul du jour l'emporte. Les jours déjà publiés par RTE (100 %) ne
  sont jamais écrits. Une erreur d'écriture est journalisée et avalée : la prévision sert quand même.
- ``accuracy_report`` : justesse et score de Brier par version du modèle et par horizon, contre les
  couleurs publiées (``TempoDay``). Un jour sans couleur publiée n'est pas compté.

Le Brier est la somme sur les trois couleurs de (p - observé)², probabilités ramenées à [0, 1],
comme ``scripts/tempo_backtest.py`` : les deux mesures sont comparables.
"""

import logging
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.tempo_day import TempoDay
from ..models.tempo_forecast_record import TempoForecastRecord
from . import tempo_forecast

logger = logging.getLogger(__name__)

COLORS = ("BLUE", "WHITE", "RED")
DEFAULT_MIN_SAMPLES = 30
WINTER_MONTHS = (11, 12, 1, 2, 3)

UPSERT_KEY = ("reference_date", "target_date", "model_version")


def _record_values(payload: dict[str, Any], reference_date: date, computed_at: datetime) -> list[dict[str, Any]]:
    """Lignes à écrire pour un payload /tempo/forecast (jours publiés par RTE exclus)."""
    version = tempo_forecast.MODEL_VERSION  # lue à l'appel : une montée de version s'applique sans relance
    rows = []
    for forecast in payload.get("forecasts", []):
        if forecast.get("forecast_type") == tempo_forecast.PUBLISHED_FORECAST_TYPE:
            continue
        target = date.fromisoformat(forecast["date"])
        factors = forecast.get("factors") or {}
        rows.append(
            {
                "reference_date": reference_date,
                "target_date": target,
                "horizon": (target - reference_date).days,
                "model_version": version,
                "computed_at": computed_at,
                "probability_blue": forecast["probability_blue"],
                "probability_white": forecast["probability_white"],
                "probability_red": forecast["probability_red"],
                "most_likely": forecast["most_likely"],
                "forecast_type": forecast.get("forecast_type") or "UNKNOWN",
                "consumption_mw": factors.get("consumption_mw"),
                "solar_mw": factors.get("solar_mw"),
                "wind_mw": factors.get("wind_mw"),
                "normalized_consumption": forecast.get("normalized_consumption"),
                "threshold_white_red": forecast.get("threshold_white_red"),
                "threshold_red": forecast.get("threshold_red"),
                "blue_remaining": factors.get("blue_remaining", 0),
                "white_remaining": factors.get("white_remaining", 0),
                "red_remaining": factors.get("red_remaining", 0),
                "has_generation": bool(factors.get("has_generation", False)),
            }
        )
    return rows


def _upsert_statement(dialect: str, rows: list[dict[str, Any]]) -> Any:
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert  # type: ignore[assignment]
    else:
        raise RuntimeError(f"Dialecte non pris en charge pour l'historique Tempo : {dialect}")
    stmt = insert(TempoForecastRecord).values(rows)
    updated = {key: stmt.excluded[key] for key in rows[0] if key not in UPSERT_KEY}
    return stmt.on_conflict_do_update(index_elements=list(UPSERT_KEY), set_=updated)


async def record_forecasts(db: AsyncSession, payload: dict[str, Any], reference_date: date) -> int:
    """Enregistre les prévisions non publiées d'un calcul ; rend le nombre de lignes écrites (0 si échec)."""
    rows = _record_values(payload, reference_date, datetime.now(UTC))
    if not rows:
        return 0
    try:
        await db.execute(_upsert_statement(db.get_bind().dialect.name, rows))
        await db.commit()
    except Exception as e:
        logger.warning(f"[TEMPO FORECAST HISTORY] Écriture de l'historique impossible : {e}")
        try:
            await db.rollback()
        except Exception as rollback_error:
            logger.warning(f"[TEMPO FORECAST HISTORY] Rollback impossible : {rollback_error}")
        return 0
    logger.info(f"[TEMPO FORECAST HISTORY] {len(rows)} prévisions enregistrées (v{tempo_forecast.MODEL_VERSION})")
    return len(rows)


def _metrics(samples: list[tuple[TempoForecastRecord, str]], min_samples: int) -> dict[str, Any]:
    n = len(samples)
    hits = sum(record.most_likely == real for record, real in samples)
    brier = sum(
        sum(
            (getattr(record, f"probability_{color.lower()}") / 100 - (1.0 if real == color else 0.0)) ** 2
            for color in COLORS
        )
        for record, real in samples
    )
    return {
        "n": n,
        "accuracy": round(hits / n, 4),
        "brier": round(brier / n, 4),
        "reliable": n >= min_samples,
        "first_target": min(record.target_date for record, _ in samples).isoformat(),
        "last_target": max(record.target_date for record, _ in samples).isoformat(),
    }


def _group(samples: list[tuple[TempoForecastRecord, str]], min_samples: int) -> list[dict[str, Any]]:
    groups: dict[tuple[str, int], list[tuple[TempoForecastRecord, str]]] = {}
    for record, real in samples:
        groups.setdefault((record.model_version, record.horizon), []).append((record, real))
    return [
        {"model_version": version, "horizon": horizon, **_metrics(group, min_samples)}
        for (version, horizon), group in sorted(groups.items())
    ]


async def _published_samples(db: AsyncSession) -> list[tuple[TempoForecastRecord, str]]:
    """Prévisions enregistrées dont le jour visé a une couleur publiée, avec cette couleur."""
    records = (
        await db.execute(
            select(TempoForecastRecord).where(
                TempoForecastRecord.forecast_type != tempo_forecast.PUBLISHED_FORECAST_TYPE
            )
        )
    ).scalars().all()
    targets = sorted({record.target_date.isoformat() for record in records})
    published: dict[str, str] = {}
    if targets:
        days = (await db.execute(select(TempoDay).where(TempoDay.id.in_(targets)))).scalars().all()
        published = {
            tempo_forecast.tempo_day_key(day): tempo_forecast.tempo_day_color(day) for day in days
        }
    return [
        (record, published[record.target_date.isoformat()])
        for record in records
        if published.get(record.target_date.isoformat()) in COLORS
    ]


async def history_rows(db: AsyncSession, model_version: str | None = None) -> list[dict[str, Any]]:
    """Prévisions comparables (couleur publiée connue), au format des lignes de tempo_backtest.py.

    Sert au recalibrage (scripts/tempo_fit.py) sur les prévisions réellement émises.
    """
    samples = await _published_samples(db)
    rows = []
    for record, real in sorted(samples, key=lambda s: (s[0].reference_date, s[0].target_date)):
        if model_version is not None and record.model_version != model_version:
            continue
        rows.append(
            {
                "ref": record.reference_date.isoformat(),
                "date": record.target_date.isoformat(),
                "h": record.horizon,
                "real": real,
                "model_version": record.model_version,
                "p": {
                    "BLUE": record.probability_blue,
                    "WHITE": record.probability_white,
                    "RED": record.probability_red,
                },
                "most_likely": record.most_likely,
                "forecast_type": record.forecast_type,
                "norm": record.normalized_consumption,
                "thr_wr": record.threshold_white_red,
                "thr_r": record.threshold_red,
                "factors": {
                    "consumption_mw": record.consumption_mw,
                    "solar_mw": record.solar_mw,
                    "wind_mw": record.wind_mw,
                    "blue_remaining": record.blue_remaining,
                    "white_remaining": record.white_remaining,
                    "red_remaining": record.red_remaining,
                    "has_generation": record.has_generation,
                },
            }
        )
    return rows


async def accuracy_report(db: AsyncSession, min_samples: int = DEFAULT_MIN_SAMPLES) -> dict[str, Any]:
    """Justesse mesurée des prévisions émises, par version et horizon (année entière et hiver).

    Jointure faite en Python : ``TempoDay.id`` est une chaîne YYYY-MM-DD, ``target_date`` une date,
    et le volume reste faible (au plus 6 lignes par jour et par version).
    """
    samples = await _published_samples(db)
    winter = [(record, real) for record, real in samples if record.target_date.month in WINTER_MONTHS]
    return {
        "min_samples": min_samples,
        "current_model_version": tempo_forecast.MODEL_VERSION,
        "rows": _group(samples, min_samples),
        "winter_rows": _group(winter, min_samples),
    }
