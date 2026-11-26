"""
Biometric templates sealed to a public key.

The gateway receives templates from the terminals and stores them encrypted. Before the security hardening it held the
data key to do
that, so it could also decrypt every template it had stored. Now it needs only a public key: each template is sealed
with an ephemeral X25519 key agreement and AES-256-GCM, and only the holder of the private key (derived from the data
key, HKDF purpose 'template-sealing', so it lives where the data key lives and never on the gateway) can open it.

    byte 0          0x80 + v: sealed to the template key of data key version v (versions 1..127 mean FieldCipher)
    bytes 1..32     the sender's ephemeral X25519 public key
    bytes 33..44    AES-GCM nonce
    bytes 45..60    AES-GCM tag
    rest            ciphertext of the template's base64 text (the plaintext FieldCipher templates have always had)

The AES key is HKDF-SHA256 of the shared secret, salted with both public keys. The associated data is the template's
AAD (hajiri.gateway.punch.template_aad) with the version byte, so a template cannot be moved to another employee or
modality, or relabelled.

Configuration: the gateway takes TEMPLATE_SEALING_PUBLIC_KEY ('<version>:<base64>', printed by
`manage.py template_sealing_key`). A gateway still configured with DATA_ENCRYPTION_KEY and no public key goes on
encrypting with it as before (dual read below); `manage.py reencrypt_data` reseals those templates.
"""
from __future__ import annotations

import base64
import os
import re

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from hajiri.core.crypto import MAX_KEY_VERSION, Keyring

SEALED = 0x80
INFO = b'hajiri/template-seal/v1'
PUBLIC_KEY_RE = re.compile(r'^\s*([0-9]{1,3})\s*:\s*([A-Za-z0-9+/]{43}=)\s*$')


def _raw(pub: X25519PublicKey) -> bytes:
    return pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def private_key(ring: Keyring, version: int) -> X25519PrivateKey:
    return X25519PrivateKey.from_private_bytes(ring.subkey('template-sealing', version))


def public_key_setting(ring: Keyring, version: int | None = None) -> str:
    """The TEMPLATE_SEALING_PUBLIC_KEY value for data key `version` (default: the active one)."""
    v = ring.active if version is None else version
    return f'{v}:' + base64.b64encode(_raw(private_key(ring, v).public_key())).decode('ascii')


class TemplateSealer:
    """What the gateway holds: a public key and the data key version it belongs to. It can seal, never open."""

    def __init__(self, version: int, public_key: bytes):
        if not 1 <= version <= MAX_KEY_VERSION:
            raise ValueError(f'template sealing key versions run from 1 to {MAX_KEY_VERSION}')
        self.version = version
        self.key_version = SEALED + version          # what biometric_template.key_version records
        self._pub = X25519PublicKey.from_public_bytes(public_key)
        self._raw = public_key

    @classmethod
    def from_setting(cls, value: str) -> TemplateSealer:
        m = PUBLIC_KEY_RE.match(value or '')
        if not m:
            raise ValueError("TEMPLATE_SEALING_PUBLIC_KEY must be '<version>:<base64 of 32 bytes>' "
                             '(manage.py template_sealing_key prints it)')
        return cls(int(m.group(1)), base64.b64decode(m.group(2)))

    def encrypt(self, template_b64: str, aad: str) -> bytes:
        """Seal (the name matches TemplateCipher's, so the gateway uses either)."""
        eph = X25519PrivateKey.generate()
        eph_pub = _raw(eph.public_key())
        key = _aes_key(eph.exchange(self._pub), eph_pub, self._raw)
        nonce = os.urandom(12)
        head = bytes([self.key_version])
        sealed = AESGCM(key).encrypt(nonce, template_b64.encode('utf-8'), head + aad.encode('utf-8'))
        return head + eph_pub + nonce + sealed[-16:] + sealed[:-16]


def _aes_key(shared: bytes, eph_pub: bytes, recipient_pub: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=eph_pub + recipient_pub, info=INFO).derive(shared)


def is_sealed(blob: bytes) -> bool:
    return bool(blob) and bytes(blob[:1])[0] >= SEALED


def open_template(blob: bytes, aad: str, ring: Keyring) -> str:
    """The template's base64 text, from a sealed template or (dual read) one the gateway encrypted with the data key."""
    blob = bytes(blob)
    if not is_sealed(blob):
        return ring.decrypt(blob, aad)
    if len(blob) < 1 + 32 + 12 + 16:
        raise ValueError('sealed template too short')
    version = blob[0] - SEALED
    priv = private_key(ring, version)        # KeyVersionError when that data key version is not configured
    eph_pub, nonce, tag, ct = blob[1:33], blob[33:45], blob[45:61], blob[61:]
    key = _aes_key(priv.exchange(X25519PublicKey.from_public_bytes(eph_pub)), eph_pub, _raw(priv.public_key()))
    return AESGCM(key).decrypt(nonce, ct + tag, blob[:1] + aad.encode('utf-8')).decode('utf-8')


def reseal_template(blob: bytes, aad: str, ring: Keyring) -> bytes | None:
    """The template sealed to the active version's key, or None when it already is (manage.py reencrypt_data)."""
    blob = bytes(blob)
    if blob[:1] == bytes([SEALED + ring.active]):
        return None
    plain = open_template(blob, aad, ring)
    sealer = TemplateSealer(ring.active, base64.b64decode(public_key_setting(ring).split(':', 1)[1]))
    new = sealer.encrypt(plain, aad)
    if open_template(new, aad, ring) != plain:
        raise ValueError('the resealed template did not open to the same value')
    return new


def template_needs_reseal_sql(column: str, ring: Keyring) -> tuple[str, list]:
    """WHERE clause for the templates reencrypt_data should reseal: everything not sealed to the active version."""
    return f'get_byte({column}, 0) <> %s', [SEALED + ring.active]
