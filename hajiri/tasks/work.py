"""
Work tracking on top of the boards: watchers, @mentions, subtasks, repeating tasks, templates, the calendar across
boards, and time logged against a task (into the person's timesheet).

Mentions are written in a comment as @[Name](user-id); only people who can see the board can be mentioned. A mentioned
person is told and starts watching. Watchers hear about comments and completion.

A repeating task ({freq: daily|weekly|monthly, interval: n}) makes its next occurrence when it is completed: same board
(first column), title, description, priority, labels, assignees and checklist (unticked), due date moved on by the
rule (a start date moves with it). Occurrences share a series id.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

from django.db import transaction
from django.db.models import Count, F, Q, Sum
from django.db.models.functions import Coalesce

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, company_id_of
from hajiri.core.errors import BadRequestError, ForbiddenError, NotFoundError
from hajiri.core.validation import plain
from hajiri.db.models import (
    PerfGoal, Task, TaskAssignee, TaskBoard, TaskBoardMember, TaskChecklistItem, TaskComment, TaskTemplate, TaskWatcher,
    TimeEntry, TimeProject,
)
from hajiri.notifications.service import notify

MENTION_RE = re.compile(r'@\[([^\]]{1,80})\]\(([0-9a-fA-F-]{36})\)')
MAX_SUBTASKS = 30


# ---------------------------------------------------------------- watchers and mentions

def board_people(company_id: str, board: dict) -> set[str]:
    """Who can see a board: its owner, and a team board's members."""
    if board['kind'] == TaskBoard.Kind.PERSONAL:
        return {board['owner_user_id']}
    members = TaskBoardMember.objects.for_company(company_id).filter(board_id=board['id']).values_list('user_id', flat=True)
    return {board['owner_user_id'], *(str(m) for m in members)}


def watcher_ids(company_id: str, task_id: str) -> list[str]:
    return [str(u) for u in TaskWatcher.objects.for_company(company_id).filter(task_id=task_id).values_list('user_id', flat=True)]


def watch(user: AuthUser, task: dict, on: bool) -> dict:
    company_id = company_id_of(user)
    if on:
        TaskWatcher.objects.bulk_create([TaskWatcher(task_id=task['id'], user_id=user.id)], ignore_conflicts=True)
    else:
        TaskWatcher.objects.for_company(company_id).filter(task_id=task['id'], user_id=user.id).delete()
    return {'watching': on, 'watchers': watcher_ids(company_id, task['id'])}


def mentioned(company_id: str, board: dict, body: str) -> list[str]:
    ids = list(dict.fromkeys(m.group(2).lower() for m in MENTION_RE.finditer(body or '')))
    if not ids:
        return []
    allowed = {i.lower() for i in board_people(company_id, board)}
    bad = [i for i in ids if i not in allowed]
    if bad:
        raise BadRequestError('you can mention only people on this board')
    return ids


def after_comment(user: AuthUser, task: dict, board: dict, comment_id: str, body: str, already_told: set[str]) -> list[str]:
    """Record the comment's mentions, make them watchers, and tell mentioned people and watchers not yet told."""
    company_id = company_id_of(user)
    ids = mentioned(company_id, board, body)
    if ids:
        TaskComment.objects.for_company(company_id).filter(pk=comment_id).update(mentions=ids)
        TaskWatcher.objects.bulk_create([TaskWatcher(task_id=task['id'], user_id=i) for i in ids], ignore_conflicts=True)
    # The commenter follows what they discuss.
    TaskWatcher.objects.bulk_create([TaskWatcher(task_id=task['id'], user_id=user.id)], ignore_conflicts=True)
    me = str(user.id)
    for uid in ids:
        if uid != me:
            notify(company_id=company_id, user_id=uid, template='tasks.mention', title='You were mentioned',
                   body=f"{user.name} mentioned you on “{task['title']}”.", payload={'taskId': task['id']})
    told = {*already_told, *ids, me}
    for uid in watcher_ids(company_id, task['id']):
        if uid not in told:
            notify(company_id=company_id, user_id=uid, template='tasks.comment', title='New comment on a task you follow',
                   body=f"{user.name} commented on “{task['title']}”.", payload={'taskId': task['id']})
    return ids


