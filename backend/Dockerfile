# SQL ViewBuilder image. Build context is the REPO ROOT (the app serves ../frontend):
#   docker compose build
FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Microsoft ODBC Driver 18 for SQL Server (pyodbc needs it and unixODBC)
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl gnupg ca-certificates unixodbc \
 && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc \
      | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
 && echo "deb [arch=amd64,arm64 signed-by=/usr/share/keyrings/microsoft-prod.gpg] https://packages.microsoft.com/debian/12/prod bookworm main" \
      > /etc/apt/sources.list.d/mssql-release.list \
 && apt-get update \
 && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 \
 && apt-get purge -y --auto-remove curl gnupg \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app/backend

# dependencies first, so code changes do not reinstall them
COPY backend/requirements.txt ./requirements.txt
RUN pip install -r requirements.txt

# the app keeps its layout: /app/backend and /app/frontend (settings ui.frontend_dir = ../frontend)
COPY backend/ /app/backend/
COPY frontend/ /app/frontend/

# runtime folders (mounted as volumes by docker-compose.yml), owned by a non-root user
RUN useradd --create-home --uid 10001 svb \
 && mkdir -p /app/backend/cache /app/backend/out /app/backend/logs \
 && chown -R svb:svb /app/backend/cache /app/backend/out /app/backend/logs
USER svb

EXPOSE 8090

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8090/api/health', timeout=4).status == 200 else 1)"

# listen on 0.0.0.0 inside the container (settings.yaml says 127.0.0.1); the port is published by compose
CMD ["uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8090", "--log-level", "warning"]
