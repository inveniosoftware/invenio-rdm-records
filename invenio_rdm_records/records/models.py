# SPDX-FileCopyrightText: 2020-2026 CERN.
# SPDX-FileCopyrightText: 2026 Graz University of Technology.
# SPDX-FileCopyrightText: 2026 TU Wien.
# SPDX-License-Identifier: MIT

"""Record and draft database models."""

import uuid

from invenio_access.permissions import system_user_id
from invenio_accounts.models import User
from invenio_communities.communities.records.models import CommunityMetadata
from invenio_db import db
from invenio_drafts_resources.records import (
    DraftMetadataBase,
    ParentRecordMixin,
    ParentRecordStateMixin,
)
from invenio_files_rest.models import Bucket
from invenio_records.models import RecordMetadataBase as OriginalRecordMetadataBase
from invenio_records_resources.records import FileRecordModelMixin
from invenio_requests.records.models import RequestMetadata
from sqlalchemy import or_
from sqlalchemy.ext.declarative import declared_attr
from sqlalchemy_utils.types import ChoiceType, UUIDType

from ..utils import very_simple_deepcopy
from .systemfields.deletion_status import RecordDeletionStatusEnum


class RecordMetadataBase(OriginalRecordMetadataBase):
    """Record metadata class with a lighter decode mechanism.

    This class replaces the `copy.deepcopy()` call that's being done by the parent
    classes with a simple shallow copy for performance gains on read operations on
    record data.

    This less defensive approach may require some extra precautions when manipulating
    data dictionaries from records than are necessary with `copy.deepcopy()`.
    In InvenioRDM, such use cases are few and far between however.
    """

    @classmethod
    def decode(cls, json):
        """Decode a JSON document, doing only a very simple deepcopy."""
        data = very_simple_deepcopy(json) if json else json
        return cls.encoder.decode(data) if cls.encoder else data

    @classmethod
    def encode(cls, value):
        """Encode a JSON document, doing only a very simple deepcopy."""
        data = very_simple_deepcopy(value)
        return cls.encoder.encode(data) if cls.encoder else data


# Moved from invenio-communities/invenio_communities/records/records/models.py
class CommunityRelationMixin:
    """Model mixin to define a relationship between a communities and records.

    Usage:

    ```python
    class CommunityRecordM2M(db.Model, CommunityRelationMixin):
        __record_model__ = MyParentRecord
    ```
    """

    __record_model__ = None
    __request_model__ = None

    @declared_attr
    def community_id(cls):
        """Foreign key to the related communithy."""
        return db.Column(
            UUIDType,
            db.ForeignKey(CommunityMetadata.id, ondelete="CASCADE"),
            primary_key=True,
        )

    @declared_attr
    def record_id(cls):
        """Foreign key to the related record."""
        return db.Column(
            UUIDType,
            db.ForeignKey(cls.__record_model__.id, ondelete="CASCADE"),
            primary_key=True,
            index=True,  # New index, added along with the alembic migration 1780576627
        )

    @declared_attr
    def request_id(cls):
        """Foreign key to a related request."""
        return db.Column(
            UUIDType,
            db.ForeignKey(RequestMetadata.id, ondelete="SET NULL"),
            nullable=True,
        )


#
# Parent
#
class RDMParentMetadata(db.Model, RecordMetadataBase):
    """Metadata store for the parent record."""

    __tablename__ = "rdm_parents_metadata"


class RDMParentCommunity(db.Model, CommunityRelationMixin):
    """Relationship between parent record and communities."""

    __tablename__ = "rdm_parents_community"
    __record_model__ = RDMParentMetadata


#
# Records
#
class RDMRecordMetadata(db.Model, RecordMetadataBase, ParentRecordMixin):
    """Represent a bibliographic record metadata."""

    __tablename__ = "rdm_records_metadata"
    __parent_record_model__ = RDMParentMetadata

    __table_args__ = (db.Index("ix_rdm_records_metadata_parent_id", "parent_id"),)

    # Enable versioning
    __versioned__ = {}

    bucket_id = db.Column(UUIDType, db.ForeignKey(Bucket.id), index=True)
    bucket = db.relationship(Bucket, foreign_keys=[bucket_id])

    media_bucket_id = db.Column(UUIDType, db.ForeignKey(Bucket.id), index=True)
    media_bucket = db.relationship(Bucket, foreign_keys=[media_bucket_id])

    # The deletion status is stored in the model so that we can use it in SQL queries
    deletion_status = db.Column(
        ChoiceType(RecordDeletionStatusEnum, impl=db.String(1)),
        nullable=False,
        default=RecordDeletionStatusEnum.PUBLISHED.value,
    )


class RDMFileRecordMetadata(db.Model, RecordMetadataBase, FileRecordModelMixin):
    """File associated with a record."""

    __record_model_cls__ = RDMRecordMetadata

    __tablename__ = "rdm_records_files"

    # Enable versioning
    __versioned__ = {}


class RDMMediaFileRecordMetadata(db.Model, RecordMetadataBase, FileRecordModelMixin):
    """File associated with a record."""

    __record_model_cls__ = RDMRecordMetadata

    __tablename__ = "rdm_records_media_files"

    # Enable versioning
    __versioned__ = {}


