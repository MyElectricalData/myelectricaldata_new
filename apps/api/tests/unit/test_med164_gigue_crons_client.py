"""MED-164 : gigue des crons du scheduler client.

Tous les clients auto-hébergés appellent la passerelle à la même seconde (heure pile, quarts d'heure,
9 h et 21 h) : 811 appels en une minute à 21:00 le 04/12. Chaque cron qui appelle la passerelle porte
une gigue (APScheduler 3.11 : retard tiré uniformément entre 0 et `jitter` secondes, jamais en avance),
assez large pour étaler la rafale et assez courte pour rester sous la période du cron le plus
fréquent (zen-flex, 15 min).
"""

from datetime import datetime

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from src.config import settings
from src.scheduler import SyncScheduler

# Crons qui appellent la passerelle (les jobs « startup » sont des DateTrigger : hors sujet ici)
CRONS_PASSERELLE = {
    "sync_all_morning",
    "sync_all_daytime",
    "sync_tempo",
    "sync_zen_flex",
    "sync_ejp",
    "sync_ecowatt_daily",
    "sync_ecowatt_friday",
    "sync_ecowatt_fallback",
    "sync_consumption_france",
    "sync_generation_forecast",
}
# Crons locaux (broker MQTT local seulement, jamais la passerelle) : à l'heure exacte, sans gigue.
# export_tempo_boundaries (MED-195) : bornes de la journée Tempo, 6 h et 22 h Paris.
CRONS_LOCAUX = {"export_tempo_boundaries"}
GIGUE_MIN = 60  # secondes : en dessous, la rafale reste une rafale
GIGUE_MAX = 600  # secondes : fenêtre de 10 min, sous les 15 min de zen-flex


@pytest.fixture
async def jobs(monkeypatch):
    """Jobs déclarés par SyncScheduler.start(), sans démarrer APScheduler (aucun job ne tourne)."""
    monkeypatch.setattr(settings, "SERVER_MODE", False)  # CLIENT_MODE = not SERVER_MODE
    monkeypatch.setattr(AsyncIOScheduler, "start", lambda self, *args, **kwargs: None)
    planificateur = SyncScheduler()
    planificateur.start()
    return {job.id: job for job in planificateur._scheduler.get_jobs()}


async def test_les_crons_de_la_passerelle_sont_tous_declares(jobs):
    """Garde contre un test vide : les 9 crons attendus existent et portent un CronTrigger."""
    assert CRONS_PASSERELLE <= set(jobs)
    assert all(isinstance(jobs[id_].trigger, CronTrigger) for id_ in CRONS_PASSERELLE)


async def test_chaque_cron_de_la_passerelle_porte_une_gigue(jobs):
    sans_gigue = [id_ for id_ in CRONS_PASSERELLE if not jobs[id_].trigger.jitter]
    assert not sans_gigue, f"Crons sans gigue : {sans_gigue}"


async def test_toute_gigue_reste_dans_la_fourchette(jobs):
    """Aussi pour un cron ajouté plus tard : tout CronTrigger du scheduler est borné, hors crons locaux."""
    hors = {
        id_: job.trigger.jitter
        for id_, job in jobs.items()
        if isinstance(job.trigger, CronTrigger)
        and id_ not in CRONS_LOCAUX
        and not GIGUE_MIN <= (job.trigger.jitter or 0) <= GIGUE_MAX
    }
    assert not hors, f"Gigue hors de [{GIGUE_MIN}, {GIGUE_MAX}] s : {hors}"


async def test_les_exports_locaux_restent_a_l_heure(jobs):
    """run_scheduled_exports ne parle pas à la passerelle : son échéance minute par minute ne bouge pas."""
    assert not getattr(jobs["run_scheduled_exports"].trigger, "jitter", None)
    assert CRONS_LOCAUX <= set(jobs)
    assert not any(jobs[id_].trigger.jitter for id_ in CRONS_LOCAUX)


async def test_la_gigue_etale_reellement_les_declenchements(jobs):
    """Au point de consommation : les échéances calculées par le trigger sont dispersées, retardées de 0 à GIGUE_MAX secondes après l'heure pile."""
    for id_ in ("sync_generation_forecast", "sync_zen_flex"):
        trigger = jobs[id_].trigger
        # 21:00 dans le fuseau du trigger (TZ du conteneur) : le test ne dépend pas du fuseau de la machine
        maintenant = datetime(2026, 12, 5, 20, 55, tzinfo=trigger.timezone)
        pile = datetime(2026, 12, 5, 21, 0, tzinfo=trigger.timezone)
        echeances = [trigger.get_next_fire_time(None, maintenant) for _ in range(300)]
        ecarts = [(echeance - pile).total_seconds() for echeance in echeances]
        # 300 tirages uniformes sur [0, jitter] couvrent au moins 80 % de la gigue minimale
        assert max(ecarts) - min(ecarts) >= GIGUE_MIN * 0.8, f"{id_} : échéances non dispersées ({min(ecarts)}..{max(ecarts)} s)"
        # retard seulement : jamais avant l'heure pile, jamais au-delà de la gigue maximale
        assert all(0 <= ecart <= GIGUE_MAX for ecart in ecarts), f"{id_} : échéance hors de [0, {GIGUE_MAX}] s"
