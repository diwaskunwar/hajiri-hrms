from django.urls import path

from . import api

urlpatterns = [
    path('api/v1/privacy/retention', api.retention, name='api_retention'),
    path('api/v1/privacy/retention/report', api.retention_report, name='api_retention_report'),
    path('api/v1/privacy/retention/sign-off', api.retention_sign_off, name='api_retention_sign_off'),
    path('api/v1/privacy/retention/disable', api.retention_disable, name='api_retention_disable'),
]
