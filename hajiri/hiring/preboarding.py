"""
Pre-boarding: a link HR sends a candidate once their offer is approved.

The candidate (not signed in; the link's 256-bit token is the key, only its SHA-256 is stored, and failed lookups are
rate limited per network) reads the offer letter and either accepts it, typing their full name as their signature, or
declines with a reason. Accepting records the name, time, network address and the SHA-256 of the letter exactly as
shown, and marks the offer accepted as if HR had recorded the reply. Then they send their personal, contact, bank and
ID details (encrypted with the field cipher, AAD preboarding:<id>) and upload their documents.

At hire (a hire hook) the details go onto the new employee record: PAN and bank account encrypted under the employee's
own AADs, the emergency contact, and the documents as employee documents waiting for HR to verify.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.db.models.functions import Now
from django.utils import timezone

from hajiri.core import ratelimit
from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, company_id_of, has_module
from hajiri.core.crypto import field_cipher
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError, TooManyRequestsError
from hajiri.core.net import client_network
from hajiri.db.models import (
    Employee, EmployeeEmergencyContact, HiringJob, HiringOffer, PreboardingFile, PreboardingInvite,
)

LINK_DAYS = 21
MAX_FILES = 12
FILE_KINDS = ('citizenship', 'pan', 'photo', 'academic', 'experience', 'other')
FILE_LABEL = {'citizenship': 'Citizenship certificate', 'pan': 'PAN card', 'photo': 'Passport-size photo',
              'academic': 'Academic certificate', 'experience': 'Experience letter', 'other': 'Other document'}
# The employee document category each upload is filed under at hire (documents.letters.DEFAULT_CATEGORIES).
DOC_CATEGORY = {'citizenship': 'citizenship', 'pan': 'pan_card', 'photo': 'photo', 'academic': 'academic',
                'experience': 'experience', 'other': 'other'}
LOOKUP_LIMITS = [(30, timedelta(minutes=15)), (200, timedelta(days=1))]
S = PreboardingInvite.Status


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _aad(invite_id) -> str:
    return f'preboarding:{invite_id}'


def _need_hiring(user: AuthUser) -> str:
    if not has_module(user, 'hiring'):
        raise ForbiddenError('requires role hr or recruiter')
    return company_id_of(user)


# ---------------------------------------------------------------- HR

def _invite_row(i: dict) -> dict:
    return {'id': str(i['id']), 'offerId': str(i['offer_id']), 'status': i['status'], 'expiresAt': i['expires_at'].isoformat(),
            'openedAt': i['opened_at'].isoformat() if i['opened_at'] else None,
            'respondedAt': i['responded_at'].isoformat() if i['responded_at'] else None, 'acceptedName': i['accepted_name'],
            'declineReason': i['decline_reason'], 'submittedAt': i['submitted_at'].isoformat() if i['submitted_at'] else None,
            'appliedToEmployeeId': str(i['applied_to_employee_id']) if i['applied_to_employee_id'] else None,
            'letterSha256': i['letter_sha256']}


INVITE_FIELDS = ('id', 'offer_id', 'status', 'expires_at', 'opened_at', 'responded_at', 'accepted_name', 'decline_reason',
                 'submitted_at', 'applied_to_employee_id', 'letter_sha256')


def create_invite(user: AuthUser, offer_id: str) -> dict:
    """A new link for an approved offer (any earlier live link is revoked). The token is returned once."""
    company_id = _need_hiring(user)
    token = secrets.token_urlsafe(32)
    with transaction.atomic():
        o = (HiringOffer.objects.for_company(company_id).select_for_update().filter(pk=offer_id)
             .values('id', 'status', 'application_id').first())
        if not o:
            raise NotFoundError('offer not found')
        if o['status'] not in (HiringOffer.Status.APPROVED, HiringOffer.Status.ACCEPTED):
            raise ConflictError('send the pre-boarding link once the offer is approved')
        PreboardingInvite.objects.for_company(company_id).filter(offer_id=offer_id).exclude(status=S.REVOKED).update(status=S.REVOKED)
        # An offer the candidate already accepted (HR recorded it) skips straight to their details.
        accepted = o['status'] == HiringOffer.Status.ACCEPTED
        inv = PreboardingInvite.objects.create(
            company_id=company_id, application_id=o['application_id'], offer_id=offer_id, token_hash=_hash(token),
            expires_at=timezone.now() + timedelta(days=LINK_DAYS), created_by_id=user.id,
            **({'status': S.ACCEPTED, 'accepted_name': '(recorded by HR)', 'responded_at': timezone.now(),
                'letter_sha256': '-'} if accepted else {}))
        audit('create', 'preboarding_invite', actor_id=user.id, row_id=str(inv.pk), after={'offerId': str(offer_id)})
    row = PreboardingInvite.objects.for_company(company_id).filter(pk=inv.pk).values(*INVITE_FIELDS).get()
    return {'invite': _invite_row(row), 'path': f'/welcome/{token}'}


def revoke(user: AuthUser, invite_id: str) -> dict:
    company_id = _need_hiring(user)
    with transaction.atomic():
        n = (PreboardingInvite.objects.for_company(company_id).filter(pk=invite_id).exclude(status=S.REVOKED)
             .update(status=S.REVOKED))
        if not n:
            raise ConflictError('this link is already revoked')
        audit('revoke', 'preboarding_invite', actor_id=user.id, row_id=invite_id)
    return {'ok': True}


def for_application(user: AuthUser, application_id: str) -> dict:
    """The application's links, newest first, with the candidate's details and documents for HR."""
    company_id = _need_hiring(user)
    out = []
    for i in (PreboardingInvite.objects.for_company(company_id).filter(application_id=application_id)
              .order_by('-created_at').values(*INVITE_FIELDS, 'details_enc')):
        row = _invite_row(i)
        row['details'] = _reveal(i['id'], i['details_enc'])
        row['files'] = [{'id': str(f['id']), 'kind': f['kind'], 'label': FILE_LABEL[f['kind']], 'fileId': str(f['file_id']),
                         'filename': f['file__filename'], 'bytes': f['file__bytes']}
                        for f in PreboardingFile.objects.for_company(company_id).filter(invite_id=i['id'])
                        .order_by('created_at').values('id', 'kind', 'file_id', 'file__filename', 'file__bytes')]
        out.append(row)
    return {'invites': out}


def hr_file(user: AuthUser, invite_id: str, file_id: str) -> dict:
    from hajiri.files.store import read_file
    company_id = _need_hiring(user)
    if not PreboardingFile.objects.for_company(company_id).filter(invite_id=invite_id, file_id=file_id).exists():
        raise NotFoundError('file not found')
    return read_file(company_id, file_id)


def _reveal(invite_id, enc) -> dict | None:
    if not enc:
        return None
    return json.loads(field_cipher().decrypt(bytes(enc), _aad(invite_id)))


# ---------------------------------------------------------------- the candidate (public, by token)

def _by_token(token: str, ip: str | None, *, lock: bool = False) -> dict:
    bucket = ratelimit.digest('preboarding', client_network(ip))
    if ratelimit.over(ratelimit.Scope.PREBOARDING, bucket, LOOKUP_LIMITS):
        raise TooManyRequestsError('Too many attempts from this connection. Please try again later.')
    # Unscoped on purpose: the token is the key (no one is signed in) and the row names its company, which every
    # later read here is scoped to.
    qs = PreboardingInvite.objects.filter(token_hash=_hash(token or ''))
    i = (qs.select_for_update(of=('self',)) if lock else qs).values(
        *INVITE_FIELDS, 'company_id', 'application_id', 'details_enc', candidate=F('application__candidate__name'),
        company_name=F('company__name_en')).first()
    if not i:
        ratelimit.hit(ratelimit.Scope.PREBOARDING, bucket)
        raise NotFoundError('This link is not valid. Ask HR for a new one.')
    if i['status'] == S.REVOKED:
        raise NotFoundError('This link was replaced or withdrawn. Ask HR for a new one.')
    if i['expires_at'] < timezone.now() and i['status'] != S.SUBMITTED:
        raise NotFoundError('This link has expired. Ask HR for a new one.')
    i['company_id'] = str(i['company_id'])
    return i


def _letter(company_id: str, offer_id) -> str:
    from hajiri.hiring.offer_letter import render_offer_letter
    from hajiri.core.clock import NPT
    o = (HiringOffer.objects.for_company(company_id).filter(pk=offer_id)
         .values('id', 'designation', 'salary', 'join_date', 'expires_on', 'notes', 'created_at', 'status',
                 candidate=F('application__candidate__name'), job_id=F('application__job_id')).get())
    j = (HiringJob.objects.for_company(company_id).filter(pk=o['job_id'])
         .values('employment_type', 'location', department=F('org_unit__name_en'), code=F('company__code'),
                 name_en=F('company__name_en')).get())
    return render_offer_letter(
        company=j['name_en'], candidate=o['candidate'], designation=o['designation'], department=j['department'],
        location=j['location'], employment_type=j['employment_type'], salary=o['salary'], join_date=o['join_date'],
        expires_on=o['expires_on'], notes=o['notes'], issued_on=o['created_at'].astimezone(NPT).date().isoformat(),
        reference=f"{j['code']}/HR/OFFER/{str(o['id'])[-6:].upper()}", draft=False)


def portal(token: str, ip: str | None) -> dict:
    with transaction.atomic():
        i = _by_token(token, ip, lock=True)
        if not i['opened_at']:
            PreboardingInvite.objects.for_company(i['company_id']).filter(pk=i['id']).update(opened_at=Now())
    o = (HiringOffer.objects.for_company(i['company_id']).filter(pk=i['offer_id'])
         .values('designation', 'join_date', 'expires_on', 'status').get())
    files = [{'id': str(f['id']), 'kind': f['kind'], 'label': FILE_LABEL[f['kind']], 'filename': f['file__filename']}
             for f in PreboardingFile.objects.for_company(i['company_id']).filter(invite_id=i['id'])
             .order_by('created_at').values('id', 'kind', 'file__filename')]
    return {'company': i['company_name'], 'candidate': i['candidate'], 'status': i['status'],
            'offer': {'designation': o['designation'], 'joinDate': o['join_date'].isoformat(),
                      'expiresOn': o['expires_on'].isoformat() if o['expires_on'] else None},
            'letterHtml': _letter(i['company_id'], i['offer_id']) if i['status'] in (S.SENT, S.ACCEPTED, S.SUBMITTED) else None,
            'acceptedName': i['accepted_name'], 'details': _reveal(i['id'], i['details_enc']), 'files': files,
            'fileKinds': [{'value': k, 'label': FILE_LABEL[k]} for k in FILE_KINDS]}


def _norm(s: str) -> str:
    return ' '.join((s or '').lower().split())


def respond(token: str, ip: str | None, b: dict) -> dict:
    """Accept (typed full name) or decline the offer through the link."""
    from hajiri.hiring.services import add_event
    with transaction.atomic():
        i = _by_token(token, ip, lock=True)
        if i['status'] != S.SENT:
            raise ConflictError('You have already answered this offer.')
        offer = HiringOffer.objects.for_company(i['company_id']).select_for_update().filter(pk=i['offer_id']).values('status').get()
        if offer['status'] != HiringOffer.Status.APPROVED:
            raise ConflictError('This offer can no longer be answered here. Please contact HR.')
        if b['response'] == 'accept':
            if _norm(b.get('typedName')) != _norm(i['candidate']):
                raise BadRequestError(f"Type your full name exactly as on the letter ({i['candidate']}) to sign.")
            letter = _letter(i['company_id'], i['offer_id'])
            PreboardingInvite.objects.for_company(i['company_id']).filter(pk=i['id']).update(
                status=S.ACCEPTED, accepted_name=b['typedName'].strip(), responded_at=Now(), responded_ip=ip,
                letter_sha256=hashlib.sha256(letter.encode()).hexdigest())
            new = HiringOffer.Status.ACCEPTED
        else:
            PreboardingInvite.objects.for_company(i['company_id']).filter(pk=i['id']).update(status=S.DECLINED, responded_at=Now(), responded_ip=ip,
                                                                decline_reason=(b.get('reason') or '').strip() or None)
            new = HiringOffer.Status.DECLINED
        HiringOffer.objects.for_company(i['company_id']).filter(pk=i['offer_id']).update(status=new, responded_at=Now())
        add_event(company_id=i['company_id'], application_id=str(i['application_id']), actor_id=None, kind='offer',
                  body=f'Offer {new} by the candidate through the pre-boarding link', data={'offerId': str(i['offer_id'])})
        audit(str(new), 'hiring_offer', actor_id=None, row_id=str(i['offer_id']), after={'via': 'preboarding', 'ip': ip})
    return portal(token, ip)


def save_details(token: str, ip: str | None, details: dict) -> dict:
    with transaction.atomic():
        i = _by_token(token, ip, lock=True)
        if i['status'] not in (S.ACCEPTED, S.SUBMITTED):
            raise ConflictError('Accept the offer first.')
        if i['applied_to_employee_id']:
            raise ConflictError('You have already joined; update your details from your profile.')
        enc = field_cipher().encrypt(json.dumps(details, default=str), _aad(i['id']))
        PreboardingInvite.objects.for_company(i['company_id']).filter(pk=i['id']).update(details_enc=enc, status=S.SUBMITTED, submitted_at=Now())
        audit('submit', 'preboarding_invite', actor_id=None, row_id=str(i['id']), after={'fields': sorted(details)})
    return portal(token, ip)


def upload(token: str, ip: str | None, kind: str, filename: str, data_url: str) -> dict:
    from hajiri.files.store import parse_upload, save_file
    if kind not in FILE_KINDS:
        raise BadRequestError('unknown document kind')
    parsed = parse_upload(data_url, max_bytes=5 * 1024 * 1024)
    with transaction.atomic():
        i = _by_token(token, ip, lock=True)
        if i['status'] not in (S.ACCEPTED, S.SUBMITTED) or i['applied_to_employee_id']:
            raise ConflictError('Documents are uploaded after accepting the offer and before joining.')
        if PreboardingFile.objects.for_company(i['company_id']).filter(invite_id=i['id']).count() >= MAX_FILES:
            raise ConflictError(f'At most {MAX_FILES} documents.')
        f = save_file(company_id=i['company_id'], purpose='preboarding', filename=filename, file=parsed, uploaded_by=None,
                      attached_to=f"preboarding:{i['id']}")
        PreboardingFile.objects.create(invite_id=i['id'], kind=kind, file_id=f['id'])
        audit('upload', 'preboarding_invite', actor_id=None, row_id=str(i['id']), after={'kind': kind})
    return portal(token, ip)


def remove_file(token: str, ip: str | None, file_row_id: str) -> dict:
    from hajiri.files.store import delete_file
    with transaction.atomic():
        i = _by_token(token, ip, lock=True)
        if i['applied_to_employee_id']:
            raise ConflictError('You have already joined.')
        row = PreboardingFile.objects.for_company(i['company_id']).filter(pk=file_row_id, invite_id=i['id']).values('file_id').first()
        if not row:
            raise NotFoundError('document not found')
        PreboardingFile.objects.for_company(i['company_id']).filter(pk=file_row_id).delete()
        delete_file(i['company_id'], str(row['file_id']))
    return portal(token, ip)


# ---------------------------------------------------------------- at hire

def apply_to_employee(company_id: str, application_id: str, employee_id: str, actor_id: str | None) -> bool:
    """Copy the candidate's submitted details and documents onto the new employee (a hire hook). Fields HR already set
    on the hire are kept."""
    from hajiri.core.blind_index import pan_index
    from hajiri.db.models import EmployeeDocument
    i = (PreboardingInvite.objects.for_company(company_id).filter(application_id=application_id, status=S.SUBMITTED,
                                                                   applied_to_employee__isnull=True)
         .order_by('-submitted_at').values('id', 'details_enc').first())
    if not i:
        return False
    d = _reveal(i['id'], i['details_enc']) or {}
    c = field_cipher()
    emp = Employee.objects.for_company(company_id).filter(pk=employee_id).values('gender', 'dob').get()
    sets: dict = {}
    for key, col in (('maritalStatus', 'marital_status'), ('bloodGroup', 'blood_group'), ('nationality', 'nationality'),
                     ('personalEmail', 'personal_email'), ('personalPhone', 'personal_phone'),
                     ('permanentAddress', 'permanent_address'), ('temporaryAddress', 'temporary_address'),
                     ('citizenshipDistrict', 'citizenship_district'), ('citizenshipIssuedOn', 'citizenship_issued_on'),
                     ('ssfId', 'ssf_id')):
        if d.get(key):
            sets[col] = d[key]
    if d.get('gender') and not emp['gender']:
        sets['gender'] = d['gender']
    if d.get('dob') and not emp['dob']:
        sets['dob'] = d['dob']
    bank = d.get('bank') or {}
    if bank.get('accountNo'):
        sets.update(bank_code=bank.get('bankName'), bank_branch=bank.get('branch'), bank_account_last4=bank['accountNo'][-4:],
                    bank_account_enc=c.encrypt(bank['accountNo'], f'employee:{employee_id}:bank'))
    if d.get('pan') and not Employee.objects.for_company(company_id).filter(pan_bidx=pan_index(d['pan'])).exists():
        sets.update(pan_enc=c.encrypt(d['pan'], f'employee:{employee_id}:pan'), pan_bidx=pan_index(d['pan']))
    if d.get('citizenshipNo'):
        sets['citizenship_no_enc'] = c.encrypt(d['citizenshipNo'], f'employee:{employee_id}:citizenship')
    if sets:
        Employee.objects.for_company(company_id).filter(pk=employee_id).update(**sets, updated_at=Now())
    ec = d.get('emergencyContact') or {}
    if ec.get('name') and ec.get('phone'):
        EmployeeEmergencyContact.objects.create(employee_id=employee_id, name=ec['name'], relation=ec.get('relation') or 'Other',
                                                phone=ec['phone'])
    docs = list(PreboardingFile.objects.for_company(company_id).filter(invite_id=i['id']).values('kind', 'file_id'))
    made = 0
    if docs:
        from hajiri.db.models import DocumentCategory
        from hajiri.documents.letters import seed_document_defaults
        seed_document_defaults(company_id)
        cats = dict(DocumentCategory.objects.for_company(company_id).values_list('code', 'id'))
        for f in docs:
            cat = cats.get(DOC_CATEGORY[f['kind']]) or cats.get('other')
            if not cat:
                continue
            EmployeeDocument.objects.create(company_id=company_id, employee_id=employee_id, category_id=cat,
                                            title=FILE_LABEL[f['kind']], file_id=f['file_id'], status='pending',
                                            notes='Uploaded by the candidate before joining (pre-boarding)')
            made += 1
    PreboardingInvite.objects.for_company(company_id).filter(pk=i['id']).update(applied_to_employee_id=employee_id)
    audit('apply', 'preboarding_invite', actor_id=actor_id, row_id=str(i['id']),
          after={'employeeId': str(employee_id), 'fields': sorted(sets), 'documents': made})
    return True


def on_hired(event) -> None:
    apply_to_employee(event.company_id, event.application_id, event.employee_id, event.actor_id)


__all__ = ['create_invite', 'revoke', 'for_application', 'hr_file', 'portal', 'respond', 'save_details', 'upload',
           'remove_file', 'apply_to_employee', 'on_hired']
