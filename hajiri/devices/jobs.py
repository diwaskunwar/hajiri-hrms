"""What the worker does for the device gateway, whose database role reads no user data and holds no data key:
telling HR about refused terminal requests, and appending the gateway's audit events."""
from django.db import transaction
from django.db.models import F, Q

from hajiri.core.audit import audit
from hajiri.db.models import Device, GatewayAuditEvent
from hajiri.worker.registry import periodic_job


def notify_source_refusals(now=None) -> int:
    """Tell each company's HR about a terminal request the gateway refused for coming from outside the terminal's bound
    address: once per refusal the gateway recorded (it records at most one an hour per terminal)."""
    from hajiri.notifications.service import notify_role
    # Install-wide on purpose: a worker job over every company's terminals; each notice goes to that terminal's company.
    pending = (Device.objects.filter(source_refused_at__isnull=False, company_id__isnull=False)
               .filter(Q(source_refusal_notified_at__isnull=True) | Q(source_refusal_notified_at__lt=F('source_refused_at'))))
    sent = 0
    for d in pending.values('id', 'company_id', 'serial_no', 'source_refused_ip', 'source_refused_at', 'source_cidr'):
        with transaction.atomic():
            # Conditional, so two workers cannot both send it.
            if not Device.objects.filter(pk=d['id'], source_refused_at=d['source_refused_at']).filter(
                    Q(source_refusal_notified_at__isnull=True) | Q(source_refusal_notified_at__lt=F('source_refused_at'))
            ).update(source_refusal_notified_at=d['source_refused_at']):
                continue
            notify_role(str(d['company_id']), 'hr', template='device.source_refused',
                        title=f"Terminal {d['serial_no']}: request from an unexpected address",
                        body=(f"The gateway refused a request for terminal {d['serial_no']} from {d['source_refused_ip']}, "
                              f"outside its bound address {d['source_cidr']}. If the terminal moved, update its address on "
                              'the Devices page; otherwise someone may be impersonating it.'),
                        payload={'serialNo': d['serial_no'], 'deviceId': str(d['id']), 'sourceIp': d['source_refused_ip']})
            sent += 1
    return sent


@periodic_job('deviceSourceRefusalAlerts', every_seconds=60)
def device_source_refusal_alerts(now):
    return notify_source_refusals(now)


def append_gateway_audit(limit: int = 500) -> int:
    """Append the gateway's queued audit events to the audit log, oldest first, each removed in the same transaction
    (two workers never append one twice). The event's own time is kept in the row as gatewayAt."""
    n = 0
    with transaction.atomic():
        for e in GatewayAuditEvent.objects.order_by('id').select_for_update(skip_locked=True)[:limit]:
            after = {**e.after, 'gatewayAt': e.occurred_at.isoformat()} if isinstance(e.after, dict) else e.after
            audit(e.action, e.table_name, row_id=e.row_id, after=after)
            e.delete()
            n += 1
    return n


@periodic_job('gatewayAuditEvents', every_seconds=60)
def gateway_audit_events(now):
    return append_gateway_audit()

