"""MED-131 étapes 1, 4 et 6 : compteur horaire Enedis commun, budget des courbes de charge, mesure durable.

Enedis plafonne chaque API à 5 appels/s ET 1000 appels/h (doc Data Connect 2026) ; toutes les mesures de la
passerelle (conso, courbe, puissance max, production) passent par la SEULE API `mesure_synchrone_auto/v2`.
Aujourd'hui seul le 5/s est connu du code : à l'heure pleine suivante au quota, des centaines d'appels
partent en 429 (mesuré le 2026-12-02 : 2593 appels sur l'heure 08, blocage dès ~1000, reprise à 09:00 pile).

Contrat posé par ces tests (à respecter à l'implémentation) :

- `settings.ENEDIS_HOURLY_LIMIT` (défaut 1000, 0 = pas de plafond), `settings.ENEDIS_LOAD_CURVE_HOURLY_SHARE`
  (défaut 0.3 : part du plafond réservée aux courbes de charge), `settings.ENEDIS_429_PAUSE_SECONDS` (défaut 60).
- Nouveau module `src/services/enedis_quota.py` : `EnedisRateLimited` (exception, `.retry_at` aware UTC,
  `.status == 429`, `.reason`), `now()` (horloge UTC, remplaçable), `snapshot()` (compteurs de l'heure
  courante par API : "200", "429", "short_circuit"), `reset()` (vide la mémoire locale).
- `EnedisAdapter._make_request` consulte le compteur AVANT chaque appel `/mesure_synchrone_auto/` (les appels
  OAuth ne comptent pas), lève `EnedisRateLimited` sans appeler Enedis au plafond, et compte chaque réponse.
- Compteur dans Valkey (`cache_service.redis_client`, commandes `incr`, `expire`, `get`, `set` seulement),
  repli en mémoire si Valkey est absent OU en panne (une panne Valkey ne doit jamais couper le service).
- Un 429 d'Enedis reste levé tel quel à l'appelant (MED-115 : `enedis_refusal_status`), et arme en plus une
  pause : jusqu'à l'heure de reprise annoncée par Enedis (en-tête Retry-After, ou « Call threshold allowed on
  HH:MM:SS » dans le corps, heure de Paris), sinon `ENEDIS_429_PAUSE_SECONDS`.
- Le premier 429 de l'heure journalise son corps et ses en-têtes (`[ENEDIS 429]`) ; au changement d'heure,
  la synthèse de l'heure écoulée est journalisée (`[ENEDIS STATS]`) : les logs de prod tournent en moins de 2 h 30.

HYPOTHÈSE à confirmer par la mesure de l'étape 1 : le format exact du corps des 429 Q3 (5/s) et Q4 (1000/h)
d'Enedis n'est pas connu ; ces tests supposent « Call threshold allowed on HH:MM:SS » (relevé de la prod).

Commande : `uv run --frozen python -m pytest tests/unit/test_med131_quota_horaire.py`
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from src.adapters.enedis import EnedisAdapter, RateLimiter
from src.config import settings
from src.services.cache import cache_service

BASE = "https://gw.ext.prod.api.enedis.fr"
QUOTIDIEN = f"{BASE}/mesure_synchrone_auto/v2/consommation_quotidienne"
COURBE_CONSO = f"{BASE}/mesure_synchrone_auto/v2/courbe_de_charge_consommation"
COURBE_PROD = f"{BASE}/mesure_synchrone_auto/v2/courbe_de_charge_production"
TOKEN = f"{BASE}/oauth2/v3/token"
T0 = datetime(2026, 12, 2, 10, 15, 0, tzinfo=UTC)  # 11:15 à Paris


class Horloge:
    def __init__(self, instant: datetime) -> None:
        self.instant = instant

    def __call__(self) -> datetime:
        return self.instant

    def avance(self, **delta: float) -> None:
        self.instant += timedelta(**delta)


class FauxValkey:
    """Valkey minimal : le code ne doit utiliser que ces commandes (incr, decr, decrby, expire, get, set, eval,
    et lpush/ltrim pour la synthèse horaire durable de MED-217)."""

    def __init__(self) -> None:
        self.valeurs: dict[str, Any] = {}
        self.listes: dict[str, list[str]] = {}
        self.ttls: dict[str, int] = {}
        self.en_panne = False

    def _controle(self) -> None:
        if self.en_panne:
            raise ConnectionError("Valkey injoignable")

    async def eval(self, *_: Any) -> int:
        """Seau d'admission (MED-174) : toujours admis tout de suite, le 5/s n'est pas l'objet de ces tests."""
        self._controle()
        return 0

    async def incr(self, cle: str) -> int:
        self._controle()
        self.valeurs[cle] = int(self.valeurs.get(cle, 0)) + 1
        return int(self.valeurs[cle])

    async def decr(self, cle: str) -> int:
        """Compensation d'un refus après comptage (MED-190)."""
        self._controle()
        self.valeurs[cle] = int(self.valeurs.get(cle, 0)) - 1
        return int(self.valeurs[cle])

    async def decrby(self, cle: str, quantite: int) -> int:
        """Compensations rejouées après une panne de Valkey (revue MED-190)."""
        self._controle()
        self.valeurs[cle] = int(self.valeurs.get(cle, 0)) - quantite
        return int(self.valeurs[cle])

    async def expire(self, cle: str, secondes: int) -> bool:
        self._controle()
        self.ttls[cle] = secondes
        return True

    async def get(self, cle: str) -> str | None:
        self._controle()
        valeur = self.valeurs.get(cle)
        return None if valeur is None else str(valeur)

    async def set(self, cle: str, valeur: Any, ex: int | None = None, **_: Any) -> bool:
        self._controle()
        self.valeurs[cle] = valeur
        if ex is not None:
            self.ttls[cle] = ex
        return True

    async def lpush(self, cle: str, *valeurs: str) -> int:
        """Synthèse horaire durable (MED-217)."""
        self._controle()
        liste = self.listes.setdefault(cle, [])
        for valeur in valeurs:
            liste.insert(0, valeur)
        return len(liste)

    async def ltrim(self, cle: str, debut: int, fin: int) -> bool:
        self._controle()
        liste = self.listes.get(cle, [])
        self.listes[cle] = liste[debut : (fin + 1 if fin >= 0 else len(liste) + fin + 1)]
        return True


