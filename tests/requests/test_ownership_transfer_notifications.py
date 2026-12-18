# SPDX-FileCopyrightText: 2026 CERN.
# SPDX-License-Identifier: MIT

"""Tests for ownership transfer submission notifications."""

import pytest

from invenio_rdm_records.proxies import current_rdm_records_service as records_service


def _make_user(UserFixture, app, db, name, **kwargs):
    """Create a user eligible to receive ownership transfers."""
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
    """Eligible receiver with notifications enabled."""
    return _make_user(UserFixture, app, db, "receiver")


@pytest.fixture()
def opted_out_receiver(UserFixture, app, db):
    """Eligible receiver who disabled email notifications."""
    return _make_user(
        UserFixture,
        app,
        db,
        "opted-out",
        preferences={"notifications": {"enabled": False}},
    )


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


def test_submission_sends_one_email_to_receiver(
    record, uploader, receiver, running_app
):
    """Submitting a transfer emails only the receiver with request details."""
    mail = running_app.app.extensions["mail"]
    assert mail

    with mail.record_messages() as outbox:
        result = _request(uploader.identity, record, receiver)

    assert result["status"] == "submitted"
    assert len(outbox) == 1

    sent_mail = outbox[0]
    assert sent_mail.recipients == [receiver.email]
    assert uploader.email not in sent_mail.recipients

    record_title = record.metadata["title"]
    request_link = result["links"]["self_html"]
    record_link = f"/records/{record.pid.pid_value}"

    assert "Ownership transfer request" in sent_mail.subject
    assert record_title in sent_mail.subject
    assert record_title in sent_mail.html
    assert record_title in sent_mail.body
    assert request_link in sent_mail.html
    assert request_link in sent_mail.body
    assert record_link in sent_mail.html
    assert record_link in sent_mail.body
    assert "changes only after you accept" in sent_mail.html
    assert "changes only after you accept" in sent_mail.body


def test_submission_honors_disabled_notifications(
    record, uploader, opted_out_receiver, running_app
):
    """A receiver with notifications disabled gets no submission email."""
    mail = running_app.app.extensions["mail"]
    assert mail

    with mail.record_messages() as outbox:
        result = _request(uploader.identity, record, opted_out_receiver)

    assert result["status"] == "submitted"
    assert outbox == []
