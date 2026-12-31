"""Scénarios hors ligne du contrôle des grilles."""

import json
import re
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, date, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

import pytest
import yaml

DOSSIER = Path(__file__).resolve().parent
sys.path.insert(0, str(DOSSIER))
import catalogue_watch as cw  # noqa: E402

ALPHA, BETA = "Alpha Énergie", "Bêta Énergie"
FOURNISSEURS = {"a": ALPHA, "b": BETA}
NOM = "Standard Fixe Électricité"
PDF, AUTRE = "https://alpha.example/a.pdf", "https://alpha.example/b.pdf"
PAGE, LISTE = "https://alpha.example/fiche", "https://alpha.example/grilles/"
INDICE, ACTIVITE = "https://tiers.example/a.js", "https://tiers.example/commits"
PISTE = "https://pdf.example/piste.pdf"
AVANT, DEPOT = datetime(2025, 1, 1, tzinfo=UTC), datetime(2026, 6, 2, tzinfo=UTC)
SAISIE, APRES = "2026-03-01T10:00:00+01:00", "2026-09-01T10:00:00+02:00"
PAGE_OFFRE = {"provider": ALPHA, "offer": NOM, "url": PAGE}
KWH = (
    "base_price hc_price hp_price base_price_weekend hc_price_weekend hp_price_weekend "
    "hc_price_winter hp_price_winter hc_price_summer hp_price_summer peak_day_price "
    "tempo_blue_hc tempo_blue_hp tempo_white_hc tempo_white_hp tempo_red_hc tempo_red_hp ejp_normal ejp_peak"
).split()


def offre(**champs):
    valeurs = dict.fromkeys(KWH)
    valeurs.update(id="1", provider_id="a", name=NOM, offer_type="BASE", power_kva=6, offer_url=PDF)
    valeurs.update(is_active=True, valid_from=SAISIE, valid_to=None, price_updated_at=SAISIE, created_at=SAISIE)
    valeurs.update(subscription_price="13.47000", base_price="0.20160")
    return valeurs | champs


def faux_web(reponses):
    def lire(url):
        lire.appels.append(url)
        return reponses.get(url, cw.Response(404))

    lire.appels = []
    return lire


def pdf(*pages):
    """Assemble un PDF 1.4 avec une liste de lignes par page."""
    enfants = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages)))
    objets = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {len(pages)} /Kids [{enfants}] >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    for lignes in pages:
        texte = "BT /F1 10 Tf 40 780 Td 14 TL\n"
        for ligne in lignes:
            ligne = re.sub(r"([\\()])", r"\\\1", ligne)
            texte += f"({ligne}) Tj T*\n"
        texte += "ET\n"
        objets.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {len(objets) + 2} 0 R >>"
        )
        objets.append(f"<< /Length {len(texte)} >>\nstream\n{texte}endstream")
    corps = bytearray(b"%PDF-1.4\n")
    index = ["0000000000 65535 f "]
    for numero, objet in enumerate(objets, 1):
        index.append(f"{len(corps):010} 00000 n ")
        corps.extend(f"{numero} 0 obj\n{objet}\nendobj\n".encode("cp1252"))
    position = len(corps)
    table = "\n".join(index)
    fin = f"xref\n0 {len(index)}\n{table}\ntrailer\n<< /Size {len(index)} /Root 1 0 R >>\n"
    return bytes(corps) + f"{fin}startxref\n{position}\n%%EOF\n".encode()


def page(prix="0,2016"):
    return [prix] + ["La grille de prix de cette offre est donnée à titre indicatif."] * 4


def grille(prix="0,2016", depot=DEPOT):
    return cw.Response(200, pdf(page(prix)), depot)


def test_fabrique_pdf():
    document = pdf(page("Été (20,16 €)"), [], ["Fin"])
    texte = subprocess.run(["pdftotext", "-layout", "-", "-"], input=document, capture_output=True, check=True)
    debut, vide, fin, reste = texte.stdout.decode().split("\f")
    assert "Été (20,16 €)" in debut and len(debut.split()) > 40
    assert not vide.strip() and fin.strip() == "Fin" and not reste.strip()


def controle(web, offres=None, **config):
    lire = faux_web(web) if isinstance(web, dict) else web
    return cw.run([offre()] if offres is None else offres, FOURNISSEURS, config, lire, sleep=lambda _: None)


def unique(rapport, nature):
    (signal,) = rapport.signals
    assert signal.kind == nature
    return signal


@pytest.mark.parametrize("champ", KWH)
def test_chaque_prix_du_kwh_compte(champ):
    ligne = offre(**{champ: "0.31780"})
    assert not controle({PDF: grille("0,2016 31,78")}, [ligne]).signals
    signal = unique(controle({PDF: grille()}, [ligne]), cw.NEW_EDITION)
    assert signal == cw.Signal(cw.NEW_EDITION, ALPHA, NOM, 1, 1, PDF, DEPOT.date())


@pytest.mark.parametrize(
    "prix,voisin",
    [("0.20160", "10.20160"), ("0,2016", "0,20161"), ("20,16", "120,16"), ("20.1600", "20.1606"), ("20,16", "20,165")],
)
def test_euros_ou_centimes_sans_abonnement(prix, voisin):
    assert not controle({PDF: grille(prix)}).signals
    unique(controle({PDF: grille(voisin + " 0,312")}), cw.NEW_EDITION)


@pytest.mark.parametrize(
    "prix,egal",
    [
        *[("0,201604", True), ("0,201595", True), ("0,201606", False), ("0,201594", False)],
        *[("20,1604", True), ("20,1595", True), ("20,1606", False), ("20,1594", False)],
    ],
)
def test_document_plus_precis_que_le_catalogue(prix, egal):
    # ALPIQ publie six décimales, le catalogue en garde cinq
    assert bool(controle({PDF: grille(prix)}).signals) != egal


@pytest.mark.parametrize("nombres", ["9,84", "2", "article 11.2", "120,50 1.234,5", "remise 0,50"])
def test_texte_sans_aucun_prix_a_lire_a_la_main(nombres):
    # Priméo : un tableau en image au milieu d'une page pleine de texte
    rapport = controle({PDF: grille(nombres), AUTRE: grille()}, [offre(), offre(id="2", name="Azur", offer_url=AUTRE)])
    assert unique(rapport, cw.MANUAL).reason == "image"
    assert (rapport.documents, rapport.documents_read) == (2, 1)
    unique(controle({PDF: grille(nombres + " 0,312")}), cw.NEW_EDITION)


