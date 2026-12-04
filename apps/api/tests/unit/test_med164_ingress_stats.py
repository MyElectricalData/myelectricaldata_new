"""Contrat RED des statistiques de latence ingress-nginx (MED-164)."""

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def stats():
    path = Path(__file__).parents[2] / "scripts" / "ingress_stats.py"
    spec = importlib.util.spec_from_file_location("med164_ingress_stats", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_line(
    path="/api/generation-forecast?production_type=SOLAR",
    *,
    time="04/Dec/2026:21:00:12 +0000",
    method="GET",
    status=200,
    request_time=27.310,
    upstream_time="27.309",
    size=46894,
    ua="MyElectricalData-Client/2.15.0",
    ip="203.0.113.7",
    upstream_addr="10.42.0.45:8000",
):
    return (
        f'{ip} - - [{time}] "{method} {path} HTTP/1.1" {status} {size} '
        f'"-" "{ua}" 412 {request_time} [backend] [] {upstream_addr} '
        f'{size} {upstream_time} {status} e661a11628d45aca920509df631e973d'
    )


def test_parse_line_fields_and_utc_conversion(stats):
    result = stats.parse_line(make_line(time="04/Dec/2026:22:00:12 +0100"))
    assert result == {
        "ts": datetime(2026, 12, 4, 21, 0, 12, tzinfo=timezone.utc),
        "method": "GET",
        "route": "/api/generation-forecast",
        "status": 200,
        "request_time": 27.310,
        "upstream_time": 27.309,
        "bytes": 46894,
        "client": "MyElectricalData-Client/2.15.0",
    }


@pytest.mark.parametrize("line", ["", "texte libre", '203.0.113.7 - - [04/Dec/2026:21:00:12 +0000] "GET / HTTP/1.1" 200'])
def test_parse_line_rejects_unreadable_lines(stats, line):
    assert stats.parse_line(line) is None


def test_parse_line_without_upstream(stats):
    entry = stats.parse_line(make_line(upstream_time="-", upstream_addr="-"))
    assert entry["upstream_time"] is None


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/api/enedis/consumption/daily/12345678901234?start=2026-01-01", "/api/enedis/consumption/daily/{pdl}"),
        ("/rte/ecowatt/2023-12-04/2026-12-07", "/rte/ecowatt/{date}/{date}"),
        ("/users/jean@example.org", "/users/{email}"),
        ("/users/jean%40example.org", "/users/{email}"),
        ("/users/123456/12345", "/users/{id}/12345"),
    ],
)
def test_route_normalization(stats, path, expected):
    assert stats.parse_line(make_line(path))["route"] == expected


@pytest.mark.parametrize(
    ("ua", "expected"),
    [
        ("MyElectricalData-Client/2.15.0 extra", "MyElectricalData-Client/2.15.0"),
        ("HomeAssistant/2026.7.3 aiohttp/3.14.1 Python/3.14", "HomeAssistant/2026.7.3"),
        ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36", "browser"),
        ("CustomAgent/1.0 other", "CustomAgent/1.0"),
        ("x" * 50 + " other", "x" * 40),
        ("", "-"),
    ],
)
def test_client_classification(stats, ua, expected):
    client = stats.parse_line(make_line(ua=ua))["client"]
    assert client == expected
    assert "203.0.113.7" not in client


def test_percentile_nearest_rank(stats):
    values = list(range(100, 0, -1))
    assert stats.percentile(values, 0.5) == 50
    assert stats.percentile(values, 0.95) == 95
    assert stats.percentile([4.2], 0.95) == 4.2
    with pytest.raises(ValueError):
        stats.percentile([], 0.5)


def test_summarize_by_route(stats):
    entries = [stats.parse_line(make_line(path, request_time=duration, status=status)) for path, duration, status in [
        ("/slow?a=1", 1, 200), ("/slow?a=2", 3, 500), ("/slow", 2, 503), ("/fast", 4, 404),
    ]]
    assert stats.summarize_by_route(entries) == [
        {"route": "/slow", "count": 3, "p50": 2, "p95": 3, "max": 3, "total_time": 6, "errors": 2},
        {"route": "/fast", "count": 1, "p50": 4, "p95": 4, "max": 4, "total_time": 4, "errors": 0},
    ]


