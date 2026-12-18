# SPDX-FileCopyrightText: 2026 CERN.
# SPDX-License-Identifier: MIT

"""Tests for ownership transfer requests."""

from copy import deepcopy

import pytest
from invenio_access.utils import get_identity
from invenio_db import db
from invenio_records_resources.services.errors import PermissionDeniedError
from marshmallow import ValidationError
from sqlalchemy import update

from invenio_rdm_records.proxies import current_rdm_records_service as records_service
from invenio_rdm_records.requests import ownership_transfer as ot_module
from invenio_rdm_records.requests.ownership_transfer import get_open_request_link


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
def second_receiver(UserFixture, app, db):
    """Second eligible receiver."""
    return _make_user(UserFixture, app, db, "second")


@pytest.fixture()
def inactive_user(UserFixture, app, db):
    """Eligible-looking user that is inactive."""
    return _make_user(UserFixture, app, db, "inactive", active=False)


@pytest.fixture()
def unconfirmed_user(UserFixture, app, db):
    """Eligible-looking user that is not confirmed."""
    return _make_user(UserFixture, app, db, "unconfirmed", confirmed=False)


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


def _request(identity, record, receiver):
    """Request a transfer of the record to the receiver."""
    record_id = record.pid.pid_value if hasattr(record, "pid") else record.id
    return records_service.ownership_transfer.request_ownership_transfer(
        identity, record_id, {"receiver": str(receiver.user.id)}
    )


def test_disabled_by_default(app, minimal_record, record_factory, receiver):
    """Requests and search are rejected when the feature flag is off."""
    app.config["RDM_OWNERSHIP_TRANSFER_ENABLED"] = False
    record = record_factory.create_record(minimal_record)
    owner = get_identity(record.parent.access.owned_by.resolve())
    with pytest.raises(PermissionDeniedError):
        records_service.ownership_transfer.request_ownership_transfer(
            owner, record.pid.pid_value, {"receiver": str(receiver.user.id)}
        )
    with pytest.raises(PermissionDeniedError):
        records_service.ownership_transfer.search_ownership_transfer_users(
            owner, record.pid.pid_value, q="receiver"
        )


def test_record_ownership_transfer_flow(record, uploader, receiver):
    """Request, submit and accept a transfer, moving ownership."""
    result = _request(uploader.identity, record, receiver)
    assert result["status"] == "submitted"
    assert result["type"] == "ownership-transfer"
    assert result["title"] == 'Ownership transfer request for "A Romans story"'
    assert get_open_request_link(record) == result["links"]["self_html"]

    # Accept as the receiver.
    from invenio_requests.proxies import current_requests_service

    accepted = current_requests_service.execute_action(
        get_identity(receiver.user), result["id"], "accept"
    )
    assert accepted["status"] == "accepted"
    updated = records_service.record_cls.pid.resolve(record.pid.pid_value)
    assert str(updated.parent.access.owned_by.owner_id) == str(receiver.user.id)


@pytest.mark.parametrize("user_fixture", ["inactive_user", "unconfirmed_user"])
def test_ineligible_receivers(record, uploader, request, user_fixture):
    """Search and submission apply the same eligibility checks."""
    candidate = request.getfixturevalue(user_fixture)
    hits = records_service.ownership_transfer.search_ownership_transfer_users(
        uploader.identity, record.pid.pid_value, q=candidate.username
    )["hits"]["hits"]
    assert hits == []
    with pytest.raises(ValidationError, match="cannot receive"):
        _request(uploader.identity, record, candidate)


def test_receiver_allowed_hook_is_configurable(record, uploader, receiver, monkeypatch):
    """The request type's receiver_allowed hook controls eligibility."""
    from invenio_rdm_records.requests.ownership_transfer import OwnershipTransfer

    monkeypatch.setattr(
        OwnershipTransfer,
        "receiver_allowed",
        classmethod(lambda cls, user: str(getattr(user, "username", "")) != "receiver"),
    )
    hits = records_service.ownership_transfer.search_ownership_transfer_users(
        uploader.identity, record.pid.pid_value, q="receiver"
    )["hits"]["hits"]
    assert hits == []
    with pytest.raises(ValidationError, match="cannot receive"):
        _request(uploader.identity, record, receiver)


