"""crypto.py reads what the TypeScript API wrote (fixtures recorded from it), so existing data stays readable."""
import base64
import json
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag

from hajiri.core.crypto import FieldCipher, hash_password, password_policy_error, sha256_hex, verify_password

FIXTURE = json.loads((Path(__file__).parent.parent / 'parity' / 'fixtures' / 'crypto.json').read_text())
CIPHER = FieldCipher.from_base64(FIXTURE['key'])


def test_decrypts_ts_ciphertexts_and_matches_blind_index():
    for x in FIXTURE['cipher']:
        assert CIPHER.decrypt(base64.b64decode(x['blob']), x['aad']) == x['plain']
        assert CIPHER.blind_index(x['plain']) == x['bidx']


def test_wrong_aad_is_rejected():
    x = FIXTURE['cipher'][0]
    with pytest.raises(InvalidTag):
        CIPHER.decrypt(base64.b64decode(x['blob']), x['aad'] + 'x')


def test_verifies_ts_password_hashes():
    for x in FIXTURE['passwords']:
        assert verify_password(x['password'], x['hash'], FIXTURE['pepper'])
        assert not verify_password(x['password'] + '!', x['hash'], FIXTURE['pepper'])
        assert not verify_password(x['password'], x['hash'], 'other-pepper')


def test_session_hash_matches_ts():
    for x in FIXTURE['sha256']:
        assert sha256_hex(x['in']) == x['out']


def test_malformed_hash_is_false_not_error():
    assert not verify_password('x', 'bcrypt$whatever')
    assert not verify_password('x', 'scrypt$$8$1$a$b')


def test_password_policy():
    assert password_policy_error('short') == 'Password must be at least 12 characters'
    assert password_policy_error('aaaaaaaaaaaaaa') == 'Password is too repetitive'
    assert password_policy_error('Password1234') == 'Password is too common'
    assert password_policy_error('a long enough passphrase') is None


@pytest.mark.parametrize('pw, why', [
    ('Password2024!', 'common'), ('Sunshine!!2025', 'common'), ('monkey12345678', 'common'), ('1qaz2wsx3edc', 'common'),
    ('qwerty123456', 'common'), ('iloveyou1234', 'common'),                      # Django's breach list (originally accepted)
    ('qwertyuiopas', 'run'), ('zyxwvutsrqpo', 'run'), ('1234-5678-9012', 'run'),
    ('abcabcabcabc', 'repetitive'), ('121212121212', 'repetitive'), ('aaaabbbbaaaa', 'repetitive'),
])
def test_password_policy_refuses_known_and_easy_passwords(pw, why):
    """Originally only four passwords were refused."""
    words = {'common': 'too common', 'run': 'too easy to guess', 'repetitive': 'too repetitive'}
    assert words[why] in password_policy_error(pw)


def test_password_policy_refuses_the_persons_name_and_accepts_passphrases(tmp_path, settings):
    ctx = ('ram.thapa@example.com', 'Ram Thapa')
    for bad in ('thapa-likes-tea-2025', 'Thapa@2025!!!', 'my name is thapa'):
        assert password_policy_error(bad, context=ctx) == 'Password must not contain your name or e-mail address', bad
    assert password_policy_error('Bimu@2025!!!!', context=('bimu@example.com',)) == \
        'Password must not contain your name or e-mail address'                  # a short name with only digits around
    for ok in ('green-likes-tea-2025', 'correct horse battery staple', 'Tr0ub4dor&3x!', 'x7#9q2!!m3kz', 'gram-of-salt-77'):
        assert password_policy_error(ok, context=ctx) is None, ok
    from hajiri.core import crypto
    (tmp_path / 'ours.txt').write_text('# company words\nhulasindustries\n')
    settings.PASSWORD_BLOCKLIST_FILE = str(tmp_path / 'ours.txt')
    crypto._blocklist.cache_clear()
    try:
        assert password_policy_error('HulasIndustries2025!') == 'Password is too common'
    finally:
        crypto._blocklist.cache_clear()


def test_the_api_applies_the_policy_with_the_users_own_name(demo, login_as):
    from django.test import Client
    from tests.core.fixtures import PW, bearer
    me = login_as(['employee'])
    local = me.email.split('@')[0]
    r = Client().post('/api/v1/auth/change-password', {'currentPassword': PW, 'newPassword': f'{local}-is-my-password'},
                      content_type='application/json', **bearer(me.token))
    assert r.status_code == 400 and r.json()['error'] == 'Password must not contain your name or e-mail address'
