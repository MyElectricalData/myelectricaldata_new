"""MED-217 : synthèse unique par processus et heure, durable et sans perte à la bascule.

Course de `_roll_hour` (vue en prod le 2026-12-12 : deux lignes `08:00 UTC` par pod) : une coroutine suspendue
sur la lecture de `gateway_total` laissait une autre basculer l'heure ; la seconde journalisait une ligne de plus,
étiquetée avec la NOUVELLE heure, puis effaçait les stats déjà comptées dans celle-ci. Le faux Valkey CÈDE la main
dans `get` (le FauxValkey de MED-131 n'a aucun await interne : `gather` ne s'y entrelace pas).

Contrat posé :
- une seule ligne `[ENEDIS STATS]` par processus et par heure, étiquetée avec l'heure écoulée, `gateway_total` de
  l'heure écoulée (Valkey comme repli mémoire), `host=<hostname>` (pid=1 sur tous les pods) ;
- trace durable : à la bascule, une entrée JSON (`hour`, `host`, `pid`, `apis`) par LPUSH dans la liste Valkey
  `enedis:stats:hourly`, bornée par LTRIM à `STATS_HISTORY_MAX` (>= 10 jours x 2 pods) ;
- aucune écriture de liste sur le chemin `acquire`/`precheck` ; une panne Valkey à l'écriture est avalée et
  journalisée, sans bloquer l'admission.

Commande : `uv run --frozen python -m pytest tests/unit/test_med217_stats_horaires.py`
"""

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any

import pytest

from src.config import settings
from src.services import enedis_quota
from src.services.cache import cache_service
from tests.unit.test_med131_quota_horaire import QUOTIDIEN, FauxValkey, Horloge

T0 = datetime(2026, 12, 2, 10, 15, tzinfo=UTC)
CLE_LISTE = "enedis:stats:hourly"
API = "mesure_synchrone_auto"


class ValkeyQuiCede(FauxValkey):
    """Lectures asynchrones et liste Redis en mémoire, avec panne d'écriture facultative."""

    def __init__(self, panne_liste: bool = False) -> None:
        super().__init__()
        self.listes: dict[str, list[str]] = {}
        self.ecritures_liste = 0
        self.panne_liste = panne_liste
        self.lectures_ancienne_heure = 0

    async def get(self, cle: str) -> str | None:
        await asyncio.sleep(0)
        if cle == f"enedis:quota:2026120210:{API}":
            self.lectures_ancienne_heure += 1
            if self.lectures_ancienne_heure > 1:
                # La première coroutine compte en 11 h avant les autres bascules concurrentes.
                for _ in range(5):
                    await asyncio.sleep(0)
        return await super().get(cle)

    async def lpush(self, cle: str, *valeurs: str) -> int:
        self.ecritures_liste += 1
        if self.panne_liste:
            raise ConnectionError("écriture de liste impossible")
        liste = self.listes.setdefault(cle, [])
        for valeur in valeurs:
            liste.insert(0, valeur)
        return len(liste)

    async def ltrim(self, cle: str, debut: int, fin: int) -> bool:
        if self.panne_liste:
            raise ConnectionError("écriture de liste impossible")
        self.listes[cle] = await self.lrange(cle, debut, fin)
        return True

    async def lrange(self, cle: str, debut: int, fin: int) -> list[str]:
        liste = self.listes.get(cle, [])
        if fin < 0:
            fin += len(liste)
        if debut < 0:
            debut = max(0, debut + len(liste))
        return liste[debut : fin + 1] if fin >= debut else []


class ValkeyEnPanneQuiCede(FauxValkey):
    """Les opérations cèdent la main puis échouent."""

    async def _panne(self) -> None:
        await asyncio.sleep(0)
        raise ConnectionError("Valkey indisponible")

    async def get(self, cle: str) -> str | None:
        await self._panne()
        return None

    async def incr(self, cle: str) -> int:
        await self._panne()
        return 0

    async def decr(self, cle: str) -> int:
        await self._panne()
        return 0

    async def decrby(self, cle: str, quantite: int) -> int:
        await self._panne()
        return 0

    async def expire(self, cle: str, secondes: int) -> bool:
        await self._panne()
        return False

    async def set(self, cle: str, valeur: Any, ex: int | None = None, **kwargs: Any) -> bool:
        await self._panne()
        return False

    async def eval(self, *args: Any) -> int:
        await self._panne()
        return 0

    async def lpush(self, cle: str, *valeurs: str) -> int:
        await self._panne()
        return 0

    async def ltrim(self, cle: str, debut: int, fin: int) -> bool:
        await self._panne()
        return False


