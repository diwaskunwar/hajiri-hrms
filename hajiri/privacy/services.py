"""What HR does with the retention schedule (retention.py): read the schedule and the current dry-run report, refresh
it, sign it off for the categories it accepts (the enable step), and switch a category off again. Each change is
audited; nothing here deletes anything."""
from __future__ import annotations

from django.db import transaction
from django.db.models.functions import Now

from hajiri.core import settings_store
from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, company_id_of, has_role
from hajiri.core.clock import now, npt_today
from hajiri.core.errors import BadRequestError, ForbiddenError, NotFoundError
from hajiri.core.validation import validate
from hajiri.db.models import RetentionReview

from .retention import (SIGN_OFF_MAX_AGE, STATE_KEY, build_report, current_review, enabled_categories, save_report,
                        schedule)
from .serializers import DisableIn, SignOffIn


def _hr(user: AuthUser) -> str:
    if not has_role(user, 'hr'):
        raise ForbiddenError('requires role hr or admin')
    return company_id_of(user)


def _review(r: RetentionReview | None) -> dict | None:
    if r is None:
        return None
    return {'id': str(r.id), 'generatedAt': r.generated_at, 'reportSha256': r.report_sha256, 'report': r.report,
            'signedOffBy': str(r.signed_off_by_id) if r.signed_off_by_id else None, 'signedOffAt': r.signed_off_at,
            'enabledCategories': list(r.enabled_categories), 'note': r.note}


def overview(user: AuthUser) -> dict:
    cid = _hr(user)
    signed = (RetentionReview.objects.for_company(cid).filter(signed_off_at__isnull=False)
              .order_by('-signed_off_at')[:20])
    return {'schedule': schedule(), 'enabled': enabled_categories(cid), 'current': _review(current_review(cid)),
            'signOffs': [_review(r) for r in signed], 'signOffMaxAgeDays': SIGN_OFF_MAX_AGE.days}


@transaction.atomic
def refresh(user: AuthUser) -> dict:
    """A dry run now (what the nightly job does without deleting), as the current report."""
    cid = _hr(user)
    return _review(save_report(cid, build_report(cid, npt_today())))


def _save_state(cid: str, user: AuthUser, enabled: list[str], review_id: str | None) -> dict | None:
    before = settings_store.get_setting(cid, STATE_KEY)
    settings_store.put_setting(cid, STATE_KEY, {'enabled': enabled, 'reviewId': review_id or (before or {}).get('reviewId'),
                                                'at': now().isoformat(), 'by': str(user.id)}, updated_by=user.id)
    return before


@transaction.atomic
def sign_off(user: AuthUser, body: dict) -> dict:
    """HR has read the current report and accepts its deletions for these categories: from the next nightly run on,
    the schedule deletes in them. The report must be the current one and at most SIGN_OFF_MAX_AGE old."""
    cid = _hr(user)
    b = validate(SignOffIn, body)
    row = (RetentionReview.objects.for_company(cid).select_for_update()
           .filter(pk=b['reviewId'], signed_off_at__isnull=True).first())
    if row is None:
        raise NotFoundError('report not found, or already signed off')
    if now() - row.generated_at > SIGN_OFF_MAX_AGE:
        raise BadRequestError(f'This report is more than {SIGN_OFF_MAX_AGE.days} days old. Refresh it and review the new one.')
    cats = sorted(set(b['categories']))
    RetentionReview.objects.for_company(cid).filter(pk=row.pk).update(
        signed_off_by_id=user.id, signed_off_at=Now(), enabled_categories=cats, note=b['note'])
    enabled = sorted(set(enabled_categories(cid)) | set(cats))
    before = _save_state(cid, user, enabled, str(row.id))
    audit('retention.sign_off', 'retention_review', actor_id=user.id, row_id=str(row.id), before=before,
          after={'enabled': enabled, 'categories': cats, 'reportSha256': row.report_sha256})
    return overview(user)


@transaction.atomic
def disable(user: AuthUser, body: dict) -> dict:
    """Stop deleting in these categories (the report goes on; enabling them again needs a new sign-off)."""
    cid = _hr(user)
    b = validate(DisableIn, body)
    enabled = [k for k in enabled_categories(cid) if k not in set(b['categories'])]
    before = _save_state(cid, user, enabled, None)
    audit('retention.disable', 'retention_review', actor_id=user.id, before=before,
          after={'enabled': enabled, 'disabled': sorted(set(b['categories']))})
    return overview(user)
