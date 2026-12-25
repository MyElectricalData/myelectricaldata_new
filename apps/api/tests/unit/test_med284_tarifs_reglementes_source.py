"""Contrat des grilles historiques EDF et rapprochement avec le catalogue public."""

import json
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import urlsplit

API = Path(__file__).resolve().parents[2]
FICHIER = API / "alembic/data/edf_tarifs_reglementes.json"
CATALOGUE = API / "tests/fixtures/edf_catalogue_20261224.json"
PERIODES = [
    ("2023-08-01", "2024-01-31"),
    ("2024-02-01", "2025-01-31"),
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
            "BASE": [3, 6, 9, 12, 15],
            "HC_HP": ([3] if ouverte else []) + [6, 9, 12, 15, 18, 24, 30, 36],
            "TEMPO": [6, 9, 12, 15, 18] + ([24] if ouverte else []) + [30, 36],
        }
        attendu = [(option, kva) for option, valeurs in puissances.items() for kva in valeurs]
        assert sorted(map(chaine, periode["grilles"])) == sorted(attendu), periode["debut"]
        for grille in periode["grilles"]:
            assert type(grille["power_kva"]) is int
            for champ in ("subscription_ht_an", "subscription_price", *KWH[grille["offer_type"]]):
                montant(grille, champ)


def test_abonnement_ttc_mensuel_avec_cta_et_tva_de_la_periode():
    for periode in source()["periodes"]:
        debut = periode["debut"]
        cta = periode["cta"]
        assert isinstance(cta["source"], str) and cta["source"].strip()
        taux = montant(cta, "taux")
        fixe = montant(cta, "part_fixe")
        par_kva = montant(cta, "part_par_kva")
        tva = montant(periode, "tva_abonnement")
        assert taux == Decimal("0.2193" if debut < "2026-02-01" else "0.15")
        assert tva == Decimal("0.055" if debut < "2025-08-01" else "0.2")
        for grille in periode["grilles"]:
            annuel = montant(grille, "subscription_ht_an") + taux * (fixe + par_kva * grille["power_kva"])
            mensuel = (annuel * (1 + tva) / 12).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            assert mensuel == montant(grille, "subscription_price"), (debut, chaine(grille))


def test_42_grilles_communes_au_catalogue_public():
    periodes = {p["debut"]: p for p in source()["periodes"]}
    for debut, closes, nombre in [("2025-08-01", True, 20), ("2026-08-01", False, 22)]:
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


def test_ancres_officielles():
    ancres = [
        ("0.2276", "0.1828", "0.2460", "0.7324", "121.92"),
        ("0.2516", "0.2068", "0.2700", "0.7562", "123.72"),
        ("0.2016", "0.1696", "0.2146", "0.6586", "134.16"),
        ("0.1952", "0.1635", "0.2081", "0.6468", "132.84"),
        ("0.1940", "0.1578", "0.2065", "0.7060", "141.60"),
        ("0.2001", "0.1589", "0.2142", "0.7295", "143.28"),
    ]
    for periode, attendus in zip(source()["periodes"], ancres, strict=True):
        grilles = {chaine(g): g for g in periode["grilles"]}
        base, double, tempo = (grilles[cle] for cle in (("BASE", 6), ("HC_HP", 6), ("TEMPO", 9)))
        valeurs = [base["base_price"], double["hc_price"], double["hp_price"], tempo["tempo_red_hp"],
                   base["subscription_ht_an"]]
        assert list(map(Decimal, valeurs)) == list(map(Decimal, attendus)), periode["debut"]
