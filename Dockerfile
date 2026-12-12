FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN mkdir -p app migrations

COPY *.py ./app/
COPY 001_init.sql ./migrations/001_init.sql
COPY 002_channel_folders.sql ./migrations/002_channel_folders.sql
COPY 003_advanced_analytics_crm.sql ./migrations/003_advanced_analytics_crm.sql

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]

