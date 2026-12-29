"""Trous de la revue MED-293 : lot refusé avant une bascule, offre retirée, avertissement trop tôt, perdu ou rouvert."""

import asyncio
from datetime import datetime, time
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.models.client_mode import ExportConfig
from src.routers import energy_offers
from src.routers import export as routes
from src.services.exporters.home_assistant import HomeAssistantExporter, store_series_changes
from src.services.exporters.tariff import effective_option
from src.services.sync import invalidate_pdl_list_cache

from .med293_support import DAYS, PARIS, PRM, Client, client_local as client_local, releves
from .test_med293_avertissement import attendues, config as config, heures, stocke
from .test_med293_reprise_ha import Import, Recorder, importer as importer


def series(recorder: Recorder, categorie: str) -> list[datetime]:
    prefixe = f"med293:{categorie}_{PRM}_"
    return [instant for nom, lignes in recorder.rows.items() if nom.startswith(prefixe) for instant in lignes]


@pytest.mark.parametrize("avant,apres", [("HC_HP", "TEMPO"), ("TEMPO", "HC_HP"), ("HC_NUIT_WEEKEND", "TEMPO")])
@pytest.mark.parametrize("categorie", ["consumption", "cost"])
@pytest.mark.parametrize("refus", ["hp", "hc", None])
async def test_lot_refuse_avant_la_bascule_est_rattrape(
    client: Client, importer: Import, avant: str, apres: str, categorie: str, refus: str | None
) -> None:
    """HA a accepté les heures d'une période et refusé celles de l'autre : la bascule les reprend, sans double."""
    await client.choisir(avant)
    for jour in DAYS[:8]:
        await releves(client.db, jour)
    recorder = Recorder()
    await importer(recorder, False)
    depuis = datetime.combine(DAYS[5], time(), PARIS)
    for nom, lignes in recorder.rows.items():
        if refus and nom.startswith(f"med293:{categorie}_{PRM}_") and nom.endswith(refus):
            for instant in [i for i in lignes if i >= depuis]:
                del lignes[instant]
    await client.choisir(apres)
    await releves(client.db, DAYS[8])
    for _ in range(2):
        await importer(recorder, True)
        for nom in ("consumption", "cost"):
            vues = series(recorder, nom)
            assert len(vues) == len(set(vues)), nom
            assert set(vues) == attendues(9), nom


async def test_somme_des_heures_rattrapees(client: Client, importer: Import) -> None:
    """La somme cumulée ne compte que les heures écrites, pas celles restées dans l'ancienne série."""
    await client.choisir("HC_HP")
    for jour in DAYS[:3]:
        await releves(client.db, jour)
    recorder = Recorder()
    await importer(recorder, False)
    lignes = recorder.rows[f"med293:consumption_{PRM}_hp"]
    for instant in [i for i in lignes if i >= datetime.combine(DAYS[1], time(), PARIS)]:
        del lignes[instant]
    await client.choisir("TEMPO")
    await importer(recorder, True)
    for categorie, precision in (("consumption", 0.001), ("cost", 0.0001)):
        for nom, points in recorder.rows.items():
            if not nom.startswith(f"med293:{categorie}_{PRM}_"):
                continue
            cumul = 0.0
            for instant in sorted(points):
                cumul += points[instant]["state"]
                assert points[instant]["sum"] == pytest.approx(cumul, abs=precision * 5), (nom, instant)


@pytest.mark.parametrize("offre", ["TEMPO", "HC_HP", "saisie"])
async def test_offre_retiree_rend_l_option_de_la_passerelle(client: Client, offre: str) -> None:
    """Sans attendre la synchro suivante, qui ne passe qu'au démarrage ou à la demande."""
    passerelle = "HC_HP" if offre == "saisie" else "BASE"
    await client.choisir(offre)
    await client.synchroniser(passerelle)
    await client.choisir(None)
    assert client.pdl.pricing_option == passerelle


async def test_offre_retiree_sans_liste_lue_garde_l_option(client: Client) -> None:
    await client.choisir("HC_HP")
    invalidate_pdl_list_cache()
    await client.choisir(None)
    assert client.pdl.pricing_option == "HC_HP"


