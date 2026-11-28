"""The work week: company-wide first, then per branch, then per person.

* Company defaults (setting `workforce.defaults`): the weekly days off and the shift a new employee starts with, and
  optional overrides per branch (a factory may rest on Sunday while the head office rests on Saturday). New employees
  added by hand, by import or from hiring get their branch's defaults, else the company's (`defaults_for`).
* Each person keeps their own weekly days off and shift (Employee.weekly_off_days, ShiftAssignment), changed on their
  record, by roster, by rotation pattern, or for a whole group at once here (`apply`).
* `overview` shows who is on which pattern, and who differs from their branch's default.

A change made here works like an HR edit of each record: weekly days off take effect at once and go to each
employee's field history; a new shift starts today (effective-dated). Days already counted can be recounted from a
chosen date (only days not locked for payroll are changed by a recount).
"""
from __future__ import annotations

from collections import Counter
from datetime import date

from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.db.models.functions import Now
from rest_framework import serializers

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, company_id_of, has_role
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError, ForbiddenError
from hajiri.core.validation import IsoDateField, plain, validate
from hajiri.db.models import Branch, Employee, EmployeeAssignment, Shift, ShiftAssignment

SETTING = 'workforce.defaults'
DAY_NAMES = ('Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday')
MAX_PEOPLE = 5000


def _hr(user: AuthUser) -> str:
    if not has_role(user, 'hr', 'attendance_admin'):
        raise ForbiddenError('requires role hr')
    return company_id_of(user)


def _days(v) -> list[int]:
    return sorted({int(d) for d in (v or []) if 0 <= int(d) <= 6})


def days_label(days) -> str:
    d = _days(days)
    return ', '.join(DAY_NAMES[i] for i in d) if d else 'No weekly day off'


# ---------------------------------------------------------------- defaults

def _stored(company_id: str) -> dict:
    from hajiri.company_settings.service import get_setting, parse_setting
    return get_setting(company_id, SETTING) or parse_setting(SETTING, {})


def defaults_for(company_id: str, branch_id: str | None = None) -> dict:
    """{'weeklyOffDays', 'shiftId'} a new employee in this branch starts with."""
    s = _stored(company_id)
    out = {'weeklyOffDays': _days(s.get('weeklyOffDays', [6])), 'shiftId': s.get('defaultShiftId')}
    b = (s.get('branches') or {}).get(str(branch_id)) if branch_id else None
    if b:
        if b.get('weeklyOffDays') is not None:
            out['weeklyOffDays'] = _days(b['weeklyOffDays'])
        if b.get('defaultShiftId'):
            out['shiftId'] = b['defaultShiftId']
    return out


def check_defaults(company_id: str, value: dict) -> None:
    """The shift and branch ids in a defaults setting belong to this company."""
    shifts = {value.get('defaultShiftId')} | {b.get('defaultShiftId') for b in (value.get('branches') or {}).values()}
    shifts.discard(None)
    if shifts and Shift.objects.for_company(company_id).filter(pk__in=shifts).count() != len(shifts):
        raise BadRequestError('a default shift is not one of this company\'s shifts')
    branches = set((value.get('branches') or {}).keys())
    if branches and Branch.objects.for_company(company_id).filter(pk__in=branches).count() != len(branches):
        raise BadRequestError('a branch is not one of this company\'s branches')


# ---------------------------------------------------------------- who is on what

def _people(company_id: str, today: date):
    place = EmployeeAssignment.objects.for_company(company_id).filter(employee=OuterRef('pk'), valid__contains=today)
    shift = ShiftAssignment.objects.for_company(company_id).filter(employee=OuterRef('pk'), valid__contains=today)
    return (Employee.objects.for_company(company_id).filter(exit_date__isnull=True)
            .annotate(branch_id=Subquery(place.values('branch_id')[:1]), org_unit_id=Subquery(place.values('org_unit_id')[:1]),
                      shift_id=Subquery(shift.values('shift_id')[:1])))


def overview(user: AuthUser) -> dict:
    cid = _hr(user)
    today = npt_today()
    rows = list(_people(cid, today).order_by('emp_code').values('id', 'emp_code', 'name_en', 'weekly_off_days', 'branch_id',
                                                                 'org_unit_id', 'shift_id'))
    shifts = dict(Shift.objects.for_company(cid).values_list('id', 'name_en'))
    shifts = {str(k): v for k, v in shifts.items()}
    branches = {str(k): v for k, v in Branch.objects.for_company(cid).values_list('id', 'name_en')}
    patterns, by_shift, differs = Counter(), Counter(), []
    for r in rows:
        days = _days(r['weekly_off_days'])
        patterns[tuple(days)] += 1
        by_shift[str(r['shift_id']) if r['shift_id'] else None] += 1
        d = defaults_for(cid, str(r['branch_id']) if r['branch_id'] else None)
        own_shift = str(r['shift_id']) if r['shift_id'] else None
        why = []
        if days != d['weeklyOffDays']:
            why.append(f'Days off: {days_label(days)}')
        if d['shiftId'] and own_shift != str(d['shiftId']):
            why.append(f"Shift: {shifts.get(own_shift, 'None')}")
        if why:
            differs.append({'id': str(r['id']), 'empCode': r['emp_code'], 'name': r['name_en'],
                            'branch': branches.get(str(r['branch_id'])), 'differences': why})
    return {
        'defaults': _stored(cid),
        'people': len(rows),
        'patterns': [{'weeklyOffDays': list(k), 'label': days_label(k), 'count': n} for k, n in patterns.most_common()],
        'shifts': [{'shiftId': k, 'name': shifts.get(k, 'No shift') if k else 'No shift', 'count': n} for k, n in by_shift.most_common()],
        'differs': differs[:500],
        'differsCount': len(differs),
    }


