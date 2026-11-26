"""
Cost centres. HR keeps the list; payroll reads it for labour-cost totals. A cost
centre in use (by a unit, an assignment period or a sub-centre) is not deleted, only made inactive, so history and
payslip snapshots keep pointing at a real row.

Public interface:
- list_cost_centres(user), create_cost_centre(user, body), update_cost_centre(user, id, body),
  delete_cost_centre(user, id)
"""
from __future__ import annotations

from django.db import IntegrityError, transaction
from django.db.models import Count

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, company_id_of, has_module, has_role
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.db.models import CostCentre, EmployeeAssignment, OrgUnit

from .serializers import CostCentreIn

COLS = ('id', 'code', 'name_en', 'name_ne', 'parent_id', 'active', 'note')
_MAP = {'code': 'code', 'nameEn': 'name_en', 'nameNe': 'name_ne', 'parentId': 'parent_id', 'active': 'active',
        'note': 'note'}


def _reader(user: AuthUser) -> str:
    """HR and payroll see the list (payroll totals by it); only HR changes it."""
    if not (has_role(user, 'hr') or has_module(user, 'payroll')):
        raise ForbiddenError('requires role hr or payroll_admin')
    return company_id_of(user)


def _hr(user: AuthUser) -> str:
    if not has_role(user, 'hr'):
        raise ForbiddenError('requires role hr')
    return company_id_of(user)


def _row(r: dict) -> dict:
    return {**r, 'id': str(r['id']), 'parent_id': r['parent_id'] and str(r['parent_id'])}


def list_cost_centres(user: AuthUser) -> list[dict]:
    """Every cost centre with the units that default to it and the people whose current assignment names it."""
    company_id = _reader(user)
    units = dict(OrgUnit.objects.for_company(company_id).exclude(cost_centre=None).values('cost_centre_id')
                 .annotate(n=Count('id')).values_list('cost_centre_id', 'n'))
    people = dict(EmployeeAssignment.objects.for_company(company_id).filter(valid__contains=npt_today())
                  .exclude(cost_centre=None).values('cost_centre_id').annotate(n=Count('employee_id'))
                  .values_list('cost_centre_id', 'n'))
    return [_row({**r, 'units': units.get(r['id'], 0), 'people': people.get(r['id'], 0)})
            for r in CostCentre.objects.for_company(company_id).order_by('code').values(*COLS)]


def _sets(b: dict) -> dict:
    return {col: b[k] for k, col in _MAP.items() if k in b}


def _check_parent(company_id: str, self_id, parent_id) -> None:
    if not parent_id:
        return
    parents = dict(CostCentre.objects.for_company(company_id).values_list('id', 'parent_id'))
    if parse_uuid(parent_id) not in {str(k) for k in parents}:
        raise BadRequestError('the parent cost centre does not exist in your company')
    cur, guard = parent_id, 0
    while cur and guard < 100:
        guard += 1
        if self_id and str(cur) == str(self_id):
            raise BadRequestError('a cost centre cannot sit under itself or one below it')
        cur = next((p for k, p in parents.items() if str(k) == str(cur)), None)


def _duplicate(e: IntegrityError) -> bool:
    return 'cost_centre_company_id_code_key' in str(e)


def create_cost_centre(user: AuthUser, body: dict) -> dict:
    company_id = _hr(user)
    b = plain(validate(CostCentreIn, body))
    _check_parent(company_id, None, b.get('parentId'))
    try:
        with transaction.atomic():
            cc = CostCentre.objects.create(company_id=company_id, **_sets(b))
            audit('create', 'cost_centre', actor_id=user.id, row_id=str(cc.pk), after=b)
    except IntegrityError as e:
        if _duplicate(e):
            raise ConflictError(f"a cost centre with the code {b['code']} already exists") from e
        raise
    return _row(CostCentre.objects.for_company(company_id).filter(pk=cc.pk).values(*COLS).get())


def update_cost_centre(user: AuthUser, id_: str, body: dict) -> dict:
    company_id = _hr(user)
    cid = parse_uuid(id_)
    b = plain(validate(CostCentreIn, body, partial=True))
    qs = CostCentre.objects.for_company(company_id).filter(pk=cid)
    before = qs.values(*COLS).first()
    if not before:
        raise NotFoundError('cost centre not found')
    if 'parentId' in b:
        _check_parent(company_id, cid, b['parentId'])
    try:
        with transaction.atomic():
            if _sets(b):
                qs.update(**_sets(b))
            audit('update', 'cost_centre', actor_id=user.id, row_id=cid, before=plain(before), after=b)
    except IntegrityError as e:
        if _duplicate(e):
            raise ConflictError(f"a cost centre with the code {b.get('code')} already exists") from e
        raise
    return _row(qs.values(*COLS).get())


def delete_cost_centre(user: AuthUser, id_: str) -> None:
    """Only a cost centre nothing points at; one in use is made inactive instead (409 says so)."""
    company_id = _hr(user)
    cid = parse_uuid(id_)
    qs = CostCentre.objects.for_company(company_id).filter(pk=cid)
    if not qs.exists():
        raise NotFoundError('cost centre not found')
    if (OrgUnit.objects.for_company(company_id).filter(cost_centre_id=cid).exists()
            or EmployeeAssignment.objects.for_company(company_id).filter(cost_centre_id=cid).exists()
            or CostCentre.objects.for_company(company_id).filter(parent_id=cid).exists()):
        raise ConflictError('this cost centre is (or was) in use; make it inactive instead of deleting it')
    with transaction.atomic():
        qs.delete()
        audit('delete', 'cost_centre', actor_id=user.id, row_id=cid)
