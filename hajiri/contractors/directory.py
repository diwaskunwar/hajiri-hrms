"""The contractor's bank account: encrypted with the field cipher (AAD contractor:<id>:bank, listed in
hajiri/core/encrypted_columns.py so a key rotation re-encrypts it), with its last four digits in clear for lists."""
from __future__ import annotations

from hajiri.core.crypto import field_cipher
from hajiri.db.models import Contractor


def bank_aad(contractor_id: str) -> str:
    return f'contractor:{contractor_id}:bank'


def set_bank_account(company_id: str, contractor_id: str, account: str | None) -> None:
    """Store (or clear, with None) the account number. Call inside the caller's transaction."""
    if account:
        Contractor.objects.for_company(company_id).filter(pk=contractor_id).update(
            bank_account_enc=field_cipher().encrypt(account, bank_aad(str(contractor_id))), bank_account_last4=account[-4:])
    else:
        Contractor.objects.for_company(company_id).filter(pk=contractor_id).update(bank_account_enc=None, bank_account_last4=None)


def bank_accounts(company_id: str, ids) -> dict[str, str | None]:
    """{contractor id: account number} for the bank list (decrypted; the caller audits the export)."""
    c = field_cipher()
    out: dict[str, str | None] = {}
    for cid, blob in Contractor.objects.for_company(company_id).filter(pk__in=list(ids)).values_list('id', 'bank_account_enc'):
        out[str(cid)] = c.decrypt(bytes(blob), bank_aad(str(cid))) if blob else None
    return out


def worker_bank_accounts(company_id: str, employee_ids) -> dict[str, dict]:
    """{employee id: {'bank', 'branch', 'account'}} of the company's own contract workers, for a wage sheet's bank list
    (decrypted; the caller audits the export)."""
    from hajiri.db.models import Employee
    c = field_cipher()
    out: dict[str, dict] = {}
    for eid, bank, branch, blob in (Employee.objects.for_company(company_id).filter(pk__in=list(employee_ids))
                                    .values_list('id', 'bank_code', 'bank_branch', 'bank_account_enc')):
        out[str(eid)] = {'bank': bank, 'branch': branch,
                         'account': c.decrypt(bytes(blob), f'employee:{eid}:bank') if blob else None}
    return out
