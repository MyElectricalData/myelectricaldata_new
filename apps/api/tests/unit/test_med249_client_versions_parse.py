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
