"""MED-328, classement des jours civils et conseils pour le panneau Énergie."""

import re
from dataclasses import FrozenInstanceError, astuple
from datetime import date, timedelta
from importlib import import_module

import pytest

PDL = "99999999999991"
AUJOURDHUI = date(2026, 12, 31)
JOUR = timedelta(days=1)


def module():
    # Import différé pour pouvoir aussi exécuter les tests d'intégration avant la création du module.
    return import_module("src.services.exporters.missing_days")


def avant(n: int) -> date:
    return AUJOURDHUI - n * JOUR


def test_rapport_immuable_et_incomplet_seulement_si_intervention_necessaire():
    rapport = module().DayReport
    vide = rapport()
    assert astuple(vide) == ((),) * 7
    with pytest.raises(FrozenInstanceError):
        vide.missing = (avant(4),)
    assert vide.incomplete is False
    assert rapport(missing=(avant(4),)).incomplete is True
    assert rapport(full_import=(avant(5),)).incomplete is True
    assert rapport(not_written=(avant(1),)).incomplete is True
    assert rapport(
        pending=(avant(1),), confirmed_empty=(avant(6),), withheld=(avant(7),), erased_by_full_import=(avant(8),)
    ).incomplete is False


def test_attente_de_trois_jours_prioritaire_sur_un_marqueur_vide():
    jours = module()
    base = {avant(6), AUJOURDHUI, avant(-1)}
    assert jours.classify_days(
        today=AUJOURDHUI, base_days=base, producible_days={avant(6)},
        empty_days={avant(5), avant(3)}, ha_days={avant(6)},
    ) == jours.DayReport(
        missing=(avant(4),), confirmed_empty=(avant(5),), pending=(avant(3), avant(2), avant(1)),
    )


def test_trou_avant_la_derniere_heure_et_jour_non_ecrit_apres_elle():
    jours = module()
    base = {avant(n) for n in range(1, 8)}
    assert jours.classify_days(
        today=AUJOURDHUI, base_days=base, producible_days=base - {avant(5), avant(2)},
        empty_days={avant(6)}, ha_days={avant(7), avant(3)},
    ) == jours.DayReport(full_import=(avant(6), avant(4)), not_written=(avant(1),), withheld=(avant(5), avant(2)))


@pytest.mark.parametrize(
    "historique,non_ecrits", [(None, ()), (set(), (avant(5), avant(3), avant(1)))],
    ids=["lecture-impossible", "historique-vide"],
)
def test_sans_historique_pas_de_conseil_d_import_complet(historique, non_ecrits):
    """Home Assistant vide APRÈS un import : il a tout refusé, ce n'est pas un succès."""
    jours = module()
    base = {avant(5), avant(3), avant(2), avant(1)}
    assert jours.classify_days(
        today=AUJOURDHUI, base_days=base, producible_days=base - {avant(2)},
        empty_days=set(), ha_days=historique,
    ) == jours.DayReport(missing=(avant(4),), not_written=non_ecrits, withheld=(avant(2),))


def test_historique_seul_avant_et_dans_la_fenetre_prioritaire_sur_attente_et_marqueur():
    jours = module()
    base = {avant(6), avant(4), avant(3), avant(2)}
    rapport = jours.classify_days(
        today=AUJOURDHUI, base_days=base, producible_days=base, empty_days={avant(5)},
        ha_days=base | {avant(9), avant(5), avant(1), AUJOURDHUI, avant(-1)},
    )
    assert rapport == jours.DayReport(erased_by_full_import=(avant(9), avant(5), avant(1)))
    assert jours.report_messages(PDL, "consumption", rapport) == ([], [])


@pytest.mark.parametrize(
    "historique,effaces",
    [(None, ()), ({avant(8), avant(1), AUJOURDHUI, avant(-1)}, (avant(8), avant(1)))],
    ids=["lecture-impossible", "historique-seul"],
)
def test_base_vide_ne_cree_pas_de_trous(historique, effaces):
    jours = module()
    assert jours.classify_days(
        today=AUJOURDHUI, base_days=set(), producible_days=set(), empty_days={avant(5)}, ha_days=historique,
    ) == jours.DayReport(erased_by_full_import=effaces)


def test_fenetre_limitee_a_1095_jours_hier_inclus():
    jours = module()
    base = {avant(1100), avant(1)}
    rapport = jours.classify_days(
        today=AUJOURDHUI, base_days=base, producible_days=base, empty_days=set(), ha_days=None,
    )
    assert rapport == jours.DayReport(
        missing=tuple(avant(n) for n in range(1095, 3, -1)), pending=(avant(3), avant(2)),
    )


@pytest.mark.parametrize("bascule", [date(2026, 3, 29), date(2026, 10, 25)], ids=["ete", "hiver"])
def test_changement_d_heure_compte_pour_un_jour(bascule):
    jours = module()
    base = {bascule + n * JOUR for n in (-1, 1, 2, 3)}
    assert jours.classify_days(
        today=bascule + 4 * JOUR, base_days=base, producible_days=base, empty_days=set(), ha_days=base,
    ) == jours.DayReport(missing=(bascule,))


def test_plages_triees_et_regroupees_meme_au_changement_d_annee():
    plages = module().format_day_ranges
    assert plages([avant(7), *[avant(n) for n in range(10, 24)]]) == "du 08/12/2026 au 21/12/2026, le 24/12/2026"
    assert plages([avant(-1), AUJOURDHUI]) == "du 31/12/2026 au 01/01/2027"


@pytest.mark.parametrize("type_donnee,libelle", [("consumption", "consommation"), ("production", "production")])
def test_messages_distincts_et_un_seul_import_apres_la_synchro(type_donnee, libelle):
    jours = module()
    rapport = jours.DayReport(
        missing=tuple(avant(n) for n in range(23, 9, -1)), full_import=(avant(7),),
        pending=(avant(2), avant(1)), confirmed_empty=(avant(6),), withheld=(avant(5),),
        erased_by_full_import=(avant(28), avant(27), avant(26)),
    )
    alertes, infos = jours.report_messages(PDL, type_donnee, rapport)
    assert len(alertes) == 2 and len(infos) == 3
    for message in alertes + infos:
        assert message.startswith(f"{PDL} : ")
        assert libelle in message.lower()

    def verifier(messages, nombre, plage, *mots):
        correspondants = [m for m in messages if plage in m]
        assert len(correspondants) == 1
        texte = correspondants[0]
        assert re.search(rf"\b{nombre} jour{'s' if nombre > 1 else ''}\b", texte)
        for mot in mots:
            assert mot in texte.lower()
        return texte

    verifier(alertes, 14, "du 08/12/2026 au 21/12/2026", "manque")
    conseil = verifier(alertes, 1, "le 24/12/2026", "attend", "synchro", "un seul", "effacerait")
    assert re.search(r"\b3\b", conseil)
    assert "import Complet" in conseil
    verifier(infos, 2, "du 29/12/2026 au 30/12/2026", "en attente")
    verifier(infos, 1, "le 25/12/2026", "sans mesure")
    verifier(infos, 1, "le 26/12/2026", "calendrier")