def test_summarize_by_minute_and_route_prefix(stats):
    entries = [stats.parse_line(make_line(path, time=time, request_time=duration)) for path, time, duration in [
        ("/api/a", "04/Dec/2026:21:02:00 +0000", 8),
        ("/other", "04/Dec/2026:21:00:30 +0000", 10),
        ("/api/a", "04/Dec/2026:21:00:10 +0000", 1),
        ("/api/b", "04/Dec/2026:21:00:59 +0000", 3),
    ]]
    assert stats.summarize_by_minute(entries, route_prefix="/api/") == [
        {"minute": "2026-12-04T21:00Z", "count": 2, "p50": 1, "p95": 3, "max": 3},
        {"minute": "2026-12-04T21:02Z", "count": 1, "p50": 8, "p95": 8, "max": 8},
    ]
    assert stats.summarize_by_minute(entries)[0]["count"] == 3


def test_busiest_minutes_detects_forecast_burst(stats):
    entries = []
    for minute in (0, 1, 2, 3):
        for i in range(20):
            entries.append(stats.parse_line(make_line("/background", time=f"04/Dec/2026:21:{minute:02d}:{i:02d} +0000", request_time=0.1)))
    for i in range(811):
        entries.append(stats.parse_line(make_line("/api/generation-forecast", time=f"04/Dec/2026:21:00:{i % 60:02d} +0000", request_time=0.15 + (53 - 0.15) * i / 810)))
    summary = stats.summarize_by_minute(entries)
    busiest = stats.busiest_minutes(summary, n=3)
    assert len(busiest) == 3
    assert busiest[0]["minute"] == "2026-12-04T21:00Z"
    assert busiest[0]["count"] == 831
    assert busiest[0]["p95"] > 40
    assert [row["count"] for row in busiest] == sorted((row["count"] for row in busiest), reverse=True)
    assert len(stats.busiest_minutes(summary, n=1)) == 1


@pytest.mark.parametrize("by", ["route", "minute"])
def test_cli_json_filters_and_reports_invalid_lines(stats, tmp_path, capsys, by):
    logfile = tmp_path / "access.log"
    logfile.write_text("\n".join([make_line("/api/generation-forecast?x=1"), make_line("/other"), "invalid line"]) + "\n")
    assert stats.main([str(logfile), "--by", by, "--route", "/api/generation-forecast", "--json"]) == 0
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert len(result) == 1
    assert result[0]["count"] == 1
    assert result[0]["route" if by == "route" else "minute"] == ("/api/generation-forecast" if by == "route" else "2026-12-04T21:00Z")
    assert "1 ligne(s) illisible(s) ignorée(s)" in captured.err


def test_cli_text_output(stats, tmp_path, capsys):
    logfile = tmp_path / "access.log"
    logfile.write_text(make_line("/api/generation-forecast") + "\n")
    assert stats.main([str(logfile), "--by", "route", "--route", "/api/generation-forecast"]) == 0
    captured = capsys.readouterr()
    assert "/api/generation-forecast" in captured.out
    assert "count" in captured.out.lower()


def test_cli_missing_file(stats, tmp_path, capsys):
    assert stats.main([str(tmp_path / "absent.log"), "--by", "route"]) == 2
    assert capsys.readouterr().err.strip()


@pytest.mark.parametrize("json_output", [False, True])
def test_private_values_never_appear_in_output_or_routes(stats, tmp_path, capsys, json_output):
    ip = "198.51.100.23"
    email = "jean.dupont@example.org"
    pdl = "12345678901234"
    ua = "ExoticSensitiveAgent/7.42"
    line = make_line(f"/api/enedis/consumption/daily/{pdl}?email={email}", ip=ip, ua=ua)
    logfile = tmp_path / "access.log"
    logfile.write_text(line + "\n")
    route = stats.parse_line(line)["route"]
    args = [str(logfile), "--by", "route"] + (["--json"] if json_output else [])
    assert stats.main(args) == 0
    output = capsys.readouterr().out
    for secret in (ip, email, pdl, ua):
        assert secret not in output
        assert secret not in route
    assert route == "/api/enedis/consumption/daily/{pdl}"


def test_minute_uses_utc_timezone(stats):
    entry = stats.parse_line(make_line(time="04/Dec/2026:22:00:12 +0100"))
    assert stats.summarize_by_minute([entry])[0]["minute"] == "2026-12-04T21:00Z"
