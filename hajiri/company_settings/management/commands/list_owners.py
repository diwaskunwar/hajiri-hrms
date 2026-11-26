"""
List the owner (support) accounts of this install: the accounts that can see and act in every company.

    python manage.py list_owners

Owner accounts do not appear on any company's Users page (they belong to no company), so this command is how whoever
operates the install sees who holds that cross-company access. It prints no secret.
"""
from django.core.management.base import BaseCommand

from hajiri.core.auth import OWNER_ROLE


class Command(BaseCommand):
    help = 'List the owner (support) accounts (cross-company access).'

    def handle(self, *args, **o):
        from hajiri.db.models import AppUser

        rows = (AppUser.objects.filter(roles__contains=[OWNER_ROLE])
                .order_by('created_at')
                .values_list('email', 'id', 'status', 'totp_enabled_at', 'last_login_at', 'created_at'))
        if not rows:
            self.stdout.write('no owner accounts (create one with: manage.py seed_owner)')
            return
        self.stdout.write(f'{len(rows)} owner account(s):')
        for email, uid, status, totp, last_login, created in rows:
            two_step = 'two-step on' if totp else 'TWO-STEP NOT SET'
            seen = last_login.isoformat() if last_login else 'never'
            self.stdout.write(f'  {email:40} {status:9} {two_step:16} last sign-in {seen}  ({uid})')
