from django.apps import AppConfig


class PrivacyConfig(AppConfig):
    """Data protection: the retention schedule and its sign-offs (retention.py)."""
    name = 'hajiri.privacy'
    label = 'privacy'
