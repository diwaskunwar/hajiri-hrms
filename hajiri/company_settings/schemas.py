"""Company settings and their request contracts: one DRF serializer
per setting key, with the TS defaults, bounds and messages. Validating `{}` gives a setting's defaults."""
from __future__ import annotations

import hashlib
import uuid
import json

from rest_framework import serializers

from hajiri.core.validation import HhmmField

from .fields import JsonBool, JsonNumber, JsonString

# Statutory maxima (Labour Act 2074 Sec 30(1)) can be lowered by policy, never raised.
OT_CAP_DAY_MIN = 240
OT_CAP_WEEK_MIN = 1440

_LATE_PENALTY_DEFAULT = {'enabled': False, 'lateCount': 3, 'deductionDays': 0.5}


def _int(**kw) -> JsonNumber:
    return JsonNumber(integer=True, **kw)


class LatePenaltyIn(serializers.Serializer):
    enabled = JsonBool(default=False)
    lateCount = _int(min_value=1, default=3)
    deductionDays = JsonNumber(min_value=0, max_value=1, default=0.5)


class AttendancePolicyIn(serializers.Serializer):
    version = JsonString(required=False)
    otMinThresholdMin = _int(min_value=0, max_value=240, default=30)
    otRoundingMin = _int(min_value=0, max_value=60, default=15)
    requirePreapproval = JsonBool(default=True)
    otCapDayMin = _int(min_value=0, clamp_max=OT_CAP_DAY_MIN, default=OT_CAP_DAY_MIN)
    otCapWeekMin = _int(min_value=0, clamp_max=OT_CAP_WEEK_MIN, default=OT_CAP_WEEK_MIN)
    holidayWork = serializers.ChoiceField(('substitute_leave', 'pay', 'employee_choice'), default='substitute_leave')
    nightWindowEnabled = JsonBool(default=False)
    nightPremiumRate = JsonNumber(min_value=0, max_value=1, default=0)
    autoClockOutAfterMin = _int(min_value=0, max_value=720, default=0)
    regularisationBackdateDays = _int(min_value=0, max_value=90, default=30)
    regularisationMonthlyCap = _int(min_value=0, max_value=31, default=5)
    wfhPhotoRequired = JsonBool(default=True)
    wfhPhotoRetentionDays = _int(min_value=7, max_value=365, default=90)
    latePenalty = LatePenaltyIn(default=lambda: dict(_LATE_PENALTY_DEFAULT))


class LeavePolicyIn(serializers.Serializer):
    leaveYear = serializers.ChoiceField(('fiscal', 'anniversary'), default='fiscal')
    sandwichRule = JsonBool(default=False)
    probationRestriction = JsonBool(default=True)
    maxContinuousDays = _int(min_value=1, max_value=365, default=30)


class PayrollPolicyIn(serializers.Serializer):
    prorationBasis = serializers.ChoiceField(('bs_calendar_days', 'fixed_30', '26_day'), default='bs_calendar_days')
    hourlyDivisor = _int(min_value=150, max_value=260, default=208)
    payDay = _int(min_value=1, max_value=32, default=25)
    rounding = serializers.ChoiceField(('half_up_rupee', 'paisa'), default='half_up_rupee')
    # Four-eyes: on unless an administrator switches it off with a reason (core/safeguards.py).
    separateApprover = JsonBool(default=True)
    encashmentDivisor = serializers.ChoiceField(('bs_days', 'fixed_30'), default='bs_days')
    publishOnLock = JsonBool(default=False)
    # Working days with no shift, roster or shift assignment: 'undecided' stops payroll pre-flight while
    # there are any; 'paid' pays them as worked (the behaviour before the choice existed); 'unpaid' deducts them.
    unscheduledDays = serializers.ChoiceField(('undecided', 'paid', 'unpaid'), default='undecided')
    # Daily and hourly wages: the days a daily wage pays, and the hours of a wage day.
    # Defaults for the company to confirm.
    dailyWageDays = serializers.ChoiceField(('paid_days', 'worked_days'), default='paid_days')
    dailyWageHours = _int(min_value=1, max_value=24, default=8)


class PayslipPolicyIn(serializers.Serializer):
    # Only the numerals are used (payslip_html). The 'language' and 'passwordProtect' settings were stored but never
    # read: the payslip is English with the Nepali names, and its PDF is not password protected. A Nepali payslip is a
    # later module, so both were removed rather than shown as working.
    numerals = serializers.ChoiceField(('latin', 'devanagari'), default='latin')


