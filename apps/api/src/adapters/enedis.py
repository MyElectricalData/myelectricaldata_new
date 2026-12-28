import asyncio
import copy
import hashlib
import logging
import random
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from json import JSONDecodeError
from typing import Any, Optional, cast

import httpx

from ..config import settings
from ..services import enedis_admission, request_budget
from ..services.enedis_quota import EnedisRateLimited
from .enedis_format import (
    address_v5_to_2026,
    contract_v5_to_2026,
    customer_v5_to_2026,
    shift_points_to_interval_start,
    v5_to_2026,
)

logger = logging.getLogger(__name__)


def _coalesce_key(method: str, url: str, headers: Optional[dict[str, str]], params: Optional[dict[str, Any]]) -> str:
    """Empreinte d'un GET : même URL, mêmes paramètres et même jeton (jamais gardé en clair)."""
    authorization = (headers or {}).get("Authorization", "")
    raw = repr((method.upper(), url, sorted((params or {}).items()), authorization))
    return hashlib.sha256(raw.encode()).hexdigest()


class RateLimiter:
    """Rate limiter for Enedis API calls (5 req/sec par processus), file d'attente bornée (MED-176).

    Depuis MED-174, le 5/s de TOUTE la passerelle est aussi tenu par un créneau partagé dans Valkey
    (`enedis_admission`), pris par `EnedisAdapter._make_request` : plusieurs pods ne dépassent pas 5/s ensemble.

    Une rafale de clients faisait attendre des centaines d'appels dans la file FIFO du 5/s, jusqu'à 60 s par
    requête (504 de l'ingress). Avec `max_wait`, un appel dont l'attente estimée dépasse ce budget est refusé
    tout de suite (EnedisRateLimited, reason queue_full, retry_at étalé par une gigue) au lieu de dormir.
    `max_wait` à None ou 0 : file sans borne, comme avant.

    Deux temps, pour que le refus précède la réservation du quota horaire : `reserve()` (synchrone, prend une
    place ou refuse) puis `acquire(reserved=True)` (attend son tour). Une place réservée et non consommée se
    rend par `cancel()`. `acquire()` seul fait les deux.
    """

    # Intervalle minimal entre deux journaux de refus : une rafale en produit des milliers
    REFUSAL_LOG_INTERVAL = 60.0

    def __init__(
        self, max_calls: int = 5, time_frame: float = 1.0, max_wait: float | None = None, shared: bool = False
    ):
        # shared (MED-174) : le moment d'envoi vient du créneau partagé de enedis_admission (UNE seule horloge pour
        # tous les pods) ; ce limiteur ne fait plus que borner la file (attente estimée, budget, refus, gigue)
        self.shared = shared
        self.max_calls = max_calls
        self.time_frame = time_frame
        self.max_wait = max_wait
        self.calls: list[float] = []
        self._lock = asyncio.Lock()
        # Places réservées et pas encore servies (en attente du verrou ou de leur tour), lu hors verrou
        self.waiting = 0
        self.refused = 0
        self._refused_since_log = 0
        self._last_refusal_log = 0.0

    def estimated_wait(self, now: float | None = None) -> float:
        """Attente estimée d'un nouvel appel : la fenêtre se vide d'un bloc de max_calls par time_frame."""
        now = datetime.now(UTC).timestamp() if now is None else now
        in_window = sum(1 for call in self.calls if now - call < self.time_frame)
        return ((in_window + self.waiting) // self.max_calls) * self.time_frame

    def reserve(self, bounded: bool = True) -> None:
        """Prend une place dans la file, ou lève EnedisRateLimited(queue_full) si l'attente dépasse max_wait.

        Synchrone (aucun await) : la décision et l'inscription se font d'un seul geste, deux appels concurrents
        ne peuvent pas voir la même file. `bounded=False` prend sa place sans borne (geste humain unique, comme
        le callback OAuth, qui ne doit pas échouer pour une rafale de clients).
        """
        if bounded:
            now = datetime.now(UTC)
            wait = self.estimated_wait(now.timestamp())
            if self._over_budget(wait):
                self._log_refusal(now.timestamp(), wait)
                jitter = random.uniform(0, max(settings.ENEDIS_QUEUE_RETRY_JITTER, 0.0))
                raise EnedisRateLimited(now + timedelta(seconds=wait + jitter), reason="queue_full")
        self.waiting += 1

    def _over_budget(self, wait: float) -> bool:
        """Borne de la file (max_wait), puis budget de la requête HTTP entière (ENEDIS_REQUEST_BUDGET).

        Le budget compte le temps déjà passé par la requête (auth, attente d'une connexion PG), l'attente
        estimée et un bloc de time_frame, erreur maximale de l'estimation par blocs. Hors requête HTTP
        (planificateur, jobs), request_elapsed() vaut None : seule la borne de file s'applique.
        """
        if self.max_wait and wait > self.max_wait:
            return True
        budget = settings.ENEDIS_REQUEST_BUDGET
        elapsed = request_budget.request_elapsed()
        return bool(budget) and elapsed is not None and elapsed + wait + self.time_frame > budget

    def cancel(self) -> None:
        """Rend une place réservée qui ne sera pas consommée (refus du quota horaire, annulation)."""
        self.waiting = max(self.waiting - 1, 0)

    async def acquire(self, reserved: bool = False) -> None:
        """Wait if necessary to respect rate limit"""
        if not reserved:
            self.reserve()
        if self.shared:
            # Place gardée jusqu'à l'envoi : l'appelant la rend (cancel) une fois son créneau partagé servi
            return
        try:
            async with self._lock:
                now = datetime.now(UTC).timestamp()

                # Remove calls outside the time frame
                self.calls = [call for call in self.calls if now - call < self.time_frame]

                if len(self.calls) >= self.max_calls:
                    # Wait until the oldest call is outside the time frame
                    sleep_time = self.time_frame - (now - self.calls[0])
                    if sleep_time > 0:
                        await asyncio.sleep(sleep_time)
                        # Refresh calls list after sleeping
                        now = datetime.now(UTC).timestamp()
                        self.calls = [call for call in self.calls if now - call < self.time_frame]

                self.calls.append(now)
        finally:
            # Servie ou annulée (client parti, 499) : la place est rendue sur tous les chemins
            self.cancel()

    def _log_refusal(self, now: float, wait: float) -> None:
        self.refused += 1
        self._refused_since_log += 1
        if now - self._last_refusal_log >= self.REFUSAL_LOG_INTERVAL:
            logger.warning(
                f"[ENEDIS QUEUE] {self._refused_since_log} appel(s) refusé(s) (file pleine ou budget de requête "
                f"{settings.ENEDIS_REQUEST_BUDGET} s dépassé : attente estimée {wait:.1f} s, borne {self.max_wait} s, "
                f"{self.waiting} en attente)"
            )
            self._refused_since_log = 0
            self._last_refusal_log = now


# Données personnelles de situation_contrat_auto : servies par get_customer / get_contact
# uniquement, jamais recopiées dans le contrat (cache Redis, raw_data du client, admin)
IDENTITY_KEYS = ("customer", "contact_data", "person")
# États d'un service souscrit retenus au callback (défaut du Swagger subscribed_services)
ACTIVE_SERVICE_STATES = ("ACTIF", "DEMANDE")


def _without_identity(situations: Any) -> Any:
    if not isinstance(situations, list):
        return situations
    return [
        {k: v for k, v in s.items() if k not in IDENTITY_KEYS} if isinstance(s, dict) else s for s in situations
    ]



# Statuts HTTP de l'API 2026 qui ne justifient pas de repli sur la v5 en mode auto (MED-115)
_NO_FALLBACK_STATUSES = frozenset({401, 403, 404, 429})


class EnedisAdapter:
    """Adapter for Enedis API with rate limiting"""

    def __init__(self) -> None:
        self.base_url = settings.enedis_base_url
        self.client_id = settings.ENEDIS_CLIENT_ID
        self.client_secret = settings.ENEDIS_CLIENT_SECRET
        self.rate_limiter = RateLimiter(
            max_calls=settings.ENEDIS_RATE_LIMIT,
            time_frame=settings.ENEDIS_RATE_WINDOW,
            max_wait=settings.ENEDIS_QUEUE_MAX_WAIT,
            shared=True,
        )
        self.api_mode = settings.ENEDIS_API_MODE
        self._client: Optional[httpx.AsyncClient] = None

    async def get_client(self) -> httpx.AsyncClient:
        """Get or create HTTP client"""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=30.0)
        return self._client

    async def close(self) -> None:
        """Close HTTP client"""
        if self._client:
            await self._client.aclose()
            self._client = None

    def _get_headers(self, access_token: str) -> dict[str, str]:
        """Get common headers for Enedis API requests including required Host header"""
        from urllib.parse import urlparse

        parsed = urlparse(self.base_url)

        return {
            "Authorization": f"Bearer {access_token}",
            "accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "software",
            "Host": parsed.netloc,
        }

    def _shared_max_wait(self, bounded: bool) -> float:
        """Attente maximale du créneau partagé : borne de file de MED-176, réduite par le budget de la requête."""
        if not bounded:
            return enedis_admission.UNBOUNDED_WAIT_SECONDS
        limit = enedis_admission.configured_max_wait()
        budget = settings.ENEDIS_REQUEST_BUDGET
        elapsed = request_budget.request_elapsed()
        if budget and elapsed is not None:
            limit = min(limit, max(budget - elapsed - enedis_admission.PERIOD_MS / 1000, 0.0))
        return limit

    async def _make_request(
        self,
        method: str,
        url: str,
        headers: Optional[dict[str, str]] = None,
        data: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
        json: Optional[dict[str, Any]] = None,
        bounded: bool = True,
    ) -> Any:
        """Appel Enedis : plafond par utilisateur et partage des GET identiques (MED-174), puis file et quota.

        Les GET identiques simultanés (URL, paramètres, jeton) font UN appel ; chacun reçoit sa propre copie du
        résultat, que les appelants transforment parfois en place. Le plafond d'appels en vol par utilisateur
        ne vaut que pour les appels plafonnés (pas l'OAuth).
        """
        from ..services import enedis_quota

        api = enedis_quota.api_of(url)
        user = enedis_admission.current_user.get() if api is not None else None
        try:
            async with enedis_admission.user_slot(user):
                if method.upper() == "GET" and data is None and json is None:
                    result = await enedis_admission.coalesce(
                        _coalesce_key(method, url, headers, params),
                        lambda: self._admitted_request(method, url, headers, data, params, json, bounded),
                    )
                    return copy.deepcopy(result)
                return await self._admitted_request(method, url, headers, data, params, json, bounded)
        except EnedisRateLimited as refusal:
            # Les autres raisons viennent d'enedis_quota, qui les a déjà comptées
            if api is not None and refusal.reason in enedis_admission.REFUSAL_REASONS:
                enedis_quota.record_refusal(api, refusal.reason)
            raise

    async def _admitted_request(
        self,
        method: str,
        url: str,
        headers: Optional[dict[str, str]] = None,
        data: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
        json: Optional[dict[str, Any]] = None,
        bounded: bool = True,
    ) -> Any:
        """Make rate-limited request to Enedis API

        Plafond horaire commun (MED-131) contrôlé AVANT l'appel : au plafond, EnedisRateLimited est levé sans
        appeler Enedis. Chaque réponse est comptée ; un 429 arme une pause et porte son heure de reprise en
        attribut `retry_at` de l'HTTPStatusError (retrouvée par le routeur, même chaînée sous un ValueError).
        `bounded=False` : attend son tour dans le 5/s sans refus de file pleine (MED-176).
        """
        from ..config import settings
        from ..services import enedis_quota

        # Récent (J-3 à J-1) ou historique, d'après la fin de la plage demandée : l'historique ne prend pas la
        # réserve horaire des jours récents (MED-190)
        call_class = enedis_quota.call_class(params)
        # File pleine (MED-176) : refus immédiat, AVANT la réservation du quota horaire, qui reste intact
        self.rate_limiter.reserve(bounded)
        try:
            # Refus horaire ou pause SANS rien consommer (lecture seule), avant de prendre un créneau partagé :
            # une API dont l'heure est pleine ne mange pas les créneaux du 5/s des autres (MED-174)
            await enedis_quota.precheck(url, call_class=call_class)
            shared_wait = await enedis_admission.reserve_slot(
                self._shared_max_wait(bounded),
                getattr(self.rate_limiter, "max_calls", None),
                getattr(self.rate_limiter, "time_frame", 1.0),
            )
            # L'attente rendue court depuis l'horloge du script, donc depuis CET instant : le precheck et l'aller-retour
            # Valkey qui précèdent (longs quand la boucle est chargée) n'en font pas partie (revue MED-174)
            slot_reserved_at = time.monotonic()
            api = await enedis_quota.acquire(url, call_class=call_class)
        except BaseException:
            # Refus horaire, pause, file pleine ou annulation (499) : la place réservée dans la file est rendue
            self.rate_limiter.cancel()
            raise
        reserved_at = enedis_quota.now()
        try:
            await self.rate_limiter.acquire(reserved=True)
            # Le reste de l'attente du créneau partagé (le temps écoulé depuis la réservation est déjà passé)
            remaining = shared_wait - (time.monotonic() - slot_reserved_at)
            if remaining > 0:
                await asyncio.sleep(remaining)
        finally:
            if getattr(self.rate_limiter, "shared", False):
                self.rate_limiter.cancel()  # limiteur partagé : la place tenue pendant l'attente est rendue ici
        if api is not None:
            # Une rafale attend son tour dans le 5/s : une pause armée entre-temps vaut pour elle aussi
            await enedis_quota.recheck(api, url, reserved_at, call_class=call_class)

        if settings.DEBUG:
            logger.debug("=" * 80)
            logger.debug(f"[ENEDIS API REQUEST] {method} {url}")
            logger.debug("[ENEDIS API REQUEST] Headers:")
            if headers:
                for key, value in headers.items():
                    if key.lower() == "authorization":
                        # Mask token but show format
                        if value.startswith("Bearer "):
                            logger.debug(f"  {key}: Bearer {value[7:27]}...")
                        elif value.startswith("Basic "):
                            logger.debug(f"  {key}: Basic {value[6:26]}...")
                        else:
                            logger.debug(f"  {key}: {value[:20]}...")
                    else:
                        logger.debug(f"  {key}: {value}")
            else:
                logger.debug("  (no headers)")

            if params:
                logger.debug(f"[ENEDIS API REQUEST] Query params: {params}")

            if data:
                logger.debug(f"[ENEDIS API REQUEST] Body data: {data}")
            if json:
                logger.debug(f"[ENEDIS API REQUEST] Body JSON: {json}")
            logger.debug("=" * 80)

        client = await self.get_client()
        retry_at: Optional[datetime] = None
        try:
            try:
                response = await client.request(
                    method=method, url=url, headers=headers, data=data, params=params, json=json
                )
            except Exception:
                if api is not None:
                    enedis_quota.record_error(api)
                raise
            if api is not None:
                retry_at = await enedis_quota.record(api, url, response)

            if settings.DEBUG:
                logger.debug(f"[ENEDIS API RESPONSE] Status: {response.status_code}")

            response.raise_for_status()
            response_json = response.json()

            if settings.DEBUG:
                logger.debug(
                    f"[ENEDIS API RESPONSE] Success - keys: {list(response_json.keys()) if isinstance(response_json, dict) else 'not a dict'}"
                )
                logger.debug("=" * 80)

            return response_json
        except httpx.HTTPStatusError as e:
            if retry_at is not None:
                setattr(e, "retry_at", retry_at)
            if settings.DEBUG:
                logger.error(f"[ENEDIS API ERROR] HTTP {e.response.status_code}")
                logger.debug(f"[ENEDIS API ERROR] Response headers: {dict(e.response.headers)}")
                logger.debug(f"[ENEDIS API ERROR] Response body: {e.response.text}")
                logger.debug("=" * 80)

            # Parse JSON error from Enedis (e.g., ADAM-ERR0123)
            try:
                error_json = e.response.json()
                if "error" in error_json:
                    # Return the error JSON so the router can handle it
                    # Special case for ADAM-ERR0123 (data older than meter activation)
                    if error_json.get("error") == "ADAM-ERR0123":
                        logger.warning("[ENEDIS] Data requested is anterior to meter activation date")
                        return cast(dict[str, Any], error_json)  # Return error as dict for router to handle
                    # For other errors, raise exception
                    error_msg = f"{error_json.get('error')}: {error_json.get('error_description', 'Unknown error')}"
                    raise ValueError(error_msg) from e
            except (JSONDecodeError, KeyError, TypeError):
                # Failed to parse JSON (empty response, invalid JSON, etc.)
                # Continue with original exception
                pass

            raise
        except Exception as e:
            if settings.DEBUG:
                logger.error(f"[ENEDIS API ERROR] {type(e).__name__}: {str(e)}")
                logger.info("=" * 80)
            raise

    async def exchange_authorization_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
        """Exchange authorization code for access token"""
        url = f"{self.base_url}/oauth2/v3/token"

        headers = {"Content-Type": "application/x-www-form-urlencoded"}

        data = {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "redirect_uri": redirect_uri,
        }

        logger.info("[ENEDIS] ===== REQUETE TOKEN EXCHANGE =====")
        logger.info(f"[ENEDIS] URL: {url}")
        logger.debug(f"[ENEDIS] client_id: {self.client_id}")
        logger.info(f"[ENEDIS] client_secret: {self.client_secret[:10]}...")
        logger.info(f"[ENEDIS] redirect_uri: {redirect_uri}")
        logger.info(f"[ENEDIS] code: {code[:20]}...")
        logger.info("=" * 60)

        return await self._make_request("POST", url, headers=headers, data=data)

    async def get_client_credentials_token(self, bounded: bool = True) -> dict[str, Any]:
        """Get access token using client credentials flow (machine-to-machine)

        `bounded=False` (MED-176) : attend son tour dans le 5/s sans refus de file pleine (callback OAuth).
        """
        import base64

        url = f"{self.base_url}/oauth2/v3/token"

        # Create Basic Auth header
        credentials = f"{self.client_id}:{self.client_secret}"
        encoded_credentials = base64.b64encode(credentials.encode()).decode()

        from urllib.parse import urlparse

        parsed = urlparse(self.base_url)

        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": f"Basic {encoded_credentials}",
            "Host": parsed.netloc,
        }

        data = {"grant_type": "client_credentials"}

        logger.info(f"[ENEDIS] Getting client credentials token from {url}")
        return await self._make_request("POST", url, headers=headers, data=data, bounded=bounded)

    async def refresh_access_token(self, refresh_token: str) -> dict[str, Any]:
        """Refresh access token"""
        url = f"{self.base_url}/oauth2/v3/token"

        headers = {"Content-Type": "application/x-www-form-urlencoded"}

        data = {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": self.client_id,
            "client_secret": self.client_secret,
        }

        return await self._make_request("POST", url, headers=headers, data=data)

    # ------------------------------------------------------------------
    # Data Connect 2026 : routage selon ENEDIS_API_MODE
    # ------------------------------------------------------------------

    async def _by_mode(
        self,
        label: str,
        new: Callable[[], Awaitable[Any]],
        legacy: Callable[[], Awaitable[Any]],
    ) -> Any:
        """Appelle l'API 2026 (`new`) ou la v5 (`legacy`) selon le mode.

        En mode auto, un échec HTTP de l'API 2026 retombe sur la v5, sauf 404 (pas de
        mesure) et les refus d'accès ou de quota (401, 403, 429, MED-115) : même client_id,
        même quota, la v5 répondrait pareil et doublerait les appels refusés. Les erreurs
        métier rendues en dict (ADAM-ERR0123) ne déclenchent pas de repli non plus.
        """
        if self.api_mode == "legacy":
            return await legacy()
        if self.api_mode == "new":
            return await new()
        try:
            return await new()
        except httpx.HTTPStatusError as e:
            if e.response.status_code in _NO_FALLBACK_STATUSES:
                # 404 « pas de mesure » : la v5 n'en aurait pas davantage. 401/403/429 : refus
                # d'accès ou de quota partagés par les deux API, le repli ne ferait que l'aggraver.
                raise
            logger.warning(f"[ENEDIS] {label} : API 2026 en échec ({e}), repli sur la v5")
            return await legacy()
        except httpx.TransportError as e:
            logger.warning(f"[ENEDIS] {label} : API 2026 injoignable ({e}), repli sur la v5")
            return await legacy()

    async def _get_measure(
        self,
        usage_point_id: str,
        start: str,
        end: str,
        access_token: str,
        *,
        resource: str,
        v5_path: str,
        grandeur_metier: str,
        grandeur_physique: str,
        pas: Optional[str] = None,
        extra_params: Optional[dict[str, str]] = None,
        load_curve: bool = False,
    ) -> dict[str, Any]:
        headers = self._get_headers(access_token)

        async def new() -> dict[str, Any]:
            params = {"pointId": usage_point_id, "dateDebut": start, "dateFin": end, **(extra_params or {})}
            url = f"{self.base_url}/mesure_synchrone_auto/v2/{resource}"
            return cast(dict[str, Any], await self._make_request("GET", url, headers=headers, params=params))

        async def legacy() -> dict[str, Any]:
            params = {"usage_point_id": usage_point_id, "start": start, "end": end}
            response = await self._make_request("GET", f"{self.base_url}{v5_path}", headers=headers, params=params)
            return v5_to_2026(response, grandeur_metier=grandeur_metier, grandeur_physique=grandeur_physique, pas=pas)

        response = await self._by_mode(resource, new, legacy)
        # Enedis horodate la fin de l'intervalle : on le ramène au début (cf. enedis_format)
        return shift_points_to_interval_start(response) if load_curve else response

    async def get_consumption_daily(
        self, usage_point_id: str, start: str, end: str, access_token: str
    ) -> dict[str, Any]:
        """Consommation quotidienne (Wh)"""
        return await self._get_measure(
            usage_point_id,
            start,
            end,
            access_token,
            resource="consommation_quotidienne",
            v5_path="/metering_data_dc/v5/daily_consumption",
            grandeur_metier="CONS",
            grandeur_physique="EA",
            pas="P1D",
        )

    async def get_consumption_detail(
        self, usage_point_id: str, start: str, end: str, access_token: str
    ) -> dict[str, Any]:
        """Courbe de charge de consommation (W), horodatée en début d'intervalle"""
        return await self._get_measure(
            usage_point_id,
            start,
            end,
            access_token,
            resource="courbe_de_charge_consommation",
            v5_path="/metering_data_clc/v5/consumption_load_curve",
            grandeur_metier="CONS",
            grandeur_physique="PA",
            load_curve=True,
        )

    async def get_max_power(self, usage_point_id: str, start: str, end: str, access_token: str) -> dict[str, Any]:
        """Puissance maximale quotidienne (VA)"""
        return await self._get_measure(
            usage_point_id,
            start,
            end,
            access_token,
            resource="puissance_conso_max_quotidienne",
            v5_path="/metering_data_dcmp/v5/daily_consumption_max_power",
            grandeur_metier="CONS",
            grandeur_physique="PMA",
            pas="P1D",
            extra_params={"mesuresPas": "P1D", "grandeurPhysique": "PMA"},
        )

    async def get_production_daily(
        self, usage_point_id: str, start: str, end: str, access_token: str
    ) -> dict[str, Any]:
        """Production quotidienne (Wh)"""
        return await self._get_measure(
            usage_point_id,
            start,
            end,
            access_token,
            resource="production_quotidienne",
            v5_path="/metering_data_dp/v5/daily_production",
            grandeur_metier="PROD",
            grandeur_physique="EA",
            pas="P1D",
        )

    async def get_production_detail(
        self, usage_point_id: str, start: str, end: str, access_token: str
    ) -> dict[str, Any]:
        """Courbe de charge de production (W), horodatée en début d'intervalle"""
        return await self._get_measure(
            usage_point_id,
            start,
            end,
            access_token,
            resource="courbe_de_charge_production",
            v5_path="/metering_data_plc/v5/production_load_curve",
            grandeur_metier="PROD",
            grandeur_physique="PA",
            load_curve=True,
        )

    async def _get_v5_customer(self, path: str, usage_point_id: str, access_token: str) -> dict[str, Any]:
        headers = self._get_headers(access_token)
        params = {"usage_point_id": usage_point_id}
        return cast(
            dict[str, Any], await self._make_request("GET", f"{self.base_url}{path}", headers=headers, params=params)
        )

    async def _get_itc(self, api: str, usage_point_id: str, access_token: str) -> Any:
        """API ITC Data Connect 2026 : le PRM est dans le CHEMIN (en query, Enedis répond 500)"""
        url = f"{self.base_url}/{api}/v1/{usage_point_id}"
        return await self._make_request("GET", url, headers=self._get_headers(access_token))

    async def get_contract(self, usage_point_id: str, access_token: str) -> dict[str, Any]:
        """Contrat agrégé : {"situation_contrat": [...], "synthese_contrat": {...}, "comptage": {...} | None}

        `comptage` (plages heures creuses) vaut None si l'API répond en erreur, par exemple
        tant que comptage_auto n'est pas souscrite pour l'application (403 au 04/10/2026).
        """

        async def new() -> dict[str, Any]:
            situation = await self._get_itc("situation_contrat_auto", usage_point_id, access_token)
            synthese = await self._get_itc("synth_contrat_auto", usage_point_id, access_token)
            try:
                comptage = await self._get_itc("comptage_auto", usage_point_id, access_token)
            except (httpx.HTTPStatusError, httpx.TransportError, ValueError, EnedisRateLimited) as e:
                logger.warning(f"[ENEDIS] comptage_auto indisponible, contrat sans heures creuses : {e}")
                comptage = None
            if comptage is None and self.api_mode == "auto":
                comptage = await self._offpeak_from_v5(usage_point_id, access_token)
            return {"situation_contrat": _without_identity(situation), "synthese_contrat": synthese, "comptage": comptage}

        async def legacy() -> dict[str, Any]:
            response = await self._get_v5_customer(
                "/customers_upc/v5/usage_points/contracts", usage_point_id, access_token
            )
            return contract_v5_to_2026(response)

        return cast(dict[str, Any], await self._by_mode("contrat", new, legacy))

    async def _offpeak_from_v5(self, usage_point_id: str, access_token: str) -> Optional[dict[str, Any]]:
        """Mode auto : plages heures creuses lues en v5 tant que comptage_auto est indisponible"""
        try:
            response = await self._get_v5_customer(
                "/customers_upc/v5/usage_points/contracts", usage_point_id, access_token
            )
        except (httpx.HTTPStatusError, httpx.TransportError, ValueError, EnedisRateLimited) as e:
            logger.warning(f"[ENEDIS] Heures creuses v5 indisponibles : {e}")
            return None
        return cast(Optional[dict[str, Any]], contract_v5_to_2026(response).get("comptage"))

    async def get_address(self, usage_point_id: str, access_token: str) -> dict[str, Any]:
        """Adresse du point : {"address": {...}} (donnees_generales_auto)"""

        async def new() -> dict[str, Any]:
            return cast(dict[str, Any], await self._get_itc("donnees_generales_auto", usage_point_id, access_token))

        async def legacy() -> dict[str, Any]:
            response = await self._get_v5_customer(
                "/customers_upa/v5/usage_points/addresses", usage_point_id, access_token
            )
            return address_v5_to_2026(response)

        return cast(dict[str, Any], await self._by_mode("adresse", new, legacy))

    async def _get_situation_contrat(self, v5_path: str, usage_point_id: str, access_token: str) -> Any:
        async def new() -> Any:
            return await self._get_itc("situation_contrat_auto", usage_point_id, access_token)

        async def legacy() -> Any:
            return customer_v5_to_2026(await self._get_v5_customer(v5_path, usage_point_id, access_token))

        return await self._by_mode("client", new, legacy)

    async def get_customer(self, usage_point_id: str, access_token: str) -> Any:
        """Identité du titulaire : situation_contrat_auto (`person`, `customer`)"""
        return await self._get_situation_contrat("/customers_i/v5/identity", usage_point_id, access_token)

    async def get_contact(self, usage_point_id: str, access_token: str) -> Any:
        """Coordonnées du titulaire : situation_contrat_auto (`contact_data`)"""
        return await self._get_situation_contrat("/customers_cd/v5/contact_data", usage_point_id, access_token)

    async def get_usage_points_from_authorization(self, autorisation_id: int, access_token: str) -> list[str]:
        """PRM d'un consentement Data Connect v2 (callback `autorisation_id`), via POST /subscribed_services/v1

        Seuls les services ACTIF ou DEMANDE sont retenus ; un PRM en autoconsommation porte deux
        services (soutirage et injection) mais n'est rendu qu'une fois.
        """
        url = f"{self.base_url}/subscribed_services/v1"
        body = {"autorisationId": autorisation_id, "comptage": False}
        # Consentement d'un usager, rare et non rejouable sans repasser par Enedis : jamais refusé pour file pleine
        response = await self._make_request(
            "POST", url, headers=self._get_headers(access_token), json=body, bounded=False
        )
        prms: list[str] = []
        for service in response.get("serviceSouscrit", []):
            prm = service.get("pointId")
            if prm and service.get("etatCode") in ACTIVE_SERVICE_STATES and prm not in prms:
                prms.append(prm)
        return prms


enedis_adapter = EnedisAdapter()
