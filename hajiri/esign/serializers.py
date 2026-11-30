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
KINDS = ('signature', 'initials', 'name', 'email', 'date', 'company', 'title', 'text', 'number', 'checkbox', 'select',
         'radio', 'attachment', 'note')
#: Kinds with a list of choices.
CHOICE_KINDS = ('select', 'radio')
#: Boxes per person on one document (initials on every page of a long contract fit).
MAX_FIELDS = 200


@extend_schema_serializer(component_name='SignaturePlacementIn')
class PlacementIn(StrictSerializer):
    """A field box: page (0-based, -1 = the audit-trail page) and x, y, w, h as fractions of the page, origin top
    left. kind is what the signer does there; label names the field (for an attachment, the document asked for, e.g.
    "Citizenship"); options are the choices of a dropdown or radio group; note is the text of a note to the signer."""
    page = serializers.IntegerField(min_value=-1, max_value=9999)
    kind = serializers.ChoiceField(KINDS, default='signature')
    label = nullish_text(60)
    required = serializers.BooleanField(default=True)
    options = serializers.ListField(child=serializers.CharField(max_length=60), required=False, max_length=30)
    note = nullish_text(500)
    x = _Fraction()
    y = _Fraction()
    w = _Fraction()
    h = _Fraction()

    def validate(self, attrs):
        if attrs['w'] < 0.015 or attrs['h'] < 0.008:
            raise serializers.ValidationError('The field box is too small.')
        if attrs['x'] + attrs['w'] > 1.0001 or attrs['y'] + attrs['h'] > 1.0001:
            raise serializers.ValidationError('The field box goes off the page.')
        if attrs['kind'] in CHOICE_KINDS:
            opts = list(dict.fromkeys(o.strip() for o in attrs.get('options') or [] if o.strip()))
            if len(opts) < 2:
                raise serializers.ValidationError(
                    f"A {'dropdown' if attrs['kind'] == 'select' else 'choice'} needs at least two options.")
            attrs['options'] = opts
        else:
            attrs.pop('options', None)
        if attrs['kind'] == 'note':
            if not (attrs.get('note') or '').strip():
                raise serializers.ValidationError('Write the note.')
            attrs['required'] = False
        else:
            attrs.pop('note', None)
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


@extend_schema_serializer(component_name='SignatureAttachmentIn')
class AttachmentIn(StrictSerializer):
    """A file the signer adds for the attachment field at `index` (PDF, JPEG or PNG, as a data URL)."""
    index = serializers.IntegerField(min_value=0, max_value=MAX_FIELDS - 1)
    filename = text(200)
    dataUrl = serializers.CharField(max_length=4_200_000, trim_whitespace=False)


@extend_schema_serializer(component_name='SignatureSavedFieldIn')
class SavedFieldIn(StrictSerializer):
    """A field set up once and kept to place again (Saved fields in the editor)."""
    name = text(60)
    kind = serializers.ChoiceField([k for k in KINDS if k not in ('signature', 'initials')])
    label = nullish_text(60)
    required = serializers.BooleanField(default=True)
    options = serializers.ListField(child=serializers.CharField(max_length=60), required=False, max_length=30)
    note = nullish_text(500)
    w = _Fraction()
    h = _Fraction()


class SavedFieldsIn(StrictSerializer):
    fields = SavedFieldIn(many=True, max_length=50)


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
