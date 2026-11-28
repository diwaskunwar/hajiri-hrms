"""
Work tracking (Phase 4).

* task gains parent_id (subtasks), start_date, recurrence (completing a repeating task makes the next), series_id,
  goal_id (a performance goal) and project_id (a timesheet project).
* task_comment.mentions: people @mentioned. task_watcher: people following a task.
* task_template: reusable tasks, per board or company-wide.
* time_entry.task_id: time logged against a task.

Add-only. Reversible.
"""
import django.contrib.postgres.fields
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
ALTER TABLE public.task
    ADD COLUMN parent_id uuid,
    ADD COLUMN start_date date,
    ADD COLUMN recurrence jsonb,
    ADD COLUMN series_id uuid,
    ADD COLUMN goal_id uuid,
    ADD COLUMN project_id uuid;
ALTER TABLE public.task
    ADD CONSTRAINT task_parent_id_fkey FOREIGN KEY (parent_id) REFERENCES public.task(id) ON DELETE CASCADE,
    ADD CONSTRAINT task_goal_id_fkey FOREIGN KEY (goal_id) REFERENCES public.perf_goal(id) ON DELETE SET NULL,
    ADD CONSTRAINT task_project_id_fkey FOREIGN KEY (project_id) REFERENCES public.time_project(id) ON DELETE SET NULL,
    ADD CONSTRAINT task_parent_check CHECK (((parent_id IS NULL) OR (parent_id <> id))),
    ADD CONSTRAINT task_dates_check CHECK (((start_date IS NULL) OR (due_date IS NULL) OR (start_date <= due_date))),
    ADD CONSTRAINT task_recurrence_check CHECK (((recurrence IS NULL) OR ((jsonb_typeof(recurrence) = 'object'::text)
        AND ((recurrence ->> 'freq'::text) = ANY (ARRAY['daily'::text, 'weekly'::text, 'monthly'::text]))))),
    -- A repeating task needs a due date to count the next one from.
    ADD CONSTRAINT task_recurrence_due_check CHECK (((recurrence IS NULL) OR (due_date IS NOT NULL)));
CREATE INDEX task_parent_idx ON public.task USING btree (parent_id) WHERE (parent_id IS NOT NULL);
CREATE INDEX task_goal_idx ON public.task USING btree (goal_id) WHERE (goal_id IS NOT NULL);

ALTER TABLE public.task_comment ADD COLUMN mentions uuid[] DEFAULT '{}'::uuid[] NOT NULL;

CREATE TABLE public.task_watcher (
    task_id uuid NOT NULL,
    user_id uuid NOT NULL,
    added_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT task_watcher_pkey PRIMARY KEY (task_id, user_id),
    CONSTRAINT task_watcher_task_id_fkey FOREIGN KEY (task_id) REFERENCES public.task(id) ON DELETE CASCADE,
    CONSTRAINT task_watcher_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.app_user(id) ON DELETE CASCADE
);

CREATE TABLE public.task_template (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    board_id uuid,
    name text NOT NULL,
    title text NOT NULL,
    description text,
    priority text DEFAULT 'normal'::text NOT NULL,
    labels text[] DEFAULT '{}'::text[] NOT NULL,
    checklist jsonb DEFAULT '[]'::jsonb NOT NULL,
    subtasks jsonb DEFAULT '[]'::jsonb NOT NULL,
    recurrence jsonb,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT task_template_pkey PRIMARY KEY (id),
    CONSTRAINT task_template_name_check CHECK (((length(name) >= 1) AND (length(name) <= 80))),
    CONSTRAINT task_template_title_check CHECK (((length(title) >= 1) AND (length(title) <= 200))),
    CONSTRAINT task_template_priority_check CHECK ((priority = ANY (ARRAY['low'::text, 'normal'::text, 'high'::text, 'urgent'::text]))),
    CONSTRAINT task_template_lists_check CHECK (((jsonb_typeof(checklist) = 'array'::text) AND (jsonb_typeof(subtasks) = 'array'::text))),
    CONSTRAINT task_template_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT task_template_board_id_fkey FOREIGN KEY (board_id) REFERENCES public.task_board(id) ON DELETE CASCADE,
    CONSTRAINT task_template_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id)
);

ALTER TABLE public.time_entry ADD COLUMN task_id uuid;
ALTER TABLE public.time_entry
    ADD CONSTRAINT time_entry_task_id_fkey FOREIGN KEY (task_id) REFERENCES public.task(id) ON DELETE SET NULL;
CREATE INDEX time_entry_task_idx ON public.time_entry USING btree (task_id) WHERE (task_id IS NOT NULL);
"""

REVERSE = """
ALTER TABLE public.time_entry DROP CONSTRAINT time_entry_task_id_fkey;
ALTER TABLE public.time_entry DROP COLUMN task_id;
DROP TABLE public.task_template;
DROP TABLE public.task_watcher;
ALTER TABLE public.task_comment DROP COLUMN mentions;
ALTER TABLE public.task DROP CONSTRAINT task_recurrence_due_check, DROP CONSTRAINT task_recurrence_check,
    DROP CONSTRAINT task_dates_check, DROP CONSTRAINT task_parent_check, DROP CONSTRAINT task_project_id_fkey,
    DROP CONSTRAINT task_goal_id_fkey, DROP CONSTRAINT task_parent_id_fkey;
ALTER TABLE public.task DROP COLUMN project_id, DROP COLUMN goal_id, DROP COLUMN series_id, DROP COLUMN recurrence,
    DROP COLUMN start_date, DROP COLUMN parent_id;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0047_talent'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[

                migrations.AddField(
                    model_name='task',
                    name='goal',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='tasks', to='hajiri.perfgoal'),
                ),
                migrations.AddField(
                    model_name='task',
                    name='parent',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='subtasks', to='hajiri.task'),
                ),
                migrations.AddField(
                    model_name='task',
                    name='project',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='tasks', to='hajiri.timeproject'),
                ),
                migrations.AddField(
                    model_name='task',
                    name='recurrence',
                    field=models.JSONField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='task',
                    name='series_id',
                    field=models.UUIDField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='task',
                    name='start_date',
                    field=models.DateField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='taskcomment',
                    name='mentions',
                    field=django.contrib.postgres.fields.ArrayField(base_field=models.UUIDField(), db_default=[]),
                ),
                migrations.AddField(
                    model_name='timeentry',
                    name='task',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='time_entries', to='hajiri.task'),
                ),
                migrations.CreateModel(
                    name='TaskTemplate',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('name', models.TextField()),
                        ('title', models.TextField()),
                        ('description', models.TextField(blank=True, null=True)),
                        ('priority', models.TextField(choices=[('low', 'Low'), ('normal', 'Normal'), ('high', 'High'), ('urgent', 'Urgent')], db_default='normal')),
                        ('labels', django.contrib.postgres.fields.ArrayField(base_field=models.TextField(), db_default=[])),
                        ('checklist', models.JSONField(db_default=models.Value([], output_field=models.JSONField()))),
                        ('subtasks', models.JSONField(db_default=models.Value([], output_field=models.JSONField()))),
                        ('recurrence', models.JSONField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('board', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='templates', to='hajiri.taskboard')),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='task_templates', to='hajiri.company')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'task_template',
                    },
                ),
                migrations.CreateModel(
                    name='TaskWatcher',
                    fields=[
                        ('pk', models.CompositePrimaryKey('task_id', 'user_id', blank=True, editable=False, primary_key=True, serialize=False)),
                        ('added_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('task', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='watchers', to='hajiri.task')),
                        ('user', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='watched_tasks', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'task_watcher',
                    },
                ),
            ],
        ),
    ]
