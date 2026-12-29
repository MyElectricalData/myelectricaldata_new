"""Option persistée par la synchro et option visible dès le choix d'une offre."""

from datetime import timedelta

import pytest

from src.config import settings
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.sync import invalidate_pdl_list_cache

from .med293_support import CROISEMENTS, DAYS, PRM, Client, Horloge, client_local as client_local, releves


@pytest.mark.parametrize("partage", [False, True], ids=["compte", "partage"])
@CROISEMENTS
async def test_option_persistante(client: Client, option: str | None, offre: str | None, profil: str, partage: bool) -> None:
    if offre:
        await client.choisir(offre)
    await client.synchroniser(option, partage)
    assert client.pdl.pricing_option == profil
    await client.verifier_plages()


@pytest.mark.parametrize(
    "option,precedente,age",
    [
        pytest.param("HC_HP", None, 0, id="premier-choix"),
        pytest.param("HC_HP", "TEMPO", 0, id="retour-de-tempo"),
        pytest.param("TEMPO", "HC_HP", 65, id="liste-ancienne"),
    ],
)
async def test_base_retrouve_la_liste(
    client: Client, option: str, precedente: str | None, age: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    await releves(client.db, DAYS[-1])
    await client.synchroniser(option)
    monkeypatch.setattr(Horloge, "instant", Horloge.instant + timedelta(minutes=age))
    if precedente:
        await client.choisir(precedente)
    await client.choisir("BASE")
    ha = HomeAssistantExporter({})
    for apres_synchro in (False, True):
        if apres_synchro:
            await client.synchroniser(option)
        assert client.pdl.pricing_option == option
        series = await ha._get_consumption_statistics_by_tariff(client.db, PRM)
        attendus = {"hc", "hp"} if option == "HC_HP" else {"red_hc", "blue_hc", "blue_hp"}
        assert {tag for tag, lignes in series.items() if lignes} == attendus


@pytest.mark.parametrize("absent", [False, True], ids=["memoire-vide", "pdl-absent"])
@pytest.mark.parametrize("precedente,attendu", [(None, "HC_HP"), ("BASE_WEEKEND", "HC_HP"), ("TEMPO", "BASE")])
async def test_base_sans_option_memorisee(client: Client, precedente: str | None, attendu: str, absent: bool) -> None:
    if precedente:
        await client.choisir(precedente)
    await client.synchroniser("HC_HP")
    if absent:
        await client.synchroniser("BASE", identifiant="12345678901235")
    else:
        invalidate_pdl_list_cache()
    await client.choisir("BASE")
    assert client.pdl.pricing_option == attendu
    await client.synchroniser("HC_HP")
    assert client.pdl.pricing_option == "HC_HP"


@pytest.mark.parametrize(
    "serveur,offre,attendu",
    [
        (True, "BASE", "BASE"),
        (False, "saisie", "BASE"),
        (False, "TEMPO", "TEMPO"),
        (False, "HC_HP", "HC_HP"),
    ],
)
async def test_choix_immediat(client: Client, serveur: bool, offre: str, attendu: str, monkeypatch: pytest.MonkeyPatch) -> None:
    await client.synchroniser("HC_HP" if offre != "HC_HP" else "TEMPO")
    monkeypatch.setattr(settings, "SERVER_MODE", serveur)
    await client.choisir(offre)
    assert client.pdl.pricing_option == attendu
