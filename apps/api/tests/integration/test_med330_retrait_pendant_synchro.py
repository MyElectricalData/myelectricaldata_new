"""MED-330, retrait d'un PDL partagé pendant une synchronisation ou une lecture de page."""

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from functools import partial

import httpx
import pytest
from fastapi import BackgroundTasks
from sqlalchemy import event, func, select, update
from sqlalchemy.exc import PendingRollbackError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.adapters.enedis_format import build_measure
from src.adapters.myelectricaldata import RateLimitExceededError
from src.models import PDL, Base, User
from src.models.client_mode import (
    AddressData,
    ConfirmedEmptyDay,
    ConsumptionData,
    ContractData,
    DataGranularity,
    MaxPowerData,
    ProductionData,
    SyncStatus,
)
from src.models.database import make_engine
from src.routers import enedis_client
from src.routers import sync as routes_sync
from src.services import sync
from src.services.client_auth import get_or_create_local_user
from src.services.exporters import HomeAssistantExporter, VictoriaMetricsExporter, victoriametrics
from tests.unit.postgres_reel import postgres_url  # noqa: F401

TIERS = "99999999999991"
COMPTE = "99999999999992"
TABLES = (PDL, ConsumptionData, ProductionData, MaxPowerData, SyncStatus, ContractData, AddressData, ConfirmedEmptyDay)
APPELS = {
    "get_contract": "contract",
    "get_address": "address",
    "get_consumption_daily": "consumption_daily",
    "get_consumption_detail": "consumption_detail",
    "get_consumption_max_power": "max_power",
    "get_production_daily": "production_daily",
    "get_production_detail": "production_detail",
}
RETIRE = "skipped (PDL retiré)"
JOURS = 5  # Inclut des jours assez anciens pour ConfirmedEmptyDay.


@pytest.fixture(params=["sqlite", "postgres"])
def sessions(request, tmp_path) -> async_sessionmaker[AsyncSession]:
    # postgres_url démarre sa propre boucle asyncio.
    if request.param == "postgres":
        url = request.getfixturevalue("postgres_url")
    else:
        url = f"sqlite+aiosqlite:///{tmp_path / 'client.db'}"
    return async_sessionmaker(make_engine(url), expire_on_commit=False)


@pytest.fixture(autouse=True)
async def base_vide(sessions, monkeypatch):
    monkeypatch.setattr(sync, "MAX_DAILY_DAYS", JOURS)
    monkeypatch.setattr(sync, "MAX_DETAILED_DAYS", JOURS)
    monkeypatch.setattr(sync, "_quota_blocked_until", None)
    monkeypatch.setattr(sync, "_daily_upsert_effective", None)
    monkeypatch.setattr(sync, "_pdl_list_cache", None)
    monkeypatch.setattr(enedis_client, "_detail_chunk_backoff", {})
    monkeypatch.setattr(routes_sync, "async_session_maker", sessions)
    moteur = sessions.kw["bind"]
    try:
        async with moteur.begin() as connexion:
            if moteur.dialect.name == "postgresql":
                await connexion.run_sync(Base.metadata.drop_all)
            await connexion.run_sync(Base.metadata.create_all)
        yield
    finally:
        await moteur.dispose()


def donnees(appel, pdl, debut, fin, vide):
    if appel == "get_contract":
        return {"situation_contrat": [{"subscribed_power": "6 kVA"}]}
    if appel == "get_address":
        return {"address": {"postal_code_city": "59000 LILLE"}}

    courbe = appel.endswith("_detail")
    puissance = appel == "get_consumption_max_power"
    points = []
    jour = date.fromisoformat(debut)
    while not vide and jour < date.fromisoformat(fin):
        if courbe:
            points.append({"d": f"{jour} 12:30:00", "v": "300", "p": "PT30M"})
        elif puissance:
            points.append({"d": f"{jour} 19:15:00", "v": "4300"})
        else:
            points.append({"d": jour.isoformat(), "v": "7200"})
        jour += timedelta(days=1)
    return build_measure(
        pdl,
        debut,
        fin,
        points,
        grandeur_metier="PROD" if "production" in appel else "CONS",
        grandeur_physique="PMA" if puissance else "PA" if courbe else "EA",
        unite="VA" if puissance else "W" if courbe else "Wh",
        pas=None if courbe else "P1D",
    )


