"""Anomaly detection over closed time buckets.

For one environment and one newly closed bucket this module:
  1. loads the recent window of per-service statistics and metric rollups,
  2. runs threshold, robust-baseline, traffic, alert-rule, new-error-signature and
     Isolation Forest detectors,
  3. reconciles the findings with open anomalies (open / update / close).

Anomalies are keyed by a fingerprint with a partial unique index, so evaluating
the same bucket twice cannot create duplicates.
"""

import hashlib
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import settings
from app.correlation.graph import load_graph
from app.detection import baseline as bl
from app.detection import iforest
from app.mlops import registry
from app.models import SEVERITY_RANK, AlertRule, Anomaly, LogSignature
from app.observability import ANOMALIES_OPENED

logger = logging.getLogger(__name__)
DETECTOR_VERSION = "baseline-v1"
MIN_REQUESTS_FOR_RATE = 3
# Signals that can open an incident on their own. Resource/custom metric anomalies
# are attached to incidents as supporting context but never page by themselves.
PRIMARY_PREFIXES = ("error_rate", "latency_p95", "log_error_rate", "traffic_drop", "rule:", "log_signature:", "multivariate")
WATCHED_METRIC = re.compile(
    r"cpu|mem|heap|pool|connection|queue|lag|backlog|depth|disk|gc|thread|saturat|utiliz|usage|"
    r"error|fail|exception|timeout|reject|retry|latency|duration|wait",
    re.IGNORECASE,
)
# Request-duration metrics from HTTP/RPC server instrumentation repeat what span latency already measures.
REDUNDANT_METRIC = re.compile(r"^(http|rpc)[._]server[._]", re.IGNORECASE)
MAX_METRIC_SIGNALS = 200


@dataclass
class EnvRef:
    org_id: uuid.UUID
    project_id: uuid.UUID
    env_id: uuid.UUID
    project_settings: dict = field(default_factory=dict)

    @property
    def sensitivity(self) -> float:
        return float(self.project_settings.get("sensitivity", 1.0))

    @property
    def cooldown_buckets(self) -> int:
        return int(self.project_settings.get("cooldown_buckets", settings.anomaly_cooldown_buckets))


@dataclass
class Finding:
    service: str
    signal: str
    detector: str
    severity: str
    score: float
    kind: str = "failure"
    model_version: str = DETECTOR_VERSION
    value: float | None = None
    baseline: float | None = None
    deviation: float | None = None
    details: dict = field(default_factory=dict)
    started_at: datetime | None = None  # overrides the persistence-derived onset when the detector knows it

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.service, self.signal)


@dataclass
class ServiceWindow:
    """Aligned per-bucket arrays for one service, starting at its first observed bucket."""

    first: int
    requests: np.ndarray
    errors: np.ndarray
    p50: np.ndarray
    p95: np.ndarray
    p99: np.ndarray
    log_errors: np.ndarray

    def error_rate(self) -> np.ndarray:
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.where(self.requests >= MIN_REQUESTS_FOR_RATE, self.errors / self.requests, np.nan)


@dataclass
class DetectionResult:
    opened: list[Anomaly] = field(default_factory=list)
    updated: list[Anomaly] = field(default_factory=list)
    closed: list[Anomaly] = field(default_factory=list)


def fingerprint(service: str, signal: str) -> str:
    return hashlib.md5(f"{service}\x00{signal}".encode(), usedforsecurity=False).hexdigest()


def is_primary(signal: str) -> bool:
    return signal.startswith(PRIMARY_PREFIXES)


def _lower(severity: str) -> str:
    return {"critical": "high", "high": "medium", "medium": "low"}.get(severity, "low")