class NotificationsPolicyIn(serializers.Serializer):
    quietHoursStart = HhmmField(default='21:00')
    quietHoursEnd = HhmmField(default='07:00')
    slaHours = _int(min_value=1, max_value=168, default=24)
    escalationHours = _int(min_value=1, max_value=336, default=48)
    digestTime = HhmmField(default='10:45')
    # Push reminders to people who have not clocked in N minutes after their shift starts, or not clocked out N
    # minutes after it ends (0 = off). One of each per person per day.
    clockInReminderMin = _int(min_value=0, max_value=240, default=15)
    clockOutReminderMin = _int(min_value=0, max_value=240, default=30)


class WorkingTimePolicyIn(serializers.Serializer):
    """Company policy for the roster's working-time warnings (workforce/working_time.py). None of these is a statutory
    figure: the statutory limits come from the rule version labour.working_time."""
    # ILO guidance recommends at least 11 hours between shifts; Nepal's Labour Act sets no minimum (Part 2).
    minRestHours = JsonNumber(min_value=0, max_value=24, default=11)
    # The most working days in a row before a warning; 6 keeps a day off in every 7 (Labour Act Sec 40 weekly leave).
    maxConsecutiveDays = _int(min_value=1, max_value=13, default=6)
    # Labour Act Sec 33: transport for women whose work begins after sunset or before sunrise. Each site sets its own
    # times; the defaults are placeholders on the safe side for the winter months and need confirming per site.
    nightTransportCheck = JsonBool(default=True)
    sunsetFrom = HhmmField(default='17:00')
    sunriseUntil = HhmmField(default='07:00')


def _nullish(max_length: int, **kw) -> JsonString:
    return JsonString(max_length=max_length, required=False, allow_null=True, **kw)


class CompanyProfileIn(serializers.Serializer):
    nameEn = JsonString(min_length=1, max_length=120, allow_blank=False)
    nameNe = _nullish(120)
    address = _nullish(300)
    pan = JsonString(pattern=r'^\d{9}$', required=False, allow_null=True)
    ssfEmployerId = _nullish(20)
    logoDataUrl = _nullish(200_000, pattern=r'^data:image/(png|jpeg|svg\+xml);base64,')


class SecurityPolicyIn(serializers.Serializer):
    # Roles that must use two-step sign-in; they are sent to set it up at their next sign-in.
    require2faRoles = serializers.ListField(child=serializers.ChoiceField(('admin', 'hr', 'manager', 'employee')),
                                            max_length=4, default=list)

    def validate_require2faRoles(self, value):
        return list(dict.fromkeys(value))


_WORDING_MAX = 2000


class _WordingField(serializers.Field):
    """{"text on screen": "show this instead"}: both sides plain text, at most 300 characters, at most 2000 pairs."""

    def to_internal_value(self, data):
        if not isinstance(data, dict):
            raise serializers.ValidationError('Expected an object of text pairs.')
        if len(data) > _WORDING_MAX:
            raise serializers.ValidationError(f'At most {_WORDING_MAX} wording changes.')
        out = {}
        for k, v in data.items():
            if not isinstance(k, str) or not isinstance(v, str):
                raise serializers.ValidationError('Each wording change is text to text.')
            k, v = ' '.join(k.split()), v.strip()
            if not k or not v:
                continue
            if len(k) > 300 or len(v) > 300:
                raise serializers.ValidationError('Each text is at most 300 characters.')
            out[k] = v
        return out

    def to_representation(self, value):
        return value


class WordingIn(serializers.Serializer):
    en = _WordingField(default=dict)
    ne = _WordingField(default=dict)


class LanguagePolicyIn(serializers.Serializer):
    # The language and numerals a person sees until they pick their own; and the company's own words for any label.
    defaultLanguage = serializers.ChoiceField(('en', 'ne'), default='en')
    numerals = serializers.ChoiceField(('latin', 'devanagari'), default='latin')
    allowPersonalChoice = JsonBool(default=True)
    wording = WordingIn(default=lambda: {'en': {}, 'ne': {}})


class _BranchDefaultsField(serializers.Field):
    """{branchId: {weeklyOffDays?: [0-6], defaultShiftId?: uuid}}: one branch's own defaults for new employees."""

    def to_internal_value(self, data):
        if not isinstance(data, dict) or len(data) > 300:
            raise serializers.ValidationError('Expected branch defaults (at most 300 branches).')
        out = {}
        for k, v in data.items():
            try:
                bid = str(uuid.UUID(str(k)))
            except ValueError:
                raise serializers.ValidationError('Each branch is a branch id.') from None
            if not isinstance(v, dict):
                raise serializers.ValidationError('Each branch has weeklyOffDays and/or defaultShiftId.')
            row = {}
            if v.get('weeklyOffDays') is not None:
                days = v['weeklyOffDays']
                if not isinstance(days, list) or any(not isinstance(d, int) or isinstance(d, bool) or not 0 <= d <= 6 for d in days):
                    raise serializers.ValidationError('Weekly days off are numbers 0 (Sunday) to 6 (Saturday).')
                row['weeklyOffDays'] = sorted(set(days))
            if v.get('defaultShiftId'):
                try:
                    row['defaultShiftId'] = str(uuid.UUID(str(v['defaultShiftId'])))
                except ValueError:
                    raise serializers.ValidationError('A default shift is a shift id.') from None
            if row:
                out[bid] = row
        return out

    def to_representation(self, value):
        return value


