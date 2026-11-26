"""
Labour Act 2074 rules the HR modules apply: notice by length of service
(Sec 144), the probation ceiling (Sec 13), the show-cause window (Sec 135), the disciplinary decision deadline
(Sec 137), resignation acceptance (Sec 141) and compulsory retirement (Sec 147); and the minimum of paid public holidays
(Sec 41) that the holiday calendar check reads (hajiri/shifts/sec41.py).

They are statutory rule data in the scheme payroll uses for its Labour Act rules (labour.final_settlement_days,
labour.deduction_caps): a RuleVersion per rule key with the official text as its source,
added by one platform administrator and approved by another, with its value checked by hajiri.payroll.rule_schemas
(CHECKS below are registered there) and listed in hajiri.payroll.rules.STATUTORY_KEYS. A change in the law is a new
dated version, not a code change.

- New installs get SHIPPED approved as seeds (hajiri.payroll.seeds includes them).
- Upgraded installs get them PENDING from migration 0022_labour_rules_proposed, and until a platform administrator
  approves a rule it is not applied: the behaviour before it is kept (the company's own notice figure, no probation
  ceiling, no show-cause minimum, no acceptance by law, retirement at the policy's age without a statutory
  comparison). The Sec 41 minimum comes PENDING from migration 0032_labour_public_holiday_min; until it is approved
  the holiday calendar check is not run and says why.
- Only approved versions in force on the date count (payroll's approved_in_force); a stored value the checks refuse is
  ignored and logged.

Source: Labour Act 2074 (2017), Law Commission English translation, https://faolex.fao.org/docs/pdf/NEP225978.pdf
(source P9), read again on 2026-11-16. The Nepali text prevails over the translation. Readings that need a
labour lawyer's confirmation are in each rule's `confirm` and in its version's note.
"""
from __future__ import annotations

import calendar
import logging
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from engines.bs_calendar import BsDate, BsRangeError, ad_to_bs, bs_to_ad, days_in_bs_month
from hajiri.core.clock import npt_today
from hajiri.core.errors import ValidationError

log = logging.getLogger(__name__)

ACT = 'Labour Act 2074'
SOURCE = 'https://faolex.fao.org/docs/pdf/NEP225978.pdf'
UNITS = ('days', 'weeks', 'months', 'years')
# A holiday observance code (Holiday.observances, e.g. may_day): lower case, digits and underscores.
OBSERVANCE_CODE = re.compile(r'[a-z][a-z0-9_]{0,39}')

# What each rule means; the values are in its rule versions.
META: dict[str, dict] = {
    'labour.notice_days': {
        'section': 'Sec 144',
        'summary': ('Before employment ends, except by action for misconduct, at least 1 day of notice for up to four weeks '
                    'of service, 7 days for four weeks to one year and 30 days for more than one year. An employer who gives '
                    'none pays the remuneration for the notice period (144(2)); from a worker who gives none, the employer '
                    'may deduct it (144(3)).'),
        'confirm': ('Whether the remuneration in lieu is basic or full pay, and whether the notice applies to the end of a '
                    'fixed-term contract and to compulsory retirement.'),
    },
    'labour.probation_months': {
        'section': 'Sec 13',
        'summary': ('Probation for six months, after which the employment is deemed regular; read as a ceiling on the '
                    'probation end, extensions included.'),
        'confirm': ('That "for six months" is a ceiling (our reading), and how a trainee taken on by the same '
                    'employer is treated (Sec 12: no probation).'),
    },
    'labour.show_cause_days': {
        'section': 'Sec 135',
        'summary': ('Before any punishment for misconduct, a notice giving seven days to submit a clarification, stating the '
                    'facts and the punishment that may follow.'),
        'confirm': None,
    },
    'labour.discipline_months': {
        'section': 'Sec 137',
        'summary': 'Action starts within two months of learning of the misconduct and is decided within three months of starting.',
        'confirm': None,
    },
    'labour.resignation_accept_days': {
        'section': 'Sec 141',
        'summary': ('The employer accepts a written resignation within fifteen days; if it does not, the resignation is deemed '
                    'accepted from the next day (141(3)). It can be cancelled by mutual consent (141(4)).'),
        'confirm': 'Whether an employer may refuse a resignation within the fifteen days (the Act only says it shall accept it).',
    },
    'labour.retirement_age': {
        'section': 'Sec 147',
        'summary': ('Compulsory retirement on completing 58 years in regular employment; a lower age for work of a particular '
                    'nature needs a bye-law approved by the Labour Council.'),
        'confirm': ('A 2025 ordinance was reported to raise the age to 60. It was not found in the Law Commission text or a '
                    'Nepal Gazette copy, so 58 stays until a labour lawyer confirms the age in force; a new version then '
                    'changes it.'),
    },
    'labour.public_holiday_min': {
        'section': 'Sec 41',
        'summary': ('13 paid public holidays a year including May Day; women 14 including International Women\'s Day '
                    '(41(1)). The days are set by the sector regulator, or else by the employer (41(2)).'),
        'confirm': ('It is not settled whether a holiday on a weekly day off counts toward the minimum, or how the '
                    'minimum applies to someone employed for part of the year. The check counts such days, shows how many '
                    'fall on a weekly day off, and does not pro-rate.'),
    },
}
KEYS = frozenset(META)

