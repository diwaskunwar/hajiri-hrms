"""Platform tables. Generated from the SQL schema, then edited by hand.

Foreign keys use DO_NOTHING: the database enforces ON DELETE (cascade, set null or restrict) itself.
"""
from django.contrib.postgres.fields import ArrayField, DateRangeField
from django.db import models
from django.db.models.functions import Now

from .base import AppUserQuerySet, CompanyManager, CompanyQuerySet


class AppUser(models.Model):
    class Role(models.TextChoices):
        # A cross-company support/owner account (hajiri.core.auth): above admin, not an employee of any company, and
        # never assignable through the app (it is not in auth.ROLES). Seeded only by `manage.py seed_owner`.
        OWNER = 'owner', 'Owner'
        ADMIN = 'admin', 'Admin'
        HR = 'hr', 'HR'
        MANAGER = 'manager', 'Manager'
        EMPLOYEE = 'employee', 'Employee'
        PAYROLL_ADMIN = 'payroll_admin', 'Payroll admin'
        ATTENDANCE_ADMIN = 'attendance_admin', 'Attendance admin'
        RECRUITER = 'recruiter', 'Recruiter'
        EXECUTIVE = 'executive', 'Executive'

    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        DISABLED = 'disabled', 'Disabled'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('Company', models.DO_NOTHING, related_name='app_users', blank=True, null=True)
    employee = models.OneToOneField('Employee', models.DO_NOTHING, related_name='app_user', blank=True, null=True)
    email = models.TextField(unique=True)
    name = models.TextField()
    password_hash = models.TextField()
    roles = ArrayField(models.TextField(choices=Role), db_default=['employee'])
    status = models.TextField(choices=Status, db_default='active')
    must_change_password = models.BooleanField(db_default=False)
    failed_logins = models.IntegerField(db_default=0)
    locked_until = models.DateTimeField(blank=True, null=True)
    last_login_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    totp_secret_enc = models.BinaryField(blank=True, null=True)
    totp_pending_enc = models.BinaryField(blank=True, null=True)
    totp_enabled_at = models.DateTimeField(blank=True, null=True)
    totp_last_step = models.BigIntegerField(blank=True, null=True)
    # When a temporary password given by HR stops working (hajiri.core.recovery); None: it does not expire.
    password_expires_at = models.DateTimeField(blank=True, null=True)

    company_scope = 'company'
    objects = AppUserQuerySet.as_manager()

    class Meta:
        db_table = 'app_user'

    def __str__(self):
        return str(self.name)


class AuditLog(models.Model):
    id = models.BigAutoField(primary_key=True)
    occurred_at = models.DateTimeField(db_default=Now())
    actor_id = models.UUIDField(blank=True, null=True)
    action = models.TextField()
    table_name = models.TextField()
    row_id = models.TextField(blank=True, null=True)
    before = models.JSONField(blank=True, null=True)
    after = models.JSONField(blank=True, null=True)
    prev_hash = models.TextField()
    row_hash = models.TextField()
    # Keyed MAC chained to the previous row (hajiri.core.audit_chain): 'k<key version>:<hex>'. Rows written
    # before the upgrade, or by anything other than hj_audit_append, have none.
    row_mac = models.TextField(blank=True, null=True)

    class Meta:
        db_table = 'audit_log'

    def __str__(self):
        return f'AuditLog {self.id}'


class AuditChainCheckpoint(models.Model):
    """What the audit-chain verifier accepts: the cut-over row, the historical forks and altered rows found
    then, and rows an operator accepted later (`manage.py verify_audit_chain --accept`). Append-only for the runtime
    role."""

    class Kind(models.TextChoices):
        CUTOVER = 'cutover'
        FORK = 'fork'
        ACCEPTED = 'accepted'
        #: Pay runs approved, and not yet locked, before approvals were signed: what they were then.
        LEGACY_APPROVALS = 'legacy_approvals'

    id = models.BigAutoField(primary_key=True)
    kind = models.TextField(choices=Kind)
    audit_id = models.BigIntegerField()
    row_hash = models.TextField(blank=True, null=True)
    detail = models.JSONField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = 'audit_chain_checkpoint'
        indexes = [models.Index(fields=['audit_id'], name='audit_chain_checkpoint_audit')]


