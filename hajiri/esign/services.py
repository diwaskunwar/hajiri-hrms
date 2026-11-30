"""
E-signature requests: HR uploads a PDF, chooses the employees who sign it and where each one's signature goes, and
sends it. Each signer opens it in Hajiri, reads it, draws (or types) their signature, confirms with their password and
signs. When the last one has signed, the signed PDF is built (hajiri.esign.pdf) and everyone can download it.

Rules:
- HR (and admins) create, send, remind and void requests in their active company; nobody else sees a request unless
  they are one of its signers, and a signer sees nothing before it is sent.
- With `sequential`, signers sign in their order; otherwise in any order.
- Signing needs the person's password again (counted by the reauth limiter in the API layer), an explicit consent
  sentence and a signature image. What they signed (the original's SHA-256, their name, the time, their address) is
  recorded and signed with Hajiri's approval key (hajiri.core.signing), so the record cannot be forged by someone who
  can only write to the database.
- Every step adds a signature_event row (append-only) and an audit_log entry.
- One decline ends the request (status 'declined'); HR can send a corrected copy as a new request.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

from django.db import transaction
from django.db.models import Count, Q
from django.db.models.functions import Now

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, company_id_of, has_role
from hajiri.core.clock import now as clock_now
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.core.signing import approval_status, sign_approval
from hajiri.core.validation import parse_uuid, validate
from hajiri.db.models import AppUser, Employee, SignatureEvent, SignatureRequest, SignatureSigner
from hajiri.files.store import ParsedFile, attach_file, file_meta, parse_upload, read_file, save_file
from hajiri.notifications.service import notify, user_id_for_employee

from . import pdf
from .serializers import (AttachmentIn, BulkIn, DeclineIn, RequestIn, SavedFieldsIn, SavedSignatureIn, SignIn,
                          VoidIn)

APPROVAL_KIND = 'esign_signature'
CONSENT = 'I have read this document and agree to sign it electronically. My electronic signature is as binding as my handwritten signature.'
MAX_SIGNERS = 20
SIGNATURE_IMAGE_MAX = 512 * 1024
#: A file added to an attachment field (one request each: the host takes at most about 4.5 MB per request).
ATTACHMENT_MAX = 3 * 1024 * 1024
ATTACHMENT_TYPES = ('application/pdf', 'image/jpeg', 'image/png')
SAVED_FIELDS_KEY = 'esign.savedFields'
OPEN = ('draft', 'sent')


# ---------------------------------------------------------------- helpers

def _require_hr(user: AuthUser) -> None:
    if not has_role(user, 'hr'):
        raise ForbiddenError('Only HR can manage documents for signing.')


def _requests(company_id: str):
    return SignatureRequest.objects.for_company(company_id)


def _load(company_id: str, request_id: str) -> SignatureRequest:
    r = _requests(company_id).filter(pk=parse_uuid(request_id)).first()
    if r is None:
        raise NotFoundError('document not found')
    return r


def _signers(r: SignatureRequest) -> list[SignatureSigner]:
    return list(SignatureSigner.objects.for_company(str(r.company_id)).filter(request=r).order_by('sort_order', 'name'))


def _event(r: SignatureRequest, kind: str, *, actor: str | None, signer: SignatureSigner | None = None,
           ip: str | None = None, **detail: Any) -> None:
    SignatureEvent.objects.create(request=r, signer=signer, actor_id=actor, kind=kind, ip=ip, detail=detail)


def _iso(ts) -> str | None:
    return ts.isoformat() if ts else None


def _turn(r: SignatureRequest, signers: list[SignatureSigner]) -> set[str]:
    """Ids of the signers who may sign now."""
    if r.status != 'sent':
        return set()
    pending = [s for s in signers if s.status == 'pending' and s.role != 'view']   # copies never act
    if not r.sequential:
        return {str(s.id) for s in pending}
    return {str(pending[0].id)} if pending else set()


def _signer_out(s: SignatureSigner, turn: set[str], *, full: bool) -> dict:
    out = {'id': str(s.id), 'employeeId': str(s.employee_id), 'name': s.name, 'order': s.sort_order, 'role': s.role,
           'status': s.status, 'myTurn': str(s.id) in turn, 'viewedAt': _iso(s.viewed_at), 'signedAt': _iso(s.signed_at),
           'declinedAt': _iso(s.declined_at), 'declineReason': s.decline_reason, 'placements': s.placements,
           'fieldValues': s.field_values}
    if full:
        out.update({'email': s.email, 'ip': s.ip})
    return out


def _out(r: SignatureRequest, signers: list[SignatureSigner] | None = None, *, full: bool = True,
         me: str | None = None) -> dict:
    signers = _signers(r) if signers is None else signers
    turn = _turn(r, signers)
    mine = next((s for s in signers if str(s.user_id) == str(me)), None) if me else None
    out_me = None
    if mine:
        out_me = _signer_out(mine, turn, full=True)
        out_me['facts'] = _facts(mine)   # what the company and job title fields fill in for them
    return {
        'id': str(r.id), 'title': r.title, 'message': r.message, 'status': r.status, 'sequential': r.sequential,
        'dueOn': r.due_on.isoformat() if r.due_on else None, 'pageCount': r.page_count,
        'originalSha256': r.original_sha256, 'signedSha256': r.signed_sha256,
        'createdAt': _iso(r.created_at), 'sentAt': _iso(r.sent_at), 'completedAt': _iso(r.completed_at),
        'voidedAt': _iso(r.voided_at), 'voidReason': r.void_reason, 'batchId': str(r.batch_id) if r.batch_id else None,
        'signed': sum(1 for s in signers if s.status == 'signed'), 'total': sum(1 for s in signers if s.role != 'view'),
        'prefilled': r.prefilled,
        'signers': [_signer_out(s, turn, full=full) for s in signers],
        'me': out_me,
    }


def _facts(s: SignatureSigner) -> dict:
    """The signer's company and job title (filled into company and job title fields)."""
    from hajiri.db.models import Company
    company_id = str(s.request.company_id)
    title = Employee.objects.for_company(company_id).filter(pk=s.employee_id).values_list('designation', flat=True).first()
    name = Company.objects.for_company(company_id).values_list('name_en', flat=True).first()
    return {'company': name or '', 'jobTitle': title or ''}


