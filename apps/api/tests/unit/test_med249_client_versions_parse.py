"""Contrat MED-249 de lecture et limitation des User-Agent."""
import dataclasses
import pytest
from src.services import client_versions as cv

@pytest.fixture(autouse=True)
def reset():
    cv.reset_throttle()

@pytest.mark.parametrize('ua,famille,version', [
    ('MyElectricalData-Client/2.49.2', 'MyElectricalData-Client', '2.49.2'),
    ('HomeAssistant/2024.12.1 aiohttp/3.9.5 Python/3.12', 'HomeAssistant', '2024.12.1'),
    ('python-requests/2.32.3', 'python-requests', '2.32.3'), ('kikivaou', 'kikivaou', '')])
def test_premier_jeton(ua, famille, version):
    info = cv.parse_client_ua(ua)
    assert (info.family, info.version, info.user_agent, info.ambiguous) == (famille, version, ua, False)

@pytest.mark.parametrize('ua', [None, '', '  ', 'Mozilla/5.0 Chrome/1', 'mOZiLLa/5.0 Firefox/1', 'Opera/9.0', 'oPeRa/1'])
def test_ignores(ua):
    assert cv.parse_client_ua(ua) is None

@pytest.mark.parametrize('famille,version,attendu', [('MyElectricalData-Client','1.0',True), ('MyElectricalData-Client','2.0.1',False), ('MyElectricalData-Client','1.0.1',False), ('Autre','1.0',False)])
def test_ambiguite(famille, version, attendu):
    assert cv.parse_client_ua(f'{famille}/{version}').ambiguous is attendu

def test_limites_et_controles():
    info = cv.parse_client_ua('A' * 100 + '\x01/B' + 'v' * 100 + '\x02 ' + 'x' * 500 + '\n')
    assert len(info.family) <= 64 and len(info.version) <= 32 and len(info.user_agent) <= 256
    assert all(ord(c) >= 32 and ord(c) != 127 for s in (info.family, info.version, info.user_agent) for c in s)

def test_info_immuable():
    info = cv.parse_client_ua('client/1')
    with pytest.raises((AttributeError, TypeError, dataclasses.FrozenInstanceError)):
        info.version = '2'

def test_throttle():
    assert cv.RECORD_INTERVAL_SECONDS == 3600
    a, b, autre = (cv.parse_client_ua(s) for s in ('client/1', 'client/2', 'autre/1'))
    assert cv.should_record('u1', a, now=0)
    assert not cv.should_record('u1', a, now=3599)
    assert cv.should_record('u2', a, now=1)
    assert cv.should_record('u1', autre, now=1)
    assert cv.should_record('u1', b, now=2)
    assert not cv.should_record('u1', b, now=3601)
    assert cv.should_record('u1', b, now=3602)
    cv.reset_throttle()
    assert cv.should_record('u1', b, now=3603)


@pytest.mark.parametrize('version', ['²', '2.²', '٣.1', '2..1', '2.50.', 'v2.50', '2.50-rc1'])
def test_version_non_numerique_ne_leve_pas(version):
    """Un en-tête hostile ne doit jamais casser l'administration (int() sur un chiffre non ASCII)."""
    assert cv.is_up_to_date('MyElectricalData-Client', version, '2.50.0') is False


def test_a_jour():
    assert cv.is_up_to_date('MyElectricalData-Client', '2.50.1', '2.50.0') is True
    assert cv.is_up_to_date('MyElectricalData-Client', '2.9.0', '2.50.0') is False
    assert cv.is_up_to_date('HomeAssistant', '2.50.0', '2.50.0') is True
    assert cv.is_up_to_date('HomeAssistant', '2099.1.1', '2.50.0') is False
    assert cv.is_up_to_date('MyElectricalData-Client', '1.0', '1.0') is False


def test_comparable_seule_la_famille_de_la_passerelle():
    assert cv.is_comparable('MyElectricalData-Client') is True
    assert cv.is_comparable('HomeAssistant') is False
    assert cv.is_comparable('python-requests') is False


def test_tri_des_versions():
    """Numérique (2.50 > 2.9), préversion sous sa version finale, version illisible ou absente en dernier."""
    attendu = ['2026.12.2', '2.50.1', '2.50.0', '2.50.0rc1', '2.9.0', '1.0', 'dev', '²', '']
    assert sorted(reversed(attendu), key=cv.version_sort_key, reverse=True)[:6] == attendu[:6]
    assert set(sorted(attendu, key=cv.version_sort_key, reverse=True)[6:]) == {'dev', '²', ''}
    assert sorted(attendu, key=cv.version_sort_key, reverse=True)[-1] == ''
