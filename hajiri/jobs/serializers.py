"""Request bodies of the jobs API (strict: unknown keys are refused)."""
from __future__ import annotations

from rest_framework import serializers

from hajiri.core.validation import IsoDateField, MoneyField
from hajiri.people.serializers import StrictSerializer, nullish, nullish_text, text


class FamilyIn(StrictSerializer):
    code = text(20)
    nameEn = text(120)
    description = nullish_text(500)
    active = serializers.BooleanField(required=False, default=True)


class GradeIn(StrictSerializer):
    code = text(40)
    nameEn = text(120)
    rank = nullish(serializers.IntegerField, min_value=1, max_value=99)
    payMin = MoneyField(required=False, allow_null=True)
    payMid = MoneyField(required=False, allow_null=True)
    payMax = MoneyField(required=False, allow_null=True)
    note = nullish_text(500)
    active = serializers.BooleanField(required=False, default=True)


class PlaceIn(StrictSerializer):
    gradeId = serializers.UUIDField(required=False, allow_null=True)
    familyId = serializers.UUIDField(required=False, allow_null=True)


class KpiIn(StrictSerializer):
    title = text(200)
    target = nullish_text(120)


class JdIn(StrictSerializer):
    designationId = serializers.UUIDField(required=False)
    title = text(160)
    summary = serializers.CharField(max_length=4000, required=False, allow_blank=True, default='')
    responsibilities = serializers.ListField(child=serializers.CharField(max_length=500, allow_blank=True), required=False, max_length=40)
    requirements = serializers.ListField(child=serializers.CharField(max_length=500, allow_blank=True), required=False, max_length=40)
    kpis = KpiIn(many=True, required=False, max_length=20)
    requiresAck = serializers.BooleanField(required=False, default=True)


class AckIn(StrictSerializer):
    password = serializers.CharField(max_length=200, trim_whitespace=False)
    typedName = text(120)


class MatrixRowIn(StrictSerializer):
    minRating = serializers.DecimalField(max_digits=4, decimal_places=2, min_value=0)
    label = serializers.CharField(max_length=60, required=False, allow_blank=True)
    pct = serializers.ListField(child=serializers.DecimalField(max_digits=5, decimal_places=2, min_value=0, max_value=100),
                                min_length=1, max_length=6)


class MatrixIn(StrictSerializer):
    zones = serializers.ListField(child=serializers.DecimalField(max_digits=5, decimal_places=3), max_length=5)
    rows = MatrixRowIn(many=True, max_length=10)
    noRatingPct = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=0, max_value=100, required=False)


class CycleIn(StrictSerializer):
    name = text(120)
    perfCycleId = serializers.UUIDField(required=False, allow_null=True)
    effectiveFrom = IsoDateField()
    budgetPct = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=0, max_value=100, required=False)
    matrix = MatrixIn(required=False)
    note = nullish_text(500)


class ProposalIn(StrictSerializer):
    proposedPct = serializers.DecimalField(max_digits=5, decimal_places=2, min_value=0, max_value=100)
    note = nullish_text(300)


class ReasonIn(StrictSerializer):
    reason = text(300)


class ArrearsIn(StrictSerializer):
    periodId = serializers.UUIDField()


# ---------------------------------------------------------------- positions (0056)

class PositionIn(StrictSerializer):
    code = nullish_text(40)                      # empty: the next P-0001 style code
    title = text(120)
    designationId = serializers.UUIDField(required=False, allow_null=True)
    orgUnitId = serializers.UUIDField(required=False, allow_null=True)
    branchId = serializers.UUIDField(required=False, allow_null=True)
    costCentreId = serializers.UUIDField(required=False, allow_null=True)
    reportsToId = serializers.UUIDField(required=False, allow_null=True)
    fte = serializers.DecimalField(max_digits=3, decimal_places=2, min_value=0.01, max_value=1, required=False, allow_null=True)
    budgetMonthly = MoneyField(required=False, allow_null=True)
    status = serializers.ChoiceField(('active', 'frozen', 'closed'), required=False)
    note = nullish_text(1000)


class HolderIn(StrictSerializer):
    employeeId = serializers.UUIDField(required=False, allow_null=True)   # empty: nobody holds it any more
    since = IsoDateField(required=False, allow_null=True)
    move = serializers.BooleanField(required=False, default=False)


class PlanIn(StrictSerializer):
    orgUnitId = serializers.UUIDField()
    fiscalYear = serializers.IntegerField(min_value=2000, max_value=2200)
    plannedHeadcount = serializers.IntegerField(min_value=0, max_value=100000)
    plannedMonthlyCost = MoneyField(required=False, allow_null=True)
    note = nullish_text(500)


class RuleIn(StrictSerializer):
    requireForHiring = serializers.BooleanField()
