"""MED-190 : réserve récente, compensation des refus et admission de l'adaptateur."""

from datetime import UTC, datetime

import pytest

from src.adapters.enedis import EnedisAdapter
from src.config import settings
from src.services import enedis_quota
from src.services.cache import cache_service
from src.services.enedis_quota import EnedisRateLimited
from tests.unit.test_med131_quota_horaire import COURBE_CONSO, QUOTIDIEN, FauxHttp, FauxValkey, Horloge

T0 = datetime(2026, 12, 11, 10, 15, tzinfo=UTC)
API = "mesure_synchrone_auto"


class ValkeyAvecDecr(FauxValkey):
    """Faux Valkey prenant en charge la compensation des réservations."""

    async def decr(self, cle):
        self._controle()
        self.valeurs[cle] = int(self.valeurs.get(cle, 0)) - 1
        return self.valeurs[cle]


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
    def applique(limite=10, reserve=3, part=0.3):
        monkeypatch.setattr(settings, "ENEDIS_HOURLY_LIMIT", limite)
        monkeypatch.setattr(settings, "ENEDIS_LOAD_CURVE_HOURLY_SHARE", part)
        monkeypatch.setitem(settings.__dict__, "ENEDIS_RECENT_HOURLY_RESERVE", reserve)
        monkeypatch.setitem(settings.__dict__, "ENEDIS_RECENT_DAYS", 3)
    applique()
    return applique


async def total(stockage, suffixe="", heure="10"):
    cle = f"enedis:quota:20261211{heure}:{API}{suffixe}"
    return int(await stockage.get(cle) or 0) if stockage else enedis_quota._counts.get(cle, 0)


async def test_reserve_recent_apres_refus_historiques(regler, stockage):
    """Sept historiques et trois récents passent malgré cinquante refus intermédiaires."""
    for _ in range(7):
        await enedis_quota.acquire(QUOTIDIEN, call_class="history")
    for _ in range(50):
        with pytest.raises(EnedisRateLimited) as refus:
            await enedis_quota.acquire(QUOTIDIEN, call_class="history")
        assert refus.value.reason == "history_budget"
        assert refus.value.retry_at == datetime(2026, 12, 11, 11, tzinfo=UTC)
    assert await total(stockage) == 7
    for _ in range(3):
        await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    with pytest.raises(EnedisRateLimited) as refus:
        await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    assert refus.value.reason == "hourly_limit"
    assert refus.value.retry_at == datetime(2026, 12, 11, 11, tzinfo=UTC)
    assert await total(stockage) == 10


@pytest.mark.parametrize("reserve", [0, -1, 10, 11])
async def test_reserve_hors_bornes_ne_reduit_pas_le_plafond(regler, reserve):
    """Une réserve hors de l'intervalle ouvert ne réduit pas le plafond historique."""
    regler(reserve=reserve)
    for _ in range(10):
        await enedis_quota.acquire(QUOTIDIEN, call_class="history")
    with pytest.raises(EnedisRateLimited) as refus:
        await enedis_quota.acquire(QUOTIDIEN, call_class="history")
    assert refus.value.reason == "hourly_limit"


async def test_courbe_recente_ignore_et_ne_consomme_pas_budget_courbes(regler, stockage):
    """Les courbes récentes ne réduisent pas le budget des courbes historiques."""
    for _ in range(4):
        await enedis_quota.acquire(COURBE_CONSO, call_class="recent")
    assert await total(stockage, ":load_curve") == 0
    for _ in range(3):
        await enedis_quota.acquire(COURBE_CONSO, call_class="history")
    with pytest.raises(EnedisRateLimited) as refus:
        await enedis_quota.acquire(COURBE_CONSO, call_class="history")
    assert refus.value.reason == "load_curve_budget"
    assert refus.value.retry_at == datetime(2026, 12, 11, 11, tzinfo=UTC)
    assert await total(stockage, ":load_curve") == 3
    assert await total(stockage) == 7


