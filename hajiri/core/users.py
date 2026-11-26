"""
Account administration. The pages that call
these check the role first (list: hr; create and update: admin), as the routes did; the rules here repeat the checks
so a caller cannot skip them.

Users of a company are the accounts whose home company it is plus the people of the group who were given access to
it (company_membership). For those, roles, status and employee link are the membership's, so changing them here never
touches what the person is in their own company. People with a group role (group_member) act in every company of
the group with the roles it gives (group_hr: hr, ...); `company_users`, `company_roles` and `user_ids_with_role`
count them, the Users page does not list them (group roles are managed on the group pages).
"""
from __future__ import annotations

from django.db import transaction
from django.db.models import ExpressionWrapper, Q, Value
from django.db.models.functions import Lower
from django.db import models
from rest_framework import serializers

from .audit import audit
from .collation import collate_key
from .auth import GROUP_ROLE_GRANTS, ROLES, AuthUser, _merge_roles, create_user, has_role
from .crypto import hash_password, password_policy_error
from .errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from .scoping import as_uuid
from .validation import validate


class CreateUserIn(serializers.Serializer):
    email = serializers.EmailField(max_length=200, trim_whitespace=False)
    name = serializers.CharField(min_length=1, max_length=120)
    password = serializers.CharField(max_length=256, trim_whitespace=False, allow_blank=True)
    roles = serializers.ListField(child=serializers.ChoiceField(ROLES), min_length=1)
    employeeId = serializers.UUIDField(required=False)


class UpdateUserIn(serializers.Serializer):
    roles = serializers.ListField(child=serializers.ChoiceField(ROLES), min_length=1, required=False)
    status = serializers.ChoiceField(('active', 'disabled'), required=False)
    employeeId = serializers.UUIDField(required=False, allow_null=True)


def _m():
    from hajiri.db import models as m
    return m


def _plain(data: dict) -> dict:
    """Validated data as the TS body had it (UUIDs as strings), for audit entries and callers."""
    return {k: (str(v) if hasattr(v, 'hex') else v) for k, v in data.items()}


def _require(user: AuthUser, role: str) -> None:
    if user.must_change_password:
        raise ForbiddenError('password change required')
    if not has_role(user, role):
        raise ForbiddenError(f'requires role {role}')


def assert_employee_in_company(employee_id: str | None, company_id: str | None) -> None:
    """A user can only be linked to an employee of the same company."""
    if employee_id and not _m().Employee.objects.for_company(company_id).filter(pk=as_uuid(employee_id)).exists():
        raise NotFoundError('employee not found')


def assert_employee_not_linked(employee_id: str | None, user_id=None) -> None:
    """One sign-in per employee record (app_user.employee_id is unique): a clear 409 instead of an integrity error."""
    if employee_id and _m().AppUser.objects.filter(employee_id=as_uuid(employee_id)).exclude(pk=user_id).exists():
        raise ConflictError('this employee record is already linked to another sign-in')


def list_users(actor: AuthUser) -> list[dict]:
    """Everyone who can sign in to the actor's company: its own accounts, then people of the group with access
    (`membership: True`, with their roles here and their home company's name)."""
    _require(actor, 'hr')
    m = _m()
    cols = ('id', 'employee_id', 'email', 'name', 'roles', 'status', 'last_login_at', 'created_at', 'two_factor')
    own = list(m.AppUser.objects.home_of(actor.company_id)
               .annotate(two_factor=ExpressionWrapper(Q(totp_enabled_at__isnull=False), output_field=models.BooleanField()))
               .order_by('created_at').values(*cols))
    for r in own:
        r['membership'] = False
    members = (m.CompanyMembership.objects.for_company(actor.company_id).select_related('user__company')
               .order_by('created_at'))
    for ms in members:
        u = ms.user
        own.append({'id': u.id, 'employee_id': ms.employee_id, 'email': u.email, 'name': u.name, 'roles': list(ms.roles),
                    'status': ms.status if u.status == 'active' else u.status, 'last_login_at': u.last_login_at,
                    'created_at': ms.created_at, 'two_factor': u.totp_enabled_at is not None, 'membership': True,
                    'home_company': u.company.name_en if u.company_id else None})
    # Whether the actor may reset each password (hajiri.core.recovery decides; the reset repeats the check).
    from .recovery import resettable_ids
    allowed = resettable_ids(actor, [r['id'] for r in own])
    for r in own:
        r['can_reset_password'] = str(r['id']) in allowed
    return own


