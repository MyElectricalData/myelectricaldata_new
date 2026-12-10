"""Arrêt de la synchronisation lorsque la passerelle refuse les identifiants."""

import logging
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, call

import httpx
import pytest

from src.adapters.myelectricaldata import RateLimitExceededError
from src.models import PDL
from src.models.client_mode import ConsumptionData, DataGranularity, SyncStatus, SyncStatusType
from src.services import sync as module_sync
from src.services.sync import SyncService

PRM = "12345678901234"
AUTRE_PRM = "12345678901235"
ETAPES = (
    ("contract", "_sync_contract"),
    ("address", "_sync_address"),
    ("consumption_daily", "_sync_consumption_daily"),
    ("consumption_detail", "_sync_consumption_detail"),
    ("max_power", "_sync_consumption_max_power"),
    ("production_daily", "_sync_production_daily"),
    ("production_detail", "_sync_production_detail"),
)


@pytest.fixture(autouse=True)
def quota_libre(monkeypatch):
    """Chaque test commence sans blocage du quota ni liste en cache."""
    monkeypatch.setattr(module_sync, "_quota_blocked_until", None)
    monkeypatch.setattr(module_sync, "_pdl_list_cache", None)


@pytest.fixture
def service():
    """Construire un service sans connexion à une base réelle."""
    db = MagicMock()
    resultat = MagicMock()
    resultat.fetchall.return_value = []
    resultat.scalar.return_value = "NULLS NOT DISTINCT"
    resultat.scalar_one_or_none.return_value = None
    db.execute = AsyncMock(return_value=resultat)
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.refresh = AsyncMock()
    instance = SyncService.__new__(SyncService)
    instance.db = db
    instance.adapter = MagicMock()
    return instance


def erreur_http(code):
    requete = httpx.Request("GET", "https://gw.test/api/pdl")
    return httpx.HTTPStatusError(f"HTTP {code}", request=requete, response=httpx.Response(code, request=requete))


def erreur_chainee():
    erreur = ValueError("HTTP 401: invalid credentials")
    erreur.__cause__ = erreur_http(401)
    return erreur


def preparer(service, jours=21):
    statut = SyncStatus(
        usage_point_id=PRM, data_type="consumption", granularity=DataGranularity.DETAILED,
        status=SyncStatusType.PENDING,
    )
    service._get_or_create_sync_status = AsyncMock(return_value=statut)
    service._sync_start = AsyncMock(return_value=date.today() - timedelta(days=jours))
    service._find_missing_ranges = AsyncMock(return_value=[(date.today() - timedelta(days=jours), date.today())])
    return statut


async def energie(service, fetch):
    return await service._sync_energy_data(PRM, "consumption", DataGranularity.DETAILED, 21, fetch, ConsumptionData)


def preparer_etapes(service):
    service.db.execute.return_value.scalar_one_or_none.return_value = PDL(
        usage_point_id=PRM, user_id="u", is_active=True, has_consumption=True, has_production=True,
    )
    service._should_refresh_metadata = AsyncMock(return_value=True)
    for _, nom in ETAPES:
        setattr(service, nom, AsyncMock(return_value=0))


def verifier_identifiants(erreur):
    assert "MED_CLIENT_ID" in erreur
    assert "MED_CLIENT_SECRET" in erreur


def mettre_en_cache(monkeypatch):
    monkeypatch.setattr(module_sync, "_pdl_list_cache", (
        datetime.now(UTC), {"usage_points": [{"usage_point_id": PRM}, {"usage_point_id": AUTRE_PRM}]},
    ))


@pytest.mark.parametrize(
    ("erreur", "attendu"),
    [(erreur_http(401), True), (erreur_chainee(), True), (erreur_http(403), False),
     (erreur_http(500), False), (erreur_http(502), False), (ValueError("x"), False),
     (httpx.ReadTimeout("x"), False), (RateLimitExceededError("quota"), False)],
    ids=["401", "401_chainee", "403", "500", "502", "valeur", "timeout", "quota"],
)
def test_reconnait_uniquement_le_refus_authentification(erreur, attendu):
    """Seul un statut HTTP 401 direct ou chaîné indique un refus d'authentification."""
    assert hasattr(module_sync, "_is_gateway_auth_refused")
    assert getattr(module_sync, "_is_gateway_auth_refused")(erreur) is attendu


@pytest.mark.parametrize(("code", "attendu"), [(401, True), (403, False)])
def test_disponibilite_passerelle_selon_le_statut(code, attendu):
    """Un 401 interrompt les chunks tandis qu'un 403 ne les interrompt pas."""
    assert module_sync._is_gateway_unavailable(erreur_http(code)) is attendu


