# ruff: noqa: F811
# (fixture importée puis reçue en argument : le motif pytest habituel)
"""MED-174 : l'adaptateur applique l'admission avant HTTP et partage les GET identiques."""

import asyncio
import time
from datetime import UTC, datetime, timedelta

import pytest
import redis.asyncio as redis

from src.adapters.enedis import EnedisAdapter
from src.config import settings
from src.routers import enedis as router
from src.services import enedis_quota
from src.services.cache import cache_service
from src.services.enedis_quota import EnedisRateLimited
from tests.unit import test_enedis_fin_exclue as harnais
from tests.unit.test_enedis_fin_exclue import j, raw_call
from tests.unit.test_med131_quota_horaire import FauxHttp, QUOTIDIEN
from tests.unit.valkey_reel import valkey_url  # noqa: F401

cache = harnais.cache
enedis = harnais.enedis
# 0,5 s et non 1 s : la gigue d'un réveil sous charge rapproche deux instants (cf. test_med174_admission.py, où la
# borne exacte d'une seconde est prouvée sur les créneaux du script Lua)
FENETRE = 0.5


class HttpRetenu(FauxHttp):
    """Faux HTTP enregistrant les instants et laissant les concurrents se rejoindre."""
    def __init__(self):
        super().__init__()
        self.instants = []
        self.entree = asyncio.Event()
        self.libere = asyncio.Event()

    async def request(self, method, url, **kwargs):
        self.instants.append(time.monotonic())
        self.entree.set()
        await self.libere.wait()
        return await super().request(method, url, **kwargs)


def adaptateur(http):
    adapter = EnedisAdapter()
    adapter._client = http
    return adapter


async def test_vingt_appels_http_respectent_le_seau(valkey_url, monkeypatch):
    """Vingt requêtes HTTP distinctes respectent ensemble cinq appels par fenêtre."""
    from src.services.enedis_admission import current_user
    client = redis.from_url(valkey_url)
    await client.flushdb()
    monkeypatch.setattr(cache_service, "redis_client", client)
    http = HttpRetenu()
    http.libere.set()
    token = current_user.set(None)
    try:
        adapter = adaptateur(http)
        await asyncio.gather(*(adapter._make_request("GET", QUOTIDIEN, params={"pointId": str(i)}) for i in range(20)))
        assert len(http.instants) == 20
        assert all(sum(0 <= b - a < FENETRE for b in http.instants) <= 5 for a in http.instants)
        # 20 appels à 5 par seconde : quatre groupes de créneaux, trois secondes entre le premier et le dernier ; la
        # marge couvre le retard d'émission d'un groupe sous charge (mesuré : 0,14 s, groupes espacés de 0,86 s)
        assert max(http.instants) - min(http.instants) >= 2.5
    finally:
        current_user.reset(token)
        await client.aclose()


async def test_refus_file_ne_consomme_ni_http_ni_quota(valkey_url, monkeypatch):
    """Une file pleine refuse avant l'appel HTTP et avant la consommation horaire."""
    from src.services.enedis_admission import slot
    client = redis.from_url(valkey_url)
    await client.flushdb()
    monkeypatch.setattr(cache_service, "redis_client", client)
    monkeypatch.setitem(settings.__dict__, "ENEDIS_QUEUE_MAX_WAIT", 0.05)
    http = HttpRetenu()
    http.libere.set()
    try:
        for _ in range(5):
            async with slot(None):
                pass
        avant = await enedis_quota.snapshot()
        with pytest.raises(EnedisRateLimited) as refus:
            await adaptateur(http)._make_request("GET", QUOTIDIEN)
        assert refus.value.reason == "queue_full"
        assert not http.instants
        # Seul le refus est compté (MED-280) : ni admission, ni appel, ni compteur horaire
        apres = await enedis_quota.snapshot()
        assert apres["mesure_synchrone_auto"].pop("refused_queue_full") == 1
        assert {api: famille for api, famille in apres.items() if famille} == avant
    finally:
        await client.aclose()


