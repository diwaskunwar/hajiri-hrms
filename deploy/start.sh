#!/bin/sh
# Start Hajiri in one container: migrate, load the Bikram Sambat calendar, optionally create the first company and
# administrator (only when HAJIRI_COMPANY_CODE, HAJIRI_ADMIN_EMAIL and HAJIRI_PASSWORD are set and they don't exist
# yet), optionally fill an EMPTY database with the Hulas Group demo (HAJIRI_SEED=hulas plus HAJIRI_DEMO_PASSWORD),
# then serve on $PORT (default 8000). A database that already has the demo is never seeded again.
set -e
python manage.py migrate --noinput
python manage.py seed_bs_calendar >/dev/null 2>&1 || python manage.py seed_bs_calendar
if [ -n "$HAJIRI_COMPANY_CODE" ] && [ -n "$HAJIRI_ADMIN_EMAIL" ] && [ -n "$HAJIRI_PASSWORD" ]; then
  python manage.py create_company --code "$HAJIRI_COMPANY_CODE" --name "${HAJIRI_COMPANY_NAME:-$HAJIRI_COMPANY_CODE}" 2>/dev/null || true
  python manage.py create_admin --company "$HAJIRI_COMPANY_CODE" --email "$HAJIRI_ADMIN_EMAIL" --name "${HAJIRI_ADMIN_NAME:-Administrator}" 2>/dev/null || true
fi
if [ "$HAJIRI_SEED" = "hulas" ] && [ -n "$HAJIRI_DEMO_PASSWORD" ]; then
  python manage.py seed_hulas_group || echo "Hulas demo already present (or seed skipped)"
fi
exec waitress-serve --listen="0.0.0.0:${PORT:-8000}" --threads="${WEB_THREADS:-6}" --ident= \
  --no-clear-untrusted-proxy-headers config.wsgi:application