def tell_watchers_done(user: AuthUser, task: dict) -> None:
    company_id = company_id_of(user)
    for uid in watcher_ids(company_id, task['id']):
        if uid != str(user.id):
            notify(company_id=company_id, user_id=uid, template='tasks.done', title='Task completed',
                   body=f"{user.name} completed “{task['title']}”.", payload={'taskId': task['id']})


# ---------------------------------------------------------------- links (subtask parent, goal, project)

def check_links(company_id: str, board: dict, b: dict, task_id: str | None = None) -> dict:
    """Column values for parentId, goalId, projectId, startDate and recurrence in a task body (only those sent)."""
    out: dict = {}
    if 'parentId' in b:
        pid = b['parentId']
        if pid:
            p = Task.objects.for_company(company_id).filter(pk=pid, archived_at__isnull=True).values('board_id', 'parent_id').first()
            if not p or str(p['board_id']) != board['id']:
                raise BadRequestError('the parent task must be on the same board')
            if p['parent_id']:
                raise BadRequestError('a subtask cannot have subtasks of its own')
            if task_id and str(pid) == str(task_id):
                raise BadRequestError('a task cannot be its own parent')
            if task_id and Task.objects.for_company(company_id).filter(parent_id=task_id).exists():
                raise BadRequestError('a task with subtasks cannot become a subtask')
            if Task.objects.for_company(company_id).filter(parent_id=pid, archived_at__isnull=True).count() >= MAX_SUBTASKS:
                raise BadRequestError(f'at most {MAX_SUBTASKS} subtasks')
        out['parent_id'] = pid or None
    if 'goalId' in b:
        if b['goalId'] and not PerfGoal.objects.for_company(company_id).filter(pk=b['goalId']).exists():
            raise NotFoundError('goal not found')
        out['goal_id'] = b['goalId'] or None
    if 'projectId' in b:
        if b['projectId'] and not TimeProject.objects.for_company(company_id).filter(pk=b['projectId']).exists():
            raise NotFoundError('project not found')
        out['project_id'] = b['projectId'] or None
    if 'startDate' in b:
        out['start_date'] = b['startDate']
    if 'recurrence' in b:
        r = b['recurrence']
        out['recurrence'] = {'freq': r['freq'], 'interval': int(r.get('interval') or 1)} if r else None
    return out


# ---------------------------------------------------------------- repeating tasks

def advance(d: date, rule: dict) -> date:
    n = max(1, int(rule.get('interval') or 1))
    if rule['freq'] == 'daily':
        return d + timedelta(days=n)
    if rule['freq'] == 'weekly':
        return d + timedelta(weeks=n)
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def next_occurrence(company_id: str, task_id: str, actor_id: str) -> str | None:
    """On completing a repeating task: its next occurrence (inside the caller's transaction)."""
    t = Task.objects.for_company(company_id).filter(pk=task_id).values(
        'board_id', 'title', 'description', 'priority', 'labels', 'due_date', 'start_date', 'recurrence', 'series_id',
        'parent_id', 'goal_id', 'project_id', columns=F('board__columns')).first()
    if not t or not t['recurrence'] or not t['due_date']:
        return None
    due = advance(t['due_date'], t['recurrence'])
    if t['recurrence'].get('until') and due.isoformat() > t['recurrence']['until']:
        return None
    start = t['start_date'] + (due - t['due_date']) if t['start_date'] else None
    first = (t['columns'] or [{}])[0].get('id')
    series = t['series_id'] or task_id
    new = Task.objects.create(company_id=company_id, board_id=t['board_id'], column_id=first, title=t['title'],
                              description=t['description'], priority=t['priority'], labels=t['labels'], due_date=due,
                              start_date=start, recurrence=t['recurrence'], series_id=series, parent_id=t['parent_id'],
                              goal_id=t['goal_id'], project_id=t['project_id'], created_by_id=actor_id, position=0)
    if not t['series_id']:
        Task.objects.for_company(company_id).filter(pk=task_id).update(series_id=series)
    TaskAssignee.objects.bulk_create([TaskAssignee(task_id=new.pk, user_id=u) for u in TaskAssignee.objects
                                      .for_company(company_id).filter(task_id=task_id).values_list('user_id', flat=True)])
    TaskChecklistItem.objects.bulk_create([TaskChecklistItem(task_id=new.pk, text=c['text'], position=c['position'])
                                           for c in TaskChecklistItem.objects.for_company(company_id).filter(task_id=task_id)
                                           .values('text', 'position')])
    TaskWatcher.objects.bulk_create([TaskWatcher(task_id=new.pk, user_id=u) for u in watcher_ids(company_id, task_id)],
                                    ignore_conflicts=True)
    audit('repeat', 'task', actor_id=actor_id, row_id=str(new.pk), after={'from': task_id, 'due': due.isoformat()})
    return str(new.pk)


