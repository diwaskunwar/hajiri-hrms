"""
Adds the 'owner' value to the app_user role enum: a cross-company support/owner account that sits above admin and is
not an employee of any company (hajiri.core.auth). The roles column has no database CHECK, so this only records the new
choice in the model state; no rows change and no audit entry is written. Owner accounts are created by
`manage.py seed_owner`, never through the app (owner is not in auth.ROLES, so no form or serializer accepts it).
"""
import django.contrib.postgres.fields
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0037_consent_method'),
    ]

    # The owner value is added to the shared role enum, so both tables that use it (app_user.roles and
    # company_membership.roles) record the new choice. company_membership never actually holds 'owner' — an owner has
    # no membership — but it shares the enum, so Django tracks the choice on it too.
    _roles_field = django.contrib.postgres.fields.ArrayField(
        base_field=models.TextField(
            choices=[
                ('owner', 'Owner'),
                ('admin', 'Admin'),
                ('hr', 'HR'),
                ('manager', 'Manager'),
                ('employee', 'Employee'),
                ('payroll_admin', 'Payroll admin'),
                ('attendance_admin', 'Attendance admin'),
                ('recruiter', 'Recruiter'),
                ('executive', 'Executive'),
            ]
        ),
        db_default=['employee'],
        size=None,
    )

    operations = [
        migrations.AlterField(model_name='appuser', name='roles', field=_roles_field),
        migrations.AlterField(model_name='companymembership', name='roles', field=_roles_field),
    ]
