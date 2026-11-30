"""
A letter template sent for e-signing (POST /api/v1/esign/from-letter).

HR picks a letter template (appointment, offer, NDA...), may edit its text for this letter, picks the employee and,
optionally, who signs for the company. The letter is filled in with the employee's details, made into a PDF
(hajiri.documents.letter_pdf) and saved as a draft signature request whose fields sit on the letter's places to sign.
HR then checks or moves the fields and sends it like any other document.

Calling it again with `draftId` rebuilds that draft (after the text, the employee or the signatory changed), keeping
its letter reference number.
"""
from __future__ import annotations

from django.db import transaction
from django.db.models.functions import Now
from drf_spectacular.utils import extend_schema_serializer
from rest_framework import serializers

from hajiri.core.auth import AuthUser, company_id_of
from hajiri.core.bsdate import bs_label
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError, ConflictError, NotFoundError
from hajiri.core.validation import validate
from hajiri.db.models import Employee, LetterTemplate, SignatureEvent, SignatureSigner
from hajiri.documents.letter_pdf import build_letter_pdf
from hajiri.documents.letters import (
    company_head, employee_letter_values, letter_settings, next_ref_no, unknown_placeholders,
)
from hajiri.files.store import ParsedFile, attach_file, save_file
from hajiri.people.serializers import StrictSerializer, nullish_text, text

from . import pdf
from .services import _create_one, _event, _load, _out, _require_hr, _requests, _resolve_signers

KIND = {'signature': 'signature', 'initials': 'initials', 'date': 'date'}


@extend_schema_serializer(component_name='SignatureFromLetterIn')
class FromLetterIn(StrictSerializer):
    templateId = serializers.UUIDField(required=False, allow_null=True)   # none: a letter imported from Word
    subject = text(160, required=False)
    body = serializers.CharField(max_length=100000, required=False, trim_whitespace=False)
    employeeId = serializers.UUIDField()
    signatoryEmployeeId = serializers.UUIDField(required=False, allow_null=True)
    #: Who receives it, in order, and what each does (sign, fill or view). Without it: the signatory then the employee.
    people = serializers.ListField(child=serializers.DictField(), required=False, max_length=20)
    message = nullish_text(2000)
    draftId = serializers.UUIDField(required=False, allow_null=True)


def _letter_ref(r) -> str | None:
    ev = (SignatureEvent.objects.for_company(str(r.company_id)).filter(request=r, detail__has_key='letterRef')
          .order_by('-at').values_list('detail', flat=True).first())
    return ev.get('letterRef') if ev else None


