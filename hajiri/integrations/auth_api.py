"""
JSON sign-in: the /api/v1/auth endpoints the web app and Bearer-token integrations use. Same rules as
2:

- Sign-in accepts JSON only, and a browser request must come from this site or a trusted origin.
- Failed sign-ins are counted in the shared limiter (hajiri.core.ratelimit) under the client address behind trusted
  proxies (hajiri.core.net): 30 per network in 15 minutes answer 429 for everyone there; after 10 in 15 minutes (30 in
  a day) for one account from one network, that network gets the wrong-password answer even for the right password.
 The password is still checked, so the time taken tells nothing. The second step counts
  against the same per-account limit.
- Signed-in actions that re-check the password or a two-step code (password change, new recovery codes, turning
  two-step sign-in off) allow 10 wrong answers in 15 minutes and 30 in a day per account, then answer 429: a stolen
  session cannot be used to guess the password or the codes.
- The session is the HttpOnly cookie. The token is in the body only for a client that asks for it with
  `"returnToken": true` and is not a browser.
- Two-step sign-in takes two calls.
"""
from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from hajiri.core import auth, ratelimit, users
from hajiri.core.api import (  # noqa: F401
    CSRF_REFUSED, HasRole, IsSignedIn, SameOriginAuthentication, SignedInAnyState, same_origin, sign_in_origin_ok,
)
from hajiri.core.crypto import password_policy_error
from hajiri.core.errors import BadRequestError, ForbiddenError, HttpError, TooManyRequestsError
from hajiri.core.net import client_address, client_network
from hajiri.core.validation import parse_uuid, validate

# Failed sign-ins per client network (every account) before 429, and per account from one network before the
# account is refused there like a wrong password (a back-off: 10 in 15 minutes, 30 in a day).
MAX_FAILURES_PER_IP = 30
ADDRESS_WINDOW = timedelta(minutes=15)
ACCOUNT_LIMITS = ((10, timedelta(minutes=15)), (30, timedelta(days=1)))
THROTTLED = 'too many failed sign-in attempts; try again in 15 minutes'
# Wrong current passwords and codes while signed in, per account.
REAUTH_LIMITS = ((10, timedelta(minutes=15)), (30, timedelta(days=1)))
REAUTH_THROTTLED = 'too many wrong attempts; wait 15 minutes and try again'
# Wrong second-step codes per account over every network. Only someone who holds the password reaches that
# step, so this cap cannot be used to lock out an owner whose password is safe; without it the per-network limit and the
# 15-minute pause let a password holder guess about 960 codes a day from network after network.
SECOND_STEP_LIMITS = ((20, timedelta(days=1)),)


def reset_throttle() -> None:
    """Kept for the test fixtures: the counters live in rate_limit_event now, and each test's transaction rolls its
    rows back."""


def _ip(request) -> str:
    return client_address(request)


def _meta(request) -> auth.SessionMeta:
    return auth.SessionMeta(ip=_ip(request), user_agent=request.headers.get('User-Agent', ''))


def _address_bucket(request) -> str:
    return ratelimit.digest('login-address', client_network(_ip(request)))


def _account_buckets(request, email: str) -> tuple[str, str]:
    """(bucket, subject) of one account (the e-mail as typed, case-folded; known or not) from this client network."""
    e = email.strip().lower()
    return ratelimit.digest('login-account', e, client_network(_ip(request))), ratelimit.digest('login-account', e)


def _second_step_bucket(email: str) -> str:
    """One account's wrong second-step codes from every network; its rows carry the account's subject, so a password
    change or reset clears them with the other sign-in counters."""
    return ratelimit.digest('login-second-step', email.strip().lower())


def _check_sign_in_request(request) -> None:
    """Login CSRF: a browser may sign in only from this site or a trusted origin."""
    from hajiri.core.cors import cors_origins
    if not sign_in_origin_ok(request, tuple(cors_origins())):
        raise ForbiddenError(CSRF_REFUSED)


def _throttle_address(request) -> str:
    bucket = _address_bucket(request)
    if ratelimit.count(ratelimit.Scope.LOGIN_ADDRESS, bucket, ADDRESS_WINDOW) >= MAX_FAILURES_PER_IP:
        raise TooManyRequestsError(THROTTLED)
    return bucket


