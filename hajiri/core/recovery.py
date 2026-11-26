"""
Account recovery (BRIEF §4.6 and §6.2).

Two ways back into an account whose password is lost, neither of which touches two-step sign-in (resetting that stays
the separate admin action in hajiri.core.auth.admin_reset_two_factor):

- HR or an administrator resets it (`admin_reset_password`), for people without a work e-mail address: a temporary
  password shown once (valid a day; the person must change it at sign-in) or a single-use link shown once (valid a
  day). Either way the old password stops working at once.
- The account holder asks for a link by e-mail (`request_reset_by_email`), only where outgoing mail is configured
  (hajiri.core.mail). The answer is the same whether or not the account exists; the link works once, for 30 minutes.

Who may reset whom (`_refusal`): nobody resets their own password this way; an account holding a group role needs a
group administrator; an account with an administrative or specialist role (ADMIN_ONLY_ROLES) in any company needs an
administrator of that company; HR resets everyone else they can see in the active company; the last administrator who
can sign in is never reset. Refused attempts stay in the audit log.

Every reset: the old password stops working, every session, pending second step and other reset link of the account
ends (auth.revoke_sign_in), the sign-in lockout and the limiter's count for the account are cleared, the reset is
audited without the secret and the owner is told. Tokens and temporary passwords are random; only keyed hashes of the
tokens are stored (crypto.sha256_hex), the temporary password as an ordinary password hash (crypto.hash_password). A
link also dies when the password changes in any other way (it carries a keyed hash of the password hash it was issued
against).

Accounts are sign-in data that span companies, so app_user rows are read by id or e-mail here; what the actor may do
is decided from the active company (`_visible`) and the target's roles in every company (`_facts`).
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Value
from django.db.models.functions import Lower, Now

from . import ratelimit
from .audit import audit
from .auth import AuthUser, _home_left, company_access, has_role, revoke_sign_in
from .clock import now, npt_today
from .crypto import hash_password, password_policy_error, random_token, sha256_hex
from .errors import BadRequestError, ForbiddenError, NotFoundError
from .mail import deliverable, outgoing_mail_configured, send_in_background
from .scoping import as_uuid

SELF_LINK_TTL = timedelta(minutes=30)
ADMIN_LINK_TTL = timedelta(hours=24)
TEMPORARY_PASSWORD_TTL = timedelta(hours=24)

# Roles whose holder only an administrator resets. HR taking over a peer's or a specialist's account could act as the
# second person in the approvals that need a different HR user or an administrator.
ADMIN_ONLY_ROLES = frozenset({'admin', 'hr', 'payroll_admin', 'attendance_admin', 'recruiter', 'executive'})

# Per typed e-mail address (known or not): links asked for beyond this are silently not sent, so nobody can flood a
# mailbox. The per-network limit is in the API (hajiri.integrations.recovery_api).
SELF_REQUEST_LIMITS = ((3, timedelta(hours=1)), (6, timedelta(days=1)))

INVALID_LINK = ('this reset link no longer works: it was used, it expired, or the password changed since. Ask for a '
                'new one')
SELF_RESET = ('you cannot reset your own password here; use Change password, or "Forgot password?" on the sign-in '
              'page')
METHODS = ('temporary', 'link')


class InvalidLink(BadRequestError):
    """A reset link that does not work (unknown, used, revoked, expired or out of date): the API counts these per
    network."""
    default_message = INVALID_LINK

_TEMP_ALPHABET = 'abcdefghjkmnpqrstuvwxyz23456789'   # no i, l, o, 0 or 1: read out or copied from paper without mix-ups


def _m():
    from hajiri.db import models as m
    return m


# ---------------------------------------------------------------- secrets and links

def temporary_password(context=()) -> str:
    """Sixteen random characters in four groups (about 79 bits), easy to read out and to type on a phone."""
    for _ in range(50):
        raw = ''.join(secrets.choice(_TEMP_ALPHABET) for _ in range(16))
        pw = '-'.join(raw[i:i + 4] for i in range(0, 16, 4))
        if password_policy_error(pw, context=context) is None:
            return pw
    raise RuntimeError('could not make a temporary password that passes the password policy')


def fingerprint(password_hash: str) -> str:
    """A keyed hash of a password hash: a reset link stays valid only while the password it was issued against does."""
    return sha256_hex(f'password-reset:{password_hash}')


def _exact_hosts() -> bool:
    return all(h and h != '*' and not h.startswith('.') for h in settings.ALLOWED_HOSTS)


def link_base(request, *, by_email: bool) -> str | None:
    """
    Where reset links point: PUBLIC_URL, else the address this request came to. A link that goes out by e-mail uses
    the request's address only while ALLOWED_HOSTS names every host exactly: with a wildcard a forged Host header could
    point the link at another site, so there is no e-mailed link (None) until PUBLIC_URL is set.
    """
    base = getattr(settings, 'PUBLIC_URL', '')
    if base:
        return base
    if by_email and not _exact_hosts():
        return None
    return request.build_absolute_uri('/').rstrip('/')


def reset_url(base: str, token: str) -> str:
    # The token travels in the fragment: browsers never send it to a server, so it stays out of access logs, proxies
    # and Referer headers; the page posts it in a JSON body.
    return f'{base}/reset-password#token={token}'


def self_service_available(request) -> bool:
    """'Forgot password?' by e-mail: only with outgoing mail configured and a safe address for the link."""
    return outgoing_mail_configured() and link_base(request, by_email=True) is not None


def _issue(user_id, purpose: str, ttl: timedelta, password_hash: str, created_by=None) -> tuple[str, datetime]:
    """A new reset token for the account (the caller holds the transaction); returns it and when it expires."""
    m = _m()
    token = random_token()
    issued = now()
    m.PasswordResetToken.objects.create(user_id=user_id, token_hash=sha256_hex(token), purpose=purpose,
                                        password_fingerprint=fingerprint(password_hash), created_by_id=created_by,
                                        created_at=issued, expires_at=issued + ttl)
    return token, issued + ttl


def _clear_sign_in_limits(u) -> None:
    """The account is reset: the lockout and the limiter's count for it (from every network) go."""
    m = _m()
    m.AppUser.objects.filter(pk=u.pk).update(failed_logins=0, locked_until=None)
    ratelimit.clear(ratelimit.Scope.LOGIN_ACCOUNT, subject=ratelimit.digest('login-account', u.email.strip().lower()))


