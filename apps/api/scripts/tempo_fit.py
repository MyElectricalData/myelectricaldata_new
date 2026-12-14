"""MED-238 : recalibre les probabilités Tempo et compare une variante au modèle en service.

Ajuste CALIBRATION_NON_BLUE et CALIBRATION_RED_SHARE (src/services/tempo_forecast.py) par
régression logistique (Newton, pénalité L2 faible) sur une saison d'apprentissage, puis mesure la
variante et le modèle d'origine (probabilités ``p`` des lignes) sur une saison de test, hors
échantillon : justesse et Brier, J+1 et J+2..6, année et hiver (novembre à mars).

Mêmes variables que le service (``_calibrated_probabilities``) :
  P(non bleu)         = σ(a + b·(norm - seuil_blanc_rouge) + c·samedi)
  P(rouge | non bleu) = σ(a + b·(norm - seuil_rouge) + c·5·stock_rouge/jours_jusqu'au_31_mars)
Deux jeux : avec production solaire/éolienne prévue (J+1) ou sans (J+2 à J+6).

Sources de lignes (même format) :
  --rows <fichier>  : sortie --out de scripts/tempo_backtest.py (rejeu, borne haute) ;
  --url <base>      : historique RÉEL des prévisions émises, route publique
                      <base>/tempo/forecast/history (ex. https://www.v2.myelectricaldata.fr/api) ;
                      une seule version du modèle (--model-version si l'historique en porte plusieurs).

Variantes :
  --norm OFFSET,SCALE      renormalise la consommation (ex. 55000,8000, normalisation de MED-235) ;
                           échelle des lignes : champ "normalization" écrit par tempo_backtest.py,
                           sinon --source-norm (défaut 46050,2160, RTE, en service depuis MED-238 ;
                           55000,8000 pour un rejeu ou un historique antérieur) ;
  --no-holiday-rule        rouge permis les jours fériés et les 24/31 décembre (par défaut, comme
                           le service : jamais de rouge ces jours-là, CRE dès le 1er novembre 2026).

Procédure de recalibrage :
  1. rejouer (tempo_backtest.py --out) ou lire l'historique réel (--url) ;
  2. python scripts/tempo_fit.py --rows rejeu.json --train-season 2025 --test-season 2026 [variante]
     (rejeu produit par le code en service : même échelle, même journée 6 h-6 h, mêmes règles) ;
  3. ne reporter les constantes affichées dans tempo_forecast.py QUE si la variante bat le modèle
     en service hors échantillon (Brier ET justesse, J+1 et J+2..6, année et hiver, n affiché) ;
  4. incrémenter MODEL_VERSION dans le même commit, puis rejouer tempo_backtest.py pour contrôle.

Lecture seule, sources publiques uniquement. Usage :
  python scripts/tempo_fit.py --rows <rejeu.json> [--out params.json]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable
from pathlib import Path

COLORS = ("BLUE", "WHITE", "RED")
WINTER = (11, 12, 1, 2, 3)
# Jours exclus du rouge par la CRE à partir de cette date (décision du 21/10/2026)
CHRISTMAS_RULE_START = dt.date(2026, 11, 1)


def easter(year: int) -> dt.date:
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
    return dt.date(year, month, day)


def is_red_excluded(day: dt.date) -> bool:
    """Jour férié national, ou 24/31 décembre depuis le 1er novembre 2026 : jamais rouge."""
    e = easter(day.year)
    holidays = {
        dt.date(day.year, 1, 1), e + dt.timedelta(days=1), dt.date(day.year, 5, 1), dt.date(day.year, 5, 8),
        e + dt.timedelta(days=39), e + dt.timedelta(days=50), dt.date(day.year, 7, 14),
        dt.date(day.year, 8, 15), dt.date(day.year, 11, 1), dt.date(day.year, 11, 11), dt.date(day.year, 12, 25),
    }
    if day in holidays:
        return True
    return day >= CHRISTMAS_RULE_START and day.month == 12 and day.day in (24, 31)


def season(d: str) -> int:
    x = dt.date.fromisoformat(d)
    return x.year if x.month >= 9 else x.year - 1


def sigma(z: float) -> float:
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


def fit(X: list[list[float]], y: list[int], l2: float = 0.01, iterations: int = 50) -> list[float]:
    """Régression logistique par Newton-Raphson, pénalité L2 (même solveur que MED-235)."""
    k = len(X[0])
    w = [0.0] * k
    for _ in range(iterations):
        g = [0.0] * k
        H = [[0.0] * k for _ in range(k)]
        for x, t in zip(X, y):
            p = sigma(sum(a * b for a, b in zip(w, x)))
            for i in range(k):
                g[i] += (p - t) * x[i]
                for j in range(k):
                    H[i][j] += p * (1 - p) * x[i] * x[j]
        for i in range(k):
            g[i] += l2 * w[i]
            H[i][i] += l2
        A = [H[i][:] + [g[i]] for i in range(k)]
        for i in range(k):
            pivot = max(range(i, k), key=lambda r: abs(A[r][i]))
            A[i], A[pivot] = A[pivot], A[i]
            for r in range(k):
                if r != i:
                    f = A[r][i] / A[i][i]
                    A[r] = [a - f * b for a, b in zip(A[r], A[i])]
        w = [a - A[i][k] / A[i][i] for i, a in enumerate(w)]
    return w


class Variant:
    def __init__(self, source_norm: tuple[float, float], norm: tuple[float, float] | None, holiday_rule: bool):
        self.source_norm = source_norm
        self.norm = norm
        self.holiday_rule = holiday_rule
        self.params: dict[bool, tuple[list[float], list[float]]] = {}

    def x(self, r: dict) -> float:
        """Consommation normalisée de la variante."""
        if self.norm is None:
            return float(r["norm"])
        offset, scale = self.source_norm
        net = r["norm"] * scale + offset
        return (net - self.norm[0]) / self.norm[1]

    @staticmethod
    def has_generation(r: dict) -> bool:
        flag = (r.get("factors") or {}).get("has_generation")
        return bool(flag) if flag is not None else r["h"] == 1

    def red_calendar(self, r: dict) -> bool:
        d = dt.date.fromisoformat(r["date"])
        if d.month not in WINTER or d.weekday() >= 5:
            return False
        return not (self.holiday_rule and is_red_excluded(d))

    def features_non_blue(self, r: dict) -> list[float]:
        saturday = 1.0 if dt.date.fromisoformat(r["date"]).weekday() == 5 else 0.0
        return [1.0, self.x(r) - r["thr_wr"], saturday]

    def features_red(self, r: dict) -> list[float]:
        d = dt.date.fromisoformat(r["date"])
        march_end = dt.date(d.year if d.month <= 3 else d.year + 1, 3, 31)
        pressure = r["factors"]["red_remaining"] / max(1, (march_end - d).days)
        return [1.0, self.x(r) - r["thr_r"], 5 * pressure]

    def train(self, rows: list[dict]) -> None:
        for gen in (True, False):
            rs = [r for r in rows if self.has_generation(r) == gen]
            if not rs:
                continue
            w = fit([self.features_non_blue(r) for r in rs], [int(r["real"] != "BLUE") for r in rs])
            rr = [r for r in rs if r["real"] != "BLUE" and self.red_calendar(r)]
            v = fit([self.features_red(r) for r in rr], [int(r["real"] == "RED") for r in rr]) if rr else [-30.0, 0, 0]
            self.params[gen] = (w, v)

    def can_evaluate(self, r: dict) -> bool:
        """Dimanche (toujours bleu) ou catégorie de production apprise."""
        return dt.date.fromisoformat(r["date"]).weekday() == 6 or self.has_generation(r) in self.params

    def prob(self, r: dict) -> dict[str, float]:
        d = dt.date.fromisoformat(r["date"])
        if d.weekday() == 6:
            return {"BLUE": 1.0, "WHITE": 0.0, "RED": 0.0}
        w, v = self.params[self.has_generation(r)]
        can_red = self.red_calendar(r) and r["factors"]["red_remaining"] > 0
        can_white = r["factors"].get("white_remaining", 1) > 0
        non_blue = sigma(sum(a * b for a, b in zip(w, self.features_non_blue(r))))
        red = sigma(sum(a * b for a, b in zip(v, self.features_red(r)))) if can_red else 0.0
        if not can_white:
            red = 1.0 if can_red else 0.0
            if not can_red:
                non_blue = 0.0
        return {"BLUE": 1 - non_blue, "WHITE": non_blue * (1 - red), "RED": non_blue * red}


def metrics(rows: list[dict], prob: Callable[[dict], dict[str, float]]) -> dict:
    if not rows:
        return {"n": 0}
    hits = brier = 0.0
    for r in rows:
        p = prob(r)
        hits += max(COLORS, key=lambda c: p[c]) == r["real"]
        brier += sum((p[c] - (r["real"] == c)) ** 2 for c in COLORS)
    return {"n": len(rows), "accuracy": round(hits / len(rows), 3), "brier": round(brier / len(rows), 3)}


def original(r: dict) -> dict[str, float]:
    return {c: r["p"][c] / 100 for c in COLORS}


def load_rows(path: Path | None, url: str | None, model_version: str | None) -> tuple[list[dict], list[float] | None]:
    """Lignes et, pour un rejeu, l'échelle de normalisation avec laquelle elles ont été produites."""
    if url:
        query = f"?{urllib.parse.urlencode({'model_version': model_version})}" if model_version else ""
        req = urllib.request.Request(f"{url.rstrip('/')}/tempo/forecast/history{query}",
                                     headers={"User-Agent": "tempo-fit/1.0"})
        with urllib.request.urlopen(req, timeout=60) as response:
            body = json.loads(response.read())
        if not body.get("success"):
            raise SystemExit(f"Historique illisible : {body.get('error')}")
        rows = list(body["data"]["rows"])
        versions = Counter(str(r.get("model_version")) for r in rows)
        if len(versions) > 1:
            # Deux versions n'ont ni la même échelle de normalisation ni les mêmes probabilités :
            # les mélanger fausserait l'apprentissage et la mesure de l'origine.
            listed = ", ".join(f"{v} ({n})" for v, n in sorted(versions.items()))
            raise SystemExit(f"Historique à plusieurs versions du modèle : {listed}. Choisir avec --model-version.")
        return rows, None
    assert path is not None
    data = json.loads(path.read_text())
    if isinstance(data, dict):
        return list(data["rows"]), data.get("normalization")
    return list(data), None


