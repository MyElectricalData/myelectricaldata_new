"""Formulaires d'issue GitHub (MED-251) : `.github/ISSUE_TEMPLATE/`.

GitHub ignore silencieusement un formulaire invalide (il retombe sur une issue vide) : on le
vérifie ici. Les noms de fichiers sont ceux que le popup du front vise par `?template=…`
(`apps/web/src/utils/githubIssue.ts`, vérifié côté vitest).
"""

from pathlib import Path

import pytest
import yaml

RACINE = Path(__file__).resolve().parents[4]
DOSSIER = RACINE / ".github" / "ISSUE_TEMPLATE"

pytestmark = pytest.mark.skipif(not (RACINE / ".github").is_dir(), reason="dépôt sans .github (image)")

FORMULAIRES = {
    "bug_client.yml": ["bug"],
    "bug_passerelle.yml": ["bug"],
    "evolution.yml": ["enhancement"],
    "question.yml": ["question"],
}
TYPES_VALIDES = {"markdown", "textarea", "input", "dropdown", "checkboxes"}


def charge(nom: str):
    chemin = DOSSIER / nom
    assert chemin.is_file(), f"{chemin} manquant"
    return yaml.safe_load(chemin.read_text(encoding="utf-8"))


@pytest.mark.parametrize("nom, labels", FORMULAIRES.items())
class TestFormulaire:
    def test_en_tetes(self, nom, labels):
        f = charge(nom)
        assert isinstance(f["name"], str) and f["name"].strip()
        assert isinstance(f["description"], str) and f["description"].strip()
        assert f["labels"] == labels
        assert isinstance(f.get("title", ""), str)

    def test_corps_valide(self, nom, labels):
        corps = charge(nom)["body"]
        assert corps, "un formulaire sans champ est ignoré par GitHub"
        ids = []
        for element in corps:
            assert element["type"] in TYPES_VALIDES
            if element["type"] == "markdown":
                assert element["attributes"]["value"].strip()
            else:
                assert element["attributes"]["label"].strip()
            if "id" in element:
                ids.append(element["id"])
        assert len(ids) == len(set(ids)), "ids de champs dupliqués"
        # un formulaire où rien n'est obligatoire produit des issues vides
        assert any(e.get("validations", {}).get("required") for e in corps if e["type"] != "markdown")

    def test_avertit_qu_une_issue_est_publique(self, nom, labels):
        textes = " ".join(e["attributes"]["value"] for e in charge(nom)["body"] if e["type"] == "markdown").lower()
        assert "public" in textes


@pytest.mark.parametrize("nom", ["bug_client.yml", "bug_passerelle.yml"])
def test_les_bugs_demandent_le_debug_report_facultatif(nom):
    champs = {e.get("id"): e for e in charge(nom)["body"]}
    rapport = champs["debug_report"]
    assert rapport["type"] == "textarea"
    assert rapport["attributes"]["render"] == "text"  # bloc de code : le texte du rapport reste intact
    assert not rapport.get("validations", {}).get("required")  # la passerelle n'a pas de rapport à coller


def test_bug_client_explique_ou_trouver_le_rapport():
    description = next(e for e in charge("bug_client.yml")["body"] if e.get("id") == "debug_report")["attributes"]
    assert "rapport" in (description.get("description", "") + description["label"]).lower()


def test_pas_de_formulaire_inattendu():
    presents = {p.name for p in DOSSIER.glob("*.y*ml")}
    assert presents == {*FORMULAIRES, "config.yml"}


class TestConfig:
    def test_issues_vides_coupees_et_liens_de_contact(self):
        config = charge("config.yml")
        assert config["blank_issues_enabled"] is False
        urls = [lien["url"] for lien in config["contact_links"]]
        assert "https://discord.com/channels/517999856116039698/1051541847090147449" in urls
        assert "https://discord.com/channels/517999856116039698/1575497868943302787" in urls
        assert any("/faq" in u for u in urls)

    def test_chaque_lien_a_un_nom_et_une_description(self):
        for lien in charge("config.yml")["contact_links"]:
            assert lien["name"].strip() and lien["about"].strip()
            assert lien["url"].startswith("https://")
