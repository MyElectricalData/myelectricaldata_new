"""MyElectricalData API Adapter

This adapter connects to the MyElectricalData API (v2.myelectricaldata.fr)
instead of Enedis directly. It's used in CLIENT_MODE for local installations.

The API provides:
- Consumption data (daily and detailed)
- Production data (daily and detailed)
- Contract and address information
- Tempo calendar
- EcoWatt data
- Contribution features
"""

import asyncio
import re
import logging
from datetime import UTC, datetime, timedelta
from typing import Any, Optional, cast

import httpx

from ..config import APP_VERSION, settings

logger = logging.getLogger(__name__)


class RateLimitExceededError(Exception):
    """Exception levée lorsque le quota journalier d'appels API est atteint (HTTP 429)."""

    def __init__(
        self,
        message: str = "Rate limit exceeded (HTTP 429)",
        retry_after: int | None = None,
        retry_at: datetime | None = None,
        reason: str | None = None,
        retry_at_estimated: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.retry_after = retry_after
        # "load_curve_budget" (courbes historiques, MED-131) ou "history_budget" (historique, MED-190) : seul un
        # budget local est épuisé, le reste du quota de la passerelle reste libre et la mesure est différée ;
        # "hourly_limit", "enedis_429" ou None (quota par compte) : refus qui suspend le PDL
        self.reason = reason
        # Heure de reprise annoncée par la passerelle (quota horaire Enedis, MED-131) ; None : minuit UTC
        self.retry_at = retry_at
        # Vrai quand retry_at n'a pas été annoncé par la passerelle mais estimé par le client (heure pleine pour un
        # ENEDIS_RATE_LIMITED d'avant MED-131) : ce n'est jamais un refus bref, même à moins d'une minute (MED-232)
        self.retry_at_estimated = retry_at_estimated


# Refus de quota portés par une réponse 200 de la passerelle : son quota par compte (journalier) et le
# quota Enedis partagé de la passerelle (horaire, avec heure de reprise depuis MED-131)
_QUOTA_CODES = ("RATE_LIMIT_EXCEEDED", "ENEDIS_RATE_LIMITED")


def _parse_retry_at(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _quota_refusal(body: Any) -> tuple[str, datetime | None, str | None, bool] | None:
    """Message, heure de reprise, raison et reprise estimée du refus de quota porté par une réponse 200 de la
    passerelle, None sinon.

    Sur /api/enedis/*, check_rate_limit (routers/enedis.py) ne lève pas de 429 : il répond 200 avec
    {"success": false, "error": {"code": "RATE_LIMIT_EXCEEDED", "message": ...}}. Les routes à cache
    (courbe de charge) répondent aussi {"success": true, "data": <cache partiel>,
    "error": {"code": "PARTIAL_DATA", "message": "Rate limit exceeded. Returning cached data only."}}.
    Depuis MED-131, ENEDIS_RATE_LIMITED (quota Enedis de la passerelle) porte `retry_at` ; ENEDIS_ACCESS_DENIED
    et ENEDIS_ERROR (ADAM-ERR0191, MED-122) ne sont pas des refus de quota.
    """
    # PARTIAL_DATA n'est pas retenu : la réponse porte des données à garder, et ce code sert
    # aussi aux données partielles côté Enedis, sans rapport avec le quota
    if not isinstance(body, dict) or body.get("success") is not False:
        return None
    error = body.get("error")
    if not isinstance(error, dict) or error.get("code") not in _QUOTA_CODES:
        return None
    reason = error.get("reason")
    retry_at = _parse_retry_at(error.get("retry_at"))
    estimated = False
    if retry_at is None and error["code"] == "ENEDIS_RATE_LIMITED":
        # Passerelle d'avant MED-131 (2.15.2 à 2.16.x) : ce code arrive sans heure de reprise. Le quota
        # horaire d'Enedis se lève à l'heure pleine : sans cette borne, la synchro serait suspendue
        # jusqu'à minuit UTC (jusqu'à 24 h) pour un refus qui vaut au plus 1 h
        retry_at = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        estimated = True
    return (
        str(error.get("message") or error["code"]),
        retry_at,
        reason if isinstance(reason, str) else None,
        estimated,
    )



# Appel Enedis d'un PDL : /enedis/<chemin>/<14 chiffres>[/...]
_ENEDIS_PDL_PATH = re.compile(r"^/enedis/(?:[a-z_-]+/)+(\d{14})(?:/|$)")

class SharedPdlsUnreadableError(RuntimeError):
    """/admin/shared-pdls a répondu autre chose qu'une liste de PDL (MED-112).

    Volontairement pas une ValueError : les routes mappent ValueError sur « déjà un PDL du compte ».
    """


class UsagePointsUnreadableError(RuntimeError):
    """/pdl a répondu sans liste de PDL lisible (HTTP 200 success=false hors quota, data non liste, MED-215).

    Jamais une liste vide à la place : la synchro la lirait comme « plus aucun PDL du compte » et le volet
    des PDL partagés purgerait un PDL repassé du partage au compte. Pas une ValueError (cf. SharedPdlsUnreadableError).
    """


class AdminSharingUnreadableError(RuntimeError):
    """Partage admin illisible : réponse de /accounts/me ou de la bascule sans booléen `admin_data_sharing`.

    Jamais lu comme « désactivé » : la bascule de la passerelle INVERSE l'état, la décider sur un état
    supposé ferait l'inverse de ce que l'utilisateur demande (MED-251).
    """


class GatewayResponseError(RuntimeError):
    """Réponse 2xx de la passerelle dont le corps n'est pas du JSON (page de proxy, corps vide, MED-153).

    Volontairement pas une ValueError (cf. SharedPdlsUnreadableError) : le message porte le statut HTTP,
    jamais le « Expecting value » du décodeur JSON qui masquait la vraie cause (issue #235).
    """


def _with_request_context(error: httpx.TransportError, method: str, endpoint: str) -> httpx.TransportError:
    """Même erreur réseau, avec la méthode et le chemin dans le message (str(ReadTimeout) est souvent vide)."""
    detail = str(error)
    message = f"{type(error).__name__} sur {method} {endpoint}" + (f" : {detail}" if detail else "")
    try:
        request: httpx.Request | None = error.request
    except RuntimeError:  # httpx lève quand l'erreur n'a pas de requête attachée
        request = None
    return type(error)(message, request=request)


class MyElectricalDataAdapter:
    """Adapter for MyElectricalData API (v2.myelectricaldata.fr)

    Used in CLIENT_MODE to fetch data from the central MyElectricalData server
    instead of connecting directly to Enedis.
    """

    def __init__(self) -> None:
        self.base_url = settings.MED_API_URL.rstrip("/")
        self.client_id = settings.MED_CLIENT_ID
        self.client_secret = settings.MED_CLIENT_SECRET
        self._client: Optional[httpx.AsyncClient] = None
        self._access_token: Optional[str] = None
        self._token_expires_at: Optional[datetime] = None
        self._lock = asyncio.Lock()
        # MED-112 : usage_point_id -> id du propriétaire (passerelle) des PDL partagés synchronisés.
        # Chargée au démarrage et après chaque changement de sélection (SyncService.refresh_shared_owners).
        self._shared_owners: dict[str, str] = {}

    async def get_client(self) -> httpx.AsyncClient:
        """Get or create HTTP client"""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=60.0)
        return self._client

    async def close(self) -> None:
        """Close HTTP client"""
        if self._client:
            await self._client.aclose()
            self._client = None

    async def _ensure_authenticated(self) -> str:
        """Get authentication token

        The MyElectricalData API accepts the client_secret directly as a Bearer token,
        so we don't need an OAuth2 token exchange flow.
        """
        # Use client_secret directly as Bearer token
        if not self.client_secret:
            raise ValueError("MED_CLIENT_SECRET is required for authentication")
        return self.client_secret

    def set_shared_owners(self, owners: dict[str, str]) -> None:
        """PDL partagés à appeler en impersonation : {usage_point_id: id du propriétaire distant}."""
        self._shared_owners = dict(owners)

    def _impersonation_headers(self, endpoint: str) -> dict[str, str]:
        """En-tête X-Impersonate-User-Id pour un appel Enedis d'un PDL partagé, rien sinon.

        Limité aux routes /enedis/ : une contribution ou toute autre écriture ne part jamais au nom
        du propriétaire. Le quota de ces appels est compté sur le compte admin à la passerelle.
        """
        match = _ENEDIS_PDL_PATH.match(endpoint)
        owner_id = self._shared_owners.get(match.group(1)) if match else None
        return {"X-Impersonate-User-Id": owner_id} if owner_id else {}

    def _get_headers(self, access_token: str) -> dict[str, str]:
        """Get common headers for API requests"""
        return {
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": f"MyElectricalData-Client/{APP_VERSION}",
            # Sans cet en-tête, la passerelle sert le format v5 des clients <= 1.22.0
            "X-MED-Format": "2026",
        }

    async def _make_request(
        self,
        method: str,
        endpoint: str,
        params: Optional[dict[str, Any]] = None,
        json_data: Optional[dict[str, Any]] = None,
        expected_statuses: frozenset[int] = frozenset(),
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Make authenticated request to MyElectricalData API

        expected_statuses : codes HTTP attendus pour cet appel (ex. 403 d'un compte non admin sur
        /admin/shared-pdls). L'erreur est toujours levée, mais notée en INFO au lieu d'ERROR.
        timeout : délai propre à cet appel, en secondes ; None garde celui du client HTTP (60 s).
        """
        access_token = await self._ensure_authenticated()
        headers = {**self._get_headers(access_token), **self._impersonation_headers(endpoint)}

        url = f"{self.base_url}{endpoint}"

        if settings.DEBUG:
            logger.debug(f"[MED] {method} {url}")
            if params:
                logger.debug(f"[MED] Params: {params}")

        client = await self.get_client()

        try:
            response = await client.request(
                method=method,
                url=url,
                headers=headers,
                params=params,
                json=json_data,
                timeout=httpx.USE_CLIENT_DEFAULT if timeout is None else timeout,
            )

            if settings.DEBUG:
                logger.debug(f"[MED] Response: {response.status_code}")

            response.raise_for_status()
            try:
                data = cast(dict[str, Any], response.json())
            except ValueError as decode_error:
                content_type = response.headers.get("Content-Type") or "sans Content-Type"
                raise GatewayResponseError(
                    f"Réponse illisible de la passerelle : HTTP {response.status_code} sur {method} {endpoint} "
                    f"({content_type}, {len(response.content)} octets, corps non JSON)"
                ) from decode_error

        except httpx.HTTPStatusError as e:
            if e.response.status_code == 429:
                logger.warning(f"[MED] Quota journalier d'appels API atteint (HTTP 429) : {e.response.text}")
                retry_after_header = e.response.headers.get("Retry-After")
                retry_after = int(retry_after_header) if retry_after_header and retry_after_header.isdigit() else None
                try:
                    error_data = e.response.json()
                    msg = error_data.get("detail") or error_data.get("message") or error_data.get("error_description") or e.response.text
                except ValueError:
                    msg = e.response.text
                raise RateLimitExceededError(message=f"Rate limit exceeded (HTTP 429): {msg}", retry_after=retry_after) from e

            if e.response.status_code in expected_statuses:
                logger.info(f"[MED] {method} {endpoint} : HTTP {e.response.status_code} (réponse attendue)")
                raise
            logger.error(f"[MED] API error: {e.response.status_code}")
            logger.error(f"[MED] Response: {e.response.text}")

            # Corps d'erreur JSON {error, error_description} : message métier. Un corps vide ou HTML (502/504
            # du proxy quand la passerelle dépasse son délai) n'est pas décodable : l'erreur HTTP part telle
            # quelle, avec son statut, au lieu du « Expecting value » du décodeur (MED-153)
            try:
                error_data = e.response.json()
            except ValueError:
                error_data = None
            if isinstance(error_data, dict) and "error" in error_data:
                error = error_data.get("error")
                if isinstance(error, dict):
                    # Enveloppe de l'API et du répondeur d'erreur de l'ingress (MED-254) :
                    # {"success": false, "error": {"code", "message"}}
                    message = f"{error.get('code', 'ERROR')}: {error.get('message', '')}"
                else:
                    message = f"{error}: {error_data.get('error_description', '')}"
                if e.response.status_code >= 500:
                    # Le statut reste lisible (et reconnu comme passerelle indisponible), comme pour un corps vide
                    message = f"HTTP {e.response.status_code} sur {method} {endpoint} : {message}"
                    retry_after_header = e.response.headers.get("Retry-After", "")
                    if retry_after_header.isdigit():
                        # Indicatif : le client reprend au passage planifié suivant (MED-254)
                        message = f"{message} (réessayer dans {int(retry_after_header)} s)"
                raise ValueError(message) from e

            raise
        except httpx.TransportError as e:
            contextual = _with_request_context(e, method, endpoint)
            logger.error(f"[MED] Request error: {contextual}")
            raise contextual from e
        except Exception as e:
            logger.error(f"[MED] Request error: {e}")
            raise

        # Hors du try : le refus de quota ne doit pas être journalisé comme une erreur de requête
        refusal = _quota_refusal(data)
        if refusal:
            quota_message, retry_at, reason, estimated = refusal
            logger.warning(
                f"[MED] Quota d'appels atteint : {quota_message}"
                + (f" (reprise à {retry_at.isoformat()})" if retry_at else "")
            )
            raise RateLimitExceededError(
                message=f"Rate limit exceeded: {quota_message}",
                retry_at=retry_at,
                reason=reason,
                retry_at_estimated=estimated,
            )
        return data

    # =========================================================================
    # PDL / Usage Points
    # =========================================================================

    async def get_usage_points(self, timeout: float | None = None) -> dict[str, Any]:
        """PDL du compte : {"usage_points": [...]}, liste vide seulement si la passerelle l'a dite vide.

        Les refus de quota (RATE_LIMIT_EXCEEDED, ENEDIS_RATE_LIMITED, queue_full) lèvent déjà
        RateLimitExceededError dans _make_request ; tout autre corps sans liste lève UsagePointsUnreadableError.
        """
        response = await self._make_request("GET", "/pdl", timeout=timeout)
        if response.get("success") and isinstance(response.get("data"), list):
            return {"usage_points": response["data"]}
        error = response.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        raise UsagePointsUnreadableError(f"Réponse inattendue de /pdl (code {code or 'absent'})")

    async def update_pdl_contract(
        self, remote_id: str, contract: dict[str, Any], timeout: float | None = None
    ) -> dict[str, Any]:
        """Enregistre puissance et heures creuses sur la passerelle (MED-294). `remote_id` : id du PDL chez elle.

        Rend la réponse brute : un refus métier arrive en HTTP 200 avec success=false, à l'appelant de le lire.
        """
        return await self._make_request("PATCH", f"/pdl/{remote_id}/contract", json_data=contract, timeout=timeout)

    async def get_shared_pdls(self) -> list[dict[str, Any]]:
        """PDL que des utilisateurs partagent avec l'admin (GET /admin/shared-pdls, MED-112).

        Chaque entrée porte owner_id et owner_email. Réservé aux comptes admin de la passerelle :
        un compte ordinaire reçoit un 403, levé tel quel (noté en INFO : c'est le cas normal).
        """
        response = await self._make_request("GET", "/admin/shared-pdls", expected_statuses=frozenset({403}))
        data = response.get("data") if response.get("success") else None
        pdls = data.get("pdls") if isinstance(data, dict) else None
        if not isinstance(pdls, list):
            # Jamais [] ici : une réponse illisible (200 success=false, maintenance) ne doit pas
            # passer pour « plus aucun partage », sinon la synchro purgerait les données locales.
            raise SharedPdlsUnreadableError("Réponse inattendue de /admin/shared-pdls")
        return [p for p in pdls if isinstance(p, dict)]

    # =========================================================================
    # Consumption Data
    # =========================================================================

    async def get_consumption_daily(
        self, usage_point_id: str, start: str, end: str, use_cache: bool = True
    ) -> dict[str, Any]:
        """Get daily consumption data

        Args:
            usage_point_id: 14-digit PDL number
            start: Start date (YYYY-MM-DD)
            end: End date (YYYY-MM-DD)

        Returns:
            Réponse Data Connect 2026 (grandeur[].points[]) dans l enveloppe {success, data}
        """
        return await self._make_request(
            "GET",
            f"/enedis/consumption/daily/{usage_point_id}",
            params={"start": start, "end": end, "use_cache": "true" if use_cache else "false"},
        )

    async def get_consumption_detail(
        self, usage_point_id: str, start: str, end: str, use_cache: bool = True
    ) -> dict[str, Any]:
        """Get detailed consumption data (30-min intervals)

        Args:
            usage_point_id: 14-digit PDL number
            start: Start date (YYYY-MM-DD)
            end: End date (YYYY-MM-DD)

        Returns:
            Réponse Data Connect 2026 (grandeur[].points[]) dans l enveloppe {success, data}
        """
        return await self._make_request(
            "GET",
            f"/enedis/consumption/detail/{usage_point_id}",
            params={"start": start, "end": end, "use_cache": "true" if use_cache else "false"},
        )

    async def get_consumption_max_power(
        self, usage_point_id: str, start: str, end: str, use_cache: bool = True
    ) -> dict[str, Any]:
        """Get daily maximum power data

        Args:
            usage_point_id: 14-digit PDL number
            start: Start date (YYYY-MM-DD)
            end: End date (YYYY-MM-DD)
        """
        return await self._make_request(
            "GET",
            f"/enedis/power/{usage_point_id}",
            params={"start": start, "end": end, "use_cache": "true" if use_cache else "false"},
        )

    # =========================================================================
    # Production Data
    # =========================================================================

    async def get_production_daily(
        self, usage_point_id: str, start: str, end: str, use_cache: bool = True
    ) -> dict[str, Any]:
        """Get daily production data

        Args:
            usage_point_id: 14-digit PDL number
            start: Start date (YYYY-MM-DD)
            end: End date (YYYY-MM-DD)
        """
        return await self._make_request(
            "GET",
            f"/enedis/production/daily/{usage_point_id}",
            params={"start": start, "end": end, "use_cache": "true" if use_cache else "false"},
        )

    async def get_production_detail(
        self, usage_point_id: str, start: str, end: str, use_cache: bool = True
    ) -> dict[str, Any]:
        """Get detailed production data (30-min intervals)

        Args:
            usage_point_id: 14-digit PDL number
            start: Start date (YYYY-MM-DD)
            end: End date (YYYY-MM-DD)
        """
        return await self._make_request(
            "GET",
            f"/enedis/production/detail/{usage_point_id}",
            params={"start": start, "end": end, "use_cache": "true" if use_cache else "false"},
        )

    # =========================================================================
    # Contract & Address
    # =========================================================================

    async def get_contract(self, usage_point_id: str) -> dict[str, Any]:
        """Get contract information for a PDL"""
        return await self._make_request("GET", f"/enedis/contract/{usage_point_id}")

    async def get_address(self, usage_point_id: str) -> dict[str, Any]:
        """Get address information for a PDL"""
        return await self._make_request("GET", f"/enedis/address/{usage_point_id}")

    # =========================================================================
    # Tempo Calendar
    # =========================================================================

    async def get_tempo_calendar(
        self, start: Optional[str] = None, end: Optional[str] = None
    ) -> dict[str, Any]:
        """Get Tempo calendar data

        Args:
            start: Start date (YYYY-MM-DD), defaults to start of current season
            end: End date (YYYY-MM-DD), defaults to end of current season
        """
        params = {}
        if start:
            params["start"] = start
        if end:
            params["end"] = end

        return await self._make_request("GET", "/tempo/days", params=params or None)

    # =========================================================================
    # Zen Flex Calendar (EDF Zen Week-End Option Flex)
    # =========================================================================

    async def get_zen_flex_calendar(
        self, start: Optional[str] = None, end: Optional[str] = None
    ) -> dict[str, Any]:
        """Calendrier Zen Flex de la passerelle (jours Éco, Sobriété, Bonus)

        Args:
            start: Date de début incluse (YYYY-MM-DD), défaut : lancement de l'offre
            end: Date de fin incluse (YYYY-MM-DD), défaut : demain
        """
        params = {key: value for key, value in (("start", start), ("end", end)) if value}
        return await self._make_request("GET", "/zen-flex/days", params=params or None)

    async def get_ejp_calendar(self, start: Optional[str] = None) -> dict[str, Any]:
        """Calendrier EJP de la passerelle, du jour `start` inclus (YYYY-MM-DD, défaut : 1er novembre 2019) à aujourd'hui"""
        return await self._make_request("GET", "/ejp/days", params={"start": start} if start else None)

    async def get_tempo_remaining(self) -> dict[str, Any]:
        """Get remaining Tempo days for current season"""
        return await self._make_request("GET", "/tempo/remaining")

    async def get_tempo_forecast(
        self, days: int = 6, force_refresh: bool = False
    ) -> dict[str, Any]:
        """Get Tempo forecast from the gateway

        The gateway has access to RTE APIs and can provide
        Tempo predictions for the next days.

        Args:
            days: Number of days to forecast (1-6)
            force_refresh: If True, bypass gateway cache

        Returns:
            Dict with forecast data including probabilities per day
        """
        params: dict[str, Any] = {"days": days}
        if force_refresh:
            params["force_refresh"] = "true"
        return await self._make_request("GET", "/tempo/forecast", params=params)

    async def get_tempo_forecast_accuracy(self) -> dict[str, Any]:
        """Justesse mesurée des prévisions Tempo de la passerelle (MED-238)."""
        return await self._make_request("GET", "/tempo/forecast/accuracy")

    # =========================================================================
    # EcoWatt
    # =========================================================================

    async def get_ecowatt(self) -> dict[str, Any]:
        """Get current EcoWatt signals"""
        return await self._make_request("GET", "/ecowatt")

    async def get_ecowatt_forecast(self) -> dict[str, Any]:
        """Get EcoWatt forecast for next days"""
        return await self._make_request("GET", "/ecowatt/forecast")

    # =========================================================================
    # Contribution
    # =========================================================================

    async def submit_contribution(
        self,
        usage_point_id: str,
        offer_data: dict[str, Any],
    ) -> dict[str, Any]:
        """Submit energy offer contribution

        Args:
            usage_point_id: 14-digit PDL number
            offer_data: Energy offer details to contribute
        """
        return await self._make_request(
            "POST",
            f"/contribute/{usage_point_id}",
            json_data=offer_data,
        )

    # =========================================================================
    # Account Info
    # =========================================================================

    async def get_account_info(self) -> dict[str, Any]:
        """Get account information"""
        return await self._make_request("GET", "/account")

    async def get_sync_status(self) -> dict[str, Any]:
        """Get sync status for all PDLs"""
        return await self._make_request("GET", "/sync/status")

    # =========================================================================
    # Energy Providers & Offers
    # =========================================================================

    async def get_energy_providers(self) -> dict[str, Any]:
        """Get list of energy providers from the gateway

        Returns:
            Dict with success status and list of providers
        """
        return await self._make_request("GET", "/energy/providers")

    async def get_energy_offers(
        self, provider_id: Optional[str] = None, include_history: bool = False
    ) -> dict[str, Any]:
        """Get list of energy offers from the gateway

        Args:
            provider_id: Optional provider ID to filter offers
            include_history: Also return inactive / expired offers (grilles obsolètes)

        Returns:
            Dict with success status and list of offers
        """
        params: dict[str, Any] = {}
        if provider_id:
            params["provider_id"] = provider_id
        if include_history:
            params["include_history"] = "true"
        return await self._make_request("GET", "/energy/offers", params=params or None)

    # =========================================================================
    # Consumption France (national data)
    # =========================================================================

    async def get_consumption_france(
        self,
        consumption_type: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> dict[str, Any]:
        """Get French national consumption data from the gateway

        Args:
            consumption_type: Optional type filter (REALISED, ID, D-1, D-2)
            start_date: Start date (YYYY-MM-DD or ISO 8601)
            end_date: End date (YYYY-MM-DD or ISO 8601)

        Returns:
            Dict with consumption data
        """
        params: dict[str, str] = {}
        if consumption_type:
            params["type"] = consumption_type
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        return await self._make_request("GET", "/consumption-france", params=params or None)

    async def get_consumption_france_current(self) -> dict[str, Any]:
        """Get current French national consumption from the gateway

        Returns:
            Dict with current consumption value
        """
        return await self._make_request("GET", "/consumption-france/current")

    # =========================================================================
    # Generation Forecast (renewable production)
    # =========================================================================

    async def get_generation_forecast(
        self,
        production_type: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> dict[str, Any]:
        """Get French renewable generation forecast from the gateway

        Args:
            production_type: Optional type filter (SOLAR, WIND_ONSHORE, WIND_OFFSHORE)
            start_date: Start date (YYYY-MM-DD or ISO 8601)
            end_date: End date (YYYY-MM-DD or ISO 8601)

        Returns:
            Dict with generation forecast data
        """
        params: dict[str, str] = {}
        if production_type:
            params["production_type"] = production_type
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        return await self._make_request("GET", "/generation-forecast", params=params or None)

    async def get_generation_forecast_mix(self) -> dict[str, Any]:
        """Get French renewable energy mix (solar + wind) from the gateway

        Returns:
            Dict with combined renewable production data
        """
        return await self._make_request("GET", "/generation-forecast/mix")


    # =========================================================================
    # Partage des données avec les administrateurs (MED-251)
    # =========================================================================

    @staticmethod
    def _admin_sharing_of(response: Any, endpoint: str) -> bool:
        data = response.get("data") if isinstance(response, dict) and response.get("success") is True else None
        value = data.get("admin_data_sharing") if isinstance(data, dict) else None
        if not isinstance(value, bool):
            raise AdminSharingUnreadableError(f"Réponse inattendue de {endpoint} : état du partage admin illisible")
        return value

    async def get_admin_sharing(self) -> bool:
        """État du partage admin du compte, lu sur /accounts/me de la passerelle."""
        return self._admin_sharing_of(await self._make_request("GET", "/accounts/me"), "/accounts/me")

    async def set_admin_sharing(self, enabled: bool) -> bool:
        """Amène le partage admin à `enabled` et rend l'état RÉEL de la passerelle.

        /accounts/toggle-admin-sharing inverse l'état : il n'est appelé que si l'état lu juste avant
        diffère de celui voulu (un double clic ou un autre appareil ne fait pas l'inverse).
        """
        current = await self.get_admin_sharing()
        if current == enabled:
            return current
        endpoint = "/accounts/toggle-admin-sharing"
        return self._admin_sharing_of(await self._make_request("POST", endpoint), endpoint)

# Singleton instance (only used when CLIENT_MODE is enabled)
myelectricaldata_adapter: Optional[MyElectricalDataAdapter] = None


def get_med_adapter() -> MyElectricalDataAdapter:
    """Get or create MyElectricalData adapter instance"""
    global myelectricaldata_adapter
    if myelectricaldata_adapter is None:
        myelectricaldata_adapter = MyElectricalDataAdapter()
    return myelectricaldata_adapter
