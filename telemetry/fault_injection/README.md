# Fault Injection Scripts

These zero-dependency Python scripts trigger simulated failures in the demo microservices (`checkout`, `payment`, `db-service`) and send sample checkout traffic so you can observe real OpenTelemetry logs, metrics, and traces in Grafana, Prometheus, and Loki.

## Usage

Make sure the stack is running (`docker compose up`), then run any scenario from the repository root:

```bash
# 1. DB connection-pool exhaustion in db-service
python3 telemetry/fault_injection/inject_db_pool_exhaustion.py

# 2. Bad deployment regression in payment
python3 telemetry/fault_injection/inject_bad_deployment.py

# 3. High latency cascade across db-service / payment / checkout
python3 telemetry/fault_injection/inject_high_latency.py

# Reset all services back to healthy state
python3 telemetry/fault_injection/reset_all.py
```
