"""Cache partagé (Valkey) des deux listes publiques de GET /api/energy/offers (MED-74).

Le catalogue entier pèse près de 5 Mo de JSON : il est servi en gzip, compressé une seule fois par calcul.
Défini côté services pour que chaque écriture du catalogue l'invalide sans importer un routeur.

Une offre écrite doit se voir à la lecture suivante, dans tous les process et tous les pods. Deux écarts avec
``SharedResponseCache`` :

- l'époque partagée est relue à chaque appel, et non au plus une fois par seconde ;
- c'est un marqueur aléatoire, pas un compteur : perdu par Valkey (redémarrage, éviction), un compteur repartirait
  à 1 et les process restés sur une époque plus grande serviraient encore l'ancienne liste.

Valkey injoignable pendant une écriture : l'écriture réussit, l'ancienne liste peut resservir au plus ``ttl`` secondes.
"""

import secrets

from redis.asyncio import Redis

from .cache import cache_service
from .response_cache import SharedResponseCache


def _new_marker() -> int:
    return secrets.randbits(63)


class OfferListCache(SharedResponseCache):
    """Le marqueur est lu AVANT la base et publié APRÈS le commit : une liste périmée reste sous un ancien marqueur."""

    def __init__(self, prefix: str, ttl: int, label: str) -> None:
        super().__init__(prefix, ttl, label)
        self._epoch = _new_marker()
        # Dernier marqueur vu dans Valkey. Différent de l'époque locale seulement après une écriture que Valkey
        # n'a pas reçue : ce process garde alors son époque, il ne revient pas à l'ancienne liste.
        self._seen: int | None = None

    def invalidate(self) -> None:
        self._adopt(_new_marker())

    async def ainvalidate(self) -> None:
        self.invalidate()
        # Retenu ici : une lecture simultanée peut remettre l'ancienne époque pendant l'envoi
        marker = self._epoch
        client = cache_service.redis_client
        if client is None:
            return
        try:
            await client.set(self._epoch_key, marker)
        except Exception as e:
            cache_service.warn_valkey("écriture réponse", e, self._epoch_key)
            return
        self._follow(marker)

    async def _current_key(self, key: str) -> str:
        client = cache_service.redis_client
        if client is not None:
            try:
                shared = await self._shared_marker(client)
                if shared != self._seen:
                    self._follow(shared)
            except Exception as e:
                cache_service.warn_valkey("lecture réponse", e, self._epoch_key)
        return self._with_epoch(key)

    async def _shared_marker(self, client: Redis) -> int:
        """Marqueur publié ; absent, un NEUF est posé : l'époque locale peut dater d'avant une écriture manquée."""
        value = await client.get(self._epoch_key)
        if value is None:
            marker = _new_marker()
            if await client.set(self._epoch_key, marker, nx=True):
                return marker
            value = await client.get(self._epoch_key)
        # Encore perdu entre les deux appels : marqueur propre à ce process, corrigé à la lecture suivante
        return _new_marker() if value is None else int(value)

    def _follow(self, marker: int) -> None:
        self._seen = marker
        # _adopt oublie les calculs en cours : seulement si l'époque change, sinon une rafale ne les partage plus
        if marker != self._epoch:
            self._adopt(marker)


def new_offers_cache() -> OfferListCache:
    return OfferListCache("energy_offers:response", ttl=300, label="OFFERS")


offers_cache = new_offers_cache()


async def invalidate_offers_cache() -> None:
    """À appeler juste après le commit de chaque écriture du catalogue."""
    await offers_cache.ainvalidate()
