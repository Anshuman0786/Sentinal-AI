FROM python:3.11-slim

WORKDIR /app

COPY db-service/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY db-service/main.py otel_setup.py ./

EXPOSE 8003
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8003"]