# ---------------------------------------------------------------- change a group

class ApplyIn(serializers.Serializer):
    everyone = serializers.BooleanField(default=False)
    branchIds = serializers.ListField(child=serializers.UUIDField(), required=False, default=list, max_length=200)
    orgUnitIds = serializers.ListField(child=serializers.UUIDField(), required=False, default=list, max_length=500)
    employeeIds = serializers.ListField(child=serializers.UUIDField(), required=False, default=list, max_length=MAX_PEOPLE)
    onlyWithDays = serializers.ListField(child=serializers.IntegerField(min_value=0, max_value=6), required=False, allow_null=True,
                                         default=None, max_length=7)
    weeklyOffDays = serializers.ListField(child=serializers.IntegerField(min_value=0, max_value=6), required=False, allow_null=True,
                                          default=None, max_length=7)
    shiftId = serializers.UUIDField(required=False, allow_null=True, default=None)
    recountFrom = IsoDateField(required=False, allow_null=True, default=None)
    dryRun = serializers.BooleanField(default=True)


def apply(user: AuthUser, body: dict) -> dict:
    """Give a group the same weekly days off and/or shift. With dryRun (the default) nothing is written: the answer
    says how many people would change and names the first few."""
    from hajiri.people.history import record_field_changes
    cid = _hr(user)
    b = plain(validate(ApplyIn, body))
    if b['weeklyOffDays'] is None and not b['shiftId']:
        raise BadRequestError('choose weekly days off, a shift, or both')
    if not (b['everyone'] or b['branchIds'] or b['orgUnitIds'] or b['employeeIds']):
        raise BadRequestError('choose who: everyone, branches, departments or people')
    if b['shiftId'] and not Shift.objects.for_company(cid).filter(pk=b['shiftId']).exists():
        raise BadRequestError('that shift is not one of this company\'s shifts')
    today = npt_today()
    qs = _people(cid, today)
    if b['branchIds']:
        qs = qs.filter(branch_id__in=b['branchIds'])
    if b['orgUnitIds']:
        qs = qs.filter(org_unit_id__in=b['orgUnitIds'])
    if b['employeeIds']:
        qs = qs.filter(pk__in=b['employeeIds'])
    rows = list(qs.order_by('emp_code').values('id', 'name_en', 'weekly_off_days', 'shift_id')[:MAX_PEOPLE + 1])
    if len(rows) > MAX_PEOPLE:
        raise BadRequestError(f'at most {MAX_PEOPLE} people at once; narrow the group')
    if b['onlyWithDays'] is not None:
        only = _days(b['onlyWithDays'])
        rows = [r for r in rows if _days(r['weekly_off_days']) == only]
    new_days = _days(b['weeklyOffDays']) if b['weeklyOffDays'] is not None else None
    new_shift = str(b['shiftId']) if b['shiftId'] else None
    changes = []
    for r in rows:
        days_change = new_days is not None and _days(r['weekly_off_days']) != new_days
        shift_change = new_shift is not None and str(r['shift_id'] or '') != new_shift
        if days_change or shift_change:
            changes.append((r, days_change, shift_change))
    recount = date.fromisoformat(str(b['recountFrom'])) if b['recountFrom'] else None
    if recount and (recount > today or (today - recount).days > 62):
        raise BadRequestError('recount from a date in the last 62 days')
    summary = {'matched': len(rows), 'changing': len(changes), 'names': [r['name_en'] for r, _, _ in changes[:8]]}
    if b['dryRun'] or not changes:
        return {**summary, 'applied': False}

    from hajiri.employees.service import _move_shift
    names = {str(k): v for k, v in Shift.objects.for_company(cid).values_list('id', 'name_en')}
    shift_name = names.get(new_shift) if new_shift else None
    with transaction.atomic():
        day_ids = [r['id'] for r, d, _ in changes if d]
        if day_ids:
            Employee.objects.for_company(cid).filter(pk__in=day_ids).update(weekly_off_days=new_days, updated_at=Now())
        for r, d, s in changes:
            hist = []
            if d:
                hist.append({'field': 'weekly_off_days', 'label': 'Weekly days off', 'from': days_label(r['weekly_off_days']),
                             'to': days_label(new_days)})
            if s:
                _move_shift(str(r['id']), new_shift, today)
                hist.append({'field': 'shift', 'label': 'Shift', 'from': names.get(str(r['shift_id'])) if r['shift_id'] else None,
                             'to': shift_name})
            record_field_changes(company_id=cid, employee_id=str(r['id']), changes=hist, source='hr_edit', actor_id=user.id)
        audit('bulk_update', 'employee', actor_id=user.id, row_id=None,
              after={'workWeek': {'people': len(changes), 'weeklyOffDays': new_days, 'shiftId': new_shift,
                                  'recountFrom': recount.isoformat() if recount else None}})
        queued = 0
        if recount:
            from hajiri.attendance.service import date_range, enqueue_recompute
            dates = date_range(recount, today)
            pairs = [(str(r['id']), d) for r, _, _ in changes for d in dates]
            enqueue_recompute(pairs, 'manual')
            queued = len(pairs)
    return {**summary, 'applied': True, 'recountQueued': queued}
