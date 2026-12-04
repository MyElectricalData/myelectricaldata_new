#!/usr/bin/env python3
"""Latence par route et par minute, depuis les logs d'accès ingress-nginx (MED-164).

Usage :
    kubectl -n ingress-controller logs <pod> --since=30m | python3 scripts/ingress_stats.py - --by minute
    python3 scripts/ingress_stats.py access.log --by route --route /api/generation-forecast --json

Les routes sont normalisées (PDL, dates, e-mails, identifiants remplacés) et la sortie ne porte
jamais l'IP, le User-Agent ni la query string : elle peut aller dans une fiche ou un ticket.
Les minutes sont en UTC (21:00 Paris = 20:00Z en hiver, 19:00Z en été).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime, timezone
from typing import Any, TextIO
from urllib.parse import unquote

# Format par défaut d'ingress-nginx (log-format-upstream)
LINE_RE = re.compile(
    r'^(?P<ip>\S+) \S+ \S+ \[(?P<time>[^\]]+)\] "(?P<method>[A-Z]+) (?P<path>\S+) [^"]*" '
    r'(?P<status>\d{3}) (?P<bytes>\d+|-) "[^"]*" "(?P<ua>[^"]*)" (?P<reqlen>\d+|-) (?P<reqtime>[\d.]+|-) '
    r"\[[^\]]*\] \[[^\]]*\] (?P<upaddr>.+?) (?P<upsize>[\d, :\-]+?) (?P<uptime>[\d., :\-]+?) "
    r"(?P<upstatus>[\d, :\-]+?) (?P<reqid>\w+)\s*$"
)

PDL_RE = re.compile(r"^\d{14}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^\d{6,}$")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
BROWSER_MARKERS = ("Mozilla/", "Opera/")
CLIENT_MAX_LEN = 40


def normalize_route(path: str) -> str:
    """Retire la query string et remplace les segments variables ou personnels."""
    segments = []
    for raw in path.split("?", 1)[0].split("#", 1)[0].split("/"):
        segment = unquote(raw)
        if "@" in segment:
            segments.append("{email}")
        elif PDL_RE.match(segment):
            segments.append("{pdl}")
        elif DATE_RE.match(segment):
            segments.append("{date}")
        elif ID_RE.match(segment) or UUID_RE.match(segment):
            segments.append("{id}")
        else:
            segments.append(segment)
    return "/".join(segments) or "/"


def classify_client(ua: str) -> str:
    """Famille de client, sans le détail du User-Agent : premier jeton, ou « browser »."""
    ua = ua.strip()
    if not ua or ua == "-":
        return "-"
    if ua.startswith(BROWSER_MARKERS):
        return "browser"
    return ua.split()[0][:CLIENT_MAX_LEN]


def _last_number(value: str) -> float | None:
    """Dernière valeur d'un champ upstream (« 0.1, 0.2 » si plusieurs essais, « - » sinon)."""
    for part in reversed(re.split(r"[,:]\s*", value.strip())):
        part = part.strip()
        if part and part != "-":
            try:
                return float(part)
            except ValueError:
                return None
    return None


def parse_line(line: str) -> dict[str, Any] | None:
    match = LINE_RE.match(line.strip())
    if not match or match["reqtime"] == "-":
        return None
    try:
        ts = datetime.strptime(match["time"], "%d/%b/%Y:%H:%M:%S %z").astimezone(timezone.utc)
    except ValueError:
        return None
    return {
        "ts": ts,
        "method": match["method"],
        "route": normalize_route(match["path"]),
        "status": int(match["status"]),
        "request_time": float(match["reqtime"]),
        "upstream_time": _last_number(match["uptime"]),
        "bytes": 0 if match["bytes"] == "-" else int(match["bytes"]),
        "client": classify_client(match["ua"]),
    }


def percentile(values: Sequence[float], p: float) -> float:
    """Percentile au rang le plus proche (nearest rank)."""
    if not values:
        raise ValueError("percentile d'une liste vide")
    ordered = sorted(values)
    rank = max(1, math.ceil(p * len(ordered)))
    return ordered[rank - 1]


def _stats(times: Sequence[float]) -> dict[str, Any]:
    return {"count": len(times), "p50": percentile(times, 0.5), "p95": percentile(times, 0.95), "max": max(times)}


def summarize_by_route(entries: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Une ligne par route, triée par temps cumulé décroissant (ce qui coûte le plus au serveur)."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in entries:
        groups[entry["route"]].append(entry)
    rows = []
    for route, items in groups.items():
        times = [e["request_time"] for e in items]
        rows.append({
            "route": route,
            **_stats(times),
            "total_time": round(sum(times), 3),
            "errors": sum(1 for e in items if e["status"] >= 500),
        })
    return sorted(rows, key=lambda r: (-r["total_time"], r["route"]))


def summarize_by_minute(entries: Iterable[dict[str, Any]], route_prefix: str | None = None) -> list[dict[str, Any]]:
    """Une ligne par minute UTC, dans l'ordre chronologique."""
    groups: dict[str, list[float]] = defaultdict(list)
    for entry in entries:
        if route_prefix and not entry["route"].startswith(route_prefix):
            continue
        groups[entry["ts"].strftime("%Y-%m-%dT%H:%MZ")].append(entry["request_time"])
    return [{"minute": minute, **_stats(times)} for minute, times in sorted(groups.items())]


def busiest_minutes(summary: Sequence[dict[str, Any]], n: int = 5) -> list[dict[str, Any]]:
    return sorted(summary, key=lambda r: (-r["count"], r["minute"]))[:n]


def _print_table(rows: Sequence[dict[str, Any]], out: TextIO) -> None:
    if not rows:
        print("(aucune requête)", file=out)
        return
    columns = list(rows[0].keys())
    cells = [[str(round(r[c], 3)) if isinstance(r[c], float) else str(r[c]) for c in columns] for r in rows]
    widths = [max(len(c), *(len(row[i]) for row in cells)) for i, c in enumerate(columns)]
    print("  ".join(c.ljust(w) for c, w in zip(columns, widths)), file=out)
    for row in cells:
        print("  ".join(v.ljust(w) for v, w in zip(row, widths)), file=out)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("logfile", help="fichier de logs ingress-nginx, ou - pour l'entrée standard")
    parser.add_argument("--by", choices=("route", "minute"), default="route")
    parser.add_argument("--route", help="ne garder que les routes qui commencent par ce préfixe")
    parser.add_argument("--top", type=int, default=0, help="--by minute : seulement les N minutes les plus chargées")
    parser.add_argument("--json", action="store_true", help="sortie JSON")
    args = parser.parse_args(argv)

    try:
        stream = sys.stdin if args.logfile == "-" else open(args.logfile, encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"Lecture impossible : {exc}", file=sys.stderr)
        return 2

    entries, invalid = [], 0
    with stream:
        for line in stream:
            if not line.strip():
                continue
            entry = parse_line(line)
            if entry is None:
                invalid += 1
            elif not args.route or entry["route"].startswith(args.route):
                entries.append(entry)

    if args.by == "route":
        rows = summarize_by_route(entries)
    else:
        rows = summarize_by_minute(entries)
        if args.top:
            rows = busiest_minutes(rows, n=args.top)

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        _print_table(rows, sys.stdout)
    if invalid:
        print(f"{invalid} ligne(s) illisible(s) ignorée(s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