def _reauthenticate(request, action, *args):
    """Run a signed-in action that re-checks the password or a two-step code under the reauth limiter: a wrong one
    (auth.WrongPassword, auth.WrongCode) is counted outside any transaction, and past REAUTH_LIMITS the action answers
    429 without checking anything."""
    bucket = ratelimit.digest('reauth', request.user.id)
    if ratelimit.over(ratelimit.Scope.REAUTH, bucket, REAUTH_LIMITS):
        raise TooManyRequestsError(REAUTH_THROTTLED)
    try:
        result = action(*args)
    except auth.WRONG_SECRET:
        ratelimit.hit(ratelimit.Scope.REAUTH, bucket, ratelimit.digest('reauth', request.user.id))
        raise
    ratelimit.clear(ratelimit.Scope.REAUTH, bucket=bucket)
    return result


def _wants_token(request, b: dict) -> bool:
    """The session token goes in the body only to a client that asks for it and is not a browser (browsers
    always send Sec-Fetch-Site, and scripts on a page cannot remove it), so a browser session stays cookie-only."""
    return bool(b.get('returnToken')) and 'Sec-Fetch-Site' not in request.headers


def user_json(u: auth.AuthUser) -> dict:
    return {'id': u.id, 'companyId': u.company_id, 'employeeId': u.employee_id, 'email': u.email, 'name': u.name,
            'roles': list(u.roles), 'mustChangePassword': u.must_change_password, 'twoFactorEnabled': u.two_factor_enabled,
            'mustSetUpTwoFactor': u.must_set_up_two_factor}


def _with_cookie(res, token: str):
    res.set_cookie(auth.SESSION_COOKIE, token, max_age=int(auth.SESSION_TTL.total_seconds()), path='/', httponly=True,
                   samesite='Lax', secure=getattr(settings, 'SESSION_COOKIE_SECURE', False))
    return res


class LoginIn(serializers.Serializer):
    email = serializers.EmailField(max_length=200, trim_whitespace=False)
    password = serializers.CharField(min_length=1, max_length=128, trim_whitespace=False)
    # Integrations that use the Bearer token ask for it; the web app never does.
    returnToken = serializers.BooleanField(required=False, default=False)


class LoginCodeIn(serializers.Serializer):
    # Needed only when the employee code is used in more than one company of this installation.
    companyCode = serializers.CharField(max_length=40, required=False, allow_blank=True)
    employeeCode = serializers.CharField(min_length=1, max_length=40)
    # The sign-in PIN HR issued, or the password.
    secret = serializers.CharField(min_length=1, max_length=128, trim_whitespace=False)
    returnToken = serializers.BooleanField(required=False, default=False)


class Login2faIn(serializers.Serializer):
    challenge = serializers.CharField(min_length=20, max_length=100, trim_whitespace=False)
    code = serializers.CharField(min_length=6, max_length=20)
    returnToken = serializers.BooleanField(required=False, default=False)


class ChangePasswordIn(serializers.Serializer):
    currentPassword = serializers.CharField(max_length=128, allow_blank=True, trim_whitespace=False)
    newPassword = serializers.CharField(max_length=256, allow_blank=True, trim_whitespace=False)


class OriginCheckedAuthentication(SameOriginAuthentication):
    """The session cookie or a Bearer token, with the TS API's Origin check for cookie requests instead of a CSRF
    token: these endpoints serve JSON clients on other origins (CORS_ORIGINS) that never see the CSRF cookie."""


AUTH = [OriginCheckedAuthentication]


class OriginCheckedAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = 'hajiri.integrations.auth_api.OriginCheckedAuthentication'
    name = ['sessionOriginChecked', 'bearerToken']   # distinct from the default scheme's names

    def get_security_definition(self, auto_schema):
        return [{'type': 'apiKey', 'in': 'cookie', 'name': auth.SESSION_COOKIE}, {'type': 'http', 'scheme': 'bearer'}]


