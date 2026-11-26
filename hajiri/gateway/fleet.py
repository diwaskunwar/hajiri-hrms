"""Start-up warnings about the terminal fleet, printed by `run_gateway --check` and logged
when the gateway starts: a live demo terminal or demo staff and active terminals whose bound address no
administrator has confirmed yet. Three cheap queries; nothing is changed."""
from __future__ import annotations

from hajiri.db.models import Device, Employee

#: The demo seed's fixed ids and names (hajiri.company_settings.demo.DEMO), in employee-code order. The names come from
#: the seed, not the database: the gateway's database role reads no employee names.
DEMO_EMPLOYEES = {'00000000-0000-7000-8000-000000000011': 'Sita Sharma', '00000000-0000-7000-8000-000000000012': 'Ram Thapa'}
PSEUDO_VENDORS = ('mobile', 'kiosk', 'manual')


def fleet_warnings(using: str = 'default') -> list[str]:
    out = []
    if Device.objects.db_manager(using).filter(serial_no='DEMO-01', status=Device.Status.ACTIVE).exists():
        out.append('terminal DEMO-01 (the published demo serial) is active: anyone who can reach the gateway can push '
                   'punches for it. Disable it on the Devices page unless it is a real terminal.')
    active = {str(i) for i in Employee.objects.db_manager(using).filter(pk__in=list(DEMO_EMPLOYEES),
                                                                     status=Employee.Status.ACTIVE).values_list('id', flat=True)}
    demo_staff = [name for pk, name in DEMO_EMPLOYEES.items() if pk in active]
    if demo_staff:
        out.append(f"demo employees from the demo seed are active ({', '.join(demo_staff)}): if they are not real staff, "
                   'mark them as exited.')
    unconfirmed = (Device.objects.db_manager(using).filter(status=Device.Status.ACTIVE, source_confirmed_at__isnull=True)
                   .exclude(vendor__in=PSEUDO_VENDORS).count())
    if unconfirmed:
        out.append(f'{unconfirmed} active terminal(s) have no confirmed source address: check and confirm the address '
                   'of each on the Devices page.')
    return out
