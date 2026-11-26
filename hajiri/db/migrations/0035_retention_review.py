"""
Retention_review holds each company's dry runs of the retention schedule and HR's sign-offs
(hajiri.privacy.retention). Nothing is deleted by this migration, and nothing is deleted by the schedule until HR signs
off a report for a category.
"""
import django.contrib.postgres.fields
import django.db.models.deletion
from django.db import migrations, models
from django.db.models.functions import Now


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0034_bs_calendar_month'),
    ]

    operations = [
        migrations.CreateModel(
            name='RetentionReview',
            fields=[
                ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()),
                                        primary_key=True, serialize=False)),
                ('report', models.JSONField()),
                ('report_sha256', models.TextField()),
                ('generated_at', models.DateTimeField(db_default=Now())),
                ('notified_at', models.DateTimeField(blank=True, null=True)),
                ('signed_off_at', models.DateTimeField(blank=True, null=True)),
                ('enabled_categories', django.contrib.postgres.fields.ArrayField(base_field=models.TextField(),
                                                                                 db_default=[], size=None)),
                ('note', models.TextField(blank=True, null=True)),
                ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING,
                                              related_name='retention_reviews', to='hajiri.company')),
                ('signed_off_by', models.ForeignKey(blank=True, db_column='signed_off_by', null=True,
                                                    on_delete=django.db.models.deletion.DO_NOTHING,
                                                    related_name='retention_reviews_signed_off', to='hajiri.appuser')),
            ],
            options={
                'db_table': 'retention_review',
                'indexes': [models.Index(fields=['company', '-generated_at'], name='retention_review_company')],
            },
        ),
    ]
