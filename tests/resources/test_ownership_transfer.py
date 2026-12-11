# SPDX-FileCopyrightText: 2026 CERN.
# SPDX-License-Identifier: MIT

"""Tests for the ownership transfer record resource."""

import pytest
from invenio_db import db

from invenio_rdm_records.records.systemfields.access.grants import Grant


def _make_user(UserFixture, app, db, name, **kwargs):
    """Create a user with a public profile."""
    preferences = {
        "visibility": "public",
        "email_visibility": "restricted",
        "notifications": {"enabled": True},
    }
    preferences.update(kwargs.pop("preferences", {}))
    params = {
        "email": f"{name}@inveniosoftware.org",
        "username": name,
        "password": name,
        "preferences": preferences,
        "active": True,
        "confirmed": True,
    }
    params.update(kwargs)
    user = UserFixture(**params)
    user.create(app, db)
    return user


@pytest.fixture()
def receiver(UserFixture, app, db):
    """Eligible receiver."""
    return _make_user(UserFixture, app, db, "receiver")


@pytest.fixture()
def grantee(UserFixture, app, db):
    """User with record-level grants but not the owner."""
    return _make_user(UserFixture, app, db, "grantee")


@pytest.fixture()
def enabled(app):
    """Enable ownership transfers for the test."""
    app.config["RDM_OWNERSHIP_TRANSFER_ENABLED"] = True
    yield
    app.config["RDM_OWNERSHIP_TRANSFER_ENABLED"] = False


@pytest.fixture()
def record(enabled, minimal_record, record_factory):
    """Published record owned by the uploader."""
    return record_factory.create_record(minimal_record)


def _grant(record, user, level):
    """Give user the given permission level on the record (not ownership)."""
    grant = Grant.create(
        subject_type="user",
        subject_id=str(user.id),
        permission=level,
        origin="test",
        resolve_subject=True,
    )
    record.parent.access.grants.add(grant)
    record.parent.commit()
    db.session.commit()


def test_api_flow(uploader, receiver, record, client, headers):
    """The REST endpoints create the request and search receivers."""
    uploader.login(client)
    base = f"/records/{record.pid.pid_value}/request-ownership-transfer"

    res = client.get(f"{base}/users?q=receiver", headers=headers)
    assert res.status_code == 200
    assert [hit["id"] for hit in res.json["hits"]["hits"]] == [str(receiver.user.id)]

    res = client.post(base, headers=headers, json={"receiver": str(receiver.user.id)})
    assert res.status_code == 201
    assert res.json["status"] == "submitted"


@pytest.mark.parametrize(
    "payload",
    [
        [1],
        "x",
        123,
        {},
        {"receiver": 5},
        {"receiver": ""},
        {"receiver": "1", "unexpected": True},
    ],
)
def test_api_rejects_invalid_body(uploader, receiver, record, client, headers, payload):
    """Malformed bodies are rejected with a 400 validation response."""
    uploader.login(client)
    base = f"/records/{record.pid.pid_value}/request-ownership-transfer"
    res = client.post(base, headers=headers, json=payload)
    assert res.status_code == 400
    assert res.json["errors"]


@pytest.mark.parametrize("query", ["size=abc", "size=0"])
def test_api_validates_query_args(uploader, record, client, headers, query):
    """Invalid search query parameters are rejected with a 400."""
    uploader.login(client)
    base = f"/records/{record.pid.pid_value}/request-ownership-transfer"
    res = client.get(f"{base}/users?q=receiver&{query}", headers=headers)
    assert res.status_code == 400


def test_api_unknown_record(enabled, uploader, client, headers):
    """Unknown records give a 404."""
    uploader.login(client)
    res = client.get(
        "/records/does-not-exist/request-ownership-transfer/users?q=receiver",
        headers=headers,
    )
    assert res.status_code == 404


def test_api_requires_owner_grants(grantee, receiver, record, client, headers):
    """Record-level grants do not allow creating a transfer."""
    uploader_client = client
    base = f"/records/{record.pid.pid_value}/request-ownership-transfer"

    for level, expected_status in [("preview", 403), ("edit", 403), ("manage", 400)]:
        client = grantee.login(uploader_client, logout_first=True)
        # Fresh session state for each grant level.
        record.parent.access.grants = type(record.parent.access.grants)()
        db.session.commit()
        _grant(record, grantee.user, level)

        res = client.post(
            base, headers=headers, json={"receiver": str(receiver.user.id)}
        )
        assert res.status_code == expected_status
        if expected_status == 400:
            assert "Only the record owner" in str(res.json["errors"])

    # Users with only preview/edit rights cannot search receivers either.
    record.parent.access.grants = type(record.parent.access.grants)()
    db.session.commit()
    _grant(record, grantee.user, "edit")
    client = grantee.login(uploader_client, logout_first=True)
    res = client.get(f"{base}/users?q=receiver", headers=headers)
    assert res.status_code == 403


def test_api_non_owner_denied(receiver, record, client, headers):
    """A plain user cannot use the transfer endpoints."""
    receiver.login(client)
    base = f"/records/{record.pid.pid_value}/request-ownership-transfer"
    res = client.get(f"{base}/users?q=receiver", headers=headers)
    assert res.status_code == 403
    res = client.post(base, headers=headers, json={"receiver": str(receiver.user.id)})
    assert res.status_code == 403
