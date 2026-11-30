"""
Jobs JSON API under /api/v1/jobs. The catalogue, job descriptions and merit cycles are HR's and payroll
administrators' (merit approval needs a second one of them); every employee reads and acknowledges their own job
description.
"""
from __future__ import annotations

from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from hajiri.core.api import IsSignedIn, SameOriginAuthentication
from hajiri.core.auth import company_id_of, has_role
from hajiri.core.errors import ForbiddenError
from hajiri.core.validation import plain, validate
from hajiri.esign.services import check_password
from hajiri.integrations.auth_api import _reauthenticate

from . import catalogue, jd, merit, positions
from .serializers import (
    AckIn, ArrearsIn, CycleIn, FamilyIn, GradeIn, HolderIn, JdIn, PlaceIn, PlanIn, PositionIn, ProposalIn, ReasonIn, RuleIn,
)


def hr_company(user) -> str:
    if not has_role(user, 'hr', 'payroll_admin'):
        raise ForbiddenError('Job architecture is open to HR and payroll administrators.')
    return company_id_of(user)


def _body(serializer, request, **kw) -> dict:
    return plain(validate(serializer, request.data, **kw))


class ApiView(APIView):
    authentication_classes = [SameOriginAuthentication]
    permission_classes = [IsSignedIn]


# ---------------------------------------------------------------- catalogue

class CatalogueView(ApiView):
    @extend_schema(operation_id='jobs_catalogue', responses=dict)
    def get(self, request):
        c = hr_company(request.user)
        return Response({'families': catalogue.families(c), 'grades': catalogue.grades(c), 'designations': catalogue.designations(c)})


class FamiliesView(ApiView):
    @extend_schema(operation_id='jobs_family_create', request=FamilyIn, responses={201: dict})
    def post(self, request):
        c = hr_company(request.user)
        return Response({'family': catalogue.save_family(c, _body(FamilyIn, request), request.user.id)}, status=status.HTTP_201_CREATED)


