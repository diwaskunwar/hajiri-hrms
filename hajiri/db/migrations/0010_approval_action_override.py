"""
An approval decided by someone who is not the step's own approver (HR over a line manager, an administrator
anywhere) is recorded as an override, with its reason. Existing decisions stay `false` (they were not marked).
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0009_rule_version_platform_approval'),
    ]

    operations = [
        migrations.AddField(
            model_name='approvalaction',
            name='override',
            field=models.BooleanField(db_default=False),
        ),
    ]
