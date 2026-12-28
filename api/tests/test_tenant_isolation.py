"""One organization must never read or change another organization's data,
including through guessed identifiers and direct API requests."""

import uuid

import pytest
from sqlalchemy import select

from app.models import Invitation, Membership


@pytest.fixture
def two_orgs(make_account):
    a, b = make_account(org_name="Alpha"), make_account(org_name="Bravo")
    pa, pb = a.project("Alpha API"), b.project("Bravo API")
    ka, _ = a.ingest_key(pa)
    kb, _ = b.ingest_key(pb)
    return a, b, pa, pb


def test_org_listing_only_contains_own_memberships(two_orgs):
    a, b, *_ = two_orgs
    assert [o["id"] for o in a.get("/orgs").json()] == [a.org_id]
    assert [o["id"] for o in b.get("/orgs").json()] == [b.org_id]


def test_foreign_org_is_indistinguishable_from_missing_org(two_orgs):
    a, b, *_ = two_orgs
    foreign = a.get(f"/orgs/{b.org_id}")
    missing = a.get(f"/orgs/{uuid.uuid4()}")
    assert foreign.status_code == missing.status_code == 404 and foreign.json() == missing.json()


@pytest.mark.parametrize("path", ["", "/members", "/invitations", "/audit-logs", "/projects"])
def test_cannot_read_foreign_org_resources(two_orgs, path):
    a, b, *_ = two_orgs
    assert a.get(f"/orgs/{b.org_id}{path}").status_code == 404


def test_cannot_reach_foreign_project_through_own_org_path(two_orgs):
    """Guessing another tenant's project id under my own org must not resolve."""
    a, b, pa, pb = two_orgs
    base = f"/orgs/{a.org_id}/projects/{pb['id']}"
    assert a.get(base).status_code == 404
    assert a.get(f"{base}/keys").status_code == 404
    assert a.get(f"{base}/onboarding").status_code == 404
    assert a.patch(base, {"name": "pwned"}).status_code == 404
    assert a.delete(base).status_code == 404
    assert b.get(f"/orgs/{b.org_id}/projects/{pb['id']}").json()["name"] == "Bravo API"


def test_cannot_create_key_for_foreign_environment(two_orgs):
    a, b, pa, pb = two_orgs
    foreign_env = pb["environments"][0]["id"]
    r = a.post(f"/orgs/{a.org_id}/projects/{pa['id']}/keys", {"name": "x", "env_id": foreign_env})
    assert r.status_code == 404


def test_cannot_revoke_or_rotate_foreign_key(two_orgs):
    a, b, pa, pb = two_orgs
    key_id = b.get(f"/orgs/{b.org_id}/projects/{pb['id']}/keys").json()[0]["id"]
    assert a.delete(f"/orgs/{a.org_id}/projects/{pa['id']}/keys/{key_id}").status_code == 404
    assert a.post(f"/orgs/{a.org_id}/projects/{pa['id']}/keys/{key_id}/rotate").status_code == 404
    assert b.get(f"/orgs/{b.org_id}/projects/{pb['id']}/keys").json()[0]["revoked_at"] is None


def test_cannot_modify_foreign_members_or_invitations(two_orgs, db):
    a, b, *_ = two_orgs
    inv = b.post(f"/orgs/{b.org_id}/invitations", {"email": "new@example.com", "role": "developer"}).json()
    assert a.delete(f"/orgs/{a.org_id}/invitations/{inv['id']}").status_code == 404
    assert a.patch(f"/orgs/{a.org_id}/members/{b.user_id}", {"role": "viewer"}).status_code == 404
    assert a.delete(f"/orgs/{b.org_id}/members/{b.user_id}").status_code == 404
    assert db.scalar(select(Invitation).where(Invitation.id == uuid.UUID(inv["id"]))).revoked_at is None
    assert db.scalar(select(Membership).where(Membership.user_id == uuid.UUID(b.user_id))).role == "owner"


def test_api_keys_never_expose_plaintext_after_creation(two_orgs):
    a, _, pa, _ = two_orgs
    listed = a.get(f"/orgs/{a.org_id}/projects/{pa['id']}/keys").json()
    assert listed and all(k["key"] is None and k["prefix"].startswith("snt_") for k in listed)
