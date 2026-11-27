"""
Merit (increment) cycles.

  draft      HR picks the performance cycle, effective date, budget and merit matrix, then builds proposals: everyone
             active on the effective date with a salary in force, their rating (the review's final rating, else the
             manager's score), grade and compa-ratio, and the matrix's suggested increase. HR adjusts each person's %.
  submitted  sent for approval; frozen.
  approved   by a second HR or payroll user (never the submitter, and never someone whose own raise is in it: the
             database checks the first).
  applied    each raise written as a salary revision from the effective date, with the salary history kept. A revision
             inside pay already locked is backdated: an arrears run (made from here) pays the difference.

The merit matrix is company policy, not law: rows by minimum rating, columns by compa-ratio zone (below the first
boundary, between, above the last). The default is an example to replace.
"""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import F
from django.db.models.functions import Now

from hajiri.core.audit import audit
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.db.models import Employee, MeritCycle, MeritProposal, PayrollRun, PerfCycle, PerfReview, SalaryAssignment

from .catalogue import compa, current_pay

DEFAULT_MATRIX = {
    'zones': ['0.90', '1.10'],
    'rows': [
        {'minRating': '4.50', 'label': 'Outstanding', 'pct': ['10', '8', '5']},
        {'minRating': '3.50', 'label': 'Exceeds', 'pct': ['7', '5', '3']},
        {'minRating': '2.50', 'label': 'Meets', 'pct': ['5', '3', '2']},
        {'minRating': '1.50', 'label': 'Partly meets', 'pct': ['2', '1', '0']},
        {'minRating': '0', 'label': 'Needs improvement', 'pct': ['0', '0', '0']},
    ],
    'noRatingPct': '0',
}

S = MeritCycle.Status


def _d(v) -> Decimal:
    return Decimal(str(v))


def check_matrix(m: dict) -> dict:
    zones = [_d(z) for z in m.get('zones') or []]
    if zones != sorted(zones) or any(z <= 0 for z in zones):
        raise BadRequestError('compa-ratio boundaries must be positive and ascending')
    rows = m.get('rows') or []
    if not rows:
        raise BadRequestError('the merit matrix needs at least one rating row')
    for r in rows:
        if len(r.get('pct') or []) != len(zones) + 1:
            raise BadRequestError('each rating row needs one increase per compa-ratio zone')
        if any(not (0 <= _d(p) <= 100) for p in r['pct']):
            raise BadRequestError('increases are between 0 and 100%')
    rows = sorted(rows, key=lambda r: _d(r['minRating']), reverse=True)
    return {'zones': [str(z) for z in zones],
            'rows': [{'minRating': str(_d(r['minRating'])), 'label': str(r.get('label') or ''), 'pct': [str(_d(p)) for p in r['pct']]}
                     for r in rows],
            'noRatingPct': str(_d(m.get('noRatingPct') or 0))}


def suggest(matrix: dict, rating: Decimal | None, ratio: Decimal | None) -> Decimal:
    if rating is None:
        return _d(matrix.get('noRatingPct') or 0)
    zones = [_d(z) for z in matrix['zones']]
    # No band: the middle zone (as if at the midpoint).
    col = len(zones) // 2 if ratio is None else sum(1 for z in zones if ratio >= z)
    for row in matrix['rows']:
        if rating >= _d(row['minRating']):
            return _d(row['pct'][col])
    return Decimal(0)


def _new_amount(basis: str, amount: Decimal, pct: Decimal) -> Decimal:
    raw = amount * (1 + pct / 100)
    # A monthly basic is rounded to the rupee, a wage rate to the paisa.
    return raw.quantize(Decimal('1') if basis == 'monthly' else Decimal('0.01'), ROUND_HALF_UP)


# ---------------------------------------------------------------- reading

