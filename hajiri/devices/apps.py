from django.apps import AppConfig


class DevicesConfig(AppConfig):
    name = 'hajiri.devices'
    label = 'devices'

    def ready(self):
        # CLEAR LOG requests are decided in the Approvals inbox.
        from .services import register_workflow
        register_workflow()
