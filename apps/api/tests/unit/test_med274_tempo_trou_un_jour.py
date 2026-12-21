"""MED-274, le filtre historique ignore les trous Tempo d'un ou deux jours.
Le dimanche 17 août 2025 reste ainsi absent du cache malgré les mises à jour.
Chaque jour manquant doit être redemandé une fois par jour civil à Paris et signalé si RTE l'omet.
Une erreur réseau doit permettre une nouvelle tentative le même jour.
"""

import logging
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import TempoColor, TempoDay
from src.models.base import Base
from src.services import rte

PARIS = ZoneInfo("Europe/Paris")
UN_JOUR = timedelta(days=1)
DIMANCHE = date(2025, 8, 17)
LOGGER = "src.services.rte"


def minuit(jour: date) -> datetime:
    return datetime.combine(jour, time.min, tzinfo=PARIS)


def couvre(fenetre: tuple[datetime, datetime], jour: date) -> bool:
    debut, fin = fenetre
    return debut <= minuit(jour) < fin


@pytest.fixture
def horloge(monkeypatch):
    class Horloge(datetime):
        instant = datetime(2026, 12, 21, 12, tzinfo=PARIS)

        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return cls.instant.astimezone().replace(tzinfo=None)
            return cls.instant.astimezone(tz)

    monkeypatch.setattr(rte, "datetime", Horloge)
    return Horloge


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def peupler(db, horloge, exclus=(), fin=None):
    aujourd_hui = horloge.now(PARIS).date()
    debut = minuit(rte.TEMPO_HISTORY_START)
    borne = minuit(fin or aujourd_hui)
    while debut < borne:
        if debut.date() not in exclus:
            db.add(TempoDay(id=debut.date().isoformat(), date=debut, color=TempoColor.BLUE))
        debut += UN_JOUR
    await db.commit()


class FauxRTE:
    def __init__(self):
        self.appels = []
        self.connus = set()
        self.echec_sur = None
        self.refus_sur = None

    async def fetch_tempo_calendar(self, start_date, end_date):
        fenetre = (start_date, end_date)
        self.appels.append(fenetre)
        if self.echec_sur is not None and couvre(fenetre, self.echec_sur):
            self.echec_sur = None
            raise httpx.ConnectError("RTE injoignable")
        if self.refus_sur is not None and couvre(fenetre, self.refus_sur):
            requete = httpx.Request("GET", "https://rte.invalid/tempo")
            raise httpx.HTTPStatusError("400", request=requete, response=httpx.Response(400, request=requete))
        return [
            {
                "start_date": minuit(jour).isoformat(),
                "end_date": minuit(jour + UN_JOUR).isoformat(),
                "value": "BLUE",
                "updated_date": minuit(jour - UN_JOUR).replace(hour=10, minute=20).isoformat(),
            }
            for jour in sorted(self.connus)
            if couvre(fenetre, jour)
        ]

    def nombre_appels_couvrant(self, jour):
        return sum(couvre(fenetre, jour) for fenetre in self.appels)


@pytest.fixture
def faux():
    return FauxRTE()


@pytest.fixture
def svc(monkeypatch, faux):
    service = rte.RTEService()
    monkeypatch.setattr(service, "fetch_tempo_calendar", faux.fetch_tempo_calendar)
    return service


async def verifier_jours_bleus(db, jours):
    await db.commit()
    for jour in jours:
        ligne = await db.get(TempoDay, jour.isoformat())
        assert ligne is not None, jour
        assert ligne.color == TempoColor.BLUE


@pytest.mark.parametrize(
    "jours",
    [(DIMANCHE,), (DIMANCHE, DIMANCHE + UN_JOUR), (date(2024, 1, 10),)],
    ids=["ete-un-jour", "ete-deux-jours", "hiver-un-jour"],
)
async def test_rejoue_le_petit_trou(db, horloge, svc, faux, jours):
    await peupler(db, horloge, exclus=jours)
    faux.connus.update(jours)

    await svc.update_tempo_cache(db)

    assert (minuit(jours[0] - UN_JOUR), minuit(jours[-1] + 2 * UN_JOUR)) in faux.appels
    await verifier_jours_bleus(db, jours)