class FauxHttp:
    """Client httpx : chaque requête est tracée, la réponse vient de `reponses` (défaut : 200)."""

    def __init__(self) -> None:
        self.urls: list[str] = []
        self.reponses: list[httpx.Response] = []

    async def request(self, method: str, url: str, **_: Any) -> httpx.Response:
        self.urls.append(url)
        requete = httpx.Request(method, url)
        if self.reponses:
            reponse = self.reponses.pop(0)
            reponse.request = requete
            return reponse
        return httpx.Response(200, json={"meta": {}, "grandeur": []}, request=requete)


@pytest.fixture
def horloge(monkeypatch: pytest.MonkeyPatch) -> Horloge:
    from src.services import enedis_quota

    h = Horloge(T0)
    monkeypatch.setattr(enedis_quota, "now", h)
    enedis_quota.reset()
    yield h
    enedis_quota.reset()


@pytest.fixture(params=["valkey", "memoire"])
def stockage(request: pytest.FixtureRequest, monkeypatch: pytest.FixtureRequest) -> FauxValkey | None:
    faux = FauxValkey() if request.param == "valkey" else None
    monkeypatch.setattr(cache_service, "redis_client", faux)
    return faux


@pytest.fixture
def http() -> FauxHttp:
    return FauxHttp()


def fabrique(http: FauxHttp) -> EnedisAdapter:
    adapter = EnedisAdapter()
    adapter.rate_limiter = RateLimiter(max_calls=100_000)  # le 5/s n'est pas l'objet de ces tests
    adapter._client = http  # type: ignore[assignment]
    return adapter


@pytest.fixture
def adapter(http: FauxHttp, horloge: Horloge, stockage: FauxValkey | None) -> EnedisAdapter:
    return fabrique(http)


