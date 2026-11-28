from django.urls import path

from . import api

P = 'api/v1/talent'

urlpatterns = [
    path(f'{P}/nine-box', api.NineBoxView.as_view(), name='api_talent_nine_box'),
    path(f'{P}/reviews/<str:id>/potential', api.PotentialView.as_view(), name='api_talent_potential'),
    path(f'{P}/hiring-analytics', api.HiringAnalyticsView.as_view(), name='api_talent_hiring_analytics'),
]
