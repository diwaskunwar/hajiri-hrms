"""
Corrections of BS month lengths and their provenance. The calendar is shared by every company on the install, so only a
platform administrator proposes a
correction and a second one approves it:

1. propose(): the change (lengths, status, source) is checked (12 months of 29 to 32 days, 365 or 366 days a year,
   an official month names its source) and its diff and impact report are worked out before anyone approves it:
   the months whose dates move, the AD days whose BS date changes, payroll periods (unlocked ones are regenerated,
   locked ones only flagged), payslips of locked runs, attendance days, leave requests and holidays on those days.
2. The approval goes through the approval workflow (hajiri/workflow/service.py, signed decisions; the proposer never
   decides it). decided() accepts an approval only from a different platform administrator, and only while the
   calendar is still the one the report was worked out on.
3. apply(): new bs_calendar_month rows (append-only: earlier values stay), the bs_calendar day table rewritten from
   the new lengths, unlocked payroll periods regenerated, unlocked attendance days of the moved dates queued for
   recompute. Nothing locked is rewritten: locked periods, locked attendance days and holidays (stored by AD date)
   are listed in the result and HR and payroll are told. The engine switches to the new lengths when the
   transaction commits (other processes within bs_months.SYNC_SECONDS).
"""
from __future__ import annotations

from datetime import date, timedelta

from django.db import connection, transaction
from django.db.models import F, Q
from django.utils import timezone

from engines.bs_calendar import BS_MONTH_DAYS, BS_MONTH_NAMES_EN, BsRangeError, check_month_days, use_month_days
from hajiri.core import bs_months
from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.core.scoping import as_uuid
from hajiri.db.models import (
    AppUser, AttendanceDay, BsCalendarCorrection, BsCalendarMonth, Holiday, LeaveRequest, PayrollPeriod, PayrollRun, Payslip,
)

OBJECT_TYPE = 'bs_calendar_correction'
Status = BsCalendarCorrection.Status
MonthStatus = BsCalendarMonth.Status
ROW_FIELDS = ('days', 'start_ad', 'status', 'source_ref', 'source_url', 'note')
LIST_CAP = 200          # holidays, periods and months listed in a report (counts are always complete)
NOBODY_ELSE = ('no other platform administrator can approve this correction: a second one must exist (group admin of '
               'the group that holds every company)')


def _label(y: int, m: int) -> str:
    return f'{BS_MONTH_NAMES_EN[m - 1]} {y}'


def require_platform_admin(user: AuthUser) -> None:
    from hajiri.core.companies import is_platform_admin
    if not is_platform_admin(user):
        raise ForbiddenError('the BS calendar is shared by every company on this server: only a platform administrator '
                             '(group admin of the group that holds every company) can correct it')


# ---------------------------------------------------------------- the change and its report

def _current_rows() -> dict[tuple[int, int], dict]:
    """The row in force of every month ({} fields as stored), the shipped values where the table is empty."""
    rows = {(r['bs_year'], r['bs_month']): r for r in bs_months._latest().values('id', 'bs_year', 'bs_month', *ROW_FIELDS,
                                                                                    'verified_at', 'verified_by_id')}
    if rows:
        return rows
    return {(r['bs_year'], r['bs_month']): {**r, 'id': None, 'verified_by_id': None} for r in bs_months.shipped_rows()}


def _normalise(months: list[dict]) -> list[dict]:
    """The proposed months, each once, in order; refuses months outside the table and official months without a source."""
    seen = {}
    for m in months:
        key = (int(m['bsYear']), int(m['bsMonth']))
        if key in seen:
            raise BadRequestError(f'{_label(*key)} is listed twice')
        if key[0] not in BS_MONTH_DAYS:
            raise BadRequestError(f'BS {key[0]} is outside the calendar table ({min(BS_MONTH_DAYS)}-{max(BS_MONTH_DAYS)})')
        out = {'bsYear': key[0], 'bsMonth': key[1]}
        for k in ('days', 'status', 'sourceRef', 'sourceUrl', 'note'):
            if m.get(k) not in (None, ''):
                out[k] = m[k]
        seen[key] = out
    return [seen[k] for k in sorted(seen)]


