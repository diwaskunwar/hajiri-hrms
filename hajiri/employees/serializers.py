"""
Request contracts of the employee master as DRF
serializers. The TS schema does not trim these strings, so neither do the fields here.
"""
from __future__ import annotations

from rest_framework import serializers

from hajiri.core.validation import IsoDateField
from hajiri.db.models import Employee, EmployeeAssignment
from hajiri.people.serializers import PAN_RE, PatternField, raw_text

EMPLOYMENT_TYPES = tuple(EmployeeAssignment.EmploymentType.values)


def _opt(n: int, **kw) -> serializers.CharField:
    """An optional text field that may be cleared: an empty string and null both clear it (service.clean_body)."""
    return raw_text(n, required=False, allow_null=True, **kw)


def _pan(**kw) -> PatternField:
    return PatternField(PAN_RE, error_messages={'invalid': 'PAN must be 9 digits'}, trim_whitespace=False, **kw)


class EmployeeIn(serializers.Serializer):
    """POST /employees (and, with partial=True, PATCH /employees/:id). Optional fields can be cleared with null (or an
    empty string for text): the edit form sends only what changed."""
    empCode = raw_text(32, min_length=1)
    nameEn = raw_text(120, min_length=1)
    nameNe = _opt(120)
    gender = serializers.ChoiceField(Employee.Gender.values, required=False, allow_null=True, allow_blank=True)
    dob = IsoDateField(required=False, allow_null=True)
    maritalStatus = serializers.ChoiceField(Employee.MaritalStatus.values, required=False, allow_null=True, allow_blank=True)
    joinDate = IsoDateField(required=False, allow_null=True)
    exitDate = IsoDateField(required=False, allow_null=True)
    designation = _opt(120)
    grade = _opt(40)
    phone = _opt(30)
    email = serializers.EmailField(required=False, trim_whitespace=False, allow_null=True, allow_blank=True)
    otEligible = serializers.BooleanField(required=False)
    workFromHome = serializers.BooleanField(required=False)
    weeklyOffDays = serializers.ListField(child=serializers.IntegerField(min_value=0, max_value=6), required=False)
    regime = serializers.ChoiceField(Employee.Regime.values, required=False)
    ssfId = _opt(20)
    pfId = _opt(40)
    citId = _opt(40)
    pan = _pan(required=False)
    bankCode = _opt(20)
    bankBranch = _opt(80)
    bankAccount = raw_text(40, min_length=4, required=False)
    isResident = serializers.BooleanField(required=False)
    remoteAreaClass = serializers.ChoiceField(Employee.RemoteAreaClass.values, required=False, allow_null=True)
    disability = serializers.BooleanField(required=False)
    festivalMonth = serializers.IntegerField(min_value=1, max_value=12, required=False, allow_null=True)
    probationEnd = IsoDateField(required=False, allow_null=True)
    # Placement is set when the employee is added; afterwards it changes through career events (service.update_employee).
    branchId = serializers.UUIDField(required=False, allow_null=True)
    orgUnitId = serializers.UUIDField(required=False, allow_null=True)
    managerId = serializers.UUIDField(required=False, allow_null=True)
    employmentType = serializers.ChoiceField(EMPLOYMENT_TYPES, required=False)
    # null ends the current shift from today.
    shiftId = serializers.UUIDField(required=False, allow_null=True)


class EmployeeListQuery(serializers.Serializer):
    status = serializers.ChoiceField(Employee.Status.values, required=False)
    search = _opt(100)
    branchId = serializers.UUIDField(required=False)
    pan = _pan(required=False)
    # The people behind an Insights number: a department with the units below it, and join and exit
    # dates, read exactly as Insights counts them (service.with_placement_and_dates).
    orgUnitId = serializers.UUIDField(required=False)
    # Only the department itself, not the units below it (an Insights department bar counts each unit on its own).
    orgUnitOnly = serializers.BooleanField(required=False)
    joinedFrom = IsoDateField(required=False)
    joinedTo = IsoDateField(required=False)
    exitedFrom = IsoDateField(required=False)
    exitedTo = IsoDateField(required=False)
    # On the books on that day: joined by then and not yet left (Insights' headcount at a month end).
    activeOn = IsoDateField(required=False)

    def validate(self, attrs):
        for a, b in (('joinedFrom', 'joinedTo'), ('exitedFrom', 'exitedTo')):
            if attrs.get(a) and attrs.get(b) and attrs[a] > attrs[b]:
                raise serializers.ValidationError({b: 'the end date is before the start date'})
        return attrs
