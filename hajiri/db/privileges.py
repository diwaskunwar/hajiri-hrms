"""
What the least-privileged runtime role may do to each table of schema public ("Tables added later"). Every table has a
decision here.

- FULL: SELECT, INSERT, UPDATE and DELETE, never TRUNCATE. The owner's default privileges give exactly this to every
  table a later migration creates, so a new table works for the application as soon as `migrate` has run, before
  anyone re-runs the grants.
- NARROWER: less, on purpose. Provisioning applies these (again after every migrate), and the nightly privilege
  check (hajiri.core.audit_chain.privilege_drift) reports any table that has more.

A table added by a later migration needs one line here, in FULL or, with the reason, in NARROWER (and then in
the provisioning). The gateway role gets nothing on a new table: its tables and columns are granted one by one.
"""

#: Table-level privileges of the runtime role where they are narrower than FULL_PRIVILEGES.
NARROWER: dict[str, frozenset[str]] = {
    # Rows only through hj_audit_append / hj_accept_audit_row (SECURITY DEFINER, owned by the owner).
    'audit_log': frozenset({'SELECT'}),
    'audit_chain_checkpoint': frozenset({'SELECT'}),
    # Added by SECURITY DEFINER functions; the worker may only mark them notified (a column grant on notified_at).
    'security_alert': frozenset({'SELECT'}),
    # Only the gateway records its signing key.
    'punch_signing_key': frozenset({'SELECT'}),
    # Only migrate (the owner) records migrations.
    'django_migrations': frozenset({'SELECT'}),
    # Append-only: read and add, never change or remove (a trigger refuses it too, for every role).
    'punch_event': frozenset({'SELECT', 'INSERT'}),
    'salary_assignment_history': frozenset({'SELECT', 'INSERT'}),      # The payroll workstream's 0014
    # BS month lengths and their provenance (hajiri/core/bs_months.py): a correction adds rows, earlier ones stay.
    # Its trigger refuses UPDATE and DELETE too.
    'bs_calendar_month': frozenset({'SELECT', 'INSERT'}),
    # Holiday calendars kept for good: added and updated (a calendar published), never
    # removed.
    'holiday_calendar': frozenset({'SELECT', 'INSERT', 'UPDATE'}),
    # Holiday adjustments for locked payroll: settled, dismissed or closed by a
    # status change, never removed.
    'holiday_adjustment': frozenset({'SELECT', 'INSERT', 'UPDATE'}),
    # Calendar corrections (hajiri/core/bs_corrections.py): decided and applied by a status change, never removed.
    'bs_calendar_correction': frozenset({'SELECT', 'INSERT', 'UPDATE'}),
    # Reset links are marked used or revoked, never removed: the record of who reset whose password stays.
    'password_reset_token': frozenset({'SELECT', 'INSERT', 'UPDATE'}),
    # The audit trail of e-signature requests: read and add only (its trigger refuses UPDATE and DELETE too).
    'signature_event': frozenset({'SELECT', 'INSERT'}),
    # Who acknowledged a job description: append-only.
    'jd_acknowledgement': frozenset({'SELECT', 'INSERT'}),
}

FULL_PRIVILEGES = frozenset({'SELECT', 'INSERT', 'UPDATE', 'DELETE'})

