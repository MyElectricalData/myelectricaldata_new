"""Chiffrage des relevés Home Assistant au tarif du jour civil à Paris."""

from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models.base import Base
from src.models.energy_provider import EnergyOffer, EnergyProvider
from src.models.pdl import PDL
from src.models.tempo_day import TempoDay
from src.models.user import User
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.tariff import tariff_profile

PDL_ID = "12345678901234"
BASCULE = datetime(2026, 7, 31, 22, tzinfo=UTC)
FIN = BASCULE - timedelta(seconds=1)
TAGS = ("blue_hc", "blue_hp", "white_hc", "white_hp", "red_hc", "red_hp")
ANCIENS = {
    "BASE": {"base": 0.1952},
    "HC_HP": {"hc": 0.1635, "hp": 0.2081},
    "TEMPO": dict(zip(TAGS, (0.1232, 0.1494, 0.1391, 0.1730, 0.1460, 0.6468))),
}
NOUVEAUX = {
    "BASE": {"base": 0.2001},
    "HC_HP": {"hc": 0.1589, "hp": 0.2142},
    "TEMPO": dict(zip(TAGS, (0.1356, 0.1654, 0.1536, 0.1921, 0.1615, 0.7295))),
}


@asynccontextmanager
async def session_sqlite():
    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [User.__table__, EnergyProvider.__table__, EnergyOffer.__table__, PDL.__table__, TempoDay.__table__]
    try:
        async with moteur.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=tables)
        async with async_sessionmaker(moteur, expire_on_commit=False)() as session:
            yield session
    finally:
        await moteur.dispose()


@pytest.fixture
async def db():
    async with session_sqlite() as session:
        yield session


def grille(identifiant, famille="BASE", *, tarifs=None, **champs):
    prix = ANCIENS[famille] if tarifs is None else tarifs
    colonnes = {f"tempo_{tag}" if famille == "TEMPO" else f"{tag}_price": valeur for tag, valeur in prix.items()}
    valeurs = dict(provider_id="edf-local", name="Tarif Bleu", power_kva=6, subscription_price=10, is_active=True)
    return EnergyOffer(id=identifiant, offer_type=famille, **(valeurs | colonnes | champs))


def catalogue(famille):
    return [
        grille("close", famille, valid_to=FIN, is_active=False),
        grille(
            "courante",
            famille,
            tarifs=NOUVEAUX[famille],
            valid_from=BASCULE,
            name="Tempo" if famille == "TEMPO" else "Tarif Bleu",
        ),
    ]


async def installer(db, famille, offres, choix):
    db.add_all(
        [
            EnergyProvider(id="edf-local", name="EDF"),
            EnergyProvider(id="autre", name="Concurrent"),
            EnergyProvider(id="custom-offers", name="Offres personnalisées"),
            User(id="client", email="client@example.org", hashed_password="test", client_id="id", client_secret="test"),
        ]
    )
    await db.flush()
    db.add_all(offres)
    await db.flush()
    db.add(
        PDL(
            id="compteur",
            usage_point_id=PDL_ID,
            user_id="client",
            selected_offer_id=choix,
            subscribed_power=6,
            pricing_option=famille,
        )
    )
    await db.commit()
    db.expire_all()


def exporteur(famille):
    instance = HomeAssistantExporter.__new__(HomeAssistantExporter)
    instance.config = {}
    instance.prefix = "myelectricaldata"
    instance.entity_language = "fr"
    instance.discovery_prefix = "homeassistant"
    instance._get_pdl_contract_info = AsyncMock(return_value=(tariff_profile(famille), [(1320, 360)], 6))
    return instance


def releves(dates, kwh=1):
    return [{"start": horodatage, "state": kwh, "sum": i * kwh} for i, horodatage in enumerate(dates, 1)]


async def selection(db):
    return await db.scalar(select(PDL.selected_offer_id).where(PDL.usage_point_id == PDL_ID))


async def test_deux_mois_base(db):
    await installer(db, "BASE", catalogue("BASE"), "close")
    dates = [(date(2026, 7, 1) + timedelta(days=i)).isoformat() + "T00:00:00+02:00" for i in range(62)]
    couts = await exporteur("BASE")._get_cost_statistics_by_tariff(db, PDL_ID, {"base": releves(dates, 10)})
    serie = couts["base"]
    assert [s["start"] for s in serie] == dates
    # 310 kWh par mois : 60,512 € en juillet et 62,031 € en août, soit 122,543 €.
    assert [s["state"] for s in serie] == pytest.approx([1.952] * 31 + [2.001] * 31)
    assert [s["sum"] for s in serie] == pytest.approx(
        [i * 1.952 for i in range(1, 32)] + [60.512 + i * 2.001 for i in range(1, 32)]
    )
    assert serie[-1]["sum"] == pytest.approx(122.543)
    assert await selection(db) == "close"


async def test_reprise_de_part_et_d_autre_de_minuit(db):
    await installer(db, "BASE", catalogue("BASE"), "courante")
    dates = ["2026-07-31T22:00:00+02:00", "2026-07-31T23:00:00+02:00", "2026-08-01T00:00:00+02:00"]
    couts = await exporteur("BASE")._get_cost_statistics_by_tariff(
        db,
        PDL_ID,
        {"base": releves(dates, 10)},
        initial_sums={"base": 8},
        last_dates_by_tariff={"base": datetime.fromisoformat(dates[0])},
    )
    # 8 € déjà publiés, puis 1,952 € et 2,001 € pour les deux nouvelles heures.
    assert [s["start"] for s in couts["base"]] == dates[1:]
    assert [s["state"] for s in couts["base"]] == pytest.approx([1.952, 2.001])
    assert [s["sum"] for s in couts["base"]] == pytest.approx([9.952, 11.953])