# ---------------------------------------------------------------- the task page's extra parts

def extras(company_id: str, task: dict, user_id: str) -> dict:
    tid = task['id']
    subtasks = [plain(r) for r in Task.objects.for_company(company_id).filter(parent_id=tid, archived_at__isnull=True)
                .order_by('created_at').values('id', 'title', 'completed_at', 'due_date', 'column_id')]
    meta = Task.objects.for_company(company_id).filter(pk=tid).values(
        'parent_id', 'start_date', 'recurrence', 'series_id', 'goal_id', 'project_id', parent_title=F('parent__title'),
        goal_title=F('goal__title'), project_name=F('project__name')).first() or {}
    logged = TimeEntry.objects.for_company(company_id).filter(task_id=tid).aggregate(m=Coalesce(Sum('duration_min'), 0))['m']
    watchers = watcher_ids(company_id, tid)
    return {'subtasks': subtasks, 'watchers': watchers, 'watching': str(user_id) in watchers,
            'parent': {'id': str(meta['parent_id']), 'title': meta['parent_title']} if meta.get('parent_id') else None,
            'goal': {'id': str(meta['goal_id']), 'title': meta['goal_title']} if meta.get('goal_id') else None,
            'project': {'id': str(meta['project_id']), 'name': meta['project_name']} if meta.get('project_id') else None,
            'startDate': meta['start_date'].isoformat() if meta.get('start_date') else None, 'recurrence': meta.get('recurrence'),
            'minutesLogged': int(logged or 0)}


def log_time(user: AuthUser, task: dict, body: dict) -> dict:
    """Time spent on the task, as a manual entry in the person's own timesheet (its rules apply)."""
    from hajiri.timesheets.services import add_entry
    company_id = company_id_of(user)
    project = Task.objects.for_company(company_id).filter(pk=task['id']).values_list('project_id', flat=True).first()
    entry = add_entry(user, {**body, 'taskId': task['id'], **({'projectId': str(project)} if project and 'projectId' not in body else {})})
    return {'entry': entry, **extras(company_id, task, user.id)}


# ---------------------------------------------------------------- calendar

def calendar_tasks(user: AuthUser, start: date, end: date) -> dict:
    """Open and done tasks due (or starting) in [start, end] on boards the person can see: their personal board, team
    boards they own or are on, and anything assigned to them."""
    company_id = company_id_of(user)
    boards = (TaskBoard.objects.for_company(company_id).filter(archived_at__isnull=True)
              .filter(Q(owner_user_id=user.id) | Q(task_board_members__user_id=user.id)).values_list('id', flat=True).distinct())
    qs = (Task.objects.for_company(company_id).filter(archived_at__isnull=True)
          .filter(Q(board_id__in=list(boards)) | Q(task_assignees__user_id=user.id))
          .filter(Q(due_date__range=(start, end)) | Q(start_date__range=(start, end)))
          .distinct().order_by('due_date', 'title')
          .values('id', 'title', 'due_date', 'start_date', 'priority', 'completed_at', 'board_id', board_name=F('board__name')))
    return {'from': start.isoformat(), 'to': end.isoformat(), 'tasks': [plain(r) for r in qs[:500]]}


# ---------------------------------------------------------------- templates

def _template_row(t: dict) -> dict:
    return {'id': str(t['id']), 'boardId': str(t['board_id']) if t['board_id'] else None, 'name': t['name'], 'title': t['title'],
            'description': t['description'], 'priority': t['priority'], 'labels': t['labels'], 'checklist': t['checklist'],
            'subtasks': t['subtasks'], 'recurrence': t['recurrence']}


TEMPLATE_FIELDS = ('id', 'board_id', 'name', 'title', 'description', 'priority', 'labels', 'checklist', 'subtasks', 'recurrence')


def templates(user: AuthUser, board: dict | None) -> list[dict]:
    company_id = company_id_of(user)
    qs = TaskTemplate.objects.for_company(company_id).filter(Q(board__isnull=True) | (Q(board_id=board['id']) if board else Q(pk__in=[])))
    return [_template_row(t) for t in qs.order_by('name').values(*TEMPLATE_FIELDS)]


