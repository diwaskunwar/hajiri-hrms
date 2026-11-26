"""JSON endpoints of the retention schedule under /api/v1/privacy/retention (HR): services.py has the rules."""
from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework.decorators import api_view, authentication_classes
from rest_framework.response import Response

from hajiri.core.api import SameOriginAuthentication

from . import services
from .serializers import DisableIn, SignOffIn

AUTH = [SameOriginAuthentication]


def _body(request) -> dict:
    return request.data if request.data is not None else {}


@extend_schema(responses=dict)
@api_view(['GET'])
@authentication_classes(AUTH)
def retention(request):
    return Response(services.overview(request.user))


@extend_schema(request=None, responses=dict)
@api_view(['POST'])
@authentication_classes(AUTH)
def retention_report(request):
    return Response(services.refresh(request.user))


@extend_schema(request=SignOffIn, responses=dict)
@api_view(['POST'])
@authentication_classes(AUTH)
def retention_sign_off(request):
    return Response(services.sign_off(request.user, _body(request)))


@extend_schema(request=DisableIn, responses=dict)
@api_view(['POST'])
@authentication_classes(AUTH)
def retention_disable(request):
    return Response(services.disable(request.user, _body(request)))
