"""Cohérence de la PR #125 (coûts, Pmax) avec les conventions de main 2.13.x (MED-100)

Ces tests décrivent ce que la fusion doit respecter : une seule définition par méthode, noms
d'entités passant par `entity_language` (#172), unique_id/entity_id stables entre fr et en,
et capteurs de coût cohérents entre eux (HP + HC = total, MED-93).
"""

import ast
import inspect
import json
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.services.exporters import home_assistant as ha_module
from src.services.exporters.home_assistant import HomeAssistantExporter
from src.services.exporters.tariff import TariffProfile

PDL = "12345678901234"


def exporter(language: str | None = None) -> HomeAssistantExporter:
    config: dict[str, Any] = {"mqtt_broker": "mqtt.local"}
    if language is not None:
        config["entity_language"] = language
    return HomeAssistantExporter(config)


def discovery_configs(client: MagicMock) -> list[dict[str, Any]]:
    """Payloads Discovery (topics .../config) réellement publiés sur le faux client MQTT"""
    return [
        json.loads(c.kwargs["payload"])
        for c in client.publish.await_args_list
        if c.args[0].endswith("/config") and c.kwargs.get("payload")
    ]


def uid(config: dict[str, Any]) -> str:
    """Identifiant unique d'un payload Discovery (capteur : uniq_id, binary_sensor : unique_id)"""
    return str(config.get("uniq_id") or config.get("unique_id"))


def fake_client() -> MagicMock:
    client = MagicMock()
    client.publish = AsyncMock()
    return client


def fake_stats(day_wh: float = 10000) -> MagicMock:
    stats = MagicMock()
    stats.get_day_total = AsyncMock(return_value=day_wh)
    # La version de main de _export_production_stats vérifie has_production via stats.db
    stats.db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=True)))
    return stats


def test_methodes_de_l_exporter_definies_une_seule_fois() -> None:
    """Une seconde définition masque la première sans erreur (ni ruff, ni Python)"""
    tree = ast.parse(inspect.getsource(ha_module))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "HomeAssistantExporter")
    names = Counter(n.name for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
    assert {name: n for name, n in names.items() if n > 1} == {}


@pytest.mark.parametrize(
    ("method", "expected_fr", "expected_en"),
    [
        ("_export_consumption_stats", "Consommation 7 derniers jours", "consumption last7day"),
        ("_export_production_stats", "Production 7 derniers jours", "production last7day"),
    ],
)
async def test_stats_glissantes_suivent_entity_language(method: str, expected_fr: str, expected_en: str) -> None:
    """Chemin réel de l'export (include_main=False) : le nom doit venir de entity_language"""
    for language, expected in (("fr", expected_fr), ("en", expected_en)):
        client = fake_client()
        exp = exporter(language)
        await getattr(exp, method)(client, fake_stats(), PDL, include_main=False)
        names = [c["name"] for c in discovery_configs(client)]
        assert expected in names, f"{language}: {names}"


async def run_cost_and_max_power(language: str) -> list[dict[str, Any]]:
    exp = exporter(language)
    client = fake_client()
    stats = fake_stats()
    stats.get_max_power_history = AsyncMock(
        return_value={__import__("datetime").date.today() - __import__("datetime").timedelta(days=1): {"va": 5200, "kva": 5.2, "time": "18:30:00"}}
    )
    db = MagicMock()
    db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=6)))
    with (
        patch.object(exp, "_get_pdl_contract_info", AsyncMock(return_value=(TariffProfile("HC_HP"), [], 6))),
        patch.object(exp, "_get_pdl_prices", AsyncMock(return_value={"hp": 0.25, "hc": 0.15})),
        patch.object(exp, "_has_full_detailed_day", AsyncMock(return_value=True)),
        patch.object(
            exp, "_get_hp_hc_summary", AsyncMock(return_value={"yesterday_hp_kwh": 8.0, "yesterday_hc_kwh": 2.0})
        ),
    ):
        await exp._export_cost_sensors(client, stats, db, PDL)
        await exp._export_max_power_sensor(client, stats, db, PDL)
    return discovery_configs(client)


