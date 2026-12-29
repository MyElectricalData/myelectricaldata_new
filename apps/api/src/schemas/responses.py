from typing import Any, Optional, Union
from pydantic import BaseModel, Field
from datetime import datetime, date


class ErrorDetail(BaseModel):
    code: str
    message: str
    field: Optional[str] = None
    # Heure (UTC) à partir de laquelle redemander, pour un refus de quota Enedis (MED-131)
    retry_at: Optional[datetime] = None
    # Origine du refus : "load_curve_budget" (budget des courbes historiques épuisé, le reste du quota reste libre),
    # "history_budget" (historique refusé pour garder la réserve des jours récents, MED-190),
    # "hourly_limit" (plafond de la passerelle), "enedis_429" (refus d'Enedis, pause en cours)
    reason: Optional[str] = None


class APIResponse(BaseModel):
    """Standard API response following api-design.json"""

    success: bool
    data: Optional[Any] = None
    error: Optional[ErrorDetail] = None
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class TempoConventions(BaseModel):
    """Horaires des offres TEMPO, heure de Paris"""

    day_starts_at: str = Field("06:00", description="Début du jour Tempo : sa couleur vaut jusqu'à la même heure le lendemain")
    off_peak_hours: str = Field("22:00-06:00", description="Heures creuses, tous les jours et pour toutes les couleurs ; l'emportent sur `hc_schedules`")


class OfferConventions(BaseModel):
    """Ce que les prix du catalogue sous-entendent, avec les noms et valeurs du format OETM (issue #295).

    `price_basis` est la règle du catalogue, pas un contrôle fait offre par offre.
    """

    currency: str = Field("EUR", description="Devise de tous les prix (ISO 4217)")
    price_basis: str = Field("TAX_INCLUDED", description="Prix toutes taxes comprises : règle de saisie du catalogue")
    subscription_price_period: str = Field("MONTH", description="Période de `subscription_price`")
    energy_price_unit: str = Field("kWh", description="Unité des prix de l'énergie")
    time_zone: str = Field("Europe/Paris", description="Fuseau des horaires et des jours tarifaires (IANA)")
    tempo: TempoConventions = Field(default_factory=TempoConventions)


class EnergyOffersResponse(APIResponse):
    """Liste des offres, avec les conventions communes à tout le catalogue"""

    conventions: OfferConventions = Field(default_factory=OfferConventions)


class HealthCheckResponse(BaseModel):
    status: str = "ok"
    version: str = "1.5.15"
    timestamp: datetime = Field(default_factory=datetime.utcnow)


class UserResponse(BaseModel):
    id: str
    email: str
    client_id: str
    is_active: bool
    created_at: datetime


class ClientCredentials(BaseModel):
    client_id: str
    client_secret: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class PDLResponse(BaseModel):
    id: str
    usage_point_id: str
    name: Optional[str] = None
    created_at: datetime
    display_order: Optional[int] = None
    subscribed_power: Optional[int] = None
    offpeak_hours: Optional[Union[list[str], dict]] = None  # Array format or legacy object format
    pricing_option: Optional[str] = None  # BASE, HC_HP, TEMPO, EJP, HC_WEEKEND
    has_consumption: bool = True
    has_production: bool = False
    is_active: bool = True
    oldest_available_data_date: Optional[date] = None  # Oldest date where Enedis has data (meter activation)
    activation_date: Optional[date] = None  # Contract activation date (from Enedis)
    linked_production_pdl_id: Optional[str] = None  # Link to production PDL for combined graphs
    selected_offer_id: Optional[str] = None  # Selected energy offer ID
    shared_owner_email: Optional[str] = None  # Client : propriétaire d'un PDL partagé avec l'admin (MED-112)
    contract_sources: Optional[dict] = None  # Client : origine de la puissance et des plages (MED-295)


class CacheDeleteResponse(BaseModel):
    success: bool
    deleted_keys: int
    message: str
