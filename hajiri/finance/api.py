"""
Finance JSON API under /api/v1/finance. HR and payroll administrators only (the payroll module's roles), in the active
company; the rules live in ledger.py, banking.py and statutory.py. Files come back as downloads.
"""
from __future__ import annotations

from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from hajiri.core.api import IsSignedIn, SameOriginAuthentication
from hajiri.core.auth import company_id_of, has_role
from hajiri.core.errors import BadRequestError, ForbiddenError
from hajiri.core.validation import validate

from . import banking, ledger, statutory
from .serializers import AccountIn, BankFileIn, BankFormatIn, DepositIn, ExportIn, MappingIn, VoidIn

FILE = {(200, 'application/octet-stream'): OpenApiTypes.BINARY}


def finance_company(user) -> str:
    if not has_role(user, 'hr', 'payroll_admin'):
        raise ForbiddenError('Finance is open to HR and payroll administrators.')
    return company_id_of(user)


def _download(content: str, filename: str, mime: str) -> HttpResponse:
    res = HttpResponse(content.encode('utf-8'), content_type=f'{mime}; charset=utf-8')
    res['Content-Disposition'] = f'attachment; filename="{filename}"'
    res['Cache-Control'] = 'private, no-store'
    res['X-Content-Type-Options'] = 'nosniff'
    return res


class ApiView(APIView):
    authentication_classes = [SameOriginAuthentication]
    permission_classes = [IsSignedIn]


# ---------------------------------------------------------------- accounting

class AccountsView(ApiView):
    @extend_schema(operation_id='finance_accounts', responses=dict)
    def get(self, request):
        return Response({'accounts': ledger.accounts(finance_company(request.user))})

    @extend_schema(operation_id='finance_account_create', request=AccountIn, responses={201: dict})
    def post(self, request):
        c = finance_company(request.user)
        return Response({'account': ledger.save_account(c, validate(AccountIn, request.data), request.user.id)},
                        status=status.HTTP_201_CREATED)


class AccountView(ApiView):
    @extend_schema(operation_id='finance_account_update', request=AccountIn, responses=dict)
    def put(self, request, id):
        c = finance_company(request.user)
        return Response({'account': ledger.save_account(c, validate(AccountIn, request.data), request.user.id, id)})


class MappingView(ApiView):
    @extend_schema(operation_id='finance_mapping', responses=dict)
    def get(self, request):
        return Response(ledger.mapping(finance_company(request.user)))

    @extend_schema(operation_id='finance_mapping_save', request=MappingIn, responses=dict)
    def put(self, request):
        c = finance_company(request.user)
        b = validate(MappingIn, request.data)
        return Response(ledger.save_mapping(c, [{**i, 'accountId': str(i['accountId']) if i['accountId'] else None}
                                                for i in b['items']], request.user.id))


class JournalsView(ApiView):
    @extend_schema(operation_id='finance_journals', responses=dict)
    def get(self, request):
        c = finance_company(request.user)
        return Response({'entries': ledger.list_entries(c, request.query_params.dict()),
                         'pending': ledger.pending_sources(c)})


class JournalsGenerateView(ApiView):
    @extend_schema(operation_id='finance_journals_generate', request=None, responses=dict)
    def post(self, request):
        return Response(ledger.generate(finance_company(request.user), request.user.id))


class JournalVoidView(ApiView):
    @extend_schema(operation_id='finance_journal_void', request=VoidIn, responses=dict)
    def post(self, request, id):
        c = finance_company(request.user)
        return Response({'entry': ledger.void_entry(c, id, validate(VoidIn, request.data)['reason'], request.user.id)})


class JournalsExportView(ApiView):
    @extend_schema(operation_id='finance_journals_export', request=ExportIn, responses=FILE)
    def post(self, request):
        from hajiri.db.models import Company
        c = finance_company(request.user)
        b = validate(ExportIn, request.data)
        ids = [str(i) for i in b.get('ids') or []]
        if b['format'] == 'tally':
            name = Company.objects.filter(pk=c).values_list('name_en', flat=True).first() or ''
            content, filename = ledger.export_tally(c, ids, request.user.id, name)
            return _download(content, filename, 'application/xml')
        content, filename = ledger.export_csv(c, ids, request.user.id)
        return _download(content, filename, 'text/csv')


# ---------------------------------------------------------------- bank files