async def test_capteurs_cout_et_pmax_ont_un_nom_localise_et_des_identifiants_stables() -> None:
    fr = await run_cost_and_max_power("fr")
    en = await run_cost_and_max_power("en")

    # Les capteurs attendus sont bien publiés (garde contre une preuve à vide)
    assert len(fr) == len(en) >= 5
    # Identifiants inchangés d'une langue à l'autre (cartes et automatisations)
    ids_fr = [uid(c) for c in fr]
    assert ids_fr == [uid(c) for c in en]
    # Mais le NOM affiché suit entity_language : aucun nom français identique au nom anglais
    same = [uid(c) for c, e in zip(fr, en, strict=True) if c["name"] == e["name"]]
    assert same == [], f"noms non localisés : {same}"


async def test_hp_plus_hc_egale_le_cout_total_sans_donnee_detaillee() -> None:
    """Sans résumé HC/HP, le total existe : les capteurs HP et HC ne doivent pas annoncer 0 EUR"""
    exp = exporter("fr")
    client = fake_client()
    published: dict[str, Any] = {}

    async def capture(_client: Any, **kwargs: Any) -> None:
        published[kwargs["unique_id"]] = kwargs["state"]

    with (
        patch.object(exp, "_get_pdl_contract_info", AsyncMock(return_value=(TariffProfile("HC_HP"), [], 6))),
        patch.object(exp, "_get_pdl_prices", AsyncMock(return_value={"hp": 0.25, "hc": 0.15})),
        patch.object(exp, "_has_full_detailed_day", AsyncMock(return_value=True)),
        patch.object(exp, "_get_hp_hc_summary", AsyncMock(return_value=None)),
        patch.object(exp, "_publish_sensor_old_format", AsyncMock(side_effect=capture)),
    ):
        await exp._export_cost_sensors(client, fake_stats(10000), MagicMock(), PDL)

    total = published[f"myelectricaldata_linky_{PDL}_cost"]
    hp = published.get(f"myelectricaldata_linky_{PDL}_cost_hp")
    hc = published.get(f"myelectricaldata_linky_{PDL}_cost_hc")
    assert total > 0
    # Soit les capteurs par tarif sont absents (inconnu), soit leur somme vaut le total : jamais 0 + 0
    assert (hp is None and hc is None) or round((hp or 0) + (hc or 0), 2) == total


async def run_tempo_cost(hours: dict[str, list[dict[str, Any]]], detailed: bool = True) -> dict[str, Any]:
    exp = exporter("fr")
    published: dict[str, Any] = {}

    async def capture(_client: Any, **kwargs: Any) -> None:
        published[kwargs["unique_id"]] = kwargs["state"]

    prices = {f"{c}_{p}": 0.2 for c in ("blue", "white", "red") for p in ("hc", "hp")}
    prices["red_hp"] = 0.7
    with (
        patch.object(exp, "_get_pdl_contract_info", AsyncMock(return_value=(TariffProfile("TEMPO"), [], 6))),
        patch.object(exp, "_get_pdl_prices", AsyncMock(return_value=prices)),
        patch.object(exp, "_has_full_detailed_day", AsyncMock(return_value=detailed)),
        patch.object(exp, "_get_consumption_statistics_by_tariff", AsyncMock(return_value=hours)),
        patch.object(exp, "_publish_sensor_old_format", AsyncMock(side_effect=capture)),
    ):
        await exp._export_cost_sensors(fake_client(), fake_stats(10000), MagicMock(), PDL)
    return published


def tempo_day_hours(day: date) -> dict[str, list[dict[str, Any]]]:
    """Hier jour rouge : 0h-6h en blanc HC (couleur de la veille), 6h-22h rouge HP, 22h-24h rouge HC"""
    hours: dict[str, list[dict[str, Any]]] = {"white_hc": [], "red_hp": [], "red_hc": []}
    for hour in range(24):
        tag = "white_hc" if hour < 6 else "red_hp" if hour < 22 else "red_hc"
        hours[tag].append({"start": f"{day.isoformat()}T{hour:02d}:00:00+01:00", "state": 0.5, "sum": 0.0})
    # Heure de l'avant-veille, hors de la journée chiffrée
    hours["white_hc"].insert(0, {"start": f"{(day - timedelta(days=1)).isoformat()}T23:00:00+01:00", "state": 9.0, "sum": 0.0})
    return hours


