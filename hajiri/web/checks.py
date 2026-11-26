"""
System checks for the proxy and webhook settings (`manage.py check`, also run by `check --deploy` and at start-up).
They warn and never stop an install from starting:

- hajiri.W001: X-Forwarded-Proto is believed (HTTPS_ONLY or TRUST_X_FORWARDED_PROTO) but TRUSTED_PROXIES is empty, so
  any client that reaches the app directly can claim https. Set TRUSTED_PROXIES to the proxy's address.
- hajiri.W002: a webhook address is refused (plain http to another computer, or not a URL): every delivery on that
  channel fails until it is fixed.
- hajiri.W003: a webhook has no secret, so its requests go out unsigned.
"""
from django.conf import settings
from django.core.checks import Tags, Warning, register


@register(Tags.security)
def proxy_settings(app_configs, **kwargs):
    if getattr(settings, 'SECURE_PROXY_SSL_HEADER', None) and not getattr(settings, 'TRUSTED_PROXIES', ()):
        return [Warning(
            'X-Forwarded-Proto is believed from any client because TRUSTED_PROXIES is empty.',
            hint='Set TRUSTED_PROXIES to the address of your HTTPS proxy (127.0.0.1 when it runs on this machine).',
            id='hajiri.W001')]
    return []


@register(Tags.security)
def webhook_settings(app_configs, **kwargs):
    import os

    from hajiri.notifications.service import WEBHOOK_VARIABLES, _allowed_http_hosts, webhook_config, webhook_url_problem
    out = []
    allowed = _allowed_http_hosts(os.environ)
    for channel, url, secret in webhook_config():
        problem = webhook_url_problem(url, allowed)
        if problem:
            out.append(Warning(f'The {channel} webhook address is refused: {problem}.',
                               hint='Use an https:// address, or list the host in WEBHOOK_ALLOW_HTTP_HOSTS.',
                               id='hajiri.W002'))
        if not secret:
            var = next(v for c, _, v in WEBHOOK_VARIABLES if c == channel)
            out.append(Warning(f'The {channel} webhook has no secret, so its requests are not signed.',
                               hint=f'Set {var} to a long random value and check X-Hajiri-Signature in the bridge.',
                               id='hajiri.W003'))
    return out
