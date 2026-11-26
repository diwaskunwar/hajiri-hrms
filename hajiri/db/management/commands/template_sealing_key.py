"""
manage.py template_sealing_key [--key-version N]

Prints TEMPLATE_SEALING_PUBLIC_KEY for the gateway: the public
half of the 'template-sealing' subkey of the active data key version (or --key-version). It is derived, so it is the
same every time and changes no key; it is not a secret.
"""
from django.core.management.base import BaseCommand, CommandError

from hajiri.core.crypto import field_cipher
from hajiri.core.sealing import public_key_setting


class Command(BaseCommand):
    help = 'Print the public key the gateway seals biometric templates to (TEMPLATE_SEALING_PUBLIC_KEY).'

    def add_arguments(self, parser):
        parser.add_argument('--key-version', dest='key_version', type=int, default=None,
                            help='a data key version other than the active one')

    def handle(self, *args, **opts):
        try:
            ring = field_cipher()
        except RuntimeError as e:
            raise CommandError(str(e)) from e
        if opts['key_version'] is not None and opts['key_version'] not in ring.versions:
            raise CommandError(f"data key version {opts['key_version']} is not configured")
        self.stdout.write(public_key_setting(ring, opts['key_version']))
