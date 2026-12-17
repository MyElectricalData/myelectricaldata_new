"""Rapport de debug (MED-251) : le masquage des secrets, AVANT que le texte sorte du client.

Une issue GitHub est publique : tout ce qui passe par `mask_secrets` doit être illisible, sans
abîmer le reste de la ligne (le diagnostic en dépend). Lignes calquées sur celles du client
(format `date - NIVEAU - module - message`).
"""

import pytest

from src.services.debug_report import mask_pdl, mask_secrets

PDL = "01220001239129"
PDL_MASQUE = "0122…9129"


def sans(texte: str, *secrets: str) -> None:
    for secret in secrets:
        assert secret not in texte, f"{secret!r} fuit dans {texte!r}"


class TestPdl:
    def test_garde_quatre_premiers_et_quatre_derniers_chiffres(self):
        assert mask_pdl(PDL) == PDL_MASQUE

    def test_dans_une_ligne_de_log(self):
        sortie = mask_secrets(f"2026-12-16 09:12:03 - INFO - src.services.sync - Sync PDL {PDL} terminée")
        assert sortie == f"2026-12-16 09:12:03 - INFO - src.services.sync - Sync PDL {PDL_MASQUE} terminée"

    def test_dans_une_url_et_un_champ_cle_valeur(self):
        sortie = mask_secrets(f"GET /api/enedis/consumption/daily/{PDL}?start=2026-01-01 usage_point_id={PDL}")
        sans(sortie, PDL)
        assert sortie.count(PDL_MASQUE) == 2
        assert "start=2026-01-01" in sortie

    def test_ne_touche_pas_les_autres_nombres(self):
        ligne = "epoch=1765872723412 total=123456789012345 jours=365 version=2.11.0 date=2026-12-16"
        assert mask_secrets(ligne) == ligne


@pytest.mark.parametrize(
    "ligne, secret",
    [
        ("[MED] auth client_secret=3f9c1a7be84d4c52a0d1e6b7c9f02a11 envoyé", "3f9c1a7be84d4c52a0d1e6b7c9f02a11"),
        ('payload {"client_secret": "3f9c1a7be84d4c52a0d1e6b7c9f02a11", "grant_type": "client_credentials"}', "3f9c1a7be84d4c52a0d1e6b7c9f02a11"),
        ("MED_CLIENT_SECRET=3f9c1a7be84d4c52a0d1e6b7c9f02a11", "3f9c1a7be84d4c52a0d1e6b7c9f02a11"),
        ("SECRET_KEY=Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MA==", "Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MA=="),
        ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl"),
        ("headers={'authorization': 'bearer abcDEF123-_.xyz'}", "abcDEF123-_.xyz"),
        ("MQTT connexion mqtt_password=hunter2-ZZ échouée", "hunter2-ZZ"),
        ('config {"mqtt_password": "hunter2-ZZ", "mqtt_username": "ha"}', "hunter2-ZZ"),
        ('influx {"password": "p@ss w0rd Z9", "database": "med"}', "p@ss w0rd Z9"),
        ("ha_token=eyJ0eXAiOiJKV1QifQ.LONG.TOKEN", "eyJ0eXAiOiJKV1QifQ.LONG.TOKEN"),
        ("influx token: s3cr3t-influx-TOKEN==", "s3cr3t-influx-TOKEN=="),
        ("api_key=sk-live-0123456789abcdef", "sk-live-0123456789abcdef"),
        ("GET /export?access_token=tok-ZZ-99&format=json", "tok-ZZ-99"),
        ("cookie: access_token=tok-ZZ-99; Path=/", "tok-ZZ-99"),
    ],
)
def test_valeur_du_secret_disparait(ligne, secret):
    sans(mask_secrets(ligne), secret)


@pytest.mark.parametrize(
    "ligne, secret, reste",
    [
        ("Connexion à mqtt://ha:pa55-Z@broker.local:1883/topic échouée", "pa55-Z", "broker.local:1883/topic"),
        ("POST https://admin:s3cret-Z@influx.local:8086/write?db=med", "s3cret-Z", "influx.local:8086/write?db=med"),
        ("redis://:valkey-pass-Z@valkey:6379/0", "valkey-pass-Z", "valkey:6379/0"),
    ],
)
def test_url_a_identifiants(ligne, secret, reste):
    sortie = mask_secrets(ligne)
    sans(sortie, secret)
    # le diagnostic garde le schéma, l'hôte, le port et le chemin
    assert reste in sortie


def test_garde_le_nom_du_champ_et_le_reste_de_la_ligne():
    sortie = mask_secrets("[MED] client_secret=3f9c1a7be84d4c52a0d1e6b7c9f02a11 envoyé à /oauth2/token")
    assert "client_secret" in sortie
    assert sortie.startswith("[MED] ")
    assert sortie.endswith(" envoyé à /oauth2/token")


def test_ligne_sans_secret_inchangee():
    ligne = "2026-12-16 09:12:03 - WARNING - src.adapters.myelectricaldata - [MED] Quota atteint (HTTP 429) : retry dans 3600 s"
    assert mask_secrets(ligne) == ligne


def test_le_mot_mot_de_passe_dans_une_phrase_reste_lisible():
    ligne = "Mot de passe MQTT absent de la configuration, export ignoré"
    assert mask_secrets(ligne) == ligne


