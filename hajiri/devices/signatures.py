"""
Gateway signatures on punches.

The gateway signs every punch it stores (Ed25519 over hajiri.gateway.punch.canonical_event). Since the security
hardening, each punch
also names the key that signed it (punch_event.signing_key_id) and the public key is recorded once, append-only, in
punch_signing_key. punch_signature_statuses() checks a batch:

  valid        the signature verifies under a trusted key
  invalid      it does not: the punch changed after the gateway signed it, or the gateway never signed it
  untrusted    it verifies, but under a key GATEWAY_TRUSTED_SIGNING_KEYS does not list
  unknown_key  its key id is not recorded, so it cannot be checked
  legacy       signed before key ids were stored: the public key was never recorded, so it cannot be checked
  unsigned     no gateway signature: a kiosk, mobile, field, manual or automatic punch, which the web app records
               (and audits) itself

A punch moved to another employee (devices.services.map_pin) keeps the signature of the original record; it covers
the device's facts, which a move does not change, and the original's idempotency key.
"""
from __future__ import annotations

import base64

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from django.conf import settings
from django.db import connection

from engines.attendance import canonical_json
from hajiri.gateway.jsutil import iso_ms, ms_from_dt

STATUSES = ('valid', 'invalid', 'untrusted', 'unknown_key', 'legacy', 'unsigned')
FIELDS = ('id', 'vendor', 'device_sn', 'device_user_pin', 'device_local_time', 'punched_at', 'direction', 'verify_mode',
          'idempotency_key', 'gateway_signature', 'signing_key_id', 'supersedes_id')


def trusted_signing_keys() -> frozenset[str] | None:
    """The key ids GATEWAY_TRUSTED_SIGNING_KEYS lists, or None when it is not set (then every recorded key counts)."""
    raw = getattr(settings, 'GATEWAY_TRUSTED_SIGNING_KEYS', '') or ''
    ids = frozenset(k.strip() for k in raw.split(',') if k.strip())
    return ids or None


def canonical_for(p: dict, idempotency_key: str) -> str:
    return canonical_json({
        'vendor': p['vendor'], 'deviceSn': p['device_sn'], 'deviceUserPin': p['device_user_pin'],
        'deviceLocalTime': p['device_local_time'], 'punchedAt': iso_ms(ms_from_dt(p['punched_at'])),
        'direction': p['direction'], 'verifyMode': p['verify_mode'], 'idempotencyKey': idempotency_key,
    })


def _original_keys(ids: list) -> dict[str, str]:
    """For punches that supersede another: the idempotency key of the original record their signature covers."""
    if not ids:
        return {}
    with connection.cursor() as cur:
        cur.execute('''
            WITH RECURSIVE up(start_id, id, supersedes_id, idempotency_key, depth) AS (
              SELECT id, id, supersedes_id, idempotency_key, 0 FROM punch_event WHERE id = ANY(%s::uuid[])
              UNION ALL
              SELECT up.start_id, p.id, p.supersedes_id, p.idempotency_key, up.depth + 1
                FROM up JOIN punch_event p ON p.id = up.supersedes_id WHERE up.depth < 32)
            SELECT DISTINCT ON (start_id) start_id, idempotency_key FROM up ORDER BY start_id, depth DESC''',
                    [[str(i) for i in ids]])
        return {str(a): b for a, b in cur.fetchall()}


def punch_signature_statuses(punches: list[dict]) -> dict[str, str]:
    """{punch id: status} for punch rows carrying FIELDS."""
    from hajiri.db.models import PunchSigningKey
    key_ids = {p['signing_key_id'] for p in punches if p.get('signing_key_id')}
    keys = dict(PunchSigningKey.objects.filter(key_id__in=key_ids).values_list('key_id', 'public_key')) if key_ids else {}
    originals = _original_keys([p['id'] for p in punches if p.get('supersedes_id') and p.get('gateway_signature')])
    trusted = trusted_signing_keys()
    out = {}
    for p in punches:
        pid = str(p['id'])
        if not p.get('gateway_signature'):
            out[pid] = 'unsigned'
        elif not p.get('signing_key_id'):
            out[pid] = 'legacy'
        elif p['signing_key_id'] not in keys:
            out[pid] = 'unknown_key'
        else:
            message = canonical_for(p, originals.get(pid, p['idempotency_key'])).encode('utf-8')
            try:
                Ed25519PublicKey.from_public_bytes(base64.b64decode(keys[p['signing_key_id']])).verify(
                    base64.b64decode(p['gateway_signature']), message)
            except (InvalidSignature, ValueError):
                out[pid] = 'invalid'
            else:
                out[pid] = 'valid' if trusted is None or p['signing_key_id'] in trusted else 'untrusted'
    return out


def punch_signature_status(p: dict) -> str:
    return punch_signature_statuses([p])[str(p['id'])]