def regler(monkeypatch: pytest.MonkeyPatch, limite: int, part: float = 0.3, pause: int = 60) -> None:
    monkeypatch.setattr(settings, "ENEDIS_HOURLY_LIMIT", limite)
    monkeypatch.setattr(settings, "ENEDIS_LOAD_CURVE_HOURLY_SHARE", part)
    monkeypatch.setattr(settings, "ENEDIS_429_PAUSE_SECONDS", pause)


# Plage ancienne : seul l'historique est soumis au budget des courbes depuis MED-190
HISTORIQUE = {"pointId": "99999999999991", "dateDebut": "2025-01-01", "dateFin": "2025-01-08"}


async def appel(adapter: EnedisAdapter, url: str = QUOTIDIEN, params: dict[str, str] | None = None) -> Any:
    return await adapter._make_request("GET", url, headers={}, params=params or {"pointId": "99999999999991"})


def test_valeurs_par_defaut_des_limites() -> None:
    assert settings.ENEDIS_HOURLY_LIMIT == 1000
    assert settings.ENEDIS_LOAD_CURVE_HOURLY_SHARE == 0.3
    assert settings.ENEDIS_429_PAUSE_SECONDS == 60
    assert settings.ENEDIS_RATE_LIMIT == 5


# --- étape 4 : plafond horaire commun --------------------------------------------------------


async def test_au_plafond_horaire_plus_aucun_appel_ne_part(adapter, http, horloge, monkeypatch):
    from src.services.enedis_quota import EnedisRateLimited

    regler(monkeypatch, 5)
    for _ in range(5):
        await appel(adapter)

    for _ in range(3):
        with pytest.raises(EnedisRateLimited) as refus:
            await appel(adapter)

    assert len(http.urls) == 5, "les appels au-delà du plafond ne doivent pas atteindre Enedis"
    assert refus.value.status == 429
    assert refus.value.retry_at == datetime(2026, 12, 2, 11, 0, 0, tzinfo=UTC), "reprise à l'heure pleine suivante"


async def test_nouvelle_heure_nouveau_compteur(adapter, http, horloge, monkeypatch):
    from src.services.enedis_quota import EnedisRateLimited

    regler(monkeypatch, 2)
    await appel(adapter)
    await appel(adapter)
    with pytest.raises(EnedisRateLimited):
        await appel(adapter)

    horloge.avance(minutes=46)  # 11:01 UTC
    await appel(adapter)

    assert len(http.urls) == 3


async def test_compteur_commun_a_tous_les_adaptateurs(http, horloge, monkeypatch):
    """Plusieurs adaptateurs (workers, requêtes) partagent le même compteur Valkey."""
    from src.services.enedis_quota import EnedisRateLimited

    valkey = FauxValkey()
    monkeypatch.setattr(cache_service, "redis_client", valkey)
    regler(monkeypatch, 4)
    premier, second = fabrique(http), fabrique(http)

    await appel(premier)
    await appel(second)
    await appel(premier)
    await appel(second)

    with pytest.raises(EnedisRateLimited):
        await appel(premier)
    assert len(http.urls) == 4


async def test_le_compteur_et_la_pause_vivent_dans_valkey(http, horloge, monkeypatch):
    """Garde : avec Valkey joignable, rien ne doit retomber en silence sur la mémoire locale."""
    from src.services import enedis_quota

    valkey = FauxValkey()
    monkeypatch.setattr(cache_service, "redis_client", valkey)
    regler(monkeypatch, 1000, pause=60)
    adapter = fabrique(http)
    await appel(adapter)
    http.reponses.append(reponse_429())
    with pytest.raises(httpx.HTTPStatusError):
        await appel(adapter)

    assert valkey.valeurs["enedis:quota:2026120210:mesure_synchrone_auto"] == 2
    assert int(valkey.valeurs["enedis:quota:pause:mesure_synchrone_auto"]) == int((T0 + timedelta(seconds=60)).timestamp())
    assert enedis_quota._counts == {} and enedis_quota._pauses == {}


async def test_les_appels_oauth_ne_comptent_pas(adapter, http, horloge, monkeypatch):
    from src.services.enedis_quota import EnedisRateLimited

    regler(monkeypatch, 2)
    await appel(adapter)
    await appel(adapter)

    await adapter._make_request("POST", TOKEN, headers={}, data={"grant_type": "client_credentials"})

    assert http.urls[-1] == TOKEN
    with pytest.raises(EnedisRateLimited):
        await appel(adapter)