def _tell_owner(u, title: str, body: str) -> None:
    from hajiri.notifications.service import notify
    notify(company_id=u.company_id and str(u.company_id), user_id=str(u.pk), template='security.password_reset',
           title=title, body=body, channels=('email',) if deliverable(u.email) else (), to_email=u.email)


def _closed(u) -> bool:
    """A leaver who can no longer work in any company (they cannot sign in, so there is nothing to recover)."""
    return _home_left(u, npt_today()) and not company_access(u)[0]


# ---------------------------------------------------------------- the account holder: a link by e-mail

def request_reset_by_email(email: str, base: str) -> None:
    """
    'Forgot password?': e-mail a link to the account with this address, if there is one that may use it. Returns
    nothing either way, and does the same counting for unknown addresses, so the caller answers the same. Not atomic:
    the limiter's counts stay.
    """
    m = _m()
    e = email.strip().lower()
    per_address = ratelimit.digest('reset-account', e)
    if ratelimit.over(ratelimit.Scope.PASSWORD_RESET, per_address, SELF_REQUEST_LIMITS):
        return
    ratelimit.hit(ratelimit.Scope.PASSWORD_RESET, per_address, per_address)
    u = m.AppUser.objects.select_related('employee').filter(email=Lower(Value(e))).first()
    if u is None or u.status != m.AppUser.Status.ACTIVE or not deliverable(u.email) or _closed(u):
        return
    token, expires = _issue_self_link(u)
    url = reset_url(base, token)
    mins = int(SELF_LINK_TTL.total_seconds() // 60)
    body = (f'Hello {u.name},\n\n'
            f'Someone asked to reset the password of your Hajiri account ({u.email}). If it was you, open this link '
            f'within {mins} minutes to choose a new password:\n\n{url}\n\n'
            'The link works once. If you use two-step sign-in, you will still need your code to sign in afterwards.\n\n'
            'If you did not ask for this, ignore this e-mail: your password stays as it is.\n')
    # After the commit, from a background thread: nothing of the link is stored, and the SMTP round trip does not
    # change how long the request takes.
    transaction.on_commit(lambda: send_in_background('Reset your Hajiri password', body, u.email))


@transaction.atomic
def _issue_self_link(u) -> tuple[str, datetime]:
    m = _m()
    # Only the newest link works.
    m.PasswordResetToken.objects.filter(user_id=u.pk, purpose=m.PasswordResetToken.Purpose.SELF, used_at__isnull=True,
                                        revoked_at__isnull=True).update(revoked_at=Now())
    token, expires = _issue(u.pk, m.PasswordResetToken.Purpose.SELF, SELF_LINK_TTL, u.password_hash)
    audit('password_reset_requested', 'app_user', actor_id=None, row_id=str(u.pk), after={'method': 'email'})
    return token, expires


# ---------------------------------------------------------------- using a link

def _open_link(token: str):
    """The link's row if it still works (not used, revoked or expired, issued against the current password, for an
    active account that can sign in somewhere), else None."""
    m = _m()
    if not token or len(token) > 200:
        return None
    row = (m.PasswordResetToken.objects.select_related('user__employee')
           .filter(token_hash=sha256_hex(token), used_at__isnull=True, revoked_at__isnull=True, expires_at__gt=Now())
           .first())
    if row is None:
        return None
    u = row.user
    if u.status != m.AppUser.Status.ACTIVE or row.password_fingerprint != fingerprint(u.password_hash) or _closed(u):
        return None
    return row


def check_link(token: str) -> dict:
    """What the reset page shows before the new password is typed: the sign-in address and when the link expires."""
    row = _open_link(token)
    if row is None:
        raise InvalidLink()
    return {'email': row.user.email, 'expiresAt': row.expires_at}


def reset_with_link(token: str, new_password: str, pepper: str | None = None) -> str:
    """
    Choose a new password with a reset link. The link is used up, every session, pending second step and other link
    of the account ends, and the person then signs in as usual (with two-step sign-in if it is on: no session is
    opened here). Returns the account id. Not atomic as a whole: the caller counts a bad link.
    """
    row = _open_link(token)
    if row is None:
        raise InvalidLink()
    u = row.user
    err = password_policy_error(new_password, context=(u.email, u.name))
    if err:
        raise BadRequestError(err)
    new_hash = hash_password(new_password, pepper)   # before the transaction: scrypt holds no locks
    _use_link(row, u, new_hash)
    return str(u.pk)


@transaction.atomic
def _use_link(row, u, new_hash: str) -> None:
    m = _m()
    # Used once: a parallel request with the same link, or a password changed since the check, finds nothing to update.
    if (m.PasswordResetToken.objects.filter(pk=row.pk, used_at__isnull=True, revoked_at__isnull=True, expires_at__gt=Now())
            .update(used_at=Now())) == 0:
        raise InvalidLink()
    if (m.AppUser.objects.filter(pk=u.pk, password_hash=u.password_hash, status=m.AppUser.Status.ACTIVE)
            .update(password_hash=new_hash, must_change_password=False, password_expires_at=None)) == 0:
        raise InvalidLink()
    revoke_sign_in(u.pk)
    _clear_sign_in_limits(u)
    by_email = row.purpose == m.PasswordResetToken.Purpose.SELF
    audit('password_reset', 'app_user', actor_id=str(u.pk), row_id=str(u.pk),
          after={'method': 'email' if by_email else 'link', **({} if by_email else {'issuedBy': str(row.created_by_id)})})
    _tell_owner(u, 'Your password was changed',
                f'The password of your Hajiri account ({u.email}) was changed with a reset link, and every device was '
                'signed out. If this was not you, tell your HR team or administrator straight away.')


# ---------------------------------------------------------------- HR or an administrator

@dataclass
class _Target:
    """What decides who may reset an account: its roles in every company and its group roles."""
    id: str
    name: str
    email: str
    status: str
    roles_by_company: dict[str, list[str]] = field(default_factory=dict)
    group_roles: dict[str, list[str]] = field(default_factory=dict)


def _facts(user_ids) -> dict[str, _Target]:
    """The _Target of each account (three queries for any number of accounts)."""
    m = _m()
    ids = [as_uuid(i) for i in user_ids]
    out = {str(i): _Target(str(i), name, email, status, {str(c): list(r or [])} if c else {})
           for i, name, email, status, c, r in m.AppUser.objects.filter(pk__in=ids)
           .values_list('id', 'name', 'email', 'status', 'company_id', 'roles')}
    for uid, cid, roles in (m.CompanyMembership.objects.filter(user_id__in=ids, status=m.CompanyMembership.Status.ACTIVE)
                            .values_list('user_id', 'company_id', 'roles')):
        if str(uid) in out:
            out[str(uid)].roles_by_company.setdefault(str(cid), []).extend(roles or [])
    for uid, gid, roles in m.GroupMember.objects.filter(user_id__in=ids).values_list('user_id', 'group_id', 'roles'):
        if str(uid) in out and roles:
            out[str(uid)].group_roles[str(gid)] = list(roles)
    return out


@dataclass(frozen=True)
class _Powers:
    admin_in: frozenset[str]          # companies where the actor is an administrator
    group_admin_in: frozenset[str]    # groups where the actor is a group administrator


def _powers(actor: AuthUser) -> _Powers:
    from .companies import my_companies
    groups = {actor.group_id} if actor.group_id and 'group_admin' in actor.group_roles else set()
    return _Powers(frozenset(c.id for c in my_companies(actor) if 'admin' in c.roles), frozenset(groups))


def _refusal(actor: AuthUser, powers: _Powers, t: _Target) -> str | None:
    """Why the actor may not reset this account's password, or None."""
    if t.id == str(actor.id):
        return SELF_RESET
    if any(g not in powers.group_admin_in for g in t.group_roles):
        return f'{t.name} holds a group role: only a group administrator can reset their password'
    if any(ADMIN_ONLY_ROLES & set(roles) and cid not in powers.admin_in for cid, roles in t.roles_by_company.items()):
        return (f'{t.name} has administrator, HR or specialist rights: only an administrator of each company where '
                'they have them can reset their password')
    return None


def _visible(actor: AuthUser, uid) -> tuple[bool, bool]:
    """(the account works in the actor's active company, as a home account or a member; it is enabled there)."""
    m = _m()
    home = m.AppUser.objects.home_of(actor.company_id).filter(pk=uid).values_list('status', flat=True).first()
    if home is not None:
        return True, home == m.AppUser.Status.ACTIVE
    member = (m.CompanyMembership.objects.for_company(actor.company_id).filter(user_id=uid)
              .values_list('status', 'user__status').first())
    if member is None:
        return False, False
    return True, member == (m.CompanyMembership.Status.ACTIVE, m.AppUser.Status.ACTIVE)


def resettable_ids(actor: AuthUser, user_ids) -> set[str]:
    """Which of these accounts (shown on the Users page of the active company) the actor may reset: the same rules
    as admin_reset_password, for every row at once. Disabled accounts are left out."""
    if actor.must_change_password or not has_role(actor, 'hr'):
        return set()
    powers = _powers(actor)
    return {uid for uid, t in _facts(user_ids).items()
            if t.status == 'active' and _refusal(actor, powers, t) is None}


def admin_reset_password(actor: AuthUser, target_id, *, method: str, reason: str, base: str,
                         pepper: str | None = None) -> dict:
    """
    HR or an administrator resets someone's password, for a person who lost it and has no e-mail to reset it with.
    `method` 'temporary': a temporary password, shown once in the answer, which opens one session within
    TEMPORARY_PASSWORD_TTL, where it must be changed (auth._start_session uses it up). 'link': a single-use link, shown once, that lets the person choose their own password
    within ADMIN_LINK_TTL (the old password stops working at once; until the link is used nobody can sign in).
    Two-step sign-in is untouched: whoever signs in next still needs the second step. Refusals are checked outside
    the transaction so that they stay in the audit log.
    """
    from .users import _require, admins_who_could_sign_in, refuse_unless_group_admin
    _require(actor, 'hr')
    if method not in METHODS:
        raise BadRequestError(f'method must be one of {", ".join(METHODS)}')
    uid = as_uuid(target_id)
    from .auth import assert_not_owner_target
    assert_not_owner_target(uid)        # an owner (support) account is never reset through the app
    if str(uid) == str(actor.id):
        raise BadRequestError(SELF_RESET)
    seen, enabled = _visible(actor, uid)
    if not seen:
        raise NotFoundError('user not found')
    # A group-role holder: the refusal (audited, and the group administrators are told).
    refuse_unless_group_admin(actor, uid, 'reset their password')
    t = _facts([uid])[str(uid)]
    why = _refusal(actor, _powers(actor), t)
    if why:
        audit('refused', 'app_user', actor_id=actor.id, row_id=str(uid),
              after={'attempt': 'reset their password', 'companyId': actor.company_id})
        raise ForbiddenError(why)
    if not enabled:
        raise BadRequestError(f'{t.name}\'s account is disabled; enable it before resetting the password')
    for cid, roles in t.roles_by_company.items():
        if 'admin' in roles and admins_who_could_sign_in(cid, exclude_user=uid) == 0:
            raise BadRequestError(f'{t.name} is the last administrator who can sign in; add another administrator first')
    return _apply_admin_reset(actor, uid, method, reason, base, pepper)


@transaction.atomic
def _apply_admin_reset(actor: AuthUser, uid, method: str, reason: str, base: str, pepper: str | None) -> dict:
    m = _m()
    u = m.AppUser.objects.select_for_update().get(pk=uid)
    if method == 'temporary':
        secret = temporary_password(context=(u.email, u.name))
        expires = now() + TEMPORARY_PASSWORD_TTL
        m.AppUser.objects.filter(pk=uid).update(password_hash=hash_password(secret, pepper), must_change_password=True,
                                                password_expires_at=expires)
        revoke_sign_in(uid)
        out = {'method': method, 'temporaryPassword': secret, 'expiresAt': expires}
    else:
        # A password nobody knows (an ordinary hash of a random secret, so signing in with the old one takes as long
        # as any wrong password); the link lets the person choose theirs.
        unusable = hash_password(random_token(), pepper)
        m.AppUser.objects.filter(pk=uid).update(password_hash=unusable, must_change_password=False,
                                                password_expires_at=None)
        revoke_sign_in(uid)
        token, expires = _issue(uid, m.PasswordResetToken.Purpose.ADMIN, ADMIN_LINK_TTL, unusable, created_by=actor.id)
        out = {'method': method, 'resetUrl': reset_url(base, token), 'expiresAt': expires}
    _clear_sign_in_limits(u)
    audit('password_reset', 'app_user', actor_id=actor.id, row_id=str(uid),
          after={'method': method, 'reason': reason, 'companyId': actor.company_id})
    _tell_owner(u, 'Your password was reset',
                f'{actor.name or actor.email} reset the password of your Hajiri account ({u.email}) and every device was '
                'signed out. Use the temporary password or the link they give you. If you did not ask for this, tell '
                'your HR team or administrator straight away.')
    return {**out, 'user': {'id': str(u.pk), 'name': u.name, 'email': u.email}}
