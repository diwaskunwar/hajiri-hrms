"""
Shift and night allowances: the company's own rules, paid by pay runs as payslip
lines. Nothing here is a legal value: no rule ships with Hajiri, and every amount or rate is the company's entry.

- A shift rule pays, for each day worked (an attendance day with worked minutes) on one of its shifts, its amount, or
  its rate times the day's wage.
- A night rule pays, per hour worked inside the attendance policy's night window (Settings > Attendance: the window
  the overtime night premium uses), its amount, or its rate times the hourly wage. Night minutes are the time between
  the day's first in and last out inside the window (breaks are not taken off). Minutes on which the run already pays
  the overtime night premium are left out, so no minute earns both. With the night window off, no night allowance is
  paid and pre-flight says so.
- The hourly wage and the day's wage are those overtime uses (hajiri/payroll/runs.py `wage_rates`).
- A rule limited to worker categories applies on the days the person's dated assignment is in one of them.
- Rules are dated, and a day is paid by the rules in force on it. A rule is not edited: end it and add another, so
  pay runs already calculated keep their explanation. A rule that no payslip used may be deleted.

Public interface:
- list_rules(user) / create_rule(user, body) / end_rule(user, rule_id, body) / delete_rule(user, rule_id)
- night_window(company_id) -> (start 'HH:MM', end 'HH:MM') | None
- rules_in_force(company_id, start, end) -> list[dict]
- for_payslip(company_id, rules, employee_id, start, end, *, hourly, day, night_ot, components) -> dict | None
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.backends.postgresql.psycopg_any import DateRange

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser
from hajiri.core.clock import NPT
from hajiri.core.errors import BadRequestError, ConflictError, NotFoundError
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.db.models import AllowanceRule, EmployeeAssignment, Payslip, SalaryComponent, Shift, WorkerCategory

from .serializers import AllowanceEndIn, AllowanceRuleIn

COLS = ('id', 'code', 'name', 'kind', 'shift_ids', 'category_ids', 'amount', 'rate', 'taxable', 'valid', 'note', 'created_at')
# Payslip lines the engine or other modules work out themselves; an allowance is paid as a line of its own.
RESERVED = frozenset({'BASIC', 'OT', 'FESTIVAL', 'LEAVE_ENCASH', 'SSF_EE', 'SSF_ER', 'PF_EE', 'PF_ER', 'GRATUITY', 'CIT',
                      'GROSS', 'TAXABLE', 'TDS', 'LOAN', 'ROUNDING', 'BONUS', 'ARREARS', 'NOTICE_PAY', 'NOTICE_DEDUCTION',
                      'ABSENCE', 'ADVANCE', 'EXP_REIMB', 'TRAVEL_ADV', 'EXP_RECOVERY'})
SORT_ORDER = 55     # after overtime (50), before the festival allowance (60)


def _payroll(user: AuthUser) -> str:
    from hajiri.payroll.services import _cid, require_payroll
    require_payroll(user)
    return _cid(user)


def _last_day(r) -> str | None:
    return None if r.upper is None else (r.upper - timedelta(days=1)).isoformat()


def _out(r: dict) -> dict:
    return {'id': str(r['id']), 'code': r['code'], 'name': r['name'], 'kind': r['kind'],
            'shiftIds': [str(s) for s in r['shift_ids']], 'categoryIds': [str(c) for c in r['category_ids']],
            'amount': None if r['amount'] is None else f"{r['amount']:.2f}",
            'rate': None if r['rate'] is None else f"{r['rate'].normalize():f}", 'taxable': r['taxable'],
            'from': r['valid'].lower.isoformat(), 'to': _last_day(r['valid']), 'note': r['note'], 'createdAt': r['created_at']}


def list_rules(user: AuthUser) -> dict:
    cid = _payroll(user)
    rows = AllowanceRule.objects.for_company(cid).order_by('kind', 'code', 'valid__startswith').values(*COLS)
    window = night_window(cid)
    return {'rules': [_out(r) for r in rows],
            'nightWindow': {'from': window[0], 'to': window[1]} if window else None}


def create_rule(user: AuthUser, body: dict) -> dict:
    cid = _payroll(user)
    b = plain(validate(AllowanceRuleIn, body))
    if b['code'] in RESERVED:
        raise BadRequestError(f"{b['code']} is a payslip line Hajiri works out itself; pay the allowance as a line of its own, "
                              'such as SHIFT_ALW or NIGHT_ALW')
    amount = Decimal(b['amount']) if b.get('amount') else None
    rate = Decimal(b['rate']) if b.get('rate') else None
    if (amount is None) == (rate is None):
        raise BadRequestError('give either an amount or a rate')
    if not (amount or rate) > 0:
        raise BadRequestError('the amount or rate must be more than 0')
    taxable = b.get('taxable', True)
    if AllowanceRule.objects.for_company(cid).filter(code=b['code']).exclude(taxable=taxable).exists():
        raise BadRequestError(f"other rules paid as {b['code']} are {'not ' if taxable else ''}taxable; one payslip line is "
                              'taxed one way, so use another code')
    shift_ids = list(dict.fromkeys(str(s) for s in b.get('shiftIds') or []))
    category_ids = list(dict.fromkeys(str(c) for c in b.get('categoryIds') or []))
    if b['kind'] == AllowanceRule.Kind.SHIFT and not shift_ids:
        raise BadRequestError('a shift allowance needs at least one shift')
    if b['kind'] == AllowanceRule.Kind.NIGHT and shift_ids:
        raise BadRequestError('a night allowance is paid for night hours on any shift; leave the shifts out')
    if shift_ids and Shift.objects.for_company(cid).filter(pk__in=shift_ids).count() != len(shift_ids):
        raise NotFoundError('shift not found')
    if category_ids and WorkerCategory.objects.for_company(cid).filter(pk__in=category_ids).count() != len(category_ids):
        raise NotFoundError('worker category not found')
    start = date.fromisoformat(b['from'])
    end = date.fromisoformat(b['to']) if b.get('to') else None
    if end and end < start:
        raise BadRequestError('the last day is before the first')
    with transaction.atomic():
        r = AllowanceRule.objects.create(
            company_id=cid, code=b['code'], name=b['name'], kind=b['kind'], shift_ids=shift_ids, category_ids=category_ids,
            amount=amount, rate=rate, taxable=taxable,
            valid=DateRange(start, end + timedelta(days=1) if end else None, '[)'), note=b.get('note') or None,
            created_by_id=user.id)
        audit('create', 'allowance_rule', actor_id=user.id, row_id=str(r.pk),
              after={**b, 'shiftIds': shift_ids, 'categoryIds': category_ids})
    return {'rule': _out(AllowanceRule.objects.for_company(cid).filter(pk=r.pk).values(*COLS).get())}


def _rule(cid: str, rule_id: str):
    r = AllowanceRule.objects.for_company(cid).select_for_update().filter(pk=parse_uuid(rule_id)).first()
    if r is None:
        raise NotFoundError('allowance rule not found')
    return r


def end_rule(user: AuthUser, rule_id: str, body: dict) -> dict:
    """The rule's last day (on or after its first). A later rule takes over from the next day if HR adds one."""
    cid = _payroll(user)
    b = plain(validate(AllowanceEndIn, body))
    last = date.fromisoformat(b['to'])
    with transaction.atomic():
        r = _rule(cid, rule_id)
        if last < r.valid.lower:
            raise BadRequestError(f'the rule starts on {r.valid.lower.isoformat()}; delete it instead')
        before = _last_day(r.valid)
        AllowanceRule.objects.for_company(cid).filter(pk=r.pk).update(valid=DateRange(r.valid.lower, last + timedelta(days=1), '[)'))
        audit('update', 'allowance_rule', actor_id=user.id, row_id=str(r.pk), before={'to': before}, after={'to': last.isoformat()})
    return {'rule': _out(AllowanceRule.objects.for_company(cid).filter(pk=r.pk).values(*COLS).get())}


