"""Investigation orchestration.

A deterministic report is produced for every analysis. When an LLM provider is
configured and the organization has quota, a second pass asks the model for a
report over the same evidence; it replaces the deterministic one only if it
passes schema and grounding validation.
"""

import logging
import time
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.billing import usage
from app.billing.plans import effective_plan
from app.config import settings
from app.investigation import deterministic
from app.investigation.llm import LLMError, Provider
from app.investigation.schema import ReportBody, ValidationResult, validate_grounding
from app.models import Evidence, Incident, InvestigationReport, RootCauseCandidate
from app.observability import INVESTIGATIONS

logger = logging.getLogger(__name__)
LLM_SETTLE_SECONDS = 120  # wait for the incident (and its settle re-analysis) to stop changing before spending tokens
SCORE_NOTE = "Ranking scores order candidates by supporting evidence. They are not calibrated probabilities."


def _escape(value: str) -> str:
    """Keep untrusted telemetry text from closing or opening prompt sections."""
    return value.replace("<", "‹").replace(">", "›")


def build_prompt(incident: Incident, candidates: list[RootCauseCandidate], evidence: list[Evidence], uncertainty: list[str]) -> str:
    lines = [
        "<incident>",
        f"title: {_escape(incident.title)}",
        f"severity: {incident.severity}",
        f"status: {incident.status}",
        f"started_at: {incident.started_at.isoformat()}",
        f"affected_services: {', '.join(incident.affected_services)}",
        "</incident>",
        "<candidates>",
    ]
    for c in candidates:
        factors = "; ".join(f"{name}={f['value']}" for name, f in c.factors.items() if f.get("available"))
        lines.append(f"rank {c.rank}: service={c.service} category={c.category} ranking_score={c.score} likely_symptom={c.is_symptom} factors[{factors}] notes: {_escape(c.explanation)}")
    lines += ["</candidates>", "<ranking_uncertainty>", *[f"- {_escape(u)}" for u in uncertainty or ["none reported"]], "</ranking_uncertainty>", "<evidence>"]
    for e in evidence[: settings.llm_max_evidence_items]:
        lines.append(
            f'<item key="{e.key}" kind="{e.kind}" service="{_escape(e.service or "")}" time="{e.ts.isoformat() if e.ts else ""}">\n'
            f"{_escape(e.summary)}\n{_escape(e.snippet[:700])}\n</item>"
        )
    lines += ["</evidence>", "Write the investigation report for this incident."]
    return "\n".join(lines)


def _store(
    db: Session, incident: Incident, body: ReportBody, candidates: list[RootCauseCandidate], evidence: list[Evidence], *,
    generator: str, is_llm: bool, validation: dict, tokens: tuple[int, int] = (0, 0), latency_ms: int = 0,
) -> InvestigationReport:
    version = (db.scalar(select(func.max(InvestigationReport.version)).where(InvestigationReport.incident_id == incident.id)) or 0) + 1
    content = {
        **body.model_dump(),
        "severity": incident.severity,
        "affected_services": list(incident.affected_services),
        "analysis_version": incident.analysis_version,
        "score_note": SCORE_NOTE,
        "ranking": [{"rank": c.rank, "service": c.service, "category": c.category, "score": c.score, "is_symptom": c.is_symptom} for c in candidates],
        # Snapshot so the report stays readable after evidence is rebuilt by a later analysis.
        "evidence_index": {e.key: {"kind": e.kind, "service": e.service, "summary": e.summary, "ts": e.ts.isoformat() if e.ts else None} for e in evidence},
    }
    report = InvestigationReport(
        org_id=incident.org_id, incident_id=incident.id, version=version, generator=generator, is_llm=is_llm, content=content,
        validation=validation, input_tokens=tokens[0], output_tokens=tokens[1], latency_ms=latency_ms,
    )
    db.add(report)
    db.flush()
    return report


