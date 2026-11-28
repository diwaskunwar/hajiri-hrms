"""The chart of accounts and posting map a company starts with: the usual payroll ledgers of a Nepali company. HR renames
them to match the ledger names in their accounting software (a Tally import matches ledgers by name)."""
from __future__ import annotations

from django.db import transaction

from hajiri.db.models import GlAccount, GlMapping

ACCOUNTS = [
    ('1100', 'Bank account', 'asset'),
    ('1200', 'Staff loans and advances', 'asset'),
    ('1300', 'VAT receivable', 'asset'),
    ('2100', 'Salary payable', 'liability'),
    ('2110', 'TDS payable', 'liability'),
    ('2120', 'SSF payable', 'liability'),
    ('2130', 'Provident fund payable', 'liability'),
    ('2140', 'CIT payable', 'liability'),
    ('2150', 'Gratuity payable', 'liability'),
    ('2160', 'Insurance premium payable', 'liability'),
    ('2190', 'Other payroll deductions payable', 'liability'),
    ('2200', 'Contractor payable', 'liability'),
    ('5100', 'Salaries and wages', 'expense'),
    ('5110', 'Overtime', 'expense'),
    ('5120', 'Allowances', 'expense'),
    ('5130', 'Bonus and festival allowance', 'expense'),
    ('5190', 'Payroll rounding', 'expense'),
    ('5200', 'Employer SSF contribution', 'expense'),
    ('5210', 'Employer provident fund contribution', 'expense'),
    ('5220', 'Gratuity expense', 'expense'),
    ('5230', 'Other employer contributions', 'expense'),
    ('5300', 'Contract labour', 'expense'),
]

# key, role, account code. Keys are salary component codes, wildcards per line type, or fixed keys.
MAPPINGS = [
    ('BASIC', 'expense', '5100'), ('DA', 'expense', '5120'), ('HRA', 'expense', '5120'), ('ALLOWANCE', 'expense', '5120'),
    ('OT', 'expense', '5110'), ('FESTIVAL', 'expense', '5130'), ('BONUS', 'expense', '5130'),
    ('ARREARS', 'expense', '5100'), ('LEAVE_ENCASH', 'expense', '5100'), ('NOTICE_PAY', 'expense', '5100'),
    ('ROUNDING', 'expense', '5190'), ('ROUNDING', 'liability', '5190'),
    ('SSF_EE', 'liability', '2120'), ('PF_EE', 'liability', '2130'), ('CIT', 'liability', '2140'), ('TDS', 'liability', '2110'),
    ('INSURANCE_LIFE', 'liability', '2160'), ('INSURANCE_HEALTH', 'liability', '2160'),
    ('ABSENCE', 'liability', '5100'), ('NOTICE_DEDUCTION', 'liability', '5100'),
    ('ADVANCE', 'liability', '1200'), ('LOAN', 'liability', '1200'),
    ('SSF_ER', 'expense', '5200'), ('SSF_ER', 'liability', '2120'),
    ('PF_ER', 'expense', '5210'), ('PF_ER', 'liability', '2130'),
    ('GRATUITY', 'expense', '5220'), ('GRATUITY', 'liability', '2150'),
    ('*earning', 'expense', '5120'), ('*deduction', 'liability', '2190'),
    ('*employer_contribution', 'expense', '5230'), ('*employer_contribution', 'liability', '2190'),
    ('NET_PAY', 'liability', '2100'), ('BANK', 'asset', '1100'),
    ('CONTRACTOR_EXPENSE', 'expense', '5300'), ('CONTRACTOR_PAYABLE', 'liability', '2200'),
    ('VAT_INPUT', 'asset', '1300'), ('CONTRACTOR_TDS', 'liability', '2110'),
]

FIXED_KEYS = {
    'NET_PAY': 'Net salary owed to employees until paid',
    'BANK': 'The bank account salaries and contractors are paid from',
    'CONTRACTOR_EXPENSE': 'Cost of contractor bills (gross and service charge)',
    'CONTRACTOR_PAYABLE': 'What is owed to contractors until paid',
    'VAT_INPUT': 'VAT on contractor bills, claimable',
    'CONTRACTOR_TDS': 'TDS withheld from contractors',
    '*earning': 'Any earning without its own mapping',
    '*deduction': 'Any deduction without its own mapping',
    '*employer_contribution': 'Any employer contribution without its own mapping',
}


@transaction.atomic
def ensure_defaults(company_id: str) -> bool:
    """Seed the chart and the map once (a company that has any account keeps what it has). True when seeded."""
    if GlAccount.objects.for_company(company_id).exists():
        return False
    by_code = {}
    for code, name, type_ in ACCOUNTS:
        by_code[code] = GlAccount.objects.create(company_id=company_id, code=code, name=name, type=type_)
    GlMapping.objects.bulk_create([GlMapping(company_id=company_id, key=k, role=r, account=by_code[c]) for k, r, c in MAPPINGS])
    return True
