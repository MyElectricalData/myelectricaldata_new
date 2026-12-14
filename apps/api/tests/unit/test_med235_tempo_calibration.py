"""MED-235 (#278) : probabilités calibrées et confiance prudente de la prévision Tempo."""

from datetime import date

from src.services.tempo_forecast import TempoForecastService

SERVICE = TempoForecastService()
# Consommation nette d'une journée d'hiver très chargée, exprimée dans l'échelle du service (MED-238)
FORTE = SERVICE.normalize_consumption(67000)


def probabilites(normalisee: float, cible: date, *, production: bool = True, blancs: int = 30, rouges: int = 15):
    jour = SERVICE.get_day_in_season(cible)
    seuil_br, seuil_r = SERVICE.calculate_thresholds(jour, blancs, rouges)
    return SERVICE.calculate_probabilities(
        normalisee, seuil_br, seuil_r, jour, True, cible.weekday() >= 5, 250, blancs, rouges,
        cible.weekday() == 6, target_date=cible, has_generation=production,
    )


def test_forte_consommation_en_hiver_sort_non_bleue():
    """Un mardi de janvier très consommateur n'est plus annoncé bleu (cas de #278)."""
    bleu, blanc, rouge = probabilites(FORTE, date(2027, 1, 12))
    assert bleu < 20
    assert round(bleu + blanc + rouge, 1) == 100.0


def test_samedi_jamais_rouge_et_dimanche_toujours_bleu():
    assert probabilites(FORTE, date(2027, 1, 16))[2] == 0.0
    assert probabilites(FORTE, date(2027, 1, 17)) == (100.0, 0.0, 0.0)


def test_plus_de_blanc_en_stock_la_part_non_bleue_va_au_rouge():
    bleu, blanc, rouge = probabilites(FORTE, date(2027, 1, 12), blancs=0)
    assert blanc == 0.0 and rouge > 50


def test_une_prevision_n_est_jamais_fiable_sans_publication():
    """« high » reste réservé au dimanche et à la couleur publiée par RTE."""
    assert SERVICE.get_confidence_level(97.0, 2.0, 1.0, 1, True) == "medium"
    assert SERVICE.get_confidence_level(75.0, 20.0, 5.0, 1, True) == "low"
    assert SERVICE.get_confidence_level(85.0, 10.0, 5.0, 3, True) == "low"
    assert SERVICE.get_confidence_level(95.0, 4.0, 1.0, 3, True) == "medium"
    assert SERVICE.get_confidence_level(100.0, 0.0, 0.0, 4, True, is_sunday=True) == "high"
    assert SERVICE.get_confidence_level(99.0, 1.0, 0.0, 1, False) == "low"
