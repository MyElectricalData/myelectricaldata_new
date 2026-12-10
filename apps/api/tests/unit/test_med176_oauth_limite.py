"""MED-176, sécurité : limite par utilisateur du callback OAuth.

Le callback fait deux appels Enedis hors borne de file (jeton client + subscribed_services) : sans limite, un
compte qui le rappelle en boucle remplit la file du 5/s et brûle le plafond horaire commun (ENEDIS_HOURLY_LIMIT).
Limite : OAUTH_CALLBACK_HOURLY_LIMIT callbacks par heure et par utilisateur, compteur Valkey atomique (INCR) ;
sans Valkey, ou Valkey en erreur, le callback passe (fail-open, comme le quota journalier).
Commande : cd apps/api && python -m pytest tests/unit/test_med176_oauth_limite.py -q
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src.config import settings
from src.routers import oauth

LIMITE = 3


class FauxValkey:
    """INCR / EXPIRE asynchrones qui rendent la main entre lecture et écriture, comme un vrai aller-retour réseau."""

    def __init__(self, panne: bool = False) -> None:
        self.valeurs: dict[str, int] = {}
        self.ttl: dict[str, int] = {}
        self.panne = panne

    async def incr(self, cle: str) -> int:
        if self.panne:
            raise ConnectionError("Valkey injoignable redis://secret@valkey:6379")
        await asyncio.sleep(0)
        self.valeurs[cle] = self.valeurs.get(cle, 0) + 1
        return self.valeurs[cle]

    async def expire(self, cle: str, secondes: int) -> bool:
        await asyncio.sleep(0)
        self.ttl[cle] = secondes
        return True

    # Ce que ferait une limite en get + setex : utilisés seulement si le code ne passe pas par INCR
    async def get(self, cle: str):
        await asyncio.sleep(0)
        valeur = self.valeurs.get(cle)
        return str(valeur) if valeur is not None else None

    async def setex(self, cle: str, secondes: int, valeur: str) -> bool:
        await asyncio.sleep(0)
        self.valeurs[cle] = int(valeur)
        self.ttl[cle] = secondes
        return True


@pytest.fixture
def callback(monkeypatch):
    """oauth_callback v2 (autorisation_id) d'un utilisateur connecté, Enedis simulé : rend (appel, résolutions)."""
    monkeypatch.setattr(settings, "OAUTH_CALLBACK_HOURLY_LIMIT", LIMITE, raising=False)
    monkeypatch.setattr(oauth, "get_current_user_optional", AsyncMock(return_value=SimpleNamespace(id="u1", email="a@b")))
    resolution = AsyncMock(return_value=[])  # aucun PRM : redirection no_usage_point_for_authorization
    monkeypatch.setattr(oauth, "resolve_autorisation_id", resolution)

    async def appel(user_id: str = "u1") -> str:
        oauth.get_current_user_optional.return_value = SimpleNamespace(id=user_id, email="a@b")
        reponse = await oauth.oauth_callback(
            request=SimpleNamespace(), code=None, state=None, usage_point_id=None, autorisation_id="42", db=AsyncMock()
        )
        return reponse.headers["location"]

    return appel, resolution


async def test_au_dela_de_la_limite_refus_sans_appel_enedis(monkeypatch, callback):
    appel, resolution = callback
    monkeypatch.setattr(oauth.cache_service, "redis_client", FauxValkey())
    for _ in range(LIMITE):
        assert "consent_error=no_usage_point_for_authorization" in await appel()
    assert "consent_error=rate_limited" in await appel()
    assert resolution.await_count == LIMITE  # le refus n'atteint pas Enedis
    assert "consent_error=no_usage_point_for_authorization" in await appel("u2")  # limite par utilisateur


async def test_compteur_atomique_sous_rafale_concurrente(monkeypatch, callback):
    """N+k callbacks simultanés : exactement N passent (un get puis setex en laisserait passer davantage)."""
    appel, resolution = callback
    monkeypatch.setattr(oauth.cache_service, "redis_client", FauxValkey())
    urls = await asyncio.gather(*(appel() for _ in range(LIMITE + 5)))
    assert sum("rate_limited" in url for url in urls) == 5
    assert resolution.await_count == LIMITE


async def test_cle_expire_et_porte_son_heure(monkeypatch, callback):
    appel, _ = callback
    valkey = FauxValkey()
    monkeypatch.setattr(oauth.cache_service, "redis_client", valkey)
    await appel()
    (cle,) = valkey.valeurs
    assert cle.startswith("oauth_callback:u1:")
    assert 0 < valkey.ttl[cle] <= 3600


async def test_sans_valkey_le_callback_passe(monkeypatch, callback):
    appel, resolution = callback
    monkeypatch.setattr(oauth.cache_service, "redis_client", None)
    for _ in range(LIMITE + 2):
        assert "rate_limited" not in await appel()
    assert resolution.await_count == LIMITE + 2


async def test_valkey_en_panne_le_callback_passe_sans_fuite(monkeypatch, callback):
    appel, resolution = callback
    monkeypatch.setattr(oauth.cache_service, "redis_client", FauxValkey(panne=True))
    url = await appel()
    assert "no_usage_point_for_authorization" in url
    assert "secret" not in url and "Valkey" not in url
    assert resolution.await_count == 1


async def test_limite_a_zero_desactivee(monkeypatch, callback):
    appel, resolution = callback
    monkeypatch.setattr(settings, "OAUTH_CALLBACK_HOURLY_LIMIT", 0, raising=False)
    valkey = FauxValkey()
    monkeypatch.setattr(oauth.cache_service, "redis_client", valkey)
    for _ in range(LIMITE + 2):
        assert "rate_limited" not in await appel()
    assert not valkey.valeurs


# Revue Codex rv-bd2ndzkn, trouvaille 4 : seuls les callbacks qui font les 2 appels hors borne consomment la limite


async def test_callbacks_sans_appel_hors_borne_ne_consomment_pas(monkeypatch, callback):
    appel, resolution = callback
    valkey = FauxValkey()
    monkeypatch.setattr(oauth.cache_service, "redis_client", valkey)
    oauth.get_current_user_optional.return_value = SimpleNamespace(id="u1", email="a@b")
    for _ in range(LIMITE + 2):
        # autorisation_id invalide : aucun appel Enedis
        reponse = await oauth.oauth_callback(
            request=SimpleNamespace(), code=None, state=None, usage_point_id=None, autorisation_id="abc", db=AsyncMock()
        )
        assert "rate_limited" not in reponse.headers["location"]
        # ni autorisation ni PRM : rechargement d'une page de retour
        reponse = await oauth.oauth_callback(
            request=SimpleNamespace(), code=None, state=None, usage_point_id=None, autorisation_id=None, db=AsyncMock()
        )
        assert "consent_error=no_usage_point_id" in reponse.headers["location"]
    assert not valkey.valeurs
    assert "no_usage_point_for_authorization" in await appel()  # un consentement v2 valide passe encore