@transaction.atomic
def admin_create_user(actor: AuthUser, body: dict, pepper: str | None = None) -> AuthUser:
    """New account with a temporary password the person must change at first sign-in."""
    _require(actor, 'admin')
    b = _plain(validate(CreateUserIn, body))
    assert_employee_in_company(b.get('employeeId'), actor.company_id)
    assert_employee_not_linked(b.get('employeeId'))
    err = password_policy_error(b['password'], context=(b['email'], b['name']))
    if err:
        raise BadRequestError(err)
    return create_user(company_id=actor.company_id, employee_id=b.get('employeeId'), email=b['email'], name=b['name'],
                       password=b['password'], roles=b['roles'], must_change_password=True, actor_id=actor.id,
                       pepper=pepper)


def _active_admins_other_than(company_id: str, user_id) -> int:
    m = _m()
    home = (m.AppUser.objects.home_of(company_id).filter(status='active', roles__contains=['admin'])
            .exclude(pk=user_id).count())
    members = (m.CompanyMembership.objects.for_company(company_id)
               .filter(status='active', roles__contains=['admin'], user__status='active').exclude(user_id=user_id).count())
    group_admins = sum(1 for uid, roles, _u in group_role_holders(company_id) if 'admin' in roles and str(uid) != str(user_id))
    return home + members + group_admins


def group_role_holders(company_id) -> list[tuple]:
    """(user_id, company roles given here, AppUser) for active people with a group role in the company's group whose
    home employee (if any) has not left."""
    from .clock import npt_today
    m = _m()
    rows = (m.GroupMember.objects.filter(group__companies=company_id, user__status='active')
            .exclude(user__employee__exit_date__lt=npt_today()).select_related('user'))
    out = []
    for gm in rows:
        granted = _merge_roles([], {GROUP_ROLE_GRANTS[r] for r in gm.roles if r in GROUP_ROLE_GRANTS})
        if granted:
            out.append((gm.user_id, granted, gm.user))
    return out


def group_roles_of(company_id: str, user_id) -> list[str]:
    """The group roles (group_admin, group_hr, ...) a person holds in the group the company belongs to."""
    m = _m()
    return list(m.GroupMember.objects.filter(user_id=as_uuid(user_id), group__companies=company_id)
                .values_list('roles', flat=True).first() or [])


def group_admin_ids(company_id: str) -> list[str]:
    """Active group administrators of the company's group."""
    m = _m()
    return [str(uid) for uid, roles in m.GroupMember.objects.filter(group__companies=company_id, user__status='active')
            .values_list('user_id', 'roles') if 'group_admin' in (roles or [])]


def refuse_unless_group_admin(actor: AuthUser, target_id, what: str) -> None:
    """
    Someone holding a group role works in every company of the group, so only a group administrator resets
    their two-step sign-in, disables them or changes their roles; a company administrator cannot, even when the
    account's home is their company. Call OUTSIDE a transaction: the refused attempt stays in the audit log and the
    group administrators are told.
    """
    from .companies import is_group_admin
    roles = group_roles_of(actor.company_id, target_id)
    if not roles or is_group_admin(actor):
        return
    from hajiri.notifications.service import notify
    m = _m()
    name = m.AppUser.objects.filter(pk=as_uuid(target_id)).values_list('name', flat=True).first() or 'a user'
    audit('refused', 'app_user', actor_id=actor.id, row_id=str(target_id),
          after={'attempt': what, 'groupRoles': roles, 'companyId': actor.company_id})
    for uid in group_admin_ids(actor.company_id):
        if uid != actor.id:
            notify(company_id=actor.company_id, user_id=uid, template='security.group_account_protected',
                   title='Change to a group account blocked',
                   body=f'{actor.name or actor.email} tried to {what} for {name}, who holds a group role. Only a group administrator can.',
                   payload={'userId': str(target_id), 'attempt': what})
    raise ForbiddenError(f'{name} holds a group role ({", ".join(roles)}): only a group administrator can {what}')


def admins_who_could_sign_in(company_id: str, exclude_user=None) -> int:
    """Active administrators of the company (home accounts, members, group admins) other than `exclude_user` whose
    employee record, if any, has not left: the people who can still sign in and run the company."""
    from .clock import npt_today
    m = _m()
    today = npt_today()
    left = Q(employee__exit_date__lt=today)
    home = (m.AppUser.objects.home_of(company_id).filter(status='active', roles__contains=['admin']).exclude(left)
            .exclude(pk=exclude_user).count())
    members = (m.CompanyMembership.objects.for_company(company_id)
               .filter(status='active', roles__contains=['admin'], user__status='active').exclude(employee__exit_date__lt=today)
               .exclude(user_id=exclude_user).count())
    group_admins = sum(1 for uid, roles, _u in group_role_holders(company_id) if 'admin' in roles and str(uid) != str(exclude_user))
    return home + members + group_admins


