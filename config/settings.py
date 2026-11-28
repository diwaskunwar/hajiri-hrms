"""
Django settings for Hajiri.

Settings come from the environment and .env (a value already in the environment wins). DATA_ENCRYPTION_KEY
and PASSWORD_PEPPER must never change on an existing install: they decrypt stored PAN, bank and ID numbers and verify
existing password hashes.
"""
import os
import sys
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlparse

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / '.env')


def env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None:
        raise ImproperlyConfigured(f'{name} is not set (.env or the environment)')
    return value


def env_bool(name: str, default: bool) -> bool:
    """true/1/yes/on; unset or blank (Compose passes `${VAR:-}` as an empty string) keeps the default."""
    raw = os.environ.get(name, '').strip().lower()
    return default if not raw else raw in ('true', '1', 'yes', 'on')


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, '').strip()
    return int(raw) if raw else default


def database_from_url(url: str) -> dict:
    u = urlparse(url)
    if u.scheme not in ('postgres', 'postgresql'):
        raise ImproperlyConfigured(f'DATABASE_URL must be a postgres:// URL, got {u.scheme}://')
    return {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': u.path.lstrip('/'),
        'USER': unquote(u.username or ''),
        'PASSWORD': unquote(u.password or ''),
        'HOST': u.hostname or 'localhost',
        'PORT': str(u.port or 5432),
        'CONN_MAX_AGE': 60,
        'CONN_HEALTH_CHECKS': True,
        'OPTIONS': _libpq_options(u.query),
    }


#: libpq parameters a DATABASE_URL may carry in its query string (?sslmode=require&channel_binding=require, as
#: hosted providers such as Neon and Supabase hand out). Anything else in the query is refused rather than ignored.
_LIBPQ_URL_PARAMS = {'sslmode', 'sslrootcert', 'sslcert', 'sslkey', 'channel_binding', 'connect_timeout',
                     'application_name', 'target_session_attrs', 'gssencmode'}


def _libpq_options(query: str) -> dict:
    opts: dict = {}
    for key, value in parse_qsl(query, keep_blank_values=False):
        if key not in _LIBPQ_URL_PARAMS:
            raise ImproperlyConfigured(f'DATABASE_URL query parameter {key!r} is not supported')
        opts[key] = value.strip()
    # Session time zone is always UTC; stored timestamps are UTC and business dates are converted in Python.
    opts['options'] = '-c TimeZone=UTC'
    return opts


# Django's own signing key. DJANGO_SECRET_KEY is the dedicated key. An install
# without it keeps the key it always had, the pepper, and `check --deploy` says to add one (hajiri.W011); once it is
# added, the old pepper-derived key stays in SECRET_KEY_FALLBACKS so anything signed with it still verifies. With no
# secret at all the web app refuses to start outside DEBUG (hajiri.core.startup). Only hajiri.core.ratelimit uses the
# key today (bucket digests: adding a dedicated key restarts the sign-in and kiosk PIN counters once).
_DEDICATED_SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', '').strip()
_PEPPER_SECRET_KEY = os.environ.get('PASSWORD_PEPPER', '')
SECRET_KEY_SOURCE = 'dedicated' if _DEDICATED_SECRET_KEY else 'pepper' if _PEPPER_SECRET_KEY else 'none'
SECRET_KEY = {'dedicated': _DEDICATED_SECRET_KEY, 'pepper': _PEPPER_SECRET_KEY}.get(SECRET_KEY_SOURCE, 'dev-only-insecure-key')
# The pepper-derived key is short, so check --deploy shows security.W025 while it is kept; nothing in Hajiri signs with
# Django's key today, so SECRET_KEY_PEPPER_FALLBACK=false may drop it once the dedicated key has run for a day.
SECRET_KEY_FALLBACKS = ([_PEPPER_SECRET_KEY] if _DEDICATED_SECRET_KEY and _PEPPER_SECRET_KEY
                        and _PEPPER_SECRET_KEY != _DEDICATED_SECRET_KEY
                        and os.environ.get('SECRET_KEY_PEPPER_FALLBACK', '').strip().lower() not in ('false', '0', 'no', 'off')
                        else [])
