"""
Shifts JSON API for Bearer-token clients and integrations: the TS routes under /api/v1/shifts (routes.ts), with the
same paths, bodies, answers and status codes. DRF views with the project defaults (hajiri.core.api:
HajiriAuthentication, IsSignedIn, the TS error shape, JsonRenderer). The services check roles, company and manager
scope themselves (with the TS messages) and validate the bodies, so the views stay thin.
"""
from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from hajiri.core.api import IsSignedIn

from . import bs_calendar_api, elections, holiday_adjustments, holiday_calendars, holidays, sec41, services
from .serializers import (
    AdjustmentDismissIn, AdjustmentQueryIn, AdjustmentSettleIn, ApplyDefaultsIn, AssignIn, BsMonthsQueryIn, CalendarQueryIn,
    CopyWeekIn, CorrectionIn, CorrectionPreviewIn, ElectionIn, ElectionQueryIn, HolidayCalendarIn,
    HolidayCancelIn, HolidayIn, HolidayQueryIn, ImportDefaultIn, LocationIn, PublishCalendarIn, PublishIn,
    RosterDeleteIn, RosterPutIn, RosterQueryIn, ShiftIn,
)

# Any one path segment: the services parse it (z.uuid() answered 400 'Invalid UUID', not 404).
ID = '[^/]+'


def _query(request) -> dict:
    return request.query_params.dict()


def _shift_json(row: dict) -> dict:
    """The TS row: assigned_employees was a count(*) (int8), which node-postgres returned as a string."""
    return {**row, 'assigned_employees': str(row['assigned_employees'])}


class ShiftViewSet(viewsets.ViewSet):
    """/api/v1/shifts[/<id>]: everyone reads the company's shifts; attendance admins and HR change them."""
    permission_classes = [IsSignedIn]
    lookup_value_regex = ID

    @extend_schema(operation_id='api_v1_shifts_list', responses=dict)
    def list(self, request):
        return Response({'shifts': [_shift_json(r) for r in services.shifts(request.user)]})

    @extend_schema(request=ShiftIn, responses={201: dict})
    def create(self, request):
        return Response(services.create_shift(request.user, request.data), status=status.HTTP_201_CREATED)

    @extend_schema(responses=dict)
    def retrieve(self, request, pk=None):
        return Response({'shift': _shift_json(services.get_shift(request.user, pk))})

    @extend_schema(request=ShiftIn(partial=True), responses=dict)
    def partial_update(self, request, pk=None):
        return Response(services.update_shift(request.user, pk, request.data))

    @extend_schema(request=None, responses=dict)
    def destroy(self, request, pk=None):
        return Response(services.delete_shift(request.user, pk))

    @extend_schema(request=AssignIn, responses={201: dict})
    @action(detail=False, methods=['post'])
    def assign(self, request):
        return Response(services.assign_shift(request.user, request.data), status=status.HTTP_201_CREATED)

    @extend_schema(parameters=[CalendarQueryIn], responses=dict)
    @action(detail=False)
    def calendar(self, request):
        return Response(services.calendar(request.user, _query(request)))


