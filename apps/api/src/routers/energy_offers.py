from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status, Query, Path, Body, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select, func, text, update
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import date, datetime, timedelta, UTC
from ..models import PDL, User, EnergyProvider, EnergyOffer, OfferContribution, ContributionMessage
from ..models.database import async_session_maker, get_db
from ..schemas import APIResponse, EnergyOffersResponse, ErrorDetail
from ..middleware import get_current_user, get_role_name, require_permission, require_action, require_not_demo
from ..services import offer_list_cache
from ..services.email import email_service
from ..services.slack import slack_service
from ..services.offers import get_all_offer_types
from ..services.offer_grids import (
    PARIS as PARIS,
    PRICE_FIELDS as PRICE_FIELDS,
    end_of_day as end_of_day,
    paris_day as paris_day,
    same_price as same_price,
    start_of_day as start_of_day,
    to_price as to_price,
)
from ..services.offer_names import clean_offer_name
from ..services.offer_source import (
    NO_SOURCE,
    PriceSource,
    contribution_source_fields,
    edited_source,
    safe_offer_url as safe_offer_url,
)
from ..services.custom_offers import CUSTOM_PROVIDER_ID, apply_custom_prices, ensure_custom_provider, get_custom_offer
from ..services.price_scrapers.safe_download import AdresseRefuseeError, check_url
from ..services.price_update_service import PriceUpdateService
from ..utils.auth import is_searchable_text
from ..config import settings
import logging


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/energy", tags=["Energy Offers"])

# Attente maximale d'une contribution déjà prise par une autre décision (MED-312). Plus courte que
# DB_POOL_TIMEOUT : des décisions en attente ne privent pas les autres requêtes de connexion.
CONTRIBUTION_LOCK_WAIT_MS = 5000
CONTRIBUTION_LOCKED_MESSAGE = "Contribution en cours de traitement par une autre demande, réessayez dans quelques instants"
# query_canceled (statement_timeout) et lock_not_available (lock_timeout réglé sur le serveur)
LOCK_WAIT_EXPIRED = {"57014", "55P03"}


class ContributionLockedError(Exception):
    """Une autre décision tient encore la contribution après CONTRIBUTION_LOCK_WAIT_MS ; rien n'a été écrit."""


def contribution_locked_response() -> APIResponse:
    return APIResponse(success=False, error=ErrorDetail(code="CONTRIBUTION_LOCKED", message=CONTRIBUTION_LOCKED_MESSAGE))


@asynccontextmanager
async def bounded_lock_wait(db: AsyncSession) -> AsyncGenerator[None, None]:
    """Borne l'attente des verrous pris dans le bloc, puis rend son délai habituel à la transaction.

    statement_timeout et non lock_timeout, qui repart à zéro à chaque ligne d'un lot. Sans effet en SQLite.
    La session est annulée si le délai expire : ses objets ne sont plus lisibles ensuite.
    """
    if db.get_bind().dialect.name != "postgresql":
        yield
        return
    await db.execute(text(f"SET LOCAL statement_timeout = {int(CONTRIBUTION_LOCK_WAIT_MS)}"))
    try:
        yield
    except DBAPIError as e:
        if getattr(e.orig, "sqlstate", None) not in LOCK_WAIT_EXPIRED:
            raise
        await db.rollback()
        raise ContributionLockedError from e
    await db.execute(text("SET LOCAL statement_timeout TO DEFAULT"))


async def get_contribution_for_decision(db: AsyncSession, contribution_id: str) -> OfferContribution | None:
    """Contribution verrouillée jusqu'au commit : deux décisions simultanées passent l'une après l'autre (MED-312).

    populate_existing : le statut lu est celui de la base, pas celui d'un objet déjà chargé dans la session.
    """
    query = select(OfferContribution).where(OfferContribution.id == contribution_id)
    async with bounded_lock_wait(db):
        result = await db.execute(query.with_for_update().execution_options(populate_existing=True))
    return result.scalar_one_or_none()


async def lock_contributions(db: AsyncSession, contribution_ids: list) -> set[str]:
    """Verrouille un lot en une requête et rend les ids trouvés ; un id absent du résultat ne doit pas être traité.

    Verrous pris dans l'ordre des ids : deux lots qui se recoupent ne s'interbloquent pas. Un id illisible
    est écarté avant la requête, sinon son erreur annulerait tout le lot. Seuls les ids sont lus : relire
    ensuite chaque contribution avec populate_existing.

    SQLite n'a pas de verrou de ligne : la transaction d'écriture du lot est ouverte ici. Sans elle, libérer
    un point de sauvegarde vaut commit ; IMMEDIATE, car une écriture qui suit une lecture échoue sans attendre
    si une autre connexion a écrit entre les deux. Même borne d'attente que PostgreSQL.
    """
    ids = {i for i in contribution_ids if isinstance(i, str) and is_searchable_text(i)}
    if not ids:
        return set()
    if db.get_bind().dialect.name == "sqlite":
        usual_wait = await db.scalar(text("PRAGMA busy_timeout"))
        await db.execute(text(f"PRAGMA busy_timeout = {int(CONTRIBUTION_LOCK_WAIT_MS)}"))
        try:
            try:
                await db.execute(text("BEGIN IMMEDIATE"))
            finally:
                # Réglage de la connexion, pas de la transaction : à rendre avant son retour au pool
                await db.execute(text(f"PRAGMA busy_timeout = {int(usual_wait)}"))
        except OperationalError as e:
            if getattr(e.orig, "sqlite_errorname", None) != "SQLITE_BUSY":
                raise
            await db.rollback()
            raise ContributionLockedError from e
    query = select(OfferContribution.id).where(OfferContribution.id.in_(ids)).order_by(OfferContribution.id)
    async with bounded_lock_wait(db):
        result = await db.execute(query.with_for_update())
    return set(result.scalars())


class ContributionIgnoredError(Exception):
    """Contribution d'un lot à laisser telle quelle (inconnue, déjà traitée, sans fournisseur) : pas un échec."""


@dataclass(frozen=True)
class DecidedOffer:
    """Ce que les mails de décision citent d'une contribution, copié avant qu'un échec suivant du lot n'expire l'objet."""

    offer_name: str
    offer_type: str
    created_at: datetime | None


@dataclass
class BatchOutcome:
    """Bilan d'un lot, exact une fois le commit passé. `skipped` compte aussi les échecs, détaillés dans `errors`."""

    processed: int = 0
    skipped: int = 0
    errors: list[dict[str, str]] = field(default_factory=list)
    # Un seul mail par contributeur
    by_contributor: dict[str, tuple[User, list[DecidedOffer]]] = field(default_factory=dict)

    @property
    def message(self) -> str:
        message = f"{self.processed} contributions traitées"
        ignored = self.skipped - len(self.errors)
        if ignored > 0:
            s = "s" if ignored > 1 else ""
            message += f", {ignored} ignorée{s} (déjà traitée{s} ou invalide{s})"
        if self.errors:
            message += f", {len(self.errors)} en échec, toujours en attente"
        return message


async def decide_batch(
    db: AsyncSession,
    contribution_ids: list,
    locked_ids: set[str],
    decide: Callable[[OfferContribution], Awaitable[None]],
    log_prefix: str,
) -> BatchOutcome:
    """Applique `decide` à chaque contribution d'un lot verrouillé, sans commit.

    Un point de sauvegarde par contribution (MED-314) : son échec n'annule que ses écritures. Toute requête d'un
    élément y reste, lecture comprise : en PostgreSQL, une erreur SQL au dehors annule le lot entier et le commit
    n'écrit rien, sans erreur.

    Lève une erreur si un échec a emporté la transaction du lot (point de sauvegarde refusé, disque plein en
    SQLite, connexion perdue) : les contributions déjà comptées ne seraient pas écrites, l'appelant doit tout annuler.
    """
    outcome = BatchOutcome()
    to_decide = set(locked_ids)
    # Témoin de la transaction du lot : le libérer échoue si elle est perdue, en PostgreSQL comme en SQLite
    await db.execute(text("SAVEPOINT batch_alive"))
    for rank, contribution_id in enumerate(contribution_ids, 1):
        # Valeur reçue du client : recopiée seulement si la base la connaît, sinon son rang dans le lot (MED-331)
        known = isinstance(contribution_id, str) and contribution_id in locked_ids
        label = contribution_id if known else f"{rank}/{len(contribution_ids)}"
        try:
            async with db.begin_nested():
                contribution = None
                if isinstance(contribution_id, str) and contribution_id in to_decide:
                    # Un id répété n'est pas retenté : il serait compté en échec et traité à la fois
                    to_decide.remove(contribution_id)
                    query = select(OfferContribution).where(OfferContribution.id == contribution_id)
                    result = await db.execute(query.execution_options(populate_existing=True))
                    contribution = result.scalar_one_or_none()
                if not contribution:
                    raise ContributionIgnoredError("not found or repeated")
                if contribution.status != "pending":
                    raise ContributionIgnoredError(f"already reviewed (status: {contribution.status})")
                await decide(contribution)
                # get : pas de requête pour un contributeur déjà lu dans le lot, verrous tenus moins longtemps
                contributor = await db.get(User, contribution.contributor_user_id)
                offer = DecidedOffer(contribution.offer_name, contribution.offer_type, contribution.created_at)
        except ContributionIgnoredError as e:
            outcome.skipped += 1
            logger.warning(f"{log_prefix} Contribution {label} {e}")
            continue
        except Exception as e:
            logger.error(f"{log_prefix} Error processing contribution {label}: {str(e)}")
            outcome.errors.append({"contribution_id": contribution_id, "error": str(e) or type(e).__name__})
            outcome.skipped += 1
            await db.execute(text("RELEASE SAVEPOINT batch_alive"))
            await db.execute(text("SAVEPOINT batch_alive"))
            continue
        # Après la sortie du point de sauvegarde, qui envoie les écritures et peut encore échouer
        outcome.processed += 1
        if contributor:
            outcome.by_contributor.setdefault(str(contributor.id), (contributor, []))[1].append(offer)
    return outcome


def contribution_offer_url(contribution: OfferContribution, log_prefix: str) -> str | None:
    """URL de la contribution reportée sur l'offre, écartée (journalisée) si ce n'est pas du http(s)."""
    try:
        return safe_offer_url(contribution.price_sheet_url)
    except ValueError:
        logger.warning(f"{log_prefix} URL de grille écartée pour la contribution {contribution.id}")
        return None


def contribution_source(contribution: OfferContribution, sheet_url: str | None) -> PriceSource:
    """Lecture déclarée par la contribution ; sans adresse http(s) de fiche, aucune source"""
    if not sheet_url:
        return NO_SOURCE
    return PriceSource(sheet_url, contribution.source_read_on, contribution.source_sha256)


def parse_iso_datetime(value: str | None) -> datetime | None:
    """Date d'une contribution : une date seule vaut minuit à Paris, un instant ISO est gardé.

    Un instant sans fuseau est lu en UTC ; une valeur illisible rend None.
    """
    if not value:
        return None
    try:
        if len(value) == 10:
            return start_of_day(date.fromisoformat(value))
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except (ValueError, AttributeError, TypeError):
        return None


def parse_valid_to(raw: str) -> datetime:
    """valid_to d'une contribution : une date seule vaut jusqu'à la fin de ce jour, un instant ISO est gardé."""
    if len(raw) == 10:
        return end_of_day(date.fromisoformat(raw))
    value = datetime.fromisoformat(raw)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def deactivate_previous_offers(
    db: AsyncSession,
    provider_id: str,
    offer_type: str,
    offer_name: str,
    power_kva: int | None,
    valid_from: datetime
) -> int:
    """Clôt l'offre ouverte que remplace une nouvelle offre, à la veille de son début.

    Seule la même offre (même fournisseur, type, nom et puissance), ouverte et d'un jour de
    Paris strictement antérieur, est close : une grille du même jour de Paris n'est jamais un
    prédécesseur (minuit Paris et minuit UTC désignent le même jour), les autres offres du
    fournisseur, les puissances sœurs et une clôture déjà posée restent intactes. Les offres ne
    sont jamais supprimées pour conserver l'historique. Fin à la dernière seconde de la veille,
    jour de Paris (end_of_day) : la grille précédente couvre toute la veille sans trou.

    Args:
        db: Session de base de données
        provider_id: ID du fournisseur
        offer_type: Type d'offre (BASE, HC_HP, TEMPO, etc.)
        offer_name: Nom canonique de l'offre (sans la puissance)
        power_kva: Puissance de la nouvelle offre
        valid_from: Date de début de la nouvelle offre (sa veille devient valid_to de l'ancienne)

    Returns:
        Nombre d'offres désactivées
    """
    day = paris_day(valid_from)
    query = select(EnergyOffer).where(
        EnergyOffer.provider_id == provider_id,
        EnergyOffer.offer_type == offer_type,
        EnergyOffer.name == offer_name,
        EnergyOffer.power_kva.is_(None) if power_kva is None else EnergyOffer.power_kva == power_kva,
        EnergyOffer.valid_to.is_(None),  # Seulement les offres actives (sans date de fin)
        # Borne en UTC du jour de Paris : portable SQLite/Postgres, sans fonction date SQL
        EnergyOffer.valid_from.is_(None) | (EnergyOffer.valid_from < start_of_day(day)),
    )
    result = await db.execute(query)
    previous_offers = result.scalars().all()

    valid_to = end_of_day(day - timedelta(days=1))
    for offer in previous_offers:
        offer.valid_to = valid_to
        logger.info(f"[CONTRIBUTION] Désactivation offre: {offer.name} (id={offer.id}) - valid_to={valid_to}")

    return len(previous_offers)


def contribution_grids(contribution: OfferContribution) -> list[tuple[int | None, dict[str, Decimal | None]]]:
    """Grilles d'une contribution NEW_OFFER : (puissance, prix) par variante, ou une seule en legacy.

    Les prix d'une variante priment sur ceux de pricing_data, absent ou vide toléré. Tous sont lus
    en Decimal ici : un prix illisible lève ValueError avant la première écriture.
    """
    common = contribution.pricing_data or {}
    if contribution.power_variants:
        grids: list[tuple[int | None, dict[str, Decimal | None]]] = []
        for variant in contribution.power_variants:
            prices = {field: to_price(variant.get(field, common.get(field))) for field in PRICE_FIELDS}
            prices["subscription_price"] = to_price(variant.get("subscription_price"))
            grids.append((variant.get("power_kva"), prices))
        return grids
    prices = {field: to_price(common.get(field)) for field in PRICE_FIELDS}
    prices["subscription_price"] = to_price(common.get("subscription_price", 0))
    return [(contribution.power_kva, prices)]


