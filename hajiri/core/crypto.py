"""
Field encryption, key management, password hashing and tokens. Everything written before
the security hardening (version-1 ciphertexts, `scrypt$...` password hashes) keeps its byte format and is still read.

Keys: DATA_ENCRYPTION_KEY is data key version 1 and stays the only key until
an operator adds another in DATA_ENCRYPTION_KEYS. Each ciphertext names its key version in its first byte, so the
keyring decrypts anything any configured version sealed and encrypts with the active one. Every other use of key
material (the PAN index, kiosk badges and tickets, survey respondent keys, the audit MAC, template sealing, approval
signatures) takes its own HKDF subkey through Keyring.subkey(), never the data key itself.
"""
from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import hmac
import os
import re
import secrets
from functools import cache
from pathlib import Path

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

#: Ciphertext version bytes 1..127 name the data key that sealed a field; 0x80 and above mark a biometric template
#: sealed to a public key (hajiri.core.sealing).
MAX_KEY_VERSION = 0x7F

#: The purposes that take an HKDF subkey of a data key. A purpose is never shared, so a key leaked from one use (a kiosk
#: badge secret, an audit MAC) says nothing about another, and a new purpose cannot reuse an old key by accident.
PURPOSES = frozenset({
    'field-encryption',      # data key versions 2 and later (version 1 seals with the key itself, as always)
    'pan-blind-index',       # Employee.pan_bidx, derived scheme (hajiri.core.blind_index)
    'kiosk-badge',           # rotating QR badges
    'kiosk-ticket',          # kiosk identification tickets
    'survey-respondent',     # anonymous survey respondent keys, derived scheme (hajiri.engage.surveys)
    'audit-mac',             # audit_log.row_mac (hajiri.core.audit)
    'template-sealing',      # X25519 key that biometric templates are sealed to (hajiri.core.sealing)
    'approval-signing',      # Ed25519 key that signs payroll and workflow approvals (hajiri.core.signing)
    'document-signing',      # ECDSA P-256 key of the e-signature certificate (hajiri.esign.pdf)
})


def derive_subkey(key: bytes, purpose: str, length: int = 32) -> bytes:
    """HKDF-SHA256 (RFC 5869) of a data key for one purpose."""
    if purpose not in PURPOSES:
        raise ValueError(f'unknown key purpose {purpose!r}')
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=b'hajiri/subkey/v1',
                info=b'hajiri/' + purpose.encode('ascii')).derive(key)


class FieldCipher:
    """
    Field-level encryption with one key. AES-256-GCM with a 32-byte key. Layout:
        version(1) | iv(12) | tag(16) | ciphertext
    The keyring below holds one of these per configured data-key version.
    """

    def __init__(self, key: bytes, key_version: int = 1):
        if len(key) != 32:
            raise ValueError('DATA_ENCRYPTION_KEY must be 32 bytes (base64 of 32 random bytes)')
        self._key = key
        self._aead = AESGCM(key)
        self.key_version = key_version

    @classmethod
    def from_base64(cls, b64: str) -> FieldCipher:
        return cls(base64.b64decode(b64))

    def encrypt(self, plaintext: str, aad: str) -> bytes:
        iv = os.urandom(12)
        sealed = self._aead.encrypt(iv, plaintext.encode('utf-8'), aad.encode('utf-8'))
        # cryptography returns ciphertext | tag; the stored layout puts the tag first.
        return bytes([self.key_version]) + iv + sealed[-16:] + sealed[:-16]

    def decrypt(self, blob: bytes, aad: str) -> str:
        blob = bytes(blob)
        if len(blob) < 29:
            raise ValueError('ciphertext too short')
        iv, tag, ct = blob[1:13], blob[13:29], blob[29:]
        return self._aead.decrypt(iv, ct + tag, aad.encode('utf-8')).decode('utf-8')

    def blind_index(self, value: str) -> str:
        """Deterministic blind index for equality lookups on encrypted fields (e.g. PAN): the legacy scheme, an HMAC
        keyed with the data key itself. hajiri.core.blind_index has the derived scheme that replaces it."""
        return hmac.new(self._key, ('bidx:' + value.strip().upper()).encode('utf-8'), hashlib.sha256).hexdigest()[:32]


class KeyVersionError(ValueError):
    """A ciphertext, index or MAC names a data-key version this install does not have configured."""


