"""Request bodies of the e-signature API (strict: unknown keys are refused)."""
from __future__ import annotations

from drf_spectacular.utils import extend_schema_serializer
from rest_framework import serializers

from hajiri.core.validation import IsoDateField
from hajiri.people.serializers import StrictSerializer, nullish_text, text


class _Fraction(serializers.FloatField):
    def __init__(self, **kw):
        super().__init__(min_value=0.0, max_value=1.0, **kw)


@extend_schema_serializer(component_name='SignaturePlacementIn')
class PlacementIn(StrictSerializer):
    """A signature box: page (0-based, -1 = the audit-trail page) and x, y, w, h as fractions of the page, origin top
    left."""
    page = serializers.IntegerField(min_value=-1, max_value=9999)
    kind = serializers.ChoiceField(('signature', 'name', 'date', 'text'), default='signature')
    label = nullish_text(60)
    required = serializers.BooleanField(default=True)
    x = _Fraction()
    y = _Fraction()
    w = _Fraction()
    h = _Fraction()

    def validate(self, attrs):
        if attrs['w'] < 0.03 or attrs['h'] < 0.012:
            raise serializers.ValidationError('The signature box is too small.')
        if attrs['x'] + attrs['w'] > 1.0001 or attrs['y'] + attrs['h'] > 1.0001:
            raise serializers.ValidationError('The signature box goes off the page.')
        return attrs


@extend_schema_serializer(component_name='SignatureSignerIn')
class SignerIn(StrictSerializer):
    employeeId = serializers.UUIDField()
    placements = PlacementIn(many=True, required=False, max_length=10)


@extend_schema_serializer(component_name='SignatureRequestIn')
class RequestIn(StrictSerializer):
    fileId = serializers.UUIDField(required=False)
    title = text(200)
    message = nullish_text(2000)
    sequential = serializers.BooleanField(default=False)
    dueOn = IsoDateField(as_string=False, required=False, allow_null=True)
    signers = SignerIn(many=True, min_length=1, max_length=20)
    send = serializers.BooleanField(default=False)


@extend_schema_serializer(component_name='SignatureFieldValueIn')
class FieldValueIn(StrictSerializer):
    """What the signer typed into the field at `index` of their placements."""
    index = serializers.IntegerField(min_value=0, max_value=9)
    value = serializers.CharField(max_length=200, allow_blank=True)


@extend_schema_serializer(component_name='SignatureSignIn')
class SignIn(StrictSerializer):
    """The signature as a PNG data URL (drawn, or a typed name drawn by the page), consent, and the password again."""
    signature = serializers.CharField(max_length=800_000, trim_whitespace=False)
    consent = serializers.BooleanField()
    password = serializers.CharField(max_length=200, trim_whitespace=False)
    values = FieldValueIn(many=True, required=False, max_length=10)


@extend_schema_serializer(component_name='SignatureDeclineIn')
class DeclineIn(StrictSerializer):
    reason = text(500)


@extend_schema_serializer(component_name='SignatureVoidIn')
class VoidIn(StrictSerializer):
    reason = text(500)


@extend_schema_serializer(component_name='SignatureCountersignerIn')
class CountersignerIn(StrictSerializer):
    employeeId = serializers.UUIDField()
    placements = PlacementIn(many=True, min_length=1, max_length=10)


@extend_schema_serializer(component_name='SignatureBulkIn')
class BulkIn(StrictSerializer):
    """The same PDF to many employees: each gets their own copy with the same boxes, optionally countersigned (after
    them) by one person on every copy."""
    fileId = serializers.UUIDField()
    title = text(200)
    message = nullish_text(2000)
    dueOn = IsoDateField(as_string=False, required=False, allow_null=True)
    employeeIds = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=300)
    placements = PlacementIn(many=True, min_length=1, max_length=10)
    countersigner = CountersignerIn(required=False, allow_null=True)
    send = serializers.BooleanField(default=True)


@extend_schema_serializer(component_name='SavedSignatureIn')
class SavedSignatureIn(StrictSerializer):
    """The person's signature as a PNG data URL (drawn, typed or an uploaded photo with the paper removed)."""
    signature = serializers.CharField(max_length=800_000, trim_whitespace=False)