@extend_schema(request=LoginIn, responses=OpenApiTypes.OBJECT, summary='Sign in with email and password')
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([AllowAny])
@parser_classes([JSONParser])
def login(request):
    _check_sign_in_request(request)
    b = validate(LoginIn, request.data)
    address = _throttle_address(request)
    account, subject = _account_buckets(request, b['email'])
    refuse = ratelimit.over(ratelimit.Scope.LOGIN_ACCOUNT, account, ACCOUNT_LIMITS)
    try:
        r = auth.login(b['email'], b['password'], _meta(request), refuse=refuse)
    except HttpError:
        # The same two rows whether or not the account exists.
        ratelimit.hit(ratelimit.Scope.LOGIN_ADDRESS, address)
        ratelimit.hit(ratelimit.Scope.LOGIN_ACCOUNT, account, subject)
        raise
    if r.two_factor_required:
        return Response({'twoFactorRequired': True, 'challenge': r.challenge})
    ratelimit.clear(ratelimit.Scope.LOGIN_ACCOUNT, bucket=account)
    body = {'user': user_json(r.user), **({'token': r.token} if _wants_token(request, b) else {})}
    return _with_cookie(Response(body), r.token)


@extend_schema(request=LoginCodeIn, responses=OpenApiTypes.OBJECT, summary='Sign in with the employee code and a PIN or password')
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([AllowAny])
@parser_classes([JSONParser])
def login_code(request):
    """Workers without an e-mail habit: the employee code (and the company code
    where the code is used in several companies) with the sign-in PIN HR issued or the password. The e-mail sign-in's
    rules: the same address limit, the same limiter buckets for the account (keyed on its e-mail when the code names
    one), the same lock and two-step challenge, and one answer for every refusal."""
    from hajiri.core import identity
    from hajiri.workforce import shopfloor
    _check_sign_in_request(request)
    b = validate(LoginCodeIn, request.data)
    address = _throttle_address(request)
    u = identity.find_account(b['employeeCode'], b.get('companyCode') or None)
    key = u.email if u else f"code|{identity.normalise(b.get('companyCode') or '')}|{identity.normalise(b['employeeCode'])}"
    account, subject = _account_buckets(request, key)
    refuse = ratelimit.over(ratelimit.Scope.LOGIN_ACCOUNT, account, ACCOUNT_LIMITS)
    try:
        r = shopfloor.login_with_code(u, b['secret'], _meta(request), refuse=refuse)
    except HttpError:
        ratelimit.hit(ratelimit.Scope.LOGIN_ADDRESS, address)
        ratelimit.hit(ratelimit.Scope.LOGIN_ACCOUNT, account, subject)
        raise
    if r.two_factor_required:
        return Response({'twoFactorRequired': True, 'challenge': r.challenge})
    ratelimit.clear(ratelimit.Scope.LOGIN_ACCOUNT, bucket=account)
    body = {'user': user_json(r.user), **({'token': r.token} if _wants_token(request, b) else {})}
    return _with_cookie(Response(body), r.token)


@extend_schema(request=Login2faIn, responses=OpenApiTypes.OBJECT, summary='Second step of two-step sign-in')
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([AllowAny])
@parser_classes([JSONParser])
def login_2fa(request):
    """Second step: the 6-digit code from the authenticator app, or a one-time recovery code."""
    _check_sign_in_request(request)
    b = validate(Login2faIn, request.data)
    address = _throttle_address(request)
    # The per-account limit of the password step holds here too: from a network where the owner signed in before (no
    # lockout there) codes could otherwise be guessed at the per-network rate.
    email = auth.challenge_email(b['challenge'])
    account, subject = _account_buckets(request, email) if email else (None, None)
    daily = _second_step_bucket(email) if email else None
    refuse = account is not None and (ratelimit.over(ratelimit.Scope.LOGIN_ACCOUNT, account, ACCOUNT_LIMITS)
                                      or ratelimit.over(ratelimit.Scope.LOGIN_ACCOUNT, daily, SECOND_STEP_LIMITS))
    try:
        r = auth.complete_two_factor_login(b['challenge'], b['code'], _meta(request), refuse=refuse)
    except HttpError:
        ratelimit.hit(ratelimit.Scope.LOGIN_ADDRESS, address)
        if account is not None:
            ratelimit.hit(ratelimit.Scope.LOGIN_ACCOUNT, account, subject)
            ratelimit.hit(ratelimit.Scope.LOGIN_ACCOUNT, daily, subject)
        raise
    ratelimit.clear(ratelimit.Scope.LOGIN_ACCOUNT, bucket=_account_buckets(request, r.user.email)[0])
    ratelimit.clear(ratelimit.Scope.LOGIN_ACCOUNT, bucket=_second_step_bucket(r.user.email))
    body = {'user': user_json(r.user), **({'token': r.token} if _wants_token(request, b) else {}),
            **({'usedRecoveryCode': True} if r.method == 'recovery' else {})}
    return _with_cookie(Response(body), r.token)


