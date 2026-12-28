"""Contrats HTTP du retrait des scrapers et des lectures partielles."""

from pathlib import Path

import pytest
from sqlalchemy import delete, select, update

from src.models import EnergyOffer, EnergyProvider, PDL
from src.services import price_scrapers
from src.services.price_update_service import PriceUpdateService, Reading
from tests.unit.med282_support import DECEMBRE, FEVRIER, lue, ouvrir_banc, totaux

GARDES = {"EDF", "TotalEnergies", "Mint Énergie", "Alterna", "ALPIQ"}
RETIRES = {
    "Enercoop": ("enercoop", "EnercoopPriceScraper"),
    "Priméo Énergie": ("primeo", "PrimeoEnergiePriceScraper"),
    "Vattenfall": ("vattenfall", "VattenfallScraper"),
    "Ekwateur": ("ekwateur", "EkwateurScraper"),
    "Engie": ("engie", "EngieScraper"),
    "Octopus": ("octopus", "OctopusScraper"),
}


@pytest.fixture
async def banc(monkeypatch):
    async with ouvrir_banc(monkeypatch) as instance:
        yield instance


def test_registre():
    assert PriceUpdateService.SCRAPERS.keys() == GARDES


async def test_scrapers_http(banc):
    rep = (await banc.client.get("/admin/scrapers")).json()
    assert rep["success"]
    assert sorted(rep["data"]["scrapers"]) == sorted(GARDES)


@pytest.mark.parametrize("module,classe", RETIRES.values(), ids=RETIRES)
def test_module_retire(module, classe):
    assert not Path(price_scrapers.__file__).with_name(f"{module}_scraper.py").exists()
    assert not hasattr(price_scrapers, classe)
    assert classe not in getattr(price_scrapers, "__all__", [])


@pytest.mark.parametrize("nom", sorted(GARDES))
def test_interface_scraper(nom):
    scraper = PriceUpdateService.SCRAPERS[nom]()
    assert isinstance(getattr(scraper, "unread", None), list)
    assert all(isinstance(item, str) for item in scraper.unread)
    assert not hasattr(scraper, "used_fallback")
    assert not hasattr(scraper, "fallback_reason")


@pytest.mark.parametrize(
    ("nom", "urls"),
    [
        (
            "Alterna",
            [
                "https://www.alterna-energie.fr/tarifs-electricite-francaise",
                "https://www.alterna-energie.fr/tarifs-electricite-locale",
                "https://www.alterna-energie.fr/tarifs-electricite-francaise-indexe",
            ],
        ),
        ("ALPIQ", ["https://particuliers.alpiq.fr/grille-tarifaire/particuliers/gtr_elec_part.pdf"]),
    ],
)
def test_url_par_defaut(nom, urls):
    assert sorted(PriceUpdateService.get_default_scraper_urls(nom)) == sorted(urls)


async def fournisseurs(banc):
    rep = (await banc.client.get("/admin/providers")).json()
    assert rep["success"], rep
    return {f["name"]: f for f in rep["data"]["providers"]}


async def urls_en_base(banc):
    async with banc.sessions() as db:
        return dict((await db.execute(select(EnergyProvider.name, EnergyProvider.scraper_urls))).all())


async def test_creation_sur_base_vide(banc):
    async with banc.sessions.begin() as db:
        await db.execute(delete(EnergyProvider))
    visibles = await fournisseurs(banc)
    assert visibles.keys() == GARDES
    assert await urls_en_base(banc) == dict.fromkeys(GARDES)
    for nom in GARDES:
        assert visibles[nom]["has_scraper"] is True
        assert visibles[nom]["scraper_urls"] == PriceUpdateService.get_default_scraper_urls(nom)


@pytest.mark.parametrize(
    "urls", [None, ["https://example.org/b", "https://example.org/a"]], ids=["null", "personnalise"]
)
async def test_urls_existantes(banc, urls):
    async with banc.sessions.begin() as db:
        await db.execute(update(EnergyProvider).values(scraper_urls=urls))
    visibles = await fournisseurs(banc)
    assert visibles["EDF"]["scraper_urls"] == (urls or PriceUpdateService.get_default_scraper_urls("EDF"))
    assert (await urls_en_base(banc))["EDF"] == urls


