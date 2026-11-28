"""
Pre-boarding API. HR (hiring module roles) under /api/v1/hiring: send or revoke a candidate's link, read what they
sent. The candidate, not signed in, under /api/v1/public/preboarding/<token>: the token in the path is the only key
(no session is read and no CSRF token is needed, as for the public careers API).
"""
from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from hajiri.core.api import FeatureEnabled, IsSignedIn, SameOriginAuthentication
from hajiri.core.validation import IsoDateField, plain, validate
from hajiri.db.models import Employee
from hajiri.files.parsers import json_parser
from hajiri.files.store import stored_file_response
from hajiri.people.serializers import PAN_RE, AddressIn, StrictSerializer, nullish, nullish_text, regex, text

from . import preboarding


def _ip(request) -> str:
    from hajiri.core.net import client_address
    return client_address(request)


def _no_store(res):
    res['Cache-Control'] = 'no-store'
    res['Referrer-Policy'] = 'no-referrer'
    return res


# ---------------------------------------------------------------- bodies

class RespondIn(StrictSerializer):
    response = serializers.ChoiceField(('accept', 'decline'))
    typedName = nullish_text(120)
    reason = nullish_text(500)


class EmergencyIn(StrictSerializer):
    name = text(120)
    relation = nullish_text(60)
    phone = text(30)


class BankIn(StrictSerializer):
    bankName = nullish_text(120)
    branch = nullish_text(120)
    accountName = nullish_text(120)
    accountNo = regex(r'^[0-9A-Za-z-]{6,30}$', 'account number: 6 to 30 letters or digits', required=False, allow_null=True)


class DetailsIn(StrictSerializer):
    dob = nullish(IsoDateField)
    gender = nullish(serializers.ChoiceField, Employee.Gender.values)
    maritalStatus = nullish(serializers.ChoiceField, Employee.MaritalStatus.values)
    bloodGroup = nullish(serializers.ChoiceField, Employee.BloodGroup.values)
    nationality = nullish_text(60)
    personalEmail = serializers.EmailField(required=False, allow_null=True, allow_blank=True, max_length=200)
    personalPhone = nullish_text(30)
    permanentAddress = AddressIn(required=False, allow_null=True)
    temporaryAddress = AddressIn(required=False, allow_null=True)
    emergencyContact = EmergencyIn(required=False, allow_null=True)
    bank = BankIn(required=False, allow_null=True)
    pan = regex(PAN_RE, 'PAN must be 9 digits', required=False, allow_null=True)
    citizenshipNo = nullish_text(40)
    citizenshipDistrict = nullish_text(60)
    citizenshipIssuedOn = nullish(IsoDateField)
    ssfId = nullish_text(40)


class UploadIn(StrictSerializer):
    kind = serializers.ChoiceField(preboarding.FILE_KINDS)
    filename = text(200)
    dataUrl = serializers.CharField(max_length=8 * 1024 * 1024)


def _clean(d):
    """Validated details without empty values (None, '', empty nested objects)."""
    if isinstance(d, dict):
        out = {k: _clean(v) for k, v in d.items()}
        return {k: v for k, v in out.items() if v not in (None, '', {}, [])}
    return d


# ---------------------------------------------------------------- HR

class HrView(APIView):
    authentication_classes = [SameOriginAuthentication]
    permission_classes = [IsSignedIn, FeatureEnabled('hiring')]


class OfferPreboardingView(HrView):
    @extend_schema(operation_id='hiring_preboarding_send', request=None, responses={201: dict})
    def post(self, request, id):
        return Response(preboarding.create_invite(request.user, id), status=status.HTTP_201_CREATED)


class ApplicationPreboardingView(HrView):
    @extend_schema(operation_id='hiring_preboarding_list', responses=dict)
    def get(self, request, id):
        return Response(preboarding.for_application(request.user, id))


class PreboardingRevokeView(HrView):
    @extend_schema(operation_id='hiring_preboarding_revoke', request=None, responses=dict)
    def post(self, request, id):
        return Response(preboarding.revoke(request.user, id))


class PreboardingFileView(HrView):
    @extend_schema(operation_id='hiring_preboarding_file', responses=bytes)
    def get(self, request, id, file_id):
        return stored_file_response(preboarding.hr_file(request.user, id, file_id))


# ---------------------------------------------------------------- the candidate

class PublicView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]


class PortalView(PublicView):
    @extend_schema(operation_id='preboarding_portal', tags=['preboarding'], responses=dict)
    def get(self, request, token):
        return _no_store(Response(preboarding.portal(token, _ip(request))))


class RespondView(PublicView):
    @extend_schema(operation_id='preboarding_respond', tags=['preboarding'], request=RespondIn, responses=dict)
    def post(self, request, token):
        return _no_store(Response(preboarding.respond(token, _ip(request), plain(validate(RespondIn, request.data)))))


class DetailsView(PublicView):
    @extend_schema(operation_id='preboarding_details', tags=['preboarding'], request=DetailsIn, responses=dict)
    def put(self, request, token):
        return _no_store(Response(preboarding.save_details(token, _ip(request), _clean(plain(validate(DetailsIn, request.data))))))


class FilesView(PublicView):
    parser_classes = [json_parser(8 * 1024 * 1024)]

    @extend_schema(operation_id='preboarding_upload', tags=['preboarding'], request=UploadIn, responses=dict)
    def post(self, request, token):
        b = validate(UploadIn, request.data)
        return _no_store(Response(preboarding.upload(token, _ip(request), b['kind'], b['filename'], b['dataUrl'])))


class FileView(PublicView):
    @extend_schema(operation_id='preboarding_file_delete', tags=['preboarding'], responses=dict)
    def delete(self, request, token, file_id):
        return _no_store(Response(preboarding.remove_file(token, _ip(request), file_id)))
