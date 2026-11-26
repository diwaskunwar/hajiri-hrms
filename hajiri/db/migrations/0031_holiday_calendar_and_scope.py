"""
The holiday calendar as a reviewed artefact, holiday provenance and scope as data (-2;
sections 2.2 H3, H5, H7 and 3.2).

Schema:
- holiday_calendar: one per company and BS year, draft or published (who, when). Holidays of a draft calendar apply to
  nobody until it is published.
- holiday: calendar, kind, source (+ source_ref, source_url, source_date), date_rule (fixed, or tentative: an expected
  date that waits for a notice and so is never confirmed), status (provisional, confirmed, cancelled: cancelling keeps
  the row), counts_toward_sec41, observances (codes such as may_day), catalog_key (the official list entry it came
  from), note, and who cancelled, created and last changed it, and when.
- holiday_applicability: who a holiday applies to beyond branch and gender_scope (dimension, value), for example
  district=Kathmandu or disability=true. It goes with its holiday.
- branch: province, district, municipality.

Data, so that nothing anyone is paid or recorded changes:
- Every (company, BS year) that already has holidays gets a calendar that is published by the system (published_by
  empty, the note says it was this migration), so its holidays keep applying exactly as before. Each such calendar
  gets one audit entry (actor: none, i.e. the system) listing its holidays and what they became, written through the
  audit helper as every row after the audit-chain cut-over must be (hj_audit_append, keyed MAC), never through the
  historical AuditLog model.
- Existing holidays are confirmed, fixed-date, source 'existing' (entered before sources were recorded). Their kind is
  'company' unless the date and name match the BS 2083 official list as shipped with this change (frozen below), in
  which case they get that entry's kind, key and observance codes (the Sec 41 check looks for Labour Day and Women's
  Day). created_at of these rows is the time of this migration.
- No holiday is moved, removed or rescoped; no applicability row is created.

Reversible: going back drops the new columns and tables. Cancelled holidays would then count again, so going back
first refuses if any holiday is cancelled or any calendar is still a draft with holidays in it.
"""
import django.contrib.postgres.fields
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

