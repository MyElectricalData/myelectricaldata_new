"""Issue #256 : FlexiWatt Nuit & Week-end typée HC_HP au catalogue, week-end compté en heures pleines.

Deux défauts de code derrière le défaut de données :
- l'export lit `pdl.pricing_option` AVANT `offer.offer_type`, et `PUT /offers/{id}` ne propageait pas
  un changement de type aux PDL qui avaient choisi l'offre : corriger le catalogue laissait les PDL
  abonnés en HC_HP (week-end toujours en heures pleines) ;
- rien n'empêchait une contribution de recréer la même offre avec un autre type : `deactivate_previous_offers`
  filtre sur `offer_type`, la grille courante en HC_NUIT_WEEKEND n'est alors jamais close.

La garde ne vise PAS « même nom, autre type » en général : en prod 55 des 86 couples fournisseur + nom
portent à la fois BASE et HC_HP (OHM Classique, TotalEnergies Access…), c'est la norme. Elle ne vise que
les noms qui portent déjà une option de la famille week-end (HC_NUIT_WEEKEND, HC_WEEKEND, BASE_WEEKEND, WEEKEND).
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.models import PDL, Base, EnergyOffer, EnergyProvider, OfferContribution
from src.routers import energy_offers

NOM = "FlexiWatt Nuit & Week-end"
ADMIN = SimpleNamespace(id=None, email="admin@example.org")
HC = Decimal("0.1640")
HP = Decimal("0.2315")
DEBUT = datetime(2026, 8, 1, tzinfo=UTC)
URL = "https://faq.enercoop.fr/grille.pdf"


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(
            text("INSERT INTO users (id, email, hashed_password, client_id, client_secret, is_active, is_admin, "
                 "email_verified, debug_mode, admin_data_sharing) "
                 "VALUES ('user-1', 'c@example.org', 'x', 'cid', 'x', true, false, true, false, false)")
        )
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.fixture(autouse=True)
def sans_notifications(monkeypatch: pytest.MonkeyPatch) -> None:
    async def rien(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(energy_offers, "send_batch_approval_notification", rien)


def flexiwatt(provider_id: str, offer_type: str, power_kva: int = 6, **prix: object) -> EnergyOffer:
    """Une variante de puissance, telle que la contribution d'origine l'a créée (prix week-end nuls)."""
    return EnergyOffer(provider_id=provider_id, name=NOM, offer_type=offer_type, power_kva=power_kva,
                       subscription_price=Decimal("14.50"), hc_price=HC, hp_price=HP, valid_from=DEBUT, **prix)


@pytest.fixture
async def enercoop(db: AsyncSession) -> EnergyProvider:
    fournisseur = EnergyProvider(name="Enercoop")
    db.add(fournisseur)
    await db.commit()
    return fournisseur


def pdl(usage_point_id: str, offer_id: str | None, option: str | None) -> PDL:
    return PDL(usage_point_id=usage_point_id, user_id="user-1", selected_offer_id=offer_id, pricing_option=option)


async def options(db: AsyncSession) -> dict[str, str | None]:
    db.expire_all()
    return {p.usage_point_id: p.pricing_option for p in (await db.execute(select(PDL))).scalars()}


# 1. PUT /offers propage le type aux PDL


@pytest.mark.asyncio
async def test_changer_le_type_d_une_offre_recale_les_pdl_qui_l_ont_choisie(db, enercoop):
    offre = flexiwatt(enercoop.id, "HC_HP")
    autre = flexiwatt(enercoop.id, "HC_HP", power_kva=9)
    db.add_all([offre, autre])
    await db.flush()
    db.add_all([
        pdl("11111111111111", offre.id, "HC_HP"),
        pdl("22222222222222", offre.id, "HC_HP"),
        pdl("33333333333333", autre.id, "HC_HP"),  # une autre puissance : hors périmètre
        pdl("44444444444444", None, "HC_HP"),  # aucune offre choisie : hors périmètre
    ])
    await db.commit()

    reponse = await energy_offers.update_offer(
        offre.id,
        {"offer_type": "HC_NUIT_WEEKEND", "hc_price_weekend": float(HC), "hp_price_weekend": float(HC)},
        current_user=ADMIN, db=db)

    assert reponse.success, reponse.error
    assert await options(db) == {
        "11111111111111": "HC_NUIT_WEEKEND",
        "22222222222222": "HC_NUIT_WEEKEND",
        "33333333333333": "HC_HP",
        "44444444444444": "HC_HP",
    }


@pytest.mark.asyncio
async def test_un_pdl_deja_sur_un_autre_type_n_est_pas_ecrase(db, enercoop):
    """Seuls les PDL encore sur l'ancien type suivent : un choix posé à la main (BASE) reste."""
    offre = flexiwatt(enercoop.id, "HC_HP")
    db.add(offre)
    await db.flush()
    db.add_all([pdl("11111111111111", offre.id, "HC_HP"), pdl("22222222222222", offre.id, "BASE"),
                pdl("33333333333333", offre.id, None)])
    await db.commit()

    assert (await energy_offers.update_offer(offre.id, {"offer_type": "HC_NUIT_WEEKEND"}, current_user=ADMIN, db=db)).success

    assert await options(db) == {"11111111111111": "HC_NUIT_WEEKEND", "22222222222222": "BASE", "33333333333333": None}