def _after(current: dict[tuple[int, int], dict], months: list[dict]) -> tuple[dict[int, tuple[int, ...]], dict]:
    """The full length table and the provenance of the changed months after the correction."""
    table = {y: list(v) for y, v in _lengths_of(current).items()}
    prov = {}
    for m in months:
        y, mo = m['bsYear'], m['bsMonth']
        cur = current[(y, mo)]
        if 'days' in m:
            table[y][mo - 1] = int(m['days'])
        status = m.get('status', cur['status'])
        # A source carries over only while the status does; a new length of an official month needs its own source.
        source_ref = m.get('sourceRef', cur['source_ref'] if status == cur['status'] else None)
        if status == MonthStatus.OFFICIAL and not m.get('sourceRef') and (status != cur['status'] or 'days' in m):
            raise BadRequestError(f'{_label(y, mo)}: an official month needs sourceRef (the gazette notice or approved '
                                  'patro that gives this length)')
        if status == MonthStatus.OFFICIAL and not source_ref:
            raise BadRequestError(f'{_label(y, mo)}: an official month needs sourceRef (the gazette notice or approved patro)')
        prov[(y, mo)] = {'status': status, 'source_ref': source_ref,
                         'source_url': m.get('sourceUrl', cur['source_url'] if source_ref == cur['source_ref'] else None),
                         'note': m.get('note', cur['note'] if status == cur['status'] else None)}
    try:
        checked = check_month_days(table)
    except BsRangeError as e:
        raise BadRequestError(f'the corrected calendar is not valid: {e}') from None
    return checked, prov


def _lengths_of(current: dict[tuple[int, int], dict]) -> dict[int, tuple[int, ...]]:
    out: dict[int, list[int]] = {}
    for (y, m), r in current.items():
        out.setdefault(y, [0] * 12)[m - 1] = r['days']
    return {y: tuple(v) for y, v in out.items()}


def _new_rows(current: dict[tuple[int, int], dict], table: dict[int, tuple[int, ...]], prov: dict) -> dict[tuple[int, int], dict]:
    """{(year, month): the row to add} for every month whose length, start or provenance changes."""
    starts = bs_months.month_starts(table)
    out = {}
    for (y, m), cur in current.items():
        new = {'days': table[y][m - 1], 'start_ad': starts[(y, m)],
               **(prov.get((y, m)) or {k: cur[k] for k in ('status', 'source_ref', 'source_url', 'note')})}
        if any(new[k] != cur[k] for k in ROW_FIELDS):
            out[(y, m)] = new
    return out


def _day_labels(table: dict[int, tuple[int, ...]], lo: date, hi: date) -> dict[date, tuple[int, int, int]]:
    """{AD day: (year, month, day)} for the AD days lo..hi under a length table."""
    out = {}
    for (y, m), start in bs_months.month_starts(table).items():
        n = table[y][m - 1]
        if start > hi or start + timedelta(days=n - 1) < lo:
            continue
        for d in range(n):
            ad = start + timedelta(days=d)
            if lo <= ad <= hi:
                out[ad] = (y, m, d + 1)
    return out


def _relabelled(current, table, moved) -> dict | None:
    """The AD days whose BS date changes: {from, to, days} (None when only provenance changes)."""
    if not moved:
        return None
    old_t = _lengths_of(current)
    old_s, new_s = bs_months.month_starts(old_t), bs_months.month_starts(table)
    lo = min(min(old_s[k], new_s[k]) for k in moved)
    hi = max(max(old_s[k] + timedelta(days=old_t[k[0]][k[1] - 1] - 1), new_s[k] + timedelta(days=table[k[0]][k[1] - 1] - 1))
             for k in moved)
    old, new = _day_labels(old_t, lo, hi), _day_labels(table, lo, hi)
    changed = sorted(d for d in set(old) | set(new) if old.get(d) != new.get(d))
    if not changed:
        return None
    return {'from': changed[0].isoformat(), 'to': changed[-1].isoformat(), 'days': len(changed)}


def _locked_period_ids(period_ids) -> set:
    """Periods payroll has locked: attendance locked, or a run that is locked."""
    ids = set(PayrollPeriod.objects.filter(pk__in=period_ids, attendance_locked_at__isnull=False)  # install-wide: the calendar is shared
              .values_list('id', flat=True))
    ids |= set(PayrollRun.objects.filter(period_id__in=period_ids, locked_at__isnull=False)  # install-wide: the calendar is shared
               .exclude(status=PayrollRun.Status.CANCELLED).values_list('period_id', flat=True))
    return ids