def _hr_or_signer(user: AuthUser, r: SignatureRequest) -> SignatureSigner | None:
    """The user's signer row; HR may look at any request of the company. Others (and signers of a draft) get 404."""
    mine = SignatureSigner.objects.for_company(str(r.company_id)).filter(request=r, user_id=user.id).first()
    if has_role(user, 'hr'):
        return mine
    if mine is None or r.status == 'draft':
        raise NotFoundError('document not found')
    return mine


def _resolve_signers(company_id: str, items: list[dict]) -> list[dict]:
    ids = [parse_uuid(i['employeeId']) for i in items]
    if len(set(ids)) != len(ids):
        raise BadRequestError('Each employee can sign a document only once.')
    if len(ids) > MAX_SIGNERS:
        raise BadRequestError(f'A document can have at most {MAX_SIGNERS} signers.')
    rows = {str(e['id']): e for e in Employee.objects.for_company(company_id).filter(pk__in=ids)
            .values('id', 'name_en', 'status', 'email')}
    out = []
    for order, item in enumerate(items):
        emp = rows.get(str(parse_uuid(item['employeeId'])))
        if emp is None:
            raise BadRequestError('One of the signers is not an employee of this company.')
        if emp['status'] != Employee.Status.ACTIVE:
            raise BadRequestError(f"{emp['name_en']} has left the company and cannot sign.")
        user_id = user_id_for_employee(str(emp['id']))
        if user_id is None:
            raise BadRequestError(f"{emp['name_en']} has no Hajiri sign-in yet, so they cannot sign. Create their "
                                  'account first.')
        email = AppUser.objects.filter(pk=user_id).values_list('email', flat=True).first()
        role = item.get('role') or 'sign'
        out.append({'employee_id': emp['id'], 'user_id': user_id, 'name': emp['name_en'], 'email': email, 'role': role,
                    'sort_order': order, 'placements': [] if role == 'view' else (item.get('placements') or [])})
    return out


def _upload_for_signing(user: AuthUser, company_id: str, file_id: str) -> dict:
    """An upload of this user for signing, not yet attached: anything else is 'not found' (no reading other files)."""
    meta = file_meta(company_id, str(parse_uuid(file_id)))
    if (not meta or meta['purpose'] != 'signature_document' or meta['uploaded_by'] != str(user.id)
            or meta['attached_to']):
        raise BadRequestError('The PDF was not found. Upload it again.')
    if meta['mime'] != 'application/pdf':
        raise BadRequestError('Only PDFs can be sent for signing.')
    return read_file(company_id, meta['id'])


def _check_placements(signers: list[dict], page_count: int) -> None:
    for s in signers:
        for p in s['placements']:
            if not (p['page'] == -1 or 0 <= p['page'] < page_count):
                raise BadRequestError(f"A field for {s['name']} is on a page the document does not have.")


# ---------------------------------------------------------------- HR

def summary(user: AuthUser) -> dict:
    _require_hr(user)
    counts = _requests(company_id_of(user)).aggregate(
        draft=Count('id', filter=Q(status='draft')), sent=Count('id', filter=Q(status='sent')),
        completed=Count('id', filter=Q(status='completed')), declined=Count('id', filter=Q(status='declined')))
    return counts


def list_requests(user: AuthUser, query: dict | None = None) -> list[dict]:
    _require_hr(user)
    q = query or {}
    company_id = company_id_of(user)
    qs = _requests(company_id).order_by('-created_at')
    if q.get('status') in SignatureRequest.Status.values:
        qs = qs.filter(status=q['status'])
    if q.get('search'):
        qs = qs.filter(title__icontains=q['search'][:100])
    if q.get('batch'):
        qs = qs.filter(batch_id=parse_uuid(q['batch']))
    rows = list(qs[:1000])
    by_req: dict[str, list[SignatureSigner]] = {}
    for s in SignatureSigner.objects.for_company(company_id).filter(request__in=rows).order_by('sort_order', 'name'):
        by_req.setdefault(str(s.request_id), []).append(s)
    return [_out(r, by_req.get(str(r.id), []), full=False) for r in rows]


@transaction.atomic
def create_request(user: AuthUser, body: dict) -> dict:
    """A draft from an uploaded PDF (purpose 'signature_document'). `send: true` sends it straight away."""
    _require_hr(user)
    b = validate(RequestIn, body)
    company_id = company_id_of(user)
    if not b.get('fileId'):
        raise BadRequestError('Upload the PDF to be signed.')
    meta = _upload_for_signing(user, company_id, b['fileId'])
    try:
        pages = pdf.check_signable(meta['data'])
    except ValueError as e:
        raise BadRequestError(str(e)) from e
    signers = _resolve_signers(company_id, b['signers'])
    _check_placements(signers, pages)
    _check_prefilled(b.get('prefilled') or [], pages)
    r = _create_one(user, company_id, file_id=meta['id'], data=meta['data'], pages=pages, title=b['title'],
                    message=b.get('message'), sequential=b['sequential'], due_on=b.get('dueOn'), signers=signers)
    if b.get('prefilled'):
        _requests(company_id).filter(pk=r.pk).update(prefilled=b['prefilled'])
        r.refresh_from_db()
    attach_file(company_id=company_id, file_id=meta['id'], user_id=user.id, purpose='signature_document',
                attached_to=f'signature_request:{r.id}')
    if b.get('send'):
        _send(user, r)
    return _out(r)


def _create_one(user: AuthUser, company_id: str, *, file_id: str, data: bytes, pages: int, title: str,
                message: str | None, sequential: bool, due_on, signers: list[dict], batch_id=None) -> SignatureRequest:
    r = SignatureRequest.objects.create(
        company_id=company_id, title=title, message=message or None, original_file_id=file_id,
        original_sha256=hashlib.sha256(data).hexdigest(), page_count=pages, sequential=sequential, due_on=due_on,
        created_by_id=user.id, batch_id=batch_id)
    SignatureSigner.objects.bulk_create([SignatureSigner(request=r, **s) for s in signers])
    _event(r, 'created', actor=user.id, signers=len(signers), **({'batch': str(batch_id)} if batch_id else {}))
    audit('esign_create', 'signature_request', actor_id=user.id, row_id=r.id,
          after={'title': title, 'signers': [s['name'] for s in signers], 'sha256': r.original_sha256,
                 'batch': str(batch_id) if batch_id else None})
    return r