async def test_limite_la_relance_par_jour_civil(db, horloge, svc, faux):
    await peupler(db, horloge, exclus={DIMANCHE}, fin=date(2026, 12, 22))

    await svc.update_tempo_cache(db)
    await svc.update_tempo_cache(db)
    assert faux.nombre_appels_couvrant(DIMANCHE) == 1

    horloge.instant += UN_JOUR
    await svc.update_tempo_cache(db)
    assert faux.nombre_appels_couvrant(DIMANCHE) == 2


def avertissements_du_dimanche(caplog):
    return [
        record.getMessage() for record in caplog.records
        if record.name == LOGGER and record.levelno == logging.WARNING and DIMANCHE.isoformat() in record.getMessage()
    ]


async def test_signale_le_jour_non_renvoye(db, horloge, svc, faux, caplog):
    await peupler(db, horloge, exclus={DIMANCHE})
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        await svc.update_tempo_cache(db)

    assert avertissements_du_dimanche(caplog)


async def test_aucun_avertissement_pour_le_jour_connu(db, horloge, svc, faux, caplog):
    await peupler(db, horloge, exclus={DIMANCHE})
    faux.connus.add(DIMANCHE)
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        await svc.update_tempo_cache(db)

    assert not avertissements_du_dimanche(caplog)


async def test_relance_apres_une_erreur_reseau(db, horloge, svc, faux):
    await peupler(db, horloge, exclus={DIMANCHE})
    faux.connus.add(DIMANCHE)
    faux.echec_sur = DIMANCHE

    await svc.update_tempo_cache(db)
    await svc.update_tempo_cache(db)

    assert faux.nombre_appels_couvrant(DIMANCHE) == 2
    await verifier_jours_bleus(db, [DIMANCHE])


async def test_exclut_aujourdhui_du_rejeu_historique(db, horloge, svc, faux):
    await peupler(db, horloge)
    aujourd_hui = minuit(horloge.now(PARIS).date())

    await svc.update_tempo_cache(db)

    assert faux.appels == [(aujourd_hui - UN_JOUR, aujourd_hui + 2 * UN_JOUR)]


async def test_rejoue_le_trou_de_dix_jours(db, horloge, svc, faux):
    jours = [date(2025, 3, jour) for jour in range(1, 11)]
    await peupler(db, horloge, exclus=jours)
    faux.connus.update(jours)

    await svc.update_tempo_cache(db)

    assert faux.appels.count((minuit(date(2025, 2, 28)), minuit(date(2025, 3, 12)))) == 1
    await verifier_jours_bleus(db, jours)


# Revue MED-274 (Codex rv-dgjyzknc et risque « fenêtre d'un jour »)


async def test_controle_tout_l_historique_depuis_le_premier_jour(db, horloge, svc, faux):
    """Une fenêtre glissante de 10 ans ne voyait plus le 01/01/2016 au 21/12/2026."""
    jour = date(2016, 1, 1)
    await peupler(db, horloge, exclus={jour})
    faux.connus.add(jour)

    await svc.update_tempo_cache(db)

    assert (minuit(jour - UN_JOUR), minuit(jour + 2 * UN_JOUR)) in faux.appels
    await verifier_jours_bleus(db, [jour])


async def test_la_veille_n_est_demandee_qu_une_fois_par_passage(db, horloge, svc, faux):
    """J-1 est déjà couvert par l'étape « J-1..J+1 » : le rejeu historique ne le redemande pas."""
    veille = horloge.now(PARIS).date() - UN_JOUR
    await peupler(db, horloge, exclus={veille})

    await svc.update_tempo_cache(db)

    assert faux.nombre_appels_couvrant(veille) == 1


