"""What a serving process checks before it takes its first request."""
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def require_secrets() -> None:
    """Outside DEBUG, refuse to serve with no secret at all: Django's key would be a public development value. A missing
    DJANGO_SECRET_KEY alone is not refused (the key derived from PASSWORD_PEPPER is used; check --deploy reports it)."""
    if not settings.DEBUG and getattr(settings, 'SECRET_KEY_SOURCE', 'dedicated') == 'none':
        raise ImproperlyConfigured(
            'No secret is configured: set DJANGO_SECRET_KEY in .env or the '
            'environment, next to PASSWORD_PEPPER and DATA_ENCRYPTION_KEY. Refusing to start with a development key.')