class SecurityAlert(models.Model):
    """A schema change to the audit or punch tables (the DDL event triggers), an audit-chain finding or a privilege
    drift.
   Written only by SECURITY DEFINER functions; the worker tells the administrators and sets notified_at."""
    id = models.BigAutoField(primary_key=True)
    occurred_at = models.DateTimeField(db_default=Now())
    kind = models.TextField()
    command_tag = models.TextField(blank=True, null=True)
    object_identity = models.TextField(blank=True, null=True)
    actor = models.TextField(blank=True, null=True)
    detail = models.JSONField(blank=True, null=True)
    notified_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        db_table = 'security_alert'


class Company(models.Model):
    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    code = models.TextField(unique=True)
    name_en = models.TextField()
    name_ne = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    # The group of companies this one belongs to (several companies run from one Hajiri install); None: standalone.
    group = models.ForeignKey('CompanyGroup', models.DO_NOTHING, related_name='companies', blank=True, null=True)

    objects = CompanyManager()

    class Meta:
        db_table = 'company'

    def __str__(self):
        return str(self.name_en)


class CompanyGroup(models.Model):
    """A group that owns several companies; its admins and HR can work in each company from one sign-in."""
    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    code = models.TextField(unique=True)
    name_en = models.TextField()
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = 'company_group'

    def __str__(self):
        return str(self.name_en)


class CompanyMembership(models.Model):
    """Access to a company other than the account's home company (app_user.company_id), with the roles and the
    employee record the person has there. The active company of a session decides which one applies."""
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        DISABLED = 'disabled', 'Disabled'

    pk = models.CompositePrimaryKey('user_id', 'company_id')
    user = models.ForeignKey('AppUser', models.DO_NOTHING, related_name='memberships')
    company = models.ForeignKey(Company, models.DO_NOTHING, related_name='memberships')
    employee = models.OneToOneField('Employee', models.DO_NOTHING, related_name='membership', blank=True, null=True)
    roles = ArrayField(models.TextField(choices=AppUser.Role), db_default=['employee'])
    status = models.TextField(choices=Status, db_default='active')
    created_at = models.DateTimeField(db_default=Now())
    created_by = models.ForeignKey('AppUser', models.DO_NOTHING, db_column='created_by',
                                   related_name='memberships_granted', blank=True, null=True)
    # A fresh sign-in starts in this company (at most one per person; none: the home company).
    is_default = models.BooleanField(db_default=False)

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'company_membership'

    def __str__(self):
        return f'{self.user_id} in {self.company_id}'


class GroupMember(models.Model):
    """Roles over a whole group of companies. Each group role stands for a company role in EVERY company of the group
    (GROUP_ROLE_GRANTS): group_admin is admin everywhere and manages group roles, group_hr is HR everywhere,
    group_executive has the read-only executive view everywhere."""
    class Role(models.TextChoices):
        GROUP_ADMIN = 'group_admin', 'Group admin'
        GROUP_HR = 'group_hr', 'Group HR'
        GROUP_EXECUTIVE = 'group_executive', 'Group executive'

    # The company role each group role gives in every company of the group.
    GROUP_ROLE_GRANTS = {'group_admin': 'admin', 'group_hr': 'hr', 'group_executive': 'executive'}

    pk = models.CompositePrimaryKey('user_id', 'group_id')
    user = models.ForeignKey('AppUser', models.DO_NOTHING, related_name='group_memberships')
    group = models.ForeignKey(CompanyGroup, models.DO_NOTHING, related_name='group_members')
    roles = ArrayField(models.TextField(choices=Role))
    created_at = models.DateTimeField(db_default=Now())
    created_by = models.ForeignKey('AppUser', models.DO_NOTHING, db_column='created_by',
                                   related_name='group_members_granted', blank=True, null=True)

    class Meta:
        db_table = 'group_member'

    def __str__(self):
        return f'{self.user_id} in group {self.group_id}'


