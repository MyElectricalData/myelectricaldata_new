# ruff: noqa: F811
# (fixture importée puis reçue en argument : le motif pytest habituel)
"""MED-174 : admission globale atomique, attente bornée et partage des appels identiques.

Le faux de reprise suppose que le module envoie son script Lua par la seule méthode eval.

Contrat du script Lua (Claude, relecture phase test) : `eval` rend UN entier, l'attente en millisecondes avant
l'admission (0 = tout de suite) ; un entier NÉGATIF = refus (file pleine), sa valeur absolue est l'attente estimée,
et aucun créneau n'est réservé. `max_wait=0.0` est une vraie valeur (refus dès qu'il faut attendre) : tester
`is None`, jamais la véracité.
"""

import asyncio
import contextvars
import json
import logging
import sys
import time
from datetime import UTC, datetime

import pytest
import redis.asyncio as redis
from redis.exceptions import ConnectionError, TimeoutError

from src.config import settings
from src.services.cache import cache_service
from src.services.enedis_quota import EnedisRateLimited
from tests.unit.valkey_reel import valkey_url  # noqa: F401

# Fenêtre des tests mesurés (asyncio.sleep, plusieurs processus) : 0,5 s et non 1 s, car un réveil en retard sous
# charge rapproche deux instants (mesuré : 0,9 s cassait sous 8 boucles CPU). Ces tests prouvent le débit moyen
# (DUREE_MIN) et l'absence de rafale ; la borne exacte d'une seconde est prouvée sans dormir par
# test_creneaux_reserves_a_une_seconde_pres, sur les créneaux rendus par le script Lua lui-même.
FENETRE = 0.5
DUREE_MIN = 6.9
REFUS_MAX = 0.2
TOLERANCE_ALLER_RETOUR_MS = 50


def verifier_fenetres(instants, limite):
    instants = sorted(instants)
    assert all(sum(0 <= autre - instant < FENETRE for autre in instants) <= limite for instant in instants)


async def admission():
    from src.services.enedis_admission import slot
    async with slot(None, max_wait=20):
        return time.monotonic()


async def test_quatre_connexions_partagent_le_seau(valkey_url, monkeypatch):
    """Quatre connexions distinctes respectent ensemble cinq admissions par seconde."""
    clients = [redis.from_url(valkey_url) for _ in range(4)]
    selection = contextvars.ContextVar("client")
    class Aiguillage:
        async def eval(self, *args, **kwargs):
            return await selection.get().eval(*args, **kwargs)
    monkeypatch.setattr(cache_service, "redis_client", Aiguillage())
    async def appel(i):
        selection.set(clients[i % 4])
        return await admission()
    debut = time.monotonic()
    try:
        instants = await asyncio.gather(*(appel(i) for i in range(40)))
        assert len(instants) == 40
        verifier_fenetres(instants, 5)
        assert max(instants) - debut >= DUREE_MIN
    finally:
        await asyncio.gather(*(client.aclose() for client in clients))


async def test_trois_processus_partagent_le_seau(valkey_url):
    """Trois interpréteurs distincts partagent les mêmes quarante créneaux."""
    script = '''import asyncio, json, sys, time
import redis.asyncio as redis
from src.services.cache import cache_service
from src.services.enedis_admission import slot
async def main():
    cache_service.redis_client = redis.from_url(sys.argv[1])
    async def appel():
        async with slot(None, max_wait=20):
            return time.monotonic()
    print(json.dumps(await asyncio.gather(*(appel() for _ in range(int(sys.argv[2]))))))
    await cache_service.redis_client.aclose()
asyncio.run(main())'''
    debut = time.monotonic()
    processus = [await asyncio.create_subprocess_exec(sys.executable, "-c", script, valkey_url, str(n), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE) for n in (14, 13, 13)]
    sorties = await asyncio.gather(*(p.communicate() for p in processus))
    assert all(p.returncode == 0 for p in processus), sorties
    instants = [t for sortie, _ in sorties for t in json.loads(sortie)]
    assert len(instants) == 40
    verifier_fenetres(instants, 5)
    assert max(instants) - debut >= DUREE_MIN