async def test_tempo_ne_publie_pas_de_cout_par_couleur_fige_a_zero() -> None:
    """Un capteur monétaire figé à 0.0 alors que la consommation d'hier est > 0 est faux : Tempo ne
    publie que le coût global, calculé heure par heure avec la couleur du jour Tempo"""
    yesterday = date.today() - timedelta(days=1)
    published = await run_tempo_cost(tempo_day_hours(yesterday))

    # 6 h blanc HC + 16 h rouge HP + 2 h rouge HC : 6x0.5x0.2 + 16x0.5x0.7 + 2x0.5x0.2
    assert published[f"myelectricaldata_linky_{PDL}_cost"] == round(0.6 + 5.6 + 0.2, 2)
    assert set(published) == {f"myelectricaldata_linky_{PDL}_cost"}


async def test_tempo_sans_detail_horaire_ne_publie_pas_de_cout() -> None:
    """Données journalières seules ou couleur d'hier pas encore publiée : pas de coût moyen inventé"""
    yesterday = date.today() - timedelta(days=1)
    daily_only = {"blue_hc": [{"start": f"{yesterday.isoformat()}T00:00:00+01:00", "state": 10.0, "sum": 10.0}]}
    assert await run_tempo_cost(daily_only) == {}
    assert await run_tempo_cost({}) == {}


def test_serie_cout_total_cumule_les_tarifs_et_suit_le_changement_d_heure() -> None:
    """La série globale additionne les cumuls de chaque tarif sur la période lue ; au passage à l'heure
    d'hiver, 02:00+02:00 précède 02:00+01:00 (tri sur la date, pas sur la chaîne). La reprise sur les
    cumuls de HA se fait ensuite sur SON point de reprise (_continue_series), pas ceux des tarifs"""
    cost_by_tariff = {
        "hc": [
            {"start": "2026-10-25T02:00:00+01:00", "state": 0.2, "sum": 10.4},
            {"start": "2026-10-25T02:00:00+02:00", "state": 0.2, "sum": 10.2},
        ],
        "hp": [{"start": "2026-10-25T03:00:00+01:00", "state": 1.0, "sum": 21.0}],
    }
    series = HomeAssistantExporter._total_cost_series(cost_by_tariff)

    assert [row["start"] for row in series] == [
        "2026-10-25T02:00:00+02:00",
        "2026-10-25T02:00:00+01:00",
        "2026-10-25T03:00:00+01:00",
    ]
    assert [row["sum"] for row in series] == [10.2, 10.4, 31.4]


@pytest.mark.asyncio
async def test_cout_total_statistique_externe_reprise_apres_son_point() -> None:
    """Coût total importé en statistique externe <prefix>:cost_<pdl> (jamais sur l'entité du capteur,
    dont le recorder calcule seul la somme), heures postérieures à SON point de reprise seulement,
    somme continue avec celle de HA (MED-100)"""
    exp = exporter()
    # Coût lu en base sur toute la période (cumuls depuis 0), comme le rend _get_cost_statistics_by_tariff
    cost_full = {
        "hc": [
            {"start": "2026-10-05T01:00:00+02:00", "state": 0.2, "sum": 0.2},
            {"start": "2026-10-05T02:00:00+02:00", "state": 0.3, "sum": 0.5},
        ],
        "hp": [{"start": "2026-10-05T03:00:00+02:00", "state": 1.0, "sum": 1.0}],
    }
    exp._get_cost_statistics_by_tariff = AsyncMock(return_value=cost_full)  # type: ignore[method-assign]
    # Tarifs en avance sur le total (HC repris à 02:00) : le total ne s'aligne pas sur eux
    cost_by_tariff, total_cost = await exp._cost_series_for_import(
        MagicMock(), "mypfx", PDL, {}, {"hc": 10.5, "hp": 20.0}, {"hc": datetime.fromisoformat("2026-10-05T02:00:00+02:00")},
        {f"mypfx:cost_{PDL}": 30.2}, {f"mypfx:cost_{PDL}": "2026-10-05T01:00:00+02:00"},
    )
    assert [(row["start"], row["sum"]) for row in cost_by_tariff["hc"]] == []
    assert [(row["start"], row["sum"]) for row in cost_by_tariff["hp"]] == [("2026-10-05T03:00:00+02:00", 21.0)]
    calls: list[tuple[list[dict[str, Any]], dict[str, Any]]] = []

    async def fake_chunks(ws: Any, stats: list[dict[str, Any]], metadata: dict[str, Any], **kwargs: Any):
        calls.append((stats, metadata))
        return len(stats), kwargs["msg_id_start"] + 1, []

    with patch.object(exp, "_import_stats_in_chunks", side_effect=fake_chunks):
        msg_id, errors = await exp._import_total_cost_statistics(
            MagicMock(), "mypfx", PDL, total_cost, 7, 2000, 0
        )

    assert (msg_id, errors) == (8, [])
    [(stats, metadata)] = calls
    assert metadata["statistic_id"] == f"mypfx:cost_{PDL}"
    assert metadata["source"] == "mypfx"
    assert metadata["unit_of_measurement"] == "EUR"
    assert metadata["has_sum"] is True
    # 01:00 est le point de reprise du total (somme HA 30.2) : non réémis, la suite le prolonge
    assert [(row["start"], row["sum"]) for row in stats] == [
        ("2026-10-05T02:00:00+02:00", 30.5),
        ("2026-10-05T03:00:00+02:00", 31.5),
    ]