@transaction.atomic
def from_letter(user: AuthUser, body: dict) -> dict:
    _require_hr(user)
    b = validate(FromLetterIn, body)
    company_id = company_id_of(user)
    if b.get('templateId'):
        t = (LetterTemplate.objects.for_company(company_id).filter(pk=b['templateId'], active=True)
             .values('code', 'name', 'subject', 'body').first())
        if not t:
            raise NotFoundError('template not found')
    else:
        if not b.get('subject') or not b.get('body'):
            raise BadRequestError('Give the letter a subject and some text.')
        t = {'code': 'custom', 'name': b['subject'], 'subject': b['subject'], 'body': b['body']}
    subject = b.get('subject') or t['subject']
    text_ = b['body'] if b.get('body') is not None else t['body']
    from hajiri.documents.letter_html import is_html, plain_text
    if not (plain_text(text_) if is_html(text_) else text_).strip():
        raise BadRequestError('The letter is empty.')
    bad = unknown_placeholders(subject, text_)
    if bad:
        raise BadRequestError(f"These are not known fields: {', '.join(bad)}. Pick fields from the list instead.")
    employee_id, signatory_id = str(b['employeeId']), b.get('signatoryEmployeeId')
    signatory_id = str(signatory_id) if signatory_id else None
    if signatory_id == employee_id:
        raise BadRequestError('The employee cannot also sign for the company. Choose someone else.')
    if 'sign.company' in text_ and not signatory_id:
        raise BadRequestError('This letter has a place for the company to sign: choose who signs for the company.')

    draft = None
    if b.get('draftId'):
        draft = _load(company_id, str(b['draftId']))
        if draft.status != 'draft':
            raise ConflictError('Only a draft can be rebuilt.')
    s = letter_settings(company_id)
    ref = (_letter_ref(draft) if draft else None) or next_ref_no(company_id, s.get('refPrefix') or '')
    values = employee_letter_values(company_id, employee_id, ref_no=ref)
    if values is None:
        raise BadRequestError('The employee is not in this company.')

    if b.get('people'):
        people = [{'employeeId': str(p.get('employeeId')), 'role': p.get('role') if p.get('role') in ('sign', 'fill', 'view') else 'sign'}
                  for p in b['people']]
    else:
        people = ([{'employeeId': signatory_id}] if signatory_id else []) + [{'employeeId': employee_id}]
    resolved = _resolve_signers(company_id, people)     # checks they work here and can sign in
    # Who signs for the company: the chosen person (with their job title), else the letter settings' signatory.
    # Who signs for the company: the chosen signatory, else the first other person who signs, else the settings.
    if b.get('people'):
        first = next((r_ for r_ in resolved if r_['role'] == 'sign' and str(r_['employee_id']) != employee_id), None)
        signatory_id = str(first['employee_id']) if first else None
    if signatory_id:
        title_ = Employee.objects.for_company(company_id).filter(pk=signatory_id).values_list('designation', flat=True).first()
        name_ = next(r_['name'] for r_ in resolved if str(r_['employee_id']) == signatory_id)
        signatory = {'name': name_, 'title': title_ or s.get('signatoryTitle')}
    else:
        signatory = {'name': s.get('signatoryName'), 'title': s.get('signatoryTitle')}
    values = {**values, 'signatory.name': signatory['name'], 'signatory.title': signatory['title']}
    data, places, missing = build_letter_pdf(company=company_head(company_id), ref_no=ref, date_label=bs_label(npt_today().isoformat()),
                                             subject=subject, body=text_, values=values, signatory=signatory,
                                             company_signs=bool(signatory_id), footer_text=s.get('footerText'))
    pages = pdf.check_signable(data)

    def boxes(who):
        return [{'page': p.page, 'kind': KIND[p.kind], 'x': p.x, 'y': p.y, 'w': p.w, 'h': p.h}
                for p in places if p.who == who]
    # Places written into an older plain-text letter: the employee's go to the letter's employee, the company's to
    # the first other person who signs.
    for r_ in resolved:
        if r_['role'] != 'view' and str(r_['employee_id']) == employee_id:
            r_['placements'] = boxes('employee')
            break
    other = next((r_ for r_ in resolved if r_['role'] == 'sign' and str(r_['employee_id']) != employee_id), None)
    if other is not None:
        other['placements'] = boxes('company')
    for i, r in enumerate(resolved):
        r['sort_order'] = i
    title = f"{subject} – {values['employee.name']}"
    stored = save_file(company_id=company_id, purpose='signature_document', filename=f'{title}.pdf',
                       file=ParsedFile('application/pdf', data), uploaded_by=user.id)
    if draft is None:
        r = _create_one(user, company_id, file_id=stored['id'], data=data, pages=pages, title=title,
                        message=b.get('message'), sequential=len(resolved) > 1, due_on=None, signers=resolved)
    else:
        import hashlib
        r = draft
        _requests(company_id).filter(pk=r.pk).update(
            title=title, original_file_id=stored['id'], original_sha256=hashlib.sha256(data).hexdigest(),
            page_count=pages, sequential=len(resolved) > 1, updated_at=Now(),
            **({'message': b['message']} if 'message' in b else {}))
        SignatureSigner.objects.for_company(company_id).filter(request=r).delete()
        SignatureSigner.objects.bulk_create([SignatureSigner(request=r, **x) for x in resolved])
        r.refresh_from_db()
    attach_file(company_id=company_id, file_id=stored['id'], user_id=user.id, purpose='signature_document',
                attached_to=f'signature_request:{r.id}')
    _event(r, 'updated', actor=user.id, letterRef=ref, template=t['code'])
    return {'request': _out(r), 'missing': missing, 'refNo': ref}


@extend_schema_serializer(component_name='SignatureLetterPreviewIn')
class LetterPreviewIn(StrictSerializer):
    subject = text(160, required=False, allow_blank=True)
    body = serializers.CharField(max_length=100000, allow_blank=True, trim_whitespace=False)
    employeeId = serializers.UUIDField(required=False, allow_null=True)


def letter_preview(user: AuthUser, body: dict) -> bytes:
    """The letter as it will be sent, as a PDF, for the live preview next to the editor. Without an employee, each
    detail shows its name in brackets ("[Employee full name]")."""
    from hajiri.documents.letters import PLACEHOLDERS
    _require_hr(user)
    b = validate(LetterPreviewIn, body)
    company_id = company_id_of(user)
    values = None
    if b.get('employeeId'):
        values = employee_letter_values(company_id, str(b['employeeId']), ref_no='DRAFT')
    if values is None:
        values = {p['key']: f"[{p['label']}]" for p in PLACEHOLDERS}
    s = letter_settings(company_id)
    data, _places, _missing = build_letter_pdf(
        company=company_head(company_id), ref_no='DRAFT', date_label=bs_label(npt_today().isoformat()),
        subject=b.get('subject') or '', body=b['body'] or ' ', values=values,
        signatory={'name': s.get('signatoryName'), 'title': s.get('signatoryTitle')}, company_signs=False,
        footer_text=s.get('footerText'))
    return data