class Passerelle:
    def __init__(self):
        self.proprietaires = {}
        self.strict = False
        self.appels = {TIERS: [], COMPTE: []}
        self.pendant = {}
        self.reponses = {}
        for appel in APPELS:
            setattr(self, appel, partial(self.lire, appel))

    def set_shared_owners(self, owners):
        self.proprietaires = dict(owners)

    async def get_shared_pdls(self):
        return [{"usage_point_id": TIERS, "owner_id": "proprietaire", "has_production": True}]

    async def get_usage_points(self):
        return {"usage_points": [{"usage_point_id": COMPTE, "has_consumption": True}]}

    async def lire(self, appel, usage_point_id, debut=None, fin=None, use_cache=True):
        self.appels[usage_point_id].append(appel)
        # L'appel en vol est déjà autorisé. Seuls les suivants perdent le propriétaire.
        if self.strict and usage_point_id == TIERS and TIERS not in self.proprietaires:
            requete = httpx.Request("GET", f"https://passerelle.invalid/{appel}/{TIERS}")
            httpx.Response(403, request=requete).raise_for_status()
        action = self.pendant.pop((usage_point_id, appel), None)
        if action:
            await action()
        reponse = self.reponses.get(appel)
        if reponse == "erreur":
            return {"success": False, "data": None, "error": {"code": "NO_DATA"}}
        return {"success": True, "data": donnees(appel, usage_point_id, debut, fin, reponse == "vide")}


@pytest.fixture
def passerelle(monkeypatch):
    adaptateur = Passerelle()
    monkeypatch.setattr(sync, "get_med_adapter", lambda: adaptateur)
    monkeypatch.setattr(enedis_client, "get_med_adapter", lambda: adaptateur)
    return adaptateur


@pytest.fixture
async def partage(sessions, passerelle):
    async with sessions() as db:
        utilisateur = await get_or_create_local_user(db)
        await sync.SyncService(db).select_shared_pdl(TIERS, utilisateur.id)
    assert passerelle.proprietaires == {TIERS: "proprietaire"}
    return utilisateur


async def retirer(sessions):
    async with sessions() as db:
        assert await sync.SyncService(db).unselect_shared_pdl(TIERS)


async def compter(sessions, pdl):
    async with sessions() as db:
        return {
            table.__name__: await db.scalar(select(func.count()).select_from(table).where(table.usage_point_id == pdl))
            for table in TABLES
        }


async def verifier_purge(sessions, appels=None):
    lignes = await compter(sessions, TIERS)
    restes = {nom: n for nom, n in lignes.items() if n}
    suite = f", appels après retrait {appels}" if appels is not None else ""
    assert not restes and not appels, f"PDL {TIERS}, lignes restantes {restes}{suite}"


def verifier_sans_erreur(bilan):
    erreurs = {k: v for k, v in bilan.items() if isinstance(v, str) and v.startswith(("error:", "rate_limited:"))}
    assert not erreurs, f"Erreurs de synchronisation {erreurs}"


async def synchroniser(sessions):
    try:
        async with sessions() as db:
            return await sync.SyncService(db).sync_pdl(TIERS)
    except PendingRollbackError:
        # Si la mise à jour du statut purgé a échoué, contrôler les mesures déjà commitées.
        await verifier_purge(sessions)
        raise