TABLES = """
CREATE TABLE public.holiday_calendar (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    bs_year smallint NOT NULL,
    status text DEFAULT 'draft'::text NOT NULL,
    published_at timestamp with time zone,
    published_by uuid,
    note text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by uuid,
    CONSTRAINT holiday_calendar_pkey PRIMARY KEY (id),
    CONSTRAINT holiday_calendar_company_id_bs_year_key UNIQUE (company_id, bs_year),
    CONSTRAINT holiday_calendar_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'published'::text]))),
    CONSTRAINT holiday_calendar_published CHECK (((status = 'draft'::text) OR (published_at IS NOT NULL))),
    CONSTRAINT holiday_calendar_bs_year_check CHECK (((bs_year >= 2000) AND (bs_year <= 2200))),
    CONSTRAINT holiday_calendar_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT holiday_calendar_published_by_fkey FOREIGN KEY (published_by) REFERENCES public.app_user(id),
    CONSTRAINT holiday_calendar_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id)
);

ALTER TABLE public.holiday
    ADD COLUMN calendar_id uuid,
    ADD COLUMN kind text DEFAULT 'company'::text NOT NULL,
    ADD COLUMN source text DEFAULT 'company'::text NOT NULL,
    ADD COLUMN source_ref text,
    ADD COLUMN source_url text,
    ADD COLUMN source_date date,
    ADD COLUMN date_rule text DEFAULT 'fixed'::text NOT NULL,
    ADD COLUMN status text DEFAULT 'confirmed'::text NOT NULL,
    ADD COLUMN counts_toward_sec41 boolean DEFAULT true NOT NULL,
    ADD COLUMN observances text[] DEFAULT '{}'::text[] NOT NULL,
    ADD COLUMN catalog_key text,
    ADD COLUMN note text,
    ADD COLUMN cancel_reason text,
    ADD COLUMN cancelled_at timestamp with time zone,
    ADD COLUMN cancelled_by uuid,
    ADD COLUMN created_at timestamp with time zone DEFAULT now() NOT NULL,
    ADD COLUMN created_by uuid,
    ADD COLUMN updated_at timestamp with time zone,
    ADD COLUMN updated_by uuid,
    ADD CONSTRAINT holiday_calendar_id_fkey FOREIGN KEY (calendar_id) REFERENCES public.holiday_calendar(id),
    ADD CONSTRAINT holiday_cancelled_by_fkey FOREIGN KEY (cancelled_by) REFERENCES public.app_user(id),
    ADD CONSTRAINT holiday_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id),
    ADD CONSTRAINT holiday_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.app_user(id),
    ADD CONSTRAINT holiday_kind_check CHECK ((kind = ANY (ARRAY['national_festival'::text, 'national_day'::text, 'community'::text, 'women'::text, 'education'::text, 'regional'::text, 'disability'::text, 'religion'::text, 'extra_notice'::text, 'province'::text, 'company'::text]))),
    ADD CONSTRAINT holiday_source_check CHECK ((source = ANY (ARRAY['rajpatra'::text, 'moha_notice'::text, 'cabinet'::text, 'province'::text, 'local_level'::text, 'company'::text, 'group_policy'::text, 'existing'::text]))),
    ADD CONSTRAINT holiday_date_rule_check CHECK ((date_rule = ANY (ARRAY['fixed'::text, 'tentative'::text]))),
    ADD CONSTRAINT holiday_status_check CHECK ((status = ANY (ARRAY['provisional'::text, 'confirmed'::text, 'cancelled'::text]))),
    ADD CONSTRAINT holiday_tentative_unconfirmed CHECK (((date_rule = 'fixed'::text) OR (status <> 'confirmed'::text))),
    ADD CONSTRAINT holiday_cancelled CHECK (((status = 'cancelled'::text) = (cancelled_at IS NOT NULL))),
    ADD CONSTRAINT holiday_observances_check CHECK ((array_position(observances, NULL::text) IS NULL));
CREATE INDEX holiday_calendar_idx ON public.holiday USING btree (calendar_id);

CREATE TABLE public.holiday_applicability (
    id uuid DEFAULT uuidv7() NOT NULL,
    holiday_id uuid NOT NULL,
    dimension text NOT NULL,
    value text NOT NULL,
    CONSTRAINT holiday_applicability_pkey PRIMARY KEY (id),
    CONSTRAINT holiday_applicability_holiday_id_dimension_value_key UNIQUE (holiday_id, dimension, value),
    CONSTRAINT holiday_applicability_dimension_check CHECK ((dimension ~ '^[a-z][a-z_]{0,39}$'::text)),
    CONSTRAINT holiday_applicability_value_check CHECK (((length(btrim(value)) >= 1) AND (length(value) <= 120))),
    CONSTRAINT holiday_applicability_holiday_id_fkey FOREIGN KEY (holiday_id) REFERENCES public.holiday(id) ON DELETE CASCADE
);

ALTER TABLE public.branch
    ADD COLUMN province text,
    ADD COLUMN district text,
    ADD COLUMN municipality text;
"""

TABLES_REVERSE = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.holiday WHERE status = 'cancelled')
       OR EXISTS (SELECT 1 FROM public.holiday h JOIN public.holiday_calendar c ON c.id = h.calendar_id
                   WHERE c.status = 'draft') THEN
        RAISE EXCEPTION 'cannot unapply holiday_calendar_and_scope: cancelled holidays or draft calendars would start to apply';
    END IF;
END $$;
DROP TABLE public.holiday_applicability;
ALTER TABLE public.holiday
    DROP COLUMN calendar_id, DROP COLUMN kind, DROP COLUMN source, DROP COLUMN source_ref, DROP COLUMN source_url,
    DROP COLUMN source_date, DROP COLUMN date_rule, DROP COLUMN status, DROP COLUMN counts_toward_sec41,
    DROP COLUMN observances, DROP COLUMN catalog_key, DROP COLUMN note, DROP COLUMN cancel_reason,
    DROP COLUMN cancelled_at, DROP COLUMN cancelled_by, DROP COLUMN created_at, DROP COLUMN created_by,
    DROP COLUMN updated_at, DROP COLUMN updated_by;
