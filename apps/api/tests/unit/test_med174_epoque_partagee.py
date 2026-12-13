"""MED-174 : l'invalidation du cache de réponses vaut pour tous les pods (époque partagée dans Valkey)."""

import asyncio

import pytest

from src.services import response_cache
from src.services.cache import cache_service
from src.services.response_cache import SharedResponseCache


class FauxValkey:
    """Valkey minimal : get, incr, setex (ce que le cache de réponses utilise)."""

    def __init__(self) -> None:
        self.valeurs: dict[str, bytes | int] = {}

    async def get(self, cle):
        valeur = self.valeurs.get(cle)
        return valeur if isinstance(valeur, bytes) else (None if valeur is None else str(valeur).encode())

    async def incr(self, cle):
        self.valeurs[cle] = int(self.valeurs.get(cle, 0)) + 1
        return self.valeurs[cle]

    async def setex(self, cle, _ttl, valeur):
        self.valeurs[cle] = valeur
        return True


class Requete:
    headers = {"accept-encoding": "gzip"}


@pytest.fixture
def valkey(monkeypatch):
    faux = FauxValkey()
    monkeypatch.setattr(cache_service, "redis_client", faux)
    monkeypatch.setattr(response_cache, "EPOCH_SYNC_SECONDS", 0.0)
    return faux


async def servir(cache: SharedResponseCache, texte: str) -> bytes:
    async def calcul() -> str:
        return texte

    reponse = await cache.respond(Requete(), cache.key("a"), calcul)  # type: ignore[arg-type]
    import gzip

    return gzip.decompress(reponse.body)


async def test_un_pod_invalide_les_autres_cessent_de_servir_l_ancienne_reponse(valkey):
    pod_a = SharedResponseCache("test:days", ttl=300, label="A")
    pod_b = SharedResponseCache("test:days", ttl=300, label="B")
    assert await servir(pod_a, "v1") == b"v1"
    assert await servir(pod_b, "v2-ignoree") == b"v1"  # B lit l'entrée écrite par A
    await pod_a.ainvalidate()
    assert await servir(pod_b, "v2") == b"v2"  # B adopte l'époque partagée et recalcule
    assert await servir(pod_a, "v3-ignoree") == b"v2"  # A relit l'entrée recalculée par B


async def test_sans_valkey_l_invalidation_reste_locale(monkeypatch):
    monkeypatch.setattr(cache_service, "redis_client", None)
    cache = SharedResponseCache("test:days", ttl=300, label="A")
    await cache.ainvalidate()
    assert cache._epoch == 1
    assert await servir(cache, "ok") == b"ok"


async def test_relecture_de_l_epoque_au_plus_une_fois_par_seconde(valkey, monkeypatch):
    monkeypatch.setattr(response_cache, "EPOCH_SYNC_SECONDS", 3600.0)
    cache = SharedResponseCache("test:days", ttl=300, label="A")
    # _epoch_checked démarre à 0.0 : sur une machine démarrée depuis moins d'une heure, time.monotonic()
    # reste < 3600 et la 1re relecture serait sautée (MED-216, runner CI neuf). La 1re relecture est due.
    cache._epoch_checked = -response_cache.EPOCH_SYNC_SECONDS
    lectures = []
    lecture_origine = valkey.get

    async def get(cle):
        lectures.append(cle)
        return await lecture_origine(cle)

    valkey.get = get  # type: ignore[method-assign]
    for _ in range(5):
        await servir(cache, "x")
    assert lectures.count("test:days:epoch") == 1
    await asyncio.sleep(0)
