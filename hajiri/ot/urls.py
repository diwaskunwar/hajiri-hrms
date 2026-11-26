from django.urls import path

from . import api

urlpatterns = [
    # JSON API (TS paths; DRF views in api.py)
    path('api/v1/ot/policy', api.PolicyView.as_view(), name='api_policy'),
    path('api/v1/ot/requests', api.RequestsView.as_view(), name='api_requests'),
    path('api/v1/ot/requests/bulk', api.RequestsBulkView.as_view(), name='api_requests_bulk'),
    path('api/v1/ot/requests/<str:id>', api.RequestView.as_view(), name='api_request'),
    path('api/v1/ot/requests/<str:id>/cancel', api.RequestCancelView.as_view(), name='api_request_cancel'),
    path('api/v1/ot/unapproved', api.UnapprovedView.as_view(), name='api_unapproved'),
    path('api/v1/ot/slips', api.SlipsView.as_view(), name='api_slips'),
    path('api/v1/ot/slips/bulk-approve', api.SlipsBulkApproveView.as_view(), name='api_slips_bulk_approve'),
    path('api/v1/ot/slips/<str:id>/approve', api.SlipApproveView.as_view(), name='api_slip_approve'),
    path('api/v1/ot/slips/<str:id>/reject', api.SlipRejectView.as_view(), name='api_slip_reject'),
    path('api/v1/ot/slips/<str:id>/comp-off', api.SlipCompOffView.as_view(), name='api_slip_comp_off'),
    path('api/v1/ot/slips/<str:id>/substitute-leave', api.SlipSubstituteLeaveView.as_view(),
         name='api_slip_substitute_leave'),
    path('api/v1/ot/register', api.RegisterView.as_view(), name='api_register'),
]