# The versions a new install ships approved (hajiri.payroll.seeds) and migrations 0022_labour_rules_proposed and
# 0032_labour_public_holiday_min propose, from the Act's commencement like payroll's Labour Act rules. The migrations
# keep their own copy, so editing these changes neither.
_FROM = {'fromAd': '2017-09-04', 'toAd': None, 'fromBs': '2074-05-19', 'toBs': None, 'source': SOURCE}
SHIPPED = [
    {**_FROM, 'key': 'labour.notice_days',
     'value': {'tiers': [{'upTo': {'weeks': 4}, 'days': 1}, {'upTo': {'years': 1}, 'days': 7}, {'days': 30}]},
     'note': ('Labour Act 2074 Sec 144(1): at least 1 day of notice for up to four weeks of service, 7 days for four weeks to '
              'one year, 30 days for more than one year, except when employment ends by action for misconduct. Recorded on '
              'resignations and terminations with any shortfall shown (paid in lieu by the employer, 144(2); deductible from '
              'a worker, 144(3)); never blocks. Pay in lieu on basic or full pay, and whether it covers fixed-term ends and '
              'retirement, are for a labour lawyer to confirm.')},
    {**_FROM, 'key': 'labour.probation_months', 'value': {'months': 6},
     'note': ('Labour Act 2074 Sec 13: probation for six months, after which the employment is deemed regular. Read as a '
              'ceiling: a probation end (extensions included) more than six months after joining, in the AD or the BS '
              'reading, is refused. A labour lawyer should confirm that reading.')},
    {**_FROM, 'key': 'labour.show_cause_days', 'value': {'days': 7},
     'note': ('Labour Act 2074 Sec 135: before any punishment for misconduct, a notice giving seven days to submit a '
              'clarification, stating the facts and the possible punishment. A shorter show-cause deadline is refused; an '
              'action decided with no notice in Hajiri, or before the deadline, needs HR to confirm the employee had the '
              'chance to explain.')},
    {**_FROM, 'key': 'labour.discipline_months', 'value': {'startWithin': 2, 'decideWithin': 3},
     'note': ('Labour Act 2074 Sec 137: action within two months of learning of the misconduct, decided within three months '
              'of starting it. The case shows the decision deadline, counted from opening it; nothing is blocked.')},
    {**_FROM, 'key': 'labour.resignation_accept_days', 'value': {'days': 15},
     'note': ('Labour Act 2074 Sec 141: a resignation is accepted within fifteen days, or it is deemed accepted from the next '
              'day (141(3)). Once this is approved, approvers are reminded before the deadline, a resignation can no longer be '
              'rejected after it, and the daily job accepts one left unanswered with the proposed last working day (when that '
              'day has passed, HR is asked instead: 141(5)). Whether an employer may refuse a resignation at all is for a '
              'labour lawyer to confirm.')},
    {**_FROM, 'key': 'labour.retirement_age', 'value': {'age': 58},
     'note': ('Labour Act 2074 Sec 147: compulsory retirement at 58 in regular employment; a lower age for work of a '
              'particular nature needs a bye-law approved by the Labour Council. A 2025 ordinance was reported to raise it to '
              '60 but was not found in the Law Commission text or a Nepal Gazette copy: 58 stays until a labour lawyer '
              'confirms the age in force. It is the default retirement age; a company age that differs is flagged.')},
    {**_FROM, 'key': 'labour.public_holiday_min',
     'value': {'total': 13, 'female': 14, 'required': ['may_day'], 'requiredFemale': ['womens_day']},
     'note': ('Labour Act 2074 Sec 41(1): 13 paid public holidays a year including May Day; women 14 including '
              "International Women's Day. Sec 41(2): the days are set by the sector regulator, or else by the employer. "
              'Read only by the Sec 41 check of holiday calendars, which warns HR and never blocks. Whether a holiday on a '
              'weekly day off counts, and how the minimum applies to part of a year, are for a labour lawyer to confirm.')},
]


# ---------------------------------------------------------------- value checks (registered in payroll.rule_schemas)

def _whole(v: Any, lo: int, hi: int) -> bool:
    try:
        d = Decimal(str(v)) if not isinstance(v, bool) else None
    except InvalidOperation:
        return False
    return d is not None and d == d.to_integral_value() and lo <= d <= hi


