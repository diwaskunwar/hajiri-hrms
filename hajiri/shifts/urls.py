from django.urls import path

# JSON API for Bearer-token clients (TS: /api/v1/shifts/...).
from rest_framework.routers import SimpleRouter

from . import api

roster_api = api.RosterViewSet.as_view({'get': 'list', 'put': 'save', 'delete': 'clear'})
urlpatterns = [
    path('api/v1/shifts/roster', roster_api, name='api-roster'),
    path('api/v1/shifts/grace-all', api.GraceForAllView.as_view(), name='api-shifts-grace-all'),
    path('api/v1/shifts/roster/copy-week', api.RosterViewSet.as_view({'post': 'copy_week'}), name='api-roster-copy-week'),
    path('api/v1/shifts/roster/publish', api.RosterViewSet.as_view({'post': 'publish'}), name='api-roster-publish'),
    path('api/v1/shifts/bs-calendar', api.BsCalendarViewSet.as_view({'get': 'calendar'}), name='api-bs-calendar'),
    path('api/v1/shifts/bs-calendar/months', api.BsCalendarViewSet.as_view({'get': 'months'}), name='api-bs-calendar-months'),
    path('api/v1/shifts/bs-calendar/corrections', api.BsCalendarViewSet.as_view({'get': 'corrections', 'post': 'propose'}),
         name='api-bs-calendar-corrections'),
    path('api/v1/shifts/bs-calendar/corrections/preview', api.BsCalendarViewSet.as_view({'post': 'preview'}),
         name='api-bs-calendar-correction-preview'),
    path('api/v1/shifts/bs-calendar/corrections/<str:pk>', api.BsCalendarViewSet.as_view({'get': 'correction'}),
         name='api-bs-calendar-correction'),
    path('api/v1/shifts/bs-calendar/corrections/<str:pk>/cancel', api.BsCalendarViewSet.as_view({'post': 'cancel'}),
         name='api-bs-calendar-correction-cancel'),
]
router = SimpleRouter(trailing_slash=False)
router.register('api/v1/shifts/holidays', api.HolidayViewSet, basename='api-holiday')
router.register('api/v1/shifts/holiday-elections', api.HolidayElectionViewSet, basename='api-holiday-election')
router.register('api/v1/shifts/holiday-calendars', api.HolidayCalendarViewSet, basename='api-holiday-calendar')
router.register('api/v1/shifts/holiday-adjustments', api.HolidayAdjustmentViewSet, basename='api-holiday-adjustment')
router.register('api/v1/shifts/locations', api.LocationViewSet, basename='api-location')
router.register('api/v1/shifts', api.ShiftViewSet, basename='api-shift')
urlpatterns += router.urls
