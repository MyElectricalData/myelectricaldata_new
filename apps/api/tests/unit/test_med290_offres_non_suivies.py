"""MED-290 : seules les puissances réellement absentes d'une grille lue sont fermables."""

# ruff: noqa: F811
import json
from decimal import Decimal

import pytest

from src.services.offer_sync_plan import build_plan
from src.services.price_update_service import Reading
from tests.unit.med282_support import banc as banc, grille, lue, refus, totaux

ILLISIBLE = ("Tarif Bleu", "BASE", 36)


def test_plan_classe_chaque_offre_ouverte_une_fois():
    ouvertes = [
        grille("identique"),
        grille("modifiee", power_kva=9),
        grille("conflit", power_kva=12),
        grille("absente", power_kva=15),
        grille("illisible", power_kva=36),
        grille("nom", name="Contrat local"),
        grille("type", offer_type="HC_HP"),
    ]
    lectures = [lue(), lue(power_kva=9, base_price=0.25), lue(power_kva=12), lue(power_kva=12, base_price=0.25)]
    plan = build_plan("EDF", ouvertes, lectures, unread_powers={ILLISIBLE})

    assert plan.unchanged == 1
    assert [c.offer.id for c in plan.changes] == ["modifiee"]
    assert [(tuple(c.key), c.reason) for c in plan.conflicts] == [(("Tarif Bleu", "BASE", 12), "duplicate_scraped")]
    assert [o.id for o in plan.absent] == ["absente"]
    assert sorted(o.id for o in plan.untracked) == ["illisible", "nom", "type"]
    assert plan.creations == []


def test_lecture_vide_laisse_toutes_les_offres_non_suivies():
    plan = build_plan("EDF", [grille("a"), grille("b", name="Locale")], [])
    assert plan.absent == []
    assert sorted(o.id for o in plan.untracked) == ["a", "b"]


def test_alias_tempo_sur_une_puissance_illisible():
    tempo = {"offer_type": "TEMPO", "base_price": None, "tempo_blue_hc": 0.13}
    ouvertes = [grille("6", name="Tempo", **tempo), grille("36", name="Tempo", power_kva=36, **tempo)]
    plan = build_plan("EDF", ouvertes, [lue(**tempo)], unread_powers={("Tarif Bleu", "TEMPO", 36)})
    assert plan.unchanged == 1
    assert plan.absent == []
    assert [o.id for o in plan.untracked] == ["36"]


def test_empreinte_des_puissances_illisibles():
    puissances = [ILLISIBLE, ("Tarif Bleu", "BASE", 9)]
    lecture = [lue()]

    def empreinte(non_lues):
        return build_plan("EDF", [], lecture, unread_powers=non_lues).fingerprint

    assert empreinte(puissances) == empreinte(puissances[::-1]) == empreinte(set(puissances))
    assert empreinte(puissances) != empreinte(puissances[:1])


async def test_apercu_decrit_les_non_suivies(banc):
    illisible = await banc.offre(power_kva=36, base_price=0.31)
    absente = await banc.offre(power_kva=9)
    banc.simuler([lue()], puissances_non_lues=[ILLISIBLE])
    plan = await banc.apercu()
    assert [o["id"] for o in plan["offers_to_deactivate"]] == [absente]
    offre, = plan["offers_untracked"]
    assert offre.keys() == plan["offers_to_deactivate"][0].keys()
    assert (offre["id"], offre["name"], offre["offer_type"], offre["power_kva"]) == (illisible, *ILLISIBLE)
    assert Decimal(str(offre["base_price"])) == Decimal("0.31")
    assert Decimal(str(offre["subscription_price"])) == 15
    assert plan["summary"]["untracked"] == plan["summary"]["deactivated"] == 1


@pytest.mark.parametrize("expire", [False, True], ids=["cache", "expire"])
@pytest.mark.parametrize("lot", [False, True], ids=["seule", "avec_creation_et_changement"])
async def test_fermeture_non_suivie_refusee_sans_ecriture(banc, expire, lot):
    illisible = await banc.offre(power_kva=36)
    lecture = [lue()]
    if lot:
        ancienne = await banc.offre()
        lecture = [lue(base_price=0.25), lue(name="Nouvelle")]
    banc.simuler(lecture, puissances_non_lues=[ILLISIBLE])
    avant = await banc.photo()
    plan = await banc.apercu()
    creations = []
    if lot:
        nouvelle, = plan["offers_to_create"]
        assert nouvelle["name"] == "Nouvelle"
        creations.append(nouvelle["key"])
        assert [o["id"] for o in plan["offers_to_update"]] == [ancienne]
    if expire:
        banc.cache.clear()
    rep = await banc.appliquer({"fingerprint": plan["fingerprint"], "create": creations, "close": [illisible]})
    assert len(banc.urls_lues) == 1 + expire
    refus(rep, "INVALID_CHOICE")
    assert await banc.photo() == avant


@pytest.mark.parametrize("expire", [False, True], ids=["cache", "expire"])
async def test_fermer_une_absente_preserve_le_pdl_non_suivi(banc, expire):
    absente = await banc.offre(power_kva=9)
    locale = await banc.offre(name="Locale")
    pdl = await banc.pdl(locale)
    avant = await banc.photo()
    banc.simuler([lue()])
    plan = await banc.apercu()
    if expire:
        banc.cache.clear()
    rep = await banc.appliquer({"fingerprint": plan["fingerprint"], "close": [absente]})
    totaux(rep, closes=1)
    assert len(banc.urls_lues) == 1 + expire
    apres = await banc.photo()
    assert apres[absente]["valid_to"] is not None
    assert apres[locale] == avant[locale]
    assert await banc.selection(pdl) == locale


async def test_puissance_devenue_illisible_perime_l_apercu(banc):
    absente = await banc.offre(power_kva=36)
    await banc.offre()
    lecture = [lue(base_price=0.25)]
    banc.simuler(lecture)
    avant = await banc.photo()
    plan = await banc.apercu()
    assert [o["id"] for o in plan["offers_to_deactivate"]] == [absente]
    banc.cache.clear()
    banc.simuler(lecture, puissances_non_lues=[ILLISIBLE])
    rep = await banc.appliquer({"fingerprint": plan["fingerprint"], "close": [absente]})
    refus(rep, "PREVIEW_STALE")
    assert await banc.photo() == avant


def test_cache_json_restitue_un_ensemble_de_tuples():
    lecture = Reading([lue()], unread_powers={ILLISIBLE})
    contenu = json.loads(json.dumps(lecture.to_cache()))
    assert contenu["unread_powers"] == [list(ILLISIBLE)]
    relue = Reading.from_cache(contenu)
    assert isinstance(relue.unread_powers, set)
    assert relue.unread_powers == {ILLISIBLE}


async def test_apercu_ecrit_sous_la_cle_v4(banc):
    banc.simuler([lue()])
    await banc.apercu()
    assert set(banc.cache) == {"scraped_offers:v4:EDF"}
