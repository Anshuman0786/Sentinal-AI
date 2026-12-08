FROM python:3.11-slim

WORKDIR /app

COPY checkout/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY checkout/main.py otel_setup.py ./

EXPOSE 8001
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8001"]