def _actor_powers(company_id: str, actor) -> tuple[bool, bool]:
    """(is an administrator in the company, is a group administrator of its group) for a signed-in user or a user id."""
    from .companies import is_group_admin
    if isinstance(actor, AuthUser):
        return has_role(actor, 'admin'), is_group_admin(actor)
    return 'admin' in (company_roles(company_id, actor) or []), 'group_admin' in group_roles_of(company_id, actor)


def assert_may_close_account(actor, company_id: str, employee_id, exit_date, *, holder_asked: bool = False) -> None:
    """
    An exit date closes the sign-in of the account linked to the employee once it has passed. HR may set it
    for anyone, but closing an administrator's account needs an administrator, closing a group-role holder's needs a
    group administrator, and the last administrator who can still sign in is never closed. Applies wherever an exit
    date is set: the employee form, separations, recorded and accepted exits (resignations, probation and disciplinary
    terminations) and a changed last working day. `actor` is the signed-in user or a user id; None (a scheduled job
    applying what was checked when it was recorded) is not checked. `holder_asked`: the account holder asked to leave
    (their own resignation, accepted by whoever approves it), so only the last-administrator rule applies.
    """
    if not exit_date or not employee_id or actor is None:
        return
    m = _m()
    eid = as_uuid(employee_id)
    is_admin, is_gadmin = (True, True) if holder_asked else _actor_powers(company_id, actor)
    linked = list(m.AppUser.objects.filter(employee_id=eid, status='active').values_list('id', 'roles', 'name'))
    linked += [(uid, roles, name) for uid, roles, name in m.CompanyMembership.objects.filter(employee_id=eid, status='active')
               .values_list('user_id', 'roles', 'user__name')]
    for uid, roles, name in linked:
        if group_roles_of(company_id, uid) and not is_gadmin:
            raise ForbiddenError(f'{name} holds a group role: only a group administrator can set an exit date that closes their account')
        if 'admin' in (roles or []):
            if not is_admin:
                raise ForbiddenError(f"{name}'s account is an administrator's: only an administrator can set an exit date that closes it")
            if admins_who_could_sign_in(company_id, exclude_user=uid) == 0:
                raise BadRequestError(f'{name} is the last administrator who can sign in; add another administrator first')


def admin_update_user(actor: AuthUser, user_id: str, body: dict) -> dict:
    """Roles, status and employee link. Nobody disables or demotes themselves, and the last active admin stays; a
    group-role holder is changed by a group administrator only (refused before the change's transaction, so the
    attempt is kept in the audit log)."""
    _require(actor, 'admin')
    refuse_unless_group_admin(actor, user_id, 'change their account')
    return _admin_update_user(actor, user_id, body)


@transaction.atomic
def _admin_update_user(actor: AuthUser, user_id: str, body: dict) -> dict:
    _require(actor, 'admin')
    m = _m()
    b = _plain(validate(UpdateUserIn, body, partial=True))
    if str(user_id) == actor.id and (b.get('status') == 'disabled' or ('roles' in b and 'admin' not in b['roles'])):
        raise BadRequestError('you cannot disable your own account or remove your own admin role')
    assert_employee_in_company(b.get('employeeId'), actor.company_id)
    uid = as_uuid(user_id)
    target = m.AppUser.objects.home_of(actor.company_id).filter(pk=uid).values('roles', 'status').first()
    membership = None
    if target is None:
        membership = m.CompanyMembership.objects.for_company(actor.company_id).filter(user_id=uid).first()
        if membership is None:
            raise NotFoundError('user not found')
        target = {'roles': list(membership.roles), 'status': membership.status}
    loses_admin = ('admin' in target['roles'] and target['status'] == 'active'
                   and (('roles' in b and 'admin' not in b['roles']) or b.get('status') == 'disabled'))
    if loses_admin and _active_admins_other_than(actor.company_id, uid) == 0:
        raise BadRequestError('this is the last active admin; add another admin first')
    changes = {k: v for k, v in (('roles', b.get('roles')), ('status', b.get('status'))) if v is not None}
    if 'employeeId' in b:
        changes['employee_id'] = b['employeeId']
    if membership is None:
        assert_employee_not_linked(b.get('employeeId'), uid)
        m.AppUser.objects.filter(pk=uid, company_id=actor.company_id).update(**changes)
        r = m.AppUser.objects.filter(pk=uid).values('id', 'email', 'name', 'roles', 'status', 'employee_id').first()
        if b.get('status') == 'disabled':
            m.Session.objects.filter(user_id=uid, revoked_at__isnull=True).update(revoked_at=models.functions.Now())
    else:
        m.CompanyMembership.objects.filter(user_id=uid, company_id=actor.company_id).update(**changes)
        u = m.AppUser.objects.filter(pk=uid).values('id', 'email', 'name').first()
        ms = m.CompanyMembership.objects.filter(user_id=uid, company_id=actor.company_id).values('roles', 'status', 'employee_id').first()
        r = {**u, **ms}
        if b.get('status') == 'disabled':
            # Access to this company ends; sessions working in it fall back to the person's home company.
            m.Session.objects.filter(user_id=uid, active_company_id=actor.company_id).update(active_company=None)
    audit('update', 'company_membership' if membership else 'app_user', actor_id=actor.id, row_id=str(user_id),
          before=target, after=b)
    return r