@transaction.atomic
def send_again(user: AuthUser, request_id: str) -> dict:
    """A new draft from a finished, declined or voided document, to be signed again: a copy of the same PDF, the same
    signers (those who can still sign) with their fields, order and message. The old one stays as it was."""
    _require_hr(user)
    company_id = company_id_of(user)
    old = _load(company_id, request_id)
    if old.status not in ('completed', 'declined', 'voided'):
        raise ConflictError('Only a completed, declined or voided document can be sent again.')
    f = read_file(company_id, str(old.original_file_id))
    if hashlib.sha256(f['data']).hexdigest() != old.original_sha256:
        raise ConflictError('The stored document does not match what was sent. Upload it again.')
    signers, skipped = [], []
    for s in _signers(old):
        one, why = _signer_or_skip(company_id, s.employee_id, s.placements)
        if one is None:
            skipped.append(why)
        else:
            signers.append({**one, 'sort_order': len(signers)})
    if not signers:
        raise BadRequestError('Nobody on this document can sign any more: ' + '; '.join(skipped[:3]))
    copy = save_file(company_id=company_id, purpose='signature_document', filename=f.get('filename') or f'{old.title}.pdf',
                     file=ParsedFile('application/pdf', f['data']), uploaded_by=user.id)
    r = _create_one(user, company_id, file_id=copy['id'], data=f['data'], pages=old.page_count, title=old.title,
                    message=old.message, sequential=old.sequential, due_on=None, signers=signers)
    attach_file(company_id=company_id, file_id=copy['id'], user_id=user.id, purpose='signature_document',
                attached_to=f'signature_request:{r.id}')
    _event(r, 'updated', actor=user.id, copiedFrom=str(old.id))
    return {'request': _out(r), 'skipped': skipped}


def _signer_or_skip(company_id: str, employee_id, placements: list[dict]) -> tuple[dict | None, str | None]:
    """One resolved signer, or (None, the reason they were skipped) for bulk sending."""
    try:
        return _resolve_signers(company_id, [{'employeeId': str(employee_id), 'placements': placements}])[0], None
    except BadRequestError as e:
        return None, e.message if hasattr(e, 'message') else str(e)


@transaction.atomic
def bulk_create(user: AuthUser, body: dict) -> dict:
    """The same PDF to many employees, one request (and one copy of the file) each, grouped by a batch id. Each
    employee signs their own copy at the same boxes; a countersigner, if given, signs every copy after them. Employees
    who cannot sign (no sign-in, left the company) are skipped and listed, the rest are created."""
    import uuid

    _require_hr(user)
    b = validate(BulkIn, body)
    company_id = company_id_of(user)
    meta = _upload_for_signing(user, company_id, b['fileId'])
    try:
        pages = pdf.check_signable(meta['data'])
    except ValueError as e:
        raise BadRequestError(str(e)) from e
    if not any(p['kind'] == 'signature' for p in b['placements']):
        raise BadRequestError('Place at least one signature box for the employees.')
    counter = None
    if b.get('countersigner'):
        counter = _resolve_signers(company_id, [b['countersigner']])[0]
        if not any(p['kind'] == 'signature' for p in counter['placements']):
            raise BadRequestError('Place at least one signature box for the countersigner.')
    _check_placements([{'name': 'the employees', 'placements': b['placements']}] + ([counter] if counter else []), pages)

    batch_id = uuid.uuid4()
    created, skipped = [], []
    for employee_id in dict.fromkeys(b['employeeIds']):            # each employee once, in the order given
        signer, why = _signer_or_skip(company_id, employee_id, b['placements'])
        if signer is None:
            skipped.append({'employeeId': str(employee_id), 'reason': why})
            continue
        signers = [signer]
        if counter and str(counter['employee_id']) != str(signer['employee_id']):
            signers.append({**counter, 'sort_order': 1})
        copy = save_file(company_id=company_id, purpose='signature_document', filename=meta['filename'],
                         file=ParsedFile('application/pdf', meta['data']), uploaded_by=user.id)
        r = _create_one(user, company_id, file_id=copy['id'], data=meta['data'], pages=pages, title=b['title'],
                        message=b.get('message'), sequential=len(signers) > 1, due_on=b.get('dueOn'),
                        signers=signers, batch_id=batch_id)
        attach_file(company_id=company_id, file_id=copy['id'], user_id=user.id, purpose='signature_document',
                    attached_to=f'signature_request:{r.id}')
        if b['send']:
            _send(user, r)
        created.append(str(r.id))
    if not created:
        raise BadRequestError('None of the chosen employees can sign: ' +
                              '; '.join(s['reason'] for s in skipped[:5]))
    # The upload itself stays as the record of what was sent to the batch.
    attach_file(company_id=company_id, file_id=meta['id'], user_id=user.id, purpose='signature_document',
                attached_to=f'signature_batch:{batch_id}')
    return {'batchId': str(batch_id), 'created': len(created), 'skipped': skipped}


def _batch(user: AuthUser, batch_id: str) -> list[SignatureRequest]:
    _require_hr(user)
    rows = list(_requests(company_id_of(user)).filter(batch_id=parse_uuid(batch_id)).select_for_update())
    if not rows:
        raise NotFoundError('batch not found')
    return rows


@transaction.atomic
def remind_batch(user: AuthUser, batch_id: str) -> dict:
    n = 0
    for r in _batch(user, batch_id):
        if r.status == 'sent':
            sent = _notify_turn(r, _signers(r), reminder=True)
            _event(r, 'reminded', actor=user.id, count=sent)
            n += sent
    return {'reminded': n}


@transaction.atomic
def send_batch(user: AuthUser, batch_id: str) -> dict:
    n = 0
    for r in _batch(user, batch_id):
        if r.status == 'draft':
            _send(user, r)
            n += 1
    return {'sent': n}


