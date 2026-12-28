"""Role enforcement and team management."""

from sqlalchemy import select

from app.models import EmailOutbox
from tests.conftest import Account


def _invite_and_join(owner, client, db, role):
    email = f"{role}-{len(db.scalars(select(EmailOutbox)).all())}@example.com"
    inv = owner.post(f"/orgs/{owner.org_id}/invitations", {"email": email, "role": role})
    assert inv.status_code == 201, inv.text
    token = inv.json()["accept_url"].split("token=")[1]
    r = client.post("/api/v1/auth/register", json={
        "email": email, "password": "correct-horse-battery", "full_name": role, "invitation_token": token, "issue_token": True,
    })
    assert r.status_code == 201, r.text
    member = Account.__new__(Account)
    member.client, member.email, member.password = client, email, "correct-horse-battery"
    member.token, member.user_id, member.org_id = r.json()["token"], r.json()["user"]["id"], owner.org_id
    member.headers = {"Authorization": f"Bearer {member.token}"}
    assert [m["role"] for m in r.json()["memberships"]] == [role]
    return member


def test_invited_user_joins_with_assigned_role_and_no_extra_org(account, client, db):
    viewer = _invite_and_join(account, client, db, "viewer")
    assert [o["id"] for o in viewer.get("/orgs").json()] == [account.org_id]
    assert viewer.get("/auth/me").json()["user"]["email_verified"] is True


def test_viewer_is_read_only(account, client, db):
    project = account.project()
    viewer = _invite_and_join(account, client, db, "viewer")
    org = f"/orgs/{account.org_id}"
    assert viewer.get(f"{org}/projects").status_code == 200
    assert viewer.post(f"{org}/projects", {"name": "Nope"}).status_code == 403
    assert viewer.get(f"{org}/projects/{project['id']}/keys").status_code == 403
    assert viewer.post(f"{org}/invitations", {"email": "x@example.com"}).status_code == 403
    assert viewer.get(f"{org}/audit-logs").status_code == 403
    assert viewer.patch(org, {"name": "Renamed"}).status_code == 403


def test_developer_manages_projects_and_keys_but_not_team(account, client, db):
    dev = _invite_and_join(account, client, db, "developer")
    org = f"/orgs/{account.org_id}"
    project = dev.post(f"{org}/projects", {"name": "Dev Project"})
    assert project.status_code == 201
    env_id = project.json()["environments"][0]["id"]
    assert dev.post(f"{org}/projects/{project.json()['id']}/keys", {"name": "k", "env_id": env_id}).status_code == 201
    assert dev.post(f"{org}/invitations", {"email": "x@example.com"}).status_code == 403
    assert dev.delete(f"{org}/projects/{project.json()['id']}").status_code == 403


def test_admin_cannot_grant_or_remove_ownership(account, client, db):
    admin = _invite_and_join(account, client, db, "admin")
    org = f"/orgs/{account.org_id}"
    assert admin.patch(f"{org}/members/{admin.user_id}", {"role": "owner"}).status_code == 403
    assert admin.patch(f"{org}/members/{account.user_id}", {"role": "viewer"}).status_code == 403
    assert admin.delete(f"{org}/members/{account.user_id}").status_code == 403


def test_last_owner_cannot_leave_or_be_demoted(account):
    org = f"/orgs/{account.org_id}"
    assert account.patch(f"{org}/members/{account.user_id}", {"role": "admin"}).status_code == 409
    assert account.delete(f"{org}/members/{account.user_id}").status_code == 409


def test_invitation_bound_to_email_and_single_use(account, client, db, make_account):
    inv = account.post(f"/orgs/{account.org_id}/invitations", {"email": "invitee@example.com", "role": "developer"}).json()
    token = inv["accept_url"].split("token=")[1]
    other = make_account(email="someone-else@example.com")
    assert other.post("/auth/invitations/accept", {"token": token}).status_code == 403
    invitee = make_account(email="invitee@example.com")
    assert invitee.post("/auth/invitations/accept", {"token": token}).status_code == 200
    assert invitee.post("/auth/invitations/accept", {"token": token}).status_code == 400
    assert account.org_id in [o["id"] for o in invitee.get("/orgs").json()]


def test_plan_limits_enforced_server_side(account):
    org = f"/orgs/{account.org_id}"
    assert account.post(f"{org}/projects", {"name": "One"}).status_code == 201
    assert account.post(f"{org}/projects", {"name": "Two"}).status_code == 201
    assert account.post(f"{org}/projects", {"name": "Three"}).status_code == 402  # free plan: 2 projects
    for i in range(2):
        assert account.post(f"{org}/invitations", {"email": f"m{i}@example.com"}).status_code == 201
    assert account.post(f"{org}/invitations", {"email": "m3@example.com"}).status_code == 402  # free plan: 3 members


def test_key_rotation_and_revocation(account):
    project = account.project()
    base = f"/orgs/{account.org_id}/projects/{project['id']}/keys"
    key, env_id = account.ingest_key(project)
    key_id = account.get(base).json()[0]["id"]
    rotated = account.post(f"{base}/{key_id}/rotate?grace_hours=0")
    assert rotated.status_code == 201 and rotated.json()["key"] != key
    keys = {k["id"]: k for k in account.get(base).json()}
    assert keys[key_id]["revoked_at"] is not None and keys[rotated.json()["id"]]["revoked_at"] is None
    assert account.delete(f"{base}/{rotated.json()['id']}").status_code == 204
    assert all(k["revoked_at"] for k in account.get(base).json())


def test_audit_log_records_security_actions(account):
    account.project()
    actions = {e["action"] for e in account.get(f"/orgs/{account.org_id}/audit-logs").json()["items"]}
    assert {"organization.created", "project.created"} <= actions
