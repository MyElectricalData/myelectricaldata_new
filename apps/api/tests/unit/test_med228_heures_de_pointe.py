"""MED-228 : historique coupé aux heures de pointe UTC (levier A)."""

from datetime import UTC, datetime, timedelta

import pytest

from src.config import settings
from src.config.settings import Settings
from src.services import enedis_quota
from src.services.cache import cache_service
from src.services.enedis_quota import EnedisRateLimited
from tests.unit.test_med131_quota_horaire import COURBE_CONSO, COURBE_PROD, QUOTIDIEN, FauxValkey, Horloge
from tests.unit.test_med190_paliers_quota import ValkeyAvecDecr

T0 = datetime(2026, 12, 14, 5, 15, tzinfo=UTC)
API = "mesure_synchrone_auto"
FIN_POINTE = datetime(2026, 12, 14, 8, tzinfo=UTC)
# Raison du refus de pointe par type d'appel : une courbe garde load_curve_budget, différée par tous les clients
# depuis 2.17 ; les clients 2.17 à 2.36 lisent history_budget comme un refus de quota et suspendraient le PDL
RAISON = {QUOTIDIEN: "history_budget", COURBE_CONSO: "load_curve_budget", COURBE_PROD: "load_curve_budget"}


def reprise(url: str, instant: datetime) -> datetime:
    """Heure de reprise attendue : fin de fenêtre pour une courbe (différée par tous les clients), heure suivante
    pour le quotidien et la puissance (les clients 2.17 à 2.36 suspendent tout jusqu'au retry_at : pas plus d'une
    heure, comme un refus de réserve avant MED-228)."""
    if url == QUOTIDIEN:
        return instant.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    return FIN_POINTE


@pytest.fixture
def horloge(monkeypatch):
    h = Horloge(T0)
    monkeypatch.setattr(enedis_quota, "now", h)
    enedis_quota.reset()
    yield h
    enedis_quota.reset()


@pytest.fixture(params=["valkey", "memoire"])
def stockage(request, monkeypatch, horloge):
    client = ValkeyAvecDecr() if request.param == "valkey" else None
    monkeypatch.setattr(cache_service, "redis_client", client)
    return client


@pytest.fixture
def regler(monkeypatch, stockage):
    def applique(limite=10, reserve=3, part=0.3, pointe="4-8"):
        monkeypatch.setattr(settings, "ENEDIS_HOURLY_LIMIT", limite)
        monkeypatch.setattr(settings, "ENEDIS_LOAD_CURVE_HOURLY_SHARE", part)
        monkeypatch.setitem(settings.__dict__, "ENEDIS_RECENT_HOURLY_RESERVE", reserve)
        monkeypatch.setitem(settings.__dict__, "ENEDIS_RECENT_DAYS", 3)
        monkeypatch.setitem(settings.__dict__, "ENEDIS_PEAK_HOURS_UTC", pointe)

    applique()
    return applique


async def total(stockage: FauxValkey | None, suffixe="", heure="05"):
    cle = f"enedis:quota:20261214{heure}:{API}{suffixe}"
    return int(await stockage.get(cle) or 0) if stockage else enedis_quota._counts.get(cle, 0)


def test_fenetre_par_defaut():
    """La configuration par défaut protège les heures de 4 h à 8 h UTC."""
    assert "ENEDIS_PEAK_HOURS_UTC" in Settings.model_fields
    assert Settings.model_fields["ENEDIS_PEAK_HOURS_UTC"].default == "4-8"


@pytest.mark.parametrize("url", [QUOTIDIEN, COURBE_CONSO, COURBE_PROD])
async def test_acquire_refuse_historique_en_pointe(regler, url, horloge):
    """Une réservation historique attend la fin de la fenêtre même sans consommation."""
    horloge.instant = datetime(2026, 12, 14, 5, 30, tzinfo=UTC)
    with pytest.raises(EnedisRateLimited) as refus:
        await enedis_quota.acquire(url, call_class="history")
    assert refus.value.reason == RAISON[url]
    assert refus.value.retry_at == reprise(url, horloge.instant)


@pytest.mark.parametrize("url", [QUOTIDIEN, COURBE_CONSO, COURBE_PROD])
async def test_precheck_refuse_historique_en_pointe(regler, url):
    """Le contrôle préalable reporte lui aussi l'historique, avec la même heure de reprise."""
    with pytest.raises(EnedisRateLimited) as refus:
        await enedis_quota.precheck(url, call_class="history")
    assert refus.value.reason == RAISON[url]
    assert refus.value.retry_at == reprise(url, T0)


@pytest.mark.parametrize("url", [QUOTIDIEN, COURBE_CONSO])
@pytest.mark.parametrize("methode", ["acquire", "precheck"])
async def test_refus_repetes_ne_consomment_aucun_compteur(regler, stockage, url, methode):
    """Les refus répétés préservent les compteurs total et de courbes déjà alimentés."""
    await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    avant = (await total(stockage), await total(stockage, ":load_curve"))
    for _ in range(5):
        with pytest.raises(EnedisRateLimited):
            await getattr(enedis_quota, methode)(url, call_class="history")
    assert (await total(stockage), await total(stockage, ":load_curve")) == avant == (1, 0)


