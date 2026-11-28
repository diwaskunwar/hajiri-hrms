"""JSON endpoints of the dashboard module under /api/v1/dashboard (the TS paths of dashboard/routes.ts): the executive
dashboard (HR, managers, executives) and the employee home. Rules live in services.py."""
from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework.decorators import api_view, authentication_classes
from rest_framework.response import Response

from hajiri.core.api import SameOriginAuthentication

from . import services

# The React app sends the session cookie with fetch() and no CSRF token: the Origin is checked instead (the TS
# sameOriginGuard). Bearer requests pass unchanged.
AUTH = [SameOriginAuthentication]


@extend_schema(responses=dict)
@api_view(['GET'])
@authentication_classes(AUTH)
def executive(request):
    return Response(services.executive(request.user))


@extend_schema(responses=dict)
@api_view(['GET'])
@authentication_classes(AUTH)
def me(request):
    return Response(services.me(request.user))


@extend_schema(operation_id='dashboard_inbox', responses=dict)
@api_view(['GET'])
@authentication_classes(AUTH)
def inbox(request):
    """Everything waiting for the signed-in person across modules (hajiri.dashboard.inbox)."""
    from .inbox import inbox as build
    return Response(build(request.user))


@extend_schema(operation_id='dashboard_cards', request=dict, responses=dict)
@api_view(['GET', 'PUT', 'DELETE'])
@authentication_classes(AUTH)
def cards(request):
    """My dashboard (hajiri.dashboard.widgets): GET the chosen cards with their numbers, PUT {cards: [keys]} to choose,
    DELETE to go back to the defaults for your role."""
    from . import widgets
    if request.method == 'PUT':
        keys = (request.data or {}).get('cards') if isinstance(request.data, dict) else None
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            from hajiri.core.errors import BadRequestError
            raise BadRequestError('cards is a list of card names')
        return Response(widgets.save(request.user, keys))
    if request.method == 'DELETE':
        return Response(widgets.reset(request.user))
    return Response(widgets.dashboard(request.user))


@extend_schema(operation_id='dashboard_activity', responses=dict)
@api_view(['GET'])
@authentication_classes(AUTH)
def activity(request):
    """The company's activity log in plain words (hajiri.dashboard.activity), for HR and administrators."""
    from .activity import activity_log
    return Response(activity_log(request.user, request.query_params.dict()))


@extend_schema(operation_id='dashboard_overview', responses=dict)
@api_view(['GET'])
@authentication_classes(AUTH)
def overview(request):
    """Counters with trends, today's ring and charts for a range: ?range=this_week|last_week|this_month|last_month|
    last_3_months|custom (&from=&to=). HR, executives and managers."""
    from .overview import overview as build
    q = request.query_params
    return Response(build(request.user, q.get('range') or 'this_month', q.get('from'), q.get('to')))