async def verifier_interruption(sessions, passerelle, appel):
    bilan = await synchroniser(sessions)
    appels = passerelle.appels[TIERS]
    assert appel in appels and TIERS not in passerelle.proprietaires, f"Retrait non exécuté pendant {appel}"
    await verifier_purge(sessions, appels[appels.index(appel) + 1 :])
    verifier_sans_erreur(bilan)
    mesures = list(APPELS.values())
    for cle in mesures[mesures.index(APPELS[appel]) :]:
        assert bilan[cle] == RETIRE, f"{cle} après retrait pendant {appel}, bilan {bilan}"


@pytest.mark.parametrize("strict", [False, True], ids=["permissif", "strict"])
@pytest.mark.parametrize("appel", APPELS)
async def test_retrait_pendant_la_synchro(sessions, passerelle, partage, appel, strict):
    passerelle.strict = strict
    passerelle.pendant[TIERS, appel] = partial(retirer, sessions)
    await verifier_interruption(sessions, passerelle, appel)


async def test_retrait_au_premier_lot_de_la_derniere_courbe(sessions, passerelle, partage, monkeypatch):
    # La passerelle limite une courbe à sept jours. Le huitième ne doit plus être demandé.
    monkeypatch.setattr(sync, "MAX_DETAILED_DAYS", 8)
    appel = "get_production_detail"
    passerelle.pendant[TIERS, appel] = partial(retirer, sessions)
    await verifier_interruption(sessions, passerelle, appel)


@pytest.mark.parametrize("reponse", ["vide", "erreur"])
async def test_retrait_sans_point_a_ecrire(sessions, passerelle, partage, reponse):
    appel = "get_consumption_daily"
    passerelle.reponses[appel] = reponse
    passerelle.pendant[TIERS, appel] = partial(retirer, sessions)
    await verifier_interruption(sessions, passerelle, appel)


async def verifier_conso_compte(sessions):
    lignes = await compter(sessions, COMPTE)
    assert lignes["ConsumptionData"] == 2 * JOURS, lignes
    assert lignes["MaxPowerData"] == JOURS, lignes
    assert lignes["ContractData"] == lignes["AddressData"] == 1, lignes


@pytest.mark.parametrize("pendant", [TIERS, COMPTE], ids=["pendant-son-tour", "avant-son-tour"])
async def test_retrait_dans_sync_all(sessions, passerelle, partage, pendant):
    async with sessions.begin() as db:
        db.add(PDL(user_id=partage.id, usage_point_id=COMPTE, is_active=True))
    passerelle.strict = True
    passerelle.pendant[pendant, "get_contract"] = partial(retirer, sessions)
    async with sessions() as db:
        bilan = await sync.SyncService(db).sync_all()

    assert TIERS not in passerelle.proprietaires
    await verifier_conso_compte(sessions)
    appels = passerelle.appels[TIERS]
    if pendant == TIERS:
        assert appels[:1] == ["get_contract"]
        appels = appels[1:]
    await verifier_purge(sessions, appels)
    assert bilan["errors"] == []
    assert bilan["success"] is True


async def test_retrait_avant_la_tache_de_fond(sessions, passerelle):
    taches = BackgroundTasks()
    async with sessions() as db:
        reponse = await routes_sync.select_shared_pdl(TIERS, taches, db)
    assert reponse["success"] and taches.tasks
    await retirer(sessions)
    await taches()
    await verifier_purge(sessions, passerelle.appels[TIERS])


async def test_retrait_pendant_attente_du_reessai(sessions, passerelle, partage, monkeypatch):
    async def refuser():
        raise RateLimitExceededError(reason="queue_full", retry_at=datetime.now(UTC) + timedelta(seconds=2))

    async def attendre(secondes):
        await retirer(sessions)

    monkeypatch.setattr(sync.settings, "SYNC_SHORT_REFUSAL_RETRY", True)
    monkeypatch.setattr(sync, "_short_refusal_sleep", attendre)
    passerelle.pendant[TIERS, "get_consumption_daily"] = refuser
    await verifier_interruption(sessions, passerelle, "get_consumption_daily")


