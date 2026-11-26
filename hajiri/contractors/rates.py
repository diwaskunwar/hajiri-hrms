"""
Agreed rates (contract_rate): what the company pays, from a date, for a contractor's workers (optionally only those of
one worker category), for one worker, or for a worker category of the contract workers the company pays itself
(engagement 'direct_contract'). Per day, per hour or per job, with an optional overtime rate per hour and a service
charge (percent of the work, for labour suppliers).

The most specific rate in force on a day applies: the worker's own, then the contractor's for the worker's category,
then the contractor's for everyone; for the company's own contract workers, the worker's own, then their category's
(`rate_for`, `RateBook`). Two rates for the same target never overlap. A rate is ended (it gets
a last day) rather than changed, so what was agreed for a past period stays on record; one that has not started yet
may be deleted.
"""
from __future__ import annotations

from datetime import date, timedelta

from django.db import connection, transaction
from django.db.backends.postgresql.psycopg_any import DateRange
from django.db.models import F, Q

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, company_id_of, has_module
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.db.models import Contractor, ContractRate, Employee, WorkerCategory

from .serializers import RateEndIn, RateIn


def worker(user: AuthUser) -> str:
    """HR and payroll administrators work with contractor payments (MODULE_ROLES['contractors'])."""
    if not has_module(user, 'contractors'):
        raise ForbiddenError('requires role hr or payroll_admin')
    return company_id_of(user)


def _last_day(valid) -> date | None:
    return valid.upper - timedelta(days=1) if valid.upper else None


def _out(r: dict) -> dict:
    return {
        'id': str(r['id']), 'basis': r['basis'], 'rate': str(r['rate']), 'otRate': None if r['ot_rate'] is None else str(r['ot_rate']),
        'serviceChargePct': str(r['service_charge_pct']), 'from': r['valid'].lower.isoformat(),
        'to': _last_day(r['valid']).isoformat() if r['valid'].upper else None, 'note': r['note'],
        'contractor': {'id': str(r['contractor_id']), 'code': r['c_code'], 'name': r['c_name']} if r['contractor_id'] else None,
        'workerCategory': ({'id': str(r['worker_category_id']), 'code': r['w_code'], 'name': r['w_name']}
                           if r['worker_category_id'] else None),
        'employee': ({'id': str(r['employee_id']), 'code': r['e_code'], 'name': r['e_name']} if r['employee_id'] else None),
    }


def _rows(company_id: str):
    return (ContractRate.objects.for_company(company_id)
            .values('id', 'basis', 'rate', 'ot_rate', 'service_charge_pct', 'valid', 'note', 'contractor_id',
                    'worker_category_id', 'employee_id', c_code=F('contractor__code'), c_name=F('contractor__name'),
                    w_code=F('worker_category__code'), w_name=F('worker_category__name_en'), e_code=F('employee__emp_code'),
                    e_name=F('employee__name_en')))


def list_rates(user: AuthUser, query: dict) -> list[dict]:
    """GET /contractors/rates?contractorId=&employeeId=&current=1: newest first within each target."""
    company_id = worker(user)
    qs = _rows(company_id)
    if query.get('contractorId'):
        qs = qs.filter(contractor_id=parse_uuid(query['contractorId']))
    if query.get('employeeId'):
        qs = qs.filter(employee_id=parse_uuid(query['employeeId']))
    if query.get('current') in ('1', 'true'):
        today = npt_today()
        qs = qs.filter(Q(valid__contains=today) | Q(valid__startswith__gt=today))
    return [_out(r) for r in qs.order_by('contractor__code', 'employee__emp_code', 'worker_category__code', '-valid')]


def _target(company_id: str, b: dict) -> dict:
    """The rate's target, checked against the company: a contractor (optionally one worker category) or one worker."""
    contractor_id, employee_id, category_id = b.get('contractorId'), b.get('employeeId'), b.get('workerCategoryId')
    if contractor_id and employee_id:
        raise BadRequestError('a rate is for a contractor, for one worker, or for a worker category, not two of them')
    if not (contractor_id or employee_id or category_id):
        raise BadRequestError('a rate is for a contractor, for one worker (employeeId) or for a worker category')
    if category_id and employee_id:
        raise BadRequestError("a worker's own rate has no worker category")
    if contractor_id and not Contractor.objects.for_company(company_id).filter(pk=contractor_id).exists():
        raise BadRequestError('that contractor does not exist in your company')
    if category_id and not WorkerCategory.objects.for_company(company_id).filter(pk=category_id).exists():
        raise BadRequestError('that worker category does not exist in your company')
    if employee_id and not Employee.objects.for_company(company_id).filter(pk=employee_id).exists():
        raise BadRequestError('that worker does not exist in your company')
    return {'contractor_id': contractor_id, 'employee_id': employee_id, 'worker_category_id': category_id}


def _same_target(company_id: str, t: dict):
    return ContractRate.objects.for_company(company_id).filter(**t)