def _cycle_row(c: MeritCycle) -> dict:
    return {'id': str(c.id), 'name': c.name, 'perfCycleId': str(c.perf_cycle_id) if c.perf_cycle_id else None,
            'effectiveFrom': c.effective_from.isoformat(), 'budgetPct': str(c.budget_pct), 'matrix': c.matrix,
            'status': c.status, 'note': c.note, 'createdBy': str(c.created_by_id) if c.created_by_id else None,
            'submittedBy': str(c.submitted_by_id) if c.submitted_by_id else None,
            'submittedAt': c.submitted_at.isoformat() if c.submitted_at else None,
            'approvedBy': str(c.approved_by_id) if c.approved_by_id else None,
            'approvedAt': c.approved_at.isoformat() if c.approved_at else None,
            'appliedAt': c.applied_at.isoformat() if c.applied_at else None}


def _load(company_id: str, cycle_id: str, *, lock: bool = False) -> MeritCycle:
    qs = MeritCycle.objects.for_company(company_id).filter(pk=cycle_id)
    c = (qs.select_for_update() if lock else qs).first()
    if not c:
        raise NotFoundError('merit cycle not found')
    return c


def cycles(company_id: str) -> list[dict]:
    return [_cycle_row(c) for c in MeritCycle.objects.for_company(company_id).order_by('-created_at')]


def proposals(company_id: str, cycle_id: str) -> list[dict]:
    rows = (MeritProposal.objects.for_company(company_id).filter(cycle_id=cycle_id)
            .order_by('employee__emp_code')
            .values('id', 'employee_id', 'basis', 'rating', 'current_amount', 'compa_ratio', 'suggested_pct', 'proposed_pct',
                    'new_amount', 'note', 'applied_at', emp_code=F('employee__emp_code'), name=F('employee__name_en'),
                    designation=F('employee__designation'), grade_code=F('grade__code')))
    return [{'id': str(r['id']), 'employeeId': str(r['employee_id']), 'empCode': r['emp_code'], 'name': r['name'],
             'designation': r['designation'], 'grade': r['grade_code'], 'basis': r['basis'],
             'rating': None if r['rating'] is None else str(r['rating']), 'currentAmount': f"{r['current_amount']:.2f}",
             'compaRatio': None if r['compa_ratio'] is None else str(r['compa_ratio']),
             'suggestedPct': str(r['suggested_pct']), 'proposedPct': str(r['proposed_pct']), 'newAmount': f"{r['new_amount']:.2f}",
             'note': r['note'], 'appliedAt': r['applied_at'].isoformat() if r['applied_at'] else None} for r in rows]


def summary(company_id: str, cycle_id: str, c: MeritCycle | None = None) -> dict:
    c = c or _load(company_id, cycle_id)
    current = increase = Decimal(0)
    raised = 0
    for p in MeritProposal.objects.for_company(company_id).filter(cycle_id=cycle_id, basis='monthly').values(
            'current_amount', 'new_amount'):
        current += p['current_amount']
        increase += p['new_amount'] - p['current_amount']
        raised += p['new_amount'] > p['current_amount']
    budget = (current * c.budget_pct / 100).quantize(Decimal('0.01'), ROUND_HALF_UP)
    return {'people': MeritProposal.objects.for_company(company_id).filter(cycle_id=cycle_id).count(), 'raised': raised,
            'currentMonthly': f'{current:.2f}', 'increaseMonthly': f'{increase:.2f}', 'budgetMonthly': f'{budget:.2f}',
            'spentPct': None if current.is_zero() else str((increase / current * 100).quantize(Decimal('0.01'), ROUND_HALF_UP)),
            'overBudget': increase > budget}


def detail(company_id: str, cycle_id: str) -> dict:
    c = _load(company_id, cycle_id)
    return {'cycle': _cycle_row(c), 'proposals': proposals(company_id, cycle_id), 'summary': summary(company_id, cycle_id, c),
            'arrears': backdated(company_id, c) if c.status == S.APPLIED else None}


# ---------------------------------------------------------------- draft

def create(company_id: str, b: dict, actor_id: str) -> dict:
    if b.get('perfCycleId') and not PerfCycle.objects.for_company(company_id).filter(pk=b['perfCycleId']).exists():
        raise NotFoundError('performance cycle not found')
    with transaction.atomic():
        c = MeritCycle.objects.create(company_id=company_id, name=b['name'], perf_cycle_id=b.get('perfCycleId'),
                                      effective_from=b['effectiveFrom'], budget_pct=b.get('budgetPct') or 0,
                                      matrix=check_matrix(b.get('matrix') or DEFAULT_MATRIX), note=b.get('note') or None,
                                      created_by_id=actor_id)
        audit('create', 'merit_cycle', actor_id=actor_id, row_id=str(c.pk), after={'name': b['name'], 'effectiveFrom': str(b['effectiveFrom'])})
    return detail(company_id, str(c.pk))