@pytest.mark.parametrize("appel", APPELS)
@pytest.mark.parametrize("erreur", ["quota", "timeout", "refus_403"])
async def test_retrait_pendant_un_appel_qui_echoue(sessions, passerelle, partage, appel, erreur):
    """L'erreur ne doit ni cacher le retrait, ni relire un statut purgé."""

    async def retirer_puis_echouer():
        await retirer(sessions)
        if erreur == "quota":
            raise RateLimitExceededError(reason="hourly_limit", retry_at=datetime.now(UTC) + timedelta(minutes=30))
        if erreur == "timeout":
            raise httpx.ReadTimeout("")
        requete = httpx.Request("GET", "https://passerelle.invalid")
        httpx.Response(403, request=requete).raise_for_status()

    passerelle.pendant[TIERS, appel] = retirer_puis_echouer
    bilan = await synchroniser(sessions)
    appels = passerelle.appels[TIERS]
    await verifier_purge(sessions, appels[appels.index(appel) + 1 :])
    if erreur == "quota" and appel in ("get_contract", "get_address"):
        # Un vrai quota vaut pour les PDL suivants : il reste au bilan
        assert bilan[APPELS[appel]].startswith("rate_limited:"), bilan
    else:
        verifier_sans_erreur(bilan)
        assert bilan[APPELS[appel]] == RETIRE, bilan
    assert bilan["production_detail"] == RETIRE, bilan


@pytest.mark.parametrize("appel", ["get_contract", "get_address"])
async def test_quota_pendant_le_retrait_garde_son_heure_de_reprise(sessions, passerelle, partage, appel):
    """Sans elle, tous les PDL seraient suspendus jusqu'à minuit UTC (MED-131)."""
    reprise = datetime.now(UTC) + timedelta(minutes=30)

    async def retirer_puis_refuser():
        await retirer(sessions)
        raise RateLimitExceededError(reason="hourly_limit", retry_at=reprise)

    passerelle.pendant[TIERS, appel] = retirer_puis_refuser
    async with sessions() as db:
        bilan = await sync.SyncService(db).sync_all()
    assert bilan["pdls"][TIERS]["production_detail"] == RETIRE, bilan
    assert sync._quota_blocked_until == reprise
    await verifier_purge(sessions)


async def test_retire_puis_choisi_de_nouveau(sessions, passerelle, partage):
    """L'ancien passage s'arrête : le nouveau choix a sa propre ligne et sa propre synchro."""

    async def rechoisir():
        await retirer(sessions)
        async with sessions() as db:
            await sync.SyncService(db).select_shared_pdl(TIERS, partage.id)

    passerelle.pendant[TIERS, "get_consumption_detail"] = rechoisir
    bilan = await synchroniser(sessions)
    verifier_sans_erreur(bilan)
    assert bilan["consumption_detail"] == bilan["production_detail"] == RETIRE, bilan
    lignes = await compter(sessions, TIERS)
    assert lignes.pop("PDL") == 1 and not any(lignes.values()), lignes
    passerelle.appels[TIERS].clear()
    verifier_sans_erreur(await synchroniser(sessions))
    assert passerelle.appels[TIERS] == list(APPELS)


async def test_retrait_avant_le_passage_manuel(sessions, passerelle, partage):
    taches = BackgroundTasks()
    async with sessions() as db:
        await routes_sync.trigger_sync_pdl(TIERS, taches, db)
    await retirer(sessions)
    await taches()
    await verifier_purge(sessions, passerelle.appels[TIERS])


