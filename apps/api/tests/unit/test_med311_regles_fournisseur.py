"""MED-311 et MED-318, plages et prix exportés par Home Assistant comparés à la page Euro."""

import json
from collections import defaultdict
from collections.abc import AsyncIterator, Iterable
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from src.config import settings
from src.models import PDL, Base, EnergyOffer, EnergyProvider, User
from src.models.client_mode import ConsumptionData, DataGranularity, ProductionData
from src.models.tempo_day import TempoColor, TempoDay
from src.services import statistics
from src.services.exporters import home_assistant, mqtt, tariff, victoriametrics
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.statistics import StatisticsService

PRM = "12345678901234"
TABLE = json.loads((Path(__file__).parents[1] / "fixtures" / "offer_rules_web.json").read_text(encoding="utf-8"))
EDF_BASE = "EDF Zen Week-End"
EDF_HC = "EDF Zen Week-End HC/HP"
NUIT = "Enercoop Nuit & Week-end"
SAISONS = "Enercoop 2 saisons"
OHM = "OHM Week-end"
OCTOPUS = "Octopus Eco Fixe"
OFFRES_HCHP = [nom for nom, o in TABLE["offers"].items() if o["offer_type"] != "BASE_WEEKEND"] + ["HC_HP"]
PARIS = ZoneInfo("Europe/Paris")
OFFRES = {
    **TABLE["offers"],
    "HC_HP": dict(provider="EDF", name="Tarif Bleu", offer_type="HC_HP", hc_price=0.16, hp_price=0.23),
    "EJP": dict(provider="EDF", name="EJP", offer_type="EJP"),
    "Tempo": dict(provider="EDF", name="Tempo", offer_type="TEMPO"),
    "Zen Flex": dict(provider="EDF", name="Zen Week-End Option Flex", offer_type="SEASONAL"),
}


@pytest.fixture(scope="module")
async def moteur() -> AsyncIterator[AsyncEngine]:
    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with moteur.begin() as connexion:
            await connexion.run_sync(Base.metadata.create_all)
        async with AsyncSession(moteur) as session:
            session.add(
                User(
                    id="client", email="client@example.invalid", hashed_password="x", client_id="id", client_secret="x"
                )
            )
            jour = date(2025, 11, 1)
            while jour <= date(2026, 12, 31):
                couleur = TempoColor.RED if jour.isoformat() in TABLE["red_days"] else TempoColor.BLUE
                session.add(TempoDay(id=jour.isoformat(), date=datetime.combine(jour, time(), UTC), color=couleur))
                jour += timedelta(days=1)
            await session.commit()
        yield moteur
    finally:
        await moteur.dispose()


@pytest.fixture
async def db(moteur: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncSession]:
    """Chaque session annule ses ajouts à la fermeture. Seuls le calendrier et le client sont communs."""
    monkeypatch.setattr(settings, "SERVER_MODE", False)
    async with AsyncSession(moteur) as session:
        yield session


async def installer(db: AsyncSession, offre: str, compteur: str = "22h-6h", *, choisie: bool = True) -> None:
    champs = OFFRES[offre].copy()
    db.add(EnergyProvider(id="fournisseur", name=champs.pop("provider")))
    await db.flush()
    db.add(EnergyOffer(id="offre", provider_id="fournisseur", power_kva=9, subscription_price=10, **champs))
    await db.flush()
    db.add(
        PDL(
            user_id="client",
            usage_point_id=PRM,
            subscribed_power=9,
            pricing_option=champs["offer_type"],
            selected_offer_id="offre" if choisie else None,
            offpeak_hours=TABLE["meters"][compteur],
        )
    )
    await db.flush()