def report(months: list[dict]) -> dict:
    """The diff and impact report of a correction, worked out on the calendar as it is now (nothing is changed)."""
    months = _normalise(months)
    current = _current_rows()
    table, prov = _after(current, months)
    rows = _new_rows(current, table, prov)
    if not rows:
        raise BadRequestError('nothing to correct: the months already have these values')
    moved = sorted(k for k, r in rows.items() if (r['days'], r['start_ad']) != (current[k]['days'], current[k]['start_ad']))
    diff = []
    for k in sorted(rows):
        cur, new = current[k], rows[k]
        diff.append({'bsYear': k[0], 'bsMonth': k[1], 'label': _label(*k), 'proposed': k in prov,
                     'before': _side(cur), 'after': _side(new)})
    out = {'baseVersion': bs_months.version(), 'months': months, 'diff': diff[:LIST_CAP], 'monthsChanged': len(diff),
           'lengthsChanged': bool(moved), 'relabelled': _relabelled(current, table, moved),
           'periods': {'unlocked': [], 'locked': [], 'unlockedTotal': 0, 'lockedTotal': 0}, 'payslips': 0,
           'attendanceDays': {'unlocked': 0, 'locked': 0}, 'leaveRequests': 0, 'holidays': [], 'holidaysTotal': 0}
    if moved:
        out.update(_impact(current, table, moved, out['relabelled']))
    return out


def _side(r: dict) -> dict:
    start = r['start_ad']
    return {'days': r['days'], 'startAd': start.isoformat(), 'endAd': (start + timedelta(days=r['days'] - 1)).isoformat(),
            'status': str(r['status']), 'sourceRef': r['source_ref'], 'sourceUrl': r['source_url'], 'note': r['note']}


def _impact(current, table, moved, relabelled) -> dict:
    starts = bs_months.month_starts(table)
    q = Q()
    for y, m in moved:
        q |= Q(bs_year=y, bs_month=m)
    periods = list(PayrollPeriod.objects.filter(q).order_by('bs_year', 'bs_month', 'company__code')  # install-wide: the calendar is shared
                   .values('id', 'company_id', 'bs_year', 'bs_month', 'start_ad', 'end_ad', 'days', company_code=F('company__code')))
    locked = _locked_period_ids([p['id'] for p in periods])
    out = {'unlocked': [], 'locked': []}
    for p in periods:
        y, m = p['bs_year'], p['bs_month']
        n = table[y][m - 1]
        after = {'startAd': starts[(y, m)].isoformat(), 'endAd': (starts[(y, m)] + timedelta(days=n - 1)).isoformat(), 'days': n}
        out['locked' if p['id'] in locked else 'unlocked'].append({
            'periodId': str(p['id']), 'companyId': str(p['company_id']), 'companyCode': p['company_code'], 'bsYear': y,
            'bsMonth': m, 'label': _label(y, m), 'before': {'startAd': p['start_ad'].isoformat(), 'endAd': p['end_ad'].isoformat(),
                                                             'days': p['days']}, 'after': after})
    payslips = Payslip.objects.filter(run__period_id__in=list(locked), run__locked_at__isnull=False).count()  # install-wide
    impact = {'periods': {'unlocked': out['unlocked'][:LIST_CAP], 'locked': out['locked'][:LIST_CAP],
                          'unlockedTotal': len(out['unlocked']), 'lockedTotal': len(out['locked'])}, 'payslips': payslips}
    if relabelled:
        lo, hi = date.fromisoformat(relabelled['from']), date.fromisoformat(relabelled['to'])
        days = AttendanceDay.objects.filter(local_date__range=(lo, hi))  # install-wide: the calendar is shared
        impact['attendanceDays'] = {'unlocked': days.filter(locked_at__isnull=True).count(),
                                    'locked': days.filter(locked_at__isnull=False).count()}
        impact['leaveRequests'] = LeaveRequest.objects.filter(from_date__lte=hi, to_date__gte=lo).count()  # install-wide
        impact['holidaysTotal'], impact['holidays'] = _holidays(current, table, relabelled)
    return impact


