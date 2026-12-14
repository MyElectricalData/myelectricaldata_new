"""MED-235 (#278) : rejoue la prévision Tempo contre les couleurs publiées, en lecture seule.

Sert à mesurer la prévision et à recalibrer CALIBRATION_NON_BLUE / CALIBRATION_RED_SHARE de
src/services/tempo_forecast.py (les lignes de --out portent les seuils et facteurs du rejeu).
Le rejeu ne passe PAS les couleurs publiées à get_forecasts : J+1 sortirait à 100 % par
construction. Horizon maximal J+6 (plafond du service) : c'est notre « J-7 ».

Sources publiques uniquement :
- couleurs : API publique MyElectricalData /api/tempo/days ;
- consommation et production : ODRE éCO2mix (eco2mix-national-cons-def jusqu'au 31/08/2026,
  eco2mix-national-tr ensuite).

Le rejeu appelle le VRAI TempoForecastService.get_forecasts du dossier --api-dir, sources RTE
remplacées, date du jour figée à la date de référence (comme en prod au moment du calcul) :
- J+1 : conso = prevision_j1 d'éCO2mix (proche de la prévision RTE D-1), éolien + solaire RÉALISÉS
  (leurs prévisions D-1 ne sont pas publiées en historique) : borne haute de la justesse, à ne
  présenter que comme telle. Sans prevision_j1, la conso réalisée la remplace : ces jours sont
  marqués (j1_realized_consumption) et comptés dans le rapport ;
- J+2 à J+6 : conso RÉALISÉE (l'historique des prévisions RTE D-2 et hebdo n'est pas public) :
  borne HAUTE de la justesse ; production comme le code de prod (absente au-delà de J+1).
Stock : couleurs publiées jusqu'à la date de référence incluse (comme la route).

Journée Tempo (MED-238, --tempo-day-start, défaut : celle du service, 6 h) : la journée J+1 court
jusqu'à 6 h de J+2. En prod, ses heures 0-6 h de J+2 viennent de la prévision D-2, publiée le jour
du calcul ; ici la conso RÉALISÉE de ces heures serait une fuite : elles sont remplacées par la
persistance de prevision_j1 sur 0-6 h de J+1 (connue le jour du calcul). --tempo-day-start 0 rejoue
le jour civil (modèle d'avant MED-238).

Usage : python tempo_backtest.py --api-dir <apps/api> --cache <data.json> [--out <rapport.json>]
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import sys
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import cast
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")
COLORS = ("BLUE", "WHITE", "RED")
ODRE = "https://odre.opendatasoft.com/api/explore/v2.1/catalog/datasets/{ds}/exports/json"
DAYS_URL = "https://www.v2.myelectricaldata.fr/api/tempo/days"
UA = {"User-Agent": "tempo-backtest/1.0"}


def _get(url: str) -> object:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read())


def fetch_data(first: dt.date, last: dt.date) -> dict:
    days = _get(f"{DAYS_URL}?start_date={first.isoformat()}&end_date={last.isoformat()}")
    colors = {d["date"]: d["color"] for d in days["data"]}  # type: ignore[index]
    rows: list[dict] = []
    for ds, a, b in (
        ("eco2mix-national-cons-def", first, dt.date(2026, 8, 31)),
        ("eco2mix-national-tr", dt.date(2026, 9, 1), last + dt.timedelta(days=1)),
    ):
        if a > b:
            continue
        lo, hi = a - dt.timedelta(days=1), b + dt.timedelta(days=1)
        where = f"date_heure >= date'{lo.isoformat()}' and date_heure < date'{hi.isoformat()}'"
        q = urllib.parse.urlencode(
            {"select": "date,heure,consommation,prevision_j1,eolien,solaire", "where": where}
        )
        rows += cast(list[dict], _get(ODRE.format(ds=ds) + "?" + q))
    return {"colors": colors, "eco2mix": rows}


def build_series(rows: list[dict]) -> dict[str, dict[str, list[tuple[str, float]]]]:
    """date locale -> champ -> [(start_date ISO Paris, valeur)]"""
    out: dict[str, dict[str, list[tuple[str, float]]]] = defaultdict(lambda: defaultdict(list))
    seen: set[tuple[str, str]] = set()
    for r in rows:
        k = (str(r.get("date"))[:10], str(r.get("heure")))
        if k in seen:
            continue
        seen.add(k)
        if not r.get("date") or not r.get("heure"):
            continue
        h, m = (int(x) for x in r["heure"].split(":"))
        d = dt.date.fromisoformat(r["date"][:10])
        start = dt.datetime(d.year, d.month, d.day, h, m, tzinfo=PARIS).isoformat()
        for f in ("consommation", "prevision_j1", "eolien", "solaire"):
            v = r.get(f)
            if v is not None:
                out[d.isoformat()][f].append((start, float(v)))
    return out


def vals(series, day: dt.date, field: str) -> list[dict]:
    return [{"start_date": s, "value": v} for s, v in series.get(day.isoformat(), {}).get(field, [])]


def shift_day(values: list[dict], days: int) -> list[dict]:
    """Mêmes valeurs, horodatages décalés de N jours (persistance)."""
    out = []
    for v in values:
        start = dt.datetime.fromisoformat(v["start_date"])
        moved = (start.replace(tzinfo=None) + dt.timedelta(days=days)).replace(tzinfo=PARIS)
        out.append({"start_date": moved.isoformat(), "value": v["value"]})
    return out


async def replay(
    api_dir: Path, data: dict, horizons: tuple[int, ...], tempo_day_start: int | None = None
) -> list[dict]:
    sys.path.insert(0, str(api_dir))
    import src.services.tempo_forecast as tf  # type: ignore[import-not-found]

    if tempo_day_start is not None and hasattr(tf, "TEMPO_DAY_START_HOUR"):
        tf.TEMPO_DAY_START_HOUR = tempo_day_start
    day_start = getattr(tf, "TEMPO_DAY_START_HOUR", 0)

    colors: dict[str, str] = data["colors"]
    series = build_series(data["eco2mix"])
    svc = tf.TempoForecastService()
    real_date = tf.date
    results: list[dict] = []
    realized_j1: set[str] = set()  # jours J+1 rejoués avec la conso réalisée (pas de prevision_j1)
    published = sorted(colors)
    first = dt.date.fromisoformat(published[0])
    last = dt.date.fromisoformat(published[-1])
    ref = first
    while ref < last:
        refc = ref

        class FrozenDate(real_date):  # type: ignore[misc, valid-type]
            @classmethod
            def today(cls):  # noqa: D401
                return real_date(refc.year, refc.month, refc.day)

        tf.date = FrozenDate  # type: ignore[misc]

        async def conso(start, end, _r=refc):
            j1, j2 = _r + dt.timedelta(days=1), _r + dt.timedelta(days=2)
            j1_values = vals(series, j1, "prevision_j1")
            if not j1_values:
                realized_j1.add(j1.isoformat())
                j1_values = vals(series, j1, "consommation")
            j2_values = vals(series, j2, "consommation")
            if day_start:
                # Pas de fuite : 0-6 h de J+2 = persistance de la prévision de 0-6 h de J+1
                night = [v for v in j1_values if dt.datetime.fromisoformat(v["start_date"]).hour < day_start]
                j2_values = shift_day(night, 1) + [
                    v for v in j2_values if dt.datetime.fromisoformat(v["start_date"]).hour >= day_start
                ]
            return [
                {"type": "D-1", "values": j1_values},
                {"type": "D-2", "values": j2_values},
            ]

        async def weekly(_r=refc):
            out = []
            for i in range(3, 10):
                out += vals(series, _r + dt.timedelta(days=i), "consommation")
            return [{"values": out}]

        async def gen(start, end, _r=refc):
            j1 = _r + dt.timedelta(days=1)
            return [
                {"production_type": "SOLAR", "values": vals(series, j1, "solaire")},
                {"production_type": "WIND_ONSHORE", "values": vals(series, j1, "eolien")},
            ]

        svc.fetch_consumption_forecast = conso  # type: ignore[method-assign]
        svc.fetch_weekly_forecast = weekly  # type: ignore[method-assign]
        svc.fetch_generation_forecast = gen  # type: ignore[method-assign]

        season_start = svc.get_season_start(ref)
        used = Counter(
            c for d, c in colors.items()
            if season_start <= dt.date.fromisoformat(d) <= ref
        )
        try:
            fcs = await svc.get_forecasts(
                days_ahead=max(horizons), blue_used=used["BLUE"], white_used=used["WHITE"],
                red_used=used["RED"], reference_date=ref,
            )
        finally:
            tf.date = real_date  # type: ignore[misc]
        for h, f in enumerate(fcs, start=1):
            if h not in horizons or f.date not in colors:
                continue
            # La saison du jour cible doit être celle de la référence (pas de rejeu à cheval)
            if svc.get_season_start(dt.date.fromisoformat(f.date)) != season_start:
                continue
            results.append({
                "ref": ref.isoformat(), "date": f.date, "h": h, "real": colors[f.date],
                "p": {"BLUE": f.probability_blue, "WHITE": f.probability_white, "RED": f.probability_red},
                "most_likely": f.most_likely, "confidence": f.confidence,
                "forecast_type": f.forecast_type, "norm": f.normalized_consumption,
                "thr_wr": f.threshold_white_red, "thr_r": f.threshold_red, "factors": f.factors,
                "j1_realized_consumption": h == 1 and f.date in realized_j1,
            })
        ref += dt.timedelta(days=1)
    return results


def season_of(d: str) -> str:
    x = dt.date.fromisoformat(d)
    y = x.year if x.month >= 9 else x.year - 1
    return f"{y}-{y + 1}"


def metrics(rows: list[dict]) -> dict:
    n = len(rows)
    if not n:
        return {"n": 0}
    acc = sum(r["most_likely"] == r["real"] for r in rows) / n
    brier = sum(
        sum((r["p"][c] / 100 - (1.0 if r["real"] == c else 0.0)) ** 2 for c in COLORS) for r in rows
    ) / n
    conf: dict[str, Counter] = {c: Counter() for c in COLORS}
    for r in rows:
        conf[r["real"]][r["most_likely"]] += 1
    buckets: dict[str, list[int]] = {}
    for r in rows:
        pmax = r["p"][r["most_likely"]]
        b = "100" if pmax >= 99.95 else f"{int(pmax // 10) * 10}-{int(pmax // 10) * 10 + 10}"
        buckets.setdefault(b, [0, 0])
        buckets[b][0] += 1
        buckets[b][1] += r["most_likely"] == r["real"]
    always_blue = sum(r["real"] == "BLUE" for r in rows) / n
    brier_blue = sum(
        sum(((1.0 if c == "BLUE" else 0.0) - (1.0 if r["real"] == c else 0.0)) ** 2 for c in COLORS)
        for r in rows
    ) / n
    # Référence « climatologie » : fréquences observées sur l'échantillon (pas de jour de semaine)
    freq = Counter(r["real"] for r in rows)
    clim = {c: freq[c] / n for c in COLORS}
    brier_clim = sum(
        sum((clim[c] - (1.0 if r["real"] == c else 0.0)) ** 2 for c in COLORS) for r in rows
    ) / n
    nonblue = [r for r in rows if r["real"] != "BLUE"]
    return {
        "n": n,
        "accuracy": round(acc, 3),
        "brier": round(brier, 3),
        "baseline_always_blue_accuracy": round(always_blue, 3),
        "baseline_always_blue_brier": round(brier_blue, 3),
        "baseline_climatology_brier": round(brier_clim, 3),
        "recall_white": round(sum(r["most_likely"] == "WHITE" for r in nonblue if r["real"] == "WHITE")
                              / max(1, sum(r["real"] == "WHITE" for r in rows)), 3),
        "recall_red": round(sum(r["most_likely"] == "RED" for r in nonblue if r["real"] == "RED")
                            / max(1, sum(r["real"] == "RED" for r in rows)), 3),
        "confusion_real_x_predicted": {c: dict(conf[c]) for c in COLORS},
        "calibration_maxprob": {k: {"n": v[0], "accuracy": round(v[1] / v[0], 3)}
                                for k, v in sorted(buckets.items())},
        "blue_95_wrong": sum(1 for r in rows if r["p"]["BLUE"] >= 94.95 and r["real"] != "BLUE"),
        "blue_95_total": sum(1 for r in rows if r["p"]["BLUE"] >= 94.95),
        "j1_realized_consumption_days": sum(1 for r in rows if r.get("j1_realized_consumption")),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api-dir", required=True, type=Path)
    ap.add_argument("--cache", required=True, type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--first", default="2025-09-01")
    ap.add_argument("--last", default=dt.date.today().isoformat())
    ap.add_argument("--horizons", default="1,2,3,6")
    ap.add_argument("--tempo-day-start", type=int, help="heure de début de la journée Tempo (0 = jour civil)")
    a = ap.parse_args()
    if a.cache.exists():
        data = json.loads(a.cache.read_text())
    else:
        data = fetch_data(dt.date.fromisoformat(a.first), dt.date.fromisoformat(a.last))
        a.cache.write_text(json.dumps(data))
    horizons = tuple(int(x) for x in a.horizons.split(","))
    import logging
    logging.disable(logging.CRITICAL)
    rows = asyncio.run(replay(a.api_dir.resolve(), data, horizons, a.tempo_day_start))
    report: dict = {}
    for season in sorted({season_of(r["date"]) for r in rows}):
        for h in horizons:
            sel = [r for r in rows if r["h"] == h and season_of(r["date"]) == season]
            report[f"{season} J+{h}"] = metrics(sel)
        # Hiver seul (nov-mars), là où blanc et rouge se jouent
        for h in horizons:
            sel = [r for r in rows if r["h"] == h and season_of(r["date"]) == season
                   and dt.date.fromisoformat(r["date"]).month in (11, 12, 1, 2, 3)]
            report[f"{season} hiver J+{h}"] = metrics(sel)
    print(json.dumps(report, indent=1, ensure_ascii=False))
    if a.out:
        import src.services.tempo_forecast as tf  # type: ignore[import-not-found]

        # Échelle et version du rejeu : tempo_fit.py les relit (MED-238)
        meta = {
            "normalization": [tf.NORMALIZATION_OFFSET, tf.NORMALIZATION_SCALE],
            "model_version": getattr(tf, "MODEL_VERSION", None),
            "tempo_day_start": getattr(tf, "TEMPO_DAY_START_HOUR", 0),
        }
        a.out.write_text(json.dumps({**meta, "report": report, "rows": rows}, indent=1))


if __name__ == "__main__":
    main()