DEBUG = env_bool('DJANGO_DEBUG', False)
ALLOWED_HOSTS = [h for h in env('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',') if h]

# Field encryption and password hashing secrets (the ciphertext and hash formats are those the TypeScript API wrote).
# Checked when first used, not at import, so migrations and tests run before secrets are configured.
DATA_ENCRYPTION_KEY = os.environ.get('DATA_ENCRYPTION_KEY', '')
# More data keys for a key rotation: '2:<base64>,3:<base64>'. Ciphertexts
# name their key version, so every configured version is read; new ciphertexts use the highest version, or
# DATA_ENCRYPTION_KEY_ACTIVE when set (give a new key to every process first, then make it active).
DATA_ENCRYPTION_KEYS = os.environ.get('DATA_ENCRYPTION_KEYS', '')
DATA_ENCRYPTION_KEY_ACTIVE = os.environ.get('DATA_ENCRYPTION_KEY_ACTIVE', '')


def env_choice(name: str, default: str, choices: tuple[str, ...]) -> str:
    value = os.environ.get(name, '').strip().lower() or default
    if value not in choices:
        raise ImproperlyConfigured(f'{name} must be one of {", ".join(choices)}, not {value!r}')
    return value


# Purpose-separated subkeys for what used to share the data key. Each existing use moves only when an
# operator switches it:
# - PAN_INDEX_SCHEME=derived writes new PAN indexes with their own subkey (then: manage.py rekey_pan_index);
#   lookups always consult both schemes.
# - SURVEY_RESPONDENT_KEY_SCHEME=derived gives surveys created from then on their own subkey; open surveys keep theirs.
PAN_INDEX_SCHEME = env_choice('PAN_INDEX_SCHEME', 'legacy', ('legacy', 'derived'))
SURVEY_RESPONDENT_KEY_SCHEME = env_choice('SURVEY_RESPONDENT_KEY_SCHEME', 'legacy', ('legacy', 'derived'))
# The audit chain's nightly anchor outside the database: a file the head is
# appended to (best on another machine or a write-once mount) and/or addresses that get it by e-mail ('admins': the
# administrators' own addresses). Unset: no anchor (`check --deploy` warns, hajiri.W014).
AUDIT_ANCHOR_FILE = os.environ.get('AUDIT_ANCHOR_FILE', '').strip()
AUDIT_ANCHOR_EMAILS = [e.strip() for e in os.environ.get('AUDIT_ANCHOR_EMAILS', '').split(',') if e.strip()]
# The gateway signing keys whose punch signatures count: the key ids
# `run_gateway --check` prints, comma-separated. Unset: any key the gateway recorded counts (`check --deploy` warns,
# hajiri.W015).
GATEWAY_TRUSTED_SIGNING_KEYS = os.environ.get('GATEWAY_TRUSTED_SIGNING_KEYS', '').strip()
PASSWORD_PEPPER = os.environ.get('PASSWORD_PEPPER', '')
# Pepper ids: the id of PASSWORD_PEPPER (0, the original pepper,
# until an operator introduces a new one) and the peppers of earlier ids, '0:<old pepper>' ('0:' for none), so hashes
# made with them keep verifying and are rewritten at the next sign-in. PASSWORD_SCRYPT_P is the scrypt cost of new
# hashes (N=2^15, r=8; p=3 by default, OWASP's equivalent of the 2^17 setting at the same 32 MiB).
PASSWORD_PEPPER_ID = env_int('PASSWORD_PEPPER_ID', 0)
PASSWORD_PEPPER_HISTORY = os.environ.get('PASSWORD_PEPPER_HISTORY', '')
PASSWORD_SCRYPT_P = env_int('PASSWORD_SCRYPT_P', 3)
RUN_WORKER = env_bool('RUN_WORKER', True)
SMTP_URL = os.environ.get('SMTP_URL', '')
# The address people open Hajiri at (https://hr.example.com), for links in e-mails (password reset links,
# hajiri.core.recovery). Unset: the address the request came to, but only while ALLOWED_HOSTS names every host exactly
# (a wildcard would let a forged Host header point the link elsewhere).
PUBLIC_URL = os.environ.get('PUBLIC_URL', '').strip().rstrip('/')
_public = urlparse(PUBLIC_URL)
if PUBLIC_URL and (_public.scheme not in ('http', 'https') or not _public.hostname or _public.username
                   or _public.path or _public.query or _public.fragment):
    raise ImproperlyConfigured('PUBLIC_URL must be http(s)://host[:port], for example https://hr.example.com')
SMS_WEBHOOK_URL = os.environ.get('SMS_WEBHOOK_URL', '')
# Optional virus scan of uploads by a clamd you run (hajiri/files/antivirus.py): tcp://host:port or unix:///path.
# Off when empty; when set, an upload is refused if the scanner finds something or cannot be reached.
CLAMAV_URL = os.environ.get('CLAMAV_URL', '')
# Public careers form: applications one job, and one company, accept per Nepal day before answering 429.
CAREERS_DAILY_CAP_PER_JOB = env_int('CAREERS_DAILY_CAP_PER_JOB', 200)
CAREERS_DAILY_CAP_PER_COMPANY = env_int('CAREERS_DAILY_CAP_PER_COMPANY', 1000)
# The nightly hiring purge also removes candidates whose applications to still-open jobs sat untouched in the first
# stage for longer than the company's retention period (manage.py purge_candidates --dry-run shows who).
HIRING_PURGE_STALE_APPLICATIONS = env_bool('HIRING_PURGE_STALE_APPLICATIONS', True)
# More passwords to refuse, one per line (plain text, or .gz), on top of the built-in list of common passwords.
PASSWORD_BLOCKLIST_FILE = os.environ.get('PASSWORD_BLOCKLIST_FILE', '')
# Other origins (comma separated) allowed to call the API with credentials, as the TS CORS_ORIGINS setting did.
CORS_ORIGINS = os.environ.get('CORS_ORIGINS', '')
# Other origins whose cookie writes are accepted (exact origins such as https://hr.example.com): the CORS origins and
# any listed here. hajiri.core.api.same_origin checks them; Django's CSRF middleware is not installed.
CSRF_TRUSTED_ORIGINS = sorted({o.strip() for o in (CORS_ORIGINS + ',' + os.environ.get('CSRF_TRUSTED_ORIGINS', '')).split(',')
                               if o.strip()})
# Reverse proxies whose X-Forwarded-For and X-Forwarded-Proto are believed: comma-separated addresses or networks
# (127.0.0.1 for a proxy on this machine). Empty: no proxy is
# trusted, and the client address is the connection's own (hajiri.core.net). A wildcard is refused here.
from hajiri.core.net import parse_trusted_proxies  # noqa: E402

TRUSTED_PROXIES = parse_trusted_proxies(os.environ.get('TRUSTED_PROXIES', ''))
# The site is served only over HTTPS (behind a TLS proxy): Secure cookies, the redirect to HTTPS,
# HSTS (an hour unless SECURE_HSTS_SECONDS says otherwise) and X-Forwarded-Proto from the proxy, each still
# overridable on its own.
HTTPS_ONLY = env_bool('HTTPS_ONLY', False)
# Behind an HTTPS reverse proxy that sets X-Forwarded-Proto. With TRUSTED_PROXIES set, the header counts only from
# those proxies (hajiri.web.middleware.TrustedProxyMiddleware); without it, from any peer, as before (check --deploy
# warns).
TRUST_X_FORWARDED_PROTO = env_bool('TRUST_X_FORWARDED_PROTO', HTTPS_ONLY)
if TRUST_X_FORWARDED_PROTO:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

INSTALLED_APPS = [
    'django.contrib.contenttypes',
    'django.contrib.postgres',
    'django.contrib.staticfiles',
    'rest_framework',
    'drf_spectacular',
    'django_filters',
    'django_tasks_db',
    'hajiri.db',
    'hajiri.web',
    'hajiri.files',
    'hajiri.notifications',
    'hajiri.features',
    'hajiri.company_settings',
    'hajiri.reports',
    'hajiri.attendance',
    'hajiri.worker',
    'hajiri.integrations',
    'hajiri.workflow',
    'hajiri.gateway',
    'hajiri.devices',
    'hajiri.dashboard',
    'hajiri.leave',
    'hajiri.people',
    'hajiri.employees',
    'hajiri.lifecycle',
    'hajiri.shifts',
    'hajiri.regularisation',
    'hajiri.documents',
    'hajiri.hiring',
    'hajiri.careers',
    'hajiri.tasks',
    'hajiri.timesheets',
    'hajiri.helpdesk',
    'hajiri.engage',
    'hajiri.expenses',
    'hajiri.performance',
    'hajiri.learning',
    'hajiri.insights',
    'hajiri.relations',
    'hajiri.ot',
    'hajiri.attendance_tools',
    'hajiri.punch',
    'hajiri.field',
    'hajiri.payroll',
    'hajiri.home',
    'hajiri.group',
    'hajiri.group_admin',
    'hajiri.workforce',
    'hajiri.contractors',
    'hajiri.esign',
    'hajiri.finance',
    'hajiri.jobs',
    'hajiri.talent',
    'hajiri.preferences',
    'hajiri.privacy',
]

MIDDLEWARE = [
    # First: proxy headers count only from TRUSTED_PROXIES (before SecurityMiddleware reads X-Forwarded-Proto).
    'hajiri.web.middleware.TrustedProxyMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'hajiri.web.middleware.SecurityHeadersMiddleware',
    # Serves /static/ and the React build itself (inside the security headers), so a single-machine install needs no
    # web server in front.
    'hajiri.web.middleware.StaticFilesMiddleware',
    'django.middleware.common.CommonMiddleware',
    # CORS for /api/ (CORS_ORIGINS), answered first so a preflight never reaches a view.
    'hajiri.web.middleware.ApiCorsMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'hajiri.web.middleware.AuthMiddleware',
    # Cookie writes must come from this site (Origin, or Sec-Fetch-Site: same-origin) instead of carrying a CSRF token
    # (the React app sends none); Django's CSRF middleware is not installed.
    'hajiri.web.middleware.SameOriginMiddleware',
    'hajiri.web.middleware.HttpErrorMiddleware',
]
X_FRAME_OPTIONS = 'DENY'

ROOT_URLCONF = env('DJANGO_ROOT_URLCONF', 'config.urls')

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            # Templates render the API's own HTML only (certificates, offer letters, review print-outs).
            'context_processors': [],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# Least-privileged database roles. DATABASE_URL is what the application
# serves with: the runtime role once the roles exist (DML only, owns nothing). `manage.py migrate`
# connects with MIGRATE_DATABASE_URL (the owner role) and `manage.py run_gateway` with GATEWAY_DATABASE_URL (the
# gateway role) when they are set; unset, the single DATABASE_URL does everything, as before. A launch that runs
# those two commands this way migrates as the owner and serves as the runtime role without further changes. Every
# other process drops MIGRATE_DATABASE_URL (and GATEWAY_DATABASE_URL) from its environment.
_COMMAND = sys.argv[1] if len(sys.argv) > 1 and Path(sys.argv[0]).name == 'manage.py' else ''
DATABASE_ROLE = {'migrate': 'owner', 'provision_db_roles': 'owner', 'run_gateway': 'gateway'}.get(_COMMAND, 'runtime')
_ROLE_URL = {'owner': os.environ.get('MIGRATE_DATABASE_URL', '').strip(),
             'gateway': os.environ.get('GATEWAY_DATABASE_URL', '').strip()}.get(DATABASE_ROLE, '')
#: Whether least-privileged roles are configured (`check --deploy` warns otherwise, hajiri.W013).
DATABASE_SEPARATE_ROLES = {'owner': bool(os.environ.get('MIGRATE_DATABASE_URL', '').strip()),
                           'gateway': bool(os.environ.get('GATEWAY_DATABASE_URL', '').strip())}
if DATABASE_ROLE != 'owner':
    os.environ.pop('MIGRATE_DATABASE_URL', None)
if DATABASE_ROLE != 'gateway':
    os.environ.pop('GATEWAY_DATABASE_URL', None)
DATABASES = {'default': database_from_url(_ROLE_URL or env('DATABASE_URL', 'postgres://localhost:5433/hajiri'))}
# The test runner drops and recreates this database; give each parallel pytest process its own name.
DATABASES['default']['TEST'] = {'NAME': env('DJANGO_TEST_DATABASE', 'hajiri_test')}

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

LANGUAGE_CODE = 'en'
# Stored timestamps are UTC; business dates are Nepal dates (UTC+5:45) and shown in Bikram Sambat.
TIME_ZONE = 'Asia/Kathmandu'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
# /static/ holds only what installed apps ship (collectstatic); the web app's files are the React build below.
STATICFILES_DIRS: list = []
# Until collectstatic has run (development, tests), WhiteNoise reads the files through the finders.
WHITENOISE_USE_FINDERS = env_bool('WHITENOISE_USE_FINDERS', True)
WHITENOISE_MAX_AGE = 3600

# The web app: the React build (frontend/, `vite build` -> frontend/dist/). WhiteNoise serves
# the folder at the site root (/assets/*, sw.js, manifest.webmanifest, icons); hajiri.web.views.spa answers its
# index.html for every page address. Vite names the files under /assets/ by content hash, so they are cached for a
# year; index.html, sw.js and the manifest are revalidated on every load.
FRONTEND_BUILD_DIR = Path(env('FRONTEND_BUILD_DIR', str(BASE_DIR / 'frontend' / 'dist')))
WHITENOISE_ROOT = FRONTEND_BUILD_DIR
WHITENOISE_IMMUTABLE_FILE_TEST = r'^/assets/.+-[A-Za-z0-9_-]{8}\.[A-Za-z0-9]+$'


def _static_headers(headers, path, url):
    from hajiri.web.middleware import static_headers
    static_headers(headers, path, url)


WHITENOISE_ADD_HEADERS_FUNCTION = _static_headers

SESSION_COOKIE_SECURE = env_bool('COOKIE_SECURE', HTTPS_ONLY)
# HTTPS-only installs: redirect plain HTTP (the /health probe is exempt) and send HSTS. Off unless HTTPS_ONLY (or the
# setting itself) is on, because many installs still run on a LAN over plain HTTP; the start scripts warn about that.
SECURE_SSL_REDIRECT = env_bool('SECURE_SSL_REDIRECT', HTTPS_ONLY)
SECURE_REDIRECT_EXEMPT = [r'^health$']
SECURE_HSTS_SECONDS = env_int('SECURE_HSTS_SECONDS', 3600 if HTTPS_ONLY else 0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool('SECURE_HSTS_INCLUDE_SUBDOMAINS', False)
SECURE_HSTS_PRELOAD = env_bool('SECURE_HSTS_PRELOAD', False)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'

# ---------------------------------------------------------------- JSON API (Django REST framework)
# Every endpoint of the React app (session cookie) and of terminals and Bearer-token integrations,
# under /api/. See hajiri/core/api.py.
REST_FRAMEWORK = {
    # ?format= is a report parameter in the TS API (csv, json), not DRF's renderer override.
    'URL_FORMAT_OVERRIDE': None,
    # The session cookie with the TS Origin check (the React app), or a Bearer token.
    'DEFAULT_AUTHENTICATION_CLASSES': ['hajiri.core.api.SameOriginAuthentication'],
    'DEFAULT_PERMISSION_CLASSES': ['hajiri.core.api.IsSignedIn'],
    'DEFAULT_RENDERER_CLASSES': ['hajiri.core.api.JsonRenderer'],
    'DEFAULT_PARSER_CLASSES': ['rest_framework.parsers.JSONParser', 'rest_framework.parsers.FormParser',
                               'rest_framework.parsers.MultiPartParser'],
    'DEFAULT_PAGINATION_CLASS': 'hajiri.core.api.Pagination',
    'PAGE_SIZE': 50,
    'DEFAULT_FILTER_BACKENDS': ['django_filters.rest_framework.DjangoFilterBackend'],
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'EXCEPTION_HANDLER': 'hajiri.core.api.exception_handler',
    # No django.contrib.auth: request.user is the hajiri AuthUser, or None when signed out.
    'UNAUTHENTICATED_USER': None,
    'UNAUTHENTICATED_TOKEN': None,
    # Timestamps reach the renderer as datetimes, which it writes like JSON.stringify (UTC, milliseconds, Z).
    'DATETIME_FORMAT': None,
    'DATE_FORMAT': 'iso-8601',
    'COERCE_DECIMAL_TO_STRING': True,
    'UNICODE_JSON': True,
}
SPECTACULAR_SETTINGS = {
    'TITLE': 'Hajiri API',
    'DESCRIPTION': 'Attendance, HR and payroll. JSON endpoints for terminals and integrations.',
    'VERSION': '1',
    'SERVE_INCLUDE_SCHEMA': False,
    'COMPONENT_SPLIT_REQUEST': True,
    # One schema name per shared choice set (the same values appear in several serializers).
    'ENUM_NAME_OVERRIDES': {
        'ApprovalStatusEnum': ['pending', 'approved', 'rejected', 'cancelled'],
        'TicketStatusEnum': ['open', 'in_progress', 'waiting', 'resolved', 'closed'],
        'RegularisationKindEnum': ['missed_punch', 'wfh', 'on_duty', 'half_day', 'shift_change'],
        'ExpenseItemKindEnum': ['amount', 'mileage'],
        'InOutEnum': ['in', 'out'],
        'ApproveRejectEnum': ['approve', 'reject'],
        'CompanyRoleEnum': ['admin', 'hr', 'manager', 'employee', 'payroll_admin', 'attendance_admin', 'recruiter',
                            'executive'],
        'TravelDestinationEnum': ['valley', 'city', 'rural', 'international'],
        'RoundingModeEnum': ['nearest', 'up', 'down'],
    },
}

# ---------------------------------------------------------------- background work (django.tasks)
# Tasks are rows in the database (django_tasks_db), so a single-machine install still needs only PostgreSQL.
# `manage.py run_worker` runs the scheduler and a task worker in one process; larger installs run
# `manage.py run_scheduler` once and `manage.py db_worker` as often as needed.
TASKS = {
    'default': {
        'BACKEND': env('TASKS_BACKEND', 'django_tasks_db.DatabaseBackend'),
        'QUEUES': ['default'],
    },
}

# ---------------------------------------------------------------- email (SMTP_URL, as the TS API)
from hajiri.core.mail import email_settings  # noqa: E402

globals().update(email_settings(SMTP_URL))

_LOG_LEVEL = {'trace': 'DEBUG', 'fatal': 'CRITICAL'}.get(env('LOG_LEVEL', 'info'), env('LOG_LEVEL', 'info').upper())
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'root': {'handlers': ['console'], 'level': _LOG_LEVEL},
}