class CompanyPolicy(models.Model):
    class Audience(models.TextChoices):
        ALL = 'all', 'All'
        BRANCH = 'branch', 'Branch'
        DEPARTMENT = 'department', 'Department'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey(Company, models.DO_NOTHING, related_name='company_policies')
    title = models.TextField()
    description = models.TextField(blank=True, null=True)
    file = models.ForeignKey('StoredFile', models.DO_NOTHING, related_name='company_policies')
    audience = models.TextField(choices=Audience, db_default='all')
    audience_ids = ArrayField(models.UUIDField(), db_default=[])
    requires_ack = models.BooleanField(db_default=True)
    published_at = models.DateTimeField(db_default=Now())
    archived_at = models.DateTimeField(blank=True, null=True)
    created_by = models.ForeignKey(AppUser, models.DO_NOTHING, related_name='company_policies_as_created_by', db_column='created_by', blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'company_policy'

    def __str__(self):
        return str(self.title)


class CompanySetting(models.Model):
    pk = models.CompositePrimaryKey('company_id', 'key')
    company = models.ForeignKey(Company, models.DO_NOTHING, related_name='company_settings')
    key = models.TextField()
    value = models.JSONField()
    updated_at = models.DateTimeField(db_default=Now())
    updated_by = models.ForeignKey(AppUser, models.DO_NOTHING, related_name='company_settings_as_updated_by', db_column='updated_by', blank=True, null=True)

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'company_setting'

    def __str__(self):
        return str(self.key)


class ConsentRecord(models.Model):
    class Method(models.TextChoices):
        #: The employee confirmed in Hajiri, with the current notice shown (My data and privacy).
        SELF = 'self', 'Confirmed by the employee'
        #: HR recorded a paper form the employee signed; the scan is form_file.
        PAPER = 'paper', 'Signed paper form'
        #: Recorded by HR before forms were required, with the notice version the page sent and no form.
        LEGACY = 'legacy', 'Recorded by HR before forms were required'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    employee = models.ForeignKey('Employee', models.DO_NOTHING, related_name='consent_records')
    purpose = models.TextField()
    modality = models.TextField()
    notice_version = models.TextField()
    signature = models.TextField(blank=True, null=True)
    granted_at = models.DateTimeField(db_default=Now())
    revoked_at = models.DateTimeField(blank=True, null=True)
    recorded_by = models.ForeignKey(AppUser, models.DO_NOTHING, related_name='consent_records_as_recorded_by', db_column='recorded_by', blank=True, null=True)
    method = models.TextField(choices=Method, db_default='legacy')
    form_file = models.ForeignKey('StoredFile', models.DO_NOTHING, related_name='consent_records', blank=True, null=True)

    company_scope = 'employee__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'consent_record'

    def __str__(self):
        return f'ConsentRecord {self.id}'


class RetentionReview(models.Model):
    """One dry run of the retention schedule for a company (hajiri.privacy.retention): what each category would delete.
    The latest unsigned row is the current report; once HR signs it off, the row records who enabled which categories
    and when, and stays as the record of that decision."""
    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey(Company, models.DO_NOTHING, related_name='retention_reviews')
    report = models.JSONField()
    report_sha256 = models.TextField()
    generated_at = models.DateTimeField(db_default=Now())
    notified_at = models.DateTimeField(blank=True, null=True)
    signed_off_by = models.ForeignKey(AppUser, models.DO_NOTHING, related_name='retention_reviews_signed_off',
                                      db_column='signed_off_by', blank=True, null=True)
    signed_off_at = models.DateTimeField(blank=True, null=True)
    enabled_categories = ArrayField(models.TextField(), db_default=[])
    note = models.TextField(blank=True, null=True)

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'retention_review'
        indexes = [models.Index(fields=['company', '-generated_at'], name='retention_review_company')]

    def __str__(self):
        return f'RetentionReview {self.id}'


class LoginChallenge(models.Model):
    token_hash = models.TextField(primary_key=True)
    user = models.ForeignKey(AppUser, models.DO_NOTHING, related_name='login_challenges')
    expires_at = models.DateTimeField()
    attempts = models.IntegerField(db_default=0)
    used_at = models.DateTimeField(blank=True, null=True)
    ip = models.TextField(blank=True, null=True)
    user_agent = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())

    # Sign-in data of an account, which can work in several companies: not company data, so no for_company()
    # (the old scope, the account's home company, would have been a trap).
    objects = models.Manager()

    class Meta:
        db_table = 'login_challenge'

    def __str__(self):
        return f'LoginChallenge {self.token_hash}'


