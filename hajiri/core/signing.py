"""
Signatures on payroll and workflow approvals.

An approval is signed with an Ed25519 key derived from the data key (HKDF purpose 'approval-signing'). The key is never
in the database, so someone who can write to the database cannot make a signature that verifies. Anyone with the
public key (`manage.py verify_signatures --public-key`) can check one without the data key. A signature names the data
key version it used:

    ed25519:k<version>:<base64 of the 64-byte signature>

Approvals recorded before the security hardening carry the old unkeyed hashes ('sha256:<hex>' on a pay run, 64 hex
digits on a
workflow decision). They verify as 'legacy' when the hash matches and they were recorded before the audit cut-over.
After it, an unkeyed hash counts as invalid.

For pay runs, payroll_approval() checks a run's approval against the run as it is now (signature, approver, totals),
and require_payroll_approval() refuses with 409 unless it holds. Locking a run (which settles its payouts) calls it;
so must any later "mark disbursed" or bank export:

    from hajiri.core.signing import require_payroll_approval
    require_payroll_approval(company_id, run_id)      # raises ConflictError, and alerts the administrators, if not
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from datetime import datetime

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from hajiri.core.crypto import KeyVersionError, Keyring, field_cipher
from hajiri.core.errors import ConflictError

DOMAIN = b'hajiri-approval/1'
SIGNATURE_RE = re.compile(r'^ed25519:k([0-9]{1,3}):([A-Za-z0-9+/]{86}==)$')

#: The unkeyed hashes approvals carried before the security hardening, by kind.
LEGACY = {
    'payroll_run': lambda payload: 'sha256:' + hashlib.sha256(payload.encode('utf-8')).hexdigest(),
    'workflow_action': lambda payload: hashlib.sha256(payload.encode('utf-8')).hexdigest(),
}
#: Statuses a caller may act on. 'legacy' is an approval recorded before the cut-over with the hash it had then.
TRUSTED = ('valid', 'legacy')


def _private(ring: Keyring, version: int) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(ring.subkey('approval-signing', version))


def _message(kind: str, payload: str) -> bytes:
    return DOMAIN + b'\x00' + kind.encode('ascii') + b'\x00' + payload.encode('utf-8')


def public_key(version: int | None = None) -> str:
    """Base64 of the raw 32-byte Ed25519 public key that checks approvals signed with data key `version`."""
    ring = field_cipher()
    raw = _private(ring, ring.active if version is None else version).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode('ascii')


def sign_approval(kind: str, payload: str) -> str:
    ring = field_cipher()
    sig = _private(ring, ring.active).sign(_message(kind, payload))
    return f'ed25519:k{ring.active}:' + base64.b64encode(sig).decode('ascii')


def approval_status(kind: str, payload: str, signature: str | None, *, before_cutover: bool = False) -> str:
    """'valid', 'legacy' (an unkeyed hash that matches, recorded before the cut-over), 'invalid', 'unsigned', or
    'unverifiable' (signed with a data key version that is no longer configured)."""
    if not signature:
        return 'unsigned'
    m = SIGNATURE_RE.match(signature)
    if m:
        try:
            key = _private(field_cipher(), int(m.group(1))).public_key()
        except KeyVersionError:
            return 'unverifiable'
        try:
            key.verify(base64.b64decode(m.group(2)), _message(kind, payload))
        except InvalidSignature:
            return 'invalid'
        return 'valid'
    legacy = LEGACY.get(kind)
    if before_cutover and legacy and hmac.compare_digest(signature, legacy(payload)):
        return 'legacy'
    return 'invalid'


def cutover() -> tuple[int | None, datetime | None]:
    """The audit row id and time of the cut-over (None, None until the audit_integrity migration has recorded it)."""
    from hajiri.db.models import AuditChainCheckpoint
    row = AuditChainCheckpoint.objects.filter(kind='cutover').order_by('-id').values('audit_id', 'created_at').first()
    return (row['audit_id'], row['created_at']) if row else (None, None)


# ---------------------------------------------------------------- workflow decisions

def workflow_payload(instance_id, step: int, actor_id, decision: str, acted_at_iso: str) -> str:
    """What a workflow decision's signature covers: the TS engine's 'instance|step|actor|decision|actedAt'."""
    return f'{instance_id}|{step}|{actor_id}|{decision}|{acted_at_iso}'


def workflow_action_status(instance_id, step: int, actor_id, decision: str, acted_at: datetime, signature: str | None,
                           *, cutover_at: datetime | None = None) -> str:
    from hajiri.workflow.service import _iso_ms
    payload = workflow_payload(instance_id, step, actor_id, decision, _iso_ms(acted_at))
    return approval_status('workflow_action', payload, signature,
                           before_cutover=cutover_at is None or acted_at <= cutover_at)


# ---------------------------------------------------------------- pay runs

def payroll_approval(company_id: str, run_id: str) -> dict:
    """Whether the run's approval holds: {'status': 'valid' | 'legacy' | 'invalid' | 'unsigned' | 'unverifiable',
    'reason': text or None}. The signed payload is the one recorded in the audit log at approval (itself protected
    by the audit MAC chain); it must name this run and its approver, and its totals must be the run's totals now."""
    from hajiri.core.audit_chain import canonical
    from hajiri.db.models import AuditLog, PayrollRun

    run = (PayrollRun.objects.for_company(company_id).filter(pk=run_id)
           .values('id', 'status', 'totals', 'approval_signature', 'checker_id').first())
    if not run:
        return {'status': 'invalid', 'reason': 'no such pay run'}
    if not run['approval_signature']:
        return {'status': 'unsigned', 'reason': 'the run has no approval signature'}
    rec = (AuditLog.objects.filter(table_name='payroll_run', row_id=str(run['id']), action='approve')
           .order_by('-id').values('id', 'after').first())
    after = rec['after'] if rec and isinstance(rec['after'], dict) else {}
    payload, signature = after.get('payload'), after.get('signature')
    if not isinstance(payload, str) or not signature:
        return _legacy_approval(run) or {'status': 'invalid', 'reason': 'no approval of this run is recorded in the audit log'}
    if not hmac.compare_digest(str(signature), str(run['approval_signature'])):
        return {'status': 'invalid', 'reason': 'the signature on the run is not the one recorded when it was approved'}
    cut_id, _ = cutover()
    status = approval_status('payroll_run', payload, signature, before_cutover=cut_id is None or rec['id'] <= cut_id)
    if status not in TRUSTED:
        reason = {'unverifiable': 'it was signed with a data key version that is no longer configured'}.get(
            status, 'the signature does not match what was approved')
        return {'status': status, 'reason': reason}
    try:
        body = json.loads(payload)
    except ValueError:
        return {'status': 'invalid', 'reason': 'the recorded approval cannot be read'}
    if str(body.get('runId')) != str(run['id']) or str(body.get('approverId')) != str(run['checker_id']):
        return {'status': 'invalid', 'reason': 'the approval was for another run or by another approver'}
    if canonical(body.get('totals')) != canonical(run['totals']):
        return {'status': 'invalid', 'reason': "the run's totals changed after it was approved"}
    return {'status': status, 'reason': None}


