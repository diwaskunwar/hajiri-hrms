"""Position management over the API: positions made from current staff with reporting lines, vacancies, one person per
position, the headcount plan against positions and pay, hiring requests tied to a vacant position (and the company rule
that requires one), and the hired person taking the position."""
from datetime import date

import pytest
from django.db.backends.postgresql.psycopg_any import DateRange

from hajiri.core.clock import npt_today
from hajiri.db.models import Employee, EmployeeAssignment, HiringJob, HiringRequisition, OrgUnit, Position, SalaryAssignment, SalaryStructureVersion
from tests.core.fixtures import bearer

pytestmark = pytest.mark.django_db


def _api(client, method, path, who, body=None):
    fn = getattr(client, method)
    if body is not None:
        return fn(f'/api/v1{path}', body, content_type='application/json', **bearer(who.token))
    return fn(f'/api/v1{path}', **bearer(who.token))


@pytest.fixture
def pw(demo, login_as):
    c = demo['company_id']
    ops = OrgUnit.objects.create(company_id=c, kind='department', code='OPS', name_en='Operations')
    today = npt_today()
    EmployeeAssignment.objects.filter(employee_id__in=[demo['sita'], demo['ram']], valid__contains=today).update(org_unit_id=ops.id)
    EmployeeAssignment.objects.filter(employee_id=demo['sita'], valid__contains=today).update(manager_id=demo['ram'])
    sv = SalaryStructureVersion.objects.filter(structure__company_id=c, structure__code='STD').first()
    SalaryAssignment.objects.create(employee_id=demo['sita'], structure_version=sv, valid=DateRange(date(2026, 1, 1), None),
                                    base_amounts={'BASIC': '40000', 'ALLOW': '5000'})
    return {'c': c, 'd': demo, 'ops': ops, 'hr': login_as(['hr']), 'emp': login_as(['employee'], employee_id=demo['sita']),
            'mgr': login_as(['manager'])}


def test_positions_from_staff_holders_vacancies_and_rules(client, pw):
    d, hr = pw['d'], pw['hr']
    assert _api(client, 'get', '/jobs/positions', pw['emp']).status_code == 403
    made = _api(client, 'post', '/jobs/positions/from-staff', hr).json()
    assert made['made'] >= 2 and made['withoutPosition'] == 0
    rows = {r['holder']['id']: r for r in made['positions'] if r['holder']}
    sita, ram = rows[d['sita']], rows[d['ram']]
    assert sita['reportsToId'] == ram['id']                                   # from Sita's manager
    assert sita['department'] == 'Operations' and sita['pay'] == '45000.00'
    assert _api(client, 'post', '/jobs/positions/from-staff', hr).json()['made'] == 0   # nobody left without one

    # A new, vacant position under Ram's; codes continue P-0003…
    r = _api(client, 'post', '/jobs/positions', hr, {'title': 'Site engineer', 'orgUnitId': str(pw['ops'].id),
                                                    'reportsToId': ram['id'], 'budgetMonthly': '50000'})
    assert r.status_code == 201, r.content
    new = r.json()['position']
    assert new['vacant'] and new['code'].startswith('P-') and new['budgetMonthly'] == '50000.00'
    # No loops: Ram's position cannot report to one below it.
    loop = _api(client, 'put', f"/jobs/positions/{ram['id']}", hr, {'title': ram['title'], 'reportsToId': new['id']})
    assert loop.status_code == 400
    # One person, one position: Sita needs "move" to change seats.
    holder = f"/jobs/positions/{new['id']}/holder"
    assert _api(client, 'put', holder, hr, {'employeeId': d['sita']}).status_code == 409
    moved = _api(client, 'put', holder, hr, {'employeeId': d['sita'], 'move': True}).json()['position']
    assert moved['holder']['id'] == d['sita'] and not moved['vacant']
    assert Position.objects.get(pk=sita['id']).holder_id is None              # her old seat is vacant now
    # A held position cannot be closed or deleted; an empty one can be closed, a fresh mistake deleted.
    assert _api(client, 'put', f"/jobs/positions/{new['id']}", hr, {'title': 'Site engineer', 'status': 'closed'}).status_code == 409
    assert _api(client, 'delete', f"/jobs/positions/{new['id']}", hr).status_code == 409
    oops = _api(client, 'post', '/jobs/positions', hr, {'title': 'Typo'}).json()['position']
    assert _api(client, 'delete', f"/jobs/positions/{oops['id']}", hr).status_code == 204
    # Duplicate code
    assert _api(client, 'post', '/jobs/positions', hr, {'title': 'Dup', 'code': new['code']}).status_code == 409


