"""MED-280 : un refus de quota coûte moins cher (lectures Valkey groupées, journaux), à réponses identiques.

Le vrai `cache_service` est posé sur un faux client Valkey qui compte ses commandes : une courbe de 7 jours
refusée en faisait 15 (7 jours, 7 jours rejetés, 1 plage), une par une. Les réponses attendues sont écrites en
dur : elles valaient avant le regroupement et ne doivent pas bouger (clients 2.17 et suivants).
"""

import logging
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from redis.exceptions import ConnectionError as ValkeyConnectionError
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import PDL, Base, User
from src.models.database import make_engine
from src.routers import enedis as router
from src.services.cache import cache_service
from src.services.enedis_quota import EnedisRateLimited
from tests.unit.test_enedis_fin_exclue import PRM, FakeEnedis, days, enedis_http_error, j, points_of, raw_call, served_days

CLE = "key"
REPRISE = datetime(2026, 12, 24, 8, tzinfo=UTC)
REFUS = {
    "code": "ENEDIS_RATE_LIMITED",
    "message": "Enedis rate limit reached (HTTP 429). Try again later.",
    "field": None,
    "retry_at": "2026-12-24T08:00:00Z",
    "reason": "load_curve_budget",
}


class FauxValkey:
    """Client Valkey minimal : garde les valeurs chiffrées et compte les commandes de lecture."""

    def __init__(self) -> None:
        self.store: dict[str, bytes] = {}
        self.lectures: list[tuple[str, int]] = []
        self.panne = False

    def _lit(self, commande: str, n: int) -> None:
        self.lectures.append((commande, n))
        if self.panne:
            raise ValkeyConnectionError("panne")

    async def get(self, cle: str) -> bytes | None:
        self._lit("get", 1)
        return self.store.get(cle)

    async def mget(self, cles: list[str]) -> list[bytes | None]:
        self._lit("mget", len(cles))
        return [self.store.get(c) for c in cles]

    async def setex(self, cle: str, ttl: int, valeur: bytes) -> None:
        if self.panne:
            raise ValkeyConnectionError("panne")
        self.store[cle] = valeur


class EnedisRefuse(FakeEnedis):
    """Tout appel de mesure est refusé, comme par la passerelle en heure de pointe."""

    def __init__(self, erreur: Exception | None = None) -> None:
        super().__init__()
        self.erreur = erreur or EnedisRateLimited(REPRISE, reason="load_curve_budget")
        self.appels = 0

    async def _refuse(self, *args: Any) -> Any:
        self.appels += 1
        raise self.erreur

    get_consumption_detail = get_production_detail = _refuse
    get_consumption_daily = get_production_daily = get_max_power = _refuse


@pytest.fixture
def valkey(monkeypatch) -> FauxValkey:
    faux = FauxValkey()
    monkeypatch.setattr(cache_service, "redis_client", faux)
    monkeypatch.setattr(cache_service, "_warned", {})
    return faux


@pytest.fixture
def quota(monkeypatch) -> AsyncMock:
    compteur = AsyncMock(return_value=(True, None))
    monkeypatch.setattr(router, "check_rate_limit", compteur)
    monkeypatch.setattr(router, "get_encryption_key", lambda *args: CLE)
    monkeypatch.setattr(router, "get_valid_token", AsyncMock(return_value="token"))
    return compteur


@pytest.fixture
def enedis(monkeypatch, quota) -> EnedisRefuse:
    faux = EnedisRefuse()
    monkeypatch.setattr(router, "get_adapter_for_user", AsyncMock(return_value=(faux, False)))
    return faux


def courbe(jour: str) -> dict[str, Any]:
    lignes = [{"v": "100", "d": f"{jour} {i // 2:02d}:{i % 2 * 30:02d}:00", "p": "PT30M"} for i in range(48)]
    return {"readings": lignes, "expected_count": 48, "interval_length": "PT30M", "count": 48}


async def pose(prefixe: str, jours: list[str], valeur=courbe, cle: str = CLE) -> None:
    for jour in jours:
        assert await cache_service.set(f"{prefixe}:{PRM}:{jour}", valeur(jour), cle)


def erreur(reponse: Any) -> dict[str, Any]:
    return reponse.model_dump(mode="json")["error"]


COURBES = pytest.mark.parametrize(
    "route,prefixe",
    [
        pytest.param(router.get_consumption_detail, "consumption:detail:daily", id="conso"),
        pytest.param(router.get_production_detail, "production:detail:daily", id="production"),
    ],
)


# --- réponses figées --------------------------------------------------------------------------------


