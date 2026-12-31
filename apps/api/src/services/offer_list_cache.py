"""Cache partagé (Valkey) des deux listes publiques de GET /api/energy/offers (MED-74).

Le catalogue entier pèse près de 5 Mo de JSON : il est servi en gzip, compressé une seule fois par calcul.
Défini côté services pour que chaque écriture du catalogue l'invalide sans importer un routeur.

Une offre écrite doit se voir à la lecture suivante, dans tous les process et tous les pods. Deux écarts avec
``SharedResponseCache`` :

- l'époque partagée est relue à chaque appel, et non au plus une fois par seconde ;
- c'est un marqueur aléatoire, pas un compteur : perdu par Valkey (redémarrage, éviction), un compteur repartirait
  à 1 et les process restés sur une époque plus grande serviraient encore l'ancienne liste.

Marqueur illisible (Valkey en panne, pool saturé) : rien ne dit si une liste gardée est à jour. La requête la
recalcule, sans lire ni écrire Valkey ; seules les requêtes simultanées d'un même process partagent ce calcul.

Valkey injoignable pendant une écriture : l'écriture réussit et son process publie le marqueur dès sa prochaine
lecture. D'ici là, les autres peuvent resservir l'ancienne liste, au plus ``ttl`` secondes.
"""

import secrets

from redis.asyncio import Redis

from .cache import cache_service
from .response_cache import SharedResponseCache


CURRENT = "current"
HISTORY = "history"

# Clé d'une liste calculée sans connaître le marqueur partagé : jamais lue ni écrite dans Valkey
LOCAL = "local:"


def _new_marker() -> int:
    return secrets.randbits(63)


class OfferListCache(SharedResponseCache):
    """Le marqueur est lu AVANT la base et publié APRÈS le commit : une liste périmée reste sous un ancien marqueur."""

    def __init__(self, prefix: str, ttl: int, label: str) -> None:
        super().__init__(prefix, ttl, label)
        self._epoch = _new_marker()
        # Écriture que Valkey n'a pas encore reçue : publiée à la prochaine lecture de ce process
        self._unpublished = False

    def invalidate(self) -> None:
        self._adopt(_new_marker())

    async def ainvalidate(self) -> None:
        self.invalidate()
        self._unpublished = True
        client = cache_service.redis_client
        if client is None:
            return
        try:
            await self._publish(client)
        except Exception as e:
            cache_service.warn_valkey("écriture réponse", e, self._epoch_key)

    async def _publish(self, client: Redis) -> None:
        """Marqueur NEUF à chaque envoi : une liste calculée sous l'époque locale peut ignorer l'écriture d'un autre."""
        local, marker = self._epoch, _new_marker()
        previous = await client.set(self._epoch_key, marker, get=True)
        # Époque changée pendant l'envoi : une autre écriture a pu suivre, elle reste à publier
        if self._epoch == local:
            self._adopt(marker)
            self._unpublished = False
        # Listes que plus personne ne lira : 0,4 Mo rendus tout de suite. Un calcul encore en cours ailleurs peut
        # en réécrire une, qui expire seule
        if previous is not None:
            await client.delete(*(f"{self.prefix}:e{int(previous)}:{name}" for name in (CURRENT, HISTORY)))

    async def _current_key(self, key: str) -> str:
        client = cache_service.redis_client
        if client is not None:
            try:
                if self._unpublished:
                    await self._publish(client)
                else:
                    shared = await self._shared_marker(client)
                    # _adopt oublie les calculs en cours : sans changement, une rafale doit continuer à les partager
                    if shared != self._epoch:
                        self._adopt(shared)
            except Exception as e:
                cache_service.warn_valkey("lecture réponse", e, self._epoch_key)
                return LOCAL + self._with_epoch(key)
        return self._with_epoch(key)

    @staticmethod
    async def _read(key: str) -> bytes | None:
        return None if key.startswith(LOCAL) else await SharedResponseCache._read(key)

    async def _write(self, key: str, compressed: bytes) -> bool:
        return False if key.startswith(LOCAL) else await super()._write(key, compressed)

    async def _shared_marker(self, client: Redis) -> int:
        """Marqueur publié ; absent, un NEUF est posé : l'époque locale peut dater d'avant l'écriture d'un autre."""
        value = await client.get(self._epoch_key)
        if value is None:
            marker = _new_marker()
            if await client.set(self._epoch_key, marker, nx=True):
                return marker
            value = await client.get(self._epoch_key)
        # Encore perdu entre les deux appels : marqueur propre à ce process, remplacé à la lecture suivante
        return _new_marker() if value is None else int(value)


def new_offers_cache() -> OfferListCache:
    return OfferListCache("energy_offers:response", ttl=300, label="OFFERS")


offers_cache = new_offers_cache()


async def invalidate_offers_cache() -> None:
    """À appeler juste après le commit de chaque écriture du catalogue."""
    await offers_cache.ainvalidate()