async def test_get_identiques_dedupliques_et_post_distincts(monkeypatch):
    """Les GET identiques partagent HTTP, les jetons, paramètres et POST restent distincts."""
    from src.services.enedis_admission import current_user
    monkeypatch.setattr(cache_service, "redis_client", None)
    monkeypatch.setattr(settings, "ENEDIS_RATE_LIMIT", 100)
    monkeypatch.setitem(settings.__dict__, "ENEDIS_FALLBACK_RATE", 100)
    http = HttpRetenu()
    adapter = adaptateur(http)
    token = current_user.set(None)
    async def appel(methode="GET", jeton="a", param="1"):
        return await adapter._make_request(methode, QUOTIDIEN, headers={"Authorization": jeton}, params={"pointId": param})
    taches = [asyncio.create_task(appel()) for _ in range(10)]
    try:
        await http.entree.wait()
        await asyncio.sleep(0)
        autres = [asyncio.create_task(appel("GET", "b")), asyncio.create_task(appel("GET", "a", "2")), asyncio.create_task(appel("POST")), asyncio.create_task(appel("POST"))]
        await asyncio.sleep(0)
        http.libere.set()
        resultats = await asyncio.gather(*taches, *autres)
        assert len(http.instants) == 5
        assert all(r == resultats[0] for r in resultats[:10])
    finally:
        http.libere.set()
        current_user.reset(token)


async def test_attente_du_creneau_comptee_depuis_la_reservation(monkeypatch):
    """Le temps passé AVANT la réservation (precheck lent, boucle chargée) ne raccourcit pas l'attente du créneau."""
    monkeypatch.setattr(cache_service, "redis_client", None)
    monkeypatch.setattr(settings, "ENEDIS_RATE_LIMIT", 100)
    monkeypatch.setitem(settings.__dict__, "ENEDIS_FALLBACK_RATE", 100)

    async def precheck_lent(url, call_class="recent"):
        await asyncio.sleep(0.3)

    async def reserve(*args, **kwargs):
        return 0.5  # attente rendue par le script, comptée depuis SON horloge, à l'instant de la réponse

    monkeypatch.setattr(enedis_quota, "precheck", precheck_lent)
    monkeypatch.setattr("src.adapters.enedis.enedis_admission.reserve_slot", reserve)
    http = HttpRetenu()
    http.libere.set()
    debut = time.monotonic()
    await adaptateur(http)._make_request("GET", QUOTIDIEN)
    assert http.instants[0] - debut >= 0.3 + 0.5 - 0.05  # precheck PUIS attente entière, pas 0,5 s au total


async def test_requete_authentifiee_transmet_son_utilisateur_au_plafond(monkeypatch):
    """check_rate_limit pose l'utilisateur de la requête, l'adaptateur le lit : le plafond en vol est celui du compte."""
    monkeypatch.setattr(cache_service, "redis_client", None)
    monkeypatch.setattr(settings, "ENEDIS_RATE_LIMIT", 100)
    monkeypatch.setitem(settings.__dict__, "ENEDIS_FALLBACK_RATE", 100)
    monkeypatch.setitem(settings.__dict__, "ENEDIS_USER_MAX_INFLIGHT", 2)
    http = HttpRetenu()
    adapter = adaptateur(http)

    async def requete(utilisateur, appels):
        # Une tâche par requête, comme le serveur : la variable de contexte posée par check_rate_limit vaut pour
        # les appels Enedis de CETTE requête seulement
        autorise, _ = await router.check_rate_limit(utilisateur, True)
        assert autorise
        return await asyncio.gather(
            *(adapter._make_request("GET", QUOTIDIEN, params={"pointId": f"{utilisateur}-{i}"}) for i in range(appels)),
            return_exceptions=True,
        )

    u1 = asyncio.create_task(requete("u1", 3))
    u2 = asyncio.create_task(requete("u2", 1))
    try:
        await http.entree.wait()
        for _ in range(5):
            await asyncio.sleep(0)  # les appels admis arrivent au HTTP retenu, le troisième de u1 est déjà refusé
        http.libere.set()
        resultats_u1, resultats_u2 = await asyncio.gather(u1, u2)
    finally:
        http.libere.set()
    refus = [r for r in resultats_u1 if isinstance(r, EnedisRateLimited)]
    assert [r.reason for r in refus] == ["user_inflight"]  # le troisième appel de u1 seulement
    assert len(http.instants) == 3  # deux appels de u1 et celui de u2 : le refus n'a pas touché Enedis
    assert not any(isinstance(r, BaseException) for r in resultats_u2)  # u2 n'est pas gêné par u1
    # Le routeur ne journalise plus ce refus (MED-280) : la synthèse horaire doit en garder la trace
    assert (await enedis_quota.snapshot())["mesure_synchrone_auto"]["refused_user_inflight"] == 1