def test_nombre_demesure_sans_effet():
    # Un identifiant de 24 chiffres faisait échouer tout le passage
    assert not controle({PDF: grille(f"0,2016 {'1' * 24} 0,{'1' * 40}")}).signals


@pytest.mark.parametrize("champ", ["price_updated_at", "created_at", "valid_from"])
def test_saisie_la_plus_recente_des_seules_puissances_touchees(champ):
    web = {PDF: grille("0,312")}
    seconde = offre(id="2", power_kva=9, **{champ: APRES})
    signal = unique(controle(web, [offre(), seconde]), cw.PRICES_MISSING)
    assert (signal.affected, signal.total) == (2, 2)
    signal = unique(controle(web, [offre(), seconde | {"base_price": "0.31200"}]), cw.NEW_EDITION)
    assert (signal.affected, signal.total) == (1, 2)


@pytest.mark.parametrize("depot", [None, AVANT, datetime.fromisoformat(SAISIE)])
def test_depot_strictement_posterieur(depot):
    unique(controle({PDF: grille("0,312", depot)}), cw.PRICES_MISSING)
    unique(controle({PDF: grille("0,312")}), cw.NEW_EDITION)


@pytest.mark.parametrize("exclusion", [{"is_active": False}, {"valid_to": "2001-01-01T00:00:00Z"}])
def test_offres_en_cours_seulement(exclusion):
    autre = offre(id="2", power_kva=9, offer_url=AUTRE, valid_to="2099-01-01T00:00:00Z")
    lire = faux_web({PDF: grille(), AUTRE: grille("0,312")})
    assert not controle(lire, [offre(), autre | exclusion]).signals
    assert lire.appels == [PDF]
    signal = unique(controle(lire, [offre(), autre]), cw.NEW_EDITION)
    assert (signal.affected, signal.total) == (1, 2)


A_VENIR = {"id": "2", "valid_from": "2099-01-01T00:00:00Z", "base_price": "0.31200"}


def test_grille_a_venir_ni_controlee_ni_signalee_comme_neuve():
    # La grille en vigueur reste en ligne : celle de janvier, déjà saisie, ne compte ni en prix ni en date
    lire = faux_web({PDF: grille(), AUTRE: grille("0,312")})
    assert controle(lire, [offre(), offre(**A_VENIR, offer_url=AUTRE)]) == cw.Report((), 1, 1)
    assert lire.appels == [PDF]
    # Le fournisseur publie janvier à la même adresse : nous l'avons déjà
    web = {PDF: grille("0,312")}
    assert not controle(web, [offre(), offre(**A_VENIR)]).signals
    # Une autre puissance n'est pas couverte par cette saisie
    signal = unique(controle(web, [offre(), offre(**A_VENIR, power_kva=9)]), cw.NEW_EDITION)
    assert (signal.affected, signal.total) == (1, 1)
    unique(controle(web, [offre(), offre(**A_VENIR | {"base_price": "0.31300"})]), cw.NEW_EDITION)


@pytest.mark.parametrize("cle,url", [("offer_pages", PAGE), ("grid_pages", LISTE)])
@pytest.mark.parametrize("adresse", [AUTRE, "https://alpha.example/ancienne.pdf"])
def test_page_qui_lie_une_grille_a_venir_deja_saisie(cle, url, adresse):
    web = {PDF: grille(), url: cw.Response(200, f'<a href="{AUTRE}">A</a>'.encode()), AUTRE: grille("0,312 13,47")}
    config = {cle: [PAGE_OFFRE | {"url": url, "links": "b.pdf$"}]}
    lire = faux_web(web)
    assert not controle(lire, [offre(), offre(**A_VENIR, offer_url=adresse)], **config).signals
    assert (AUTRE in lire.appels) == (adresse != AUTRE)
    assert len(controle(web, **config).signals) == 1


RETRAIT = "L'offre Standard Fixe n'est plus disponible"


@pytest.mark.parametrize(
    "phrase",
    [
        RETRAIT,
        "L’offre <b>STANDARD FIXÉ</b> n’est plus commercialisée",
        "L&#039;offre Standard Fixe n&#039;est <em>plus</em> proposée",
    ],
)
def test_retrait_visible_de_toute_la_grille(phrase):
    offres = [offre(), offre(id="2", power_kva=9, base_price="0.31110")]
    web = {PDF: grille(), PAGE: cw.Response(200, (phrase + " TÉMOINSECRET").encode())}
    rapport = controle(web, offres, offer_pages=[PAGE_OFFRE])
    signal = unique(rapport, cw.WITHDRAWN)
    assert (signal.affected, signal.total, signal.url) == (2, 2, PAGE)
    texte = cw.render(rapport, DEPOT.date())
    assert NOM in texte and "TÉMOINSECRET" not in texte and "n'est plus disponible" not in texte


@pytest.mark.parametrize(
    "contenu",
    [
        RETRAIT.replace("Standard Fixe", "Azur"),
        f"<script>{RETRAIT}</script>",
        f"<template>{RETRAIT}</template>",
        f"<!-- {RETRAIT} -->",
        f"<p hidden>{RETRAIT}</p>",
        f'<div style="color: red; display : none"><div>Autre</div>{RETRAIT}</div>',
        "Autres offres",
    ],
)
def test_seul_le_retrait_explicite_et_visible_compte(contenu):
    def lire(texte):
        return controle({PDF: grille(), PAGE: cw.Response(200, texte.encode())}, offer_pages=[PAGE_OFFRE])

    assert not lire(contenu).signals
    unique(lire(RETRAIT), cw.WITHDRAWN)


@pytest.mark.parametrize("avant", ["<p hidden>x</p>", "<input hidden>", "<div hidden><div/>x</div>", "<svg hidden/>"])
def test_element_masque_referme(avant):
    web = {PDF: grille(), PAGE: cw.Response(200, f"{avant}<p>{RETRAIT}</p>".encode())}
    unique(controle(web, offer_pages=[PAGE_OFFRE]), cw.WITHDRAWN)


