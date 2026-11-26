"""
Request middleware for the JSON API and the React app it serves:

- SecurityHeadersMiddleware: the Content-Security-Policy the TS API sent for the web
  app and the API's own HTML (payslips, letters, salary sheets), plus nosniff and the referrer and opener policies.
- StaticFilesMiddleware: WhiteNoise. /static/ (collectstatic) and the React build at the site root (WHITENOISE_ROOT:
  /assets/* content-hashed and cached for a year; index.html, sw.js and the manifest never cached).
- ApiCorsMiddleware: CORS for /api/ (CORS_ORIGINS), answered before anything else so a preflight never reaches a view.
- AuthMiddleware: loads the signed-in user from the `hajiri_session` cookie or a Bearer token (the TS sessions).
- TrustedProxyMiddleware: first in the chain. X-Forwarded-Proto and X-Forwarded-For count only from TRUSTED_PROXIES
  (hajiri.core.net); from any other peer the scheme header is dropped before SecurityMiddleware reads it.
- SameOriginMiddleware: a state-changing request carried by the session cookie must show it comes from this site or a
  trusted origin: an `Origin` header naming one, or (without Origin) `Sec-Fetch-Site: same-origin`. `Origin: null`, a
  foreign Referer, or neither header is refused. Bearer requests and signed-out requests pass; sign-in has
  its own check (hajiri.integrations.auth_api). This replaces Django's CSRF token check: the React app sends the
  cookie with fetch() and no token.
- HttpErrorMiddleware: HttpError (and the database errors the TS error handler mapped) from a non-DRF view as the TS
  JSON error body. DRF views use hajiri.core.api.exception_handler, which gives the same shape.
"""
from __future__ import annotations

import logging

from django.conf import settings
from django.db import DatabaseError
from django.http import HttpResponse, JsonResponse

from hajiri.core.auth import SESSION_COOKIE, resolve_session
from hajiri.core.errors import HttpError, ValidationError, error_body, from_db_error
from hajiri.core.net import is_trusted_proxy
from hajiri.core.security import PERMISSIONS_POLICY

log = logging.getLogger(__name__)

CSRF_REFUSED = 'cross-site request refused'

# Helmet({contentSecurityPolicy: {directives}}) plus the helmet default it kept
# (script-src-attr 'none'). helmet's upgrade-insecure-requests is only sent on HTTPS installs: most installs run on
# a LAN over plain HTTP, where it would send the browser to an https:// address nothing answers.
_CSP = [
    "default-src 'self'",
    "base-uri 'self'",
    "connect-src 'self'",
    "font-src 'self' data:",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "img-src 'self' data: blob:",
    "object-src 'none'",
    "script-src 'self'",
    "script-src-attr 'none'",
    "style-src 'self' 'unsafe-inline'",
]
CSP = '; '.join(_CSP)


def content_security_policy() -> str:
    https = getattr(settings, 'SECURE_SSL_REDIRECT', False) or getattr(settings, 'SESSION_COOKIE_SECURE', False)
    return CSP + ('; upgrade-insecure-requests' if https else '')


_warned_peers: set[str] = set()


def _warn_forwarded(peer: str, trusted: bool) -> None:
    """Log once per peer that its X-Forwarded-For is ignored: behind a proxy that is not in TRUSTED_PROXIES every client
    looks like the proxy, so one client's failed sign-ins slow everyone down."""
    if peer in _warned_peers or len(_warned_peers) > 64:
        return
    _warned_peers.add(peer)
    log.warning('X-Forwarded-For from %s ignored: %s', peer,
                'that address is not in TRUSTED_PROXIES' if trusted else
                'TRUSTED_PROXIES is empty (set it to the reverse proxy address so each client is counted separately)')


