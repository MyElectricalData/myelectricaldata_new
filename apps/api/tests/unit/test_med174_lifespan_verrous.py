"""MED-174 : le lifespan reste sûr avec plusieurs pods (init_db sous verrou, tâches de fond sur un seul leader).

Contrat posé par ces tests (à respecter à l'implémentation) :

- `src.models.database.init_db()` s'exécute ENTIÈREMENT sous `advisory_lock(settings.DATABASE_URL, INIT_DB_LOCK_KEY)`
  (nom `advisory_lock` importé dans `src.models.database`, constante `INIT_DB_LOCK_KEY` entière du même module) :
  create_all et les trois amorces (rôles, offres, admins) ont lieu sous le verrou, jamais en dehors.
- `src.services.scheduler.start_background_tasks()` rend la LISTE des `asyncio.Task` démarrées (aujourd'hui None) ;
  les six tâches de fond sont donc annulables.
- `src.services.scheduler.run_background_tasks_as_leader(election)` : tant qu'il tourne, il interroge
  `election.try_acquire()` toutes les `settings.LEADER_RETRY_SECONDS` (défaut 5.0) ; devenu leader il appelle
  `start_background_tasks()` UNE fois ; il vérifie `election.still_leader()` à chaque tour ; leader perdu, il annule
  les tâches démarrées et retente l'élection ; annulé (arrêt du pod), il annule les tâches et rend le verrou
  (`election.release()`). Un pod qui n'est pas leader ne démarre aucune tâche de fond.
"""

import asyncio
from contextlib import asynccontextmanager

import pytest

from src.config import settings

TOUR = 0.05


class FausseElection:
    """Élection pilotée par le test : `leader` dit ce que répond le verrou."""

    def __init__(self, leader=False):
        self.leader = leader
        self.is_leader = False
        self.liberee = False

    async def try_acquire(self):
        self.is_leader = self.leader
        return self.leader

    async def still_leader(self):
        self.is_leader = self.leader
        return self.leader

    async def release(self):
        self.is_leader = False
        self.liberee = True


async def attendre(condition, delai=2.0):
    fin = asyncio.get_running_loop().time() + delai
    while not condition():
        assert asyncio.get_running_loop().time() < fin, "condition jamais atteinte"
        await asyncio.sleep(TOUR / 5)


@pytest.fixture
def usine(monkeypatch):
    """Remplace start_background_tasks par un compteur de tâches factices annulables."""
    from src.services import scheduler

    etat = {"demarrages": 0, "taches": []}

    def faux():
        etat["demarrages"] += 1
        taches = [asyncio.create_task(asyncio.sleep(3600)) for _ in range(2)]
        etat["taches"].extend(taches)
        return taches

    monkeypatch.setattr(scheduler, "start_background_tasks", faux)
    monkeypatch.setitem(settings.__dict__, "LEADER_RETRY_SECONDS", TOUR)
    yield etat
    for tache in etat["taches"]:
        tache.cancel()


async def test_pod_non_leader_ne_demarre_rien(usine):
    """Un pod sans verrou ne lance aucune tâche de fond."""
    from src.services.scheduler import run_background_tasks_as_leader

    election = FausseElection(leader=False)
    boucle = asyncio.create_task(run_background_tasks_as_leader(election))
    await asyncio.sleep(TOUR * 6)
    assert usine["demarrages"] == 0
    boucle.cancel()
    await asyncio.gather(boucle, return_exceptions=True)


async def test_pod_leader_demarre_une_fois_puis_rend_le_verrou(usine):
    """Le leader démarre les tâches une seule fois et les annule avec le verrou à l'arrêt."""
    from src.services.scheduler import run_background_tasks_as_leader

    election = FausseElection(leader=True)
    boucle = asyncio.create_task(run_background_tasks_as_leader(election))
    await attendre(lambda: usine["demarrages"] == 1)
    await asyncio.sleep(TOUR * 6)
    assert usine["demarrages"] == 1
    boucle.cancel()
    await asyncio.gather(boucle, return_exceptions=True)
    assert all(tache.cancelled() for tache in usine["taches"])
    assert election.liberee


async def test_reprise_de_la_main_et_perte_du_verrou(usine):
    """Un pod devient leader quand l'autre disparaît, et arrête ses tâches s'il perd le verrou."""
    from src.services.scheduler import run_background_tasks_as_leader

    election = FausseElection(leader=False)
    boucle = asyncio.create_task(run_background_tasks_as_leader(election))
    await asyncio.sleep(TOUR * 4)
    assert usine["demarrages"] == 0
    election.leader = True
    await attendre(lambda: usine["demarrages"] == 1)
    election.leader = False
    await attendre(lambda: all(tache.cancelled() for tache in usine["taches"]))
    election.leader = True
    await attendre(lambda: usine["demarrages"] == 2)
    boucle.cancel()
    await asyncio.gather(boucle, return_exceptions=True)


async def test_init_db_entierement_sous_verrou(monkeypatch):
    """create_all et les amorces d'init_db s'exécutent tant que le verrou est tenu, une fois par appel."""
    from src.models import database

    etat = {"tenu": False, "entrees": [], "hors_verrou": []}

    @asynccontextmanager
    async def faux_verrou(url, cle):
        etat["entrees"].append((url, cle))
        etat["tenu"] = True
        try:
            yield
        finally:
            etat["tenu"] = False

    class Connexion:
        async def run_sync(self, fn, *args, **kwargs):
            if not etat["tenu"]:
                etat["hors_verrou"].append("create_all")

    class Moteur:
        @asynccontextmanager
        async def begin(self):
            yield Connexion()

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    def amorce(nom):
        async def fonction(*args, **kwargs):
            if not etat["tenu"]:
                etat["hors_verrou"].append(nom)

        return fonction

    from src.models import seed

    monkeypatch.setattr(database, "advisory_lock", faux_verrou, raising=False)
    monkeypatch.setattr(database, "engine", Moteur())
    monkeypatch.setattr(database, "async_session_maker", lambda: Session())
    monkeypatch.setattr(seed, "init_default_roles_and_permissions", amorce("roles"))
    monkeypatch.setattr(seed, "init_default_energy_offers", amorce("offres"))
    monkeypatch.setattr(seed, "sync_admin_users", amorce("admins"))
    monkeypatch.setattr(settings, "CLIENT_MODE", False)

    await database.init_db()
    await database.init_db()

    assert etat["hors_verrou"] == []
    assert len(etat["entrees"]) == 2
    assert {cle for _, cle in etat["entrees"]} == {database.INIT_DB_LOCK_KEY}
    assert all(url == settings.DATABASE_URL for url, _ in etat["entrees"])