class WorkforceDefaultsIn(serializers.Serializer):
    # What a new employee starts with (weekly days off: 0 = Sunday ... 6 = Saturday); each person can still differ.
    weeklyOffDays = serializers.ListField(child=_int(min_value=0, max_value=6), max_length=7, default=lambda: [6])
    defaultShiftId = JsonString(required=False, allow_null=True, default=None,
                                pattern=r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
    branches = _BranchDefaultsField(default=dict)

    def validate_weeklyOffDays(self, value):
        return sorted(set(value))


SETTING_SCHEMAS: dict[str, type[serializers.Serializer]] = {
    'attendance.policy': AttendancePolicyIn,
    'leave.policy': LeavePolicyIn,
    'payroll.policy': PayrollPolicyIn,
    'payslip.policy': PayslipPolicyIn,
    'notifications.policy': NotificationsPolicyIn,
    'company.profile': CompanyProfileIn,
    'security.policy': SecurityPolicyIn,
    'workforce.working_time': WorkingTimePolicyIn,
    'language.policy': LanguagePolicyIn,
    'workforce.defaults': WorkforceDefaultsIn,
}

SETTING_KEYS: tuple[str, ...] = tuple(SETTING_SCHEMAS)

SETTING_DESCRIPTIONS = {
    'attendance.policy': 'Overtime threshold/rounding/approval, holiday work, night premium, auto clock-out, regularisation limits. Statutory OT caps (4 h/day, 24 h/week) cannot be raised.',
    'leave.policy': 'Leave year, sandwich rule, probation restriction, maximum continuous days.',
    'payroll.policy': 'Proration basis, hourly divisor, pay day, rounding, whether a different HR user must approve, encashment divisor, whether payslips are published on lock, how days with no shift are paid.',
    'payslip.policy': 'Payslip numerals (Latin or Devanagari).',
    'notifications.policy': 'Quiet hours, SLA and escalation timing, digest time.',
    'company.profile': 'Company name, address, PAN, SSF employer ID and logo shown on payslips and the app header.',
    'security.policy': 'Roles that must use two-step sign-in (an authenticator app code after the password).',
    'workforce.defaults': 'The weekly days off and the shift a new employee starts with, for the whole company and per branch. Each person can still be changed on their own record.',
    'language.policy': 'Language (English or Nepali) and numerals people see by default, whether each person may pick their own, and the company\'s own words for any label on screen.',
    'workforce.working_time': 'Roster working-time warnings: minimum rest between shifts, most days in a row, and the evening and morning times for the Sec 33 night-transport check. Warnings only.',
}


def _js_number(v):
    """A number as JSON.stringify writes it (1.0 -> 1)."""
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def _js_stringify_top_sorted(value: dict) -> str:
    """JSON.stringify(rest, Object.keys(rest).sort()), byte for byte: the policy version must match what the TS stack
    computes for the same settings (attendance_day.inputs_hash includes it, and both stacks share the database). The
    replacer array is an allow-list applied at every depth, so nested objects keep only keys that are also top-level
    keys, written in the sorted order."""
    allow = sorted(value)

    def enc(v):
        if isinstance(v, dict):
            return '{' + ','.join(f'{json.dumps(k, ensure_ascii=False)}:{enc(v[k])}' for k in allow if k in v) + '}'
        if isinstance(v, list):
            return '[' + ','.join(enc(x) for x in v) + ']'
        if isinstance(v, bool) or v is None:
            return json.dumps(v)
        if isinstance(v, (int, float)):
            return json.dumps(_js_number(v))
        return json.dumps(v, ensure_ascii=False)
    return enc(value)


def policy_version(value: dict) -> str:
    """Deterministic version tag so a recompute notices a policy edit (inputs_hash includes the policy version)."""
    rest = {k: v for k, v in value.items() if k != 'version'}
    return 'v-' + hashlib.sha256(_js_stringify_top_sorted(rest).encode('utf-8')).hexdigest()[:12]