def _holidays(current, table, relabelled) -> tuple[int, list[dict]]:
    """Holidays on the days whose BS date changes (every company): they stay on their AD date, HR moves any that
    follow a BS date. (total, the first LIST_CAP)."""
    lo, hi = date.fromisoformat(relabelled['from']), date.fromisoformat(relabelled['to'])
    old, new = _day_labels(_lengths_of(current), lo, hi), _day_labels(table, lo, hi)
    hol = list(Holiday.objects.filter(local_date__range=(lo, hi))  # install-wide: the calendar is shared
               .order_by('local_date', 'company__code')
               .values('id', 'company_id', 'local_date', 'name_en', 'bs_date', company_code=F('company__code')))
    return len(hol), [{'holidayId': str(h['id']), 'companyId': str(h['company_id']), 'companyCode': h['company_code'],
                       'nameEn': h['name_en'], 'localDate': h['local_date'].isoformat(), 'bsDate': h['bs_date'],
                       'bsBefore': _fmt(old.get(h['local_date'])), 'bsAfter': _fmt(new.get(h['local_date']))}
                      for h in hol[:LIST_CAP]]


def _fmt(b) -> str | None:
    return f'{b[0]}-{b[1]:02d}-{b[2]:02d}' if b else None


# ---------------------------------------------------------------- proposing, deciding, withdrawing

def preview(user: AuthUser, body: dict) -> dict:
    """POST /shifts/bs-calendar/corrections/preview: the report, nothing saved."""
    require_platform_admin(user)
    return {'report': report(body['months'])}


def propose(user: AuthUser, body: dict) -> dict:
    """POST /shifts/bs-calendar/corrections {months, reason}: save the correction with its report and open its
    approval (a second platform administrator decides it in Approvals)."""
    from hajiri.core.companies import platform_admin_ids
    from hajiri.workflow.service import start_workflow
    require_platform_admin(user)
    if not [u for u in platform_admin_ids() if u != str(user.id)]:
        raise ConflictError(NOBODY_ELSE)
    with transaction.atomic():
        _lock()
        if BsCalendarCorrection.objects.filter(status=Status.PENDING).exists():  # install-wide: one at a time
            raise ConflictError('another calendar correction is waiting for approval: decide or withdraw it first')
        rep = report(body['months'])
        r = BsCalendarCorrection.objects.create(company_id=user.company_id, months=rep['months'], reason=body['reason'],
                                                report=rep, requested_by_id=user.id)
        inst = start_workflow(company_id=user.company_id, object_type=OBJECT_TYPE, object_id=str(r.id),
                              employee_id=user.employee_id, title='BS calendar correction to approve',
                              body=f"{_what(rep)}. {body['reason']}"[:300])
        r.workflow_instance_id = inst['id']
        r.save(update_fields=['workflow_instance'])
        audit('propose', OBJECT_TYPE, actor_id=user.id, row_id=str(r.id),
              after={'months': rep['months'], 'reason': body['reason'], 'baseVersion': rep['baseVersion'],
                     'lengthsChanged': rep['lengthsChanged'], 'relabelled': rep['relabelled'],
                     'lockedPeriods': rep['periods']['lockedTotal'], 'unlockedPeriods': rep['periods']['unlockedTotal']})
    return {'correction': get(user, str(r.id))['correction']}


def _what(rep: dict) -> str:
    parts = []
    for d in rep['diff']:
        if not d['proposed']:
            continue
        b, a = d['before'], d['after']
        bits = []
        if b['days'] != a['days']:
            bits.append(f"{b['days']} to {a['days']} days")
        if b['status'] != a['status']:
            bits.append(f"{b['status']} to {a['status']}")
        if not bits:
            bits.append('source or note')
        parts.append(f"{d['label']}: {', '.join(bits)}")
    return '; '.join(parts) or 'BS calendar provenance'


def _lock() -> None:
    # Raw SQL: a transaction-scoped advisory lock so that two corrections (or a correction and its approval) never
    # run at the same time; there is no row to lock before the first correction exists.
    with connection.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('hajiri.bs_calendar_correction'))")