def test_cout_total_retrouve_par_la_recherche_des_points_de_reprise() -> None:
    """La série <prefix>:cost_<pdl> appartient à son PDL (point de reprise, import différentiel)
    sans être prise pour un tarif <prefix>:cost_<pdl>_<tarif>"""
    other = "98765432109876"
    assert HomeAssistantExporter._statistic_belongs_to("mypfx", f"mypfx:cost_{PDL}", [PDL])
    assert not HomeAssistantExporter._statistic_belongs_to("mypfx", f"mypfx:cost_{other}", [PDL])
    assert HomeAssistantExporter._total_cost_resume("mypfx", PDL, {}) is None
    state = HomeAssistantExporter._extract_per_pdl_state(
        "mypfx", PDL, {f"mypfx:cost_{PDL}": 30.2}, {f"mypfx:cost_{PDL}": "2026-10-05T01:00:00+02:00"}
    )
    assert state == ({}, {}, 0.0, {}, {}, None)


async def test_tempo_avec_total_journalier_seul_ne_publie_pas_de_cout() -> None:
    """Sans relevés détaillés, le repli journalier répartit value / 24 sur 24 heures : la couleur et la
    période HP/HC de ces heures sont fictives, le coût aussi"""
    yesterday = date.today() - timedelta(days=1)
    hours = {"blue_hp": [
        {"start": f"{yesterday.isoformat()}T{h:02d}:00:00+01:00", "state": 0.5, "sum": 0.0} for h in range(24)
    ]}
    assert await run_tempo_cost(hours, detailed=False) == {}
    # Même série avec les relevés détaillés d'hier : le coût est publié
    assert f"myelectricaldata_linky_{PDL}_cost" in await run_tempo_cost(hours, detailed=True)


async def test_hc_hp_avec_releves_d_hier_incomplets_publie_un_total_estime_sans_capteurs_par_tarif() -> None:
    """Sans les relevés détaillés d'hier, le résumé HP/HC vaut 0 : le coût ne doit pas tomber à 0 EUR"""
    exp = exporter("fr")
    published: dict[str, Any] = {}
    attributes: dict[str, Any] = {}

    async def capture(_client: Any, **kwargs: Any) -> None:
        published[kwargs["unique_id"]] = kwargs["state"]
        attributes[kwargs["unique_id"]] = kwargs["attributes"]

    zeros = {"yesterday_hp_kwh": 0.0, "yesterday_hc_kwh": 0.0}
    with (
        patch.object(exp, "_get_pdl_contract_info", AsyncMock(return_value=(TariffProfile("HC_HP"), [], 6))),
        patch.object(exp, "_get_pdl_prices", AsyncMock(return_value={"hp": 0.25, "hc": 0.15})),
        patch.object(exp, "_has_full_detailed_day", AsyncMock(return_value=False)),
        patch.object(exp, "_get_hp_hc_summary", AsyncMock(return_value=zeros)),
        patch.object(exp, "_publish_sensor_old_format", AsyncMock(side_effect=capture)),
    ):
        await exp._export_cost_sensors(fake_client(), fake_stats(10000), MagicMock(), PDL)

    assert set(published) == {f"myelectricaldata_linky_{PDL}_cost"}
    assert published[f"myelectricaldata_linky_{PDL}_cost"] == 2.5
    assert attributes[f"myelectricaldata_linky_{PDL}_cost"]["estimated"] is True