def test_page_de_l_offre_lie_une_nouvelle_grille():
    # TotalEnergies : l'ancien PDF reste en ligne, la page lie le nouveau
    html = f'<a href="{PDF}">A</a><a href="b.pdf">B</a><a href="cgv.pdf">C</a><a href="http://[x">D</a>'
    web = {PDF: grille(), PAGE: cw.Response(200, html.encode()), AUTRE: grille("0,312 13,47")}
    pages = [PAGE_OFFRE | {"links": r"/[ab]\.pdf$"}]
    # La saisie récente d'une autre offre du fournisseur ne cache rien
    offres = [offre(), offre(id="2", name="Azur", created_at=APRES)]
    lire = faux_web(web)
    attendu = cw.Signal(cw.NEW_ADDRESS, ALPHA, NOM, 1, 1, AUTRE, DEPOT.date())
    assert unique(controle(lire, offres, offer_pages=pages), cw.NEW_ADDRESS) == attendu
    assert sorted(lire.appels) == sorted(web)
    assert not controle(web, offres, offer_pages=[PAGE_OFFRE]).signals
    for ecart in (grille("0,2016 13,47"), grille("0,312", AVANT), grille("0,312", None)):
        rapport = controle(web | {AUTRE: ecart}, offres, offer_pages=pages)
        assert not rapport.signals and rapport.set_aside == 1
    assert unique(controle(web | {AUTRE: cw.Response(404)}, offres, offer_pages=pages), cw.MANUAL).url == AUTRE


def test_deux_nouvelles_grilles_sans_double_compte():
    html = '<a href="b.pdf">B</a><a href="c.pdf">C</a>'
    web = {PDF: grille(), PAGE: cw.Response(200, html.encode()), AUTRE: grille("0,312")}
    web["https://alpha.example/c.pdf"] = grille("0,313")
    signal = unique(controle(web, offer_pages=[PAGE_OFFRE | {"links": "pdf$"}]), cw.NEW_ADDRESS)
    assert (signal.affected, signal.total, signal.url) == (1, 1, AUTRE)


def test_page_disparue():
    web = {PDF: grille(), PAGE: cw.Response(404, RETRAIT.encode())}
    signal = unique(controle(web, offer_pages=[PAGE_OFFRE]), cw.MANUAL)
    assert (signal.reason, signal.url) == ("dead_link", PAGE)
    web[PAGE] = cw.Response(200, RETRAIT.encode())
    unique(controle(web, offer_pages=[PAGE_OFFRE]), cw.WITHDRAWN)


def test_offre_corrigee_plus_suivie():
    lire = faux_web({PDF: grille(), PAGE: cw.Response(200, RETRAIT.encode())})
    unique(controle(lire, offer_pages=[PAGE_OFFRE]), cw.WITHDRAWN)
    lire.appels.clear()
    assert not controle(lire, [offre(name="Azur")], offer_pages=[PAGE_OFFRE]).signals
    assert lire.appels == [PDF]


ILLISIBLES = [(cw.Response(403), "refused"), (cw.Response(404), "dead_link"), (cw.Response(None), "unreachable")]


@pytest.mark.parametrize("reponse,motif", ILLISIBLES)
@pytest.mark.parametrize("cle,url", [("offer_pages", PAGE), ("grid_pages", LISTE)])
def test_page_illisible_jamais_passee_sous_silence(cle, url, reponse, motif):
    config = {cle: [PAGE_OFFRE | {"url": url, "links": "elec"}]}
    web = {PDF: grille(), url: cw.Response(200, b"Offres")}
    assert not controle(web, **config).signals
    signal = unique(controle(web | {url: reponse}, **config), cw.MANUAL)
    assert (signal.provider, signal.reason, signal.url) == (ALPHA, motif, url)
    interdit = [{"prefix": url, "seen": "403"}]
    lire = faux_web(web)
    assert unique(controle(lire, never_contact=interdit, **config), cw.MANUAL).reason == "refused"
    assert lire.appels == [PDF]


@pytest.mark.parametrize("lien", ["elec.pdf", LISTE + "elec.pdf"])
def test_nouvelle_grille_du_fournisseur(lien):
    config = [{"provider": ALPHA, "url": LISTE, "links": r"^https://alpha\.example/grilles/elec.*\.pdf$"}]
    cite = LISTE + "elec-citee.pdf"
    html = f'<a href="{lien}">A</a><a href="{cite}">B</a><a href="gaz.pdf">C</a><a href="http://[x">D</a>'
    offres = [offre(offer_url=cite), offre(id="2", name="Azur", provider_id="b", offer_url=AUTRE, created_at=APRES)]
    url = LISTE + "elec.pdf"
    web = {LISTE: cw.Response(200, html.encode()), cite: grille(), AUTRE: grille(), url: grille("0,312")}
    lire = faux_web(web)
    rapport = controle(lire, offres, grid_pages=config)
    assert (rapport.documents, rapport.documents_read, rapport.set_aside) == (2, 2, 0)
    assert unique(rapport, cw.NEW_GRID) == cw.Signal(cw.NEW_GRID, ALPHA, "elec.pdf", 0, 0, url, DEPOT.date())
    assert sorted(lire.appels) == sorted(web)
    ignore = controle(web | {url: grille()}, offres, grid_pages=config)
    assert not ignore.signals and ignore.set_aside == 1
    # Ni la saisie récente d'une autre offre, ni un dépôt ancien ou sans date ne cachent une grille jamais saisie
    offres[1].update(provider_id="a")
    for depot in (DEPOT, AVANT, None):
        rapport = controle(web | {url: grille("0,312", depot)}, offres, grid_pages=config)
        assert unique(rapport, cw.NEW_GRID).deposited == (depot and depot.date())


@pytest.mark.parametrize("depot,neuve", [(DEPOT, True), (AVANT, False), (None, False)])
def test_autre_adresse_du_meme_fichier(depot, neuve):
    # OHM range chaque édition par mois sous le même nom : une plus ancienne encore liée n'est pas nouvelle
    citee, liee = LISTE + "2026/03/ELEC-Eco.pdf", LISTE + "2026/06/elec-eco.pdf"
    web = {citee: grille(), LISTE: cw.Response(200, f'<a href="{liee}">A</a>'.encode()), liee: grille("0,312", depot)}
    offres = [offre(offer_url=citee), offre(id="2", name="Azur", offer_url=None, created_at=APRES)]
    rapport = controle(web, offres, grid_pages=[{"provider": ALPHA, "url": LISTE, "links": "pdf$"}])
    assert [s.kind for s in rapport.signals] == [cw.NEW_GRID] * neuve + [cw.MANUAL]
    assert rapport.set_aside == (not neuve)