#: Tables the runtime role reads and writes like any other (the default for a table a migration creates).
FULL: frozenset[str] = frozenset({
    'announcement', 'announcement_ack', 'announcement_popup_seen', 'app_user', 'approval_action', 'approval_flow',
    'approver_delegate', 'asset', 'asset_assignment', 'asset_type', 'attendance_change_request', 'attendance_day',
    'attendance_nudge', 'attendance_upload', 'bank_file', 'biometric_template', 'branch', 'bs_calendar',
    'career_event', 'company', 'company_group', 'company_membership', 'company_policy', 'company_setting',
    'consent_record', 'designation', 'device', 'device_command', 'device_command_request', 'device_user_map',
    'disciplinary_case', 'disciplinary_stage', 'django_content_type', 'django_tasks_database_dbtaskresult',
    'document_category', 'document_expiry_alert', 'employee', 'employee_assignment', 'employee_confirmation',
    'employee_document', 'employee_education', 'employee_emergency_contact', 'employee_exit', 'employee_experience',
    'employee_family', 'employee_field_history', 'employee_temp_assignment', 'engage_comment', 'engage_pref',
    'engage_reaction', 'engage_setting', 'engage_value', 'exit_interview', 'exit_interview_question',
    'expense_category', 'expense_claim', 'expense_item', 'expense_limit', 'expense_payout', 'field_visit',
    'gateway_audit_event', 'grievance', 'grievance_committee_member', 'grievance_file', 'grievance_note',
    'group_member', 'helpdesk_category', 'helpdesk_message', 'helpdesk_ticket', 'hiring_application',
    'hiring_candidate', 'hiring_event', 'hiring_interview', 'hiring_job', 'hiring_offer', 'hiring_requisition',
    'hiring_scorecard', 'holiday', 'holiday_applicability', 'issued_letter', 'kiosk', 'kiosk_credential',
    'kiosk_qr_use', 'kiosk_ticket_use',
    'kudos', 'kudos_recipient', 'kye_campaign', 'kye_response', 'late_penalty', 'leave_ledger', 'leave_request',
    'leave_type', 'letter_request', 'letter_sequence', 'letter_template', 'lifecycle_case', 'lifecycle_reminder',
    'lifecycle_task', 'lifecycle_task_comment', 'lifecycle_template', 'lifecycle_template_task', 'loan',
    'loan_installment', 'location', 'location_assignment', 'login_challenge', 'lrn_attempt', 'lrn_course',
    'lrn_enrollment', 'lrn_question', 'lrn_session', 'notification_outbox', 'org_unit', 'ot_request', 'ot_slip',
    'payroll_hold', 'payroll_input', 'payroll_opening_balance', 'payroll_period', 'payroll_run', 'payslip',
    'payslip_line', 'perf_checkin', 'perf_competency', 'perf_cycle', 'perf_feedback', 'perf_goal', 'perf_journal',
    'perf_key_result', 'perf_kpi', 'perf_one_on_one', 'perf_one_on_one_item', 'perf_peer', 'perf_reminder_sent',
    'perf_review', 'perf_review_item', 'policy_ack', 'policy_nudge', 'probation_review', 'profile_change_request',
    'punch_photo', 'punch_quarantine', 'rate_limit_event', 'recompute_queue', 'registered_device',
    'regularisation_request', 'relations_reminder_sent', 'roster', 'rule_version', 'salary_assignment',
    'salary_component', 'salary_structure', 'salary_structure_version', 'saved_report', 'session', 'shift',
    'shift_assignment', 'shift_swap', 'stored_file', 'suggestion', 'survey', 'survey_answer', 'survey_question',
    'survey_response', 'tada_rate', 'task', 'task_assignee', 'task_attachment', 'task_board', 'task_board_member',
    'task_checklist_item', 'task_comment', 'task_reminder_sent', 'tax_declaration', 'tax_declaration_request',
    'time_activity', 'time_client', 'time_entry', 'time_project', 'time_project_member', 'timesheet', 'travel_bill',
    'travel_request', 'travel_settlement', 'user_group', 'user_group_member', 'user_recovery_code', 'work_break',
    'workflow_definition', 'workflow_instance',
}) | frozenset({
    # Industrial baseline: organisation, worker categories and labour suppliers, rotations
    # shop-floor access and allowance rules. The gateway also reads branch_device_user (a column grant).
    'allowance_rule', 'branch_device_user', 'contractor', 'cost_centre', 'crew', 'crew_member', 'employee_badge', 'shift_pattern',
    'shift_pattern_day', 'sign_in_pin', 'worker_category',
}) | frozenset({
    # (data protection).
    'retention_review',                         # dry runs and HR sign-offs of the retention schedule
    'survey_participation',                     # who answered a survey, apart from the answers
    # Optional-holiday elections: the elections code withdraws them and never deletes one, but observing a festival can
    # reveal a religious belief, so the retention schedule (hajiri/privacy/retention.py) deletes those that no longer
    # bear on a kept attendance day, after HR's sign-off and audited. A holiday's own elections still go with it.
    'holiday_election',
}) | frozenset({
    # Contractor payments (hajiri/contractors): agreed rates, bills and wage sheets and their lines. A payment is
    # cancelled or rejected by a status change and kept; only a draft's lines are replaced.
    'contract_rate', 'contractor_payment', 'contractor_payment_line',
}) | frozenset({
    # E-signatures (hajiri/esign): a draft's signers are replaced while it is edited; a request is never deleted, it
    # is voided, completed or declined by a status change.
    'signature_request', 'signature_signer',
    # A person's saved signature: replaced or removed by them.
    'saved_signature',
}) | frozenset({
    # Finance (hajiri/finance): the chart of accounts and posting map are edited; journals are voided by a status
    # change and kept (their lines are replaced only while a voucher is regenerated); bank file layouts are edited;
    # a statutory deposit recorded by mistake is removed.
    'gl_account', 'gl_mapping', 'journal_entry', 'journal_line', 'bank_file_format', 'statutory_deposit',
}) | frozenset({
    # Job architecture (hajiri/jobs): families, grades and drafts are edited and removed; a published job description
    # is retired by a status change; merit proposals are rebuilt while their cycle is a draft.
    'job_family', 'job_grade', 'job_description', 'merit_cycle', 'merit_proposal',
    # Positions (0056): edited, frozen and closed by a status change; a position made by mistake is removed;
    # headcount plans are edited.
    'position', 'headcount_plan',
}) | frozenset({
    # Pre-boarding (hajiri/hiring/preboarding.py): an invite moves through its statuses (revoked, never deleted while
    # the application stands); a candidate's upload is replaced by a new one of the same kind.
    'preboarding_invite', 'preboarding_file',
}) | frozenset({
    # Work tracking (hajiri/tasks/work.py): people stop watching a task; task templates are edited and removed.
    'task_watcher', 'task_template',
}) | frozenset({
    # Insights (hajiri/dashboard/widgets.py, hajiri/reports/schedules.py): a person's dashboard cards are replaced;
    # report schedules are edited, paused and removed.
    'dashboard_layout', 'report_schedule',
}) | frozenset({
    # Per-person settings (0050_personal): a person's attendance rules are edited or cleared; contract records are
    # corrected; push devices come and go; the VAPID key row is made once; a person's preferences (0051) are replaced.
    'employee_attendance_rule', 'employee_contract', 'push_subscription', 'push_key', 'user_preference',
})


def runtime_privileges(table: str) -> frozenset[str] | None:
    """The runtime role's table-level privileges on `table`, or None when nobody has decided yet."""
    if table in NARROWER:
        return NARROWER[table]
    return FULL_PRIVILEGES if table in FULL else None