async def find_same_day_offer(
    db: AsyncSession,
    provider_id: str,
    offer_type: str,
    offer_name: str,
    power_kva: int | None,
    valid_from: datetime,
    valid_to: datetime | None,
) -> EnergyOffer | None:
    """Grille de la même offre et puissance qui commence le même jour de Paris.

    Une grille courante (valid_to absent) ne se compare qu'aux grilles ouvertes. Une historique
    ne se compare qu'aux closes qui finissent le même jour de Paris : une autre fin est une autre
    période, jamais un doublon.
    """
    day = paris_day(valid_from)
    query = select(EnergyOffer).where(
        EnergyOffer.provider_id == provider_id,
        EnergyOffer.offer_type == offer_type,
        EnergyOffer.name == offer_name,
        EnergyOffer.power_kva.is_(None) if power_kva is None else EnergyOffer.power_kva == power_kva,
        EnergyOffer.valid_from >= start_of_day(day),
        EnergyOffer.valid_from < start_of_day(day + timedelta(days=1)),
    )
    if valid_to is None:
        query = query.where(EnergyOffer.valid_to.is_(None))
    else:
        end_day = paris_day(valid_to)
        query = query.where(
            EnergyOffer.valid_to >= start_of_day(end_day),
            EnergyOffer.valid_to < start_of_day(end_day + timedelta(days=1)),
        )
    # Verrouillée et relue : la source s'écrit d'après l'état réel, pas d'après une lecture périmée (MED-300)
    result = await db.execute(query.with_for_update().execution_options(populate_existing=True))
    return result.scalars().first()


async def propagate_offer_type(db: AsyncSession, offer_id: str, old_type: str | None, new_type: str | None) -> None:
    """Recale sur le nouveau type les PDL qui ont choisi l'offre et portent encore l'ancien (issue #256).

    Le choix d'une offre recopie son type dans pdls.pricing_option, que la passerelle sert à ses clients :
    sans cette propagation, corriger le type au catalogue laisse les PDL abonnés sur l'ancien.
    Un PDL passé à la main sur une autre option (ou sans option) n'est pas touché.
    """
    if new_type == old_type or old_type is None:
        return
    await db.execute(
        update(PDL)
        .where(PDL.selected_offer_id == offer_id, PDL.pricing_option == old_type)
        .values(pricing_option=new_type)
    )


# Options qui donnent au week-end un traitement propre (heures creuses ou prix week-end)
WEEKEND_OFFER_TYPES = frozenset({"HC_NUIT_WEEKEND", "HC_WEEKEND", "BASE_WEEKEND", "WEEKEND"})


async def check_weekend_family(db: AsyncSession, provider_id: str, name: str, offer_type: str | None) -> None:
    """Refuse une offre hors famille week-end sous un nom qui porte déjà une option week-end (issue #256).

    La clôture d'une grille (deactivate_previous_offers) filtre sur le type : une FlexiWatt Nuit & Week-end
    recontribuée en HC_HP ouvrirait une seconde grille courante, week-end en heures pleines, sans jamais
    clore celle en HC_NUIT_WEEKEND. BASE et HC_HP d'un même nom restent permis (norme du catalogue), comme
    deux options de la famille week-end (EDF Zen Week-End en HC_WEEKEND et BASE_WEEKEND).
    """
    if offer_type in WEEKEND_OFFER_TYPES:
        return
    result = await db.execute(
        select(EnergyOffer.offer_type).distinct().where(
            EnergyOffer.provider_id == provider_id,
            EnergyOffer.name == name,
            EnergyOffer.offer_type.in_(WEEKEND_OFFER_TYPES),
        )
    )
    existing = sorted(result.scalars().all())
    if existing:
        raise ValueError(
            f"L'offre « {name} » existe déjà en {', '.join(existing)} (option week-end) : "
            f"une contribution en {offer_type} la dédoublerait. Corriger le type de la contribution."
        )


async def apply_new_offer_contribution(
    contribution: OfferContribution, db: AsyncSession, provider_id: str, log_prefix: str
) -> None:
    """Applique une contribution NEW_OFFER / NEW_PROVIDER, puissance par puissance.

    - grille du même jour de Paris aux prix identiques : rien n'est créé, URL et source complétées si absentes ;
    - grille du même jour aux prix différents : prix, source, URL et price_updated_at mis à jour en place
      (id et PDL rattachés gardés, aucune clôture) ;
    - sinon : clôture de la grille précédente (sauf grille historique) puis création.

    Tout est lu et validé avant la première écriture.
    """
    pricing = contribution.pricing_data or {}
    valid_to_date = None
    valid_to_raw = pricing.get("valid_to")
    if valid_to_raw:
        try:
            if isinstance(valid_to_raw, str):
                valid_to_date = parse_valid_to(valid_to_raw)
        except (ValueError, TypeError):
            logger.warning(f"{log_prefix} Invalid valid_to format: {valid_to_raw}")
    historical = valid_to_date is not None
    valid_from = contribution.valid_from or datetime.now(UTC)
    name = clean_offer_name(contribution.offer_name)
    await check_weekend_family(db, provider_id, name, contribution.offer_type)
    grids = contribution_grids(contribution)
    sheet_url = contribution_offer_url(contribution, log_prefix)
    source = contribution_source(contribution, sheet_url)
    offer_url = contribution.offer_url or sheet_url

    for power_kva, prices in grids:
        same_day = await find_same_day_offer(
            db, provider_id, contribution.offer_type, name, power_kva, valid_from, valid_to_date
        )
        if same_day is not None:
            if all(same_price(getattr(same_day, field), prices[field]) for field in PRICE_FIELDS):
                if not same_day.offer_url and offer_url:
                    same_day.offer_url = offer_url
                if PriceSource.of(same_day) == NO_SOURCE:
                    source.write(same_day)
                logger.info(f"{log_prefix} Doublon identique ignoré: {name} {power_kva} kVA (id={same_day.id})")
            else:
                for field in PRICE_FIELDS:
                    setattr(same_day, field, prices[field])
                if offer_url:
                    same_day.offer_url = offer_url
                source.write(same_day)
                same_day.price_updated_at = datetime.now(UTC)
                same_day.updated_at = datetime.now(UTC)
                logger.info(f"{log_prefix} Grille du jour corrigée en place: {name} {power_kva} kVA (id={same_day.id})")
            continue

        if not historical:
            count = await deactivate_previous_offers(db, provider_id, contribution.offer_type, name, power_kva, valid_from)
            if count > 0:
                logger.info(f"{log_prefix} Désactivé {count} offre(s) remplacée(s) par {name} {power_kva} kVA")
        new_offer = EnergyOffer(
            provider_id=provider_id,
            name=name,
            offer_type=contribution.offer_type,
            description=contribution.description,
            hc_schedules=contribution.hc_schedules,
            power_kva=power_kva,
            valid_from=valid_from,
            valid_to=valid_to_date,
            offer_url=offer_url,
            price_updated_at=datetime.now(UTC),
            **prices,
        )
        source.write(new_offer)
        db.add(new_offer)
    if historical:
        logger.info(f"{log_prefix} Created historical offers: {contribution.offer_name} valid_to={valid_to_date}")


def apply_valid_to(offer: EnergyOffer, pricing: dict, log_prefix: str) -> None:
    """Applique le valid_to d'une contribution UPDATE_OFFER : chaîne vide = réactivation, date = clôture."""
    valid_to_raw = pricing.get("valid_to")
    if valid_to_raw is None:
        return
    if valid_to_raw == "" or valid_to_raw is False:
        # Valeur vide = réactivation (supprimer la date de fin)
        offer.valid_to = None
        offer.is_active = True
        logger.info(f"{log_prefix} Réactivation offre via valid_to vide: {offer.name} (id={offer.id})")
        return
    try:
        if isinstance(valid_to_raw, str):
            valid_to_date = parse_valid_to(valid_to_raw)
            offer.valid_to = valid_to_date
            logger.info(f"{log_prefix} Mise à jour valid_to: {offer.name} (id={offer.id}) -> {valid_to_date}")
    except (ValueError, TypeError):
        logger.warning(f"{log_prefix} Invalid valid_to format: {valid_to_raw}")


# Contribution NEW_PROVIDER sans offre : un contributeur propose seulement le fournisseur (issue #162)
PROVIDER_ONLY_MARKER = "[NOUVEAU FOURNISSEUR]"


def is_provider_only(contribution_type: str | None, offer_name: str | None) -> bool:
    """Contribution qui crée un fournisseur sans aucune offre."""
    return contribution_type == "NEW_PROVIDER" and (offer_name or "").startswith(PROVIDER_ONLY_MARKER)


async def find_provider_by_name(db: AsyncSession, name: str) -> EnergyProvider | None:
    """Fournisseur de même nom, sans tenir compte de la casse ni des espaces autour."""
    result = await db.execute(
        select(EnergyProvider).where(func.lower(func.trim(EnergyProvider.name)) == name.strip().lower())
    )
    return result.scalars().first()


async def resolve_new_provider(contribution: OfferContribution, db: AsyncSession, log_prefix: str) -> str:
    """Fournisseur d'une contribution NEW_PROVIDER : réutilisé s'il existe déjà, créé sinon.

    `EnergyProvider.name` est unique : un fournisseur créé entre la soumission et l'approbation
    (modérateur, contribution précédente du même lot) ne doit pas faire échouer l'approbation.
    """
    name = (contribution.provider_name or "").strip()
    existing = await find_provider_by_name(db, name)
    if existing:
        logger.info(f"{log_prefix} Reusing existing provider: {existing.name} (id={existing.id})")
        return existing.id
    provider = EnergyProvider(name=name, website=contribution.provider_website)
    db.add(provider)
    await db.flush()
    logger.info(f"{log_prefix} Created new provider: {name} (id={provider.id})")
    return provider.id


