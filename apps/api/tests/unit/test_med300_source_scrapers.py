# ruff: noqa: F811
"""Du document demandé jusqu'à l'application de la lecture mise en cache."""

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from src.services.offer_sync_plan import build_plan
from src.services.price_scrapers import base, safe_download
from src.services.price_update_service import Reading

from .med282_support import DECEMBRE, FEVRIER, banc as banc, lue, ouvertes, totaux

LECTURE = dict(source_url="https://example.test/tarifs.pdf", source_read_on=date(2026, 12, 2), source_sha256="ab" * 32)
ANCIENNE = dict(source_url="https://example.test/avant", source_read_on=date(2026, 2, 1), source_sha256="cd" * 32)
VIDE = dict.fromkeys(LECTURE)


def source(offre):
    return {cle: getattr(offre, cle) for cle in LECTURE}


class DeuxDocuments(base.BasePriceScraper):
    def parse_document(self, pages):
        return [lue(name=pages[0][0], power_kva=kva) for kva in (6, 9)]


async def test_adresse_demandee_octets_et_jour_parisien_par_document(monkeypatch):
    un, deux = "https://exemple.test/a", "https://exemple.test/b"
    cible = "https://cdn.test/a.pdf"
    documents = {un: b"Azur\x00\xff\r\n", deux: b"Vert\x00\xfe\n"}

    async def reponse(url):
        if url == un:
            return 302, cible, b""
        return 200, None, documents[un if url == cible else url]

    async def extraire(fonction, contenu):
        return [[contenu.split(b"\x00")[0].decode()]]

    class Horloge(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 7, 31, 22, 15, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(base, "datetime", Horloge)
    monkeypatch.setattr(base, "run_sync_in_process", extraire)
    monkeypatch.setattr(safe_download, "_get", reponse)
    offres = await DeuxDocuments("EDF", scraper_urls=[un, deux]).fetch_offers()
    assert {(o.name, o.power_kva) for o in offres} == {(nom, kva) for nom in ("Azur", "Vert") for kva in (6, 9)}
    for offre in offres:
        url = un if offre.name == "Azur" else deux
        assert source(offre) == dict(source_url=url, source_read_on=date(2026, 8, 1),
                                     source_sha256=hashlib.sha256(documents[url]).hexdigest())


def test_lecture_sans_source_et_ancien_cache():
    offre = lue()
    ancien = {cle: valeur for cle, valeur in offre.to_dict(for_json=True).items() if cle not in LECTURE}
    reprise = Reading.from_cache({"offers": [ancien], "unread": [], "unread_powers": []})
    assert source(offre) == source(reprise.offers[0]) == VIDE
    assert reprise.offers[0].base_price == offre.base_price


def test_cache_json_restitue_la_date_de_lecture():
    cache = json.loads(json.dumps(Reading([lue(**LECTURE)]).to_cache()))
    assert source(Reading.from_cache(cache).offers[0]) == LECTURE


@pytest.mark.parametrize("difference", [{"source_read_on": date(2026, 12, 3)}, {"source_sha256": "cc" * 32}],
                         ids=["jour", "empreinte"])
def test_nouvelle_lecture_du_meme_prix_ne_perime_pas_le_plan(difference):
    def empreinte(champs):
        return build_plan("EDF", [], [lue(**champs)]).fingerprint

    assert empreinte(LECTURE) == empreinte(LECTURE | difference)


@pytest.mark.parametrize(("action", "lecture"), [
    pytest.param("creation", LECTURE, id="creation"),
    pytest.param("correction", LECTURE, id="correction"),
    pytest.param("correction", {}, id="correction-sans-source"),
    pytest.param("remplacement", LECTURE, id="remplacement"),
    pytest.param("remplacement", {}, id="remplacement-sans-source"),
])
async def test_application_de_la_lecture_mise_en_cache(banc, action, lecture):
    if action != "creation":
        debut = DECEMBRE if action == "correction" else FEVRIER
        ancienne = await banc.offre(valid_from=debut, **ANCIENNE)
    banc.simuler([lue(base_price=0.23, **lecture)])
    plan = await banc.apercu()
    banc.simuler([], echec="La lecture ne doit pas être refaite")
    cles = [offre["key"] for offre in plan["offers_to_create"]]
    rep = await banc.appliquer({"fingerprint": plan["fingerprint"], "create": cles, "close": []})
    totaux(rep, creees=int(action != "correction"), corrigees=int(action == "correction"),
           closes=int(action == "remplacement"))
    assert len(banc.urls_lues) == 1
    photo = await banc.photo()
    (courante,) = ouvertes(photo).values()
    assert courante["base_price"] == Decimal("0.23")
    assert {cle: courante[cle] for cle in LECTURE} == (lecture or VIDE)
    if action == "correction":
        assert courante["id"] == ancienne
    if action == "remplacement":
        assert {cle: photo[ancienne][cle] for cle in LECTURE} == ANCIENNE


@pytest.mark.parametrize("initiale", [ANCIENNE, {}], ids=["connue", "inconnue"])
async def test_prix_inchanges_aucune_ecriture(banc, initiale):
    await banc.offre(**initiale)
    avant = await banc.photo()
    banc.simuler([lue(**LECTURE)])
    plan, rep = await banc.synchroniser()
    assert plan["summary"]["unchanged"] == 1
    totaux(rep)
    assert await banc.photo() == avant
