# SPDX-FileCopyrightText: 2026 CERN.
# SPDX-License-Identifier: MIT

"""Ownership transfer service."""

from flask import current_app
from invenio_accounts.models import User
from invenio_accounts.proxies import current_datastore
from invenio_drafts_resources.services.records import RecordService
from invenio_records_resources.services.errors import PermissionDeniedError
from invenio_records_resources.services.records.params import (
    FacetsParam,
    PaginationParam,
    QueryStrParam,
    SortParam,
)
from invenio_records_resources.services.records.service import (
    RecordService as BaseRecordService,
)
from invenio_records_resources.services.uow import unit_of_work
from invenio_requests.proxies import current_requests_service as requests_service
from invenio_search.engine import dsl
from invenio_users_resources.proxies import current_users_service
from invenio_users_resources.services.users.config import UserSearchOptions
from marshmallow import ValidationError

from invenio_rdm_records.requests.ownership_transfer import (
    get_ownership_transfer_type,
)

_OWNERSHIP_TRANSFER_SEARCH_PAGE_MIN = 10
_OWNERSHIP_TRANSFER_SEARCH_PAGE_MAX = 50
_OWNERSHIP_TRANSFER_SEARCH_MAX_CANDIDATES = 500


class OwnershipTransferUserSearchOptions(UserSearchOptions):
    """Bounded pagination for internal receiver searches.

    The safe public user query parsers are inherited unchanged. Only the
    pagination interpreter differs from the public fixed-size user search.
    """

    pagination_options = {
        "default_results_per_page": 50,
        "default_max_results": _OWNERSHIP_TRANSFER_SEARCH_MAX_CANDIDATES,
    }
    params_interpreters_cls = [
        QueryStrParam,
        SortParam,
        PaginationParam,
        FacetsParam,
    ]


def _has_public_profile(user):
    """Return True when the user's profile visibility is public."""
    preferences = getattr(user, "preferences", None) or {}
    return preferences.get("visibility", "restricted") == "public"


def _ownership_transfer_user_hit(user, identity):
    """Serialize an ownership transfer receiver without leaking hidden emails."""
    profile = getattr(user, "user_profile", None) or {}
    hit = {
        "id": str(user.id),
        "username": getattr(user, "username", None),
        "profile": {
            "full_name": profile.get("full_name"),
            "affiliations": profile.get("affiliations"),
        },
        "links": {},
    }
    if (getattr(user, "preferences", None) or {}).get("email_visibility") == "public":
        hit["email"] = user.email
    try:
        hit["links"]["avatar"] = current_users_service.links_item_tpl.expand(
            identity, user
        )["avatar"]
    except Exception:
        pass
    return hit


def _receiver_search_filter(request_type):
    """Return the search filter for eligible, public receiver users."""
    public_filter = dsl.Q("term", **{"preferences.visibility": "public"})
    receiver_filter_factory = getattr(request_type, "receiver_search_filter", None)
    eligibility_filter = (
        receiver_filter_factory() if receiver_filter_factory is not None else None
    )
    if eligibility_filter is not None:
        public_filter = public_filter & eligibility_filter
    return dsl.Q("term", active=True) & dsl.Q("term", confirmed=True) & public_filter


def _eligible_receiver(user, request_type):
    """Return True if the user may receive ownership transfer requests."""
    return (
        user is not None
        and _has_public_profile(user)
        and request_type.receiver_allowed(user)
    )


def _exact_receiver_users(query):
    """Return exact username/email matches to cover search index lag."""
    users = []
    user = current_datastore.find_user(username=query.lower())
    if user is not None:
        users.append(user)
    if "@" in query:
        user = current_datastore.find_user(email=query.lower())
        if (
            user is not None
            and _has_public_profile(user)
            and (user.preferences or {}).get("email_visibility") == "public"
        ):
            users.append(user)
    return users


def _load_users(ordered_ids):
    """Return a ``{id: User}`` mapping for the given user ids."""
    if not ordered_ids:
        return {}
    return {u.id: u for u in User.query.filter(User.id.in_(ordered_ids)).all()}


def _iter_indexed_receiver_users(identity, query, request_type, seen_ids, limit):
    """Yield eligible receivers from the indexed user search."""
    page_size = max(
        _OWNERSHIP_TRANSFER_SEARCH_PAGE_MIN,
        min(limit, _OWNERSHIP_TRANSFER_SEARCH_PAGE_MAX),
    )
    search_filter = _receiver_search_filter(request_type)
    scanned_candidates = 0
    for search_param in ("suggest", "q"):
        page = 1
        while scanned_candidates < _OWNERSHIP_TRANSFER_SEARCH_MAX_CANDIDATES:
            try:
                result = BaseRecordService.search(
                    current_users_service,
                    identity,
                    params={
                        search_param: query,
                        "size": page_size,
                        "page": page,
                    },
                    search_opts=OwnershipTransferUserSearchOptions,
                    extra_filter=search_filter,
                )
            except Exception:
                # Invalid query syntax etc.: keep the dropdown neutral.
                current_app.logger.debug("User search failed", exc_info=True)
                break

            page_hits = list(result.hits)
            page_ids = []
            for hit in page_hits:
                try:
                    page_ids.append(int(hit["id"]))
                except (KeyError, TypeError, ValueError):
                    continue
            scanned_candidates += len(page_ids)

            ordered_ids = [
                user_id
                for user_id in dict.fromkeys(page_ids)
                if user_id not in seen_ids
            ]
            users = _load_users(ordered_ids)
            for user_id in ordered_ids:
                seen_ids.add(user_id)
                user = users.get(user_id)
                if _eligible_receiver(user, request_type):
                    yield user

            if len(page_hits) < page_size:
                break
            total = getattr(result, "total", None)
            if total is not None and page * page_size >= total:
                break
            page += 1


