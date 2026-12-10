"""MED-192 (#265) : `/detail/batch` écrit en base la courbe qu'il lit à la passerelle.

Cas du rapporteur : la page lisait 192 points récents à la passerelle (« 11779 local + 192 gateway »)
sans les écrire, donc la base locale restait arrêtée au 04/12 et l'import Energy Dashboard, qui lit
`ConsumptionData`, ne voyait rien de neuf (0 consommation, 0 coût). Attendu : tout point lu à la
passerelle est upserté dans `ConsumptionData` / `ProductionData` (granularité DETAILED), sans doublon,
et la réponse de la route ne change pas. La synchro planifiée reste la source principale (elle porte
`SyncStatus` ; ces écritures ne le touchent pas).

Vraie base SQLite en mémoire et vrai `LocalDataService` : seule la passerelle est factice, la preuve
porte sur les lignes que lira l'exporteur, pas sur un appel de méthode.

Commande : `rtk proxy uv run python -m pytest tests/unit/test_med192_batch_persiste_courbe.py`
"""

from datetime import date, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.adapters.enedis_format import build_measure
from src.models import Base
from src.models.client_mode import ConsumptionData, DataGranularity, ProductionData
from src.routers import enedis_client

PRM = "99999999999991"
TODAY = date.today()


def j(n: int) -> date:
    """J-n (j(0) = aujourd'hui, fin de plage exclue)."""
    return TODAY - timedelta(days=n)


CAS = pytest.mark.parametrize(
    ("route", "modele", "methode", "metier"),
    [
        (enedis_client.get_consumption_detail_batch, ConsumptionData, "get_consumption_detail", "CONS"),
        (enedis_client.get_production_detail_batch, ProductionData, "get_production_detail", "PROD"),
    ],
    ids=["conso", "prod"],
)


def courbe(start: str, end: str, valeur: int = 300, metier: str = "CONS") -> dict[str, Any]:
    """Réponse passerelle : 48 points PT30M par jour de [start, end[."""
    debut, fin = date.fromisoformat(start), date.fromisoformat(end)
    points = []
    jour = debut
    while jour < fin:
        points += [
            {"v": str(valeur), "d": f"{jour.isoformat()} {h:02d}:{m:02d}:00", "p": "PT30M"}
            for h in range(24)
            for m in (0, 30)
        ]
        jour += timedelta(days=1)
    mesure = build_measure(PRM, start, end, points, grandeur_metier=metier, grandeur_physique="PA", unite="W")
    return {"success": True, "data": mesure}


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.fixture
def passerelle(monkeypatch):
    """Faux adaptateur passerelle : rend `valeur` sur chaque point, enregistre les appels."""
    etat = MagicMock(valeur=300, metier="CONS", echec_depuis=None)

    async def lire(usage_point_id, start, end, use_cache=True):
        if etat.echec_depuis is not None and start >= etat.echec_depuis:
            raise RuntimeError("503 Service Unavailable")
        return courbe(start, end, etat.valeur, etat.metier)

    etat.consommation = AsyncMock(side_effect=lire)
    etat.production = AsyncMock(side_effect=lire)
    adaptateur = MagicMock(get_consumption_detail=etat.consommation, get_production_detail=etat.production)
    monkeypatch.setattr(enedis_client, "get_med_adapter", lambda: adaptateur)
    monkeypatch.setattr(enedis_client, "verify_pdl_ownership", AsyncMock(return_value=True))
    monkeypatch.setattr(enedis_client, "get_activation_date", AsyncMock(return_value=None))
    monkeypatch.setattr(enedis_client, "_detail_chunk_backoff", {})
    return etat


async def appeler(route, db, debut: date, fin: date, use_cache: bool = True):
    return await route(
        usage_point_id=PRM, start=debut.isoformat(), end=fin.isoformat(),
        use_cache=use_cache, current_user=MagicMock(), db=db,
    )


async def lignes(db, modele) -> list[Any]:
    resultat = await db.execute(
        select(modele).where(modele.usage_point_id == PRM, modele.granularity == DataGranularity.DETAILED)
        .order_by(modele.date, modele.interval_start)
    )
    return list(resultat.scalars().all())


async def semer(db, modele, jours: list[date], valeur: int = 100) -> None:
    for jour in jours:
        for h in range(24):
            for m in (0, 30):
                db.add(modele(
                    usage_point_id=PRM, date=jour, granularity=DataGranularity.DETAILED,
                    interval_start=f"{h:02d}:{m:02d}", value=valeur, source="myelectricaldata",
                    raw_data={"v": str(valeur), "d": f"{jour.isoformat()} {h:02d}:{m:02d}:00", "p": "PT30M"},
                ))
    await db.commit()