class Keyring:
    """
    The configured data keys by version. decrypt() uses the version a ciphertext names in its first byte;
    encrypt() uses the active version (the highest configured unless DATA_ENCRYPTION_KEY_ACTIVE names another, so a new
    key can be given to every process before any of them writes with it). Version 1 seals fields with the key itself,
    as the TypeScript API did; versions 2 and later with their 'field-encryption' HKDF subkey.
    """

    def __init__(self, keys: dict[int, bytes], active: int | None = None):
        if not keys:
            raise ImproperlyConfigured('no data key is configured')
        for v, k in keys.items():
            if not 1 <= v <= MAX_KEY_VERSION:
                raise ImproperlyConfigured(f'data key versions run from 1 to {MAX_KEY_VERSION}, not {v}')
            if len(k) != 32:
                raise ImproperlyConfigured(f'data key version {v} must be 32 bytes (base64 of 32 random bytes)')
        if len({bytes(k) for k in keys.values()}) != len(keys):
            raise ImproperlyConfigured('the same key is configured under two versions; a new version needs a new key')
        missing = sorted(set(range(min(keys), max(keys) + 1)) - set(keys))
        if missing:
            raise ImproperlyConfigured(
                f'data key version(s) {", ".join(map(str, missing))} missing between {min(keys)} and {max(keys)}: '
                'ciphertexts sealed with a missing version cannot be read')
        self.active = max(keys) if active is None else active
        if self.active not in keys:
            raise ImproperlyConfigured(f'DATA_ENCRYPTION_KEY_ACTIVE={self.active} is not a configured data key version')
        self._keys = dict(keys)
        self._ciphers = {v: FieldCipher(k if v == 1 else derive_subkey(k, 'field-encryption'), v) for v, k in keys.items()}
        self._subkeys: dict[tuple[int, str], bytes] = {}

    @property
    def key_version(self) -> int:
        return self.active

    @property
    def versions(self) -> list[int]:
        return sorted(self._keys)

    def _cipher(self, version: int) -> FieldCipher:
        c = self._ciphers.get(version)
        if c is None:
            raise KeyVersionError(f'data key version {version} is not configured (DATA_ENCRYPTION_KEY, DATA_ENCRYPTION_KEYS)')
        return c

    def encrypt(self, plaintext: str, aad: str) -> bytes:
        return self._ciphers[self.active].encrypt(plaintext, aad)

    def decrypt(self, blob: bytes, aad: str) -> str:
        blob = bytes(blob)
        if len(blob) < 29:
            raise ValueError('ciphertext too short')
        return self._cipher(blob[0]).decrypt(blob, aad)

    def version_of(self, blob: bytes) -> int:
        return bytes(blob[:1])[0]

    def blind_index(self, value: str) -> str:
        """The legacy blind index (an HMAC keyed with data key version 1 itself). Kept, unchanged, for the indexes and
        respondent keys already stored; new schemes use subkey()."""
        return self._cipher(1).blind_index(value)

    def subkey(self, purpose: str, version: int | None = None) -> bytes:
        """The HKDF subkey of data key `version` (default: the active one) for `purpose`."""
        v = self.active if version is None else version
        got = self._subkeys.get((v, purpose))
        if got is None:
            if v not in self._keys:
                raise KeyVersionError(f'data key version {v} is not configured (DATA_ENCRYPTION_KEY, DATA_ENCRYPTION_KEYS)')
            got = self._subkeys[(v, purpose)] = derive_subkey(self._keys[v], purpose)
        return got


def _decode_key(b64: str, where: str) -> bytes:
    try:
        key = base64.b64decode(b64.strip(), validate=True)
    except (binascii.Error, ValueError):
        raise ImproperlyConfigured(f'{where} is not valid base64') from None
    if len(key) != 32:
        raise ImproperlyConfigured(f'{where} must be 32 bytes (base64 of 32 random bytes)')
    return key


