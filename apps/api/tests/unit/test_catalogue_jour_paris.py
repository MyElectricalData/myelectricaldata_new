"""Règles du catalogue et dates des contributions en heure de Paris."""
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.models import EnergyOffer, EnergyProvider, OfferContribution, User
from src.models.base import Base
from src.routers import energy_offers

ANCIENNE = datetime(2026, 2, 5, tzinfo=UTC)
# Fin de la veille à Paris : l'ancienne offre reste en vigueur tout le 31/07 (simulateur, export HA)
FIN_VEILLE = datetime(2026, 7, 31, 23, 59, 59, tzinfo=ZoneInfo("Europe/Paris"))


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [User.__table__, EnergyProvider.__table__, EnergyOffer.__table__, OfferContribution.__table__]
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=tables))
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.fixture(autouse=True)
def sans_mail(monkeypatch: pytest.MonkeyPatch) -> None:
    async def rien(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(energy_offers, "send_batch_approval_notification", rien)


@pytest.fixture
async def enercoop(db: AsyncSession) -> SimpleNamespace:
    """Enercoop en base : BasicWatt 3/6/9 kVA ouverte depuis le 05/02/2026, et une autre offre BASE."""
    contributeur = User(email="c@example.org", hashed_password="x", client_id="cid", client_secret="s")
    fournisseur = EnergyProvider(name="Enercoop")
    db.add_all([contributeur, fournisseur])
    await db.flush()
    basicwatt = {
        kva: EnergyOffer(
            provider_id=fournisseur.id, name="BasicWatt", offer_type="BASE", power_kva=kva,
            subscription_price=10.0 + kva, base_price=0.25, valid_from=ANCIENNE,
        )
        for kva in (3, 6, 9)
    }
    autre = EnergyOffer(
        provider_id=fournisseur.id, name="Coopérative", offer_type="BASE", power_kva=6,
        subscription_price=14.0, base_price=0.27, valid_from=ANCIENNE,
    )
    db.add_all([*basicwatt.values(), autre])
    await db.commit()
    return SimpleNamespace(contributeur=contributeur, fournisseur=fournisseur, basicwatt=basicwatt, autre=autre)


Approbation = Callable[[AsyncSession, list[str]], Awaitable[None]]


async def une_par_une(db: AsyncSession, ids: list[str]) -> None:
    admin = SimpleNamespace(id=None, email="admin@example.org")
    for cid in ids:
        reponse = await energy_offers.approve_contribution(cid, current_user=admin, db=db)
        assert reponse.success, reponse.error


async def en_lot(db: AsyncSession, ids: list[str]) -> None:
    admin = SimpleNamespace(id=None, email="admin@example.org")
    reponse = await energy_offers.bulk_approve_contributions({"contribution_ids": ids}, current_user=admin, db=db)
    assert reponse.success, reponse.error
    assert reponse.data["processed"] == len(ids), reponse.data


CHEMINS = [pytest.param(une_par_une, id="unitaire"), pytest.param(en_lot, id="lot")]


async def soumettre(db: AsyncSession, contributions: list[OfferContribution]) -> list[str]:
    db.add_all(contributions)
    await db.commit()
    return [c.id for c in contributions]


ANCIEN_PRIX = datetime(2026, 1, 1, tzinfo=UTC)
URL = "https://example.org/nouvelle.pdf"


@pytest.fixture(autouse=True)
def sans_notifications_contribution(monkeypatch: pytest.MonkeyPatch) -> None:
    """Neutralise également les notifications de soumission."""
    async def rien(*_args: object, **_kwargs: object) -> None:
        return None
    for nom in ("send_contribution_notification", "send_batch_contribution_notification"):
        monkeypatch.setattr(energy_offers, nom, rien)
    monkeypatch.setattr(energy_offers.slack_service, "send_contribution_notification", rien)
    monkeypatch.setattr(energy_offers.slack_service, "send_batch_contribution_notification", rien)


async def lignes_basicwatt(db: AsyncSession) -> list[EnergyOffer]:
    """Relit toutes les puissances de l'offre."""
    db.expire_all()
    return list((await db.execute(select(EnergyOffer).where(EnergyOffer.name == "BasicWatt"))).scalars().all())


def contribution_grille(base: SimpleNamespace, debut: datetime, **champs: object) -> OfferContribution:
    """Construit une contribution avec un nom de puissance à nettoyer."""
    valeurs = dict(power_kva=6, pricing_data={"subscription_price": 26.0, "base_price": 0.28}, price_sheet_url=URL)
    valeurs.update(champs)
    return OfferContribution(contributor_user_id=base.contributeur.id, contribution_type="NEW_OFFER",
        existing_provider_id=base.fournisseur.id, offer_name="BasicWatt - 6 kVA", offer_type="BASE",
        valid_from=debut, **valeurs)


@pytest.mark.asyncio
@pytest.mark.parametrize("approuver", CHEMINS)
async def test_meme_jour_paris_instants_mixtes_met_a_jour_sans_cloture(db, enercoop, approuver):
    """Minuit Paris et minuit UTC désignent le même jour local."""
    ancienne = enercoop.basicwatt[6]
    identifiant = ancienne.id
    ancienne.valid_from = datetime(2026, 7, 31, 22, tzinfo=UTC)
    await db.commit()
    cid = (await soumettre(db, [contribution_grille(enercoop, datetime(2026, 8, 1, tzinfo=UTC))]))[0]
    await approuver(db, [cid])
    lignes = await lignes_basicwatt(db)
    [offre] = [o for o in lignes if o.power_kva == 6]
    assert offre.id == identifiant and offre.valid_to is None
    assert offre.base_price == Decimal("0.28")
    assert (await db.get(OfferContribution, cid)).status == "approved"


@pytest.mark.asyncio
async def test_desactivation_ignore_le_meme_jour_paris(db, enercoop):
    """Une grille plus tôt dans la même journée locale ne peut être close."""
    offre = enercoop.basicwatt[6]
    identifiant, fournisseur = offre.id, enercoop.fournisseur.id
    offre.valid_from = datetime(2026, 7, 31, 22, tzinfo=UTC)
    await db.commit()
    nombre = await energy_offers.deactivate_previous_offers(db, fournisseur, "BASE", "BasicWatt", 6, datetime(2026, 8, 1, tzinfo=UTC))
    await db.commit()
    db.expire_all()
    assert nombre == 0
    assert (await db.get(EnergyOffer, identifiant)).valid_to is None


@pytest.mark.asyncio
@pytest.mark.parametrize("approuver", CHEMINS)
@pytest.mark.parametrize("debut,fin", [
    (datetime(2026, 10, 31, 23, tzinfo=UTC), datetime(2026, 10, 31, 22, 59, 59, tzinfo=UTC)),
    (datetime(2026, 7, 31, 22, tzinfo=UTC), datetime(2026, 7, 31, 21, 59, 59, tzinfo=UTC)),
], ids=["hiver", "ete"])
async def test_cloture_a_la_derniere_seconde_de_la_veille_paris(db, enercoop, approuver, debut, fin):
    """La grille précédente couvre toute la veille sans interruption."""
    identifiant = enercoop.basicwatt[6].id
    cid = (await soumettre(db, [contribution_grille(enercoop, debut)]))[0]
    await approuver(db, [cid])
    lignes = await lignes_basicwatt(db)
    ancienne = next(o for o in lignes if o.id == identifiant)
    nouvelle = next(o for o in lignes if o.power_kva == 6 and o.id != identifiant)
    assert ancienne.valid_to == fin
    assert ancienne.valid_to + timedelta(seconds=1) == nouvelle.valid_from


@pytest.mark.asyncio
@pytest.mark.parametrize("approuver", CHEMINS)
@pytest.mark.parametrize("fin,prix,creee", [
    ("2026-03-31", "0.28", False),
    ("2026-06-30", "0.25", True),
    ("2026-06-30", "0.28", True),
], ids=["meme-fin-corrigee-en-place", "autre-fin-prix-identiques", "autre-fin-prix-differents"])
async def test_grille_historique_comparee_aussi_par_sa_fin(db, enercoop, approuver, fin, prix, creee):
    """Même début mais autre fin : une autre période, jamais un doublon ni une correction en place."""
    historique = EnergyOffer(
        provider_id=enercoop.fournisseur.id, name="BasicWatt", offer_type="BASE", power_kva=6,
        subscription_price=16.0, base_price=0.25,
        valid_from=datetime(2025, 12, 31, 23, tzinfo=UTC), valid_to=energy_offers.end_of_day(datetime(2026, 3, 31).date()),
    )
    db.add(historique)
    await db.commit()
    identifiant, fin_initiale = historique.id, historique.valid_to
    contribution = contribution_grille(
        enercoop, datetime(2026, 1, 1, tzinfo=UTC),
        pricing_data={"subscription_price": 16.0, "base_price": float(prix), "valid_to": fin},
    )
    cid = (await soumettre(db, [contribution]))[0]
    await approuver(db, [cid])
    lignes = await lignes_basicwatt(db)
    fermees = [o for o in lignes if o.power_kva == 6 and o.valid_to is not None]
    assert len(fermees) == (2 if creee else 1)
    conservee = next(o for o in fermees if o.id == identifiant)
    assert conservee.valid_to == fin_initiale
    assert conservee.base_price == (Decimal("0.28") if prix == "0.28" and not creee else Decimal("0.25"))
    assert (await db.get(OfferContribution, cid)).status == "approved"


@pytest.mark.asyncio
@pytest.mark.parametrize("approuver", CHEMINS)
@pytest.mark.parametrize("url_existante,url_attendue", [(None, URL), ("https://example.org/original.pdf", "https://example.org/original.pdf")])
async def test_doublon_identique_conserve_la_grille_et_complete_eventuellement_url(db, enercoop, approuver, url_existante, url_attendue):
    """Un doublon identique ne modifie ni les dates ni l'horodatage des prix."""
    offre = enercoop.basicwatt[6]
    identifiant = offre.id
    offre.valid_from = datetime(2026, 7, 31, 22, tzinfo=UTC)
    offre.price_updated_at = ANCIEN_PRIX
    offre.offer_url = url_existante
    await db.commit()
    cid = (await soumettre(db, [contribution_grille(enercoop, datetime(2026, 8, 1, tzinfo=UTC), pricing_data={"subscription_price": 16.0, "base_price": 0.25})]))[0]
    await approuver(db, [cid])
    lignes = await lignes_basicwatt(db)
    assert len(lignes) == 3
    offre = next(o for o in lignes if o.id == identifiant)
    assert offre.valid_to is None and offre.price_updated_at == ANCIEN_PRIX
    assert offre.offer_url == url_attendue
    assert (await db.get(OfferContribution, cid)).status == "approved"


@pytest.mark.asyncio
@pytest.mark.parametrize("approuver", CHEMINS)
async def test_doublons_identiques_des_variantes_ne_creent_aucune_offre(db, enercoop, approuver):
    """Chaque variante identique est reconnue indépendamment."""
    for offre in enercoop.basicwatt.values():
        offre.valid_from = datetime(2026, 7, 31, 22, tzinfo=UTC)
        offre.price_updated_at = ANCIEN_PRIX
    await db.commit()
    variantes = [{"power_kva": k, "subscription_price": 10.0 + k, "base_price": 0.25} for k in (3, 6)]
    cid = (await soumettre(db, [contribution_grille(enercoop, datetime(2026, 8, 1, tzinfo=UTC), power_kva=None, pricing_data=None, power_variants=variantes)]))[0]
    await approuver(db, [cid])
    lignes = await lignes_basicwatt(db)
    assert len(lignes) == 3
    assert all(o.valid_to is None and o.price_updated_at == ANCIEN_PRIX for o in lignes)
    assert (await db.get(OfferContribution, cid)).status == "approved"


@pytest.mark.asyncio
@pytest.mark.parametrize("approuver", CHEMINS)
async def test_prix_differents_le_meme_jour_modifient_seulement_la_puissance(db, enercoop, approuver):
    """Les nouveaux prix remplacent ceux de la ligne existante, sans toucher aux sœurs."""
    for offre in enercoop.basicwatt.values():
        offre.valid_from = datetime(2026, 7, 31, 22, tzinfo=UTC)
        offre.price_updated_at = ANCIEN_PRIX
    ids = {k: o.id for k, o in enercoop.basicwatt.items()}
    await db.commit()
    cid = (await soumettre(db, [contribution_grille(enercoop, datetime(2026, 8, 1, tzinfo=UTC))]))[0]
    await approuver(db, [cid])
    lignes = await lignes_basicwatt(db)
    assert len(lignes) == 3
    par_puissance = {o.power_kva: o for o in lignes}
    offre = par_puissance[6]
    assert offre.id == ids[6] and offre.valid_to is None
    assert offre.subscription_price == Decimal("26") and offre.base_price == Decimal("0.28")
    assert offre.offer_url == URL and offre.price_updated_at > ANCIEN_PRIX
    for k in (3, 9):
        soeur = par_puissance[k]
        assert soeur.id == ids[k] and soeur.valid_to is None and soeur.price_updated_at == ANCIEN_PRIX
        assert soeur.subscription_price == Decimal(str(10 + k)) and soeur.base_price == Decimal("0.25")
    assert (await db.get(OfferContribution, cid)).status == "approved"


@pytest.mark.asyncio
@pytest.mark.parametrize("approuver", CHEMINS)
@pytest.mark.parametrize("prix_communs", [None, {}], ids=["absents", "vides"])
async def test_variantes_creent_et_cloturent_chaque_puissance(db, enercoop, approuver, prix_communs):
    """Les prix plats de trois variantes produisent trois grilles distinctes."""
    ids = {k: o.id for k, o in enercoop.basicwatt.items()}
    variantes = [{"power_kva": k, "subscription_price": 20.0 + k, "base_price": 0.28} for k in (3, 6, 9)]
    cid = (await soumettre(db, [contribution_grille(enercoop, datetime(2026, 8, 1, tzinfo=UTC), power_kva=None, pricing_data=prix_communs, power_variants=variantes)]))[0]
    await approuver(db, [cid])
    lignes = await lignes_basicwatt(db)
    assert len(lignes) == 6
    for k in (3, 6, 9):
        ancienne = next(o for o in lignes if o.id == ids[k])
        nouvelle = next(o for o in lignes if o.power_kva == k and o.id != ids[k])
        assert ancienne.valid_to == FIN_VEILLE
        assert nouvelle.valid_to is None and nouvelle.subscription_price == Decimal(str(20 + k))
        assert nouvelle.base_price == Decimal("0.28")
    assert (await db.get(OfferContribution, cid)).status == "approved"


@pytest.mark.parametrize("valeur,attendu", [
    ("2026-08-01", datetime(2026, 7, 31, 22, tzinfo=UTC)),
    ("2026-11-01", datetime(2026, 10, 31, 23, tzinfo=UTC)),
    ("2026-08-01T00:00:00+00:00", datetime(2026, 8, 1, tzinfo=UTC)),
    ("2026-08-01T00:00:00Z", datetime(2026, 8, 1, tzinfo=UTC)),
    (None, None), ("", None), ("illisible", None),
])
def test_lecture_date_contribution_selon_heure_paris(valeur, attendu):
    """Une date seule désigne minuit à Paris, un instant reste inchangé."""
    resultat = energy_offers.parse_iso_datetime(valeur)
    assert resultat == attendu
    if resultat is not None:
        assert resultat.tzinfo is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("chemin", ["creation", "lot", "modification"])
async def test_points_entree_contribution_enregistrent_minuit_paris(db, enercoop, chemin):
    """Les trois formulaires enregistrent le même instant pour une date seule."""
    utilisateur = SimpleNamespace(id=enercoop.contributeur.id, email=enercoop.contributeur.email, is_admin=False, role_id=None)
    donnees = {"contribution_type": "NEW_OFFER", "existing_provider_id": enercoop.fournisseur.id,
        "offer_name": "BasicWatt", "offer_type": "BASE", "power_kva": 6,
        "pricing_data": {"subscription_price": 26, "base_price": 0.28}, "price_sheet_url": URL, "valid_from": "2026-08-01"}
    if chemin == "creation":
        reponse = await energy_offers.create_contribution(donnees, current_user=utilisateur, db=db)
    elif chemin == "lot":
        reponse = await energy_offers.create_contributions_batch({"contributions": [donnees], "price_sheet_url": URL}, current_user=utilisateur, db=db)
        assert reponse.data["created"] == 1
    else:
        contribution = contribution_grille(enercoop, datetime(2026, 1, 1, tzinfo=UTC))
        [cid] = await soumettre(db, [contribution])
        reponse = await energy_offers.update_contribution(cid, donnees, current_user=utilisateur, db=db)
    assert reponse.success, reponse.error
    db.expire_all()
    [contribution] = (await db.execute(select(OfferContribution))).scalars().all()
    assert contribution.valid_from == datetime(2026, 7, 31, 22, tzinfo=UTC)


@pytest.mark.asyncio
@pytest.mark.parametrize("approuver", CHEMINS)
async def test_renommage_ne_touche_que_le_nom(db, enercoop, approuver):
    """Un renommage approuvé, seul ou en lot, garde prix et dates de l'offre."""
    offre = enercoop.basicwatt[6]
    identifiant = offre.id
    contribution = OfferContribution(contributor_user_id=enercoop.contributeur.id, contribution_type="UPDATE_OFFER",
        existing_provider_id=enercoop.fournisseur.id, existing_offer_id=identifiant,
        offer_name="[RENOMMAGE] BasicWatt Verte - 6 kVA", offer_type="BASE", power_kva=6, pricing_data={},
        price_sheet_url=URL)
    [cid] = await soumettre(db, [contribution])
    await approuver(db, [cid])
    db.expire_all()
    offre = await db.get(EnergyOffer, identifiant)
    assert offre.name == "BasicWatt Verte"
    assert offre.subscription_price == Decimal("16") and offre.base_price == Decimal("0.25")
    assert offre.valid_from == ANCIENNE and offre.valid_to is None
    assert (await db.get(OfferContribution, cid)).status == "approved"


@pytest.mark.asyncio
async def test_lot_prix_illisible_n_ecrit_rien(db, enercoop):
    """Un prix illisible sur la 2e variante est refusé avant toute clôture ou création."""
    variantes = [{"power_kva": 6, "subscription_price": 26.0, "base_price": 0.28},
        {"power_kva": 9, "subscription_price": 29.0, "base_price": "abc"}]
    [cid] = await soumettre(db, [contribution_grille(enercoop, datetime(2026, 8, 1, tzinfo=UTC),
        power_kva=None, pricing_data=None, power_variants=variantes)])
    admin = SimpleNamespace(id=None, email="admin@example.org")
    reponse = await energy_offers.bulk_approve_contributions({"contribution_ids": [cid]}, current_user=admin, db=db)
    assert reponse.success and reponse.data["processed"] == 0 and reponse.data["errors"]
    lignes = await lignes_basicwatt(db)
    assert len(lignes) == 3 and all(o.valid_to is None for o in lignes)
    assert (await db.get(OfferContribution, cid)).status == "pending"


@pytest.mark.asyncio
async def test_url_non_http_n_est_pas_reportee_sur_l_offre(db, enercoop):
    """Une URL de contribution javascript: n'atteint jamais offer_url."""
    [cid] = await soumettre(db, [contribution_grille(enercoop, datetime(2026, 8, 1, tzinfo=UTC),
        price_sheet_url="javascript:alert(1)")])
    await une_par_une(db, [cid])
    lignes = await lignes_basicwatt(db)
    [nouvelle] = [o for o in lignes if o.valid_from == datetime(2026, 8, 1, tzinfo=UTC)]
    assert nouvelle.offer_url is None