def void_batch(user: AuthUser, batch_id: str, body: dict) -> dict:
    """Voids every copy still open (signed and declined copies stay as they are)."""
    b = validate(VoidIn, body)
    with transaction.atomic():
        ids = [str(r.id) for r in _batch(user, batch_id) if r.status in OPEN]
    for rid in ids:
        void_request(user, rid, {'reason': b['reason']})
    return {'voided': len(ids)}


@transaction.atomic
def update_request(user: AuthUser, request_id: str, body: dict) -> dict:
    """A draft's title, message, order, due date and signers (with their boxes). The PDF stays."""
    _require_hr(user)
    company_id = company_id_of(user)
    r = _load(company_id, request_id)
    if r.status != 'draft':
        raise ConflictError('Only a draft can be changed. Void it and send a new one instead.')
    b = validate(RequestIn, body)
    signers = _resolve_signers(company_id, b['signers'])
    _check_placements(signers, r.page_count)
    _check_prefilled(b.get('prefilled') or [], r.page_count)
    _requests(str(r.company_id)).filter(pk=r.pk).update(title=b['title'], message=b.get('message') or None,
                                                    sequential=b['sequential'], due_on=b.get('dueOn'), updated_at=Now(),
                                                    prefilled=b.get('prefilled') or [])
    SignatureSigner.objects.for_company(str(r.company_id)).filter(request=r).delete()
    SignatureSigner.objects.bulk_create([SignatureSigner(request=r, **s) for s in signers])
    r.refresh_from_db()
    _event(r, 'updated', actor=user.id)
    if b.get('send'):
        _send(user, r)
    return _out(r)


def _notify_turn(r: SignatureRequest, signers: list[SignatureSigner], only: set[str] | None = None,
                 reminder: bool = False) -> int:
    turn = _turn(r, signers) if only is None else only
    sent = 0
    for s in signers:
        if str(s.id) not in turn:
            continue
        notify(company_id=str(r.company_id), user_id=str(s.user_id), employee_id=str(s.employee_id),
               template='esign.reminder' if reminder else 'esign.request',
               title=f"{'Reminder: please' if reminder else 'Please'} sign {r.title}",
               body=f'{r.title} is waiting for your signature under Profile, Sign documents.'
                    + (f' Due {r.due_on.isoformat()}.' if r.due_on else ''),
               payload={'signatureRequestId': str(r.id)}, channels=('push', 'email'), to_email=s.email)
        sent += 1
    return sent


def _check_prefilled(items: list[dict], page_count: int) -> None:
    if any(i['page'] >= page_count for i in items):
        raise BadRequestError('One of your fields is on a page the document does not have.')
    if sum(1 for i in items if i['kind'] == 'image') > 10:
        raise BadRequestError('Add at most 10 pictures.')


def _print_prefilled(r: SignatureRequest) -> None:
    """Print HR's own fields (text, dates, ticks, pictures) into the document before anyone sees it: what is sent,
    and hashed, already carries them."""
    company_id = str(r.company_id)
    original = read_file(company_id, str(r.original_file_id))
    data = pdf.print_fields(original['data'], r.prefilled)
    stored = save_file(company_id=company_id, purpose='signature_document', filename=original.get('filename') or f'{r.title}.pdf',
                       file=ParsedFile('application/pdf', data), uploaded_by=None, attached_to=f'signature_request:{r.id}')
    _requests(company_id).filter(pk=r.pk).update(original_file_id=stored['id'], original_sha256=stored['sha256'])
    r.refresh_from_db()


def _send(user: AuthUser, r: SignatureRequest) -> None:
    signers = _signers(r)
    if not any(s.role != 'view' for s in signers):
        raise BadRequestError('Add at least one person who signs or fills it in.')
    missing = [s.name for s in signers
               if s.role == 'sign' and not any(p.get('kind', 'signature') == 'signature' for p in s.placements)]
    if missing:
        raise BadRequestError(f'Place a signature box for {", ".join(missing)} before sending.')
    empty = [s.name for s in signers if s.role == 'fill' and not s.placements]
    if empty:
        raise BadRequestError(f'Place at least one field for {", ".join(empty)} to fill in.')
    if r.prefilled:
        _print_prefilled(r)
    _requests(str(r.company_id)).filter(pk=r.pk).update(status='sent', sent_at=Now(), updated_at=Now())
    r.refresh_from_db()
    _event(r, 'sent', actor=user.id)
    audit('esign_send', 'signature_request', actor_id=user.id, row_id=r.id)
    _notify_turn(r, signers)


@transaction.atomic
def send_request(user: AuthUser, request_id: str) -> dict:
    _require_hr(user)
    r = _requests(company_id_of(user)).select_for_update().filter(pk=parse_uuid(request_id)).first()
    if r is None:
        raise NotFoundError('document not found')
    if r.status != 'draft':
        raise ConflictError('This document has already been sent.')
    _send(user, r)
    return _out(r)


@transaction.atomic
def remind(user: AuthUser, request_id: str) -> dict:
    _require_hr(user)
    r = _load(company_id_of(user), request_id)
    if r.status != 'sent':
        raise ConflictError('Only a document out for signing can be reminded.')
    n = _notify_turn(r, _signers(r), reminder=True)
    _event(r, 'reminded', actor=user.id, count=n)
    return {'reminded': n}


@transaction.atomic
def void_request(user: AuthUser, request_id: str, body: dict) -> dict:
    _require_hr(user)
    b = validate(VoidIn, body)
    r = _requests(company_id_of(user)).select_for_update().filter(pk=parse_uuid(request_id)).first()
    if r is None:
        raise NotFoundError('document not found')
    if r.status not in OPEN:
        raise ConflictError('Only a draft or a document out for signing can be voided.')
    _requests(str(r.company_id)).filter(pk=r.pk).update(status='voided', voided_at=Now(), voided_by_id=user.id,
                                                    void_reason=b['reason'], updated_at=Now())
    r.refresh_from_db()
    _event(r, 'voided', actor=user.id, reason=b['reason'])
    audit('esign_void', 'signature_request', actor_id=user.id, row_id=r.id, after={'reason': b['reason']})
    for s in _signers(r):
        if s.status == 'pending' and r.sent_at:
            notify(company_id=str(r.company_id), user_id=str(s.user_id), employee_id=str(s.employee_id),
                   template='esign.voided', title=f'{r.title} no longer needs your signature',
                   body=f'HR withdrew {r.title}: {b["reason"]}', payload={'signatureRequestId': str(r.id)})
    return _out(r)


