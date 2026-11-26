"""
The request contracts of the device and biometric services (the zod schemas of devices/routes.ts and
biometrics/routes.ts), as DRF serializers validated with hajiri.core.validation.validate. The TS strings were not
trimmed, so no CharField here trims either: a PIN of '7\n' must be refused, not cleaned up.
"""
from rest_framework import serializers

from hajiri.core.validation import IsoDateField

from .constants import (COMMANDS, PIN_MESSAGE, PIN_RE, QUARANTINE_BULK_MAX, REASON_MAX, REGISTRATION_HOURS,
                        REGISTRATION_HOURS_MAX, SERIAL_MESSAGE, VENDOR_PROTOCOL)

MODALITIES = ('face', 'fingerprint', 'palm', 'card')
QUARANTINE_STATUSES = ('pending', 'accepted', 'rejected')


class ActivateIn(serializers.Serializer):
    branchId = serializers.UUIDField(required=False)
    name = serializers.CharField(max_length=120, required=False, allow_blank=True, trim_whitespace=False)
    # The address or network the terminal pushes from; omitted: the address learned from its first contact is confirmed.
    sourceCidr = serializers.CharField(max_length=64, required=False)


class DeviceIn(serializers.Serializer):
    """Add a terminal before it first contacts the gateway."""
    serialNo = serializers.RegexField(r'^[A-Za-z0-9_.:-]{1,64}\Z', error_messages={'invalid': SERIAL_MESSAGE})
    vendor = serializers.ChoiceField(tuple(VENDOR_PROTOCOL))
    name = serializers.CharField(max_length=120, required=False, allow_blank=True, trim_whitespace=False)
    branchId = serializers.UUIDField(required=False)
    sourceCidr = serializers.CharField(max_length=64, required=False, allow_blank=True)
    expiresInHours = serializers.IntegerField(min_value=1, max_value=REGISTRATION_HOURS_MAX, default=REGISTRATION_HOURS)


class SourceIn(serializers.Serializer):
    """null clears the binding: the terminal's next contact is learned again and waits for confirmation."""
    cidr = serializers.CharField(max_length=64, allow_null=True)


class MapIn(serializers.Serializer):
    pin = serializers.RegexField(PIN_RE, trim_whitespace=False, error_messages={'invalid': PIN_MESSAGE})
    employeeId = serializers.UUIDField()
    syncToDevice = serializers.BooleanField(default=True)
    replace = serializers.BooleanField(default=False)

    def get_fields(self):
        # `from` is a Python keyword, so it cannot be a class attribute.
        return {**super().get_fields(), 'from': IsoDateField()}


class CommandIn(serializers.Serializer):
    command = serializers.ChoiceField(COMMANDS)
    # Required for the commands a second person approves (CLEAR LOG); checked in the service.
    reason = serializers.CharField(max_length=REASON_MAX, required=False, allow_blank=True)


class QuarantineQuery(serializers.Serializer):
    status = serializers.ChoiceField(QUARANTINE_STATUSES, default='pending')


class QuarantineDecisionIn(serializers.Serializer):
    note = serializers.CharField(max_length=500, required=False, allow_blank=True)


class QuarantineBulkIn(serializers.Serializer):
    ids = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=QUARANTINE_BULK_MAX)
    note = serializers.CharField(max_length=500, required=False, allow_blank=True)


class ConsentIn(serializers.Serializer):
    employeeId = serializers.UUIDField()
    purpose = serializers.CharField(min_length=1, max_length=200, default='attendance', trim_whitespace=False)
    modality = serializers.ChoiceField(MODALITIES)
    # The version of the notice the page showed. Optional: the server records its own current version, and
    # refuses a current-format version that is not the current one (the notice changed while the page was open).
    noticeVersion = serializers.CharField(min_length=1, max_length=40, required=False, trim_whitespace=False)
    signature = serializers.CharField(max_length=4000, required=False, allow_blank=True, trim_whitespace=False)
    # HR recording consent for someone else: the scan of the signed paper form (an upload with purpose consent_form).
    formFileId = serializers.UUIDField(required=False)


class EmployeeQuery(serializers.Serializer):
    employeeId = serializers.UUIDField()


class RetentionRunIn(serializers.Serializer):
    templateGraceDays = serializers.IntegerField(min_value=0, max_value=365, default=30)
    #: Only count what would be shredded (every retention deletion has a dry run).
    dryRun = serializers.BooleanField(default=False)


__all__ = ['ActivateIn', 'DeviceIn', 'SourceIn', 'MapIn', 'CommandIn', 'QuarantineQuery', 'QuarantineDecisionIn',
           'QuarantineBulkIn', 'ConsentIn', 'EmployeeQuery', 'RetentionRunIn', 'MODALITIES', 'QUARANTINE_STATUSES']
