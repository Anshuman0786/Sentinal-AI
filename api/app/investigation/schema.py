"""Structured investigation report and its validation rules."""

import re
from typing import Literal

from pydantic import BaseModel, Field

EVIDENCE_KEY = re.compile(r"^E\d{1,3}$")


class Statement(BaseModel):
    """A factual claim and the evidence keys that support it."""

    text: str = Field(max_length=1200)
    evidence: list[str] = Field(default_factory=list, max_length=12)


class TimelineEntry(BaseModel):
    time: str = Field(description="ISO-8601 timestamp taken from the evidence", max_length=40)
    event: str = Field(max_length=600)
    evidence: list[str] = Field(default_factory=list, max_length=8)


class RootCause(BaseModel):
    service: str | None = Field(default=None, max_length=160)
    category: Literal["deployment", "database", "network", "resource", "dependency", "unknown"] = "unknown"
    statement: str = Field(max_length=1500)
    evidence: list[str] = Field(default_factory=list, max_length=12)
    uncertain: bool = True


class Alternative(BaseModel):
    service: str = Field(max_length=160)
    statement: str = Field(max_length=800)
    why_less_likely: str = Field(max_length=800)
    evidence: list[str] = Field(default_factory=list, max_length=8)


class Mitigation(BaseModel):
    action: str = Field(max_length=600)
    rationale: str = Field(max_length=800)
    evidence: list[str] = Field(default_factory=list, max_length=8)
    # Anything that changes production state must be approved and carried out by a person.
    requires_approval: bool = True


class ReportBody(BaseModel):
    """What a generator (deterministic or LLM) produces."""

    incident_summary: str = Field(max_length=2500)
    symptoms: list[Statement] = Field(max_length=12)
    timeline: list[TimelineEntry] = Field(max_length=20)
    probable_root_cause: RootCause
    alternatives: list[Alternative] = Field(default_factory=list, max_length=5)
    uncertainty: list[str] = Field(default_factory=list, max_length=8)
    mitigations: list[Mitigation] = Field(default_factory=list, max_length=8)
    verification: list[str] = Field(default_factory=list, max_length=8)


class ValidationResult(BaseModel):
    cited: int = 0
    invalid_citations: list[str] = Field(default_factory=list)
    uncited_claims_removed: int = 0
    unknown_services: list[str] = Field(default_factory=list)
    accepted: bool = True
    reason: str = ""


def validate_grounding(body: ReportBody, valid_keys: set[str], known_services: set[str]) -> tuple[ReportBody, ValidationResult]:
    """Enforce that claims cite supplied evidence.

    * citations that do not exist are stripped and recorded,
    * symptom / timeline / alternative entries left with no valid citation are removed,
    * a root-cause statement naming a service with no valid citation, or naming a
      service that is not part of the incident, causes the whole report to be rejected.
    """
    result = ValidationResult()

    def clean(keys: list[str]) -> list[str]:
        kept = []
        for key in keys:
            key = key.strip().upper()
            if key in valid_keys:
                if key not in kept:
                    kept.append(key)
            else:
                result.invalid_citations.append(key[:16])
        result.cited += len(kept)
        return kept

    def keep_cited(entries):
        out = []
        for entry in entries:
            entry.evidence = clean(entry.evidence)
            if entry.evidence:
                out.append(entry)
            else:
                result.uncited_claims_removed += 1
        return out

    body.symptoms = keep_cited(body.symptoms)
    body.timeline = keep_cited(body.timeline)
    body.alternatives = keep_cited(body.alternatives)
    for mitigation in body.mitigations:
        mitigation.evidence = clean(mitigation.evidence)
        mitigation.requires_approval = True  # never trust a generator to waive human approval
    root = body.probable_root_cause
    root.evidence = clean(root.evidence)

    named = [s for s in [root.service] + [a.service for a in body.alternatives] if s]
    result.unknown_services = sorted({s for s in named if s not in known_services})
    if root.service and not root.evidence:
        result.accepted, result.reason = False, "root cause statement cites no valid evidence"
    elif root.service and root.service not in known_services:
        result.accepted, result.reason = False, f"root cause names a service that is not part of the incident: {root.service[:60]}"
    elif not body.symptoms:
        result.accepted, result.reason = False, "no symptom is supported by valid evidence"
    body.alternatives = [a for a in body.alternatives if a.service in known_services]
    return body, result
