# Hajiri

Hajiri is an HR, attendance and payroll system for companies in Nepal. It takes punches from biometric terminals,
mobile phones and the web, turns them into attendance days, runs leave and overtime through approvals, and pays
people under Nepal's rules: income tax, SSF and provident fund, the Bikram Sambat calendar and the Labour Act. Around
that sit core HR, hiring, performance, learning, documents, expenses, contractor payments and reports. One installation
can hold several companies, kept strictly apart, and a group of sister companies can be run together.

## What is in this repository

- **The backend is complete.** Every module has its data model, services and JSON API.
- **The web app covers every module**, in plain wording, branded for Hulas Group (names and logo in
  `frontend/src/brand.js`). It is an installable app (PWA) with Web Push notifications.
- **Everyone can make it their own:** nine colour themes (light and dark each), spacing, text size, movement and an
  arranged menu, saved per person. HR sets company-wide defaults (work week, language, wording, features) that branches
  and single people can then differ from.
- **Docker Compose files are included** (`docker-compose.yml`, `Dockerfile.backend`, `Dockerfile.frontend`).

## Stack

| Part | Technology |
|---|---|
| Backend | Python 3.13, Django 6, Django REST Framework, drf-spectacular (OpenAPI) |
| Database | PostgreSQL 18 (range types, partitioned tables, check constraints and triggers are used) |
| Background work | Django's task framework with a database-backed worker and scheduler (`hajiri/worker`) |
| Device gateway | A separate process for ZKTeco (ADMS) and Hikvision (ISAPI) terminals (`hajiri/gateway`) |
| Web app | React, Vite and Mantine, built into `frontend/dist/` and served by the backend |

## What the app does

| Area | Highlights |
|---|---|
| People | Records, profiles (sensitive fields encrypted), contracts and probation, lifecycle checklists with a buddy, pre-boarding link for new hires, relations, documents, e-signatures |
| Time | Punches from terminals, phones, kiosks; shifts, rosters, rotation patterns; work week defaults per company and branch; per-person grace and thresholds; leave, overtime, timesheets |
| Pay and money | Nepal payroll (TDS, SSF, PF, CIT, Bonus Act, festival allowance), four-eyes approval, payslips; finance exports for Tally, bank salary files, statutory register |
| Jobs and talent | Grades and pay bands, job descriptions, merit cycles; hiring with analytics; goals, reviews, 9-box; learning |
| Work | Task boards with subtasks, mentions, repeating tasks, templates, calendar; approval flows with delegation and escalation |
| Insight | "My dashboard" with role-aware cards, reports viewable on screen or as CSV, scheduled reports, activity log, notifications that open their page |
| Personal settings | Themes, light/dark, spacing, text size, movement, glass look, "Arrange my menu"; English/Nepali switch with company wording |

## Codebase structure

```
config/                   Django project: settings, URL routing, WSGI/ASGI entry points
engines/                  pure computation, no Django and no database
  attendance/             a person's attendance day from their punches, shift and rules
  payroll/                Nepal payroll: formula language, components, proration, tax schedules, SSF/PF, TDS
  bs_calendar/            Bikram Sambat dates: conversion, month bounds, fiscal years
frontend/                 web app (React, Vite, Mantine)
  src/api/                API clients, one file per area
  src/pages/  src/components/  src/lib/   screens, shared components, hooks (data cache, preferences, translator)
  src/styles/             base.css, themes.css (generated), design.css (sidebar, header band, tiles, motion)
  src/theme/              Mantine theme (index.js) and theme data (themes.data.js, generated)
  scripts/gen_themes.py   generates the two theme files: edit themes here, never the generated files
hajiri/                   the application, one Django app per module
  db/                     every model and every migration, in one app
  core/                   shared platform: sign-in and sessions, roles, company scoping, encryption, audit log,
                          signed approvals, rate limits, numbering, safeguards
  workflow/               approval chains used by every request type (leave, overtime, expenses, payroll, ...)
  integrations/           the /api/v1/auth endpoints, password recovery, health check, outbound hooks
  worker/                 background jobs: recomputation queue, scheduler, nightly jobs, deliveries
  web/                    serves the built web app and the API reference
  gateway/  devices/      biometric terminals: the gateway process, and their registration and management
  punch/  field/          punches from phones and the web; field staff, breaks and locations
  attendance/  attendance_tools/  regularisation/  shifts/  ot/  leave/  timesheets/
  people/  employees/  lifecycle/  workforce/  documents/  relations/  privacy/
  payroll/  expenses/  contractors/
  hiring/  careers/  performance/  learning/  engage/  helpdesk/  tasks/
  dashboard/  insights/  reports/  home/  notifications/  features/  files/
  finance/  jobs/  talent/  esign/  preferences/
  company_settings/  group/  group_admin/
tests/                    backend tests per module, plus browser tests in tests/e2e (see below)
manage.py
```

