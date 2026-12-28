# OpenTelemetry Collector example

For teams that already run an OpenTelemetry Collector: forward what it
receives to SentinelAI with one extra `otlphttp` exporter. Applications keep
sending OTLP to the Collector and need no changes and no ingest key.

`collector.yaml` is a complete configuration (OTLP in, SentinelAI out). To
extend an existing configuration instead, copy the `otlphttp/sentinel`
exporter and add it to your `traces`, `metrics` and `logs` pipelines.

## Run

```bash
export SENTINEL_INGEST_URL=http://localhost:4318
export SENTINEL_INGEST_KEY=<INGEST_KEY>

docker run --rm \
  -e SENTINEL_INGEST_URL -e SENTINEL_INGEST_KEY \
  -p 14317:4317 -p 14318:4318 \
  -v "$(pwd)/collector.yaml:/etc/otelcol-contrib/config.yaml:ro" \
  otel/opentelemetry-collector-contrib:0.109.0
```

The host ports are 14317/14318 here only because SentinelAI itself uses
4317/4318 when it runs on the same machine. From inside a container,
`localhost` is the container itself: use `http://host.docker.internal:4318`
(add `--add-host=host.docker.internal:host-gateway` on Linux) or the
gateway's real address as `SENTINEL_INGEST_URL`.

Then point applications at the Collector, without any key:

```bash
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:14318
export OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
export OTEL_SERVICE_NAME=<your-service-name>
export OTEL_RESOURCE_ATTRIBUTES=service.version=<version>
```

## Check the configuration

```bash
docker run --rm -e SENTINEL_INGEST_URL=http://x:4318 -e SENTINEL_INGEST_KEY=k \
  -v "$(pwd)/collector.yaml:/cfg.yaml:ro" \
  otel/opentelemetry-collector-contrib:0.109.0 validate --config=/cfg.yaml
```

## Notes

- An ingest key is bound to one project and environment. Use one exporter per
  key if a single Collector serves several environments.
- The key is sent as the `x-sentinel-key` header. `Authorization: Bearer <key>`
  is accepted as well.
- A 401 from the gateway in the Collector log means the key is missing or wrong.
