"""Demo e-signature requests in the NORTHSTAR demo company, from the sample PDFs in samples/esign/.

    manage.py seed_esign_demo

Needs the demo dataset (seed_demo_scenario). Creates, as admin@example.com, and sends:

1. "Employment Agreement" signed together, in order: the software engineer (employee@northstar.demo.test), the CTO
   (cto@northstar.demo.test), then the CEO (ceo@northstar.demo.test). Each has a signature, name and date field.
2. "Code of Conduct Acknowledgement" to every NORTHSTAR employee with a sign-in, each signing their own copy, countersigned
   by the CEO.

Running it again adds nothing while those titles exist; `--reset` voids the open demo documents first and sends them
again (completed ones are kept).
"""
from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from django.db.models import F, Value
from django.db.models.functions import Concat

from hajiri.core.auth import AuthUser
from hajiri.db.models import AppUser, Company, Employee, SignatureRequest
from hajiri.files.store import ParsedFile, save_file

SAMPLES = Path(settings.BASE_DIR) / 'samples' / 'esign'
AGREEMENT = 'Employment Agreement (demo)'
CONDUCT = 'Code of Conduct Acknowledgement (demo)'


class Command(BaseCommand):
    help = 'Send two demo documents for signing in the NORTHSTAR demo company.'

    def add_arguments(self, parser):
        parser.add_argument('--reset', action='store_true', help='void the open demo documents and send them again')

    def handle(self, *args, **opts):
        from hajiri.esign import services
        company = Company.objects.filter(code='NORTHSTAR').first()
        admin = AppUser.objects.filter(email='admin@example.com').first()
        if not company or not admin:
            raise CommandError('Run seed_demo_scenario first (NORTHSTAR and admin@example.com are needed).')
        hr = AuthUser(id=str(admin.id), company_id=str(company.id), employee_id=None, email=admin.email, name=admin.name,
                      roles=('admin',), must_change_password=False, two_factor_enabled=False,
                      must_set_up_two_factor=False)

        def emp(email: str) -> str:
            eid = AppUser.objects.filter(email=email).values_list('employee_id', flat=True).first()
            if not eid:
                raise CommandError(f'{email} is missing; run seed_demo_scenario first.')
            return str(eid)

        def upload(name: str) -> str:
            data = (SAMPLES / f'{name}.pdf').read_bytes()
            return save_file(company_id=hr.company_id, purpose='signature_document', filename=f'{name}.pdf',
                             file=ParsedFile('application/pdf', data), uploaded_by=hr.id)['id']

        if opts['reset']:
            open_ = SignatureRequest.objects.for_company(hr.company_id).filter(
                title__in=(AGREEMENT, CONDUCT), status__in=('draft', 'sent'))
            for r in open_:
                services.void_request(hr, str(r.id), {'reason': 'Demo reset'})
            self.stdout.write(f'voided {len(open_)} open demo documents')
            SignatureRequest.objects.for_company(hr.company_id).filter(title__in=(AGREEMENT, CONDUCT),
                                                                       status='completed').update(
                title=Concat(F('title'), Value(' [earlier]')))

        def exists(title: str) -> bool:
            return SignatureRequest.objects.for_company(hr.company_id).filter(title=title).exclude(status='voided').exists()

        if exists(AGREEMENT):
            self.stdout.write(f'{AGREEMENT}: already there')
        else:
            fields = json.loads((SAMPLES / 'employment-agreement.fields.json').read_text())
            r = services.create_request(hr, {
                'fileId': upload('employment-agreement'), 'title': AGREEMENT, 'sequential': True, 'send': True,
                'message': 'Please review and sign your employment agreement. The CTO and CEO sign after you.',
                'signers': [{'employeeId': emp('employee@northstar.demo.test'), 'placements': fields['employee']},
                            {'employeeId': emp('cto@northstar.demo.test'), 'placements': fields['manager']},
                            {'employeeId': emp('ceo@northstar.demo.test'), 'placements': fields['ceo']}]})
            self.stdout.write(f"{AGREEMENT}: sent to {', '.join(s['name'] for s in r['signers'])} (in order)")

        if exists(CONDUCT):
            self.stdout.write(f'{CONDUCT}: already there')
        else:
            fields = json.loads((SAMPLES / 'code-of-conduct.fields.json').read_text())
            ceo = emp('ceo@northstar.demo.test')
            people = [str(e) for e in Employee.objects.for_company(hr.company_id).filter(status='active')
                      .exclude(pk=ceo).order_by('emp_code').values_list('id', flat=True)]
            out = services.bulk_create(hr, {
                'fileId': upload('code-of-conduct'), 'title': CONDUCT, 'employeeIds': people,
                'message': 'Please read the Code of Conduct and sign your acknowledgement.',
                'placements': fields['employee'],
                'countersigner': {'employeeId': ceo, 'placements': fields['countersigner']}, 'send': True})
            self.stdout.write(f"{CONDUCT}: {out['created']} copies sent, countersigned by the CEO; "
                              f"{len(out['skipped'])} employees skipped (no sign-in)")
