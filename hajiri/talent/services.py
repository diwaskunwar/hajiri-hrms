"""
The 9-box and hiring analytics.

9-box: performance is the review's final rating (else the manager's score) on the cycle's five-point scale, banded
low (< 2.5), medium (< 3.75) and high; potential is HR's judgement (1-3) recorded on the review in calibration.

Hiring analytics, over applications made in a date window: hires, median days from application to hire, median days
from a job's publication to its first hire, offer acceptance (accepted of accepted and declined), applications and
hires per source, the stages reached, and approved requisitions not yet filled with their age.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from statistics import median

from django.db import transaction
from django.db.models import Count, F, Min, Q

from hajiri.core.audit import audit
from hajiri.core.clock import NPT, npt_today
from hajiri.core.errors import BadRequestError, NotFoundError
from hajiri.db.models import (
    HiringApplication, HiringJob, HiringOffer, HiringRequisition, PerfCycle, PerfReview,
)

BOX = {
    (3, 3): ('Star', 'Ready for a bigger role; plan the move and keep them.'),
    (2, 3): ('High potential', 'Stretch assignments and coaching to lift performance.'),
    (1, 3): ('Rough diamond', 'Capable but not delivering yet: check fit, manager and clarity of goals.'),
    (3, 2): ('High performer', 'Deepen the role; develop towards the next level.'),
    (2, 2): ('Core player', 'The steady middle: recognise and keep developing.'),
    (1, 2): ('Inconsistent', 'Agree clear goals and support; review again soon.'),
    (3, 1): ('Trusted professional', 'Expert in the role; recognise and retain.'),
    (2, 1): ('Effective', 'Solid in the current role.'),
    (1, 1): ('Underperformer', 'Improvement plan, or a role that fits better.'),
}


def perf_band(rating: Decimal | None) -> int | None:
    if rating is None:
        return None
    return 1 if rating < Decimal('2.5') else 2 if rating < Decimal('3.75') else 3


# ---------------------------------------------------------------- 9-box

def nine_box(company_id: str, cycle_id: str | None) -> dict:
    cycles = list(PerfCycle.objects.for_company(company_id).order_by('-period_end').values('id', 'name', 'status'))
    if not cycles:
        return {'cycles': [], 'cycleId': None, 'boxes': [], 'unplaced': []}
    cid = cycle_id or str(cycles[0]['id'])
    if not any(str(c['id']) == cid for c in cycles):
        raise NotFoundError('review cycle not found')
    rows = (PerfReview.objects.for_company(company_id).filter(cycle_id=cid)
            .order_by('employee__name_en')
            .values('id', 'employee_id', 'final_rating', 'manager_score', 'potential', name=F('employee__name_en'),
                    emp_code=F('employee__emp_code'), designation=F('employee__designation')))
    cells: dict[tuple, list] = {k: [] for k in BOX}
    unplaced = []
    for r in rows:
        rating = r['final_rating'] if r['final_rating'] is not None else r['manager_score']
        p = perf_band(rating)
        person = {'reviewId': str(r['id']), 'employeeId': str(r['employee_id']), 'name': r['name'], 'empCode': r['emp_code'],
                  'designation': r['designation'], 'rating': None if rating is None else str(rating), 'potential': r['potential']}
        if p and r['potential']:
            cells[(p, r['potential'])].append(person)
        else:
            unplaced.append({**person, 'missing': 'rating' if not p else 'potential'})
    boxes = [{'performance': k[0], 'potential': k[1], 'label': v[0], 'hint': v[1], 'people': cells[k]} for k, v in BOX.items()]
    return {'cycles': [{'id': str(c['id']), 'name': c['name'], 'status': c['status']} for c in cycles], 'cycleId': cid,
            'boxes': boxes, 'unplaced': unplaced}


def set_potential(company_id: str, review_id: str, potential: int | None, actor_id: str, actor_employee_id: str | None) -> dict:
    if potential is not None and potential not in (1, 2, 3):
        raise BadRequestError('potential is 1 (low), 2 (medium) or 3 (high)')
    with transaction.atomic():
        r = PerfReview.objects.for_company(company_id).filter(pk=review_id).values('employee_id', 'potential').first()
        if not r:
            raise NotFoundError('review not found')
        if actor_employee_id and str(r['employee_id']) == str(actor_employee_id):
            from hajiri.core.errors import ForbiddenError
            raise ForbiddenError('another HR user rates your own potential')
        PerfReview.objects.for_company(company_id).filter(pk=review_id).update(potential=potential)
        audit('potential', 'perf_review', actor_id=actor_id, row_id=review_id, before={'potential': r['potential']},
              after={'potential': potential})
    return {'ok': True}


# ---------------------------------------------------------------- hiring analytics

def _day_start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=NPT)


def _median_days(pairs) -> float | None:
    days = [(b - a).total_seconds() / 86400 for a, b in pairs if a and b and b >= a]
    return round(median(days), 1) if days else None


def hiring_analytics(company_id: str, start: date | None = None, end: date | None = None) -> dict:
    end = end or npt_today()
    start = start or end - timedelta(days=365)
    apps = HiringApplication.objects.for_company(company_id).filter(created_at__gte=_day_start(start),
                                                                   created_at__lt=_day_start(end + timedelta(days=1)))
    total = apps.count()
    hired = list(apps.filter(status=HiringApplication.Status.HIRED).values('created_at', 'closed_at', 'job_id'))
    by_source = {r['source']: r for r in apps.values('source').annotate(
        applications=Count('id'), hires=Count('id', filter=Q(status=HiringApplication.Status.HIRED)))}
    sources = [{'source': s, 'label': HiringApplication.Source(s).label, 'applications': by_source[s]['applications'],
                'hires': by_source[s]['hires'],
                'conversion': round(100 * by_source[s]['hires'] / by_source[s]['applications'], 1) if by_source[s]['applications'] else 0}
               for s in sorted(by_source, key=lambda k: -by_source[k]['applications'])]
    offers = HiringOffer.objects.for_company(company_id).filter(application__in=apps)
    oc = offers.aggregate(made=Count('id', filter=~Q(status__in=('pending_approval', 'rejected'))),
                          accepted=Count('id', filter=Q(status='accepted')), declined=Count('id', filter=Q(status='declined')))
    answered = oc['accepted'] + oc['declined']
    # Stages reached: how many applications got at least to the n-th stage of their job (Applied, Screening, ...).
    reached = {}
    for r in apps.values('furthest_stage', stages=F('job__stages')):
        for i in range(0, (r['furthest_stage'] or 0) + 1):
            name = (r['stages'] or [])[i] if i < len(r['stages'] or []) else f'Stage {i + 1}'
            reached[(i, name)] = reached.get((i, name), 0) + 1
    funnel = [{'stage': name, 'count': n} for (i, name), n in sorted(reached.items())]
    first_hire = dict(HiringApplication.objects.for_company(company_id).filter(status=HiringApplication.Status.HIRED)
                      .values('job_id').annotate(first=Min('closed_at')).values_list('job_id', 'first'))
    published = HiringJob.objects.for_company(company_id).filter(pk__in=list(first_hire), published_at__isnull=False) \
        .values('id', 'published_at')
    fill = [(j['published_at'], first_hire[j['id']]) for j in published]
    today = npt_today()
    reqs = [{'id': str(r['id']), 'title': r['title'], 'headcount': r['headcount'], 'filled': r['filled'],
             'ageDays': (today - r['decided_at'].astimezone(NPT).date()).days if r['decided_at'] else None}
            for r in HiringRequisition.objects.for_company(company_id).filter(status=HiringRequisition.Status.APPROVED)
            .order_by('decided_at').values('id', 'title', 'headcount', 'filled', 'decided_at')]
    return {'from': start.isoformat(), 'to': end.isoformat(),
            'summary': {'applications': total, 'hires': len(hired),
                        'medianDaysToHire': _median_days((h['created_at'], h['closed_at']) for h in hired),
                        'medianDaysToFill': _median_days(fill),
                        'offersMade': oc['made'], 'offersAccepted': oc['accepted'], 'offersDeclined': oc['declined'],
                        'offerAcceptance': round(100 * oc['accepted'] / answered, 1) if answered else None},
            'sources': sources, 'funnel': funnel, 'openRequisitions': reqs}