def parse_keyring(primary: str, extra: str = '', active: str = '') -> Keyring | None:
    """
    DATA_ENCRYPTION_KEY (version 1), DATA_ENCRYPTION_KEYS ('2:<base64>,3:<base64>', comma or space separated) and
    DATA_ENCRYPTION_KEY_ACTIVE (the version to encrypt with; default the highest). None when no key is configured.
    A version given twice, the same key under two versions, a gap in the versions or an active version that is not
    configured raise ImproperlyConfigured (the deploy check hajiri.E010 reports the same).
    """
    keys: dict[int, bytes] = {}
    if (primary or '').strip():
        keys[1] = _decode_key(primary, 'DATA_ENCRYPTION_KEY')
    for item in re.split(r'[\s,]+', (extra or '').strip()):
        if not item:
            continue
        version, sep, b64 = item.partition(':')
        if not sep or not version.isdigit():
            raise ImproperlyConfigured('DATA_ENCRYPTION_KEYS: write each key as <version>:<base64 key>, e.g. 2:...')
        v = int(version)
        if v in keys:
            raise ImproperlyConfigured(f'data key version {v} is configured twice'
                                       + (' (DATA_ENCRYPTION_KEY is version 1)' if v == 1 else ''))
        keys[v] = _decode_key(b64, f'DATA_ENCRYPTION_KEYS version {v}')
    if not keys:
        return None
    raw_active = (active or '').strip()
    if raw_active and not raw_active.isdigit():
        raise ImproperlyConfigured('DATA_ENCRYPTION_KEY_ACTIVE must be a key version number')
    return Keyring(keys, int(raw_active) if raw_active else None)


def keyring_from_settings() -> Keyring | None:
    return parse_keyring(settings.DATA_ENCRYPTION_KEY, getattr(settings, 'DATA_ENCRYPTION_KEYS', ''),
                         getattr(settings, 'DATA_ENCRYPTION_KEY_ACTIVE', ''))


@cache
def field_cipher() -> Keyring:
    ring = keyring_from_settings()
    if ring is None:
        raise RuntimeError('DATA_ENCRYPTION_KEY is not set')
    return ring


# ---------------------------------------------------------------- passwords
# scrypt with a server-side pepper. The stored string names its parameters and the pepper it was made with:
#   scrypt$N$r$p$salt$hash             written before the security hardening: pepper id 0, the install's original pepper
#   scrypt2$<id>$N$r$p$salt$hash       pepper id <id>
# PASSWORD_PEPPER is the current pepper and PASSWORD_PEPPER_ID its id (default 0: the original pepper, so nothing
# changes until an operator introduces a new pepper); PASSWORD_PEPPER_HISTORY lists the peppers of earlier ids
# ('0:<old pepper>', '0:' for none) so their hashes keep verifying. New hashes use the current pepper and
# PASSWORD_SCRYPT_P (default 3: OWASP's N=2^15, r=8, p=3, the same 32 MiB as before and three times the work);
# needs_rehash() makes a sign-in upgrade an older hash once the password has been checked.
SCRYPT_N, SCRYPT_R, KEYLEN = 1 << 15, 8, 64
SCRYPT_P = 3                    # the default of settings.PASSWORD_SCRYPT_P
_MAXMEM = 128 * 1024 * 1024


def scrypt_p() -> int:
    return max(1, int(getattr(settings, 'PASSWORD_SCRYPT_P', SCRYPT_P) or SCRYPT_P))


def current_pepper_id() -> int:
    return int(getattr(settings, 'PASSWORD_PEPPER_ID', 0) or 0)


def pepper_history() -> dict[int, str]:
    """PASSWORD_PEPPER_HISTORY ('0:<pepper>,1:<pepper>', comma separated; '0:' for an id made with no pepper)."""
    out: dict[int, str] = {}
    for item in (getattr(settings, 'PASSWORD_PEPPER_HISTORY', '') or '').split(','):
        item = item.strip()
        if not item:
            continue
        pid, sep, value = item.partition(':')
        if not sep or not pid.strip().isdigit():
            raise ImproperlyConfigured('PASSWORD_PEPPER_HISTORY: write each pepper as <id>:<pepper>, e.g. 0:...')
        if int(pid) in out:
            raise ImproperlyConfigured(f'PASSWORD_PEPPER_HISTORY: pepper id {int(pid)} is listed twice')
        out[int(pid)] = value.strip()
    return out


def pepper_for(pepper_id: int) -> str | None:
    """The pepper hashes with this id were made with, or None when this install does not know it."""
    if pepper_id == current_pepper_id():
        return settings.PASSWORD_PEPPER
    history = pepper_history()
    if pepper_id in history:
        return history[pepper_id]
    # Id 0 with no history entry: the original pepper is still the current one (exactly as before pepper ids).
    return settings.PASSWORD_PEPPER if pepper_id == 0 else None


