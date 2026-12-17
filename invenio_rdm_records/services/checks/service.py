# SPDX-FileCopyrightText: 2026 Graz University of Technology.
# SPDX-License-Identifier: MIT

"""RDM Record Checks Service."""

from invenio_checks.models import CheckRun
from invenio_records_resources.services import RecordService


class RDMRecordChecksService(RecordService):
    """Record checks service.

    The checks service is in charge of managing the checks of a given record.
    """

    @property
    def record_cls(self):
        """Factory for creating a record class."""
        return self.config.record_cls

    @property
    def draft_cls(self):
        """Factory for creating a draft class."""
        return self.config.draft_cls

    def search_draft(self, id_, identity, params):
        """Search for draft's checks runs."""
        record = self.draft_cls.pid.resolve(id_, registered_only=False)
        self.require_permission(identity, "draft_read_checks", record=record)

        check_runs = CheckRun.query.filter(CheckRun.record_id == record.pid.object_uuid)

        return self.result_list(
            self,
            identity,
            check_runs,
        )

    def search(self, id_, identity, params):
        """Search for record's checks runs."""
        record = self.record_cls.pid.resolve(id_)
        self.require_permission(identity, "read_checks", record=record)

        check_runs = CheckRun.query.filter(CheckRun.record_id == record.pid.object_uuid)

        return self.result_list(
            self,
            identity,
            check_runs,
        )
