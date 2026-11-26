"""
Email through Django's email framework. SMTP_URL (the TS setting) configures it:

    SMTP_URL=smtp://user:pass@mail.example.com:587?from=hr@example.com    # STARTTLS when the server offers it
    SMTP_URL=smtps://user:pass@mail.example.com:465                       # implicit TLS

config/settings.py turns it into EMAIL_BACKEND / EMAIL_HOST / ... with `email_settings(url)`; without SMTP_URL nothing
is sent: RedactedConsoleBackend writes one line per message with the recipients masked and no subject or body (a
password-reset link or a payslip must not land in the logs). With DEBUG on it prints whole messages, as Django's
console backend does, for development. Notification delivery sends with
`EmailSender` (the notifications Sender protocol: `.channel`, `.send(row)`), which uses `django.core.mail`, so tests
read `django.core.mail.outbox` with the locmem backend.

A message that carries a secret (a password reset link) never goes through the notification outbox, which stores the
body: `send_in_background` builds it in memory and sends it from a background thread, and only when
`outgoing_mail_configured()` (without SMTP_URL nothing would arrive, and with DEBUG on the console backend would write
the link to the log).
"""
from __future__ import annotations

import logging
import smtplib
import ssl
import threading
from urllib.parse import parse_qs, unquote, urlparse

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.core.mail.backends.console import EmailBackend as ConsoleBackend
from django.core.mail.backends.smtp import EmailBackend as SmtpBackend

log = logging.getLogger('hajiri.mail')


def mask_recipient(addr: str | None) -> str:
    """A recipient as logs may show it: 'sita.sharma@example.com' is 's***@e***.com', '+9779812345678' is '***5678'."""
    if not addr:
        return '-'
    addr = str(addr).strip()
    if '@' in addr:
        local, _, domain = addr.rpartition('@')
        host, dot, tld = domain.rpartition('.')
        return f"{local[:1]}***@{(host or tld)[:1]}***{dot}{tld if host else ''}"
    return f'***{addr[-4:]}' if len(addr) > 4 else '***'


class RedactedConsoleBackend(ConsoleBackend):
    """The backend without SMTP_URL: nothing is sent, and the log line names masked recipients only."""

    def write_message(self, message):
        if settings.DEBUG:
            return super().write_message(message)
        log.info('e-mail not sent (no SMTP_URL configured) to=%s',
                 ', '.join(mask_recipient(a) for a in message.recipients()) or '-')
        return None


def email_settings(url: str) -> dict:
    """Django EMAIL_* settings for an SMTP_URL (empty URL: the console backend)."""
    if not url:
        return {'EMAIL_BACKEND': 'hajiri.core.mail.RedactedConsoleBackend',
                'DEFAULT_FROM_EMAIL': 'hajiri@localhost'}
    u = urlparse(url)
    if u.scheme not in ('smtp', 'smtps'):
        raise ValueError('SMTP_URL must start with smtp:// or smtps://')
    implicit_tls = u.scheme == 'smtps'
    user, password = unquote(u.username or ''), unquote(u.password or '')
    sender = (parse_qs(u.query).get('from') or [''])[0] or user or 'hajiri@localhost'
    return {
        'EMAIL_BACKEND': 'hajiri.core.mail.OpportunisticTlsBackend',
        'EMAIL_HOST': u.hostname or 'localhost',
        'EMAIL_PORT': u.port or (465 if implicit_tls else 587),
        'EMAIL_HOST_USER': user,
        'EMAIL_HOST_PASSWORD': password,
        'EMAIL_USE_SSL': implicit_tls,
        'EMAIL_USE_TLS': False,
        'EMAIL_TIMEOUT': 20,
        'DEFAULT_FROM_EMAIL': sender,
    }


class _StartTlsWhenOffered(smtplib.SMTP):
    """A plain SMTP connection that upgrades itself with STARTTLS when the server offers it, before any login."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.ehlo()
        if self.has_extn('starttls'):
            self.starttls(context=ssl.create_default_context())
            self.ehlo()


class OpportunisticTlsBackend(SmtpBackend):
    """Django's SMTP backend, upgrading a plain connection with STARTTLS when the server offers it (what the TS
    sender and nodemailer do), instead of EMAIL_USE_TLS's all-or-nothing."""

    @property
    def connection_class(self):
        return smtplib.SMTP_SSL if self.use_ssl else _StartTlsWhenOffered


class EmailSender:
    """Notification sender for the email channel (OutboxRow: id, title, body, recipient_email)."""
    channel = 'email'

    def __init__(self, connection=None):
        self._connection = connection

    def send(self, row) -> None:
        if not row.recipient_email:
            raise RuntimeError('no recipient for email')
        EmailMessage(subject=row.title, body=row.body, to=[row.recipient_email],
                     connection=self._connection or get_connection(fail_silently=False)).send()


# ---------------------------------------------------------------- messages that carry a secret

# Special-use domains (RFC 2606, RFC 6761) that never receive mail: demo and placeholder addresses.
_NEVER_DELIVERED = ('.test', '.example', '.invalid', '.localhost', '@example.com', '@example.net', '@example.org')


def outgoing_mail_configured() -> bool:
    """E-mail really leaves this server (SMTP_URL is set). Without it nothing is delivered, and with DEBUG on the
    console backend writes whole messages to the log, so nothing secret may be sent."""
    return bool(getattr(settings, 'SMTP_URL', ''))


def deliverable(address: str | None) -> bool:
    """Could mail to this address arrive? False for empty addresses and special-use domains."""
    a = (address or '').strip().lower()
    return '@' in a and not a.endswith(_NEVER_DELIVERED)


_sending: set[threading.Thread] = set()
_sending_lock = threading.Lock()


def send_in_background(subject: str, body: str, to: str) -> None:
    """
    Send one message from a daemon thread, so the request that asked for it answers at once and takes the same time
    whatever happens (a password reset: an SMTP round trip must not show that the account exists). The message lives
    only in memory; a failure is logged without the address or the body. A message still being sent when the process
    stops is lost, and the person asks again.
    """
    message = EmailMessage(subject=subject, body=body, to=[to])

    def run():
        try:
            message.send(fail_silently=False)
        except Exception as e:  # noqa: BLE001 - any SMTP or network failure; nothing to retry with
            log.warning('an e-mail with a secret link could not be sent (%s)', type(e).__name__)
        finally:
            with _sending_lock:
                _sending.discard(thread)

    thread = threading.Thread(target=run, name='hajiri-mail', daemon=True)
    with _sending_lock:
        _sending.add(thread)
    thread.start()


def wait_for_background_mail(timeout: float = 10) -> None:
    """Wait for the messages still being sent (tests, a clean shutdown)."""
    with _sending_lock:
        pending = list(_sending)
    for thread in pending:
        thread.join(timeout)