def update(company_id: str, cycle_id: str, b: dict, actor_id: str) -> dict:
    with transaction.atomic():
        c = _load(company_id, cycle_id, lock=True)
        if c.status != S.DRAFT:
            raise ConflictError('only a draft merit cycle is changed')
        if b.get('perfCycleId') and not PerfCycle.objects.for_company(company_id).filter(pk=b['perfCycleId']).exists():
            raise NotFoundError('performance cycle not found')
        c.name, c.perf_cycle_id, c.effective_from = b['name'], b.get('perfCycleId'), b['effectiveFrom']
        c.budget_pct, c.note = b.get('budgetPct') or 0, b.get('note') or None
        c.matrix = check_matrix(b.get('matrix') or c.matrix)
        c.save(update_fields=['name', 'perf_cycle_id', 'effective_from', 'budget_pct', 'note', 'matrix'])
        audit('update', 'merit_cycle', actor_id=actor_id, row_id=cycle_id, after={'name': b['name']})
    return detail(company_id, cycle_id)


def _ratings(company_id: str, perf_cycle_id) -> dict[str, Decimal]:
    if not perf_cycle_id:
        return {}
    out = {}
    for r in PerfReview.objects.for_company(company_id).filter(cycle_id=perf_cycle_id).values(
            'employee_id', 'final_rating', 'manager_score'):
        v = r['final_rating'] if r['final_rating'] is not None else r['manager_score']
        if v is not None:
            out[str(r['employee_id'])] = Decimal(v)
    return out


def build(company_id: str, cycle_id: str, actor_id: str) -> dict:
    """(Re)build every proposal from ratings, grades and the matrix. HR's own adjustments are replaced."""
    with transaction.atomic():
        c = _load(company_id, cycle_id, lock=True)
        if c.status != S.DRAFT:
            raise ConflictError('proposals are built while the cycle is a draft')
        on = c.effective_from
        emps = list(Employee.objects.for_company(company_id)
                    .filter(status=Employee.Status.ACTIVE)
                    .exclude(join_date__gt=on).exclude(exit_date__lt=on)
                    .values('id', grade_id=F('designation_ref__grade_ref_id'), pay_mid=F('designation_ref__grade_ref__pay_mid')))
        pay = current_pay(company_id, [str(e['id']) for e in emps], on)
        ratings = _ratings(company_id, c.perf_cycle_id)
        MeritProposal.objects.for_company(company_id).filter(cycle_id=cycle_id).delete()
        made = []
        for e in emps:
            eid = str(e['id'])
            p = pay.get(eid)
            if not p:
                continue
            ratio = compa(p['amount'], e['pay_mid']) if p['basis'] == 'monthly' else None
            rating = ratings.get(eid)
            pct = suggest(c.matrix, rating, ratio)
            made.append(MeritProposal(cycle_id=cycle_id, employee_id=eid, basis=p['basis'], rating=rating, grade_id=e['grade_id'],
                                      current_amount=p['amount'], compa_ratio=ratio, suggested_pct=pct, proposed_pct=pct,
                                      new_amount=_new_amount(p['basis'], p['amount'], pct)))
        MeritProposal.objects.bulk_create(made)
        audit('build', 'merit_cycle', actor_id=actor_id, row_id=cycle_id, after={'proposals': len(made)})
    return detail(company_id, cycle_id)


def set_proposal(company_id: str, cycle_id: str, proposal_id: str, b: dict, actor_id: str) -> dict:
    with transaction.atomic():
        c = _load(company_id, cycle_id, lock=True)
        if c.status != S.DRAFT:
            raise ConflictError('proposals are changed while the cycle is a draft')
        p = MeritProposal.objects.for_company(company_id).filter(pk=proposal_id, cycle_id=cycle_id).first()
        if not p:
            raise NotFoundError('proposal not found')
        pct = _d(b['proposedPct'])
        p.proposed_pct, p.note = pct, b.get('note') or None
        p.new_amount = _new_amount(p.basis, p.current_amount, pct)
        p.save(update_fields=['proposed_pct', 'note', 'new_amount'])
        audit('update', 'merit_proposal', actor_id=actor_id, row_id=proposal_id, after={'proposedPct': str(pct)})
    return detail(company_id, cycle_id)