async def test_offre_retiree_sur_la_passerelle_garde_l_option(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    await client.synchroniser("BASE")
    await client.choisir("TEMPO")
    monkeypatch.setattr("src.config.settings.SERVER_MODE", True)
    await client.choisir(None)
    assert client.pdl.pricing_option == "TEMPO"


async def test_offre_saisie_supprimee_rend_l_option_de_la_passerelle(client: Client) -> None:
    await client.choisir("saisie")
    await client.synchroniser("HC_HP")
    assert client.pdl.pricing_option == "BASE"
    assert (await energy_offers.delete_custom_offer("saisie", client.user, client.db)).success
    await client.db.refresh(client.pdl)
    assert (client.pdl.selected_offer_id, client.pdl.pricing_option) == (None, "HC_HP")


@pytest.mark.parametrize("option,attendu", [("TEMPO", "TEMPO"), ("HC_HP", "HC_HP"), ("BASE", "NOUVEAU"), (None, "NOUVEAU")])
def test_type_d_offre_inconnu_ne_retire_pas_une_ventilation(option: str | None, attendu: str) -> None:
    assert effective_option(option, "NOUVEAU") == attendu


async def bascule_vers_tempo(client: Client, importer: Import) -> Recorder:
    recorder = Recorder()
    await client.choisir("saisie")
    await releves(client.db, DAYS[0])
    await importer(recorder, False)
    await client.choisir("TEMPO")
    await releves(client.db, DAYS[1])
    return recorder


async def test_import_complet_avertit_malgre_quelques_points_tempo(client: Client, importer: Import) -> None:
    """Cas #294 : Tempo exporté une fois, puis Base après une synchro. Le panneau suit Base, que l'import efface."""
    recorder = await bascule_vers_tempo(client, importer)
    await importer(recorder, True)
    await client.choisir("saisie")
    await releves(client.db, DAYS[2])
    await importer(recorder, True)
    await client.choisir("TEMPO")
    assert set((await importer(recorder, False))["series_changes"]) == {PRM}
    assert not heures(recorder, "base")


async def test_import_complet_n_avertit_pas_deux_fois(client: Client, importer: Import) -> None:
    """Bascule déjà annoncée au différentiel : l'import Complet conseillé ne la réannonce pas."""
    recorder = await bascule_vers_tempo(client, importer)
    assert (await importer(recorder, True))["series_changes"]
    assert (await importer(recorder, False))["series_changes"] == {}


@pytest.mark.parametrize("methode", ["import_statistics", "import_statistics_with_progress"])
@pytest.mark.parametrize("panne", ["refus", "coupure", "coupure-ensuite"])
async def test_avertit_quand_ha_accepte_le_premier_lot(
    client: Client, importer: Import, monkeypatch: pytest.MonkeyPatch, methode: str, panne: str
) -> None:
    recorder = await bascule_vers_tempo(client, importer)
    ha = HomeAssistantExporter({"ha_url": "http://example.invalid", "ha_token": "jeton", "statistic_id_prefix": "med293"})
    monkeypatch.setattr(ha, "_ws_connect", recorder.connect)
    envoyer, acceptes = ha._ws_send_and_receive, 0

    async def en_panne(ws: Any, message: dict[str, Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal acceptes
        if message["type"] == "recorder/import_statistics" and message["stats"]:
            if panne == "refus":
                return {"success": False, "error": {"message": "refusé"}}
            if panne == "coupure" or acceptes:
                raise ConnectionError("coupé")
            acceptes += 1
        return await envoyer(ws, message, *args, **kwargs)

    monkeypatch.setattr(ha, "_ws_send_and_receive", en_panne)
    resultat = await getattr(ha, methode)(client.db, [PRM], incremental=True, sync_delay_ms=0)
    assert set(resultat.get("series_changes") or {}) == ({PRM} if panne == "coupure-ensuite" else set())
    if panne != "coupure-ensuite":
        assert set((await importer(recorder, True))["series_changes"]) == {PRM}


async def test_fermetures_simultanees(client: Client, config: ExportConfig) -> None:
    """Deux fermetures et un export en même temps : aucun avertissement fermé ne revient, aucun nouveau n'est perdu."""
    await store_series_changes(client.db, config, {"a": "A", "b": "B"})
    session = async_sessionmaker(client.db.bind, expire_on_commit=False)

    async def fermer(pdl: str) -> None:
        async with session() as db:
            await routes.dismiss_series_change("ha", pdl, db)

    async def exporter() -> None:
        async with session() as db:
            await store_series_changes(db, await db.get(ExportConfig, "ha"), {"c": "C"})

    await asyncio.gather(fermer("a"), exporter(), fermer("b"))
    client.db.expire_all()
    assert await stocke(client) == {"c": "C"}
