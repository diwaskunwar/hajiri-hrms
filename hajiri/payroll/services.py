"""
Payroll services, one function per route of payroll/routes.ts: (user, body or query, path params) -> the TS response
body. Access rules, validation messages, company scoping (always the ACTIVE company) and audit entries follow the TS
routes. The JSON API (api.py) and the pages (views.py) both call these; the run engine is in runs.py.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal, localcontext

from django.db import transaction
from django.db.models import BooleanField, ExpressionWrapper, F, Max, OuterRef, Prefetch, Q, Value
from django.db.models.functions import Coalesce, Now

from engines.bs_calendar import BsRangeError, ad_to_bs
from engines.payroll import formula_references, validate_formula
from engines.payroll.numeric import ENGINE_CONTEXT, D, ceil

from hajiri.core.audit import audit
from hajiri.core.auth import MODULE_ROLES, AuthUser, assert_manages, assert_not_self, company_id_of, has_module
from hajiri.core.crypto import field_cipher
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError, ValidationError
from hajiri.core.scoping import as_uuid, exists_in_company
from hajiri.core.settings_store import get_setting
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.db.models import (Employee, Loan, LoanInstallment, PayrollHold, PayrollInput, PayrollRun, Payslip, PayslipLine, RuleVersion,
                              SalaryAssignment, SalaryComponent, SalaryStructure, SalaryStructureVersion, TaxDeclaration)

from . import completeness, salary_history, settlement
from . import runs as svc
from .filters import AssignmentFilter, LoanFilter
from .numbers import column_row, range_text, strs
from .payslip_html import render_payslip_html
from .queries import department_on, sum_of
from .rules import STATUTORY_KEYS, rules_in_force
from .salary_sheet import salary_sheet, ssf_sheet_csv
from .serializers import (CODE_RE, DECL_FIELDS, RUN_TYPES, AssignmentIn, BonusRunIn, FestivalRunIn, ComponentIn, ComponentPatchIn, ComputeIn,
                          DeclarationIn, DeclarationQueryIn, DeclarationVerifyIn, EmployeeQueryIn, InputPatchIn, InputsIn, LoanIn,
                          LoanPatchIn, MarkIn, NoShiftQueryIn, PayslipsQueryIn, PeriodIn, ReasonIn, ReviewIn, RuleIn, RulesQueryIn, RunIn,
                          SheetQueryIn, StructureIn, StructurePatchIn, StructureVersionIn)
from .tax_savings import DECL_COLUMNS, decide_tax_savings, lock_employee, pending_tax_savings, submit_tax_savings, verify

RunType, RunStatus = PayrollRun.RunType, PayrollRun.Status
ACTIVE_INPUT_TYPES = (SalaryComponent.Type.EARNING, SalaryComponent.Type.DEDUCTION)
INPUT_STATUSES = (RunStatus.DRAFT, RunStatus.PREFLIGHT_FAILED, RunStatus.COMPUTED, RunStatus.REVIEWED)

__all__ = ['CODE_RE', 'RUN_TYPES', 'require_payroll', 'list_rules', 'create_rule', 'approve_rule', 'list_components', 'check_formulas',
           'create_component', 'update_component', 'list_structures', 'create_structure', 'add_structure_version', 'list_assignments',
           'create_assignment', 'assignment_history', 'get_declaration', 'put_declaration', 'verify_declaration', 'list_loans', 'create_loan', 'list_periods',
           'create_period', 'list_runs', 'create_run', 'create_bonus_run', 'create_festival_run', 'run_payslips', 'run_detail', 'run_preflight',
           'run_lock_attendance', 'run_missing_days', 'no_shift_report', 'add_inputs', 'list_inputs', 'update_input', 'delete_input', 'compute', 'review', 'approve', 'lock',
           'publish', 'reject', 'reopen', 'cancel', 'mark', 'ssf_sheet',
           'salary_sheet_for', 'can_see_payslip', 'list_payslips', 'load_payslip', 'payslip_detail', 'payslip_html', 'has_nul']


def require_payroll(user: AuthUser) -> None:
    if not has_module(user, 'payroll'):
        raise ForbiddenError(f"requires role {' or '.join(MODULE_ROLES['payroll'])}")


def _cid(user: AuthUser) -> str:
    return company_id_of(user)


def _employee_in(company_id: str, employee_id) -> bool:
    return exists_in_company(Employee, company_id, pk=as_uuid(employee_id))


# ---------------------------------------------------------------- rule versions

RULE_FIELDS = ('id', 'rule_key', 'jurisdiction', 'valid_from_ad', 'valid_to_ad', 'valid_from_bs', 'valid_to_bs', 'value', 'source_url', 'note',
               'approved_by_id', 'approved_at', 'supersedes_id', 'created_at', 'created_by_id', 'approval_source', 'approval_note')


def list_rules(user: AuthUser, query: dict) -> dict:
    """Rule versions are jurisdiction-wide (shared by every company): every payroll user may read them, pending ones
    included (payroll uses only approved versions). canManage: the user may add and approve versions (a platform
    administrator); canApprove per row: they may approve that one (pending, and added by someone else)."""
    from hajiri.core.companies import is_platform_admin
    require_payroll(user)
    qy = validate(RulesQueryIn, query)
    qs = RuleVersion.objects.all()
    if qy.get('key') is not None:
        qs = qs.filter(rule_key=qy['key'])
    if qy.get('asOf') is not None:
        qs = qs & rules_in_force(qy['asOf'])
    platform = is_platform_admin(user)
    r = qs.order_by('rule_key', '-valid_from_ad').values(*RULE_FIELDS, created_by_name=F('created_by__name'),
                                                         approved_by_name=F('approved_by__name'))
    out = []
    for x_ in r:
        row = strs(column_row(RuleVersion, x_), 'id', 'approved_by', 'supersedes_id', 'created_by')
        row.update({'locked': x_['rule_key'] in STATUTORY_KEYS, 'status': 'approved' if x_['approved_at'] else 'pending',
                    'canApprove': platform and not x_['approved_at'] and row['created_by'] != user.id})
        out.append(row)
    return {'rules': out, 'canManage': platform}


def _require_platform_admin(user: AuthUser) -> None:
    from hajiri.core.companies import is_platform_admin
    if not is_platform_admin(user):
        raise ForbiddenError('statutory rules are shared by every company on this server: only a platform administrator '
                             '(group admin of a group that holds every company) can add or approve them, or the server '
                             'operator with manage.py statutory_rules')


def create_rule(user: AuthUser, body: dict) -> dict:
    """POST /payroll/rules: a platform administrator adds a version; it is pending until someone else approves it."""
    _require_platform_admin(user)
    return create_rule_version(body, actor_id=user.id)


def approve_rule(user: AuthUser, id_: str) -> dict:
    """POST /payroll/rules/:id/approve: a platform administrator other than the one who added it."""
    _require_platform_admin(user)
    return approve_rule_version(parse_uuid(id_), actor_id=user.id, source=RuleVersion.ApprovalSource.USER)


@transaction.atomic
def create_rule_version(body: dict, *, actor_id: str | None) -> dict:
    """A new pending version (the API and manage.py statutory_rules). The value must be one payroll can use; a version
    may supersede only an earlier version of the same rule, and the earlier one is closed when the new one is approved."""
    from .rule_schemas import rule_value_issues
    b = plain(validate(RuleIn, body))
    issues = rule_value_issues(b['ruleKey'], b.get('value'))
    if issues:
        raise ValidationError(issues)
    if b.get('validToAd') and b['validToAd'] < b['validFromAd']:
        raise BadRequestError('the end date cannot be before the start date')
    if b.get('supersedesId'):
        old = RuleVersion.objects.filter(pk=b['supersedesId']).values('rule_key', 'valid_from_ad', 'jurisdiction').first()
        if not old:
            raise NotFoundError('the version to supersede was not found')
        if old['rule_key'] != b['ruleKey']:
            raise BadRequestError(f"a version can only supersede a version of the same rule ({old['rule_key']} is not {b['ruleKey']})")
        if str(old['valid_from_ad']) >= b['validFromAd']:
            raise BadRequestError('a new version must start after the version it supersedes')
    r = RuleVersion.objects.create(
        rule_key=b['ruleKey'], valid_from_ad=b['validFromAd'], valid_to_ad=b.get('validToAd'), valid_from_bs=b['validFromBs'],
        valid_to_bs=b.get('validToBs'), value=b['value'], source_url=b.get('sourceUrl'), note=b.get('note'),
        supersedes_id=b.get('supersedesId'), created_by_id=actor_id)
    audit('create', 'rule_version', actor_id=actor_id, row_id=str(r.pk), after=b)
    _notify_platform_admins(str(r.pk), b['ruleKey'], b['validFromAd'], exclude=actor_id)
    return {'id': str(r.pk), 'status': 'pending'}


@transaction.atomic
def approve_rule_version(rid: str, *, actor_id: str | None, source: str, note: str | None = None) -> dict:
    """Approve a pending version: payroll uses it from its start date. The approver is never the person who added it.
    A version that supersedes another closes the older one the day before it starts. Every company's payroll staff
    are told."""
    from .rule_schemas import rule_value_issues
    r = RuleVersion.objects.select_for_update().filter(pk=rid).values(
        'id', 'rule_key', 'valid_from_ad', 'value', 'approved_at', 'created_by_id', 'supersedes_id').first()
    if not r:
        raise NotFoundError('rule not found')
    if r['approved_at']:
        raise ConflictError('this rule version is already approved')
    if actor_id and r['created_by_id'] and str(r['created_by_id']) == str(actor_id):
        raise ForbiddenError('a different platform administrator must approve a rule version you added')
    issues = rule_value_issues(r['rule_key'], r['value'])
    if issues:
        raise ValidationError(issues)
    RuleVersion.objects.filter(pk=rid).update(approved_by_id=actor_id, approved_at=Now(), approval_source=source, approval_note=note)
    if r['supersedes_id']:
        day_before = r['valid_from_ad'] - timedelta(days=1)
        RuleVersion.objects.filter(pk=r['supersedes_id']).update(valid_to_ad=Coalesce(F('valid_to_ad'), Value(day_before)))
    audit('approve', 'rule_version', actor_id=actor_id, row_id=rid, after={'source': source, 'note': note, 'ruleKey': r['rule_key']})
    _notify_payroll_staff(str(rid), r['rule_key'], r['valid_from_ad'])
    return {'ok': True}


def _notify_payroll_staff(rid: str, rule_key: str, valid_from) -> None:
    """Tell HR, payroll admins and admins of EVERY company that a statutory value changed (it applies to all of them)."""
    from hajiri.core.users import user_ids_with_role
    from hajiri.db.models import Company
    from hajiri.notifications.service import notify
    for cid in Company.objects.values_list('id', flat=True):
        cid = str(cid)
        for uid in dict.fromkeys([*user_ids_with_role(cid, 'hr'), *user_ids_with_role(cid, 'payroll_admin')]):
            notify(company_id=cid, user_id=uid, template='payroll.rule.approved', title='Statutory rule changed',
                   body=f'A new version of {rule_key} applies from {valid_from}. Pay runs for periods from that date use it.',
                   payload={'ruleId': rid, 'ruleKey': rule_key})


def _notify_platform_admins(rid: str, rule_key: str, valid_from, exclude: str | None) -> None:
    from hajiri.core.companies import platform_admin_ids
    from hajiri.db.models import AppUser
    from hajiri.notifications.service import notify
    homes = dict(AppUser.objects.filter(pk__in=platform_admin_ids()).values_list('id', 'company_id'))
    for uid, cid in homes.items():
        if str(uid) != str(exclude or ''):
            notify(company_id=cid and str(cid), user_id=str(uid), template='payroll.rule.pending', title='Statutory rule to approve',
                   body=f'A new version of {rule_key} (from {valid_from}) waits for a second platform administrator.',
                   payload={'ruleId': rid, 'ruleKey': rule_key})


# ---------------------------------------------------------------- components, structures, assignments

COMPONENT_FIELDS = ('code', 'company_id', 'name_en', 'name_ne', 'type', 'formula', 'condition', 'depends_on_payment_days', 'taxable',
                    'statutory', 'rounding', 'sort_order', 'active', 'allow_negative')
NEGATIVE_ONLY_EARNINGS = 'only earnings can allow negative one-time amounts (a reversal or recovery line)'


def components(company_id: str):
    return SalaryComponent.objects.for_company(company_id)


def list_components(user: AuthUser) -> dict:
    require_payroll(user)
    r = components(_cid(user)).order_by('sort_order', 'code').values(*COMPONENT_FIELDS)
    return {'components': [strs(c, 'company_id') for c in r]}


_MISSING = object()


def check_formulas(company_id: str, code: str, formula=_MISSING, condition=_MISSING) -> None:
    all_ = list(components(company_id).values('code', 'formula', 'condition'))
    known = [c['code'] for c in all_] + [code]
    for label, src in (('formula', formula), ('condition', condition)):
        if src is not _MISSING and src:
            err = validate_formula(src, known)
            if err:
                raise BadRequestError(f'{label}: {err}')
    # A component may not depend on itself, directly or through others.
    codes = set(known)
    graph: dict[str, list] = {c['code']: [c['formula'], c['condition']] for c in all_}
    cur = graph.get(code, [None, None])
    graph[code] = [formula if formula is not _MISSING else cur[0], condition if condition is not _MISSING else cur[1]]
    deps: dict[str, list[str]] = {}
    for c, srcs in graph.items():
        refs: list[str] = []
        for src in srcs:
            if src:
                try:
                    for r in formula_references(src):
                        if r in codes and r not in refs:
                            refs.append(r)
                except Exception:  # noqa: BLE001 - an invalid stored formula is reported when it runs
                    pass
        deps[c] = refs
    path: list[str] = []
    state: dict[str, int] = {}

    def visit(c: str):
        if state.get(c) == 2:
            return None
        if state.get(c) == 1:
            return [*path[path.index(c):], c]
        state[c] = 1
        path.append(c)
        for d in deps.get(c, []):
            cyc = visit(d)
            if cyc:
                return cyc
        path.pop()
        state[c] = 2
        return None
    cycle = visit(code)
    if cycle:
        raise BadRequestError(f"formula refers back to itself: {' → '.join(cycle)}")


@transaction.atomic
def create_component(user: AuthUser, body: dict) -> dict:
    require_payroll(user)
    b = validate(ComponentIn, body)
    cid = _cid(user)
    check_formulas(cid, b['code'], b.get('formula'), b.get('condition'))
    if b.get('allowNegative') and b['type'] != SalaryComponent.Type.EARNING:
        raise BadRequestError(NEGATIVE_ONLY_EARNINGS)
    SalaryComponent.objects.create(
        company_id=cid, code=b['code'], name_en=b['nameEn'], name_ne=b.get('nameNe'), type=b['type'], formula=b.get('formula'),
        condition=b.get('condition'), depends_on_payment_days=b['dependsOnPaymentDays'], taxable=b['taxable'], rounding=b['rounding'],
        sort_order=b['sortOrder'], active=b['active'], allow_negative=bool(b.get('allowNegative')))
    audit('create', 'salary_component', actor_id=user.id, row_id=b['code'], after=b)
    return {'code': b['code']}


@transaction.atomic
def update_component(user: AuthUser, code: str, body: dict) -> dict:
    require_payroll(user)
    b = validate(ComponentPatchIn, body)
    cid = _cid(user)
    found = components(cid).filter(code=code)
    cur = found.values(*COMPONENT_FIELDS).first()
    if not cur:
        raise NotFoundError('component not found')
    # Statutory components (SSF, PF, TDS) follow the law, not the company: their formula, type, condition, taxability
    # and whether they apply at all cannot be changed (sending the current value back is fine).
    if cur['statutory'] and ('formula' in b or 'type' in b or any(
            k in b and b[k] is not None and b[k] != cur[col] for k, col in (('active', 'active'), ('taxable', 'taxable')))
            or ('condition' in b and b['condition'] != cur['condition'])):
        raise ForbiddenError('statutory components are locked')
    check_formulas(cid, code, b['formula'] if 'formula' in b else _MISSING, b['condition'] if 'condition' in b else _MISSING)
    if b.get('allowNegative') and (cur['statutory'] or cur['type'] != SalaryComponent.Type.EARNING):
        raise BadRequestError(NEGATIVE_ONLY_EARNINGS)
    changes = {col: b[key] for key, col in (('nameEn', 'name_en'), ('nameNe', 'name_ne'), ('dependsOnPaymentDays', 'depends_on_payment_days'),
                                            ('taxable', 'taxable'), ('rounding', 'rounding'), ('sortOrder', 'sort_order'), ('active', 'active'),
                                            ('allowNegative', 'allow_negative'))
               if b.get(key) is not None}
    # formula and condition may be cleared (null); the others keep their value when left out.
    changes.update({k: b[k] for k in ('formula', 'condition') if k in b})
    if changes:
        found.update(**changes)
    audit('update', 'salary_component', actor_id=user.id, row_id=code, before=strs(dict(cur), 'company_id'), after=b)
    return {'ok': True}


def structures(company_id: str):
    return SalaryStructure.objects.for_company(company_id)


def list_structures(user: AuthUser) -> dict:
    require_payroll(user)
    versions = SalaryStructureVersion.objects.order_by('version')
    out = []
    for s in structures(_cid(user)).order_by('code').prefetch_related(Prefetch('salary_structure_versions', queryset=versions)):
        vs = [{'id': str(v.id), 'version': v.version, 'components': v.components, 'frozenAt': v.frozen_at}
              for v in s.salary_structure_versions.all()]
        out.append({'id': str(s.id), 'code': s.code, 'name_en': s.name_en, 'name_ne': s.name_ne, 'versions': vs or None})
    return {'structures': out}


@transaction.atomic
def update_structure(user: AuthUser, id_: str, body: dict) -> dict:
    """PATCH /payroll/structures/:id: rename a structure (English and Nepali names). The code and the versions, which
    payslips refer to, are unchanged."""
    require_payroll(user)
    sid = parse_uuid(id_)
    b = plain(validate(StructurePatchIn, body))
    s = structures(_cid(user)).select_for_update().filter(pk=sid).values('name_en', 'name_ne').first()
    if not s:
        raise NotFoundError('structure not found')
    name_ne = (b.get('nameNe') or '').strip() or None
    SalaryStructure.objects.filter(pk=sid).update(name_en=b['nameEn'].strip(), name_ne=name_ne)
    audit('update', 'salary_structure', actor_id=user.id, row_id=str(sid), before={'nameEn': s['name_en'], 'nameNe': s['name_ne']},
          after={'nameEn': b['nameEn'].strip(), 'nameNe': name_ne})
    return {'id': str(sid), 'nameEn': b['nameEn'].strip(), 'nameNe': name_ne}


@transaction.atomic
def create_structure(user: AuthUser, body: dict) -> dict:
    require_payroll(user)
    b = plain(validate(StructureIn, body))
    s = SalaryStructure.objects.create(company_id=_cid(user), code=b['code'], name_en=b['nameEn'],
                                       name_ne=(b.get('nameNe') or '').strip() or None)
    v = SalaryStructureVersion.objects.create(structure=s, version=1, components=b['components'])
    audit('create', 'salary_structure', actor_id=user.id, row_id=str(s.pk), after=b)
    return {'id': str(s.pk), 'versionId': str(v.pk)}


@transaction.atomic
def add_structure_version(user: AuthUser, id_: str, body: dict) -> dict:
    require_payroll(user)
    sid = parse_uuid(id_)
    b = plain(validate(StructureVersionIn, body))
    # The structure row is locked so two new versions cannot take the same number.
    if not structures(_cid(user)).select_for_update(no_key=True).filter(pk=sid).exists():
        raise NotFoundError('structure not found')
    last = SalaryStructureVersion.objects.filter(structure_id=sid).aggregate(n=Max('version'))['n'] or 0
    v = SalaryStructureVersion.objects.create(structure_id=sid, version=last + 1, components=b['components'])
    audit('create', 'salary_structure_version', actor_id=user.id, row_id=str(v.pk), after=b)
    return {'id': str(v.pk), 'version': v.version}


def list_assignments(user: AuthUser, query: dict) -> dict:
    """The assignments in force, and `lockedThrough`: the end of the latest period with a locked regular run (a salary
    starting on or before it is backdated and needs a second HR user's approval)."""
    require_payroll(user)
    qy = plain(validate(EmployeeQueryIn, query))
    cid = _cid(user)
    qs = AssignmentFilter(qy, queryset=SalaryAssignment.objects.for_company(cid)).qs
    r = (qs.order_by('employee__emp_code', '-valid__startswith')
         .values('employee_id', 'structure_version_id', 'valid', 'base_amounts', 'created_at', 'wage_basis', 'wage_rate',
                 emp_code=F('employee__emp_code'),
                 name_en=F('employee__name_en'), structure_code=F('structure_version__structure__code'),
                 version=F('structure_version__version')))
    out = []
    for a in r:
        a['valid'] = range_text(a['valid'])
        a['wage_rate'] = None if a['wage_rate'] is None else f"{a['wage_rate']:.2f}"
        out.append(strs(a, 'employee_id', 'structure_version_id'))
    through = (PayrollRun.objects.filter(company_id=cid, run_type=RunType.REGULAR, locked_at__isnull=False)
               .aggregate(m=Max('period__end_ad'))['m'])
    return {'assignments': out, 'lockedThrough': through.isoformat() if through else None}


def assignment_history(user: AuthUser, query: dict) -> dict:
    """GET /payroll/assignments/history?employeeId=: the salary in force, every version replaced, and each change with
    its amounts. Payroll roles only; the amounts in the audit log are decrypted here and nowhere else."""
    require_payroll(user)
    qy = plain(validate(EmployeeQueryIn, query))
    if not qy.get('employeeId'):
        raise BadRequestError('employeeId required')
    out = salary_history.history(_cid(user), qy['employeeId'])
    if not out:
        raise NotFoundError('employee not found')
    return out


def _checked_assignment(cid: str, b: dict) -> list[dict]:
    """The structure version's components once the assignment is known to be valid (employee, structure, amounts)."""
    if not _employee_in(cid, b['employeeId']):
        raise NotFoundError('employee not found')
    sv = SalaryStructureVersion.objects.for_company(cid).filter(pk=b['structureVersionId']).values_list('components', flat=True).first()
    if sv is None:
        raise NotFoundError('salary structure version not found')
    in_structure = {c['code'] for c in sv}
    unknown = [c for c in b['baseAmounts'] if c not in in_structure]
    if unknown:
        raise BadRequestError(f"not components of this salary structure: {', '.join(unknown)}")
    basis = b.get('wageBasis') or 'monthly'
    if basis == 'monthly':
        if b.get('wageRate') is not None:
            raise BadRequestError('a monthly salary has no wage rate: give its amounts')
        if not b['baseAmounts']:
            raise BadRequestError('baseAmounts needs at least one component amount')
        return sv
    # A daily or hourly wage pays BASIC from the rate.
    if b.get('wageRate') is None or not Decimal(b['wageRate']) > 0:
        raise BadRequestError(f'a {basis} wage needs its rate')
    if 'BASIC' in b['baseAmounts']:
        raise BadRequestError(f'with a {basis} wage BASIC is the rate times the days or hours paid; leave its amount out')
    basic = SalaryComponent.objects.for_company(cid).filter(code='BASIC').values('formula').first()
    if 'BASIC' not in in_structure or basic is None or basic['formula']:
        raise BadRequestError(f'a {basis} wage needs a salary structure with a BASIC component that has no formula')
    return sv


def _write_assignment(b: dict, actor_id: str, extra_audit: dict | None = None) -> dict:
    """Effective-dated: the assignment in force on the start date is closed the day before and later ones
    are superseded, both kept in salary_assignment_history."""
    return salary_history.write_assignment(b, actor_id, extra_audit)


def _assignment_changes(cid: str, b: dict, backdated_through=None) -> list[dict]:
    """What the approving HR user sees for a salary request: structure, start and each amount against the current one."""
    cur = (SalaryAssignment.objects.filter(employee_id=b['employeeId'], valid__upper_inf=True)
           .values('base_amounts', 'wage_basis', 'wage_rate', name=F('structure_version__structure__name_en')).first()) or {}
    new_name = (SalaryStructureVersion.objects.for_company(cid).filter(pk=b['structureVersionId'])
                .values_list('structure__name_en', flat=True).first())
    old_amounts = cur.get('base_amounts') or {}
    out = [{'field': 'structure', 'label': 'Salary structure', 'from': cur.get('name'), 'to': new_name},
           {'field': 'from', 'label': 'Effective from', 'from': None, 'to': b['from']}]
    old_basis, new_basis = cur.get('wage_basis') or 'monthly', b.get('wageBasis') or 'monthly'
    old_rate = None if cur.get('wage_rate') is None else f"{cur['wage_rate']:.2f}"
    if (old_basis, old_rate) != (new_basis, b.get('wageRate')):
        out.append({'field': 'wage', 'label': 'Wage basis and rate', 'from': f'{old_basis} {old_rate or ""}'.strip() if cur else None,
                    'to': f"{new_basis} {b.get('wageRate') or ''}".strip()})
    if backdated_through:
        out.append({'field': 'backdated', 'label': 'Backdated', 'from': None,
                    'to': f'changes pay already locked (up to {backdated_through.isoformat()}); an arrears run pays or recovers the difference'})
    for code in sorted(set(old_amounts) | set(b['baseAmounts'])):
        frm, to = old_amounts.get(code), b['baseAmounts'].get(code)
        if frm != to:
            out.append({'field': code, 'label': code, 'from': None if frm is None else str(frm), 'to': None if to is None else str(to)})
    return out


def create_assignment(user: AuthUser, body: dict) -> dict:
    """POST /payroll/assignments. With people.policy.makerChecker on (the default) the new salary waits for a different
    HR user's approval in the approval inbox: {'ok', 'pending': True, 'requestId', 'backdated'}. A backdated
    salary (starting on or before the end of pay already locked) always waits for that approval, even with
    maker-checker off."""
    from hajiri.people.change_requests import create_change_request, second_approvers
    from hajiri.people.service import people_policy
    require_payroll(user)
    b = plain(validate(AssignmentIn, body))
    cid = _cid(user)
    assert_not_self(user, b['employeeId'], 'another HR or payroll user must set your own salary')
    _checked_assignment(cid, b)
    through = salary_history.locked_pay_through(cid, b['employeeId'])
    backdated = through is not None and b['from'] <= through.isoformat()
    maker_checker = people_policy(cid)['makerChecker']
    if maker_checker or backdated:
        if not maker_checker and not second_approvers(cid, user.id, b['employeeId']):
            raise ConflictError(f'this salary starts on or before {through.isoformat()}, inside pay already locked, so another HR '
                                'user or administrator must approve it and nobody else can: add one who can, or pay the '
                                'difference as a one-time input in an arrears or off-cycle run')
        with transaction.atomic():
            created = create_change_request(company_id=cid, employee_id=b['employeeId'], requested_by=user.id, section='salary',
                                            value=b, reason='Backdated salary set by HR' if backdated else 'Salary set by HR',
                                            by_hr=True, changes=_assignment_changes(cid, b, through if backdated else None))
            audit('create', 'profile_change_request', actor_id=user.id, row_id=created['id'],
                  after={'section': 'salary', 'employeeId': b['employeeId'], 'from': b['from'], 'byHr': True,
                         'backdated': backdated})
        return {'ok': True, 'pending': True, 'requestId': created['id'], 'backdated': backdated}
    with transaction.atomic():
        r = _write_assignment(b, user.id)
    return {'ok': True, **r}


def apply_salary_request(*, company_id: str, employee_id: str, value: dict, actor_id: str, requested_by: str,
                         request_id: str) -> None:
    """An approved maker-checker salary (people.change_requests): checked again and written as the approver."""
    b = plain(validate(AssignmentIn, value))
    if b['employeeId'] != str(employee_id):
        raise ConflictError('this salary request does not match its employee')
    _checked_assignment(company_id, b)
    _write_assignment(b, actor_id, {'requestedBy': requested_by, 'requestId': request_id})


# ---------------------------------------------------------------- declarations and loans

DECL_ROW_FIELDS = ('id', 'employee_id', 'fiscal_year_start', 'life_premium', 'health_premium', 'cit_monthly', 'medical_cost',
                   'other_retirement_annual', 'status', 'verified_by_id', 'verified_at', 'updated_at', 'donation', 'cit_from_month',
                   'cit_prev_monthly')


def _decl_row(r: dict | None) -> dict | None:
    if not r:
        return None
    r = strs(column_row(TaxDeclaration, r), 'id', 'employee_id', 'verified_by')
    for k in ('life_premium', 'health_premium', 'cit_monthly', 'medical_cost', 'other_retirement_annual', 'donation', 'cit_prev_monthly'):
        if r.get(k) is not None:
            r[k] = str(r[k])
    return r


def _own_or_payroll(user: AuthUser, employee_id: str | None) -> str:
    employee_id = employee_id or user.employee_id
    if not employee_id:
        raise BadRequestError('employeeId required')
    assert_manages(user, employee_id)
    if employee_id != user.employee_id and not has_module(user, 'payroll'):
        raise ForbiddenError()
    return employee_id


def get_declaration(user: AuthUser, query: dict) -> dict:
    qy = plain(validate(DeclarationQueryIn, query))
    employee_id = _own_or_payroll(user, qy.get('employeeId'))
    cid = _cid(user)
    d = _decl_row(TaxDeclaration.objects.for_company(cid).filter(employee_id=employee_id, fiscal_year_start=qy['fiscalYearStart'])
                  .values(*DECL_ROW_FIELDS).first())
    pending = pending_tax_savings(employee_id, qy['fiscalYearStart']) if d or _employee_in(cid, employee_id) else None
    return {'declaration': d, 'pending': pending}


def put_declaration(user: AuthUser, body: dict) -> dict:
    """
    HR entering a declaration for someone else records it as verified (HR is the verifier). Everyone's own
    declaration, including an HR user's, goes to HR as a tax savings request and only counts once approved.
    """
    b = plain(validate(DeclarationIn, body))
    employee_id = _own_or_payroll(user, b.get('employeeId'))
    cid = _cid(user)
    if not _employee_in(cid, employee_id):
        raise NotFoundError('employee not found')
    values = {k: b[k] for k in DECL_FIELDS}
    fy = b['fiscalYearStart']
    if employee_id == user.employee_id:
        if not b['submit']:
            raise BadRequestError('drafts are not kept; submit the declaration when it is ready')
        with transaction.atomic():
            lock_employee(employee_id)
            req = submit_tax_savings(user, cid, employee_id, fy, values)
        return {'ok': True, 'requestId': req['id'], 'status': 'pending'}
    columns = {DECL_COLUMNS[k]: v for k, v in values.items()}
    with transaction.atomic():
        if b['submit']:
            verify(employee_id, fy, columns, user.id)
        else:
            TaxDeclaration.objects.update_or_create(
                employee_id=employee_id, fiscal_year_start=fy,
                defaults={**columns, 'cit_from_month': None, 'cit_prev_monthly': 0, 'status': TaxDeclaration.Status.DRAFT,
                          'verified_by_id': None, 'verified_at': None, 'updated_at': Now()})
        audit('upsert', 'tax_declaration', actor_id=user.id, row_id=employee_id, after=b)
    return {'ok': True, 'status': TaxDeclaration.Status.VERIFIED if b['submit'] else TaxDeclaration.Status.DRAFT}


def verify_declaration(user: AuthUser, employee_id: str, body: dict) -> dict:
    require_payroll(user)
    eid = parse_uuid(employee_id)
    b = validate(DeclarationVerifyIn, body)
    cid = _cid(user)
    if not _employee_in(cid, eid):
        raise NotFoundError('declaration not found')
    assert_not_self(user, eid, 'you cannot verify your own declaration')
    pending = pending_tax_savings(eid, b['fiscalYearStart'])
    with transaction.atomic():
        if pending:
            decide_tax_savings(user, pending, 'approved' if b['decision'] == 'verified' else 'rejected', b.get('reason'))
            return {'ok': True}
        n = (TaxDeclaration.objects.for_company(cid).filter(employee_id=eid, fiscal_year_start=b['fiscalYearStart'])
             .update(status=b['decision'], verified_by_id=user.id, verified_at=Now()))
        if not n:
            raise NotFoundError('declaration not found')
        audit(b['decision'], 'tax_declaration', actor_id=user.id, row_id=eid,
              after={'fiscalYearStart': b['fiscalYearStart'], **({'reason': b['reason']} if b.get('reason') else {})})
    return {'ok': True}


LOAN_FIELDS = ('id', 'employee_id', 'kind', 'principal', 'emi', 'start_bs_year', 'start_bs_month', 'installments', 'status', 'note',
               'created_by_id', 'created_at')


def list_loans(user: AuthUser, query: dict) -> dict:
    require_payroll(user)
    qy = plain(validate(EmployeeQueryIn, query))
    repaid = sum_of(LoanInstallment.objects.filter(loan_id=OuterRef('pk')), 'amount', group='loan_id')
    qs = LoanFilter(qy, queryset=Loan.objects.for_company(_cid(user))).qs
    r = qs.annotate(repaid=repaid).order_by('-created_at').values(*LOAN_FIELDS, 'repaid', emp_code=F('employee__emp_code'))
    out = []
    for ln in r:
        ln = column_row(Loan, ln)
        ln['repaid'] = str(ln['repaid'])
        out.append(strs(ln, 'id', 'employee_id', 'created_by'))
    return {'loans': out}


@transaction.atomic
def create_loan(user: AuthUser, body: dict) -> dict:
    require_payroll(user)
    b = plain(validate(LoanIn, body))
    with localcontext(ENGINE_CONTEXT):
        if not D(b['emi']) > 0 or not D(b['principal']) > 0:
            raise BadRequestError('principal and emi must be positive')
        installments = int(ceil(D(b['principal']) / D(b['emi'])))
    if not _employee_in(_cid(user), b['employeeId']):
        raise NotFoundError('employee not found')
    assert_not_self(user, b['employeeId'], 'another HR or payroll user must record a loan or advance to you')
    r = Loan.objects.create(employee_id=b['employeeId'], kind=b['kind'], principal=b['principal'], emi=b['emi'],
                            start_bs_year=b['startBsYear'], start_bs_month=b['startBsMonth'], installments=installments,
                            note=b.get('note'), created_by_id=user.id)
    audit('create', 'loan', actor_id=user.id, row_id=str(r.pk), after=b)
    return {'id': str(r.pk), 'installments': installments}


@transaction.atomic
def update_loan(user: AuthUser, id_: str, body: dict) -> dict:
    """PATCH /payroll/loans/:id: change the instalment, pause or resume recovery, or close the loan. Instalments already
    recovered are never changed. Refused while a run that is calculated but not locked recovers this loan (calculate
    it again after the change), and closing a loan with money still owed needs a reason (written off, or repaid
    outside payroll), which is audited."""
    require_payroll(user)
    lid = parse_uuid(id_)
    b = plain(validate(LoanPatchIn, body))
    loan = Loan.objects.for_company(_cid(user)).select_for_update().filter(pk=lid).first()
    if not loan:
        raise NotFoundError('loan not found')
    assert_not_self(user, loan.employee_id, 'another HR or payroll user must change a loan or advance of yours')
    if loan.status == Loan.Status.CLOSED:
        raise ConflictError('this loan is closed')
    open_run = (Payslip.objects.filter(employee_id=loan.employee_id, run__locked_at__isnull=True,
                                       inputs_snapshot__result__loanInstallments__contains=[{'loanId': str(lid)}])
                .exclude(run__status=PayrollRun.Status.CANCELLED).values_list('run_id', flat=True).first())
    if open_run:
        raise ConflictError('a pay run that is calculated but not locked recovers this loan; reopen or cancel that run, change the '
                            'loan, then calculate the run again')
    paid = LoanInstallment.objects.filter(loan_id=lid)
    with localcontext(ENGINE_CONTEXT):
        repaid = sum((D(a) for a in paid.values_list('amount', flat=True)), D(0))
        remaining = D(loan.principal) - repaid
        changes: dict = {}
        if 'emi' in b:
            if not D(b['emi']) > 0:
                raise BadRequestError('the instalment must be positive')
            changes['emi'] = b['emi']
            changes['installments'] = paid.count() + (int(ceil(remaining / D(b['emi']))) if remaining > 0 else 0)
    if b.get('status') and b['status'] != loan.status:
        if b['status'] == Loan.Status.CLOSED and remaining > 0 and not b.get('reason'):
            raise BadRequestError(f'Rs {remaining:.2f} is still owed: give a reason to close the loan (written off, or repaid outside payroll)')
        changes['status'] = b['status']
    if 'note' in b:
        changes['note'] = (b.get('note') or '').strip() or None
    if not changes:
        raise BadRequestError('nothing to change')
    before = {k: str(getattr(loan, k)) if getattr(loan, k) is not None else None for k in changes}
    Loan.objects.filter(pk=lid).update(**changes)
    audit('update', 'loan', actor_id=user.id, row_id=str(lid), before=before,
          after={**{k: str(v) if v is not None else None for k, v in changes.items()}, 'reason': b.get('reason'),
                 'remaining': f'{remaining:.2f}'})
    return {'id': str(lid), **{k: str(v) if v is not None else None for k, v in changes.items()}, 'remaining': f'{remaining:.2f}'}


# ---------------------------------------------------------------- periods and runs (wizard)

def _with_calendar(periods: list[dict]) -> list[dict]:
    """Each period with the provenance of its BS month (calendar: status official/secondary/projected, source;
    hajiri/core/bs_months.py), so that a projected month says so wherever periods are listed."""
    from hajiri.core.bs_months import statuses
    found = statuses((p['bs_year'], p['bs_month']) for p in periods)
    for p in periods:
        st = found.get((p['bs_year'], p['bs_month']))
        p['calendar'] = st and {k: st[k] for k in ('status', 'projected', 'sourceRef', 'note')}
    return periods


def _projected_override(user: AuthUser, bs_year: int, bs_month: int, override: dict | None, action: str, **context) -> None:
    """A projected BS month needs an explicit, audited reason (409 projected_calendar_month without one)."""
    from hajiri.core.bs_months import require_projected_override
    require_projected_override(actor_id=user.id, company_id=_cid(user), bs_year=bs_year, bs_month=bs_month, override=override,
                               action=action, context=context)


def list_periods(user: AuthUser) -> dict:
    require_payroll(user)
    r = svc.periods(_cid(user)).order_by('-bs_year', '-bs_month').values()
    return {'periods': _with_calendar([svc._period(p) for p in r])}


@transaction.atomic
def create_period(user: AuthUser, body: dict) -> dict:
    require_payroll(user)
    b = validate(PeriodIn, body)
    _projected_override(user, b['bsYear'], b['bsMonth'], b.get('projectedOverride'), 'payroll_period')
    try:
        return {'period': _with_calendar([svc.ensure_period(_cid(user), b['bsYear'], b['bsMonth'])])[0]}
    except BsRangeError as e:
        raise BadRequestError(f"BS {b['bsYear']}-{b['bsMonth']} is outside the supported calendar: {e}")


RUN_LIST_FIELDS = ('id', 'period_id', 'run_type', 'status', 'totals', 'maker_id', 'checker_id', 'computed_at', 'approved_at', 'locked_at',
                   'disbursed_at', 'filed_at', 'created_at')


def list_runs(user: AuthUser) -> dict:
    require_payroll(user)
    r = (svc.runs(_cid(user)).order_by('-created_at')
         .values(*RUN_LIST_FIELDS, bs_year=F('period__bs_year'), bs_month=F('period__bs_month')))
    return {'runs': [strs(x_, 'id', 'period_id', 'maker_id', 'checker_id') for x_ in r]}


@transaction.atomic
def create_run(user: AuthUser, body: dict) -> dict:
    require_payroll(user)
    b = plain(validate(RunIn, body))
    cid = _cid(user)
    p = svc.get_period(cid, b['periodId'])
    _projected_override(user, p['bs_year'], p['bs_month'], b.get('projectedOverride'), 'payroll_run', periodId=p['id'],
                        runType=b['runType'])
    if b['runType'] == RunType.REGULAR:
        dup = (svc.runs(cid).filter(period_id=p['id'], run_type=RunType.REGULAR).exclude(status=RunStatus.CANCELLED)
               .order_by('-created_at').values('id', 'locked_at').first())
        if dup:
            raise ConflictError('a locked regular run already exists for this period; use a supplementary or arrears run' if dup['locked_at']
                                else f"a regular run already exists for this period ({dup['id']}); continue that run instead")
    refs = [str(r) for r in (b.get('referencesRunIds') or ([b['referencesRunId']] if b.get('referencesRunId') else []))]
    if b['runType'] == RunType.ARREARS and not refs:
        raise BadRequestError('arrears runs need referencesRunId')
    emp_ids = b.get('employeeIds')
    if b['runType'] == RunType.FINAL_SETTLEMENT:
        if not (emp_ids and len(emp_ids) == 1):
            raise BadRequestError('final settlement runs need exactly one employeeId')
        ex = Employee.objects.for_company(cid).filter(pk=emp_ids[0]).values('exit_date').first()
        if not ex:
            raise NotFoundError('employee not found')
        if not ex['exit_date']:
            raise BadRequestError('final settlement needs an exit date on the employee record')
        if ex['exit_date'].isoformat() > p['end_ad']:
            raise BadRequestError('the exit date is after this period; pick the period containing the exit date')
        settlement.assert_one_settlement(cid, str(emp_ids[0]), ex['exit_date'].isoformat())
    if emp_ids:
        own = Employee.objects.for_company(cid).filter(pk__in=emp_ids).count()
        if own != len(set(emp_ids)):
            raise NotFoundError('one or more employees not found')
    for rid in dict.fromkeys(refs):
        ref = svc.get_run(cid, rid)
        if not ref['locked_at']:
            raise BadRequestError('referenced run must be locked')
        if b['runType'] == RunType.ARREARS and ref['run_type'] not in svc.ARREARS_SOURCES:
            raise BadRequestError('arrears can only correct a locked regular or final settlement run')
    params = {**({'employeeIds': emp_ids} if emp_ids is not None else {}), **({'noticePay': b['noticePay']} if b.get('noticePay') else {}),
              **({'referencesRunIds': list(dict.fromkeys(refs))} if b.get('referencesRunIds') else {})}
    r = PayrollRun.objects.create(company_id=cid, period_id=p['id'], run_type=b['runType'], references_run_id=refs[0] if refs else None,
                                  params=params, notes=b.get('notes'), maker_id=user.id)
    audit('create', 'payroll_run', actor_id=user.id, row_id=str(r.pk), after=b)
    return {'id': str(r.pk)}


@transaction.atomic
def create_bonus_run(user: AuthUser, body: dict) -> dict:
    require_payroll(user)
    b = plain(validate(BonusRunIn, body))
    cid = _cid(user)
    p = svc.get_period(cid, b['periodId'])
    _projected_override(user, p['bs_year'], p['bs_month'], b.get('projectedOverride'), 'payroll_run', periodId=p['id'],
                        runType=RunType.BONUS)
    alloc = svc.bonus_allocation(cid, b['fiscalYearStart'], b['netProfit'])
    params = {'fiscalYearStart': b['fiscalYearStart'], 'netProfit': b['netProfit'], 'pool': alloc['pool'], 'bonusByEmployee': alloc['byEmployee'],
              'detail': alloc['detail'], 'employeeIds': list(alloc['byEmployee'])}
    r = PayrollRun.objects.create(company_id=cid, period_id=p['id'], run_type=RunType.BONUS, params=params, maker_id=user.id)
    audit('create', 'payroll_run', actor_id=user.id, row_id=str(r.pk), after={'runType': 'bonus', 'pool': alloc['pool']})
    return {'id': str(r.pk), 'pool': alloc['pool'], 'allocation': alloc['detail']}


@transaction.atomic
def create_festival_run(user: AuthUser, body: dict) -> dict:
    """An off-cycle run that pays the festival allowance (Labour Act Sec 37, as the payroll rules set it) to everyone
    not yet paid it this fiscal year, before the festival. The regular run of the festival month then sees it paid."""
    require_payroll(user)
    b = plain(validate(FestivalRunIn, body))
    cid = _cid(user)
    p = svc.get_period(cid, b['periodId'])
    _projected_override(user, p['bs_year'], p['bs_month'], b.get('projectedOverride'), 'payroll_run', periodId=p['id'],
                        runType=RunType.OFF_CYCLE)
    from engines.bs_calendar import ad_to_bs, fiscal_year_of
    fy = fiscal_year_of(ad_to_bs(p['start_ad']))
    if svc.open_festival_run(cid, fy.start_ad, fy.end_ad):
        raise ConflictError('a festival allowance run for this fiscal year is already open; continue that run instead')
    r = PayrollRun.objects.create(company_id=cid, period_id=p['id'], run_type=RunType.OFF_CYCLE, params={'festival': True},
                                  notes=b.get('notes') or 'Festival allowance', maker_id=user.id)
    audit('create', 'payroll_run', actor_id=user.id, row_id=str(r.pk), after={'runType': 'off_cycle', 'festival': True})
    return {'id': str(r.pk)}


def run_payslips(run_id: str) -> list[dict]:
    """The payslips of a run (already loaded through the company), flagged ones first."""
    flagged = ExpressionWrapper(~Q(flags=[]), output_field=BooleanField())
    r = (Payslip.objects.filter(run_id=run_id).order_by(flagged.desc(), 'employee__emp_code')
         .values('id', 'employee_id', 'paid_days', 'lop_days', 'ot_hours', 'gross', 'tds', 'employee_statutory', 'employer_statutory',
                 'total_deductions', 'net', 'flags', 'published_at', emp_code=F('employee__emp_code'), name_en=F('employee__name_en')))
    return [strs(s, 'id', 'employee_id') for s in r]


def run_detail(user: AuthUser, id_: str) -> dict:
    require_payroll(user)
    cid = _cid(user)
    run = svc.get_run(cid, parse_uuid(id_))
    p = svc.get_period(cid, run['period_id'])
    return {'run': run, 'period': p, 'payslips': run_payslips(run['id'])}


def run_preflight(user: AuthUser, id_: str) -> dict:
    require_payroll(user)
    cid = _cid(user)
    with transaction.atomic():
        run = svc.get_run(cid, parse_uuid(id_))
        pf = svc.preflight(cid, run)
        if run['status'] in (RunStatus.DRAFT, RunStatus.PREFLIGHT_FAILED):
            svc.runs(cid).filter(pk=run['id']).update(status=RunStatus.DRAFT if pf['ok'] else RunStatus.PREFLIGHT_FAILED, preflight=pf)
    return pf


def _queued_message(n: int) -> str:
    return (f'{n} days of attendance are not calculated yet. They are queued, and the background worker calculates them '
            'within a few minutes; try again after that.')


def run_lock_attendance(user: AuthUser, id_: str) -> dict:
    """Lock the period's attendance. Days of salaried employees that have no record yet, or no shift and the old
    classification, are calculated first: once the period is locked they could never be. Too many to do at
    once are queued, and the lock waits for them (409)."""
    from hajiri.attendance.service import lock_attendance
    require_payroll(user)
    cid = _cid(user)
    run = svc.get_run(cid, parse_uuid(id_))
    p = svc.get_period(cid, run['period_id'])
    done = {'recalculated': 0, 'queued': 0, 'failed': 0}
    if not p['attendance_locked_at']:
        salaried = [e for e in svc.active_employees(cid, p, {}) if e['assignment']]
        done = completeness.refresh_days(completeness.employment_windows(salaried, p['start_ad'], p['end_ad'],
                                                                         until=completeness.today()), 'payroll_lock')
        if done['queued']:
            raise ConflictError(_queued_message(done['queued']))
    with transaction.atomic():
        n = lock_attendance(cid, p['start_ad'], p['end_ad'])
        svc.periods(cid).filter(pk=p['id']).update(attendance_locked_at=Coalesce(F('attendance_locked_at'), Now()))
        audit('lock_attendance', 'payroll_period', actor_id=user.id, row_id=p['id'],
              after={'locked': n, 'calculatedFirst': done['recalculated'], 'failed': done['failed']})
    return {'locked': n, 'calculatedFirst': done['recalculated'], 'failed': done['failed']}


def run_missing_days(user: AuthUser, id_: str) -> dict:
    """'Calculate missing days': the days this run pays that have no attendance record, or no shift and the old
    classification, are calculated now (or queued when there are many). Writes attendance only, never payroll."""
    require_payroll(user)
    cid = _cid(user)
    run = svc.get_run(cid, parse_uuid(id_))
    pp = svc.pay_period(cid, run, svc.get_period(cid, run['period_id']))
    if pp.get('attendance_locked_at'):
        raise ConflictError('attendance for the period is locked, so days without a record can no longer be calculated; '
                            'calculate the run anyway with a reason (they are then paid as worked)')
    emps = svc.salary_day_employees(cid, run, pp, svc.active_employees(cid, pp, run))
    done = completeness.refresh_days(completeness.employment_windows(emps, pp['start_ad'], pp['end_ad'], until=completeness.today()),
                                     'payroll_check')
    audit('missing_days', 'payroll_run', actor_id=user.id, row_id=run['id'], after=done)
    return {**done, **({'message': _queued_message(done['queued'])} if done['queued'] else {})}


def no_shift_report(user: AuthUser, query: dict) -> dict:
    """Employees with a salary and days that nothing schedules, for a BS month (default: the current one)."""
    require_payroll(user)
    q = plain(validate(NoShiftQueryIn, query))
    if (q.get('bsYear') is None) != (q.get('bsMonth') is None):
        raise BadRequestError('give both bsYear and bsMonth, or neither')
    if q.get('bsYear') is None:
        bs = ad_to_bs(completeness.today())
        q['bsYear'], q['bsMonth'] = bs.year, bs.month
    try:
        r = completeness.no_shift_report(_cid(user), q['bsYear'], q['bsMonth'])
    except BsRangeError as e:
        raise BadRequestError(str(e)) from e
    return {**r, 'format': q['format']}


def get_input_run(user: AuthUser, id_: str) -> dict:
    """The run inputs are added to (404 for another company's run, before any form is drawn)."""
    require_payroll(user)
    return svc.get_run(_cid(user), parse_uuid(id_))


def add_inputs(user: AuthUser, id_: str, body: dict) -> dict:
    run = get_input_run(user, id_)
    cid = _cid(user)
    if run['status'] not in INPUT_STATUSES:
        raise ConflictError(f"run is {run['status']}; inputs can no longer change")
    b = plain(validate(InputsIn, body))
    reversible = _check_input_amounts(cid, b['inputs'])
    # A run scoped to named employees only pays them; an input for anyone else would be silently dropped.
    scoped_ids = run['params'].get('employeeIds')
    scoped = set(str(e) for e in scoped_ids) if isinstance(scoped_ids, list) else None
    outside = [e for e in dict.fromkeys(i['employeeId'] for i in b['inputs']) if e not in scoped] if scoped is not None else []
    if outside:
        n = len(scoped)
        raise BadRequestError(f"this run only includes {n} named {'employee' if n == 1 else 'employees'}; {len(outside)} input "
                              f"{'employee is' if len(outside) == 1 else 'employees are'} not in it")
    mine = {str(e) for e in Employee.objects.for_company(cid).filter(pk__in={i['employeeId'] for i in b['inputs']})
            .values_list('id', flat=True)}
    for i in b['inputs']:
        assert_not_self(user, i['employeeId'], 'another HR or payroll user must add pay inputs for you')
    with transaction.atomic():
        rows = [PayrollInput(run_id=run['id'], employee_id=i['employeeId'], component_code=i['componentCode'], amount=i['amount'],
                             note=i.get('note'), created_by_id=user.id) for i in b['inputs'] if i['employeeId'] in mine]
        if len(rows) != len(b['inputs']):
            raise NotFoundError('one or more employees do not belong to this company')
        PayrollInput.objects.bulk_create(rows)
        added = len(rows)
        # New inputs invalidate a maker review; the run must be recomputed and reviewed again.
        if run['status'] == RunStatus.REVIEWED:
            svc.runs(cid).filter(pk=run['id']).update(status=RunStatus.COMPUTED, reviewed_at=None)
        negative = sum(1 for i in b['inputs'] if i['componentCode'] in reversible and i['amount'].startswith('-'))
        audit('inputs', 'payroll_run', actor_id=user.id, row_id=run['id'], after={'count': added, **({'negative': negative} if negative else {})})
    return {'added': added}


def _check_input_amounts(cid: str, lines: list[dict]) -> set[str]:
    """Known active earning/deduction codes; a non-zero amount, negative only on an earning that allows reversals.
    Returns the codes that allow negative amounts."""
    rows = dict(components(cid).filter(active=True, type__in=ACTIVE_INPUT_TYPES).values_list('code', 'allow_negative'))
    reversible = {c for c, neg in rows.items() if neg}
    unknown = [c for c in dict.fromkeys(i['componentCode'] for i in lines) if c not in rows]
    if unknown:
        raise BadRequestError(f"unknown or inactive component code(s): {', '.join(unknown)}")
    with localcontext(ENGINE_CONTEXT):
        for i in lines:
            v = D(i['amount'])
            if v.is_zero():
                raise BadRequestError('input amounts must be positive')
            if v < 0 and i['componentCode'] not in reversible:
                raise BadRequestError(f"input amounts must be positive ({i['componentCode']} does not allow negative amounts; "
                                      'only earnings marked for reversals do, such as ARREARS)')
    return reversible


INPUT_FIELDS = ('id', 'employee_id', 'component_code', 'amount', 'note')


def _input_row(run: dict, input_id: str):
    found = PayrollInput.objects.filter(pk=parse_uuid(input_id), run_id=run['id'])
    row = found.values(*INPUT_FIELDS).first()
    if not row:
        raise NotFoundError('input not found')
    return found, strs(row, 'id', 'employee_id')


def _inputs_changed(cid: str, run: dict) -> None:
    """A changed input invalidates the maker review: the run is recalculated and reviewed again."""
    if run['status'] == RunStatus.REVIEWED:
        svc.runs(cid).filter(pk=run['id'], status=RunStatus.REVIEWED).update(status=RunStatus.COMPUTED, reviewed_at=None)


def update_input(user: AuthUser, id_: str, input_id: str, body: dict) -> dict:
    """Correct a one-time input before the run is approved (audited, before and after)."""
    run = get_input_run(user, id_)
    cid = _cid(user)
    if run['status'] not in INPUT_STATUSES:
        raise ConflictError(f"run is {run['status']}; inputs can no longer change" + (' (reopen it first)' if run['status'] == RunStatus.APPROVED else ''))
    b = plain(validate(InputPatchIn, body))
    with transaction.atomic():
        found, cur = _input_row(run, input_id)
        assert_not_self(user, cur['employee_id'], 'another HR or payroll user must change pay inputs for you')
        changes = {}
        if b.get('amount') is not None:
            _check_input_amounts(cid, [{'componentCode': cur['component_code'], 'amount': b['amount']}])
            changes['amount'] = b['amount']
        if 'note' in b:
            changes['note'] = b['note'] or None
        if not changes:
            raise BadRequestError('nothing to change: send amount or note')
        found.update(**changes)
        _inputs_changed(cid, run)
        audit('inputs', 'payroll_run', actor_id=user.id, row_id=run['id'],
              before={'input': {**cur, 'amount': str(cur['amount'])}}, after={'inputId': cur['id'], **changes})
    return {'ok': True}


def delete_input(user: AuthUser, id_: str, input_id: str) -> dict:
    """Remove a one-time input before the run is approved (audited with what was removed)."""
    run = get_input_run(user, id_)
    cid = _cid(user)
    if run['status'] not in INPUT_STATUSES:
        raise ConflictError(f"run is {run['status']}; inputs can no longer change" + (' (reopen it first)' if run['status'] == RunStatus.APPROVED else ''))
    with transaction.atomic():
        found, cur = _input_row(run, input_id)
        assert_not_self(user, cur['employee_id'], 'another HR or payroll user must change pay inputs for you')
        found.delete()
        _inputs_changed(cid, run)
        audit('inputs', 'payroll_run', actor_id=user.id, row_id=run['id'], before={'input': {**cur, 'amount': str(cur['amount'])}},
              after={'deleted': cur['id']})
    return {'ok': True}


def list_inputs(user: AuthUser, id_: str) -> dict:
    run = get_input_run(user, id_)
    r = (PayrollInput.objects.filter(run_id=run['id']).order_by('employee__emp_code')
         .values('id', 'employee_id', 'component_code', 'amount', 'note', emp_code=F('employee__emp_code')))
    return {'inputs': [strs(i, 'id', 'employee_id') for i in r]}


def compute(user: AuthUser, id_: str, body: dict | None) -> dict:
    require_payroll(user)
    b = validate(ComputeIn, body or {})
    override = {'reason': b['overrideReason'], 'roles': list(user.roles)} if b.get('overrideReason') else None
    return svc.compute_run(_cid(user), parse_uuid(id_), user.id, override)


def review(user: AuthUser, id_: str, body: dict | None) -> dict:
    require_payroll(user)
    b = validate(ReviewIn, body or {})
    svc.review_run(_cid(user), parse_uuid(id_), user.id, b.get('notes'))
    return {'ok': True}


def approve(user: AuthUser, id_: str) -> dict:
    require_payroll(user)
    return {'ok': True, **svc.approve_run(_cid(user), parse_uuid(id_), user.id, user.roles)}


def lock(user: AuthUser, id_: str) -> dict:
    require_payroll(user)
    return svc.lock_run(_cid(user), parse_uuid(id_), user.id)


def publish(user: AuthUser, id_: str) -> dict:
    require_payroll(user)
    return {'published': svc.publish_run(_cid(user), parse_uuid(id_), user.id)}


def reject(user: AuthUser, id_: str, body: dict | None) -> dict:
    require_payroll(user)
    b = validate(ReasonIn, body or {})
    return {'ok': True, **svc.reject_run(_cid(user), parse_uuid(id_), user.id, user.roles, b['reason'])}


def reopen(user: AuthUser, id_: str, body: dict | None) -> dict:
    require_payroll(user)
    b = validate(ReasonIn, body or {})
    return {'ok': True, **svc.reopen_run(_cid(user), parse_uuid(id_), user.id, user.roles, b['reason'])}


def cancel(user: AuthUser, id_: str, body: dict | None) -> dict:
    require_payroll(user)
    b = validate(ReasonIn, body or {})
    return {'ok': True, **svc.cancel_run(_cid(user), parse_uuid(id_), user.id, user.roles, b['reason'])}


def mark(user: AuthUser, id_: str, to: str, body: dict | None) -> dict:
    require_payroll(user)
    b = validate(MarkIn, body or {})
    return {'ok': True, **svc.mark_run(_cid(user), parse_uuid(id_), user.id, user.roles, to, b.get('reference') or None)}


# ---------------------------------------------------------------- outputs

def ssf_sheet(user: AuthUser, id_: str) -> tuple[str, str]:
    require_payroll(user)
    cid = _cid(user)
    run = svc.get_run(cid, parse_uuid(id_))
    employer = (get_setting(cid, 'company.profile', {}) or {}).get('ssfEmployerId')
    return f"ssf-{run['id']}.csv", ssf_sheet_csv(run['id'], employer)


def salary_sheet_for(user: AuthUser, id_: str, query: dict) -> tuple[str, dict]:
    """(format, sheet). JSON, ?format=csv for Excel, ?format=html to print. Audited like the TS route."""
    require_payroll(user)
    fmt = validate(SheetQueryIn, query)['format']
    sheet = salary_sheet(_cid(user), parse_uuid(id_))
    if not sheet:
        raise NotFoundError('payroll run not found')
    if not sheet['rows'] and fmt != 'json':
        raise ConflictError('this run has no payslips yet; calculate it first')
    audit('salary_sheet', 'payroll_run', actor_id=user.id, row_id=sheet['run']['id'], after={'format': fmt})
    return fmt, sheet


# ---------------------------------------------------------------- payslips (employee self-service)

def can_see_payslip(user: AuthUser, employee_id: str) -> bool:
    return has_module(user, 'payroll') or user.employee_id == str(employee_id)


def payslips(company_id: str):
    """Payslips of the company's runs."""
    return Payslip.objects.filter(run__company_id=company_id)


def list_payslips(user: AuthUser, query: dict) -> dict:
    qy = plain(validate(PayslipsQueryIn, query))
    employee_id = qy.get('employeeId') or user.employee_id
    if not employee_id:
        raise BadRequestError('employeeId required')
    assert_manages(user, employee_id)   # 404 outside the company, 403 for unrelated employees
    if not can_see_payslip(user, employee_id):
        raise ForbiddenError('payslips are visible to the employee and to HR only')
    qs = payslips(_cid(user)).filter(employee_id=employee_id)
    if not has_module(user, 'payroll'):
        qs = qs.filter(published_at__isnull=False)
    fy = qy.get('fiscalYearStart')
    if fy is not None:
        qs = qs.filter(Q(run__period__bs_month__gte=4, run__period__bs_year=fy) | Q(run__period__bs_month__lt=4, run__period__bs_year=fy + 1))
    r = (qs.order_by('-run__period__bs_year', '-run__period__bs_month', '-created_at')
         .values('id', 'run_id', 'paid_days', 'lop_days', 'ot_hours', 'gross', 'tds', 'total_deductions', 'net', 'published_at',
                 run_type=F('run__run_type'), bs_year=F('run__period__bs_year'), bs_month=F('run__period__bs_month'),
                 locked_at=F('run__locked_at')))
    return {'payslips': [strs(s, 'id', 'run_id') for s in r]}


PAYSLIP_FIELDS = ('id', 'run_id', 'employee_id', 'inputs_snapshot', 'rule_version_ids', 'bs_days_in_month', 'paid_days', 'lop_days',
                  'ot_hours', 'gross', 'taxable', 'tds', 'employee_statutory', 'employer_statutory', 'total_deductions', 'net', 'ytd',
                  'explain', 'flags', 'published_at', 'created_at')


def load_payslip(user: AuthUser, id_: str) -> tuple[dict, list[dict]]:
    pid = parse_uuid(id_)
    row = (payslips(company_id_of(user)).filter(pk=pid)
           .annotate(department=department_on(OuterRef('run__period__end_ad'), 'employee_id'))
           .values(*PAYSLIP_FIELDS, 'department', emp_code=F('employee__emp_code'), name_en=F('employee__name_en'),
                   name_ne=F('employee__name_ne'), designation=F('employee__designation'), ssf_id=F('employee__ssf_id'),
                   bank_account_last4=F('employee__bank_account_last4'), pan_enc=F('employee__pan_enc'),
                   company_en=F('run__company__name_en'), company_ne=F('run__company__name_ne'), bs_year=F('run__period__bs_year'),
                   bs_month=F('run__period__bs_month'), start_ad=F('run__period__start_ad'), end_ad=F('run__period__end_ad'),
                   locked_at=F('run__locked_at'), company_id=F('run__company_id'))
           .first())
    if not row:
        raise NotFoundError('payslip not found')
    row = strs(row, 'id', 'run_id', 'employee_id', 'company_id')
    row['start_ad'], row['end_ad'] = row['start_ad'].isoformat(), row['end_ad'].isoformat()
    if not can_see_payslip(user, row['employee_id']):
        raise ForbiddenError()
    if not has_module(user, 'payroll') and not row['published_at']:
        raise NotFoundError('payslip not found')
    lines = list(PayslipLine.objects.filter(payslip_id=pid).order_by('sort_order')
                 .values('type', 'name_en', 'name_ne', 'amount', 'basis', 'sort_order', code=F('component_code')))
    hold = (PayrollHold.objects.filter(run_id=row['run_id'], employee_id=row['employee_id'],
                                       status__in=(PayrollHold.Status.HELD, PayrollHold.Status.RELEASING))
            .values('status', 'reason').first())
    row['held'] = {'status': hold['status'], 'reason': hold['reason'] if has_module(user, 'payroll') else None} if hold else None
    return row, lines


def payslip_detail(user: AuthUser, id_: str) -> dict:
    row, lines = load_payslip(user, id_)
    rest = {k: v for k, v in row.items() if k not in ('pan_enc', 'inputs_snapshot')}
    return {'payslip': rest, 'lines': lines, 'tax': ((row.get('inputs_snapshot') or {}).get('result') or {}).get('tax')}


def _month_projected(bs_year: int, bs_month: int) -> bool:
    from hajiri.core.bs_months import month_status
    try:
        return month_status(bs_year, bs_month)['projected']
    except BsRangeError:
        return False


def payslip_html(user: AuthUser, id_: str) -> str:
    row, lines = load_payslip(user, id_)
    pol = get_setting(_cid(user), 'payslip.policy', {}) or {}
    numerals = 'devanagari' if pol.get('numerals') == 'devanagari' else 'latin'
    pan = field_cipher().decrypt(bytes(row['pan_enc']), f"employee:{row['employee_id']}:pan") if row['pan_enc'] is not None else None
    ytd = row.get('ytd') or {}
    return render_payslip_html({
        'company': {'nameEn': row['company_en'], 'nameNe': row['company_ne']}, 'payslipId': row['id'], 'numerals': numerals,
        'employee': {'code': row['emp_code'], 'nameEn': row['name_en'], 'nameNe': row['name_ne'], 'designation': row['designation'],
                     'department': row['department'], 'panMasked': f'*****{pan[-4:]}' if pan else None,
                     'ssfMasked': f"*******{str(row['ssf_id'])[-4:]}" if row['ssf_id'] else None,
                     'bankMasked': f"****{row['bank_account_last4']}" if row['bank_account_last4'] else None},
        'period': {'bsYear': row['bs_year'], 'bsMonth': row['bs_month'], 'startAd': row['start_ad'], 'endAd': row['end_ad'],
                   'projected': _month_projected(row['bs_year'], row['bs_month'])},
        'paidDays': str(row['paid_days']), 'lopDays': str(row['lop_days']), 'otHours': str(row['ot_hours']),
        'lines': [{'code': ln['code'], 'type': ln['type'], 'nameEn': ln['name_en'], 'nameNe': ln['name_ne'], 'amount': str(ln['amount'])} for ln in lines],
        'gross': str(row['gross']), 'totalDeductions': str(row['total_deductions']), 'employerStatutory': str(row['employer_statutory']),
        'net': str(row['net']), 'ytd': {'gross': ytd.get('gross') or '0', 'tds': ytd.get('tds') or '0', 'statutory': ytd.get('statutory') or '0'},
        'explain': row.get('explain') or [], 'held': bool(row['held']),
    })


def has_nul(v) -> bool:
    if isinstance(v, str):
        return '\x00' in v
    if isinstance(v, dict):
        return any(has_nul(k) or has_nul(x_) for k, x_ in v.items())
    if isinstance(v, (list, tuple)):
        return any(has_nul(x_) for x_ in v)
    return False
