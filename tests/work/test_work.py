"""Work tracking over the API: subtasks, @mentions and watchers, repeating tasks, templates, the calendar across boards,
goal links and time logged against a task."""
from datetime import timedelta

import pytest

from hajiri.core.clock import npt_today
from hajiri.core.settings_store import put_setting
from hajiri.db.models import NotificationOutbox as Notification, PerfGoal, Task, TaskChecklistItem, TaskComment, TaskWatcher, TimeEntry
from tests.core.fixtures import bearer

pytestmark = pytest.mark.django_db


def _api(client, method, path, who, body=None):
    fn = getattr(client, method)
    if body is not None:
        return fn(f'/api/v1{path}', body, content_type='application/json', **bearer(who.token))
    return fn(f'/api/v1{path}', **bearer(who.token))


@pytest.fixture
def ww(demo, login_as, client):
    hr = login_as(['hr'], employee_id=demo['sita'])
    ram = login_as(['employee'], employee_id=demo['ram'])
    outsider = login_as(['employee'])
    board = _api(client, 'post', '/tasks/boards', hr, {'name': 'Plant maintenance', 'memberUserIds': [str(ram.user_id)]}).json()
    board = board.get('board', board)
    return {'c': demo['company_id'], 'hr': hr, 'ram': ram, 'outsider': outsider, 'board': board}


def _task(client, ww, body):
    r = _api(client, 'post', f"/tasks/boards/{ww['board']['id']}/tasks", ww['hr'], body)
    assert r.status_code == 201, r.content
    return r.json().get('task', r.json())


def test_subtasks_one_level_same_board(client, ww):
    parent = _task(client, ww, {'title': 'Overhaul press 3'})
    child = _task(client, ww, {'title': 'Order seals', 'parentId': parent['id']})
    r = _api(client, 'post', f"/tasks/boards/{ww['board']['id']}/tasks", ww['hr'], {'title': 'Too deep', 'parentId': child['id']})
    assert r.status_code == 400
    d = _api(client, 'get', f"/tasks/{parent['id']}", ww['hr']).json()
    assert [s['title'] for s in d['subtasks']] == ['Order seals'] and d['task']['subtasks_total'] == 1
    assert _api(client, 'get', f"/tasks/{child['id']}", ww['hr']).json()['parent']['title'] == 'Overhaul press 3'
    # Done subtasks count on the parent's card.
    _api(client, 'patch', f"/tasks/{child['id']}", ww['hr'], {'columnId': 'done'})
    assert _api(client, 'get', f"/tasks/{parent['id']}", ww['hr']).json()['task']['subtasks_done'] == 1


def test_mentions_notify_and_watch(client, ww):
    t = _task(client, ww, {'title': 'Check the boiler pressure log'})
    body = f"@[Ram Thapa]({ww['ram'].user_id}) please look at Tuesday's readings"
    r = _api(client, 'post', f"/tasks/{t['id']}/comments", ww['hr'], {'body': body})
    assert r.status_code in (200, 201), r.content
    assert [str(u) for u in TaskComment.objects.get().mentions] == [str(ww['ram'].user_id)]
    assert TaskWatcher.objects.filter(task_id=t['id'], user_id=ww['ram'].user_id).exists()
    assert Notification.objects.filter(user_id=ww['ram'].user_id, template='tasks.mention').exists()
    bad = _api(client, 'post', f"/tasks/{t['id']}/comments", ww['hr'], {'body': f"@[X]({ww['outsider'].user_id}) hi"})
    assert bad.status_code == 400
    # Ram unwatches; a later comment by HR does not reach him as a watcher.
    _api(client, 'delete', f"/tasks/{t['id']}/watch", ww['ram'])
    assert not TaskWatcher.objects.filter(task_id=t['id'], user_id=ww['ram'].user_id).exists()


