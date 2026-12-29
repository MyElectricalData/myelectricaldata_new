from fastapi import APIRouter, Depends, HTTPException, status, Path, Body
import httpx
from sqlalchemy import Select, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel
from ..config import settings
from ..models import User, PDL
from ..models.energy_provider import EnergyOffer
from ..models.database import get_db
from ..schemas import PDLCreate, PDLResponse, APIResponse, ErrorDetail
from ..schemas.requests import AdminPDLCreate
from ..middleware import get_current_user, require_permission, require_not_demo
from ..routers.enedis import enedis_http_status, enedis_refusal_status, get_global_client_token, get_valid_token
from ..adapters import enedis_adapter
from ..services.custom_offers import is_custom_provider
from ..services.effective_contract import contract_sources, save_on_account, without_marks
from ..services.enedis_contract import apply_contract_to_pdl
from ..services.exporters.tariff import has_periods
import logging
from typing import Any, Literal


logger = logging.getLogger(__name__)

# Helper function to add PDL prefix to log messages
def log_with_pdl(level: str, pdl: str, message: str) -> None:
    """Add PDL prefix to log message: [XXXXXXXXXXXXXX] message"""
    prefixed_message = f"[{pdl}] {message}"
    if level == "info":
        logger.info(prefixed_message)
    elif level == "warning":
        logger.warning(prefixed_message)
    elif level == "error":
        logger.error(prefixed_message)
    elif level == "debug":
        logger.debug(prefixed_message)

router = APIRouter(prefix="/pdl", tags=["PDL Management"])


class PDLUpdateContract(BaseModel):
    subscribed_power: int | None = None
    offpeak_hours: list[str] | dict | None = None  # Array format or legacy object format
    # Champs dont la valeur en place devient une saisie de l'utilisateur, sans la modifier (MED-295)
    keep: list[Literal["subscribed_power", "offpeak_hours"]] = []


class PDLUpdateName(BaseModel):
    name: str | None = None


class PDLUpdateType(BaseModel):
    has_consumption: bool
    has_production: bool


class PDLUpdateActive(BaseModel):
    is_active: bool


class PDLLinkProduction(BaseModel):
    linked_production_pdl_id: str | None = None  # None to unlink


class PDLUpdatePricingOption(BaseModel):
    pricing_option: str | None = None  # BASE, HC_HP, TEMPO, EJP, HC_WEEKEND


class PDLUpdateSelectedOffer(BaseModel):
    selected_offer_id: str | None = None  # Energy offer ID or None to unselect


class PDLOrderItem(BaseModel):
    id: str
    order: int


class PDLUpdateOrder(BaseModel):
    pdl_orders: list[PDLOrderItem]


async def _enedis_contracts(db: AsyncSession, usage_point_ids: list[str]) -> dict[str, tuple[int | None, Any]]:
    """Client : puissance et heures creuses relues chez Enedis, par PDL. La table n'existe pas en mode serveur."""
    if not settings.CLIENT_MODE or not usage_point_ids:
        return {}
    from ..models.client_mode import ContractData

    rows = await db.execute(
        select(ContractData.usage_point_id, ContractData.subscribed_power, ContractData.offpeak_hours).where(
            ContractData.usage_point_id.in_(usage_point_ids)
        )
    )
    return {row.usage_point_id: (row.subscribed_power, row.offpeak_hours) for row in rows}


def _contract_view(pdl: PDL, contracts: dict[str, tuple[int | None, Any]]) -> dict[str, Any]:
    """Heures creuses et origine du contrat à rendre. La passerelle rend les marques de saisie telles quelles,
    pour ses clients ; un client les résume dans contract_sources (MED-295)."""
    if not settings.CLIENT_MODE:
        return {"offpeak_hours": pdl.offpeak_hours}
    enedis = contracts.get(pdl.usage_point_id, (None, None))
    return {
        "offpeak_hours": without_marks(pdl.offpeak_hours),
        "contract_sources": contract_sources(pdl.subscribed_power, pdl.offpeak_hours, *enedis),
    }