DROP TABLE public.holiday_calendar;
ALTER TABLE public.branch DROP COLUMN province, DROP COLUMN district, DROP COLUMN municipality;
"""

# The BS 2083 official list as shipped with this migration (hajiri/shifts/holiday_catalog.py at the time), frozen
# here so that later changes to the list never change what this migration did: (date, name, key, kind, observances).
FROZEN_2083 = """
    ('2026-04-14'::date, 'Nepali New Year', 'new_year', 'national_festival', '{}'::text[]),
    ('2026-05-01'::date, 'Buddha Jayanti and Labour Day', 'buddha_jayanti_may_day', 'national_day', '{buddha_jayanti,may_day}'::text[]),
    ('2026-05-28'::date, 'Bakar Eid', 'bakar_eid', 'national_festival', '{}'::text[]),
    ('2026-05-29'::date, 'Republic Day', 'republic_day', 'national_day', '{}'::text[]),
    ('2026-08-26'::date, 'Prophet Muhammad''s Birthday', 'mohammad_jayanti', 'religion', '{mohammad_jayanti}'::text[]),
    ('2026-08-28'::date, 'Janai Purnima', 'janai_purnima', 'national_festival', '{}'::text[]),
    ('2026-08-29'::date, 'Gai Jatra (Newar community)', 'gai_jatra_community', 'community', '{gai_jatra}'::text[]),
    ('2026-08-29'::date, 'Gai Jatra (Kathmandu valley)', 'gai_jatra_valley', 'regional', '{}'::text[]),
    ('2026-09-04'::date, 'Krishna Janmashtami', 'janmashtami', 'national_festival', '{}'::text[]),
    ('2026-09-04'::date, 'Gaura Parva', 'gaura_parva', 'community', '{gaura_parva}'::text[]),
    ('2026-09-08'::date, 'Gen Z Martyrs'' Day', 'gen_z_martyrs_day', 'national_day', '{}'::text[]),
    ('2026-09-14'::date, 'Haritalika Teej', 'teej', 'women', '{teej}'::text[]),
    ('2026-09-19'::date, 'Constitution Day', 'constitution_day', 'national_day', '{}'::text[]),
    ('2026-09-25'::date, 'Indra Jatra', 'indra_jatra', 'regional', '{}'::text[]),
    ('2026-10-04'::date, 'Jitiya', 'jitiya', 'women', '{jitiya}'::text[]),
    ('2026-10-11'::date, 'Ghatasthapana', 'ghatasthapana', 'national_festival', '{}'::text[]),
    ('2026-10-17'::date, 'Dashain (Phulpati)', 'dashain_1', 'national_festival', '{}'::text[]),
    ('2026-10-18'::date, 'Dashain (Maha Ashtami)', 'dashain_2', 'national_festival', '{}'::text[]),
    ('2026-10-19'::date, 'Dashain holiday', 'dashain_3', 'national_festival', '{}'::text[]),
    ('2026-10-20'::date, 'Dashain (Maha Navami)', 'dashain_4', 'national_festival', '{}'::text[]),
    ('2026-10-21'::date, 'Dashain (Vijaya Dashami)', 'dashain_5', 'national_festival', '{}'::text[]),
    ('2026-10-22'::date, 'Dashain (Ekadashi)', 'dashain_6', 'national_festival', '{}'::text[]),
    ('2026-10-23'::date, 'Dashain holiday', 'dashain_7', 'national_festival', '{}'::text[]),
    ('2026-11-08'::date, 'Tihar (Laxmi Puja)', 'tihar_1', 'national_festival', '{}'::text[]),
    ('2026-11-09'::date, 'Tihar (Gai Puja)', 'tihar_2', 'national_festival', '{}'::text[]),
    ('2026-11-10'::date, 'Tihar (Govardhan Puja and Mha Puja)', 'tihar_3', 'national_festival', '{}'::text[]),
    ('2026-11-11'::date, 'Tihar (Bhai Tika)', 'tihar_4', 'national_festival', '{}'::text[]),
    ('2026-11-12'::date, 'Tihar holiday', 'tihar_5', 'national_festival', '{}'::text[]),
    ('2026-11-11'::date, 'Falgunanda Jayanti', 'falgunanda_jayanti', 'religion', '{falgunanda_jayanti}'::text[]),
    ('2026-11-15'::date, 'Chhath', 'chhath', 'national_festival', '{}'::text[]),
    ('2026-11-16'::date, 'Day after Chhath', 'day_after_chhath', 'extra_notice', '{}'::text[]),
    ('2026-12-03'::date, 'International Day of Persons with Disabilities', 'disability_day', 'disability', '{}'::text[]),
    ('2026-12-24'::date, 'Udhauli Parva', 'udhauli', 'national_festival', '{}'::text[]),
    ('2026-12-25'::date, 'Christmas', 'christmas', 'national_festival', '{}'::text[]),
    ('2026-12-30'::date, 'Tamu Lhosar', 'tamu_lhosar', 'national_festival', '{}'::text[]),
    ('2026-12-30'::date, 'Dura Mhaipru Nakuma', 'dura_mhaipru_nakuma', 'community', '{dura_mhaipru_nakuma}'::text[]),
    ('2027-01-11'::date, 'Prithvi Jayanti', 'prithvi_jayanti', 'national_day', '{}'::text[]),
    ('2027-01-15'::date, 'Maghe Sankranti', 'maghe_sankranti', 'national_festival', '{}'::text[]),
    ('2027-01-30'::date, 'Martyrs'' Day', 'martyrs_day', 'national_day', '{}'::text[]),
    ('2027-02-07'::date, 'Sonam Lhosar', 'sonam_lhosar', 'national_festival', '{}'::text[]),
    ('2027-02-11'::date, 'Basanta Panchami', 'basanta_panchami', 'education', '{basanta_panchami}'::text[]),
    ('2027-02-19'::date, 'Democracy Day', 'democracy_day', 'national_day', '{}'::text[]),
    ('2027-03-06'::date, 'Maha Shivaratri', 'maha_shivaratri', 'national_festival', '{}'::text[]),
    ('2027-03-08'::date, 'International Women''s Day', 'womens_day', 'women', '{womens_day}'::text[]),
    ('2027-03-09'::date, 'Gyalpo Lhosar', 'gyalpo_lhosar', 'national_festival', '{}'::text[]),
    ('2027-03-21'::date, 'Holi (hill districts)', 'holi_hill', 'regional', '{holi_hill}'::text[]),
    ('2027-03-22'::date, 'Holi (Terai districts)', 'holi_terai', 'regional', '{holi_terai}'::text[]),
    ('2027-04-06'::date, 'Ghode Jatra', 'ghode_jatra', 'regional', '{}'::text[])