# ---------------------------------------------------------------- approval

def _own_raise(company_id: str, cycle_id: str, employee_id: str | None) -> bool:
    return bool(employee_id) and MeritProposal.objects.for_company(company_id).filter(
        cycle_id=cycle_id, employee_id=employee_id, proposed_pct__gt=0).exists()


def submit(company_id: str, cycle_id: str, actor_id: str) -> dict:
    with transaction.atomic():
        c = _load(company_id, cycle_id, lock=True)
        if c.status != S.DRAFT:
            raise ConflictError('only a draft is submitted')
        if not MeritProposal.objects.for_company(company_id).filter(cycle_id=cycle_id).exists():
            raise BadRequestError('build the proposals first')
        c.status, c.submitted_by_id, c.submitted_at = S.SUBMITTED, actor_id, Now()
        c.save(update_fields=['status', 'submitted_by_id', 'submitted_at'])
        audit('submit', 'merit_cycle', actor_id=actor_id, row_id=cycle_id, after=summary(company_id, cycle_id))
    return detail(company_id, cycle_id)


def send_back(company_id: str, cycle_id: str, actor_id: str, reason: str) -> dict:
    with transaction.atomic():
        c = _load(company_id, cycle_id, lock=True)
        if c.status != S.SUBMITTED:
            raise ConflictError('only a submitted cycle is sent back')
        c.status, c.submitted_by_id, c.submitted_at = S.DRAFT, None, None
        c.save(update_fields=['status', 'submitted_by_id', 'submitted_at'])
        audit('send_back', 'merit_cycle', actor_id=actor_id, row_id=cycle_id, after={'reason': reason})
    return detail(company_id, cycle_id)


def approve(company_id: str, cycle_id: str, actor_id: str, actor_employee_id: str | None) -> dict:
    with transaction.atomic():
        c = _load(company_id, cycle_id, lock=True)
        if c.status != S.SUBMITTED:
            raise ConflictError('only a submitted cycle is approved')
        if str(c.submitted_by_id) == str(actor_id):
            raise ForbiddenError('another HR or payroll user approves the increments you submitted')
        if _own_raise(company_id, cycle_id, actor_employee_id):
            raise ForbiddenError('your own increment is in this cycle; another HR or payroll user approves it')
        c.status, c.approved_by_id, c.approved_at = S.APPROVED, actor_id, Now()
        c.save(update_fields=['status', 'approved_by_id', 'approved_at'])
        audit('approve', 'merit_cycle', actor_id=actor_id, row_id=cycle_id, after=summary(company_id, cycle_id))
    return detail(company_id, cycle_id)


def cancel(company_id: str, cycle_id: str, actor_id: str) -> dict:
    with transaction.atomic():
        c = _load(company_id, cycle_id, lock=True)
        if c.status in (S.APPLIED, S.CANCELLED):
            raise ConflictError('an applied or cancelled cycle cannot be cancelled')
        c.status = S.CANCELLED
        c.save(update_fields=['status'])
        audit('cancel', 'merit_cycle', actor_id=actor_id, row_id=cycle_id)
    return detail(company_id, cycle_id)


# ---------------------------------------------------------------- applying