#
# Drafts
#
class RDMDraftMetadata(db.Model, DraftMetadataBase, ParentRecordMixin):
    """Draft metadata for a record."""

    __tablename__ = "rdm_drafts_metadata"
    __parent_record_model__ = RDMParentMetadata

    __table_args__ = (db.Index("ix_rdm_drafts_metadata_parent_id", "parent_id"),)

    bucket_id = db.Column(UUIDType, db.ForeignKey(Bucket.id), index=True)
    bucket = db.relationship(Bucket, foreign_keys=[bucket_id])

    media_bucket_id = db.Column(UUIDType, db.ForeignKey(Bucket.id), index=True)
    media_bucket = db.relationship(Bucket, foreign_keys=[media_bucket_id])


class RDMFileDraftMetadata(db.Model, RecordMetadataBase, FileRecordModelMixin):
    """File associated with a draft."""

    __record_model_cls__ = RDMDraftMetadata

    __tablename__ = "rdm_drafts_files"


class RDMMediaFileDraftMetadata(db.Model, RecordMetadataBase, FileRecordModelMixin):
    """File associated with a draft."""

    __record_model_cls__ = RDMDraftMetadata

    __tablename__ = "rdm_drafts_media_files"


#
# Versions state
#
class RDMVersionsState(db.Model, ParentRecordStateMixin):
    """Store for the version state of the parent record."""

    __tablename__ = "rdm_versions_state"

    __parent_record_model__ = RDMParentMetadata
    __record_model__ = RDMRecordMetadata
    __draft_model__ = RDMDraftMetadata


### RDM record and user quota table


def default_max_file_size(context):
    """Default max_file_size column value."""
    return context.get_current_parameters()["quota_size"]


class RDMRecordQuota(db.Model, db.Timestamp):
    """Store for the files bucket quota for all versions of a record."""

    __tablename__ = "rdm_records_quota"

    id = db.Column(UUIDType, primary_key=True, default=uuid.uuid4)
    """Secret link ID."""

    @declared_attr
    def parent_id(cls):
        """Parent record identifier."""
        return db.Column(
            UUIDType,
            # 1) If the parent record is deleted, we automatically delete
            # the parent record quota as well via database-level on delete trigger.
            db.ForeignKey(
                RDMVersionsState.__parent_record_model__.id,
                ondelete="CASCADE",
            ),
            unique=True,
        )

    """Parent record id."""

    user_id = db.Column(db.Integer, index=True)
    """User associated with the parent record via parent.access.owned_by.

    This can be useful for e.g. quickly finding all per-record quota increases
    for a certain user (instead of having to query for all of the user's records
    and then finding the quota increases by their parent IDs).
    """

    quota_size = db.Column(
        db.BigInteger,
        nullable=False,
    )
    """Total quota size of the record's bucket."""

    # set to max total size if not there
    max_file_size = db.Column(
        db.BigInteger, nullable=False, default=default_max_file_size
    )
    """Max size of a single file in the record's bucket."""

    notes = db.Column(db.Text, nullable=False, default="")
    """Notes related to setting the quota."""

    @classmethod
    def get_additional_quota_size(cls, user_id, default_quota, exclude_parent_id=None):
        """Sum of the quota granted above the default to the user's records.

        Records with a quota below the default do not count negatively. Quota
        rows for soft-deleted records are ignored as well.
        """
        has_published_record = db.session.query(RDMRecordMetadata.parent_id).filter(
            RDMRecordMetadata.parent_id == cls.parent_id,
            RDMRecordMetadata.deletion_status
            == RecordDeletionStatusEnum.PUBLISHED.value,
        )
        has_draft = db.session.query(RDMDraftMetadata.parent_id).filter(
            RDMDraftMetadata.parent_id == cls.parent_id,
            RDMDraftMetadata.json.isnot(None),  # filter-out soft-deleted drafts
        )

        query = cls.query.with_entities(
            db.func.coalesce(db.func.sum(cls.quota_size - default_quota), 0)
        ).filter(
            cls.user_id == user_id,
            cls.quota_size > default_quota,
            or_(has_published_record.exists(), has_draft.exists()),
        )
        if exclude_parent_id is not None:
            query = query.filter(cls.parent_id != str(exclude_parent_id))
        return int(query.scalar())


class RDMUserQuota(db.Model, db.Timestamp):
    """Store for the files bucket quota for a user."""

    __tablename__ = "rdm_users_quota"

    id = db.Column(UUIDType, primary_key=True, default=uuid.uuid4)
    """Secret link ID."""

    @declared_attr
    def user_id(cls):
        """Parent record identifier."""
        return db.Column(
            db.Integer,
            # 1) If the parent record is deleted, we automatically delete
            # the parent record quota as well via database-level on delete trigger.
            db.ForeignKey(
                User.id,
                ondelete="CASCADE",
            ),
            unique=True,
        )

    """User id."""

    quota_size = db.Column(
        db.BigInteger,
        nullable=False,
    )
    """Total quota size of the record's bucket."""

    # set to max total size if not there
    max_file_size = db.Column(
        db.BigInteger, nullable=False, default=default_max_file_size
    )
    """Max size of a single file in the record's bucket."""

    max_additional_quota_size = db.Column(db.BigInteger, nullable=True)
    """Max total additional quota (in bytes) the user can get across their records.

    If not set, ``RDM_FILES_DEFAULT_MAX_ADDITIONAL_QUOTA_SIZE`` is used.
    """

    notes = db.Column(db.Text, nullable=False, default="")
    """Notes related to setting the quota."""

    @classmethod
    def lock_user(cls, user_id):
        """Serialize quota changes for a user until the transaction ends.

        Locks the user's row, which always exists, so that concurrent quota
        increases for the same user are checked one after the other.
        """
        if user_id is None or user_id == system_user_id:
            return
        db.session.query(User.id).filter(User.id == user_id).with_for_update(
            key_share=True
        ).one_or_none()