class NotificationOutbox(models.Model):
    class Channel(models.TextChoices):
        IN_APP = 'in_app', 'In app'
        EMAIL = 'email', 'Email'
        SMS = 'sms', 'SMS'
        PUSH = 'push', 'Push'
        WEBHOOK = 'webhook', 'Webhook'

    class Status(models.TextChoices):
        QUEUED = 'queued', 'Queued'
        SENT = 'sent', 'Sent'
        FAILED = 'failed', 'Failed'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey(Company, models.DO_NOTHING, related_name='notification_outboxes', blank=True, null=True)
    user = models.ForeignKey(AppUser, models.DO_NOTHING, related_name='notification_outboxes', blank=True, null=True)
    employee = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='notification_outboxes', blank=True, null=True)
    channel = models.TextField(choices=Channel)
    template = models.TextField()
    title = models.TextField()
    body = models.TextField()
    payload = models.JSONField(db_default={})
    status = models.TextField(choices=Status, db_default='queued')
    attempts = models.IntegerField(db_default=0)
    last_error = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    sent_at = models.DateTimeField(blank=True, null=True)
    read_at = models.DateTimeField(blank=True, null=True)
    next_attempt_at = models.DateTimeField(db_default=Now())
    to_email = models.TextField(blank=True, null=True)

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'notification_outbox'

    def __str__(self):
        return str(self.title)


class PasswordResetToken(models.Model):
    """
    A password reset link (hajiri.core.recovery): asked for by the account holder and e-mailed ('self', 30 minutes),
    or issued by HR or an administrator and handed over ('admin', 24 hours). Only a keyed hash of the token is kept,
    with a keyed hash of the password hash it was issued against: a link works once, until it expires, and dies as
    soon as the password changes in any way. Rows are marked used or revoked, never deleted (the runtime role has no
    DELETE on the table), so they stay as a record next to the audit log.
    """
    class Purpose(models.TextChoices):
        SELF = 'self', 'Asked for by the account holder (e-mailed link)'
        ADMIN = 'admin', 'Issued by HR or an administrator'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    user = models.ForeignKey(AppUser, models.DO_NOTHING, related_name='password_reset_tokens')
    token_hash = models.TextField(unique=True)
    password_fingerprint = models.TextField()
    purpose = models.TextField(choices=Purpose)
    created_by = models.ForeignKey(AppUser, models.DO_NOTHING, related_name='password_reset_tokens_issued',
                                   db_column='created_by', blank=True, null=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(blank=True, null=True)
    revoked_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())

    # Sign-in data of an account, which can work in several companies: not company data, so no for_company().
    objects = models.Manager()

    class Meta:
        db_table = 'password_reset_token'
        indexes = [models.Index(fields=['user'], name='password_reset_token_open_idx',
                                condition=models.Q(used_at__isnull=True, revoked_at__isnull=True))]

    def __str__(self):
        return f'PasswordResetToken {self.id}'


