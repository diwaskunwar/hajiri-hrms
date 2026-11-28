# Demo on Vercel (web app on the CDN, Django as a Python function, database on Railway)

Live: https://hajiri-hrms.vercel.app

How it is put together (`vercel.json`):
- The web app is built (`frontend/`, `npm run build`) and served from Vercel's CDN; every unknown path falls back to
  `index.html`.
- `/api/*`, `/health` and `/static/*` go to `api/index.py`, which is the Django app (Python 3.13, `.python-version`).
- The database is PostgreSQL 18 on Railway in Singapore (the Hulas Group demo, see `RAILWAY.md`). The function runs in
  Singapore too (`"regions": ["sin1"]`): every page makes many small database queries, so the function must sit next
  to the database (in Vercel's default US region the same pages took 11-14 seconds instead of under one).
- There is no always-on process, so the background worker is off (`RUN_WORKER=false`): clock-in reminders, daily
  notices and the notification outbox do not run by themselves on Vercel. Run the worker elsewhere, or add Vercel
  Cron later.

Environment (Project → Settings → Environment Variables; Production and Preview):
`DATABASE_URL` (Railway public URL), `DJANGO_SECRET_KEY`, `PASSWORD_PEPPER`, `DATA_ENCRYPTION_KEY` (exactly the values
in the git-ignored `.env.railway`), `ALLOWED_HOSTS=.vercel.app`, `CSRF_TRUSTED_ORIGINS=https://*.vercel.app`,
`HTTPS_ONLY=true`, `RUN_WORKER=false`.

Deploy by hand: `vercel deploy --prod`. Deploy on every push: link GitHub to your Vercel login
(https://vercel.com/account/login-connections), then `vercel git connect`. Pushes to `main` go to production, other
branches get preview links (Preview variables needed). GitHub Actions CI (`.github/workflows/ci.yml`) runs the tests
on every push.

Sign in: `admin@hulasgroup.test` / `Hulas-Demo-2026!` (demo data only).