@pytest.mark.parametrize("route", [enedis_client.get_contract, enedis_client.get_address, enedis_client.get_max_power])
async def test_retrait_pendant_une_lecture_de_page(sessions, passerelle, partage, route):
    appel = route.__name__
    plage = {}
    if route is enedis_client.get_max_power:
        appel = "get_consumption_max_power"
        fin = date.today()
        plage = {"start": (fin - timedelta(days=JOURS)).isoformat(), "end": fin.isoformat()}
    passerelle.pendant[TIERS, appel] = partial(retirer, sessions)
    async with sessions() as db:
        await route(usage_point_id=TIERS, use_cache=True, current_user=partage, db=db, **plage)
    assert passerelle.appels[TIERS] == [appel]
    await verifier_purge(sessions)


async def test_pdl_du_compte_sans_ligne_locale(sessions, passerelle):
    """Issue #234, la liste du compte suffit pour synchroniser la consommation."""
    assert (await compter(sessions, COMPTE))["PDL"] == 0
    async with sessions() as db:
        bilan = await sync.SyncService(db).sync_all()
    assert bilan["success"], bilan["errors"]
    await verifier_conso_compte(sessions)


async def test_partage_conserve(sessions, passerelle, partage):
    passerelle.strict = True
    bilan = await synchroniser(sessions)
    verifier_sans_erreur(bilan)
    assert passerelle.appels[TIERS] == list(APPELS)
    lignes = await compter(sessions, TIERS)
    assert lignes["PDL"] == lignes["ContractData"] == lignes["AddressData"] == 1, lignes
    assert lignes["SyncStatus"] == 5 and lignes["MaxPowerData"] == JOURS, lignes
    async with sessions() as db:
        for modele in (ConsumptionData, ProductionData):
            mesures = await db.scalars(select(modele.granularity).where(modele.usage_point_id == TIERS))
            valeurs = mesures.all()
            assert valeurs.count(DataGranularity.DAILY) == JOURS, lignes
            assert valeurs.count(DataGranularity.DETAILED) == JOURS, lignes


async def test_autre_ecriture_possible_pendant_chaque_appel(sessions, passerelle, partage):
    """MED-194, une autre session doit pouvoir commiter pendant l'attente de la passerelle."""
    commits = []

    async def ecrire(appel):
        async with asyncio.timeout(5):
            async with sessions.begin() as db:
                await db.execute(update(User).where(User.id == partage.id).values(email_verified=True))
        commits.append(appel)

    for appel in APPELS:
        passerelle.pendant[TIERS, appel] = partial(ecrire, appel)
    bilan = await synchroniser(sessions)
    assert commits == list(APPELS), f"Écritures concurrentes terminées en moins de 5 s {commits}, bilan {bilan}"
    verifier_sans_erreur(bilan)


@pytest.mark.parametrize("premier", ["purge", "ecriture"])
async def test_retrait_au_moment_de_l_ecriture(sessions, passerelle, partage, monkeypatch, caplog, premier):
    """La première transaction laisse la seconde tenter d'écrire avant son commit."""
    lancer_purge = asyncio.Event()
    purge_terminee = asyncio.Event()
    premiere_ecriture = asyncio.Event()
    seconde_ecriture = asyncio.Event()

    @event.listens_for(sessions.kw["bind"].sync_engine, "before_cursor_execute")
    def observer(conn, cursor, statement, parameters, context, executemany):
        if premiere_ecriture.is_set() and (
            context.isinsert or context.isupdate or context.isdelete or "FOR UPDATE" in statement
        ):
            seconde_ecriture.set()

    async with sessions() as synchro, sessions() as purge:
        premiere = purge if premier == "purge" else synchro
        commit = premiere.commit

        async def laisser_ecrire():
            monkeypatch.setattr(premiere, "commit", commit)
            await premiere.flush()
            premiere_ecriture.set()
            lancer_purge.set()
            await seconde_ecriture.wait()
            await commit()
            if premier == "ecriture":
                # La purge prend la suite avant que la synchro ne passe à la mesure suivante.
                await purge_terminee.wait()

        async def croiser():
            # Le statut est déjà en base. Le prochain commit porte sur la purge ou les relevés.
            monkeypatch.setattr(premiere, "commit", laisser_ecrire)
            if premier == "purge":
                lancer_purge.set()
                await premiere_ecriture.wait()

        async def retirer_en_parallele():
            await lancer_purge.wait()
            retire = await sync.SyncService(purge).unselect_shared_pdl(TIERS)
            purge_terminee.set()
            return retire

        passerelle.pendant[TIERS, "get_consumption_daily"] = croiser
        async with asyncio.timeout(10), asyncio.TaskGroup() as groupe:
            retrait = groupe.create_task(retirer_en_parallele())
            passage = groupe.create_task(sync.SyncService(synchro).sync_pdl(TIERS))

    assert retrait.result() and seconde_ecriture.is_set()
    await verifier_purge(sessions)
    verifier_sans_erreur(passage.result())
    assert "deadlock" not in caplog.text.lower() and "database is locked" not in caplog.text.lower()


