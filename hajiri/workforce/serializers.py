"""Request bodies of the workforce API (strict: unknown keys are refused, as the people API does)."""
from __future__ import annotations

from drf_spectacular.utils import extend_schema_serializer
from rest_framework import serializers

from hajiri.core.validation import IsoDateField
from hajiri.db.models import AllowanceRule, Contractor, EmployeeAssignment
from hajiri.people.serializers import StrictSerializer, nullish, nullish_text, regex, text


class _Strict(StrictSerializer):
    """`from` and `to` are Python keywords: subclasses list such fields in `keyword_fields`."""
    keyword_fields: dict = {}

    def get_fields(self):
        fields = super().get_fields()
        for name, make in self.keyword_fields.items():
            fields[name] = make()
        return fields


class CostCentreIn(_Strict):
    code = text(20)
    nameEn = text(120)
    nameNe = nullish_text(120)
    parentId = nullish(serializers.UUIDField)
    active = serializers.BooleanField(required=False)
    note = nullish_text(500)


@extend_schema_serializer(component_name='WorkerCategoryIn')
class CategoryIn(_Strict):
    code = text(20)
    nameEn = text(120)
    nameNe = nullish_text(120)
    description = nullish_text(500)
    payrollEligible = serializers.BooleanField(required=False)
    otEligible = serializers.BooleanField(required=False, allow_null=True)
    leaveCodes = serializers.ListField(child=serializers.CharField(max_length=20), required=False, allow_null=True,
                                       max_length=50)
    active = serializers.BooleanField(required=False)


class ContractorIn(_Strict):
    code = text(20)
    name = text(200)
    pan = regex(r'^\d{9}$', 'PAN is 9 digits', required=False, allow_null=True)
    licenceNo = nullish_text(60)
    licenceValidFrom = nullish(IsoDateField)
    licenceValidTo = nullish(IsoDateField)
    contactName = nullish_text(120)
    phone = nullish_text(30)
    email = serializers.EmailField(required=False, allow_null=True, allow_blank=True, max_length=200)
    address = nullish_text(300)
    payrollIncluded = serializers.BooleanField(required=False)
    status = serializers.ChoiceField(Contractor.Status.values, required=False)
    note = nullish_text(500)
    # Contractor payments (hajiri/contractors): who this is, VAT, TDS and where to pay. The account number is written
    # only (stored encrypted); reads give its last four digits.
    kind = serializers.ChoiceField(Contractor.Kind.values, required=False)
    vatRegistered = serializers.BooleanField(required=False)
    vatNo = regex(r'^\d{9}$', 'VAT number is 9 digits', required=False, allow_null=True)
    tdsCategory = nullish_text(40)
    bankName = nullish_text(120)
    bankBranch = nullish_text(120)
    bankAccountName = nullish_text(200)
    bankAccount = regex(r'^[0-9A-Za-z-]{4,34}$', 'account number: 4 to 34 letters, digits or dashes', required=False,
                        allow_null=True)


class PlacementIn(_Strict):
    """Workforce fields of the dated assignment, from a date. A key left out keeps its value; null clears it."""
    costCentreId = nullish(serializers.UUIDField)
    workerCategoryId = nullish(serializers.UUIDField)
    engagementType = serializers.ChoiceField(EmployeeAssignment.EngagementType.values, required=False)
    contractorId = nullish(serializers.UUIDField)
    keyword_fields = {'from': IsoDateField}


class PatternIn(_Strict):
    code = text(20)
    name = text(120)
    description = nullish_text(500)
    # One entry per day of the cycle: a shift id, or null for a day off.
    days = serializers.ListField(child=serializers.UUIDField(allow_null=True), min_length=1, max_length=56)
    active = serializers.BooleanField(required=False)


class CrewIn(_Strict):
    code = text(20)
    name = text(120)
    patternId = serializers.UUIDField()
    anchorDate = IsoDateField()
    branchId = nullish(serializers.UUIDField)
    orgUnitId = nullish(serializers.UUIDField)
    active = serializers.BooleanField(required=False)


@extend_schema_serializer(component_name='CrewMembersIn')
class MembersIn(_Strict):
    employeeIds = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=1000)
    keyword_fields = {'from': IsoDateField}


@extend_schema_serializer(component_name='RotationApplyIn')
class ApplyIn(_Strict):
    crewIds = serializers.ListField(child=serializers.UUIDField(), required=False, max_length=200)
    dryRun = serializers.BooleanField(default=True)
    overwriteManual = serializers.BooleanField(default=False)
    keyword_fields = {'from': IsoDateField, 'to': IsoDateField}


class WorkingTimeQueryIn(_Strict):
    crewId = serializers.UUIDField(required=False)
    branchId = serializers.UUIDField(required=False)
    keyword_fields = {'from': IsoDateField, 'to': IsoDateField}


class DevicePinIn(_Strict):
    branchId = serializers.UUIDField()
    pin = serializers.RegexField(r'^[0-9A-Za-z]{1,24}$', required=False,
                                 error_messages={'invalid': 'the terminal user number: 1 to 24 letters or digits'})
    keyword_fields = {'from': IsoDateField}


class AllowanceRuleIn(_Strict):
    """A shift or night allowance rule (workforce/allowances.py): an amount, or a rate of the day's or hourly wage."""
    code = regex(r'^[A-Z][A-Z0-9_]{1,23}$', 'a code of 2 to 24 capital letters, digits or _ that starts with a letter')
    name = text(120)
    kind = serializers.ChoiceField(AllowanceRule.Kind.values)
    shiftIds = serializers.ListField(child=serializers.UUIDField(), required=False, max_length=50)
    categoryIds = serializers.ListField(child=serializers.UUIDField(), required=False, max_length=50)
    amount = regex(r'^\d{1,10}(\.\d{1,2})?$', 'an amount in rupees with up to 2 decimals', required=False, allow_null=True)
    rate = regex(r'^\d{1,3}(\.\d{1,4})?$', 'a rate with up to 4 decimals, such as 0.25', required=False, allow_null=True)
    taxable = serializers.BooleanField(required=False)
    note = nullish_text(500)
    keyword_fields = {'from': IsoDateField, 'to': lambda: IsoDateField(required=False, allow_null=True)}


class AllowanceEndIn(_Strict):
    keyword_fields = {'to': IsoDateField}