@router.get("", response_model=APIResponse)
async def list_pdls(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """
    Liste tous vos points de livraison (PDL)

    ✨ **Utilisez cet endpoint en premier** pour récupérer vos `usage_point_id`
    à utiliser dans les autres endpoints de l'API Enedis.
    """
    logger.info(f"[PDL] list_pdls called for user: {current_user.email}")
    result = await db.execute(
        select(PDL)
        .where(PDL.user_id == current_user.id)
        .order_by(PDL.display_order.asc().nulls_last(), PDL.created_at.desc())
    )
    pdls = result.scalars().all()
    contracts = await _enedis_contracts(db, [pdl.usage_point_id for pdl in pdls])

    pdl_responses = [
        PDLResponse(
            id=pdl.id,
            usage_point_id=pdl.usage_point_id,
            name=pdl.name,
            created_at=pdl.created_at,
            display_order=pdl.display_order,
            subscribed_power=pdl.subscribed_power,
            **_contract_view(pdl, contracts),
            pricing_option=pdl.pricing_option,
            has_consumption=pdl.has_consumption,
            has_production=pdl.has_production,
            is_active=pdl.is_active,
            oldest_available_data_date=pdl.oldest_available_data_date,
            activation_date=pdl.activation_date,
            linked_production_pdl_id=pdl.linked_production_pdl_id,
            shared_owner_email=pdl.shared_owner_email,
            selected_offer_id=pdl.selected_offer_id,
        )
        for pdl in pdls
    ]

    return APIResponse(success=True, data=[pdl.model_dump() for pdl in pdl_responses])


@router.post("", response_model=APIResponse, status_code=status.HTTP_201_CREATED)
async def create_pdl(
    pdl_data: PDLCreate = Body(
        ...,
        openapi_examples={
            "standard": {
                "summary": "Standard PDL",
                "description": "Create a PDL with a standard 14-digit identifier",
                "value": {"usage_point_id": "12345678901234", "name": "Mon compteur principal"}
            },
            "secondary": {
                "summary": "Secondary PDL",
                "description": "Add a secondary property PDL",
                "value": {"usage_point_id": "98765432109876", "name": "Résidence secondaire"}
            }
        }
    ),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Add a new PDL to current user"""
    # Check if PDL already exists for this user
    result = await db.execute(
        select(PDL).where(PDL.user_id == current_user.id, PDL.usage_point_id == pdl_data.usage_point_id)
    )
    existing_pdl = result.scalar_one_or_none()

    if existing_pdl:
        return APIResponse(
            success=False, error=ErrorDetail(code="PDL_EXISTS", message="This PDL is already registered")
        )

    # Create PDL
    pdl = PDL(user_id=current_user.id, usage_point_id=pdl_data.usage_point_id, name=pdl_data.name)

    db.add(pdl)
    await db.commit()
    await db.refresh(pdl)

    # Try to fetch contract info from Enedis automatically
    try:
        token_result = await get_valid_token(pdl.usage_point_id, current_user, db)
        if isinstance(token_result, str):
            contract_data = await enedis_adapter.get_contract(pdl.usage_point_id, token_result)
            apply_contract_to_pdl(pdl, contract_data, log_prefix="[CREATE PDL]")

            # Detect PDL type (production and/or consumption) by testing Enedis endpoints
            from datetime import datetime, timedelta
            yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
            today = datetime.now().strftime("%Y-%m-%d")

            has_production = False
            has_consumption = False
            consumption_refused = production_refused = False

            # Test consumption endpoint
            try:
                consumption_test = await enedis_adapter.get_consumption_daily(
                    pdl.usage_point_id, yesterday, today, token_result
                )
                if consumption_test and "grandeur" in consumption_test:
                    has_consumption = True
                    log_with_pdl("info", pdl.usage_point_id, "[CREATE PDL] HAS CONSUMPTION (endpoint responded)")
            except Exception as e:
                # Refus de quota ou file pleine (MED-176) : sonde sans verdict, pas « conso absente »
                consumption_refused = enedis_refusal_status(e) == 429
                logger.info(f"[CREATE PDL] Consumption endpoint failed: {str(e)}")

            # Test production endpoint
            try:
                production_test = await enedis_adapter.get_production_daily(
                    pdl.usage_point_id, yesterday, today, token_result
                )
                if production_test and "grandeur" in production_test:
                    has_production = True
                    log_with_pdl("info", pdl.usage_point_id, "[CREATE PDL] HAS PRODUCTION (endpoint responded)")
            except Exception as e:
                # Refus de quota ou file pleine (MED-176) : sonde sans verdict, pas « prod absente »
                production_refused = enedis_refusal_status(e) == 429
                logger.info(f"[CREATE PDL] Production endpoint failed: {str(e)}")

            # Sonde refusée par le quota ou la file (MED-176) : on garde la valeur enregistrée de cette mesure
            if consumption_refused:
                has_consumption = pdl.has_consumption
            if production_refused:
                has_production = pdl.has_production

            # Set PDL type based on test results
            pdl.has_consumption = has_consumption
            pdl.has_production = has_production

            if has_consumption and has_production:
                logger.info("[CREATE PDL] Set PDL type: BOTH consumption and production")
            elif has_production:
                logger.info("[CREATE PDL] Set PDL type: PRODUCTION only")
            elif has_consumption:
                logger.info("[CREATE PDL] Set PDL type: CONSUMPTION only")
            else:
                # Default to consumption if neither worked (consent might be missing)
                pdl.has_consumption = True
                pdl.has_production = False
                logger.warning("[CREATE PDL] Could not detect PDL type, defaulting to CONSUMPTION")

            await db.commit()
            await db.refresh(pdl)
    except Exception as e:
        # Don't fail PDL creation if contract fetch fails
        logger.warning(f"[CREATE PDL] Could not fetch contract info: {e}")

    pdl_response = PDLResponse(
        id=pdl.id,
        usage_point_id=pdl.usage_point_id,
        name=pdl.name,
        created_at=pdl.created_at,
        subscribed_power=pdl.subscribed_power,
        offpeak_hours=pdl.offpeak_hours,
        pricing_option=pdl.pricing_option,
        has_consumption=pdl.has_consumption,
        has_production=pdl.has_production,
        is_active=pdl.is_active,
        oldest_available_data_date=pdl.oldest_available_data_date,
        activation_date=pdl.activation_date,
        linked_production_pdl_id=pdl.linked_production_pdl_id,
        shared_owner_email=pdl.shared_owner_email,
        selected_offer_id=pdl.selected_offer_id,
    )

    return APIResponse(success=True, data=pdl_response.model_dump())


@router.get("/{pdl_id}", response_model=APIResponse)
async def get_pdl(
    pdl_id: str = Path(
        ...,
        description="PDL ID (UUID)",
        openapi_examples={
            "example_uuid": {"summary": "Example UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}
        }
    ),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Get a specific PDL"""
    result = await db.execute(select(PDL).where(PDL.id == pdl_id, PDL.user_id == current_user.id))
    pdl = result.scalar_one_or_none()

    if not pdl:
        return APIResponse(success=False, error=ErrorDetail(code="PDL_NOT_FOUND", message="PDL not found"))

    contracts = await _enedis_contracts(db, [pdl.usage_point_id])
    pdl_response = PDLResponse(
        id=pdl.id,
        usage_point_id=pdl.usage_point_id,
        name=pdl.name,
        created_at=pdl.created_at,
        display_order=pdl.display_order,
        subscribed_power=pdl.subscribed_power,
        **_contract_view(pdl, contracts),
        pricing_option=pdl.pricing_option,
        has_consumption=pdl.has_consumption,
        has_production=pdl.has_production,
        is_active=pdl.is_active,
        oldest_available_data_date=pdl.oldest_available_data_date,
        activation_date=pdl.activation_date,
        linked_production_pdl_id=pdl.linked_production_pdl_id,
        shared_owner_email=pdl.shared_owner_email,
        selected_offer_id=pdl.selected_offer_id,
    )

    return APIResponse(success=True, data=pdl_response.model_dump())


@router.delete("/{pdl_id}", response_model=APIResponse)
async def delete_pdl(
    pdl_id: str = Path(..., description="PDL ID (UUID)", openapi_examples={"example_uuid": {"summary": "Example UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}}),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Delete a PDL"""
    result = await db.execute(select(PDL).where(PDL.id == pdl_id, PDL.user_id == current_user.id))
    pdl = result.scalar_one_or_none()

    if not pdl:
        return APIResponse(success=False, error=ErrorDetail(code="PDL_NOT_FOUND", message="PDL not found"))

    await db.delete(pdl)
    await db.commit()

    return APIResponse(success=True, data={"message": "PDL deleted successfully"})


@router.patch("/{pdl_id}/name", response_model=APIResponse)
async def update_pdl_name(
    pdl_id: str = Path(..., description="PDL ID (UUID)", openapi_examples={"example_uuid": {"summary": "Example UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}}),
    name_data: PDLUpdateName = Body(..., openapi_examples={"update_name": {"summary": "Update name", "value": {"name": "Nouveau nom de compteur"}}}),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Update PDL custom name"""
    result = await db.execute(select(PDL).where(PDL.id == pdl_id, PDL.user_id == current_user.id))
    pdl = result.scalar_one_or_none()

    if not pdl:
        return APIResponse(success=False, error=ErrorDetail(code="PDL_NOT_FOUND", message="PDL not found"))

    pdl.name = name_data.name

    await db.commit()
    await db.refresh(pdl)

    return APIResponse(
        success=True,
        data={
            "id": pdl.id,
            "usage_point_id": pdl.usage_point_id,
            "name": pdl.name,
        },
    )


@router.patch("/{pdl_id}/type", response_model=APIResponse)
async def update_pdl_type(
    pdl_id: str = Path(..., description="PDL ID (UUID)", openapi_examples={"example_uuid": {"summary": "Example UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}}),
    type_data: PDLUpdateType = Body(..., openapi_examples={
        "consumption_only": {"summary": "Consumption only", "value": {"has_consumption": True, "has_production": False}},
        "production_only": {"summary": "Production only", "value": {"has_consumption": False, "has_production": True}},
        "both": {"summary": "Both consumption and production", "value": {"has_consumption": True, "has_production": True}}
    }),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Update PDL type (consumption and/or production)"""
    result = await db.execute(select(PDL).where(PDL.id == pdl_id, PDL.user_id == current_user.id))
    pdl = result.scalar_one_or_none()

    if not pdl:
        return APIResponse(success=False, error=ErrorDetail(code="PDL_NOT_FOUND", message="PDL not found"))

    pdl.has_consumption = type_data.has_consumption
    pdl.has_production = type_data.has_production

    await db.commit()
    await db.refresh(pdl)

    return APIResponse(
        success=True,
        data={
            "id": pdl.id,
            "usage_point_id": pdl.usage_point_id,
            "has_consumption": pdl.has_consumption,
            "has_production": pdl.has_production,
        },
    )


@router.patch("/{pdl_id}/active", response_model=APIResponse)
async def toggle_pdl_active(
    pdl_id: str = Path(..., description="PDL ID (UUID)", openapi_examples={"example_uuid": {"summary": "Example UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}}),
    active_data: PDLUpdateActive = Body(..., openapi_examples={
        "activate": {"summary": "Activate PDL", "value": {"is_active": True}},
        "deactivate": {"summary": "Deactivate PDL", "value": {"is_active": False}}
    }),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Toggle PDL active/inactive status"""
    result = await db.execute(select(PDL).where(PDL.id == pdl_id, PDL.user_id == current_user.id))
    pdl = result.scalar_one_or_none()

    if not pdl:
        return APIResponse(success=False, error=ErrorDetail(code="PDL_NOT_FOUND", message="PDL not found"))

    pdl.is_active = active_data.is_active

    await db.commit()
    await db.refresh(pdl)

    return APIResponse(
        success=True,
        data={
            "id": pdl.id,
            "usage_point_id": pdl.usage_point_id,
            "is_active": pdl.is_active,
        },
    )


@router.patch("/{pdl_id}/pricing-option", response_model=APIResponse)
async def update_pdl_pricing_option(
    pdl_id: str = Path(..., description="PDL ID (UUID)", openapi_examples={"example_uuid": {"summary": "Example UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}}),
    pricing_data: PDLUpdatePricingOption = Body(..., openapi_examples={
        "base": {"summary": "Tarif Base", "value": {"pricing_option": "BASE"}},
        "hc_hp": {"summary": "Heures Creuses / Heures Pleines", "value": {"pricing_option": "HC_HP"}},
        "tempo": {"summary": "Tarif Tempo", "value": {"pricing_option": "TEMPO"}},
        "ejp": {"summary": "Effacement Jour de Pointe", "value": {"pricing_option": "EJP"}},
        "hc_weekend": {"summary": "HC Nuit & Week-end", "value": {"pricing_option": "HC_WEEKEND"}},
        "clear": {"summary": "Remove pricing option", "value": {"pricing_option": None}}
    }),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """
    Update PDL pricing option (tariff type).

    Available options:
    - **BASE**: Single price 24/7
    - **HC_HP**: Off-peak hours (Heures Creuses) / Peak hours (Heures Pleines)
    - **TEMPO**: 6-tier pricing based on day color (blue/white/red) and period (HC/HP)
    - **EJP**: Peak Day Curtailment (22 expensive days per year)
    - **HC_WEEKEND**: Off-peak hours extended to weekends
    """
    result = await db.execute(select(PDL).where(PDL.id == pdl_id, PDL.user_id == current_user.id))
    pdl = result.scalar_one_or_none()

    if not pdl:
        return APIResponse(success=False, error=ErrorDetail(code="PDL_NOT_FOUND", message="PDL not found"))

    # Validate pricing option if provided
    valid_options = ["BASE", "HC_HP", "TEMPO", "EJP", "HC_WEEKEND"]
    if pricing_data.pricing_option is not None and pricing_data.pricing_option not in valid_options:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="INVALID_PRICING_OPTION",
                message=f"Invalid pricing option. Must be one of: {', '.join(valid_options)}"
            )
        )

    pdl.pricing_option = pricing_data.pricing_option

    await db.commit()
    await db.refresh(pdl)

    return APIResponse(
        success=True,
        data={
            "id": pdl.id,
            "usage_point_id": pdl.usage_point_id,
            "pricing_option": pdl.pricing_option,
        },
    )


@router.patch("/{pdl_id}/selected-offer", response_model=APIResponse)
async def update_pdl_selected_offer(
    pdl_id: str = Path(..., description="PDL ID (UUID)", openapi_examples={"example_uuid": {"summary": "Example UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}}),
    offer_data: PDLUpdateSelectedOffer = Body(..., openapi_examples={
        "select_offer": {"summary": "Select an energy offer", "value": {"selected_offer_id": "550e8400-e29b-41d4-a716-446655440001"}},
        "clear": {"summary": "Remove selected offer", "value": {"selected_offer_id": None}}
    }),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """
    Update PDL selected energy offer.

    This endpoint allows you to select an energy offer for a PDL.
    When an offer is selected, the PDL's pricing_option will be automatically
    updated to match the offer's offer_type. Client mode only: a single-price offer of the
    catalogue keeps the off-peak or Tempo option given by the gateway.

    Set `selected_offer_id` to `null` to remove the selection (client mode: the PDL gets back the
    option given by the gateway).
    """
    result = await db.execute(select(PDL).where(PDL.id == pdl_id, PDL.user_id == current_user.id))
    pdl = result.scalar_one_or_none()

    if not pdl:
        return APIResponse(success=False, error=ErrorDetail(code="PDL_NOT_FOUND", message="PDL not found"))

    # If clearing the selection
    if offer_data.selected_offer_id is None:
        if settings.CLIENT_MODE and pdl.selected_offer_id:
            from ..services.sync import restore_gateway_option

            restore_gateway_option(pdl)
        pdl.selected_offer_id = None
        await db.commit()
        await db.refresh(pdl)

        return APIResponse(
            success=True,
            data={
                "id": pdl.id,
                "usage_point_id": pdl.usage_point_id,
                "selected_offer_id": None,
                "pricing_option": pdl.pricing_option,
            },
        )

    # L'offre doit exister ; une offre obsolète (inactive) reste sélectionnable : le sélecteur
    # les propose (« Afficher les offres obsolètes ») et le calcul des coûts ne dépend pas de is_active
    offer_result = await db.execute(select(EnergyOffer).where(EnergyOffer.id == offer_data.selected_offer_id))
    offer = offer_result.scalar_one_or_none()

    if not offer:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="OFFER_NOT_FOUND", message="Energy offer not found")
        )

    # Update PDL with selected offer and sync pricing_option
    if settings.CLIENT_MODE and not has_periods(offer.offer_type) and not is_custom_provider(offer.provider_id):
        from ..services.sync import option_after_base_offer

        previous = await db.get(EnergyOffer, pdl.selected_offer_id) if pdl.selected_offer_id else None
        pdl.pricing_option = option_after_base_offer(pdl, previous.offer_type if previous else None, offer.offer_type)
    else:
        pdl.pricing_option = offer.offer_type
    pdl.selected_offer_id = offer.id

    await db.commit()
    await db.refresh(pdl)

    return APIResponse(
        success=True,
        data={
            "id": pdl.id,
            "usage_point_id": pdl.usage_point_id,
            "selected_offer_id": pdl.selected_offer_id,
            "pricing_option": pdl.pricing_option,
        },
    )


@router.patch("/{pdl_id}/link-production", response_model=APIResponse)
async def link_production_pdl(
    pdl_id: str = Path(..., description="PDL ID (UUID) of the consumption PDL", openapi_examples={"example_uuid": {"summary": "Example UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}}),
    link_data: PDLLinkProduction = Body(..., openapi_examples={
        "link": {"summary": "Link to production PDL", "value": {"linked_production_pdl_id": "550e8400-e29b-41d4-a716-446655440001"}},
        "unlink": {"summary": "Unlink production PDL", "value": {"linked_production_pdl_id": None}}
    }),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """
    Link a production PDL to a consumption PDL for combined graphs.

    This endpoint allows you to associate a production PDL with a consumption PDL.
    Once linked, you can create combined visualizations showing both consumption and production data.

    **Validation rules:**
    - The consumption PDL (pdl_id) must have `has_consumption=True`
    - The production PDL (linked_production_pdl_id) must have `has_production=True`
    - Both PDLs must belong to the same user
    - Set `linked_production_pdl_id` to `null` to unlink
    """
    # Get the consumption PDL
    result = await db.execute(select(PDL).where(PDL.id == pdl_id, PDL.user_id == current_user.id))
    consumption_pdl = result.scalar_one_or_none()

    if not consumption_pdl:
        return APIResponse(success=False, error=ErrorDetail(code="PDL_NOT_FOUND", message="Consumption PDL not found"))

    # Validate that this PDL has consumption
    if not consumption_pdl.has_consumption:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="INVALID_PDL_TYPE",
                message="This PDL does not have consumption data. Only consumption PDLs can be linked to production PDLs."
            )
        )

    # If unlinking (None), just clear the link
    if link_data.linked_production_pdl_id is None:
        consumption_pdl.linked_production_pdl_id = None
        await db.commit()
        await db.refresh(consumption_pdl)

        return APIResponse(
            success=True,
            data={
                "id": consumption_pdl.id,
                "usage_point_id": consumption_pdl.usage_point_id,
                "linked_production_pdl_id": None,
                "message": "Production PDL unlinked successfully"
            },
        )

    # If linking, validate the production PDL
    result = await db.execute(
        select(PDL).where(PDL.id == link_data.linked_production_pdl_id, PDL.user_id == current_user.id)
    )
    production_pdl = result.scalar_one_or_none()

    if not production_pdl:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="PDL_NOT_FOUND", message="Production PDL not found")
        )

    # Validate that the target PDL has production
    if not production_pdl.has_production:
        return APIResponse(
            success=False,
            error=ErrorDetail(
                code="INVALID_PDL_TYPE",
                message="The target PDL does not have production data. Please select a PDL with production capability."
            )
        )

    # Prevent linking a PDL to itself
    if consumption_pdl.id == production_pdl.id:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="INVALID_LINK", message="Cannot link a PDL to itself")
        )

    # Set the link
    consumption_pdl.linked_production_pdl_id = production_pdl.id

    await db.commit()
    await db.refresh(consumption_pdl)

    return APIResponse(
        success=True,
        data={
            "id": consumption_pdl.id,
            "usage_point_id": consumption_pdl.usage_point_id,
            "linked_production_pdl_id": consumption_pdl.linked_production_pdl_id,
            "linked_production_pdl_name": production_pdl.name or production_pdl.usage_point_id,
            "message": "Production PDL linked successfully"
        },
    )


async def _update_contract_in_client(
    db: AsyncSession, query: Select[tuple[PDL]], pdl_id: str, contract_data: PDLUpdateContract
) -> PDL | None:
    """Mode client (MED-294) : la passerelle d'abord, puis le PDL local, une saisie à la fois par PDL.

    Une saisie gardée en local seulement serait écrasée par la synchro suivante. None : PDL supprimé entre-temps.
    """
    # Import tardif : le service charge la synchro du client, inutile en mode serveur
    from ..services.gateway_contract import contract_locks

    await db.commit()  # pas de transaction ouverte pendant l'attente ni l'appel : SQLite resterait verrouillée
    async with contract_locks[pdl_id]:
        pdl = await _save_contract_on_gateway(db, query.execution_options(populate_existing=True), contract_data)
        await db.commit()
        return pdl


async def _save_contract_on_gateway(
    db: AsyncSession, query: Select[tuple[PDL]], contract_data: PDLUpdateContract
) -> PDL | None:
    """Envoie la saisie, puis pose sur le PDL local ce que la passerelle a gardé ; l'appelant commite."""
    from ..adapters.myelectricaldata import get_med_adapter
    from ..services import gateway_contract as gateway

    pdl = (await db.execute(query)).scalar_one_or_none()
    if pdl is None:
        return None
    changes = gateway.contract_changes(
        pdl.subscribed_power, pdl.offpeak_hours, contract_data.subscribed_power, contract_data.offpeak_hours
    )
    changes = gateway.keep_values(changes, contract_data.keep, pdl.subscribed_power, pdl.offpeak_hours)
    if not changes:
        return pdl

    remote = None
    if pdl.shared_owner_id is not None:
        if gateway.changes_shared_contract(changes):
            raise HTTPException(
                status_code=403,
                detail="PDL partagé : la puissance et les heures creuses habituelles se modifient "
                "dans le compte de son propriétaire",
            )
        # Saisons et jours entièrement creux : saisie propre à ce client. La synchro la conserve tant que le
        # propriétaire n'en a pas réglé de son côté, sinon les siens la remplacent.
        changes = gateway.complete(changes, {}, pdl.subscribed_power, pdl.offpeak_hours)
    else:
        usage_point_id, local_offpeak = pdl.usage_point_id, pdl.offpeak_hours
        enedis = (await _enedis_contracts(db, [usage_point_id])).get(usage_point_id, (None, None))
        marks = gateway.marks_of(changes, *enedis)
        await db.commit()  # termine la lecture ci-dessus avant l'appel
        try:
            changes, remote = await gateway.push_contract(
                get_med_adapter(), usage_point_id, changes, marks, local_offpeak
            )
        except gateway.ContractUpdateError as e:
            log_with_pdl("warning", usage_point_id, f"Contrat non modifié : {e.message} [{e.__cause__}]")
            raise HTTPException(status_code=e.status_code, detail=e.message) from e
        # Une synchro a pu passer pendant l'appel : repartir de la ligne en base
        refreshed = (await db.execute(query)).scalar_one_or_none()
        if refreshed is None:
            return None
        pdl = refreshed

    power, offpeak = gateway.merge_contract(pdl.subscribed_power, pdl.offpeak_hours, changes, remote)
    pdl.subscribed_power = power
    pdl.offpeak_hours = offpeak
    return pdl


@router.patch("/{pdl_id}/contract", response_model=APIResponse)
async def update_pdl_contract(
    pdl_id: str = Path(..., description="PDL ID (UUID)", openapi_examples={"example_uuid": {"summary": "Example UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}}),
    contract_data: PDLUpdateContract = Body(
        ...,
        openapi_examples={
            "update_power": {
                "summary": "Update subscribed power",
                "value": {"subscribed_power": 6, "offpeak_hours": None}
            },
            "update_offpeak": {
                "summary": "Update off-peak hours",
                "value": {"subscribed_power": None, "offpeak_hours": {"default": "22h30-06h30"}}
            },
            "update_both": {
                "summary": "Update both",
                "value": {"subscribed_power": 9, "offpeak_hours": {"default": "02h00-07h00"}}
            }
        }
    ),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Update PDL contract information (subscribed power and offpeak hours).

    A changed value is remembered as entered by the user, with its date, so that client exports follow it instead
    of the contract read from Enedis. `keep` does the same for the value already in place.

    Client mode: the change is saved on the gateway first, then locally once the gateway has accepted it.
    """
    query = select(PDL).where(PDL.id == pdl_id, PDL.user_id == current_user.id)
    pdl = (await db.execute(query)).scalar_one_or_none()

    if not pdl:
        return APIResponse(success=False, error=ErrorDetail(code="PDL_NOT_FOUND", message="PDL not found"))

    if settings.CLIENT_MODE:
        pdl = await _update_contract_in_client(db, query, pdl_id, contract_data)
        if not pdl:
            return APIResponse(success=False, error=ErrorDetail(code="PDL_NOT_FOUND", message="PDL not found"))
    else:
        pdl.subscribed_power, pdl.offpeak_hours = save_on_account(
            pdl.subscribed_power,
            pdl.offpeak_hours,
            contract_data.subscribed_power,
            contract_data.offpeak_hours,
            contract_data.keep,
        )

    await db.commit()
    await db.refresh(pdl)

    return APIResponse(
        success=True,
        data={
            "id": pdl.id,
            "usage_point_id": pdl.usage_point_id,
            "subscribed_power": pdl.subscribed_power,
            **_contract_view(pdl, await _enedis_contracts(db, [pdl.usage_point_id])),
        },
    )


@router.patch("/reorder", response_model=APIResponse)
async def reorder_pdls(
    order_data: PDLUpdateOrder = Body(
        ...,
        openapi_examples={
            "reorder_example": {
                "summary": "Reorder PDLs",
                "description": "Update display order for multiple PDLs",
                "value": {
                    "pdl_orders": [
                        {"id": "550e8400-e29b-41d4-a716-446655440000", "order": 0},
                        {"id": "550e8400-e29b-41d4-a716-446655440001", "order": 1}
                    ]
                }
            }
        }
    ),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Update display order for multiple PDLs"""
    for item in order_data.pdl_orders:
        result = await db.execute(select(PDL).where(PDL.id == item.id, PDL.user_id == current_user.id))
        pdl = result.scalar_one_or_none()

        if pdl:
            pdl.display_order = item.order

    await db.commit()

    return APIResponse(success=True, data={"message": "PDL order updated successfully"})


def _pdl_linked_elsewhere() -> APIResponse:
    """PRM déjà rattaché à un AUTRE compte : jamais déplacé, et le compte n'est pas nommé."""
    return APIResponse(
        success=False,
        error=ErrorDetail(
            code="PDL_LINKED_ELSEWHERE",
            message="Ce PDL est déjà rattaché à un autre compte. Il faut d'abord le retirer de ce compte.",
        ),
    )


def _enedis_api_not_subscribed(error: BaseException) -> bool:
    """403 de la passerelle d'API d'Enedis : l'application n'est pas souscrite à l'API (fault 900908).

    Refus de l'application, pas du PRM : il ne dit rien du consentement (docs data-connect-2026, pièges).
    """
    current: BaseException | None = error
    while current is not None:
        if isinstance(current, httpx.HTTPStatusError):
            if current.response.status_code != 403:
                return False
            body = current.response.text.lower()
            return "900908" in body or "subscription validation" in body
        current = current.__cause__
    return False


def _consent_probe_error(error: BaseException) -> ErrorDetail:
    """Classer l'échec de la lecture du contrat : consentement absent ou Enedis indisponible.

    429 (quota Enedis ou refus local, MED-176) et 401 (jeton de l'application refusé) ne disent rien du
    consentement : indisponible. 403 « API non souscrite » (900908) : refus de l'application, à part.
    Les autres 4xx (403, 404...) valent « aucun consentement pour ce PRM ».
    5xx, délai dépassé, erreur sans statut HTTP : indisponible.
    """
    if _enedis_api_not_subscribed(error):
        return ErrorDetail(
            code="ENEDIS_API_NOT_SUBSCRIBED",
            message=(
                "Enedis refuse l'accès de l'application à l'API du contrat (HTTP 403, API non souscrite). "
                "Le consentement n'est pas en cause : la souscription de l'application est à corriger."
            ),
        )
    status_code = 429 if enedis_refusal_status(error) == 429 else enedis_http_status(error)
    if status_code is not None and 400 <= status_code < 500 and status_code not in (401, 429):
        return ErrorDetail(
            code="CONSENT_NOT_FOUND",
            message=(
                f"Enedis ne trouve aucun consentement valide pour ce PDL (HTTP {status_code}). "
                "Le titulaire doit d'abord donner son consentement à MyElectricalData."
            ),
        )
    return ErrorDetail(
        code="ENEDIS_UNAVAILABLE",
        message="Enedis n'a pas pu vérifier le consentement pour le moment. Réessayez plus tard.",
    )


async def _probe_consent(usage_point_id: str, db: AsyncSession) -> dict | ErrorDetail:
    """Lire le contrat du PRM avec le jeton de l'application : contrat agrégé, ou erreur classée.

    Un seul appel Enedis (le contrat sert ensuite au PDL créé). L'identité du titulaire n'est ni demandée ni
    gardée : get_contract la retire de la situation contractuelle.
    """
    token = await get_global_client_token(db)
    if not isinstance(token, str):
        return ErrorDetail(
            code="ENEDIS_UNAVAILABLE",
            message="Enedis n'a pas pu vérifier le consentement pour le moment. Réessayez plus tard.",
        )
    try:
        return await enedis_adapter.get_contract(usage_point_id, token)
    except Exception as e:
        detail = _consent_probe_error(e)
        log_with_pdl("warning", usage_point_id, f"[ADMIN ADD PDL] Sonde du consentement : {detail.code} ({e})")
        return detail


@router.post("/admin/add", response_model=APIResponse, status_code=status.HTTP_201_CREATED)
async def admin_add_pdl(
    pdl_data: AdminPDLCreate = Body(
        ...,
        openapi_examples={
            "admin_create": {
                "summary": "Admin create PDL",
                "description": "Admin creates PDL for a user",
                "value": {
                    "user_email": "user@example.com",
                    "usage_point_id": "12345678901234",
                    "name": "PDL créé par admin"
                }
            }
        }
    ),
    current_user: User = Depends(require_permission('users')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Admin-only: rattacher un PDL à un compte (permission users).

    Cas d'usage (issue #273, MED-210) : consentement créé chez Enedis sans retour vers la passerelle. Le PRM n'est
    créé que si Enedis rend son contrat avec le jeton de l'application (preuve du consentement), sauf
    skip_consent_check. Un PRM déjà rattaché à un compte n'est jamais déplacé.
    """
    usage_point_id = pdl_data.usage_point_id

    # Find target user by email
    result = await db.execute(select(User).where(User.email == pdl_data.user_email))
    target_user = result.scalar_one_or_none()

    if not target_user:
        return APIResponse(
            success=False,
            error=ErrorDetail(code="USER_NOT_FOUND", message=f"User with email {pdl_data.user_email} not found")
        )
    # Copié avant tout commit : un objet expiré se rechargerait paresseusement (interdit en async)
    target_user_id = target_user.id

    # PRM unique sur toute la base : contrôlé AVANT la sonde, pour ne pas dépenser d'appel Enedis (MED-176)
    result = await db.execute(select(PDL.user_id).where(PDL.usage_point_id == usage_point_id))
    owner_id = result.scalar_one_or_none()
    if owner_id == target_user_id:
        return APIResponse(
            success=False, error=ErrorDetail(code="PDL_EXISTS", message="This PDL is already registered for this user")
        )
    if owner_id is not None:
        return _pdl_linked_elsewhere()

    contract_data: dict | None = None
    probe = await _probe_consent(usage_point_id, db)
    if isinstance(probe, ErrorDetail):
        if not pdl_data.skip_consent_check:
            return APIResponse(success=False, error=probe)
        log_with_pdl("warning", usage_point_id, f"[ADMIN ADD PDL] Contrôle du consentement ignoré ({probe.code})")
    else:
        contract_data = probe

    pdl = PDL(user_id=target_user_id, usage_point_id=usage_point_id, name=pdl_data.name)
    if contract_data is not None:
        parsed = apply_contract_to_pdl(pdl, contract_data, log_prefix="[ADMIN ADD PDL]")
        # Contrat d'injection : PDL en production aussi, sans quoi la synchro ignore sa production
        if parsed["has_production"]:
            pdl.has_production = True

    db.add(pdl)
    try:
        await db.commit()
    except IntegrityError:
        # Course : le même PRM a été rattaché entre le contrôle et l'écriture
        await db.rollback()
        return _pdl_linked_elsewhere()
    await db.refresh(pdl)
    log_with_pdl("info", usage_point_id, f"[ADMIN ADD PDL] Rattaché par l'admin {current_user.id}")

    pdl_response = PDLResponse(
        id=pdl.id,
        usage_point_id=pdl.usage_point_id,
        name=pdl.name,
        created_at=pdl.created_at,
        subscribed_power=pdl.subscribed_power,
        offpeak_hours=pdl.offpeak_hours,
        pricing_option=pdl.pricing_option,
        has_consumption=pdl.has_consumption,
        has_production=pdl.has_production,
        is_active=pdl.is_active,
        oldest_available_data_date=pdl.oldest_available_data_date,
        activation_date=pdl.activation_date,
        linked_production_pdl_id=pdl.linked_production_pdl_id,
        shared_owner_email=pdl.shared_owner_email,
        selected_offer_id=pdl.selected_offer_id,
    )

    return APIResponse(success=True, data=pdl_response.model_dump())


@router.post("/{pdl_id}/fetch-contract", response_model=APIResponse)
async def fetch_contract_from_enedis(
    pdl_id: str = Path(..., description="PDL ID (UUID)", openapi_examples={"example_uuid": {"summary": "Example UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Fetch contract information from Enedis API and update PDL"""
    result = await db.execute(select(PDL).where(PDL.id == pdl_id, PDL.user_id == current_user.id))
    pdl = result.scalar_one_or_none()

    if not pdl:
        return APIResponse(success=False, error=ErrorDetail(code="PDL_NOT_FOUND", message="PDL not found"))

    # Get access token
    token_result = await get_valid_token(pdl.usage_point_id, current_user, db)
    if not isinstance(token_result, str):
        return APIResponse(
            success=False,
            error=ErrorDetail(code="ACCESS_DENIED", message="Cannot access Enedis API. Please verify consent."),
        )

    try:
        # Fetch contract data from Enedis (Data Connect 2026, contrat agrégé)
        contract_data = await enedis_adapter.get_contract(pdl.usage_point_id, token_result)
        apply_contract_to_pdl(pdl, contract_data, log_prefix="[FETCH CONTRACT]")

        # Detect PDL type (production and/or consumption) by testing Enedis endpoints
        from datetime import datetime, timedelta
        yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
        today = datetime.now().strftime("%Y-%m-%d")

        has_production = False
        has_consumption = False
        consumption_refused = production_refused = False

        # Test consumption endpoint
        try:
            consumption_test = await enedis_adapter.get_consumption_daily(
                pdl.usage_point_id, yesterday, today, token_result
            )
            if consumption_test and "grandeur" in consumption_test:
                has_consumption = True
                log_with_pdl("info", pdl.usage_point_id, "[FETCH CONTRACT] HAS CONSUMPTION (endpoint responded)")
        except Exception as e:
            # Refus de quota ou file pleine (MED-176) : sonde sans verdict, pas « conso absente »
            consumption_refused = enedis_refusal_status(e) == 429
            logger.info(f"[FETCH CONTRACT] Consumption endpoint failed: {str(e)}")

        # Test production endpoint
        try:
            production_test = await enedis_adapter.get_production_daily(
                pdl.usage_point_id, yesterday, today, token_result
            )
            if production_test and "grandeur" in production_test:
                has_production = True
                log_with_pdl("info", pdl.usage_point_id, "[FETCH CONTRACT] HAS PRODUCTION (endpoint responded)")
        except Exception as e:
            # Refus de quota ou file pleine (MED-176) : sonde sans verdict, pas « prod absente »
            production_refused = enedis_refusal_status(e) == 429
            logger.info(f"[FETCH CONTRACT] Production endpoint failed: {str(e)}")

        # Sonde refusée par le quota ou la file (MED-176) : on garde la valeur enregistrée de cette mesure
        if consumption_refused:
            has_consumption = pdl.has_consumption
        if production_refused:
            has_production = pdl.has_production

        # Set PDL type based on test results
        # A PDL can have consumption, production, or both
        pdl.has_consumption = has_consumption
        pdl.has_production = has_production

        if has_consumption and has_production:
            logger.info("[FETCH CONTRACT] Set PDL type: BOTH consumption and production")
        elif has_production:
            logger.info("[FETCH CONTRACT] Set PDL type: PRODUCTION only")
        elif has_consumption:
            logger.info("[FETCH CONTRACT] Set PDL type: CONSUMPTION only")
        else:
            # Default to consumption if neither worked (consent might be missing)
            pdl.has_consumption = True
            pdl.has_production = False
            logger.warning("[FETCH CONTRACT] Could not detect PDL type, defaulting to CONSUMPTION")

        await db.commit()
        await db.refresh(pdl)

        return APIResponse(
            success=True,
            data={
                "id": pdl.id,
                "usage_point_id": pdl.usage_point_id,
                "subscribed_power": pdl.subscribed_power,
                "offpeak_hours": pdl.offpeak_hours,
                "has_consumption": pdl.has_consumption,
                "has_production": pdl.has_production,
                "activation_date": pdl.activation_date.isoformat() if pdl.activation_date else None,
            },
        )

    except Exception as e:
        import traceback
        traceback.print_exc()
        return APIResponse(
            success=False,
            error=ErrorDetail(code="ENEDIS_ERROR", message=f"Failed to fetch contract data: {str(e)}"),
        )