@pytest.mark.asyncio
async def test_une_modification_sans_changement_de_type_ne_touche_pas_aux_pdl(db, enercoop):
    offre = flexiwatt(enercoop.id, "HC_HP")
    db.add(offre)
    await db.flush()
    db.add(pdl("11111111111111", offre.id, "HC_HP"))
    await db.commit()

    # Même type renvoyé tel quel (le formulaire d'édition renvoie tous les champs) puis un simple renommage
    assert (await energy_offers.update_offer(offre.id, {"offer_type": "HC_HP", "name": NOM + " 2026"},
                                             current_user=ADMIN, db=db)).success

    assert await options(db) == {"11111111111111": "HC_HP"}


@pytest.mark.asyncio
async def test_le_type_change_et_les_prix_week_end_sont_ecrits(db, enercoop):
    """Témoin du chemin existant : la propagation n'y change rien (prix week-end = HC, type écrit)."""
    offre = flexiwatt(enercoop.id, "HC_HP")
    db.add(offre)
    await db.flush()
    offre_id = offre.id
    await db.commit()
    db.expire_all()

    assert (await energy_offers.update_offer(
        offre_id, {"offer_type": "HC_NUIT_WEEKEND", "hc_price_weekend": float(HC), "hp_price_weekend": float(HC)},
        current_user=ADMIN, db=db)).success

    db.expire_all()
    corrigee = await db.get(EnergyOffer, offre_id)
    assert corrigee.offer_type == "HC_NUIT_WEEKEND"
    assert (corrigee.hc_price_weekend, corrigee.hp_price_weekend) == (HC, HC)
    assert corrigee.price_updated_at is not None


# 2. Garde à l'approbation des contributions


def contribution(enercoop: EnergyProvider, offer_type: str, nom: str = NOM) -> OfferContribution:
    return OfferContribution(
        contributor_user_id="user-1", contribution_type="NEW_OFFER", existing_provider_id=enercoop.id,
        offer_name=f"{nom} - 6 kVA", offer_type=offer_type, valid_from=DEBUT, price_sheet_url=URL, power_kva=6,
        pricing_data={"subscription_price": 14.5, "hc_price": 0.164, "hp_price": 0.2315})


async def soumettre(db: AsyncSession, c: OfferContribution) -> str:
    db.add(c)
    await db.commit()
    return c.id


async def approuver_une_par_une(db: AsyncSession, cid: str):
    return await energy_offers.approve_contribution(cid, current_user=ADMIN, db=db)


async def approuver_en_lot(db: AsyncSession, cid: str):
    return await energy_offers.bulk_approve_contributions({"contribution_ids": [cid]}, current_user=ADMIN, db=db)


async def lignes(db: AsyncSession, nom: str = NOM) -> list[EnergyOffer]:
    db.expire_all()
    return list((await db.execute(select(EnergyOffer).where(EnergyOffer.name == nom))).scalars())


@pytest.mark.asyncio
async def test_hc_hp_refusee_quand_le_nom_porte_deja_une_option_week_end_unitaire(db, enercoop):
    db.add(flexiwatt(enercoop.id, "HC_NUIT_WEEKEND"))
    await db.commit()
    cid = await soumettre(db, contribution(enercoop, "HC_HP"))

    reponse = await approuver_une_par_une(db, cid)

    assert not reponse.success
    assert reponse.error.code == "INVALID_DATA"
    # Message explicite : le type en place et le type refusé
    assert "HC_NUIT_WEEKEND" in reponse.error.message and "HC_HP" in reponse.error.message
    assert [o.offer_type for o in await lignes(db)] == ["HC_NUIT_WEEKEND"]  # rien créé, rien clos
    assert (await db.get(OfferContribution, cid)).status == "pending"