def decided(object_id: str, state: str, ctx) -> None:
    """Workflow decision handler (inside the decision's transaction). An approval applies the correction, but only
    from a platform administrator who did not propose it, and only while the calendar is the one the report was
    worked out on; anything else raises and undoes the whole decision. The proposer turning it down withdraws it."""
    from hajiri.core.companies import platform_admin_ids
    _lock()
    r = BsCalendarCorrection.objects.select_for_update().filter(pk=object_id).first()  # the workflow's own object
    if r is None or r.status != Status.PENDING:
        raise ConflictError('this calendar correction was already decided')
    actor, maker = str(ctx.actor_id), str(r.requested_by_id)
    if state == 'approved':
        if actor == maker:
            raise ForbiddenError('a different platform administrator must approve this correction: you proposed it')
        if actor not in platform_admin_ids():
            raise ForbiddenError('only a platform administrator (group admin of the group that holds every company) can '
                                 'approve a BS calendar correction')
        if (r.report or {}).get('baseVersion') != bs_months.version():
            raise ConflictError('the BS calendar changed after this correction was proposed: reject it and propose it '
                                'again, so that its report is worked out on the calendar as it is now')
        r.result = apply(r, actor)
        r.status = Status.APPLIED
    else:
        r.status = Status.CANCELLED if actor == maker else Status.REJECTED
    r.decided_by_id, r.decided_at, r.decision_reason = actor, timezone.now(), ctx.reason
    r.save(update_fields=['status', 'result', 'decided_by', 'decided_at', 'decision_reason'])
    audit(str(r.status), OBJECT_TYPE, actor_id=actor, row_id=str(r.id), after={'reason': ctx.reason, 'result': r.result})
    _tell_maker(r, actor)


def _tell_maker(r: BsCalendarCorrection, actor: str) -> None:
    from hajiri.notifications.service import notify
    if actor == str(r.requested_by_id):
        return
    home = (AppUser.objects.filter(pk=r.requested_by_id)  # the proposer's home company, for their notification
            .values_list('company_id', flat=True).first())
    applied = r.status == Status.APPLIED
    notify(company_id=home and str(home), user_id=str(r.requested_by_id), template=f'{OBJECT_TYPE}.{r.status}',
           title='BS calendar correction applied' if applied else 'BS calendar correction not approved',
           body=(f"{_what(r.report)}: approved and applied." if applied
                 else f"{_what(r.report)}: not approved ({r.decision_reason or 'no reason given'})."),
           payload={'correctionId': str(r.id)})


def apply(r: BsCalendarCorrection, approver: str) -> dict:
    """Write the approved correction (inside the decision's transaction) and return what it did."""
    bs_months.ensure_rows()
    current = _current_rows()
    table, prov = _after(current, r.months)
    rows = _new_rows(current, table, prov)
    now = timezone.now()

    def verified(k, row) -> dict:
        # The approver vouches for the source of the months the correction makes official; a month that only moves
        # keeps who verified it; any other proposed month has no verification.
        if k not in prov:
            return {'verified_at': current[k]['verified_at'], 'verified_by_id': current[k]['verified_by_id']}
        return {'verified_at': now, 'verified_by_id': approver} if row['status'] == MonthStatus.OFFICIAL else {}
    BsCalendarMonth.objects.bulk_create([BsCalendarMonth(bs_year=k[0], bs_month=k[1], correction_id=r.id, **row, **verified(k, row))
                                         for k, row in sorted(rows.items())])
    moved = sorted(k for k, row in rows.items() if (row['days'], row['start_ad']) != (current[k]['days'], current[k]['start_ad']))
    result = {'monthsWritten': len(rows), 'lengthsChanged': bool(moved), 'relabelled': None, 'periodsRegenerated': [],
              'periodsLocked': [], 'attendanceQueued': 0, 'attendanceLocked': 0, 'holidaysToReview': []}
    if moved:
        result['relabelled'] = _relabelled(current, table, moved)
        _rewrite_day_table(table)
        result.update(_regenerate_periods(table, moved))
        if result['relabelled']:
            result.update(_requeue_attendance(result['relabelled']))
            result['holidaysToReview'] = _holidays(current, table, result['relabelled'])[1]
        transaction.on_commit(lambda: _switch_engine(table))
    _tell_companies(r, result)
    return result


def _switch_engine(table: dict[int, tuple[int, ...]]) -> None:
    use_month_days(table)
    bs_months._sync['version'] = bs_months.version()


def _rewrite_day_table(table: dict[int, tuple[int, ...]]) -> int:
    """bs_calendar from the new lengths: every day of the table, so that a correction moving AD dates to other BS days
    never meets the primary key of a row not rewritten yet."""
    y, m, d, label, ad = [], [], [], [], []
    for (yy, mm), start in bs_months.month_starts(table).items():
        for i in range(table[yy][mm - 1]):
            y.append(yy); m.append(mm); d.append(i + 1); label.append(f'{yy}-{mm:02d}-{i + 1:02d}')  # noqa: E702
            ad.append(start + timedelta(days=i))
    with connection.cursor() as cur:
        # Raw SQL: the day table is rewritten whole in the decision's transaction (readers see the old one until it
        # commits); an upsert by AD date would collide with primary keys (year, month, day) still held by other rows.
        cur.execute('DELETE FROM bs_calendar')
        cur.execute("""
            INSERT INTO bs_calendar (bs_year, bs_month, bs_day, bs_date, ad_date)
            SELECT * FROM unnest(%s::int[], %s::int[], %s::int[], %s::text[], %s::date[])""", [y, m, d, label, ad])
        return cur.rowcount


