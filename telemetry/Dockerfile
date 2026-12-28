# One image definition for every demo service:
#   docker build --build-arg SERVICE=payment -t demo-payment telemetry
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DEMO_FAULTS_ENABLED=true

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --system --uid 10001 --no-create-home demo

# Declared after the dependency layer so all services share it.
ARG SERVICE
RUN test -n "$SERVICE" || (echo "build arg SERVICE is required" >&2 && exit 1)
COPY otel_setup.py common.py ${SERVICE}/main.py ./

USER demo
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