@pytest.mark.parametrize("classe,limite,raison", [("history", 7, "history_budget"), ("recent", 10, "hourly_limit")])
async def test_precheck_refuse_sans_modifier_compteurs(regler, stockage, classe, limite, raison):
    """Le contrôle préalable refuse au seuil applicable sans consommer de quota."""
    for _ in range(limite):
        await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    with pytest.raises(EnedisRateLimited) as refus:
        await enedis_quota.precheck(QUOTIDIEN, call_class=classe)
    assert refus.value.reason == raison
    assert refus.value.retry_at == datetime(2026, 12, 11, 11, tzinfo=UTC)
    assert await total(stockage) == limite


async def test_precheck_courbe_historique_au_budget(regler, stockage):
    """Le contrôle préalable des courbes historiques est en lecture seule."""
    for _ in range(3):
        await enedis_quota.acquire(COURBE_CONSO, call_class="history")
    with pytest.raises(EnedisRateLimited) as refus:
        await enedis_quota.precheck(COURBE_CONSO, call_class="history")
    assert refus.value.reason == "load_curve_budget"
    assert refus.value.retry_at == datetime(2026, 12, 11, 11, tzinfo=UTC)
    assert await total(stockage) == 3
    assert await total(stockage, ":load_curve") == 3


async def test_refus_total_compense_aussi_compteur_courbes(regler, stockage):
    """Un refus historique après comptage ne laisse aucun compteur augmenté."""
    for _ in range(7):
        await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    with pytest.raises(EnedisRateLimited) as refus:
        await enedis_quota.acquire(COURBE_CONSO, call_class="history")
    assert refus.value.reason == "history_budget"
    assert await total(stockage) == 7
    assert await total(stockage, ":load_curve") == 0


async def test_stats_admissions_et_refus_par_raison(regler):
    """Les statistiques distinguent admissions, motifs de refus et court-circuits."""
    regler(limite=4, reserve=1, part=0.25)
    await enedis_quota.acquire(COURBE_CONSO, call_class="history")
    await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    with pytest.raises(EnedisRateLimited):
        await enedis_quota.acquire(COURBE_CONSO, call_class="history")
    await enedis_quota.acquire(QUOTIDIEN, call_class="history")
    with pytest.raises(EnedisRateLimited):
        await enedis_quota.precheck(QUOTIDIEN, call_class="history")
    await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    with pytest.raises(EnedisRateLimited):
        await enedis_quota.precheck(QUOTIDIEN, call_class="recent")
    stats = (await enedis_quota.snapshot())[API]
    assert stats["admitted_recent"] == 2
    assert stats["admitted_history"] == 2
    assert stats["refused_load_curve_budget"] == 1
    assert stats["refused_history_budget"] == 1
    assert stats["refused_hourly_limit"] == 1
    assert stats["short_circuit"] == 3


@pytest.mark.parametrize("methode", ["get_consumption_daily", "get_consumption_detail"])
async def test_adaptateur_refuse_historique_et_envoie_recent(regler, methode):
    """À H, l'historique ne part pas en HTTP tandis que la mesure récente part."""
    for _ in range(7):
        await enedis_quota.acquire(QUOTIDIEN)
    http = FauxHttp()
    adaptateur = EnedisAdapter()
    adaptateur.api_mode = "new"
    adaptateur._client = http
    appel = getattr(adaptateur, methode)
    with pytest.raises(EnedisRateLimited) as refus:
        await appel("99999999999991", "2025-01-01", "2025-01-08", "token")
    assert refus.value.reason == "history_budget"
    assert http.urls == []
    await appel("99999999999991", "2026-12-10", "2026-12-11", "token")
    assert len(http.urls) == 1


async def test_recheck_nouvelle_heure_respecte_classe_et_compense(regler, stockage, horloge):
    """À l'heure suivante, une réservation historique refusée ne consomme aucun compteur."""
    reserve = horloge.instant
    await enedis_quota.acquire(COURBE_CONSO, call_class="history")
    horloge.avance(hours=1)
    for _ in range(7):
        await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    with pytest.raises(EnedisRateLimited) as refus:
        await enedis_quota.recheck(API, COURBE_CONSO, reserve, call_class="history")
    assert refus.value.reason == "history_budget"
    assert refus.value.retry_at == datetime(2026, 12, 11, 12, tzinfo=UTC)
    assert await total(stockage, heure="11") == 7
    assert await total(stockage, ":load_curve", heure="11") == 0