# L'export construit toutes ses lignes puis les envoie à la fin : rien d'un partage retiré entre-temps ne doit partir
def identifiant(ligne):
    return next((pdl for pdl in (TIERS, COMPTE) if pdl in ligne), None)


@pytest.mark.parametrize("retire", [True, False], ids=["retire", "garde"])
async def test_export_avec_retrait_avant_l_envoi(sessions, partage, monkeypatch, retire):
    hier = date.today() - timedelta(days=1)
    async with sessions.begin() as db:
        # Un PDL du compte sans ligne locale (#234) reste exporté : seul un partage disparu est retiré
        for pdl in (TIERS, COMPTE):
            db.add(ConsumptionData(usage_point_id=pdl, date=hier, granularity=DataGranularity.DAILY, value=7200))
    envoyees = []

    async def envoyer(self, lignes, **_):
        envoyees.extend(lignes)

    construire = VictoriaMetricsExporter._build_stats_lines

    async def retirer_puis_construire(self, *args, **kwargs):
        monkeypatch.setattr(VictoriaMetricsExporter, "_build_stats_lines", construire)
        if retire:
            await retirer(sessions)
        return await construire(self, *args, **kwargs)

    monkeypatch.setattr(VictoriaMetricsExporter, "_send_lines", envoyer)
    monkeypatch.setattr(VictoriaMetricsExporter, "_build_stats_lines", retirer_puis_construire)

    async with sessions() as db:
        bilan = await VictoriaMetricsExporter({"url": "http://faux.invalid"}).run_full_export(
            db, [TIERS, COMPTE], export_consumption=True, export_production=True, export_detailed=True
        )

    assert bilan["errors"] == []
    cites = {identifiant(ligne) for ligne in envoyees}
    assert COMPTE in cites, "Le PDL du compte doit rester exporté"
    series = bilan["export_state"]["series"]
    if retire:
        assert TIERS not in cites, f"{sum(TIERS in ligne for ligne in envoyees)} lignes du tiers envoyées après la purge"
        # Sans cela, un partage choisi de nouveau reprendrait au curseur et perdrait son historique
        assert not [s for s in series if s.startswith(TIERS)], series
        assert bilan["consumption"] == 1, bilan
    else:
        assert TIERS in cites and [s for s in series if s.startswith(TIERS)], series