def test_grille_liee_par_deux_pages_comptee_une_fois():
    seconde, neuve, connue = "https://alpha.example/gaz", LISTE + "elec.pdf", LISTE + "elec-meme.pdf"
    config = [{"provider": ALPHA, "url": url, "links": "elec"} for url in (LISTE, seconde)]
    html = cw.Response(200, f'<a href="{neuve}">A</a><a href="{connue}">B</a>'.encode())
    web = {PDF: grille(), LISTE: html, seconde: html, neuve: grille("0,312"), connue: grille()}
    rapport = controle(web, grid_pages=config)
    assert unique(rapport, cw.NEW_GRID).url == neuve and rapport.set_aside == 1


def test_redirection_suivie_mais_jamais_vers_un_site_exclu():
    exclu = "https://exclu.example/a.pdf"
    web = {PDF: cw.Response(302, location="/b.pdf"), AUTRE: grille("0,312"), exclu: grille()}
    assert unique(controle(web), cw.NEW_EDITION).url == PDF
    lire = faux_web(web | {PDF: cw.Response(301, location=exclu)})
    interdit = [{"prefix": "https://exclu.example", "seen": "403"}]
    assert unique(controle(lire, never_contact=interdit), cw.MANUAL).reason == "refused"
    assert lire.appels == [PDF]
    boucle = faux_web({PDF: cw.Response(302, location=PDF)})
    assert unique(controle(boucle), cw.MANUAL).reason == "unreachable" and boucle.appels == [PDF]
    # Une adresse atteinte par rebond et citée par ailleurs n'est lue qu'une fois
    lire = faux_web(web)
    assert controle(lire, [offre(), offre(id="2", name="Azur", offer_url=AUTRE)]).documents_read == 2
    assert sorted(lire.appels) == [PDF, AUTRE]


@pytest.mark.parametrize(
    "url",
    [
        "http://exclu.example/prix/a.pdf",
        "https://EXCLU.example/prix/a.pdf",
        "https://www.exclu.example./prix/a.pdf",
        "https://exclu.example:443//prix/a.pdf",
        "https://exclu.example/autre/../%70rix/a.pdf",
    ],
)
def test_site_exclu_sous_toutes_ses_ecritures(url):
    interdit = [{"prefix": "https://exclu.example/prix", "seen": "403"}]
    lire = faux_web({url: grille(), PDF: cw.Response(302, location=url)})
    for cite in (url, PDF):
        assert unique(controle(lire, [offre(offer_url=cite)], never_contact=interdit), cw.MANUAL).reason == "refused"
    assert lire.appels == [PDF]
    # Le reste du site et ses sous-domaines se lisent
    for libre in ("https://exclu.example/pdf/a.pdf", "https://cdn.exclu.example/prix/a.pdf"):
        assert not controle({libre: grille()}, [offre(offer_url=libre)], never_contact=interdit).signals


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1/a.pdf", "http://localhost/a.pdf", "http://169.254.169.254/x", "https://u:p@a.example/"]
)
def test_adresse_interne_jamais_contactee(url):
    lire = faux_web({})
    assert unique(controle(lire, [offre(offer_url=url)]), cw.MANUAL).reason == "bad_address"
    assert not lire.appels


def test_grille_deja_signalee_sans_seconde_ligne():
    # Document cité mort, mais page de retrait lue : une seule ligne pour la grille
    web = {PDF: cw.Response(404), PAGE: cw.Response(200, RETRAIT.encode())}
    unique(controle(web, offer_pages=[PAGE_OFFRE]), cw.WITHDRAWN)
    # Lien mort seul : à vérifier, jamais « périmée » (cas Enercoop)
    assert unique(controle({}), cw.MANUAL).reason == "dead_link"


INDICES = {"files": [PAGE_OFFRE | {"url": INDICE}], "hosts": ["pdf.example"], "activity": ACTIVITE}


def tiers(prix="0,2016 13,47", depot=DEPOT):
    return {
        PDF: grille(),
        INDICE: cw.Response(200, f'export default {{price_url: "{PISTE}"}}'.encode()),
        PISTE: grille(prix, depot),
        ACTIVITE: cw.Response(200, b'[{"commit":{"committer":{"date":"2026-12-01T10:00:00Z"}}}]'),
    }


def test_indice_abonnement_seul_et_saisie_de_toute_la_grille():
    offres = [offre(), offre(id="2", power_kva=9, subscription_price="17.83000")]
    rapport = controle(tiers(), offres, hints=INDICES)
    assert rapport.hints_updated == date(2026, 12, 1)
    assert unique(rapport, cw.NEW_ADDRESS) == cw.Signal(cw.NEW_ADDRESS, ALPHA, NOM, 1, 2, PISTE, DEPOT.date())
    complet = controle(tiers("0,2016 13,47 17,83"), offres, hints=INDICES)
    assert not complet.signals and complet.set_aside == 1
    offres[0]["created_at"] = APRES
    assert not controle(tiers(), offres, hints=INDICES).signals


def test_indice_ignore_nos_offres_sans_adresse():
    # Octopus Go : une vieille ligne sans adresse ne prétend pas suivre cette grille
    offres = [offre(), offre(id="2", power_kva=9, offer_url=None, created_at=APRES, base_price="0.99990")]
    signaux = controle(tiers(), offres, hints=INDICES).signals
    assert [(s.reason, s.affected, s.total) for s in signaux] == [("no_address", 1, 2)]
    nouveau = controle(tiers("0,312 13,47"), offres, hints=INDICES).signals[0]
    assert (nouveau.kind, nouveau.affected, nouveau.total) == (cw.NEW_ADDRESS, 1, 2)


def test_prix_nul_ignore():
    assert not controle({PDF: grille()}, [offre(hc_price="0.00000")]).signals


@pytest.mark.parametrize("depot", [AVANT, None])
def test_indice_exige_un_depot_recent(depot):
    unique(controle(tiers("0,312 13,47"), hints=INDICES), cw.NEW_ADDRESS)
    assert not controle(tiers("0,312 13,47", depot), hints=INDICES).signals


