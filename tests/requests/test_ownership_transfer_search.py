# SPDX-FileCopyrightText: 2026 CERN.
# SPDX-License-Identifier: MIT

"""Tests for ownership transfer receiver search privacy and pagination."""

import pytest

from invenio_rdm_records.proxies import current_rdm_records_service as records_service


def _make_user(UserFixture, app, db, name, **kwargs):
    """Create a user with configurable visibility and profile."""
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
def enabled(app):
    """Enable ownership transfers for the test."""
    app.config["RDM_OWNERSHIP_TRANSFER_ENABLED"] = True
    yield
    app.config["RDM_OWNERSHIP_TRANSFER_ENABLED"] = False


@pytest.fixture()
def record(enabled, minimal_record, record_factory):
    """Published record owned by the uploader."""
    return record_factory.create_record(minimal_record)


def _search(identity, record, query, size=10):
    """Search eligible ownership transfer receivers."""
    return records_service.ownership_transfer.search_ownership_transfer_users(
        identity, record.pid.pid_value, q=query, size=size
    )["hits"]["hits"]


def test_search_hides_restricted_profiles(
    record, uploader, UserFixture, app, db, index_users
):
    """Restricted profiles are hidden by indexed and exact DB lookups."""
    restricted = _make_user(
        UserFixture,
        app,
        db,
        "hiddenreceiver",
        preferences={
            "visibility": "restricted",
            "email_visibility": "public",
        },
        user_profile={
            "full_name": "Hidden Receiver",
            "affiliations": "Secret Org",
        },
    )
    index_users()

    for query in (
        restricted.username,
        "Hidden Receiver",
        restricted.user.email,
    ):
        assert _search(uploader.identity, record, query) == []


def test_search_returns_more_than_ten_eligible(
    record, uploader, UserFixture, app, db, index_users
):
    """The requested size is not capped by the users fixed 10-hit pagination."""
    receivers = [
        _make_user(
            UserFixture,
            app,
            db,
            f"pagereceiver{i}",
            user_profile={"full_name": "Pagination Transfer Target"},
        )
        for i in range(12)
    ]
    index_users()

    hits = _search(uploader.identity, record, "Pagination Transfer Target", size=20)
    assert {hit["id"] for hit in hits} == {
        str(receiver.user.id) for receiver in receivers
    }


def test_search_pages_past_post_filtered_candidates(
    record,
    uploader,
    UserFixture,
    app,
    db,
    index_users,
    monkeypatch,
):
    """Higher-ranked users rejected by the Python hook do not hide later ones."""
    from invenio_rdm_records.requests.ownership_transfer import OwnershipTransfer

    for i in range(12):
        _make_user(
            UserFixture,
            app,
            db,
            f"customfilter{i}",
            user_profile={"full_name": "customfilter target"},
        )
    eligible = _make_user(
        UserFixture,
        app,
        db,
        "latereligible",
        user_profile={"full_name": "customfilter target"},
    )
    index_users()

    monkeypatch.setattr(
        OwnershipTransfer,
        "receiver_allowed",
        classmethod(
            lambda cls, user: str(getattr(user, "username", "")) == "latereligible"
        ),
    )
    hits = _search(uploader.identity, record, "customfilter target")
    assert [hit["id"] for hit in hits] == [str(eligible.user.id)]
