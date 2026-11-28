"""My preferences (appearance and menu, per person) and the work week (company and branch defaults for new employees,
changing a group's weekly days off and shift, who differs from the default)."""
import pytest

from hajiri.db.models import Employee, EmployeeFieldHistory, ShiftAssignment
from tests.core.fixtures import bearer

pytestmark = pytest.mark.django_db


@pytest.fixture
def pw(demo, login_as):
    return {'d': demo, 'hr': login_as(['hr']), 'emp': login_as(['employee'], employee_id=demo['sita'])}


def _call(client, method, path, who, body=None):
    fn = getattr(client, method)
    if body is not None:
        return fn(f'/api/v1{path}', body, content_type='application/json', **bearer(who.token))
    return fn(f'/api/v1{path}', **bearer(who.token))


def test_preferences_are_per_person_with_defaults(client, pw):
    p = _call(client, 'get', '/me/preferences', pw['emp']).json()
    assert p['appearance']['theme'] == 'sage' and p['nav'] == {'hidden': [], 'pinned': [], 'sectionOrder': []}
    r = _call(client, 'put', '/me/preferences/appearance', pw['emp'], {'theme': 'ocean', 'scheme': 'dark', 'motion': 'calm'})
    assert r.status_code == 200 and r.json()['value']['theme'] == 'ocean'
    r = _call(client, 'put', '/me/preferences/nav', pw['emp'], {'hidden': ['/engage', '/engage'], 'pinned': ['/me/leave'],
                                                               'sectionOrder': ['me', 'time']})
    assert r.json()['value']['hidden'] == ['/engage']
    assert _call(client, 'get', '/me/preferences', pw['hr']).json()['appearance']['theme'] == 'sage'   # not shared
    assert _call(client, 'get', '/me/preferences', pw['emp']).json()['appearance']['scheme'] == 'dark'
    assert _call(client, 'delete', '/me/preferences/nav', pw['emp']).json()['value']['hidden'] == []


def test_retired_theme_reads_as_its_successor(client, pw):
    from hajiri.db.models import UserPreference
    UserPreference.objects.create(user_id=pw['emp'].user_id, key='appearance', value={'theme': 'lavender', 'scheme': 'dark'})
    a = _call(client, 'get', '/me/preferences', pw['emp']).json()['appearance']
    assert a['theme'] == 'indigo' and a['scheme'] == 'dark'


def test_preferences_are_checked(client, pw):
    assert _call(client, 'put', '/me/preferences/appearance', pw['emp'], {'theme': 'neon'}).status_code == 400
    assert _call(client, 'put', '/me/preferences/nav', pw['emp'], {'hidden': ['javascript:x']}).status_code == 400
    assert _call(client, 'put', '/me/preferences/nav', pw['emp'], {'pinned': [f'/p{i}' for i in range(13)]}).status_code == 400
    assert _call(client, 'put', '/me/preferences/secret', pw['emp'], {}).status_code == 404


def test_company_and_branch_defaults_reach_new_employees(client, pw):
    d = pw['d']
    r = _call(client, 'put', '/settings/workforce.defaults', pw['hr'],
              {'weeklyOffDays': [0], 'defaultShiftId': d['shift_id'], 'branches': {d['branch_id']: {'weeklyOffDays': [5, 6]}}})
    assert r.status_code == 200, r.content
    r = _call(client, 'post', '/employees', pw['hr'], {'empCode': 'WW-1', 'nameEn': 'New Person', 'branchId': d['branch_id']})
    assert r.status_code in (200, 201), r.content
    e = Employee.objects.get(emp_code='WW-1')
    assert e.weekly_off_days == [5, 6]
    assert str(ShiftAssignment.objects.get(employee=e).shift_id) == d['shift_id']
    r = _call(client, 'post', '/employees', pw['hr'], {'empCode': 'WW-2', 'nameEn': 'Own Days', 'weeklyOffDays': [3]})
    assert Employee.objects.get(emp_code='WW-2').weekly_off_days == [3]


def test_defaults_refuse_another_companys_shift(client, pw):
    r = _call(client, 'put', '/settings/workforce.defaults', pw['hr'], {'defaultShiftId': '00000000-0000-7000-8000-0000000000ff'})
    assert r.status_code == 400


def test_change_a_group_with_preview_then_apply(client, pw):
    body = {'everyone': True, 'weeklyOffDays': [0, 6]}
    prev = _call(client, 'post', '/workforce/work-week/apply', pw['hr'], body).json()
    assert prev['applied'] is False and prev['changing'] >= 2
    assert Employee.objects.get(pk=pw['d']['sita']).weekly_off_days != [0, 6]
    done = _call(client, 'post', '/workforce/work-week/apply', pw['hr'], {**body, 'dryRun': False}).json()
    assert done['applied'] is True and done['changing'] == prev['changing']
    assert Employee.objects.get(pk=pw['d']['sita']).weekly_off_days == [0, 6]
    assert EmployeeFieldHistory.objects.filter(employee_id=pw['d']['sita'], field='Weekly days off').exists()
    ov = _call(client, 'get', '/workforce/work-week', pw['hr']).json()
    assert ov['patterns'][0]['weeklyOffDays'] == [0, 6]
    assert ov['differsCount'] >= 1                     # everyone now differs from the Saturday default


def test_group_change_needs_hr_and_a_target(client, pw):
    assert _call(client, 'post', '/workforce/work-week/apply', pw['emp'], {'everyone': True, 'weeklyOffDays': [0]}).status_code == 403
    assert _call(client, 'post', '/workforce/work-week/apply', pw['hr'], {'weeklyOffDays': [0]}).status_code == 400
    assert _call(client, 'post', '/workforce/work-week/apply', pw['hr'], {'everyone': True}).status_code == 400