@CAS
async def test_les_points_lus_a_la_passerelle_sont_ecrits_en_base(db, passerelle, route, modele, methode, metier):
    passerelle.metier = metier

    reponse = await appeler(route, db, j(5), j(0))

    assert reponse.success, reponse.error
    assert len(reponse.data["grandeur"][0]["points"]) == 5 * 48, "la réponse de la route ne change pas"
    rows = await lignes(db, modele)
    assert len(rows) == 5 * 48
    assert {r.date for r in rows} == {j(n) for n in range(1, 6)}
    assert {r.interval_start for r in rows} == {f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 30)}
    assert {r.value for r in rows} == {300}
    assert all(r.raw_data and r.raw_data.get("p") == "PT30M" for r in rows), "le pas du point est gardé"


@CAS
async def test_la_page_suivante_est_servie_depuis_la_base(db, passerelle, route, modele, methode, metier):
    passerelle.metier = metier
    await appeler(route, db, j(5), j(0))
    appels = getattr(passerelle, "consommation" if methode.startswith("get_consumption") else "production")
    avant = appels.await_count

    reponse = await appeler(route, db, j(5), j(0))

    assert appels.await_count == avant, "plus aucun trou : la passerelle n'est pas rappelée"
    assert reponse.data["_from_local_cache"] is True
    assert len(reponse.data["grandeur"][0]["points"]) == 5 * 48


@CAS
async def test_cas_265_la_base_arretee_au_jour_n_rattrape_les_jours_recents(db, passerelle, route, modele, methode, metier):
    """Base locale arrêtée à J-6 (comme le 04/12), 5 jours neufs à la passerelle : l'exporteur doit les voir."""
    passerelle.metier = metier
    await semer(db, modele, [j(n) for n in range(10, 5, -1)])  # J-10 à J-6

    reponse = await appeler(route, db, j(10), j(0))

    assert reponse.success, reponse.error
    rows = await lignes(db, modele)
    assert max(r.date for r in rows) == j(1), "la base va jusqu'au dernier jour lu à la passerelle"
    assert len(rows) == 10 * 48
    anciens = [r for r in rows if r.date <= j(6)]
    assert {r.value for r in anciens} == {100}, "les lignes déjà en base ne sont pas touchées"


@CAS
async def test_relecture_forcee_met_a_jour_sans_doublon(db, passerelle, route, modele, methode, metier):
    passerelle.metier = metier
    await appeler(route, db, j(3), j(0))
    passerelle.valeur = 450

    await appeler(route, db, j(3), j(0), use_cache=False)

    rows = await lignes(db, modele)
    assert len(rows) == 3 * 48, "upsert sur (PDL, jour, granularité, début d'intervalle) : aucun doublon"
    assert {r.value for r in rows} == {450}


@CAS
async def test_un_chunk_en_echec_n_ecrit_rien_et_les_autres_sont_gardes(db, passerelle, route, modele, methode, metier):
    """14 jours = 2 chunks de 7 jours ; le second est refusé par la passerelle."""
    passerelle.metier = metier
    passerelle.echec_depuis = j(7).isoformat()

    reponse = await appeler(route, db, j(14), j(0))

    assert reponse.success, reponse.error
    rows = await lignes(db, modele)
    assert {r.date for r in rows} == {j(n) for n in range(8, 15)}, "seul le premier chunk est en base"


@CAS
async def test_un_point_sans_valeur_est_ignore(db, passerelle, monkeypatch, route, modele, methode, metier):
    passerelle.metier = metier

    async def avec_trou(usage_point_id, start, end, use_cache=True):
        reponse = courbe(start, end, 300, metier)
        reponse["data"]["grandeur"][0]["points"][0]["v"] = None
        return reponse

    adaptateur = MagicMock(get_consumption_detail=AsyncMock(side_effect=avec_trou),
                           get_production_detail=AsyncMock(side_effect=avec_trou))
    monkeypatch.setattr(enedis_client, "get_med_adapter", lambda: adaptateur)

    reponse = await appeler(route, db, j(2), j(0))

    assert reponse.success, reponse.error
    total = (await db.execute(select(func.count()).select_from(modele))).scalar_one()
    assert total == 2 * 48 - 1, "le point sans valeur n'est pas écrit, les autres le sont"