def test_configured_request_type_class_is_resolved():
    """The configured request type class supports import paths."""
    from types import SimpleNamespace

    from invenio_rdm_records.requests.ownership_transfer import (
        OwnershipTransfer,
        get_ownership_transfer_type,
    )

    assert get_ownership_transfer_type(SimpleNamespace(config={})) is OwnershipTransfer
    configured = SimpleNamespace(
        config={
            "RDM_OWNERSHIP_TRANSFER_REQUEST_CLS": (
                "invenio_rdm_records.requests.ownership_transfer:OwnershipTransfer"
            )
        }
    )
    assert get_ownership_transfer_type(configured) is OwnershipTransfer


def test_inactive_receiver_is_rejected_even_after_selection(
    record, uploader, receiver, db
):
    """A receiver that becomes inactive cannot be accepted afterwards."""
    result = _request(uploader.identity, record, receiver)
    # Deactivate the receiver after the request was created.
    receiver.user.active = False
    db.session.commit()
    try:
        hits = records_service.ownership_transfer.search_ownership_transfer_users(
            uploader.identity, record.pid.pid_value, q="receiver"
        )["hits"]["hits"]
        assert hits == []
        from invenio_requests.proxies import current_requests_service

        with pytest.raises(ValidationError, match="cannot receive"):
            current_requests_service.execute_action(
                get_identity(receiver.user), result["id"], "accept"
            )
    finally:
        receiver.user.active = True
        db.session.commit()


def test_search_results_do_not_leak_hidden_email(record, uploader, receiver):
    """Eligible users are found without exposing restricted emails."""
    hits = records_service.ownership_transfer.search_ownership_transfer_users(
        uploader.identity, record.pid.pid_value, q="receiver"
    )["hits"]["hits"]
    assert [hit["id"] for hit in hits] == [str(receiver.user.id)]
    assert "email" not in hits[0]


def test_exact_email_lookup_respects_visibility(record, uploader, receiver, db):
    """An email address only finds users who made their email public."""
    receiver.user.preferences = {
        **receiver.user.preferences,
        "email_visibility": "public",
    }
    db.session.commit()
    hits = records_service.ownership_transfer.search_ownership_transfer_users(
        uploader.identity, record.pid.pid_value, q=receiver.user.email
    )["hits"]["hits"]
    assert [hit["id"] for hit in hits] == [str(receiver.user.id)]

    receiver.user.preferences = {
        **receiver.user.preferences,
        "email_visibility": "restricted",
    }
    db.session.commit()
    hits = records_service.ownership_transfer.search_ownership_transfer_users(
        uploader.identity, record.pid.pid_value, q=receiver.user.email
    )["hits"]["hits"]
    assert hits == []
    # ...while the username still resolves the user.
    hits = records_service.ownership_transfer.search_ownership_transfer_users(
        uploader.identity, record.pid.pid_value, q="receiver"
    )["hits"]["hits"]
    assert [hit["id"] for hit in hits] == [str(receiver.user.id)]


def test_request_covers_all_versions_without_index(record, uploader, receiver):
    """Open requests are found in the database across all versions."""
    result = _request(uploader.identity, record, receiver)
    # No search index refresh: the database is the source of truth.
    assert get_open_request_link(record) == result["links"]["self_html"]

    draft = records_service.new_version(uploader.identity, record.pid.pid_value)
    new_version = records_service.publish(uploader.identity, draft.id)
    with pytest.raises(ValidationError, match="already exists"):
        _request(uploader.identity, new_version, receiver)


def test_accept_rejects_stale_request(
    record, uploader, receiver, second_receiver, monkeypatch
):
    """A request whose creator lost ownership cannot transfer ownership."""
    first = _request(uploader.identity, record, receiver)
    # Simulate a stale sibling request from before the uniqueness check was
    # transactional, by bypassing the duplicate check for its creation.
    monkeypatch.setattr(ot_module, "has_open_request", lambda topic: False)
    stale = _request(uploader.identity, record, second_receiver)
    monkeypatch.undo()

    from invenio_requests.proxies import current_requests_service

    current_requests_service.execute_action(
        get_identity(receiver.user), first["id"], "accept"
    )
    # The uploader is no longer the owner, so the stale request is rejected.
    with pytest.raises(ValidationError, match="no longer owns"):
        current_requests_service.execute_action(
            get_identity(second_receiver.user), stale["id"], "accept"
        )
    updated = records_service.record_cls.pid.resolve(record.pid.pid_value)
    assert str(updated.parent.access.owned_by.owner_id) == str(receiver.user.id)