def test_idempotent():
    brut = f"client_secret=abc123XYZ Bearer eyJ.a.b mqtt://u:p4ss@h:1/x PDL {PDL}"
    une_fois = mask_secrets(brut)
    assert mask_secrets(une_fois) == une_fois


def test_texte_multiligne_trace_python_comprise():
    brut = (
        f"2026-12-16 09:12:03 - ERROR - src.services.sync - Échec PDL {PDL}\n"
        "Traceback (most recent call last):\n"
        '  File "/app/src/adapters/myelectricaldata.py", line 240, in _make_request\n'
        "httpx.HTTPStatusError: 401 for url https://api.test/oauth2/token?client_secret=leak-ZZ-1\n"
    )
    sortie = mask_secrets(brut)
    sans(sortie, PDL, "leak-ZZ-1")
    assert sortie.count("\n") == brut.count("\n")
    assert "Traceback (most recent call last):" in sortie


def test_chaine_vide():
    assert mask_secrets("") == ""


# --- Revue de sécurité : cas limites du masquage -----------------------------------------------


def test_url_dont_le_mot_de_passe_contient_arobase_ou_barre():
    sortie = mask_secrets("mqtt://ha:p@ss/w0rd-ZZ@broker.local:1883/topic échouée")
    sans(sortie, "p@ss", "w0rd-ZZ", "ss/w0rd")
    assert "broker.local:1883/topic" in sortie


def test_valeur_connue_retiree_meme_sans_motif():
    sortie = mask_secrets("échec de connexion avec hunter2-ZZ sur la base", extra_secrets=["hunter2-ZZ"])
    sans(sortie, "hunter2-ZZ")
    assert "échec de connexion avec" in sortie


def test_known_secrets_reprend_base_config_et_exports():
    from types import SimpleNamespace

    from src.services.debug_report import known_secrets

    exports = [
        SimpleNamespace(config={"mqtt_password": "mqtt-pw-ZZ", "ha_token": "tok-ZZ", "broker": "h", "url": "http://u:urlpw-ZZ@vm:8428"}),
        SimpleNamespace(config=None),
    ]
    trouves = known_secrets("postgresql+asyncpg://med:dbpw-ZZ@db:5432/med", "cs-ZZ-1", "", configs=exports)
    for attendu in ("dbpw-ZZ", "cs-ZZ-1", "mqtt-pw-ZZ", "tok-ZZ", "urlpw-ZZ"):
        assert attendu in trouves
    assert "h" not in trouves


def test_url_dont_le_mot_de_passe_contient_point_d_interrogation_ou_diese():
    sortie = mask_secrets("mqtt://ha:pa#ss?w0rd-ZZ@broker.local:1883/topic échouée")
    sans(sortie, "pa#ss", "w0rd-ZZ", "ss?w0rd")
    assert "broker.local:1883/topic" in sortie


def test_valeur_connue_qui_recoupe_un_pdl_masque_tout_le_pdl():
    # « 0122 » est un secret connu : le PDL qui le contient ne doit rester lisible nulle part (même partiellement)
    sortie = mask_secrets(f"Sync PDL {PDL} terminée", extra_secrets=["0122"])
    sans(sortie, PDL, "01220001239129", "0001239129")
    assert "terminée" in sortie


def test_valeur_connue_avec_virgule_masquee_en_entier():
    # le motif « password=… » s'arrêterait à la virgule : la valeur connue doit couvrir le reste
    sortie = mask_secrets("mqtt_password=p,ass-ZZ échec", extra_secrets=["p,ass-ZZ"])
    sans(sortie, "p,ass-ZZ", "ass-ZZ")
    assert sortie.startswith("mqtt_password=")
    assert sortie.endswith(" échec")


def test_valeurs_connues_et_motifs_idempotents():
    brut = f"mqtt://u:pw@h/x PDL {PDL} mqtt_password=p,ass-ZZ Bearer abc.def"
    une_fois = mask_secrets(brut, extra_secrets=["p,ass-ZZ", "0122"])
    assert mask_secrets(une_fois, extra_secrets=["p,ass-ZZ", "0122"]) == une_fois


@pytest.mark.parametrize(
    "brut, secret, reste",
    [
        ('{"password": "pa\'ss-ZZ"}', "pa'ss-ZZ", '{"password": "***"}'),
        ("password=\"it's-ZZ secret\" échec", "it's-ZZ", 'password="***" échec'),
        ("{'password': \"it's-ZZ\", 'ok': 1}", "it's-ZZ", "{'password': \"***\", 'ok': 1}"),
        ("db_password=pa'ss-ZZ échec", "ss-ZZ", "db_password=*** échec"),
        ('{"token": "a\\"b-ZZ", "ok": 1}', "b-ZZ", '{"token": "***", "ok": 1}'),
        ("secret='a\"b-ZZ' fin", 'a"b-ZZ', "secret='***' fin"),
    ],
)
def test_valeur_avec_l_autre_sorte_de_guillemet_ou_un_guillemet_echappe(brut, secret, reste):
    # Revue MED-251 : « [^"']* » laissait en clair tout mot de passe contenant l'AUTRE sorte de guillemet
    sortie = mask_secrets(brut)
    sans(sortie, secret)
    assert sortie == reste


def test_guillemet_jamais_refermé_masque_le_reste_de_la_ligne():
    sortie = mask_secrets('connexion password="abc-ZZ def-ZZ')
    sans(sortie, "abc-ZZ", "def-ZZ")
    assert sortie.startswith("connexion password=")
