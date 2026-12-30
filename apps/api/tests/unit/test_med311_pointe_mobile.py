"""MED-311, Pointe Mobile d'Enercoop dans Home Assistant.

Garde-fous déjà verts : FlexiWatt sans pointe et Octopus n'exigent pas Tempo et
gardent leurs coûts sans calendrier. Le PDL Tempo change de couleur à 6 h.
"""

from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from src.models import PDL, Base, EnergyOffer, EnergyProvider, ExportConfig, ExportType, User
from src.models.client_mode import ConsumptionData, DataGranularity
from src.models.tempo_day import TempoColor, TempoDay
from src.services import calendar_demand, statistics
from src.services.exporters import home_assistant, victoriametrics
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.statistics import StatisticsService

from .med293_support import PARIS, PRM, TEMPO, Horloge
from .test_med285_zen_flex_types_de_jour_reprise import FakeRecorder

J17, J18, J19 = (date(2026, 11, j) for j in (17, 18, 19))
HIVER = (J17, J18, J19)
HC_HIVER = (*range(7), 13, 14, 15)
HC_ETE = tuple(range(11, 17))
PREMIERS_ROUGES = tuple(date(2025, 12, j) for j in (1, 2, 3, 4, 5, 8, 9, 10, 11, 12, 15, 16, 17, 18))
R15, R16, R17 = (date(2026, 2, j) for j in (2, 3, 4))
ROUGES = (*PREMIERS_ROUGES, R15, R16, R17)
COUT = f"med311:cost_{PRM}"
CONSO = f"med311:consumption_{PRM}"


def figer_hier(monkeypatch, hier):
    class DateFixe(date):
        @classmethod
        def today(cls):
            return hier + timedelta(days=1)

    monkeypatch.setattr(Horloge, "instant", datetime.combine(DateFixe.today(), time(12), PARIS))
    for module in (home_assistant, statistics, victoriametrics):
        monkeypatch.setattr(module, "date", DateFixe)
        monkeypatch.setattr(module, "datetime", Horloge)


@pytest.fixture
async def db(monkeypatch, request):
    figer_hier(monkeypatch, J19)
    choix = getattr(request, "param", "pointe")
    fournisseur, nom = {
        "pointe": ("Enercoop", "FlexiWatt 2 saisons + Pointe Mobile"),
        "sans_pointe": ("Enercoop", "FlexiWatt 2 saisons"),
        "octopus": ("Octopus Energy", "Eco Saison"),
        "tempo": ("EDF", "Tempo"),
    }[choix]
    prix = dict(
        hc_price_winter=0.18,
        hp_price_winter=0.26,
        hc_price_summer=0.12,
        hp_price_summer=0.20,
        peak_day_price=0.55 if choix == "pointe" else None,
    )
    if choix == "tempo":
        prix = {f"tempo_{tag}": valeur for tag, valeur in TEMPO.items()}
    moteur = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with moteur.begin() as connexion:
            await connexion.run_sync(Base.metadata.create_all)
        async with async_sessionmaker(moteur, expire_on_commit=False)() as session:
            session.add(User(id="u", email="u@example.invalid", hashed_password="x", client_id="id", client_secret="x"))
            session.add(EnergyProvider(id="f", name=fournisseur))
            await session.flush()
            session.add(
                EnergyOffer(
                    id="offre",
                    provider_id="f",
                    name=nom,
                    offer_type="TEMPO" if choix == "tempo" else "SEASONAL",
                    subscription_price=10,
                    power_kva=9,
                    **prix,
                )
            )
            await session.flush()
            session.add(
                PDL(
                    id="pdl",
                    user_id="u",
                    usage_point_id=PRM,
                    selected_offer_id="offre",
                    subscribed_power=9,
                    pricing_option="TEMPO" if choix == "tempo" else "HC_HP",
                    offpeak_hours={"ranges": ["22:00-06:00"]},
                    is_active=True,
                    has_consumption=True,
                    has_production=False,
                )
            )
            await session.commit()
            yield session
    finally:
        await moteur.dispose()


async def calendrier(db, *, rouges=(), bleus=()):
    for couleur, jours in ((TempoColor.RED, rouges), (TempoColor.BLUE, bleus)):
        for jour in jours:
            db.add(TempoDay(id=jour.isoformat(), date=datetime.combine(jour, time(), UTC), color=couleur))
    await db.commit()


