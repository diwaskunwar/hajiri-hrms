from django.apps import AppConfig


class ShiftsConfig(AppConfig):
    name = 'hajiri.shifts'
    label = 'shifts'

    def ready(self):
        from django.core.signals import request_started

        from hajiri.core import bs_corrections, bs_months
        # BS calendar corrections are approved in the approval inbox, and every
        # process follows the corrected month lengths within bs_months.SYNC_SECONDS.
        bs_corrections.register()
        request_started.connect(bs_months.sync_quietly, dispatch_uid='hajiri.bs_months.sync')