def events(user: AuthUser, request_id: str) -> list[dict]:
    _require_hr(user)
    r = _load(company_id_of(user), request_id)
    names = {str(s.id): s.name for s in _signers(r)}
    actors = dict(AppUser.objects.filter(signature_events__request=r).values_list('id', 'name').distinct())
    return [{'kind': e.kind, 'at': _iso(e.at), 'signer': names.get(str(e.signer_id)) if e.signer_id else None,
             'actor': actors.get(e.actor_id), 'ip': e.ip, 'detail': e.detail}
            for e in SignatureEvent.objects.for_company(str(r.company_id)).filter(request=r).order_by('at')]


# ---------------------------------------------------------------- signers and HR

def get_request(user: AuthUser, request_id: str) -> dict:
    r = _load(company_id_of(user), request_id)
    mine = _hr_or_signer(user, r)
    out = _out(r, full=has_role(user, 'hr'), me=user.id if mine else None)
    if mine is not None and mine.status == 'signed' and mine.signature_file_id and out['me']:
        # The signature this person signed with (not whatever they have saved now), to show on their own boxes.
        import base64
        png = read_file(str(r.company_id), str(mine.signature_file_id))['data']
        out['me']['signatureImage'] = 'data:image/png;base64,' + base64.b64encode(png).decode()
        if mine.initials_file_id:
            ini = read_file(str(r.company_id), str(mine.initials_file_id))['data']
            out['me']['initialsImage'] = 'data:image/png;base64,' + base64.b64encode(ini).decode()
    return out


def original_pdf(user: AuthUser, request_id: str) -> dict:
    company_id = company_id_of(user)
    r = _load(company_id, request_id)
    _hr_or_signer(user, r)
    f = read_file(company_id, str(r.original_file_id))
    return {**f, 'filename': f'{r.title}.pdf'}


def signed_pdf(user: AuthUser, request_id: str) -> dict:
    company_id = company_id_of(user)
    r = _load(company_id, request_id)
    _hr_or_signer(user, r)
    if r.status != 'completed' or not r.signed_file_id:
        raise ConflictError('The signed copy is ready once everyone has signed.')
    f = read_file(company_id, str(r.signed_file_id))
    return {**f, 'filename': f'{r.title} (signed).pdf'}


def my_requests(user: AuthUser) -> list[dict]:
    """Documents sent to me, waiting ones first."""
    company_id = company_id_of(user)
    ids = SignatureSigner.objects.for_company(company_id).filter(user_id=user.id) \
        .exclude(request__status='draft').values_list('request_id', flat=True)
    rows = list(_requests(company_id).filter(pk__in=ids).order_by('-sent_at')[:200])
    by_req: dict[str, list[SignatureSigner]] = {}
    for s in SignatureSigner.objects.for_company(company_id).filter(request__in=rows).order_by('sort_order', 'name'):
        by_req.setdefault(str(s.request_id), []).append(s)
    out = [_out(r, by_req.get(str(r.id), []), full=False, me=user.id) for r in rows]
    out.sort(key=lambda d: (not (d['me'] and d['me']['myTurn']), d['status'] != 'sent'))
    return out


@transaction.atomic
def mark_viewed(user: AuthUser, request_id: str, ip: str | None) -> dict:
    r = _load(company_id_of(user), request_id)
    mine = SignatureSigner.objects.for_company(str(r.company_id)).select_for_update().filter(request=r, user_id=user.id).first()
    if mine is None or r.status == 'draft':
        raise NotFoundError('document not found')
    if mine.viewed_at is None:
        SignatureSigner.objects.for_company(str(r.company_id)).filter(pk=mine.pk).update(viewed_at=Now())
        _event(r, 'viewed', actor=user.id, signer=mine, ip=ip)
    return {'ok': True}


def _approval_payload(r: SignatureRequest, s: SignatureSigner, signed_at_iso: str, ip: str | None,
                      image_sha256: str, values: list) -> str:
    return json.dumps({'request': str(r.id), 'signer': str(s.id), 'employee': str(s.employee_id), 'user': str(s.user_id),
                       'document_sha256': r.original_sha256, 'signature_sha256': image_sha256, 'signed_at': signed_at_iso,
                       'ip': ip, 'consent': CONSENT, 'values': values}, sort_keys=True, separators=(',', ':'))


IMAGE_KINDS = ('signature', 'initials')
#: Filled in for the signer (they may change them); always required.
AUTO_KINDS = ('name', 'email', 'date', 'company', 'title')
#: Names used in messages for fields without a label.
KIND_NAMES = {'name': 'Name', 'email': 'Email', 'date': 'Date', 'company': 'Company', 'title': 'Job title',
              'text': 'A text field', 'number': 'A number field', 'checkbox': 'A checkbox', 'select': 'A dropdown',
              'radio': 'A choice', 'attachment': 'An attachment'}


def _attachment_value(signer: SignatureSigner, index: int, file_id: str) -> dict:
    """The file this signer added for this attachment field ({file, name}); anything else is refused."""
    from hajiri.db.models import StoredFile
    f = (StoredFile.objects.for_company(str(signer.request.company_id))
         .filter(pk=parse_uuid(file_id), purpose='esign_attachment', attached_to=f'signature_signer:{signer.id}:{index}')
         .values('id', 'filename').first()) if file_id else None
    if not f:
        raise BadRequestError('Add the file again: it was not found.')
    return {'file': str(f['id']), 'name': f['filename']}


