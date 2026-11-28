from django.urls import path

from . import api

P = 'api/v1/finance'

urlpatterns = [
    path(f'{P}/accounts', api.AccountsView.as_view(), name='api_finance_accounts'),
    path(f'{P}/accounts/<str:id>', api.AccountView.as_view(), name='api_finance_account'),
    path(f'{P}/mapping', api.MappingView.as_view(), name='api_finance_mapping'),
    path(f'{P}/journals', api.JournalsView.as_view(), name='api_finance_journals'),
    path(f'{P}/journals/generate', api.JournalsGenerateView.as_view(), name='api_finance_journals_generate'),
    path(f'{P}/journals/export', api.JournalsExportView.as_view(), name='api_finance_journals_export'),
    path(f'{P}/journals/<str:id>/void', api.JournalVoidView.as_view(), name='api_finance_journal_void'),
    path(f'{P}/bank-formats', api.BankFormatsView.as_view(), name='api_finance_bank_formats'),
    path(f'{P}/bank-formats/<str:id>', api.BankFormatView.as_view(), name='api_finance_bank_format'),
    path(f'{P}/pay-runs', api.PayRunsView.as_view(), name='api_finance_pay_runs'),
    path(f'{P}/bank-files', api.BankFilesView.as_view(), name='api_finance_bank_files'),
    path(f'{P}/bank-files/<str:id>/approve', api.BankFileApproveView.as_view(), name='api_finance_bank_file_approve'),
    path(f'{P}/bank-files/<str:id>/void', api.BankFileVoidView.as_view(), name='api_finance_bank_file_void'),
    path(f'{P}/bank-files/<str:id>/download', api.BankFileDownloadView.as_view(), name='api_finance_bank_file_download'),
    path(f'{P}/statutory', api.StatutoryView.as_view(), name='api_finance_statutory'),
    path(f'{P}/statutory/deposits', api.DepositsView.as_view(), name='api_finance_deposits'),
    path(f'{P}/statutory/deposits/<str:id>', api.DepositView.as_view(), name='api_finance_deposit'),
    path(f'{P}/statutory/etds.csv', api.EtdsView.as_view(), name='api_finance_etds'),
    path(f'{P}/calendar', api.CalendarView.as_view(), name='api_finance_calendar'),
]