class HolidayViewSet(viewsets.ViewSet):
    """/api/v1/shifts/holidays[/<id>|/import-default|/defaults|/defaults/apply|/<id>/elections]."""
    permission_classes = [IsSignedIn]
    lookup_value_regex = ID

    @extend_schema(parameters=[HolidayQueryIn], responses=dict)
    def list(self, request):
        return Response({'holidays': services.holidays(request.user, _query(request))})

    @extend_schema(request=HolidayIn, responses={201: dict})
    def create(self, request):
        return Response(services.create_holiday(request.user, request.data), status=status.HTTP_201_CREATED)

    @extend_schema(request=HolidayIn(partial=True), responses=dict)
    def partial_update(self, request, pk=None):
        return Response(services.update_holiday(request.user, pk, request.data))

    @extend_schema(request=HolidayCancelIn, responses=dict)
    def destroy(self, request, pk=None):
        """Cancels the holiday: the row is kept with who cancelled it, when and why."""
        return Response(services.delete_holiday(request.user, pk, request.data))

    @extend_schema(request=ImportDefaultIn, responses=dict)
    @action(detail=False, methods=['post'], url_path='import-default')
    def import_default(self, request):
        return Response(services.import_default_holidays(request.user, request.data))

    @extend_schema(parameters=[ImportDefaultIn], responses=dict)
    @action(detail=False, methods=['get'])
    def defaults(self, request):
        """The official list for a BS year against the company's holidays: missing days, days awaiting a MoHA notice,
        and corrections to existing holidays."""
        return Response(holidays.defaults(request.user, _query(request)))

    @extend_schema(request=ApplyDefaultsIn, responses=dict)
    @action(detail=False, methods=['post'], url_path='defaults/apply')
    def apply_defaults(self, request):
        return Response(holidays.apply_defaults(request.user, request.data))

    @extend_schema(request=None, responses=dict)
    @action(detail=True, methods=['get'], url_path='elections')
    def electors(self, request, pk=None):
        """Who elected an optional holiday (HR and attendance admins)."""
        return Response(elections.electors(request.user, pk))


class HolidayCalendarViewSet(viewsets.ViewSet):
    """/api/v1/shifts/holiday-calendars[/<bsYear>[/publish]]: the company's holiday calendar per BS year, built as a
    draft and then published (HR and attendance admins)."""
    permission_classes = [IsSignedIn]
    lookup_value_regex = '[0-9]+'      # the year itself is checked by the service (404 outside 2000-2200)

    @extend_schema(responses=dict)
    def list(self, request):
        return Response(holiday_calendars.list_calendars(request.user))

    @extend_schema(request=HolidayCalendarIn, responses={201: dict})
    def create(self, request):
        return Response(holiday_calendars.create_calendar(request.user, request.data), status=status.HTTP_201_CREATED)

    @extend_schema(responses=dict)
    def retrieve(self, request, pk=None):
        return Response(holiday_calendars.get_calendar(request.user, pk))

    @extend_schema(request=PublishCalendarIn, responses=dict)
    @action(detail=True, methods=['post'])
    def publish(self, request, pk=None):
        return Response(holiday_calendars.publish_calendar(request.user, pk, request.data))

    @extend_schema(responses=dict)
    @action(detail=True, methods=['get'])
    def sec41(self, request, pk=None):
        """The Labour Act Sec 41 check of the year's calendar, per employee (a draft is checked as if published)."""
        return Response(sec41.report(request.user, pk))


class HolidayAdjustmentViewSet(viewsets.ViewSet):
    """/api/v1/shifts/holiday-adjustments[/<id>/dismiss|settle]: holiday changes that would alter a day payroll has
    locked, or overtime already approved or paid; nothing locked is rewritten (shifts/holiday_adjustments.py)."""
    permission_classes = [IsSignedIn]
    lookup_value_regex = ID

    @extend_schema(parameters=[AdjustmentQueryIn], responses=dict)
    def list(self, request):
        return Response(holiday_adjustments.list_adjustments(request.user, _query(request)))

    @extend_schema(request=AdjustmentDismissIn, responses=dict)
    @action(detail=True, methods=['post'])
    def dismiss(self, request, pk=None):
        return Response(holiday_adjustments.dismiss(request.user, pk, request.data))

    @extend_schema(request=AdjustmentSettleIn, responses=dict)
    @action(detail=True, methods=['post'])
    def settle(self, request, pk=None):
        return Response(holiday_adjustments.settle(request.user, pk, request.data))