def _field_values(signer: SignatureSigner, given: list[dict]) -> list:
    """One entry per placement: None for signature, initials and note boxes, the value for the others ('true' for a
    ticked checkbox, {file, name} for an attachment). Name, email, date, company and job title are always required
    (company and job title are filled in from the record when left empty); the others when HR marked them so.
    Numbers must be numbers and choices one of the options; values for image or note boxes or unknown indexes are
    refused."""
    import re
    facts = None
    typed = {}
    for v in given:
        if v['index'] in typed:
            raise BadRequestError('A field was filled in twice.')
        typed[v['index']] = ' '.join(v['value'].split())
    out = []
    for i, p in enumerate(signer.placements):
        kind = p.get('kind', 'signature')
        if kind in IMAGE_KINDS or kind == 'note':
            if i in typed:
                raise BadRequestError('A signature, initials or note box cannot take text.')
            out.append(None)
            continue
        value = typed.pop(i, '')
        label = p.get('label') or KIND_NAMES.get(kind, 'A field')
        if kind == 'attachment':
            if value:
                out.append(_attachment_value(signer, i, value))
            elif p.get('required', True):
                raise BadRequestError(f'Add "{label}" before signing.')
            else:
                out.append(None)
            continue
        if kind in ('company', 'title') and not value:
            facts = facts or _facts(signer)
            value = facts['company' if kind == 'company' else 'jobTitle']
        if kind == 'checkbox':
            if value not in ('', 'true', 'false'):
                raise BadRequestError(f'"{label}" can only be ticked or not.')
            value = 'true' if value == 'true' else ''
        if not value and (kind in AUTO_KINDS or p.get('required', True)):
            raise BadRequestError(f'Tick "{label}" before signing.' if kind == 'checkbox'
                                  else f'Fill in "{label}" before signing.')
        if value and kind == 'number' and not re.fullmatch(r'-?[\d,]*\.?\d+', value):
            raise BadRequestError(f'"{label}" must be a number.')
        if value and kind == 'email' and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', value):
            raise BadRequestError(f'"{label}" must be an email address.')
        if value and kind in ('select', 'radio') and value not in (p.get('options') or []):
            raise BadRequestError(f'Choose one of the options for "{label}".')
        out.append(value or None)
    if typed:
        raise BadRequestError('A value was sent for a field you do not have.')
    return out


def check_password(user: AuthUser, password: str) -> None:
    """Raises auth.WrongPassword; the API runs it under the reauth limiter."""
    from django.conf import settings

    from hajiri.core.auth import WRONG_PASSWORD, WrongPassword
    from hajiri.core.crypto import verify_password
    stored = AppUser.objects.filter(pk=user.id).values_list('password_hash', flat=True).first()
    if not stored or not verify_password(password, stored, settings.PASSWORD_PEPPER):
        raise WrongPassword(WRONG_PASSWORD)


@transaction.atomic
def sign(user: AuthUser, request_id: str, body: dict, *, ip: str | None, user_agent: str | None) -> dict:
    """The signer's signature (the password was checked by the caller). Completes the request when it is the last."""
    b = validate(SignIn, body)
    company_id = company_id_of(user)
    r = _requests(company_id).select_for_update().filter(pk=parse_uuid(request_id)).first()
    if r is None:
        raise NotFoundError('document not found')
    signers = _signers(r)
    mine = next((s for s in signers if str(s.user_id) == str(user.id)), None)
    if mine is None or r.status == 'draft':
        raise NotFoundError('document not found')
    if r.status != 'sent':
        raise ConflictError(f'This document is {r.get_status_display().lower()}; it can no longer be signed.')
    if mine.role == 'view':
        raise ConflictError('You get a copy of this document; there is nothing for you to sign.')
    if mine.status != 'pending':
        raise ConflictError('You have already responded to this document.')
    if str(mine.id) not in _turn(r, signers):
        raise ConflictError('It is not your turn yet: this document is signed in order.')
    if not b['consent']:
        raise BadRequestError('Tick the box to agree to sign electronically.')

    values = _field_values(mine, b.get('values') or [])
    stored = {'id': None, 'sha256': ''}
    if mine.role == 'sign':                # people who only fill in have no signature
        if not b.get('signature'):
            raise BadRequestError('Add your signature before signing.')
        image = parse_upload(b['signature'], allowed=('image/png',), max_bytes=SIGNATURE_IMAGE_MAX)
        stored = save_file(company_id=company_id, purpose='signature_image', filename=f'signature-{mine.name}.png',
                           file=ParsedFile(image.mime, image.data), uploaded_by=user.id,
                           attached_to=f'signature_signer:{mine.id}')
    initials_id = None
    if any(p.get('kind') == 'initials' for p in mine.placements):
        if not b.get('initials'):
            raise BadRequestError('Add your initials before signing.')
        ini = parse_upload(b['initials'], allowed=('image/png',), max_bytes=SIGNATURE_IMAGE_MAX)
        initials_id = save_file(company_id=company_id, purpose='signature_image', filename=f'initials-{mine.name}.png',
                                file=ParsedFile(ini.mime, ini.data), uploaded_by=user.id,
                                attached_to=f'signature_signer:{mine.id}')['id']
    at = clock_now()
    payload = _approval_payload(r, mine, at.isoformat(), ip, stored['sha256'], values)
    SignatureSigner.objects.for_company(str(r.company_id)).filter(pk=mine.pk).update(
        status='signed', signed_at=at, signature_file_id=stored['id'], ip=ip, user_agent=(user_agent or '')[:400],
        consent=CONSENT, approval_payload=payload, approval_signature=sign_approval(APPROVAL_KIND, payload),
        viewed_at=mine.viewed_at or at, field_values=values, initials_file_id=initials_id)
    _event(r, 'signed', actor=user.id, signer=mine, ip=ip)
    audit('esign_sign', 'signature_signer', actor_id=user.id, row_id=mine.id,
          after={'request': str(r.id), 'document_sha256': r.original_sha256})

    signers = _signers(r)
    if all(s.status == 'signed' for s in signers if s.role != 'view'):
        _complete(r, signers)
    else:
        if r.sequential:
            _notify_turn(r, signers)
    r.refresh_from_db()
    return _out(r, signers, full=False, me=user.id)


