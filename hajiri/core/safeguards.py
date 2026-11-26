"""
The four-eyes safeguards a company can switch, and who may change them.

- `payroll.policy.separateApprover`: whoever prepared a pay run (created it, calculated it, overrode its pre-flight
  check, added inputs to it or reviewed it) cannot approve it.
- `people.policy.makerChecker`: HR's own changes to bank and ID details, new salaries and job or status changes
  (promotion, transfer, separation, ...) wait until a different HR user approves them.
- `security.policy.require2faRoles`: the roles that must use two-step sign-in.

The two four-eyes switches are on for a new company (and for a company that never saved the setting). Only an
administrator changes any of the three. Switching a four-eyes control off, or no longer requiring two-step sign-in for
a role, needs a reason of at least 10 characters; the change and the reason go in the audit log of the setting and
every other administrator of the company is notified.

When a four-eyes control is on but nobody else could act, the refusal says so and what to do (add another HR user,
or ask an administrator to switch the control off with a reason) instead of failing silently.
"""
from __future__ import annotations

from collections.abc import Mapping

from .auth import AuthUser, has_role
from .errors import BadRequestError, ForbiddenError

MIN_REASON = 10

# setting key -> {field: label}; the boolean four-eyes switches.
SWITCHES: dict[str, dict[str, str]] = {
    'payroll.policy': {'separateApprover': 'A different HR user approves pay runs'},
    'people.policy': {'makerChecker': 'Second HR approval for bank, ID, salary and job changes'},
}
TWO_FACTOR_KEY = 'security.policy'
TWO_FACTOR_LABEL = 'Two-step sign-in requirement'
KEYS = frozenset({*SWITCHES, TWO_FACTOR_KEY})

# Where an administrator finds each switch in the app (used in the actionable refusals).
WHERE = {
    'separateApprover': "'A different HR user approves' in Settings > Company & rules > Payroll",
    'makerChecker': "'Second HR approval for bank, ID, salary and job changes' in Employees > Org structure",
}


def switch_on(value: Mapping | None, field: str) -> bool:
    """A four-eyes switch is on unless it was explicitly saved as off."""
    return not (isinstance(value, Mapping) and value.get(field) is False)


def pop_reason(body):
    """The body without its 'reason' (a safeguard change's justification is not part of the stored setting)."""
    if isinstance(body, Mapping) and 'reason' in body:
        body = dict(body)
        reason = body.pop('reason')
        return body, (reason.strip() if isinstance(reason, str) else None)
    return body, None


def changes(key: str, before: Mapping | None, after: Mapping) -> tuple[list[dict], list[str]]:
    """([{'field', 'label', 'from', 'to'}], [labels of what is weakened]) between two values of a setting."""
    out: list[dict] = []
    weakened: list[str] = []
    for field, label in SWITCHES.get(key, {}).items():
        was, now = switch_on(before, field), switch_on(after, field)
        if was != now:
            out.append({'field': field, 'label': label, 'from': was, 'to': now})
            if was and not now:
                weakened.append(label)
    if key == TWO_FACTOR_KEY:
        was = list((before or {}).get('require2faRoles') or [])
        now = list(after.get('require2faRoles') or [])
        if set(was) != set(now):
            out.append({'field': 'require2faRoles', 'label': TWO_FACTOR_LABEL, 'from': was, 'to': now})
            dropped = [r for r in was if r not in now]
            if dropped:
                weakened.append(f"{TWO_FACTOR_LABEL} for {', '.join(dropped)}")
    return out, weakened


def check_change(user: AuthUser, key: str, before: Mapping | None, after: Mapping, reason: str | None) -> dict | None:
    """
    Refuse a safeguard change by anyone but an administrator, and a weakening without a reason. Returns what the
    audit entry records ({'safeguards': [...], 'reason': ...}) when something changes, else None. `security.policy`
    is administrator-only as a whole.
    """
    if key not in KEYS:
        return None
    changed, weakened = changes(key, before, after)
    if key == TWO_FACTOR_KEY and dict(before or {}) != dict(after) and not has_role(user, 'admin'):
        raise ForbiddenError('only an administrator can change the sign-in security settings')
    if not changed:
        return None
    if not has_role(user, 'admin'):
        raise ForbiddenError(f"only an administrator can change '{changed[0]['label']}'")
    if weakened and (not reason or len(reason) < MIN_REASON):
        raise BadRequestError(f"give a reason of at least {MIN_REASON} characters for switching off '{weakened[0]}'; "
                              'it is recorded and sent to the other administrators')
    return {'safeguards': changed, 'weakened': weakened, 'reason': reason if weakened else (reason or None)}


def notify_admins(company_id: str, actor: AuthUser, key: str, change: dict | None) -> int:
    """Tell every other administrator of the company that a safeguard changed (and why, when one was switched off)."""
    if not change:
        return 0
    from hajiri.notifications.service import notify, user_ids_with_role
    weakened = change.get('weakened') or []
    labels = ', '.join(c['label'] for c in change['safeguards'])
    if weakened:
        title = 'Safeguard switched off'
        body = f"{actor.name or actor.email} switched off {', '.join(weakened)}. Reason: {change.get('reason')}"
    else:
        title = 'Safeguard changed'
        body = f'{actor.name or actor.email} changed {labels}.'
    sent = 0
    for uid in user_ids_with_role(company_id, 'admin'):
        if uid == actor.id:
            continue
        notify(company_id=company_id, user_id=uid, template='settings.safeguard_changed', title=title, body=body,
               payload={'key': key, 'fields': [c['field'] for c in change['safeguards']], 'weakened': bool(weakened)})
        sent += 1
    return sent


def notify_copied(company_id: str, actor: AuthUser, key: str, before: Mapping | None, after: Mapping, source: str) -> int:
    """A group administrator copied a policy section over a company's own: its administrators hear about any safeguard
    that changed with it (group_admin.policies.apply)."""
    changed, weakened = changes(key, before, after)
    if not changed:
        return 0
    return notify_admins(company_id, actor, key, {'safeguards': changed, 'weakened': weakened,
                                                  'reason': f'copied from {source} by a group administrator'})


def no_one_else(control: str, what: str) -> str:
    """The actionable refusal when a four-eyes control is on and nobody else could act."""
    return (f'nobody else can {what}: add another HR user (or administrator) who can, or ask an administrator to switch '
            f'off {WHERE[control]} and give a reason')
