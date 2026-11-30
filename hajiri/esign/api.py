"""
E-signature JSON API under /api/v1/esign. DRF views with the project defaults (hajiri.core.api); every rule lives in
services.py. Part of the 'documents' feature. HR endpoints check the role in the service; signer endpoints answer only
the request's own signers (others get 404).
"""
from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from hajiri.core.api import FeatureEnabled, IsSignedIn, SameOriginAuthentication
from hajiri.files.store import stored_file_response
from hajiri.integrations.auth_api import _reauthenticate
from hajiri.web.views import client_ip

from . import services
from hajiri.files.parsers import json_parser

from .serializers import AttachmentIn, BulkIn, DeclineIn, RequestIn, SavedFieldsIn, SavedSignatureIn, SignIn, VoidIn

FILE = {(200, 'application/pdf'): OpenApiTypes.BINARY}


class ApiView(APIView):
    authentication_classes = [SameOriginAuthentication]
    permission_classes = [IsSignedIn, FeatureEnabled('documents')]


# ---------------------------------------------------------------- HR

class SummaryView(ApiView):
    @extend_schema(operation_id='esign_summary', responses=dict)
    def get(self, request):
        return Response(services.summary(request.user))


class RequestsView(ApiView):
    @extend_schema(operation_id='esign_requests', responses=dict)
    def get(self, request):
        return Response({'requests': services.list_requests(request.user, request.query_params.dict())})

    @extend_schema(operation_id='esign_request_create', request=RequestIn, responses={201: dict})
    def post(self, request):
        return Response({'request': services.create_request(request.user, request.data)}, status=status.HTTP_201_CREATED)


class BulkView(ApiView):
    @extend_schema(operation_id='esign_bulk_create', request=BulkIn, responses={201: dict})
    def post(self, request):
        return Response(services.bulk_create(request.user, request.data), status=status.HTTP_201_CREATED)


class BatchRemindView(ApiView):
    @extend_schema(operation_id='esign_batch_remind', request=None, responses=dict)
    def post(self, request, batch_id):
        return Response(services.remind_batch(request.user, batch_id))


class BatchSendView(ApiView):
    @extend_schema(operation_id='esign_batch_send', request=None, responses=dict)
    def post(self, request, batch_id):
        return Response(services.send_batch(request.user, batch_id))


class BatchVoidView(ApiView):
    @extend_schema(operation_id='esign_batch_void', request=VoidIn, responses=dict)
    def post(self, request, batch_id):
        return Response(services.void_batch(request.user, batch_id, request.data))


class UploadPagesView(ApiView):
    @extend_schema(operation_id='esign_upload_pages', responses=dict)
    def get(self, request, file_id):
        return Response(services.placement_info(request.user, file_id))


class RequestView(ApiView):
    @extend_schema(operation_id='esign_request', responses=dict)
    def get(self, request, id):
        return Response({'request': services.get_request(request.user, id)})

    @extend_schema(operation_id='esign_request_update', request=RequestIn, responses=dict)
    def put(self, request, id):
        return Response({'request': services.update_request(request.user, id, request.data)})


class SendView(ApiView):
    @extend_schema(operation_id='esign_request_send', request=None, responses=dict)
    def post(self, request, id):
        return Response({'request': services.send_request(request.user, id)})


class FromLetterView(ApiView):
    @extend_schema(operation_id='esign_from_letter', request=dict, responses=dict)
    def post(self, request):
        from .from_letter import from_letter
        return Response(from_letter(request.user, request.data), status=201)


class LetterPreviewView(ApiView):
    @extend_schema(operation_id='esign_letter_preview', request=dict, responses={(200, 'application/pdf'): bytes})
    def post(self, request):
        from django.http import HttpResponse

        from .from_letter import letter_preview
        res = HttpResponse(letter_preview(request.user, request.data), content_type='application/pdf')
        res['Cache-Control'] = 'no-store'
        return res


class SendAgainView(ApiView):
    @extend_schema(operation_id='esign_request_send_again', request=None, responses=dict)
    def post(self, request, id):
        return Response(services.send_again(request.user, id), status=201)