def save_template(user: AuthUser, board: dict | None, access: str | None, b: dict, template_id: str | None = None) -> dict:
    from hajiri.core.auth import has_role
    company_id = company_id_of(user)
    if board is None and not has_role(user, 'hr'):
        raise ForbiddenError('company-wide templates are set up by HR')
    if board is not None and access not in ('owner', 'hr'):
        raise ForbiddenError('only the board owner sets up its templates')
    fields = {'name': b['name'], 'title': b['title'], 'description': b.get('description') or None, 'priority': b['priority'],
              'labels': b.get('labels') or [], 'checklist': [str(x) for x in b.get('checklist') or [] if str(x).strip()][:50],
              'subtasks': [str(x) for x in b.get('subtasks') or [] if str(x).strip()][:MAX_SUBTASKS],
              'recurrence': {'freq': b['recurrence']['freq'], 'interval': int(b['recurrence'].get('interval') or 1)}
              if b.get('recurrence') else None}
    with transaction.atomic():
        if template_id:
            n = TaskTemplate.objects.for_company(company_id).filter(pk=template_id).update(**fields)
            if not n:
                raise NotFoundError('template not found')
            tid = template_id
        else:
            tid = str(TaskTemplate.objects.create(company_id=company_id, board_id=board['id'] if board else None,
                                                  created_by_id=user.id, **fields).pk)
        audit('update' if template_id else 'create', 'task_template', actor_id=user.id, row_id=tid, after={'name': b['name']})
    return _template_row(TaskTemplate.objects.for_company(company_id).filter(pk=tid).values(*TEMPLATE_FIELDS).get())


def delete_template(user: AuthUser, template_id: str) -> None:
    from hajiri.core.auth import has_role
    company_id = company_id_of(user)
    t = TaskTemplate.objects.for_company(company_id).filter(pk=template_id).values('board_id', 'created_by_id').first()
    if not t:
        raise NotFoundError('template not found')
    if not (has_role(user, 'hr') or str(t['created_by_id']) == str(user.id)):
        raise ForbiddenError('only HR or the person who made it removes a template')
    TaskTemplate.objects.for_company(company_id).filter(pk=template_id).delete()
    audit('delete', 'task_template', actor_id=user.id, row_id=template_id)


def from_template(user: AuthUser, board: dict, template_id: str, body: dict) -> dict:
    """A task (with its checklist and subtasks) from a template, through the boards' own create so its checks apply."""
    from hajiri.tasks.services import create_task
    company_id = company_id_of(user)
    t = TaskTemplate.objects.for_company(company_id).filter(pk=template_id).values(*TEMPLATE_FIELDS).first()
    if not t or (t['board_id'] and str(t['board_id']) != board['id']):
        raise NotFoundError('template not found')
    if t['recurrence'] and not body.get('dueDate'):
        raise BadRequestError('a repeating task needs a due date')
    payload = {'title': body.get('title') or t['title'], 'description': t['description'], 'priority': t['priority'],
               'labels': t['labels'], 'dueDate': body.get('dueDate'), 'assigneeIds': body.get('assigneeIds') or [],
               **({'columnId': body['columnId']} if body.get('columnId') else {}),
               **({'recurrence': t['recurrence']} if t['recurrence'] else {})}
    with transaction.atomic():
        made = create_task(user, board['id'], payload)
        TaskChecklistItem.objects.bulk_create([TaskChecklistItem(task_id=made['id'], text=x, position=i)
                                               for i, x in enumerate(t['checklist'])])
        for s in t['subtasks']:
            create_task(user, board['id'], {'title': s, 'parentId': made['id'], 'assigneeIds': body.get('assigneeIds') or []})
    return made


def subtask_counts(company_id: str, task_ids: list[str]) -> dict[str, dict]:
    rows = (Task.objects.for_company(company_id).filter(parent_id__in=task_ids, archived_at__isnull=True)
            .values('parent_id').annotate(total=Count('id'), done=Count('id', filter=Q(completed_at__isnull=False))))
    return {str(r['parent_id']): {'total': r['total'], 'done': r['done']} for r in rows}


__all__ = ['watch', 'after_comment', 'tell_watchers_done', 'check_links', 'next_occurrence', 'extras', 'log_time',
           'calendar_tasks', 'templates', 'save_template', 'delete_template', 'from_template', 'subtask_counts', 'advance']