async def test_plafond_zero_desactive_le_compteur(adapter, http, horloge, monkeypatch):
    regler(monkeypatch, 0)

    for _ in range(30):
        await appel(adapter)

    assert len(http.urls) == 30


async def test_panne_valkey_ne_coupe_pas_le_service(http, horloge, monkeypatch):
    """Valkey en panne : repli sur le compteur local, jamais d'exception vers l'appelant."""
    from src.services.enedis_quota import EnedisRateLimited

    valkey = FauxValkey()
    valkey.en_panne = True
    monkeypatch.setattr(cache_service, "redis_client", valkey)
    regler(monkeypatch, 3)
    adapter = fabrique(http)

    for _ in range(3):
        await appel(adapter)
    with pytest.raises(EnedisRateLimited):
        await appel(adapter)

    assert len(http.urls) == 3


# --- étape 4 : un 429 imprévu d'Enedis -----------------------------------------------------


def reponse_429(texte: str = "Too Many Requests", **en_tetes: str) -> httpx.Response:
    return httpx.Response(429, text=texte, headers=en_tetes)


async def test_429_enedis_leve_l_erreur_http_puis_arme_une_pause_courte(adapter, http, horloge, monkeypatch):
    from src.services.enedis_quota import EnedisRateLimited

    regler(monkeypatch, 1000, pause=60)
    http.reponses.append(reponse_429())

    with pytest.raises(httpx.HTTPStatusError) as premier:
        await appel(adapter)
    assert premier.value.response.status_code == 429

    horloge.avance(seconds=30)
    with pytest.raises(EnedisRateLimited) as pause:
        await appel(adapter)
    assert pause.value.retry_at == T0 + timedelta(seconds=60)
    assert len(http.urls) == 1, "pendant la pause, Enedis n'est plus appelé"

    horloge.avance(seconds=31)
    await appel(adapter)
    assert len(http.urls) == 2, "la pause courte ne bloque pas l'heure entière"


async def test_429_avec_retry_after_bloque_jusqu_a_cette_echeance(adapter, http, horloge, monkeypatch):
    from src.services.enedis_quota import EnedisRateLimited

    regler(monkeypatch, 1000, pause=60)
    http.reponses.append(reponse_429(**{"Retry-After": "900"}))
    with pytest.raises(httpx.HTTPStatusError):
        await appel(adapter)

    horloge.avance(minutes=10)
    with pytest.raises(EnedisRateLimited) as refus:
        await appel(adapter)
    assert refus.value.retry_at == T0 + timedelta(seconds=900)

    horloge.avance(minutes=6)
    await appel(adapter)


async def test_429_avec_heure_de_reprise_dans_le_corps_bloque_jusqu_a_cette_heure(
    adapter, http, horloge, monkeypatch
):
    """HYPOTHÈSE (étape 1) : « Call threshold allowed on HH:MM:SS », heure de Paris = 11:00 UTC en décembre."""
    from src.services.enedis_quota import EnedisRateLimited

    regler(monkeypatch, 1000, pause=60)
    http.reponses.append(reponse_429("Quota exceeded. Call threshold allowed on 12:00:00"))
    with pytest.raises(httpx.HTTPStatusError):
        await appel(adapter)

    horloge.avance(minutes=30)  # 10:45 UTC, bien après la pause courte
    with pytest.raises(EnedisRateLimited) as refus:
        await appel(adapter)
    assert refus.value.retry_at == datetime(2026, 12, 2, 11, 0, 0, tzinfo=UTC)
    assert len(http.urls) == 1

    horloge.avance(minutes=15, seconds=1)  # 11:00:01 UTC
    await appel(adapter)
    assert len(http.urls) == 2


# --- étape 6 : budget des courbes de charge ---------------------------------------------------


