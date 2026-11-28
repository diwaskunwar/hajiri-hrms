"""Job architecture over the API: grades with pay bands and families, the job description library (versions, publish,
employee acknowledgement with password, a job posting made from it), merit cycles (matrix suggestions, four-eyes
approval, salary revisions with history, the arrears run for locked months) and the festival allowance off-cycle run."""
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from django.db.backends.postgresql.psycopg_any import DateRange

from engines.bs_calendar import bs_month_bounds
from hajiri.core.crypto import field_cipher
from hajiri.db.models import (
    Designation, Employee, JdAcknowledgement, PayrollPeriod, PayrollRun, PayslipLine, PerfCycle, PerfReview, SalaryAssignment,
    SalaryAssignmentHistory, SalaryStructureVersion,
)
from tests.core.fixtures import PW, bearer

pytestmark = pytest.mark.django_db


def _api(client, method, path, who, body=None):
    fn = getattr(client, method)
    if body is not None:
        return fn(f'/api/v1{path}', body, content_type='application/json', **bearer(who.token))
    return fn(f'/api/v1{path}', **bearer(who.token))


def _period(c, y, m):
    b = bs_month_bounds(y, m)
    return PayrollPeriod.objects.create(company_id=c, bs_year=y, bs_month=m, start_ad=b['startAd'], end_ad=b['endAd'], days=b['days'])


@pytest.fixture
def jw(demo, login_as):
    c = demo['company_id']
    eng = Designation.objects.create(company_id=c, code='ENG', name_en='Engineer', grade='G5')
    Employee.objects.filter(pk=demo['sita']).update(designation_ref=eng, designation='Engineer')
    sv = SalaryStructureVersion.objects.filter(structure__company_id=c, structure__code='STD').first()
    for e, basic in ((demo['sita'], '45000'), (demo['ram'], '30000')):
        SalaryAssignment.objects.create(employee_id=e, structure_version=sv, valid=DateRange(date(2026, 1, 1), None),
                                        base_amounts={'BASIC': basic})
        Employee.objects.filter(pk=e).update(
            bank_code='NABIL', bank_account_last4='1234', ssf_id=f'SSF-{e[-2:]}',
            bank_account_enc=field_cipher().encrypt('0000000001234', f'employee:{e}:bank'),
            pan_enc=field_cipher().encrypt('123456789', f'employee:{e}:pan'))
    return {'c': c, 'eng': eng, 'sv': sv, 'hr': login_as(['hr']), 'hr2': login_as(['hr']),
            'payroll': login_as(['payroll_admin']), 'emp': login_as(['employee'], employee_id=demo['sita']),
            'ram_hr': login_as(['hr'], employee_id=demo['ram'])}


# ---------------------------------------------------------------- catalogue

def test_grades_bands_families_and_designation_placement(client, jw):
    assert _api(client, 'get', '/jobs/catalogue', jw['hr']).status_code == 200
    r = _api(client, 'post', '/jobs/grades', jw['hr'], {'code': 'G5', 'nameEn': 'Grade 5'})
    assert r.status_code == 201, r.content
    g5 = r.json()['grade']
    assert g5['payMin'] is None and g5['designations'] == 0               # a band may be set later

    bad = _api(client, 'put', f"/jobs/grades/{g5['id']}", jw['hr'], {'code': 'G5', 'nameEn': 'Grade 5', 'payMin': '60000', 'payMax': '40000'})
    assert bad.status_code == 400
    r = _api(client, 'put', f"/jobs/grades/{g5['id']}", jw['hr'], {'code': 'G5', 'nameEn': 'Grade 5', 'rank': 5,
                                                                    'payMin': '40000', 'payMax': '60000'})
    assert r.status_code == 200 and r.json()['grade']['payMid'] == '50000.00'
    fam = _api(client, 'post', '/jobs/families', jw['hr'], {'code': 'TECH', 'nameEn': 'Technology'})
    assert fam.status_code == 201
    assert _api(client, 'post', '/jobs/families', jw['hr'], {'code': 'TECH', 'nameEn': 'Again'}).status_code == 409

    r = _api(client, 'put', f"/jobs/designations/{jw['eng'].pk}", jw['hr'], {'gradeId': g5['id'], 'familyId': fam.json()['family']['id']})
    assert r.status_code == 200 and r.json()['designation']['gradeId'] == g5['id']
    # Renaming the grade's code renames it on the designation's free-text grade.
    _api(client, 'put', f"/jobs/grades/{g5['id']}", jw['hr'], {'code': 'G5A', 'nameEn': 'Grade 5', 'payMin': '40000', 'payMax': '60000'})
    jw['eng'].refresh_from_db()
    assert jw['eng'].grade == 'G5A'
    assert _api(client, 'delete', f"/jobs/grades/{g5['id']}", jw['hr']).status_code == 409

    bands = _api(client, 'get', '/jobs/pay-bands', jw['hr']).json()
    sita = next(r for r in bands['rows'] if r['empCode'] == 'E001')
    assert sita['compaRatio'] == '0.900' and sita['position'] == 'within'
    assert bands['summary']['noBand'] == 1                                 # Ram has no grade

    assert _api(client, 'get', '/jobs/catalogue', jw['emp']).status_code == 403


