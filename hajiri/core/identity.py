"""
Finding an account from what a person types to identify themselves: their e-mail address or their employee code.
The one place that does this, for sign-in by employee code and for account
recovery.

An employee code is unique only within a company, so a code that names people in several companies (a group install)
finds nobody unless the company code is given too. Codes and company codes are matched without regard to case and
surrounding spaces. An employee's account is the one whose home employee record it is (app_user.employee_id) or,
failing that, the one with an active membership for it in that company (company_membership.employee_id).

Callers must answer the same way whether an account was found or not (no account enumeration): this module only
returns the account or None, and says nothing about why.

Public interface:
- is_email(identifier) -> bool
- normalise(identifier) -> str
- find_account(identifier, company_code=None) -> AppUser | None   (with company__group and employee loaded)
- account_for_employee(employee_id) -> AppUser | None
"""
from __future__ import annotations

from django.db.models import Value
from django.db.models.functions import Lower


def _models():
    from hajiri.db import models
    return models


def is_email(identifier: str) -> bool:
    return '@' in (identifier or '')


def normalise(identifier: str) -> str:
    return (identifier or '').strip().lower()


def _accounts():
    return _models().AppUser.objects.select_related('company__group', 'employee')


def account_for_employee(employee_id) -> object | None:
    """The account an employee record belongs to: as its home record, else through a membership."""
    m = _models()
    u = _accounts().filter(employee_id=employee_id).first()
    if u:
        return u
    user_id = (m.CompanyMembership.objects.filter(employee_id=employee_id, status=m.CompanyMembership.Status.ACTIVE)
               .values_list('user_id', flat=True).first())
    return _accounts().filter(pk=user_id).first() if user_id else None


def find_account(identifier: str, company_code: str | None = None):
    """The account an e-mail address or employee code names, or None (unknown, or a code that names several)."""
    m = _models()
    ident = normalise(identifier)
    if not ident:
        return None
    if is_email(ident):
        return _accounts().filter(email=Lower(Value(ident))).first()
    people = m.Employee.objects.filter(emp_code__iexact=ident)
    if company_code and company_code.strip():
        people = people.filter(company__code__iexact=company_code.strip())
    found = {}
    for eid in people.values_list('id', flat=True)[:10]:
        u = account_for_employee(eid)
        if u is not None:
            found[u.pk] = u
    return next(iter(found.values())) if len(found) == 1 else None
