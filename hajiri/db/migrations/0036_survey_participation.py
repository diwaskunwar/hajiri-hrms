"""
An anonymous survey's answers can no longer be tied to the person who gave them.

Until now each response carried its respondent key, a keyed hash of (survey, user). Anyone holding the data key could
compute every employee's key and so read who gave which answers. From this release, who answered lives apart from what
was answered: survey_participation keeps one sorted list of keys per survey (to stop a second answer and to skip
respondents in reminders), and a response keeps no key.

This migration moves the keys of the responses already stored into survey_participation, sorted, and then, for
anonymous surveys only, empties each response's key and replaces its submission date by the survey's opening date
(the date narrowed who answered when). Named surveys show the respondent by design and keep their rows as they are.
The answers themselves are not touched. One audit entry per survey records the counts (never a key), written through
the audit helper, so through hj_audit_append with its keyed MAC (this runs after 0019_audit_integrity).

Not reversible in substance: going back drops survey_participation and leaves the emptied keys empty (a key that is
gone cannot be recomputed into the row it came from, which is the point).
"""
import django.contrib.postgres.fields
import django.db.models.deletion
from django.db import migrations, models


def _audit(using: str, survey_id: str, after: dict) -> None:
    # The audit helper, not the historical AuditLog model: after the cut-over every row goes through hj_audit_append.
    from hajiri.core.audit import audit
    audit('anonymise_responses', 'survey', actor_id=None, row_id=survey_id, using=using, after=after)


def forward(apps, schema_editor):
    Survey = apps.get_model('hajiri', 'Survey')
    SurveyResponse = apps.get_model('hajiri', 'SurveyResponse')
    SurveyParticipation = apps.get_model('hajiri', 'SurveyParticipation')
    using = schema_editor.connection.alias
    surveys = Survey.objects.using(using).filter(
        pk__in=SurveyResponse.objects.using(using).filter(respondent_key__isnull=False).values('survey_id'))
    for s in surveys.order_by('pk').iterator():
        responses = SurveyResponse.objects.using(using).filter(survey_id=s.pk)
        keys = sorted(set(responses.filter(respondent_key__isnull=False).values_list('respondent_key', flat=True)))
        p, _ = SurveyParticipation.objects.using(using).get_or_create(survey_id=s.pk, defaults={'keys': []})
        merged = sorted(set(p.keys or []) | set(keys))
        moved = merged != list(p.keys or [])
        if moved:
            SurveyParticipation.objects.using(using).filter(pk=s.pk).update(keys=merged)
        emptied = 0
        if s.anonymous:
            emptied = responses.filter(respondent_key__isnull=False).update(respondent_key=None, submitted_on=s.opens_on)
        if moved or emptied:           # run again, it finds nothing to do and records nothing
            _audit(using, str(s.pk), {'source': 'migration 0036', 'participants': len(merged), 'keysEmptied': emptied,
                                      'anonymous': s.anonymous})


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0035_retention_review'),
    ]

    operations = [
        migrations.AlterField(
            model_name='surveyresponse',
            name='respondent_key',
            field=models.TextField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name='SurveyParticipation',
            fields=[
                ('survey', models.OneToOneField(on_delete=django.db.models.deletion.DO_NOTHING, primary_key=True,
                                                related_name='participation', serialize=False, to='hajiri.survey')),
                ('keys', django.contrib.postgres.fields.ArrayField(base_field=models.TextField(), db_default=[],
                                                                   size=None)),
            ],
            options={
                'db_table': 'survey_participation',
            },
        ),
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
