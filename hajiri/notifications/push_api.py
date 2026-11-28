"""Push devices for the signed-in account: GET the server's public key, POST to register this device, DELETE to stop."""
from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from hajiri.core.api import IsSignedIn, SameOriginAuthentication
from hajiri.core.validation import validate
from hajiri.people.serializers import StrictSerializer

from . import push


class KeysIn(StrictSerializer):
    p256dh = serializers.CharField(max_length=200)
    auth = serializers.CharField(max_length=100)


class SubscribeIn(StrictSerializer):
    endpoint = serializers.URLField(max_length=2000)
    keys = KeysIn()
    expirationTime = serializers.IntegerField(required=False, allow_null=True)


class PushView(APIView):
    authentication_classes = [SameOriginAuthentication]
    permission_classes = [IsSignedIn]

    @extend_schema(operation_id='push_status', responses=dict)
    def get(self, request):
        from hajiri.db.models import PushSubscription
        return Response({'publicKey': push.keys()[0],
                         'devices': PushSubscription.objects.filter(user_id=request.user.id).count()})

    @extend_schema(operation_id='push_subscribe', request=SubscribeIn, responses=dict)
    def post(self, request):
        b = validate(SubscribeIn, request.data)
        if not b['endpoint'].startswith('https://'):
            from hajiri.core.errors import BadRequestError
            raise BadRequestError('push needs a secure (https) push service address')
        return Response(push.subscribe(request.user.id, b['endpoint'], b['keys']['p256dh'], b['keys']['auth'],
                                       request.headers.get('User-Agent')))

    @extend_schema(operation_id='push_unsubscribe', responses=dict)
    def delete(self, request):
        endpoint = (request.data or {}).get('endpoint') if isinstance(request.data, dict) else None
        return Response(push.unsubscribe(request.user.id, endpoint))


class PushTestView(APIView):
    authentication_classes = [SameOriginAuthentication]
    permission_classes = [IsSignedIn]

    @extend_schema(operation_id='push_test', request=None, responses=dict)
    def post(self, request):
        n = push.send_to_user(request.user.id, 'Hajiri alerts are on', 'You will get your notifications here.', '/me/notifications')
        return Response({'sent': n})
