"""MED-253 (#284) : séries HC/HP de l'export VictoriaMetrics/InfluxDB"""

import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import User
from src.models.client_mode import ConsumptionData, ContractData, DataGranularity, MaxPowerData, ProductionData
from src.models.energy_provider import EnergyOffer, EnergyProvider
from src.models.pdl import PDL
from src.models.tempo_day import TempoDay
from src.services import statistics
from src.services.exporters import tariff
from src.services.exporters import victoriametrics as vm

PDL_ID = "12345678901234"
NOW = datetime(2026, 12, 4, 12, tzinfo=UTC)
HIER = date(2026, 12, 3)
ANCIEN = datetime(2024, 1, 1, tzinfo=UTC)
HCHP = "electricity_hchp"
STATS_HCHP = "electricity_hchp_stats"
CONSO = "electricity_consumption"


@pytest.fixture(autouse=True)
def horloge(monkeypatch):
    class DateFigee(date):
        @classmethod
        def today(cls):
            return NOW.date()

    class DateHeureFigee(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 4, 12, tzinfo=tz)

    monkeypatch.setattr(vm, "date", DateFigee)
    monkeypatch.setattr(vm, "datetime", DateHeureFigee)
    monkeypatch.setattr(statistics, "date", DateFigee)


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        for model in (User, EnergyProvider, EnergyOffer, PDL, ContractData, TempoDay,
                      ConsumptionData, ProductionData, MaxPowerData):
            await conn.run_sync(model.__table__.create)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.fixture
async def pdl(db):
    user = User(email="local@example.test", hashed_password="x", client_id="local", client_secret="x")
    db.add(user)
    await db.flush()
    point = PDL(usage_point_id=PDL_ID, user_id=user.id, pricing_option="HC_HP",
                offpeak_hours={"ranges": ["22:00-06:00"]})
    db.add(point)
    await db.commit()
    return point


@pytest.fixture
def courbe(db, pdl):
    def ajouter(*horaires, jour=HIER, watts=1000):
        releves = [
            ConsumptionData(usage_point_id=pdl.usage_point_id, date=jour, granularity=DataGranularity.DETAILED,
                            interval_start=heure, value=watts, updated_at=ANCIEN)
            for heure in horaires
        ]
        db.add_all(releves)
        return releves

    return ajouter


def journalier(db, jour=HIER):
    db.add(ConsumptionData(usage_point_id=PDL_ID, date=jour, granularity=DataGranularity.DAILY,
                           value=2000, updated_at=ANCIEN))


@dataclass
class Ligne:
    mesure: str
    tags: dict[str, str]
    champs: dict[str, float]
    timestamp: int


def lire_ligne(texte):
    entete, valeurs, timestamp = texte.split()
    mesure, *tags = entete.split(",")
    champs = dict(champ.split("=", 1) for champ in valeurs.split(","))
    return Ligne(mesure, dict(tag.split("=", 1) for tag in tags),
                 {k: float(v.removesuffix("i")) for k, v in champs.items()}, int(timestamp))


@pytest.fixture
def lots(monkeypatch):
    captures = []
    client_reel = httpx.AsyncClient

    def recevoir(request):
        captures.append(request.content.decode().splitlines())
        return httpx.Response(204)

    def client(*args, **kwargs):
        return client_reel(*args, transport=httpx.MockTransport(recevoir), **kwargs)

    monkeypatch.setattr(vm.httpx, "AsyncClient", client)
    return captures


def exporteur(**config):
    return vm.VictoriaMetricsExporter({"url": "http://vm.test", "export_ecowatt": False, "export_tempo": False, **config})


@pytest.fixture
def passage(db, lots):
    async def lancer(*, config=None, **options):
        await db.commit()
        lots.clear()
        resultat = await exporteur(**(config or {})).run_full_export(db, [PDL_ID], **options)
        assert resultat["errors"] == []
        return [lire_ligne(ligne) for lot in lots for ligne in lot], resultat["export_state"]

    return lancer


def serie(lignes, mesure):
    return sorted((ligne for ligne in lignes if ligne.mesure == mesure), key=lambda ligne: ligne.timestamp)


def timestamps_bruts(lignes):
    return [ligne.timestamp for ligne in serie(lignes, CONSO) if ligne.tags["granularity"] == "detailed"]