@pytest.mark.parametrize("raison", ["queue_full", "user_inflight"])
async def test_route_conserve_le_contrat_du_refus_horaire(raison, enedis, cache, monkeypatch):
    """Les nouveaux refus ont le même corps et statut que le refus horaire."""
    from src.services.enedis_admission import current_user
    assert current_user.get() is None
    reprise = datetime.now(UTC) + timedelta(minutes=1)
    async def reponse(pdl, start, end, token):
        raise EnedisRateLimited(reprise, reason=raison_courante[0])
    monkeypatch.setattr(enedis, "get_consumption_daily", reponse)
    raison_courante = ["hourly_limit"]
    horaire = await raw_call(router.get_consumption_daily, j(10), j(0), True)
    raison_courante[0] = raison
    nouveau = await raw_call(router.get_consumption_daily, j(10), j(0), True)
    # Horodatage de la réponse exclu : il diffère de quelques microsecondes entre les deux appels
    def corps(reponse):
        brut = reponse.model_dump(mode="json")
        brut.pop("timestamp")
        brut["error"].pop("reason")  # la raison (queue_full, user_inflight, hourly_limit) est la seule différence
        return brut

    assert corps(nouveau) == corps(horaire)
    assert nouveau.error.reason == raison
    assert nouveau.error.code == "ENEDIS_RATE_LIMITED"
    assert datetime.fromisoformat(nouveau.model_dump(mode="json")["error"]["retry_at"]) == reprise
    assert router.enedis_refusal_status(EnedisRateLimited(reprise, reason=raison)) == router.enedis_refusal_status(EnedisRateLimited(reprise))


async def test_fenetre_du_seau_avec_marge_transmise_au_creneau_partage(monkeypatch):
    """Marge contre la gigue d'émission (verify MED-174) : ENEDIS_RATE_LIMIT appels par ENEDIS_RATE_WINDOW secondes.

    Sonde multi-process (3 pods, faux Enedis qui horodate la réception) : avec une fenêtre de 1,0 s, les appels
    partent par groupes de 5 et la gigue d'émission (40 à 130 ms) en fait recevoir 7 à 8 en une seconde ; avec
    1,25 s, jamais plus de 5, même sous charge CPU. La fenêtre doit donc dépasser 1 s par défaut, et c'est elle
    que reçoit le script Lua partagé, pas une seconde en dur.
    """
    from src.config.settings import Settings

    assert Settings.model_fields["ENEDIS_RATE_WINDOW"].default > 1.0
    monkeypatch.setattr(cache_service, "redis_client", None)
    monkeypatch.setitem(settings.__dict__, "ENEDIS_RATE_WINDOW", 1.4)
    recus = []

    async def reserve(max_wait, limit, period):
        recus.append((limit, period))
        return 0.0

    monkeypatch.setattr("src.adapters.enedis.enedis_admission.reserve_slot", reserve)
    http = HttpRetenu()
    http.libere.set()
    adapter = adaptateur(http)
    assert adapter.rate_limiter.time_frame == 1.4
    await adapter._make_request("GET", QUOTIDIEN)
    assert recus == [(settings.ENEDIS_RATE_LIMIT, 1.4)]