@COURBES
async def test_courbe_absente_et_refusee(valkey, enedis, quota, route, prefixe):
    reponse = await raw_call(route, j(27), j(20), use_cache=True)

    assert reponse.success is False and reponse.data is None
    assert erreur(reponse) == REFUS
    assert enedis.appels == 1
    assert quota.await_count == 1


@COURBES
async def test_courbe_partielle_et_refusee_sert_les_jours_en_cache(valkey, enedis, route, prefixe):
    await pose(prefixe, days(j(23), j(20)))

    reponse = await raw_call(route, j(27), j(20), use_cache=True)

    assert reponse.success is True
    assert served_days(reponse.data) == days(j(23), j(20))
    assert erreur(reponse) == {
        "code": "PARTIAL_DATA",
        "message": "Enedis refused the request (HTTP 429). Returning 144 cached readings only.",
        "field": None,
        "retry_at": "2026-12-24T08:00:00Z",
        "reason": "load_curve_budget",
    }


@COURBES
async def test_courbe_entiere_en_cache_sans_appel(valkey, enedis, route, prefixe):
    await pose(prefixe, days(j(27), j(20)))

    reponse = await raw_call(route, j(27), j(20), use_cache=True)

    assert reponse.success is True and reponse.error is None
    assert len(points_of(reponse.data)) == 7 * 48
    assert enedis.appels == 0


async def test_courbe_conso_en_cache_ne_consomme_pas_le_quota_du_compte(valkey, enedis, quota):
    await pose("consumption:detail:daily", days(j(27), j(20)))

    await raw_call(router.get_consumption_detail, j(27), j(20), use_cache=True)

    assert quota.await_count == 0


@COURBES
async def test_jours_rejetes_gardent_leur_erreur_enedis(valkey, enedis, route, prefixe):
    """Un refus anticipé rendrait ENEDIS_RATE_LIMITED : le client doit lire ADAM-ERR0191 (courbe non souscrite)."""
    for jour in days(j(27), j(20)):
        await cache_service.set(f"{prefixe}:{PRM}:rejected:{jour}", {"error": "ADAM-ERR0191: non souscrite"}, CLE)

    reponse = await raw_call(route, j(27), j(20), use_cache=True)

    assert reponse.success is False
    assert erreur(reponse)["code"] == "ENEDIS_ERROR"
    assert erreur(reponse)["message"] == f"ADAM-ERR0191: non souscrite for {j(27)} to {j(20)}"
    assert enedis.appels == 0


@COURBES
async def test_jour_chiffre_avec_une_autre_cle_est_absent(valkey, enedis, route, prefixe):
    """Une valeur illisible vaut un jour absent, sans faire perdre les autres jours de la même lecture."""
    await pose(prefixe, days(j(23), j(21)))
    await pose(prefixe, [j(21)], cle="autre")

    reponse = await raw_call(route, j(23), j(20), use_cache=True)

    assert served_days(reponse.data) == days(j(23), j(21))
    assert erreur(reponse)["code"] == "PARTIAL_DATA"


@COURBES
async def test_valkey_en_panne_garde_le_refus(valkey, enedis, route, prefixe):
    valkey.panne = True

    reponse = await raw_call(route, j(27), j(20), use_cache=True)

    assert erreur(reponse) == REFUS


async def test_sans_cache_aucune_lecture(valkey, enedis):
    reponse = await raw_call(router.get_consumption_detail, j(27), j(20), use_cache=False)

    assert erreur(reponse) == REFUS
    assert valkey.lectures == []


async def test_quotidien_partiel_et_refuse(valkey, enedis, quota):
    await pose("consumption:daily", [j(1)], lambda d: {"v": "1000", "d": d, "p": "P1D"})

    reponse = await raw_call(router.get_consumption_daily, j(3), j(0), use_cache=True)

    assert served_days(reponse.data) == [j(1)]
    assert erreur(reponse)["code"] == "PARTIAL_DATA"
    assert quota.await_count == 1


@COURBES
async def test_pdl_d_un_autre_compte_refuse_avant_toute_lecture_du_cache(valkey, enedis, monkeypatch, route, prefixe):
    await pose(prefixe, days(j(27), j(20)))
    refus = router.TokenError(router.TokenError.PDL_NOT_FOUND)
    monkeypatch.setattr(router, "get_valid_token", AsyncMock(return_value=refus))

    reponse = await raw_call(route, j(27), j(20), use_cache=True)

    assert reponse.success is False and erreur(reponse)["code"] == "ACCESS_DENIED"
    assert valkey.lectures == [] and enedis.appels == 0


