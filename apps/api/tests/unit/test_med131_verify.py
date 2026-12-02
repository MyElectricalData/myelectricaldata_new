"""MED-131, phase verify : client neuf face à une passerelle d'avant MED-131.

Depuis 2.15.2 la passerelle répond ENEDIS_RATE_LIMITED SANS `retry_at` ni `reason`. Le quota horaire d'Enedis
se lève à l'heure pleine : le client ne doit pas suspendre sa synchro jusqu'à minuit UTC (jusqu'à 24 h) pour
un refus qui vaut au plus 1 h. Le quota journalier par compte (RATE_LIMIT_EXCEEDED) garde minuit UTC.
"""

from datetime import UTC, datetime, timedelta

from src.adapters.myelectricaldata import _quota_refusal
from src.services import sync as sync_module


def _body(code: str, **extra: object) -> dict:
    return {"success": False, "data": None, "error": {"code": code, "message": "refus", **extra}}


def test_enedis_rate_limited_sans_retry_at_reprend_a_l_heure_pleine() -> None:
    before = datetime.now(UTC)
    refusal = _quota_refusal(_body("ENEDIS_RATE_LIMITED"))
    assert refusal is not None
    _, retry_at, _ = refusal
    assert retry_at is not None
    assert retry_at.tzinfo is not None
    next_hour = before.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    assert retry_at in (next_hour, next_hour + timedelta(hours=1))  # heure pleine suivante (tolère un changement d'heure)
    assert retry_at - before <= timedelta(hours=1, seconds=5)


def test_enedis_rate_limited_avec_retry_at_illisible_reprend_a_l_heure_pleine() -> None:
    refusal = _quota_refusal(_body("ENEDIS_RATE_LIMITED", retry_at="pas une date"))
    assert refusal is not None
    assert refusal[1] is not None


def test_retry_at_annonce_est_garde() -> None:
    refusal = _quota_refusal(_body("ENEDIS_RATE_LIMITED", retry_at="2030-01-01T10:00:00+00:00"))
    assert refusal is not None
    assert refusal[1] == datetime(2030, 1, 1, 10, tzinfo=UTC)


def test_quota_par_compte_garde_minuit_utc() -> None:
    refusal = _quota_refusal(_body("RATE_LIMIT_EXCEEDED"))
    assert refusal is not None
    assert refusal[1] is None
    sync_module._block_until(None)
    try:
        assert sync_module._quota_blocked_until == sync_module._next_midnight_utc()
    finally:
        sync_module._quota_blocked_until = None