@transaction.atomic
def decline(user: AuthUser, request_id: str, body: dict, *, ip: str | None) -> dict:
    b = validate(DeclineIn, body)
    company_id = company_id_of(user)
    r = _requests(company_id).select_for_update().filter(pk=parse_uuid(request_id)).first()
    mine = SignatureSigner.objects.for_company(str(r.company_id)).filter(request=r, user_id=user.id).first() if r else None
    if r is None or mine is None or r.status == 'draft':
        raise NotFoundError('document not found')
    if r.status != 'sent' or mine.status != 'pending' or mine.role == 'view':
        raise ConflictError('This document can no longer be declined.')
    SignatureSigner.objects.for_company(str(r.company_id)).filter(pk=mine.pk).update(status='declined', declined_at=Now(), decline_reason=b['reason'],
                                                      ip=ip)
    _requests(str(r.company_id)).filter(pk=r.pk).update(status='declined', updated_at=Now())
    r.refresh_from_db()
    _event(r, 'declined', actor=user.id, signer=mine, ip=ip, reason=b['reason'])
    audit('esign_decline', 'signature_signer', actor_id=user.id, row_id=mine.id, after={'reason': b['reason']})
    if r.created_by_id:
        notify(company_id=company_id, user_id=str(r.created_by_id), template='esign.declined',
               title=f'{mine.name} declined to sign {r.title}', body=f'Reason: {b["reason"]}',
               payload={'signatureRequestId': str(r.id)}, channels=('push',))
    return _out(r, full=False, me=user.id)


# ---------------------------------------------------------------- completion

def _complete(r: SignatureRequest, signers: list[SignatureSigner]) -> None:
    """Build the signed PDF and finish the request (inside sign()'s transaction: a failure leaves the last signature
    unrecorded, so the signer can try again)."""
    company_id = str(r.company_id)
    original = read_file(company_id, str(r.original_file_id))['data']
    if hashlib.sha256(original).hexdigest() != r.original_sha256:
        raise ConflictError('The stored document does not match what was sent. Ask HR to send it again.')
    creator = AppUser.objects.filter(pk=r.created_by_id).values_list('email', flat=True).first() or 'HR'
    now = clock_now()
    fmt = lambda ts: ts.astimezone(pdf.NPT).strftime('%Y-%m-%d %H:%M NPT') if ts else None  # noqa: E731
    trail = {
        'title': r.title, 'id': str(r.id), 'sent_by': creator, 'sent_at': fmt(r.sent_at), 'completed_at': fmt(now),
        'original_sha256': r.original_sha256,
        'signers': [{'name': s.name + (' (filled in)' if s.role == 'fill' else ''), 'email': s.email,
                     'signed_at': fmt(s.signed_at), 'viewed_at': fmt(s.viewed_at), 'ip': s.ip,
                     'consent': 'I agree to sign electronically', 'approval_signature': s.approval_signature}
                    for s in signers if s.role != 'view'],
    }
    marks = []
    for n, s in enumerate([s for s in signers if s.role != 'view'], 1):
        image = read_file(company_id, str(s.signature_file_id))['data'] if s.signature_file_id else None
        initials = read_file(company_id, str(s.initials_file_id))['data'] if s.initials_file_id else None
        marks.append(pdf.SignerMark(
            field_name=f'Signature{n}', name=s.name, signed_at=s.signed_at, image_png=image, reason=f'Signed by {s.name}',
            placements=tuple(pdf.Placement(p['page'], p['x'], p['y'], p['w'], p['h'], p.get('kind', 'signature'))
                             for p in s.placements),
            values=tuple(s.field_values or ()), initials_png=initials, email=s.email, pades=s.role == 'sign'))
    data = pdf.build_signed_pdf(original, trail, marks)
    stored = save_file(company_id=company_id, purpose='signed_document', filename=f'{r.title} (signed).pdf',
                       file=ParsedFile('application/pdf', data), uploaded_by=None,
                       attached_to=f'signature_request:{r.id}')
    _requests(str(r.company_id)).filter(pk=r.pk).update(status='completed', completed_at=now, signed_file_id=stored['id'],
                                                    signed_sha256=stored['sha256'], updated_at=Now())
    _event(r, 'completed', actor=None, sha256=stored['sha256'])
    audit('esign_complete', 'signature_request', row_id=r.id, after={'signed_sha256': stored['sha256']})
    recipients = {str(s.user_id): s for s in signers}
    for uid, s in recipients.items():
        notify(company_id=company_id, user_id=uid, employee_id=str(s.employee_id), template='esign.completed',
               title=f'{r.title} is signed', body='Everyone has signed. Download your copy under Profile, Sign documents.',
               payload={'signatureRequestId': str(r.id)}, channels=('push',))
    if r.created_by_id and str(r.created_by_id) not in recipients:
        notify(company_id=company_id, user_id=str(r.created_by_id), template='esign.completed',
               title=f'{r.title} is signed', body='Everyone has signed. The signed PDF is ready.',
               payload={'signatureRequestId': str(r.id)}, channels=('push',))


def verify(user: AuthUser, request_id: str) -> dict:
    """The signed PDF's embedded signatures and each signer's approval signature, checked now."""
    company_id = company_id_of(user)
    r = _load(company_id, request_id)
    _hr_or_signer(user, r)
    signers = _signers(r)
    out = {'status': r.status, 'originalSha256': r.original_sha256,
           'signers': [{'name': s.name, 'approval': approval_status(APPROVAL_KIND, s.approval_payload or '',
                                                                     s.approval_signature) if s.status == 'signed'
                        else s.status} for s in signers]}
    if r.signed_file_id:
        data = read_file(company_id, str(r.signed_file_id))['data']
        out['signedSha256Matches'] = hashlib.sha256(data).hexdigest() == r.signed_sha256
        out['originalPreserved'] = hashlib.sha256(data[:len(read_file(company_id, str(r.original_file_id))['data'])]) \
            .hexdigest() == r.original_sha256
        out['pdfSignatures'] = pdf.signature_report(data)
        out['certificate'] = {'subject': pdf.signing_identity().cert.subject.rfc4514_string(),
                              'sha256': pdf.signing_identity().fingerprint, 'source': pdf.signing_identity().source}
    return out


def placement_info(user: AuthUser, file_id: str) -> dict:
    """Page sizes of an uploaded PDF, for the placement editor (HR, before the request exists)."""
    _require_hr(user)
    f = _upload_for_signing(user, company_id_of(user), file_id)
    try:
        pdf.check_signable(f['data'])
    except ValueError as e:
        raise BadRequestError(str(e)) from e
    return {'pages': [{'width': w, 'height': h} for w, h in pdf.page_sizes(f['data'])]}


