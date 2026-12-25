"""Historique des coûts publié dans les attributs de la carte Linky."""

from datetime import UTC, date, datetime, time, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.models.tempo_day import TempoDay
from src.services.exporters import home_assistant
from tests.unit.test_med284_ha_cout_par_grille import (
    PDL_ID,
    catalogue,
    exporteur,
    grille,
    installer,
    selection,
    session_sqlite,
)


class DateExport(date):
    @classmethod
    def today(cls):
        return cls(2026, 8, 2)


class Stats:
    def __init__(self, jours):
        self.get_max_power_history = AsyncMock(return_value={})
        self.get_daily_totals_range = AsyncMock(return_value=dict.fromkeys(jours, 8000))
        self.get_detailed_range = AsyncMock(
            return_value=[
                (jour, heure, watts, 30) for jour in jours for heure, watts in [("04:00", 4000), ("10:00", 12000)]
            ]
        )
        self.get_hp_hc_year_total = AsyncMock(return_value=(186000, 62000))
        self.get_date_range_total = AsyncMock(return_value=0)
        self.get_month_total = AsyncMock(return_value=0)


@pytest.mark.parametrize(
    ("famille", "choix", "total", "hc", "hp"),
    [
        # 8 kWh à 0,2001 puis 0,1952, affichage du plus récent au plus ancien.
        ("BASE", "close", (1.60, 1.56), (-1, -1), (-1, -1)),
        # 2 HC + 6 HP : 0,3178 + 1,2852 en août, 0,3270 + 1,2486 en juillet.
        ("HC_HP", "close", (1.60, 1.58), (0.32, 0.33), (1.29, 1.25)),
        # À 4 h le 1er août, couleur rouge du 31 juillet et prix d'août.
        # Août : 2 × 0,1615 + 6 × 0,1654. Juillet : 2 × 0,1460 + 6 × 0,6468.
        ("TEMPO", "close", (1.32, 4.17), (0.32, 0.29), (0.99, 3.88)),
        # Zen Fixe : 8 × 0,32 = 2,56 chaque jour.
        ("BASE", "marche", (2.56, 2.56), (-1, -1), (-1, -1)),
    ],
)
async def test_carte_sur_31_jours(monkeypatch, famille, choix, total, hc, hp):
    monkeypatch.setattr(home_assistant, "date", DateExport)
    jours = [date(2026, 7, 2) + timedelta(days=i) for i in range(31)]
    offres = catalogue(famille)
    if choix == "marche":
        offres.append(grille("marche", name="Zen Fixe", base_price=0.32))
    async with session_sqlite() as db:
        await installer(db, famille, offres, choix)
        if famille == "TEMPO":
            for jour in [jours[0] - timedelta(days=1), *jours]:
                db.add(
                    TempoDay(
                        id=jour.isoformat(),
                        date=datetime.combine(jour, time(), tzinfo=UTC),
                        color="BLUE" if jour == jours[-1] else "RED",
                    )
                )
            await db.commit()
        instance = exporteur(famille)
        instance._publish_sensor_old_format = AsyncMock()
        await instance._export_linky_card_stats(MagicMock(), Stats(jours), db, PDL_ID)
        attrs = instance._publish_sensor_old_format.await_args.kwargs["attributes"]
        assert attrs["daily_cost"] == pytest.approx(total[0])
        for cle, valeurs in [("dailyweek_cost", total), ("dailyweek_costHC", hc), ("dailyweek_costHP", hp)]:
            assert list(map(float, attrs[cle].split(","))) == pytest.approx([valeurs[0]] + [valeurs[1]] * 30)
        assert await selection(db) == choix


async def test_tempo_jour_sans_grille_au_prix_de_l_offre_choisie(monkeypatch):
    """Trou du 20 au 31 juillet : prix de l'offre choisie, comme la page Euros, et non ceux de la veille de l'export"""
    monkeypatch.setattr(home_assistant, "date", DateExport)
    jours = [date(2026, 7, 2) + timedelta(days=i) for i in range(31)]
    close, courante = catalogue("TEMPO")
    close.valid_to = datetime(2026, 7, 19, 21, 59, 59, tzinfo=UTC)
    async with session_sqlite() as db:
        await installer(db, "TEMPO", [close, courante], "close")
        for jour in [jours[0] - timedelta(days=1), *jours]:
            db.add(TempoDay(id=jour.isoformat(), date=datetime.combine(jour, time(), tzinfo=UTC), color="RED"))
        await db.commit()
        instance = exporteur("TEMPO")
        instance._publish_sensor_old_format = AsyncMock()
        await instance._export_linky_card_stats(MagicMock(), Stats(jours), db, PDL_ID)
        attrs = instance._publish_sensor_old_format.await_args.kwargs["attributes"]
        # 2 HC + 6 HP rouges : 4,70 € le 1er août, puis 4,17 € en juillet, trou compris
        assert list(map(float, attrs["dailyweek_cost"].split(","))) == pytest.approx([4.70] + [4.17] * 30)
