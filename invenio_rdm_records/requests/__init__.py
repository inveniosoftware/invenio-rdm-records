# SPDX-FileCopyrightText: 2021-2026 CERN.
# SPDX-License-Identifier: MIT

"""Review request types for InvenioRDM."""

from .access import GuestAccessRequest, UserAccessRequest
from .community_inclusion import CommunityInclusion
from .community_submission import CommunitySubmission
from .file_modification import FileModification
from .ownership_transfer import OwnershipTransfer
from .quota_increase import QuotaIncrease
from .record_deletion import RecordDeletion
from .subcommunities import RDMSubCommunityInvitationRequest, RDMSubCommunityRequest

__all__ = (
    "CommunityInclusion",
    "CommunitySubmission",
    "GuestAccessRequest",
    "UserAccessRequest",
    "RecordDeletion",
    "FileModification",
    "OwnershipTransfer",
    "QuotaIncrease",
    "RDMSubCommunityInvitationRequest",
    "RDMSubCommunityRequest",
)