async def releves(db, *jours):
    """Un kWh par heure, soit 10 HC et 14 HP un jour ouvré d'hiver."""
    for jour in jours:
        champs = dict(usage_point_id=PRM, date=jour)
        db.add(ConsumptionData(**champs, granularity=DataGranularity.DAILY, value=24000))
        db.add_all(
            ConsumptionData(
                **champs,
                granularity=DataGranularity.DETAILED,
                value=1000,
                interval_start=f"{h:02}:00",
                raw_data={"p": "PT60M"},
            )
            for h in range(24)
        )
    await db.commit()


def instant(jour, heure):
    return datetime.combine(jour, time(heure), PARIS)


async def panneau(db):
    ha = HomeAssistantExporter({})
    conso = await ha._get_consumption_statistics_by_tariff(db, PRM)
    cout = await ha._get_cost_statistics_by_tariff(db, PRM, conso)
    return conso, cout


def heures(series):
    points = {
        datetime.fromisoformat(point["start"]): (tarif, point["state"])
        for tarif, points in series.items()
        for point in points
    }
    assert len(points) == sum(map(len, series.values()))
    return points


async def test_kwh_independants_des_couleurs(db):
    await releves(db, *HIVER)
    ha = HomeAssistantExporter({})
    avant = await ha._get_consumption_statistics_by_tariff(db, PRM)
    await calendrier(db, rouges=[J17], bleus=[J18])
    apres = await ha._get_consumption_statistics_by_tariff(db, PRM)
    assert len(heures(avant)) == 72
    assert apres == avant


@pytest.mark.parametrize(
    "jour,rouge,creuses,hc,hp",
    [
        pytest.param(J17, True, HC_HIVER, 0.18, 0.55, id="rouge"),
        pytest.param(J18, False, HC_HIVER, 0.18, 0.26, id="bleu"),
        pytest.param(date(2026, 4, 2), True, HC_ETE, 0.12, 0.20, id="rouge_avril"),
        pytest.param(date(2026, 10, 30), None, HC_ETE, 0.12, 0.20, id="octobre_sans_couleur"),
    ],
)
async def test_panneau_par_heure(db, jour, rouge, creuses, hc, hp):
    await releves(db, jour)
    if rouge is not None:
        await calendrier(db, rouges=[jour] if rouge else [], bleus=[] if rouge else [jour])
    conso, cout = await panneau(db)
    prix = heures(cout)
    assert len(prix) == 24
    assert prix[instant(jour, 10)] == ("hp", hp)
    for h in range(24):
        assert prix.get(instant(jour, h)) == (("hc", hc) if h in creuses else ("hp", hp)), h
    assert heures(conso) == {instant(jour, h): ("hc" if h in creuses else "hp", 1) for h in range(24)}


async def test_quota_par_saison(db):
    """Les quatorze premiers rouges sont sans relevé. Le 2 novembre est le premier lundi du nouveau quota."""
    novembre = date(2026, 11, 2)
    await calendrier(db, rouges=(*ROUGES, novembre))
    jours = (R15, R16, R17, novembre)
    await releves(db, *jours)
    _, cout = await panneau(db)
    prix = heures(cout)
    assert [prix.get(instant(j, 10)) for j in jours] == [("hp", p) for p in (0.55, 0.26, 0.26, 0.55)]


class Enregistreur(FakeRecorder):
    """Conserve chaque écriture, même si elle remplace une ligne identique."""

    def __init__(self):
        super().__init__()
        self.envois = Counter()

    def handle(self, msg):
        if msg["type"] == "recorder/import_statistics":
            serie = msg["metadata"]["statistic_id"]
            self.envois.update((serie, datetime.fromisoformat(p["start"])) for p in msg["stats"])
        return super().handle(msg)

    async def importer(self, db, *, differentiel=False):
        self.envois.clear()
        ha = HomeAssistantExporter(
            {"ha_url": "http://example.invalid", "ha_token": "jeton", "statistic_id_prefix": "med311"}
        )
        ha._ws_connect = self.connect
        resultat = await ha.import_statistics(db, [PRM], incremental=differentiel, sync_delay_ms=0)
        assert resultat["success"] and not resultat["errors"], resultat
        return resultat


