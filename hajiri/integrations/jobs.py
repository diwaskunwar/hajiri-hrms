"""Daily clean-up of the shared limiter's counted attempts (hajiri.core.ratelimit): no limit looks back more than a day."""
from hajiri.core.ratelimit import purge_expired
from hajiri.worker.registry import daily_job


@daily_job('rateLimitPurged')
def rate_limit_purged(now):
    return purge_expired(now)
