"""Worker hooks: SLA reminders reach the same approvers as the inbox (line manager, heads, groups, delegates), and
only people who may decide the step (never a party to the request; HR alone for a request that is HR's)."""
from hajiri.worker.registry import register_hook

from .service import approvers_for_step, get_instance, step_recipients


def _approvers(company_id, employee_id, step):
    return approvers_for_step(company_id, employee_id, step)


def _reminder_targets(instance_id, user_ids):
    inst = get_instance(instance_id)
    return step_recipients(inst, user_ids) if inst else list(user_ids)


register_hook('workflow.approvers_for_step', _approvers)
register_hook('workflow.reminder_targets', _reminder_targets)
