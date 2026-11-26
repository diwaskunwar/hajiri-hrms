"""
Contractor payments JSON API under /api/v1/contractors. DRF views with the project defaults (hajiri.core.api); every
rule, role check and validation stays in the service modules. The module can be switched off per company (feature
'contractors'), and only HR and payroll administrators reach it. Ids of another company are not found.

The contractor directory itself is the shared one under /api/v1/workforce/contractors (hajiri/workforce/catalog.py).
"""
from __future__ import annotations

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from hajiri.core.api import FeatureEnabled, HasModule, IsSignedIn, SameOriginAuthentication
from hajiri.files.store import stored_file_response
from hajiri.web.csv import csv_response

from . import rates, reports, services
from .serializers import AttendanceBillIn, CancelIn, DecideIn, PayIn, PaymentIn, PaymentUpdateIn, RateEndIn, RateIn

OK = {'ok': True}


class ApiView(APIView):
    authentication_classes = [SameOriginAuthentication]
    permission_classes = [IsSignedIn, FeatureEnabled('contractors'), HasModule('contractors')]


def _created(data) -> Response:
    return Response(data, status=status.HTTP_201_CREATED)


class SummaryView(ApiView):
    @extend_schema(operation_id='contractors_summary', responses=dict)
    def get(self, request):
        return Response(services.summary(request.user))


class TdsCategoriesView(ApiView):
    @extend_schema(operation_id='contractors_tds_categories', responses=dict)
    def get(self, request):
        return Response({'categories': services.tds_categories(request.user, request.query_params.get('on'))})


# ---------------------------------------------------------------- rates

class RatesView(ApiView):
    @extend_schema(operation_id='contractors_rates', responses=dict)
    def get(self, request):
        return Response({'rates': rates.list_rates(request.user, request.query_params.dict())})

    @extend_schema(operation_id='contractors_rate_create', request=RateIn, responses={201: dict})
    def post(self, request):
        return _created({'rate': rates.create_rate(request.user, request.data)})


class RateView(ApiView):
    @extend_schema(operation_id='contractors_rate_delete', responses=dict)
    def delete(self, request, id):
        rates.delete_rate(request.user, id)
        return Response(OK)


class RateEndView(ApiView):
    @extend_schema(operation_id='contractors_rate_end', request=RateEndIn, responses=dict)
    def post(self, request, id):
        return Response({'rate': rates.end_rate(request.user, id, request.data)})


# ---------------------------------------------------------------- payments

class PaymentsView(ApiView):
    @extend_schema(operation_id='contractors_payments', responses=dict)
    def get(self, request):
        return Response({'payments': services.list_payments(request.user, request.query_params.dict())})

    @extend_schema(operation_id='contractors_payment_create', request=PaymentIn, responses={201: dict})
    def post(self, request):
        return _created({'payment': services.create_payment(request.user, request.data)})


class BankListView(ApiView):
    @extend_schema(operation_id='contractors_bank_list', responses={(200, 'text/csv'): OpenApiTypes.STR})
    def get(self, request):
        r = services.bank_list(request.user)
        return csv_response(r['filename'], r['columns'], r['rows'])


class PaymentView(ApiView):
    @extend_schema(operation_id='contractors_payment', responses=dict)
    def get(self, request, id):
        return Response({'payment': services.payment_detail(request.user, id)})

    @extend_schema(operation_id='contractors_payment_update', request=PaymentUpdateIn, responses=dict)
    def patch(self, request, id):
        return Response({'payment': services.update_payment(request.user, id, request.data)})


class PaymentSubmitView(ApiView):
    @extend_schema(operation_id='contractors_payment_submit', request=None, responses=dict)
    def post(self, request, id):
        return Response({'payment': services.submit_payment(request.user, id)})


class PaymentDecideView(ApiView):
    @extend_schema(operation_id='contractors_payment_decide', request=DecideIn, responses=dict)
    def post(self, request, id):
        return Response({'payment': services.decide_payment(request.user, id, request.data)})


class PaymentCancelView(ApiView):
    @extend_schema(operation_id='contractors_payment_cancel', request=CancelIn, responses=dict)
    def post(self, request, id):
        return Response({'payment': services.cancel_payment(request.user, id, request.data)})


class PaymentPayView(ApiView):
    @extend_schema(operation_id='contractors_payment_pay', request=PayIn, responses=dict)
    def post(self, request, id):
        return Response({'payment': services.pay_payment(request.user, id, request.data)})


class PaymentInvoiceView(ApiView):
    @extend_schema(operation_id='contractors_payment_invoice', responses={(200, 'application/octet-stream'): OpenApiTypes.BINARY})
    def get(self, request, id):
        return stored_file_response(services.invoice_file(request.user, id), download=request.query_params.get('download') == '1')


class FromAttendanceView(ApiView):
    @extend_schema(operation_id='contractors_payment_from_attendance', request=AttendanceBillIn, responses={201: dict})
    def post(self, request):
        return _created({'payment': services.create_from_attendance(request.user, request.data)})


class PaymentRefreshView(ApiView):
    @extend_schema(operation_id='contractors_payment_refresh', request=None, responses=dict)
    def post(self, request, id):
        return Response({'payment': services.refresh_from_attendance(request.user, id)})


class WageSheetView(ApiView):
    @extend_schema(operation_id='contractors_wage_sheet', responses={(200, 'text/csv'): OpenApiTypes.STR})
    def get(self, request, id):
        r = services.wage_sheet(request.user, id)
        return csv_response(r['filename'], r['columns'], r['rows'])


def _report(request, fn, name):
    r = fn(request.user, request.query_params.dict())
    if request.query_params.get('format') == 'csv':
        return csv_response(f"contractor-{name}-{r.get('from', '')}", r['columns'], r['rows'])
    return Response(r)


class LedgerView(ApiView):
    @extend_schema(operation_id='contractors_report_ledger', responses=dict)
    def get(self, request):
        return _report(request, reports.ledger, 'ledger')


class TdsRegisterView(ApiView):
    @extend_schema(operation_id='contractors_report_tds', responses=dict)
    def get(self, request):
        return _report(request, reports.tds_register, 'tds-register')


class CostCentresView(ApiView):
    @extend_schema(operation_id='contractors_report_cost_centres', responses=dict)
    def get(self, request):
        return _report(request, reports.cost_centres, 'cost-centres')
