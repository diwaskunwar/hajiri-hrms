"""
Workforce JSON API under /api/v1/workforce. DRF views with the project defaults
(hajiri.core.api); every rule, role check and validation stays in the service modules, so the pages and the API
answer the same way. Ids of another company are not found.
"""
from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from hajiri.core.api import SameOriginAuthentication

from . import allowances, catalog, org, placement, reports, rotation, shopfloor, work_week, working_time
from .serializers import (
    AllowanceEndIn, AllowanceRuleIn, ApplyIn, CategoryIn, ContractorIn, CostCentreIn, CrewIn, DevicePinIn, MembersIn,
    PatternIn,
    PlacementIn,
)

OK = {'ok': True}


def _created(data) -> Response:
    return Response(data, status=status.HTTP_201_CREATED)


class ApiView(APIView):
    authentication_classes = [SameOriginAuthentication]


# ---------------------------------------------------------------- cost centres

class CostCentresView(ApiView):
    @extend_schema(operation_id='workforce_cost_centres', responses=dict)
    def get(self, request):
        return Response({'costCentres': org.list_cost_centres(request.user)})

    @extend_schema(operation_id='workforce_cost_centre_create', request=CostCentreIn, responses={201: dict})
    def post(self, request):
        return _created({'costCentre': org.create_cost_centre(request.user, request.data)})


class CostCentreView(ApiView):
    @extend_schema(operation_id='workforce_cost_centre_update', request=CostCentreIn, responses=dict)
    def patch(self, request, id):
        return Response({'costCentre': org.update_cost_centre(request.user, id, request.data)})

    @extend_schema(operation_id='workforce_cost_centre_delete', responses=dict)
    def delete(self, request, id):
        org.delete_cost_centre(request.user, id)
        return Response(OK)


# ---------------------------------------------------------------- one person's placement

class PlacementView(ApiView):
    @extend_schema(operation_id='workforce_placement', responses=dict)
    def get(self, request, id):
        return Response(placement.placement(request.user, id))

    @extend_schema(operation_id='workforce_placement_set', request=PlacementIn, responses=dict)
    def put(self, request, id):
        return Response(placement.set_placement(request.user, id, request.data))


# ---------------------------------------------------------------- worker categories

class CategoriesView(ApiView):
    @extend_schema(operation_id='workforce_categories', responses=dict)
    def get(self, request):
        return Response({'categories': catalog.list_categories(request.user)})

    @extend_schema(operation_id='workforce_category_create', request=CategoryIn, responses={201: dict})
    def post(self, request):
        return _created({'category': catalog.create_category(request.user, request.data)})


class CategoryStarterView(ApiView):
    @extend_schema(operation_id='workforce_category_starter', request=None, responses=dict)
    def post(self, request):
        """Add the usual categories the company does not have yet, with neutral settings."""
        return Response({'categories': catalog.add_starter_categories(request.user)})


class CategoryView(ApiView):
    @extend_schema(operation_id='workforce_category_update', request=CategoryIn, responses=dict)
    def patch(self, request, id):
        return Response({'category': catalog.update_category(request.user, id, request.data)})

    @extend_schema(operation_id='workforce_category_delete', responses=dict)
    def delete(self, request, id):
        catalog.delete_category(request.user, id)
        return Response(OK)


# ---------------------------------------------------------------- labour suppliers

class ContractorsView(ApiView):
    @extend_schema(operation_id='workforce_contractors', responses=dict)
    def get(self, request):
        return Response({'contractors': catalog.list_contractors(request.user)})

    @extend_schema(operation_id='workforce_contractor_create', request=ContractorIn, responses={201: dict})
    def post(self, request):
        return _created({'contractor': catalog.create_contractor(request.user, request.data)})


class ContractorView(ApiView):
    @extend_schema(operation_id='workforce_contractor_update', request=ContractorIn, responses=dict)
    def patch(self, request, id):
        return Response({'contractor': catalog.update_contractor(request.user, id, request.data)})

    @extend_schema(operation_id='workforce_contractor_delete', responses=dict)
    def delete(self, request, id):
        catalog.delete_contractor(request.user, id)
        return Response(OK)


# ---------------------------------------------------------------- reports

class HeadcountView(ApiView):
    @extend_schema(operation_id='workforce_headcount', responses=dict)
    def get(self, request):
        """Headcount on ?date= by cost centre, worker category and engagement (direct and contract side by side)."""
        return Response(reports.headcount(request.user, request.query_params.dict()))


# ---------------------------------------------------------------- rotations

class PatternsView(ApiView):
    @extend_schema(operation_id='workforce_patterns', responses=dict)
    def get(self, request):
        return Response({'patterns': rotation.list_patterns(request.user)})

    @extend_schema(operation_id='workforce_pattern_create', request=PatternIn, responses={201: dict})
    def post(self, request):
        return _created({'pattern': rotation.create_pattern(request.user, request.data)})


class PatternView(ApiView):
    @extend_schema(operation_id='workforce_pattern_update', request=PatternIn, responses=dict)
    def patch(self, request, id):
        return Response({'pattern': rotation.update_pattern(request.user, id, request.data)})

    @extend_schema(operation_id='workforce_pattern_delete', responses=dict)
    def delete(self, request, id):
        rotation.delete_pattern(request.user, id)
        return Response(OK)


