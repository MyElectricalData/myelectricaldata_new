"""MED-325, persistance des lectures du client sur SQLite et PostgreSQL.

La route peut servir la réponse de la passerelle même après un échec d'écriture.
Chaque contrôle en base ouvre donc une nouvelle session après la lecture.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import NamedTuple
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.adapters.enedis_format import build_measure
from src.models import PDL as Pdl
from src.models import Base, User
from src.models.client_mode import ConfirmedEmptyDay, ConsumptionData, DataGranularity, ProductionData, SyncStatus
from src.models.database import make_engine
from src.routers import enedis_client
from src.schemas import APIResponse
from src.services import sync
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.tariff import TariffProfile
from tests.unit.postgres_reel import postgres_url  # noqa: F401

PDL = "99999999999991"
AUJOURDHUI = date.today()
JOUR = timedelta(days=1)
QUOTIDIEN = DataGranularity.DAILY
COURBE = DataGranularity.DETAILED
DEMI_HEURES = [f"{heure:02d}:{minute:02d}" for heure in range(24) for minute in (0, 30)]


class Lecture(NamedTuple):
    route: Callable[..., Awaitable[APIResponse]]
    modele: type[ConsumptionData | ProductionData]
    granularite: DataGranularity
    metier: str


CONSO_JOUR = Lecture(enedis_client.get_consumption_daily, ConsumptionData, QUOTIDIEN, "CONS")
PROD_JOUR = Lecture(enedis_client.get_production_daily, ProductionData, QUOTIDIEN, "PROD")
CONSO_COURBE = Lecture(enedis_client.get_consumption_detail, ConsumptionData, COURBE, "CONS")
PROD_COURBE = Lecture(enedis_client.get_production_detail, ProductionData, COURBE, "PROD")
CAS = pytest.mark.parametrize(
    "cas",
    [CONSO_JOUR, PROD_JOUR, CONSO_COURBE, PROD_COURBE],
    ids=["conso-jour", "prod-jour", "conso-courbe", "prod-courbe"],
)


@pytest.fixture(params=["sqlite", "postgres"])
def sessions(request, tmp_path) -> async_sessionmaker[AsyncSession]:
    # postgres_url démarre sa propre boucle asyncio, il faut la demander hors de la boucle du test.
    if request.param == "postgres":
        url = request.getfixturevalue("postgres_url")
    else:
        url = f"sqlite+aiosqlite:///{tmp_path / 'client.db'}"
    # Le moteur du client applique WAL et busy_timeout à chaque connexion SQLite.
    return async_sessionmaker(make_engine(url), expire_on_commit=False)


@pytest.fixture(autouse=True)
async def base_vide(sessions, monkeypatch):
    monkeypatch.setattr(sync, "_daily_upsert_effective", None)
    moteur = sessions.kw["bind"]
    try:
        async with moteur.begin() as connexion:
            if moteur.dialect.name == "postgresql":
                await connexion.run_sync(Base.metadata.drop_all)
            await connexion.run_sync(Base.metadata.create_all)
        yield
    finally:
        await moteur.dispose()


def points(debut, fin, granularite, valeur):
    mesures = []
    jour = debut
    while jour < fin:
        if granularite == QUOTIDIEN:
            mesures.append({"d": jour.isoformat(), "v": str(valeur)})
        else:
            mesures.extend({"d": f"{jour} {heure}:00", "v": str(valeur), "p": "PT30M"} for heure in DEMI_HEURES)
        jour += JOUR
    return mesures


def fausse_passerelle(monkeypatch, cas):
    etat = SimpleNamespace(valeur=7200 if cas.granularite == QUOTIDIEN else 300, jour_vide=None, mesures=None)

    async def lire(usage_point_id, debut, fin, use_cache=True):
        mesures = etat.mesures
        if mesures is None:
            mesures = points(date.fromisoformat(debut), date.fromisoformat(fin), cas.granularite, etat.valeur)
        quotidien = cas.granularite == QUOTIDIEN
        donnees = build_measure(
            usage_point_id,
            debut,
            fin,
            [point for point in mesures if point["d"] != etat.jour_vide],
            grandeur_metier=cas.metier,
            grandeur_physique="EA" if quotidien else "PA",
            unite="Wh" if quotidien else "W",
            pas="P1D" if quotidien else None,
        )
        return {"success": True, "data": donnees}

    etat.appels = AsyncMock(side_effect=lire)
    adaptateur = SimpleNamespace(**{cas.route.__name__: etat.appels})
    monkeypatch.setattr(enedis_client, "get_med_adapter", lambda: adaptateur)
    monkeypatch.setattr(sync, "get_med_adapter", lambda: adaptateur)
    monkeypatch.setattr(enedis_client, "verify_pdl_ownership", AsyncMock(return_value=True))
    monkeypatch.setattr(enedis_client, "get_activation_date", AsyncMock(return_value=None))
    monkeypatch.setattr(enedis_client, "_detail_chunk_backoff", {})
    return etat


async def lire(sessions, cas, debut, fin=AUJOURDHUI, *, avec_cache=True):
    async with sessions() as session:
        reponse = await cas.route(
            usage_point_id=PDL,
            start=debut.isoformat(),
            end=fin.isoformat(),
            use_cache=avec_cache,
            current_user=MagicMock(),
            db=session,
        )
    assert reponse.success, reponse.error
    return reponse.data


async def relire(sessions, modele):
    async with sessions() as session:
        return (await session.scalars(select(modele))).all()


def verifier_lignes(lignes, cas, debut, jours, valeurs):
    horaires = [None] if cas.granularite == QUOTIDIEN else DEMI_HEURES
    attendues = {(debut + i * JOUR, heure) for i in range(jours) for heure in horaires}
    assert len(lignes) == len(attendues)
    assert {(ligne.date, ligne.interval_start) for ligne in lignes} == attendues
    assert {ligne.usage_point_id for ligne in lignes} == {PDL}
    assert {ligne.granularity for ligne in lignes} == {cas.granularite}
    assert {ligne.value for ligne in lignes} <= valeurs


def erreurs_ecriture(caplog):
    return [
        entree.getMessage().splitlines()[0]
        for entree in caplog.records
        if entree.levelno >= logging.WARNING and "non écrits en base" in entree.getMessage()
    ]


@CAS
async def test_relecture_forcee_met_a_jour_les_memes_lignes(sessions, monkeypatch, cas):
    passerelle = fausse_passerelle(monkeypatch, cas)
    debut = AUJOURDHUI - 5 * JOUR
    await lire(sessions, cas, debut)
    avant = await relire(sessions, cas.modele)
    verifier_lignes(avant, cas, debut, 5, {passerelle.valeur})

    passerelle.valeur *= 2
    await lire(sessions, cas, debut, avec_cache=False)
    apres = await relire(sessions, cas.modele)
    verifier_lignes(apres, cas, debut, 5, {passerelle.valeur})
    assert {ligne.id for ligne in apres} == {ligne.id for ligne in avant}


@pytest.mark.parametrize("cas", [CONSO_COURBE, PROD_COURBE], ids=["consommation", "production"])
@pytest.mark.parametrize("avec_cache", [True, False], ids=["avec-cache", "sans-cache"])
async def test_courbe_de_90_jours(sessions, monkeypatch, caplog, cas, avec_cache):
    passerelle = fausse_passerelle(monkeypatch, cas)
    debut = AUJOURDHUI - 90 * JOUR
    donnees = await lire(sessions, cas, debut, avec_cache=avec_cache)
    lignes = await relire(sessions, cas.modele)
    assert len(donnees["grandeur"][0]["points"]) == 4320
    erreurs = erreurs_ecriture(caplog)
    assert len(lignes) == 4320, erreurs
    assert not erreurs
    verifier_lignes(lignes, cas, debut, 90, {passerelle.valeur})


async def test_consommation_quotidienne_de_1094_jours(sessions, monkeypatch):
    passerelle = fausse_passerelle(monkeypatch, CONSO_JOUR)
    debut = AUJOURDHUI - 1094 * JOUR
    await lire(sessions, CONSO_JOUR, debut)
    verifier_lignes(await relire(sessions, ConsumptionData), CONSO_JOUR, debut, 1094, {passerelle.valeur})


@pytest.mark.parametrize("jours", [7, 90])
async def test_derniere_ligne_invalide_annule_toute_la_courbe(sessions, jours):
    mesures = points(AUJOURDHUI - jours * JOUR, AUJOURDHUI, COURBE, 300)
    lignes = sync.parse_energy_points(mesures, PDL, COURBE)
    assert len(lignes) == jours * 48
    # Après découpage en lots, l'échec du dernier doit aussi annuler les précédents (tout ou rien).
    lignes[-1]["value"] = None
    async with sessions() as session:
        # IntegrityError seulement : une limite de paramètres SQL dépassée ne prouverait rien sur l'atomicité.
        with pytest.raises(IntegrityError):
            await sync.upsert_energy_records(session, lignes, ConsumptionData)
        await session.rollback()
    assert await relire(sessions, ConsumptionData) == []


@pytest.mark.parametrize("cas", [CONSO_COURBE, CONSO_JOUR], ids=["courbe", "quotidien"])
async def test_page_et_synchro_ecrivent_les_memes_jours(sessions, monkeypatch, caplog, cas):
    passerelle = fausse_passerelle(monkeypatch, cas)
    debut = AUJOURDHUI - 7 * JOUR
    for tour in range(5):
        passerelle.valeur = 300 + tour
        valeur_synchro = 600 + tour
        mesures = points(debut, AUJOURDHUI, cas.granularite, valeur_synchro)
        lignes = sync.parse_energy_points(mesures, PDL, cas.granularite)
        # Forcer la passerelle à chaque tour, même si la synchro a déjà rempli la plage.
        async with sessions() as session:
            await asyncio.gather(
                lire(sessions, cas, debut, avec_cache=False),
                sync.SyncService(session)._upsert_energy_records(lignes, ConsumptionData),
            )
        resultat = await relire(sessions, ConsumptionData)
        assert not erreurs_ecriture(caplog)
        verifier_lignes(resultat, cas, debut, 7, {passerelle.valeur, valeur_synchro})


@CAS
async def test_seule_la_synchro_planifiee_renseigne_son_etat(sessions, monkeypatch, cas):
    passerelle = fausse_passerelle(monkeypatch, cas)
    debut = AUJOURDHUI - JOUR
    await lire(sessions, cas, debut)
    verifier_lignes(await relire(sessions, cas.modele), cas, debut, 1, {passerelle.valeur})
    assert await relire(sessions, SyncStatus) == []


@pytest.mark.parametrize("cas", [CONSO_JOUR, PROD_JOUR], ids=["consommation", "production"])
async def test_jour_vide_confirme_puis_mesure_disponible(sessions, monkeypatch, cas):
    jour = AUJOURDHUI - 30 * JOUR
    fin = jour + JOUR
    async with sessions.begin() as session:
        session.add(
            ConfirmedEmptyDay(
                usage_point_id=PDL,
                data_type="consumption" if cas.modele is ConsumptionData else "production",
                granularity=QUOTIDIEN.value,
                day=jour,
                checked_at=datetime.now(UTC),
            )
        )

    passerelle = fausse_passerelle(monkeypatch, cas)
    passerelle.jour_vide = jour.isoformat()
    donnees = await lire(sessions, cas, jour, fin)
    passerelle.appels.assert_not_awaited()
    assert donnees["grandeur"][0]["points"] == []
    assert await relire(sessions, cas.modele) == []

    passerelle.jour_vide = None
    await lire(sessions, cas, jour, fin, avec_cache=False)
    passerelle.appels.assert_awaited_once_with(PDL, jour.isoformat(), fin.isoformat(), use_cache=False)
    verifier_lignes(await relire(sessions, cas.modele), cas, jour, 1, {passerelle.valeur})

    passerelle.appels.reset_mock()
    donnees = await lire(sessions, cas, jour, fin)
    passerelle.appels.assert_not_awaited()
    assert donnees["_from_local_cache"] is True
    assert donnees["grandeur"][0]["points"] == [{"d": jour.isoformat(), "v": str(passerelle.valeur)}]
    verifier_lignes(await relire(sessions, cas.modele), cas, jour, 1, {passerelle.valeur})


async def test_seul_le_point_valide_du_jour_est_ecrit(sessions, monkeypatch):
    passerelle = fausse_passerelle(monkeypatch, CONSO_COURBE)
    passerelle.mesures = [
        {"d": f"{AUJOURDHUI} 00:00:00", "v": None, "p": "PT30M"},
        {"d": "date illisible", "v": "200", "p": "PT30M"},
        {"d": f"{AUJOURDHUI} 01:00:00", "v": "illisible", "p": "PT30M"},
        {"d": f"{AUJOURDHUI} 00:30:00", "v": "300", "p": "PT30M"},
    ]
    await lire(sessions, CONSO_COURBE, AUJOURDHUI, AUJOURDHUI + JOUR)
    lignes = await relire(sessions, ConsumptionData)
    assert [(r.usage_point_id, r.date, r.granularity, r.interval_start, r.value) for r in lignes] == [
        (PDL, AUJOURDHUI, COURBE, "00:30", 300)
    ]


LOTS = [
    Lecture(enedis_client.get_consumption_detail_batch, ConsumptionData, COURBE, "CONS"),
    Lecture(enedis_client.get_production_detail_batch, ProductionData, COURBE, "PROD"),
]


@pytest.mark.parametrize("avec_cache", [True, False], ids=["avec-cache", "sans-cache"])
@pytest.mark.parametrize("retire", [True, False], ids=["retire", "garde"])
@pytest.mark.parametrize(
    "cas",
    [CONSO_JOUR, PROD_JOUR, CONSO_COURBE, PROD_COURBE, *LOTS],
    ids=["conso-jour", "prod-jour", "conso-courbe", "prod-courbe", "conso-lots", "prod-lots"],
)
async def test_pdl_partage_retire_pendant_la_lecture(sessions, monkeypatch, cas, retire, avec_cache):
    """Partage retiré pendant l'attente de la passerelle : les relevés d'un tiers ne reviennent pas après la purge."""
    controle = enedis_client.verify_pdl_ownership
    nom = cas.route.__name__.removesuffix("_batch")
    passerelle = fausse_passerelle(monkeypatch, cas._replace(route=getattr(enedis_client, nom)))
    monkeypatch.setattr(enedis_client, "verify_pdl_ownership", controle)
    utilisateur = User(id="local", email="local@example.org", client_id="cli_essai", hashed_password="x", client_secret="x")
    async with sessions.begin() as session:
        session.add(utilisateur)
    async with sessions.begin() as session:
        session.add(Pdl(user_id="local", usage_point_id=PDL, is_active=True, shared_owner_id="proprietaire"))

    repondre = passerelle.appels.side_effect

    async def retirer_puis_repondre(*args, **kwargs):
        if retire:
            async with sessions() as session:
                service = sync.SyncService.__new__(sync.SyncService)
                service.db = session
                await service.purge_pdl(PDL)
                await session.commit()
        return await repondre(*args, **kwargs)

    passerelle.appels.side_effect = retirer_puis_repondre
    debut = AUJOURDHUI - 5 * JOUR
    async with sessions() as session:
        reponse = await cas.route(
            usage_point_id=PDL,
            start=debut.isoformat(),
            end=AUJOURDHUI.isoformat(),
            use_cache=avec_cache,
            current_user=utilisateur,
            db=session,
        )
    assert reponse.success, reponse.error
    passerelle.appels.assert_awaited()
    lignes = await relire(sessions, cas.modele)
    if retire:
        assert lignes == []
    else:
        verifier_lignes(lignes, cas, debut, 5, {passerelle.valeur})


@pytest.mark.parametrize("cas", [CONSO_COURBE, LOTS[0], CONSO_JOUR], ids=["courbe", "lots", "quotidien"])
async def test_capteurs_hc_hp_tempo_apres_une_lecture(sessions, monkeypatch, cas):
    """Symptôme de l'issue #302 : les capteurs HC/HP se remplissent dès que la courbe est lue, jamais du quotidien."""
    nom = cas.route.__name__.removesuffix("_batch")
    fausse_passerelle(monkeypatch, cas._replace(route=getattr(enedis_client, nom)))
    exporteur = HomeAssistantExporter({"mqtt_broker": "mqtt.local"})
    contrat = (TariffProfile("TEMPO"), [(22 * 60, 6 * 60)], None)
    monkeypatch.setattr(exporteur, "_get_pdl_contract_info", AsyncMock(return_value=contrat))

    await lire(sessions, cas, AUJOURDHUI - 5 * JOUR)

    async with sessions() as session:
        capteurs = await exporteur._get_hp_hc_summary(session, PDL, AUJOURDHUI)
    if cas is CONSO_JOUR:
        assert capteurs is None
        return
    # 300 W toute la journée : 16 h pleines et 8 h creuses
    assert capteurs["yesterday_hp_kwh"] == pytest.approx(4.8)
    assert capteurs["yesterday_hc_kwh"] == pytest.approx(2.4)


