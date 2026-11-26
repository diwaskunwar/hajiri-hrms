"""
The request contract of the shifts routes as DRF
serializers, with the TS body keys as field names. Services validate with `hajiri.core.validation.validate`; PATCH
bodies validate with `partial=True`, which (like zod `.partial()`) applies no defaults to fields that were not sent.

zod parity: strings are not trimmed (the TS schemas had no `.trim()`), numbers and booleans must be JSON numbers and
booleans (zod refused "5" and "true").
"""
from __future__ import annotations

from drf_spectacular.utils import extend_schema_serializer
from rest_framework import serializers

from hajiri.core.validation import HhmmField, IsoDateField, MoneyField
from hajiri.db.models import Holiday, Shift


class StrictIntegerField(serializers.IntegerField):
    """z.number().int(): a JSON number, not a numeric string or a boolean."""

    def to_internal_value(self, data):
        if isinstance(data, (str, bool)):
            self.fail('invalid')
        return super().to_internal_value(data)


class StrictFloatField(serializers.FloatField):
    """z.number(): a JSON number."""

    def to_internal_value(self, data):
        if isinstance(data, (str, bool)):
            self.fail('invalid')
        return super().to_internal_value(data)


class StrictBooleanField(serializers.BooleanField):
    """z.boolean(): true or false only."""

    def to_internal_value(self, data):
        if not isinstance(data, bool):
            self.fail('invalid')
        return data


def _text(max_length: int, *, required: bool = True) -> serializers.CharField:
    """z.string().min(1).max(n) when required, z.string().max(n).optional() otherwise."""
    return serializers.CharField(max_length=max_length, trim_whitespace=False, required=required, allow_blank=not required)


def _minutes(max_value: int, default: int) -> StrictIntegerField:
    return StrictIntegerField(min_value=0, max_value=max_value, default=default)


# ---------------------------------------------------------------- shifts

class ShiftIn(serializers.Serializer):
    code = _text(20)
    nameEn = _text(80)
    nameNe = _text(80, required=False)
    start = HhmmField()
    end = HhmmField()
    graceInMin = _minutes(240, 0)
    graceOutMin = _minutes(240, 0)
    earlyInWindowMin = _minutes(720, 60)
    lateOutWindowMin = _minutes(720, 360)
    breakMinutes = _minutes(240, 0)
    halfDayThresholdMin = _minutes(720, 240)
    absentThresholdMin = _minutes(720, 120)
    pairingMode = serializers.ChoiceField(Shift.PairingMode.values, default=Shift.PairingMode.ALTERNATING)
    roundingMin = _minutes(60, 0)
    roundingDirection = serializers.ChoiceField(Shift.RoundingDirection.values, default=Shift.RoundingDirection.NEAREST)


class _KeywordFields(serializers.Serializer):
    """`from` is a Python keyword and cannot be a class attribute: subclasses list such fields in `keyword_fields`."""
    keyword_fields: dict = {}

    def get_fields(self):
        fields = super().get_fields()
        for name, make in self.keyword_fields.items():
            fields[name] = make()
        return fields


class AssignIn(_KeywordFields):
    employeeId = serializers.UUIDField()
    shiftId = serializers.UUIDField()
    keyword_fields = {'from': IsoDateField}


# ---------------------------------------------------------------- holidays

# Sources HR can give a holiday; 'existing' (rows from before sources were recorded) and 'group_policy' are the system's.
HOLIDAY_SOURCES = [s for s in Holiday.Source.values if s not in (Holiday.Source.EXISTING, Holiday.Source.GROUP_POLICY)]
OBSERVANCE = r'^[a-z0-9_:-]{1,60}$'


class ApplicabilityIn(serializers.Serializer):
    """One applicability row: the holiday applies only to employees whose `dimension` (a registered one, see
    shifts/holiday_rules.py) is `value`; several rows of one dimension mean any of them."""
    dimension = serializers.RegexField(r'^[a-z][a-z_]{0,39}$')
    value = serializers.CharField(max_length=120, trim_whitespace=True)


class HolidayIn(serializers.Serializer):
    localDate = IsoDateField()
    nameEn = _text(120)
    nameNe = _text(120, required=False)
    branchId = serializers.UUIDField(required=False, allow_null=True)
    genderScope = serializers.ChoiceField(Holiday.GenderScope.values, default=Holiday.GenderScope.ALL)
    optional = StrictBooleanField(default=False)
    # Provenance and status. Cancelling is DELETE.
    kind = serializers.ChoiceField(Holiday.Kind.values, default=Holiday.Kind.COMPANY)
    source = serializers.ChoiceField(HOLIDAY_SOURCES, default=Holiday.Source.COMPANY)
    sourceRef = serializers.CharField(max_length=300, required=False, allow_null=True, allow_blank=True)
    sourceUrl = serializers.URLField(max_length=500, required=False, allow_null=True, allow_blank=True)
    sourceDate = IsoDateField(required=False, allow_null=True)
    dateRule = serializers.ChoiceField(Holiday.DateRule.values, default=Holiday.DateRule.FIXED)
    status = serializers.ChoiceField([Holiday.Status.PROVISIONAL, Holiday.Status.CONFIRMED], default=Holiday.Status.CONFIRMED)
    countsTowardSec41 = StrictBooleanField(default=True)
    observances = serializers.ListField(child=serializers.RegexField(OBSERVANCE), max_length=10, default=list)
    note = serializers.CharField(max_length=500, required=False, allow_null=True, allow_blank=True)
    applicability = ApplicabilityIn(many=True, required=False, max_length=200)


class HolidayCancelIn(serializers.Serializer):
    """DELETE /shifts/holidays/<id>: cancel (the row is kept), optionally saying why."""
    reason = serializers.CharField(max_length=300, required=False, allow_null=True, allow_blank=True)


