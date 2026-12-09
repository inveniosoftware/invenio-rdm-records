# SPDX-FileCopyrightText: 2023 CERN.
# SPDX-FileCopyrightText: 2025-2026 Graz University of Technology.
# SPDX-FileCopyrightText: 2026 KTH Royal Institute of Technology.
# SPDX-License-Identifier: MIT

"""Community records schema."""

from invenio_i18n import lazy_gettext as _
from marshmallow import Schema, ValidationError, fields, validate, validates
from marshmallow_utils.context import context_schema


class RecordSchema(Schema):
    """Schema to define a community id."""

    id = fields.String()


class CommunityRecordsSchema(Schema):
    """Record's communities schema."""

    records = fields.List(
        fields.Nested(RecordSchema), validate=validate.Length(min=1), required=True
    )

    @validates("records")
    def validate_records(self, value, **kwargs):
        """Validate communities."""
        max_number = context_schema.get()["max_number"]
        if max_number < len(value):
            raise ValidationError(
                _(
                    "Too many records passed, %(max_number)s max allowed.",
                    max_number=max_number,
                )
            )

        # check unique ids
        uniques = set()
        duplicated = set()
        for record in value:
            rec_id = record["id"]
            if rec_id in uniques:
                duplicated.add(rec_id)
            uniques.add(rec_id)

        if duplicated:
            raise ValidationError(
                _("Duplicated records %(rec_ids)s.", rec_ids=duplicated)
            )