# ---------------------------------------------------------------- job descriptions

def test_job_description_versions_and_acknowledgement(client, jw):
    body = {'designationId': str(jw['eng'].pk), 'title': 'Engineer', 'summary': 'Keeps the plant running.',
            'responsibilities': ['Maintain line 2', '  '], 'requirements': ['Diploma in engineering'],
            'kpis': [{'title': 'Unplanned downtime', 'target': '< 2%'}]}
    r = _api(client, 'post', '/jobs/descriptions', jw['hr'], body)
    assert r.status_code == 201, r.content
    jd = r.json()['jd']
    assert jd['version'] == 1 and jd['status'] == 'draft' and jd['responsibilities'] == ['Maintain line 2']
    assert _api(client, 'post', '/jobs/descriptions', jw['hr'], body).status_code == 409    # one draft at a time
    assert _api(client, 'get', '/jobs/my-description', jw['emp']).json()['jd'] is None      # drafts are not shown

    r = _api(client, 'post', f"/jobs/descriptions/{jd['id']}/publish", jw['hr'])
    assert r.json()['jd']['status'] == 'published' and [p['empCode'] for p in r.json()['jd']['pending']] == ['E001']
    assert _api(client, 'put', f"/jobs/descriptions/{jd['id']}", jw['hr'], body).status_code == 409

    mine = _api(client, 'get', '/jobs/my-description', jw['emp']).json()
    assert mine['jd']['id'] == jd['id'] and mine['acknowledgedAt'] is None
    wrong = _api(client, 'post', f"/jobs/my-description/{jd['id']}/acknowledge", jw['emp'], {'password': 'nope', 'typedName': 'Sita'})
    assert wrong.status_code == 401
    ok = _api(client, 'post', f"/jobs/my-description/{jd['id']}/acknowledge", jw['emp'], {'password': PW, 'typedName': 'Sita Sharma'})
    assert ok.status_code == 200 and ok.json()['acknowledgedAt']
    again = _api(client, 'post', f"/jobs/my-description/{jd['id']}/acknowledge", jw['emp'], {'password': PW, 'typedName': 'Sita Sharma'})
    assert again.status_code == 409

    # A new version retires the first on publishing; the acknowledgement is asked again.
    v2 = _api(client, 'post', f"/jobs/descriptions/{jd['id']}/new-version", jw['hr']).json()['jd']
    assert v2['version'] == 2 and v2['status'] == 'draft'
    _api(client, 'post', f"/jobs/descriptions/{v2['id']}/publish", jw['hr'])
    lib = {j['version']: j for j in _api(client, 'get', '/jobs/descriptions', jw['hr']).json()['jds']}
    assert lib[1]['status'] == 'retired' and lib[2]['status'] == 'published'
    assert lib[1]['acknowledged'] == 1 and lib[2]['acknowledged'] == 0
    assert _api(client, 'get', '/jobs/my-description', jw['emp']).json()['acknowledgedAt'] is None
    assert JdAcknowledgement.objects.count() == 1

    # A hiring job from the published version.
    r = _api(client, 'post', f"/jobs/descriptions/{v2['id']}/job-posting", jw['hr'])
    assert r.status_code == 201, r.content
    from hajiri.db.models import HiringJob
    job = HiringJob.objects.get(pk=r.json()['jobId'])
    assert str(job.jd_id) == v2['id'] and 'Maintain line 2' in job.description and job.status == 'draft'