@pytest.mark.parametrize("famille", ["HC_HP", "TEMPO"])
async def test_prix_par_tag_et_jour_civil(db, famille):
    await installer(db, famille, catalogue(famille), "courante")
    dates = ["2026-07-31T23:00:00+02:00", "2026-08-01T00:00:00+02:00"]
    serie = {tag: releves(dates) for tag in ANCIENS[famille]}
    couts = await exporteur(famille)._get_cost_statistics_by_tariff(db, PDL_ID, serie)
    for tag in serie:
        # Un kWh par tag, y compris avant 6 h : le montant en euros vaut le prix unitaire.
        assert [s["state"] for s in couts[tag]] == pytest.approx([ANCIENS[famille][tag], NOUVEAUX[famille][tag]])


async def test_trois_grilles(db):
    close, courante = catalogue("BASE")
    close.valid_from = datetime(2026, 1, 31, 23, tzinfo=UTC)
    premiere = grille("premiere", base_price=0.25, valid_to=close.valid_from - timedelta(seconds=1), is_active=False)
    await installer(db, "BASE", [premiere, close, courante], "close")
    dates = ["2026-01-31T12:00:00+01:00", "2026-02-01T12:00:00+01:00", "2026-08-01T12:00:00+02:00"]
    couts = await exporteur("BASE")._get_cost_statistics_by_tariff(db, PDL_ID, {"base": releves(dates)})
    # Un kWh dans chacune des trois périodes.
    assert [s["state"] for s in couts["base"]] == pytest.approx([0.25, 0.1952, 0.2001])


async def test_trou_conserve_toute_la_serie(db):
    close, courante = catalogue("BASE")
    close.valid_to -= timedelta(days=1)
    await installer(db, "BASE", [close, courante], "close")
    dates = [f"2026-{jour}T10:00:00+02:00" for jour in ("07-30", "07-31", "08-01")]
    couts = await exporteur("BASE")._get_cost_statistics_by_tariff(db, PDL_ID, {"base": releves(dates)})
    # Un kWh au tarif clos, un au tarif choisi dans le trou, puis un au tarif courant.
    assert [s["start"] for s in couts["base"]] == dates
    assert [s["state"] for s in couts["base"]] == pytest.approx([0.1952, 0.1952, 0.2001])


@pytest.mark.parametrize(("fournisseur", "nom"), [("edf-local", "Zen Fixe"), ("autre", "Tarif Bleu"), ("custom-offers", "Tarif Bleu")])
async def test_offre_non_reglementee(db, fournisseur, nom):
    offres = catalogue("BASE") + [grille("choisie", provider_id=fournisseur, name=nom, base_price=0.32)]
    await installer(db, "BASE", offres, "choisie")
    dates = ["2026-07-31T12:00:00+02:00", "2026-08-01T12:00:00+02:00"]
    instance = exporteur("BASE")
    couts = await instance._get_cost_statistics_by_tariff(db, PDL_ID, {"base": releves(dates, 10)})
    # 10 kWh à 0,32 € pour les deux jours.
    assert [s["state"] for s in couts["base"]] == pytest.approx([3.2, 3.2])
    for jour in dates:
        assert await instance._get_pdl_prices(db, PDL_ID, date.fromisoformat(jour[:10])) == pytest.approx(
            {"base": 0.32}
        )
    assert await selection(db) == "choisie"


@pytest.mark.parametrize("famille", ["BASE", "HC_HP", "TEMPO"])
@pytest.mark.parametrize("choix", ["courante", None], ids=["selection", "catalogue"])
async def test_prix_du_pdl(db, famille, choix):
    offres = catalogue(famille)
    offres.append(
        grille(
            "inactive",
            famille,
            valid_from=BASCULE - timedelta(days=5),
            is_active=False,
            tarifs=dict.fromkeys(ANCIENS[famille], 0.99),
        )
    )
    await installer(db, famille, offres, choix)
    instance = exporteur(famille)
    for jour, prix in [(date(2026, 7, 31), ANCIENS), (date(2026, 8, 1), NOUVEAUX)]:
        assert await instance._get_pdl_prices(db, PDL_ID, jour) == pytest.approx(prix[famille])
    assert await selection(db) == choix


@pytest.mark.parametrize("famille", ["BASE", "HC_HP", "TEMPO"])
async def test_catalogue_hors_historique(db, famille):
    # Des prix distincts du dernier repli codé en dur permettent d'identifier le catalogue.
    prix = dict.fromkeys(ANCIENS[famille], 0.37)
    courante = grille("courante", famille, tarifs=prix, valid_from=datetime(2001, 1, 1, tzinfo=UTC))
    await installer(db, famille, [courante], None)
    assert await exporteur(famille)._get_pdl_prices(db, PDL_ID, date(2000, 12, 1)) == pytest.approx(prix)


@pytest.mark.parametrize("fournisseur", ["edf-local", "autre"])
async def test_prix_tempo_publies(db, fournisseur):
    close, courante = catalogue("TEMPO")
    close.provider_id = fournisseur
    # Le prix témoin distingue la grille entrée en vigueur ce matin du repli codé en dur.
    paris = ZoneInfo("Europe/Paris")
    courante.valid_from = datetime.now(paris).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    courante.tempo_white_hp = 0.1922
    close.valid_to = courante.valid_from - timedelta(seconds=1)
    await installer(db, "TEMPO", [close, courante], "close")
    prix, _ = await exporteur("TEMPO")._get_tempo_prices(db, [PDL_ID])
    attendus = NOUVEAUX["TEMPO"] | {"white_hp": 0.1922} if fournisseur == "edf-local" else ANCIENS["TEMPO"]
    assert prix == pytest.approx(attendus)
    assert await selection(db) == "close"