class RateLimitEvent(models.Model):
    """
    One counted attempt in the shared limiter (hajiri.core.ratelimit): a failed sign-in, a careers application, a
    wrong kiosk PIN. Every web process reads the same rows, so a limit holds however many processes serve the site
    and survives a restart. `bucket` is a keyed hash of what is counted (the client network, the account and network,
    the kiosk and employee), so no address, e-mail or code is stored in clear; `subject` (also a keyed hash, or the
    employee id for kiosk PINs) lets one person's rows be cleared. Rows older than two days are deleted nightly.
    """
    class Scope(models.TextChoices):
        LOGIN_ADDRESS = 'login_address', 'Failed sign-ins from one network'
        LOGIN_ACCOUNT = 'login_account', 'Failed sign-ins for one account from one network'
        CAREERS_APPLY = 'careers_apply', 'Careers applications from one network'
        KIOSK_PIN = 'kiosk_pin', 'Wrong kiosk PINs for one employee at one kiosk'
        PASSWORD_RESET = 'password_reset', 'Password reset requests and failed reset links'
        REAUTH = 'reauth', 'Wrong current password or code while signed in'
        PREBOARDING = 'preboarding', 'Pre-boarding link requests from one network'

    id = models.BigAutoField(primary_key=True)
    scope = models.TextField(choices=Scope)
    bucket = models.TextField()
    subject = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = 'rate_limit_event'
        indexes = [
            models.Index(fields=['scope', 'bucket', 'created_at'], name='rate_limit_event_bucket_idx'),
            models.Index(fields=['subject'], name='rate_limit_event_subject_idx', condition=models.Q(subject__isnull=False)),
            models.Index(fields=['created_at'], name='rate_limit_event_created_idx'),
        ]

    def __str__(self):
        return f'RateLimitEvent {self.id}'


class SavedReport(models.Model):
    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey(Company, models.DO_NOTHING, related_name='saved_reports')
    name = models.TextField()
    description = models.TextField(blank=True, null=True)
    shared = models.BooleanField(db_default=False)
    definition = models.JSONField()
    created_by = models.ForeignKey(AppUser, models.DO_NOTHING, related_name='saved_reports_as_created_by', db_column='created_by', blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'saved_report'

    def __str__(self):
        return str(self.name)


class Session(models.Model):
    token_hash = models.TextField(primary_key=True)
    user = models.ForeignKey(AppUser, models.DO_NOTHING, related_name='sessions')
    created_at = models.DateTimeField(db_default=Now())
    last_seen_at = models.DateTimeField(db_default=Now())
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(blank=True, null=True)
    ip = models.TextField(blank=True, null=True)
    user_agent = models.TextField(blank=True, null=True)
    id = models.UUIDField(unique=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    two_factor = models.BooleanField(db_default=False)
    # The company this session works in (switchable among the user's companies); None: the home company.
    active_company = models.ForeignKey(Company, models.DO_NOTHING, related_name='active_sessions', blank=True, null=True)

    class Meta:
        db_table = 'session'

    def __str__(self):
        return f'Session {self.token_hash}'


class StoredFile(models.Model):
    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey(Company, models.DO_NOTHING, related_name='stored_files')
    purpose = models.TextField()
    filename = models.TextField()
    mime = models.TextField()
    bytes = models.IntegerField()
    sha256 = models.TextField()
    data_enc = models.BinaryField(blank=True, null=True)
    uploaded_by = models.ForeignKey(AppUser, models.DO_NOTHING, related_name='stored_files_as_uploaded_by', db_column='uploaded_by', blank=True, null=True)
    attached_to = models.TextField(blank=True, null=True)
    attached_at = models.DateTimeField(blank=True, null=True)
    deleted_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'stored_file'

    def __str__(self):
        return str(self.filename)


class UserRecoveryCode(models.Model):
    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    user = models.ForeignKey(AppUser, models.DO_NOTHING, related_name='user_recovery_codes')
    code_hash = models.TextField()
    used_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())

    # Sign-in data of an account, which can work in several companies: not company data, so no for_company()
    # (the old scope, the account's home company, would have been a trap).
    objects = models.Manager()

    class Meta:
        db_table = 'user_recovery_code'

    def __str__(self):
        return f'UserRecoveryCode {self.id}'
