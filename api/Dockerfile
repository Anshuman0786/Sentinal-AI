# SentinelAI backend image: API, ingestion gateway and workers share it and differ only by command.
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv

COPY requirements.txt .
RUN pip install -r requirements.txt

RUN useradd --system --uid 10001 --home-dir /srv sentinel \
    && mkdir -p /var/lib/sentinel/models \
    && chown -R sentinel:sentinel /var/lib/sentinel /srv

COPY --chown=sentinel:sentinel alembic.ini ./
COPY --chown=sentinel:sentinel alembic ./alembic
COPY --chown=sentinel:sentinel app ./app

USER sentinel
EXPOSE 8000 4317 4318
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