# ---------------------------------------------------------------- merit

def test_merit_cycle_from_ratings_to_salary_revision_and_arrears(client, jw, demo):
    c = jw['c']
    g5 = _api(client, 'post', '/jobs/grades', jw['hr'], {'code': 'G5', 'nameEn': 'Grade 5', 'payMin': '40000', 'payMid': '50000',
                                                          'payMax': '60000'}).json()['grade']
    _api(client, 'put', f"/jobs/designations/{jw['eng'].pk}", jw['hr'], {'gradeId': g5['id']})
    perf = PerfCycle.objects.create(company_id=c, name='FY 2082/83', period_start=date(2025, 7, 17), period_end=date(2026, 7, 16),
                                    status='released')
    PerfReview.objects.create(cycle=perf, company_id=c, employee_id=demo['sita'], final_rating=Decimal('4.60'))
    PerfReview.objects.create(cycle=perf, company_id=c, employee_id=demo['ram'], manager_score=Decimal('3.00'))

    # A locked Mangsir run: the raise from the start of Mangsir is backdated into it.
    mangsir = _period(c, 2083, 8)
    locked = PayrollRun.objects.create(company_id=c, period=mangsir, status='locked', locked_at=datetime(2026, 12, 20, tzinfo=timezone.utc))
    poush = _period(c, 2083, 9)

    r = _api(client, 'post', '/jobs/merit-cycles', jw['hr'], {'name': 'Increments 2083', 'perfCycleId': str(perf.pk),
                                                             'effectiveFrom': str(mangsir.start_ad), 'budgetPct': '6'})
    assert r.status_code == 201, r.content
    cid = r.json()['cycle']['id']
    d = _api(client, 'post', f'/jobs/merit-cycles/{cid}/build', jw['hr']).json()
    props = {p['empCode']: p for p in d['proposals']}
    # Sita: rating 4.6, basic 45,000 at compa 0.900 (middle zone) → 8%. Ram: 3.0, no band (middle zone) → 3%.
    assert props['E001']['compaRatio'] == '0.900' and props['E001']['suggestedPct'] == '8.00' and props['E001']['newAmount'] == '48600.00'
    assert props['E002']['compaRatio'] is None and props['E002']['suggestedPct'] == '3.00'
    d = _api(client, 'put', f"/jobs/merit-cycles/{cid}/proposals/{props['E002']['id']}", jw['hr'], {'proposedPct': '4'}).json()
    assert next(p for p in d['proposals'] if p['empCode'] == 'E002')['newAmount'] == '31200.00'
    # 3,600 + 1,200 = 4,800 a month against a budget of 6% of 75,000 = 4,500.
    assert d['summary']['increaseMonthly'] == '4800.00' and d['summary']['overBudget'] is True

    _api(client, 'post', f'/jobs/merit-cycles/{cid}/submit', jw['hr'])
    assert _api(client, 'post', f'/jobs/merit-cycles/{cid}/approve', jw['hr']).status_code == 403          # the submitter
    assert _api(client, 'post', f'/jobs/merit-cycles/{cid}/approve', jw['ram_hr']).status_code == 403      # his own raise
    assert _api(client, 'post', f'/jobs/merit-cycles/{cid}/approve', jw['hr2']).json()['cycle']['status'] == 'approved'

    d = _api(client, 'post', f'/jobs/merit-cycles/{cid}/apply', jw['hr2']).json()
    assert d['cycle']['status'] == 'applied' and d['skipped'] == []
    now = SalaryAssignment.objects.get(employee_id=demo['sita'], valid__upper_inf=True)
    assert now.base_amounts['BASIC'] == '48600.00' and str(now.valid.lower) == str(mangsir.start_ad)
    assert SalaryAssignmentHistory.objects.filter(employee_id=demo['sita'], change='closed').exists()
    assert d['arrears']['needed'] and [x['id'] for x in d['arrears']['runs']] == [str(locked.pk)]

    r = _api(client, 'post', f'/jobs/merit-cycles/{cid}/arrears-run', jw['hr2'], {'periodId': str(poush.pk)})
    assert r.status_code == 201, r.content
    run = PayrollRun.objects.get(pk=r.json()['runId'])
    assert run.run_type == 'arrears' and run.params['referencesRunIds'] == [str(locked.pk)]
    assert sorted(run.params['employeeIds']) == sorted([demo['sita'], demo['ram']])