class HolidayQueryIn(_KeywordFields):
    branchId = serializers.UUIDField(required=False)
    includeCancelled = serializers.BooleanField(required=False, default=False)
    keyword_fields = {'from': lambda: IsoDateField(required=False), 'to': lambda: IsoDateField(required=False)}


class HolidayCalendarIn(serializers.Serializer):
    """POST /shifts/holiday-calendars: start a draft calendar for a BS year."""
    bsYear = StrictIntegerField(min_value=2000, max_value=2200)
    note = serializers.CharField(max_length=500, required=False, allow_null=True, allow_blank=True)


class PublishCalendarIn(serializers.Serializer):
    note = serializers.CharField(max_length=500, required=False, allow_null=True, allow_blank=True)


class AdjustmentQueryIn(_KeywordFields):
    """GET /shifts/holiday-adjustments: open items by default."""
    status = serializers.ChoiceField(['open', 'arrears', 'dismissed', 'all'], required=False, default='open')
    employeeId = serializers.UUIDField(required=False)
    limit = StrictIntegerField(min_value=1, max_value=1000, required=False, default=200)
    keyword_fields = {'from': lambda: IsoDateField(required=False), 'to': lambda: IsoDateField(required=False)}


class AdjustmentDismissIn(serializers.Serializer):
    """Why the pay is not corrected for it (kept in the item and the audit log)."""
    reason = serializers.CharField(min_length=5, max_length=300)


class AdjustmentSettleIn(serializers.Serializer):
    """The payroll run (still open) that pays or recovers the difference, as an ARREARS one-time input."""
    runId = serializers.UUIDField()
    amount = MoneyField(trim_whitespace=False)
    note = serializers.CharField(max_length=200, required=False, allow_null=True, allow_blank=True)


@extend_schema_serializer(component_name='HolidayProjectedOverrideIn')
class ProjectedOverrideIn(serializers.Serializer):
    """An explicit reason to use dates of a projected BS month (audited; hajiri/core/bs_months.py)."""
    reason = serializers.CharField(min_length=5, max_length=500, trim_whitespace=True)


class BsMonthsQueryIn(serializers.Serializer):
    year = serializers.IntegerField()


class CorrectionMonthIn(serializers.Serializer):
    """One month of a BS calendar correction (hajiri/core/bs_corrections.py): what changes; the rest stays."""
    bsYear = StrictIntegerField()
    bsMonth = StrictIntegerField(min_value=1, max_value=12)
    days = StrictIntegerField(min_value=29, max_value=32, required=False)
    status = serializers.ChoiceField(['official', 'secondary', 'projected'], required=False)
    sourceRef = serializers.CharField(max_length=300, required=False, trim_whitespace=True)
    sourceUrl = serializers.URLField(max_length=500, required=False)
    note = serializers.CharField(max_length=1000, required=False, trim_whitespace=True)


class CorrectionPreviewIn(serializers.Serializer):
    months = CorrectionMonthIn(many=True, min_length=1, max_length=24)


@extend_schema_serializer(component_name='BsCalendarCorrectionIn')
class CorrectionIn(CorrectionPreviewIn):
    reason = serializers.CharField(min_length=10, max_length=1000, trim_whitespace=True)


class ImportDefaultIn(serializers.Serializer):
    bsYear = StrictIntegerField()
    # Holidays whose AD date is not fixed by official months yet (bs_months.unfixed_days) are held back without one.
    projectedOverride = ProjectedOverrideIn(required=False)


class ApplyDefaultsIn(serializers.Serializer):
    """POST /shifts/holidays/defaults/apply: the corrections to apply, by the official list's keys."""
    bsYear = StrictIntegerField()
    keys = serializers.ListField(child=serializers.RegexField(r'^[a-z0-9_]{1,60}$'), min_length=1, max_length=100)


class ElectionQueryIn(_KeywordFields):
    """GET /shifts/holiday-elections: one employee (default: the caller) and a date range (default: a year from today)."""
    employeeId = serializers.UUIDField(required=False)
    keyword_fields = {'from': lambda: IsoDateField(required=False), 'to': lambda: IsoDateField(required=False)}


class ElectionIn(serializers.Serializer):
    """POST /shifts/holiday-elections: an employee (default: the caller) takes an optional holiday."""
    employeeId = serializers.UUIDField(required=False)
    holidayId = serializers.UUIDField()


# ---------------------------------------------------------------- locations

class LocationIn(serializers.Serializer):
    name = _text(80)
    branchId = serializers.UUIDField(required=False, allow_null=True)
    lat = StrictFloatField(min_value=-90, max_value=90)
    lng = StrictFloatField(min_value=-180, max_value=180)
    radiusM = StrictIntegerField(min_value=20, max_value=5000, default=150)


# ---------------------------------------------------------------- calendar and roster

class PublishIn(_KeywordFields):
    """{from, to}: both required."""
    keyword_fields = {'from': IsoDateField, 'to': IsoDateField}


class CalendarQueryIn(PublishIn):
    employeeId = serializers.UUIDField(required=False)


class RosterQueryIn(PublishIn):
    branchId = serializers.UUIDField(required=False)


class RosterCellIn(serializers.Serializer):
    employeeId = serializers.UUIDField()
    localDate = IsoDateField()
    shiftId = serializers.UUIDField(allow_null=True)


class RosterPutIn(serializers.Serializer):
    rows = serializers.ListField(child=RosterCellIn(), min_length=1, max_length=5000)


class RosterDeleteIn(serializers.Serializer):
    employeeId = serializers.UUIDField()
    localDate = IsoDateField()


class CopyWeekIn(serializers.Serializer):
    weekStart = IsoDateField()