def _legacy_approval(run: dict) -> dict | None:
    """A run approved, and not locked, before approvals were signed (the punch_signatures migration's snapshot):
    legacy while its signature and totals are what they were then; None for any other run."""
    from hajiri.core.audit_chain import canonical
    from hajiri.db.models import AuditChainCheckpoint

    snap = (AuditChainCheckpoint.objects.filter(kind='legacy_approvals').order_by('-id')
            .values_list('detail', flat=True).first()) or {}
    was = (snap.get('runs') or {}).get(str(run['id']))
    if not isinstance(was, dict):
        return None
    if was.get('signature') != run['approval_signature'] or canonical(was.get('totals')) != canonical(run['totals']):
        return {'status': 'invalid', 'reason': "the run's approval or totals changed after the upgrade"}
    return {'status': 'legacy', 'reason': None}


def require_payroll_approval(company_id: str, run_id: str) -> dict:
    """Refuse (409) to pay out a run whose approval does not hold, and alert the administrators. The documented check
    for every step that moves a run's money: locking (lock_run), and "mark disbursed" or a bank export. Call
    it before the step opens its transaction: a refusal inside one would roll the security alert back with it."""
    got = payroll_approval(company_id, run_id)
    if got['status'] not in TRUSTED:
        from hajiri.core.audit_chain import raise_alert
        raise_alert('approval_signature', {'object': 'payroll_run', 'id': str(run_id), 'companyId': str(company_id),
                                           **got})
        raise ConflictError(f"this pay run's approval does not verify: {got['reason']}. Nothing was paid out. Check "
                            'its figures, then review and approve it again; the administrators have been alerted.')
    return got


# ---------------------------------------------------------------- the nightly check

def verify_recent(since: datetime) -> dict:
    """Check the workflow decisions, pay-run approvals and gateway punches recorded since `since`; raise one security
    alert listing what does not verify. Counts by status: {'workflow': {...}, 'payroll': {...}, 'punches': {...}}."""
    from collections import Counter

    from hajiri.core.audit_chain import raise_alert
    from hajiri.db.models import ApprovalAction, PayrollRun, PunchEvent
    from hajiri.devices.signatures import FIELDS, punch_signature_statuses

    bad: list[dict] = []
    _, cut_at = cutover()
    workflow: Counter = Counter()
    # Install-wide on purpose: the nightly verifier checks every company's signed rows (system job, no user input).
    for a in (ApprovalAction.objects.filter(acted_at__gte=since).order_by('id')
              .values('id', 'instance_id', 'step', 'actor_id', 'decision', 'acted_at', 'signature').iterator()):
        st = workflow_action_status(a['instance_id'], a['step'], a['actor_id'], a['decision'], a['acted_at'],
                                    a['signature'], cutover_at=cut_at)
        workflow[st] += 1
        if st not in TRUSTED:
            bad.append({'object': 'approval_action', 'id': str(a['id']), 'status': st})
    payroll: Counter = Counter()
    for r in (PayrollRun.objects.filter(approved_at__gte=since, approval_signature__isnull=False)
              .values('id', 'company_id')):
        got = payroll_approval(str(r['company_id']), str(r['id']))
        payroll[got['status']] += 1
        if got['status'] not in TRUSTED:
            bad.append({'object': 'payroll_run', 'id': str(r['id']), **got})
    punches: Counter = Counter()
    batch: list[dict] = []
    rows = PunchEvent.objects.filter(ingested_at__gte=since).exclude(gateway_signature=None).values(*FIELDS)
    for p in rows.iterator(chunk_size=2000):
        batch.append(p)
        if len(batch) == 2000:
            _count_punches(batch, punches, bad, punch_signature_statuses)
            batch = []
    _count_punches(batch, punches, bad, punch_signature_statuses)
    if bad:
        raise_alert('signatures', {'since': since.isoformat(), 'count': len(bad), 'first': bad[:20]})
    return {'workflow': dict(workflow), 'payroll': dict(payroll), 'punches': dict(punches), 'problems': len(bad)}


def _count_punches(batch: list[dict], counts, bad: list[dict], check) -> None:
    if not batch:
        return
    for pid, st in check(batch).items():
        counts[st] += 1
        if st in ('invalid', 'unknown_key', 'untrusted'):
            bad.append({'object': 'punch_event', 'id': pid, 'status': st})
