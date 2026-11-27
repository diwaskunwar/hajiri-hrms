from django.urls import path

from . import api

urlpatterns = [
    path('api/v1/me/preferences', api.PreferencesView.as_view(), name='api_me_preferences'),
    path('api/v1/me/preferences/<str:key>', api.PreferenceView.as_view(), name='api_me_preference'),
]