@pytest.mark.parametrize("retire", [True, False], ids=["retire", "garde"])
async def test_reprise_d_historique_avec_retrait_avant_l_envoi(sessions, partage, monkeypatch, retire):
    async with sessions.begin() as db:
        for pdl in (TIERS, COMPTE):
            db.add(ConsumptionData(
                usage_point_id=pdl, date=date.today() - timedelta(days=1), granularity=DataGranularity.DAILY, value=7200
            ))
    envoyees = []

    async def envoyer(self, lignes, **_):
        envoyees.extend(lignes)

    lire_tarif = VictoriaMetricsExporter._hchp_tariff

    async def retirer_puis_lire(self, *args):
        monkeypatch.setattr(VictoriaMetricsExporter, "_hchp_tariff", lire_tarif)
        if retire:
            await retirer(sessions)
        return await lire_tarif(self, *args)

    monkeypatch.setattr(VictoriaMetricsExporter, "_send_lines", envoyer)
    monkeypatch.setattr(VictoriaMetricsExporter, "_hchp_tariff", retirer_puis_lire)
    async with sessions() as db:
        bilan = await VictoriaMetricsExporter({"url": "http://faux.invalid"}).run_backfill(db, [TIERS, COMPTE])
    assert bilan["errors"] == []
    assert {identifiant(ligne) for ligne in envoyees} == ({COMPTE} if retire else {TIERS, COMPTE})
    assert bilan["consumption"] == (1 if retire else 2), bilan


@pytest.mark.parametrize("passage", ["export", "reprise"])
async def test_retrait_entre_deux_lots_de_l_envoi(sessions, partage, monkeypatch, passage):
    async with sessions.begin() as db:
        # Deux jours par PDL : avec des lots d'une ligne, il en reste du tiers après le premier lot
        for pdl in (TIERS, COMPTE):
            for n in (1, 2):
                db.add(ConsumptionData(
                    usage_point_id=pdl, date=date.today() - timedelta(days=n),
                    granularity=DataGranularity.DAILY, value=7200,
                ))
    envoyes, retire = [], []

    async def recevoir(client, url, *, content, **kwargs):
        envoyes.append((bool(retire), content))
        return httpx.Response(204, request=httpx.Request("POST", url))

    async def pause_avec_retrait(_secondes):
        # Au premier lot du tiers parti : les lignes globales (Tempo) passent avant celles des PDL
        if not retire and any(TIERS in ligne for _, ligne in envoyes):
            await retirer(sessions)
            retire.append(True)

    monkeypatch.setattr(victoriametrics, "BATCH_SIZE", 1)
    monkeypatch.setattr(victoriametrics, "_sleep", pause_avec_retrait)
    monkeypatch.setattr(httpx.AsyncClient, "post", recevoir)
    async with sessions() as db:
        exporteur = VictoriaMetricsExporter({"url": "http://faux.invalid"})
        if passage == "export":
            bilan = await exporteur.run_full_export(
                db, [TIERS, COMPTE], export_consumption=True, export_production=True, export_detailed=True
            )
        else:
            bilan = await exporteur.run_backfill(db, [TIERS, COMPTE])

    assert bilan["errors"] == []
    avant = [ligne for purge, ligne in envoyes if not purge]
    apres = [ligne for purge, ligne in envoyes if purge]
    assert sum(TIERS in ligne for ligne in avant) == 1, envoyes
    assert not [ligne for ligne in apres if TIERS in ligne], f"Lots du tiers envoyés après la purge : {apres}"
    assert sum(identifiant(ligne) == COMPTE and "electricity_consumption" in ligne for ligne in apres) == 2, apres
    assert all(ligne for ligne in apres), "Aucun lot vide"
    assert bilan["batches"] == len(envoyes), bilan
    if passage == "export":
        assert not [s for s in bilan["export_state"]["series"] if s.startswith(TIERS)], bilan["export_state"]


class FauxHomeAssistant:
    """WebSocket de Home Assistant : accepte tout, retire le partage au premier lot du tiers, note les envois"""

    def __init__(self, sessions):
        self.sessions = sessions
        self.reponses = []
        self.envois = []  # (après la purge, statistic_id)
        self.retire = False

    async def __aenter__(self):
        # Chaque connexion commence par la demande d'authentification (l'import en ouvre plusieurs, MED-328)
        self.reponses = [{"type": "auth_required"}]
        return self

    async def __aexit__(self, *_):
        return None

    async def send(self, brut):
        message = json.loads(brut)
        if message["type"] == "auth":
            self.reponses.append({"type": "auth_ok", "ha_version": "2026.1.0"})
            return
        if message["type"] == "recorder/import_statistics":
            serie = message["metadata"]["statistic_id"]
            self.envois.append((self.retire, serie))
            if not self.retire and TIERS in serie:
                await retirer(self.sessions)
                self.retire = True
        self.reponses.append({"id": message["id"], "type": "result", "success": True, "result": []})

    async def recv(self):
        return json.dumps(self.reponses.pop(0))


