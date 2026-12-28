"""Authentication, session and account-lifecycle behaviour."""

from sqlalchemy import select

from app.models import AuditLog, EmailOutbox, Session, User
from tests.conftest import Account

REG = {"email": "a@example.com", "password": "correct-horse-battery", "full_name": "Ada", "organization_name": "Acme"}


def _link_token(db, subject_part: str) -> str:
    mail = db.scalars(select(EmailOutbox).where(EmailOutbox.subject.contains(subject_part)).order_by(EmailOutbox.created_at.desc())).first()
    assert mail is not None, f"no email with subject containing {subject_part!r}"
    return mail.body.split("token=")[1].split()[0]


def test_register_creates_user_org_and_owner_membership(client, db):
    r = client.post("/api/v1/auth/register", json=REG)
    assert r.status_code == 201
    body = r.json()
    assert body["user"]["email"] == "a@example.com" and body["user"]["email_verified"] is False
    assert body["memberships"][0]["role"] == "owner" and body["memberships"][0]["org_name"] == "Acme"
    assert body["token"] is None, "browser flow must not expose the session token to scripts"
    cookie = r.headers["set-cookie"].lower()
    assert "sentinel_session=" in cookie and "httponly" in cookie and "samesite=lax" in cookie


def test_password_is_hashed_with_argon2_and_never_returned(client, db):
    r = client.post("/api/v1/auth/register", json=REG)
    assert "password" not in r.text
    user = db.scalar(select(User))
    assert user.password_hash.startswith("$argon2id$") and REG["password"] not in user.password_hash


def test_session_token_is_stored_only_as_hash(client, db):
    token = client.post("/api/v1/auth/register", json={**REG, "issue_token": True}).json()["token"]
    stored = db.scalar(select(Session))
    assert token not in (stored.token_hash, stored.csrf_token) and len(stored.token_hash) == 64


def test_weak_and_duplicate_registration_rejected(client):
    assert client.post("/api/v1/auth/register", json={**REG, "password": "short"}).status_code == 422
    assert client.post("/api/v1/auth/register", json={**REG, "email": "not-an-email"}).status_code == 422
    assert client.post("/api/v1/auth/register", json=REG).status_code == 201
    assert client.post("/api/v1/auth/register", json={**REG, "email": "A@Example.com"}).status_code == 409


def test_login_wrong_password_and_unknown_user_look_identical(client, db):
    client.post("/api/v1/auth/register", json=REG)
    bad = client.post("/api/v1/auth/login", json={"email": REG["email"], "password": "wrong-password-1"})
    unknown = client.post("/api/v1/auth/login", json={"email": "nobody@example.com", "password": "wrong-password-1"})
    assert bad.status_code == unknown.status_code == 401 and bad.json() == unknown.json()
    assert db.scalar(select(AuditLog).where(AuditLog.action == "login.failed")) is not None


def test_protected_endpoints_require_authentication(client):
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/orgs").status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Bearer nonsense"}).status_code == 401


def test_cookie_session_requires_csrf_token_for_unsafe_methods(client):
    body = client.post("/api/v1/auth/register", json=REG).json()
    assert client.get("/api/v1/auth/me").status_code == 200  # safe method, cookie only
    assert client.post("/api/v1/orgs", json={"name": "Second"}).status_code == 403
    assert client.post("/api/v1/orgs", json={"name": "Second"}, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    ok = client.post("/api/v1/orgs", json={"name": "Second"}, headers={"X-CSRF-Token": body["csrf_token"]})
    assert ok.status_code == 201


def test_logout_revokes_session(client):
    acct = Account(client)
    assert acct.get("/auth/me").status_code == 200
    assert acct.post("/auth/logout").status_code == 204
    assert acct.get("/auth/me").status_code == 401


def test_expired_and_idle_sessions_are_rejected(client, db):
    from datetime import timedelta

    from app.models import utcnow

    acct = Account(client)
    session = db.scalar(select(Session))
    session.last_seen_at = utcnow() - timedelta(days=2)  # idle timeout
    db.commit()
    assert acct.get("/auth/me").status_code == 401
    session.last_seen_at = utcnow()
    session.expires_at = utcnow() - timedelta(seconds=1)  # absolute expiry
    db.commit()
    assert acct.get("/auth/me").status_code == 401


def test_revoke_other_sessions_keeps_current(client):
    acct = Account(client)
    second = client.post("/api/v1/auth/login", json={"email": acct.email, "password": acct.password, "issue_token": True}).json()["token"]
    assert len(acct.get("/auth/sessions").json()) == 2
    assert acct.post("/auth/sessions/revoke-others").status_code == 204
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {second}"}).status_code == 401
    assert acct.get("/auth/me").status_code == 200


def test_email_verification_flow(client, db):
    acct = Account(client)
    token = _link_token(db, "Verify")
    assert client.post("/api/v1/auth/verify-email", json={"token": token}).status_code == 204
    assert acct.get("/auth/me").json()["user"]["email_verified"] is True
    assert client.post("/api/v1/auth/verify-email", json={"token": token}).status_code == 400, "tokens are single-use"


def test_password_reset_flow_revokes_sessions_and_is_single_use(client, db):
    acct = Account(client)
    assert client.post("/api/v1/auth/forgot-password", json={"email": acct.email}).status_code == 204
    assert client.post("/api/v1/auth/forgot-password", json={"email": "ghost@example.com"}).status_code == 204
    token = _link_token(db, "Reset")
    assert client.post("/api/v1/auth/reset-password", json={"token": token, "password": "weak"}).status_code == 422
    assert client.post("/api/v1/auth/reset-password", json={"token": token, "password": "a-brand-new-passphrase"}).status_code == 204
    assert acct.get("/auth/me").status_code == 401, "existing sessions are revoked on reset"
    assert client.post("/api/v1/auth/reset-password", json={"token": token, "password": "another-passphrase-1"}).status_code == 400
    assert client.post("/api/v1/auth/login", json={"email": acct.email, "password": acct.password}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": acct.email, "password": "a-brand-new-passphrase"}).status_code == 200


def test_login_is_rate_limited(client):
    Account(client, email="victim@example.com")
    codes = [client.post("/api/v1/auth/login", json={"email": "victim@example.com", "password": f"guess-number-{i}"}).status_code for i in range(14)]
    assert 429 in codes and codes[0] == 401
    blocked = client.post("/api/v1/auth/login", json={"email": "victim@example.com", "password": "correct-horse-battery"})
    assert blocked.status_code == 429 and "retry-after" in blocked.headers


def test_change_password_requires_current_password(client):
    acct = Account(client)
    assert acct.post("/auth/change-password", {"current_password": "nope", "new_password": "a-brand-new-passphrase"}).status_code == 403
    assert acct.post("/auth/change-password", {"current_password": acct.password, "new_password": "a-brand-new-passphrase"}).status_code == 204


def test_security_headers_and_sanitized_errors(client):
    r = client.get("/api/v1/auth/me")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    assert "x-request-id" in r.headers and r.headers["cache-control"] == "no-store"
    bad = client.post("/api/v1/auth/login", json={"email": "x"})
    assert bad.status_code == 422 and "errors" in bad.json() and "input" not in bad.text
