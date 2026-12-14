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
    _, retry_at, _, estimated = refusal
    assert estimated is True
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


# --- Bornes de la scission d'une plage regroupée refusée en 400, et du recomptage apres l'attente du 5/s ---

from src.routers import enedis as router  # noqa: E402
from tests.unit import test_enedis_fin_exclue as harnais  # noqa: E402
from tests.unit.test_enedis_fin_exclue import j, raw_call  # noqa: E402
from tests.unit.test_med131_quota_horaire import adapter, appel, horloge, http, regler, stockage  # noqa: E402,F401
from tests.unit.test_med131_refus_quotidien import remplir_cache  # noqa: E402

cache = harnais.cache
enedis = harnais.enedis


async def test_scission_pire_cas_au_plus_un_appel_de_plus_que_les_trous(enedis, cache):
    """5 trous isolés, tout refusé en 400 : 1 plage regroupée + 5 trous seuls, jamais de cascade."""
    trous = {j(23), j(20), j(17), j(14), j(11)}
    remplir_cache(cache, "consumption:daily", [d for d in harnais.days(j(25), j(5)) if d not in trous])
    enedis.rejected_before = j(0)  # tout appel est refusé en 400

    await raw_call(router.get_consumption_daily, j(25), j(5), True)

    assert 2 <= len(enedis.calls) <= 1 + len(trous), enedis.calls
    assert len(enedis.calls) == len(set(enedis.calls)), "aucune plage demandée deux fois"


async def test_recheck_meme_heure_ne_compte_pas_une_seconde_fois(adapter, http, horloge, monkeypatch):  # noqa: F811
    """Un appel qui attend le 5/s puis repart dans la même heure n'est compté qu'une fois."""
    from src.services import enedis_quota

    regler(monkeypatch, 1000)
    await appel(adapter)

    cle = enedis_quota._counter_key(enedis_quota._hour_start(enedis_quota.now()), "mesure_synchrone_auto")
    assert await enedis_quota._get_int(cle, enedis_quota._mirror) == 1
