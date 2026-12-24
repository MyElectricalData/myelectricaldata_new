# ruff: noqa: F811
# Les fixtures importées sont injectées par pytest sous leur nom.
"""MED-282 : décisions de l'admin et effets persistés des deux routes de synchronisation."""

from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from src.models import EnergyOffer, EnergyProvider
from src.services.price_update_service import PriceUpdateService
from tests.unit.med282_support import (
    DECEMBRE,
    FEVRIER,
    PARIS,
    URLS,
    banc as banc,
    debut_paris,
    lue,
    ouvertes,
    ouvrir_banc,
    refus,
    totaux,
    verifier_remplacement,
)


def verifier_action(plan, identifiant, action, debut):
    modifications = plan.get("offers_to_update")
    assert modifications and len(modifications) == 1, plan
    entree = modifications[0]
    assert (entree.get("id"), entree.get("action")) == (identifiant, action)
    assert "base_price" in (entree.get("changes") or {})
    assert entree.get("valid_from") and datetime.fromisoformat(entree["valid_from"]) == debut


async def test_inconnue_reste_ouverte(banc):
    await banc.offre()
    inconnue = await banc.offre(name="Vert électrique")
    avant = await banc.photo()
    banc.simuler([lue()])
    plan, rep = await banc.synchroniser()
    assert (await banc.photo()).get(inconnue) == avant[inconnue], "La fermeture exige une case cochée"
    assert [o.get("id") for o in plan.get("offers_to_deactivate", [])] == [inconnue]
    totaux(rep)


@pytest.mark.parametrize(
    "champs",
    [
        {},
        {"base_price": 0.200004, "hc_price": 0},
        {"base_price": None},
        {"description": "Autre texte", "hc_schedules": {"lundi": "22-06"}, "offer_url": URLS[0]},
        {"valid_from": FEVRIER - timedelta(days=1)},
    ],
    ids=["identique", "arrondi_et_zero", "prix_absent_seul", "metadonnees", "date_anterieure"],
)
async def test_inchangee_conserve_toutes_les_colonnes_et_le_pdl(banc, champs):
    ancienne = await banc.offre()
    pdl = await banc.pdl(ancienne)
    avant = await banc.photo()
    banc.simuler([lue(**champs)])
    plan, rep = await banc.synchroniser()
    apres = await banc.photo()
    assert ancienne in ouvertes(apres), "Le PDL doit retrouver sa grille ouverte sous le même id"
    assert await banc.selection(pdl) == ancienne
    assert apres == avant, "Une lecture inchangée conserve aussi valid_from, updated_at et price_updated_at"
    for liste in ("offers_to_create", "offers_to_update", "offers_to_deactivate", "conflicts"):
        assert plan.get(liste) == [], plan
    resume = plan.get("summary", {})
    assert {k: resume.get(k) for k in ("total_offers", "new", "updated", "deactivated", "unchanged", "conflicts")} == {
        "total_offers": 1,
        "new": 0,
        "updated": 0,
        "deactivated": 0,
        "unchanged": 1,
        "conflicts": 0,
    }
    assert plan.get("used_fallback") is False and "fallback_reason" in plan
    totaux(rep)


async def test_correction_du_meme_jour_de_paris_en_place(banc):
    ancienne = await banc.offre()
    pdl = await banc.pdl(ancienne)
    avant = await banc.photo()
    banc.simuler([lue(valid_from=FEVRIER + timedelta(hours=12), base_price=0.200006)])
    plan, rep = await banc.synchroniser()
    photo = await banc.photo()
    assert set(ouvertes(photo)) == {ancienne}, "Une correction doit conserver l'id"
    assert len(photo) == 1 and photo[ancienne]["valid_from"] == FEVRIER
    assert photo[ancienne]["base_price"] == Decimal("0.20001")
    assert photo[ancienne]["price_updated_at"] > avant[ancienne]["price_updated_at"]
    assert await banc.selection(pdl) == ancienne
    verifier_action(plan, ancienne, "correct", FEVRIER)
    totaux(rep, corrigees=1)


