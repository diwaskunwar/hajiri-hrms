"""Request bodies of the contractor payments API (strict: unknown keys are refused)."""
from __future__ import annotations

from drf_spectacular.utils import extend_schema_serializer
from rest_framework import serializers

from hajiri.core.validation import IsoDateField, MoneyField
from hajiri.db.models import ContractorPayment, ContractRate
from hajiri.people.serializers import StrictSerializer, nullish, nullish_text, text


class _Strict(StrictSerializer):
    """`from` and `to` are Python keywords: subclasses list such fields in `keyword_fields`."""
    keyword_fields: dict = {}

    def get_fields(self):
        fields = super().get_fields()
        for name, make in self.keyword_fields.items():
            fields[name] = make()
        return fields


def _quantity(**kw) -> serializers.RegexField:
    return serializers.RegexField(r'^-?\d{1,7}(\.\d{1,2})?$', error_messages={'invalid': 'a number with up to 2 decimals'},
                                  **kw)


@extend_schema_serializer(component_name='ContractorRateIn')
class RateIn(_Strict):
    contractorId = nullish(serializers.UUIDField)
    workerCategoryId = nullish(serializers.UUIDField)
    employeeId = nullish(serializers.UUIDField)
    basis = serializers.ChoiceField(ContractRate.Basis.values)
    rate = MoneyField()
    otRate = MoneyField(required=False, allow_null=True)
    serviceChargePct = serializers.RegexField(r'^\d{1,2}(\.\d{1,2})?$|^100(\.0{1,2})?$', required=False, allow_null=True,
                                              error_messages={'invalid': 'a percentage from 0 to 100'})
    note = nullish_text(500)
    keyword_fields = {'from': IsoDateField, 'to': lambda: IsoDateField(required=False, allow_null=True)}

    def validate(self, attrs):
        for k in ('rate', 'otRate'):
            if attrs.get(k) is not None and attrs[k].startswith('-'):
                raise serializers.ValidationError({k: 'cannot be negative'})
        return attrs


class RateEndIn(_Strict):
    keyword_fields = {'to': IsoDateField}


class LineIn(_Strict):
    employeeId = nullish(serializers.UUIDField)
    description = text(300)
    quantity = _quantity(required=False, allow_null=True)
    unit = nullish_text(20)
    rate = MoneyField(required=False, allow_null=True)
    otHours = _quantity(required=False, allow_null=True)
    otRate = MoneyField(required=False, allow_null=True)
    amount = MoneyField(required=False, allow_null=True)
    adjustReason = nullish_text(300)


class PaymentIn(_Strict):
    """A draft bill. Lines replace the draft's lines; their amount is quantity x rate plus overtime unless given. The
    contractor may be left out only on a correction of a wage sheet (whose payee is the company's own contract workers)."""
    contractorId = nullish(serializers.UUIDField)
    invoiceNo = nullish_text(60)
    invoiceDate = nullish(IsoDateField)
    invoiceFileId = nullish(serializers.UUIDField)
    description = nullish_text(500)
    serviceCharge = MoneyField(required=False, allow_null=True)
    tdsCategory = nullish_text(40)
    correctsId = nullish(serializers.UUIDField)
    lines = LineIn(many=True, max_length=500)
    keyword_fields = {'from': IsoDateField, 'to': IsoDateField}


class PaymentUpdateIn(PaymentIn):
    """Editing a draft: the contractor and the payment it corrects stay as they were."""
    contractorId = None
    correctsId = None
    lines = LineIn(many=True, max_length=500, required=False)
    keyword_fields = {'from': lambda: IsoDateField(required=False), 'to': lambda: IsoDateField(required=False)}


class DecideIn(_Strict):
    decision = serializers.ChoiceField(('approve', 'reject'))
    reason = nullish_text(500)


@extend_schema_serializer(component_name='ContractorPaymentCancelIn')
class CancelIn(_Strict):
    reason = nullish_text(500)


class PayIn(_Strict):
    method = serializers.ChoiceField(ContractorPayment.Method.values)
    reference = nullish_text(100)
    paidOn = IsoDateField()


class PaymentsQueryIn(serializers.Serializer):
    status = serializers.ChoiceField(ContractorPayment.Status.values, required=False)
    contractorId = serializers.UUIDField(required=False)
    q = serializers.CharField(required=False, max_length=100, allow_blank=True)


class AttendanceBillIn(_Strict):
    """A draft priced from attendance: a labour supplier's workers (contractorId), or with no contractor the contract
    workers the company pays itself (a wage sheet)."""
    contractorId = nullish(serializers.UUIDField)
    description = nullish_text(500)
    tdsCategory = nullish_text(40)
    invoiceNo = nullish_text(60)
    keyword_fields = {'from': IsoDateField, 'to': IsoDateField}


class ReportQueryIn(_Strict):
    contractorId = nullish(serializers.UUIDField)
    format = serializers.ChoiceField(('json', 'csv'), required=False)
    keyword_fields = {'from': IsoDateField, 'to': IsoDateField}


class TdsQueryIn(_Strict):
    bsYear = serializers.IntegerField(min_value=2070, max_value=2200)
    bsMonth = serializers.IntegerField(min_value=1, max_value=12)
    format = serializers.ChoiceField(('json', 'csv'), required=False)
