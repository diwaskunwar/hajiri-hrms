from django.urls import path

from . import api

P = 'api/v1/contractors'

urlpatterns = [
    path(f'{P}/summary', api.SummaryView.as_view(), name='api_contractors_summary'),
    path(f'{P}/tds-categories', api.TdsCategoriesView.as_view(), name='api_contractors_tds_categories'),
    path(f'{P}/rates', api.RatesView.as_view(), name='api_contractor_rates'),
    path(f'{P}/rates/<str:id>', api.RateView.as_view(), name='api_contractor_rate'),
    path(f'{P}/rates/<str:id>/end', api.RateEndView.as_view(), name='api_contractor_rate_end'),
    path(f'{P}/payments', api.PaymentsView.as_view(), name='api_contractor_payments'),
    path(f'{P}/payments/bank-list.csv', api.BankListView.as_view(), name='api_contractor_bank_list'),
    path(f'{P}/payments/from-attendance', api.FromAttendanceView.as_view(), name='api_contractor_payment_from_attendance'),
    path(f'{P}/reports/ledger', api.LedgerView.as_view(), name='api_contractor_report_ledger'),
    path(f'{P}/reports/tds', api.TdsRegisterView.as_view(), name='api_contractor_report_tds'),
    path(f'{P}/reports/cost-centres', api.CostCentresView.as_view(), name='api_contractor_report_cost_centres'),
    path(f'{P}/payments/<str:id>', api.PaymentView.as_view(), name='api_contractor_payment'),
    path(f'{P}/payments/<str:id>/submit', api.PaymentSubmitView.as_view(), name='api_contractor_payment_submit'),
    path(f'{P}/payments/<str:id>/decide', api.PaymentDecideView.as_view(), name='api_contractor_payment_decide'),
    path(f'{P}/payments/<str:id>/cancel', api.PaymentCancelView.as_view(), name='api_contractor_payment_cancel'),
    path(f'{P}/payments/<str:id>/pay', api.PaymentPayView.as_view(), name='api_contractor_payment_pay'),
    path(f'{P}/payments/<str:id>/invoice', api.PaymentInvoiceView.as_view(), name='api_contractor_payment_invoice'),
    path(f'{P}/payments/<str:id>/refresh', api.PaymentRefreshView.as_view(), name='api_contractor_payment_refresh'),
    path(f'{P}/payments/<str:id>/wage-sheet.csv', api.WageSheetView.as_view(), name='api_contractor_wage_sheet'),
]