async def test_relance_apres_un_commit_rate(db, horloge, svc, faux, monkeypatch):
    """RTE a renvoyé le jour mais l'écriture a échoué : le jour reste retentable le jour même."""
    await peupler(db, horloge, exclus={DIMANCHE})
    faux.connus.add(DIMANCHE)
    vrai_commit = db.commit
    echecs = {"restant": 1}

    async def commit_fragile():
        if echecs["restant"]:
            echecs["restant"] -= 1
            await db.rollback()
            raise RuntimeError("base indisponible")
        await vrai_commit()

    monkeypatch.setattr(db, "commit", commit_fragile)

    await svc.update_tempo_cache(db)
    await svc.update_tempo_cache(db)

    assert faux.nombre_appels_couvrant(DIMANCHE) == 2
    await verifier_jours_bleus(db, [DIMANCHE])


async def test_un_refus_http_de_rte_ne_relance_pas_toutes_les_dix_minutes(db, horloge, svc, faux):
    """RTE répond 400 (fenêtre d'un jour refusée, par exemple) : une demande par jour au plus."""
    await peupler(db, horloge, exclus={DIMANCHE})
    faux.refus_sur = DIMANCHE

    await svc.update_tempo_cache(db)
    await svc.update_tempo_cache(db)
    assert faux.nombre_appels_couvrant(DIMANCHE) == 1

    horloge.instant += UN_JOUR
    await svc.update_tempo_cache(db)
    assert faux.nombre_appels_couvrant(DIMANCHE) == 2


# Fenêtre élargie (ordre de la pilote MED-135) : jamais une demande d'un seul jour à RTE


async def test_un_trou_d_un_jour_demande_au_moins_trois_jours_a_rte(db, horloge, svc, faux):
    """Veille du jour manquant au surlendemain : même largeur que l'étape J-1..J+1 déjà éprouvée en prod."""
    await peupler(db, horloge, exclus={DIMANCHE})
    faux.connus.add(DIMANCHE)

    await svc.update_tempo_cache(db)

    historiques = faux.appels[1:]
    assert historiques == [(minuit(DIMANCHE - UN_JOUR), minuit(DIMANCHE + 2 * UN_JOUR))]
    assert all((fin - debut).days >= 3 for debut, fin in historiques)
    await verifier_jours_bleus(db, [DIMANCHE])


async def test_la_garde_ne_porte_que_sur_le_jour_manquant(db, horloge, svc, faux):
    """Les voisins déjà en base, réécrits par la fenêtre élargie, ne sont pas des jours « tentés »."""
    await peupler(db, horloge, exclus={DIMANCHE})
    faux.connus.update({DIMANCHE - UN_JOUR, DIMANCHE, DIMANCHE + UN_JOUR})

    await svc.update_tempo_cache(db)

    assert set(svc._tempo_gap_attempts) == {DIMANCHE}


async def test_le_voisin_deja_en_base_est_reecrit_a_l_identique(db, horloge, svc, faux):
    await peupler(db, horloge, exclus={DIMANCHE})
    faux.connus.update({DIMANCHE - UN_JOUR, DIMANCHE, DIMANCHE + UN_JOUR})

    await svc.update_tempo_cache(db)

    await verifier_jours_bleus(db, [DIMANCHE - UN_JOUR, DIMANCHE, DIMANCHE + UN_JOUR])


async def test_la_veille_ne_remonte_pas_avant_le_premier_jour_de_l_historique(db, horloge, svc, faux):
    premier = rte.TEMPO_HISTORY_START
    await peupler(db, horloge, exclus={premier})
    faux.connus.add(premier)

    await svc.update_tempo_cache(db)

    assert (minuit(premier), minuit(premier + 2 * UN_JOUR)) in faux.appels
    assert not any(debut < minuit(premier) for debut, _ in faux.appels[1:])


async def test_une_grande_plage_reste_sous_la_limite_de_366_jours_de_rte(db, horloge, svc, faux):
    """Chaque requête est élargie de deux jours : les lots de 364 jours tiennent dans les 366 jours de RTE."""
    jours = [date(2023, 1, 1) + timedelta(days=i) for i in range(800)]
    await peupler(db, horloge, exclus=jours)
    faux.connus.update(jours)

    await svc.update_tempo_cache(db)

    historiques = faux.appels[1:]
    assert len(historiques) == 3
    assert max((fin - debut).days for debut, fin in historiques) <= 366
    await verifier_jours_bleus(db, jours)