@pytest.mark.parametrize("premier", ["purge", "ecriture"])
async def test_retrait_du_partage_au_moment_de_l_ecriture(sessions, monkeypatch, caplog, premier):
    """Retrait et écriture se croisent : l'un attend l'autre, aucun relevé du tiers ne survit au retrait."""
    controle = enedis_client.verify_pdl_ownership
    fausse_passerelle(monkeypatch, CONSO_COURBE)
    monkeypatch.setattr(enedis_client, "verify_pdl_ownership", controle)
    utilisateur = User(id="local", email="local@example.org", client_id="cli_essai", hashed_password="x", client_secret="x")
    async with sessions.begin() as session:
        session.add(utilisateur)
    async with sessions.begin() as session:
        session.add(Pdl(user_id="local", usage_point_id=PDL, is_active=True, shared_owner_id="proprietaire"))
    debut = AUJOURDHUI - 5 * JOUR
    async with sessions.begin() as session:
        # Des relevés déjà en base : la purge et l'écriture visent aussi les mêmes lignes
        await sync.upsert_energy(session, ConsumptionData, points(debut, AUJOURDHUI, COURBE, 1), PDL, COURBE)

    purge_faite = asyncio.Event()

    async def purger(attente=0.0):
        async with sessions() as session:
            service = sync.SyncService.__new__(sync.SyncService)
            service.db = session
            await service.purge_pdl(PDL)
            purge_faite.set()
            await asyncio.sleep(attente)
            await session.commit()

    async def ecrire():
        async with sessions() as session:
            await enedis_client._persist_energy(
                session, utilisateur, ConsumptionData, PDL, points(debut, AUJOURDHUI, COURBE, 300), COURBE
            )

    if premier == "purge":
        purge = asyncio.create_task(purger(attente=0.5))
        await purge_faite.wait()
        await ecrire()
    else:
        upsert, retraits = enedis_client.upsert_energy, []

        async def purger_puis_ecrire(*args, **kwargs):
            retraits.append(asyncio.create_task(purger()))
            await asyncio.sleep(0.5)
            return await upsert(*args, **kwargs)

        monkeypatch.setattr(enedis_client, "upsert_energy", purger_puis_ecrire)
        await ecrire()
        [purge] = retraits
    await purge

    assert erreurs_ecriture(caplog) == [], "ni interblocage ni attente dépassée"
    assert await relire(sessions, Pdl) == []
    assert await relire(sessions, ConsumptionData) == []