class TrustedProxyMiddleware:
    """Proxy headers count only from a trusted proxy. From any other peer X-Forwarded-Proto is dropped, so a client
    cannot claim HTTPS; X-Forwarded-For is ignored by hajiri.core.net.client_address. With TRUSTED_PROXIES empty and
    TRUST_X_FORWARDED_PROTO on, the scheme header is believed from any peer as before (check --deploy warns)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        trusted = getattr(settings, 'TRUSTED_PROXIES', ())
        peer = request.META.get('REMOTE_ADDR') or ''
        if not trusted or not is_trusted_proxy(peer):
            if trusted:
                request.META.pop('HTTP_X_FORWARDED_PROTO', None)
            if 'HTTP_X_FORWARDED_FOR' in request.META:
                _warn_forwarded(peer, bool(trusted))
        return self.get_response(request)


def _bearer(request) -> str | None:
    header = request.headers.get('Authorization', '')
    return header[7:] if header.startswith('Bearer ') else None


class AuthMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        bearer = _bearer(request)
        token = bearer or request.COOKIES.get(SESSION_COOKIE)
        request.hajiri_user = None
        request.session_token = None
        request.auth_method = None
        if token:
            user = resolve_session(token)
            if user:
                request.hajiri_user, request.session_token = user, token
                request.auth_method = 'bearer' if bearer else 'cookie'
        return self.get_response(request)


def error_message(exc: HttpError) -> str:
    """The text a person sees: validation issues joined with their paths (normalizeError)."""
    if isinstance(exc, ValidationError) and exc.issues:
        return '; '.join(f"{i.get('path')}: {i.get('message')}" if i.get('path') else str(i.get('message'))
                         for i in exc.issues)
    return exc.message


def error_response(request, status: int, message: str, details=None, exc: HttpError | None = None) -> HttpResponse:
    """The TS error body: {"error": message} (+ details), validation {"error": "validation", "issues": [...]}."""
    if exc is None:
        exc = HttpError(message, details)
        exc.status = status
    return JsonResponse(error_body(exc), status=status, json_dumps_params={'default': str})


class SameOriginMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if getattr(request, 'auth_method', None) == 'cookie' and request.hajiri_user is not None:
            from hajiri.core.api import same_origin
            from hajiri.core.cors import cors_origins
            if not same_origin(request, tuple(cors_origins())):
                return error_response(request, 403, CSRF_REFUSED)
        return self.get_response(request)


class ApiCorsMiddleware:
    """CORS for the JSON API under /api/: origins listed in CORS_ORIGINS may call it with credentials (the TS corsOrigins
    option). A preflight from an allowed origin is answered here with 204."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.path_info.startswith('/api/'):
            return self.get_response(request)
        from hajiri.core.cors import cors_headers, cors_origins
        allowed = cors_origins()
        origin = request.headers.get('Origin')
        if not (allowed and origin and origin in allowed):
            return self.get_response(request)
        response = HttpResponse(status=204) if request.method == 'OPTIONS' else self.get_response(request)
        for k, v in cors_headers(origin).items():
            response[k] = v
        return response


class HttpErrorMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exc):
        if isinstance(exc, DatabaseError):
            mapped = from_db_error(exc)
            if mapped is None:
                return None
            exc = mapped
        if not isinstance(exc, HttpError):
            return None
        return error_response(request, exc.status, exc.message, exc.details, exc=exc)


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault('Content-Security-Policy', content_security_policy())
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('Referrer-Policy', 'same-origin')
        response.headers.setdefault('Cross-Origin-Opener-Policy', 'same-origin')
        response.headers.setdefault('Permissions-Policy', PERMISSIONS_POLICY)
        # Files WhiteNoise serves bypass XFrameOptionsMiddleware; CSP frame-ancestors covers current browsers.
        response.headers.setdefault('X-Frame-Options', 'DENY')
        # JSON answers carry pay, attendance and personal data: never kept in a browser's disk cache (a shared office
        # computer) or a proxy. Endpoints that choose their own caching (photos, public pages) keep it.
        if request.path.startswith('/api/'):
            response.headers.setdefault('Cache-Control', 'private, no-store')
        return response


# ---------------------------------------------------------------- static files and the React build

_NO_CACHE = {'index.html', 'sw.js', 'manifest.webmanifest'}


def static_headers(headers, path, url):
    """WHITENOISE_ADD_HEADERS_FUNCTION: the app shell files are revalidated on every load; the service worker may
    control the whole site."""
    name = url.rsplit('/', 1)[-1]
    if url.count('/') == 1 and name in _NO_CACHE:
        headers['Cache-Control'] = 'no-cache'
    if url == '/sw.js':
        headers['Service-Worker-Allowed'] = '/'


def _static_middleware():
    from whitenoise.middleware import WhiteNoiseMiddleware

    class StaticFilesMiddleware(WhiteNoiseMiddleware):
        """WhiteNoise, quiet about a folder that does not exist yet (STATIC_ROOT before collectstatic, the React
        build before the first `vite build` of a fresh clone)."""

        def add_files(self, root, prefix=None):
            from pathlib import Path
            if Path(root).is_dir():
                super().add_files(root, prefix)

        def __call__(self, request):
            # A file listed at startup that a later `vite build` deleted (old hashed assets): forget it and let the
            # URLconf answer (hajiri.web.views.build_asset: the file from the folder, or a 404), instead of a 500.
            static_file = None if self.autorefresh else self.files.get(request.path_info)
            if static_file is not None:
                try:
                    return self.serve(static_file, request)
                except FileNotFoundError:
                    self.files.pop(request.path_info, None)
                    return self.get_response(request)
            return super().__call__(request)

    return StaticFilesMiddleware


StaticFilesMiddleware = _static_middleware()
