"""Request bodies of the e-signature API (strict: unknown keys are refused)."""
from __future__ import annotations

import re

from drf_spectacular.utils import extend_schema_serializer
from rest_framework import serializers

from hajiri.core.validation import IsoDateField
from hajiri.people.serializers import StrictSerializer, nullish_text, text


class _Fraction(serializers.FloatField):
    def __init__(self, **kw):
        super().__init__(min_value=0.0, max_value=1.0, **kw)


#: Field types a box can be (what the signer does there).
KINDS = ('signature', 'initials', 'name', 'email', 'date', 'text', 'number', 'checkbox', 'select')
#: Boxes per person on one document (initials on every page of a long contract fit).
MAX_FIELDS = 200


@extend_schema_serializer(component_name='SignaturePlacementIn')
class PlacementIn(StrictSerializer):
    """A field box: page (0-based, -1 = the audit-trail page) and x, y, w, h as fractions of the page, origin top
    left. kind is what the signer does there; label names text, number and select fields; options are a select's
    choices."""
    page = serializers.IntegerField(min_value=-1, max_value=9999)
    kind = serializers.ChoiceField(KINDS, default='signature')
    label = nullish_text(60)
    required = serializers.BooleanField(default=True)
    options = serializers.ListField(child=serializers.CharField(max_length=60), required=False, max_length=30)
    x = _Fraction()
    y = _Fraction()
    w = _Fraction()
    h = _Fraction()

    def validate(self, attrs):
        if attrs['w'] < 0.015 or attrs['h'] < 0.008:
            raise serializers.ValidationError('The field box is too small.')
        if attrs['x'] + attrs['w'] > 1.0001 or attrs['y'] + attrs['h'] > 1.0001:
            raise serializers.ValidationError('The field box goes off the page.')
        if attrs['kind'] == 'select':
            opts = [o.strip() for o in attrs.get('options') or [] if o.strip()]
            if len(opts) < 2:
                raise serializers.ValidationError('A dropdown needs at least two choices.')
            attrs['options'] = opts
        else:
            attrs.pop('options', None)
        return attrs


@extend_schema_serializer(component_name='SignatureSignerIn')
class SignerIn(StrictSerializer):
    employeeId = serializers.UUIDField()
    role = serializers.ChoiceField(('sign', 'fill', 'view'), default='sign')
    placements = PlacementIn(many=True, required=False, max_length=MAX_FIELDS)


@extend_schema_serializer(component_name='SignatureRequestIn')
@extend_schema_serializer(component_name='SignaturePrefilledIn')
class PrefilledIn(StrictSerializer):
    """A field HR fills before sending: text, date, a tick, or a picture (a PNG or JPEG data URL, e.g. a logo or stamp)."""
    page = serializers.IntegerField(min_value=0, max_value=9999)
    kind = serializers.ChoiceField(('text', 'date', 'name', 'checkbox', 'image'))
    label = nullish_text(60)
    value = serializers.CharField(max_length=400_000, allow_blank=True, trim_whitespace=False)
    x = _Fraction()
    y = _Fraction()
    w = _Fraction()
    h = _Fraction()

    def validate(self, attrs):
        if attrs['x'] + attrs['w'] > 1.0001 or attrs['y'] + attrs['h'] > 1.0001:
            raise serializers.ValidationError('The field goes off the page.')
        v = attrs['value']
        if attrs['kind'] == 'image':
            if not re.match(r'^data:image/(png|jpeg);base64,[A-Za-z0-9+/=]+$', v):
                raise serializers.ValidationError('Add a PNG or JPEG picture.')
        elif attrs['kind'] == 'checkbox':
            attrs['value'] = 'true' if v == 'true' else ''
        else:
            attrs['value'] = ' '.join(v.split())[:200]
            if not attrs['value']:
                raise serializers.ValidationError(f"Fill in \"{attrs.get('label') or 'your field'}\" before sending.")
        return attrs


class RequestIn(StrictSerializer):
    fileId = serializers.UUIDField(required=False)
    title = text(200)
    message = nullish_text(2000)
    sequential = serializers.BooleanField(default=False)
    dueOn = IsoDateField(as_string=False, required=False, allow_null=True)
    signers = SignerIn(many=True, min_length=1, max_length=20)
    prefilled = PrefilledIn(many=True, required=False, max_length=MAX_FIELDS)
    send = serializers.BooleanField(default=False)


@extend_schema_serializer(component_name='SignatureFieldValueIn')
class FieldValueIn(StrictSerializer):
    """What the signer typed into the field at `index` of their placements."""
    index = serializers.IntegerField(min_value=0, max_value=MAX_FIELDS - 1)
    value = serializers.CharField(max_length=200, allow_blank=True)


@extend_schema_serializer(component_name='SignatureSignIn')
class SignIn(StrictSerializer):
    """The signature (and initials) as PNG data URLs (drawn, or typed and drawn by the page), consent, and the password
    again."""
    signature = serializers.CharField(max_length=800_000, trim_whitespace=False, required=False, allow_null=True)
    consent = serializers.BooleanField()
    password = serializers.CharField(max_length=200, trim_whitespace=False)
    values = FieldValueIn(many=True, required=False, max_length=MAX_FIELDS)
    #: The initials as a PNG data URL, needed when the signer has an initials box.
    initials = serializers.CharField(max_length=300_000, trim_whitespace=False, required=False, allow_null=True)


@extend_schema_serializer(component_name='SignatureDeclineIn')
class DeclineIn(StrictSerializer):
    reason = text(500)


@extend_schema_serializer(component_name='SignatureVoidIn')
class VoidIn(StrictSerializer):
    reason = text(500)


@extend_schema_serializer(component_name='SignatureCountersignerIn')
class CountersignerIn(StrictSerializer):
    employeeId = serializers.UUIDField()
    placements = PlacementIn(many=True, min_length=1, max_length=MAX_FIELDS)


@extend_schema_serializer(component_name='SignatureBulkIn')
class BulkIn(StrictSerializer):
    """The same PDF to many employees: each gets their own copy with the same boxes, optionally countersigned (after
    them) by one person on every copy."""
    fileId = serializers.UUIDField()
    title = text(200)
    message = nullish_text(2000)
    dueOn = IsoDateField(as_string=False, required=False, allow_null=True)
    employeeIds = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=300)
    placements = PlacementIn(many=True, min_length=1, max_length=MAX_FIELDS)
    countersigner = CountersignerIn(required=False, allow_null=True)
    send = serializers.BooleanField(default=True)


@extend_schema_serializer(component_name='SavedSignatureIn')
class SavedSignatureIn(StrictSerializer):
    """The person's signature as a PNG data URL (drawn, typed or an uploaded photo with the paper removed)."""
    signature = serializers.CharField(max_length=800_000, trim_whitespace=False)
