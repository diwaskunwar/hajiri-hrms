"""
A generated cross-company matrix, next to the hand-written
cases of test_isolation.py: every GET endpoint of the API, asked by every kind of user working in Alpha, never shows
data of Gamma (a company outside the group) or of Beta (another company of the group, outside the group views).

- Lists: each GET route without a path parameter (about 200), for HR, a manager, an employee, the payroll and
  attendance admins, an executive and the group admin working in Alpha. The response must not contain the distinctive
  names and codes given to Gamma's and Beta's people and department.
- Employee pages: each GET route with one parameter under /employees, /people and the employee pages of other modules,
  asked with Gamma's employee id: 400, 403 or 404, or at least nothing of Gamma.

New routes join the matrix by themselves. The matrix reads response bodies only: it finds a leak of these records, not
every possible one, which is why the scoping lint (tests/core/test_tenancy_guardrails.py) and the review checklist
stay.
"""
from __future__ import annotations

import re

import pytest
from django.urls import get_resolver
from django.urls.resolvers import URLPattern, URLResolver

from tests.support.sql import one
from tests.web.factories import make_employee, make_user

GAMMA_MARKS = (b'Zq Gammaleak', b'LEAKG1', b'Gammaleak Unit')
BETA_MARKS = (b'Zq Betaleak', b'LEAKB1', b'Betaleak Unit')
# The group views read across the companies of the group on purpose (Beta's figures for a group role in Alpha).
GROUP_VIEWS = ('api/v1/group/',)
SKIP = re.compile(r'logout|/stream|/events$')
EMPLOYEE_ROUTE = re.compile(r'^api/v1/(employees|people|lifecycle/employees|relations/employees|documents/employee|'
                            r'payroll/certificates)/<[^>]+>(/[a-z-]+)?$')


def _routes():
    def walk(patterns, prefix=''):
        for p in patterns:
            if isinstance(p, URLResolver):
                yield from walk(p.url_patterns, prefix + str(p.pattern))
            elif isinstance(p, URLPattern):
                yield prefix + str(p.pattern), p.callback
    for route, cb in walk(get_resolver().url_patterns):
        view = getattr(cb, 'view_class', None) or getattr(cb, 'cls', None)
        if route.startswith('api/v1/') and view is not None and hasattr(view, 'get') and not SKIP.search(route):
            yield route


def _body(r) -> bytes:
    return b''.join(r.streaming_content) if getattr(r, 'streaming', False) else r.content


@pytest.fixture
def marked(world):
    """Distinctive people and departments in Gamma and Beta, and a person of each role working in Alpha."""
    for company, code, name, unit in ((world.gamma, 'LEAKG1', 'Zq Gammaleak', 'Gammaleak Unit'),
                                      (world.beta, 'LEAKB1', 'Zq Betaleak', 'Betaleak Unit')):
        unit_id = one("INSERT INTO org_unit (company_id, kind, code, name_en) VALUES (%s, 'department', %s, %s) RETURNING id",
                      [company.id, code, unit])['id']
        world.__dict__[f'{code}_emp'] = make_employee(company, code=code, name=name, org_unit=str(unit_id))
    boss = make_employee(world.alpha, name='Alpha Boss')
    people = {
        'hr': world.solo, 'group admin': world.admin_a,
        'manager': make_user(world.alpha, roles=['manager', 'employee'], employee=boss),
        'employee': make_user(world.alpha, roles=['employee'], employee=make_employee(world.alpha, name='Alpha Worker', manager=boss)),
        'payroll admin': make_user(world.alpha, roles=['payroll_admin']),
        'attendance admin': make_user(world.alpha, roles=['attendance_admin']),
        'executive': make_user(world.alpha, roles=['executive']),
    }
    return world, people


ROLES = ('hr', 'group admin', 'manager', 'employee', 'payroll admin', 'attendance admin', 'executive')


def test_the_matrix_covers_the_api():
    routes = list(_routes())
    lists = [r for r in routes if '<' not in r]
    assert len(lists) > 150 and len([r for r in routes if EMPLOYEE_ROUTE.match(r)]) >= 10


def test_the_marks_are_found_where_they_belong(marked):
    """Control: Gamma's own admin finds the marks, so their absence elsewhere means something."""
    world, _ = marked
    c = world.signed_in(world.admin_c)
    for route in ('/api/v1/employees', '/api/v1/people/directory'):
        assert all(m in _body(c.get(route)) for m in GAMMA_MARKS[:2]), route
    assert c.get(f'/api/v1/employees/{world.LEAKG1_emp.id}').status_code == 200


@pytest.mark.parametrize('role', ROLES)
def test_no_list_shows_another_companys_data(marked, role):
    world, people = marked
    c = world.signed_in(people[role])
    leaks = []
    for route in (r for r in _routes() if '<' not in r):
        r = c.get('/' + route)
        body = _body(r)
        marks = GAMMA_MARKS + (() if route.startswith(GROUP_VIEWS) else BETA_MARKS)
        found = [m.decode() for m in marks if m in body]
        if found:
            leaks.append(f'{route} ({r.status_code}): {", ".join(found)}')
    assert c.get('/api/v1/auth/me').status_code == 200, 'the matrix signed itself out; skip the route that did it'
    assert leaks == [], f'{role} working in Alpha sees other companies in:\n' + '\n'.join(leaks)


@pytest.mark.parametrize('role', ROLES)
def test_employee_pages_answer_not_found_for_another_companys_employee(marked, role):
    world, people = marked
    c = world.signed_in(people[role])
    gamma = str(world.LEAKG1_emp.id)
    leaks = []
    for route in (r for r in _routes() if EMPLOYEE_ROUTE.match(r)):
        url = '/' + re.sub(r'<[^>]+>', gamma, route)
        r = c.get(url)
        if r.status_code not in (400, 403, 404) and any(m in _body(r) for m in GAMMA_MARKS):
            leaks.append(f'{route} ({r.status_code})')
    assert leaks == [], f'{role} working in Alpha reads a Gamma employee through:\n' + '\n'.join(leaks)
