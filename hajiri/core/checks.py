"""
System checks for keys, secrets and database roles (`manage.py check`; the warnings also under `check --deploy`).
Existing installs keep starting with their current configuration: only a configuration that would lose data or cannot
work is an error.

- hajiri.E010: the data keys are misconfigured (a version given twice, the same key under two versions, a gap in the
  versions, an active version that is not configured, or a key that is not 32 bytes of base64). Ciphertexts sealed
  with a missing version could not be read, so this stops `migrate` and the start scripts.
- hajiri.E011 (deploy): no secret at all (no DJANGO_SECRET_KEY, no PASSWORD_PEPPER); the web app refuses to start.
- hajiri.W011 (deploy): no dedicated DJANGO_SECRET_KEY; Django signs with the key derived from the pepper.
- hajiri.E012: the pepper ids are inconsistent (PASSWORD_PEPPER_ID above 0 without the earlier peppers in
  PASSWORD_PEPPER_HISTORY, or a malformed history): hashes made with an unlisted pepper could not be verified.
- hajiri.W012 (deploy): no PASSWORD_PEPPER; passwords and PINs are hashed without a pepper.
"""
from django.conf import settings
from django.core.checks import Error, Tags, Warning, register
from django.core.exceptions import ImproperlyConfigured


@register(Tags.security)
def data_keys(app_configs, **kwargs):
    from hajiri.core.crypto import keyring_from_settings
    try:
        keyring_from_settings()
    except ImproperlyConfigured as e:
        return [Error(f'The data keys are misconfigured: {e}.',
                      hint='Fix DATA_ENCRYPTION_KEYS / DATA_ENCRYPTION_KEY_ACTIVE. Never '
                           'remove a version while any ciphertext or backup still uses it.',
                      id='hajiri.E010')]
    return []


@register(Tags.security, deploy=True)
def django_secret_key(app_configs, **kwargs):
    source = getattr(settings, 'SECRET_KEY_SOURCE', 'dedicated')
    if source == 'none':
        return [Error('No secret is configured (DJANGO_SECRET_KEY and PASSWORD_PEPPER are both empty).',
                      hint='Set DJANGO_SECRET_KEY; the web app refuses to start '
                           'without a secret outside DEBUG.', id='hajiri.E011')]
    if source == 'pepper':
        return [Warning('DJANGO_SECRET_KEY is not set: Django signs with the key derived from PASSWORD_PEPPER.',
                        hint='Add DJANGO_SECRET_KEY to .env '
                             'and restart. Keep PASSWORD_PEPPER unchanged: the old key stays in '
                             'SECRET_KEY_FALLBACKS, and the sign-in and kiosk PIN counters restart once.',
                        id='hajiri.W011')]
    return []


@register(Tags.security)
def password_peppers(app_configs, **kwargs):
    from hajiri.core.crypto import current_pepper_id, pepper_history
    try:
        history = pepper_history()
    except ImproperlyConfigured as e:
        return [Error(str(e), id='hajiri.E012')]
    missing = [i for i in range(current_pepper_id()) if i not in history]
    if missing:
        return [Error(f'PASSWORD_PEPPER_ID is {current_pepper_id()} but PASSWORD_PEPPER_HISTORY has no pepper for id(s) '
                      f'{", ".join(map(str, missing))}: password hashes made with them could not be verified.',
                      hint='List every earlier pepper: PASSWORD_PEPPER_HISTORY=0:<the pepper before>,... (0: when the '
                           'install had no pepper).', id='hajiri.E012')]
    return []


@register(Tags.security, deploy=True)
def password_pepper_present(app_configs, **kwargs):
    if not settings.PASSWORD_PEPPER:
        return [Warning('PASSWORD_PEPPER is not set: passwords and kiosk PINs are hashed without a pepper.',
                        hint='Add one without breaking sign-in: PASSWORD_PEPPER=<new random value>, PASSWORD_PEPPER_ID=1, '
                             'PASSWORD_PEPPER_HISTORY=0:.',
                        id='hajiri.W012')]
    return []


@register(Tags.security, deploy=True)
def database_roles(app_configs, **kwargs):
    """Serving as the schema owner lets a compromised process alter, truncate or rewrite any table."""
    roles = getattr(settings, 'DATABASE_SEPARATE_ROLES', {})
    if not roles.get('owner'):
        return [Warning('The application serves as the database owner (no MIGRATE_DATABASE_URL): a compromised web, '
                        'worker or gateway process could change the schema, truncate tables or rewrite the audit log.',
                        hint='Set up the least-privileged roles (hajiri/db/privileges.py) and MIGRATE_DATABASE_URL.', id='hajiri.W013')]
    if not roles.get('gateway'):
        return [Warning('The device gateway connects as the runtime role (no GATEWAY_DATABASE_URL), which can read '
                        'user, salary and personal data.',
                        hint='Give it its own role and set GATEWAY_DATABASE_URL.', id='hajiri.W013')]
    return []


@register(Tags.security, deploy=True)
def audit_anchor(app_configs, **kwargs):
    """Without a copy of the head outside the database, cutting the log short goes unnoticed."""
    if not settings.AUDIT_ANCHOR_FILE and not settings.AUDIT_ANCHOR_EMAILS:
        return [Warning('The audit log head is not anchored outside the database: someone who controls the database '
                        'could cut the log short without the nightly check noticing.',
                        hint='Set AUDIT_ANCHOR_FILE to a file on another machine or a write-once mount, and/or '
                             'AUDIT_ANCHOR_EMAILS=admins (or e-mail addresses).',
                        id='hajiri.W014')]
    return []


@register(Tags.security, deploy=True)
def trusted_signing_keys(app_configs, **kwargs):
    """Unpinned, a key recorded by anyone with database access would make forged punches verify."""
    if not getattr(settings, 'GATEWAY_TRUSTED_SIGNING_KEYS', ''):
        return [Warning('GATEWAY_TRUSTED_SIGNING_KEYS is not set: punch signatures count under any key the gateway '
                        'recorded, including one written by someone with database access.',
                        hint="List the gateway's key id (run_gateway --check prints it). See "
                             '.',
                        id='hajiri.W015')]
    return []

