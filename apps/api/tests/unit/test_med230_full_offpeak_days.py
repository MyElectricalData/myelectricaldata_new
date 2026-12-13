"""Jours entièrement HC (PR #268, MED-230)"""

import ast
import inspect
import textwrap
from collections.abc import AsyncIterator
from datetime import date

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.models.base import Base
from src.models.client_mode import ConsumptionData, ContractData, DataGranularity
from src.models.energy_provider import EnergyOffer, EnergyProvider
from src.models.pdl import PDL
from src.models.user import User
from src.services import sync
from src.services.enedis_contract import merge_offpeak_hours
from src.services.exporters.mqtt import MQTTExporter
from src.services.exporters.tariff import (
    is_offpeak,
    offpeak_fraction,
    parse_offpeak_ranges,
    ranges_for_day,
    with_seasons,
)


# F1, garde-fou vert : la présence explicite de la liste vide signifie une suppression.
def test_fusion_respecte_le_decochage_et_preserve_les_jours_lors_de_la_synchro() -> None:
    actuel = {"ranges": ["22:00-06:00"], "full_offpeak_weekdays": [2]}
    assert merge_offpeak_hours(actuel, {"ranges": ["22:00-06:00"], "full_offpeak_weekdays": []})["full_offpeak_weekdays"] == []
    for nouveau in ({"ranges": ["22:00-06:00"]}, ["22:00-06:00"]):
        assert merge_offpeak_hours(actuel, nouveau)["full_offpeak_weekdays"] == [2]


# F3, RED : la partie après minuit appartient au mardi entièrement HC.
def test_creneau_debordant_sur_un_jour_coche() -> None:
    assert offpeak_fraction(date(2026, 10, 5), 23 * 60 + 30, 60, [(720, 840)], full_days=frozenset({1})) == pytest.approx(0.5)


# Revue Codex : un jour coché qui déborde sur un lendemain non coché ne prolonge pas sa nature creuse.
def test_creneau_debordant_depuis_un_jour_coche_vers_un_jour_ordinaire() -> None:
    lundi_coche = frozenset({0})
    # 23h30 + 60 min : 30 min lundi (entièrement HC), 30 min mardi hors plage (HP)
    assert offpeak_fraction(date(2026, 10, 5), 23 * 60 + 30, 60, [(720, 840)], full_days=lundi_coche) == pytest.approx(0.5)
    # La suite suit les plages du mardi : 0h-0h30 en HC si une plage de nuit les couvre
    assert offpeak_fraction(date(2026, 10, 5), 23 * 60 + 30, 60, [(1320, 360)], full_days=lundi_coche) == pytest.approx(1.0)
    # Un créneau entièrement dans le jour coché reste à 1
    assert offpeak_fraction(date(2026, 10, 5), 23 * 60, 30, [(720, 840)], full_days=lundi_coche) == 1.0


def test_creneau_debordant_du_dimanche_vers_un_lundi_ordinaire_week_end_creux() -> None:
    # weekend_offpeak : le dimanche 23h30 + 60 min, la suite est celle du lundi (HP hors plage)
    assert offpeak_fraction(date(2026, 10, 11), 23 * 60 + 30, 60, [(720, 840)], weekend_offpeak=True) == pytest.approx(0.5)


# Garde-fou vert : le passage du vendredi au week-end est déjà géré.
def test_creneau_debordant_sur_un_weekend_creux() -> None:
    assert offpeak_fraction(date(2026, 10, 9), 23 * 60 + 30, 60, [(720, 840)], weekend_offpeak=True) == pytest.approx(0.5)


# Garde-fou vert : le jour coché prime sur la plage saisonnière.
def test_jour_coche_prioritaire_sur_les_plages_saisonnieres() -> None:
    mardi = date(2026, 10, 6)
    plages = with_seasons([(720, 840)], {"seasons": {"since": None, "summer": ["22:00-06:00"], "winter": ["22:00-06:00"]}})
    assert ranges_for_day(plages, mardi) == [(1320, 360)]
    assert is_offpeak(mardi, 10, 0, ranges_for_day(plages, mardi), full_days=frozenset({1}))


