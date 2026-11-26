"""
`manage.py statutory_rules`: the server operator's path for the install-wide statutory rule versions.

    statutory_rules inventory [--json] [--key ssf.rates] [--pending]
        Every version with its status, how it was approved (user, cli, seed, migration, legacy), who added and approved
        it, whether it is in force today, how many payroll runs used it, and whether its value is one payroll can use.
    statutory_rules add --key ssf.rates --from-ad 2027-07-17 --from-bs 2084-04-01 --value-file rates.json
                        --by ops@example.com [--to-ad ..] [--to-bs ..] [--source https://..] [--note ..] [--supersedes ID]
        A new pending version (validated like the API).
    statutory_rules approve ID --by other@example.com [--note ..]
        Approve a pending version. --by must be an active account and not the one that added the version.

Payroll uses only approved versions. In the app, a platform administrator (group admin of a group that holds every
company) does the same from Payroll > Statutory rules.
"""
from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError
from django.db.models import F
from django.db.models.functions import Lower

from hajiri.core.clock import npt_today
from hajiri.core.errors import HttpError
from hajiri.core.validation import parse_uuid
from hajiri.db.models import AppUser, Payslip, RuleVersion
from hajiri.payroll.rule_schemas import rule_value_issues
from hajiri.payroll.services import approve_rule_version, create_rule_version


def _account(email: str | None) -> str:
    if not email:
        raise CommandError('--by is required: the e-mail of the account the change is recorded against')
    uid = (AppUser.objects.annotate(e=Lower('email')).filter(e=email.strip().lower(), status='active')
           .values_list('id', flat=True).first())
    if uid is None:
        raise CommandError(f'no active account with e-mail {email}')
    return str(uid)


def inventory(key: str | None = None, pending_only: bool = False) -> list[dict]:
    """The rows `inventory` prints (also used by the tests)."""
    today = npt_today()
    qs = RuleVersion.objects.order_by('rule_key', 'valid_from_ad', 'created_at')
    if key:
        qs = qs.filter(rule_key=key)
    if pending_only:
        qs = qs.filter(approved_at__isnull=True)
    rows = list(qs.values('id', 'rule_key', 'jurisdiction', 'valid_from_ad', 'valid_to_ad', 'value', 'approved_at',
                          'approval_source', 'approval_note', created_by_email=F('created_by__email'),
                          approved_by_email=F('approved_by__email')))
    used: dict[str, set] = {}
    for ids, run_id in Payslip.objects.values_list('rule_version_ids', 'run_id').distinct():
        for i in ids or []:
            used.setdefault(str(i), set()).add(str(run_id))
    out = []
    for r in rows:
        rid = str(r['id'])
        issues = rule_value_issues(r['rule_key'], r['value'])
        out.append({
            'id': rid, 'ruleKey': r['rule_key'], 'jurisdiction': r['jurisdiction'],
            'validFromAd': r['valid_from_ad'].isoformat(), 'validToAd': r['valid_to_ad'].isoformat() if r['valid_to_ad'] else None,
            'status': 'approved' if r['approved_at'] else 'pending',
            'approvalSource': r['approval_source'], 'approvalNote': r['approval_note'],
            'createdBy': r['created_by_email'], 'approvedBy': r['approved_by_email'],
            'approvedAt': r['approved_at'].isoformat() if r['approved_at'] else None,
            'inForceToday': r['valid_from_ad'] <= today and (r['valid_to_ad'] is None or r['valid_to_ad'] >= today),
            'usedByRuns': len(used.get(rid, ())),
            'valueOk': not issues, 'valueIssues': issues,
        })
    return out


class Command(BaseCommand):
    help = 'List, add and approve the install-wide statutory rule versions (payroll uses approved versions only).'

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest='action', required=True)
        inv = sub.add_parser('inventory', help='every version with its approval status')
        inv.add_argument('--json', action='store_true')
        inv.add_argument('--key')
        inv.add_argument('--pending', action='store_true', help='only versions waiting for approval')
        add = sub.add_parser('add', help='add a pending version')
        add.add_argument('--key', required=True)
        add.add_argument('--from-ad', required=True)
        add.add_argument('--from-bs', required=True)
        add.add_argument('--to-ad')
        add.add_argument('--to-bs')
        add.add_argument('--value-file', required=True, help='JSON file with the value')
        add.add_argument('--source')
        add.add_argument('--note')
        add.add_argument('--supersedes')
        add.add_argument('--by')
        ap = sub.add_parser('approve', help='approve a pending version')
        ap.add_argument('id')
        ap.add_argument('--by')
        ap.add_argument('--note')

    def handle(self, *args, **o):
        try:
            getattr(self, f"_{o['action']}")(o)
        except HttpError as e:
            detail = '; '.join(f"{i.get('path')}: {i.get('message')}" for i in (getattr(e, 'issues', None) or []))
            raise CommandError(f'{e.message}{": " + detail if detail else ""}') from None

    def _inventory(self, o):
        rows = inventory(o.get('key'), o.get('pending'))
        if o.get('json'):
            self.stdout.write(json.dumps(rows, indent=2, ensure_ascii=False))
            return
        if not rows:
            self.stdout.write('no rule versions')
            return
        self.stdout.write(f"{'id':36}  {'rule':20} {'from':10} {'to':10} {'status':8} {'source':9} {'today':5} {'runs':>4}  value")
        for r in rows:
            self.stdout.write(f"{r['id']:36}  {r['ruleKey']:20} {r['validFromAd']:10} {(r['validToAd'] or '-'):10} {r['status']:8} "
                              f"{(r['approvalSource'] or '-'):9} {('yes' if r['inForceToday'] else 'no'):5} {r['usedByRuns']:>4}  "
                              f"{'ok' if r['valueOk'] else 'INVALID: ' + r['valueIssues'][0]['message']}")
        pending = [r for r in rows if r['status'] == 'pending']
        if pending:
            self.stdout.write(f'{len(pending)} version(s) wait for approval; payroll does not use them until approved.')

    def _add(self, o):
        actor = _account(o.get('by'))
        try:
            with open(o['value_file'], encoding='utf-8') as fh:
                value = json.load(fh)
        except (OSError, ValueError) as e:
            raise CommandError(f'cannot read --value-file: {e}') from None
        body = {'ruleKey': o['key'], 'validFromAd': o['from_ad'], 'validFromBs': o['from_bs'], 'value': value}
        for opt, field in (('to_ad', 'validToAd'), ('to_bs', 'validToBs'), ('source', 'sourceUrl'), ('note', 'note'),
                           ('supersedes', 'supersedesId')):
            if o.get(opt):
                body[field] = o[opt]
        r = create_rule_version(body, actor_id=actor)
        self.stdout.write(f"added {r['id']} (pending: another account approves it with statutory_rules approve {r['id']} --by ...)")

    def _approve(self, o):
        actor = _account(o.get('by'))
        approve_rule_version(parse_uuid(o['id']), actor_id=actor, source=RuleVersion.ApprovalSource.CLI, note=o.get('note'))
        self.stdout.write(f"approved {o['id']}")