def _regenerate_periods(table, moved) -> dict:
    starts = bs_months.month_starts(table)
    q = Q()
    for y, m in moved:
        q |= Q(bs_year=y, bs_month=m)
    periods = list(PayrollPeriod.objects.filter(q).values('id', 'company_id', 'bs_year', 'bs_month', 'start_ad', 'end_ad', 'days',  # install-wide
                                                          company_code=F('company__code')))
    locked = _locked_period_ids([p['id'] for p in periods])
    done, kept = [], []
    for p in periods:
        y, mo = p['bs_year'], p['bs_month']
        n = table[y][mo - 1]
        start, end = starts[(y, mo)], starts[(y, mo)] + timedelta(days=n - 1)
        row = {'periodId': str(p['id']), 'companyId': str(p['company_id']), 'companyCode': p['company_code'], 'bsYear': y,
               'bsMonth': mo, 'before': {'startAd': p['start_ad'].isoformat(), 'endAd': p['end_ad'].isoformat(), 'days': p['days']},
               'after': {'startAd': start.isoformat(), 'endAd': end.isoformat(), 'days': n}}
        if p['id'] in locked:
            kept.append(row)
            continue
        PayrollPeriod.objects.for_company(p['company_id']).filter(pk=p['id']).update(start_ad=start, end_ad=end, days=n)
        done.append(row)
    return {'periodsRegenerated': done, 'periodsLocked': kept}


def _requeue_attendance(relabelled: dict) -> dict:
    from hajiri.attendance.service import enqueue_recompute
    lo, hi = date.fromisoformat(relabelled['from']), date.fromisoformat(relabelled['to'])
    days = AttendanceDay.objects.filter(local_date__range=(lo, hi))  # install-wide: the calendar is shared
    pairs = list(days.filter(locked_at__isnull=True).values_list('employee_id', 'local_date').distinct())
    if pairs:
        enqueue_recompute(pairs, 'bs_calendar_correction')
    return {'attendanceQueued': len(pairs), 'attendanceLocked': days.filter(locked_at__isnull=False).count()}


def _tell_companies(r: BsCalendarCorrection, result: dict) -> None:
    """HR and payroll admins of every company with a period, holiday or locked day the correction reaches."""
    from hajiri.core.users import user_ids_with_role
    from hajiri.notifications.service import notify
    touched: dict[str, list[str]] = {}
    for p in result['periodsRegenerated']:
        touched.setdefault(p['companyId'], []).append(f"payroll period {_label(p['bsYear'], p['bsMonth'])} now "
                                                      f"{p['after']['startAd']} to {p['after']['endAd']}")
    for p in result['periodsLocked']:
        touched.setdefault(p['companyId'], []).append(f"locked payroll period {_label(p['bsYear'], p['bsMonth'])} kept "
                                                      'as locked: check it')
    for h in result['holidaysToReview']:
        touched.setdefault(h['companyId'], []).append(f"holiday {h['nameEn']} on {h['localDate']} is now BS {h['bsAfter']}")
    for cid, lines in touched.items():
        body = f"{_what(r.report)}. " + '; '.join(lines[:5]) + (f'; and {len(lines) - 5} more' if len(lines) > 5 else '')
        for uid in dict.fromkeys([*user_ids_with_role(cid, 'hr'), *user_ids_with_role(cid, 'payroll_admin')]):
            notify(company_id=cid, user_id=uid, template=f'{OBJECT_TYPE}.applied', title='BS calendar corrected',
                   body=body[:500], payload={'correctionId': str(r.id)})