def verifier_champs(ligne, hc, hp):
    assert ligne.champs == pytest.approx({"hc_wh": hc, "hp_wh": hp, "hc_kwh": hc / 1000, "hp_kwh": hp / 1000})


def verifier_creneaux(lignes, attendus, timestamps=None):
    """Les couples (HC, HP) sont en Wh, dans l'ordre chronologique des relevés."""
    brut = timestamps_bruts(lignes) if timestamps is None else timestamps
    assert len(brut) == len(attendus)
    points = serie(lignes, HCHP)
    assert [ligne.timestamp for ligne in points] == brut
    for ligne, (hc, hp) in zip(points, attendus, strict=True):
        assert ligne.tags == {"usage_point_id": PDL_ID}
        verifier_champs(ligne, hc, hp)


async def test_heures_creuses_et_pleines_par_creneau(db, courbe, passage):
    courbe("21:30", "22:00", "05:30", "06:00")
    journalier(db)
    lignes, _ = await passage()
    verifier_creneaux(lignes, [(500, 0), (0, 500), (0, 500), (500, 0)])


async def test_creneaux_a_cheval_au_prorata(pdl, courbe, passage):
    pdl.offpeak_hours = {"ranges": ["23:32-05:32"]}
    courbe("05:30", "06:00", "23:30")
    court = 1000 * 2 / 60
    lignes, _ = await passage()
    verifier_creneaux(lignes, [(court, 500 - court), (0, 500), (500 - court, court)])
    for ligne in serie(lignes, HCHP):
        assert ligne.champs["hc_wh"] + ligne.champs["hp_wh"] == pytest.approx(500)


async def test_pas_horaire_deduit_sans_raw_data(courbe, passage):
    courbe("00:00", "01:00", "02:00")
    lignes, _ = await passage()
    verifier_creneaux(lignes, [(1000, 0)] * 3)


async def test_pas_declare_par_enedis_prioritaire(courbe, passage):
    """Revue MED-253 : une journee trouee (10 h et 12 h seulement) ne double pas l'energie, le pas declare gagne"""
    for releve in courbe("10:00", "12:00"):
        releve.raw_data = {"d": "x", "v": 1000, "p": "PT30M"}
    lignes, _ = await passage()
    verifier_creneaux(lignes, [(0, 500), (0, 500)])


async def test_ordre_des_plages_sans_reecriture(pdl, courbe, passage):
    """Revue MED-253 : les memes plages dans un autre ordre gardent l'empreinte, rien n'est renvoye"""
    pdl.offpeak_hours = {"ranges": ["22:00-23:00", "01:00-06:00"]}
    courbe("22:30", "23:00")
    lignes, etat = await passage()
    verifier_creneaux(lignes, [(500, 0), (0, 500)])
    pdl.offpeak_hours = {"ranges": ["01:00-06:00", "22:00-23:00"]}
    second, _ = await passage(export_state=etat)
    assert serie(second, HCHP) == []


@pytest.mark.parametrize("option", [None, "BASE"])
async def test_base_conserve_la_consommation_sans_hchp(pdl, courbe, passage, option):
    pdl.pricing_option = option
    pdl.offpeak_hours = None
    courbe("23:00")
    lignes, _ = await passage()
    assert len(timestamps_bruts(lignes)) == 1
    assert serie(lignes, HCHP) == serie(lignes, STATS_HCHP) == []


async def test_tempo_applique_les_plages_par_defaut(pdl, courbe, passage):
    pdl.pricing_option = "TEMPO"
    pdl.offpeak_hours = None
    courbe("05:30", "06:00", "21:30", "22:00")
    lignes, _ = await passage()
    verifier_creneaux(lignes, [(500, 0), (0, 500), (0, 500), (500, 0)])


async def test_zen_flex_suit_la_grille_fournisseur(db, pdl, courbe, passage):
    db.add(EnergyProvider(id="edf", name="EDF"))
    db.add(EnergyOffer(id="zen", provider_id="edf", name="Zen Flex", offer_type="ZEN_FLEX",
                       hc_schedules={}, subscription_price=10))
    pdl.selected_offer_id = "zen"
    horaires = ["07:30", "08:00", "12:30", "13:00", "18:00", "20:00"]
    courbe(*horaires)
    lignes, _ = await passage()
    fractions = [tariff.offpeak_slot_fraction(HIER, h, tariff.ZEN_FLEX_OFFPEAK_RANGES) for h in horaires]
    verifier_creneaux(lignes, [(500 * f, 500 * (1 - f)) for f in fractions])