@pytest.mark.parametrize(
    ("date", "debut_ancien"),
    [
        (DECEMBRE, FEVRIER),
        (DECEMBRE, None),
        (datetime(2026, 3, 29, 12, tzinfo=UTC), FEVRIER),
        (datetime(2026, 10, 25, 12, tzinfo=UTC), FEVRIER),
    ],
    ids=["decembre", "sans_debut", "heure_ete", "heure_hiver"],
)
async def test_remplacement_aux_bornes_de_paris(banc, date, debut_ancien):
    infos = {"description": "Grille publiée", "offer_url": URLS[0], "hc_schedules": {"lundi": "22-06"}}
    ancienne = await banc.offre(valid_from=debut_ancien, **infos)
    pdl = await banc.pdl(ancienne)
    banc.simuler([lue(valid_from=date, base_price=0.21)])
    plan, rep = await banc.synchroniser()
    nouvelle = verifier_remplacement(await banc.photo(), ancienne, date, 0.21)
    assert all(nouvelle[k] == v for k, v in infos.items())
    assert await banc.selection(pdl) == ancienne, "Même remplacée, la grille sélectionnée garde son PDL"
    verifier_action(plan, ancienne, "replace", debut_paris(date))
    totaux(rep, creees=1, closes=1)


@pytest.mark.parametrize("raison", ["older_date", "missing_price", "duplicate_scraped", "duplicate_open"])
async def test_conflit_signale_sans_ecriture(banc, raison):
    await banc.offre()
    lecture = [lue(base_price=0.21)]
    if raison == "older_date":
        lecture[0].valid_from = FEVRIER - timedelta(days=1)
    elif raison == "missing_price":
        lecture = [lue(base_price=None, subscription_price=16)]
    elif raison == "duplicate_scraped":
        lecture.append(lue(base_price=0.22))
    else:
        await banc.offre(base_price=0.22)
    banc.simuler(lecture)
    avant = await banc.photo()
    plan, _ = await banc.synchroniser()
    assert await banc.photo() == avant, f"Le conflit {raison} doit préserver toutes les grilles"
    assert [
        (c.get("reason"), c.get("name"), c.get("offer_type"), c.get("power_kva")) for c in plan.get("conflicts", [])
    ] == [(raison, "Tarif Bleu", "BASE", 6)]
    assert plan.get("summary", {}).get("conflicts") == 1
    for liste in ("offers_to_create", "offers_to_update", "offers_to_deactivate"):
        assert plan.get(liste) == [], plan


@pytest.mark.parametrize("nombre", [1, 2])
async def test_historiques_clos_intacts_et_sans_blocage(banc, nombre):
    await banc.offre()
    ids = [
        await banc.offre(
            valid_from=FEVRIER - timedelta(days=i + 1), valid_to=FEVRIER - timedelta(days=i, seconds=1), base_price=0.19
        )
        for i in range(nombre)
    ]
    avant = await banc.photo()
    banc.simuler([lue()])
    _, rep = await banc.synchroniser()
    apres = await banc.photo()
    assert all(apres.get(i) == avant[i] for i in ids), "Une grille historique a été réécrite"
    totaux(rep)


async def test_apercu_ignore_les_grilles_closes_et_inactives(banc):
    await banc.offre()
    await banc.offre(name="Zen", valid_to=FEVRIER)
    await banc.offre(name="Ancienne", is_active=False)
    banc.simuler([lue()])
    assert (await banc.apercu()).get("offers_to_deactivate") == []


async def test_apercu_sans_ecriture(banc):
    await banc.offre()
    banc.simuler([lue(base_price=0.22), lue(name="Nouvelle")])
    avant = await banc.photo()
    await banc.apercu()
    assert await banc.photo() == avant