@pytest.mark.asyncio
async def test_hc_hp_refusee_quand_le_nom_porte_deja_une_option_week_end_en_lot(db, enercoop):
    db.add(flexiwatt(enercoop.id, "HC_NUIT_WEEKEND"))
    await db.commit()
    cid = await soumettre(db, contribution(enercoop, "HC_HP"))

    reponse = await approuver_en_lot(db, cid)

    # Le lot tolère une contribution en échec (ignorée) mais n'écrit rien pour elle
    assert reponse.data["processed"] == 0
    assert reponse.data["errors"] and "HC_NUIT_WEEKEND" in reponse.data["errors"][0]["error"]
    assert [o.offer_type for o in await lignes(db)] == ["HC_NUIT_WEEKEND"]
    assert (await db.get(OfferContribution, cid)).status == "pending"


@pytest.mark.asyncio
@pytest.mark.parametrize("approuver", [approuver_une_par_une, approuver_en_lot], ids=["unitaire", "lot"])
async def test_meme_type_week_end_clot_l_ancienne_grille(db, enercoop, approuver):
    """La bonne contribution (HC_NUIT_WEEKEND) suit son cours : la grille d'avant est close."""
    ancienne = flexiwatt(enercoop.id, "HC_NUIT_WEEKEND")
    ancienne.valid_from = datetime(2026, 2, 26, tzinfo=UTC)
    db.add(ancienne)
    await db.commit()
    cid = await soumettre(db, contribution(enercoop, "HC_NUIT_WEEKEND"))

    reponse = await approuver(db, cid)

    assert reponse.success, reponse.error
    courantes = [o for o in await lignes(db) if o.valid_to is None]
    assert len(courantes) == 1 and courantes[0].id != ancienne.id


@pytest.mark.asyncio
@pytest.mark.parametrize("approuver", [approuver_une_par_une, approuver_en_lot], ids=["unitaire", "lot"])
async def test_base_et_hc_hp_d_un_meme_nom_restent_permis(db, enercoop, approuver):
    """Témoin : 55 couples fournisseur + nom de prod portent BASE et HC_HP (OHM Classique…). Pas de garde ici."""
    db.add(EnergyOffer(provider_id=enercoop.id, name="Classique", offer_type="BASE", power_kva=6,
                       subscription_price=Decimal("14"), base_price=Decimal("0.25"), valid_from=DEBUT))
    await db.commit()
    cid = await soumettre(db, contribution(enercoop, "HC_HP", nom="Classique"))

    reponse = await approuver(db, cid)

    assert reponse.success, reponse.error
    assert sorted(o.offer_type for o in await lignes(db, "Classique")) == ["BASE", "HC_HP"]


@pytest.mark.asyncio
@pytest.mark.parametrize("approuver", [approuver_une_par_une, approuver_en_lot], ids=["unitaire", "lot"])
async def test_les_deux_options_d_une_offre_week_end_restent_permises(db, enercoop, approuver):
    """Témoin : EDF Zen Week-End existe en HC_WEEKEND ET BASE_WEEKEND (deux options de la même famille)."""
    db.add(EnergyOffer(provider_id=enercoop.id, name="Zen Week-End", offer_type="HC_WEEKEND", power_kva=6,
                       subscription_price=Decimal("14"), hc_price=HC, hp_price=HP, valid_from=DEBUT))
    await db.commit()
    cid = await soumettre(db, contribution(enercoop, "BASE_WEEKEND", nom="Zen Week-End"))

    reponse = await approuver(db, cid)

    assert reponse.success, reponse.error
    assert sorted(o.offer_type for o in await lignes(db, "Zen Week-End")) == ["BASE_WEEKEND", "HC_WEEKEND"]


@pytest.mark.asyncio
async def test_une_contribution_update_offer_qui_change_le_type_recale_aussi_les_pdl(db, enercoop):
    """Même trou que PUT /offers : la mise à jour générique d'une contribution réécrit offer_type."""
    offre = flexiwatt(enercoop.id, "HC_HP")
    db.add(offre)
    await db.flush()
    db.add_all([pdl("11111111111111", offre.id, "HC_HP"), pdl("22222222222222", offre.id, "BASE")])
    await db.commit()
    c = contribution(enercoop, "HC_NUIT_WEEKEND")
    c.contribution_type, c.existing_offer_id = "UPDATE_OFFER", offre.id
    cid = await soumettre(db, c)

    assert (await approuver_une_par_une(db, cid)).success

    assert await options(db) == {"11111111111111": "HC_NUIT_WEEKEND", "22222222222222": "BASE"}
