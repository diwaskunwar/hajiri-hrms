"""
GET /health for load balancers, container health checks and the start scripts: 200 {'ok': true} while the database
answers, 503 {'ok': false} when it does not. Anyone may ask, so the answer is a bare liveness signal; a signed-in admin
also sees the database status ('db': 'up' or 'down') for monitoring.
"""
from django.db import DatabaseError, connection
from django.http import JsonResponse

# JSON.stringify output, as the TS API sent it.
COMPACT = {'separators': (',', ':')}


def _is_admin(request) -> bool:
    from hajiri.core.auth import has_role
    user = getattr(request, 'hajiri_user', None)
    return user is not None and has_role(user, 'admin')


def health(request):
    try:
        with connection.cursor() as cur:
            cur.execute('SELECT 1')  # Raw SQL: a liveness probe of the database itself, no table involved
        up = True
    except DatabaseError:
        up = False
    body = {'ok': up, **({'db': 'up' if up else 'down'} if _is_admin(request) else {})}
    res = JsonResponse(body, status=200 if up else 503, json_dumps_params=COMPACT)
    res['Cache-Control'] = 'no-store'
    return res