@extend_schema(request=None, responses=OpenApiTypes.OBJECT, summary='Sign out')
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([SignedInAnyState])
def logout(request):
    if request.auth:
        auth.logout(request.auth)
    res = Response({'ok': True})
    res.delete_cookie(auth.SESSION_COOKIE, path='/')
    return res


@extend_schema(responses=OpenApiTypes.OBJECT, summary='The signed-in account (active company)')
@api_view(['GET'])
@authentication_classes(AUTH)
@permission_classes([SignedInAnyState])
def me(request):
    return Response({'user': user_json(request.user)})


@extend_schema(request=ChangePasswordIn, responses=OpenApiTypes.OBJECT, summary='Change the password (signs out everywhere)')
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([SignedInAnyState])
def change_password(request):
    b = validate(ChangePasswordIn, request.data)
    err = password_policy_error(b['newPassword'], context=(request.user.email, request.user.name))
    if err:
        raise BadRequestError(err)
    _reauthenticate(request, auth.change_password, request.user.id, b['currentPassword'], b['newPassword'])
    res = Response({'ok': True})
    res.delete_cookie(auth.SESSION_COOKIE, path='/')
    return res


# ---------------------------------------------------------------- two-step sign-in (self)
# Like the TS routes these work before the password-change and two-step gates (SignedInAnyState), so a person who
# must set it up can do so.

class TwoFactorCodeIn(serializers.Serializer):
    code = serializers.CharField(min_length=6, max_length=10)


class RecoveryCodesIn(serializers.Serializer):
    code = serializers.CharField(min_length=6, max_length=20)


class DisableTwoFactorIn(serializers.Serializer):
    password = serializers.CharField(min_length=1, max_length=128, trim_whitespace=False)
    code = serializers.CharField(min_length=6, max_length=20)


class ResetTwoFactorIn(serializers.Serializer):
    reason = serializers.CharField(min_length=3, max_length=300)


def _status_json(s: auth.TwoFactorStatus) -> dict:
    return {'enabled': s.enabled, 'enabledAt': s.enabled_at, 'recoveryCodesLeft': s.recovery_codes_left,
            'required': s.required, 'setupPending': s.setup_pending}


@extend_schema(responses=OpenApiTypes.OBJECT, summary='Two-step sign-in status')
@api_view(['GET'])
@authentication_classes(AUTH)
@permission_classes([SignedInAnyState])
def two_factor(request):
    return Response(_status_json(auth.two_factor_status(request.user)))


@extend_schema(request=None, responses=OpenApiTypes.OBJECT, summary='Start setting up two-step sign-in')
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([SignedInAnyState])
def two_factor_setup(request):
    if request.user.must_change_password:
        raise BadRequestError('choose a new password first')
    s = auth.begin_setup(request.user)
    return Response({'secret': s['secret'], 'otpauthUri': s['otpauth_uri']})


@extend_schema(request=TwoFactorCodeIn, responses=OpenApiTypes.OBJECT, summary='Turn two-step sign-in on')
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([SignedInAnyState])
def two_factor_enable(request):
    # Like setup: someone signed in with a temporary password chooses their own first (a pending setup from before the
    # reset cannot be finished with it).
    if request.user.must_change_password:
        raise BadRequestError('choose a new password first')
    b = validate(TwoFactorCodeIn, request.data)
    codes = auth.confirm_setup(request.user, b['code'])
    from hajiri.core.crypto import sha256_hex
    from hajiri.db.models import Session
    # The current session has just proved the second factor; sessions opened before it existed may be someone else's.
    if request.auth:
        Session.objects.filter(token_hash=sha256_hex(request.auth)).update(two_factor=True)
    auth.revoke_other_sessions(request.user.id, request.auth)
    return Response({'recoveryCodes': codes})