class RemindView(ApiView):
    @extend_schema(operation_id='esign_request_remind', request=None, responses=dict)
    def post(self, request, id):
        return Response(services.remind(request.user, id))


class VoidView(ApiView):
    @extend_schema(operation_id='esign_request_void', request=VoidIn, responses=dict)
    def post(self, request, id):
        return Response({'request': services.void_request(request.user, id, request.data)})


class EventsView(ApiView):
    @extend_schema(operation_id='esign_request_events', responses=dict)
    def get(self, request, id):
        return Response({'events': services.events(request.user, id)})


# ---------------------------------------------------------------- signers (and HR)

class MySignatureView(APIView):
    """The person's own saved signature. Any signed-in person (not tied to the documents feature: it is theirs)."""
    authentication_classes = [SameOriginAuthentication]
    permission_classes = [IsSignedIn]

    @extend_schema(operation_id='esign_my_signature', responses=dict)
    def get(self, request):
        return Response(services.my_signature(request.user))

    @extend_schema(operation_id='esign_my_signature_save', request=SavedSignatureIn, responses=dict)
    def put(self, request):
        return Response(services.save_my_signature(request.user, request.data))

    @extend_schema(operation_id='esign_my_signature_delete', responses=dict)
    def delete(self, request):
        return Response(services.delete_my_signature(request.user))


class MineView(ApiView):
    @extend_schema(operation_id='esign_mine', responses=dict)
    def get(self, request):
        return Response({'requests': services.my_requests(request.user)})


class OriginalView(ApiView):
    @extend_schema(operation_id='esign_request_original', responses=FILE)
    def get(self, request, id):
        return stored_file_response(services.original_pdf(request.user, id),
                                    download=request.query_params.get('download') == '1')


class SignedView(ApiView):
    @extend_schema(operation_id='esign_request_signed', responses=FILE)
    def get(self, request, id):
        return stored_file_response(services.signed_pdf(request.user, id),
                                    download=request.query_params.get('download') == '1')


class ViewedView(ApiView):
    @extend_schema(operation_id='esign_request_viewed', request=None, responses=dict)
    def post(self, request, id):
        return Response(services.mark_viewed(request.user, id, client_ip(request)))


class SignView(ApiView):
    @extend_schema(operation_id='esign_request_sign', request=SignIn, responses=dict)
    def post(self, request, id):
        body = request.data if isinstance(request.data, dict) else {}
        # The password is checked under the reauth limiter (a wrong one is counted, and past the limit nothing is
        # checked), before anything is recorded.
        _reauthenticate(request, services.check_password, request.user, str(body.get('password') or ''))
        result = services.sign(request.user, id, body, ip=client_ip(request),
                               user_agent=request.headers.get('User-Agent'))
        return Response({'request': result})


class DeclineView(ApiView):
    @extend_schema(operation_id='esign_request_decline', request=DeclineIn, responses=dict)
    def post(self, request, id):
        return Response({'request': services.decline(request.user, id, request.data, ip=client_ip(request))})


class VerifyView(ApiView):
    @extend_schema(operation_id='esign_request_verify', responses=dict)
    def get(self, request, id):
        return Response(services.verify(request.user, id))


class AttachmentView(ApiView):
    """A file the signer adds to an attachment field, before signing."""
    parser_classes = [json_parser(4_400_000)]

    @extend_schema(operation_id='esign_request_attachment', request=AttachmentIn, responses={201: dict})
    def post(self, request, id):
        return Response(services.add_attachment(request.user, id, request.data), status=status.HTTP_201_CREATED)


class AttachmentFileView(ApiView):
    @extend_schema(operation_id='esign_request_attachment_file', responses={(200, 'application/octet-stream'): OpenApiTypes.BINARY})
    def get(self, request, id, signer_id, index):
        return stored_file_response(services.attachment_file(request.user, id, signer_id, index))


class SavedFieldsView(ApiView):
    @extend_schema(operation_id='esign_saved_fields', responses=dict)
    def get(self, request):
        return Response({'fields': services.saved_fields(request.user)})

    @extend_schema(operation_id='esign_saved_fields_update', request=SavedFieldsIn, responses=dict)
    def put(self, request):
        return Response({'fields': services.set_saved_fields(request.user, request.data)})