async def test_budget_courbes_de_charge_laisse_le_reste_du_plafond(adapter, http, horloge, monkeypatch):
    """10 appels/h dont 30 % pour les courbes : 3 courbes (conso + prod), puis 7 autres appels."""
    from src.services.enedis_quota import EnedisRateLimited

    regler(monkeypatch, 10, part=0.3)
    await appel(adapter, COURBE_CONSO, HISTORIQUE)
    await appel(adapter, COURBE_PROD, HISTORIQUE)
    await appel(adapter, COURBE_CONSO, HISTORIQUE)

    with pytest.raises(EnedisRateLimited) as budget:
        await appel(adapter, COURBE_PROD, HISTORIQUE)
    assert budget.value.retry_at == datetime(2026, 12, 2, 11, 0, 0, tzinfo=UTC)
    assert len(http.urls) == 3

    for _ in range(7):
        await appel(adapter, QUOTIDIEN)
    with pytest.raises(EnedisRateLimited):
        await appel(adapter, QUOTIDIEN)
    assert len(http.urls) == 10


async def test_un_appel_refuse_localement_ne_consomme_pas_le_budget(adapter, http, horloge, monkeypatch):
    from src.services.enedis_quota import EnedisRateLimited

    regler(monkeypatch, 10, part=0.2)
    await appel(adapter, COURBE_CONSO, HISTORIQUE)
    await appel(adapter, COURBE_CONSO, HISTORIQUE)
    for _ in range(5):
        with pytest.raises(EnedisRateLimited):
            await appel(adapter, COURBE_CONSO, HISTORIQUE)

    for _ in range(8):
        await appel(adapter, QUOTIDIEN)  # 2 courbes + 8 = 10 : les refus n'ont rien consommé

    assert len(http.urls) == 10


# --- étape 1 : mesure durable -------------------------------------------------------------------


async def test_synthese_horaire_par_api(adapter, http, horloge, monkeypatch):
    from src.services import enedis_quota
    from src.services.enedis_quota import EnedisRateLimited

    regler(monkeypatch, 4, pause=60)
    await appel(adapter)
    await appel(adapter, COURBE_CONSO)
    http.reponses.append(reponse_429())
    with pytest.raises(httpx.HTTPStatusError):
        await appel(adapter)
    with pytest.raises(EnedisRateLimited):
        await appel(adapter)  # court-circuité par la pause

    instantane = await enedis_quota.snapshot()

    # admitted_recent (MED-190) : admissions locales, y compris l'appel auquel Enedis a répondu 429
    assert instantane["mesure_synchrone_auto"] == {"200": 2, "429": 1, "short_circuit": 1, "admitted_recent": 3}


async def test_synthese_de_l_heure_ecoulee_journalisee_au_changement_d_heure(
    adapter, http, horloge, monkeypatch, caplog
):
    regler(monkeypatch, 1000)
    await appel(adapter)
    await appel(adapter)
    caplog.clear()

    horloge.avance(minutes=50)  # 11:05 UTC : nouvelle heure
    with caplog.at_level(logging.INFO):
        await appel(adapter)

    lignes = [r.getMessage() for r in caplog.records if "[ENEDIS STATS]" in r.getMessage()]
    assert len(lignes) == 1, "une seule ligne de synthèse, pour l'heure écoulée"
    assert "mesure_synchrone_auto" in lignes[0]
    assert "10:00" in lignes[0], "la ligne nomme l'heure qu'elle résume"
    assert "200" in lignes[0]


async def test_premier_429_de_l_heure_journalise_corps_et_en_tetes(adapter, http, horloge, monkeypatch, caplog):
    regler(monkeypatch, 1000)
    http.reponses.append(reponse_429("corps-sonde-xyz", **{"X-Sonde-Entete": "valeur-abc"}))

    with caplog.at_level(logging.WARNING):
        with pytest.raises(httpx.HTTPStatusError):
            await appel(adapter, COURBE_CONSO)

    messages = [r.getMessage() for r in caplog.records if "[ENEDIS 429]" in r.getMessage()]
    assert messages, "le 429 doit être journalisé avec le tag [ENEDIS 429]"
    assert "corps-sonde-xyz" in messages[0]
    assert "valeur-abc" in messages[0]
    assert "courbe_de_charge_consommation" in messages[0]
