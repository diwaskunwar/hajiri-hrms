"""
Kiosk identification tickets are used once. kiosk_ticket_use holds the nonce of every used ticket until
an hour after it expired (the worker purges it), so a ticket presented again, to any web process, makes no second punch.
"""
import django.db.models.deletion
from django.db import migrations, models
from django.db.models.functions import Now


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0020_punch_signatures'),
    ]

    operations = [
        migrations.CreateModel(
            name='KioskTicketUse',
            fields=[
                ('nonce', models.TextField(primary_key=True, serialize=False)),
                ('used_at', models.DateTimeField(db_default=Now())),
                ('expires_at', models.DateTimeField()),
                ('kiosk', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='ticket_uses',
                                            to='hajiri.kiosk')),
                ('employee', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING,
                                               related_name='kiosk_ticket_uses', to='hajiri.employee')),
            ],
            options={
                'db_table': 'kiosk_ticket_use',
                'indexes': [models.Index(fields=['expires_at'], name='kiosk_ticket_use_expiry')],
            },
        ),
    ]