def report(rows: list[dict], variant: Variant, seasons: tuple[int, ...]) -> dict:
    """Origine et variante mesurées sur les MÊMES lignes : celles que la variante sait évaluer.

    Une catégorie (avec ou sans production) absente de l'apprentissage n'a pas de paramètres :
    ses lignes sont écartées des deux mesures et comptées dans ``non_evaluees``.
    """
    out: dict = {}
    for s in seasons:
        for label, horizons in (("J+1", (1,)), ("J+2..6", (2, 3, 4, 5, 6))):
            for winter in (False, True):
                sel = [r for r in rows if season(r["date"]) == s and r["h"] in horizons
                       and (not winter or dt.date.fromisoformat(r["date"]).month in WINTER)]
                evaluable = [r for r in sel if variant.can_evaluate(r)]
                key = f"{s}-{s + 1} {'hiver ' if winter else ''}{label}"
                out[key] = {
                    "origine": metrics(evaluable, original),
                    "variante": metrics(evaluable, variant.prob),
                    "non_evaluees": len(sel) - len(evaluable),
                }
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--rows", type=Path)
    src.add_argument("--url")
    ap.add_argument("--model-version", help="avec --url : une seule version du modèle")
    ap.add_argument("--train-season", type=int, default=2025)
    ap.add_argument("--test-season", type=int, default=2026)
    ap.add_argument("--source-norm", help="échelle des lignes si le fichier ne la porte pas (défaut 46050,2160)")
    ap.add_argument("--norm", help="OFFSET,SCALE de la variante (défaut : celle des lignes)")
    ap.add_argument("--no-holiday-rule", dest="holiday_rule", action="store_false")
    ap.add_argument("--out", type=Path, help="écrit les constantes et le rapport en JSON")
    a = ap.parse_args()

    def pair(v: str) -> tuple[float, float]:
        x, y = (float(t) for t in v.split(","))
        return x, y

    loaded, file_norm = load_rows(a.rows, a.url, a.model_version)
    if a.source_norm:
        source_norm = pair(a.source_norm)
    elif file_norm:
        source_norm = (float(file_norm[0]), float(file_norm[1]))
    else:
        source_norm = (46050.0, 2160.0)
    rows = [r for r in loaded
            if r.get("norm") is not None and r.get("thr_wr") is not None and r.get("real") in COLORS]
    variant = Variant(source_norm, pair(a.norm) if a.norm else None, a.holiday_rule)
    variant.train([r for r in rows if season(r["date"]) == a.train_season
                   and dt.date.fromisoformat(r["date"]).weekday() != 6])
    if not variant.params:
        raise SystemExit(f"Aucune ligne d'apprentissage pour la saison {a.train_season}-{a.train_season + 1}.")
    constants = {
        "CALIBRATION_NON_BLUE": {str(g): [round(x, 3) for x in p[0]] for g, p in variant.params.items()},
        "CALIBRATION_RED_SHARE": {str(g): [round(x, 3) for x in p[1]] for g, p in variant.params.items()},
    }
    result = {
        "source_normalization": list(source_norm),
        "holiday_rule": a.holiday_rule,
        "constants": constants,
        "report": report(rows, variant, (a.train_season, a.test_season)),
    }
    print(json.dumps(result, indent=1, ensure_ascii=False))
    if a.out:
        a.out.write_text(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