@pytest.mark.parametrize("indice", range(len(ETAPES)), ids=[etape[0] for etape in ETAPES])
async def test_pdl_arrete_les_types_suivants_au_premier_401(service, indice):
    """Un 401 sur une étape produit un bilan et ignore toutes les étapes suivantes."""
    preparer_etapes(service)
    cle, nom = ETAPES[indice]
    getattr(service, nom).side_effect = erreur_http(401)
    if cle == "consumption_daily":
        service._should_refresh_metadata.return_value = False
    resultat = await service.sync_pdl(PRM)
    assert resultat.get("auth_refused") is True
    assert resultat[cle].startswith("error:")
    if cle == "consumption_daily":
        assert resultat["contract"] == "skipped (recent)"
    for cle_suivante, nom_suivant in ETAPES[indice + 1:]:
        getattr(service, nom_suivant).assert_not_awaited()
        assert resultat[cle_suivante].startswith("skipped")


async def test_pdl_continue_apres_403_au_contrat(service):
    """Un 403 sur le contrat laisse les autres types se synchroniser."""
    preparer_etapes(service)
    service._sync_contract.side_effect = erreur_http(403)
    resultat = await service.sync_pdl(PRM)
    assert not resultat.get("auth_refused")
    assert resultat["contract"].startswith("error:")
    for _, nom in ETAPES[1:]:
        getattr(service, nom).assert_awaited_once()


@pytest.mark.parametrize("chaine", [False, True], ids=["direct", "chaine"])
async def test_401_arrete_les_chunks_energie(service, chaine):
    """Un 401 direct ou chaîné arrête les chunks et marque le statut en échec."""
    statut = preparer(service)
    erreur = erreur_chainee() if chaine else erreur_http(401)
    fetch = AsyncMock(side_effect=erreur)
    with pytest.raises(type(erreur)):
        await energie(service, fetch)
    fetch.assert_awaited_once()
    assert statut.status == SyncStatusType.FAILED
    assert "401" in statut.error_message


async def test_403_continue_les_chunks_energie(service):
    """Un 403 continue les trois chunks d'énergie sans lever d'exception."""
    preparer(service)
    fetch = AsyncMock(side_effect=erreur_http(403))
    await energie(service, fetch)
    assert fetch.await_count == 3


@pytest.mark.parametrize(
    ("reponse", "appels"),
    [({"success": False, "error": {"code": "ENEDIS_ACCESS_DENIED", "message": "x"}, "data": None}, 3),
     ({"success": False, "error": {"code": "ADAM-ERR0191"}}, 1)],
    ids=["acces_enedis", "courbe_non_souscrite"],
)
async def test_refus_enedis_ne_leve_pas(service, reponse, appels):
    """Un refus Enedis respecte le traitement propre à son code métier."""
    preparer(service)
    fetch = AsyncMock(return_value=reponse)
    await energie(service, fetch)
    assert fetch.await_count == appels


async def test_401_arrete_les_chunks_puissance(service):
    """Un 401 arrête la puissance maximale au premier chunk et marque un échec."""
    statut = preparer(service, 800)
    service.adapter.get_consumption_max_power = AsyncMock(side_effect=erreur_http(401))
    with pytest.raises(httpx.HTTPStatusError):
        await service._sync_consumption_max_power(PRM)
    service.adapter.get_consumption_max_power.assert_awaited_once()
    assert statut.status == SyncStatusType.FAILED


async def test_403_continue_les_chunks_puissance(service):
    """Un 403 laisse les trois chunks de puissance maximale se poursuivre."""
    preparer(service, 800)
    service.adapter.get_consumption_max_power = AsyncMock(side_effect=erreur_http(403))
    await service._sync_consumption_max_power(PRM)
    assert service.adapter.get_consumption_max_power.await_count == 3


@pytest.mark.parametrize("chaine", [False, True], ids=["direct", "chaine"])
async def test_liste_fraiche_401_sans_repli_ni_blocage(service, caplog, chaine):
    """Un 401 sur la liste arrête le passage et permet une nouvelle tentative immédiate."""
    service.adapter.get_usage_points = AsyncMock(side_effect=erreur_chainee() if chaine else erreur_http(401))
    service.sync_pdl = AsyncMock()
    service._sync_all_shared = AsyncMock()
    with caplog.at_level(logging.ERROR, logger=module_sync.logger.name):
        resultat = await service.sync_all()
    service.adapter.get_usage_points.assert_awaited_once()
    service.db.execute.assert_not_awaited()
    service.sync_pdl.assert_not_awaited()
    service._sync_all_shared.assert_not_awaited()
    assert resultat["success"] is False
    assert len(resultat["errors"]) == 1
    assert resultat["errors"][0]["pdl"] is None
    verifier_identifiants(resultat["errors"][0]["error"])
    assert module_sync._quota_blocked_until is None
    assert len([r for r in caplog.records if r.name == module_sync.logger.name and r.levelno == logging.ERROR]) == 1
    await service.sync_all()
    assert service.adapter.get_usage_points.await_count == 2