# Garde-fou vert : les jours cochés et le week-end creux se cumulent.
def test_jours_coches_et_weekend_creux_se_cumulent() -> None:
    plages = [(1320, 360)]
    assert is_offpeak(date(2026, 10, 10), 10, 0, plages, weekend_offpeak=True, full_days=frozenset({1}))
    assert is_offpeak(date(2026, 10, 6), 10, 0, plages, weekend_offpeak=True, full_days=frozenset({1}))
    assert not is_offpeak(date(2026, 10, 7), 10, 0, plages, weekend_offpeak=True, full_days=frozenset({1}))


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    tables = [User, PDL, ContractData, ConsumptionData, EnergyOffer, EnergyProvider]
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(lambda connection: Base.metadata.create_all(connection, tables=[t.__table__ for t in tables]))
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


# F4, RED : un jour complet suffit à rendre la ventilation calculable sans plage horaire.
async def test_resume_mqtt_jour_entier_sans_plage(db: AsyncSession) -> None:
    pdl = "12345678901234"
    db.add(PDL(usage_point_id=pdl, user_id="utilisateur-1", pricing_option="HC_HP", offpeak_hours={"ranges": [], "full_offpeak_weekdays": [6]}))
    db.add(ConsumptionData(usage_point_id=pdl, date=date(2026, 10, 4), granularity=DataGranularity.DETAILED, interval_start="12:00", value=2000, raw_data={"interval_length": "PT30M"}))
    await db.commit()
    exporter = MQTTExporter.__new__(MQTTExporter)
    exporter.config = {}
    profil, plages, _ = await exporter._get_pdl_contract_info(db, pdl)
    assert profil.family == "HC_HP"
    assert profil.full_offpeak_days == frozenset({6})
    assert plages == []
    resume = await exporter._get_hp_hc_summary(db, pdl, date(2026, 10, 5))
    assert resume is not None
    assert resume["yesterday_hc_kwh"] == pytest.approx(1.0)


# F6, RED : les métadonnées de jours ne sont jamais des plages horaires.
def test_analyse_ignore_les_jours_malformes_contenant_des_heures() -> None:
    assert parse_offpeak_ranges({"ranges": [], "full_offpeak_weekdays": ["12:00-14:00"]}) == []


# Garde-fou vert : le format Enedis reste analysé si ranges est vide.
def test_analyse_conserve_le_repli_enedis_avec_jours_coches() -> None:
    assert parse_offpeak_ranges({"ranges": [], "full_offpeak_weekdays": [5, 6], "default": "HC (22H00-6H00)"}) == [(1320, 360)]


# C1, RED : une seule définition au niveau du module.
def test_strip_nul_est_defini_une_seule_fois() -> None:
    arbre = ast.parse(inspect.getsource(sync))
    assert sum(isinstance(noeud, (ast.FunctionDef, ast.AsyncFunctionDef)) and noeud.name == "_strip_nul" for noeud in arbre.body) == 1


# C1, RED actuellement : la seconde définition ne nettoie pas les clés ni les surrogates.
def test_strip_nul_nettoie_cles_valeurs_et_surrogates_imbriques() -> None:
    assert sync._strip_nul({"cl\x00é": [{"autre\x00": "val\x00eur\ud800"}]}) == {"clé": [{"autre": "valeur"}]}


# C2, RED : l'inspection AST évite de reproduire la synchronisation complète et ses dépendances.
def test_synchro_contrat_ne_journalise_pas_de_warning_debug() -> None:
    arbre = ast.parse(textwrap.dedent(inspect.getsource(sync.SyncService._sync_contract)))
    warnings_debug = [
        noeud for noeud in ast.walk(arbre)
        if isinstance(noeud, ast.Call)
        and isinstance(noeud.func, ast.Attribute)
        and isinstance(noeud.func.value, ast.Name)
        and noeud.func.value.id == "logger"
        and noeud.func.attr == "warning"
        and any(isinstance(partie, ast.Constant) and isinstance(partie.value, str) and "[DEBUG]" in partie.value for partie in ast.walk(noeud))
    ]
    assert warnings_debug == []


# Garde-fou : la grille Tempo est fixée par le fournisseur, un jour coché n'y devient jamais HC entier.
async def test_tempo_ignore_les_jours_coches(db: AsyncSession) -> None:
    pdl = "12345678901235"
    db.add(PDL(usage_point_id=pdl, user_id="utilisateur-1", pricing_option="TEMPO", offpeak_hours={"ranges": ["22:00-06:00"], "full_offpeak_weekdays": [6]}))
    await db.commit()
    exporter = MQTTExporter.__new__(MQTTExporter)
    exporter.config = {}
    profil, _, _ = await exporter._get_pdl_contract_info(db, pdl)
    assert profil.family == "TEMPO"
    assert profil.full_offpeak_days == frozenset()
