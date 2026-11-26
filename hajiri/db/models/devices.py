"""Devices tables. Generated from the SQL schema, then edited by hand.

Foreign keys use DO_NOTHING: the database enforces ON DELETE (cascade, set null or restrict) itself.
"""
from django.contrib.postgres.fields import ArrayField, DateRangeField
from django.db import models
from django.db.models.functions import Now

from .base import CompanyQuerySet


class BiometricTemplate(models.Model):
    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    employee = models.ForeignKey('Employee', models.DO_NOTHING, related_name='biometric_templates', blank=True, null=True)
    device_user_pin = models.TextField(blank=True, null=True)
    modality = models.TextField()
    vendor_format = models.TextField()
    ciphertext = models.BinaryField()
    key_version = models.IntegerField(db_default=1)
    aad_hash = models.TextField()
    enrolled_on_device = models.ForeignKey('Device', models.DO_NOTHING, related_name='biometric_templates', blank=True, null=True)
    consent = models.ForeignKey('ConsentRecord', models.DO_NOTHING, related_name='biometric_templates', blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    shredded_at = models.DateTimeField(blank=True, null=True)

    company_scope = 'employee__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'biometric_template'

    def __str__(self):
        return f'BiometricTemplate {self.id}'


class Device(models.Model):
    class Protocol(models.TextChoices):
        ADMS = 'adms', 'ADMS'
        ISAPI = 'isapi', 'ISAPI'
        GSDK = 'gsdk', 'GSDK'
        CROSSCHEX = 'crosschex', 'CrossChex'
        APP = 'app', 'App'
        MANUAL = 'manual', 'Manual'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        ACTIVE = 'active', 'Active'
        DISABLED = 'disabled', 'Disabled'

    class Vendor(models.TextChoices):
        ZKTECO = 'zkteco', 'ZKTeco'
        HIKVISION = 'hikvision', 'Hikvision'
        SUPREMA = 'suprema', 'Suprema'
        ANVIZ = 'anviz', 'Anviz'
        MOBILE = 'mobile', 'Mobile'
        KIOSK = 'kiosk', 'Kiosk'
        MANUAL = 'manual', 'Manual'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='devices', blank=True, null=True)
    branch = models.ForeignKey('hajiri.Branch', models.DO_NOTHING, related_name='devices', blank=True, null=True)
    serial_no = models.TextField(unique=True)
    vendor = models.TextField(choices=Vendor)
    protocol = models.TextField(choices=Protocol)
    name = models.TextField(blank=True, null=True)
    status = models.TextField(choices=Status, db_default='pending')
    comm_key_hash = models.TextField(blank=True, null=True)
    fw_version = models.TextField(blank=True, null=True)
    tz_offset_min = models.SmallIntegerField(db_default=345)
    push_version = models.TextField(blank=True, null=True)
    attlog_stamp = models.TextField(db_default='0')
    oplog_stamp = models.TextField(db_default='0')
    last_handshake_at = models.DateTimeField(blank=True, null=True)
    last_seen_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    clock_drift_sec = models.IntegerField(blank=True, null=True)
    # Source binding: the address or network the terminal must push from. Learned from the first contact
    # (source_learned_at) until an administrator confirms or edits it (source_confirmed_at/by).
    source_cidr = models.TextField(blank=True, null=True)
    source_learned_at = models.DateTimeField(blank=True, null=True)
    source_confirmed_at = models.DateTimeField(blank=True, null=True)
    source_confirmed_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='devices_source_confirmed',
                                            db_column='source_confirmed_by', blank=True, null=True)
    last_source_ip = models.TextField(blank=True, null=True)
    # The latest request refused because it came from outside the binding (shown on the Devices page).
    source_refused_ip = models.TextField(blank=True, null=True)
    source_refused_at = models.DateTimeField(blank=True, null=True)
    # The refusal HR was last told about (the worker's deviceSourceRefusalAlerts job; the gateway reads no user data).
    source_refusal_notified_at = models.DateTimeField(blank=True, null=True)
    # A pending registration accepts the terminal's first contact only until then.
    pending_expires_at = models.DateTimeField(blank=True, null=True)

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'device'

    def __str__(self):
        return str(self.name)