async def test_propriete_du_pdl_sur_une_vraie_base(tmp_path):
    moteur = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'med280.db'}")
    try:
        async with moteur.begin() as connexion:
            await connexion.run_sync(Base.metadata.create_all)
        async with AsyncSession(moteur, expire_on_commit=False) as db:
            comptes = [User(id=i, email=f"{i}@example.com", hashed_password="x", client_id=i, client_secret=i) for i in ("a", "b")]
            db.add_all(comptes)
            await db.flush()
            db.add(PDL(user_id="a", usage_point_id=PRM, is_active=True))
            db.add(PDL(user_id="a", usage_point_id="10000000000001", is_active=False))
            await db.commit()
            assert await router.verify_pdl_ownership(PRM, comptes[0], db) is True
            assert await router.verify_pdl_ownership(PRM, comptes[1], db) is False
            assert await router.verify_pdl_ownership("10000000000001", comptes[0], db) is False
    finally:
        await moteur.dispose()


# --- coût d'un refus --------------------------------------------------------------------------------

ROUTES = [
    router.get_consumption_detail,
    router.get_consumption_daily,
    router.get_production_detail,
    router.get_consumption_detail_batch,
    router.get_production_detail_batch,
]


@COURBES
async def test_courbe_refusee_en_trois_lectures(valkey, enedis, route, prefixe):
    """7 jours, leurs 7 marqueurs de rejet et la plage : 15 allers-retours avant MED-280."""
    await raw_call(route, j(27), j(20), use_cache=True)

    assert len(valkey.lectures) <= 3, valkey.lectures


async def test_quotidien_refuse_en_trois_lectures(valkey, enedis):
    await raw_call(router.get_consumption_daily, j(27), j(20), use_cache=True)

    assert len(valkey.lectures) <= 3, valkey.lectures


@pytest.mark.parametrize("route", ROUTES)
async def test_refus_local_sans_ligne_d_alerte(valkey, enedis, caplog, route):
    """Un refus de la passerelle est compté dans [ENEDIS STATS] : une alerte par requête noie les vraies erreurs."""
    with caplog.at_level(logging.DEBUG):
        await raw_call(route, j(27), j(20), use_cache=True)

    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING] == []


@pytest.mark.parametrize("route", ROUTES)
async def test_refus_d_enedis_reste_journalise(valkey, enedis, caplog, route):
    enedis.erreur = enedis_http_error(403, as_value_error=False)
    with caplog.at_level(logging.DEBUG):
        await raw_call(route, j(27), j(20), use_cache=True)

    assert any(r.levelno >= logging.WARNING for r in caplog.records)


async def test_longue_plage_traitee_paquet_par_paquet(valkey):
    """Le consommateur reçoit un paquet avant la lecture du suivant : deux ans de courbes ne restent pas en mémoire
    d'un bloc, et leur conversion rend la main à la boucle entre deux paquets."""
    lus_au_passage = [len(valkey.lectures) async for _ in router.cached_days("x", PRM, days(j(100), j(0)), CLE)]

    assert len(lus_au_passage) == 100
    assert lus_au_passage[0] == 1 and lus_au_passage[-1] == 4
    assert [n for _, n in valkey.lectures] == [32, 32, 32, 4]


# --- cache_service.get_many -------------------------------------------------------------------------


async def test_get_many_garde_l_ordre_et_isole_une_valeur_illisible(valkey):
    await cache_service.set("a", {"n": 1}, CLE)
    await cache_service.set("b", {"n": 2}, "autre")
    valkey.store["c"] = b"pas du fernet"
    await cache_service.set("e", {"n": 5}, CLE)

    assert await cache_service.get_many(["e", "a", "b", "c", "d"], CLE) == [{"n": 5}, {"n": 1}, None, None, None]
    assert valkey.lectures == [("mget", 5)]


async def test_get_many_par_paquets_bornes(valkey):
    """Deux ans de courbes ne partent pas en une commande de plusieurs Mo, qui bloquerait la boucle."""
    cles = [f"k{i}" for i in range(731)]
    for i in (0, 400, 730):
        await cache_service.set(f"k{i}", {"n": i}, CLE)

    valeurs = await cache_service.get_many(cles, CLE)

    assert [(i, v) for i, v in enumerate(valeurs) if v] == [(i, {"n": i}) for i in (0, 400, 730)]
    assert len(valeurs) == 731 and max(n for _, n in valkey.lectures) <= 50


async def test_get_many_sans_cle_sans_client_ou_en_panne(valkey, monkeypatch, caplog):
    assert await cache_service.get_many([], CLE) == [] and valkey.lectures == []
    valkey.panne = True
    with caplog.at_level(logging.WARNING):
        assert await cache_service.get_many(["a", "b"], CLE) == [None, None]
    assert "lecture Valkey impossible" in caplog.text
    monkeypatch.setattr(cache_service, "redis_client", None)
    assert await cache_service.get_many(["a", "b"], CLE) == [None, None]