async def test_creneaux_reserves_a_une_seconde_pres(valkey_url):
    """Sans dormir : le script Lua espace d'une seconde le créneau n et le créneau n+5 (horloge de Valkey)."""
    from src.services.enedis_admission import ADMISSION_LUA, KEY

    client = redis.from_url(valkey_url)
    await client.flushdb()
    try:
        creneaux = []
        for _ in range(21):
            secondes, microsecondes = await client.time()
            avant = int(secondes) * 1000 + int(microsecondes) // 1000
            attente = int(await client.eval(ADMISSION_LUA, 1, KEY, 5, 1000, 60_000))
            assert attente >= 0  # budget de 60 s : jamais de refus ici
            creneaux.append(avant + attente)  # <= créneau réel, de l'aller-retour TIME puis eval au plus
        # tolérance = l'aller-retour local, pas la gigue d'un réveil : la borne est celle de la seconde
        assert all(creneaux[i + 5] - creneaux[i] >= 1000 - TOLERANCE_ALLER_RETOUR_MS for i in range(len(creneaux) - 5))
        assert creneaux[-1] - creneaux[0] >= 4000 - TOLERANCE_ALLER_RETOUR_MS  # 21 appels : 4 secondes pleines au moins
    finally:
        await client.aclose()


def test_repli_par_defaut_tient_deux_pods_sous_le_plafond():
    """Le repli est par processus (pas de partage sans Valkey) : le défaut est réglé pour replicaCount = 2."""
    from src.config.settings import Settings

    repli = Settings.model_fields["ENEDIS_FALLBACK_RATE"].default
    plafond = Settings.model_fields["ENEDIS_RATE_LIMIT"].default
    assert 2 * repli <= plafond


@pytest.mark.parametrize("panne", ["absent", "connexion", "delai"])
async def test_repli_local_borne_et_journalise(panne, monkeypatch, caplog):
    """Sans Valkey, six admissions restent limitées à deux par seconde."""
    class Panne:
        async def eval(self, *args, **kwargs):
            raise (ConnectionError if panne == "connexion" else TimeoutError)("indisponible")
    monkeypatch.setattr(cache_service, "redis_client", None if panne == "absent" else Panne())
    monkeypatch.setitem(settings.__dict__, "ENEDIS_FALLBACK_RATE", 2)
    debut = time.monotonic()
    with caplog.at_level(logging.WARNING):
        instants = await asyncio.gather(*(admission() for _ in range(6)))
    verifier_fenetres(instants, 2)
    assert max(instants) - debut >= 1.9
    assert "Valkey indisponible" in caplog.text


async def test_reprise_valkey_apres_deux_echecs(monkeypatch):
    """Chaque admission réessaie Valkey après une panne transitoire."""
    class Reprise:
        appels = 0
        async def eval(self, *args, **kwargs):
            self.appels += 1
            if self.appels <= 2:
                raise ConnectionError("panne")
            return 0
    faux = Reprise()
    monkeypatch.setattr(cache_service, "redis_client", faux)
    for _ in range(3):
        await admission()
    assert faux.appels >= 3


async def test_file_bornee_sans_reservation_sur_refus(valkey_url, monkeypatch):
    """Les refus immédiats ne repoussent pas les admissions ultérieures."""
    from src.services.enedis_admission import slot
    client = redis.from_url(valkey_url)
    await client.flushdb()
    monkeypatch.setattr(cache_service, "redis_client", client)
    async def appel():
        debut = time.monotonic()
        try:
            async with slot(None, max_wait=0.5):
                return ("ok", time.monotonic() - debut, None)
        except EnedisRateLimited as exc:
            return ("refus", time.monotonic() - debut, exc)
    try:
        resultats = await asyncio.gather(*(appel() for _ in range(10)))
        admis = [r for r in resultats if r[0] == "ok"]
        refuses = [r for r in resultats if r[0] == "refus"]
        assert 5 <= len(admis) <= 6 and refuses
        for _, duree, exc in refuses:
            assert duree < REFUS_MAX and exc.reason == "queue_full"
            assert exc.retry_at.tzinfo is not None and exc.retry_at.utcoffset().total_seconds() == 0
            assert exc.retry_at > datetime.now(UTC)
        debut = time.monotonic()
        suivants = await asyncio.gather(*(admission() for _ in range(10)))
        assert max(suivants) - debut < 3.0
        verifier_fenetres(suivants, 5)
    finally:
        await client.aclose()