class DeviceCommand(models.Model):
    class Status(models.TextChoices):
        QUEUED = 'queued', 'Queued'
        SENT = 'sent', 'Sent'
        ACKED = 'acked', 'Acked'
        FAILED = 'failed', 'Failed'

    id = models.BigAutoField(primary_key=True)
    device = models.ForeignKey(Device, models.DO_NOTHING, related_name='device_commands')
    command = models.TextField()
    status = models.TextField(choices=Status, db_default='queued')
    return_code = models.IntegerField(blank=True, null=True)
    queued_at = models.DateTimeField(db_default=Now())
    sent_at = models.DateTimeField(blank=True, null=True)
    acked_at = models.DateTimeField(blank=True, null=True)
    attempts = models.IntegerField(db_default=0)
    # The command id sent with the latest delivery ("C:<nonce>:<command>"); only an acknowledgement that echoes it
    # completes the command.
    delivery_nonce = models.BigIntegerField(blank=True, null=True)

    company_scope = 'device__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'device_command'

    def __str__(self):
        return f'DeviceCommand {self.id}'


class DeviceUserMap(models.Model):
    pk = models.CompositePrimaryKey('device_id', 'device_user_pin', 'valid')
    device = models.ForeignKey(Device, models.DO_NOTHING, related_name='device_user_maps')
    device_user_pin = models.TextField()
    employee = models.ForeignKey('Employee', models.DO_NOTHING, related_name='device_user_maps')
    valid = DateRangeField()

    company_scope = 'employee__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'device_user_map'

    def __str__(self):
        return f'DeviceUserMap {self.pk}'


class DeviceCommandRequest(models.Model):
    """A terminal command that needs a second person's approval before it is queued (CLEAR LOG)."""
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'
        CANCELLED = 'cancelled', 'Cancelled'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='device_command_requests')
    device = models.ForeignKey(Device, models.DO_NOTHING, related_name='command_requests')
    command = models.TextField()
    reason = models.TextField()
    requested_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='device_command_requests',
                                     db_column='requested_by')
    status = models.TextField(choices=Status, db_default='pending')
    decided_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='device_command_requests_decided',
                                   db_column='decided_by', blank=True, null=True)
    decided_at = models.DateTimeField(blank=True, null=True)
    decision_reason = models.TextField(blank=True, null=True)
    queued_command = models.ForeignKey(DeviceCommand, models.DO_NOTHING, related_name='requests', db_column='command_id',
                                       blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'device_command_request'

    def __str__(self):
        return f'DeviceCommandRequest {self.id}'


class PunchSigningKey(models.Model):
    """A public key the gateway signs punches with. Recorded by the gateway the first time it stores a punch;
    append-only. Punches name it in signing_key_id, so their signatures stay verifiable after the key changes."""
    key_id = models.TextField(primary_key=True)
    public_key = models.TextField()                  # base64 of the raw 32-byte Ed25519 public key
    first_seen_at = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = 'punch_signing_key'


class GatewayAuditEvent(models.Model):
    """What the device gateway would audit (a learned or refused source address). The worker appends each to the audit
    log and removes it (hajiri.devices.jobs): the audit MAC needs the data keyring, which the gateway does not hold, and
    the gateway's database role has no access to audit_log."""
    id = models.BigAutoField(primary_key=True)
    occurred_at = models.DateTimeField(db_default=Now())
    action = models.TextField()
    table_name = models.TextField()
    row_id = models.TextField(blank=True, null=True)
    after = models.JSONField(blank=True, null=True)

    class Meta:
        db_table = 'gateway_audit_event'

