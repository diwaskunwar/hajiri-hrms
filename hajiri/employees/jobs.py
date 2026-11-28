"""Daily people job: tell HR before a fixed-term contract or a probation ends (30 days and 7 days before), so a renewal,
confirmation or exit is decided in time. One notice per person, end date and stage."""
from __future__ import annotations

from datetime import timedelta

from hajiri.core.clock import npt_today
from hajiri.db.models import Company, Employee, NotificationOutbox
from hajiri.worker.registry import daily_job

STAGES = (30, 7)
TEMPLATE = 'people.ending_soon'


def remind_endings(company_id: str) -> int:
    from hajiri.notifications.service import notify_role
    today = npt_today()
    sent = 0
    for field, what in (('contract_end', 'contract ends'), ('probation_end', 'probation ends')):
        for days in STAGES:
            on = today + timedelta(days=days)
            for e in (Employee.objects.for_company(company_id).filter(status=Employee.Status.ACTIVE, **{field: on})
                      .values('id', 'name_en')):
                key = {'employeeId': str(e['id']), 'what': field, 'date': on.isoformat(), 'stage': days}
                if NotificationOutbox.objects.for_company(company_id).filter(template=TEMPLATE, payload__contains=key).exists():
                    continue
                sent += notify_role(company_id, 'hr', template=TEMPLATE, title=f"{e['name_en']}: {what} in {days} days",
                                    body=f"On {on.isoformat()}. Decide whether to renew, confirm or end it.",
                                    payload={**key, 'link': f"/employees/{e['id']}"})
    return sent


@daily_job('peopleEndingSoon')
def people_ending_soon(now):
    return {'sent': sum(remind_endings(str(c)) for c in Company.objects.values_list('id', flat=True))}
