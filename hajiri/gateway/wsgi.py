"""WSGI application for the gateway process: config.gateway_urls with no middleware.

Terminals are not browsers: no CSRF, sessions, security headers or HTML error pages, and they address the gateway by
IP, so any Host is accepted by default (the gateway is the only service on the biometric VLAN).
GATEWAY_ALLOWED_HOSTS (comma-separated, e.g. 192.168.10.5) narrows that to the addresses the terminals are set up
with."""
from __future__ import annotations

import os

from django.conf import settings

GATEWAY_URLCONF = 'config.gateway_urls'
GATEWAY_MIDDLEWARE: list[str] = []


def apply_gateway_settings() -> None:
    settings.ROOT_URLCONF = GATEWAY_URLCONF
    settings.MIDDLEWARE = GATEWAY_MIDDLEWARE
    settings.ALLOWED_HOSTS = [h.strip() for h in os.environ.get('GATEWAY_ALLOWED_HOSTS', '*').split(',') if h.strip()] or ['*']
    settings.DEBUG = False
    # Bodies are read and capped by the views themselves (2 MB / 10 MB, as the TS body parsers).
    settings.DATA_UPLOAD_MAX_MEMORY_SIZE = None


def application():
    """Build the WSGI handler. Call after django.setup()."""
    from django.core.handlers.wsgi import WSGIHandler
    apply_gateway_settings()
    return WSGIHandler()
