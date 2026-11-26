"""
Every column that holds a field ciphertext, with the row values its AAD is made of. The re-encryption
command (manage.py reencrypt_data) and the key-status report walk this list; a new encrypted column must be added here,
or a key rotation would leave it behind.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class EncryptedColumn:
    table: str
    column: str
    pk: str
    fields: tuple[str, ...]            # the row's columns the AAD is built from
    aad: Callable[[dict], str]
    kind: str = 'field'                # 'field': Keyring ciphertext; 'template': a biometric template (hajiri.core.sealing)

    @property
    def label(self) -> str:
        return f'{self.table}.{self.column}'


def _employee(field: str) -> Callable[[dict], str]:
    """field: a key of hajiri.people.profile.SECRET_COLS (the AAD is employee:<id>:pan, :bank, :citizenship, ...)."""
    def aad(r: dict) -> str:
        from hajiri.people.profile import secret_aad
        return secret_aad(str(r['id']), field)
    return aad


def _totp(r: dict) -> str:
    from hajiri.core.auth import _secret_aad
    return _secret_aad(str(r['id']))


def _stored_file(r: dict) -> str:
    from hajiri.files.store import _aad
    return _aad(str(r['company_id']), str(r['id']))


def _punch_photo(r: dict) -> str:
    from hajiri.punch.services import photo_aad
    return photo_aad(str(r['employee_id']), str(r['punch_id']))


def _profile_change(r: dict) -> str:
    from hajiri.people.change_requests import _aad
    return _aad(str(r['company_id']), str(r['employee_id']))


def _exit_interview(r: dict) -> str:
    from hajiri.lifecycle.api import _interview_aad
    return _interview_aad(str(r['exit_id']))


def _case(field: str) -> Callable[[dict], str]:
    def aad(r: dict) -> str:
        from hajiri.relations.services import case_aad
        return case_aad(str(r['company_id']), str(r['id']), field)
    return aad


def _grievance(field: str) -> Callable[[dict], str]:
    def aad(r: dict) -> str:
        from hajiri.relations.services import grievance_aad
        return grievance_aad(str(r['company_id']), str(r['id']), field)
    return aad


def _grievance_note(r: dict) -> str:
    from hajiri.relations.services import grievance_note_aad
    return grievance_note_aad(str(r['grievance_id']), str(r['id']))


def _contractor_bank(r: dict) -> str:
    from hajiri.contractors.directory import bank_aad
    return bank_aad(str(r['id']))


def _template(r: dict) -> str:
    from hajiri.gateway.punch import template_aad
    return template_aad(str(r['employee_id']), r['modality'])


COLUMNS: tuple[EncryptedColumn, ...] = (
    EncryptedColumn('employee', 'pan_enc', 'id', ('id',), _employee('pan')),
    EncryptedColumn('employee', 'bank_account_enc', 'id', ('id',), _employee('bankAccount')),
    EncryptedColumn('employee', 'citizenship_no_enc', 'id', ('id',), _employee('citizenshipNo')),
    EncryptedColumn('employee', 'passport_no_enc', 'id', ('id',), _employee('passportNo')),
    EncryptedColumn('employee', 'licence_no_enc', 'id', ('id',), _employee('licenceNo')),
    EncryptedColumn('contractor', 'bank_account_enc', 'id', ('id',), _contractor_bank),
    EncryptedColumn('app_user', 'totp_secret_enc', 'id', ('id',), _totp),
    EncryptedColumn('app_user', 'totp_pending_enc', 'id', ('id',), _totp),
    EncryptedColumn('stored_file', 'data_enc', 'id', ('id', 'company_id'), _stored_file),
    EncryptedColumn('punch_photo', 'image_enc', 'id', ('id', 'employee_id', 'punch_id'), _punch_photo),
    EncryptedColumn('profile_change_request', 'payload_enc', 'id', ('id', 'company_id', 'employee_id'), _profile_change),
    EncryptedColumn('exit_interview', 'answers_enc', 'exit_id', ('exit_id',), _exit_interview),
    EncryptedColumn('disciplinary_case', 'incident_enc', 'id', ('id', 'company_id'), _case('incident')),
    EncryptedColumn('disciplinary_case', 'show_cause_enc', 'id', ('id', 'company_id'), _case('show_cause')),
    EncryptedColumn('disciplinary_case', 'response_enc', 'id', ('id', 'company_id'), _case('response')),
    EncryptedColumn('disciplinary_case', 'decision_note_enc', 'id', ('id', 'company_id'), _case('decision')),
    EncryptedColumn('grievance', 'subject_enc', 'id', ('id', 'company_id'), _grievance('subject')),
    EncryptedColumn('grievance', 'description_enc', 'id', ('id', 'company_id'), _grievance('description')),
    EncryptedColumn('grievance', 'concerns_enc', 'id', ('id', 'company_id'), _grievance('concerns')),
    EncryptedColumn('grievance', 'findings_enc', 'id', ('id', 'company_id'), _grievance('findings')),
    EncryptedColumn('grievance', 'appeal_reason_enc', 'id', ('id', 'company_id'), _grievance('appeal_reason')),
    EncryptedColumn('grievance', 'appeal_note_enc', 'id', ('id', 'company_id'), _grievance('appeal_note')),
    EncryptedColumn('grievance_note', 'body_enc', 'id', ('id', 'grievance_id'), _grievance_note),
    EncryptedColumn('biometric_template', 'ciphertext', 'id', ('id', 'employee_id', 'modality'), _template,
                    kind='template'),
)


def find(names: list[str] | None) -> list[EncryptedColumn]:
    """The columns named `table` or `table.column` (all of them when names is empty)."""
    if not names:
        return list(COLUMNS)
    out = [c for c in COLUMNS if c.table in names or c.label in names]
    unknown = [n for n in names if not any(n in (c.table, c.label) for c in COLUMNS)]
    if unknown:
        raise ValueError(f'unknown encrypted column(s): {", ".join(unknown)}')
    return out