class OwnershipTransferService(RecordService):
    """Record ownership transfer service."""

    def _require_ownership_transfer_access(self, identity, record):
        """Require the owner (or manage permission) for transfer operations.

        Creation itself is still restricted to the record owner in the
        request's ``CreateAction``.
        """
        try:
            owner_id = record.parent.access.owned_by.owner_id
        except Exception:
            owner_id = None
        if owner_id is None or str(owner_id) != str(identity.id):
            self.require_permission(identity, "manage", record=record)

    @unit_of_work()
    def request_ownership_transfer(self, identity, id_, data=None, uow=None):
        """Create and submit a record ownership transfer request."""
        if not current_app.config.get("RDM_OWNERSHIP_TRANSFER_ENABLED", False):
            raise PermissionDeniedError()

        record = self.record_cls.pid.resolve(id_)
        self._require_ownership_transfer_access(identity, record)

        if data is not None and not isinstance(data, dict):
            raise ValidationError({"_schema": ["Invalid input type."]})
        data = data or {}
        unexpected_fields = set(data) - {"receiver"}
        if unexpected_fields:
            raise ValidationError(
                {field: ["Unknown field."] for field in sorted(unexpected_fields)}
            )
        receiver_ref = data.get("receiver")
        # Accept {"user": "<id>"} or plain "<id>".
        if isinstance(receiver_ref, dict):
            receiver_id = receiver_ref.get("user")
        else:
            receiver_id = receiver_ref
        if not receiver_id:
            raise ValidationError({"receiver": ["A receiving user is required."]})

        try:
            receiver_user = current_datastore.get_user_by_id(int(receiver_id))
        except (ValueError, TypeError):
            receiver_user = None
        if receiver_user is None:
            raise ValidationError({"receiver": ["Receiving user not found."]})

        request = requests_service.create(
            identity,
            request_type=get_ownership_transfer_type(current_app),
            topic=record,
            creator=identity.user,
            receiver=receiver_user,
            data={},
            uow=uow,
        )
        request = requests_service.execute_action(
            identity, request.id, "submit", uow=uow
        )

        return request

    def search_ownership_transfer_users(self, identity, id_, q=None, size=10):
        """Search users eligible as ownership transfer receivers.

        Eligibility is delegated to the configured ownership transfer request
        type's ``receiver_allowed`` hook so search, creation and acceptance
        agree. Public-profile visibility is always enforced as a hard privacy
        invariant. Results are projected to safe fields (no hidden emails).

        Args:
            identity: The identity performing the search.
            id_: The PID value of the record being transferred.
            q: Free-text search string for receiver candidates, matched against
                public user fields (username, email, full name and
                affiliations). An exact username match, or an exact email match
                when ``q`` contains ``@``, is checked directly in the database
                first to cover index lag. Remaining candidates come from the
                indexed user search, first using the ``suggest`` parser and then
                the standard ``q`` parser. A missing or blank ``q`` returns no
                results.
            size: Maximum number of receiver hits to return.

        Returns:
            A search result dict with ``hits.hits`` and ``hits.total``.
        """
        if not current_app.config.get("RDM_OWNERSHIP_TRANSFER_ENABLED", False):
            raise PermissionDeniedError()

        record = self.record_cls.pid.resolve(id_)
        self._require_ownership_transfer_access(identity, record)

        query = (q or "").strip()
        if not query:
            return {"hits": {"hits": [], "total": 0}}

        try:
            size = max(1, int(size or 10))
        except (TypeError, ValueError):
            size = 10

        request_type = get_ownership_transfer_type(current_app)
        hits = []
        seen_ids = set()

        # Exact username/email lookups cover index lag; they obey the same
        # public-profile and receiver_allowed checks as indexed candidates.
        for user in _exact_receiver_users(query):
            if user.id in seen_ids:
                continue
            seen_ids.add(user.id)
            if _eligible_receiver(user, request_type):
                hits.append(_ownership_transfer_user_hit(user, identity))
                if len(hits) >= size:
                    break

        if len(hits) < size:
            for user in _iter_indexed_receiver_users(
                identity, query, request_type, seen_ids, size
            ):
                hits.append(_ownership_transfer_user_hit(user, identity))
                if len(hits) >= size:
                    break

        return {"hits": {"hits": hits[:size], "total": len(hits)}}