# ---------------------------------------------------------------- loading
def load_window(db: Session, env_id: uuid.UUID, start: datetime, end: datetime, bucket_seconds: int) -> tuple[int, dict[str, ServiceWindow]]:
    """Service statistics for buckets in [start, end]. Returns (bucket count, windows by service)."""
    width = int((end - start).total_seconds() // bucket_seconds) + 1
    rows = db.execute(
        text(
            "SELECT service, bucket, request_count, error_count, p50_ms, p95_ms, p99_ms, log_error_count "
            "FROM service_stats WHERE env_id = :env AND bucket >= :start AND bucket <= :end AND bucket_seconds = :bs"
        ),
        {"env": env_id, "start": start, "end": end, "bs": bucket_seconds},
    )
    raw: dict[str, dict[str, np.ndarray]] = {}
    for r in rows:
        idx = int((r.bucket - start).total_seconds() // bucket_seconds)
        arrays = raw.get(r.service)
        if arrays is None:
            arrays = raw[r.service] = {
                "requests": np.zeros(width), "errors": np.zeros(width), "log_errors": np.zeros(width),
                "p50": np.full(width, np.nan), "p95": np.full(width, np.nan), "p99": np.full(width, np.nan),
                "seen": np.zeros(width, dtype=bool),
            }
        arrays["seen"][idx] = True
        arrays["requests"][idx], arrays["errors"][idx], arrays["log_errors"][idx] = r.request_count, r.error_count, r.log_error_count
        for name, value in (("p50", r.p50_ms), ("p95", r.p95_ms), ("p99", r.p99_ms)):
            if value is not None:
                arrays[name][idx] = value
    windows = {}
    for service, a in raw.items():
        first = int(np.argmax(a["seen"]))
        windows[service] = ServiceWindow(first, *(a[k][first:] for k in ("requests", "errors", "p50", "p95", "p99", "log_errors")))
    return width, windows


def load_metric_windows(db: Session, env_id: uuid.UUID, start: datetime, end: datetime, bucket_seconds: int) -> dict[tuple[str, str], np.ndarray]:
    """Per (service, metric name) series aggregated across attribute sets, NaN where missing."""
    width = int((end - start).total_seconds() // bucket_seconds) + 1
    rows = db.execute(
        text(
            "SELECT s.service, s.name, r.bucket, "
            "       CASE WHEN bool_or(s.kind = 'sum' AND s.monotonic) THEN sum(r.value) ELSE avg(r.value) END AS value "
            "FROM metric_rollups r JOIN metric_series s ON s.id = r.series_id "
            "WHERE r.env_id = :env AND r.bucket >= :start AND r.bucket <= :end "
            "GROUP BY s.service, s.name, r.bucket"
        ),
        {"env": env_id, "start": start, "end": end},
    )
    series: dict[tuple[str, str], np.ndarray] = {}
    for r in rows:
        key = (r.service, r.name)
        if key not in series:
            if len(series) >= MAX_METRIC_SIGNALS or not WATCHED_METRIC.search(r.name) or REDUNDANT_METRIC.search(r.name):
                continue
            series[key] = np.full(width, np.nan)
        series[key][int((r.bucket - start).total_seconds() // bucket_seconds)] = r.value
    return series


# -------------------------------------------------------------- detectors
def detect_service(service: str, w: ServiceWindow, env: EnvRef, open_since: dict[str, int], bucket_seconds: int) -> tuple[list[Finding], set[str]]:
    """Run the statistical detectors for one service. Returns (findings, still-elevated signals)."""
    p, min_base, sens = settings.anomaly_persistence_buckets, settings.min_baseline_buckets, env.sensitivity
    findings: list[Finding] = []
    elevated: set[str] = set()

    def since(signal: str) -> int | None:
        start = open_since.get(fingerprint(service, signal))
        return None if start is None else max(start - w.first, 0)

    def detector_name(ev: bl.Evaluation) -> str:
        return "cold_start_threshold" if ev.cold_start else "robust_zscore"

    traffic, tev = bl.traffic_change(w.requests, persistence=p, min_baseline=min_base, sensitivity=sens)
    if traffic == "drop":
        findings.append(Finding(
            service, "traffic_drop", "traffic", "high", 0.8, value=tev.value, baseline=tev.baseline, deviation=tev.z,
            details={"description": "Request volume fell to near zero from a steady baseline; the service may be unavailable.",
                     "unit": "requests/bucket"},
        ))
    elif traffic == "spike":
        findings.append(Finding(
            service, "traffic_spike", "traffic", "low", bl.score_from_z(tev.z, 5.0), kind="traffic_spike",
            value=tev.value, baseline=tev.baseline, deviation=tev.z, details={"unit": "requests/bucket"},
        ))
    elif tev.elevated:
        elevated.add("traffic_drop")

    rate = w.error_rate()
    spec = bl.SIGNALS["error_rate"]
    ev = bl.evaluate(rate, spec, persistence=p, min_baseline=min_base, sensitivity=sens, exclude_from=since("error_rate"))
    if ev.firing and float(np.min(w.errors[-p:])) >= 2:
        findings.append(Finding(
            service, "error_rate", detector_name(ev), bl.error_severity(ev.value), max(bl.score_from_z(ev.z, spec.z_threshold), min(1.0, ev.value * 1.5)),
            value=ev.value, baseline=ev.baseline, deviation=ev.z,
            details={"unit": "ratio", "errors": int(w.errors[-1]), "requests": int(w.requests[-1]), "cold_start": ev.cold_start},
        ))
    elif ev.elevated:
        elevated.add("error_rate")

    spec = bl.SIGNALS["latency_p95"]
    ev = bl.evaluate(w.p95, spec, persistence=p, min_baseline=min_base, sensitivity=sens, exclude_from=since("latency_p95"))
    if ev.firing:
        severity = bl.ratio_severity(ev.value, ev.baseline) if not ev.cold_start else "medium"
        errors_firing = any(f.signal == "error_rate" for f in findings)
        under_load = traffic == "spike" and not errors_firing
        findings.append(Finding(
            service, "latency_p95", detector_name(ev), _lower(severity) if under_load else severity, bl.score_from_z(ev.z, spec.z_threshold),
            # Slower responses during a traffic surge with no errors look like load, not a fault.
            kind="traffic_spike" if under_load else "failure",
            value=ev.value, baseline=ev.baseline, deviation=ev.z, details={"unit": "ms", "under_load": under_load, "cold_start": ev.cold_start},
        ))
    elif ev.elevated:
        elevated.add("latency_p95")

    spec = bl.SIGNALS["log_error_rate"]
    ev = bl.evaluate(w.log_errors, spec, persistence=p, min_baseline=min_base, sensitivity=sens, exclude_from=since("log_error_rate"))
    if ev.firing:
        findings.append(Finding(
            service, "log_error_rate", detector_name(ev), "medium", bl.score_from_z(ev.z, spec.z_threshold),
            value=ev.value, baseline=ev.baseline, deviation=ev.z, details={"unit": "error logs/bucket"},
        ))
    elif ev.elevated:
        elevated.add("log_error_rate")
    return findings, elevated


def detect_multivariate(db: Session, service: str, w: ServiceWindow, env: EnvRef, bucket_seconds: int) -> Finding | None:
    """Isolation Forest check, used only when a production model exists for the service."""
    p = settings.anomaly_persistence_buckets
    loaded = registry.load_production(db, iforest.KIND, env.env_id, service)
    if loaded is None or w.requests.size < p or float(np.min(w.requests[-p:])) <= 0:
        return None
    version, artifact = loaded
    features = iforest.build_features(w.requests[-p:], w.errors[-p:], w.p50[-p:], w.p95[-p:], w.log_errors[-p:], bucket_seconds)
    scores, scaled = iforest.score(artifact, features)
    threshold = artifact.threshold / max(env.sensitivity, 0.1)
    bad = scaled[-1, 1:]  # error rate, latencies, log errors: only increases matter
    if not bool(np.all(scores < threshold)) or float(np.max(bad)) < 2.0:
        return None
    top = sorted(zip(iforest.FEATURES, scaled[-1].tolist(), strict=True), key=lambda kv: -abs(kv[1]))[:3]
    return Finding(
        service, "multivariate", "isolation_forest", "medium" if float(np.max(bad)) >= 4 else "low",
        float(min(1.0, max(0.0, (threshold - scores[-1]) * 4 + 0.3))), model_version=version,
        value=float(scores[-1]), baseline=float(threshold), deviation=float(np.max(bad)),
        details={"description": "Unusual combination of request rate, errors and latency for this service.",
                 "top_features": [{"feature": name, "scaled_deviation": round(z, 2)} for name, z in top]},
    )


def detect_metrics(series: dict[tuple[str, str], np.ndarray], env: EnvRef, open_since: dict[str, int]) -> tuple[list[Finding], set[tuple[str, str]]]:
    p, spec = settings.anomaly_persistence_buckets, bl.SIGNALS["metric"]
    findings, elevated = [], set()
    for (service, name), values in series.items():
        signal = f"metric:{name}"
        seen = np.flatnonzero(np.isfinite(values))
        if seen.size == 0:
            continue
        values = values[seen[0] :]
        start = open_since.get(fingerprint(service, signal))
        ev = bl.evaluate(values, spec, persistence=p, min_baseline=settings.min_baseline_buckets, sensitivity=env.sensitivity,
                         exclude_from=None if start is None else max(start - int(seen[0]), 0))
        if ev.firing:
            findings.append(Finding(
                # Supporting signals never outrank the service-level signals they accompany.
                service, signal, "robust_zscore", "medium" if ev.baseline and ev.value >= ev.baseline * 3 else "low",
                bl.score_from_z(ev.z, spec.z_threshold), value=ev.value, baseline=ev.baseline, deviation=ev.z, details={"metric": name},
            ))
        elif ev.elevated:
            elevated.add((service, signal))
    return findings, elevated


def detect_alert_rules(db: Session, env: EnvRef, windows: dict[str, ServiceWindow], metrics: dict[tuple[str, str], np.ndarray], bucket_seconds: int) -> tuple[list[Finding], set[tuple[str, str]]]:
    rules = db.scalars(
        select(AlertRule).where(
            AlertRule.project_id == env.project_id, AlertRule.enabled, (AlertRule.env_id.is_(None)) | (AlertRule.env_id == env.env_id)
        )
    ).all()
    findings, elevated = [], set()
    for rule in rules:
        for service, w in windows.items():
            if rule.service and rule.service != service:
                continue
            if rule.signal.startswith("metric:"):
                values = metrics.get((service, rule.signal[7:]))
            else:
                values = {
                    "error_rate": w.error_rate(), "latency_p50": w.p50, "latency_p95": w.p95, "latency_p99": w.p99,
                    "request_rate": w.requests / bucket_seconds, "log_error_rate": w.log_errors / bucket_seconds,
                }.get(rule.signal)
            if values is None or values.size < rule.for_buckets:
                continue
            recent = values[-rule.for_buckets :]
            breach = (recent > rule.threshold) if rule.comparator == "gt" else (recent < rule.threshold)
            signal = f"rule:{rule.id}"
            if bool(np.all(np.isfinite(recent))) and bool(np.all(breach)):
                findings.append(Finding(
                    service, signal, "alert_rule", rule.severity, 0.7, model_version="alert-rule",
                    value=float(recent[-1]), baseline=rule.threshold,
                    details={"rule_id": str(rule.id), "rule_name": rule.name, "signal": rule.signal, "comparator": rule.comparator},
                ))
            elif np.isfinite(recent[-1]) and bool(breach[-1]):
                elevated.add((service, signal))
    return findings, elevated


def detect_new_signatures(db: Session, env: EnvRef, windows: dict[str, ServiceWindow], bucket: datetime, bucket_seconds: int) -> list[Finding]:
    """An error message template never seen before that suddenly repeats."""
    p = settings.anomaly_persistence_buckets
    since = bucket - timedelta(seconds=bucket_seconds * (p - 1))
    until = bucket + timedelta(seconds=bucket_seconds)
    rows = db.execute(
        select(LogSignature).where(
            LogSignature.env_id == env.env_id, LogSignature.first_seen_at >= since, LogSignature.first_seen_at < until,
            LogSignature.severity.in_(("ERROR", "FATAL")),
        ).limit(50)
    ).scalars().all()
    findings = []
    for sig in rows:
        w = windows.get(sig.service)
        # Only meaningful once the service has history; otherwise every message is "new".
        if w is None or w.requests.size < settings.min_baseline_buckets:
            continue
        count = db.execute(
            text("SELECT count(*) FROM logs WHERE env_id = :env AND signature_hash = :h AND ts >= :since AND ts < :until"),
            {"env": env.env_id, "h": sig.signature_hash, "since": since, "until": until},
        ).scalar()
        if count >= 5:
            findings.append(Finding(
                sig.service, f"log_signature:{sig.signature_hash}", "new_error_signature", "medium", 0.6, model_version="signature-v1",
                value=float(count), baseline=0.0, details={"template": sig.template, "sample": sig.sample[:500], "count": int(count)},
                started_at=sig.first_seen_at,
            ))
    return findings


def _mark_starved(db: Session, env: EnvRef, findings: list[Finding], bucket: datetime, bucket_seconds: int) -> None:
    """Reclassify traffic drops caused by failing callers.

    When an upstream service fails early in a request, the services it would have
    called next simply stop receiving traffic. That is a consequence, not a fault
    of the quiet service - unless its callers' requests to it are the ones failing.
    """
    drops = [f for f in findings if f.signal == "traffic_drop"]
    if not drops:
        return
    end = bucket + timedelta(seconds=bucket_seconds)
    graph = load_graph(db, env.env_id, bucket - timedelta(hours=1), end)
    erroring = {f.service for f in findings if f.signal == "error_rate"}
    since = bucket - timedelta(seconds=bucket_seconds * (settings.anomaly_persistence_buckets - 1))
    for f in drops:
        failing_callers = graph.callers.get(f.service, set()) & erroring
        if not failing_callers:
            continue
        failed_calls = db.execute(
            text(
                "SELECT count(*) FROM spans WHERE env_id = :env AND kind = 3 AND is_error AND start_time >= :since AND start_time < :end "
                "AND service = ANY(:callers) AND split_part(coalesce(attributes->>'peer.service', attributes->>'server.address', "
                "attributes->>'net.peer.name', attributes->>'http.host', ''), ':', 1) = :target"
            ),
            {"env": env.env_id, "since": since, "end": end, "callers": sorted(failing_callers), "target": f.service},
        ).scalar()
        if not failed_calls:
            f.kind, f.severity = "upstream_starved", "low"
            f.details = {**f.details, "description": f"Traffic stopped because callers ({', '.join(sorted(failing_callers))}) are failing before reaching this service."}


# ------------------------------------------------------------- reconcile
def _muted(db: Session, env_id: uuid.UUID, now: datetime) -> set[str]:
    """Fingerprints an engineer marked as false positives and muted."""
    rows = db.execute(
        text("SELECT fingerprint FROM anomalies WHERE env_id = :env AND suppressed AND (details->>'muted_until')::timestamptz > :now"),
        {"env": env_id, "now": now},
    )
    return set(rows.scalars())


def reconcile(db: Session, env: EnvRef, bucket: datetime, bucket_seconds: int, findings: list[Finding], elevated: set[tuple[str, str]]) -> DetectionResult:
    result = DetectionResult()
    bucket_end = bucket + timedelta(seconds=bucket_seconds)
    open_rows = {a.fingerprint: a for a in db.scalars(select(Anomaly).where(Anomaly.env_id == env.env_id, Anomaly.ended_at.is_(None)))}
    muted = _muted(db, env.env_id, bucket_end)
    firing = set()
    for f in findings:
        fp = f.fingerprint
        if fp in muted:
            continue
        firing.add(fp)
        existing = open_rows.get(fp)
        if existing is None:
            started = f.started_at or bucket - timedelta(seconds=bucket_seconds * (settings.anomaly_persistence_buckets - 1))
            anomaly_id = db.execute(
                insert(Anomaly).values(
                    org_id=env.org_id, project_id=env.project_id, env_id=env.env_id, service=f.service, signal=f.signal,
                    fingerprint=fp, detector=f.detector, model_version=f.model_version, kind=f.kind, severity=f.severity,
                    score=f.score, value=f.value, baseline=f.baseline, deviation=f.deviation, details=f.details,
                    bucket_count=settings.anomaly_persistence_buckets, started_at=started, last_seen_at=bucket_end,
                ).on_conflict_do_nothing().returning(Anomaly.id)
            ).scalar()
            if anomaly_id:
                result.opened.append(db.get(Anomaly, anomaly_id))
                ANOMALIES_OPENED.labels(f.detector).inc()
        else:
            existing.last_seen_at = max(existing.last_seen_at, bucket_end)
            existing.bucket_count = max(existing.bucket_count, round((existing.last_seen_at - existing.started_at).total_seconds() / bucket_seconds))
            existing.value, existing.deviation = f.value, f.deviation
            existing.score = max(existing.score, f.score)
            if SEVERITY_RANK[f.severity] > SEVERITY_RANK[existing.severity]:
                existing.severity = f.severity
            if existing.kind != "failure" and f.kind == "failure":
                existing.kind = "failure"
            existing.details = {**existing.details, **f.details}
            result.updated.append(existing)

    cooldown = timedelta(seconds=bucket_seconds * env.cooldown_buckets)
    for fp, anomaly in open_rows.items():
        if fp in firing:
            continue
        if (anomaly.service, anomaly.signal) in elevated:
            anomaly.last_seen_at = max(anomaly.last_seen_at, bucket_end)  # hysteresis: recovering, not recovered
        elif bucket_end - anomaly.last_seen_at >= cooldown:
            anomaly.ended_at = anomaly.last_seen_at
            result.closed.append(anomaly)
    db.flush()
    return result


def detect_environment(db: Session, env: EnvRef, bucket: datetime, bucket_seconds: int) -> DetectionResult:
    """Evaluate every detector for `bucket` (a closed bucket start) and persist the outcome."""
    start = bucket - timedelta(seconds=bucket_seconds * (settings.baseline_buckets + settings.anomaly_persistence_buckets - 1))
    width, windows = load_window(db, env.env_id, start, bucket, bucket_seconds)
    metric_series = load_metric_windows(db, env.env_id, start, bucket, bucket_seconds)

    open_anomalies = db.scalars(select(Anomaly).where(Anomaly.env_id == env.env_id, Anomaly.ended_at.is_(None))).all()
    open_since = {a.fingerprint: max(0, int((a.started_at - start).total_seconds() // bucket_seconds)) for a in open_anomalies}
    findings: list[Finding] = []
    elevated: set[tuple[str, str]] = set()
    for service, w in windows.items():
        service_findings, service_elevated = detect_service(service, w, env, open_since, bucket_seconds)
        if not any(is_primary(f.signal) and f.kind == "failure" for f in service_findings):
            multivariate = detect_multivariate(db, service, w, env, bucket_seconds)
            if multivariate:
                service_findings.append(multivariate)
        else:
            elevated.add((service, "multivariate"))
        findings.extend(service_findings)
        elevated.update((service, signal) for signal in service_elevated)

    _mark_starved(db, env, findings, bucket, bucket_seconds)
    metric_findings, metric_elevated = detect_metrics(metric_series, env, open_since)
    surging = {f.service for f in findings if f.signal == "traffic_spike"}
    failing = {f.service for f in findings if f.kind == "failure"}
    for f in metric_findings:
        # Resource metrics rising with traffic, on a service that is otherwise healthy, are load.
        if f.service in surging and f.service not in failing:
            f.kind, f.details = "traffic_spike", {**f.details, "under_load": True}
    rule_findings, rule_elevated = detect_alert_rules(db, env, windows, metric_series, bucket_seconds)
    findings += metric_findings + rule_findings + detect_new_signatures(db, env, windows, bucket, bucket_seconds)
    elevated |= metric_elevated | rule_elevated
    # A new-signature anomaly stays open while its service keeps logging errors.
    for anomaly in open_anomalies:
        w = windows.get(anomaly.service)
        if anomaly.signal.startswith("log_signature:") and w is not None and w.log_errors.size and w.log_errors[-1] > 0:
            elevated.add((anomaly.service, anomaly.signal))
    return reconcile(db, env, bucket, bucket_seconds, findings, elevated)