async def test_quota_en_differentiel(db, monkeypatch):
    figer_hier(monkeypatch, R17)
    reprise = date(2026, 1, 30)
    await calendrier(db, rouges=PREMIERS_ROUGES, bleus=[reprise])
    ha = Enregistreur()
    await releves(db, reprise)
    await ha.importer(db)
    await calendrier(db, rouges=[R15, R16, R17])
    await releves(db, R15, R16, R17)
    await ha.importer(db, differentiel=True)
    hp = ha.rows[f"{COUT}_hp"]
    assert [hp[instant(j, 10)]["state"] for j in (R15, R16, R17)] == [0.55, 0.26, 0.26]


@pytest.mark.parametrize("hier,hp", [(R15, 0.55), (R16, 0.26), (R17, 0.26)], ids=["15e", "16e", "17e"])
async def test_quota_prix_hier(db, monkeypatch, hier, hp):
    figer_hier(monkeypatch, hier)
    await calendrier(db, rouges=[j for j in ROUGES if j <= hier])
    await releves(db, hier)
    assert await HomeAssistantExporter({})._get_pdl_prices(db, PRM) == {"hc": 0.18, "hp": hp}


def verifier_consommation(ha, jours):
    points = [
        (debut, ligne["state"])
        for serie, lignes in ha.rows.items()
        if serie.startswith(CONSO)
        for debut, ligne in lignes.items()
    ]
    assert sorted(points) == [(instant(j, h), 1) for j in jours for h in range(24)]


@pytest.mark.parametrize("vide", [False, True], ids=["retard", "vide"])
async def test_arret_du_cout_seul(db, vide):
    if vide:
        jours = [date(2026, 10, 30) + timedelta(days=i) for i in range(5)]
        connus = jours[:2]
    else:
        jours = HIVER
        connus = [J17]
        await calendrier(db, bleus=connus)
    await releves(db, *jours)
    ha = Enregistreur()
    await ha.importer(db)
    verifier_consommation(ha, jours)
    total = ha.rows.get(COUT, {})
    assert len(total) == 24 * len(connus)
    assert total.keys() == {instant(j, h) for j in connus for h in range(24)}
    for tarif in ("hc", "hp"):
        assert ha.rows.get(f"{COUT}_{tarif}", {}).keys() == ha.rows[f"{CONSO}_{tarif}"].keys() & total.keys()


@pytest.mark.parametrize("connus", [[J17], []], ids=["retard", "vide"])
async def test_rattrapage_des_couts(db, connus):
    """Calendrier vide au premier import : aucun coût dans HA, et l'historique est tout de même chiffré ensuite."""
    await releves(db, *HIVER)
    await calendrier(db, bleus=connus)
    ha = Enregistreur()
    await ha.importer(db)
    await calendrier(db, rouges=[J18], bleus=[j for j in (J17, J19) if j not in connus])
    await ha.importer(db, differentiel=True)
    attendus = Counter()
    for jour in (j for j in HIVER if j not in connus):
        for h in range(24):
            tarif = "hc" if h in HC_HIVER else "hp"
            attendus[COUT, instant(jour, h)] += 1
            attendus[f"{COUT}_{tarif}", instant(jour, h)] += 1
    assert ha.envois == attendus
    verifier_consommation(ha, HIVER)
    cumuls = Counter()
    for jour, hp in zip(HIVER, (0.26, 0.55, 0.26)):
        for h in range(24):
            tarif, prix = ("hc", 0.18) if h in HC_HIVER else ("hp", hp)
            for serie in (COUT, f"{COUT}_{tarif}"):
                cumuls[serie] += prix
                assert ha.rows[serie][instant(jour, h)] == pytest.approx({"state": prix, "sum": cumuls[serie]})
    await ha.importer(db, differentiel=True)
    assert not ha.envois


async def test_trou_du_calendrier(db):
    await releves(db, *HIVER)
    await calendrier(db, rouges=[J17, J19])
    ha = Enregistreur()
    resultat = await ha.importer(db)
    assert any(PRM in message and J18.isoformat() in message for message in resultat["warnings"]), resultat["warnings"]
    total = ha.rows[COUT]
    assert len(total) == 72
    for h in range(24):
        assert total[instant(J18, h)]["state"] == (0.18 if h in HC_HIVER else 0.26)
    assert total[instant(J19, 10)]["state"] == 0.55


@pytest.fixture
def publication():
    ha = HomeAssistantExporter({})
    ha._publish_sensor_old_format = AsyncMock()
    return ha


