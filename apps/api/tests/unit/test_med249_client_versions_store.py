"""Contrat du modèle et de la persistance isolée MED-249."""
from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import event, select, String, UniqueConstraint
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from src.models import Base, User, UserClientVersion
from src.models.base import TZDateTime
from src.models import database
from src.services import client_versions as cv

@pytest.fixture
async def contexte(monkeypatch):
    moteur = create_async_engine('sqlite+aiosqlite:///:memory:')
    @event.listens_for(moteur.sync_engine, 'connect')
    def activer_fk(conn, record):
        conn.execute('PRAGMA foreign_keys=ON')
    async with moteur.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    fabrique = async_sessionmaker(moteur, expire_on_commit=False)
    monkeypatch.setattr(database, 'async_session_maker', fabrique)
    async with fabrique() as session:
        user = User(email='store@example.test', hashed_password='hash', client_id='store-id', client_secret='store-secret', is_active=True)
        session.add(user)
        await session.commit()
        yield session, user
    await moteur.dispose()

def test_structure():
    table = UserClientVersion.__table__
    assert table.name == 'user_client_versions' and table.c.id.primary_key
    assert table.c.user_id.index
    assert any(fk.target_fullname == 'users.id' and fk.ondelete == 'CASCADE' for fk in table.c.user_id.foreign_keys)
    for nom, taille in [('family', 64), ('version', 32), ('user_agent', 256)]:
        assert isinstance(table.c[nom].type, String) and table.c[nom].type.length == taille
    for nom in ('first_seen', 'last_seen'):
        assert isinstance(table.c[nom].type, TZDateTime)
        assert table.c[nom].type.impl.timezone is True
    assert any(
        isinstance(c, UniqueConstraint) and {x.name for x in c.columns} == {'user_id', 'family'}
        for c in table.constraints
    )

async def test_upsert_et_familles(contexte):
    session, user = contexte
    t = datetime(2026, 1, 1, tzinfo=timezone.utc)
    for ua, date in [('Client/1', t), ('Client/2', t + timedelta(hours=1)), ('Autre/3', t)]:
        assert await cv.record_client_version(user.id, cv.parse_client_ua(ua), now=date) is None
    lignes = (await session.execute(select(UserClientVersion))).scalars().all()
    assert len(lignes) == 2
    ligne = next(x for x in lignes if x.family == 'Client')
    assert (ligne.version, ligne.user_agent) == ('2', 'Client/2')
    assert ligne.first_seen.replace(tzinfo=timezone.utc) == t
    assert ligne.last_seen.replace(tzinfo=timezone.utc) == t + timedelta(hours=1)

async def test_unicite_et_cascade(contexte):
    session, user = contexte
    t = datetime.now(timezone.utc)
    def ligne():
        return UserClientVersion(user_id=user.id, family='Client', version='1', user_agent='Client/1', first_seen=t, last_seen=t)
    identifiant = user.id
    session.add(ligne())
    await session.commit()
    session.add(ligne())
    with pytest.raises(IntegrityError):
        await session.commit()
    await session.rollback()
    await session.delete(await session.get(User, identifiant))
    await session.commit()
    assert (await session.execute(select(UserClientVersion))).scalars().all() == []

async def test_erreur_base_avalee(monkeypatch):
    def panne():
        raise RuntimeError('base indisponible')
    monkeypatch.setattr(database, 'async_session_maker', panne)
    assert await cv.record_client_version('u', cv.parse_client_ua('Client/1')) is None

async def test_erreur_base_oublie_le_throttle(monkeypatch):
    """Une écriture ratée (pool saturé) ne doit pas masquer l'utilisateur pendant une heure."""
    cv.reset_throttle()
    def panne():
        raise RuntimeError('base indisponible')
    monkeypatch.setattr(database, 'async_session_maker', panne)
    info = cv.parse_client_ua('Client/1')
    assert cv.should_record('u', info) is True
    assert cv.should_record('u', info) is False  # noté : throttle actif
    await cv.record_client_version('u', info)
    assert cv.should_record('u', info) is True  # écriture ratée : retentée au prochain appel
    cv.reset_throttle()

async def test_relecture_conserve_le_fuseau(contexte):
    session, user = contexte
    instant = datetime(2026, 8, 1, 13, 45, tzinfo=timezone.utc)
    await cv.record_client_version(user.id, cv.parse_client_ua('Client/1'), now=instant)
    session.expunge_all()
    ligne = (await session.scalars(select(UserClientVersion))).one()
    for valeur in (ligne.first_seen, ligne.last_seen):
        assert valeur.tzinfo is not None
        assert valeur == instant