def _one(c, v: Any, key: str, lo: str, hi: str) -> None:
    o = c.obj(v, '')
    if o is not None:
        c.number(o, key, '', lo=lo, hi=hi, integer=True)


def _notice_tiers(c, v: Any) -> None:
    o = c.obj(v, '')
    if o is None:
        return
    tiers = o.get('tiers')
    if not isinstance(tiers, list) or not tiers:
        c.add('tiers', 'must be a list of notice periods, the last one for all longer service')
        return
    for i, t in enumerate(tiers):
        p = f'tiers.{i}'
        if not isinstance(t, dict):
            c.add(p, 'must be an object')
            continue
        c.number(t, 'days', p, lo='0', hi='365', integer=True)
        up = t.get('upTo')
        if i == len(tiers) - 1:
            if up is not None:
                c.add(f'{p}.upTo', 'the last period covers all longer service, so it has no upTo')
        elif not (isinstance(up, dict) and len(up) == 1 and next(iter(up)) in UNITS and _whole(next(iter(up.values())), 1, 600)):
            c.add(f'{p}.upTo', f"must be one length of service: {{\"{'|'.join(UNITS)}\": a whole number from 1 to 600}}")


def _discipline(c, v: Any) -> None:
    o = c.obj(v, '')
    if o is not None:
        c.number(o, 'startWithin', '', lo='1', hi='24', integer=True)
        c.number(o, 'decideWithin', '', lo='1', hi='24', integer=True)


def _holiday_min(c, v: Any) -> None:
    o = c.obj(v, '')
    if o is None:
        return
    c.number(o, 'total', '', lo='0', hi='366', integer=True)
    c.number(o, 'female', '', lo='0', hi='366', integer=True)
    for key in ('required', 'requiredFemale'):
        codes = o.get(key, [])
        if not (isinstance(codes, list) and all(isinstance(x, str) and OBSERVANCE_CODE.fullmatch(x) for x in codes)):
            c.add(key, 'must be a list of observance codes, such as may_day')


CHECKS = {
    'labour.notice_days': _notice_tiers,
    'labour.probation_months': lambda c, v: _one(c, v, 'months', '1', '24'),
    'labour.show_cause_days': lambda c, v: _one(c, v, 'days', '1', '60'),
    'labour.discipline_months': _discipline,
    'labour.resignation_accept_days': lambda c, v: _one(c, v, 'days', '1', '90'),
    'labour.retirement_age': lambda c, v: _one(c, v, 'age', '40', '80'),
    'labour.public_holiday_min': _holiday_min,
}


# ---------------------------------------------------------------- reading a rule