async def test_adaptateur_transmet_classe_aux_trois_controles(regler, monkeypatch):
    """L'adaptateur classe les paramètres et transmet cette classe à chaque contrôle."""
    appels = []
    params = {"dateDebut": "2025-01-01", "dateFin": "2025-01-08"}

    def classe(recus):
        assert recus == params
        return "history"

    async def precheck(url, call_class="recent"):
        appels.append(("precheck", call_class))

    async def acquire(url, call_class="recent"):
        appels.append(("acquire", call_class))
        return API

    async def recheck(api, url, reserved_at, call_class="recent"):
        appels.append(("recheck", call_class))

    monkeypatch.setattr(enedis_quota, "call_class", classe, raising=False)
    monkeypatch.setattr(enedis_quota, "precheck", precheck)
    monkeypatch.setattr(enedis_quota, "acquire", acquire)
    monkeypatch.setattr(enedis_quota, "recheck", recheck)
    adaptateur = EnedisAdapter()
    adaptateur._client = FauxHttp()
    await adaptateur._admitted_request("GET", QUOTIDIEN, params=params)
    assert appels == [("precheck", "history"), ("acquire", "history"), ("recheck", "history")]


async def test_classe_par_defaut_courbe_est_recente(regler, stockage):
    """Sans mot-clé, les appelants existants bénéficient de la classe récente."""
    for _ in range(4):
        await enedis_quota.precheck(COURBE_CONSO)
        await enedis_quota.acquire(COURBE_CONSO)
    assert await total(stockage, ":load_curve") == 0


class ValkeyTrace(ValkeyAvecDecr):
    """Trace la plus haute valeur de chaque compteur et sait faire échouer les prochaines compensations."""

    def __init__(self):
        super().__init__()
        self.maximum = {}
        self.decr_en_panne = 0

    async def incr(self, cle):
        valeur = await super().incr(cle)
        self.maximum[cle] = max(self.maximum.get(cle, 0), valeur)
        return valeur

    async def decr(self, cle):
        if self.decr_en_panne:
            self.decr_en_panne -= 1
            raise ConnectionError("Valkey injoignable pendant la compensation")
        return await super().decr(cle)


@pytest.fixture
def valkey_trace(monkeypatch, regler):
    client = ValkeyTrace()
    monkeypatch.setattr(cache_service, "redis_client", client)
    return client


async def test_historique_au_plafond_ne_gonfle_jamais_le_compteur(valkey_trace):
    """Revue MED-190 : un historique refusé ne laisse aucun incrément provisoire visible d'un récent concurrent."""
    for _ in range(9):
        await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    for _ in range(20):
        with pytest.raises(EnedisRateLimited) as refus:
            await enedis_quota.acquire(COURBE_CONSO, call_class="history")
        assert refus.value.reason == "history_budget"
    cle = f"enedis:quota:2026121110:{API}"
    assert valkey_trace.maximum[cle] == 9
    assert valkey_trace.maximum.get(f"{cle}:load_curve", 0) == 0
    await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    assert await total(valkey_trace) == 10


async def test_compensation_perdue_rejouee_au_retour_de_valkey(valkey_trace):
    """Revue MED-190 : un DECR perdu dans une panne est retranché des lectures puis rejoué au prochain incrément."""
    for _ in range(10):
        await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    valkey_trace.decr_en_panne = 1
    with pytest.raises(EnedisRateLimited):
        await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    cle = f"enedis:quota:2026121110:{API}"
    assert await total(valkey_trace) == 11
    assert await enedis_quota._get_int(cle, {}) == 10
    with pytest.raises(EnedisRateLimited):
        await enedis_quota.acquire(QUOTIDIEN, call_class="recent")
    assert await total(valkey_trace) == 10
    assert enedis_quota._pending_decr == {}