async def apply_contribution_changes(
    contribution: OfferContribution,
    db: AsyncSession,
    reviewer_id: str,
) -> str:
    """Applique les changements d'une contribution et la marque comme approuvée.

    Contient toute la logique métier : création de fournisseur, création/mise à jour/suppression
    d'offres, désactivation des offres précédentes pour l'historique.

    Args:
        contribution: La contribution à appliquer
        db: Session de base de données (ne fait PAS de commit)
        reviewer_id: ID de l'utilisateur qui approuve

    Returns:
        Message descriptif de l'action effectuée
    """
    provider_id = contribution.existing_provider_id

    # Création (ou réutilisation par nom) du fournisseur si nécessaire
    if contribution.contribution_type == "NEW_PROVIDER" and contribution.provider_name:
        provider_id = await resolve_new_provider(contribution, db, "[CONTRIBUTION]")

    if not provider_id:
        raise ValueError("Provider ID required")

    # Création, mise à jour en place ou doublon des grilles (aucune pour un fournisseur seul)
    if is_provider_only(contribution.contribution_type, contribution.offer_name):
        logger.info(f"[CONTRIBUTION] Provider-only contribution, no offer created: {contribution.provider_name}")
    elif contribution.contribution_type in ["NEW_OFFER", "NEW_PROVIDER"]:
        await apply_new_offer_contribution(contribution, db, provider_id, "[CONTRIBUTION]")
    elif contribution.contribution_type == "UPDATE_OFFER":
        if contribution.offer_name and "[SUPPRESSION FOURNISSEUR]" in contribution.offer_name:
            # Suppression du fournisseur et de toutes ses offres
            if contribution.existing_provider_id:
                offers_result = await db.execute(
                    select(EnergyOffer).where(EnergyOffer.provider_id == contribution.existing_provider_id)
                )
                offers_to_delete = offers_result.scalars().all()
                for offer in offers_to_delete:
                    await db.delete(offer)
                provider_result = await db.execute(
                    select(EnergyProvider).where(EnergyProvider.id == contribution.existing_provider_id)
                )
                provider_to_delete = provider_result.scalar_one_or_none()
                if provider_to_delete:
                    await db.delete(provider_to_delete)
                    logger.info(
                        f"[CONTRIBUTION] Deleted provider: {provider_to_delete.name} (id={contribution.existing_provider_id}), "
                        f"with {len(offers_to_delete)} offers"
                    )

        elif contribution.offer_name and contribution.offer_name.startswith("[RENOMMAGE]"):
            # Renommage seul : ni prix ni dates touchés (avant MED-160, l'approbation unitaire
            # tombait dans la mise à jour générique et réécrivait les prix depuis pricing_data)
            if contribution.existing_offer_id:
                offer_result = await db.execute(
                    select(EnergyOffer).where(EnergyOffer.id == contribution.existing_offer_id)
                )
                offer_maybe = offer_result.scalar_one_or_none()
                if offer_maybe is None:
                    logger.warning(f"[CONTRIBUTION] Offer not found for rename: {contribution.existing_offer_id}")
                elif contribution.existing_provider_id and offer_maybe.provider_id != contribution.existing_provider_id:
                    raise ValueError("L'offre à renommer n'appartient pas au fournisseur de la contribution")
                else:
                    new_name = clean_offer_name(contribution.offer_name.replace("[RENOMMAGE]", "", 1).strip())
                    old_name = offer_maybe.name
                    offer_maybe.name = new_name
                    offer_maybe.updated_at = datetime.now(UTC)
                    logger.info(f"[CONTRIBUTION] Renamed offer: '{old_name}' → '{new_name}'")

        elif contribution.offer_name and contribution.offer_name.startswith("[REACTIVATION]"):
            # Réactivation d'une offre expirée
            if contribution.existing_offer_id:
                offer_result = await db.execute(
                    select(EnergyOffer).where(EnergyOffer.id == contribution.existing_offer_id)
                )
                offer_maybe = offer_result.scalar_one_or_none()
                if offer_maybe:
                    offer_maybe.valid_to = None
                    offer_maybe.is_active = True
                    offer_maybe.updated_at = datetime.now(UTC)
                    logger.info(f"[CONTRIBUTION] Reactivated offer: {offer_maybe.name} (id={offer_maybe.id})")
                else:
                    logger.warning(f"[CONTRIBUTION] Offer not found for reactivation: {contribution.existing_offer_id}")

        elif contribution.offer_name and contribution.offer_name.startswith("[SUPPRESSION]"):
            # Suppression d'une offre spécifique
            offer_to_delete = None

            if contribution.existing_offer_id:
                offer_result = await db.execute(
                    select(EnergyOffer).where(EnergyOffer.id == contribution.existing_offer_id)
                )
                offer_to_delete = offer_result.scalar_one_or_none()

            if not offer_to_delete and contribution.existing_provider_id and contribution.offer_type and contribution.power_kva is not None:
                delete_query = select(EnergyOffer).where(
                    EnergyOffer.provider_id == contribution.existing_provider_id,
                    EnergyOffer.offer_type == contribution.offer_type,
                    EnergyOffer.power_kva == contribution.power_kva,
                )
                delete_result = await db.execute(delete_query)
                offer_to_delete = delete_result.scalar_one_or_none()

            if not offer_to_delete and contribution.existing_provider_id and contribution.offer_type and contribution.power_kva is not None:
                power_pattern = f"- {contribution.power_kva} kVA"
                all_offers_query = select(EnergyOffer).where(
                    EnergyOffer.provider_id == contribution.existing_provider_id,
                    EnergyOffer.offer_type == contribution.offer_type,
                    EnergyOffer.name.ilike(f"%{power_pattern}"),
                )
                all_offers_result = await db.execute(all_offers_query)
                offers_found = all_offers_result.scalars().all()
                offer_to_delete = offers_found[0] if offers_found else None

            if offer_to_delete:
                # Marquer comme expirée au lieu de supprimer (conservation de l'historique)
                offer_to_delete.valid_to = datetime.now(UTC)
                offer_to_delete.updated_at = datetime.now(UTC)
                logger.info(
                    f"[CONTRIBUTION] Désactivation offre (suppression): {offer_to_delete.name} (id={offer_to_delete.id}) "
                    f"- valid_to={offer_to_delete.valid_to}"
                )

        elif contribution.existing_offer_id:
            # Mise à jour d'une offre existante, par pricing_data seul : des variantes remettraient ses prix à zéro
            if contribution.power_variants:
                raise ValueError(
                    "Une mise à jour d'offre ne se déclare pas par variantes de puissance : "
                    "une contribution par offre, avec ses prix dans pricing_data"
                )
            offer_result = await db.execute(
                select(EnergyOffer)
                .where(EnergyOffer.id == contribution.existing_offer_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            offer_maybe = offer_result.scalar_one_or_none()

            if offer_maybe:
                pricing = contribution.pricing_data or {}
                offer = offer_maybe
                # Avant l'écriture des prix ; un abonnement absent vaut 0, comme ci-dessous
                prices_changed = not all(
                    same_price(getattr(offer, field), pricing.get(field, 0 if field == "subscription_price" else None))
                    for field in PRICE_FIELDS
                )
                previous_end = offer.valid_to
                await propagate_offer_type(db, offer.id, offer.offer_type, contribution.offer_type)
                offer.name = clean_offer_name(contribution.offer_name)
                offer.offer_type = contribution.offer_type
                offer.description = contribution.description
                offer.subscription_price = pricing.get("subscription_price", 0)
                offer.base_price = pricing.get("base_price")
                offer.hc_price = pricing.get("hc_price")
                offer.hp_price = pricing.get("hp_price")
                offer.tempo_blue_hc = pricing.get("tempo_blue_hc")
                offer.tempo_blue_hp = pricing.get("tempo_blue_hp")
                offer.tempo_white_hc = pricing.get("tempo_white_hc")
                offer.tempo_white_hp = pricing.get("tempo_white_hp")
                offer.tempo_red_hc = pricing.get("tempo_red_hc")
                offer.tempo_red_hp = pricing.get("tempo_red_hp")
                offer.ejp_normal = pricing.get("ejp_normal")
                offer.ejp_peak = pricing.get("ejp_peak")
                offer.base_price_weekend = pricing.get("base_price_weekend")
                offer.hc_price_weekend = pricing.get("hc_price_weekend")
                offer.hp_price_weekend = pricing.get("hp_price_weekend")
                offer.hc_price_winter = pricing.get("hc_price_winter")
                offer.hp_price_winter = pricing.get("hp_price_winter")
                offer.hc_price_summer = pricing.get("hc_price_summer")
                offer.hp_price_summer = pricing.get("hp_price_summer")
                offer.peak_day_price = pricing.get("peak_day_price")
                offer.hc_schedules = contribution.hc_schedules
                if contribution.valid_from:
                    offer.valid_from = contribution.valid_from
                # Gérer valid_to depuis pricing_data
                apply_valid_to(offer, pricing, "[CONTRIBUTION]")
                if contribution.offer_url:
                    offer.offer_url = contribution.offer_url
                # La fiche d'une clôture ne prouve pas les anciens prix : la source ne suit que des prix changés, ou
                # une nouvelle lecture déclarée des mêmes prix
                closing = offer.valid_to is not None and offer.valid_to != previous_end
                if prices_changed or (contribution.source_read_on and not closing):
                    contribution_source(contribution, contribution_offer_url(contribution, "[CONTRIBUTION]")).write(offer)
                offer.updated_at = datetime.now(UTC)

    # Marquer la contribution comme approuvée
    contribution.status = "approved"
    contribution.reviewed_by = reviewer_id
    contribution.reviewed_at = datetime.now(UTC)

    return f"Contribution {contribution.id} approuvée"


# Public endpoints - Get offer types (auto-discovery), providers and offers
@router.get("/offer-types", response_model=APIResponse)
async def list_offer_types() -> APIResponse:
    """List all available offer types via auto-discovery.

    Returns offer type definitions discovered from calculator classes.
    Each type includes required/optional price fields, icons, and colors.

    This endpoint uses the OfferRegistry which auto-discovers all
    BaseOfferCalculator subclasses (BASE, HC_HP, TEMPO, EJP, etc.).
    """
    offer_types = get_all_offer_types()

    return APIResponse(
        success=True,
        data=offer_types,
    )


@router.get("/pricing-types", response_model=APIResponse)
async def list_pricing_types() -> APIResponse:
    """List all active pricing types via auto-discovery.

    DEPRECATED: Use /offer-types instead. This endpoint is kept for backward
    compatibility but now uses the same OfferRegistry as /offer-types.

    Returns pricing type definitions discovered from calculator classes.
    Each type includes required and optional price fields for validation.
    """
    # Utilise OfferRegistry au lieu de la table PricingType (supprimée)
    offer_types = get_all_offer_types()

    return APIResponse(
        success=True,
        data=offer_types,
    )


@router.get("/providers", response_model=APIResponse)
async def list_providers(db: AsyncSession = Depends(get_db, scope="function")) -> APIResponse:
    """List all active energy providers"""
    result = await db.execute(select(EnergyProvider).where(EnergyProvider.is_active.is_(True)))
    providers = result.scalars().all()

    return APIResponse(
        success=True,
        data=[
            {
                "id": p.id,
                "name": p.name,
                "logo_url": p.logo_url,
                "website": p.website,
                "scraper_urls": p.scraper_urls,
            }
            for p in providers
        ],
    )


def _offer_to_dict(o: EnergyOffer) -> dict:
    """Offre telle que renvoyée par l'API (liste des offres, offres aux prix saisis)"""
    return {
        "id": o.id,
        "provider_id": o.provider_id,
        "name": o.name,
        "offer_type": o.offer_type,
        "description": o.description,
        "subscription_price": o.subscription_price,
        "base_price": o.base_price,
        "hc_price": o.hc_price,
        "hp_price": o.hp_price,
        "base_price_weekend": o.base_price_weekend,
        "hc_price_weekend": o.hc_price_weekend,
        "hp_price_weekend": o.hp_price_weekend,
        "tempo_blue_hc": o.tempo_blue_hc,
        "tempo_blue_hp": o.tempo_blue_hp,
        "tempo_white_hc": o.tempo_white_hc,
        "tempo_white_hp": o.tempo_white_hp,
        "tempo_red_hc": o.tempo_red_hc,
        "tempo_red_hp": o.tempo_red_hp,
        "ejp_normal": o.ejp_normal,
        "ejp_peak": o.ejp_peak,
        "hc_price_winter": o.hc_price_winter,
        "hp_price_winter": o.hp_price_winter,
        "hc_price_summer": o.hc_price_summer,
        "hp_price_summer": o.hp_price_summer,
        "peak_day_price": o.peak_day_price,
        "hc_schedules": o.hc_schedules,
        "power_kva": o.power_kva,
        "price_updated_at": o.price_updated_at.isoformat() if o.price_updated_at else None,
        "valid_from": o.valid_from.isoformat() if o.valid_from else None,
        "valid_to": o.valid_to.isoformat() if o.valid_to else None,
        "offer_url": o.offer_url,
        "source_url": o.source_url,
        "source_read_on": o.source_read_on.isoformat() if o.source_read_on else None,
        "source_sha256": o.source_sha256,
        "is_active": o.is_active,
        "created_at": o.created_at.isoformat() if o.created_at else None,
    }


async def read_offers(db: AsyncSession, provider_id: str | None, include_history: bool) -> EnergyOffersResponse:
    """Offres du catalogue, de la plus récente à la plus ancienne"""
    query = select(EnergyOffer)

    if not include_history:
        # Par défaut : uniquement les offres actives et dans leur période de validité
        query = query.where(EnergyOffer.is_active.is_(True))
        now = datetime.now(UTC)
        query = query.where(
            (EnergyOffer.valid_to.is_(None)) | (EnergyOffer.valid_to >= now)
        )

    if provider_id:
        query = query.where(EnergyOffer.provider_id == provider_id)

    # Order by valid_from DESC to show most recent first
    query = query.order_by(EnergyOffer.valid_from.desc())

    result = await db.execute(query)
    offers = result.scalars().all()

    return EnergyOffersResponse(success=True, data=[_offer_to_dict(o) for o in offers])


@router.get("/offers", response_model=EnergyOffersResponse)
async def list_offers(
    request: Request,
    provider_id: str | None = Query(None, description="Filter by provider ID", openapi_examples={"provider_uuid": {"summary": "Provider UUID", "value": "550e8400-e29b-41d4-a716-446655440000"}}),
    include_history: bool = Query(False, description="Include historical offers", openapi_examples={"with_history": {"summary": "Include history", "value": True}, "current_only": {"summary": "Current offers only", "value": False}}),
    db: AsyncSession = Depends(get_db, scope="function")
) -> EnergyOffersResponse | Response:
    """List energy offers, optionally filtered by provider

    By default, returns only active offers valid for the current period (valid_to IS NULL or valid_to >= NOW)
    Set include_history=true to get all offers including inactive/expired ones

    `conventions` states what every price relies on: currency, taxes, periods, time zone and Tempo hours

    Without `provider_id`, the list is cached and sent gzip-encoded to clients that accept it. Any change made
    through the API shows on the next call; `timestamp` is when the list was read from the catalog
    """
    # Filtre : texte libre d'une route publique, il créerait autant de clés que de valeurs dans Valkey. Mode client :
    # le nginx de son image compresse déjà, et ses écritures (synchro, prix saisis) n'invalident rien (MED-74).
    if provider_id or settings.CLIENT_MODE:
        return await read_offers(db, provider_id, include_history)

    async def compute() -> str:
        # Session propre au calcul : il peut survivre à la requête qui l'a lancé
        async with async_session_maker() as own_db:
            return (await read_offers(own_db, None, include_history)).model_dump_json()

    cache = offer_list_cache.offers_cache
    name = offer_list_cache.HISTORY if include_history else offer_list_cache.CURRENT
    return await cache.respond(request, cache.key(name), compute)


# Offres aux prix saisis à la main (mode client)


class CustomOfferRequest(BaseModel):
    """Abonnement et prix du kWh TTC de son contrat, quand ils ne sont pas dans la base des offres"""

    name: str = Field("Mon offre", min_length=1, max_length=255, description="Nom affiché dans le choix de l'offre")
    offer_type: Literal["BASE", "HC_HP"] = Field(..., description="BASE (prix unique) ou HC_HP (heures creuses / pleines)")
    power_kva: int | None = Field(None, ge=1, le=36, description="Puissance souscrite (kVA)")
    subscription_price: Decimal = Field(..., ge=0, le=1000, description="Abonnement mensuel TTC (€/mois)")
    base_price: Decimal | None = Field(None, gt=0, le=5, description="Prix du kWh TTC, option Base (€/kWh)")
    hc_price: Decimal | None = Field(None, gt=0, le=5, description="Prix du kWh TTC en heures creuses (€/kWh)")
    hp_price: Decimal | None = Field(None, gt=0, le=5, description="Prix du kWh TTC en heures pleines (€/kWh)")

    @model_validator(mode="after")
    def _prices_for_type(self) -> "CustomOfferRequest":
        if self.offer_type == "BASE" and self.base_price is None:
            raise ValueError("Le prix du kWh est obligatoire pour une offre Base")
        if self.offer_type == "HC_HP" and (self.hc_price is None or self.hp_price is None):
            raise ValueError("Les prix des heures creuses et des heures pleines sont obligatoires")
        return self


def _require_client_mode() -> None:
    # La passerelle a sa base d'offres modérée : la saisie de ses prix est propre au mode client
    if not settings.CLIENT_MODE:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")


@router.post("/custom-offers", response_model=APIResponse, status_code=status.HTTP_201_CREATED)
async def create_custom_offer(
    request: CustomOfferRequest,
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Crée une offre avec ses propres prix (mode client), à choisir ensuite sur le PDL"""
    _require_client_mode()
    await ensure_custom_provider(db)
    offer = EnergyOffer(provider_id=CUSTOM_PROVIDER_ID, valid_from=datetime.now(UTC))
    apply_custom_prices(offer, **request.model_dump())
    db.add(offer)
    await db.commit()
    await db.refresh(offer)
    logger.info(f"[CUSTOM OFFER] Created {offer.offer_type} offer '{offer.name}'")
    return APIResponse(success=True, data=_offer_to_dict(offer))


@router.put("/custom-offers/{offer_id}", response_model=APIResponse)
async def update_custom_offer(
    request: CustomOfferRequest,
    offer_id: str = Path(..., description="Identifiant de l'offre aux prix saisis"),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Modifie une offre aux prix saisis (les offres de la passerelle ne sont pas modifiables ici)"""
    _require_client_mode()
    offer = await get_custom_offer(db, offer_id)
    if offer is None:
        return APIResponse(success=False, error=ErrorDetail(code="NOT_FOUND", message="Offre aux prix saisis introuvable"))
    apply_custom_prices(offer, **request.model_dump())
    # Comme au choix de l'offre (PUT /pdl/{id}/offer) : l'export HA choisit ses séries d'après l'option
    await db.execute(update(PDL).where(PDL.selected_offer_id == offer_id).values(pricing_option=offer.offer_type))
    await db.commit()
    await db.refresh(offer)
    return APIResponse(success=True, data=_offer_to_dict(offer))


@router.delete("/custom-offers/{offer_id}", response_model=APIResponse)
async def delete_custom_offer(
    offer_id: str = Path(..., description="Identifiant de l'offre aux prix saisis"),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Supprime une offre aux prix saisis ; les PDL qui l'avaient choisie n'ont plus d'offre et reprennent l'option
    de la passerelle"""
    from ..services.sync import restore_gateway_option

    _require_client_mode()
    offer = await get_custom_offer(db, offer_id)
    if offer is None:
        return APIResponse(success=False, error=ErrorDetail(code="NOT_FOUND", message="Offre aux prix saisis introuvable"))
    for pdl in (await db.execute(select(PDL).where(PDL.selected_offer_id == offer_id))).scalars():
        restore_gateway_option(pdl)
        pdl.selected_offer_id = None
    await db.flush()
    await db.delete(offer)
    await db.commit()
    return APIResponse(success=True, data={"message": "Offre supprimée"})


async def is_privileged_contributor(user: User, db: AsyncSession) -> bool:
    """Administrateur ou modérateur : fiche des prix facultative, application directe permise."""
    return user.is_admin or await get_role_name(user, db) in ("admin", "moderator")


OFFER_IDENTITY = {"offer_name": "Le nom de l'offre", "offer_type": "Le type de l'offre"}


def check_offer_identity(contribution_data: dict) -> ErrorDetail | None:
    """Nom et type de l'offre, colonnes obligatoires : refus clair au lieu d'une erreur 500."""
    for key, label in OFFER_IDENTITY.items():
        value = contribution_data.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            return ErrorDetail(code="MISSING_FIELD", message=f"{label} est obligatoire")
        if not isinstance(value, str):
            return ErrorDetail(code="INVALID_FORMAT", message=f"{label} doit être un texte")
    return None


# Contribution endpoints
@router.post("/contribute", response_model=APIResponse, status_code=status.HTTP_201_CREATED)
async def create_contribution(
    contribution_data: dict, current_user: User = Depends(require_not_demo), db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Submit a new contribution for review"""
    logger.info(f"[CONTRIBUTION] New contribution from user: {current_user.id}")

    # Check if user is admin or moderator (privileged user)
    is_privileged = await is_privileged_contributor(current_user, db)

    # Validate required fields - price_sheet_url is optional for privileged users
    if not contribution_data.get("price_sheet_url") and not is_privileged:
        return APIResponse(success=False, error=ErrorDetail(code="MISSING_FIELD", message="Le lien vers la fiche des prix est obligatoire"))

    identity_error = check_offer_identity(contribution_data)
    if identity_error:
        return APIResponse(success=False, error=identity_error)

    # Check if using new format (power_variants) or legacy format (power_kva)
    power_variants = contribution_data.get("power_variants")
    power_kva_legacy = contribution_data.get("power_kva")

    # Les suppressions (fournisseur ou offre obsolète) n'ont pas besoin de puissance
    offer_name = contribution_data["offer_name"]
    is_deletion = "[SUPPRESSION" in offer_name
    # Un fournisseur seul n'a ni offre ni puissance
    provider_only = is_provider_only(contribution_data.get("contribution_type"), offer_name)

    if not power_variants and power_kva_legacy is None and not is_deletion and not provider_only:
        return APIResponse(success=False, error=ErrorDetail(code="MISSING_FIELD", message="Au moins une puissance (kVA) est obligatoire"))

    # Validate power_variants format if provided
    if power_variants:
        if not isinstance(power_variants, list) or len(power_variants) == 0:
            return APIResponse(success=False, error=ErrorDetail(code="INVALID_FORMAT", message="power_variants doit être un tableau non vide"))

        for variant in power_variants:
            if not isinstance(variant, dict):
                return APIResponse(success=False, error=ErrorDetail(code="INVALID_FORMAT", message="Chaque variante doit être un objet"))
            if "power_kva" not in variant or "subscription_price" not in variant:
                return APIResponse(success=False, error=ErrorDetail(code="MISSING_FIELD", message="Chaque variante doit contenir power_kva et subscription_price"))

    if provider_only:
        provider_name = (contribution_data.get("provider_name") or "").strip()
        if not provider_name:
            return APIResponse(success=False, error=ErrorDetail(code="MISSING_FIELD", message="Le nom du fournisseur est obligatoire"))
        existing = await find_provider_by_name(db, provider_name)
        if existing:
            return APIResponse(success=False, error=ErrorDetail(code="PROVIDER_EXISTS", message=f"Le fournisseur {existing.name} existe déjà"))

    try:
        source_fields = contribution_source_fields(contribution_data, contribution_data.get("price_sheet_url"))
    except ValueError as e:
        return APIResponse(success=False, error=ErrorDetail(code="INVALID_DATA", message=str(e)))

    # Create contribution
    contribution = OfferContribution(
        contributor_user_id=current_user.id,
        contribution_type=contribution_data.get("contribution_type", "NEW_OFFER"),
        status="pending",
        provider_name=contribution_data.get("provider_name"),
        provider_website=contribution_data.get("provider_website"),
        existing_provider_id=contribution_data.get("existing_provider_id"),
        existing_offer_id=contribution_data.get("existing_offer_id"),
        offer_name=contribution_data["offer_name"],
        offer_type=contribution_data["offer_type"],
        description=contribution_data.get("description"),
        # New format: use power_variants if provided
        power_variants=power_variants,
        # Legacy format: keep pricing_data and power_kva for backward compatibility
        pricing_data=contribution_data.get("pricing_data") if not power_variants else None,
        hc_schedules=contribution_data.get("hc_schedules"),
        power_kva=power_kva_legacy if not power_variants else None,
        price_sheet_url=contribution_data.get("price_sheet_url") or "",  # colonne NOT NULL
        screenshot_url=contribution_data.get("screenshot_url"),
        valid_from=parse_iso_datetime(contribution_data.get("valid_from")),  # Date de mise en service de l'offre
        **source_fields,
    )

    db.add(contribution)
    await db.commit()
    await db.refresh(contribution)
    # Le contenu se lit en base par cet identifiant : texte libre, il peut porter une adresse ou un lien signé (MED-331)
    logger.info(f"[CONTRIBUTION] Contribution {contribution.id} created by user {current_user.id}")

    # Send email notification to all admins
    try:
        await send_contribution_notification(contribution, current_user, db)
    except Exception as e:
        logger.error(f"[CONTRIBUTION] Failed to send admin notifications: {str(e)}")
        # Don't fail the contribution if email fails

    # Send Slack notification (fire-and-forget, don't block on errors)
    try:
        await slack_service.send_contribution_notification(contribution, current_user)
    except Exception as e:
        logger.error(f"[CONTRIBUTION] Failed to send Slack notification: {str(e)}")
        # Don't fail the contribution if Slack fails

    return APIResponse(
        success=True,
        data={
            "id": contribution.id,
            "message": "Contribution soumise avec succès. Les administrateurs vont la vérifier.",
        },
    )


@router.post("/contribute/batch", response_model=APIResponse, status_code=status.HTTP_201_CREATED)
async def create_contributions_batch(
    batch_data: dict, current_user: User = Depends(require_not_demo), db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Soumet un lot de contributions en une seule transaction.
    Envoie une seule notification Slack/email groupée au lieu d'une par contribution."""
    contributions_list = batch_data.get("contributions", [])
    if not isinstance(contributions_list, list) or len(contributions_list) == 0:
        return APIResponse(success=False, error=ErrorDetail(code="INVALID_FORMAT", message="Le champ 'contributions' doit être un tableau non vide"))

    is_privileged = await is_privileged_contributor(current_user, db)

    # Application directe (sans validation) réservée aux admins/modérateurs
    auto_approve = batch_data.get("auto_approve", False)
    if auto_approve and not is_privileged:
        return APIResponse(success=False, error=ErrorDetail(code="FORBIDDEN", message="L'application directe est réservée aux administrateurs et modérateurs"))

    # Lus avant la boucle (réactivations, tri) : illisibles, ils arrêtent tout le lot, sans rien écrire
    for i, offre in enumerate(contributions_list, 1):
        if not isinstance(offre, dict):
            return APIResponse(success=False, error=ErrorDetail(code="INVALID_FORMAT", message=f"Contribution {i} : un objet est attendu"))
        for cle in ("offer_name", "valid_from"):
            if not isinstance(offre.get(cle), str | None):
                return APIResponse(success=False, error=ErrorDetail(code="INVALID_FORMAT", message=f"Contribution {i} : {cle} doit être un texte"))

    # Un nom ou une date à null se traite comme une clé absente (tri, réactivations, lecture)
    contributions_list = [
        {cle: valeur for cle, valeur in offre.items() if valeur is not None or cle not in ("offer_name", "valid_from")}
        for offre in contributions_list
    ]

    # Valider le lien vers la fiche tarifaire (obligatoire pour les non-privilégiés)
    # Exception : les réactivations n'ont pas besoin de fiche tarifaire
    price_sheet_url = batch_data.get("price_sheet_url", "")
    has_only_reactivations = all(
        "[REACTIVATION]" in c.get("offer_name", "") for c in contributions_list
    )
    if not price_sheet_url and not is_privileged and not has_only_reactivations:
        return APIResponse(success=False, error=ErrorDetail(code="MISSING_FIELD", message="Le lien vers la fiche des prix est obligatoire"))

    created_contributions: list[OfferContribution] = []
    errors: list[str] = []

    # Trier les contributions par valid_from pour éviter les conflits de désactivation
    # (les anciennes offres doivent être créées avant les nouvelles)
    sorted_contributions = sorted(
        enumerate(contributions_list),
        key=lambda x: x[1].get("valid_from", "9999-12-31")  # Les offres sans date en dernier
    )

    for original_index, contribution_data in sorted_contributions:
        i = original_index  # Garder l'index original pour les messages d'erreur
        try:
            offer_name = contribution_data.get("offer_name", "")
            is_deletion = "[SUPPRESSION" in offer_name
            is_reactivation = "[REACTIVATION]" in offer_name
            provider_only = is_provider_only(contribution_data.get("contribution_type"), offer_name)

            power_variants = contribution_data.get("power_variants")
            power_kva_legacy = contribution_data.get("power_kva")

            if not power_variants and power_kva_legacy is None and not is_deletion and not is_reactivation and not provider_only:
                errors.append(f"Contribution {i + 1}: puissance (kVA) manquante")
                continue

            if provider_only:
                provider_name = (contribution_data.get("provider_name") or "").strip()
                if not provider_name:
                    errors.append(f"Contribution {i + 1}: nom du fournisseur manquant")
                    continue
                existing = await find_provider_by_name(db, provider_name)
                if existing:
                    errors.append(f"Contribution {i + 1}: le fournisseur {existing.name} existe déjà")
                    continue

            if power_variants:
                if not isinstance(power_variants, list) or len(power_variants) == 0:
                    errors.append(f"Contribution {i + 1}: power_variants invalide")
                    continue

            # Un type illisible ferait échouer le commit de tout le lot ; une clé absente est refusée à la construction
            identity_error = check_offer_identity(contribution_data)
            if identity_error and OFFER_IDENTITY.keys() <= contribution_data.keys():
                errors.append(f"Contribution {i + 1}: {identity_error.message}")
                continue

            # Vérifier que existing_offer_id existe en DB (sinon FK violation)
            raw_offer_id = contribution_data.get("existing_offer_id")
            if raw_offer_id:
                offer_check = await db.execute(select(EnergyOffer).where(EnergyOffer.id == raw_offer_id))
                if not offer_check.scalar_one_or_none():
                    raw_offer_id = None

            sheet_url = contribution_data.get("price_sheet_url") or price_sheet_url or ""  # colonne NOT NULL
            contribution = OfferContribution(
                contributor_user_id=current_user.id,
                contribution_type=contribution_data.get("contribution_type", "NEW_OFFER"),
                status="pending",
                provider_name=contribution_data.get("provider_name"),
                provider_website=contribution_data.get("provider_website"),
                existing_provider_id=contribution_data.get("existing_provider_id"),
                existing_offer_id=raw_offer_id,
                offer_name=contribution_data["offer_name"],
                offer_type=contribution_data["offer_type"],
                description=contribution_data.get("description"),
                power_variants=power_variants,
                pricing_data=contribution_data.get("pricing_data") if not power_variants else None,
                hc_schedules=contribution_data.get("hc_schedules"),
                power_kva=power_kva_legacy if not power_variants else None,
                price_sheet_url=sheet_url,
                screenshot_url=contribution_data.get("screenshot_url"),
                valid_from=parse_iso_datetime(contribution_data.get("valid_from")),
                **contribution_source_fields(contribution_data, sheet_url),
            )
            db.add(contribution)
            created_contributions.append(contribution)
        except Exception as e:
            errors.append(f"Contribution {i + 1}: {str(e)}")

    # Flux normal : créer les contributions en status "pending"
    if created_contributions:
        await db.commit()
        for c in created_contributions:
            await db.refresh(c)

    # Pas de notification quand l'admin applique directement
    if not auto_approve and created_contributions:
        try:
            await send_batch_contribution_notification(created_contributions, current_user, db)
        except Exception as e:
            logger.error(f"[CONTRIBUTION] Erreur notification email batch: {str(e)}")

        try:
            await slack_service.send_batch_contribution_notification(created_contributions, current_user)
        except Exception as e:
            logger.error(f"[CONTRIBUTION] Erreur notification Slack batch: {str(e)}")

    contribution_ids = [str(c.id) for c in created_contributions]

    return APIResponse(
        success=True,
        data={
            "created": len(created_contributions),
            "contribution_ids": contribution_ids,
            "errors": len(errors),
            "error_details": errors if errors else None,
            "message": f"{len(created_contributions)} contribution(s) soumise(s) avec succès.",
        },
    )


@router.put("/contributions/{contribution_id}", response_model=APIResponse)
async def update_contribution(
    contribution_id: str = Path(..., description="Contribution ID"),
    contribution_data: dict = Body(...),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Update an existing contribution (only pending or rejected ones owned by the user)"""
    # Find the contribution
    try:
        contribution = await get_contribution_for_decision(db, contribution_id)
    except ContributionLockedError as e:
        raise HTTPException(status_code=409, detail=CONTRIBUTION_LOCKED_MESSAGE) from e

    if not contribution:
        raise HTTPException(status_code=404, detail="Contribution non trouvée")

    # Check ownership
    if contribution.contributor_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Vous ne pouvez modifier que vos propres contributions")

    # Check status - can only modify pending or rejected contributions
    if contribution.status not in ("pending", "rejected"):
        raise HTTPException(status_code=400, detail="Seules les contributions en attente ou rejetées peuvent être modifiées")

    # Check if user is admin or moderator (privileged user)
    is_privileged = await is_privileged_contributor(current_user, db)

    # Validate required fields - price_sheet_url is optional for privileged users
    if not contribution_data.get("price_sheet_url") and not is_privileged:
        return APIResponse(success=False, error=ErrorDetail(code="MISSING_FIELD", message="Le lien vers la fiche des prix est obligatoire"))

    identity_error = check_offer_identity(contribution_data)
    if identity_error:
        return APIResponse(success=False, error=identity_error)

    # Check if using new format (power_variants) or legacy format (power_kva)
    power_variants = contribution_data.get("power_variants")
    power_kva_legacy = contribution_data.get("power_kva")

    # Les suppressions (fournisseur ou offre obsolète) n'ont pas besoin de puissance
    offer_name = contribution_data["offer_name"]
    is_deletion = "[SUPPRESSION" in offer_name
    provider_only = is_provider_only(contribution_data.get("contribution_type", contribution.contribution_type), offer_name)

    if not power_variants and power_kva_legacy is None and not is_deletion and not provider_only:
        return APIResponse(success=False, error=ErrorDetail(code="MISSING_FIELD", message="Au moins une puissance (kVA) est obligatoire"))

    # Validate power_variants format if provided
    if power_variants:
        if not isinstance(power_variants, list) or len(power_variants) == 0:
            return APIResponse(success=False, error=ErrorDetail(code="INVALID_FORMAT", message="power_variants doit être un tableau non vide"))

        for variant in power_variants:
            if not isinstance(variant, dict):
                return APIResponse(success=False, error=ErrorDetail(code="INVALID_FORMAT", message="Chaque variante doit être un objet"))
            if "power_kva" not in variant or "subscription_price" not in variant:
                return APIResponse(success=False, error=ErrorDetail(code="MISSING_FIELD", message="Chaque variante doit contenir power_kva et subscription_price"))

    try:
        source_fields = contribution_source_fields(contribution_data, contribution_data.get("price_sheet_url"))
    except ValueError as e:
        return APIResponse(success=False, error=ErrorDetail(code="INVALID_DATA", message=str(e)))

    logger.info(f"[CONTRIBUTION] Updating contribution {contribution_id} from user: {current_user.id}")

    # Update fields
    contribution.contribution_type = contribution_data.get("contribution_type", contribution.contribution_type)
    contribution.provider_name = contribution_data.get("provider_name")
    contribution.provider_website = contribution_data.get("provider_website")
    contribution.existing_provider_id = contribution_data.get("existing_provider_id")
    contribution.existing_offer_id = contribution_data.get("existing_offer_id")
    contribution.offer_name = contribution_data["offer_name"]
    contribution.offer_type = contribution_data["offer_type"]
    contribution.description = contribution_data.get("description")
    # New format: use power_variants if provided
    contribution.power_variants = power_variants
    # Legacy format: keep pricing_data and power_kva for backward compatibility
    contribution.pricing_data = contribution_data.get("pricing_data") if not power_variants else None
    contribution.hc_schedules = contribution_data.get("hc_schedules")
    contribution.power_kva = power_kva_legacy if not power_variants else None
    contribution.price_sheet_url = contribution_data.get("price_sheet_url") or ""  # colonne NOT NULL
    contribution.screenshot_url = contribution_data.get("screenshot_url")
    contribution.valid_from = parse_iso_datetime(contribution_data.get("valid_from"))  # Date de mise en service
    for column, value in source_fields.items():
        setattr(contribution, column, value)

    # Reset status to pending if it was rejected
    if contribution.status == "rejected":
        contribution.status = "pending"
        contribution.reviewed_at = None
        contribution.reviewed_by = None
        contribution.review_comment = None

    await db.commit()
    await db.refresh(contribution)

    return APIResponse(
        success=True,
        data={
            "id": contribution.id,
            "message": "Contribution mise à jour avec succès.",
        },
    )


@router.delete("/contributions/{contribution_id}", response_model=APIResponse)
async def delete_contribution(
    contribution_id: str = Path(..., description="Contribution ID"),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Delete a contribution (only pending or rejected ones owned by the user)"""
    # Find the contribution
    try:
        contribution = await get_contribution_for_decision(db, contribution_id)
    except ContributionLockedError as e:
        raise HTTPException(status_code=409, detail=CONTRIBUTION_LOCKED_MESSAGE) from e

    if not contribution:
        raise HTTPException(status_code=404, detail="Contribution non trouvée")

    # Check ownership
    if contribution.contributor_user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Vous ne pouvez supprimer que vos propres contributions")

    # Check status - can only delete pending or rejected contributions
    if contribution.status not in ("pending", "rejected"):
        raise HTTPException(status_code=400, detail="Seules les contributions en attente ou rejetées peuvent être supprimées")

    logger.info(f"[CONTRIBUTION] Deleting contribution {contribution_id} from user: {current_user.id}")

    # Delete associated messages first (cascade)
    await db.execute(
        ContributionMessage.__table__.delete().where(
            ContributionMessage.contribution_id == contribution_id
        )
    )

    # Delete the contribution
    await db.delete(contribution)
    await db.commit()

    return APIResponse(
        success=True,
        data={
            "message": "Contribution supprimée avec succès.",
        },
    )


@router.get("/contributions", response_model=APIResponse)
async def list_my_contributions(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db, scope="function")) -> APIResponse:
    """List current user's contributions with messages"""
    result = await db.execute(select(OfferContribution).where(OfferContribution.contributor_user_id == current_user.id))
    contributions = result.scalars().all()

    data = []
    for c in contributions:
        # Get messages for this contribution
        messages_result = await db.execute(
            select(ContributionMessage)
            .where(ContributionMessage.contribution_id == c.id)
            .order_by(ContributionMessage.created_at.asc())
        )
        messages = messages_result.scalars().all()

        messages_data = []
        for msg in messages:
            sender_result = await db.execute(select(User).where(User.id == msg.sender_user_id))
            sender = sender_result.scalar_one_or_none()
            messages_data.append({
                "id": msg.id,
                "message_type": msg.message_type,
                "content": msg.content,
                "is_from_admin": msg.is_from_admin,
                "sender_email": sender.email if sender else "Unknown",
                "created_at": msg.created_at.isoformat(),
            })

        # Check for unread messages (for contributor: last message is from admin)
        has_unread = False
        if messages and messages[-1].is_from_admin:
            has_unread = True

        # Get existing provider name if exists
        existing_provider_name = None
        if c.existing_provider_id:
            provider_result = await db.execute(select(EnergyProvider).where(EnergyProvider.id == c.existing_provider_id))
            existing_provider = provider_result.scalar_one_or_none()
            if existing_provider:
                existing_provider_name = existing_provider.name

        data.append({
            "id": c.id,
            "has_unread_messages": has_unread,
            "contribution_type": c.contribution_type,
            "status": c.status,
            # Provider info
            "provider_name": c.provider_name,
            "provider_website": c.provider_website,
            "existing_provider_id": c.existing_provider_id,
            "existing_provider_name": existing_provider_name,
            # Offer info
            "offer_name": c.offer_name,
            "offer_type": c.offer_type,
            "description": c.description,
            "power_kva": c.power_kva,  # Legacy field
            # Pricing
            "pricing_data": c.pricing_data,  # Legacy field
            "power_variants": c.power_variants,  # New field: array of {power_kva, subscription_price}
            "hc_schedules": c.hc_schedules,
            # Documentation
            "price_sheet_url": c.price_sheet_url,
            "screenshot_url": c.screenshot_url,
            "source_read_on": c.source_read_on.isoformat() if c.source_read_on else None,
            "source_sha256": c.source_sha256,
            "offer_url": c.offer_url,
            "valid_from": c.valid_from.isoformat() if c.valid_from else None,  # Date de mise en service
            # Timestamps
            "created_at": c.created_at.isoformat(),
            "reviewed_at": c.reviewed_at.isoformat() if c.reviewed_at else None,
            "review_comment": c.review_comment,
            "messages": messages_data,
        })

    return APIResponse(success=True, data=data)


@router.get("/contributions/unread-count", response_model=APIResponse)
async def get_unread_contributions_count(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Get the count of contributions with unread admin messages for the current user"""
    result = await db.execute(
        select(OfferContribution).where(OfferContribution.contributor_user_id == current_user.id)
    )
    contributions = result.scalars().all()

    unread_count = 0
    for c in contributions:
        # Get last message for this contribution
        messages_result = await db.execute(
            select(ContributionMessage)
            .where(ContributionMessage.contribution_id == c.id)
            .order_by(ContributionMessage.created_at.desc())
            .limit(1)
        )
        last_message = messages_result.scalar_one_or_none()
        # Unread for contributor = last message is from admin
        if last_message and last_message.is_from_admin:
            unread_count += 1

    return APIResponse(success=True, data={"unread_count": unread_count})


@router.post("/contributions/{contribution_id}/reply", response_model=APIResponse)
async def reply_to_contribution(
    contribution_id: str,
    body: dict = Body(...),
    current_user: User = Depends(require_not_demo),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Allow contributor to reply to admin messages on their own contribution"""
    message = body.get("message")
    if not message:
        return APIResponse(success=False, error=ErrorDetail(code="MISSING_FIELD", message="Le message est obligatoire"))

    # Check contribution exists and belongs to user
    result = await db.execute(select(OfferContribution).where(OfferContribution.id == contribution_id))
    contribution = result.scalar_one_or_none()

    if not contribution:
        return APIResponse(success=False, error=ErrorDetail(code="NOT_FOUND", message="Contribution not found"))

    if contribution.contributor_user_id != current_user.id:
        return APIResponse(success=False, error=ErrorDetail(code="FORBIDDEN", message="You can only reply to your own contributions"))

    if contribution.status != "pending":
        return APIResponse(success=False, error=ErrorDetail(code="INVALID_STATUS", message="Cannot reply to a reviewed contribution"))

    # Create the message record
    contribution_message = ContributionMessage(
        contribution_id=contribution_id,
        sender_user_id=current_user.id,
        message_type="contributor_response",
        content=message,
        is_from_admin=False,
    )
    db.add(contribution_message)
    await db.commit()
    await db.refresh(contribution_message)

    logger.info(f"[CONTRIBUTION] User {current_user.id} replied to contribution {contribution_id}")

    return APIResponse(
        success=True,
        data={
            "id": contribution_message.id,
            "message": "Reply sent successfully",
            "created_at": contribution_message.created_at.isoformat(),
        },
    )


# Admin endpoints
@router.get("/contributions/stats", response_model=APIResponse)
async def get_contribution_stats(current_user: User = Depends(require_permission('contributions')), db: AsyncSession = Depends(get_db, scope="function")) -> APIResponse:
    """Get statistics about contributions (requires contributions permission)"""

    # Count pending contributions
    pending_result = await db.execute(
        select(func.count(OfferContribution.id)).where(OfferContribution.status == "pending")
    )
    pending_count = pending_result.scalar() or 0

    # Count approved contributions this month
    now = datetime.now(UTC)
    first_day_of_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    approved_this_month_result = await db.execute(
        select(func.count(OfferContribution.id)).where(
            OfferContribution.status == "approved",
            OfferContribution.reviewed_at >= first_day_of_month
        )
    )
    approved_this_month = approved_this_month_result.scalar() or 0

    # Count rejected contributions
    rejected_result = await db.execute(
        select(func.count(OfferContribution.id)).where(OfferContribution.status == "rejected")
    )
    rejected_count = rejected_result.scalar() or 0

    # Count total approved contributions
    total_approved_result = await db.execute(
        select(func.count(OfferContribution.id)).where(OfferContribution.status == "approved")
    )
    total_approved = total_approved_result.scalar() or 0

    # Get top 5 contributors with most approved contributions
    top_contributors_result = await db.execute(
        select(
            User.email,
            func.count(OfferContribution.id).label("count")
        )
        .join(OfferContribution, User.id == OfferContribution.contributor_user_id)
        .where(OfferContribution.status == "approved")
        .group_by(User.id, User.email)
        .order_by(func.count(OfferContribution.id).desc())
        .limit(5)
    )
    top_contributors = [
        {"email": row.email, "count": row.count}
        for row in top_contributors_result.all()
    ]

    return APIResponse(
        success=True,
        data={
            "pending_count": pending_count,
            "approved_count": total_approved,
            "approved_this_month": approved_this_month,
            "rejected_count": rejected_count,
            "top_contributors": top_contributors,
        }
    )


@router.get("/contributions/pending", response_model=APIResponse)
async def list_pending_contributions(current_user: User = Depends(require_permission('contributions')), db: AsyncSession = Depends(get_db, scope="function")) -> APIResponse:
    """List all pending contributions (requires contributions permission)"""

    result = await db.execute(select(OfferContribution).where(OfferContribution.status == "pending"))
    contributions = result.scalars().all()

    data = []
    for c in contributions:
        # Get contributor info
        contributor_result = await db.execute(select(User).where(User.id == c.contributor_user_id))
        contributor = contributor_result.scalar_one_or_none()

        # Get existing provider info if exists
        existing_provider = None
        if c.existing_provider_id:
            provider_result = await db.execute(select(EnergyProvider).where(EnergyProvider.id == c.existing_provider_id))
            existing_provider = provider_result.scalar_one_or_none()

        # Get existing offer info if exists
        existing_offer = None
        if c.existing_offer_id:
            offer_result = await db.execute(select(EnergyOffer).where(EnergyOffer.id == c.existing_offer_id))
            existing_offer = offer_result.scalar_one_or_none()

        # Check for unread messages (last message is from contributor, not admin)
        has_unread = False
        messages_result = await db.execute(
            select(ContributionMessage)
            .where(ContributionMessage.contribution_id == c.id)
            .order_by(ContributionMessage.created_at.desc())
            .limit(1)
        )
        last_message = messages_result.scalar_one_or_none()
        if last_message and not last_message.is_from_admin:
            has_unread = True

        data.append(
            {
                "id": c.id,
                "has_unread_messages": has_unread,
                "contributor_email": contributor.email if contributor else "Unknown",
                "contribution_type": c.contribution_type,
                "status": c.status,
                "provider_name": c.provider_name,
                "provider_website": c.provider_website,
                "existing_provider_id": c.existing_provider_id,
                "existing_provider": {
                    "id": existing_provider.id,
                    "name": existing_provider.name,
                    "logo_url": existing_provider.logo_url,
                    "website": existing_provider.website,
                } if existing_provider else None,
                "existing_offer_id": c.existing_offer_id,
                "existing_offer": {
                    "id": existing_offer.id,
                    "name": existing_offer.name,
                    "offer_type": existing_offer.offer_type,
                    "description": existing_offer.description,
                    "subscription_price": existing_offer.subscription_price,
                    "base_price": existing_offer.base_price,
                    "hc_price": existing_offer.hc_price,
                    "hp_price": existing_offer.hp_price,
                    "tempo_blue_hc": existing_offer.tempo_blue_hc,
                    "tempo_blue_hp": existing_offer.tempo_blue_hp,
                    "tempo_white_hc": existing_offer.tempo_white_hc,
                    "tempo_white_hp": existing_offer.tempo_white_hp,
                    "tempo_red_hc": existing_offer.tempo_red_hc,
                    "tempo_red_hp": existing_offer.tempo_red_hp,
                    "ejp_normal": existing_offer.ejp_normal,
                    "ejp_peak": existing_offer.ejp_peak,
                    "hc_schedules": existing_offer.hc_schedules,
                    "power_kva": existing_offer.power_kva,
                    "valid_from": existing_offer.valid_from.isoformat() if existing_offer.valid_from else None,
                    "valid_to": existing_offer.valid_to.isoformat() if existing_offer.valid_to else None,
                } if existing_offer else None,
                "offer_name": c.offer_name,
                "offer_type": c.offer_type,
                "description": c.description,
                "pricing_data": c.pricing_data,
                "hc_schedules": c.hc_schedules,
                "power_kva": c.power_kva,
                "power_variants": c.power_variants,
                "price_sheet_url": c.price_sheet_url,
                "screenshot_url": c.screenshot_url,
                "source_read_on": c.source_read_on.isoformat() if c.source_read_on else None,
                "source_sha256": c.source_sha256,
                "offer_url": c.offer_url,
                "valid_from": c.valid_from.isoformat() if c.valid_from else None,
                "created_at": c.created_at.isoformat(),
            }
        )

    return APIResponse(success=True, data=data)


@router.get("/contributions/stats", response_model=APIResponse)
async def get_contributions_stats(
    current_user: User = Depends(require_permission('contributions')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Get contribution statistics (requires contributions permission)"""

    # Count pending contributions
    pending_result = await db.execute(
        select(func.count(OfferContribution.id)).where(OfferContribution.status == "pending")
    )
    pending_count = pending_result.scalar() or 0

    # Count approved contributions (total)
    approved_result = await db.execute(
        select(func.count(OfferContribution.id)).where(OfferContribution.status == "approved")
    )
    approved_count = approved_result.scalar() or 0

    # Count approved contributions this month
    now = datetime.now(UTC)
    first_day_of_month = datetime(now.year, now.month, 1, tzinfo=UTC)
    approved_this_month_result = await db.execute(
        select(func.count(OfferContribution.id)).where(
            OfferContribution.status == "approved",
            OfferContribution.reviewed_at >= first_day_of_month
        )
    )
    approved_this_month = approved_this_month_result.scalar() or 0

    # Count rejected contributions
    rejected_result = await db.execute(
        select(func.count(OfferContribution.id)).where(OfferContribution.status == "rejected")
    )
    rejected_count = rejected_result.scalar() or 0

    # Get top 5 contributors with most approved contributions
    top_contributors_result = await db.execute(
        select(
            User.email,
            func.count(OfferContribution.id).label("count")
        )
        .join(OfferContribution, User.id == OfferContribution.contributor_user_id)
        .where(OfferContribution.status == "approved")
        .group_by(User.id, User.email)
        .order_by(func.count(OfferContribution.id).desc())
        .limit(5)
    )
    top_contributors = [
        {"email": row.email, "count": row.count}
        for row in top_contributors_result.all()
    ]

    return APIResponse(
        success=True,
        data={
            "pending_count": pending_count,
            "approved_count": approved_count,
            "approved_this_month": approved_this_month,
            "rejected_count": rejected_count,
            "top_contributors": top_contributors,
        }
    )


@router.post("/contributions/{contribution_id}/approve", response_model=APIResponse)
async def approve_contribution(
    contribution_id: str, current_user: User = Depends(require_permission('contributions')), db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Approve a contribution and create/update provider/offer (requires contributions permission)"""

    try:
        contribution = await get_contribution_for_decision(db, contribution_id)
    except ContributionLockedError:
        return contribution_locked_response()

    if not contribution:
        return APIResponse(success=False, error=ErrorDetail(code="NOT_FOUND", message="Contribution not found"))

    if contribution.status != "pending":
        return APIResponse(success=False, error=ErrorDetail(code="INVALID_STATUS", message="Contribution already reviewed"))

    try:
        await apply_contribution_changes(contribution, db, current_user.id)
        await db.commit()
        await offer_list_cache.invalidate_offers_cache()

        return APIResponse(success=True, data={"message": "Contribution approved successfully"})

    except ValueError as e:
        await db.rollback()
        return APIResponse(success=False, error=ErrorDetail(code="INVALID_DATA", message=str(e)))
    except Exception as e:
        await db.rollback()
        logger.error(f"[CONTRIBUTION APPROVAL ERROR] {str(e)}")
        import traceback

        traceback.print_exc()
        return APIResponse(success=False, error=ErrorDetail(code="SERVER_ERROR", message=str(e)))


@router.post("/contributions/{contribution_id}/reject", response_model=APIResponse)
async def reject_contribution(
    contribution_id: str,
    body: dict = Body(default={}),
    current_user: User = Depends(require_permission('contributions')),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Reject a contribution (requires contributions permission)"""
    reason = body.get("reason")

    try:
        contribution = await get_contribution_for_decision(db, contribution_id)
    except ContributionLockedError:
        return contribution_locked_response()

    if not contribution:
        return APIResponse(success=False, error=ErrorDetail(code="NOT_FOUND", message="Contribution not found"))

    if contribution.status != "pending":
        return APIResponse(success=False, error=ErrorDetail(code="INVALID_STATUS", message="Contribution already reviewed"))

    # Get the contributor to send them an email
    contributor_result = await db.execute(select(User).where(User.id == contribution.contributor_user_id))
    contributor = contributor_result.scalar_one_or_none()

    contribution.status = "rejected"
    contribution.reviewed_by = current_user.id
    contribution.reviewed_at = datetime.now(UTC)
    contribution.review_comment = reason

    await db.commit()

    # Send rejection notification email to contributor
    if contributor and reason:
        try:
            await send_rejection_notification(contribution, contributor, reason)
        except Exception as e:
            logger.error(f"[CONTRIBUTION] Failed to send rejection notification: {str(e)}")
            # Don't fail the rejection if email fails

    return APIResponse(success=True, data={"message": "Contribution rejected"})


@router.post("/contributions/bulk-approve", response_model=APIResponse)
async def bulk_approve_contributions(
    body: dict = Body(...),
    current_user: User = Depends(require_permission('contributions')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Approve multiple contributions in bulk (requires contributions permission)"""
    contribution_ids = body.get("contribution_ids", [])

    if not contribution_ids:
        return APIResponse(success=False, error=ErrorDetail(code="MISSING_FIELD", message="contribution_ids is required"))

    if not isinstance(contribution_ids, list):
        return APIResponse(success=False, error=ErrorDetail(code="INVALID_TYPE", message="contribution_ids must be an array"))

    try:
        locked_ids = await lock_contributions(db, contribution_ids)
    except ContributionLockedError:
        return contribution_locked_response()

    async def approve(contribution: OfferContribution) -> None:
        has_provider = contribution.existing_provider_id or (
            contribution.contribution_type == "NEW_PROVIDER" and contribution.provider_name
        )
        if not has_provider:
            raise ContributionIgnoredError("has no provider_id")
        # Même règle que l'approbation unitaire : fournisseur, grilles (variantes, doublon,
        # grille du jour, clôture), mises à jour, suppressions et statut approuvé
        await apply_contribution_changes(contribution, db, current_user.id)

    try:
        outcome = await decide_batch(db, contribution_ids, locked_ids, approve, "[BULK APPROVE]")
        await db.commit()
        await offer_list_cache.invalidate_offers_cache()
    except Exception as e:
        await db.rollback()
        logger.error(f"[BULK APPROVE] Commit failed: {str(e)}")
        return APIResponse(success=False, error=ErrorDetail(code="DATABASE_ERROR", message=f"Failed to commit changes: {str(e)}"))

    # Envoyer un seul email groupé par contributeur (après le commit)
    email_errors = []
    for contributor, contributions_list in outcome.by_contributor.values():
        try:
            await send_batch_approval_notification(contributions_list, contributor)
        except Exception as e:
            logger.error(f"[BULK APPROVE] Failed to send approval notification to {contributor.id}: {str(e)}")
            email_errors.append({"email": contributor.email, "count": len(contributions_list), "error": str(e)})

    logger.info(f"[BULK APPROVE] {outcome.message} by admin {current_user.id}")

    return APIResponse(
        success=True,
        data={
            "processed": outcome.processed,
            "skipped": outcome.skipped,
            "message": outcome.message,
            "errors": outcome.errors or None,
            "email_errors": email_errors if email_errors else None,
        }
    )


@router.post("/contributions/bulk-reject", response_model=APIResponse)
async def bulk_reject_contributions(
    body: dict = Body(...),
    current_user: User = Depends(require_permission('contributions')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Reject multiple contributions in bulk (requires contributions permission)"""
    contribution_ids = body.get("contribution_ids", [])
    reason = body.get("reason", "")

    if not contribution_ids:
        return APIResponse(success=False, error=ErrorDetail(code="MISSING_FIELD", message="contribution_ids is required"))

    if not isinstance(contribution_ids, list):
        return APIResponse(success=False, error=ErrorDetail(code="INVALID_TYPE", message="contribution_ids must be an array"))

    if not reason:
        return APIResponse(success=False, error=ErrorDetail(code="MISSING_FIELD", message="reason is required"))

    try:
        locked_ids = await lock_contributions(db, contribution_ids)
    except ContributionLockedError:
        return contribution_locked_response()

    async def reject(contribution: OfferContribution) -> None:
        contribution.status = "rejected"
        contribution.reviewed_by = current_user.id
        contribution.reviewed_at = datetime.now(UTC)
        contribution.review_comment = reason

    try:
        outcome = await decide_batch(db, contribution_ids, locked_ids, reject, "[BULK REJECT]")
        await db.commit()
    except Exception as e:
        await db.rollback()
        logger.error(f"[BULK REJECT] Commit failed: {str(e)}")
        return APIResponse(success=False, error=ErrorDetail(code="DATABASE_ERROR", message=f"Failed to commit changes: {str(e)}"))

    # Envoyer un seul email groupé par contributeur (après le commit)
    email_errors = []
    for contributor, contributions_list in outcome.by_contributor.values():
        try:
            if len(contributions_list) == 1:
                await send_rejection_notification(contributions_list[0], contributor, reason)
            else:
                await send_batch_rejection_notification(contributions_list, contributor, reason)
        except Exception as e:
            logger.error(f"[BULK REJECT] Failed to send rejection notification to {contributor.id}: {str(e)}")
            email_errors.append({"email": contributor.email, "count": len(contributions_list), "error": str(e)})

    logger.info(f"[BULK REJECT] {outcome.message} by admin {current_user.id}")

    return APIResponse(
        success=True,
        data={
            "processed": outcome.processed,
            "skipped": outcome.skipped,
            "message": outcome.message,
            "errors": outcome.errors or None,
            "email_errors": email_errors if email_errors else None,
        }
    )


@router.post("/contributions/{contribution_id}/request-info", response_model=APIResponse)
async def request_contribution_info(
    contribution_id: str,
    body: dict = Body(...),
    current_user: User = Depends(require_permission('contributions')),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Request additional information from the contributor (requires contributions permission)"""
    message = body.get("message")
    if not message:
        return APIResponse(success=False, error=ErrorDetail(code="MISSING_FIELD", message="Le message est obligatoire"))

    result = await db.execute(select(OfferContribution).where(OfferContribution.id == contribution_id))
    contribution = result.scalar_one_or_none()

    if not contribution:
        return APIResponse(success=False, error=ErrorDetail(code="NOT_FOUND", message="Contribution not found"))

    if contribution.status != "pending":
        return APIResponse(success=False, error=ErrorDetail(code="INVALID_STATUS", message="Contribution already reviewed"))

    # Get the contributor
    contributor_result = await db.execute(select(User).where(User.id == contribution.contributor_user_id))
    contributor = contributor_result.scalar_one_or_none()

    if not contributor:
        return APIResponse(success=False, error=ErrorDetail(code="NOT_FOUND", message="Contributor not found"))

    # Create the message record
    contribution_message = ContributionMessage(
        contribution_id=contribution_id,
        sender_user_id=current_user.id,
        message_type="info_request",
        content=message,
        is_from_admin=True,
    )
    db.add(contribution_message)
    await db.commit()

    # Send email to contributor
    try:
        await send_info_request_notification(contribution, contributor, message)
    except Exception as e:
        logger.error(f"[CONTRIBUTION] Failed to send info request notification: {str(e)}")
        # Don't fail the request if email fails

    return APIResponse(success=True, data={"message": "Information request sent successfully"})


@router.get("/contributions/{contribution_id}/messages", response_model=APIResponse)
async def get_contribution_messages(
    contribution_id: str,
    current_user: User = Depends(require_permission('contributions')),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Get all messages for a contribution (requires contributions permission)"""

    # Check contribution exists
    result = await db.execute(select(OfferContribution).where(OfferContribution.id == contribution_id))
    contribution = result.scalar_one_or_none()

    if not contribution:
        return APIResponse(success=False, error=ErrorDetail(code="NOT_FOUND", message="Contribution not found"))

    # Get all messages
    messages_result = await db.execute(
        select(ContributionMessage)
        .where(ContributionMessage.contribution_id == contribution_id)
        .order_by(ContributionMessage.created_at.asc())
    )
    messages = messages_result.scalars().all()

    # Get sender info for each message
    data = []
    for msg in messages:
        sender_result = await db.execute(select(User).where(User.id == msg.sender_user_id))
        sender = sender_result.scalar_one_or_none()
        data.append({
            "id": msg.id,
            "message_type": msg.message_type,
            "content": msg.content,
            "is_from_admin": msg.is_from_admin,
            "sender_email": sender.email if sender else "Unknown",
            "created_at": msg.created_at.isoformat(),
        })

    return APIResponse(success=True, data=data)


# Admin endpoints - Manage offers
@router.put("/offers/{offer_id}", response_model=APIResponse)
async def update_offer(
    offer_id: str,
    offer_data: dict,
    current_user: User = Depends(require_action('offers', 'edit')),
    db: AsyncSession = Depends(get_db, scope="function"),
) -> APIResponse:
    """Update an existing energy offer (requires offers.edit permission)"""

    result = await db.execute(select(EnergyOffer).where(EnergyOffer.id == offer_id).with_for_update())
    offer = result.scalar_one_or_none()

    if not offer:
        return APIResponse(success=False, error=ErrorDetail(code="NOT_FOUND", message="Offer not found"))

    try:
        source = edited_source(offer_data, PriceSource.of(offer))
        old_type = offer.offer_type
        # Métadonnées : jamais une modification tarifaire
        for field in ("name", "offer_type", "description", "is_active", "hc_schedules"):
            if field in offer_data:
                setattr(offer, field, offer_data[field])
        # Les PDL qui ont choisi l'offre suivent son type (pdl.pricing_option est servi aux clients)
        await propagate_offer_type(db, offer.id, old_type, offer.offer_type)
        if "offer_url" in offer_data:
            offer.offer_url = safe_offer_url(offer_data["offer_url"])

        # Prix : seul un prix réellement changé date la grille (0.25 == 0.25000)
        prices_changed = False
        for field in PRICE_FIELDS:
            if field in offer_data:
                new_price = to_price(offer_data[field])
                if new_price != to_price(getattr(offer, field)):
                    setattr(offer, field, new_price)
                    prices_changed = True
        # Source remplacée en bloc ; des prix changés sans nouvelle source n'en ont plus
        if source or prices_changed:
            (source or NO_SOURCE).write(offer)

        # Bornes : date seule = minuit Paris (début) ou 23:59:59 Paris (fin), instant ISO gardé
        if "valid_from" in offer_data:
            raw_from = offer_data["valid_from"]
            if raw_from is None or raw_from == "":
                offer.valid_from = None
            elif isinstance(raw_from, str):
                parsed_from = parse_iso_datetime(raw_from)
                if parsed_from is None:
                    raise ValueError(f"valid_from illisible: {raw_from}")
                offer.valid_from = parsed_from
        if "valid_to" in offer_data:
            raw_to = offer_data["valid_to"]
            if raw_to is None or raw_to == "":
                offer.valid_to = None
            elif isinstance(raw_to, str):
                offer.valid_to = parse_valid_to(raw_to.replace("Z", "+00:00"))

        offer.updated_at = datetime.now(UTC)
        if prices_changed:
            offer.price_updated_at = datetime.now(UTC)

        await db.commit()
        await offer_list_cache.invalidate_offers_cache()
        await db.refresh(offer)

        return APIResponse(success=True, data={"message": "Offer updated successfully", "offer_id": offer.id})

    except ValueError as e:
        await db.rollback()
        return APIResponse(success=False, error=ErrorDetail(code="INVALID_DATA", message=str(e)))
    except Exception as e:
        await db.rollback()
        logger.error(f"[OFFER UPDATE ERROR] {str(e)}")
        import traceback

        traceback.print_exc()
        return APIResponse(success=False, error=ErrorDetail(code="SERVER_ERROR", message=str(e)))


@router.delete("/offers/{offer_id}", response_model=APIResponse)
async def delete_offer(
    offer_id: str, current_user: User = Depends(require_action('offers', 'delete')), db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Delete an energy offer (requires offers.delete permission)"""

    result = await db.execute(select(EnergyOffer).where(EnergyOffer.id == offer_id))
    offer = result.scalar_one_or_none()

    if not offer:
        return APIResponse(success=False, error=ErrorDetail(code="NOT_FOUND", message="Offer not found"))

    try:
        await db.delete(offer)
        await db.commit()
        await offer_list_cache.invalidate_offers_cache()

        return APIResponse(success=True, data={"message": "Offer deleted successfully"})

    except Exception as e:
        await db.rollback()
        logger.error(f"[OFFER DELETE ERROR] {str(e)}")
        import traceback

        traceback.print_exc()
        return APIResponse(success=False, error=ErrorDetail(code="SERVER_ERROR", message=str(e)))


@router.post("/providers", response_model=APIResponse)
async def create_provider(
    data: dict,
    current_user: User = Depends(require_action('offers', 'edit')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Créer un nouveau fournisseur d'énergie (requires offers.edit permission)"""
    name = data.get("name", "").strip()
    if not name:
        return APIResponse(success=False, error=ErrorDetail(code="VALIDATION_ERROR", message="Le nom du fournisseur est obligatoire"))

    # Vérifier l'unicité
    existing = await db.execute(select(EnergyProvider).where(EnergyProvider.name == name))
    if existing.scalar_one_or_none():
        return APIResponse(success=False, error=ErrorDetail(code="DUPLICATE", message=f"Le fournisseur '{name}' existe déjà"))

    try:
        provider = EnergyProvider(
            name=name,
            website=data.get("website", "").strip() or None,
            logo_url=data.get("logo_url", "").strip() or None,
        )
        db.add(provider)
        await db.commit()
        await db.refresh(provider)

        return APIResponse(
            success=True,
            data={
                "id": str(provider.id),
                "name": provider.name,
                "website": provider.website,
                "logo_url": provider.logo_url,
            }
        )
    except Exception as e:
        await db.rollback()
        logger.error(f"[PROVIDER CREATE ERROR] {str(e)}")
        return APIResponse(success=False, error=ErrorDetail(code="DATABASE_ERROR", message="Erreur lors de la création du fournisseur"))


@router.put("/providers/{provider_id}", response_model=APIResponse)
async def update_provider(
    provider_id: str,
    update_data: dict,
    current_user: User = Depends(require_action('offers', 'edit')),
    db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Update an energy provider (requires offers.edit permission)"""

    result = await db.execute(select(EnergyProvider).where(EnergyProvider.id == provider_id))
    provider = result.scalar_one_or_none()

    if not provider:
        return APIResponse(success=False, error=ErrorDetail(code="NOT_FOUND", message="Provider not found"))

    # Le serveur ira lire ces adresses : toutes sont contrôlées avant la moindre écriture (MED-283)
    scraper_urls = update_data.get("scraper_urls")
    if scraper_urls is not None and not isinstance(scraper_urls, list):
        return APIResponse(
            success=False, error=ErrorDetail(code="INVALID_URL", message="scraper_urls doit être une liste d'adresses")
        )
    for url in scraper_urls or []:
        try:
            await check_url(url)
        except AdresseRefuseeError as refusal:
            return APIResponse(success=False, error=ErrorDetail(code="INVALID_URL", message=str(refusal)))

    try:
        # Update allowed fields
        if "name" in update_data:
            provider.name = update_data["name"]
        if "website" in update_data:
            provider.website = update_data["website"]
        if "logo_url" in update_data:
            provider.logo_url = update_data["logo_url"]
        if "scraper_urls" in update_data:
            # L'écran préremplit les adresses par défaut : réenregistrées telles quelles, elles resteraient figées en base
            default_urls = PriceUpdateService.get_default_scraper_urls(provider.name)
            provider.scraper_urls = None if scraper_urls == default_urls else scraper_urls

        provider.updated_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(provider)

        return APIResponse(
            success=True,
            data={
                "id": str(provider.id),
                "name": provider.name,
                "website": provider.website,
                "logo_url": provider.logo_url,
                "scraper_urls": provider.scraper_urls,
            }
        )

    except Exception as e:
        await db.rollback()
        logger.error(f"[PROVIDER UPDATE ERROR] {str(e)}")
        import traceback
        traceback.print_exc()
        return APIResponse(success=False, error=ErrorDetail(code="DATABASE_ERROR", message="Failed to update provider"))


@router.delete("/providers/{provider_id}", response_model=APIResponse)
async def delete_provider(
    provider_id: str, current_user: User = Depends(require_action('offers', 'delete')), db: AsyncSession = Depends(get_db, scope="function")
) -> APIResponse:
    """Delete an energy provider and all its offers (requires offers.delete permission)"""

    result = await db.execute(select(EnergyProvider).where(EnergyProvider.id == provider_id))
    provider = result.scalar_one_or_none()

    if not provider:
        return APIResponse(success=False, error=ErrorDetail(code="NOT_FOUND", message="Provider not found"))

    try:
        # Delete all offers for this provider first
        offers_result = await db.execute(select(EnergyOffer).where(EnergyOffer.provider_id == provider_id))
        offers = offers_result.scalars().all()

        for offer in offers:
            await db.delete(offer)

        # Then delete the provider
        await db.delete(provider)
        await db.commit()
        await offer_list_cache.invalidate_offers_cache()

        return APIResponse(
            success=True,
            data={
                "message": "Provider and all its offers deleted successfully",
                "deleted_offers_count": len(offers)
            }
        )

    except Exception as e:
        await db.rollback()
        logger.error(f"[PROVIDER DELETE ERROR] {str(e)}")
        import traceback

        traceback.print_exc()
        return APIResponse(success=False, error=ErrorDetail(code="SERVER_ERROR", message=str(e)))


async def send_contribution_notification(contribution: OfferContribution, contributor: User, db: AsyncSession) -> None:
    """Send email notification to all admins about a new contribution"""
    if not settings.ADMIN_EMAILS:
        logger.info("[CONTRIBUTION] No admin emails configured")
        return

    admin_emails = [email.strip() for email in settings.ADMIN_EMAILS.split(",")]

    approve_url = f"{settings.FRONTEND_URL}/admin/contributions?id={contribution.id}"

    subject = f"Nouvelle contribution - {contribution.offer_name}"

    html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; padding: 20px;">
    <div style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); padding: 30px; text-align: center; border-radius: 10px 10px 0 0;">
        <h1 style="color: white; margin: 0;">MyElectricalData</h1>
    </div>

    <div style="background: #f9f9f9; padding: 30px; border-radius: 0 0 10px 10px;">
        <h2 style="color: #333; margin-top: 0;">Nouvelle contribution communautaire</h2>

        <p>Un utilisateur a soumis une nouvelle contribution :</p>

        <div style="background: white; padding: 15px; border-radius: 5px; margin: 20px 0;">
            <p><strong>Contributeur :</strong> {contributor.email}</p>
            <p><strong>Type :</strong> {contribution.contribution_type}</p>
            <p><strong>Offre :</strong> {contribution.offer_name}</p>
            <p><strong>Type d'offre :</strong> {contribution.offer_type}</p>
            {f'<p><strong>Nouveau fournisseur :</strong> {contribution.provider_name}</p>' if contribution.provider_name else ''}
        </div>

        <div style="text-align: center; margin: 30px 0;">
            <a href="{approve_url}" style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: white; padding: 15px 30px; text-decoration: none; border-radius: 5px; display: inline-block; font-weight: bold;">
                Gérer cette contribution
            </a>
        </div>

        <p style="color: #666; font-size: 14px;">Connectez-vous à votre compte administrateur pour approuver ou rejeter cette contribution.</p>

        <hr style="border: none; border-top: 1px solid #ddd; margin: 30px 0;">

        <p style="color: #999; font-size: 12px; text-align: center;">
            MyElectricalData - Base de données communautaire
        </p>
    </div>
</body>
</html>
    """

    text_content = f"""
Nouvelle contribution communautaire - MyElectricalData

Un utilisateur a soumis une nouvelle contribution :

Contributeur : {contributor.email}
Type : {contribution.contribution_type}
Offre : {contribution.offer_name}
Type d'offre : {contribution.offer_type}
{'Nouveau fournisseur : ' + contribution.provider_name if contribution.provider_name else ''}

Gérer cette contribution : {approve_url}

---
MyElectricalData
    """

    # Send to all admins
    for rank, admin_email in enumerate(admin_emails, 1):
        try:
            if await email_service.send_email(admin_email, subject, html_content, text_content):
                logger.info(f"[CONTRIBUTION] Notification sent to admin {rank}/{len(admin_emails)}")
            else:
                logger.warning(f"[CONTRIBUTION] Notification failed for admin {rank}/{len(admin_emails)}")
        except Exception as e:
            logger.error(f"[CONTRIBUTION] Notification failed for admin {rank}/{len(admin_emails)}: {str(e)}")


async def send_batch_contribution_notification(
    contributions: list[OfferContribution], contributor: User, db: AsyncSession
) -> None:
    """Envoie un seul email groupé aux admins pour un lot de contributions."""
    if not settings.ADMIN_EMAILS or not contributions:
        return

    admin_emails = [email.strip() for email in settings.ADMIN_EMAILS.split(",")]
    admin_url = f"{settings.FRONTEND_URL}/admin/contributions"

    provider_name = contributions[0].provider_name or "Fournisseur existant"
    total = len(contributions)

    # Compter par type
    updates = sum(1 for c in contributions if c.contribution_type == "UPDATE_OFFER" and "[SUPPRESSION" not in (c.offer_name or ""))
    new_offers = sum(1 for c in contributions if c.contribution_type == "NEW_OFFER")
    deletions = sum(1 for c in contributions if "[SUPPRESSION" in (c.offer_name or ""))

    summary_parts = []
    if updates:
        summary_parts.append(f"{updates} mise(s) à jour")
    if new_offers:
        summary_parts.append(f"{new_offers} nouvelle(s) offre(s)")
    if deletions:
        summary_parts.append(f"{deletions} suppression(s)")

    summary = ", ".join(summary_parts) or f"{total} contribution(s)"

    # Détail par type d'offre
    by_type: dict[str, int] = {}
    for c in contributions:
        otype = c.offer_type or "?"
        by_type[otype] = by_type.get(otype, 0) + 1

    detail_html = "".join(f"<li><strong>{otype}</strong> : {count} contribution(s)</li>" for otype, count in by_type.items())

    subject = f"Lot de {total} contributions — {provider_name}"

    html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; padding: 20px;">
    <div style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); padding: 30px; text-align: center; border-radius: 10px 10px 0 0;">
        <h1 style="color: white; margin: 0;">MyElectricalData</h1>
    </div>

    <div style="background: #f9f9f9; padding: 30px; border-radius: 0 0 10px 10px;">
        <h2 style="color: #333; margin-top: 0;">Lot de contributions communautaires</h2>

        <div style="background: white; padding: 15px; border-radius: 5px; margin: 20px 0;">
            <p><strong>Contributeur :</strong> {contributor.email}</p>
            <p><strong>Fournisseur :</strong> {provider_name}</p>
            <p><strong>Total :</strong> {total} contribution(s)</p>
            <p><strong>Résumé :</strong> {summary}</p>
        </div>

        <div style="background: white; padding: 15px; border-radius: 5px; margin: 20px 0;">
            <p><strong>Détail par type d'offre :</strong></p>
            <ul>{detail_html}</ul>
        </div>

        <div style="text-align: center; margin: 30px 0;">
            <a href="{admin_url}" style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: white; padding: 15px 30px; text-decoration: none; border-radius: 5px; display: inline-block; font-weight: bold;">
                Gérer les contributions
            </a>
        </div>

        <hr style="border: none; border-top: 1px solid #ddd; margin: 30px 0;">

        <p style="color: #999; font-size: 12px; text-align: center;">
            MyElectricalData - Base de données communautaire
        </p>
    </div>
</body>
</html>
    """

    detail_text = "\n".join(f"  - {otype} : {count} contribution(s)" for otype, count in by_type.items())
    text_content = f"""
Lot de contributions communautaires — MyElectricalData

Contributeur : {contributor.email}
Fournisseur : {provider_name}
Total : {total} contribution(s)
Résumé : {summary}

Détail :
{detail_text}

Gérer les contributions : {admin_url}

---
MyElectricalData
    """

    for rank, admin_email in enumerate(admin_emails, 1):
        try:
            if await email_service.send_email(admin_email, subject, html_content, text_content):
                logger.info(f"[CONTRIBUTION] Notification batch envoyée à l'admin {rank}/{len(admin_emails)}")
            else:
                logger.warning(f"[CONTRIBUTION] Échec de la notification batch à l'admin {rank}/{len(admin_emails)}")
        except Exception as e:
            logger.error(f"[CONTRIBUTION] Erreur envoi batch à l'admin {rank}/{len(admin_emails)}: {str(e)}")


async def send_rejection_notification(contribution: OfferContribution | DecidedOffer, contributor: User, reason: str) -> None:
    """Send email notification to contributor about rejection"""
    contributions_url = f"{settings.FRONTEND_URL}/contribute"

    subject = f"Contribution rejetée - {contribution.offer_name}"

    html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; padding: 20px;">
    <div style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); padding: 30px; text-align: center; border-radius: 10px 10px 0 0;">
        <h1 style="color: white; margin: 0;">MyElectricalData</h1>
    </div>

    <div style="background: #f9f9f9; padding: 30px; border-radius: 0 0 10px 10px;">
        <h2 style="color: #333; margin-top: 0;">Votre contribution a été examinée</h2>

        <p>Bonjour,</p>

        <p>Nous avons examiné votre contribution pour l'offre <strong>{contribution.offer_name}</strong> et malheureusement, nous n'avons pas pu l'approuver.</p>

        <div style="background: #fff3cd; border-left: 4px solid #ffc107; padding: 15px; margin: 20px 0; border-radius: 0 5px 5px 0;">
            <p style="margin: 0; font-weight: bold; color: #856404;">Raison du rejet :</p>
            <p style="margin: 10px 0 0 0; color: #856404;">{reason}</p>
        </div>

        <div style="background: white; padding: 15px; border-radius: 5px; margin: 20px 0;">
            <p><strong>Offre concernée :</strong> {contribution.offer_name}</p>
            <p><strong>Type :</strong> {contribution.offer_type}</p>
            <p><strong>Date de soumission :</strong> {contribution.created_at.strftime('%d/%m/%Y à %H:%M')}</p>
        </div>

        <p>Vous pouvez soumettre une nouvelle contribution avec les informations corrigées :</p>

        <div style="text-align: center; margin: 30px 0;">
            <a href="{contributions_url}" style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: white; padding: 15px 30px; text-decoration: none; border-radius: 5px; display: inline-block; font-weight: bold;">
                Soumettre une nouvelle contribution
            </a>
        </div>

        <p style="color: #666; font-size: 14px;">Merci pour votre participation à la communauté MyElectricalData !</p>

        <hr style="border: none; border-top: 1px solid #ddd; margin: 30px 0;">

        <p style="color: #999; font-size: 12px; text-align: center;">
            MyElectricalData - Base de données communautaire des offres d'électricité
        </p>
    </div>
</body>
</html>
    """

    text_content = f"""
Votre contribution a été examinée - MyElectricalData

Bonjour,

Nous avons examiné votre contribution pour l'offre "{contribution.offer_name}" et malheureusement, nous n'avons pas pu l'approuver.

Raison du rejet :
{reason}

Offre concernée : {contribution.offer_name}
Type : {contribution.offer_type}
Date de soumission : {contribution.created_at.strftime('%d/%m/%Y à %H:%M')}

Vous pouvez soumettre une nouvelle contribution avec les informations corrigées :
{contributions_url}

Merci pour votre participation à la communauté MyElectricalData !

---
MyElectricalData - Base de données communautaire des offres d'électricité
    """

    try:
        if await email_service.send_email(contributor.email, subject, html_content, text_content):
            logger.info(f"[CONTRIBUTION] Rejection notification sent to contributor: {contributor.id}")
        else:
            logger.warning(f"[CONTRIBUTION] Rejection email failed for contributor {contributor.id}")
    except Exception as e:
        logger.error(f"[CONTRIBUTION] Failed to send rejection email to {contributor.id}: {str(e)}")
        raise


async def send_batch_rejection_notification(
    contributions: list[DecidedOffer], contributor: User, reason: str
) -> None:
    """Envoie un seul email de rejet groupé pour plusieurs contributions d'un même contributeur."""
    contributions_url = f"{settings.FRONTEND_URL}/contribute"
    total = len(contributions)

    subject = f"{total} contribution{'s' if total > 1 else ''} rejetée{'s' if total > 1 else ''} - MyElectricalData"

    # Construire la liste des offres concernées en HTML
    offers_html = ""
    offers_text = ""
    for c in contributions:
        date_str = c.created_at.strftime('%d/%m/%Y à %H:%M') if c.created_at else "N/A"
        offers_html += f"""
            <tr>
                <td style="padding: 8px; border-bottom: 1px solid #eee;">{c.offer_name}</td>
                <td style="padding: 8px; border-bottom: 1px solid #eee;">{c.offer_type}</td>
                <td style="padding: 8px; border-bottom: 1px solid #eee;">{date_str}</td>
            </tr>"""
        offers_text += f"  - {c.offer_name} ({c.offer_type}) — soumise le {date_str}\n"

    html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; padding: 20px;">
    <div style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); padding: 30px; text-align: center; border-radius: 10px 10px 0 0;">
        <h1 style="color: white; margin: 0;">MyElectricalData</h1>
    </div>

    <div style="background: #f9f9f9; padding: 30px; border-radius: 0 0 10px 10px;">
        <h2 style="color: #333; margin-top: 0;">Vos contributions ont été examinées</h2>

        <p>Bonjour,</p>

        <p>Nous avons examiné <strong>{total} contribution{'s' if total > 1 else ''}</strong> et malheureusement, nous n'avons pas pu les approuver.</p>

        <div style="background: #fff3cd; border-left: 4px solid #ffc107; padding: 15px; margin: 20px 0; border-radius: 0 5px 5px 0;">
            <p style="margin: 0; font-weight: bold; color: #856404;">Raison du rejet :</p>
            <p style="margin: 10px 0 0 0; color: #856404;">{reason}</p>
        </div>

        <table style="width: 100%; border-collapse: collapse; background: white; border-radius: 5px; margin: 20px 0;">
            <thead>
                <tr style="background: #f0f0f0;">
                    <th style="padding: 10px; text-align: left;">Offre</th>
                    <th style="padding: 10px; text-align: left;">Type</th>
                    <th style="padding: 10px; text-align: left;">Date</th>
                </tr>
            </thead>
            <tbody>{offers_html}
            </tbody>
        </table>

        <p>Vous pouvez soumettre de nouvelles contributions avec les informations corrigées :</p>

        <div style="text-align: center; margin: 30px 0;">
            <a href="{contributions_url}" style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: white; padding: 15px 30px; text-decoration: none; border-radius: 5px; display: inline-block; font-weight: bold;">
                Soumettre de nouvelles contributions
            </a>
        </div>

        <p style="color: #666; font-size: 14px;">Merci pour votre participation à la communauté MyElectricalData !</p>

        <hr style="border: none; border-top: 1px solid #ddd; margin: 30px 0;">

        <p style="color: #999; font-size: 12px; text-align: center;">
            MyElectricalData - Base de données communautaire des offres d'électricité
        </p>
    </div>
</body>
</html>
    """

    text_content = f"""
Vos contributions ont été examinées - MyElectricalData

Bonjour,

Nous avons examiné {total} contribution{'s' if total > 1 else ''} et malheureusement, nous n'avons pas pu les approuver.

Raison du rejet :
{reason}

Offres concernées :
{offers_text}
Vous pouvez soumettre de nouvelles contributions avec les informations corrigées :
{contributions_url}

Merci pour votre participation à la communauté MyElectricalData !

---
MyElectricalData - Base de données communautaire des offres d'électricité
    """

    try:
        if await email_service.send_email(contributor.email, subject, html_content, text_content):
            logger.info(f"[CONTRIBUTION] Batch rejection notification ({total} contributions) sent to: {contributor.id}")
        else:
            logger.warning(f"[CONTRIBUTION] Batch rejection email failed for contributor {contributor.id}")
    except Exception as e:
        logger.error(f"[CONTRIBUTION] Failed to send batch rejection email to {contributor.id}: {str(e)}")
        raise


async def send_batch_approval_notification(
    contributions: list[DecidedOffer], contributor: User
) -> None:
    """Envoie un seul email d'approbation groupé pour plusieurs contributions d'un même contributeur."""
    contributions_url = f"{settings.FRONTEND_URL}/contribute"
    total = len(contributions)

    subject = f"{total} contribution{'s' if total > 1 else ''} approuvée{'s' if total > 1 else ''} - MyElectricalData"

    # Construire la liste des offres concernées en HTML
    offers_html = ""
    offers_text = ""
    for c in contributions:
        date_str = c.created_at.strftime('%d/%m/%Y à %H:%M') if c.created_at else "N/A"
        offers_html += f"""
            <tr>
                <td style="padding: 8px; border-bottom: 1px solid #eee;">{c.offer_name}</td>
                <td style="padding: 8px; border-bottom: 1px solid #eee;">{c.offer_type}</td>
                <td style="padding: 8px; border-bottom: 1px solid #eee;">{date_str}</td>
            </tr>"""
        offers_text += f"  - {c.offer_name} ({c.offer_type}) — soumise le {date_str}\n"

    html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; padding: 20px;">
    <div style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); padding: 30px; text-align: center; border-radius: 10px 10px 0 0;">
        <h1 style="color: white; margin: 0;">MyElectricalData</h1>
    </div>

    <div style="background: #f9f9f9; padding: 30px; border-radius: 0 0 10px 10px;">
        <h2 style="color: #333; margin-top: 0;">Vos contributions ont été approuvées !</h2>

        <p>Bonjour,</p>

        <p>Bonne nouvelle ! <strong>{total} contribution{'s' if total > 1 else ''}</strong> {'ont' if total > 1 else 'a'} été approuvée{'s' if total > 1 else ''} et intégrée{'s' if total > 1 else ''} à la base de données.</p>

        <div style="background: #d4edda; border-left: 4px solid #28a745; padding: 15px; margin: 20px 0; border-radius: 0 5px 5px 0;">
            <p style="margin: 0; font-weight: bold; color: #155724;">Merci pour votre contribution !</p>
            <p style="margin: 10px 0 0 0; color: #155724;">Vos données aident la communauté à comparer les offres d'électricité.</p>
        </div>

        <table style="width: 100%; border-collapse: collapse; background: white; border-radius: 5px; margin: 20px 0;">
            <thead>
                <tr style="background: #f0f0f0;">
                    <th style="padding: 10px; text-align: left;">Offre</th>
                    <th style="padding: 10px; text-align: left;">Type</th>
                    <th style="padding: 10px; text-align: left;">Date</th>
                </tr>
            </thead>
            <tbody>{offers_html}
            </tbody>
        </table>

        <p>Vous pouvez continuer à contribuer :</p>

        <div style="text-align: center; margin: 30px 0;">
            <a href="{contributions_url}" style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: white; padding: 15px 30px; text-decoration: none; border-radius: 5px; display: inline-block; font-weight: bold;">
                Contribuer
            </a>
        </div>

        <p style="color: #666; font-size: 14px;">Merci pour votre participation à la communauté MyElectricalData !</p>

        <hr style="border: none; border-top: 1px solid #ddd; margin: 30px 0;">

        <p style="color: #999; font-size: 12px; text-align: center;">
            MyElectricalData - Base de données communautaire des offres d'électricité
        </p>
    </div>
</body>
</html>
    """

    text_content = f"""
Vos contributions ont été approuvées - MyElectricalData

Bonjour,

Bonne nouvelle ! {total} contribution{'s' if total > 1 else ''} {'ont' if total > 1 else 'a'} été approuvée{'s' if total > 1 else ''} et intégrée{'s' if total > 1 else ''} à la base de données.

Offres approuvées :
{offers_text}
Merci pour votre contribution ! Vos données aident la communauté à comparer les offres d'électricité.

Vous pouvez continuer à contribuer :
{contributions_url}

---
MyElectricalData - Base de données communautaire des offres d'électricité
    """

    try:
        if await email_service.send_email(contributor.email, subject, html_content, text_content):
            logger.info(f"[CONTRIBUTION] Batch approval notification ({total} contributions) sent to: {contributor.id}")
        else:
            logger.warning(f"[CONTRIBUTION] Batch approval email failed for contributor {contributor.id}")
    except Exception as e:
        logger.error(f"[CONTRIBUTION] Failed to send batch approval email to {contributor.id}: {str(e)}")
        raise


async def send_info_request_notification(contribution: OfferContribution, contributor: User, message: str) -> None:
    """Send email notification to contributor requesting more information"""
    contributions_url = f"{settings.FRONTEND_URL}/contribute"

    subject = f"Demande d'information - {contribution.offer_name}"

    html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; padding: 20px;">
    <div style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); padding: 30px; text-align: center; border-radius: 10px 10px 0 0;">
        <h1 style="color: white; margin: 0;">MyElectricalData</h1>
    </div>

    <div style="background: #f9f9f9; padding: 30px; border-radius: 0 0 10px 10px;">
        <h2 style="color: #333; margin-top: 0;">Demande d'information sur votre contribution</h2>

        <p>Bonjour,</p>

        <p>Nous examinons actuellement votre contribution pour l'offre <strong>{contribution.offer_name}</strong> et nous avons besoin d'informations supplémentaires.</p>

        <div style="background: #e7f3ff; border-left: 4px solid #2196F3; padding: 15px; margin: 20px 0; border-radius: 0 5px 5px 0;">
            <p style="margin: 0; font-weight: bold; color: #1565C0;">Message de l'administrateur :</p>
            <p style="margin: 10px 0 0 0; color: #1565C0;">{message}</p>
        </div>

        <div style="background: white; padding: 15px; border-radius: 5px; margin: 20px 0;">
            <p><strong>Offre concernée :</strong> {contribution.offer_name}</p>
            <p><strong>Type :</strong> {contribution.offer_type}</p>
            <p><strong>Lien fourni :</strong> <a href="{contribution.price_sheet_url}" style="color: #667eea;">{contribution.price_sheet_url}</a></p>
            <p><strong>Date de soumission :</strong> {contribution.created_at.strftime('%d/%m/%Y à %H:%M')}</p>
        </div>

        <p>Vous pouvez répondre en soumettant une nouvelle contribution avec les informations corrigées :</p>

        <div style="text-align: center; margin: 30px 0;">
            <a href="{contributions_url}" style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: white; padding: 15px 30px; text-decoration: none; border-radius: 5px; display: inline-block; font-weight: bold;">
                Mettre à jour ma contribution
            </a>
        </div>

        <p style="color: #666; font-size: 14px;">Merci pour votre participation à la communauté MyElectricalData !</p>

        <hr style="border: none; border-top: 1px solid #ddd; margin: 30px 0;">

        <p style="color: #999; font-size: 12px; text-align: center;">
            MyElectricalData - Base de données communautaire des offres d'électricité
        </p>
    </div>
</body>
</html>
    """

    text_content = f"""
Demande d'information sur votre contribution - MyElectricalData

Bonjour,

Nous examinons actuellement votre contribution pour l'offre "{contribution.offer_name}" et nous avons besoin d'informations supplémentaires.

Message de l'administrateur :
{message}

Offre concernée : {contribution.offer_name}
Type : {contribution.offer_type}
Lien fourni : {contribution.price_sheet_url}
Date de soumission : {contribution.created_at.strftime('%d/%m/%Y à %H:%M')}

Vous pouvez mettre à jour votre contribution ici :
{contributions_url}

Merci pour votre participation à la communauté MyElectricalData !

---
MyElectricalData - Base de données communautaire des offres d'électricité
    """

    try:
        if await email_service.send_email(contributor.email, subject, html_content, text_content):
            logger.info(f"[CONTRIBUTION] Info request notification sent to contributor: {contributor.id}")
        else:
            logger.warning(f"[CONTRIBUTION] Info request email failed for contributor {contributor.id}")
    except Exception as e:
        logger.error(f"[CONTRIBUTION] Failed to send info request email to {contributor.id}: {str(e)}")
        raise