def test_indice_deja_cite_par_la_grille():
    web = tiers("0,2016")
    unique(controle(web, hints=INDICES), cw.NEW_ADDRESS)
    lire = faux_web(web)
    assert not controle(lire, [offre(offer_url=PISTE)], hints=INDICES).signals
    assert lire.appels.count(PISTE) == 1


@pytest.mark.parametrize("depot,nature", [(DEPOT, cw.NEW_EDITION), (AVANT, cw.NEW_ADDRESS)])
def test_priorite_sur_une_meme_grille(depot, nature):
    web = tiers("0,312") | {PDF: grille("0,312", depot)}
    unique(controle(web, hints=INDICES), nature)


@pytest.mark.parametrize(
    "fichier",
    [
        cw.Response(200, b'export default {price_url: "http://pdf.example/piste.pdf"}'),
        cw.Response(200, b'export default {price_url: "https://pdf.example.autre.example/piste.pdf"}'),
        cw.Response(200, b"export default {}"),
        cw.Response(200, b"\xff"),
        cw.Response(404),
    ],
)
def test_indice_inexploitable_sans_suivre_de_lien(fichier):
    web = tiers("0,312")
    lire = faux_web(web | {INDICE: fichier})
    assert unique(controle(lire, hints=INDICES), cw.MANUAL).reason == "hint"
    assert set(lire.appels) <= {PDF, INDICE, ACTIVITE}
    unique(controle(web, hints=INDICES), cw.NEW_ADDRESS)


@pytest.mark.parametrize("reponse,motif", [*ILLISIBLES, (cw.Response(200, b"<html>"), "not_pdf")])
def test_piste_illisible_jamais_passee_sous_silence(reponse, motif):
    signal = unique(controle(tiers() | {PISTE: reponse}, hints=INDICES), cw.MANUAL)
    assert (signal.offer, signal.reason, signal.url) == (NOM, motif, PISTE)


@pytest.mark.parametrize("activite", [cw.Response(500), cw.Response(200, b"?"), cw.Response(200, b"[]")])
def test_activite_facultative(activite):
    web = tiers("0,312")
    assert controle(web, hints=INDICES).hints_updated == date(2026, 12, 1)
    rapport = controle(web | {ACTIVITE: activite}, hints=INDICES)
    assert rapport.hints_updated is None
    unique(rapport, cw.NEW_ADDRESS)


@pytest.mark.parametrize(
    "reponse,motif",
    [
        (cw.Response(404), "dead_link"),
        (cw.Response(410), "dead_link"),
        (cw.Response(None), "unreachable"),
        (cw.Response(503), "unreachable"),
        (cw.Response(200, b"html%PDF"), "not_pdf"),
        (cw.Response(200, pdf([])), "image"),
    ],
)
def test_une_ligne_manuelle_par_document(reponse, motif):
    offres = [offre(), offre(id="2", name="Azur"), offre(id="3", power_kva=9)]
    rapport = controle({PDF: reponse}, offres)
    signal = unique(rapport, cw.MANUAL)
    assert (signal.reason, signal.url) == (motif, PDF)
    assert sorted(signal.offer.split(" · ")) == sorted([NOM, "Azur"])
    assert (rapport.documents, rapport.documents_read) == (1, 0)
    assert controle({PDF: grille()}, offres) == cw.Report((), 1, 1)


@pytest.mark.parametrize("depot", [DEPOT, AVANT])
@pytest.mark.parametrize("position", [2, 3])
def test_page_suivante_de_moins_de_quarante_mots(position, depot):
    def lire(mots, prix="0,312"):
        pages = [page(prix)] * (position - 1) + [["mot " * 13, "mot " * 13, "mot " * (mots - 26)]]
        return controle({PDF: cw.Response(200, pdf(*pages), depot)})

    assert unique(lire(39), cw.MANUAL).reason == "image"
    unique(lire(40), cw.NEW_EDITION if depot == DEPOT else cw.PRICES_MISSING)
    assert not lire(39, "20,16").signals


def test_couverture_courte_ignoree():
    normale = page("0,312")
    unique(controle({PDF: cw.Response(200, pdf([], normale), DEPOT)}), cw.NEW_EDITION)
    assert unique(controle({PDF: cw.Response(200, pdf(normale, []), DEPOT)}), cw.MANUAL).reason == "image"


def test_sans_adresse_par_fournisseur():
    offres = [
        offre(offer_url=None),
        offre(id="2", name="Azur", offer_url=None),
        offre(id="3", provider_id="b", offer_url=None),
        offre(id="4", name="Vert"),
    ]
    rapport = controle({PDF: grille()}, offres)
    assert (rapport.documents, rapport.documents_read) == (1, 1)
    assert sorted((s.provider, s.affected) for s in rapport.signals) == [(ALPHA, 2), (BETA, 1)]
    assert all((s.kind, s.reason, s.url) == (cw.MANUAL, "no_address", "") for s in rapport.signals)


@pytest.mark.parametrize("url,motif", [("file:///etc/passwd", "bad_address"), (PDF, "refused")])
def test_adresse_interdite_jamais_contactee(url, motif):
    lire = faux_web({AUTRE: grille()})
    offres = [offre(offer_url=url), offre(id="2", name="Azur", offer_url=AUTRE)]
    rapport = controle(lire, offres, never_contact=[{"prefix": "https://alpha.example/a", "seen": "429 le 30/12/2026"}])
    assert lire.appels == [AUTRE]
    assert unique(rapport, cw.MANUAL).reason == motif


@pytest.mark.parametrize("statut", [403, 429])
def test_refus_bloque_seulement_cet_hote(statut):
    libre = "https://beta.example/c.pdf"
    offres = [offre(), offre(id="2", name="Azur", offer_url=AUTRE), offre(id="3", provider_id="b", offer_url=libre)]
    lire = faux_web({PDF: cw.Response(statut), AUTRE: cw.Response(statut), libre: grille()})
    rapport = controle(lire, offres)
    assert len(lire.appels) == 2 and libre in lire.appels
    assert sorted((s.kind, s.reason, s.url) for s in rapport.signals) == [
        (cw.MANUAL, "refused", PDF),
        (cw.MANUAL, "refused", AUTRE),
    ]
    assert (rapport.documents, rapport.documents_read) == (3, 1)