def _scrypt(secret: str, salt: bytes, n: int, r: int, p: int, dklen: int = KEYLEN) -> bytes:
    return hashlib.scrypt(secret.encode('utf-8'), salt=salt, n=n, r=r, p=p, maxmem=_MAXMEM, dklen=dklen)


def hash_password(password: str, pepper: str | None = None) -> str:
    """A new hash with the current pepper (or `pepper`, for tests and the parity fixtures) and the current cost."""
    salt, p = os.urandom(16), scrypt_p()
    key = _scrypt(password + (settings.PASSWORD_PEPPER if pepper is None else pepper), salt, SCRYPT_N, SCRYPT_R, p)
    return (f'scrypt2${current_pepper_id()}${SCRYPT_N}${SCRYPT_R}${p}${base64.b64encode(salt).decode()}$'
            f'{base64.b64encode(key).decode()}')


def _parse_hash(stored: str) -> tuple[int, int, int, int, str, str] | None:
    """(pepper id, N, r, p, salt, hash) of a stored hash, or None when it is not one."""
    parts = (stored or '').split('$')
    if len(parts) == 6 and parts[0] == 'scrypt':
        parts = ['scrypt2', '0', *parts[1:]]
    if len(parts) != 7 or parts[0] != 'scrypt2' or not all(parts[1:]):
        return None
    try:
        return int(parts[1]), int(parts[2]), int(parts[3]), int(parts[4]), parts[5], parts[6]
    except ValueError:
        return None


def dummy_password_hash() -> str:
    """A well-formed hash with the current cost that no password matches. Checking against it when there is no account
    (or no kiosk PIN) takes as long as a real check, so the time of an answer does not tell whether one exists."""
    return (f'scrypt2${current_pepper_id()}${SCRYPT_N}${SCRYPT_R}${scrypt_p()}$AAAAAAAAAAAAAAAAAAAAAA==$'
            'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=')


# Kept for callers of the original name; dummy_password_hash() follows PASSWORD_SCRYPT_P.
DUMMY_PASSWORD_HASH = ('scrypt$32768$8$1$AAAAAAAAAAAAAAAAAAAAAA==$'
                       'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=')


def verify_password(password: str, stored: str, pepper: str | None = None) -> bool:
    parsed = _parse_hash(stored)
    if parsed is None:
        return False
    pid, n, r, p, salt_b64, hash_b64 = parsed
    expected = base64.b64decode(hash_b64)
    pep = pepper if pepper is not None else pepper_for(pid)
    actual = _scrypt(password + (pep or ''), base64.b64decode(salt_b64), n, r, p, len(expected))
    target = scrypt_p()
    if (n, r) == (SCRYPT_N, SCRYPT_R) and p < target:
        # An older, cheaper hash: spend the difference, so its account answers as slowly as any other.
        _scrypt('timing', b'hajiri-timing-pad', n, r, target - p, 16)
    return pep is not None and hmac.compare_digest(actual, expected)


def needs_rehash(stored: str) -> bool:
    """Whether a hash that just verified should be rewritten: an older format, another pepper or a lower cost."""
    parsed = _parse_hash(stored)
    if parsed is None:
        return False
    pid, n, r, p = parsed[:4]
    return not stored.startswith('scrypt2$') or pid != current_pepper_id() or (n, r, p) != (SCRYPT_N, SCRYPT_R, scrypt_p())


# ---------------------------------------------------------------- recovery codes
# Hashed with scrypt and the pepper, deterministically per (user, code) so a code is found by its hash:
# rc2$<pepper id>$<base64>. The original hash, sha256_hex('recovery:<user>:<code>'), was computable from public values;
# codes stored that way keep working until they are used or replaced.
_RECOVERY_N = 1 << 14


def recovery_hash(user_id: str, normalised_code: str, pepper_id: int | None = None) -> str:
    pid = current_pepper_id() if pepper_id is None else pepper_id
    key = _scrypt(normalised_code + (pepper_for(pid) or ''), f'hajiri-recovery:{user_id}'.encode('utf-8'),
                  _RECOVERY_N, 8, 1, 32)
    return f'rc2${pid}${base64.b64encode(key).decode()}'


def recovery_hash_candidates(user_id: str, normalised_code: str) -> list[str]:
    """The hashes a stored code can have: the current pepper's, those of the peppers in the history, and the legacy one."""
    ids = [current_pepper_id(), *sorted(set(pepper_history()) - {current_pepper_id()})]
    return [*(recovery_hash(user_id, normalised_code, pid) for pid in ids),
            sha256_hex(f'recovery:{user_id}:{normalised_code}')]