async def test_plafond_utilisateur_et_liberation(monkeypatch):
    """Le plafond isole les utilisateurs et libère les places même après erreur ou annulation."""
    from src.services.enedis_admission import slot
    monkeypatch.setitem(settings.__dict__, "ENEDIS_USER_MAX_INFLIGHT", 3)
    monkeypatch.setitem(settings.__dict__, "ENEDIS_FALLBACK_RATE", 100)
    monkeypatch.setattr(settings, "ENEDIS_RATE_LIMIT", 100)
    monkeypatch.setattr(cache_service, "redis_client", None)
    ferme = asyncio.Event()
    entre = asyncio.Queue()
    async def occupe(user):
        try:
            async with slot(user, max_wait=5):
                await entre.put(user)
                await ferme.wait()
        except EnedisRateLimited as exc:
            return exc.reason
    taches = [asyncio.create_task(occupe("u1")) for _ in range(6)]
    try:
        for _ in range(3):
            assert await asyncio.wait_for(entre.get(), 1) == "u1"
        await asyncio.sleep(0)
        terminees = [t.result() for t in taches if t.done()]
        assert terminees == ["user_inflight"] * 3
        async with slot("u2", max_wait=5):
            pass
        actifs = [t for t in taches if not t.done()]
        actifs[0].cancel()
        await asyncio.gather(actifs[0], return_exceptions=True)
        with pytest.raises(ValueError):
            async with slot("u1", max_wait=5):
                raise ValueError("test")
        async with slot("u1", max_wait=5):
            pass
    finally:
        ferme.set()
        await asyncio.gather(*taches, return_exceptions=True)
    async with slot("u1", max_wait=5), slot("u1", max_wait=5), slot("u1", max_wait=5):
        pass


async def test_coalescence_resultats_cles_et_duree_de_vie():
    """Les appels simultanés partagent leur résultat sans créer de cache durable."""
    from src.services.enedis_admission import coalesce
    arrive = asyncio.Event()
    libere = asyncio.Event()
    appels = []
    async def operation():
        appels.append(1)
        arrive.set()
        await libere.wait()
        return object()
    taches = [asyncio.create_task(coalesce("a", operation)) for _ in range(10)]
    await arrive.wait()
    autre = asyncio.create_task(coalesce("b", operation))
    await asyncio.sleep(0)
    libere.set()
    resultats = await asyncio.gather(*taches)
    assert all(r is resultats[0] for r in resultats)
    assert await autre is not resultats[0]
    assert len(appels) == 2
    assert await coalesce("a", operation) is not resultats[0]
    assert len(appels) == 3


async def test_coalescence_arrivant_pendant_l_annulation_du_dernier_demandeur():
    """Un nouvel arrivant ne rejoint pas un appel que le départ du dernier demandeur vient d'annuler."""
    from src.services.enedis_admission import coalesce

    debut = asyncio.Event()

    async def lente():
        debut.set()
        await asyncio.sleep(30)
        return "lente"

    async def neuve():
        return "neuve"

    premier = asyncio.create_task(coalesce("cle", lente))
    await debut.wait()
    premier.cancel()
    # Le demandeur annulé annule l'appel commun ; l'entrée n'est oubliée qu'au callback de fin, un tour plus tard
    await asyncio.sleep(0)
    assert await asyncio.wait_for(coalesce("cle", neuve), 1) == "neuve"
    await asyncio.gather(premier, return_exceptions=True)


async def test_coalescence_erreur_et_annulation():
    """Une exception est partagée puis effacée, une annulation n'arrête pas l'appel commun."""
    from src.services.enedis_admission import coalesce
    debut, fin = asyncio.Event(), asyncio.Event()
    erreur = ValueError("panne")
    async def echoue():
        debut.set()
        await fin.wait()
        raise erreur
    taches = [asyncio.create_task(coalesce("cle", echoue)) for _ in range(3)]
    await debut.wait()
    await asyncio.sleep(0)
    taches[0].cancel()
    fin.set()
    resultats = await asyncio.gather(*taches, return_exceptions=True)
    assert isinstance(resultats[0], asyncio.CancelledError)
    assert resultats[1] is erreur and resultats[2] is erreur
    async def reussit():
        return 42
    assert await coalesce("cle", reussit) == 42
