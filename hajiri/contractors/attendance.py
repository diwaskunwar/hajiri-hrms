"""
Bills from attendance: the days, hours and overtime a payee's workers worked in a period, priced at the agreed rates.

The workers are those whose dated assignment on the day puts them with the payee: contract labour of the labour
supplier, or (`contractor_id` None) the company's own contract workers (engagement 'direct_contract'). Each day counts
under the assignment in force on that day, so someone who moved from one supplier to another mid-month is billed by
each for their own days.

From the newest computed version of each attendance day (payroll/queries.latest_days):
- days worked: 1 for Present, Work from home and Incomplete (a missing punch, warned about); 0.5 for a half day; 1 for a
  weekly off, holiday or off-shift day with time worked. Leave and absence are not paid by a contractor bill.
- normal hours: worked minutes less overtime minutes; overtime hours: the overtime minutes attendance computed.

Each worker-day is priced at the rate in force that day (rates.RateBook): per day, or per hour on the normal hours, with
overtime hours at the rate's overtime rate. A rate change inside the period gives the worker one line per rate. The
service charge is each rate's percentage of the work priced at it. Per-job rates are not priced from attendance.

`price()` returns lines, figures and warnings; it writes nothing.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.backends.postgresql.psycopg_any import DateRange

from hajiri.db.models import AttendanceDay, Employee, EmployeeAssignment
from hajiri.payroll.queries import latest_days
from hajiri.payroll.rules import approved_value

from .rates import RateBook
from .tax import D, q2

Day = AttendanceDay.Status
FULL_DAY = (Day.PRESENT, Day.WFH, Day.INCOMPLETE)
HALF_DAY = (Day.HALF_DAY, Day.HALF_DAY_LEAVE)
OFF_DAY = (Day.WEEKLY_OFF, Day.HOLIDAY, Day.OFF_SHIFT)
UNIT = {'day': 'day', 'hour': 'hour'}


def _d(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v))


def day_units(status: str, worked_min: int) -> Decimal:
    if status in FULL_DAY:
        return Decimal(1)
    if status in HALF_DAY:
        return Decimal('0.5')
    if status in OFF_DAY and worked_min > 0:
        return Decimal(1)
    return Decimal(0)


def _assignments(company_id: str, contractor_id: str | None, frm: date, to: date) -> dict[str, list[dict]]:
    """{employee_id: [{'valid', 'worker_category_id'}]} of the assignments that put a worker with the payee."""
    qs = EmployeeAssignment.objects.for_company(company_id).filter(valid__overlap=DateRange(frm, to + timedelta(days=1)))
    qs = (qs.filter(contractor_id=contractor_id) if contractor_id
          else qs.filter(engagement_type=EmployeeAssignment.EngagementType.DIRECT_CONTRACT))
    out: dict[str, list[dict]] = defaultdict(list)
    for a in qs.values('employee_id', 'valid', 'worker_category_id'):
        out[str(a['employee_id'])].append({'valid': a['valid'], 'category': _s(a['worker_category_id'])})
    return out


def _s(v) -> str | None:
    return None if v is None else str(v)


def _covering(assignments: list[dict], day: date) -> dict | None:
    for a in assignments:
        v = a['valid']
        if v.lower <= day and (v.upper is None or day < v.upper):
            return a
    return None


def price(company_id: str, *, contractor_id: str | None, frm, to) -> dict:
    """
    {'lines': [line body for the payment, with 'employeeId' and 'origin': 'attendance'], 'serviceCharge',
     'summary': {'workers', 'days', 'hours', 'otHours', 'amount', 'unpriced': [names]}, 'issues': [...]}
    """
    frm, to = _d(frm), _d(to)
    assignments = _assignments(company_id, contractor_id, frm, to)
    issues: list[dict] = []
    if not assignments:
        return {'lines': [], 'serviceCharge': Decimal(0), 'issues': issues,
                'summary': {'workers': 0, 'days': '0', 'hours': '0', 'otHours': '0', 'amount': '0.00', 'unpriced': []}}
    names = {str(e['id']): e for e in Employee.objects.for_company(company_id).filter(pk__in=list(assignments))
             .values('id', 'emp_code', 'name_en')}
    book = RateBook(company_id, frm, to)
    days = (latest_days().filter(employee_id__in=list(assignments), local_date__range=(frm, to))
            .values('employee_id', 'local_date', 'status', 'worked_min', 'ot_min', 'locked_at'))
    # (employee, rate id) -> totals
    acc: dict[tuple[str, str], dict] = {}
    unpriced: dict[str, Decimal] = defaultdict(Decimal)
    job_rated: set[str] = set()
    unlocked = incomplete = 0
    for d in days:
        eid = str(d['employee_id'])
        a = _covering(assignments[eid], d['local_date'])
        if a is None:
            continue
        units = day_units(d['status'], d['worked_min'] or 0)
        normal = Decimal(max(0, (d['worked_min'] or 0) - (d['ot_min'] or 0))) / 60
        ot = Decimal(d['ot_min'] or 0) / 60
        if not (units or normal or ot):
            continue
        unlocked += d['locked_at'] is None
        incomplete += d['status'] == Day.INCOMPLETE
        r = book.rate(contractor_id=contractor_id, category_id=a['category'], employee_id=eid, day=d['local_date'])
        if r is None:
            unpriced[eid] += units
            continue
        if r['basis'] == 'job':
            job_rated.add(eid)
            continue
        t = acc.setdefault((eid, r['id']), {'rate': r, 'days': Decimal(0), 'hours': Decimal(0), 'ot': Decimal(0),
                                            'first': d['local_date']})
        t['days'] += units
        t['hours'] += normal
        t['ot'] += ot
        t['first'] = min(t['first'], d['local_date'])

    lines, sc_total = [], Decimal(0)
    tot_days = tot_hours = tot_ot = amount_total = Decimal(0)
    per_emp = defaultdict(int)
    for (eid, _), t in acc.items():
        per_emp[eid] += 1
    no_ot_rate: set[str] = set()
    for (eid, _), t in sorted(acc.items(), key=lambda kv: (names[kv[0][0]]['emp_code'], kv[1]['first'])):
        r, e = t['rate'], names[eid]
        qty = q2(t['days'] if r['basis'] == 'day' else t['hours'])
        ot_hours = q2(t['ot'])
        ot_rate = r['ot_rate']
        if ot_hours and ot_rate is None:
            no_ot_rate.add(e['name_en'])
        amount = q2(qty * D(r['rate']) + (ot_hours * D(ot_rate) if ot_rate is not None else 0))
        sc_total += amount * D(r['service_charge_pct'] or 0) / 100
        desc = f"{e['name_en']} ({e['emp_code']})"
        if per_emp[eid] > 1:
            desc += f", from {t['first'].isoformat()}"
        lines.append({'employeeId': eid, 'description': desc, 'quantity': str(qty), 'unit': UNIT[r['basis']],
                      'rate': str(q2(r['rate'])), 'otHours': str(ot_hours), 'otRate': None if ot_rate is None else str(q2(ot_rate)),
                      'amount': str(amount), 'origin': 'attendance'})
        tot_days += t['days']
        tot_hours += t['hours']
        tot_ot += t['ot']
        amount_total += amount

    unpriced_names = sorted(f"{names[e]['name_en']} ({names[e]['emp_code']})" for e in unpriced)
    if unpriced_names:
        issues.append({'level': 'warn', 'code': 'no_rate',
                       'message': f"No agreed rate covers some days of {', '.join(unpriced_names)}; those days are not "
                                  'billed. Add the rate in Agreed rates, then refresh from attendance.'})
    if job_rated:
        issues.append({'level': 'warn', 'code': 'job_rate',
                       'message': 'Some workers have a per-job rate, which attendance cannot price; add their jobs as lines.'})
    if no_ot_rate:
        issues.append({'level': 'warn', 'code': 'no_ot_rate',
                       'message': f"Overtime of {', '.join(sorted(no_ot_rate))} is not paid: their rate has no overtime rate."})
    if unlocked:
        issues.append({'level': 'warn', 'code': 'attendance_unlocked',
                       'message': f'{unlocked} of the attendance days are not locked yet, so they may still change.'})
    if incomplete:
        issues.append({'level': 'warn', 'code': 'attendance_incomplete',
                       'message': f'{incomplete} days have a missing punch and were counted as full days.'})
    issues.extend(minimum_wage_issues({r['rate']['id']: r['rate'] for r in acc.values()}.values(), to))
    return {'lines': lines, 'serviceCharge': q2(sc_total), 'issues': issues,
            'summary': {'workers': len({e for e, _ in acc} | set(unpriced)), 'days': str(q2(tot_days)),
                        'hours': str(q2(tot_hours)), 'otHours': str(q2(tot_ot)), 'amount': str(q2(amount_total)),
                        'unpriced': unpriced_names}}


def minimum_wage_issues(rates, on) -> list[dict]:
    """A warning for each day or hour rate below the approved minimum wage in force on `on` (min_wage 'daily' and
    'hourly'). The principal employer answers for contract labour being paid at least the minimum."""
    rule = approved_value('min_wage', on) or {}
    out = []
    for basis, key in (('day', 'daily'), ('hour', 'hourly')):
        floor = rule.get(key)
        if floor is None:
            continue
        low = sorted({str(q2(r['rate'])) for r in rates if r['basis'] == basis and D(r['rate']) < D(floor)})
        if low:
            out.append({'level': 'warn', 'code': 'below_minimum_wage',
                        'message': f"A {basis} rate ({', '.join(low)}) is below the minimum wage of {q2(floor)} per {basis}."})
    return out