def test_headcount_plan_against_positions_and_pay(client, pw):
    hr = pw['hr']
    _api(client, 'post', '/jobs/positions/from-staff', hr)
    _api(client, 'post', '/jobs/positions', hr, {'title': 'Planner', 'orgUnitId': str(pw['ops'].id), 'budgetMonthly': '30000'})
    p = _api(client, 'get', '/jobs/headcount-plan', hr).json()
    fy = p['fiscalYear']
    r = _api(client, 'put', '/jobs/headcount-plan', hr, {'orgUnitId': str(pw['ops'].id), 'fiscalYear': fy, 'plannedHeadcount': 2,
                                                        'plannedMonthlyCost': '120000'})
    assert r.status_code == 200, r.content
    ops = next(x for x in r.json()['lines'] if x['department'] == 'Operations')
    assert ops['planned'] == 2 and ops['positions'] == 3 and ops['vacant'] == 1 and ops['overPlan'] is True
    assert ops['budget'] == '30000.00' and ops['pay'] == '45000.00' and ops['plannedCost'] == '120000.00'
    other_year = _api(client, 'get', f'/jobs/headcount-plan?fiscalYear={fy + 1}', hr).json()
    assert next(x for x in other_year['lines'] if x['department'] == 'Operations')['planned'] is None


def test_hiring_request_for_a_vacant_position_and_the_hire_takes_it(client, pw):
    from hajiri.integrations.hooks import HireEvent
    from hajiri.jobs.positions import on_hired
    hr, c = pw['hr'], pw['c']
    seat = _api(client, 'post', '/jobs/positions', hr, {'title': 'Accountant', 'orgUnitId': str(pw['ops'].id)}).json()['position']
    vacant = _api(client, 'get', '/jobs/positions/vacant', hr).json()
    assert any(v['id'] == seat['id'] for v in vacant['positions']) and vacant['required'] is False
    assert _api(client, 'get', '/jobs/positions/vacant', pw['emp']).status_code == 403
    body = {'title': 'Accountant', 'justification': 'Books need closing every month.', 'positionId': seat['id']}
    r = _api(client, 'post', '/hiring/requisitions', hr, body)
    assert r.status_code in (200, 201), r.content
    req = HiringRequisition.objects.get(position_id=seat['id'])
    assert str(req.org_unit_id) == str(pw['ops'].id)                         # filled in from the position
    assert _api(client, 'post', '/hiring/requisitions', hr, body).status_code == 409   # one request per position
    assert not any(v['id'] == seat['id'] for v in _api(client, 'get', '/jobs/positions/vacant', hr).json()['positions'])
    # The company rule: every hiring request names a vacant position.
    assert _api(client, 'put', '/jobs/positions/rule', hr, {'requireForHiring': True}).json()['requireForHiring'] is True
    free = {'title': 'Driver', 'justification': 'Deliveries keep growing every week.'}
    assert _api(client, 'post', '/hiring/requisitions', hr, free).status_code == 400
    # The hire: the new person takes the position.
    job = HiringJob.objects.create(company_id=c, title='Accountant', requisition=req)
    new = Employee.objects.create(company_id=c, emp_code='POS-1', name_en='New Accountant')
    on_hired(HireEvent(company_id=c, employee_id=str(new.id), application_id='x', job_id=str(job.id),
                       join_date=npt_today().isoformat(), actor_id=hr.user_id))
    assert str(Position.objects.get(pk=seat['id']).holder_id) == str(new.id)
