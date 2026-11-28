"""
The shared limiter. Each counted attempt is a row of rate_limit_event, so every
web process sees the same counts, a restart forgets nothing, and a limit holds however many processes serve the site.

    from hajiri.core import ratelimit as rl
    bucket = rl.digest('login-address', network)           # a keyed hash: no address or e-mail is stored
    if rl.count(rl.Scope.LOGIN_ADDRESS, bucket, WINDOW) >= LIMIT:
        refuse()
    rl.hit(rl.Scope.LOGIN_ADDRESS, bucket)

Counts use the database clock, as the rows do. Counting is never inside transaction.atomic: a refused attempt must
stay counted when the error is raised. Between a count and a hit two parallel requests can both pass, so a limit may be
overshot by the number of requests in flight; the account lockout in hajiri.core.auth counts exactly. The daily job
in hajiri.integrations.jobs deletes rows older than KEEP.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from django.db.models import DateTimeField, ExpressionWrapper
from django.db.models.functions import Now
from django.utils.crypto import salted_hmac

KEEP = timedelta(days=2)


def _model():
    from hajiri.db.models import RateLimitEvent
    return RateLimitEvent


class Scope:
    LOGIN_ADDRESS = 'login_address'
    LOGIN_ACCOUNT = 'login_account'
    CAREERS_APPLY = 'careers_apply'
    KIOSK_PIN = 'kiosk_pin'
    PASSWORD_RESET = 'password_reset'        # reset requests and failed reset links (hajiri.core.recovery)
    REAUTH = 'reauth'                        # wrong current password or code while signed in
    PREBOARDING = 'preboarding'              # candidates' pre-boarding links (hajiri.hiring.preboarding)


def digest(*parts) -> str:
    """A keyed hash (Django's SECRET_KEY) of what a limit counts: the same input gives the same bucket in every process,
    and the stored value does not reveal it. Changing the key only resets the counts."""
    return salted_hmac('hajiri.ratelimit', '\x1f'.join(str(p) for p in parts), algorithm='sha256').hexdigest()[:40]


def _since(window: timedelta):
    return ExpressionWrapper(Now() - window, output_field=DateTimeField())


def count(scope: str, bucket: str, window: timedelta) -> int:
    """Attempts counted in this bucket within the last `window`."""
    return _model().objects.filter(scope=scope, bucket=bucket, created_at__gt=_since(window)).count()


def over(scope: str, bucket: str, limits) -> bool:
    """True when any (limit, window) pair is reached: [(10, 15 minutes), (30, 1 day)] is a back-off."""
    return any(count(scope, bucket, window) >= limit for limit, window in limits)


def hit(scope: str, bucket: str, subject: str | None = None) -> None:
    _model().objects.create(scope=scope, bucket=bucket, subject=subject)


def clear(scope: str, *, bucket: str | None = None, subject: str | None = None) -> int:
    """Forget one bucket, or everything counted for one subject (a successful sign-in, a new kiosk PIN)."""
    if bucket is None and subject is None:
        raise ValueError('clear needs a bucket or a subject')
    qs = _model().objects.filter(scope=scope)
    if bucket is not None:
        qs = qs.filter(bucket=bucket)
    if subject is not None:
        qs = qs.filter(subject=subject)
    return qs.delete()[0]


def locked_buckets(scope: str, subject: str, limit: int, window: timedelta) -> dict[str, datetime]:
    """The buckets of one subject that reached `limit` within `window`, each with the moment it frees up again."""
    rows = list(_model().objects.filter(scope=scope, subject=subject, created_at__gt=_since(window))
                .order_by('bucket', '-created_at').values_list('bucket', 'created_at'))
    by_bucket: dict[str, list[datetime]] = {}
    for b, at in rows:
        by_bucket.setdefault(b, []).append(at)
    # Newest first: the bucket frees up when its limit-th newest attempt leaves the window.
    return {b: times[limit - 1] + window for b, times in by_bucket.items() if len(times) >= limit}


def purge_expired(now: datetime | None = None) -> int:
    """Daily: delete counted attempts older than KEEP (no limit looks further back)."""
    if now is None:
        return _model().objects.filter(created_at__lt=_since(KEEP)).delete()[0]
    return _model().objects.filter(created_at__lt=now - KEEP).delete()[0]
