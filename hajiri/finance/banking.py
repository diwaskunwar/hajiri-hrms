"""
Bank salary files from a locked pay run, released by two people.

A file is made from a locked (or already paid) run in a layout the company set up to match its bank's bulk-payment
template (bank_file_format: columns in order, delimiter, header row). One row per payslip with net pay, except pay that
is held; anyone without a bank account on record is left out and listed under `issues`, so the maker can fix it and make
the file again. The content holds account numbers, so it is stored encrypted (AAD bank_file:<id>) and only an approved
file can be downloaded. The approver must be someone other than the maker (also a database check). Every download is
audited. Marking the run paid stays on the pay run (payroll's mark-disbursed), with the bank's reference.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from decimal import Decimal

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.db.models.functions import Now

from hajiri.core.audit import audit
from hajiri.core.bsdate import bs_month_name
from hajiri.core.crypto import field_cipher
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.core.scoping import as_uuid
from hajiri.db.models import BankFile, BankFileFormat, PayrollHold, PayrollRun, Payslip

FIELDS = {
    'serial': 'Serial number',
    'accountNumber': 'Account number',
    'accountName': 'Account holder name',
    'amount': 'Amount',
    'bankCode': 'Bank',
    'bankBranch': 'Branch',
    'empCode': 'Employee code',
    'remarks': 'Remarks',
}
DEFAULT_COLUMNS = [
    {'header': 'S.N.', 'field': 'serial'}, {'header': 'Account Number', 'field': 'accountNumber'},
    {'header': 'Account Name', 'field': 'accountName'}, {'header': 'Amount', 'field': 'amount'},
    {'header': 'Bank', 'field': 'bankCode'}, {'header': 'Branch', 'field': 'bankBranch'},
    {'header': 'Remarks', 'field': 'remarks'},
]
PAYABLE = ('locked', 'disbursed', 'filed')


def _aad(file_id) -> str:
    return f'bank_file:{file_id}'


def formats(company_id: str) -> list[dict]:
    if not BankFileFormat.objects.for_company(company_id).exists():
        BankFileFormat.objects.create(company_id=company_id, code='generic', name='Bulk salary CSV (generic)',
                                      columns=DEFAULT_COLUMNS, delimiter=',', header=True)
    return [_format_out(f) for f in BankFileFormat.objects.for_company(company_id).order_by('name')]


def _format_out(f: BankFileFormat) -> dict:
    return {'id': str(f.id), 'code': f.code, 'name': f.name, 'columns': f.columns, 'delimiter': f.delimiter,
            'header': f.header, 'active': f.active}


@transaction.atomic
def save_format(company_id: str, body: dict, actor_id: str, format_id: str | None = None) -> dict:
    bad = [c['field'] for c in body['columns'] if c['field'] not in FIELDS]
    if bad:
        raise BadRequestError(f"Unknown column field: {', '.join(bad)}.")
    qs = BankFileFormat.objects.for_company(company_id)
    if qs.filter(code=body['code']).exclude(pk=as_uuid(format_id) if format_id else None).exists():
        raise ConflictError(f"A layout with code {body['code']} already exists.")
    values = {k: body[k] for k in ('code', 'name', 'columns', 'delimiter', 'header', 'active')}
    if format_id:
        f = qs.filter(pk=as_uuid(format_id)).first()
        if f is None:
            raise NotFoundError('layout not found')
        qs.filter(pk=f.pk).update(**values)
        f.refresh_from_db()
    else:
        f = BankFileFormat.objects.create(company_id=company_id, **values)
    audit('bank_format_save', 'bank_file_format', actor_id=actor_id, row_id=f.id, after=values)
    return _format_out(f)


def _rows(company_id: str, run: PayrollRun) -> tuple[list[dict], list[dict]]:
    held = PayrollHold.objects.for_company(company_id).filter(run_id=OuterRef('run_id'), employee_id=OuterRef('employee_id')) \
        .exclude(status=PayrollHold.Status.CANCELLED)
    slips = (Payslip.objects.for_company(company_id).filter(run_id=run.id, net__gt=0)
             .annotate(held=Exists(held)).order_by('employee__emp_code')
             .values('employee_id', 'net', 'held', 'employee__emp_code', 'employee__name_en', 'employee__bank_code',
                     'employee__bank_branch', 'employee__bank_account_enc'))
    cipher = field_cipher()
    rows, issues = [], []
    for s in slips:
        who = {'empCode': s['employee__emp_code'], 'name': s['employee__name_en'], 'net': f"{s['net']:.2f}"}
        if s['held']:
            issues.append({**who, 'reason': 'Pay is held'})
            continue
        if not s['employee__bank_account_enc']:
            issues.append({**who, 'reason': 'No bank account on record'})
            continue
        acct = cipher.decrypt(bytes(s['employee__bank_account_enc']), f"employee:{s['employee_id']}:bank")
        rows.append({'accountNumber': acct, 'accountName': s['employee__name_en'], 'amount': Decimal(s['net']),
                     'bankCode': s['employee__bank_code'] or '', 'bankBranch': s['employee__bank_branch'] or '',
                     'empCode': s['employee__emp_code']})
    return rows, issues


def _render(fmt: BankFileFormat, rows: list[dict], remarks: str) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=fmt.delimiter, lineterminator='\r\n')
    if fmt.header:
        w.writerow([c['header'] for c in fmt.columns])
    for n, r in enumerate(rows, 1):
        vals = {**r, 'serial': n, 'amount': f"{r['amount']:.2f}", 'remarks': remarks}
        w.writerow([vals.get(c['field'], '') for c in fmt.columns])
    return buf.getvalue()


def _file_out(f: BankFile, names: dict | None = None) -> dict:
    names = names or {}
    return {'id': str(f.id), 'runId': str(f.run_id), 'format': f.format, 'filename': f.filename, 'status': f.status,
            'rows': f.row_count, 'total': f'{f.total:.2f}', 'issues': f.issues, 'createdAt': f.created_at.isoformat(),
            'createdBy': names.get(str(f.created_by_id)), 'approvedBy': names.get(str(f.approved_by_id)),
            'approvedAt': f.approved_at.isoformat() if f.approved_at else None}


def _names(ids) -> dict:
    from hajiri.db.models import AppUser
    return {str(i): n for i, n in AppUser.objects.filter(pk__in=[i for i in ids if i]).values_list('id', 'name')}


def list_files(company_id: str, run_id: str | None = None) -> list[dict]:
    qs = BankFile.objects.for_company(company_id).order_by('-created_at')
    if run_id:
        qs = qs.filter(run_id=as_uuid(run_id))
    rows = list(qs[:200])
    names = _names({f.created_by_id for f in rows} | {f.approved_by_id for f in rows})
    return [_file_out(f, names) for f in rows]


@transaction.atomic
def generate(company_id: str, run_id: str, format_id: str, actor_id: str) -> dict:
    run = PayrollRun.objects.for_company(company_id).select_related('period').filter(pk=as_uuid(run_id)).first()
    if run is None:
        raise NotFoundError('pay run not found')
    if run.status not in PAYABLE or not run.locked_at:
        raise ConflictError('A bank file can be made only from a locked pay run.')
    fmt = BankFileFormat.objects.for_company(company_id).filter(pk=as_uuid(format_id), active=True).first()
    if fmt is None:
        raise BadRequestError('Choose an active bank file layout.')
    rows, issues = _rows(company_id, run)
    if not rows:
        raise ConflictError('Nobody in this run can be paid by bank: ' +
                            ('; '.join(f"{i['empCode']} {i['reason'].lower()}" for i in issues[:5]) or 'no net pay'))
    label = bs_month_name(run.period.bs_year, run.period.bs_month)
    content = _render(fmt, rows, f'Salary {label}')
    total = sum((r['amount'] for r in rows), Decimal('0'))
    slug = re.sub(r'[^a-z0-9]+', '-', f'{fmt.code}-{run.period.bs_year}-{run.period.bs_month:02d}-{run.run_type}'.lower())
    f = BankFile.objects.create(run=run, bank_code=fmt.code, format=fmt.code, filename=f'salary-{slug}.csv', content='',
                                checksum=hashlib.sha256(content.encode()).hexdigest(), created_by_id=actor_id,
                                row_count=len(rows), total=total, issues=issues)
    BankFile.objects.for_company(company_id).filter(pk=f.pk).update(
        content=field_cipher().encrypt(content, _aad(f.id)).hex())
    audit('bank_file_generate', 'bank_file', actor_id=actor_id, row_id=f.id,
          after={'run': str(run.id), 'rows': len(rows), 'total': f'{total:.2f}', 'left_out': len(issues)})
    f.refresh_from_db()
    return _file_out(f, _names([f.created_by_id]))


def _load(company_id: str, file_id: str, lock: bool = False) -> BankFile:
    qs = BankFile.objects.for_company(company_id)
    if lock:
        qs = qs.select_for_update()
    f = qs.filter(pk=as_uuid(file_id)).first()
    if f is None:
        raise NotFoundError('bank file not found')
    return f


@transaction.atomic
def approve(company_id: str, file_id: str, actor_id: str) -> dict:
    f = _load(company_id, file_id, lock=True)
    if f.status != 'pending':
        raise ConflictError(f'This file is {f.status}; only a file waiting for approval can be approved.')
    if f.created_by_id and str(f.created_by_id) == str(actor_id):
        raise ForbiddenError('Someone other than the person who made the file must approve it.')
    BankFile.objects.for_company(company_id).filter(pk=f.pk).update(status='approved', approved_by_id=actor_id,
                                                                    approved_at=Now())
    audit('bank_file_approve', 'bank_file', actor_id=actor_id, row_id=f.id, after={'total': f'{f.total:.2f}'})
    f.refresh_from_db()
    return _file_out(f, _names([f.created_by_id, f.approved_by_id]))


@transaction.atomic
def void(company_id: str, file_id: str, actor_id: str) -> dict:
    f = _load(company_id, file_id, lock=True)
    if f.status == 'void':
        raise ConflictError('This file is already voided.')
    BankFile.objects.for_company(company_id).filter(pk=f.pk).update(status='void', approved_at=None)
    audit('bank_file_void', 'bank_file', actor_id=actor_id, row_id=f.id, before={'status': f.status})
    f.refresh_from_db()
    return _file_out(f)


def download(company_id: str, file_id: str, actor_id: str) -> tuple[str, str]:
    f = _load(company_id, file_id)
    if f.status != 'approved':
        raise ConflictError('The file can be downloaded once someone else has approved it.')
    content = field_cipher().decrypt(bytes.fromhex(f.content), _aad(f.id))
    if hashlib.sha256(content.encode()).hexdigest() != f.checksum:
        raise ConflictError('The stored file does not match its checksum. Make it again.')
    audit('bank_file_download', 'bank_file', actor_id=actor_id, row_id=f.id)
    return content, f.filename


def awaiting_approval(company_id: str, user_id: str) -> int:
    """Files someone else made that this user may approve (for the action inbox)."""
    return BankFile.objects.for_company(company_id).filter(status='pending').exclude(created_by_id=user_id).count()
