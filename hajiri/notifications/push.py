"""
Web Push: notifications on a person's phone or computer even when Hajiri is closed.

The server's VAPID key pair is made once and kept in push_key (private key encrypted). A browser that allows
notifications registers a subscription for the signed-in account. Every in-app notification of someone with a device
is also sent as push: right after the change is saved (so it arrives at once, without the worker), and the worker's
outbox retries anything that failed. A device the push service says is gone (404/410) is forgotten.
"""
from __future__ import annotations

import base64
import json
import logging
import threading

from django.conf import settings
from django.db import transaction
from django.db.models.functions import Now

from hajiri.core.crypto import field_cipher
from hajiri.db.models import NotificationOutbox, PushKey, PushSubscription

log = logging.getLogger('hajiri.push')
AAD = 'push_key:1'


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode()


def keys() -> tuple[str, str]:
    """(public key for browsers, private key PEM), made on first use."""
    row = PushKey.objects.filter(pk=1).values('public_key', 'private_key_enc').first()
    if row:
        return row['public_key'], field_cipher().decrypt(bytes(row['private_key_enc']), AAD)
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    pub = _b64url(key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
    PushKey.objects.bulk_create([PushKey(id=1, public_key=pub, private_key_enc=field_cipher().encrypt(pem, AAD))],
                                ignore_conflicts=True)
    return keys()


def subscribe(user_id: str, endpoint: str, p256dh: str, auth: str, user_agent: str | None) -> dict:
    PushSubscription.objects.update_or_create(endpoint=endpoint, defaults={
        'user_id': user_id, 'p256dh': p256dh, 'auth': auth, 'user_agent': (user_agent or '')[:300]})
    return {'ok': True, 'devices': PushSubscription.objects.filter(user_id=user_id).count()}


def unsubscribe(user_id: str, endpoint: str | None) -> dict:
    qs = PushSubscription.objects.filter(user_id=user_id)
    (qs.filter(endpoint=endpoint) if endpoint else qs).delete()
    return {'ok': True, 'devices': PushSubscription.objects.filter(user_id=user_id).count()}


def has_device(user_id: str | None) -> bool:
    return bool(user_id) and PushSubscription.objects.filter(user_id=user_id).exists()


def _subject() -> str:
    url = getattr(settings, 'PUBLIC_URL', '') or ''
    return url if url.startswith('https://') else 'mailto:notifications@hajiri.invalid'


def send_to_user(user_id: str, title: str, body: str, link: str | None, tag: str | None = None) -> int:
    """Send to every device of the account; returns how many accepted it. Raises when none could be reached."""
    from pywebpush import WebPushException, webpush
    from py_vapid import Vapid
    _, pem = keys()
    vapid = Vapid.from_pem(pem.encode())
    data = json.dumps({'title': title, 'body': body, 'link': link or '/me/notifications', 'tag': tag})
    ok, errors = 0, []
    for s in PushSubscription.objects.filter(user_id=user_id).values('id', 'endpoint', 'p256dh', 'auth'):
        try:
            webpush({'endpoint': s['endpoint'], 'keys': {'p256dh': s['p256dh'], 'auth': s['auth']}}, data,
                    vapid_private_key=vapid, vapid_claims={'sub': _subject()}, ttl=86400)
            PushSubscription.objects.filter(pk=s['id']).update(last_used_at=Now())
            ok += 1
        except WebPushException as e:
            status = getattr(e.response, 'status_code', None)
            if status in (404, 410):
                PushSubscription.objects.filter(pk=s['id']).delete()
            else:
                errors.append(str(e)[:200])
    if not ok and errors:
        raise RuntimeError('; '.join(errors))
    return ok


class WebPushSender:
    """The outbox sender for the push channel (hajiri.notifications.service.deliver_queued).

    Tenancy: like the outbox worker, this runs outside any request and reads by primary key of a row that was already
    written for one company (the user's roles, then marking that row sent), so it is allowlisted in
    tests/core/tenancy_unscoped_reads.json.
    """
    channel = 'push'

    def send(self, row) -> None:
        from .links import link_for
        from hajiri.db.models import AppUser
        if not row.user_id:
            return
        roles = AppUser.objects.filter(pk=row.user_id).values_list('roles', flat=True).first() or []
        send_to_user(row.user_id, row.title, row.body, link_for(row.template, row.payload, roles), row.template)


def send_soon(row_ids: list[str]) -> None:
    """After the transaction commits, send these push rows in the background and mark them sent (the worker retries
    whatever is still queued)."""
    if not row_ids or getattr(settings, 'PUSH_INLINE', True) is False:
        return

    def run():
        from django.db import close_old_connections
        from .service import Status, due_rows_by_id
        try:
            for row in due_rows_by_id(row_ids):
                try:
                    WebPushSender().send(row)
                    NotificationOutbox.objects.filter(pk=row.id).update(status=Status.SENT, sent_at=Now(), attempts=1)
                except Exception as e:  # noqa: BLE001 - left queued for the worker
                    NotificationOutbox.objects.filter(pk=row.id).update(last_error=str(e)[:500])
        finally:
            close_old_connections()

    transaction.on_commit(lambda: threading.Thread(target=run, daemon=True).start())
