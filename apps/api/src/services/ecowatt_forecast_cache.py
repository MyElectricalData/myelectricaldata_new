"""Cache partagé (Valkey) de GET /api/ecowatt/forecast (MED-240).

Au :00/:30 du matin, les clients < 2.30 demandent tous la même prévision au même instant : un seul calcul
par jour et par horizon, servi gzip depuis Valkey (même mécanique que tempo et zen-flex, MED-164).
Défini côté services pour que le planificateur RTE l'invalide sans importer un routeur.
"""

from .response_cache import SharedResponseCache

forecast_cache = SharedResponseCache("ecowatt:forecast:response", ttl=300, label="ECOWATT")


async def invalidate_forecast_cache() -> None:
    """À appeler après chaque mise à jour des signaux EcoWatt en base."""
    await forecast_cache.ainvalidate()