class BsCalendarViewSet(viewsets.ViewSet):
    """/api/v1/shifts/bs-calendar[/months|/corrections[/preview|/<id>[/cancel]]]: the BS month lengths in force with
    their provenance (official, secondary or projected), and their corrections (a platform administrator proposes, a
    second one approves in Approvals; hajiri/core/bs_corrections.py)."""
    permission_classes = [IsSignedIn]

    @extend_schema(responses=dict)
    def calendar(self, request):
        return Response(bs_calendar_api.calendar(request.user))

    @extend_schema(parameters=[BsMonthsQueryIn], responses=dict)
    def months(self, request):
        return Response(bs_calendar_api.months(request.user, _query(request)))

    @extend_schema(responses=dict)
    def corrections(self, request):
        return Response(bs_calendar_api.corrections(request.user))

    @extend_schema(request=CorrectionIn, responses={201: dict})
    def propose(self, request):
        return Response(bs_calendar_api.propose(request.user, request.data), status=status.HTTP_201_CREATED)

    @extend_schema(request=CorrectionPreviewIn, responses=dict)
    def preview(self, request):
        return Response(bs_calendar_api.preview(request.user, request.data))

    @extend_schema(responses=dict)
    def correction(self, request, pk=None):
        return Response(bs_calendar_api.correction(request.user, pk))

    @extend_schema(request=None, responses=dict)
    def cancel(self, request, pk=None):
        return Response(bs_calendar_api.cancel(request.user, pk))


class HolidayElectionViewSet(viewsets.ViewSet):
    """/api/v1/shifts/holiday-elections[/<id>]: the optional holidays an employee takes (self, or HR for anyone)."""
    permission_classes = [IsSignedIn]
    lookup_value_regex = ID

    @extend_schema(parameters=[ElectionQueryIn], responses=dict)
    def list(self, request):
        return Response(elections.options(request.user, _query(request)))

    @extend_schema(request=ElectionIn, responses={201: dict})
    def create(self, request):
        return Response(elections.elect(request.user, request.data), status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses=dict)
    def destroy(self, request, pk=None):
        return Response(elections.withdraw(request.user, pk))


class LocationViewSet(viewsets.ViewSet):
    """/api/v1/shifts/locations[/<id>]: the mobile clock-in geofences."""
    permission_classes = [IsSignedIn]
    lookup_value_regex = ID

    @extend_schema(responses=dict)
    def list(self, request):
        return Response({'locations': services.locations(request.user)})

    @extend_schema(request=LocationIn, responses={201: dict})
    def create(self, request):
        return Response(services.create_location(request.user, request.data), status=status.HTTP_201_CREATED)

    @extend_schema(request=LocationIn(partial=True), responses=dict)
    def partial_update(self, request, pk=None):
        return Response(services.update_location(request.user, pk, request.data))

    @extend_schema(request=None, responses=dict)
    def destroy(self, request, pk=None):
        return Response(services.delete_location(request.user, pk))


class RosterViewSet(viewsets.ViewSet):
    """/api/v1/shifts/roster: GET the grid, PUT cells, DELETE a cell; /copy-week and /publish."""
    permission_classes = [IsSignedIn]

    @extend_schema(parameters=[RosterQueryIn], responses=dict)
    def list(self, request):
        return Response(services.roster(request.user, _query(request)))

    @extend_schema(request=RosterPutIn, responses=dict)
    def save(self, request):
        return Response(services.save_roster(request.user, request.data))

    @extend_schema(request=RosterDeleteIn, responses=dict)
    def clear(self, request):
        return Response(services.clear_roster(request.user, request.data))

    @extend_schema(request=CopyWeekIn, responses=dict)
    @action(detail=False, methods=['post'], url_path='copy-week')
    def copy_week(self, request):
        return Response(services.copy_week(request.user, request.data))

    @extend_schema(request=PublishIn, responses=dict)
    @action(detail=False, methods=['post'])
    def publish(self, request):
        return Response(services.publish_roster(request.user, request.data))


class GraceForAllView(APIView):
    """PUT /api/v1/shifts/grace-all {graceInMin, graceOutMin}: the same grace on every shift of the company."""
    permission_classes = [IsSignedIn]

    @extend_schema(operation_id='shifts_grace_all', request=dict, responses=dict)
    def put(self, request):
        return Response(services.grace_for_all(request.user, request.data if isinstance(request.data, dict) else {}))