@transaction.atomic
def reset_password(email: str, password: str, pepper: str | None = None) -> str:
    """CLI reset (the operator's break-glass): new password, lockout cleared, every session, pending second step and
    reset link of the account ended, audited without the password. Two-step sign-in stays as it is. Returns the user
    id."""
    from .auth import revoke_sign_in
    err = password_policy_error(password, context=(email,))
    if err:
        raise BadRequestError(err)
    m = _m()
    uid = m.AppUser.objects.filter(email=Lower(Value(email))).values_list('id', flat=True).first()
    if uid is None:
        raise NotFoundError('user not found')
    m.AppUser.objects.filter(pk=uid).update(password_hash=hash_password(password, pepper), failed_logins=0, locked_until=None,
                                            password_expires_at=None)
    revoke_sign_in(uid)
    # The sign-in limiter's count for this account, from every network, goes too.
    from . import ratelimit
    ratelimit.clear(ratelimit.Scope.LOGIN_ACCOUNT, subject=ratelimit.digest('login-account', email.strip().lower()))
    audit('password_reset', 'app_user', actor_id=None, row_id=str(uid), after={'method': 'command_line'})
    return str(uid)


# ---------------------------------------------------------------- people of a company (home accounts and members)

def company_users(company_id: str, *, active_only: bool = True) -> list[dict]:
    """Everyone who can act in a company, with their roles THERE: home accounts (app_user.roles) and members of the
    group with access (company_membership.roles). [{id, name, email, roles, status, employee_id, membership}],
    ordered by name (collation order, like the TS lists' ORDER BY name)."""
    m = _m()
    home = m.AppUser.objects.home_of(company_id)
    if active_only:
        home = home.filter(status='active')
    out = [{**r, 'membership': False} for r in home.values('id', 'name', 'email', 'roles', 'status', 'employee_id')]
    members = m.CompanyMembership.objects.for_company(company_id).select_related('user')
    if active_only:
        members = members.filter(status='active', user__status='active')
    for ms in members:
        out.append({'id': ms.user_id, 'name': ms.user.name, 'email': ms.user.email, 'roles': list(ms.roles),
                    'status': ms.status, 'employee_id': ms.employee_id, 'membership': True})
    by_id = {str(r['id']): r for r in out}
    for uid, granted, u in group_role_holders(company_id):
        r = by_id.get(str(uid))
        if r is not None:
            if r['status'] == 'active':
                r['roles'] = _merge_roles(r['roles'], granted)
        else:
            out.append({'id': uid, 'name': u.name, 'email': u.email, 'roles': granted, 'status': 'active',
                        'employee_id': None, 'membership': True, 'via_group': True})
    out.sort(key=lambda r: collate_key(r['name']))
    return out


def company_roles(company_id: str, user_id) -> list[str] | None:
    """The roles an ACTIVE user has in a company (home or membership), or None when they cannot act there."""
    m = _m()
    try:
        uid = as_uuid(user_id)
    except BadRequestError:
        return None
    roles = (m.AppUser.objects.home_of(company_id).filter(pk=uid, status='active').values_list('roles', flat=True).first())
    if roles is None:
        roles = (m.CompanyMembership.objects.for_company(company_id).filter(user_id=uid, status='active', user__status='active')
                 .values_list('roles', flat=True).first())
    granted = next((g for u, g, _ in group_role_holders(company_id) if u == uid), None)
    if granted is not None:
        return _merge_roles(list(roles or []), set(granted))
    return list(roles) if roles is not None else None


def user_ids_with_role(company_id: str, role: str) -> list[str]:
    """Active users holding a role in a company (admins always included), members of the group with access too; the
    multi-company version of notifications.user_ids_with_role."""
    return [str(r['id']) for r in company_users(company_id) if role in r['roles'] or 'admin' in r['roles']]