@pytest.fixture
def horloge(monkeypatch: pytest.MonkeyPatch):
    h = Horloge(T0)
    monkeypatch.setattr(enedis_quota, "now", h)
    monkeypatch.setattr(settings, "ENEDIS_HOURLY_LIMIT", 1000)
    enedis_quota.reset()
    yield h
    enedis_quota.reset()


@pytest.fixture
def faux(monkeypatch: pytest.MonkeyPatch, horloge: Horloge) -> ValkeyQuiCede:
    client = ValkeyQuiCede()
    monkeypatch.setattr(cache_service, "redis_client", client)
    return client


async def deux_admissions_puis_bascule(horloge: Horloge) -> None:
    await enedis_quota.acquire(QUOTIDIEN)
    await enedis_quota.acquire(QUOTIDIEN)
    horloge.avance(minutes=50)


def lignes_stats(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if "[ENEDIS STATS]" in record.getMessage()]


def verifier_ligne_unique(caplog: pytest.LogCaptureFixture) -> None:
    lignes = lignes_stats(caplog)
    assert len(lignes) == 1
    assert "2026-12-02 10:00" in lignes[0]
    assert "11:00" not in lignes[0]
    assert "gateway_total=2" in lignes[0]


async def test_bascule_concurrente_valkey_journalise_une_seule_fois(faux, horloge, caplog):
    await deux_admissions_puis_bascule(horloge)
    with caplog.at_level(logging.WARNING):
        await asyncio.gather(*(enedis_quota.acquire(QUOTIDIEN) for _ in range(3)))
    verifier_ligne_unique(caplog)


async def test_bascule_concurrente_en_memoire_journalise_une_seule_fois(monkeypatch, horloge, caplog):
    monkeypatch.setattr(cache_service, "redis_client", ValkeyEnPanneQuiCede())
    await deux_admissions_puis_bascule(horloge)
    with caplog.at_level(logging.WARNING):
        await asyncio.gather(*(enedis_quota.acquire(QUOTIDIEN) for _ in range(3)))
    verifier_ligne_unique(caplog)


async def test_admissions_nouvelle_heure_survivent_a_la_bascule_concurrente(faux, horloge):
    await deux_admissions_puis_bascule(horloge)
    await asyncio.gather(*(enedis_quota.acquire(QUOTIDIEN) for _ in range(3)))
    assert (await enedis_quota.snapshot())[API]["admitted_recent"] == 3


async def test_synthese_durable_identifie_heure_pod_et_compteurs(faux, horloge, monkeypatch, caplog):
    monkeypatch.setattr("socket.gethostname", lambda: "pod-a")
    await deux_admissions_puis_bascule(horloge)
    with caplog.at_level(logging.WARNING):
        await enedis_quota.acquire(QUOTIDIEN)
    assert len(faux.listes[CLE_LISTE]) == 1
    entree = json.loads(faux.listes[CLE_LISTE][0])
    assert entree["hour"] == "2026-12-02T10:00:00+00:00"
    assert entree["host"] == "pod-a"
    assert isinstance(entree["pid"], int)
    assert entree["apis"][API]["admitted_recent"] == 2
    assert entree["apis"][API]["gateway_total"] == 2
    assert "host=pod-a" in lignes_stats(caplog)[0]


async def test_bascule_concurrente_ecrit_une_seule_entree(faux, horloge):
    await deux_admissions_puis_bascule(horloge)
    await asyncio.gather(*(enedis_quota.acquire(QUOTIDIEN) for _ in range(3)))
    assert len(faux.listes.get(CLE_LISTE, [])) == 1
    assert faux.ecritures_liste == 1