@pytest.mark.parametrize("cocher", [False, True], ids=["non_cochee", "cochee"])
async def test_creation_sur_choix_explicite(banc, cocher):
    banc.simuler([lue(name="Nouvelle")])
    plan, rep = await banc.synchroniser(creer=["Nouvelle"] if cocher else [])
    photo = await banc.photo()
    assert len(photo) == int(cocher), "Seules les créations cochées doivent être enregistrées"
    if cocher:
        assert [(o["name"], o["offer_type"]) for o in ouvertes(photo).values()] == [("Nouvelle", "BASE")]
    entrees = plan.get("offers_to_create", [])
    assert len(entrees) == 1 and entrees[0].get("key"), "Chaque case de création doit avoir une clé"
    assert (entrees[0].get("name"), entrees[0].get("offer_type")) == ("Nouvelle", "BASE")
    totaux(rep, creees=int(cocher))


async def test_absente_cochee_fermee_en_fin_de_jour(banc):
    ancienne = await banc.offre(name="Retirée")
    pdl = await banc.pdl(ancienne)
    banc.simuler([lue()])
    jour = datetime.now(PARIS).date()
    plan, rep = await banc.synchroniser(fermer=[ancienne])
    fermee = (await banc.photo())[ancienne]
    fins = {datetime.combine(j, time(23, 59, 59), PARIS) for j in (jour, datetime.now(PARIS).date())}
    assert fermee["valid_to"] in fins, "La fermeture prend effet à la fin du jour de Paris"
    assert fermee["is_active"] and await banc.selection(pdl) == ancienne
    assert [o.get("id") for o in plan.get("offers_to_deactivate", [])] == [ancienne]
    totaux(rep, closes=1)


async def test_absente_a_date_future_jamais_close_avant_son_debut(banc):
    debut = debut_paris(datetime.now(UTC) + timedelta(days=10))
    future = await banc.offre(name="Grille à venir", valid_from=debut)
    banc.simuler([lue()])
    _, rep = await banc.synchroniser(fermer=[future])
    fermee = (await banc.photo())[future]
    assert fermee["valid_to"] == datetime.combine(debut.astimezone(PARIS).date(), time(23, 59, 59), PARIS)
    totaux(rep, closes=1)


async def test_fournisseur_absent_en_base_cree_avec_les_offres_cochees(banc):
    async with banc.sessions.begin() as db:
        await db.delete(await db.get(EnergyProvider, banc.fournisseur.id))
    banc.simuler([lue(name="Première"), lue(name="Seconde")])
    plan, rep = await banc.synchroniser(creer=["Première"])
    assert [o["name"] for o in (await banc.photo()).values()] == ["Première"], "Seule la case cochée est créée"
    assert [o.get("name") for o in plan.get("offers_to_create", [])] == ["Première", "Seconde"]
    totaux(rep, creees=1)


async def test_apercu_de_tous_les_fournisseurs_signale_repli_et_conflits(banc):
    await banc.offre()
    for nom in PriceUpdateService.SCRAPERS:
        banc.simuler([lue(base_price=0.1)], repli=nom == "EDF", fournisseur=nom)
    avant = await banc.photo()
    rep = (await banc.client.get("/admin/offers/preview")).json()
    assert await banc.photo() == avant
    plans = rep["data"]["preview"]
    assert set(plans) == set(PriceUpdateService.SCRAPERS)
    assert {nom for nom, plan in plans.items() if plan.get("used_fallback")} == {"EDF"}
    assert all(plan.get("fingerprint") and plan.get("conflicts") == [] for plan in plans.values()), plans["EDF"]


@pytest.mark.parametrize("tous", [False, True], ids=["sans_empreinte", "sans_fournisseur"])
async def test_apercu_obligatoire(banc, tous):
    await banc.offre()
    for nom in PriceUpdateService.SCRAPERS:
        banc.simuler([lue(base_price=0.23)], fournisseur=nom)
    avant = await banc.photo()
    corps = {"create": [], "close": []}
    if tous:
        corps["fingerprint"] = (await banc.apercu()).get("fingerprint")
    rep = await banc.appliquer(corps, tous=tous)
    assert await banc.photo() == avant, "Une requête sans aperçu applicable a modifié le catalogue"
    refus(rep, "PREVIEW_REQUIRED")


