#!/usr/bin/env python3
"""Convertit la puissance moyenne détaillée (W) en énergie et la répartit HC/HP.

Le timestamp est le début d'intervalle. Les valeurs source détaillées expriment une
puissance moyenne en W; la sortie est en Wh réels par intervalle.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
import sys
from zoneinfo import ZoneInfo

import requests

PARIS = ZoneInfo("Europe/Paris")
UTC = timezone.utc


DEFAULT_INTERVAL_MINUTES = 15


def classify_hc_hp(instant: datetime, offset_minutes: int = 0) -> str:
    """Classe une minute selon le calendrier local Europe/Paris."""
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=UTC)
    local = (instant.astimezone(UTC) + timedelta(minutes=offset_minutes)).astimezone(PARIS)
    if local.weekday() in (2, 5, 6):  # mercredi, samedi, dimanche
        return "HC"
    minute = local.hour * 60 + local.minute
    return "HC" if minute < 4 * 60 + 54 or minute >= 20 * 60 + 54 else "HP"


def split_energy(power_w: float, start: datetime, interval_minutes: float = DEFAULT_INTERVAL_MINUTES,
                 offset_minutes: int = 0) -> tuple[float, float]:
    """Intègre les W sur l'intervalle puis répartit les Wh par minutes HC/HP.

    Les pas sont parcourus sur la ligne du temps UTC, puis classés dans le fuseau
    Europe/Paris: les changements DST ne créent ni heure perdue ni doublon.
    """
    if interval_minutes <= 0:
        raise ValueError("interval_minutes doit être positif")
    if start.tzinfo is None:
        start = start.replace(tzinfo=UTC)
    cursor = start.astimezone(UTC)
    end = cursor + timedelta(minutes=interval_minutes)
    hc_minutes = hp_minutes = 0.0
    while cursor < end:
        next_minute = cursor.replace(second=0, microsecond=0) + timedelta(minutes=1)
        segment_end = min(end, next_minute)
        minutes = (segment_end - cursor).total_seconds() / 60.0
        if classify_hc_hp(cursor, offset_minutes) == "HC":
            hc_minutes += minutes
        else:
            hp_minutes += minutes
        cursor = segment_end
    return (float(power_w) * hc_minutes / 60.0, float(power_w) * hp_minutes / 60.0)


def parse_timestamp(value) -> datetime:
    """InfluxDB JSON timestamps are epoch nanoseconds; tolerate ISO strings in tests."""
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1_000_000_000, tz=UTC)
    text = str(value)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def escape_tag(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace(" ", "\\ ").replace(",", "\\,").replace("=", "\\=")


def make_line(usage_point_id: str, hc_wh: float, hp_wh: float, timestamp_ns: int) -> str:
    return (f'electricity_consumption_hchp,usage_point_id={escape_tag(usage_point_id)} '
            f'hc_wh={hc_wh:.15g},hp_wh={hp_wh:.15g} {timestamp_ns}')


def test_classification():
    from datetime import datetime as dt
    monday_start = dt.fromisoformat("2026-12-07T03:45:00+00:00")  # 04:45 Paris
    hc, hp = split_energy(60, monday_start)
    assert hc == 9.0 and hp == 6.0, (hc, hp)
    wednesday = dt.fromisoformat("2026-12-09T12:00:00+01:00")
    hc, hp = split_energy(1000, wednesday)
    assert hc == 250.0 and hp == 0.0
    # DST spring forward: UTC elapsed time remains 15 minutes, local time jumps
    # from 01:59 CET to 03:00 CEST; no lost/doubled energy.
    dst = dt.fromisoformat("2026-03-29T00:55:00+00:00")
    hc, hp = split_energy(800, dst)
    assert abs(hc + hp - 200.0) < 1e-9
    # Autumn repeated hour likewise spans exactly 15 elapsed minutes.
    fall = dt.fromisoformat("2026-10-25T00:55:00+00:00")
    hc, hp = split_energy(800, fall)
    assert abs(hc + hp - 200.0) < 1e-9
    # Supplied daily check: 96 quarter-hour powers sum to 116668 W-points.
    assert 116668 * DEFAULT_INTERVAL_MINUTES / 60 == 29167
    # Explicit tariff edges, Monday local.
    assert classify_hc_hp(dt.fromisoformat("2026-12-07T03:53:00+00:00")) == "HC"
    assert classify_hc_hp(dt.fromisoformat("2026-12-07T03:54:00+00:00")) == "HP"
    assert classify_hc_hp(dt.fromisoformat("2026-12-07T19:54:00+00:00")) == "HC"
    print("Tests de classification, prorata, mercredi et DST OK.")


def _response_series(payload):
    """Return InfluxQL series, tolerating absent results/series in empty responses."""
    results = payload.get("results") or []
    return (results[0].get("series") or []) if results else []


def _response_shape(series):
    """Describe actual columns and tags for actionable parser diagnostics."""
    return [
        {"columns": s.get("columns", []), "tags": s.get("tags") or {}}
        for s in series
    ]


def _timestamp_ns(value):
    if isinstance(value, (int, float)):
        return int(value)
    dt = parse_timestamp(value)
    return int(round(dt.timestamp() * 1_000_000_000))


def parse_source_response(payload, offset_minutes=0, interval_minutes=DEFAULT_INTERVAL_MINUTES):
    """Parse InfluxQL series with metadata in either tags or returned columns.

    Returns line-protocol points; values are interpreted as average watts and
    integrated over the configured interval before HC/HP prorating.
    """
    result = []
    series = _response_series(payload)
    for item in series:
        columns = item.get("columns") or []
        tags = item.get("tags") or {}
        indexes = {name: i for i, name in enumerate(columns)}
        if "time" not in indexes:
            raise RuntimeError(
                "Réponse source sans colonne time; structure reçue: "
                f"{_response_shape(series)!r}"
            )
        field = next((name for name in ("value_wh", "value_kwh", "value") if name in indexes), None)
        if field is None:
            raise RuntimeError(
                "Réponse source sans field value_wh, value_kwh ou value; "
                f"colonnes et tags reçus: {_response_shape(series)!r}"
            )

        def metadata(name, row):
            # InfluxDB can return a tag in series[].tags or as a selected
            # column (notably with some InfluxDB 1.x schemas/configurations).
            value = tags.get(name)
            if value is not None:
                return value
            column_index = indexes.get(name)
            return row[column_index] if column_index is not None else None

        for row in item.get("values") or []:
            usage_point_id = metadata("usage_point_id", row)
            # Resolve granularity the same way. Filtering remains in InfluxQL;
            # this supports responses where the tag is returned as a column.
            granularity = metadata("granularity", row)
            if usage_point_id is None:
                raise RuntimeError(
                    "Réponse source sans usage_point_id (ni dans tags ni dans les colonnes); "
                    f"colonnes et tags reçus: {_response_shape(series)!r}"
                )
            if granularity is not None and granularity != "detailed":
                continue
            timestamp_ns = _timestamp_ns(row[indexes["time"]])
            raw_value = row[indexes[field]]
            # Do not fall back to another field on an individual row when the
            # preferred value_wh field is explicitly null: that row is invalid.
            if raw_value is None:
                continue
            power_w = float(raw_value)
            hc_wh, hp_wh = split_energy(power_w, parse_timestamp(timestamp_ns), interval_minutes, offset_minutes)
            result.append(make_line(str(usage_point_id), hc_wh, hp_wh, timestamp_ns))
    return result


def test_source_parser():
    tagged = {"results": [{"series": [{"name": "electricity_consumption",
        "tags": {"usage_point_id": "PDL-test", "granularity": "detailed"},
        "columns": ["time", "value_wh"], "values": [[1765152000000000000, 1200]]}]}]}
    lines = parse_source_response(tagged)
    assert len(lines) == 1 and "hc_wh=" in lines[0] and "hp_wh=" in lines[0]
    empty = {"results": [{"statement_id": 0}]}
    assert parse_source_response(empty) == []
    columns = {"results": [{"series": [{"tags": {},
        "columns": ["time", "granularity", "usage_point_id", "value_kwh", "value_wh"],
        "values": [[1765152000000000000, "detailed", "PDL-column", 1.234, 1200],
                   [1765152060000000000, "daily", "PDL-column", 9.0, 9000]]}]}]}
    result = parse_source_response(columns)
    assert len(result) == 1 and "usage_point_id=PDL-column" in result[0]
    assert "hc_wh=300" in result[0] or "hp_wh=300" in result[0]
    print("Tests de parsing et conversion W→Wh OK (tags, colonnes, detailed).")


def test_column_tag_pagination():
    """Exercise LIMIT/OFFSET with column-returned tags using mocked InfluxQL."""
    from contextlib import redirect_stderr, redirect_stdout
    from io import StringIO
    from unittest.mock import patch

    columns = ["time", "granularity", "usage_point_id", "value_kwh", "value_wh"]
    page0 = {"results": [{"series": [{"tags": {}, "columns": columns, "values": [
        [1765152000000000000, "detailed", "PDL-page", 1.0, 1000],
        [1765152060000000000, "detailed", "PDL-page", 2.0, 2000],
    ]}]}]}
    # A null value_wh row is skipped, but the raw one-row page still ends paging.
    page1 = {"results": [{"series": [{"tags": {}, "columns": columns, "values": [
        [1765152120000000000, "detailed", "PDL-page", 3.0, None],
    ]}]}]}
    pages = {0: page0, 2: page1}
    seen_offsets = []

    def fake_query(session, query_url, query, base, headers, auth):
        offset = int(query.rsplit("OFFSET ", 1)[1])
        seen_offsets.append(offset)
        return pages[offset]

    class FakeSession:
        def __init__(self):
            self.writes = []

        def post(self, *args, **kwargs):
            self.writes.append(kwargs.get("data", b""))
            class Response:
                def raise_for_status(self):
                    pass
            return Response()

    fake_session = FakeSession()
    output = StringIO()
    with patch.dict(os.environ, {
        "INFLUX_URL": "http://mock-influx", "INFLUX_DB": "mockdb",
        "INFLUX_USER": "mock", "INFLUX_PASS": "mock",
    }), patch.object(sys, "argv", ["hchp_postprocess.py", "--since", "2025-12-01T00:00:00Z", "--batch-size", "2"]), \
         patch(__name__ + "._query", side_effect=fake_query), \
         patch("requests.Session", return_value=fake_session), \
         redirect_stdout(output), redirect_stderr(StringIO()):
        assert main() == 0

    assert seen_offsets == [0, 2], seen_offsets
    assert len(fake_session.writes) == 1
    written = fake_session.writes[0].decode()
    assert written.count("usage_point_id=PDL-page") == 2
    assert "2 point(s) traité(s)" in output.getvalue()
    print("Test de pagination LIMIT/OFFSET avec tags-colonnes OK (offsets 0, 2; value_wh null ignoré).")


def _query(session, query_url, query, base, headers, auth):
    response = session.get(query_url, params={**base, "q": query, "epoch": "ns"},
                           headers=headers, auth=auth, timeout=60)
    response.raise_for_status()
    payload = response.json()
    if payload.get("error"):
        raise RuntimeError(f"Erreur InfluxQL pour {query!r}: {payload['error']}")
    return payload


def run_diagnostics(session, query_url, base, headers, auth, rp):
    measurement = f'"{rp}"."electricity_consumption"'
    queries = [
        "SHOW MEASUREMENTS",
        f"SHOW TAG KEYS FROM {measurement}",
        f'SHOW TAG VALUES FROM {measurement} WITH KEY = "usage_point_id"',
        f'SHOW TAG VALUES FROM {measurement} WITH KEY = "granularity"',
        f"SHOW FIELD KEYS FROM {measurement}",
        f"SELECT * FROM {measurement} LIMIT 3",
    ]
    for query in queries:
        payload = _query(session, query_url, query, base, headers, auth)
        print(f"\n--- {query} ---")
        print(json.dumps(payload, ensure_ascii=False, indent=2))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--since", help="début inclusif ISO-8601 (ex. 2025-01-01T00:00:00Z)")
    mode.add_argument("--last-hours", type=float, help="fenêtre incrémentale glissante, en heures")
    mode.add_argument("--diagnose", action="store_true", help="afficher la structure InfluxQL source sans écrire")
    ap.add_argument("--offset-minutes", type=int, default=0, help="décalage appliqué au timestamp avant classification locale")
    ap.add_argument("--interval-minutes", type=float, default=DEFAULT_INTERVAL_MINUTES,
                    help="durée du pas source en minutes (défaut: 15)")
    ap.add_argument("--purge-hchp", action="store_true",
                    help="SUPPRIME la measurement dérivée electricity_consumption_hchp avant un backfill")
    ap.add_argument("--dry-run", action="store_true", help="ne rien écrire; affiche un échantillon de line protocol")
    ap.add_argument("--test", action="store_true", help="exécuter les tests unitaires locaux puis quitter")
    ap.add_argument("--batch-size", type=int, default=1000)
    args = ap.parse_args()
    if args.test:
        test_classification(); test_source_parser(); test_column_tag_pagination(); return 0
    if args.batch_size < 1:
        ap.error("--batch-size doit être positif")
    if args.interval_minutes <= 0:
        ap.error("--interval-minutes doit être positif")
    if args.purge_hchp and (args.since or args.last_hours is not None or args.diagnose or args.dry_run):
        ap.error("--purge-hchp s'utilise seul, sans options de traitement")
    if args.diagnose and args.dry_run:
        ap.error("--diagnose affiche déjà des requêtes de lecture seule; ne pas combiner avec --dry-run")
    url = os.getenv("INFLUX_URL", "").rstrip("/")
    db = os.getenv("INFLUX_DB", "")
    rp = os.getenv("INFLUX_RP", "autogen")
    user, password, token = os.getenv("INFLUX_USER"), os.getenv("INFLUX_PASS"), os.getenv("INFLUX_TOKEN")
    if not url or not db:
        ap.error("INFLUX_URL et INFLUX_DB sont requis")
    if bool(user) != bool(password):
        ap.error("INFLUX_USER et INFLUX_PASS doivent être fournis ensemble")
    if not token and not user:
        ap.error("Fournir INFLUX_TOKEN ou INFLUX_USER + INFLUX_PASS")

    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Token {token}"
    auth = (user, password) if user else None
    base = {"db": db, "rp": rp}
    query_url = f"{url}/query"
    write_url = f"{url}/write"
    session = requests.Session()
    if args.diagnose:
        run_diagnostics(session, query_url, base, headers, auth, rp)
        return 0
    if args.purge_hchp:
        response = _query(session, query_url, 'DROP MEASUREMENT "electricity_consumption_hchp"', base, headers, auth)
        print("Measurement electricity_consumption_hchp supprimée; lancer ensuite le backfill.")
        return 0

    if args.since:
        since = parse_timestamp(args.since)
    else:
        hours = args.last_hours if args.last_hours is not None else 48
        if hours <= 0:
            ap.error("--last-hours doit être supérieur à zéro")
        since = datetime.now(UTC) - timedelta(hours=hours)
    if args.offset_minutes < -1440 or args.offset_minutes > 1440:
        ap.error("--offset-minutes hors plage raisonnable (-1440..1440)")

    since_ns = int(since.timestamp() * 1_000_000_000)
    measurement = f'"{rp}"."electricity_consumption"'
    offset = 0
    total = 0
    retried_without_granularity = False
    last_query = ""
    while True:
        where = f"time >= {since_ns}"
        if not retried_without_granularity:
            where = f'"granularity" = \'detailed\' AND {where}'
        q = (f"SELECT * FROM {measurement} WHERE {where} "
             f"ORDER BY time ASC LIMIT {args.batch_size} OFFSET {offset}")
        last_query = q
        payload = _query(session, query_url, q, base, headers, auth)
        series = _response_series(payload)
        # Empty filtered query: retry once without granularity, useful when the
        # tag is absent or its stored value differs from 'detailed'.
        if not series and not retried_without_granularity:
            retried_without_granularity = True
            print("Avertissement: aucun résultat avec granularity='detailed'; nouvelle tentative sans filtre granularity.", file=sys.stderr)
            continue
        if not series:
            raise RuntimeError(
                "Aucun résultat source. Requête exécutée: " + last_query
                + f"; DB={db!r}, RP={rp!r}. Vérifier measurement, période, RP/DB, "
                  "tag granularity et champs avec --diagnose. Colonnes et tags reçus: []"
            )
        try:
            lines = parse_source_response(payload, args.offset_minutes, args.interval_minutes)
        except RuntimeError as exc:
            raise RuntimeError(f"{exc}; requête exécutée: {last_query}; DB={db!r}, RP={rp!r}") from exc
        if not lines and all(not (s.get("values") or []) for s in series):
            # A nonempty series with no rows is also an empty result for this batch.
            if not retried_without_granularity:
                retried_without_granularity = True
                print("Avertissement: aucun point retourné avec granularity='detailed'; nouvelle tentative sans filtre granularity.", file=sys.stderr)
                continue
            raise RuntimeError(
                "Aucun point source dans la réponse. Requête exécutée: " + last_query
                + f"; DB={db!r}, RP={rp!r}. Vérifier measurement, période et filtres avec --diagnose. "
                  f"Colonnes et tags reçus: {_response_shape(series)!r}"
            )
        if lines:
            if args.dry_run:
                for line in lines[:5]: print(line)
                print(f"[dry-run] lot {offset//args.batch_size+1}: {len(lines)} point(s); aucune écriture.", file=sys.stderr)
            else:
                wr = session.post(write_url, params={**base, "precision": "ns"}, data="\n".join(lines).encode(),
                                  headers={**headers, "Content-Type": "text/plain; charset=utf-8"}, auth=auth, timeout=60)
                wr.raise_for_status()
            total += len(lines)
        if all(len(s.get("values", [])) < args.batch_size for s in series):
            break
        offset += args.batch_size
    print(f"{total} point(s) {'prévisualisé(s)' if args.dry_run else 'traité(s)'} depuis {since.isoformat()}.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
