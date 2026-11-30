"""E-signature tables (hajiri/esign). Migration 0041_esign creates them in SQL, with their checks and the trigger that
keeps signature_event append-only.

Foreign keys use DO_NOTHING: the database enforces ON DELETE itself.
"""
from django.db import models
from django.db.models.functions import Now

from .base import CompanyQuerySet

_UUID7 = models.Func(function='uuidv7', output_field=models.UUIDField())


class SignatureRequest(models.Model):
    """A PDF sent to one or more employees to sign. The original is never changed; the signed PDF is a new file."""

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        SENT = 'sent', 'Out for signing'
        COMPLETED = 'completed', 'Completed'
        DECLINED = 'declined', 'Declined'
        VOIDED = 'voided', 'Voided'

    id = models.UUIDField(primary_key=True, db_default=_UUID7)
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='signature_requests')
    title = models.TextField()
    message = models.TextField(blank=True, null=True)
    original_file = models.ForeignKey('hajiri.StoredFile', models.DO_NOTHING, related_name='signature_requests_original')
    original_sha256 = models.TextField()
    page_count = models.IntegerField()
    signed_file = models.ForeignKey('hajiri.StoredFile', models.DO_NOTHING, related_name='signature_requests_signed',
                                    blank=True, null=True)
    signed_sha256 = models.TextField(blank=True, null=True)
    status = models.TextField(choices=Status, db_default='draft')
    sequential = models.BooleanField(db_default=False)
    #: Fields HR filled before sending [{page, kind, x, y, w, h, label?, value}]; printed into the PDF when sent.
    prefilled = models.JSONField(db_default=models.Value([], output_field=models.JSONField()))
    #: Copies of one PDF sent to many employees at once share a batch id.
    batch_id = models.UUIDField(blank=True, null=True)
    due_on = models.DateField(blank=True, null=True)
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='signature_requests_created',
                                   db_column='created_by', blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())
    sent_at = models.DateTimeField(blank=True, null=True)
    completed_at = models.DateTimeField(blank=True, null=True)
    voided_at = models.DateTimeField(blank=True, null=True)
    voided_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='signature_requests_voided',
                                  db_column='voided_by', blank=True, null=True)
    void_reason = models.TextField(blank=True, null=True)

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'signature_request'

    def __str__(self):
        return str(self.title)


class SignatureSigner(models.Model):
    """One person who signs a request, with where their signature goes and what they did."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'Waiting'
        SIGNED = 'signed', 'Signed'
        DECLINED = 'declined', 'Declined'

    id = models.UUIDField(primary_key=True, db_default=_UUID7)
    request = models.ForeignKey('SignatureRequest', models.DO_NOTHING, related_name='signers')
    employee = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='signature_signers')
    user = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='signature_signers')
    name = models.TextField()
    email = models.TextField()
    sort_order = models.SmallIntegerField(db_default=0)
    #: 'sign' (signs and fills), 'fill' (fills, no signature) or 'view' (gets a copy, never acts).
    role = models.TextField(db_default='sign')
    status = models.TextField(choices=Status, db_default='pending')
    #: [{page, kind, x, y, w, h, label?, required?, options?}]: fractions of the page, origin top left; page -1 is
    #: the audit-trail page. kind: signature, initials, name, email, date, text, number, checkbox or select.
    placements = models.JSONField(db_default=models.Value([], output_field=models.JSONField()))
    #: What the signer typed, one entry per placement (None for signature boxes).
    field_values = models.JSONField(db_default=models.Value([], output_field=models.JSONField()))
    viewed_at = models.DateTimeField(blank=True, null=True)
    signed_at = models.DateTimeField(blank=True, null=True)
    declined_at = models.DateTimeField(blank=True, null=True)
    decline_reason = models.TextField(blank=True, null=True)
    signature_file = models.ForeignKey('hajiri.StoredFile', models.DO_NOTHING, related_name='signature_signers',
                                       blank=True, null=True)
    #: The signer's initials (drawn or typed), stamped in every initials box they have.
    initials_file = models.ForeignKey('hajiri.StoredFile', models.DO_NOTHING, related_name='signature_signers_initials',
                                      blank=True, null=True)
    ip = models.TextField(blank=True, null=True)
    user_agent = models.TextField(blank=True, null=True)
    consent = models.TextField(blank=True, null=True)
    approval_payload = models.TextField(blank=True, null=True)
    approval_signature = models.TextField(blank=True, null=True)

    company_scope = 'request__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'signature_signer'
        unique_together = (('request', 'employee'),)

    def __str__(self):
        return f'{self.name} ({self.status})'


class SignatureEvent(models.Model):
    """What happened to a request, in order: created, sent, viewed, signed, declined, reminded, voided, completed.
    Append-only (a trigger refuses UPDATE and DELETE)."""
    id = models.UUIDField(primary_key=True, db_default=_UUID7)
    request = models.ForeignKey('SignatureRequest', models.DO_NOTHING, related_name='events')
    signer = models.ForeignKey('SignatureSigner', models.DO_NOTHING, related_name='events', blank=True, null=True)
    actor = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='signature_events',
                              db_column='actor_id', blank=True, null=True)
    kind = models.TextField()
    ip = models.TextField(blank=True, null=True)
    detail = models.JSONField(db_default=models.Value({}, output_field=models.JSONField()))
    at = models.DateTimeField(db_default=Now())

    company_scope = 'request__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'signature_event'

    def __str__(self):
        return f'{self.kind} @ {self.at}'


class SavedSignature(models.Model):
    """A person's own signature, kept to sign with again. Per account, not per company (it follows them to sister
    companies). The PNG is encrypted with the field cipher (AAD saved_signature:<user id>). Signing still needs the
    password every time; this only saves drawing it again."""
    user = models.OneToOneField('hajiri.AppUser', models.DO_NOTHING, primary_key=True, related_name='saved_signature')
    image_enc = models.BinaryField()
    sha256 = models.TextField()
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = 'saved_signature'

    def __str__(self):
        return f'SavedSignature {self.user_id}'
