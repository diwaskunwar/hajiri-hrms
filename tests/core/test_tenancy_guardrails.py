"""
Tenancy guardrails.

Company isolation is a convention: every query on company data calls `for_company(active company)`. There is no
row-level security yet, so these tests keep the convention from eroding:

1. Scope paths: each company-scoped model reaches the company of the record itself, never the home company of a
   person who acted on it, and account tables are not company data.
2. Unscoped reads: `Model.objects.<query>` on a company-scoped model without for_company()/for_companies() is counted
   per file. Many such reads are safe (scoped through a parent row checked just before, or a system job over every
   company). The counts of the code as it stood when this test was added (November 2026; recorded, not each read
   reviewed) are the allow-list in tenancy_unscoped_reads.json, and a file may not gain one. After making a read
   safe, or adding one that is (say why in the code), regenerate the list:

       UPDATE_TENANCY_BASELINE=1 pytest tests/core/test_tenancy_guardrails.py

The scan reads `Name.objects.method(...)` with the model's own class name; aliases and saved managers escape it.
"""
import ast
import json
import os
from collections import Counter
from pathlib import Path

from django.apps import apps

from hajiri.db import models as m
from tests.multicompany.conftest import world  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[2] / 'hajiri'
BASELINE = Path(__file__).with_name('tenancy_unscoped_reads.json')
READS = {'filter', 'exclude', 'get', 'all', 'values', 'values_list', 'first', 'last', 'count', 'exists', 'aggregate',
         'annotate', 'order_by', 'in_bulk', 'iterator', 'distinct', 'select_related', 'prefetch_related', 'only', 'defer',
         'select_for_update', 'get_or_create', 'update_or_create', 'update', 'delete', 'latest', 'earliest', 'raw'}


def company_models() -> dict[str, type]:
    return {model.__name__: model for model in apps.get_models() if getattr(model, 'company_scope', None)}


def unscoped_reads() -> dict[str, list[int]]:
    names = company_models()
    found: dict[str, list[int]] = {}
    for path in sorted(ROOT.rglob('*.py')):
        if 'migrations' in path.parts:
            continue
        for n in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            if (isinstance(n, ast.Attribute) and n.attr in READS and isinstance(n.value, ast.Attribute)
                    and n.value.attr == 'objects' and isinstance(n.value.value, ast.Name) and n.value.value.id in names):
                found.setdefault(str(path.relative_to(ROOT)), []).append(n.lineno)
    return found


def test_scope_paths_reach_the_records_own_company():
    assert m.ApprovalAction.company_scope == 'instance__company'
    assert m.GrievanceNote.company_scope == 'grievance__company'
    assert m.LifecycleTaskComment.company_scope == 'task__company'
    for account_table in (m.LoginChallenge, m.UserRecoveryCode, m.RuleVersion):
        assert not hasattr(account_table, 'company_scope'), account_table.__name__
    # No scope path passes through a person (an account or an author) instead of the record's parent.
    personal = {name: model.company_scope for name, model in company_models().items()
                if model.company_scope.split('__')[0] in {'actor', 'author', 'user', 'approved_by', 'created_by'}}
    assert personal == {}


def test_unmapped_punches_belong_to_their_devices_company(world):
    from datetime import datetime, timezone
    dev = m.Device.objects.create(company=world.beta, serial_no='MX-1', vendor='zkteco', protocol='adms', name='Gate')
    when = datetime(2026, 11, 2, 3, 0, tzinfo=timezone.utc)
    common = dict(device_sn='MX-1', vendor='zkteco', punched_at=when, device_local_time='2026-11-02 08:45:00',
                  local_date=when.date(), direction='in', verify_mode='fp', source='push')
    m.PunchEvent.objects.create(device=dev, device_user_pin='77', idempotency_key='k-unmapped', **common)
    m.PunchEvent.objects.create(device=dev, device_user_pin='1', employee_id=world.admin_b.employee_id,
                                idempotency_key='k-mapped', **common)
    assert m.PunchEvent.objects.for_company(world.beta.id).count() == 2
    assert m.PunchEvent.objects.for_company(world.alpha.id).count() == 0
    assert m.PunchEvent.objects.for_companies([world.alpha.id, world.beta.id]).count() == 2


def test_no_file_gains_an_unscoped_read_of_company_data():
    now = unscoped_reads()
    counts = {path: len(lines) for path, lines in now.items()}
    if os.environ.get('UPDATE_TENANCY_BASELINE'):
        BASELINE.write_text(json.dumps(dict(sorted(counts.items())), indent=1) + '\n')
    allowed = json.loads(BASELINE.read_text())
    grown = {path: f'{n} (allowed {allowed.get(path, 0)}), lines {now[path]}' for path, n in counts.items()
             if n > allowed.get(path, 0)}
    assert grown == {}, ('company data read without for_company(): scope these reads, or review them and update '
                         'tenancy_unscoped_reads.json (see the module docstring)')
    assert sum(Counter(allowed).values()) >= sum(counts.values())