def test_une_lecture_par_adresse_et_pause_entre_les_deux():
    offres = [offre(id=str(i), power_kva=3 * i) for i in range(1, 11)] + [offre(id="11", name="Azur", offer_url=AUTRE)]
    lire = faux_web({PDF: grille(), AUTRE: grille()})
    rapport = cw.run(offres, FOURNISSEURS, {}, lire, pause=1.25, sleep=lire.appels.append)
    assert lire.appels in ([PDF, 1.25, AUTRE], [AUTRE, 1.25, PDF])
    assert rapport == cw.Report((), 2, 2)


def test_ordre_stable_et_grilles_distinctes():
    offres = [offre(), offre(id="2", name="Azur"), offre(id="3", provider_id="b", offer_url=AUTRE)]
    web = {PDF: grille("0,312"), AUTRE: grille("0,312")}
    rapport = controle(web, offres)
    assert sorted((s.provider, s.offer) for s in rapport.signals) == [(ALPHA, "Azur"), (ALPHA, NOM), (BETA, NOM)]
    assert rapport == controle(web, offres[::-1])


EDITION = cw.Signal(cw.NEW_EDITION, ALPHA, NOM, 2, 3, PDF, DEPOT.date())
PANNE = cw.Signal(cw.MANUAL, BETA, "Azur", 1, 1, AUTRE, reason="unreachable")
JOUR = date(2026, 12, 30)


def test_bilan_du_passage():
    texte = cw.render(cw.Report((EDITION, PANNE), 17, 11, 23, date(2026, 12, 1)), JOUR)
    assert "30/12/2026" in texte and "01/12/2026" in texte
    assert re.search(r"\b11\s*/\s*17\b", texte) and re.search(r"\b23\b", texte)
    assert texte.count(NOM) == texte.count("Azur") == 1
    assert any(BETA in ligne and AUTRE in ligne and "1 offre sur 1" in ligne for ligne in texte.splitlines())


@pytest.mark.parametrize(
    "nature,libelle",
    [
        (cw.WITHDRAWN, "Offre retirée"),
        (cw.NEW_EDITION, "Nouvelle édition"),
        (cw.NEW_ADDRESS, "Nouvelle adresse"),
        (cw.NEW_GRID, "Nouvelle grille"),
        (cw.PRICES_MISSING, "Prix introuvables"),
        (cw.MANUAL, "À vérifier"),
    ],
)
def test_ligne_du_signal(nature, libelle):
    signal = replace(EDITION, kind=nature, reason="refused" if nature == cw.MANUAL else "")
    if nature == cw.NEW_GRID:
        signal = replace(signal, offer="a.pdf", affected=0, total=0)
    elif nature == cw.WITHDRAWN:
        signal = replace(signal, affected=3, url=PAGE)
    texte = cw.render(cw.Report((signal,), 4, 3), JOUR)
    (ligne,) = [ligne for ligne in texte.splitlines() if signal.offer in ligne]
    assert all(mot in ligne for mot in (libelle, ALPHA, signal.url))
    assert ("offres sur" in ligne) == (nature != cw.NEW_GRID)
    assert nature == cw.NEW_GRID or f"{signal.affected} offres sur {signal.total}" in ligne


@pytest.mark.parametrize(
    "champ,nature", [("provider", cw.NEW_EDITION), ("offer", cw.NEW_EDITION), ("offer", cw.NEW_GRID)]
)
def test_nom_neutralise_sur_une_ligne(champ, nature):
    piege = "Début @intrus [clic](https://piege.example) <b>HTML</b> | faux\nFin"
    signal = replace(EDITION, kind=nature, **{champ: piege})
    texte = cw.render(cw.Report((signal,), 1, 1), JOUR)
    (ligne,) = [ligne for ligne in texte.splitlines() if PDF in ligne]
    assert "Début" in ligne and "Fin" in ligne
    assert not re.search(r"(?<!\\)(?:\[clic\]|</?b>|\| faux)", texte)
    # GitHub notifie et rend cliquable d'après le texte rendu : une barre oblique ou une entité HTML n'y change rien
    assert "@intrus" not in texte and "&#64;" not in texte and "https://piege.example" not in texte


def test_adresse_du_catalogue_neutralisee():
    piege = PDF + ") @intrus <b>HTML</b> | faux\n[clic](https://piege.example)"
    texte = cw.render(cw.Report((replace(EDITION, url=piege),), 1, 1), JOUR)
    (ligne,) = [ligne for ligne in texte.splitlines() if NOM in ligne]
    assert PDF in ligne and "@intrus" not in texte
    assert not re.search(r"\[clic\]|</?b>|\| faux|\]\(https://piege", texte)


@pytest.mark.parametrize("precedent", [None, "texte quelconque"])
def test_premier_passage(precedent):
    assert cw.changed(precedent, cw.Report((EDITION,), 1, 1))
    assert not cw.changed(precedent, cw.Report((), 1, 1))
    assert not cw.changed(precedent, cw.Report((PANNE,), 1, 0))


def test_comparaison_des_signaux_seuls():
    rapport = cw.Report((EDITION,), 4, 3)
    precedent = cw.render(rapport, JOUR)
    assert not cw.changed(cw.render(rapport, AVANT.date()), rapport)
    assert not cw.changed(precedent, cw.Report((EDITION,), 9, 8, 7, JOUR))
    assert cw.changed(precedent, replace(rapport, signals=()))
    assert cw.changed(precedent, replace(rapport, signals=(replace(EDITION, deposited=JOUR),)))
    ajout = replace(PANNE, reason="dead_link")
    assert cw.changed(precedent, replace(rapport, signals=(EDITION, ajout)))
    panne = replace(rapport, signals=(EDITION, PANNE))
    assert not cw.changed(precedent, panne)
    assert not cw.changed(cw.render(panne, AVANT.date()), rapport)


def test_panne_passagere_sans_aller_retour():
    # Le document tombe : son signal est caché, pas résolu. Ni sa disparition ni son retour ne notifient.
    normal = cw.Report((EDITION,), 1, 1)
    en_panne = cw.Report((replace(PANNE, provider=ALPHA),), 1, 0)
    avant = cw.render(normal, JOUR)
    assert not cw.changed(avant, en_panne)
    pendant = cw.render(en_panne, JOUR, avant)
    assert not cw.changed(pendant, en_panne) and not cw.changed(pendant, normal)
    # Un vrai changement reste vu, pendant la panne et après elle
    assert cw.changed(avant, replace(en_panne, signals=(*en_panne.signals, replace(EDITION, offer="Azur"))))
    assert cw.changed(pendant, replace(normal, signals=()))
    # La panne d'un autre fournisseur ne cache rien
    assert cw.changed(avant, replace(normal, signals=(PANNE,)))


