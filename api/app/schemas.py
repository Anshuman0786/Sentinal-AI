"""Pydantic request and response schemas aligned with docs/data-contracts.md."""

from datetime import datetime
from typing import Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field


# --- Auth ---
class LoginRequest(BaseModel):
    username: str
    password: str


class UserInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    username: str
    role: Literal["admin", "engineer", "viewer"]
    full_name: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserInfo


# --- Evidence & Root Causes ---
class EvidenceItem(BaseModel):
    id: str
    type: Literal["log", "metric", "trace", "deployment"]
    source_service: str
    timestamp: str
    summary: str
    snippet: str
    metadata: dict = Field(default_factory=dict)


class RootCauseOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    incident_id: str
    rank: int
    title: str
    service: str
    confidence: float
    category: Literal["database", "deployment", "network", "resource", "unknown"]
    description: str
    evidence: list[EvidenceItem]


# --- Report ---
class TimelineEvent(BaseModel):
    timestamp: str
    event: str
    service: str | None = None


class ReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    incident_id: str
    summary: str
    impact: str
    timeline: list[TimelineEvent]
    recommended_actions: list[str]
    generated_by: str
    created_at: datetime


# --- Feedback ---
class FeedbackCreate(BaseModel):
    incident_id: str
    root_cause_id: str | None = None
    verdict: Literal["correct", "incorrect", "uncertain"]
    comment: str | None = None


class FeedbackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    incident_id: str
    root_cause_id: str | None = None
    user_id: str
    username: str | None = None
    verdict: Literal["correct", "incorrect", "uncertain"]
    comment: str | None = None
    created_at: datetime


# --- Incidents ---
class IncidentSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    summary: str
    severity: Literal["critical", "high", "medium", "low"]
    status: Literal["open", "investigating", "resolved"]
    affected_services: list[str]
    started_at: datetime
    resolved_at: datetime | None = None
    created_at: datetime


class IncidentDetail(IncidentSummary):
    root_causes: list[RootCauseOut] = Field(default_factory=list)
    report: ReportOut | None = None
    feedback: list[FeedbackOut] = Field(
        default_factory=list,
        validation_alias=AliasChoices("feedback", "feedback_items"),
    )