def overdue_reminders(today: date | None = None) -> int:
    """Daily: remind signers of documents due within two days or overdue (once a day at most, by the job's cadence)."""
    today = today or clock_now().date()
    n = 0
    for r in SignatureRequest.objects.filter(status='sent', due_on__isnull=False,
                                             due_on__lte=date.fromordinal(today.toordinal() + 2)):
        with transaction.atomic():
            n += _notify_turn(r, _signers(r), reminder=True)
    return n


# ---------------------------------------------------------------- saved signature (per person)

def _saved_aad(user_id) -> str:
    return f'saved_signature:{user_id}'


def my_signature(user: AuthUser) -> dict:
    """The person's saved signature as a PNG data URL, or null."""
    import base64

    from hajiri.core.crypto import field_cipher
    from hajiri.db.models import SavedSignature
    row = SavedSignature.objects.filter(user_id=user.id).first()
    if row is None:
        return {'signature': None, 'updatedAt': None}
    b64 = field_cipher().decrypt(bytes(row.image_enc), _saved_aad(user.id))
    return {'signature': f'data:image/png;base64,{b64}', 'updatedAt': _iso(row.updated_at)}


@transaction.atomic
def save_my_signature(user: AuthUser, body: dict) -> dict:
    """Keep this PNG as the person's signature (replacing any earlier one). The image is drawn again without metadata."""
    import base64

    from hajiri.core.crypto import field_cipher
    from hajiri.core.images import strip_metadata
    from hajiri.db.models import SavedSignature
    b = validate(SavedSignatureIn, body)
    image = parse_upload(b['signature'], allowed=('image/png',), max_bytes=SIGNATURE_IMAGE_MAX)
    data = strip_metadata(image.data, 'image/png')
    sha = hashlib.sha256(data).hexdigest()
    blob = field_cipher().encrypt(base64.b64encode(data).decode(), _saved_aad(user.id))
    SavedSignature.objects.update_or_create(user_id=user.id, defaults={'image_enc': blob, 'sha256': sha,
                                                                        'updated_at': clock_now()})
    audit('esign_signature_saved', 'saved_signature', actor_id=user.id, row_id=user.id, after={'sha256': sha})
    return my_signature(user)


@transaction.atomic
def delete_my_signature(user: AuthUser) -> dict:
    from hajiri.db.models import SavedSignature
    n, _ = SavedSignature.objects.filter(user_id=user.id).delete()
    if n:
        audit('esign_signature_removed', 'saved_signature', actor_id=user.id, row_id=user.id)
    return {'signature': None, 'updatedAt': None}


# ---------------------------------------------------------------- attachments (files a signer adds)

@transaction.atomic
def add_attachment(user: AuthUser, request_id: str, body: dict) -> dict:
    """Store a file for one of the signer's attachment fields before they sign (one file per request, so large ones
    fit). Returns {fileId, name, bytes}; signing then sends the fileId as that field's value."""
    b = validate(AttachmentIn, body)
    company_id = company_id_of(user)
    r = _load(company_id, request_id)
    signers = _signers(r)
    mine = next((s for s in signers if str(s.user_id) == str(user.id)), None)
    if mine is None or r.status == 'draft':
        raise NotFoundError('document not found')
    if r.status != 'sent' or mine.status != 'pending' or mine.role == 'view' or str(mine.id) not in _turn(r, signers):
        raise ConflictError('This document cannot take files now.')
    i = b['index']
    if i >= len(mine.placements) or mine.placements[i].get('kind') != 'attachment':
        raise BadRequestError('That field does not take a file.')
    f = parse_upload(b['dataUrl'], allowed=ATTACHMENT_TYPES, max_bytes=ATTACHMENT_MAX)
    name = ''.join(c if c.isalnum() or c in ' ._-()' else '_' for c in b['filename'])[:120] or 'file'
    stored = save_file(company_id=company_id, purpose='esign_attachment', filename=name, file=f, uploaded_by=user.id,
                       attached_to=f'signature_signer:{mine.id}:{i}')
    return {'fileId': stored['id'], 'name': name, 'bytes': len(f.data)}


def attachment_file(user: AuthUser, request_id: str, signer_id: str, index: int) -> dict:
    """A file a signer added (after they signed): for HR, and for that signer."""
    company_id = company_id_of(user)
    r = _load(company_id, request_id)
    s = next((x for x in _signers(r) if str(x.id) == signer_id), None)
    if s is None or (not has_role(user, 'hr') and str(s.user_id) != str(user.id)):
        raise NotFoundError('file not found')
    v = (s.field_values or [None] * (index + 1))[index] if index < len(s.field_values or []) else None
    if not isinstance(v, dict) or not v.get('file'):
        raise NotFoundError('file not found')
    f = read_file(company_id, v['file'])
    return {**f, 'filename': v.get('name') or f.get('filename')}


# ---------------------------------------------------------------- saved fields (HR's own field library)

def saved_fields(user: AuthUser) -> list[dict]:
    from hajiri.core.settings_store import get_setting
    _require_hr(user)
    v = get_setting(company_id_of(user), SAVED_FIELDS_KEY, [])
    return v if isinstance(v, list) else []


def set_saved_fields(user: AuthUser, body: dict) -> list[dict]:
    from hajiri.core.settings_store import put_setting
    _require_hr(user)
    company_id = company_id_of(user)
    fields = validate(SavedFieldsIn, body)['fields']
    clean = []
    for f in fields:
        f = dict(f)
        if f['kind'] in ('select', 'radio'):
            f['options'] = [o.strip() for o in f.get('options') or [] if o.strip()]
            if len(f['options']) < 2:
                raise BadRequestError(f'"{f["name"]}" needs at least two options.')
        else:
            f.pop('options', None)
        if f['kind'] != 'note':
            f.pop('note', None)
        clean.append(f)
    with transaction.atomic():
        put_setting(company_id, SAVED_FIELDS_KEY, clean, updated_by=user.id)
        audit('update', 'company_setting', actor_id=user.id, row_id=None, after={'key': SAVED_FIELDS_KEY, 'count': len(clean)})
    return clean