def generate_deterministic(
    db: Session, incident: Incident, candidates: list[RootCauseCandidate], evidence: list[Evidence], uncertainty: list[str], *, llm_configured: bool,
) -> InvestigationReport:
    started = time.perf_counter()
    body = deterministic.build(incident, candidates, evidence, uncertainty)
    body, check = validate_grounding(body, {e.key for e in evidence}, {c.service for c in candidates} | set(incident.affected_services))
    validation = {**check.model_dump(), "llm": "pending" if llm_configured else "disabled", "uncertainty": uncertainty}
    report = _store(db, incident, body, candidates, evidence, generator=deterministic.GENERATOR, is_llm=False, validation=validation,
                    latency_ms=int((time.perf_counter() - started) * 1000))
    INVESTIGATIONS.labels("deterministic", "ok").inc()
    return report


def pending_llm_reports(db: Session, now: datetime, limit: int = 3) -> list[InvestigationReport]:
    """Latest deterministic reports that are still waiting for an LLM pass on a settled incident."""
    latest = select(InvestigationReport.incident_id, func.max(InvestigationReport.version).label("v")).group_by(InvestigationReport.incident_id).subquery()
    return list(
        db.scalars(
            select(InvestigationReport)
            .join(latest, (latest.c.incident_id == InvestigationReport.incident_id) & (latest.c.v == InvestigationReport.version))
            .join(Incident, Incident.id == InvestigationReport.incident_id)
            .where(InvestigationReport.validation["llm"].astext == "pending", Incident.updated_at <= now - timedelta(seconds=LLM_SETTLE_SECONDS))
            .order_by(InvestigationReport.created_at)
            .limit(limit)
            .with_for_update(of=InvestigationReport, skip_locked=True)
        )
    )


def enhance_with_llm(db: Session, base: InvestigationReport, provider: Provider) -> InvestigationReport | None:
    """Run the LLM pass for a deterministic report. Returns the new report, or None if the base stands."""
    incident = db.get(Incident, base.incident_id)
    plan = effective_plan(db, incident.org_id)
    used = usage.month_total(db, incident.org_id, ("llm_investigations",))
    if plan.monthly_investigations is not None and used >= plan.monthly_investigations:
        base.validation = {**base.validation, "llm": f"skipped: monthly limit of {plan.monthly_investigations} AI investigations reached"}
        INVESTIGATIONS.labels(provider.name, "quota").inc()
        return None

    candidates, evidence = list(incident.candidates), list(incident.evidence)
    uncertainty = base.validation.get("uncertainty", [])
    started = time.perf_counter()
    try:
        result = provider.generate(build_prompt(incident, candidates, evidence, uncertainty))
    except LLMError as exc:
        base.validation = {**base.validation, "llm": f"failed: {exc}"}
        INVESTIGATIONS.labels(provider.name, "error").inc()
        logger.warning("LLM investigation failed; deterministic report stands", extra={"incident": str(incident.id), "error": str(exc)})
        return None
    latency_ms = int((time.perf_counter() - started) * 1000)
    usage.add(db, incident.org_id, incident.project_id, "llm_investigations", 1)
    usage.add(db, incident.org_id, incident.project_id, "llm_input_tokens", result.input_tokens)
    usage.add(db, incident.org_id, incident.project_id, "llm_output_tokens", result.output_tokens)

    body, check = validate_grounding(result.body, {e.key for e in evidence}, {c.service for c in candidates} | set(incident.affected_services))
    if not check.accepted:
        base.validation = {**base.validation, "llm": f"rejected: {check.reason}", "llm_invalid_citations": check.invalid_citations[:20]}
        INVESTIGATIONS.labels(provider.name, "rejected").inc()
        logger.warning("LLM report failed grounding validation", extra={"incident": str(incident.id), "reason": check.reason})
        return None
    # The ranker's own uncertainty always survives; a model may add to it but not remove it.
    body.uncertainty = list(dict.fromkeys(uncertainty + body.uncertainty))[:8]
    if incident.root_cause_uncertain:
        body.probable_root_cause.uncertain = True
    base.validation = {**base.validation, "llm": "superseded"}
    report = _store(
        db, incident, body, candidates, evidence, generator=f"{provider.name}:{result.model}", is_llm=True,
        validation={**check.model_dump(), "llm": "done", "uncertainty": uncertainty},
        tokens=(result.input_tokens, result.output_tokens), latency_ms=latency_ms,
    )
    INVESTIGATIONS.labels(provider.name, "ok").inc()
    return report


def validation_result(report: InvestigationReport) -> ValidationResult:
    return ValidationResult(**{k: v for k, v in report.validation.items() if k in ValidationResult.model_fields})