"""

DATA = [
    # One published calendar per company and BS year that already has holidays (the BS year from bs_calendar).
    """
    INSERT INTO public.holiday_calendar (company_id, bs_year, status, published_at, note)
    SELECT DISTINCT h.company_id, c.bs_year, 'published', now(),
           'Holidays entered before calendars existed (migration holiday_calendar_and_scope); published as they were.'
      FROM public.holiday h JOIN public.bs_calendar c ON c.ad_date = h.local_date
    ON CONFLICT (company_id, bs_year) DO NOTHING
    """,
    """
    UPDATE public.holiday h SET calendar_id = hc.id
      FROM public.bs_calendar c, public.holiday_calendar hc
     WHERE c.ad_date = h.local_date AND hc.company_id = h.company_id AND hc.bs_year = c.bs_year AND h.calendar_id IS NULL
    """,
    "UPDATE public.holiday SET source = 'existing' WHERE source = 'company'",
    f"""
    UPDATE public.holiday h SET kind = v.kind, catalog_key = v.key, observances = v.obs
      FROM (VALUES {FROZEN_2083}) AS v(ad, name, key, kind, obs)
     WHERE h.local_date = v.ad AND h.name_en = v.name AND h.catalog_key IS NULL
    """,
]


MIGRATED_NOTE = 'Holidays entered before calendars existed (migration holiday_calendar_and_scope)'


def audit_calendars(apps, schema_editor):
    """One audit entry per calendar the data step published, with its holidays' new provenance."""
    from hajiri.core.audit import audit
    using = schema_editor.connection.alias
    HolidayCalendar = apps.get_model('hajiri', 'HolidayCalendar')
    Holiday = apps.get_model('hajiri', 'Holiday')
    cals = (HolidayCalendar.objects.using(using).filter(published_by__isnull=True, note__startswith=MIGRATED_NOTE)
            .order_by('company_id', 'bs_year'))
    for cal in cals:
        hols = (Holiday.objects.using(using).filter(calendar_id=cal.pk).order_by('local_date', 'id')
                .values('id', 'local_date', 'name_en', 'kind', 'catalog_key'))
        audit('publish', 'holiday_calendar', actor_id=None, row_id=str(cal.pk), using=using,
              after={'source': 'migration holiday_calendar_and_scope', 'companyId': str(cal.company_id),
                     'bsYear': cal.bs_year, 'status': 'published',
                     'why': 'Holidays entered before calendars existed keep applying as they were',
                     'holidays': [{'id': str(h['id']), 'localDate': h['local_date'].isoformat(), 'nameEn': h['name_en'],
                                   'kind': h['kind'], 'catalogKey': h['catalog_key'], 'source': 'existing',
                                   'status': 'confirmed'} for h in hols]})


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0030_holiday_election'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(TABLES, TABLES_REVERSE)],
            state_operations=[
                migrations.AddField(
                    model_name='branch',
                    name='district',
                    field=models.TextField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='branch',
                    name='municipality',
                    field=models.TextField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='branch',
                    name='province',
                    field=models.TextField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='cancel_reason',
                    field=models.TextField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='cancelled_at',
                    field=models.DateTimeField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='cancelled_by',
                    field=models.ForeignKey(blank=True, db_column='cancelled_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='holidays_as_cancelled_by', to='hajiri.appuser'),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='catalog_key',
                    field=models.TextField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='counts_toward_sec41',
                    field=models.BooleanField(db_default=True),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='created_at',
                    field=models.DateTimeField(db_default=django.db.models.functions.datetime.Now()),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='created_by',
                    field=models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='holidays_as_created_by', to='hajiri.appuser'),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='date_rule',
                    field=models.TextField(choices=[('fixed', 'Fixed date'), ('tentative', 'Expected date, awaiting a notice')], db_default='fixed'),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='kind',
                    field=models.TextField(choices=[('national_festival', 'National festival'), ('national_day', 'National day'), ('community', 'Community festival'), ('women', 'Women'), ('education', 'Educational institutions'), ('regional', 'Regional (district or valley)'), ('disability', 'Persons with disabilities'), ('religion', 'One faith'), ('extra_notice', 'Added by a later notice'), ('province', 'Province holiday'), ('company', 'Company holiday')], db_default='company'),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='note',
                    field=models.TextField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='observances',
                    field=django.contrib.postgres.fields.ArrayField(base_field=models.TextField(), db_default=[]),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='source',
                    field=models.TextField(choices=[('rajpatra', 'Nepal Rajpatra'), ('moha_notice', 'MoHA notice'), ('cabinet', 'Cabinet decision'), ('province', 'Province government'), ('local_level', 'Local level'), ('company', 'The company'), ('group_policy', 'Group policy'), ('existing', 'Entered before sources were recorded')], db_default='company'),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='source_date',
                    field=models.DateField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='source_ref',
                    field=models.TextField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='source_url',
                    field=models.TextField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='status',
                    field=models.TextField(choices=[('provisional', 'Provisional'), ('confirmed', 'Confirmed'), ('cancelled', 'Cancelled')], db_default='confirmed'),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='updated_at',
                    field=models.DateTimeField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='updated_by',
                    field=models.ForeignKey(blank=True, db_column='updated_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='holidays_as_updated_by', to='hajiri.appuser'),
                ),
                migrations.CreateModel(
                    name='HolidayCalendar',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('bs_year', models.SmallIntegerField()),
                        ('status', models.TextField(choices=[('draft', 'Draft'), ('published', 'Published')], db_default='draft')),
                        ('published_at', models.DateTimeField(blank=True, null=True)),
                        ('note', models.TextField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='holiday_calendars', to='hajiri.company')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='holiday_calendars_as_created_by', to='hajiri.appuser')),
                        ('published_by', models.ForeignKey(blank=True, db_column='published_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='holiday_calendars_as_published_by', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'holiday_calendar',
                        'unique_together': {('company', 'bs_year')},
                    },
                ),
                migrations.AddField(
                    model_name='holiday',
                    name='calendar',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='holidays', to='hajiri.holidaycalendar'),
                ),
                migrations.CreateModel(
                    name='HolidayApplicability',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('dimension', models.TextField()),
                        ('value', models.TextField()),
                        ('holiday', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='applicability', to='hajiri.holiday')),
                    ],
                    options={
                        'db_table': 'holiday_applicability',
                        'unique_together': {('holiday', 'dimension', 'value')},
                    },
                ),
            ],
        ),
        migrations.RunSQL(DATA, migrations.RunSQL.noop),
        migrations.RunPython(audit_calendars, migrations.RunPython.noop),
    ]