@extend_schema(request=RecoveryCodesIn, responses=OpenApiTypes.OBJECT, summary='New recovery codes')
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([SignedInAnyState])
def two_factor_recovery_codes(request):
    b = validate(RecoveryCodesIn, request.data)
    return Response({'recoveryCodes': _reauthenticate(request, auth.regenerate_recovery_codes, request.user, b['code'])})


@extend_schema(request=DisableTwoFactorIn, responses=OpenApiTypes.OBJECT, summary='Turn two-step sign-in off')
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([SignedInAnyState])
def two_factor_disable(request):
    b = validate(DisableTwoFactorIn, request.data)
    _reauthenticate(request, auth.disable_two_factor, request.user, b['password'], b['code'])
    return Response({'ok': True})


# ---------------------------------------------------------------- my sessions

def _session_json(s: auth.SessionInfo) -> dict:
    return {'id': s.id, 'createdAt': s.created_at, 'lastSeenAt': s.last_seen_at, 'expiresAt': s.expires_at, 'ip': s.ip,
            'device': s.device, 'twoFactor': s.two_factor, 'current': s.current}


@extend_schema(responses=OpenApiTypes.OBJECT, summary='My signed-in sessions')
@api_view(['GET'])
@authentication_classes(AUTH)
@permission_classes([SignedInAnyState])
def sessions(request):
    return Response({'sessions': [_session_json(s) for s in auth.list_sessions(request.user.id, request.auth)]})


@extend_schema(request=None, responses=OpenApiTypes.OBJECT, summary='Sign out every other session')
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([SignedInAnyState])
def sessions_revoke_others(request):
    return Response({'revoked': auth.revoke_other_sessions(request.user.id, request.auth)})


@extend_schema(request=None, responses=OpenApiTypes.OBJECT, summary='Sign out one other session')
@api_view(['DELETE'])
@authentication_classes(AUTH)
@permission_classes([SignedInAnyState])
def session_revoke(request, session_id):
    auth.revoke_session(request.user.id, parse_uuid(session_id), request.auth)
    return Response({'ok': True})


# ---------------------------------------------------------------- account administration
# Needs a real (not temporary) password and two-step sign-in set up when required: HasRole builds on IsSignedIn.

@extend_schema(request=ResetTwoFactorIn, responses=OpenApiTypes.OBJECT, summary="Reset someone's two-step sign-in (admin)")
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([HasRole('admin')])
def user_two_factor_reset(request, user_id):
    target = parse_uuid(user_id)
    b = validate(ResetTwoFactorIn, request.data)
    auth.admin_reset_two_factor(request.user, target, b['reason'])
    return Response({'ok': True})


@extend_schema(methods=['GET'], responses=OpenApiTypes.OBJECT, summary='Users of the company (HR)')
@extend_schema(methods=['POST'], request=users.CreateUserIn, responses={201: OpenApiTypes.OBJECT}, summary='Create a user (admin)')
@api_view(['GET', 'POST'])
@authentication_classes(AUTH)
@permission_classes([IsSignedIn])
def user_list(request):
    # The services check the role: listing is for HR (and admin), creating for admin.
    if request.method == 'POST':
        return Response({'user': user_json(users.admin_create_user(request.user, request.data))}, status=201)
    return Response({'users': users.list_users(request.user)})


@extend_schema(request=users.UpdateUserIn, responses=OpenApiTypes.OBJECT, summary='Change roles, status or employee link (admin)')
@api_view(['PATCH'])
@authentication_classes(AUTH)
@permission_classes([HasRole('admin')])
def user_detail(request, user_id):
    return Response({'user': users.admin_update_user(request.user, parse_uuid(user_id), request.data)})
