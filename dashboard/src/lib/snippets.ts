/**
 * Integration instructions shown on the Integrations page and in the public docs.
 * They use only standard OpenTelemetry configuration; the examples/ directory
 * in the repository contains runnable apps that follow exactly these steps.
 */
export interface IngestTarget {
  httpUrl: string;
  grpcEndpoint: string;
  key: string;
}

export const KEY_PLACEHOLDER = "<INGEST_KEY>";

export function envBlock(t: IngestTarget, service = "my-service"): string {
  return [
    `export OTEL_EXPORTER_OTLP_ENDPOINT="${t.httpUrl}"`,
    `export OTEL_EXPORTER_OTLP_PROTOCOL="http/protobuf"`,
    `export OTEL_EXPORTER_OTLP_HEADERS="x-sentinel-key=${t.key}"`,
    `export OTEL_SERVICE_NAME="${service}"`,
    `export OTEL_RESOURCE_ATTRIBUTES="service.version=1.0.0"`,
  ].join("\n");
}

export interface Snippet {
  id: string;
  label: string;
  intro: string;
  blocks: Array<{ label: string; code: string }>;
}

export function snippets(t: IngestTarget): Snippet[] {
  return [
    {
      id: "python",
      label: "Python",
      intro: "Zero-code instrumentation for FastAPI, Flask, Django and most Python libraries. Traces, metrics and logs are exported.",
      blocks: [
        { label: "INSTALL", code: "pip install opentelemetry-distro opentelemetry-exporter-otlp opentelemetry-instrumentation-logging\nopentelemetry-bootstrap -a install" },
        { label: "CONFIGURE", code: `${envBlock(t)}\nexport OTEL_LOGS_EXPORTER="otlp"` },
        { label: "RUN", code: "opentelemetry-instrument uvicorn app:app --host 0.0.0.0 --port 8080" },
      ],
    },
    {
      id: "node",
      label: "Node.js",
      intro: "Auto-instrumentation for Express, Fastify, http, pg, redis and more through the OpenTelemetry Node SDK.",
      blocks: [
        {
          label: "INSTALL",
          code: "npm install @opentelemetry/sdk-node @opentelemetry/auto-instrumentations-node \\\n  @opentelemetry/exporter-trace-otlp-proto @opentelemetry/exporter-metrics-otlp-proto \\\n  @opentelemetry/exporter-logs-otlp-proto",
        },
        { label: "CONFIGURE", code: envBlock(t) },
        { label: "RUN", code: "node --require ./tracing.js app.js   # tracing.js: see examples/node-express" },
      ],
    },
    {
      id: "java",
      label: "Java",
      intro: "The OpenTelemetry Java agent instruments Spring Boot and most JVM frameworks without code changes.",
      blocks: [
        { label: "DOWNLOAD", code: "curl -L -o opentelemetry-javaagent.jar \\\n  https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/latest/download/opentelemetry-javaagent.jar" },
        { label: "CONFIGURE", code: envBlock(t) },
        { label: "RUN", code: "java -javaagent:./opentelemetry-javaagent.jar -jar app.jar" },
      ],
    },
    {
      id: "go",
      label: "Go",
      intro: "Go needs explicit SDK setup. Use the OTLP/HTTP exporters; they read the standard environment variables below.",
      blocks: [
        {
          label: "INSTALL",
          code: "go get go.opentelemetry.io/otel \\\n  go.opentelemetry.io/otel/sdk \\\n  go.opentelemetry.io/otel/exporters/otlp/otlptrace/otlptracehttp \\\n  go.opentelemetry.io/otel/exporters/otlp/otlpmetric/otlpmetrichttp \\\n  go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp",
        },
        { label: "CONFIGURE", code: envBlock(t) },
        { label: "CODE", code: "exporter, err := otlptracehttp.New(ctx) // endpoint, headers and protocol come from the environment\ntp := sdktrace.NewTracerProvider(sdktrace.WithBatcher(exporter))\notel.SetTracerProvider(tp)\nhandler := otelhttp.NewHandler(mux, \"http.server\")" },
      ],
    },
    {
      id: "dotnet",
      label: ".NET",
      intro: "OpenTelemetry .NET automatic instrumentation works for ASP.NET Core without code changes.",
      blocks: [
        { label: "INSTALL", code: "dotnet add package OpenTelemetry.Extensions.Hosting\ndotnet add package OpenTelemetry.Exporter.OpenTelemetryProtocol\ndotnet add package OpenTelemetry.Instrumentation.AspNetCore\ndotnet add package OpenTelemetry.Instrumentation.Http" },
        { label: "CONFIGURE", code: envBlock(t) },
        { label: "CODE", code: "builder.Services.AddOpenTelemetry()\n    .WithTracing(t => t.AddAspNetCoreInstrumentation().AddHttpClientInstrumentation().AddOtlpExporter())\n    .WithMetrics(m => m.AddAspNetCoreInstrumentation().AddOtlpExporter());\nbuilder.Logging.AddOpenTelemetry(o => o.AddOtlpExporter());" },
      ],
    },
    {
      id: "collector",
      label: "OTel Collector",
      intro: "Already running an OpenTelemetry Collector? Add SentinelAI as an exporter. Any OTLP-compatible source works this way.",
      blocks: [
        {
          label: "COLLECTOR CONFIG",
          code: `exporters:\n  otlphttp/sentinel:\n    endpoint: ${t.httpUrl}\n    compression: gzip\n    headers:\n      x-sentinel-key: ${t.key}\n\nservice:\n  pipelines:\n    traces:  { receivers: [otlp], processors: [batch], exporters: [otlphttp/sentinel] }\n    metrics: { receivers: [otlp], processors: [batch], exporters: [otlphttp/sentinel] }\n    logs:    { receivers: [otlp], processors: [batch], exporters: [otlphttp/sentinel] }`,
        },
        { label: "gRPC ALTERNATIVE", code: `exporters:\n  otlp/sentinel:\n    endpoint: ${t.grpcEndpoint}\n    headers:\n      x-sentinel-key: ${t.key}` },
      ],
    },
    {
      id: "deployments",
      label: "Deployments",
      intro: "Report deployments and configuration changes from CI/CD so they can be weighed during root-cause analysis. A changed service.version is also detected automatically.",
      blocks: [
        {
          label: "CURL",
          code: `curl -X POST ${t.httpUrl}/v1/events \\\n  -H "x-sentinel-key: ${t.key}" \\\n  -H "Content-Type: application/json" \\\n  -d '{"kind": "deployment", "service": "my-service", "version": "1.4.0",\n       "description": "Release 1.4.0", "idempotency_key": "deploy-1.4.0"}'`,
        },
      ],
    },
  ];
}