async def test_pmax_sans_historique_ne_publie_rien_et_n_interroge_pas_le_repli_sur_la_veille() -> None:
    """Le repli get_max_power_day relisait les DETAILED en W moyens : pas de VA fiable, rien n'est publié"""
    exp = exporter("fr")
    client = fake_client()
    stats = fake_stats()
    stats.get_max_power_history = AsyncMock(return_value={})
    stats.get_max_power_day = AsyncMock(return_value=(7.5, "12:00:00"))
    db = MagicMock()
    db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=6)))

    assert await exp._export_max_power_sensor(client, stats, db, PDL) == 0
    stats.get_max_power_day.assert_not_called()
    assert discovery_configs(client) == []


def offer_for(offer_type: str, **fields: Any) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(id="o1", provider_id="p", name="Offre test", offer_type=offer_type, **fields)


async def prices_for(offer: Any, family: str, day: date, zen_flex_days: dict[date, Any] | None = None) -> dict[str, float]:
    from types import SimpleNamespace

    exp = exporter("fr")
    pdl = SimpleNamespace(usage_point_id=PDL, selected_offer_id="o1", pricing_option=family)
    offer_result = MagicMock(scalar_one_or_none=MagicMock(return_value=offer))
    pdl_result = MagicMock(scalar_one_or_none=MagicMock(return_value=pdl))
    db = MagicMock()
    # Nom du fournisseur, inconnu ici : lu pour les seules offres de week-end et saisonnières (MED-311)
    provider_result = MagicMock(scalar_one_or_none=MagicMock(return_value=None))
    db.execute = AsyncMock(side_effect=[pdl_result, offer_result, provider_result])
    with (
        patch.object(exp, "_get_pdl_contract_info", AsyncMock(return_value=(TariffProfile(family), [], 6))),
        patch.object(exp, "_get_zen_flex_days", AsyncMock(return_value=zen_flex_days or {})),
    ):
        return await exp._get_pdl_prices(db, PDL, day)


async def test_prix_offre_saisonniere_suit_la_saison_du_jour() -> None:
    offer = offer_for(
        "SEASONAL", hp_price_winter=0.30, hp_price_summer=0.20, hc_price_winter=0.18, hc_price_summer=0.12
    )
    assert await prices_for(offer, "HC_HP", date(2026, 1, 14)) == {"hp": 0.30, "hc": 0.18}
    assert await prices_for(offer, "HC_HP", date(2026, 7, 14)) == {"hp": 0.20, "hc": 0.12}


async def test_prix_offre_week_end_suit_le_jour_de_la_semaine() -> None:
    offer = offer_for("BASE_WEEKEND", base_price=0.25, base_price_weekend=0.18)
    assert await prices_for(offer, "BASE", date(2026, 10, 31)) == {"base": 0.18}  # samedi
    assert await prices_for(offer, "BASE", date(2026, 10, 30)) == {"base": 0.25}  # vendredi


async def test_prix_zen_flex_sans_calendrier_pour_le_jour_n_a_pas_de_repli() -> None:
    from src.models.zen_flex_day import ZenFlexDayType

    offer = offer_for(
        "ZEN_FLEX", hp_price_winter=0.72, hp_price_summer=0.21, hc_price_winter=0.20, hc_price_summer=0.15
    )
    offer.name = "Zen Flex"
    day = date(2026, 1, 14)
    # Jour inconnu : {} (et non un Tarif Bleu ou un défaut réglementé)
    assert await prices_for(offer, "HC_HP", day) == {}
    # Jour Sobriété : prix Sobriété (hiver ici, HP le plus cher)
    sobriete = await prices_for(offer, "HC_HP", day, {day: ZenFlexDayType.SOBRIETE})
    assert sobriete["hp"] == 0.72