def test_page_fermee_commune_a_deux_grilles():
    pages = [PAGE_OFFRE, PAGE_OFFRE | {"offer": "Azur"}]
    rapport = controle(
        {PDF: grille(), PAGE: cw.Response(403)}, [offre(), offre(id="2", name="Azur")], offer_pages=pages
    )
    assert unique(rapport, cw.MANUAL).offer == f"Azur · {NOM}"


OFFRES, NOMS = "https://catalogue.example/offres", "http://catalogue.example/fournisseurs"


def source(donnees, succes=True):
    return cw.Response(200, json.dumps({"success": succes, "data": donnees}).encode())


CATALOGUE = {OFFRES: source([offre()]), NOMS: source([{"id": "a", "name": ALPHA}])}


@pytest.mark.parametrize("locale", [OFFRES, NOMS])
def test_sources_mixtes_et_fichier_absent(tmp_path, locale):
    fichier = tmp_path / "source.json"
    chemins = [str(fichier) if url == locale else url for url in (OFFRES, NOMS)]
    with pytest.raises(cw.CatalogueError):
        cw.load_catalogue(*chemins, faux_web(CATALOGUE))
    fichier.write_bytes(CATALOGUE[locale].body)
    lire = faux_web(CATALOGUE)
    assert cw.load_catalogue(*chemins, lire) == ([offre()], {"a": ALPHA})
    assert lire.appels == [url for url in CATALOGUE if url != locale]


@pytest.mark.parametrize("url", [OFFRES, NOMS])
@pytest.mark.parametrize("erreur", ["statut", "json", "succes", "vide", "objet"])
def test_source_invalide(url, erreur):
    valide = CATALOGUE[url]
    mauvaise = {
        "statut": replace(valide, status=503),
        "json": cw.Response(200, b"{"),
        "succes": source(json.loads(valide.body)["data"], False),
        "vide": source([]),
        "objet": source({"a": 1}),
    }[erreur]
    with pytest.raises(cw.CatalogueError):
        cw.load_catalogue(OFFRES, NOMS, faux_web(CATALOGUE | {url: mauvaise}))
    assert cw.load_catalogue(OFFRES, NOMS, faux_web(CATALOGUE)) == ([offre()], {"a": ALPHA})


def lancer(tmp_path, web, precedent=False):
    config, sortie = tmp_path / "config.json", tmp_path / "rapport.md"
    config.write_text("{}")
    args = ["--catalogue", OFFRES, "--providers", NOMS, "--config", str(config), "--output", str(sortie)]
    if precedent:
        ancien = tmp_path / "ancien.md"
        ancien.write_text("Ancien passage")
        args += ["--previous", str(ancien)]
    code = cw.main(args, fetch=faux_web(web), sleep=lambda _: None)
    return code, sortie


@pytest.mark.parametrize("signal", [False, True])
def test_rapport_ecrit_meme_sans_signal(tmp_path, capsys, signal):
    web = CATALOGUE | {PDF: grille("0,312" if signal else "0,2016")}
    code, sortie = lancer(tmp_path, web, precedent=True)
    assert code == 0
    # Ligne reprise telle quelle dans $GITHUB_OUTPUT
    assert f"changed={str(signal).lower()}" in capsys.readouterr().out.splitlines()
    texte = sortie.read_text()
    assert re.search(r"\b1\s*/\s*1\b", texte) and (NOM in texte) == signal


@pytest.mark.parametrize(
    "echec", [{OFFRES: cw.Response(500)}, {PDF: cw.Response(None)}, {PDF: cw.Response(200, pdf([]))}]
)
def test_aucun_rapport_si_controle_impossible(tmp_path, echec):
    web = CATALOGUE | {PDF: grille()}
    code, sortie = lancer(tmp_path, web | echec)
    assert code != 0 and not sortie.exists()
    assert lancer(tmp_path, web)[0] == 0


def test_un_document_lu_suffit(tmp_path):
    offres = [offre(), offre(id="2", name="Azur", offer_url=AUTRE)]
    code, sortie = lancer(tmp_path, CATALOGUE | {OFFRES: source(offres), PDF: grille()})
    assert code == 0 and "Azur" in sortie.read_text()


@pytest.mark.parametrize("statut", [200, 403])
def test_reponse_http_sans_relance(statut):
    appels = []

    class Serveur(BaseHTTPRequestHandler):
        def do_GET(self):
            appels.append(self.path)
            self.send_response(statut)
            self.send_header("Last-Modified", "Tue, 02 Jun 2026 00:00:00 GMT")
            self.end_headers()
            self.wfile.write(b"grille")

    with HTTPServer(("127.0.0.1", 0), Serveur) as serveur:
        fil = Thread(target=serveur.serve_forever, args=(0.01,), daemon=True)
        fil.start()
        try:
            reponse = cw.http_fetch(f"http://127.0.0.1:{serveur.server_port}/grille", timeout=2)
        finally:
            serveur.shutdown()
            fil.join()
    assert appels == ["/grille"] and reponse.status == statut
    if statut == 200:
        assert reponse.body == b"grille" and reponse.modified == DEPOT


def test_reponse_tronquee_vaut_panne():
    # Une coupure en route rend un corps partiel sans erreur : ce n'est pas un document illisible
    class Serveur(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(b"%PDF-1")

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Serveur) as serveur:
        fil = Thread(target=serveur.serve_forever, args=(0.01,), daemon=True)
        fil.start()
        try:
            reponse = cw.http_fetch(f"http://127.0.0.1:{serveur.server_port}/grille", timeout=2)
        finally:
            serveur.shutdown()
            fil.join()
    assert reponse == cw.Response(None)


def test_port_ferme():
    with HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as serveur:
        port = serveur.server_port
    assert cw.http_fetch(f"http://127.0.0.1:{port}/", timeout=1).status is None


def workflow():
    chemin = DOSSIER.parents[1] / ".github/workflows/catalogue-watch.yml"
    return yaml.safe_load(chemin.read_text())