async def test_synthese_distingue_refus_de_pointe(regler):
    """Les deux contrôles comptent les refus de pointe sans les confondre avec la réserve."""
    for methode in (enedis_quota.acquire, enedis_quota.precheck):
        for url in (QUOTIDIEN, COURBE_CONSO):
            with pytest.raises(EnedisRateLimited):
                await methode(url, call_class="history")
    stats = (await enedis_quota.snapshot())[API]
    assert stats["refused_peak_hours"] == 4
    assert stats["short_circuit"] == 4
    assert "refused_history_budget" not in stats
    assert "refused_load_curve_budget" not in stats


async def test_recents_atteignent_le_plafond_en_pointe(regler, stockage):
    """La fenêtre laisse les dix appels récents utiliser le plafond horaire."""
    for _ in range(10):
        await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    with pytest.raises(EnedisRateLimited) as refus:
        await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    assert refus.value.reason == "hourly_limit"
    assert await total(stockage) == 10


@pytest.mark.parametrize("heure,minute,seconde", [(3, 59, 59), (8, 0, 0)])
async def test_historique_admis_hors_bornes(regler, horloge, heure, minute, seconde):
    """Juste avant le début et dès la fin, l'historique est admis."""
    horloge.instant = datetime(2026, 12, 14, heure, minute, seconde, tzinfo=UTC)
    assert await enedis_quota.acquire(QUOTIDIEN, call_class="history") == API
    assert (await enedis_quota.snapshot())[API]["admitted_history"] == 1


@pytest.mark.parametrize("url", [QUOTIDIEN, COURBE_CONSO])
@pytest.mark.parametrize("heure,minute,seconde", [(4, 0, 0), (7, 59, 59)])
async def test_historique_refuse_aux_bornes_incluses(regler, horloge, url, heure, minute, seconde):
    """Le début est inclus et la seconde précédant la fin reste protégée."""
    horloge.instant = datetime(2026, 12, 14, heure, minute, seconde, tzinfo=UTC)
    with pytest.raises(EnedisRateLimited) as refus:
        await enedis_quota.acquire(url, call_class="history")
    assert refus.value.reason == RAISON[url]
    assert refus.value.retry_at == reprise(url, horloge.instant)


async def test_quotidien_historique_ne_suspend_pas_plus_d_une_heure(regler, horloge):
    """Revue Codex : un client 2.17 à 2.36 suspend toute sa synchro jusqu'au retry_at d'un refus du quotidien.
    En pointe, ce retry_at reste l'heure suivante (comme le refus de réserve d'avant), jamais la fin de fenêtre."""
    horloge.instant = datetime(2026, 12, 14, 4, 0, 30, tzinfo=UTC)
    with pytest.raises(EnedisRateLimited) as refus:
        await enedis_quota.acquire(QUOTIDIEN, call_class="history")
    assert refus.value.retry_at == datetime(2026, 12, 14, 5, tzinfo=UTC)
    assert refus.value.retry_at - horloge.instant <= timedelta(hours=1)


@pytest.mark.parametrize("pointe", ["", "abc", "4", "25-3"])
async def test_fenetre_vide_ou_invalide_desactive_la_pointe(regler, pointe):
    """Une fenêtre absente ou illisible ne bloque pas les appels historiques."""
    regler(pointe=pointe)
    assert await enedis_quota.acquire(QUOTIDIEN, call_class="history") == API
    assert (await enedis_quota.snapshot())[API]["admitted_history"] == 1


@pytest.mark.parametrize(
    "instant",
    [datetime(2026, 12, 13, 23, 10, tzinfo=UTC), datetime(2026, 12, 14, 1, 59, 59, tzinfo=UTC)],
)
async def test_fenetre_traversant_minuit(regler, horloge, instant):
    """Une fenêtre nocturne se termine à 2 h le lendemain de son début."""
    regler(pointe="22-2")
    horloge.instant = instant
    with pytest.raises(EnedisRateLimited) as refus:
        await enedis_quota.acquire(COURBE_CONSO, call_class="history")
    assert refus.value.reason == "load_curve_budget"
    assert refus.value.retry_at == datetime(2026, 12, 14, 2, tzinfo=UTC)


async def test_fin_fenetre_traversant_minuit_exclue(regler, horloge):
    """À 2 h précises, la fenêtre nocturne ne bloque plus l'historique."""
    regler(pointe="22-2")
    horloge.instant = datetime(2026, 12, 14, 2, tzinfo=UTC)
    assert await enedis_quota.acquire(QUOTIDIEN, call_class="history") == API


async def test_recheck_refuse_reservation_entree_en_pointe(regler, stockage, horloge):
    """Une réservation de l'heure précédente est contrôlée à l'entrée en pointe."""
    horloge.instant = datetime(2026, 12, 14, 3, 59, 59, tzinfo=UTC)
    reserve = horloge.instant
    await enedis_quota.acquire(COURBE_CONSO, call_class="history")
    horloge.avance(seconds=2)
    with pytest.raises(EnedisRateLimited) as refus:
        await enedis_quota.recheck(API, COURBE_CONSO, reserve, call_class="history")
    assert refus.value.reason == "load_curve_budget"
    assert refus.value.retry_at == FIN_POINTE
    assert await total(stockage, heure="04") == 0
    assert await total(stockage, ":load_curve", heure="04") == 0