def _ints(v: Any) -> Any:
    """Whole numbers stored as strings or floats (the checks allow both) as ints."""
    if isinstance(v, dict):
        return {k: _ints(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_ints(x) for x in v]
    if isinstance(v, (int, float, str)) and not isinstance(v, bool):
        try:
            d = Decimal(str(v))
        except InvalidOperation:
            return v
        return int(d) if d.is_finite() and d == d.to_integral_value() else v
    return v


def rule(key: str, on: date | None = None) -> dict | None:
    """The approved version of a rule in force on a Nepal date (default today), with what it means: {key, value, act,
    section, summary, confirm, source, note, versionId}. None while no approved version covers the date: the rule is
    then not applied."""
    from hajiri.payroll.rule_schemas import rule_value_issues
    from hajiri.payroll.rules import approved_in_force
    on = on or npt_today()
    row = (approved_in_force(on).filter(jurisdiction='NP', rule_key=key).order_by('-valid_from_ad', '-created_at')
           .values('id', 'value', 'source_url', 'note').first())
    if not row:
        return None
    if rule_value_issues(key, row['value']):
        log.warning('labour rule %s: approved version %s has a value Hajiri cannot use; the rule is not applied', key, row['id'])
        return None
    m = META[key]
    return {'key': key, 'value': _ints(row['value']), 'act': ACT, 'section': m['section'], 'summary': m['summary'],
            'confirm': m['confirm'], 'source': row['source_url'] or SOURCE, 'note': row['note'], 'versionId': str(row['id'])}


def cite(r: dict, part: str | None = None) -> str:
    """'Labour Act 2074 Sec 144(1)' style citation."""
    return f"{r['act']} {r['section']}{part or ''}"


# ---------------------------------------------------------------- dates

def add_months(d: date, months: int) -> date:
    """AD date plus whole months, the day clamped to the end of a shorter month."""
    total = d.month - 1 + months
    y, m = d.year + total // 12, total % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def add_bs_months(d: date, months: int) -> date | None:
    """The same, counted in Bikram Sambat months (None outside the calendar table)."""
    try:
        b = ad_to_bs(d)
        total = b.month - 1 + months
        y, m = b.year + total // 12, total % 12 + 1
        return date.fromisoformat(bs_to_ad(BsDate(y, m, min(b.day, days_in_bs_month(y, m)))))
    except (BsRangeError, KeyError, ValueError):
        return None


def months_later(d: date, months: int) -> date:
    """Months after a date, read in either calendar: the later of the AD and BS readings, so a date that is lawful in
    either is never refused."""
    bs = add_bs_months(d, months)
    ad = add_months(d, months)
    return max(ad, bs) if bs else ad


def _after(d: date, up: dict) -> date:
    (unit, n), = up.items()
    if unit == 'days':
        return d + timedelta(days=n)
    if unit == 'weeks':
        return d + timedelta(weeks=n)
    return months_later(d, n * 12 if unit == 'years' else n)


# ---------------------------------------------------------------- notice (Sec 144)

def _tier_label(tiers: list[dict], i: int) -> str:
    def span(up):
        (unit, n), = up.items()
        return f'{n} {unit[:-1] if n == 1 else unit}'
    if i == 0:
        return f"service of up to {span(tiers[0]['upTo'])}" if len(tiers) > 1 else 'any length of service'
    if i == len(tiers) - 1:
        return f"service of more than {span(tiers[i - 1]['upTo'])}"
    return f"service of {span(tiers[i - 1]['upTo'])} to {span(tiers[i]['upTo'])}"


def notice(join_date: date | None, on: date | None = None) -> dict | None:
    """The notice the Act asks for on a date (when the notice is given), by length of service since the join date:
    {days, service, citation, source}; the longest notice without a join date. None while the rule is not approved."""
    on = on or npt_today()
    r = rule('labour.notice_days', on)
    if not r:
        return None
    tiers = r['value']['tiers']
    i = len(tiers) - 1
    if join_date:
        for n, t in enumerate(tiers[:-1]):
            if on <= _after(join_date, t['upTo']):
                i = n
                break
    return {'days': tiers[i]['days'], 'service': _tier_label(tiers, i), 'citation': cite(r, '(1)'), 'source': r['source']}


def notice_shortfall(join_date: date | None, given_on: date, last_day: date) -> dict | None:
    """Notice given on a date for a last working day, against the Act: {requiredDays, givenDays, shortfallDays,
    service, citation, source}. Days of notice are the calendar days from the notice to the last working day."""
    n = notice(join_date, given_on)
    if not n:
        return None
    given = max(0, (last_day - given_on).days)
    return {'requiredDays': n['days'], 'givenDays': given, 'shortfallDays': max(0, n['days'] - given), 'service': n['service'],
            'citation': n['citation'], 'source': n['source']}


# ---------------------------------------------------------------- probation (Sec 13)

def probation_limit(join_date: date) -> date | None:
    """The latest probation end the Act allows for a join date (the rule in force when the employee joined)."""
    r = rule('labour.probation_months', join_date)
    return months_later(join_date, r['value']['months']) if r else None


def check_probation_end(join_date: date | None, probation_end: date | None, path: str = 'probationEnd') -> None:
    """Refuse a probation end more than the Act's six months after joining (extensions included)."""
    if not (join_date and probation_end):
        return
    r = rule('labour.probation_months', join_date)
    if not r:
        return
    limit = months_later(join_date, r['value']['months'])
    if probation_end > limit:
        raise ValidationError([{'path': path, 'message': (
            f"probation can last at most {r['value']['months']} months, so it must end by {limit.isoformat()} ({cite(r)})")}])


# ---------------------------------------------------------------- discipline (Sec 135, 137)

def earliest_response_due(sent_on: date | None = None) -> date | None:
    """The earliest deadline a show-cause notice sent on a date may give (seven days to clarify, Sec 135)."""
    sent_on = sent_on or npt_today()
    r = rule('labour.show_cause_days', sent_on)
    return sent_on + timedelta(days=r['value']['days']) if r else None


def decide_by(opened_on: date) -> date | None:
    """The day a case opened on a date should be decided by (three months from starting action, Sec 137)."""
    r = rule('labour.discipline_months', opened_on)
    return months_later(opened_on, r['value']['decideWithin']) if r else None


# ---------------------------------------------------------------- resignation (Sec 141)

def accept_by(submitted_on: date) -> date | None:
    """The last day to accept a resignation submitted on a date; it is deemed accepted from the next day (Sec 141)."""
    r = rule('labour.resignation_accept_days', submitted_on)
    return submitted_on + timedelta(days=r['value']['days']) if r else None


# ---------------------------------------------------------------- retirement (Sec 147)

def retirement_age(on: date | None = None) -> int | None:
    r = rule('labour.retirement_age', on)
    return r['value']['age'] if r else None