def test_declencheurs_du_workflow():
    contenu = workflow()
    assert set(contenu.get("on", contenu.get(True))) == {"schedule", "workflow_dispatch"}


def test_permissions_du_workflow_et_des_taches():
    contenu = workflow()
    autorisees = {"contents": "read", "issues": "write"}
    assert contenu["jobs"]
    for niveau in [contenu, *contenu["jobs"].values()]:
        assert niveau["permissions"].items() <= autorisees.items()


def valeurs(noeud, cle):
    if isinstance(noeud, dict):
        for nom, valeur in noeud.items():
            if nom == cle:
                yield valeur
            yield from valeurs(valeur, cle)
    elif isinstance(noeud, list):
        for valeur in noeud:
            yield from valeurs(valeur, cle)


def test_actions_epinglees():
    actions = list(valeurs(workflow(), "uses"))
    assert actions
    for action in actions:
        assert re.fullmatch(r"[^@\s]+@[a-fA-F0-9]{40}", action)


def test_commandes_sans_interpolation():
    commandes = list(valeurs(workflow(), "run"))
    assert commandes
    for commande in commandes:
        assert "${{" not in commande


def test_ip_interne_refusee_avant_la_requete():
    appels = []

    class Serveur(BaseHTTPRequestHandler):
        def do_GET(self):
            appels.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Serveur) as serveur:
        Thread(target=serveur.serve_forever, args=(0.01,), daemon=True).start()
        url = f"http://localhost:{serveur.server_port}/grille"
        try:
            assert cw.public_fetch(url).status is None and not appels
            assert cw.http_fetch(url).status == 200 and appels == ["/grille"]
        finally:
            serveur.shutdown()
    assert cw.main.__defaults__[0] is cw.public_fetch


def publier(tmp_path, *args, numero="", echec="", sortie="issue"):
    """Lance publish.sh avec un faux `gh` ; rend le code et les commandes reçues"""
    journal = tmp_path / "gh.log"
    journal.unlink(missing_ok=True)
    faux = tmp_path / "gh"
    faux.write_text(
        f'#!/bin/bash\necho "$1 $2" >> "{journal}"\n[ "$2" = "{echec}" ] && exit 1\n'
        f'case "$2" in list) echo "{numero}";; view) echo corps;; esac\nexit 0\n'
    )
    faux.chmod(0o755)
    env = {"PATH": f"{tmp_path}:/usr/bin:/bin", "CATALOGUE_WATCH_OUTPUT": sortie}
    env["GITHUB_STEP_SUMMARY"] = str(tmp_path / "resume.md")
    fini = subprocess.run([DOSSIER / "publish.sh", *args], env=env, capture_output=True, text=True)
    return fini.returncode, journal.read_text().splitlines() if journal.exists() else []


def rapport(tmp_path):
    fichier = tmp_path / "rapport.md"
    fichier.write_text("LISTE\n")
    return str(fichier)


@pytest.mark.parametrize(
    "numero,change,attendu",
    [
        ("", "true", ["issue list", "label create", "issue create"]),
        ("", "false", ["issue list"]),
        ("7", "true", ["issue list", "issue comment", "issue edit"]),
        ("7", "false", ["issue list", "issue edit"]),
    ],
)
def test_une_seule_issue_et_commentaire_si_changement(tmp_path, numero, change, attendu):
    assert publier(tmp_path, "send", rapport(tmp_path), change, numero=numero) == (0, attendu)
    assert (tmp_path / "resume.md").read_text() == "LISTE\n"


def test_commentaire_en_echec_garde_l_ancien_rapport(tmp_path):
    code, appels = publier(tmp_path, "send", rapport(tmp_path), "true", numero="7", echec="comment")
    assert code != 0 and appels == ["issue list", "issue comment"]


def test_rapport_precedent(tmp_path):
    fichier = tmp_path / "precedent.md"
    assert publier(tmp_path, "previous", str(fichier)) == (0, ["issue list"]) and not fichier.exists()
    assert publier(tmp_path, "previous", str(fichier), numero="7")[0] == 0 and fichier.read_text() == "corps\n"


def test_sortie_non_choisie_rapport_dans_le_resume_seulement(tmp_path):
    assert publier(tmp_path, "previous", str(tmp_path / "p.md"), sortie="") == (0, [])
    assert publier(tmp_path, "send", rapport(tmp_path), "true", sortie="") == (0, [])
    assert (tmp_path / "resume.md").read_text().startswith("LISTE\n")


def test_sortie_inconnue_refusee_avant_toute_lecture(tmp_path):
    assert publier(tmp_path, "previous", str(tmp_path / "p.md"), sortie="slack") == (1, [])


def test_table_des_pages():
    config = json.loads((DOSSIER / "pages.json").read_text(encoding="utf-8"))
    exclus = tuple(entree["prefix"] for entree in config["never_contact"])
    # Les documents de ces mêmes fournisseurs se lisent : ils ne doivent pas être exclus avec leurs pages
    assert not "https://particuliers.engie.fr/content/dam/pdf/a.pdf".startswith(exclus)
    assert not "https://cdn-wp.ecodigo.fr/uploads/a.pdf".startswith(exclus)
    # Octopus : pages de vente à ouvrir à la main, jamais par l'outil
    octopus = [page["url"] for page in config["offer_pages"] if page["provider"] == "Octopus"]
    assert len(octopus) == 5 and all(url.startswith(exclus) for url in octopus)
    total = [page for page in config["offer_pages"] if page["provider"] == "TotalEnergies"]
    racine = "https://www.totalenergies.fr/fileadmin/Digital/"
    grilles = ("Documents-contractuels/GT/X_PART_1.pdf", "Groupe/PDF/x/Tarifs_TotalEnergies/fr/grille-x.pdf")
    assert len(total) == 5
    for page in total:
        assert all(re.search(page["links"], racine + chemin) for chemin in grilles)
        assert not re.search(page["links"], racine + "Documents-contractuels/CGV/Conditions.pdf")
    for page in config["grid_pages"]:
        assert re.search(page["links"], "https://ohm-energie.com/grilles/elec/2026/12/ELEC-X.pdf")
        assert not re.search(page["links"], "https://ohm-energie.com/grilles/gaz/2026/12/GAZ-X.pdf")
