# Hajiri in ONE container for platforms like Railway, Zeabur, Koyeb or Render: the web app is built here and served by
# Django, migrations run at start, and the server listens on the port the platform gives ($PORT).
# (Dockerfile.backend + Dockerfile.frontend + docker-compose.yml remain the multi-container setup.)

FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    PATH=/opt/venv/bin:$PATH RUN_WORKER=true
COPY --from=ghcr.io/astral-sh/uv:0.9.5 /uv /usr/local/bin/uv
WORKDIR /app
COPY requirements.txt .
RUN uv venv /opt/venv && uv pip install --python /opt/venv -r requirements.txt
COPY manage.py ./
COPY config ./config
COPY engines ./engines
COPY hajiri ./hajiri
COPY samples ./samples
COPY --from=web /web/dist ./frontend/dist
COPY deploy/start.sh /app/start.sh
RUN DJANGO_SECRET_KEY=build-only DJANGO_DEBUG=false python manage.py collectstatic --noinput -v 0 \
 && useradd --system --uid 10001 --home-dir /app hajiri && mkdir -p /app/data && chown hajiri /app/data \
 && chmod +x /app/start.sh
USER hajiri
EXPOSE 8000
CMD ["/app/start.sh"]
