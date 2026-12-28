"""ORM models. Importing this package registers every table on `Base.metadata`.

High-volume telemetry tables (`spans`, `logs`, `metric_points`) are partitioned
and managed with SQL in `app.telemetry.schema`, not through the ORM.
"""

from app.models.base import (  # noqa: F401
    ENVIRONMENT_KINDS,
    EVENT_KINDS,
    INCIDENT_STATUSES,
    ROLE_RANK,
    ROLES,
    SEVERITIES,
    SEVERITY_RANK,
    utcnow,
)
from app.models.identity import AuditLog, AuthToken, Invitation, Membership, Organization, Session, User  # noqa: F401
from app.models.incidents import (  # noqa: F401
    Anomaly,
    Evidence,
    FaultLabel,
    Feedback,
    Incident,
    IncidentEvent,
    InvestigationReport,
    RootCauseCandidate,
    Runbook,
    SearchDocument,
)
from app.models.platform import (  # noqa: F401
    AlertRule,
    EmailOutbox,
    ModelVersion,
    Notification,
    NotificationChannel,
    NotificationDelivery,
    NotificationRule,
    Subscription,
    UsageRecord,
    WorkerHeartbeat,
)
from app.models.tenancy import (  # noqa: F401
    ApiKey,
    Environment,
    EnvironmentState,
    LogSignature,
    MetricRollup,
    MetricSeries,
    OperationalEvent,
    Project,
    Service,
    ServiceEdge,
    ServiceStat,
)