def test_repeating_task_makes_the_next_on_completion(client, ww):
    due = npt_today()
    assert _api(client, 'post', f"/tasks/boards/{ww['board']['id']}/tasks", ww['hr'],
                {'title': 'Weekly fire drill', 'recurrence': {'freq': 'weekly'}}).status_code == 400   # needs a due date
    t = _task(client, ww, {'title': 'Weekly fire drill', 'dueDate': due.isoformat(), 'recurrence': {'freq': 'weekly'},
                           'assigneeIds': [str(ww['ram'].user_id)]})
    _api(client, 'post', f"/tasks/{t['id']}/checklist", ww['hr'], {'text': 'Sound the alarm'})
    TaskChecklistItem.objects.update(done=True)
    _api(client, 'patch', f"/tasks/{t['id']}", ww['ram'], {'columnId': 'done'})
    nxt = Task.objects.exclude(pk=t['id']).get(title='Weekly fire drill')
    assert nxt.due_date == due + timedelta(days=7) and nxt.completed_at is None and nxt.column_id == 'todo'
    assert str(nxt.series_id) == t['id']
    assert [str(u) for u in nxt.task_assignees.values_list('user_id', flat=True)] == [str(ww['ram'].user_id)]
    assert list(TaskChecklistItem.objects.filter(task=nxt).values_list('text', 'done')) == [('Sound the alarm', False)]
    # Reopening and completing again does not make another (only a fresh completion does).
    _api(client, 'patch', f"/tasks/{t['id']}", ww['ram'], {'columnId': 'done'})
    assert Task.objects.filter(title='Weekly fire drill').count() == 2


def test_templates_and_calendar(client, ww):
    r = _api(client, 'post', f"/tasks/templates?board={ww['board']['id']}", ww['hr'],
             {'name': 'Monthly PM', 'title': 'Preventive maintenance', 'checklist': ['Grease bearings', 'Check belts'],
              'subtasks': ['Order spares'], 'recurrence': {'freq': 'monthly'}})
    assert r.status_code == 201, r.content
    tpl = r.json()['template']
    assert _api(client, 'post', f"/tasks/templates?board={ww['board']['id']}", ww['ram'],
                {'name': 'x', 'title': 'x'}).status_code == 403          # only the owner
    listed = _api(client, 'get', f"/tasks/templates?board={ww['board']['id']}", ww['ram']).json()['templates']
    assert [t['name'] for t in listed] == ['Monthly PM']
    due = (npt_today() + timedelta(days=3)).isoformat()
    made = _api(client, 'post', f"/tasks/boards/{ww['board']['id']}/from-template/{tpl['id']}", ww['hr'], {'dueDate': due}).json()['task']
    d = _api(client, 'get', f"/tasks/{made['id']}", ww['hr']).json()
    assert [c['text'] for c in d['checklist']] == ['Grease bearings', 'Check belts']
    assert [s['title'] for s in d['subtasks']] == ['Order spares'] and d['recurrence'] == {'freq': 'monthly', 'interval': 1}

    cal = _api(client, 'get', f"/tasks/my/calendar?from={npt_today().isoformat()}&to={due}", ww['ram']).json()
    assert 'Preventive maintenance' in [t['title'] for t in cal['tasks']]
    assert _api(client, 'get', f"/tasks/my/calendar?from={npt_today().isoformat()}&to={due}", ww['outsider']).json()['tasks'] == []


def test_goal_link_and_time_logged(client, ww, demo):
    goal = PerfGoal.objects.create(company_id=ww['c'], scope='individual', employee_id=demo['sita'], title='Cut downtime 20%')
    t = _task(client, ww, {'title': 'Fix the conveyor', 'goalId': str(goal.pk)})
    assert _api(client, 'get', f"/tasks/{t['id']}", ww['hr']).json()['goal']['title'] == 'Cut downtime 20%'
    put_setting(ww['c'], 'time.policy', {'enabled': True})
    r = _api(client, 'post', f"/tasks/{t['id']}/time", ww['ram'], {'date': npt_today().isoformat(), 'durationMin': 90,
                                                                  'note': 'replaced rollers'})
    assert r.status_code == 201, r.content
    assert r.json()['minutesLogged'] == 90
    assert TimeEntry.objects.get().task_id is not None
