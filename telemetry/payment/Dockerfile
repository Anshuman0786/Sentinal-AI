FROM python:3.11-slim

WORKDIR /app

COPY payment/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY payment/main.py otel_setup.py ./

EXPOSE 8002
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8002"]
