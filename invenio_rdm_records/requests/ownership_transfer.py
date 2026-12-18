# SPDX-FileCopyrightText: 2026 CERN.
# SPDX-License-Identifier: MIT

"""Ownership transfer request for records."""

from importlib import import_module

from flask import current_app
from invenio_access.permissions import system_identity
from invenio_accounts.proxies import current_datastore
from invenio_db import db
from invenio_drafts_resources.services.records.uow import ParentRecordCommitOp
from invenio_i18n import gettext
from invenio_i18n import lazy_gettext as _
from invenio_notifications.services.uow import NotificationOp
from invenio_records_resources.services.uow import RecordIndexOp
from invenio_requests.customizations import RequestState, actions
from invenio_requests.proxies import current_requests_service
from invenio_requests.records.models import RequestMetadata
from marshmallow import ValidationError

from invenio_rdm_records.notifications.builders import (
    OwnershipTransferSubmitNotificationBuilder,
)
from invenio_rdm_records.proxies import current_rdm_records_service as records_service
from invenio_rdm_records.requests.base import BaseRequest

REQUEST_TYPE_ID = "ownership-transfer"


def _receiver_user_id(request):
    """Return the receiver user id as string, or None."""
    receiver = request.get("receiver") or {}
    return receiver.get("user")


def _receiver_user(user_id):
    """Return the user with the given id, or None."""
    try:
        return current_datastore.get_user_by_id(int(user_id))
    except (ValueError, TypeError):
        return None


def get_ownership_transfer_type(app=None):
    """Return the configured ownership transfer request type class.

    Instances can customize behavior (e.g. receiver eligibility) by providing a
    request type subclass via ``RDM_OWNERSHIP_TRANSFER_REQUEST_CLS``, either as
    a class object or as an import path ``"module.path:ClassName"``.
    """
    app = app or current_app
    request_type = app.config.get(
        "RDM_OWNERSHIP_TRANSFER_REQUEST_CLS", OwnershipTransfer
    )
    if isinstance(request_type, str):
        module_name, attr = request_type.rsplit(":", 1)
        request_type = getattr(import_module(module_name), attr)
    return request_type or OwnershipTransfer


def _open_statuses():
    """Return the statuses of the request type that count as open."""
    return [
        status
        for status, state in OwnershipTransfer.available_statuses.items()
        if state == RequestState.OPEN
    ]


def _is_record_topic(topic):
    """Return True if the resolved topic is an RDM record or draft."""
    # Imported lazily to avoid a circular import while records.api initializes.
    from invenio_rdm_records.records.api import RDMDraft, RDMRecord

    return isinstance(topic, (RDMRecord, RDMDraft))


def _require_record_topic(topic):
    """Reject topics that are not RDM records or drafts."""
    if not _is_record_topic(topic):
        raise ValidationError(
            _("Ownership transfer requests are only supported for records.")
        )


def _owner_id(record):
    """Return the record owner's id, or None."""
    try:
        return record.parent.access.owned_by.owner_id
    except Exception:
        return None


def _topic_title(topic):
    """Best-effort title for request titles."""
    try:
        metadata = getattr(topic, "metadata", {}) or {}
        if isinstance(metadata, dict):
            title = metadata.get("title")
            if title:
                return title
    except Exception:
        pass
    return None


def _record_version_ids(topic):
    """Return the recids of all published versions of the record's parent."""
    return [
        row.json["id"]
        for row in topic.model.__class__.query.filter_by(
            parent_id=topic.parent.id
        ).all()
        if row.json and row.json.get("id")
    ]


def _lock_topic_row(topic):
    """Lock and refresh the record parent row for the transaction.

    Serializes concurrent transfer requests and acceptances for the same
    record. Record versions share the parent row, and the parent API is
    rebuilt from the refreshed database state so ownership checks see the
    current owner.
    """
    _require_record_topic(topic)
    model = type(topic.parent.model)
    locked_model = (
        db.session.query(model)
        .filter_by(id=topic.parent.id)
        .populate_existing()
        .with_for_update()
        .one()
    )
    topic.parent = type(topic.parent)(locked_model.data, model=locked_model)
    return locked_model


def _open_request_rows(topic):
    """Return the database rows of open transfer requests for the topic.

    Ownership is stored on the parent record, so a transfer covers all
    versions: open requests are matched across every version of the record.
    The database is queried directly (not the search index) so the result is
    consistent inside the creating transaction.
    """
    _require_record_topic(topic)
    topic_filter = (
        RequestMetadata.json["topic"]["record"]
        .as_string()
        .in_(_record_version_ids(topic))
    )
    return RequestMetadata.query.filter(
        RequestMetadata.json["type"].as_string() == REQUEST_TYPE_ID,
        RequestMetadata.json["status"].as_string().in_(_open_statuses()),
        topic_filter,
    ).all()


def has_open_request(topic):
    """Return True if the topic has an open ownership transfer request."""
    return bool(_open_request_rows(topic))


def get_open_request_link(topic):
    """Return the self_html link of the topic's open transfer request."""
    rows = _open_request_rows(topic)
    if not rows:
        return None
    item = current_requests_service.read(system_identity, str(rows[0].id))
    return item.to_dict()["links"]["self_html"]