def apply(company_id: str, cycle_id: str, actor_id: str, actor_employee_id: str | None) -> dict:
    """Each raise becomes a salary revision from the effective date. Someone whose salary already changes after that
    date is skipped (applying would replace the later change); HR revises them by hand."""
    from hajiri.payroll import salary_history
    with transaction.atomic():
        c = _load(company_id, cycle_id, lock=True)
        if c.status != S.APPROVED:
            raise ConflictError('only an approved cycle is applied')
        if _own_raise(company_id, cycle_id, actor_employee_id):
            raise ForbiddenError('your own increment is in this cycle; another HR or payroll user applies it')
        on = c.effective_from
        props = list(MeritProposal.objects.for_company(company_id).filter(cycle_id=cycle_id, applied_at__isnull=True,
                                                                          proposed_pct__gt=0))
        pay = current_pay(company_id, [str(p.employee_id) for p in props], on)
        later = set(str(e) for e in SalaryAssignment.objects.for_company(company_id)
                    .filter(employee_id__in=[p.employee_id for p in props], valid__startswith__gt=on)
                    .values_list('employee_id', flat=True))
        applied, skipped = [], []
        for p in props:
            eid = str(p.employee_id)
            cur = pay.get(eid)
            if eid in later or not cur or cur['basis'] != p.basis or cur['amount'] != p.current_amount:
                skipped.append({'employeeId': eid, 'reason': 'a later salary change exists' if eid in later
                                else 'the salary changed since the proposal was built'})
                continue
            body = {'employeeId': eid, 'structureVersionId': cur['structureVersionId'], 'from': on, 'wageBasis': p.basis}
            if p.basis == 'monthly':
                body['baseAmounts'] = {**cur['base'], 'BASIC': f'{p.new_amount:.2f}'}
            else:
                body['baseAmounts'] = cur['base']
                body['wageRate'] = f'{p.new_amount:.2f}'
            salary_history.write_assignment(body, actor_id, {'meritCycleId': cycle_id})
            applied.append(p.pk)
        MeritProposal.objects.for_company(company_id).filter(pk__in=applied).update(applied_at=Now())
        c.status, c.applied_by_id, c.applied_at = S.APPLIED, actor_id, Now()
        c.save(update_fields=['status', 'applied_by_id', 'applied_at'])
        audit('apply', 'merit_cycle', actor_id=actor_id, row_id=cycle_id, after={'applied': len(applied), 'skipped': skipped})
    out = detail(company_id, cycle_id)
    out['skipped'] = skipped
    return out


def backdated(company_id: str, c: MeritCycle) -> dict:
    """Locked regular runs whose period ends on or after the effective date: their pay is short by the raise."""
    runs = list(PayrollRun.objects.for_company(company_id)
                .filter(run_type=PayrollRun.RunType.REGULAR, locked_at__isnull=False, period__end_ad__gte=c.effective_from)
                .order_by('period__start_ad').values('id', bs_year=F('period__bs_year'), bs_month=F('period__bs_month')))
    emps = [str(e) for e in MeritProposal.objects.for_company(company_id).filter(cycle_id=c.pk, applied_at__isnull=False)
            .values_list('employee_id', flat=True)]
    return {'runs': [{'id': str(r['id']), 'bsYear': r['bs_year'], 'bsMonth': r['bs_month']} for r in runs],
            'employeeIds': emps, 'needed': bool(runs and emps)}


def make_arrears_run(user, cycle_id: str, period_id: str) -> dict:
    """An arrears run in `period_id` for the raised employees, correcting every locked month since the effective date
    (through the payroll module's own create, so its checks apply)."""
    from hajiri.core.auth import company_id_of
    from hajiri.payroll.services import create_run
    company_id = company_id_of(user)
    c = _load(company_id, cycle_id)
    if c.status != S.APPLIED:
        raise ConflictError('apply the cycle first')
    b = backdated(company_id, c)
    if not b['needed']:
        raise BadRequestError('no locked pay since the effective date: the next regular run pays the new salary')
    r = create_run(user, {'periodId': period_id, 'runType': 'arrears', 'referencesRunIds': [x['id'] for x in b['runs']][:24],
                          'employeeIds': b['employeeIds'], 'notes': f'Arrears for merit cycle {c.name}'})
    audit('arrears_run', 'merit_cycle', actor_id=user.id, row_id=cycle_id, after={'runId': r['id']})
    return {'runId': r['id']}


def perf_cycles(company_id: str) -> list[dict]:
    return [{'id': str(p['id']), 'name': p['name'], 'status': p['status']}
            for p in PerfCycle.objects.for_company(company_id).order_by('-period_end').values('id', 'name', 'status')]


def today() -> date:
    from hajiri.core.clock import npt_today
    return npt_today()
