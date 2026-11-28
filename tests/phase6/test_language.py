"""Language and wording: HR sets the default language, numerals, personal choice and the company's own words; every
signed-in person receives them with the company header; the values are checked."""
import pytest

from tests.core.fixtures import bearer

pytestmark = pytest.mark.django_db


@pytest.fixture
def lw(demo, login_as):
    return {'hr': login_as(['hr']), 'emp': login_as(['employee'], employee_id=demo['sita'])}


def _put(client, who, body):
    return client.put('/api/v1/settings/language.policy', body, content_type='application/json', **bearer(who.token))


def test_defaults_reach_everyone(client, lw):
    lang = client.get('/api/v1/settings/company', **bearer(lw['emp'].token)).json()['language']
    assert lang == {'defaultLanguage': 'en', 'numerals': 'latin', 'allowPersonalChoice': True, 'wording': {'en': {}, 'ne': {}}}


def test_hr_sets_language_and_wording(client, lw):
    r = _put(client, lw['hr'], {'defaultLanguage': 'ne', 'numerals': 'devanagari', 'allowPersonalChoice': False,
                                'wording': {'en': {'  Leave  ': 'Time off', 'Blank': '  '}, 'ne': {'Leave': 'छुट्टी'}}})
    assert r.status_code == 200, r.content
    lang = client.get('/api/v1/settings/company', **bearer(lw['emp'].token)).json()['language']
    assert lang['defaultLanguage'] == 'ne' and lang['numerals'] == 'devanagari' and lang['allowPersonalChoice'] is False
    assert lang['wording'] == {'en': {'Leave': 'Time off'}, 'ne': {'Leave': 'छुट्टी'}}


def test_only_hr_and_only_valid_values(client, lw):
    assert _put(client, lw['emp'], {'defaultLanguage': 'ne'}).status_code == 403
    assert _put(client, lw['hr'], {'defaultLanguage': 'fr'}).status_code == 400
    assert _put(client, lw['hr'], {'wording': {'en': {'Leave': 5}}}).status_code == 400
    assert _put(client, lw['hr'], {'wording': {'en': {'x' * 301: 'y'}}}).status_code == 400