_COMMON = {'password1234', 'hajiri123456', '123456789012', 'qwertyuiop12'}
# Django ships the 20,000 most common passwords of large breaches (django/contrib/auth/common-passwords.txt.gz).
_BUILT_IN_BLOCKLIST = Path(__import__('django.contrib.auth', fromlist=['auth']).__file__).parent / 'common-passwords.txt.gz'
# Keyboard and number runs, read forwards or backwards and repeated: '123456789012', 'qwertyuiopas', 'zyxwvutsrqpo'.
_RUNS = ('abcdefghijklmnopqrstuvwxyz', '0123456789', 'qwertyuiopasdfghjklzxcvbnm', '1qaz2wsx3edc4rfv5tgb6yhn7ujm8ik9ol0p',
         '1q2w3e4r5t6y7u8i9o0p', 'qazwsxedcrfvtgbyhnujmikolp')
_EDGES = re.compile(r'^[\W\d_]+|[\W\d_]+$')


def _read_list(path: str | Path) -> set[str]:
    opener = gzip.open if str(path).endswith('.gz') else open
    with opener(path, 'rt', encoding='utf-8', errors='replace') as f:
        return {w for w in (line.strip().lower() for line in f) if w and not w.startswith('#')}


@cache
def _blocklist() -> frozenset[str]:
    """Common passwords: Django's list, ours, and PASSWORD_BLOCKLIST_FILE (one per line, plain or .gz) if set."""
    words = set(_COMMON) | _read_list(_BUILT_IN_BLOCKLIST)
    extra = getattr(settings, 'PASSWORD_BLOCKLIST_FILE', '')
    if extra:
        words |= _read_list(extra)
    return frozenset(words)


def _is_run(s: str) -> bool:
    return len(s) >= 4 and any(s in seq * (len(s) // len(seq) + 2) or s[::-1] in seq * (len(s) // len(seq) + 2)
                               for seq in _RUNS)


def _is_periodic(s: str) -> bool:
    """One short chunk repeated: 'abcabcabcabc', 'passpasspass', '121212121212'."""
    return any(s == (s[:k] * (len(s) // k + 1))[:len(s)] for k in range(1, len(s) // 2 + 1))


def _context_words(context) -> set[str]:
    """The parts of a name or e-mail address (before the @) of three letters or more."""
    words = set()
    for item in context or ():
        for part in re.split(r'[^\w]+|_', (item or '').lower().split('@')[0]):
            if len(part) >= 3:
                words.add(part)
    return words


def _uses_context(low: str, base: str, context) -> bool:
    """The password is a name part with digits or symbols around it ('Sita@2025!!!'), or holds a longer one (five
    letters or more, so 'anil' does not refuse 'vanilla')."""
    return any(base == w or (len(w) >= 5 and w in low) for w in _context_words(context))


def password_policy_error(pw: str, *, context=()) -> str | None:
    """
    NIST SP 800-63B-4: length over composition, at least 12 characters, and no password that is known or
    easy to guess: a common password from breach lists, or one with a common word and only digits or
    symbols around it ('Password2024!'), a keyboard or number run, one short chunk repeated, or the person's own name or
    e-mail address (`context`).
    """
    if len(pw) < 12:
        return 'Password must be at least 12 characters'
    if len(pw) > 128:
        return 'Password must be at most 128 characters'
    low = pw.lower()
    if len(set(low)) < 4 or _is_periodic(low):
        return 'Password is too repetitive'
    base = _EDGES.sub('', low)
    blocklist = _blocklist()
    if low in blocklist or low.strip() in blocklist or (base and base in blocklist):
        return 'Password is too common'
    if _is_run(low) or (base and _is_run(base)) or _is_run(re.sub(r'[\W_]+', '', low)):
        return 'Password is too easy to guess (a run such as 1234 or qwerty)'
    if _uses_context(low, base, context):
        return 'Password must not contain your name or e-mail address'
    return None


def random_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def sha256_hex(s: str) -> str:
    """Keyed hash used for session and token lookups (the key is a fixed label, as in the TS API)."""
    return hmac.new(b'hajiri-session', s.encode('utf-8'), hashlib.sha256).hexdigest()