async def test_dimanche_entierement_creux(pdl, courbe, passage):
    pdl.offpeak_hours = {"ranges": ["22:00-06:00"], "full_offpeak_weekdays": [6]}
    courbe("12:00", jour=date(2026, 11, 29))
    courbe("12:00", jour=date(2026, 12, 1))
    lignes, _ = await passage()
    verifier_creneaux(lignes, [(500, 0), (0, 500)])


async def test_production_seule_sans_hchp(db, pdl, courbe, passage):
    pdl.has_consumption = False
    pdl.has_production = True
    courbe("22:00")  # Ancien relevé encore en cache.
    db.add(ProductionData(usage_point_id=PDL_ID, date=HIER, value=200, granularity=DataGranularity.DAILY))
    lignes, _ = await passage()
    assert len(serie(lignes, "electricity_production")) == 1
    assert serie(lignes, HCHP) == []


@pytest.mark.parametrize("option", ["export_detailed", "export_consumption"])
async def test_option_desactivee_sans_hchp(courbe, passage, option):
    courbe("22:00")
    lignes, _ = await passage(**{option: False})
    assert serie(lignes, HCHP) == []


async def test_incremental_reenvoie_seulement_le_releve_modifie(courbe, passage):
    courbe("22:00", jour=date(2024, 1, 1))
    modifie, = courbe("22:00")
    lignes, etat = await passage(export_state=None)
    verifier_creneaux(lignes, [(500, 0), (500, 0)])
    cible = timestamps_bruts(lignes)[1]
    second, etat = await passage(export_state=json.loads(json.dumps(etat)))
    assert serie(second, HCHP) == []
    modifie.value = 1400
    modifie.updated_at = NOW
    dernier, etat = await passage(export_state=json.loads(json.dumps(etat)))
    verifier_creneaux(dernier, [(700, 0)], [cible])
    json.dumps(etat)


async def test_ancien_etat_rattrape_tout_hchp_sans_rejouer_le_brut(courbe, passage):
    courbe("12:00", jour=date(2024, 1, 1))
    courbe("12:00")
    reference, _ = await passage()
    ancien = {
        "cursor": (NOW - timedelta(minutes=5)).isoformat(),
        "series": [f"{PDL_ID}:{direction}:{grain}" for direction in ("consumption", "production")
                   for grain in ("daily", "detailed")],
    }
    lignes, _ = await passage(export_state=ancien)
    assert serie(lignes, CONSO) == []
    verifier_creneaux(lignes, [(0, 500), (0, 500)], timestamps_bruts(reference))


async def test_changement_de_plages_reecrit_la_ventilation(pdl, courbe, passage):
    courbe("22:30", jour=date(2024, 1, 1))
    courbe("06:00", "06:30")
    lignes, etat = await passage()
    verifier_creneaux(lignes, [(500, 0), (0, 500), (0, 500)])
    pdl.offpeak_hours = {"ranges": ["23:00-07:00"]}
    second, etat = await passage(export_state=etat)
    assert serie(second, CONSO) == []
    verifier_creneaux(second, [(0, 500), (500, 0), (500, 0)], timestamps_bruts(lignes))
    dernier, _ = await passage(export_state=etat)
    assert serie(dernier, HCHP) == serie(dernier, CONSO) == []


async def test_passage_de_base_a_hchp_envoie_tout_l_historique(pdl, courbe, passage):
    """Un PDL BASE n'a pas de série HC/HP connue : passé en HC/HP, son historique de courbe part en entier."""
    pdl.pricing_option = "BASE"
    pdl.offpeak_hours = None
    courbe("22:00", jour=date(2024, 1, 1))
    courbe("12:00")
    lignes, etat = await passage()
    assert serie(lignes, HCHP) == []
    pdl.pricing_option = "HC_HP"
    pdl.offpeak_hours = {"ranges": ["22:00-06:00"]}
    second, _ = await passage(export_state=etat)
    assert serie(second, CONSO) == []
    verifier_creneaux(second, [(500, 0), (0, 500)], timestamps_bruts(lignes))