export const TROUBLESHOOTING: Array<{ problem: string; fix: string }> = [
  { problem: "HTTP 401 from the ingestion endpoint", fix: "The key is missing, mistyped, expired or revoked. Send it as the x-sentinel-key header (or Authorization: Bearer). Each key works for one project and environment." },
  { problem: "HTTP 429", fix: "The per-key request rate or the organization's monthly telemetry quota was exceeded. Exporters retry automatically; check Usage & plan for the quota." },
  { problem: "HTTP 413 or 415", fix: "A single export may be at most 4 MB (16 MB after decompression) and must be OTLP protobuf or JSON, optionally gzip-compressed." },
  { problem: "Requests succeed but nothing appears", fix: "Check that the selected environment matches the key's environment, that timestamps are not older than 48 hours, and that System status shows the telemetry writer running." },
  { problem: "Services appear but there is no dependency map", fix: "Trace context is not propagating between services. Use OpenTelemetry HTTP client instrumentation so the traceparent header is forwarded." },
  { problem: "Connection refused or timeout", fix: "The exporter cannot reach the ingestion endpoint. From containers, localhost points at the container itself; use the host or service name that resolves to SentinelAI." },
];

export const DO_NOT_SEND = [
  "Passwords, API keys, session tokens or Authorization header values",
  "Payment card numbers, bank details, government identifiers",
  "Personal data you are not permitted to process (names, emails, addresses, health data)",
  "Request or response bodies that may contain any of the above",
];