@pytest.mark.parametrize("cause", ["prix_en_base", "nouvelle_ouverte", "lecture_apres_expiration"])
async def test_apercu_perime(banc, cause):
    ancienne = await banc.offre()
    offres = [lue(base_price=0.22)]
    banc.simuler(offres)
    plan = await banc.apercu()
    if cause == "prix_en_base":
        async with banc.sessions.begin() as db:
            (await db.get(EnergyOffer, ancienne)).base_price = Decimal("0.19")
    elif cause == "nouvelle_ouverte":
        await banc.offre(name="Ajout concurrent")
    else:
        banc.cache.clear()
        offres[0].base_price = 0.23
    avant = await banc.photo()
    rep = await banc.appliquer({"fingerprint": plan.get("fingerprint"), "create": [], "close": []})
    assert await banc.photo() == avant, f"Un aperçu périmé ({cause}) a été appliqué"
    refus(rep, "PREVIEW_STALE")


async def test_empreinte_stable_et_acceptee_apres_expiration(banc):
    ancienne = await banc.offre()
    banc.simuler([lue(base_price=0.22)])
    premier = await banc.apercu()
    second = await banc.apercu()
    banc.cache.clear()
    rep = await banc.appliquer({"fingerprint": premier.get("fingerprint"), "create": [], "close": []})
    verifier_remplacement(await banc.photo(), ancienne, DECEMBRE, 0.22)
    empreinte = premier.get("fingerprint")
    assert isinstance(empreinte, str) and empreinte and empreinte == second.get("fingerprint")
    totaux(rep, creees=1, closes=1)


async def test_apercu_et_relecture_utilisent_les_url_du_fournisseur(banc):
    await banc.offre()
    banc.simuler([lue()])
    plan = await banc.apercu()
    banc.cache.clear()
    rep = await banc.appliquer({"fingerprint": plan.get("fingerprint"), "create": [], "close": []})
    assert banc.urls_lues == [URLS, URLS], "Les deux lectures doivent utiliser provider.scraper_urls"
    totaux(rep)


@pytest.mark.parametrize("expirer", [False, True], ids=["cache", "relecture"])
async def test_prix_de_repli_refuses(banc, expirer):
    await banc.offre()
    banc.simuler([lue(base_price=0.1)], repli=not expirer)
    avant = await banc.photo()
    plan = await banc.apercu()
    assert banc.cache, "L'aperçu doit alimenter le cache pour tester le chemin de relecture"
    if expirer:
        banc.cache.clear()
        banc.simuler([lue(base_price=0.1)], repli=True)
    rep = await banc.appliquer({"fingerprint": plan.get("fingerprint"), "create": [], "close": []})
    assert await banc.photo() == avant, "Des prix de repli ont été appliqués"
    refus(rep, "FALLBACK_PRICES")
    assert plan.get("used_fallback") is (not expirer)
    if not expirer:
        assert plan.get("fallback_reason") == "HTTP 503"
    assert len(banc.urls_lues) == (2 if expirer else 1)