async def test_backfill_limite_aux_deux_bornes(db, courbe, lots, passage):
    for jour in range(1, 5):
        courbe("05:30", jour=date(2026, 12, jour))
    reference, _ = await passage()
    lots.clear()
    resultat = await exporteur().run_backfill(db, [PDL_ID], start=date(2026, 12, 2), end=HIER)
    assert resultat["errors"] == []
    lignes = [lire_ligne(ligne) for lot in lots for ligne in lot]
    verifier_creneaux(lignes, [(500, 0)] * 2, timestamps_bruts(reference)[1:3])


async def test_backfill_hchp_seul_sans_le_brut(db, courbe, lots, passage):
    """Revue MED-253 : reconstruire electricity_hchp sur VictoriaMetrics sans redoubler la courbe brute"""
    courbe("05:30", "06:00")
    journalier(db)
    reference, _ = await passage()
    lots.clear()
    resultat = await exporteur().run_backfill(db, [PDL_ID], hchp_only=True)
    assert resultat["errors"] == []
    assert (resultat["consumption"], resultat["production"], resultat["hchp"]) == (0, 0, 2)
    lignes = [lire_ligne(ligne) for lot in lots for ligne in lot]
    assert serie(lignes, CONSO) == []
    verifier_creneaux(lignes, [(500, 0), (0, 500)], timestamps_bruts(reference))


@pytest.mark.parametrize("mode", ["actif", "desactive", "base", "sans_courbe"])
async def test_agregats_des_quatre_periodes(db, pdl, courbe, passage, mode):
    if mode == "base":
        pdl.pricing_option = "BASE"
        pdl.offpeak_hours = None
    if mode != "sans_courbe":
        courbe("05:30", "06:00")
        courbe("22:00", jour=date(2026, 12, 2))
        courbe("12:00", jour=date(2026, 11, 30))
        courbe("22:00", jour=date(2026, 1, 1))
    journalier(db)
    lignes, _ = await passage(config={"export_stats": False} if mode == "desactive" else {})
    points = serie(lignes, STATS_HCHP)
    resume = await exporteur()._get_hp_hc_summary(db, PDL_ID, NOW.date())
    if mode in ("base", "sans_courbe"):
        assert resume is None
    if mode != "actif":
        assert points == []
        return
    assert resume is not None
    periodes = ["yesterday", "this_week", "this_month", "this_year"]
    assert sorted(p.tags.get("period", "") for p in points) == sorted(periodes)
    for point in points:
        periode = point.tags["period"]
        assert point.tags == {"usage_point_id": PDL_ID, "period": periode}
        verifier_champs(point, resume[f"{periode}_hc_kwh"] * 1000, resume[f"{periode}_hp_kwh"] * 1000)


def test_categories_des_metriques():
    mesures = ["electricity_hchp_hc_wh", "electricity_hchp_stats_hc_kwh", "electricity_consumption_value_wh"]
    assert [vm.VictoriaMetricsExporter._category_for(m) for m in mesures] == [
        "Heures creuses / pleines", "Heures creuses / pleines (statistiques)", "Consommation",
    ]


async def test_series_existantes_identiques_en_base_et_hchp(db, pdl, courbe, passage):
    courbe("05:30", "06:00")
    journalier(db)
    hchp, _ = await passage()
    pdl.pricing_option = "BASE"
    pdl.offpeak_hours = None
    base, _ = await passage()
    for mesure, etiquettes in (
        (CONSO, {"usage_point_id", "granularity"}),
        ("electricity_stats", {"usage_point_id", "direction", "period"}),
        ("electricity_linear", {"usage_point_id", "direction", "offset"}),
    ):
        def cle(ligne):
            return ligne.timestamp, sorted(ligne.tags.items())

        points = sorted(serie(hchp, mesure), key=cle)
        assert points
        assert points == sorted(serie(base, mesure), key=cle)
        for point in points:
            assert point.tags.keys() == etiquettes
            # La courbe detailed porte en plus energy_wh/energy_kwh et power_w (MED-257), HC/HP ou non
            attendus = {"value_wh", "value_kwh"}
            if point.tags.get("granularity") == "detailed":
                attendus |= {"energy_wh", "energy_kwh", "power_w"}
            assert point.champs.keys() == attendus