def delete_rule(user: AuthUser, rule_id: str) -> dict:
    """Only a rule no payslip used; one that paid someone is ended instead, so its payslips keep their explanation."""
    cid = _payroll(user)
    with transaction.atomic():
        r = _rule(cid, rule_id)
        if Payslip.objects.for_company(cid).filter(inputs_snapshot__allowances__contains=[{'ruleId': str(r.pk)}]).exists():
            raise ConflictError('payslips already pay this allowance; end it on a date instead')
        AllowanceRule.objects.for_company(cid).filter(pk=r.pk).delete()
        audit('delete', 'allowance_rule', actor_id=user.id, row_id=str(r.pk), before={'code': r.code, 'name': r.name})
    return {'ok': True}


# ---------------------------------------------------------------- pay runs

def night_window(company_id: str) -> tuple[str, str] | None:
    """The attendance policy's night window when it is on (the same window the overtime night premium uses)."""
    from hajiri.attendance.repo import attendance_policy
    from hajiri.attendance.service import policy_from_settings
    ot = policy_from_settings(attendance_policy(company_id)).ot
    return (ot.night_window_start, ot.night_window_end) if ot.night_window_enabled else None


def rules_in_force(company_id: str, start: date, end: date) -> list[dict]:
    """Rules in force on any day of [start, end]."""
    return list(AllowanceRule.objects.for_company(company_id).filter(valid__overlap=DateRange(start, end, '[]'))
                .order_by('kind', 'code', 'valid__startswith').values(*COLS))


