from django.urls import path
from rest_framework.routers import SimpleRouter

from . import api

urlpatterns = []

from . import push_api  # noqa: E402

urlpatterns += [
    path('api/v1/push', push_api.PushView.as_view(), name='api_push'),
    path('api/v1/push/test', push_api.PushTestView.as_view(), name='api_push_test'),
]

router = SimpleRouter(trailing_slash=False)
router.register('api/v1/notifications', api.NotificationViewSet, basename='api-notification')
urlpatterns += router.urls
