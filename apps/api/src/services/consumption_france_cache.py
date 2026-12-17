"""Cache partagé (Valkey) de GET /api/consumption-france (MED-240, rafale de 07:00Z).

Les clients < 2.30 appellent la route sans paramètre, tous à la même minute : sans cache, chaque appel
lisait ~48 h de mesures RTE et construisait la réponse transaction ouverte, sur une boucle saturée.
Un seul calcul par minute (fenêtre par défaut arrondie à la minute), servi gzip depuis Valkey.
Défini côté services pour que le service RTE et la synchro client l'invalident sans importer un routeur.
"""

from .response_cache import SharedResponseCache

consumption_cache = SharedResponseCache("consumption_france:response", ttl=120, label="CONSUMPTION_FRANCE")


async def invalidate_consumption_france_cache() -> None:
    """À appeler après chaque écriture de la consommation nationale en base."""
    await consumption_cache.ainvalidate()
