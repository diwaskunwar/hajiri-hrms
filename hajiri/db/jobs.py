"""The audit chain's nightly verification and anchor, security-alert notifications, and the nightly check of approval
and punch signatures."""
from datetime import timedelta

from hajiri.core.audit_chain import nightly, notify_alerts
from hajiri.core.signing import verify_recent
from hajiri.worker.registry import daily_job, periodic_job


@daily_job('auditChain')
def audit_chain(now):
    return nightly(now)


@daily_job('signatures')
def signatures(now):
    """What was signed since yesterday (with an overlap); a security alert lists anything that does not verify."""
    return verify_recent(now - timedelta(hours=26))


@periodic_job('securityAlerts', every_seconds=120)
def security_alerts(now):
    return notify_alerts(now)
