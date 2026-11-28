# Demo on Railway (app + PostgreSQL 18, no card)

Railway's trial gives **$5 of credit for 30 days without a card** (sign up with GitHub to get the full trial).
Two small services (the app and PostgreSQL 18) fit in it. After 30 days the services stop unless you move to the
Hobby plan (about $5 a month). Pick the **Singapore** region: it is the closest to Nepal.

The repository's root `Dockerfile` builds everything into one container: the web app is built and served by Django,
migrations run at start, and the background worker runs inside the same process (`RUN_WORKER=true`).

## 1. Database (PostgreSQL 18)

1. railway.com → **Sign in with GitHub** → check the dashboard says **Trial** (not "Limited Trial").
2. **New project → Deploy a template → "PostgreSQL 18"**
   (or **New → Docker image → `postgres:18`**, then add a volume mounted at `/var/lib/postgresql` and set
   `POSTGRES_USER=hajiri`, `POSTGRES_PASSWORD=<long random>`, `POSTGRES_DB=hajiri`).
3. Service **Settings → Region → Southeast Asia (Singapore)**.

## 2. The app

1. In the same project: **New → GitHub repo → hajiri-hrms**, branch `feature/hris-redesign-2026` (or `main` once
   merged). Railway finds the root `Dockerfile`.
2. **Settings → Region → Singapore**. **Settings → Networking → Generate domain** (e.g.
   `hajiri-demo.up.railway.app`).
3. **Variables** (generate each secret separately, see below):

   | Variable | Value |
   |---|---|
   | `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` (the database service's private address; for the plain image: `postgres://hajiri:<password>@${{Postgres.RAILWAY_PRIVATE_DOMAIN}}:5432/hajiri`) |
   | `DJANGO_SECRET_KEY` | random, 48+ characters |
   | `PASSWORD_PEPPER` | random, 48+ characters (never change it once people have passwords) |
   | `DATA_ENCRYPTION_KEY` | 32 random bytes, base64 (never change it once there is data) |
   | `ALLOWED_HOSTS` | `hajiri-demo.up.railway.app` |
   | `CSRF_TRUSTED_ORIGINS` | `https://hajiri-demo.up.railway.app` |
   | `PUBLIC_URL` | `https://hajiri-demo.up.railway.app` |
   | `HTTPS_ONLY` | `true` |
   | `WEB_THREADS` | `4` (keeps memory and database connections low) |
   | `HAJIRI_COMPANY_CODE` / `HAJIRI_COMPANY_NAME` | e.g. `DEMO` / `Demo Company` (first start creates it) |
   | `HAJIRI_ADMIN_EMAIL` / `HAJIRI_PASSWORD` | the first administrator (asked to change the password at first sign-in) |
   | `HAJIRI_SEED` + `HAJIRI_DEMO_PASSWORD` | optional: `hulas` + a password fills an empty database with the Hulas Group demo |

   Make the secrets on your computer:

   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(48))"                                    # SECRET_KEY, PEPPER
   python3 -c "import base64, secrets; print(base64.b64encode(secrets.token_bytes(32)).decode())"    # DATA_ENCRYPTION_KEY
   ```

4. **Deploy.** The first build takes a few minutes (it builds the web app too). The log shows the migrations, then
   `Serving on http://0.0.0.0:<port>`. Open the generated domain and sign in with the administrator above.

## After it is running

- To fill an empty database with the Hulas Group demo at first start, set `HAJIRI_SEED=hulas` and
  `HAJIRI_DEMO_PASSWORD`; once the demo is there it is never seeded again, so you can leave or remove them.
- Watch **Usage** in Railway: the trial credit is shared by both services.
- Files (documents, photos) are stored encrypted in the database, so the database volume holds everything; nothing
  else needs backing up for a demo.
- Not for real data: a trial database has no backups.

## Website elsewhere, database on Railway (the Hulas Group demo)

The Railway database already holds the **Hulas Group demo** (Hulas Infra, Hulas Iron, Hulas Khadya: 128 people, six
weeks of attendance, leave and approvals, last month's pay run calculated). It was built with
`manage.py seed_hulas_group` and copied over with `pg_dump | psql`.

On the website host, set:

| Variable | Value |
|---|---|
| `DATABASE_URL` | Railway's **public** connection string (Database → Connect → Public network: `postgresql://postgres:…@….proxy.rlwy.net:<port>/railway`) |
| `DJANGO_SECRET_KEY`, `PASSWORD_PEPPER`, `DATA_ENCRYPTION_KEY` | **exactly** the values in the local, git-ignored `.env.railway` (the demo data was made with them: other values mean nobody can sign in and encrypted fields cannot be read) |
| `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `PUBLIC_URL`, `HTTPS_ONLY=true` | your website's address |
| `RUN_WORKER` | `true` on one instance only (background jobs and reminders) |

Do **not** set `HAJIRI_COMPANY_CODE` or `HAJIRI_SEED` there: the data is already in place.

Demo logins (password `Hulas-Demo-2026!`, the value of `HAJIRI_DEMO_PASSWORD`): `admin@hulasgroup.test` (group
administrator for all three companies) and, per company, the HR manager, finance manager, managing director, a
department head and a worker; the seed prints the list, and every employee's own e-mail works too
(`firstname.lastname@hulasinfra.test`, `@hulasiron.test`, `@hulaskhadya.test`).

Traffic over Railway's public address counts against the trial credit, so keep the website in Singapore or nearby.
After sharing the connection string anywhere, reset the database password in Railway and update `DATABASE_URL`.
