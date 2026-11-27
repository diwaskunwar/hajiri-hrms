"""My preferences under /api/v1/me/preferences: every signed-in person reads and changes only their own."""
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from hajiri.core.api import IsSignedIn, SameOriginAuthentication
from hajiri.core.errors import NotFoundError

from . import service


class _Api(APIView):
    authentication_classes = [SameOriginAuthentication]
    permission_classes = [IsSignedIn]


class PreferencesView(_Api):
    @extend_schema(operation_id='me_preferences', responses=OpenApiTypes.OBJECT, summary='My preferences (appearance, menu)')
    def get(self, request):
        return Response(service.get_all(request.user.id))


class PreferenceView(_Api):
    def _key(self, key):
        if key not in service.SCHEMAS:
            raise NotFoundError(f'unknown preference {key}')
        return key

    @extend_schema(operation_id='me_preference_put', request=OpenApiTypes.OBJECT, responses=OpenApiTypes.OBJECT, summary='Save one of my preferences')
    def put(self, request, key):
        return Response({'key': key, 'value': service.put(request.user.id, self._key(key), request.data)})

    @extend_schema(operation_id='me_preference_reset', responses=OpenApiTypes.OBJECT, summary='Back to the default')
    def delete(self, request, key):
        return Response({'key': key, 'value': service.reset(request.user.id, self._key(key))})