class CreateAction(actions.CreateAction):
    """Create action with ownership checks."""

    def execute(self, identity, uow):
        """Verify preconditions and create the request."""
        if not current_app.config.get("RDM_OWNERSHIP_TRANSFER_ENABLED", False):
            raise ValidationError(_("Ownership transfers are disabled."))

        receiver_id = _receiver_user_id(self.request)
        if not receiver_id:
            raise ValidationError(_("A receiving user is required."))

        # Prevent self-transfer.
        if str(receiver_id) == str(identity.id):
            raise ValidationError(_("You cannot transfer ownership to yourself."))

        # Enforce receiver eligibility via the configured request type hook,
        # matching what the receiver search offers.
        if not self.request.type.receiver_allowed(_receiver_user(receiver_id)):
            raise ValidationError(
                _("The selected user cannot receive ownership transfer requests.")
            )

        topic = self.request.topic.resolve()
        _require_record_topic(topic)

        # Serialize concurrent submissions for the same record (all
        # versions) on the parent row, refreshing the parent/access state
        # before validating ownership.
        _lock_topic_row(topic)

        # Only the current record owner can create a transfer.
        owner_id = _owner_id(topic)
        if owner_id is None or str(owner_id) != str(identity.id):
            raise ValidationError(_("Only the record owner can transfer ownership."))

        # Check the database while holding the lock.
        if has_open_request(topic):
            raise ValidationError(
                _("An ownership transfer request for this record already exists.")
            )

        title = _topic_title(topic)
        if title:
            self.request["title"] = gettext(
                'Ownership transfer request for "%(record_title)s"',
                record_title=title,
            )
        else:
            self.request["title"] = gettext("Ownership transfer request")

        super().execute(identity, uow)


class SubmitAction(actions.SubmitAction):
    """Submit action notifying the receiver."""

    def execute(self, identity, uow):
        """Register the submit notification and submit the request."""
        uow.register(
            NotificationOp(
                OwnershipTransferSubmitNotificationBuilder.build(request=self.request)
            )
        )
        super().execute(identity, uow)


class AcceptAction(actions.AcceptAction):
    """Accept action transferring ownership."""

    def execute(self, identity, uow, **kwargs):
        """Transfer ownership to the receiver."""
        if not current_app.config.get("RDM_OWNERSHIP_TRANSFER_ENABLED", False):
            raise ValidationError(_("Ownership transfers are disabled."))

        receiver_id = _receiver_user_id(self.request)
        if not receiver_id:
            raise ValidationError(_("A receiving user is required."))

        if not self.request.type.receiver_allowed(_receiver_user(receiver_id)):
            raise ValidationError(
                _("The receiving user cannot receive ownership transfer requests.")
            )

        topic = self.request.topic.resolve()
        _require_record_topic(topic)
        # Serialize with creations and other acceptances for the same topic,
        # refreshing the parent/access state before validating ownership.
        _lock_topic_row(topic)
        creator_id = (self.request.created_by.reference_dict or {}).get("user")

        # The creator must still own the record: ownership may have changed
        # since the request was created, in which case this request is stale.
        owner_id = _owner_id(topic)
        if owner_id is None or str(creator_id) != str(owner_id):
            raise ValidationError(_("The request creator no longer owns the record."))

        # Transfer record (parent) ownership. This covers all versions since
        # ownership lives on the parent.
        topic.parent.access.owned_by = {"user": int(receiver_id)}
        uow.register(
            ParentRecordCommitOp(
                topic.parent, indexer_context=dict(service=records_service)
            )
        )
        uow.register(
            RecordIndexOp(topic, indexer=records_service.indexer, index_refresh=True)
        )
        super().execute(identity, uow)


class OwnershipTransfer(BaseRequest):
    """Request type for record ownership transfer."""

    type_id = REQUEST_TYPE_ID
    name = _("Ownership transfer")

    creator_can_be_none = False
    topic_can_be_none = False
    receiver_can_be_none = False
    allowed_creator_ref_types = ["user"]
    allowed_receiver_ref_types = ["user"]
    allowed_topic_ref_types = ["record"]
    needs_context = {
        "record_permission": "preview",
    }
    resolve_topic_needs = True

    available_actions = {
        "create": CreateAction,
        "submit": SubmitAction,
        "delete": actions.DeleteAction,
        "accept": AcceptAction,
        "decline": actions.DeclineAction,
        "cancel": actions.CancelAction,
        "expire": actions.ExpireAction,
    }

    @classmethod
    def receiver_search_filter(cls):
        """Return an optional search filter for receiver candidates.

        This is an index-narrowing hook: subclasses may return a search query
        filter to narrow candidate users before eligibility is checked with
        ``receiver_allowed``. The default returns ``None`` (no narrowing).
        """
        return None

    @classmethod
    def receiver_allowed(cls, user):
        """Return True if the user may receive ownership transfer requests.

        The default requires an active, confirmed account with a public
        profile (``preferences.visibility == "public"``). Instances can
        override this hook in a request type subclass configured via
        ``RDM_OWNERSHIP_TRANSFER_REQUEST_CLS``.

        .. note::

            Overriding this hook to loosen the public-profile requirement does
            not change the receiver search: ``search_ownership_transfer_users``
            still enforces its own hard ``preferences.visibility == "public"``
            (and active/confirmed) filter, so users who only qualify via a
            looser hook will not appear in the receiver search results.
        """
        preferences = getattr(user, "preferences", None) or {}
        return bool(
            user is not None
            and getattr(user, "active", False)
            and getattr(user, "confirmed_at", None) is not None
            and isinstance(preferences, dict)
            and preferences.get("visibility") == "public"
        )


def get_request_type(app):
    """Return the ownership transfer request type from config.

    This function is only used to register the request type via the
    `invenio_requests.types` entrypoint, and allow to customize the request type
    class via the `RDM_OWNERSHIP_TRANSFER_REQUEST_CLS` application config.

    The type is always registered; creation/acceptance is gated by the
    ``RDM_OWNERSHIP_TRANSFER_ENABLED`` config checked in the actions, so
    instances can opt in behind a feature flag.
    """
    if not app:
        return
    return get_ownership_transfer_type(app)