def test_create_request_locks_parent_row(record, uploader, receiver):
    """Creating a request locks the parent row with SELECT ... FOR UPDATE."""
    from sqlalchemy import event

    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(db.engine, "before_cursor_execute", capture)
    try:
        _request(uploader.identity, record, receiver)
    finally:
        event.remove(db.engine, "before_cursor_execute", capture)
    assert any("FOR UPDATE" in sql.upper() for sql in statements)


def test_create_request_locks_before_check(record, uploader, receiver, monkeypatch):
    """The topic lock is taken before the database uniqueness check."""
    calls = []

    def fake_lock(topic):
        calls.append("lock")

    def fake_has_open(topic):
        calls.append("check")
        return False

    monkeypatch.setattr(ot_module, "_lock_topic_row", fake_lock)
    monkeypatch.setattr(ot_module, "has_open_request", fake_has_open)
    _request(uploader.identity, record, receiver)
    assert calls == ["lock", "check"]


def _update_parent_owner_in_db_without_refreshing_session(topic, user_id):
    """Simulate a concurrent committed ownership update behind the session.

    The update is executed without synchronizing the session identity map, so
    the already-loaded parent API/model remain stale until explicitly refreshed
    under the row lock.
    """
    parent_model_cls = type(topic.parent.model)
    data = deepcopy(topic.parent.model.data)
    data.setdefault("access", {})["owned_by"] = {"user": user_id}
    db.session.execute(
        update(parent_model_cls)
        .where(parent_model_cls.id == topic.parent.id)
        .values(
            json=data,
            version_id=parent_model_cls.version_id + 1,
        )
        .execution_options(synchronize_session=False)
    )


def test_lock_refreshes_parent_and_access(record, uploader, receiver, second_receiver):
    """Locking refreshes the stale parent/access API from the database."""
    topic = records_service.record_cls.pid.resolve(record.pid.pid_value)
    stale_parent = topic.parent
    assert str(topic.parent.access.owned_by.owner_id) == str(uploader.user.id)

    _update_parent_owner_in_db_without_refreshing_session(topic, receiver.user.id)
    # The cached API still reports the old owner until the lock refreshes it.
    assert str(topic.parent.access.owned_by.owner_id) == str(uploader.user.id)

    ot_module._lock_topic_row(topic)
    assert topic.parent is not stale_parent
    assert str(topic.parent.access.owned_by.owner_id) == str(receiver.user.id)

    # Writing the refreshed parent must not raise StaleDataError.
    topic.parent.access.owned_by = {"user": second_receiver.user.id}
    topic.parent.commit()
    db.session.commit()
    updated = records_service.record_cls.pid.resolve(record.pid.pid_value)
    assert str(updated.parent.access.owned_by.owner_id) == str(second_receiver.user.id)


def test_create_validates_owner_after_lock_refresh(
    record, uploader, receiver, second_receiver
):
    """Creation re-validates ownership after refreshing the locked parent."""
    topic = records_service.record_cls.pid.resolve(record.pid.pid_value)
    _update_parent_owner_in_db_without_refreshing_session(topic, receiver.user.id)

    with pytest.raises(ValidationError, match="Only the record owner"):
        _request(uploader.identity, record, second_receiver)

    refreshed = records_service.record_cls.pid.resolve(record.pid.pid_value)
    assert not ot_module.has_open_request(refreshed)


def test_accept_validates_owner_after_lock_refresh(
    record, uploader, receiver, second_receiver
):
    """Acceptance rejects stale ownership instead of failing to commit."""
    stale = _request(uploader.identity, record, second_receiver)
    topic = records_service.record_cls.pid.resolve(record.pid.pid_value)
    _update_parent_owner_in_db_without_refreshing_session(topic, receiver.user.id)

    from invenio_requests.proxies import current_requests_service

    with pytest.raises(ValidationError, match="no longer owns"):
        current_requests_service.execute_action(
            get_identity(second_receiver.user), stale["id"], "accept"
        )


def test_record_only_scope_rejects_community_topics(community):
    """Ownership transfers only accept record topics, not communities."""
    from invenio_rdm_records.requests.ownership_transfer import OwnershipTransfer

    assert OwnershipTransfer.allowed_topic_ref_types == ["record"]
    assert OwnershipTransfer.needs_context == {"record_permission": "preview"}

    with pytest.raises(ValidationError, match="only supported for records"):
        ot_module._require_record_topic(community)
    with pytest.raises(ValidationError, match="only supported for records"):
        ot_module._lock_topic_row(community)
    with pytest.raises(ValidationError, match="only supported for records"):
        ot_module.has_open_request(community)