async def test_liste_fraiche_403_utilise_les_pdl_actifs(service):
    """Un 403 sur la liste conserve le repli sur les PDL locaux actifs."""
    # Le repli lit des ids et non des instances (MissingGreenlet après rollback, cf. main 2.34.1)
    actifs = [PRM, AUTRE_PRM]
    service.db.execute.return_value.scalars.return_value.all.return_value = actifs
    service.adapter.get_usage_points = AsyncMock(side_effect=erreur_http(403))
    service.sync_pdl = AsyncMock(return_value={"usage_point_id": PRM})
    service._sync_all_shared = AsyncMock()
    resultat = await service.sync_all()
    assert service.sync_pdl.await_args_list == [call(prm) for prm in actifs]
    assert resultat["success"] is False
    assert any(e["pdl"] is None for e in resultat["errors"])


async def test_repli_local_arrete_apres_bilan_auth_refuse(service):
    """Liste illisible (502) puis 401 sur le premier PDL local : le repli s'arrête là (revue MED-200)."""
    service.db.execute.return_value.scalars.return_value.all.return_value = [PRM, AUTRE_PRM]
    service.adapter.get_usage_points = AsyncMock(side_effect=erreur_http(502))
    service.sync_pdl = AsyncMock(return_value={"usage_point_id": PRM, "contract": "error: 401", "auth_refused": True})
    service._sync_all_shared = AsyncMock()
    resultat = await service.sync_all()
    service.sync_pdl.assert_awaited_once_with(PRM)
    service._sync_all_shared.assert_not_awaited()
    assert resultat["success"] is False
    assert any("MED_CLIENT_ID" in e["error"] and "MED_CLIENT_SECRET" in e["error"] for e in resultat["errors"])


async def test_liste_cachee_arrete_apres_bilan_auth_refuse(service, monkeypatch, caplog):
    """Un bilan de refus d'authentification arrête les PDL en cache et les partages."""
    mettre_en_cache(monkeypatch)
    service.adapter.get_usage_points = AsyncMock()
    service.sync_pdl = AsyncMock(return_value={"usage_point_id": PRM, "contract": "error: 401", "auth_refused": True})
    service._sync_all_shared = AsyncMock()
    with caplog.at_level(logging.ERROR, logger=module_sync.logger.name):
        resultat = await service.sync_all(max_pdl_list_age=timedelta(hours=1))
    service.adapter.get_usage_points.assert_not_awaited()
    service.sync_pdl.assert_awaited_once_with(PRM)
    service._sync_all_shared.assert_not_awaited()
    assert resultat["success"] is False
    assert any("MED_CLIENT_ID" in e["error"] and "MED_CLIENT_SECRET" in e["error"] for e in resultat["errors"])
    assert len([r for r in caplog.records if r.name == module_sync.logger.name and r.levelno == logging.ERROR]) == 1


async def test_liste_cachee_401_contrat_arrete_toute_la_synchronisation(service, monkeypatch):
    """Un 401 au contrat du premier PDL en cache arrête tous les appels suivants."""
    mettre_en_cache(monkeypatch)
    preparer_etapes(service)
    service.adapter.get_usage_points = AsyncMock()
    service._sync_contract.side_effect = erreur_http(401)
    service._sync_all_shared = AsyncMock()
    resultat = await service.sync_all(max_pdl_list_age=timedelta(hours=1))
    service.adapter.get_usage_points.assert_not_awaited()
    service._sync_contract.assert_awaited_once_with(PRM)
    for _, nom in ETAPES[1:]:
        getattr(service, nom).assert_not_awaited()
    service._sync_all_shared.assert_not_awaited()
    assert resultat["success"] is False


async def test_partages_arretes_apres_bilan_auth_refuse(service):
    """Un refus d'authentification sur un PDL partagé arrête les partages suivants."""
    service.sync_shared_pdls = AsyncMock(return_value={"synced": [PRM, AUTRE_PRM], "purged": []})
    service.sync_pdl = AsyncMock(return_value={"usage_point_id": PRM, "contract": "error: 401", "auth_refused": True})
    bilan = {"pdls": {}, "errors": []}
    await service._sync_all_shared(bilan)
    service.sync_pdl.assert_awaited_once_with(PRM)
    assert any("MED_CLIENT_ID" in e["error"] for e in bilan["errors"])


async def test_liste_partages_401_arrete_les_pdl(service):
    """Un 401 sur la liste des partages signale les identifiants et arrête les PDL."""
    service.sync_shared_pdls = AsyncMock(side_effect=erreur_http(401))
    service.refresh_shared_owners = AsyncMock(return_value={})
    service.sync_pdl = AsyncMock()
    bilan = {"pdls": {}, "errors": []}
    await service._sync_all_shared(bilan)
    service.sync_pdl.assert_not_awaited()
    assert any("MED_CLIENT_ID" in e["error"] and "MED_CLIENT_SECRET" in e["error"] for e in bilan["errors"])