def test_prix_de_repli_tarif_bleu_ignore_les_grilles_perimees() -> None:
    """Le repli passe par tarif_bleu_fallback_query : grille active, non expirée, la plus récente"""
    sql = str(ha_module.tarif_bleu_fallback_query("BASE", 6).compile(compile_kwargs={"literal_binds": False})).lower()
    assert "is_active" in sql
    assert "valid_to" in sql
    assert "order by" in sql and "valid_from" in sql


@pytest.mark.asyncio
async def test_import_du_cout_total_vide_n_appelle_pas_home_assistant() -> None:
    """Rien à émettre pour le total (déjà à jour) : aucun message WebSocket, msg_id inchangé"""
    exp = exporter()
    with patch.object(exp, "_import_stats_in_chunks", AsyncMock()) as chunks:
        assert await exp._import_total_cost_statistics(MagicMock(), "mypfx", PDL, [], 7, 2000, 0) == (7, [])
    chunks.assert_not_awaited()


@pytest.mark.asyncio
async def test_incremental_since_relit_tout_tant_que_le_cout_total_n_a_pas_de_reprise() -> None:
    """Séries de coût par tarif présentes, total absent : relecture complète (None) pour que le total
    rattrape l'historique ; total présent : son point de reprise compte comme les autres"""
    exp = exporter()
    exp._get_pdl_contract_info = AsyncMock(return_value=(TariffProfile("BASE"), [], 6))  # type: ignore[method-assign]
    tz = datetime.fromisoformat("2026-10-04T09:00:00+02:00").tzinfo
    t4 = datetime(2026, 10, 4, 9, tzinfo=tz)
    t5 = datetime(2026, 10, 5, 9, tzinfo=tz)

    assert await exp._incremental_since(MagicMock(), PDL, {"base": t5}, {"base": t5}, None, None) is None
    assert await exp._incremental_since(MagicMock(), PDL, {"base": t5}, {"base": t5}, None, t4) == t4
    # Sans aucune série de coût (pas d'offre ni de prix), le total ne force pas la relecture
    assert await exp._incremental_since(MagicMock(), PDL, {"base": t5}, {}, None, None) == t5


def detailed_rows_db(rows: list[tuple[str, dict[str, Any] | None]]) -> MagicMock:
    """Fausse session : relevés DETAILED (interval_start, raw_data) d'une journée"""
    db = MagicMock()
    db.execute = AsyncMock(return_value=MagicMock(all=MagicMock(return_value=rows)))
    return db


def quarter_hours(count: int, step: int = 15) -> list[tuple[str, dict[str, Any] | None]]:
    return [(f"{(i * step) // 60:02d}:{(i * step) % 60:02d}", {"p": f"PT{step}M"}) for i in range(count)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        (quarter_hours(48), False),  # PT15M : 48 lignes = 12 heures, pas une journée
        (quarter_hours(96), True),
        (quarter_hours(92), True),  # jour court du changement d'heure (23 h)
        (quarter_hours(46, 30), True),  # PT30M : 46 lignes = 23 heures
        ([(f"{i // 2:02d}:{(i % 2) * 30:02d}", None) for i in range(46)], True),  # pas absent : PT30M
        (quarter_hours(45, 30), False),
    ],
    ids=["pt15m-demi-journee", "pt15m-complet", "pt15m-23h", "pt30m-23h", "pas-par-defaut", "pt30m-incomplet"],
)
async def test_journee_detaillee_complete_selon_le_pas_des_releves(
    rows: list[tuple[str, dict[str, Any] | None]], expected: bool
) -> None:
    """Complétude d'une journée DETAILED mesurée en minutes couvertes, selon le pas de chaque relevé
    (revue Codex MED-100 : 46 lignes PT15M ne couvrent que 11 h 30)"""
    assert await exporter()._has_full_detailed_day(detailed_rows_db(rows), PDL, date(2026, 10, 5)) is expected