def cancel(user: AuthUser, correction_id: str) -> dict:
    """POST /shifts/bs-calendar/corrections/<id>/cancel: the proposer withdraws a pending correction."""
    from hajiri.workflow.service import cancel_workflow
    require_platform_admin(user)
    with transaction.atomic():
        r = (BsCalendarCorrection.objects.select_for_update()  # install-wide: corrections are the platform's
             .filter(pk=as_uuid(correction_id)).first())
        if r is None:
            raise NotFoundError('calendar correction not found')
        if r.status != Status.PENDING:
            raise ConflictError('only a pending correction can be withdrawn')
        if str(r.requested_by_id) != str(user.id):
            raise ForbiddenError('only the platform administrator who proposed it can withdraw it (others reject it in Approvals)')
        r.status, r.decided_by_id, r.decided_at, r.decision_reason = Status.CANCELLED, user.id, timezone.now(), 'withdrawn'
        r.save(update_fields=['status', 'decided_by', 'decided_at', 'decision_reason'])
        cancel_workflow(OBJECT_TYPE, str(r.id))
        audit('cancel', OBJECT_TYPE, actor_id=user.id, row_id=str(r.id))
    return get(user, correction_id)


LIST_FIELDS = ('id', 'company_id', 'status', 'months', 'reason', 'report', 'result', 'requested_by_id', 'workflow_instance_id',
               'decided_by_id', 'decided_at', 'decision_reason', 'created_at')


def _row(r: dict) -> dict:
    out = {k: r[k] for k in ('status', 'months', 'reason', 'report', 'result', 'decision_reason')}
    out.update({'id': str(r['id']), 'companyId': str(r['company_id']), 'requestedBy': str(r['requested_by_id']),
                'requestedByName': r.get('requested_by_name'), 'decidedBy': r['decided_by_id'] and str(r['decided_by_id']),
                'decidedByName': r.get('decided_by_name'), 'decidedAt': r['decided_at'] and r['decided_at'].isoformat(),
                'createdAt': r['created_at'].isoformat(), 'workflowInstanceId': r['workflow_instance_id'] and str(r['workflow_instance_id']),
                'summary': _what(r['report'] or {})})
    return out


def corrections(user: AuthUser) -> dict:
    """GET /shifts/bs-calendar/corrections: every correction on the install, newest first (platform administrators)."""
    require_platform_admin(user)
    rows = (BsCalendarCorrection.objects.order_by('-created_at', '-id')  # install-wide: corrections are the platform's
            .values(*LIST_FIELDS, requested_by_name=F('requested_by__name'), decided_by_name=F('decided_by__name'))[:50])
    return {'corrections': [_row(r) for r in rows]}


def get(user: AuthUser, correction_id: str) -> dict:
    require_platform_admin(user)
    r = (BsCalendarCorrection.objects.filter(pk=as_uuid(correction_id))  # install-wide: corrections are the platform's
         .values(*LIST_FIELDS, requested_by_name=F('requested_by__name'), decided_by_name=F('decided_by__name')).first())
    if not r:
        raise NotFoundError('calendar correction not found')
    return {'correction': _row(r)}


# ---------------------------------------------------------------- the approval inbox

def summarise(inst: dict) -> dict:
    """The inbox card: the change in words, the impact counts, why, and who proposed it (plain fields first: the inbox
    shows the first few)."""
    r = (BsCalendarCorrection.objects.filter(pk=inst['object_id'])  # the workflow's own object
         .values('report', 'reason', requested_by_name=F('requested_by__name')).first())
    if not r:
        return {}
    rep = r['report'] or {}
    rel = rep.get('relabelled') or {}
    return {'change': _what(rep), 'reason': r['reason'],
            'lockedPeriods': (rep.get('periods') or {}).get('lockedTotal', 0),
            'datesMoved': rel.get('days', 0), 'requestedBy': r['requested_by_name'],
            'unlockedPeriods': (rep.get('periods') or {}).get('unlockedTotal', 0), 'payslips': rep.get('payslips', 0),
            'holidaysToReview': rep.get('holidaysTotal', 0), 'approver': 'A platform administrator who did not propose it'}


def makers(inst: dict) -> set[str]:
    r = BsCalendarCorrection.objects.filter(pk=inst['object_id']).values_list('requested_by_id', flat=True).first()  # the workflow's own object
    return {str(r)} if r else set()


def register() -> None:
    """Wire the decision handler, the inbox card and the maker (called from ShiftsConfig.ready)."""
    from hajiri.workflow.service import register_handler, register_makers, register_summariser
    register_handler(OBJECT_TYPE, decided)
    register_summariser(OBJECT_TYPE, summarise)
    register_makers(OBJECT_TYPE, makers)