class CrewsView(ApiView):
    @extend_schema(operation_id='workforce_crews', responses=dict)
    def get(self, request):
        return Response({'crews': rotation.list_crews(request.user)})

    @extend_schema(operation_id='workforce_crew_create', request=CrewIn, responses={201: dict})
    def post(self, request):
        return _created({'crew': rotation.create_crew(request.user, request.data)})


class CrewView(ApiView):
    @extend_schema(operation_id='workforce_crew_update', request=CrewIn, responses=dict)
    def patch(self, request, id):
        return Response({'crew': rotation.update_crew(request.user, id, request.data)})

    @extend_schema(operation_id='workforce_crew_delete', responses=dict)
    def delete(self, request, id):
        rotation.delete_crew(request.user, id)
        return Response(OK)


class CrewMembersView(ApiView):
    @extend_schema(operation_id='workforce_crew_members', responses=dict)
    def get(self, request, id):
        return Response({'members': rotation.crew_members(request.user, id)})

    @extend_schema(operation_id='workforce_crew_members_add', request=MembersIn, responses=dict)
    def post(self, request, id):
        return Response({'members': rotation.add_members(request.user, id, request.data)})


class CrewMembersRemoveView(ApiView):
    @extend_schema(operation_id='workforce_crew_members_remove', request=MembersIn, responses=dict)
    def post(self, request, id):
        return Response({'members': rotation.remove_members(request.user, id, request.data)})


class RotationApplyView(ApiView):
    @extend_schema(operation_id='workforce_rotation_apply', request=ApplyIn, responses=dict)
    def post(self, request):
        """Write the crews' patterns into the roster over a date range (dryRun: true previews without writing)."""
        return Response(rotation.apply_rotation(request.user, request.data))


class WorkWeekView(ApiView):
    @extend_schema(operation_id='workforce_work_week', responses=dict)
    def get(self, request):
        """Company and branch defaults, who is on which weekly days off and shift, and who differs from the default."""
        return Response(work_week.overview(request.user))


class WorkWeekApplyView(ApiView):
    @extend_schema(operation_id='workforce_work_week_apply', request=work_week.ApplyIn, responses=dict)
    def post(self, request):
        """Give a group the same weekly days off and/or shift (dryRun: true previews without writing)."""
        return Response(work_week.apply(request.user, request.data))


class WorkingTimeView(ApiView):
    @extend_schema(operation_id='workforce_working_time', responses=dict)
    def get(self, request):
        """Working-time warnings of the roster over a date range (warnings only; nothing is blocked)."""
        return Response(working_time.report(request.user, request.query_params.dict()))


# ---------------------------------------------------------------- shop-floor access

class ShopFloorView(ApiView):
    @extend_schema(operation_id='workforce_shop_floor', responses=dict)
    def get(self, request, id):
        """Sign-in PIN and branch device PINs of a person (never a secret)."""
        return Response(shopfloor.shop_floor(request.user, id))


class SignInPinView(ApiView):
    @extend_schema(operation_id='workforce_sign_in_pin_issue', request=None, responses=dict)
    def post(self, request, id):
        """A new random sign-in PIN for the person's account (employee role alone), shown once in this response."""
        return Response(shopfloor.issue_sign_in_pin(request.user, id))

    @extend_schema(operation_id='workforce_sign_in_pin_remove', responses=dict)
    def delete(self, request, id):
        shopfloor.remove_sign_in_pin(request.user, id)
        return Response(OK)


class DevicePinView(ApiView):
    @extend_schema(operation_id='workforce_device_pin_set', request=DevicePinIn, responses=dict)
    def put(self, request, id):
        """The person's terminal user number on every terminal of a branch, from today or a later date."""
        return Response(shopfloor.set_device_pin(request.user, id, request.data))


class DevicePinEndView(ApiView):
    @extend_schema(operation_id='workforce_device_pin_end', request=DevicePinIn, responses=dict)
    def post(self, request, id):
        return Response(shopfloor.end_device_pin(request.user, id, request.data))


# ---------------------------------------------------------------- industrial pay

class AllowanceRulesView(ApiView):
    @extend_schema(operation_id='workforce_allowance_rules', responses=dict)
    def get(self, request):
        """Shift and night allowance rules, and the attendance policy's night window (null when it is off)."""
        return Response(allowances.list_rules(request.user))

    @extend_schema(operation_id='workforce_allowance_rule_create', request=AllowanceRuleIn, responses={201: dict})
    def post(self, request):
        return _created(allowances.create_rule(request.user, request.data))


class AllowanceRuleView(ApiView):
    @extend_schema(operation_id='workforce_allowance_rule_delete', responses=dict)
    def delete(self, request, id):
        """Only a rule no payslip used (409 otherwise: end it instead)."""
        return Response(allowances.delete_rule(request.user, id))


class AllowanceRuleEndView(ApiView):
    @extend_schema(operation_id='workforce_allowance_rule_end', request=AllowanceEndIn, responses=dict)
    def post(self, request, id):
        return Response(allowances.end_rule(request.user, id, request.data))


class CostCentreTotalsView(ApiView):
    @extend_schema(operation_id='workforce_cost_centre_totals', responses=dict)
    def get(self, request):
        """A pay run's labour cost by the cost centre each person was paid under (?runId=)."""
        return Response(reports.cost_centre_totals(request.user, request.query_params.dict()))
