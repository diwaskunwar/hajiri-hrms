"""Request bodies of the finance API (strict: unknown keys are refused)."""
from __future__ import annotations

from rest_framework import serializers

from hajiri.core.validation import IsoDateField, MoneyField
from hajiri.people.serializers import StrictSerializer, text


class AccountIn(StrictSerializer):
    code = text(40)
    name = text(120)
    type = serializers.ChoiceField(('asset', 'liability', 'expense', 'income', 'equity'))
    active = serializers.BooleanField(default=True)


class MappingItemIn(StrictSerializer):
    key = text(60)
    role = serializers.ChoiceField(('expense', 'liability', 'asset'))
    accountId = serializers.UUIDField(allow_null=True)


class MappingIn(StrictSerializer):
    items = MappingItemIn(many=True, max_length=500)


class ExportIn(StrictSerializer):
    format = serializers.ChoiceField(('csv', 'tally'))
    ids = serializers.ListField(child=serializers.UUIDField(), required=False, max_length=2000)


class VoidIn(StrictSerializer):
    reason = text(300)


class ColumnIn(StrictSerializer):
    header = text(60)
    field = text(40)


class BankFormatIn(StrictSerializer):
    code = serializers.RegexField(r'^[a-z0-9-]{1,40}$', error_messages={'invalid': 'lower-case letters, digits and -'})
    name = text(120)
    columns = ColumnIn(many=True, min_length=1, max_length=20)
    delimiter = serializers.ChoiceField((',', ';', '|', '\t'), default=',')
    header = serializers.BooleanField(default=True)
    active = serializers.BooleanField(default=True)


class BankFileIn(StrictSerializer):
    runId = serializers.UUIDField()
    formatId = serializers.UUIDField()


class DepositIn(StrictSerializer):
    bsYear = serializers.IntegerField(min_value=2070, max_value=2100)
    bsMonth = serializers.IntegerField(min_value=1, max_value=12)
    kind = serializers.ChoiceField(('tds', 'ssf', 'pf', 'cit'))
    amount = MoneyField()
    depositedOn = IsoDateField(as_string=False)
    reference = text(120)
