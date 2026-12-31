"""Import Complet Zen Flex par type de jour sans calendrier : l'historique de Home Assistant reste (MED-286).

L'historique n'est gardé que si l'import n'écrit rien à sa place : premier relevé absent du calendrier. Sinon
(jours d'avant l'offre comptés en Éco, trou plus loin), il est effacé puis réécrit, comme avant.
"""

from copy import deepcopy
from datetime import date, timedelta

import pytest
from sqlalchemy import delete

from src.models.zen_flex_day import ZenFlexDay
from tests.unit.med328_support import hors_jours
from tests.unit.test_med285_zen_flex_types_de_jour_reprise import (
    CATEGORIES,
    DAYS,
    FIRST,
    PERIODS,
    PRICES,
    PRODUCTION,
    TOTAL,
    FakeRecorder,
    calendar,
    db,  # noqa: F401
    hourly,
    importer,  # noqa: F401
    midnight,
    readings,
    series,
)


def used(recorder):
    """Séries de consommation et de coût non vides, coût total compris."""
    return {stat_id: rows for stat_id, rows in recorder.rows.items() if stat_id != PRODUCTION and rows}


def tagged(recorder, category, tags):
    """Heures d'un découpage, séries absentes comprises."""
    prefix = TOTAL.replace(":cost_", f":{category}_")
    return hourly({tag: recorder.rows.get(f"{prefix}_{tag}", {}) for tag in tags})


async def forget_calendar(db):  # noqa: F811
    await db.execute(delete(ZenFlexDay))
    await db.commit()


@pytest.mark.parametrize("split", [True, False], ids=["six_series", "hc_hp_avant_activation"])
async def test_import_complet_sans_calendrier_garde_l_historique(db, importer, split):  # noqa: F811
    """Consommation et coûts restent, la production est réécrite, puis chaque heure n'est comptée qu'une fois."""
    await readings(db, DAYS[:3], production=True)
    await calendar(db, DAYS[:3])
    recorder, full = FakeRecorder(), FakeRecorder()
    await importer(recorder, split=split)
    history = deepcopy(used(recorder))
    assert history

    await forget_calendar(db)
    await readings(db, DAYS[3:5], production=True)
    (warning,) = hors_jours(await importer(recorder))
    assert used(recorder) == history
    assert len(recorder.rows[PRODUCTION]) == 120
    for word in ("calendrier zen flex", FIRST.isoformat(), "conserv", "complet"):
        assert word in warning.lower()

    await calendar(db, DAYS[:6])
    await readings(db, DAYS[5:6], production=True)
    await importer(recorder, incremental=True)
    await importer(full)
    assert recorder.rows[TOTAL] == full.rows[TOTAL]
    assert recorder.rows[PRODUCTION] == full.rows[PRODUCTION]
    for category in CATEGORIES:
        old, new = tagged(recorder, category, PERIODS), tagged(recorder, category, PRICES)
        assert not old.keys() & new.keys()
        assert old | new == pytest.approx(hourly(series(full, category)), abs=0.0001)
        assert len(old) == (0 if split else 72)


async def test_jours_d_avant_l_offre_l_historique_est_reecrit(db, importer):  # noqa: F811
    """Relevés d'avant novembre 2023 : l'import écrit ces jours en Éco, garder hc / hp les compterait deux fois."""
    days = [date(2023, 10, 30) + timedelta(days=n) for n in range(4)]
    await readings(db, days)
    recorder = FakeRecorder()
    await importer(recorder, split=False)
    await importer(recorder)
    assert not tagged(recorder, "consumption", PERIODS)
    before_offer = {midnight(days[0]) + timedelta(hours=h) for h in range(48)}
    assert tagged(recorder, "consumption", PRICES).keys() == before_offer


async def test_trou_apres_le_premier_jour_l_historique_est_reecrit(db, importer):  # noqa: F811
    """Premier jour connu : l'import réécrit jusqu'au trou, sur des séries effacées comme avant."""
    await readings(db, DAYS[:3])
    await calendar(db, DAYS[:3])
    recorder = FakeRecorder()
    await importer(recorder)
    await forget_calendar(db)
    await calendar(db, (DAYS[0], DAYS[2]))
    (warning,) = hors_jours(await importer(recorder))
    assert "conserv" not in warning
    first_day = {midnight(FIRST) + timedelta(hours=h) for h in range(24)}
    assert recorder.rows[TOTAL].keys() == first_day


async def test_option_coupee_l_import_complet_efface_les_six_series(db, importer):  # noqa: F811
    """Sans l'option, hc / hp ne dépendent pas du calendrier : tout le préfixe est effacé, sans avertissement."""
    await readings(db, DAYS[:3])
    await calendar(db, DAYS[:3])
    recorder = FakeRecorder()
    await importer(recorder)
    await forget_calendar(db)
    result = await importer(recorder, split=False)
    assert hors_jours(result) == []
    assert not tagged(recorder, "consumption", PRICES)
    assert len(tagged(recorder, "consumption", PERIODS)) == 72