Each module under `hajiri/` follows the same layout: `api.py` (views), `serializers.py` (request validation),
`services.py` (the logic), `urls.py`, and sometimes `nav.py` (what it adds to the menus) and `management/commands/`.
Module docstrings explain what each file is for; start there.

## Ideas to understand before changing anything

- **Companies are kept apart in every query.** Company data is read through `.for_company(company_id)`;
  `tests/core/test_tenancy_guardrails.py` fails when code reads company data without it.
- **Attendance is computed, not entered.** Punches are never changed. Attendance days are recomputed from them by
  `engines/attendance` and stored as versions; corrections are requests that, once approved, change the inputs.
- **Statutory values are versioned rules.** Tax bands, SSF rates, minimum wage and the like are rule versions with
  effective dates. A version is used only once an administrator other than the one who added it approves it.
- **Money needs two people.** Pay runs and contractor payments are prepared by one person and approved by another,
  and the approval is signed and checked again before anything is paid. Every workflow decision is signed too.
- **Sensitive fields are encrypted** (PAN, bank accounts, ID numbers, files, biometric templates), under versioned keys.
- **The audit log is a hash chain**, so a removed or altered entry shows.
- **Dates are Nepali.** Business dates are Nepal local dates, and pay periods are Bikram Sambat months.
- **Defaults first, then exceptions.** Company settings (work week, attendance policy, language) apply to everyone;
  a branch or a single person can differ (for example `employee_attendance_rule`, `workforce.defaults`).
- **The window never scrolls.** The web app is a full-screen shell; only inner areas scroll. Keep new screens that way.

## Configuration file

Copy `.env.example` to `.env` and fill it in. Generate each secret separately:

```bash
uv run python -c "import secrets; print(secrets.token_urlsafe(48))"                                   # DJANGO_SECRET_KEY, PASSWORD_PEPPER
uv run python -c "import base64, secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())"   # DATA_ENCRYPTION_KEY
```

Keep `.env` private, and never change `PASSWORD_PEPPER` or `DATA_ENCRYPTION_KEY` once there is data: they verify
passwords and decrypt stored PAN, bank and ID numbers.

**Database.** For development, run PostgreSQL 18 in Docker: `docker compose --profile localdb up -d db` (listens on
127.0.0.1:5433, the default `DATABASE_URL`). A hosted PostgreSQL 18 also works: use its **direct** endpoint (for Neon,
remove `-pooler` from the host), since the background worker uses session advisory locks that transaction-mode
poolers do not keep. Query parameters such as `sslmode=require` are passed to the driver.

## Demo hosting (one container)

The root `Dockerfile` builds the web app and the API into one container that migrates at start and listens on
`$PORT`, for platforms such as Railway. Step-by-step for a free Railway trial with PostgreSQL 18:
[`deploy/RAILWAY.md`](deploy/RAILWAY.md). The live demo runs on Vercel (web app on the CDN, Django as a Python
function, database on Railway): [`deploy/VERCEL.md`](deploy/VERCEL.md).

## Run with Docker Compose

Needs Docker Desktop (or Docker Engine with Compose v2).

```bash
docker compose up --build -d
docker compose ps
```

| Service | What it does |
|---|---|
| `migrate` | Runs once: applies migrations and loads the Bikram Sambat calendar, then exits. |
| `backend` | Django API on waitress (port 8000, internal only). |
| `worker` | Background jobs and the scheduler. |
| `frontend` | nginx: serves the web app and forwards `/api`, `/health` and `/static` to the backend. |
| `gateway` | Biometric terminal gateway. Only with `--profile devices`; listens on `GATEWAY_PORT` (8081). |
| `db` | A local PostgreSQL 18. Only with `--profile localdb`, for working without Neon. |

Open <http://localhost:8080> (`WEB_PORT` changes the port). The port is bound to localhost only; put a TLS reverse
proxy in front before other machines use it, and set `ALLOWED_HOSTS`, `PUBLIC_URL` and `HTTPS_ONLY=true`.

Logs: `docker compose logs -f backend worker`. Stop: `docker compose down`. Run a management command:
`docker compose exec backend python manage.py <command>`.

## Run locally (uv and npm)