def _hhmm(s: str) -> time:
    h, m = s.split(':')
    return time(int(h), int(m))


def night_minutes(local_date: date, first_in: datetime | None, last_out: datetime | None, window: tuple[str, str]) -> int:
    """Minutes of [first in, last out] inside the night window that starts the evening before, on, or after the day
    (a window that ends at or before its start runs past midnight)."""
    if not first_in or not last_out or last_out <= first_in:
        return 0
    start, end = _hhmm(window[0]), _hhmm(window[1])
    total = 0
    for offset in (-1, 0, 1):
        d = local_date + timedelta(days=offset)
        lo = datetime.combine(d, start, NPT)
        hi = datetime.combine(d + timedelta(days=1) if end <= start else d, end, NPT)
        overlap = (min(hi, last_out) - max(lo, first_in)).total_seconds()
        if overlap > 0:
            total += int(overlap // 60)
    return total


def _categories(company_id: str, employee_id: str, start: date, end: date) -> list[tuple]:
    return list(EmployeeAssignment.objects.for_company(company_id)
                .filter(employee_id=employee_id, valid__overlap=DateRange(start, end, '[]'))
                .values_list('valid', 'worker_category_id'))


def _category_on(spans: list[tuple], d: date) -> str | None:
    for valid, category in spans:
        if (valid.lower is None or valid.lower <= d) and (valid.upper is None or d < valid.upper):
            return str(category) if category else None
    return None


def _money(v: Decimal) -> str:
    return f'{v.quantize(Decimal("0.01")):.2f}'


def _component(company_id: str, code: str, rule: dict, components: list[dict]) -> dict | None:
    """The payslip line an allowance is paid as; refused when the person's salary structure has that code (its
    formula or proration would change what the rule pays)."""
    if any(c['code'] == code for c in components):
        raise BadRequestError(f"allowance rule {rule['name']} is paid as {code}, which is also a component of a salary "
                              'structure in use; give the rule a code of its own')
    named = (SalaryComponent.objects.for_company(company_id).filter(code=code).values('name_en', 'name_ne').first()) or {}
    return {'code': code, 'type': 'earning', 'nameEn': named.get('name_en') or rule['name'], 'nameNe': named.get('name_ne'),
            'formula': None, 'condition': None, 'dependsOnPaymentDays': False, 'taxable': rule['taxable'], 'statutory': False,
            'rounding': 'paisa', 'sortOrder': SORT_ORDER}


def for_payslip(company_id: str, rules: list[dict], employee_id: str, start: str, end: str, *, hourly: Decimal,
                day: Decimal, night_ot: dict[str, int], components: list[dict]) -> dict | None:
    """
    The allowances of one person for the days [start, end] (ISO): {'inputs', 'components' (the structure plus a line
    per allowance code), 'explain', 'detail' (per rule: days or night minutes and amount, kept in the payslip)}. None
    when nothing is due. `night_ot` is {date: minutes} on which the run pays the overtime night premium.
    """
    from hajiri.payroll.queries import latest_days
    if not rules:
        return None
    lo, hi = date.fromisoformat(start), date.fromisoformat(end)
    window = night_window(company_id)
    days = list(latest_days().filter(employee_id=employee_id, local_date__range=(lo, hi), worked_min__gt=0)
                .values('local_date', 'shift_id', 'first_in', 'last_out'))
    if not days:
        return None
    spans = _categories(company_id, employee_id, lo, hi) if any(r['category_ids'] for r in rules) else []
    detail, explain, totals = [], [], {}
    for rule in rules:
        shifts = {str(s) for s in rule['shift_ids']}
        cats = {str(c) for c in rule['category_ids']}
        units = 0
        for d in days:
            on = d['local_date']
            if not ((rule['valid'].lower is None or rule['valid'].lower <= on) and (rule['valid'].upper is None or on < rule['valid'].upper)):
                continue
            if cats and _category_on(spans, on) not in cats:
                continue
            if rule['kind'] == AllowanceRule.Kind.SHIFT:
                units += 1 if d['shift_id'] and str(d['shift_id']) in shifts else 0
            elif window:
                units += max(0, night_minutes(on, d['first_in'], d['last_out'], window) - int(night_ot.get(on.isoformat(), 0)))
        if not units:
            continue
        if rule['kind'] == AllowanceRule.Kind.SHIFT:
            each = rule['amount'] if rule['amount'] is not None else rule['rate'] * day
            amount = (Decimal(units) * each).quantize(Decimal('0.01'))
            how = (f"{units} shift(s) × {_money(rule['amount'])}" if rule['amount'] is not None
                   else f"{units} shift(s) × {rule['rate'].normalize():f} of the day's wage {_money(day)}")
        else:
            hours = Decimal(units) / Decimal(60)
            each = rule['amount'] if rule['amount'] is not None else rule['rate'] * hourly
            amount = (hours * each).quantize(Decimal('0.01'))
            how = (f"{_money(hours)} night hour(s) × {_money(rule['amount'])}" if rule['amount'] is not None
                   else f"{_money(hours)} night hour(s) × {rule['rate'].normalize():f} of the hourly wage {_money(hourly)}")
        if amount <= 0:
            continue
        totals[rule['code']] = totals.get(rule['code'], Decimal(0)) + amount
        detail.append({'ruleId': str(rule['id']), 'code': rule['code'], 'kind': rule['kind'],
                       'units': units, 'unit': 'shifts' if rule['kind'] == AllowanceRule.Kind.SHIFT else 'minutes',
                       'amount': _money(amount)})
        explain.append({'code': rule['code'], 'text': f"{rule['name']}: {how} = {_money(amount)} (company allowance rule)"})
    if not totals:
        return None
    by_code = {}
    for rule in rules:
        if rule['code'] in totals and rule['code'] not in by_code:
            by_code[rule['code']] = _component(company_id, rule['code'], rule, components)
    return {'inputs': [{'code': code, 'amount': _money(v), 'note': 'allowance rules'} for code, v in totals.items()],
            'components': [*components, *by_code.values()], 'explain': explain, 'detail': detail}
