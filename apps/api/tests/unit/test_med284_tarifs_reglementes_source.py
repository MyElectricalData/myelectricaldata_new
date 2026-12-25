"""Contrat des grilles historiques EDF et rapprochement avec le catalogue public."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

API = Path(__file__).resolve().parents[2]
FICHIER = API / "alembic/data/edf_tarifs_reglementes.json"
CATALOGUE = API / "tests/fixtures/edf_catalogue_20261224.json"
PERIODES = [
    ("2023-08-01", "2024-01-31"),
    ("2024-02-01", "2024-10-31"),
    ("2024-11-01", "2025-01-31"),
    ("2025-02-01", "2025-07-31"),
    ("2025-08-01", "2026-01-31"),
    ("2026-02-01", "2026-07-31"),
    ("2026-08-01", None),
]
KWH = {
    "BASE": ("base_price",),
    "HC_HP": ("hc_price", "hp_price"),
    "TEMPO": tuple(f"tempo_{couleur}_{plage}" for couleur in ("blue", "white", "red") for plage in ("hc", "hp")),
}


# Option Base fermée aux nouveaux clients depuis 2010, encore facturée aux anciens : publiée par EDF, absente des
# données de la CRE
BASE_EN_EXTINCTION = [18, 24, 30, 36]


def sans_ht_cre(grille):
    return grille["offer_type"] == "BASE" and grille["power_kva"] in BASE_EN_EXTINCTION


def source():
    assert FICHIER.is_file(), f"Fichier de données EDF attendu dans {FICHIER}"
    return json.loads(FICHIER.read_text(encoding="utf-8"))


def catalogue():
    return json.loads(CATALOGUE.read_text(encoding="utf-8"))


def chaine(grille):
    return grille["offer_type"], grille["power_kva"]


def montant(objet, champ):
    valeur = objet.get(champ)
    assert isinstance(valeur, str), f"{champ} doit être une chaîne décimale dans {objet}"
    nombre = Decimal(valeur)
    assert nombre.is_finite() and nombre > 0, (champ, valeur)
    return nombre


def test_metadonnees_et_periodes_contigues():
    document = source()
    meta = document["source"]
    for champ in ("titre", "licence", "url", "consulte_le"):
        assert isinstance(meta.get(champ), str) and meta[champ].strip(), champ
    url = urlsplit(meta["url"])
    assert url.scheme == "https" and url.hostname
    assert date.fromisoformat(meta["consulte_le"]).isoformat() == meta["consulte_le"]
    assert [(p["debut"], p["fin"]) for p in document["periodes"]] == PERIODES


def test_puissances_et_prix_positifs():
    for periode in source()["periodes"]:
        ouverte = periode["fin"] is None
        puissances = {
            "BASE": [3, 6, 9, 12, 15, *BASE_EN_EXTINCTION],
            "HC_HP": ([3] if ouverte else []) + [6, 9, 12, 15, 18, 24, 30, 36],
            "TEMPO": [6, 9, 12, 15, 18] + ([24] if ouverte else []) + [30, 36],
        }
        attendu = [(option, kva) for option, valeurs in puissances.items() for kva in valeurs]
        assert sorted(map(chaine, periode["grilles"])) == sorted(attendu), periode["debut"]
        for grille in periode["grilles"]:
            assert type(grille["power_kva"]) is int
            for champ in ("subscription_price", *KWH[grille["offer_type"]]):
                montant(grille, champ)
            if sans_ht_cre(grille):
                assert "subscription_ht_an" not in grille
            else:
                montant(grille, "subscription_ht_an")


def test_abonnement_publie_confirme_par_le_ht_de_la_cre_la_cta_et_la_tva():
    """Contrôle indépendant : EDF publie le TTC, la CRE le HT ; la CTA porte sur l'une des parts fixes du TURPE"""
    ecarts = set()
    for periode in source()["periodes"]:
        debut = periode["debut"]
        cta = periode["cta"]
        assert urlsplit(cta["source"]).scheme == urlsplit(periode["url"]).scheme == "https"
        taux = montant(cta, "taux")
        fixe = montant(cta, "part_fixe")
        tva = montant(periode, "tva_abonnement")
        assert taux == Decimal("0.2193" if debut < "2026-02-01" else "0.15")
        assert tva == Decimal("0.055" if debut < "2025-08-01" else "0.2")
        for grille in periode["grilles"]:
            if sans_ht_cre(grille):
                continue
            ht, publie = montant(grille, "subscription_ht_an"), montant(grille, "subscription_price")
            calcules = [(ht + taux * (fixe + Decimal(b) * grille["power_kva"])) * (1 + tva) / 12
                        for b in cta["part_par_kva"]]
            if min(abs(calcule - publie) for calcule in calcules) > Decimal("0.006"):
                ecarts.add((debut, *chaine(grille), str(publie)))
    # EDF a laissé ces trois abonnements au prix de février 2024 : c'est le prix publié qui fait foi
    assert ecarts == {
        ("2024-11-01", "BASE", 15, "22.07"),
        ("2024-11-01", "HC_HP", 9, "16.70"),
        ("2024-11-01", "TEMPO", 15, "22.45"),
    }


