"""Rule-based investigation report built directly from ranked candidates and evidence.

Always available, needs no model, and every sentence is derived from stored
data. It is labelled as non-LLM wherever it is shown.
"""

from app.investigation.schema import Alternative, Mitigation, ReportBody, RootCause, Statement, TimelineEntry
from app.models import Evidence, Incident, RootCauseCandidate

GENERATOR = "sentinel-deterministic-v1"

PLAYBOOK: dict[str, tuple[list[tuple[str, str]], list[str]]] = {
    "deployment": (
        [("Roll back {service} to the previous version, or disable the change behind its feature flag.", "A deployment or configuration change landed shortly before the incident began."),
         ("Compare the configuration and environment variables of the new release with the previous one.", "Regressions after a release are often missing or renamed configuration.")],
        ["Error rate and latency of {service} return to baseline after the rollback.", "The error message introduced with the release stops appearing in logs."],
    ),
    "database": (
        [("Inspect active and idle-in-transaction connections on the database behind {service} and terminate long-running queries that hold connections.", "Evidence points at connection or query pressure in the data tier."),
         ("Check the connection pool size and acquisition timeout of {service} against current load.", "Pool exhaustion produces timeouts in every caller."),
         ("Add or tighten timeouts and circuit breaking in services that call {service}.", "Callers are currently blocked by the failing dependency.")],
        ["Pool utilisation and query latency of {service} return to baseline.", "Upstream services stop reporting timeouts from {service}."],
    ),
    "network": (
        [("Verify that {service} is running and reachable from its callers (health endpoint, DNS, load balancer targets).", "Callers fail without receiving a response from the service."),
         ("Check for recent network policy, DNS or load balancer changes affecting {service}.", "Connection-level failures usually originate outside application code.")],
        ["Requests to {service} from its callers succeed again.", "Timeout and connection errors disappear from caller logs."],
    ),
    "resource": (
        [("Check CPU, memory and queue depth of {service} and scale it out or raise its limits if it is saturated.", "Resource metrics for the service deviated from baseline."),
         ("Look for a workload change (traffic mix, batch job, large payloads) that explains the extra resource use.", "Saturation is usually triggered by a change in demand.")],
        ["Resource utilisation of {service} returns to its normal range.", "Latency of {service} returns to baseline."],
    ),
    "dependency": (
        [("Check the status of the external dependency {service} and fail over or degrade gracefully if it is unavailable.", "Failures originate in calls to a dependency that is not instrumented."),
         ("Add timeouts, retries with backoff and a circuit breaker around calls to {service}.", "Callers are directly exposed to the dependency's failures.")],
        ["Calls to {service} succeed again.", "Caller error rates return to baseline."],
    ),
    "unknown": (
        [("Review the cited error logs and failing traces of {service} to identify the failing operation.", "The available evidence does not identify a specific failure mode."),
         ("Check for recent changes to {service} that were not reported as deployment events.", "Unreported changes are a common cause of unexplained regressions.")],
        ["Error rate and latency of the affected services return to baseline."],
    ),
}


def _keys(evidence: list[Evidence], *, service: str | None = None, kinds: tuple[str, ...] | None = None, limit: int = 4) -> list[str]:
    return [e.key for e in evidence if (service is None or e.service == service) and (kinds is None or e.kind in kinds)][:limit]


def build(incident: Incident, candidates: list[RootCauseCandidate], evidence: list[Evidence], uncertainty: list[str]) -> ReportBody:
    services = ", ".join(incident.affected_services) or "no services"
    top = candidates[0] if candidates else None

    symptoms = [Statement(text=e.summary, evidence=[e.key]) for e in evidence if e.kind == "metric"][:8]
    symptoms += [Statement(text=e.summary, evidence=[e.key]) for e in evidence if e.kind == "log"][:3]

    dated = sorted((e for e in evidence if e.ts is not None and e.kind in ("metric", "deployment", "log", "trace")), key=lambda e: e.ts)
    timeline = [TimelineEntry(time=e.ts.isoformat(), event=e.summary, evidence=[e.key]) for e in dated[:14]]

    if top is None:
        root = RootCause(statement="No root-cause candidate could be identified from the available telemetry.", uncertain=True)
    else:
        support = _keys(evidence, service=top.service, limit=6) or _keys(evidence, limit=2)
        if incident.root_cause_uncertain:
            statement = f"The most likely origin is {top.service}, but this is uncertain. {top.explanation}"
        else:
            statement = f"The incident most likely originates in {top.service} ({top.category}). {top.explanation}"
        root = RootCause(service=top.service, category=top.category, statement=statement, evidence=support, uncertain=incident.root_cause_uncertain)

    alternatives = []
    for c in candidates[1:4]:
        support = _keys(evidence, service=c.service, limit=4)
        if not support:
            continue
        why = (
            "It calls a service that is also failing, which makes it more likely a downstream symptom."
            if c.is_symptom else f"Its ranking score ({c.score:.2f}) is lower than that of {top.service} ({top.score:.2f})."
        )
        alternatives.append(Alternative(service=c.service, statement=c.explanation, why_less_likely=why, evidence=support))

    actions, checks = PLAYBOOK.get(top.category if top else "unknown", PLAYBOOK["unknown"])
    target = top.service if top else "the affected service"
    mitigations = [
        Mitigation(action=a.format(service=target), rationale=r, evidence=_keys(evidence, service=target, limit=2), requires_approval=True)
        for a, r in actions
    ]
    runbooks = [e for e in evidence if e.kind == "runbook"]
    if runbooks:
        mitigations.insert(0, Mitigation(action=f"Follow the {runbooks[0].summary.removeprefix('Runbook: ')} runbook.", rationale="A runbook stored for this organization matches the incident.", evidence=[runbooks[0].key]))

    cause = f" The probable origin is {top.service}." if top and not incident.root_cause_uncertain else " The root cause is not yet established." if top else ""
    summary = (
        f"{incident.severity.capitalize()}-severity incident affecting {services}, first detected at "
        f"{incident.started_at:%Y-%m-%d %H:%M:%S} UTC. {len(symptoms)} abnormal signals were recorded.{cause}"
    )
    return ReportBody(
        incident_summary=summary, symptoms=symptoms, timeline=timeline, probable_root_cause=root, alternatives=alternatives,
        uncertainty=uncertainty or [], mitigations=mitigations, verification=[c.format(service=target) for c in checks],
    )