def test_merit_apply_skips_someone_with_a_later_salary_change(client, jw, demo):
    c = jw['c']
    r = _api(client, 'post', '/jobs/merit-cycles', jw['hr'], {'name': 'Mid-year', 'effectiveFrom': '2026-07-17',
                                                             'matrix': {'zones': [], 'rows': [{'minRating': '0', 'pct': ['5']}],
                                                                        'noRatingPct': '5'}})
    cid = r.json()['cycle']['id']
    _api(client, 'post', f'/jobs/merit-cycles/{cid}/build', jw['hr'])
    # Ram's salary changes after the effective date (a promotion entered meanwhile).
    from hajiri.payroll import salary_history
    salary_history.write_assignment({'employeeId': demo['ram'], 'structureVersionId': str(jw['sv'].pk), 'from': date(2026, 9, 1),
                                     'baseAmounts': {'BASIC': '35000'}}, jw['hr'].user_id)
    _api(client, 'post', f'/jobs/merit-cycles/{cid}/submit', jw['hr'])
    _api(client, 'post', f'/jobs/merit-cycles/{cid}/approve', jw['hr2'])
    d = _api(client, 'post', f'/jobs/merit-cycles/{cid}/apply', jw['hr2']).json()
    assert [s['employeeId'] for s in d['skipped']] == [demo['ram']]
    assert SalaryAssignment.objects.get(employee_id=demo['ram'], valid__upper_inf=True).base_amounts['BASIC'] == '35000'
    assert SalaryAssignment.objects.get(employee_id=demo['sita'], valid__upper_inf=True).base_amounts['BASIC'] == '47250.00'
    assert c


# ---------------------------------------------------------------- festival allowance run

def test_festival_run_pays_the_allowance_once(client, jw, demo):
    c = jw['c']
    bhadra = _period(c, 2083, 5)
    r = _api(client, 'post', '/payroll/runs/festival', jw['payroll'], {'periodId': str(bhadra.pk)})
    assert r.status_code == 201, r.content
    rid = r.json()['id']
    assert _api(client, 'post', '/payroll/runs/festival', jw['payroll'], {'periodId': str(bhadra.pk)}).status_code == 409

    r = _api(client, 'post', f'/payroll/runs/{rid}/compute', jw['payroll'], {})
    assert r.status_code == 200, r.content
    festival = {ln.payslip.employee_id: ln.amount for ln in PayslipLine.objects.filter(payslip__run_id=rid, component_code='FESTIVAL')
                .select_related('payslip')}
    assert {str(k): v for k, v in festival.items()} == {demo['sita']: Decimal('45000.00'), demo['ram']: Decimal('30000.00')}
    # Only the allowance: no salary lines.
    assert not PayslipLine.objects.filter(payslip__run_id=rid, component_code='BASIC').exists()

    # A regular run of the same fiscal year is blocked while the festival run is open.
    ashwin = _period(c, 2083, 6)
    reg = _api(client, 'post', '/payroll/runs', jw['payroll'], {'periodId': str(ashwin.pk)}).json()['id']
    pf = _api(client, 'post', f'/payroll/runs/{reg}/preflight', jw['payroll']).json()
    assert 'festival_run_open' in [b['code'] for b in pf['preflight']['blockers']] if 'preflight' in pf else \
        'festival_run_open' in [b['code'] for b in pf['blockers']]

    # Once locked, a second festival run finds everyone paid.
    PayrollRun.objects.filter(pk=rid).update(status='locked', locked_at=datetime(2026, 9, 10, tzinfo=timezone.utc))
    r2 = _api(client, 'post', '/payroll/runs/festival', jw['payroll'], {'periodId': str(bhadra.pk)}).json()['id']
    pf = _api(client, 'post', f'/payroll/runs/{r2}/preflight', jw['payroll']).json()
    warns = {w['code']: w for w in (pf.get('preflight') or pf)['warnings']}
    assert warns['festival_already_paid']['count'] == 2
    _api(client, 'post', f'/payroll/runs/{r2}/compute', jw['payroll'], {})
    assert not PayslipLine.objects.filter(payslip__run_id=r2).exists()
