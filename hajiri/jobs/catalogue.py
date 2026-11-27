"""
Job families, grades with their monthly basic pay bands, which family and grade each designation sits in, and the
pay-band position (compa-ratio) of everyone on a monthly salary.

A designation's grade link keeps its free-text `grade` in step (the grade's code), so promotions and reports that read
the text work unchanged.
"""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q

from hajiri.core.audit import audit
from hajiri.core.errors import BadRequestError, ConflictError, NotFoundError
from hajiri.db.models import Designation, Employee, JobFamily, JobGrade, SalaryAssignment


def _s(v):
    return None if v is None else str(v)


def _money(v) -> str | None:
    return None if v is None else f'{Decimal(v):.2f}'


# ---------------------------------------------------------------- families

def families(company_id: str) -> list[dict]:
    rows = (JobFamily.objects.for_company(company_id).annotate(designations_n=Count('designations'))
            .order_by('name_en').values('id', 'code', 'name_en', 'description', 'active', 'designations_n'))
    return [{'id': str(r['id']), 'code': r['code'], 'nameEn': r['name_en'], 'description': r['description'],
             'active': r['active'], 'designations': r['designations_n']} for r in rows]


def save_family(company_id: str, b: dict, actor_id: str, family_id: str | None = None) -> dict:
    fields = {'code': b['code'], 'name_en': b['nameEn'], 'description': b.get('description') or None,
              'active': b.get('active', True)}
    try:
        with transaction.atomic():
            if family_id:
                n = JobFamily.objects.for_company(company_id).filter(pk=family_id).update(**fields)
                if not n:
                    raise NotFoundError('job family not found')
                row_id = family_id
            else:
                row_id = str(JobFamily.objects.create(company_id=company_id, **fields).pk)
            audit('update' if family_id else 'create', 'job_family', actor_id=actor_id, row_id=row_id, after=b)
    except IntegrityError as e:
        raise ConflictError(f"a job family with code {b['code']} already exists") from e
    return next(f for f in families(company_id) if f['id'] == row_id)


def delete_family(company_id: str, family_id: str, actor_id: str) -> None:
    with transaction.atomic():
        n, _ = JobFamily.objects.for_company(company_id).filter(pk=family_id).delete()
        if not n:
            raise NotFoundError('job family not found')
        audit('delete', 'job_family', actor_id=actor_id, row_id=family_id)


# ---------------------------------------------------------------- grades

def grades(company_id: str) -> list[dict]:
    rows = (JobGrade.objects.for_company(company_id).annotate(designations_n=Count('designations'))
            .order_by(F('rank').asc(nulls_last=True), 'code')
            .values('id', 'code', 'name_en', 'rank', 'pay_min', 'pay_mid', 'pay_max', 'note', 'active', 'designations_n'))
    return [{'id': str(r['id']), 'code': r['code'], 'nameEn': r['name_en'], 'rank': r['rank'], 'payMin': _money(r['pay_min']),
             'payMid': _money(r['pay_mid']), 'payMax': _money(r['pay_max']), 'note': r['note'], 'active': r['active'],
             'designations': r['designations_n']} for r in rows]


def _band(b: dict) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    lo, mid, hi = (b.get(k) for k in ('payMin', 'payMid', 'payMax'))
    if lo is None and mid is None and hi is None:
        return None, None, None
    if lo is None or hi is None:
        raise BadRequestError('a pay band needs its minimum and maximum (the midpoint defaults to halfway)')
    lo, hi = Decimal(lo), Decimal(hi)
    mid = Decimal(mid) if mid is not None else ((lo + hi) / 2).quantize(Decimal('0.01'), ROUND_HALF_UP)
    if not (Decimal(0) < lo <= mid <= hi):
        raise BadRequestError('the pay band must run minimum ≤ midpoint ≤ maximum, above zero')
    return lo, mid, hi


def save_grade(company_id: str, b: dict, actor_id: str, grade_id: str | None = None) -> dict:
    lo, mid, hi = _band(b)
    fields = {'code': b['code'], 'name_en': b['nameEn'], 'rank': b.get('rank'), 'pay_min': lo, 'pay_mid': mid, 'pay_max': hi,
              'note': b.get('note') or None, 'active': b.get('active', True)}
    try:
        with transaction.atomic():
            if grade_id:
                n = JobGrade.objects.for_company(company_id).filter(pk=grade_id).update(**fields)
                if not n:
                    raise NotFoundError('grade not found')
                row_id = grade_id
                # Designations in this grade carry its (possibly new) code.
                Designation.objects.for_company(company_id).filter(grade_ref_id=grade_id).update(grade=b['code'])
            else:
                row_id = str(JobGrade.objects.create(company_id=company_id, **fields).pk)
            audit('update' if grade_id else 'create', 'job_grade', actor_id=actor_id, row_id=row_id, after=b)
    except IntegrityError as e:
        raise ConflictError(f"a grade with code {b['code']} already exists") from e
    return next(g for g in grades(company_id) if g['id'] == row_id)


def delete_grade(company_id: str, grade_id: str, actor_id: str) -> None:
    with transaction.atomic():
        qs = JobGrade.objects.for_company(company_id).filter(pk=grade_id)
        if not qs.exists():
            raise NotFoundError('grade not found')
        if Designation.objects.for_company(company_id).filter(grade_ref_id=grade_id).exists():
            raise ConflictError('designations are in this grade; move them first or mark the grade inactive')
        qs.delete()
        audit('delete', 'job_grade', actor_id=actor_id, row_id=grade_id)