async def test_points_illisibles_ne_gardent_pas_le_verrou(sessions, monkeypatch):
    """Rien à écrire : le verrou pris pour l'écriture tombe quand même, avant l'appel suivant à la passerelle."""
    async with sessions.begin() as session:
        session.add(User(id="local", email="local@example.org", client_id="cli_essai", hashed_password="x", client_secret="x"))
    async with sessions.begin() as session:
        session.add(Pdl(user_id="local", usage_point_id=PDL, is_active=True))
    async with sessions() as session:
        utilisateur = await session.get_one(User, "local")
        await enedis_client._persist_energy(session, utilisateur, ConsumptionData, PDL, [{"d": "illisible", "v": "1"}], COURBE)
        assert not session.in_transaction()


@pytest.mark.parametrize("avec_cache", [True, False], ids=["avec-cache", "sans-cache"])
async def test_une_ecriture_ratee_n_empeche_pas_les_suivantes(sessions, monkeypatch, caplog, avec_cache):
    """Le rollback expire l'utilisateur, chargé par la session de la route : les blocs suivants s'écrivent quand même."""
    controle = enedis_client.verify_pdl_ownership
    passerelle = fausse_passerelle(monkeypatch, CONSO_COURBE)
    monkeypatch.setattr(enedis_client, "verify_pdl_ownership", controle)
    async with sessions.begin() as session:
        session.add(User(id="local", email="local@example.org", client_id="cli_essai", hashed_password="x", client_secret="x"))
    async with sessions.begin() as session:
        session.add(Pdl(user_id="local", usage_point_id=PDL, is_active=True))

    ecrire = enedis_client.upsert_energy
    essais = []

    async def echouer_une_fois(*args, **kwargs):
        essais.append(1)
        if len(essais) == 1:
            raise RuntimeError("database is locked")
        return await ecrire(*args, **kwargs)

    monkeypatch.setattr(enedis_client, "upsert_energy", echouer_une_fois)
    debut = AUJOURDHUI - 21 * JOUR
    async with sessions() as session:
        reponse = await enedis_client.get_consumption_detail_batch(
            usage_point_id=PDL,
            start=debut.isoformat(),
            end=AUJOURDHUI.isoformat(),
            use_cache=avec_cache,
            current_user=await session.get_one(User, "local"),
            db=session,
        )
    assert reponse.success, reponse.error
    assert len(reponse.data["grandeur"][0]["points"]) == 21 * 48
    # Le premier bloc de 7 jours est perdu, les deux autres sont en base
    assert len(erreurs_ecriture(caplog)) == 1, erreurs_ecriture(caplog)
    lignes = await relire(sessions, ConsumptionData)
    verifier_lignes(lignes, CONSO_COURBE, debut + 7 * JOUR, 14, {passerelle.valeur})