async def test_capteurs_rouge(db, publication):
    await releves(db, J19)
    await calendrier(db, rouges=[J19])
    await publication._export_cost_sensors(MagicMock(), StatisticsService(db), db, PRM)
    capteurs = {
        appel.kwargs["topic"].split("/")[0].removeprefix(f"{publication.prefix}_"): appel.kwargs
        for appel in publication._publish_sensor_old_format.await_args_list
    }
    assert {nom: c["state"] for nom, c in capteurs.items()} == {"cost_hc": 1.80, "cost_hp": 7.70, "cost": 9.50}
    assert capteurs["cost_hp"]["attributes"]["price_kwh"] == 0.55
    assert capteurs["cost_hc"]["attributes"]["price_kwh"] == 0.18


async def test_capteurs_sans_couleur(db, publication):
    await releves(db, J19)
    await calendrier(db, bleus=[J18])
    nombre = await publication._export_cost_sensors(MagicMock(), StatisticsService(db), db, PRM)
    assert nombre == 0
    publication._publish_sensor_old_format.assert_not_awaited()
    assert await publication._get_pdl_prices(db, PRM) == {}


async def carte(db, publication):
    await publication._export_linky_card_stats(MagicMock(), StatisticsService(db), db, PRM)
    attributs = publication._publish_sensor_old_format.await_args.kwargs["attributes"]
    return {cle: list(map(float, attributs[f"dailyweek_{cle}"].split(","))) for cle in ("cost", "costHC", "costHP")}


async def test_carte_quota_sur_31_jours(db, publication, monkeypatch):
    """Les quatorze rouges de décembre précèdent la fenêtre du 5 janvier au 4 février."""
    figer_hier(monkeypatch, R17)
    bleus = [date(2026, 1, 5) + timedelta(days=i) for i in range(28)]
    await calendrier(db, rouges=ROUGES, bleus=bleus)
    await releves(db, *bleus, R15, R16, R17)
    valeurs = await carte(db, publication)
    assert len(valeurs["cost"]) == 31
    assert valeurs["cost"][:3] == [5.44, 5.44, 9.50]
    assert valeurs["costHC"][:3] == [1.80, 1.80, 1.80]
    assert valeurs["costHP"][:3] == [3.64, 3.64, 7.70]
    assert valeurs["cost"][3:] == ([4.32] * 2 + [5.44] * 5) * 4
    assert publication._publish_sensor_old_format.await_args.kwargs["attributes"]["daily_cost"] == 5.44


async def test_carte_sans_couleur_hier(db, publication):
    await calendrier(db, rouges=[J18], bleus=[J17])
    await releves(db, *HIVER)
    valeurs = await carte(db, publication)
    assert valeurs["cost"][:3] == [-1, 9.50, 5.44]
    assert valeurs["costHC"][:3] == [-1, 1.80, 1.80]
    assert valeurs["costHP"][:3] == [-1, 7.70, 3.64]


@pytest.mark.parametrize("actif", [True, False], ids=["actif_sans_export", "inactif_energie"])
@pytest.mark.parametrize(
    "db,necessaire", [("pointe", True), ("sans_pointe", False), ("octopus", False), ("tempo", True)], indirect=["db"]
)
async def test_besoin_tempo(db, actif, necessaire):
    if not actif:
        pdl = await db.get(PDL, "pdl")
        pdl.is_active = False
        config = {"mqtt_enabled": False, "energy_enabled": True, "export_rte_tempo": False, "export_edf_tempo": False}
        db.add(
            ExportConfig(
                name="ha", export_type=ExportType.HOME_ASSISTANT, config=config, is_enabled=True, usage_point_ids=[PRM]
            )
        )
        await db.commit()
    assert await calendar_demand.tempo_needed(db) is necessaire


@pytest.mark.parametrize("db", ["sans_pointe", "octopus"], indirect=True)
async def test_cout_sans_calendrier_hors_pointe(db):
    await releves(db, J19)
    _, cout = await panneau(db)
    assert heures(cout).keys() == {instant(J19, h) for h in range(24)}


@pytest.mark.parametrize("db", ["tempo"], indirect=True)
async def test_tempo_change_de_couleur_a_six_heures(db):
    await calendrier(db, bleus=[J17], rouges=[J18])
    await releves(db, J18)
    conso, cout = await panneau(db)
    tarifs = ["blue_hc"] * 6 + ["red_hp"] * 16 + ["red_hc"] * 2
    assert heures(conso) == {instant(J18, h): (tag, 1) for h, tag in enumerate(tarifs)}
    assert heures(cout) == {instant(J18, h): (tag, TEMPO[tag]) for h, tag in enumerate(tarifs)}
