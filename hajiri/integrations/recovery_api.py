"""
Password recovery endpoints (hajiri.core.recovery):

- GET  /api/v1/auth/password/recovery          whether "Forgot password?" by e-mail is offered here
- POST /api/v1/auth/password/forgot            ask for a reset link by e-mail
- POST /api/v1/auth/password/reset/check       is this reset link still good (and for which sign-in address)
- POST /api/v1/auth/password/reset             choose a new password with a reset link
- POST /api/v1/auth/users/<id>/password/reset  HR or an administrator resets someone's password

The public ones work like sign-in (hajiri.integrations.auth_api): JSON only, and a browser request must come from this
site or a trusted origin. "Forgot password?" answers the same status and body whether or not the address has an
account, and takes at least FORGOT_MIN_SECONDS either way; each network may ask 10 times in 15 minutes, and each
address gets at most 3 links an hour (then nothing more is sent, with the same answer). Ten unusable reset links from
one network in 15 minutes answer 429 for a while.
"""
from __future__ import annotations

import logging
import time
from datetime import timedelta

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.decorators import api_view, authentication_classes, parser_classes, permission_classes
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from hajiri.core import ratelimit, recovery
from hajiri.core.api import HasRole
from hajiri.core.errors import NotFoundError, TooManyRequestsError
from hajiri.core.net import client_address, client_network
from hajiri.core.validation import parse_uuid, validate

from .auth_api import AUTH, _check_sign_in_request

log = logging.getLogger('hajiri.recovery')

RESET_WINDOW = timedelta(minutes=15)
FORGOT_PER_NETWORK = 10
BAD_LINKS_PER_NETWORK = 10
# Every "Forgot password?" answer takes at least this long, so the work done for a real account (a token, an audit
# entry) does not show in the timing. The e-mail itself goes from a background thread after the answer.
FORGOT_MIN_SECONDS = 0.4
THROTTLED = 'too many password reset attempts from this network; try again in 15 minutes'
NOT_OFFERED = 'password reset by e-mail is not available here; ask your HR team to reset your password'
FORGOT_ANSWER = {
    'ok': True,
    'message': ('If this address belongs to an account here, a link to choose a new password is on its way. It works '
                'once, within 30 minutes. Nothing after a few minutes? Check your spam folder, or ask your HR team.'),
}


class ForgotIn(serializers.Serializer):
    email = serializers.EmailField(max_length=200)


class LinkIn(serializers.Serializer):
    token = serializers.CharField(min_length=20, max_length=200, trim_whitespace=True)


class ResetIn(LinkIn):
    newPassword = serializers.CharField(max_length=256, allow_blank=True, trim_whitespace=False)


class AdminResetIn(serializers.Serializer):
    method = serializers.ChoiceField(recovery.METHODS)
    reason = serializers.CharField(min_length=3, max_length=300)


def _network(request) -> str:
    return client_network(client_address(request))


def _bad_links(request) -> str:
    bucket = ratelimit.digest('reset-link', _network(request))
    if ratelimit.count(ratelimit.Scope.PASSWORD_RESET, bucket, RESET_WINDOW) >= BAD_LINKS_PER_NETWORK:
        raise TooManyRequestsError(THROTTLED)
    return bucket


@extend_schema(responses=OpenApiTypes.OBJECT, summary='Which password recovery this server offers')
@api_view(['GET'])
@authentication_classes(AUTH)
@permission_classes([AllowAny])
def password_recovery(request):
    """`byEmail`: "Forgot password?" sends a link (outgoing mail is configured). Otherwise HR resets passwords."""
    return Response({'byEmail': recovery.self_service_available(request)})


@extend_schema(request=ForgotIn, responses=OpenApiTypes.OBJECT, summary='Forgot password: e-mail a reset link')
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([AllowAny])
@parser_classes([JSONParser])
def password_forgot(request):
    """The same answer whether or not the address has an account (status, body and, within reason, time)."""
    _check_sign_in_request(request)
    if not recovery.self_service_available(request):
        raise NotFoundError(NOT_OFFERED)
    b = validate(ForgotIn, request.data)
    bucket = ratelimit.digest('reset-request', _network(request))
    if ratelimit.count(ratelimit.Scope.PASSWORD_RESET, bucket, RESET_WINDOW) >= FORGOT_PER_NETWORK:
        raise TooManyRequestsError(THROTTLED)
    started = time.monotonic()
    ratelimit.hit(ratelimit.Scope.PASSWORD_RESET, bucket)
    try:
        recovery.request_reset_by_email(b['email'], recovery.link_base(request, by_email=True))
    except Exception:  # noqa: BLE001 - an error for a real account must not answer differently from an unknown one
        log.exception('a password reset request failed')
    remaining = started + FORGOT_MIN_SECONDS - time.monotonic()
    if remaining > 0:
        time.sleep(remaining)
    return Response(FORGOT_ANSWER)


@extend_schema(request=LinkIn, responses=OpenApiTypes.OBJECT, summary='Check a password reset link')
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([AllowAny])
@parser_classes([JSONParser])
def password_reset_check(request):
    """The sign-in address and expiry of a reset link that still works; 400 otherwise."""
    _check_sign_in_request(request)
    b = validate(LinkIn, request.data)
    bucket = _bad_links(request)
    try:
        return Response(recovery.check_link(b['token']))
    except recovery.InvalidLink:
        ratelimit.hit(ratelimit.Scope.PASSWORD_RESET, bucket)
        raise


@extend_schema(request=ResetIn, responses=OpenApiTypes.OBJECT, summary='Choose a new password with a reset link')
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([AllowAny])
@parser_classes([JSONParser])
def password_reset(request):
    """Uses the link up and signs the account out everywhere; the person then signs in (with the second step if two-step
    sign-in is on). No session is opened here."""
    _check_sign_in_request(request)
    b = validate(ResetIn, request.data)
    bucket = _bad_links(request)
    try:
        recovery.reset_with_link(b['token'], b['newPassword'])
    except recovery.InvalidLink:
        ratelimit.hit(ratelimit.Scope.PASSWORD_RESET, bucket)
        raise
    return Response({'ok': True})


@extend_schema(request=AdminResetIn, responses=OpenApiTypes.OBJECT, summary="Reset someone's password (HR)")
@api_view(['POST'])
@authentication_classes(AUTH)
@permission_classes([HasRole('hr')])
def user_password_reset(request, user_id):
    """`method` 'temporary' answers a temporary password, 'link' a single-use link; either is shown once and is never
    stored or e-mailed (the answer is not cached: Cache-Control no-store)."""
    target = parse_uuid(user_id)
    b = validate(AdminResetIn, request.data)
    out = recovery.admin_reset_password(request.user, target, method=b['method'], reason=b['reason'],
                                        base=recovery.link_base(request, by_email=False))
    res = Response(out)
    res['Cache-Control'] = 'private, no-store'
    return res
