# Hajiri

Hajiri is an HR, attendance and payroll system for companies in Nepal. It takes punches from biometric terminals,
mobile phones and the web, turns them into attendance days, runs leave and overtime through approvals, and pays
people under Nepal's rules: income tax, SSF and provident fund, the Bikram Sambat calendar and the Labour Act. Around
that sit core HR, hiring, performance, learning, documents, expenses, contractor payments and reports. One installation
can hold several companies, kept strictly apart, and a group of sister companies can be run together.

## What is in this repository

- **The backend is complete.** Every module has its data model, services and JSON API.
- **The web app is an early version.** `frontend/` was written before parts of the backend existed, so some of the API
  (contractor payments, for one) has no screens yet. It still carries the CoreValley branding.
- **Deployment is not included.**

## Stack

| Part | Technology |
|---|---|
| Backend | Python 3.13, Django 6, Django REST Framework, drf-spectacular (OpenAPI) |
| Database | PostgreSQL 18 (range types, partitioned tables, check constraints and triggers are used) |
| Background work | Django's task framework with a database-backed worker and scheduler (`hajiri/worker`) |
| Device gateway | A separate process for ZKTeco (ADMS) and Hikvision (ISAPI) terminals (`hajiri/gateway`) |
| Web app | React, Vite and Mantine, built into `frontend/dist/` and served by the backend |

## Codebase structure

```
config/                   Django project: settings, URL routing, WSGI/ASGI entry points
engines/                  pure computation, no Django and no database
  attendance/             a person's attendance day from their punches, shift and rules
  payroll/                Nepal payroll: formula language, components, proration, tax schedules, SSF/PF, TDS
  bs_calendar/            Bikram Sambat dates: conversion, month bounds, fiscal years
frontend/                 web app (React, Vite, Mantine)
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
  company_settings/  group/  group_admin/
tests/                    a small core of the test suite (see below)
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

## Configuration

Every setting comes from environment variables (or `.env`). `config/settings.py` lists and explains each one.

## API

All endpoints are under `/api/v1/`. A running server describes them at `/api/docs`.

## Tests

`tests/` keeps a small core of the suite:
- the computation engines, with golden payroll cases;
- the multi-company isolation and tenancy checks;
- segregation of duties;
- sign-in and encryption.

They run with pytest against PostgreSQL. Add tests for what you change.
