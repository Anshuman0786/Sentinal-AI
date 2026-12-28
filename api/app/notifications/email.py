"""Transactional email through SMTP with a database outbox.

Development uses Mailpit (http://localhost:8025). Production points SMTP_* at a
real relay. With no SMTP_HOST configured, messages stay queued and are logged.
"""

import logging
import smtplib
from datetime import timedelta
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import EmailOutbox, utcnow

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 6


def queue_email(db: Session, to: str, subject: str, body: str) -> EmailOutbox:
    row = EmailOutbox(to_address=to, subject=subject, body=body, next_attempt_at=utcnow())
    db.add(row)
    return row


def send_smtp(to: str, subject: str, body: str) -> None:
    message = EmailMessage()
    message["From"] = settings.email_from
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
        if settings.smtp_starttls:
            smtp.starttls()
        if settings.smtp_username:
            smtp.login(settings.smtp_username, settings.smtp_password)
        smtp.send_message(message)


def flush_email_outbox(db: Session, limit: int = 20) -> int:
    """Send due emails. Rows are locked with SKIP LOCKED so workers do not double-send."""
    if not settings.smtp_host:
        return 0
    rows = db.scalars(
        select(EmailOutbox)
        .where(EmailOutbox.status == "pending", EmailOutbox.next_attempt_at <= utcnow())
        .order_by(EmailOutbox.created_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    sent = 0
    for row in rows:
        row.attempts += 1
        try:
            send_smtp(row.to_address, row.subject, row.body)
            row.status = "sent"
            sent += 1
        except (OSError, smtplib.SMTPException) as exc:
            row.last_error = str(exc)[:500]
            row.status = "dead" if row.attempts >= MAX_ATTEMPTS else "pending"
            row.next_attempt_at = utcnow() + timedelta(seconds=30 * 2**row.attempts)
            logger.warning("email delivery failed", extra={"attempt": row.attempts, "error": row.last_error})
    db.commit()
    return sent