@pytest.mark.parametrize("choix", ["cle_inconnue", "autre_fournisseur", "presente", "deja_close"])
async def test_choix_hors_plan_refuse_en_bloc(banc, choix):
    presente = await banc.offre()
    absente = await banc.offre(name="Case valide")
    fermee = await banc.offre(name="Retirée", valid_to=FEVRIER)
    async with banc.sessions.begin() as db:
        autre = EnergyProvider(name="Autre")
        db.add(autre)
        await db.flush()
        etrangere = EnergyOffer(provider_id=autre.id, **lue().to_dict())
        db.add(etrangere)
    banc.simuler([lue(base_price=0.22)])
    avant = await banc.photo()
    plan = await banc.apercu()
    fermer = [absente]
    if choix != "cle_inconnue":
        fermer.append({"autre_fournisseur": etrangere.id, "presente": presente, "deja_close": fermee}[choix])
    rep = await banc.appliquer(
        {
            "fingerprint": plan.get("fingerprint"),
            "close": fermer,
            "create": ["hors-plan"] if choix == "cle_inconnue" else [],
        }
    )
    assert await banc.photo() == avant, f"Le choix invalide {choix} doit annuler tout le lot"
    refus(rep, "INVALID_CHOICE")


@pytest.mark.parametrize(
    ("fournisseur", "type_offre", "alias"),
    [
        ("EDF", "TEMPO", True),
        ("EDF", "BASE", False),
        ("EDF", "HC_HP", False),
        ("Engie", "TEMPO", False),
    ],
)
async def test_alias_tarif_bleu_limite_a_tempo_edf(monkeypatch, fournisseur, type_offre, alias):
    async with ouvrir_banc(monkeypatch, fournisseur) as banc:
        ancienne = await banc.offre(name="Tempo", offer_type=type_offre)
        banc.simuler([lue(offer_type=type_offre)])
        avant = await banc.photo()
        plan, rep = await banc.synchroniser()
        assert await banc.photo() == avant, "Aucune création ou clôture cochée"
        assert [o.get("name") for o in plan.get("offers_to_create", [])] == ([] if alias else ["Tarif Bleu"])
        assert [o.get("id") for o in plan.get("offers_to_deactivate", [])] == ([] if alias else [ancienne])
        assert plan.get("summary", {}).get("unchanged") == int(alias)
        totaux(rep)


async def test_panne_au_commit_annule_tout(banc):
    await banc.offre()
    absente = await banc.offre(name="Retirée")
    avant = await banc.photo()
    banc.simuler([lue(base_price=0.24), lue(name="Nouvelle")])
    plan = await banc.apercu()
    tentatives = []

    def panne(session):
        session.flush()
        tentatives.append(True)
        raise RuntimeError("Échec du commit simulé")

    event.listen(Session, "before_commit", panne)
    try:
        rep = await banc.appliquer(
            {
                "fingerprint": plan.get("fingerprint"),
                "close": [absente],
                "create": [o.get("key") for o in plan.get("offers_to_create", [])],
            }
        )
    finally:
        event.remove(Session, "before_commit", panne)
    assert await banc.photo() == avant, "Aucune modification partielle après le rollback"
    assert tentatives and rep.get("success") is False, rep
    assert "simulé" not in rep["error"]["message"], "Le détail technique reste dans le journal du serveur"


async def test_lecture_impossible_dit_pourquoi(banc):
    """L'admin voit la cause, à l'aperçu comme à l'application quand le cache a expiré."""
    await banc.offre()
    banc.simuler([lue(base_price=0.3)])
    plan = await banc.apercu()
    avant = await banc.photo()
    banc.cache.clear()
    motif = "Échec du téléchargement du PDF Tarif Bleu (adresse introuvable, HTTP 404)"
    banc.simuler([], echec=motif)
    apercu = (await banc.client.get("/admin/offers/preview", params={"provider": "EDF"})).json()
    refus(apercu, "PREVIEW_FAILED")
    rep = await banc.appliquer({"fingerprint": plan["fingerprint"], "create": [], "close": []})
    refus(rep, "READ_FAILED")
    assert motif in apercu["error"]["message"] and motif in rep["error"]["message"]
    assert await banc.photo() == avant


async def test_ancienne_route_retiree(banc):
    """L'écran neuf ne doit jamais atteindre l'ancien service, qui ferme tout sans lire le corps."""
    assert (await banc.client.post("/admin/offers/refresh", params={"provider": "EDF"})).status_code == 404
