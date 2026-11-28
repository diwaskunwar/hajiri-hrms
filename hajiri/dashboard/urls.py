from django.urls import path

from . import api

urlpatterns = [
    # JSON API (the TS routes under /api/v1/dashboard; api.py).
    path('api/v1/dashboard/executive', api.executive, name='api_executive'),
    path('api/v1/dashboard/me', api.me, name='api_me'),
    path('api/v1/dashboard/inbox', api.inbox, name='api_inbox'),
    path('api/v1/dashboard/cards', api.cards, name='api_dashboard_cards'),
    path('api/v1/dashboard/activity', api.activity, name='api_dashboard_activity'),
    path('api/v1/dashboard/overview', api.overview, name='api_dashboard_overview'),
]