class BankFormatsView(ApiView):
    @extend_schema(operation_id='finance_bank_formats', responses=dict)
    def get(self, request):
        return Response({'formats': banking.formats(finance_company(request.user)), 'fields': banking.FIELDS})

    @extend_schema(operation_id='finance_bank_format_create', request=BankFormatIn, responses={201: dict})
    def post(self, request):
        c = finance_company(request.user)
        return Response({'format': banking.save_format(c, validate(BankFormatIn, request.data), request.user.id)},
                        status=status.HTTP_201_CREATED)


class BankFormatView(ApiView):
    @extend_schema(operation_id='finance_bank_format_update', request=BankFormatIn, responses=dict)
    def put(self, request, id):
        c = finance_company(request.user)
        return Response({'format': banking.save_format(c, validate(BankFormatIn, request.data), request.user.id, id)})


class BankFilesView(ApiView):
    @extend_schema(operation_id='finance_bank_files', responses=dict)
    def get(self, request):
        c = finance_company(request.user)
        return Response({'files': banking.list_files(c, request.query_params.get('runId'))})

    @extend_schema(operation_id='finance_bank_file_create', request=BankFileIn, responses={201: dict})
    def post(self, request):
        c = finance_company(request.user)
        b = validate(BankFileIn, request.data)
        return Response({'file': banking.generate(c, str(b['runId']), str(b['formatId']), request.user.id)},
                        status=status.HTTP_201_CREATED)


class BankFileApproveView(ApiView):
    @extend_schema(operation_id='finance_bank_file_approve', request=None, responses=dict)
    def post(self, request, id):
        return Response({'file': banking.approve(finance_company(request.user), id, request.user.id)})


class BankFileVoidView(ApiView):
    @extend_schema(operation_id='finance_bank_file_void', request=None, responses=dict)
    def post(self, request, id):
        return Response({'file': banking.void(finance_company(request.user), id, request.user.id)})


class BankFileDownloadView(ApiView):
    @extend_schema(operation_id='finance_bank_file_download', responses=FILE)
    def get(self, request, id):
        content, filename = banking.download(finance_company(request.user), id, request.user.id)
        return _download(content, filename, 'text/csv')


class PayRunsView(ApiView):
    """Locked pay runs a bank file can be made from."""

    @extend_schema(operation_id='finance_pay_runs', responses=dict)
    def get(self, request):
        from hajiri.core.bsdate import bs_month_name
        from hajiri.db.models import PayrollRun
        from django.db.models import Count, Sum
        c = finance_company(request.user)
        rows = (PayrollRun.objects.for_company(c).filter(locked_at__isnull=False).exclude(status='cancelled')
                .order_by('-period__start_ad', '-locked_at')
                .annotate(n=Count('payslips'), net=Sum('payslips__net'))
                .values('id', 'run_type', 'status', 'period__bs_year', 'period__bs_month', 'n', 'net')[:36])
        return Response({'runs': [{'id': str(r['id']), 'label': bs_month_name(r['period__bs_year'], r['period__bs_month']),
                                   'runType': r['run_type'], 'status': r['status'], 'payslips': r['n'],
                                   'net': f"{r['net'] or 0:.2f}"} for r in rows]})


# ---------------------------------------------------------------- statutory and calendar

class StatutoryView(ApiView):
    @extend_schema(operation_id='finance_statutory', responses=dict)
    def get(self, request):
        c = finance_company(request.user)
        fy = request.query_params.get('fy')
        return Response(statutory.register(c, int(fy) if fy and fy.isdigit() else None))


class DepositsView(ApiView):
    @extend_schema(operation_id='finance_deposit_create', request=DepositIn, responses={201: dict})
    def post(self, request):
        c = finance_company(request.user)
        return Response(statutory.record_deposit(c, validate(DepositIn, request.data), request.user.id),
                        status=status.HTTP_201_CREATED)


class DepositView(ApiView):
    @extend_schema(operation_id='finance_deposit_delete', responses=dict)
    def delete(self, request, id):
        return Response(statutory.delete_deposit(finance_company(request.user), id, request.user.id))


class EtdsView(ApiView):
    @extend_schema(operation_id='finance_etds', responses=FILE)
    def get(self, request):
        finance_company(request.user)
        y, m = request.query_params.get('bsYear', ''), request.query_params.get('bsMonth', '')
        if not (y.isdigit() and m.isdigit()):
            raise BadRequestError('bsYear and bsMonth are required')
        content, filename = statutory.etds_csv(request.user, int(y), int(m))
        return _download(content, filename, 'text/csv')


class CalendarView(ApiView):
    @extend_schema(operation_id='finance_calendar', responses=dict)
    def get(self, request):
        return Response({'items': statutory.calendar(finance_company(request.user))})