class FamilyView(ApiView):
    @extend_schema(operation_id='jobs_family_update', request=FamilyIn, responses=dict)
    def put(self, request, id):
        c = hr_company(request.user)
        return Response({'family': catalogue.save_family(c, _body(FamilyIn, request), request.user.id, id)})

    @extend_schema(operation_id='jobs_family_delete', responses={204: None})
    def delete(self, request, id):
        catalogue.delete_family(hr_company(request.user), id, request.user.id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class GradesView(ApiView):
    @extend_schema(operation_id='jobs_grade_create', request=GradeIn, responses={201: dict})
    def post(self, request):
        c = hr_company(request.user)
        return Response({'grade': catalogue.save_grade(c, _body(GradeIn, request), request.user.id)}, status=status.HTTP_201_CREATED)


class GradeView(ApiView):
    @extend_schema(operation_id='jobs_grade_update', request=GradeIn, responses=dict)
    def put(self, request, id):
        c = hr_company(request.user)
        return Response({'grade': catalogue.save_grade(c, _body(GradeIn, request), request.user.id, id)})

    @extend_schema(operation_id='jobs_grade_delete', responses={204: None})
    def delete(self, request, id):
        catalogue.delete_grade(hr_company(request.user), id, request.user.id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class PlaceView(ApiView):
    @extend_schema(operation_id='jobs_designation_place', request=PlaceIn, responses=dict)
    def put(self, request, id):
        c = hr_company(request.user)
        b = validate(PlaceIn, request.data)
        b = {k: (str(v) if v else None) for k, v in b.items()}
        return Response({'designation': catalogue.place_designation(c, id, b, request.user.id)})


class BandsView(ApiView):
    @extend_schema(operation_id='jobs_pay_bands', responses=dict)
    def get(self, request):
        return Response(catalogue.band_report(hr_company(request.user), merit.today()))


# ---------------------------------------------------------------- job descriptions

class JdsView(ApiView):
    @extend_schema(operation_id='jobs_jds', responses=dict)
    def get(self, request):
        return Response({'jds': jd.library(hr_company(request.user))})

    @extend_schema(operation_id='jobs_jd_create', request=JdIn, responses={201: dict})
    def post(self, request):
        c = hr_company(request.user)
        b = _body(JdIn, request)
        if not b.get('designationId'):
            from hajiri.core.errors import BadRequestError
            raise BadRequestError('designationId is required')
        return Response({'jd': jd.create_draft(c, b, request.user.id)}, status=status.HTTP_201_CREATED)


class JdView(ApiView):
    @extend_schema(operation_id='jobs_jd', responses=dict)
    def get(self, request, id):
        return Response({'jd': jd.get(hr_company(request.user), id)})

    @extend_schema(operation_id='jobs_jd_update', request=JdIn, responses=dict)
    def put(self, request, id):
        c = hr_company(request.user)
        return Response({'jd': jd.update_draft(c, id, _body(JdIn, request), request.user.id)})

    @extend_schema(operation_id='jobs_jd_delete', responses={204: None})
    def delete(self, request, id):
        jd.delete_draft(hr_company(request.user), id, request.user.id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class JdActionView(ApiView):
    ACTIONS = {'publish': jd.publish, 'retire': jd.retire, 'new-version': jd.new_version}

    @extend_schema(operation_id='jobs_jd_action', responses=dict)
    def post(self, request, id, action):
        if action == 'job-posting':
            hr_company(request.user)
            return Response(jd.make_job_posting(request.user, id), status=status.HTTP_201_CREATED)
        fn = self.ACTIONS.get(action)
        if not fn:
            from hajiri.core.errors import NotFoundError
            raise NotFoundError('unknown action')
        return Response({'jd': fn(hr_company(request.user), id, request.user.id)})


class MyJdView(ApiView):
    @extend_schema(operation_id='jobs_my_jd', responses=dict)
    def get(self, request):
        return Response(jd.mine(company_id_of(request.user), request.user.employee_id))


class MyJdAckView(ApiView):
    @extend_schema(operation_id='jobs_my_jd_ack', request=AckIn, responses=dict)
    def post(self, request, id):
        body = request.data if isinstance(request.data, dict) else {}
        _reauthenticate(request, check_password, request.user, str(body.get('password') or ''))
        b = validate(AckIn, request.data)
        return Response(jd.acknowledge(company_id_of(request.user), request.user.id, request.user.employee_id, id, b['typedName']))


# ---------------------------------------------------------------- merit cycles

class CyclesView(ApiView):
    @extend_schema(operation_id='jobs_merit_cycles', responses=dict)
    def get(self, request):
        c = hr_company(request.user)
        return Response({'cycles': merit.cycles(c), 'perfCycles': merit.perf_cycles(c), 'defaultMatrix': merit.DEFAULT_MATRIX})

    @extend_schema(operation_id='jobs_merit_cycle_create', request=CycleIn, responses={201: dict})
    def post(self, request):
        c = hr_company(request.user)
        return Response(merit.create(c, _body(CycleIn, request), request.user.id), status=status.HTTP_201_CREATED)


class CycleView(ApiView):
    @extend_schema(operation_id='jobs_merit_cycle', responses=dict)
    def get(self, request, id):
        return Response(merit.detail(hr_company(request.user), id))

    @extend_schema(operation_id='jobs_merit_cycle_update', request=CycleIn, responses=dict)
    def put(self, request, id):
        c = hr_company(request.user)
        return Response(merit.update(c, id, _body(CycleIn, request), request.user.id))


class CycleActionView(ApiView):
    @extend_schema(operation_id='jobs_merit_cycle_action', responses=dict)
    def post(self, request, id, action):
        c = hr_company(request.user)
        u = request.user
        if action == 'build':
            return Response(merit.build(c, id, u.id))
        if action == 'submit':
            return Response(merit.submit(c, id, u.id))
        if action == 'send-back':
            return Response(merit.send_back(c, id, u.id, validate(ReasonIn, request.data)['reason']))
        if action == 'approve':
            return Response(merit.approve(c, id, u.id, u.employee_id))
        if action == 'apply':
            return Response(merit.apply(c, id, u.id, u.employee_id))
        if action == 'cancel':
            return Response(merit.cancel(c, id, u.id))
        if action == 'arrears-run':
            return Response(merit.make_arrears_run(u, id, str(validate(ArrearsIn, request.data)['periodId'])),
                            status=status.HTTP_201_CREATED)
        from hajiri.core.errors import NotFoundError
        raise NotFoundError('unknown action')


class ProposalView(ApiView):
    @extend_schema(operation_id='jobs_merit_proposal_update', request=ProposalIn, responses=dict)
    def put(self, request, id, pid):
        c = hr_company(request.user)
        return Response(merit.set_proposal(c, id, pid, _body(ProposalIn, request), request.user.id))


# ---------------------------------------------------------------- positions and headcount plan

class PositionsView(ApiView):
    @extend_schema(operation_id='jobs_positions', responses=dict)
    def get(self, request):
        return Response(positions.list_positions(hr_company(request.user)))

    @extend_schema(operation_id='jobs_position_create', request=PositionIn, responses={201: dict})
    def post(self, request):
        c = hr_company(request.user)
        return Response({'position': positions.save_position(c, _body(PositionIn, request), request.user.id)},
                        status=status.HTTP_201_CREATED)


class PositionView(ApiView):
    @extend_schema(operation_id='jobs_position_update', request=PositionIn, responses=dict)
    def put(self, request, id):
        c = hr_company(request.user)
        return Response({'position': positions.save_position(c, _body(PositionIn, request), request.user.id, id)})

    @extend_schema(operation_id='jobs_position_delete', responses={204: None})
    def delete(self, request, id):
        positions.delete_position(hr_company(request.user), id, request.user.id)
        return Response(status=status.HTTP_204_NO_CONTENT)


class PositionHolderView(ApiView):
    @extend_schema(operation_id='jobs_position_holder', request=HolderIn, responses=dict)
    def put(self, request, id):
        c = hr_company(request.user)
        b = _body(HolderIn, request)
        return Response({'position': positions.set_holder(c, id, b.get('employeeId'), b.get('since'), request.user.id,
                                                          move=b.get('move', False))})


class PositionsFromStaffView(ApiView):
    @extend_schema(operation_id='jobs_positions_from_staff', responses=dict)
    def post(self, request):
        c = hr_company(request.user)
        made = positions.make_from_staff(c, request.user.id)
        return Response({**made, **positions.list_positions(c)})


class PositionRuleView(ApiView):
    @extend_schema(operation_id='jobs_positions_rule', request=RuleIn, responses=dict)
    def put(self, request):
        c = hr_company(request.user)
        positions.set_require_for_hiring(c, _body(RuleIn, request)['requireForHiring'], request.user.id)
        return Response(positions.list_positions(c))


class VacantPositionsView(ApiView):
    """For the hiring request form: anyone who may raise a hiring request picks from the vacant positions."""
    @extend_schema(operation_id='jobs_positions_vacant', responses=dict)
    def get(self, request):
        from hajiri.core.settings_store import get_setting
        if not has_role(request.user, 'hr', 'payroll_admin', 'recruiter', 'manager'):
            raise ForbiddenError('Only people who can raise hiring requests see vacant positions.')
        c = company_id_of(request.user)
        rows = [{k: p[k] for k in ('id', 'code', 'title', 'designation', 'department', 'branch', 'orgUnitId', 'branchId',
                                   'budgetMonthly')} for p in positions.vacant_positions(c)]
        return Response({'positions': rows, 'required': bool(get_setting(c, positions.REQUIRE_KEY, False))})


class HeadcountPlanView(ApiView):
    @extend_schema(operation_id='jobs_headcount_plan', responses=dict)
    def get(self, request):
        fy = request.query_params.get('fiscalYear')
        return Response(positions.plan(hr_company(request.user), int(fy) if fy and fy.isdigit() else None))

    @extend_schema(operation_id='jobs_headcount_plan_save', request=PlanIn, responses=dict)
    def put(self, request):
        c = hr_company(request.user)
        return Response(positions.save_plan(c, _body(PlanIn, request), request.user.id))