You need [uv](https://docs.astral.sh/uv/) and Node.js with npm. uv downloads Python 3.13 itself.

```bash
docker compose --profile localdb up -d db      # PostgreSQL 18 on 127.0.0.1:5433
uv venv --python 3.13
uv pip install -r requirements-dev.txt
uv run python manage.py check
uv run python manage.py migrate
uv run python manage.py seed_bs_calendar
```

On a new database, create the first company and administrator (the password is read from the environment, so it
stays out of shell history files):

```bash
uv run python manage.py create_company --code DEMO --name "Demo Company"
read -rs HAJIRI_PASSWORD && export HAJIRI_PASSWORD
uv run python manage.py create_admin --company DEMO --email admin@example.com --name "Demo Administrator"
unset HAJIRI_PASSWORD
```

The administrator changes their password at first sign-in. Start Django on port 8000, the API target Vite forwards
to (set `API_URL` to change it):

```bash
uv run python manage.py runserver 127.0.0.1:8000
```

In a second terminal:

```bash
cd frontend
npm ci
npm run dev
```

Open <http://localhost:5173>. Vite forwards `/api` and `/health` to Django. The API reference is at
<http://localhost:8000/api/docs>. The development server also runs the background worker (`RUN_WORKER=true`). Set
it to `false` when you don't need background jobs.

To serve the production build through Django instead, run `npm run build` in `frontend/` and open
<http://localhost:8000>; Django serves `frontend/dist/`.

**After pulling new work**, update dependencies, apply migrations and rebuild:

```bash
uv pip install -r requirements-dev.txt
uv run python manage.py migrate
cd frontend && npm ci && npm run build
```

**Themes.** To add or change a theme, edit `frontend/scripts/gen_themes.py` and run `python3 scripts/gen_themes.py`
from `frontend/`. It writes `src/theme/themes.data.js` and `src/styles/themes.css`; keep text and button colours at
WCAG AA contrast (4.5:1). The list of allowed theme names is repeated in `hajiri/preferences/service.py`.


### Demo sister-company dataset

To see a populated three-company group, run the repeatable demo seed once the DEMO company and `admin@example.com`
exist:

```bash
read -rs HAJIRI_DEMO_PASSWORD && export HAJIRI_DEMO_PASSWORD   # a strong password shared by the demo accounts
uv run python manage.py seed_demo_scenario
unset HAJIRI_DEMO_PASSWORD
```

It attaches DEMO to a new group, adds NORTHSTAR and SOUTHSTAR as sister companies, and seeds the full reporting chain
below in each company (31 people, 12 organisation units, today's attendance and leave requests). Attendance covers
normal, late, early departure, missing checkout, incomplete profile, on leave, absent, work from home, half day, weekly
off, probation and exited staff.

To rebuild only the demo people, attendance, leave and accounts after changing the seed, add `--reset`. It deletes only
rows created by this command (employee codes starting `ORG-`, the old demo codes, `@demo.test` accounts and `[DEMO]`
leave reasons), then inserts the new set. Company defaults, the group, the admin account and all non-demo data are kept.

```bash
read -rs HAJIRI_DEMO_PASSWORD && export HAJIRI_DEMO_PASSWORD   # a strong password shared by the demo accounts
uv run python manage.py seed_demo_scenario --reset
unset HAJIRI_DEMO_PASSWORD
```

In Docker, prefix either command with
`docker compose exec -e HAJIRI_DEMO_PASSWORD backend` (instead of `uv run`).

The reporting chain and departments are:

```text
Chairman
└── Managing Director
    └── CEO
        ├── CFO ── Head of Accounts ── Senior Accountant ── Accountant ── Accounts Intern
        ├── CHRO ── Head of HR ── Senior HR Officer ── HR Officer ── HR Intern
        ├── CTO ── Head of IT ── Senior Software Engineer ── Software Engineer ── IT Intern
        ├── COO ── Head of Operations ── Senior Operations Executive ── Operations Executive ── Operations Intern
        │       └── Head of Procurement ── Procurement Officer (probation)
        ├── Head of Sales ── Sales Executive (work from home)
        ├── Head of Administration ── Administration Assistant ── Former Receptionist (exited)
        └── Executive Assistant to CEO
```

Departments are `EXEC`, `FIN`/`ACC`, `HRD`/`HR`, `ITD`/`ENG`, `OPSD`/`OPS`, `SALES`, `ADMIN` and `PROC`; each unit has a
head and a parent, and each employee assignment records their manager.

The demo accounts all use the password supplied above:

| Account | Company | Access it demonstrates |
|---|---|---|
| `admin@example.com` | DEMO | Company admin; group admin after the seed, with admin membership in both sister companies. |
| `group.hr@demo.test` | DEMO | Group HR: HR access in all three companies through a group role. |
| `group.executive@demo.test` | DEMO | Group executive: read-only group-wide figures. |
| `ceo@northstar.demo.test` | NORTHSTAR | Executive role, linked to that company's CEO. |
| `cfo@southstar.demo.test` | SOUTHSTAR | Payroll admin, linked to the CFO. |
| `cto@northstar.demo.test` | NORTHSTAR | Attendance admin, linked to the CTO. |
| `hr.head@southstar.demo.test` | SOUTHSTAR | HR role, linked to the Head of HR. |
| `accounts.head@northstar.demo.test` | NORTHSTAR | Payroll admin, linked to the Head of Accounts. |
| `ops.manager@northstar.demo.test` | NORTHSTAR | Manager role, linked to the Head of Operations. |
| `it.lead@southstar.demo.test` | SOUTHSTAR | Manager role, linked to the Head of IT. |
| `recruiter@demo.test` | DEMO | Recruiter role in one company only. |
| `employee@northstar.demo.test` | NORTHSTAR | Employee role, linked to a software engineer; sees only their own data. |

An account's home company and company roles come from `app_user`; extra companies come from `company_membership`, while
`group_member` grants a role across every company of the group. The active company in the session decides which set of
roles applies.

## Finance and accounting

Finance (`hajiri/finance`, sidebar: Pay & expenses → Finance & accounting; HR and payroll administrators) covers money
leaving Hajiri:

- **Journals for Tally**: vouchers generated from locked pay runs (an accrual split by each employee's cost centre),
  salary payments, contractor bills and their payment; each must balance to the paisa. Export as Tally XML (Gateway →
  Import → Vouchers) or CSV. Account names must match the Tally ledgers; set them, and which account each salary
  component posts to, under Chart of accounts. Hajiri does not keep a general ledger.
- **Bank salary files**: from a locked pay run, in a column layout you match to your bank's bulk-salary template.
  Held pay and people without a bank account are left out and listed. The file is stored encrypted and can be
  downloaded only after someone other than its maker approves it.
- **Statutory deposits**: TDS, SSF, PF and CIT payable per BS month against recorded deposits, due by the 25th of the
  following month, with an e-TDS worksheet (check its columns against the IRD template before uploading).
- **Contractor payments** and **cost centres** screens for the existing backend.

Every dashboard starts with an **action inbox** (`/api/v1/dashboard/inbox`): approvals, documents to sign, tasks due,
onboarding tasks, and for HR and payroll the change requests, documents to verify, bank files to approve, deposits
due within a week and vouchers not yet generated.

## E-signatures

HR sends PDFs to employees to sign inside Hajiri (`hajiri/esign`, screens under Employees → Signatures and
Profile → Sign documents). Two ways to send:

- **Signed together**: one copy signed by several people, in any order or one after another (e.g. employee, CTO,
  CEO on an employment agreement).
- **Each signs their own copy**: the same PDF to many employees at once, one copy each, optionally countersigned by
  one person on every copy (e.g. a code of conduct or NDA). The copies are grouped as a batch to remind or void together.

HR places **Signature**, **Name** and **Date** fields on the pages; name and date are filled in when the person signs.
Signing needs the person's password again and an explicit consent. When everyone has signed, the signed PDF holds the
original unchanged, an audit-trail page, and one PAdES digital signature per signer (pyHanko). Every step is recorded
in an append-only trail and the audit log; **Verify** re-checks the signatures.

The PDF signatures use a self-signed certificate derived from the data key, so PDF readers show them as intact but from
an unknown signer. For signatures trusted outside the company, set `ESIGN_PKCS12_FILE` (and `ESIGN_PKCS12_PASSWORD`)
to a certificate from a licensed certifying authority.

Demo: after `seed_demo_scenario`, run `uv run python manage.py seed_esign_demo`. It sends the sample documents in
`samples/esign/` in the NORTHSTAR company. Sign in as `employee@northstar.demo.test` to sign first.

## Configuration

Settings are read from the process environment or the root `.env` file; environment values take precedence. The
database defaults to `postgres://localhost:5433/hajiri` if `DATABASE_URL` is unset. `config/settings.py` documents
the other settings, including optional mail, proxy, and device-gateway configuration. The sample secrets above are
for local development; configure dedicated, private values and follow the deployment checks before exposing a
production instance.

## API

All endpoints are under `/api/v1/`. A running server describes them at `/api/docs`.

## Tests

`tests/` holds the suite (about 840 tests, a few minutes on a local database):
- the computation engines, with golden payroll cases;
- the multi-company isolation and tenancy checks (`tests/core/test_tenancy_guardrails.py`);
- segregation of duties, sign-in and encryption;
- one folder per module (esign, finance, jobs, talent, work, insights, phase6 for personal settings and work week);
- browser tests in `tests/e2e/` (Playwright with Chromium): they need `npm run build` first and
  `uv run playwright install chromium` once; set `E2E_SHOTS=<folder>` to keep screenshots. They are skipped when the
  build or Chromium is missing.

They run with pytest against PostgreSQL. The configured database role needs permission to create the test database
(`hajiri_test` by default):

```bash
uv run python -m pytest
```

Use the local PostgreSQL (`docker compose --profile localdb up -d db`); against a remote database the suite is slow,
since every query crosses the network.

Frontend tests can be run separately:

```bash
cd frontend
npm ci
npm test
```

Add tests for what you change.