# ---------------------------------------------------------------- designations in the catalogue

def designations(company_id: str) -> list[dict]:
    rows = (Designation.objects.for_company(company_id)
            .annotate(headcount=Count('employees', filter=Q(employees__status=Employee.Status.ACTIVE)))
            .order_by(F('job_level').asc(nulls_last=True), 'name_en')
            .values('id', 'code', 'name_en', 'job_level', 'active', 'grade', 'grade_ref_id', 'family_id', 'headcount'))
    return [{'id': str(r['id']), 'code': r['code'], 'nameEn': r['name_en'], 'jobLevel': r['job_level'], 'active': r['active'],
             'gradeText': r['grade'], 'gradeId': _s(r['grade_ref_id']), 'familyId': _s(r['family_id']),
             'headcount': r['headcount']} for r in rows]


def place_designation(company_id: str, designation_id: str, b: dict, actor_id: str) -> dict:
    sets: dict = {}
    if 'gradeId' in b:
        if b['gradeId']:
            code = JobGrade.objects.for_company(company_id).filter(pk=b['gradeId']).values_list('code', flat=True).first()
            if code is None:
                raise NotFoundError('grade not found')
            sets.update(grade_ref_id=b['gradeId'], grade=code)
        else:
            sets.update(grade_ref_id=None)
    if 'familyId' in b:
        if b['familyId'] and not JobFamily.objects.for_company(company_id).filter(pk=b['familyId']).exists():
            raise NotFoundError('job family not found')
        sets['family_id'] = b['familyId'] or None
    with transaction.atomic():
        n = Designation.objects.for_company(company_id).filter(pk=designation_id).update(**sets) if sets else \
            Designation.objects.for_company(company_id).filter(pk=designation_id).count()
        if not n:
            raise NotFoundError('designation not found')
        audit('update', 'designation', actor_id=actor_id, row_id=designation_id, after=b)
    return next(d for d in designations(company_id) if d['id'] == designation_id)


# ---------------------------------------------------------------- pay band position

def current_pay(company_id: str, employee_ids: list[str], on: date) -> dict[str, dict]:
    """The salary assignment in force on `on` per employee: basis and amount (monthly BASIC, or the wage rate)."""
    out: dict[str, dict] = {}
    for a in SalaryAssignment.objects.for_company(company_id).filter(employee_id__in=employee_ids, valid__contains=on).values(
            'employee_id', 'base_amounts', 'wage_basis', 'wage_rate', 'structure_version_id', 'valid'):
        basis = a['wage_basis'] or 'monthly'
        amount = (a['base_amounts'] or {}).get('BASIC') if basis == 'monthly' else a['wage_rate']
        if amount is None:
            continue
        out[str(a['employee_id'])] = {'basis': basis, 'amount': Decimal(str(amount)), 'base': a['base_amounts'] or {},
                                      'rate': a['wage_rate'], 'structureVersionId': str(a['structure_version_id']),
                                      'from': a['valid'].lower}
    return out


def compa(amount: Decimal | None, mid) -> Decimal | None:
    if amount is None or mid in (None, 0):
        return None
    return (Decimal(amount) / Decimal(mid)).quantize(Decimal('0.001'), ROUND_HALF_UP)


def band_report(company_id: str, today: date) -> dict:
    """Everyone active with a monthly salary: their grade's band, basic pay and compa-ratio (basic ÷ midpoint)."""
    emps = list(Employee.objects.for_company(company_id).filter(status=Employee.Status.ACTIVE)
                .order_by('emp_code')
                .values('id', 'emp_code', 'name_en', 'designation', grade_id=F('designation_ref__grade_ref_id'),
                        grade_code=F('designation_ref__grade_ref__code'), pay_min=F('designation_ref__grade_ref__pay_min'),
                        pay_mid=F('designation_ref__grade_ref__pay_mid'), pay_max=F('designation_ref__grade_ref__pay_max')))
    pay = current_pay(company_id, [str(e['id']) for e in emps], today)
    rows, below, above, no_band = [], 0, 0, 0
    for e in emps:
        p = pay.get(str(e['id']))
        if not p or p['basis'] != 'monthly':
            continue
        ratio = compa(p['amount'], e['pay_mid'])
        pos = None
        if e['pay_min'] is None:
            no_band += 1
        elif p['amount'] < e['pay_min']:
            pos, below = 'below', below + 1
        elif p['amount'] > e['pay_max']:
            pos, above = 'above', above + 1
        else:
            pos = 'within'
        rows.append({'employeeId': str(e['id']), 'empCode': e['emp_code'], 'name': e['name_en'], 'designation': e['designation'],
                     'gradeId': _s(e['grade_id']), 'grade': e['grade_code'], 'basic': _money(p['amount']),
                     'payMin': _money(e['pay_min']), 'payMid': _money(e['pay_mid']), 'payMax': _money(e['pay_max']),
                     'compaRatio': _s(ratio), 'position': pos})
    return {'rows': rows, 'summary': {'people': len(rows), 'below': below, 'above': above, 'noBand': no_band}}
