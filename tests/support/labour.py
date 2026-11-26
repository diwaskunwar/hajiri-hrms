"""The Labour Act rules of the HR modules approved, as a new install ships them (hajiri/people/labour.py SHIPPED, seeded
by hajiri/payroll/seeds.py). Test worlds start with no rule versions, like an install before seeding."""
from django.utils import timezone

from hajiri.db.models import RuleVersion
from hajiri.people.labour import SHIPPED


def seed_labour_rules() -> None:
    for r in SHIPPED:
        RuleVersion.objects.get_or_create(
            rule_key=r['key'], jurisdiction='NP', valid_from_ad=r['fromAd'],
            defaults={'valid_to_ad': r['toAd'], 'valid_from_bs': r['fromBs'], 'valid_to_bs': r['toBs'], 'value': r['value'],
                      'source_url': r['source'], 'note': r['note'], 'approved_at': timezone.now(),
                      'approval_source': RuleVersion.ApprovalSource.SEED})


def withdraw_labour_rules() -> None:
    """As on an upgraded install before a platform administrator approves the proposals of migration 0022."""
    RuleVersion.objects.filter(rule_key__in=[r['key'] for r in SHIPPED]).update(approved_at=None, approval_source=None)