def test_50_grilles_communes_au_catalogue_public():
    periodes = {p["debut"]: p for p in source()["periodes"]}
    for debut, closes, nombre in [("2025-08-01", True, 24), ("2026-08-01", False, 26)]:
        grilles = {chaine(g): g for g in periodes[debut]["grilles"]}
        communes = set()
        for offre in catalogue()["offers"]:
            cle = chaine(offre)
            if bool(offre.get("valid_to")) != closes or cle not in grilles:
                continue
            assert cle not in communes, (debut, cle)
            communes.add(cle)
            for champ in ("subscription_price", *KWH[cle[0]]):
                assert montant(offre, champ) == montant(grilles[cle], champ), (debut, cle, champ)
        assert len(communes) == nombre


def test_abonnements_publies_par_edf():
    """Relevés à la main dans les sept grilles : Base 6 kVA, HC/HP 9 et 36 kVA, Tempo 9 kVA"""
    attendus = [
        ("12.44", "16.55", "44.64", "16.00"),
        ("12.60", "16.70", "44.79", "16.16"),
        ("12.68", "16.70", "45.08", "16.25"),
        ("13.72", "18.01", "48.72", "17.45"),
        ("15.47", "19.81", None, "19.49"),
        ("15.65", "19.56", None, "19.38"),
        ("15.86", "19.88", None, "19.70"),
    ]
    for periode, valeurs in zip(source()["periodes"], attendus, strict=True):
        grilles = {chaine(g): g for g in periode["grilles"]}
        for cle, valeur in zip((("BASE", 6), ("HC_HP", 9), ("HC_HP", 36), ("TEMPO", 9)), valeurs, strict=True):
            if valeur is not None:
                assert montant(grilles[cle], "subscription_price") == Decimal(valeur), (periode["debut"], cle)


def test_base_en_extinction_publiee_par_edf():
    """Relevés à la main dans les sept grilles : prix du kWh, puis abonnement à 18, 24, 30 et 36 kVA"""
    attendus = [
        ("0.2276", "24.92", "31.60", "37.29", "44.66"),
        ("0.2516", "25.09", "31.76", "37.44", "44.82"),
        ("0.2516", "25.24", "31.96", "37.68", "44.43"),
        ("0.2016", "27.39", "34.68", "41.99", "48.39"),
        ("0.1952", "30.76", "38.79", "46.44", "54.29"),
        ("0.1927", "30.49", "38.24", "45.37", "52.54"),
        ("0.1985", "31.14", "39.14", "46.47", "53.88"),
    ]
    for periode, (kwh, *abonnements) in zip(source()["periodes"], attendus, strict=True):
        grilles = {chaine(g): g for g in periode["grilles"]}
        for kva, abonnement in zip(BASE_EN_EXTINCTION, abonnements, strict=True):
            grille = grilles["BASE", kva]
            assert (montant(grille, "base_price"), montant(grille, "subscription_price")) == (
                Decimal(kwh), Decimal(abonnement)), (periode["debut"], kva)


def test_ancres_officielles():
    ancres = [
        ("0.2276", "0.1828", "0.2460", "0.7324", "121.92"),
        ("0.2516", "0.2068", "0.2700", "0.7562", "123.72"),
        ("0.2516", "0.2068", "0.2700", "0.7562", "123.72"),
        ("0.2016", "0.1696", "0.2146", "0.6586", "134.16"),
        ("0.1952", "0.1635", "0.2081", "0.6468", "132.84"),
        ("0.1940", "0.1579", "0.2065", "0.7060", "141.60"),
        ("0.2001", "0.1589", "0.2142", "0.7295", "143.28"),
    ]
    for periode, attendus in zip(source()["periodes"], ancres, strict=True):
        grilles = {chaine(g): g for g in periode["grilles"]}
        base, double, tempo = (grilles[cle] for cle in (("BASE", 6), ("HC_HP", 6), ("TEMPO", 9)))
        valeurs = [base["base_price"], double["hc_price"], double["hp_price"], tempo["tempo_red_hp"],
                   base["subscription_ht_an"]]
        assert list(map(Decimal, valeurs)) == list(map(Decimal, attendus)), periode["debut"]