def create_rate(user: AuthUser, body: dict) -> dict:
    company_id = worker(user)
    b = plain(validate(RateIn, body))
    t = _target(company_id, b)
    lo = date.fromisoformat(str(b['from']))
    hi = date.fromisoformat(str(b['to'])) if b.get('to') else None
    if hi and hi < lo:
        raise BadRequestError('a rate cannot end before it starts')
    if b['basis'] == ContractRate.Basis.JOB and b.get('otRate') is not None:
        raise BadRequestError('a per-job rate has no overtime rate')
    valid = DateRange(lo, hi + timedelta(days=1) if hi else None)
    with transaction.atomic():
        # Serialise the company's rate changes, so two at once cannot both pass the overlap check.
        with connection.cursor() as cur:
            cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))', [f'contract-rate:{company_id}'])
        if _same_target(company_id, t).filter(valid__overlap=valid).exists():
            raise ConflictError('another rate for the same contractor, category or worker covers some of these dates; '
                                'end it first')
        row = ContractRate.objects.create(company_id=company_id, **t, basis=b['basis'], rate=b['rate'], ot_rate=b.get('otRate'),
                                          service_charge_pct=b.get('serviceChargePct') or 0, valid=valid, note=b.get('note'),
                                          created_by_id=user.id)
        audit('create', 'contract_rate', actor_id=user.id, row_id=str(row.pk), after=b)
    return _out(_rows(company_id).get(pk=row.pk))


def end_rate(user: AuthUser, id_: str, body: dict) -> dict:
    """POST /contractors/rates/:id/end {to}: the rate's last day (on or after its first)."""
    company_id = worker(user)
    rid = parse_uuid(id_)
    to = date.fromisoformat(str(validate(RateEndIn, body)['to']))
    with transaction.atomic():
        r = ContractRate.objects.for_company(company_id).select_for_update().filter(pk=rid).first()
        if not r:
            raise NotFoundError('rate not found')
        if to < r.valid.lower:
            raise BadRequestError('a rate cannot end before it starts')
        if r.valid.upper and to >= r.valid.upper:
            raise BadRequestError('a rate can only be ended earlier; add a new rate for later dates')
        before = _last_day(r.valid)
        ContractRate.objects.for_company(company_id).filter(pk=rid).update(valid=DateRange(r.valid.lower, to + timedelta(days=1)))
        audit('end', 'contract_rate', actor_id=user.id, row_id=rid, before={'to': str(before) if before else None},
              after={'to': str(to)})
    return _out(_rows(company_id).get(pk=rid))


def delete_rate(user: AuthUser, id_: str) -> None:
    """Only a rate that has not started yet: one in force or past is ended instead, so the agreement stays on record."""
    company_id = worker(user)
    rid = parse_uuid(id_)
    with transaction.atomic():
        r = ContractRate.objects.for_company(company_id).select_for_update().filter(pk=rid).first()
        if not r:
            raise NotFoundError('rate not found')
        if r.valid.lower <= npt_today():
            raise ConflictError('this rate has started; end it instead of deleting it')
        ContractRate.objects.for_company(company_id).filter(pk=rid).delete()
        audit('delete', 'contract_rate', actor_id=user.id, row_id=rid)


class RateBook:
    """The company's rates overlapping [frm, to], loaded once and resolved per worker and day in memory (a bill prices
    every worker-day of a period)."""
    FIELDS = ('id', 'basis', 'rate', 'ot_rate', 'service_charge_pct', 'valid', 'contractor_id', 'worker_category_id',
              'employee_id')

    def __init__(self, company_id: str, frm: date, to: date):
        rows = (ContractRate.objects.for_company(company_id).filter(valid__overlap=DateRange(frm, to + timedelta(days=1)))
                .values(*self.FIELDS))
        self.rows = [{**r, **{k: (str(r[k]) if r[k] else None) for k in ('id', 'contractor_id', 'worker_category_id',
                                                                          'employee_id')}} for r in rows]

    @staticmethod
    def _covers(r: dict, day: date) -> bool:
        v = r['valid']
        return v.lower <= day and (v.upper is None or day < v.upper)

    def _first(self, day: date, **want) -> dict | None:
        for r in self.rows:
            if self._covers(r, day) and all(r[k] == v for k, v in want.items()):
                return r
        return None

    def rate(self, *, contractor_id: str | None, category_id: str | None, employee_id: str | None, day: date) -> dict | None:
        if employee_id:
            own = self._first(day, employee_id=employee_id)
            if own:
                return own
        if contractor_id:
            if category_id:
                cat = self._first(day, contractor_id=contractor_id, worker_category_id=category_id, employee_id=None)
                if cat:
                    return cat
            return self._first(day, contractor_id=contractor_id, worker_category_id=None, employee_id=None)
        if category_id:
            return self._first(day, contractor_id=None, worker_category_id=category_id, employee_id=None)
        return None


def rate_for(company_id: str, *, contractor_id: str | None, category_id: str | None, employee_id: str | None, day) -> dict | None:
    """The rate in force on `day` for a worker: their own, else their contractor's for their category, else their
    contractor's for everyone; with no contractor (the company's own contract workers), their category's.
    {'id', 'basis', 'rate', 'ot_rate', 'service_charge_pct', ...} or None."""
    day = date.fromisoformat(str(day))
    return RateBook(company_id, day, day).rate(contractor_id=contractor_id, category_id=category_id, employee_id=employee_id,
                                              day=day)