@pytest.mark.parametrize("avec_progression", [False, True], ids=["planifie", "avec-progression"])
async def test_import_home_assistant_arrete_au_retrait(sessions, partage, monkeypatch, avec_progression):
    hier = date.today() - timedelta(days=1)
    async with sessions.begin() as db:
        for pdl in (TIERS, COMPTE):
            db.add_all(
                ConsumptionData(
                    usage_point_id=pdl, date=hier, granularity=DataGranularity.DETAILED,
                    interval_start=f"{heure:02d}:00", value=300, raw_data={"p": "PT30M"},
                )
                for heure in range(3)
            )
    faux = FauxHomeAssistant(sessions)
    monkeypatch.setattr(HomeAssistantExporter, "_ws_connect", lambda self: faux)
    exporteur = HomeAssistantExporter({"ha_url": "http://faux.invalid", "ha_token": "t"})
    options = {"clear_first": False, "sync_delay_ms": 0, "chunk_size": 1}

    async with sessions() as db:
        if avec_progression:
            async def progression(_evenement):
                return None

            bilan = await exporteur.import_statistics_with_progress(
                db, [TIERS, COMPTE], progress_callback=progression, **options
            )
        else:
            bilan = await exporteur.import_statistics(db, [TIERS, COMPTE], **options)

    assert bilan["success"] and bilan["errors"] == [], bilan
    apres = [serie for purge, serie in faux.envois if purge]
    assert faux.retire and not [s for s in apres if TIERS in s], f"Lots du tiers envoyés après la purge : {apres}"
    assert [s for s in apres if COMPTE in s], "Le PDL du compte doit rester importé"


@pytest.mark.parametrize("avec_progression", [False, True], ids=["planifie", "avec-progression"])
async def test_partage_retire_pendant_l_import_pas_annonce_en_jours_manquants(
    sessions, partage, monkeypatch, avec_progression
):
    """Croisement avec MED-328 : les lots arrêtés ne sont pas des jours que Home Assistant aurait refusés"""
    jours = [date.today() - timedelta(days=n) for n in range(5, 0, -1)]
    async with sessions.begin() as db:
        db.add_all(
            ConsumptionData(
                usage_point_id=pdl, date=jour, granularity=DataGranularity.DETAILED,
                interval_start="00:00", value=300, raw_data={"p": "PT30M"},
            )
            for pdl in (TIERS, COMPTE)
            for jour in jours
        )
    faux = FauxHomeAssistant(sessions)
    monkeypatch.setattr(HomeAssistantExporter, "_ws_connect", lambda self: faux)
    exporteur = HomeAssistantExporter({"ha_url": "http://faux.invalid", "ha_token": "t"})
    options = {"clear_first": False, "sync_delay_ms": 0, "chunk_size": 1}

    async with sessions() as db:
        if avec_progression:
            async def progression(_evenement):
                return None

            bilan = await exporteur.import_statistics_with_progress(
                db, [TIERS, COMPTE], progress_callback=progression, **options
            )
        else:
            bilan = await exporteur.import_statistics(db, [TIERS, COMPTE], **options)

    assert faux.retire and bilan["success"], bilan
    assert not [m for m in bilan["warnings"] if TIERS in m], bilan["warnings"]
    assert TIERS not in bilan["missing_days"] and COMPTE in bilan["missing_days"], bilan["missing_days"]
    assert bilan["day_report"]["warnings"] == [] and bilan["incomplete"] is False, bilan["day_report"]