async def test_historique_borne_conserve_la_nouvelle_entree_en_tete(faux, horloge):
    from src.services.enedis_quota import STATS_HISTORY_MAX

    assert STATS_HISTORY_MAX >= 24 * 10 * 2
    faux.listes[CLE_LISTE] = ["ancienne"] * (STATS_HISTORY_MAX + 5)
    await deux_admissions_puis_bascule(horloge)
    await enedis_quota.acquire(QUOTIDIEN)
    assert len(faux.listes[CLE_LISTE]) == STATS_HISTORY_MAX
    assert json.loads(faux.listes[CLE_LISTE][0])["hour"] == "2026-12-02T10:00:00+00:00"


async def test_aucune_ecriture_de_liste_dans_la_meme_heure(faux, horloge):
    for _ in range(50):
        await enedis_quota.acquire(QUOTIDIEN)
    for _ in range(10):
        await enedis_quota.precheck(QUOTIDIEN)
    assert faux.ecritures_liste == 0
    assert faux.listes == {}


async def test_panne_ecriture_liste_ne_bloque_pas_admission(monkeypatch, horloge, caplog):
    faux = ValkeyQuiCede(panne_liste=True)
    monkeypatch.setattr(cache_service, "redis_client", faux)
    await deux_admissions_puis_bascule(horloge)
    with caplog.at_level(logging.WARNING):
        assert await enedis_quota.acquire(QUOTIDIEN) == API
    assert len(lignes_stats(caplog)) == 1
    assert any(
        "enedis:stats:hourly" in r.getMessage() or "Valkey indisponible" in r.getMessage() for r in caplog.records
    )


async def test_sans_valkey_bascule_journalise_avec_le_pod(monkeypatch, horloge, caplog):
    monkeypatch.setattr(cache_service, "redis_client", None)
    await deux_admissions_puis_bascule(horloge)
    with caplog.at_level(logging.WARNING):
        assert await enedis_quota.acquire(QUOTIDIEN) == API
    assert len(lignes_stats(caplog)) == 1
    assert "host=" in lignes_stats(caplog)[0]


async def test_heure_sans_statistiques_ne_produit_pas_d_entree(faux, horloge):
    assert await enedis_quota.snapshot() == {}
    horloge.avance(minutes=50)
    await enedis_quota.acquire(QUOTIDIEN)
    assert faux.listes.get(CLE_LISTE, []) == []
    assert faux.ecritures_liste == 0


class ValkeyQuiBloque(ValkeyQuiCede):
    """La lecture du total de l'heure écoulée attend un feu vert : la requête peut être annulée pendant ce temps."""

    def __init__(self) -> None:
        super().__init__()
        self.en_lecture = asyncio.Event()
        self.feu_vert = asyncio.Event()

    async def get(self, cle: str) -> str | None:
        if cle == f"enedis:quota:2026120210:{API}":
            self.en_lecture.set()
            await self.feu_vert.wait()
        return await super().get(cle)


async def test_annulation_pendant_la_publication_ne_perd_pas_la_synthese(monkeypatch, horloge, caplog):
    """Revue MED-217 : `enedis_admission` annule la tâche partagée quand son dernier client abandonne.

    L'heure est déjà basculée quand la publication lit Valkey : annulée là, la synthèse de l'heure était perdue
    (ni ligne `[ENEDIS STATS]` ni entrée durable), les appels suivants voyant la bascule faite.
    """
    faux = ValkeyQuiBloque()
    monkeypatch.setattr(cache_service, "redis_client", faux)
    await deux_admissions_puis_bascule(horloge)
    with caplog.at_level(logging.WARNING):
        requete = asyncio.ensure_future(enedis_quota.acquire(QUOTIDIEN))
        await asyncio.wait_for(faux.en_lecture.wait(), timeout=1)
        requete.cancel()
        with pytest.raises(asyncio.CancelledError):
            await requete
        faux.feu_vert.set()
        for _ in range(20):
            await asyncio.sleep(0)
    verifier_ligne_unique(caplog)
    assert len(faux.listes.get(CLE_LISTE, [])) == 1
    assert json.loads(faux.listes[CLE_LISTE][0])["apis"][API]["gateway_total"] == 2
