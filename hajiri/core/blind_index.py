"""
The PAN blind index: an HMAC of the normalised PAN, stored in employee.pan_bidx for duplicate checks and
search. Two schemes live side by side:

- legacy: 32 hex characters, an HMAC keyed with data key version 1 itself (everything written before the security
hardening);
- derived: 'k<version>:' and 32 hex characters, an HMAC with the 'pan-blind-index' HKDF subkey of that key version.

New rows use the legacy scheme until an operator sets PAN_INDEX_SCHEME=derived;
`manage.py rekey_pan_index` then moves the existing rows. Every lookup asks for all the indexes a PAN can have under
the configured keys, so a duplicate is found whichever scheme each row is in, before, during and after the migration.
"""
from __future__ import annotations

import hashlib
import hmac

from django.conf import settings

from hajiri.core.crypto import Keyring, field_cipher

PURPOSE = 'pan-blind-index'


def _normalise(value: str) -> str:
    return value.strip().upper()


def derived_index(ring: Keyring, value: str, version: int | None = None) -> str:
    v = ring.active if version is None else version
    mac = hmac.new(ring.subkey(PURPOSE, v), ('bidx:' + _normalise(value)).encode('utf-8'), hashlib.sha256)
    return f'k{v}:{mac.hexdigest()[:32]}'


def derived_scheme() -> bool:
    return getattr(settings, 'PAN_INDEX_SCHEME', 'legacy') == 'derived'


def pan_index(value: str) -> str:
    """The index to store for a PAN written now."""
    ring = field_cipher()
    return derived_index(ring, value) if derived_scheme() else ring.blind_index(value)


def pan_index_candidates(value: str) -> list[str]:
    """Every index a row holding this PAN can carry: legacy (while version 1 is configured) and derived under each
    configured key version. Use with pan_bidx__in."""
    ring = field_cipher()
    out = [derived_index(ring, value, v) for v in ring.versions]
    if 1 in ring.versions:
        out.append(ring.blind_index(value))
    return out


def is_current(index: str | None, ring: Keyring) -> bool:
    """Whether a stored index is already in the derived scheme under the active key (rekey_pan_index skips it)."""
    return bool(index) and index.startswith(f'k{ring.active}:')
