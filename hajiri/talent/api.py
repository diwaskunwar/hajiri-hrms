"""Talent API under /api/v1/talent: the 9-box for HR, hiring analytics for HR and recruiters."""
from __future__ import annotations

from datetime import date

from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from hajiri.core.api import IsSignedIn, SameOriginAuthentication
from hajiri.core.auth import company_id_of, has_module, has_role
from hajiri.core.errors import BadRequestError, ForbiddenError

from . import services


class ApiView(APIView):
    authentication_classes = [SameOriginAuthentication]
    permission_classes = [IsSignedIn]


def _hr(user) -> str:
    if not has_role(user, 'hr'):
        raise ForbiddenError('requires role hr')
    return company_id_of(user)


def _date(v):
    if not v:
        return None
    try:
        return date.fromisoformat(v)
    except ValueError as e:
        raise BadRequestError('dates are YYYY-MM-DD') from e


class NineBoxView(ApiView):
    @extend_schema(operation_id='talent_nine_box', responses=dict)
    def get(self, request):
        return Response(services.nine_box(_hr(request.user), request.query_params.get('cycle')))


class PotentialView(ApiView):
    @extend_schema(operation_id='talent_potential', request=dict, responses=dict)
    def put(self, request, id):
        c = _hr(request.user)
        v = (request.data or {}).get('potential') if isinstance(request.data, dict) else None
        if v is not None and not isinstance(v, int):
            raise BadRequestError('potential is 1, 2, 3 or null')
        return Response(services.set_potential(c, id, v, request.user.id, request.user.employee_id))


class HiringAnalyticsView(ApiView):
    @extend_schema(operation_id='talent_hiring_analytics', responses=dict)
    def get(self, request):
        if not has_module(request.user, 'hiring'):
            raise ForbiddenError('requires role hr or recruiter')
        q = request.query_params
        return Response(services.hiring_analytics(company_id_of(request.user), _date(q.get('from')), _date(q.get('to'))))