def figer(monkeypatch: pytest.MonkeyPatch, aujourd_hui: date) -> None:
    instant = datetime.combine(aujourd_hui, time(12), PARIS)

    class DateFixe(date):
        @classmethod
        def today(cls) -> date:
            return aujourd_hui

    class Horloge(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    for module in (home_assistant, mqtt, statistics, victoriametrics):
        monkeypatch.setattr(module, "date", DateFixe)
        monkeypatch.setattr(module, "datetime", Horloge)


async def releves(db: AsyncSession, jours: Iterable[date]) -> None:
    """Puissance constante de 1 kW, soit 24 kWh par jour."""
    for jour in jours:
        champs = {"usage_point_id": PRM, "date": jour}
        db.add(ConsumptionData(**champs, granularity=DataGranularity.DAILY, value=24000))
        for heure in range(24):
            db.add(
                ConsumptionData(
                    **champs,
                    granularity=DataGranularity.DETAILED,
                    interval_start=f"{heure:02}:00",
                    raw_data={"p": "PT60M"},
                    value=1000,
                )
            )
    await db.flush()


def horaire(minute: int) -> str:
    return f"{minute // 60:02}:{minute % 60:02}"


def plages_du_jour(jour: date, profil: tariff.TariffProfile, plages: list[tuple[int, int]]) -> str:
    texte = []
    debut = None
    for minute in range(1440):
        creuse = tariff.offpeak_fraction(jour, minute, 1, plages, profil.weekend_offpeak, profil.full_offpeak_days)
        if creuse and debut is None:
            debut = minute
        elif not creuse and debut is not None:
            texte.append(f"{horaire(debut)}-{horaire(minute)}")
            debut = None
    if debut is not None:
        texte.append(f"{horaire(debut)}-24:00")
    return " ".join(texte)


def plages_page_euro(offre, compteur):
    # Octopus suit les seules plages du compteur, comme HC_HP.
    jours = TABLE["expected"][OCTOPUS if offre == "HC_HP" else offre][compteur]
    # La courbe de 48 demi-heures ne décrit pas les dimanches de 23 ou 25 heures à Paris.
    return {
        date.fromisoformat(jour): plages
        for jour, (plages, _, _) in jours.items()
        if jour not in ("2026-03-29", "2026-10-25")
    }


async def courbe_demi_horaire(db, jours):
    await db.execute(
        insert(ConsumptionData.__table__),
        [
            dict(
                usage_point_id=PRM,
                date=jour,
                granularity=DataGranularity.DETAILED,
                interval_start=horaire(minute),
                raw_data={"p": "PT30M"},
                value=1000,
            )
            for jour in jours
            for minute in range(0, 1440, 30)
        ],
    )


def verifier_heures(plages, kwh):
    """À 1 kW, chaque minute couverte par les plages de la page Euro vaut 1/60 kWh."""

    def minutes(texte):
        h, m = map(int, texte.split(":"))
        return h * 60 + m

    for jour, texte in plages.items():
        intervalles = [tuple(map(minutes, plage.split("-"))) for plage in texte.split()]
        for heure in range(24):
            debut = heure * 60
            hc = sum(max(0, min(fin, debut + 60) - max(borne, debut)) for borne, fin in intervalles) / 60
            obtenu = tuple(kwh.get((jour, heure, tarif), 0) for tarif in ("hc", "hp"))
            assert obtenu == pytest.approx((hc, 1 - hc), abs=0.0005), f"{jour} à {heure} h (HC, HP), plages {texte!r}"
    assert all(jour in plages and tarif in ("hc", "hp") for jour, _, tarif in kwh)


async def verifier_panneau(db, plages):
    series = await HomeAssistantExporter({})._get_consumption_statistics_by_tariff(db, PRM)
    kwh = defaultdict(float)
    for tarif, points in series.items():
        for point in points:
            instant = datetime.fromisoformat(point["start"]).astimezone(PARIS)
            kwh[instant.date(), instant.hour, tarif] += point["state"]
    verifier_heures(plages, kwh)


@pytest.mark.parametrize("offre", OFFRES_HCHP)
@pytest.mark.parametrize("compteur", TABLE["meters"])
async def test_plages_page_euro(db, offre, compteur):
    await installer(db, offre, compteur)
    plages = plages_page_euro(offre, compteur)
    await courbe_demi_horaire(db, plages)
    await verifier_panneau(db, plages)


@pytest.mark.parametrize("offre", TABLE["offers"])
@pytest.mark.parametrize("compteur", TABLE["meters"])
async def test_prix_page_euro(db, offre, compteur):
    await installer(db, offre, compteur)
    ha = HomeAssistantExporter({})
    ecarts = []
    for jour, (plages, hc, hp) in TABLE["expected"][offre][compteur].items():
        prix = await ha._get_pdl_prices(db, PRM, date.fromisoformat(jour))
        if OFFRES[offre]["offer_type"] == "BASE_WEEKEND":
            attendus = {"base": hc}
        else:
            attendus = {"hc": hc} if plages else {}
            if plages != "00:00-24:00":
                attendus["hp"] = hp
        for periode, attendu in attendus.items():
            if prix.get(periode) != pytest.approx(attendu):
                ecarts.append(f"{jour} {periode} obtenu {prix.get(periode)}, attendu {attendu}")
    if ecarts:
        pytest.fail("\n".join(ecarts[:3]))


@pytest.fixture
def publication(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    capteur = AsyncMock()
    monkeypatch.setattr(HomeAssistantExporter, "_publish_sensor_old_format", capteur)
    return capteur


@pytest.mark.parametrize(
    "offre,attendus",
    [
        (EDF_BASE, {"total": 3.60}),
        (EDF_HC, {"total": 3.36, "HC": 3.36, "HP": 0}),
        (NUIT, {"total": 4.08, "HC": 4.08, "HP": 0}),
        (SAISONS, {"total": 2.88, "HC": 2.88, "HP": 0}),
        (OHM, {"total": 5.20, "HC": 1.36, "HP": 3.84}),
    ],
)
async def test_capteurs_du_14_juillet(db, monkeypatch, publication, offre, attendus):
    figer(monkeypatch, date(2026, 7, 15))
    await installer(db, offre)
    await releves(db, [date(2026, 7, 14)])
    ha = HomeAssistantExporter({})
    await ha._export_cost_sensors(MagicMock(), StatisticsService(db), db, PRM)
    couts = {
        appel.kwargs["attributes"].get("tariff", "total"): appel.kwargs["state"]
        for appel in publication.await_args_list
    }
    assert couts == pytest.approx(attendus)


@pytest.mark.parametrize("offre,attendu", [(EDF_HC, 3.36), (NUIT, 4.08), (SAISONS, 2.88)])
async def test_capteur_jour_reduit_sans_courbe(db, monkeypatch, publication, offre, attendu):
    """Un férié sans courbe donne 24 kWh au prix des heures creuses, quelle que soit la répartition horaire."""
    figer(monkeypatch, date(2026, 7, 15))
    await installer(db, offre)
    db.add(ConsumptionData(usage_point_id=PRM, date=date(2026, 7, 14), granularity=DataGranularity.DAILY, value=24000))
    await db.flush()
    await HomeAssistantExporter({})._export_cost_sensors(MagicMock(), StatisticsService(db), db, PRM)
    assert [appel.kwargs["state"] for appel in publication.await_args_list] == [pytest.approx(attendu)]


@pytest.mark.parametrize(
    "offre,compteur,hc,hp",
    [
        (EDF_HC, "22h-6h", 104, 64),
        (NUIT, "22h-6h", 100, 68),
        (SAISONS, "22h-6h", 96, 72),
        (OHM, "22h-6h", 88, 80),
        (NUIT, "sans plage", 100, 68),
        (SAISONS, "sans plage", 96, 72),
    ],
)
async def test_resume_semaine_du_14_juillet(db, offre, compteur, hc, hp):
    """Du lundi 13 au dimanche 19, trois jours entièrement creux, deux chez OHM."""
    await installer(db, offre, compteur)
    await releves(db, [date(2026, 7, j) for j in range(13, 20)])
    resume = await HomeAssistantExporter({})._get_hp_hc_summary(db, PRM, date(2026, 7, 19))
    obtenu = (resume["this_week_hc_kwh"], resume["this_week_hp_kwh"]) if resume else None
    assert obtenu == (hc, hp)


async def test_panneau_energie_edf_weekend_et_armistice(db):
    """Les 11, 14 et 15 sont intégralement à 0,14 €/kWh. Les 13 et 16 ont chacun 8 HC et 16 HP."""
    await installer(db, EDF_HC)
    await releves(db, [date(2026, 11, j) for j in (11, 13, 14, 15, 16)])
    ha = HomeAssistantExporter({})
    conso = await ha._get_consumption_statistics_by_tariff(db, PRM)
    cout = await ha._get_cost_statistics_by_tariff(db, PRM, conso)
    sommes = {
        (unite, periode): sum(point["state"] for point in points)
        for unite, series in (("kWh", conso), ("EUR", cout))
        for periode, points in series.items()
    }
    assert sommes == pytest.approx({("kWh", "hc"): 88, ("kWh", "hp"): 32, ("EUR", "hc"): 12.64, ("EUR", "hp"): 7.36})


# Coûts (total, HC, HP) du 11 novembre, des 2 et 1er novembre, des 31 et 30 octobre.
JOURS_CARTE = [date(2026, 11, j) for j in (11, 2, 1)] + [date(2026, 10, j) for j in (31, 30)]
ORDINAIRE = (4.96, 1.28, 3.68)
REDUIT = (3.36, 3.36, 0)
SEMAINE_OHM = (5.20, 1.36, 3.84)
WEEKEND_OHM = (4.08, 4.08, 0)
HIVER = (5.60, 1.44, 4.16)
ETE = (4.16, 0.96, 3.20)


@pytest.mark.parametrize(
    "offre,attendus",
    [
        (EDF_HC, [REDUIT, ORDINAIRE, REDUIT, REDUIT, ORDINAIRE]),
        ("Octopus Eco Fixe", [HIVER, HIVER, HIVER, ETE, ETE]),
        ("LLUM", [HIVER, HIVER, HIVER, ETE, ETE]),
        (SAISONS, [(4.32, 4.32, 0), (5.44, 1.80, 3.64), (4.32, 4.32, 0), (2.88, 2.88, 0), (4.32, 0.72, 3.60)]),
        ("HC_HP", [ORDINAIRE] * 5),
        (OHM, [SEMAINE_OHM, SEMAINE_OHM, WEEKEND_OHM, WEEKEND_OHM, SEMAINE_OHM]),
    ],
)
async def test_carte_linky_changement_de_saison(db, monkeypatch, publication, offre, attendus):
    hier = JOURS_CARTE[0]
    figer(monkeypatch, hier + timedelta(days=1))
    await installer(db, offre)
    await releves(db, JOURS_CARTE)
    ha = HomeAssistantExporter({})
    await ha._export_linky_card_stats(MagicMock(), StatisticsService(db), db, PRM)
    attributs = publication.await_args.kwargs["attributes"]
    obtenus = {"daily_cost": attributs["daily_cost"]}
    prix = {"daily_cost": attendus[0][0]}
    for i, cle in enumerate(("dailyweek_cost", "dailyweek_costHC", "dailyweek_costHP")):
        historique = attributs[cle].split(",")
        for jour, couts in zip(JOURS_CARTE, attendus, strict=True):
            libelle = f"{jour} {cle}"
            obtenus[libelle] = float(historique[(hier - jour).days])
            prix[libelle] = couts[i]
    assert obtenus == pytest.approx(prix)


@pytest.mark.parametrize("offre,samedi,semaine", [(NUIT, (24, 0), (30, 18)), (SAISONS, (6, 18), (12, 36))])
async def test_sans_offre_choisie(db, offre, samedi, semaine):
    """Seule l'option du PDL compte, même avec une offre Enercoop au catalogue."""
    await installer(db, offre, "23h32-5h32", choisie=False)
    await releves(db, [date(2026, 7, j) for j in (14, 18)])
    ha = HomeAssistantExporter({})
    resume = await ha._get_hp_hc_summary(db, PRM, date(2026, 7, 19))
    assert (resume["yesterday_hc_kwh"], resume["yesterday_hp_kwh"]) == samedi
    assert (resume["this_week_hc_kwh"], resume["this_week_hp_kwh"]) == semaine
    conso = await ha._get_consumption_statistics_by_tariff(db, PRM)
    assert await ha._get_cost_statistics_by_tariff(db, PRM, conso) == {}


@pytest.mark.parametrize(
    "offre,attendu",
    [("Tempo", "00:00-06:00 22:00-24:00"), ("Zen Flex", "00:00-08:00 13:00-18:00 20:00-24:00")],
)
async def test_grilles_fixes_edf(db, offre, attendu):
    await installer(db, offre, "23h32-5h32")
    profil, plages, _ = await HomeAssistantExporter({})._get_pdl_contract_info(db, PRM)
    for jour in (date(2026, 7, 14), date(2026, 7, 18)):
        assert plages_du_jour(jour, profil, plages) == attendu


async def test_carte_production_sans_cout_saisonnier(db, monkeypatch, publication):
    """Les prix d'achat d'une offre saisonnière n'ajoutent pas de coût à la carte de production."""
    figer(monkeypatch, date(2026, 11, 12))
    await installer(db, "Octopus Eco Fixe")
    pdl = (await db.execute(select(PDL))).scalar_one()
    pdl.has_production = True
    for heure in range(24):
        db.add(
            ProductionData(
                usage_point_id=PRM,
                date=date(2026, 11, 11),
                granularity=DataGranularity.DETAILED,
                interval_start=f"{heure:02}:00",
                raw_data={"p": "PT60M"},
                value=1000,
            )
        )
    await db.flush()
    await HomeAssistantExporter({})._export_linky_card_stats(MagicMock(), StatisticsService(db), db, PRM, "production")
    attributs = publication.await_args.kwargs["attributes"]
    assert set(attributs["dailyweek_cost"].split(",")) == {"-1"}


async def test_carte_zen_flex_toujours_sans_cout(db, monkeypatch, publication):
    """Zen Flex a des prix d'hiver et d'été, mais son prix suit le type de jour : la carte n'en affiche pas."""
    figer(monkeypatch, date(2026, 11, 12))
    await installer(db, "Zen Flex")
    offre = await db.get(EnergyOffer, "offre")
    offre.hc_price_winter = offre.hc_price_summer = 0.15
    offre.hp_price_winter, offre.hp_price_summer = 0.72, 0.21
    await releves(db, [date(2026, 11, 11)])
    await HomeAssistantExporter({})._export_linky_card_stats(MagicMock(), StatisticsService(db), db, PRM)
    assert set(publication.await_args.kwargs["attributes"]["dailyweek_cost"].split(",")) == {"-1"}