async def photo(banc):
    async with banc.sessions() as db:
        resultat = await db.execute(select(EnergyProvider.__table__))
        fournisseurs = {r.id: dict(r) for r in resultat.mappings()}
        selections = dict((await db.execute(select(PDL.id, PDL.selected_offer_id))).all())
    return fournisseurs, await banc.photo(), selections


async def test_retrait_sans_perte(banc, monkeypatch):
    async def lire(scraper):
        scraper.unread = []
        return [lue(base_price=0.25)]

    for classe in PriceUpdateService.SCRAPERS.values():
        monkeypatch.setattr(classe, "scrape", lire)

    async with banc.sessions.begin() as db:
        for nom in sorted(GARDES - {"EDF"}):
            db.add(EnergyProvider(name=nom, website="https://example.org", scraper_urls=["https://example.org/grille"]))
        for i, nom in enumerate(RETIRES):
            site = f"https://exemple{i}.org"
            fournisseur = EnergyProvider(name=nom, logo_url=site + "/logo", website=site, scraper_urls=[site + "/prix"])
            db.add(fournisseur)
            await db.flush()
            ouverte = EnergyOffer(provider_id=fournisseur.id, **lue(valid_from=FEVRIER).to_dict())
            close = EnergyOffer(
                provider_id=fournisseur.id,
                **(lue(name="Historique", valid_from=FEVRIER, valid_to=DECEMBRE).to_dict() | {"is_active": False}),
            )
            db.add_all([ouverte, close])
            await db.flush()
            db.add(PDL(user_id=banc.utilisateur.id, usage_point_id=f"{i:014d}", selected_offer_id=ouverte.id))
    avant = await photo(banc)
    visibles = await fournisseurs(banc)
    global_ = (await banc.client.get("/admin/offers/preview")).json()
    resultats = {}
    for nom in RETIRES:
        params = {"provider": nom}
        rep = (await banc.client.get("/admin/offers/preview", params=params)).json()
        plan = ((rep.get("data") or {}).get("preview") or {}).get(nom, {})
        choix = {
            "fingerprint": plan.get("fingerprint") or "retrait",
            "create": [o["key"] for o in plan.get("offers_to_create", [])],
        }
        applique = (await banc.client.post("/admin/offers/apply", params=params, json=choix)).json()
        resultats[nom] = (rep["success"], applique["success"])

    assert await photo(banc) == avant
    assert global_["success"] and global_["data"]["preview"].keys() == GARDES
    assert resultats == dict.fromkeys(RETIRES, (False, False))
    for nom in RETIRES:
        assert visibles[nom]["has_scraper"] is False
        assert visibles[nom]["active_offers_count"] == 1


@pytest.mark.parametrize("expire", [False, True], ids=["cache", "expire"])
async def test_lecture_partielle(banc, monkeypatch, expire):
    non_lues = ["Contrat local", "Grille week-end"]
    lectures = []
    restaurations = []
    lire_prix = PriceUpdateService._read_prices
    restaurer = Reading.from_cache

    async def observer_lecture(service, *args, **kwargs):
        lecture = await lire_prix(service, *args, **kwargs)
        lectures.append(lecture)
        return lecture

    def observer_cache(donnees):
        lecture = restaurer(donnees)
        restaurations.append(lecture)
        return lecture

    monkeypatch.setattr(PriceUpdateService, "_read_prices", observer_lecture)
    monkeypatch.setattr(Reading, "from_cache", staticmethod(observer_cache))

    async def lire(scraper):
        scraper.unread = non_lues.copy()
        return [lue()]

    monkeypatch.setattr(PriceUpdateService.SCRAPERS["EDF"], "scrape", lire)
    non_suivie = await banc.offre(name=non_lues[0])
    avant = await banc.photo()
    plan = await banc.apercu()
    assert [o["id"] for o in plan["offers_untracked"]] == [non_suivie]
    assert plan["offers_to_deactivate"] == []
    assert banc.cache
    if expire:
        banc.cache.clear()
    choix = {"fingerprint": plan["fingerprint"], "create": [plan["offers_to_create"][0]["key"]], "close": []}
    rep = await banc.appliquer(choix)
    totaux(rep, creees=1)
    assert len(lectures) == (2 if expire else 1)
    assert (await banc.photo())[non_suivie] == avant[non_suivie]
    assert plan.get("unread") == non_lues
    assert {"used_fallback", "fallback_reason"}.isdisjoint(plan)
    assert len(restaurations) == (0 if expire else 1)
    for lecture in lectures + restaurations:
        assert lecture.unread == non_lues
