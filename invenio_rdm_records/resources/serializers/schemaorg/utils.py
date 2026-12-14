#
# Copyright (C) 2026 Front Matter.
#
# Invenio-RDM-Records is free software; you can redistribute it and/or modify
# it under the terms of the MIT License; see LICENSE file for more details.

"""Helpers for the Schema.org serializer.

These replace the few helpers previously imported from ``commonmeta-py``, so
that this release line no longer depends on it (and its transitive
dependencies, e.g. ``orjson``). Behaviour matches ``commonmeta-py`` 0.180.
"""

from __future__ import annotations

import html
import json
import os
from functools import lru_cache
from typing import Any
from urllib.parse import urlparse

_CC = "https://creativecommons.org"

# Creative Commons license URLs normalized to their SPDX ``seeAlso`` URL.
NORMALIZED_LICENSES = {
    **{
        f"{_CC}/licenses/{kind}/{version}": f"{_CC}/licenses/{kind}/{version}/legalcode"
        for kind in (
            "by",
            "by-nc",
            "by-nd-nc",
            "by-nc-sa",
            "by-nd",
            "by-sa",
            "by-nc-nd",
        )
        for version in ("1.0", "2.0", "2.5", "3.0", "4.0")
    },
    f"{_CC}/licenses/by/3.0/us": f"{_CC}/licenses/by/3.0/legalcode",
    f"{_CC}/licenses/by-nc-sa/3.0/us": f"{_CC}/licenses/by-nc-sa/3.0/legalcode",
    f"{_CC}/licenses/publicdomain": f"{_CC}/licenses/publicdomain/",
    f"{_CC}/publicdomain/zero/1.0": f"{_CC}/publicdomain/zero/1.0/legalcode",
}


def wrap(item: Any) -> list[Any]:
    """Turn ``None``, a single item, or a list into a list."""
    if item is None:
        return []
    if isinstance(item, list):
        return item
    return [item]


def unwrap(lst: list[Any]) -> Any:
    """Turn a list into ``None``, its single item, or the list itself."""
    if len(lst) == 0:
        return None
    if len(lst) == 1:
        return lst[0]
    return lst


def parse_attributes(element: Any, content: str = "#text", first: bool = False) -> Any:
    """Extract the ``content`` attribute from a dict or a list of dicts/strings."""

    def parse_item(item: Any) -> Any:
        if isinstance(item, dict):
            return item.get(content, None)
        return html.unescape(item)

    if isinstance(element, dict):
        return element.get(content, None)
    if isinstance(element, list):
        arr = [parse_item(i) for i in element if i]
        return arr[0] if arr and first else unwrap(arr)
    return None


def doi_as_url(doi: str | None) -> str | None:
    """Return a DOI as a lowercase ``https://doi.org/`` URL."""
    if doi is None:
        return None
    if urlparse(doi).hostname == "doi.org":
        return doi.lower()
    return "https://doi.org/" + doi.lower()


def normalize_cc_url(url: str | None) -> str | None:
    """Normalize a license URL (https, no trailing slash, CC legalcode URL)."""
    if not isinstance(url, str):
        return None
    url = url.strip()
    if urlparse(url).scheme not in ("http", "https"):
        return None
    if url.startswith("http://"):
        url = "https://" + url[len("http://") :]
    url = url.rstrip("/")
    return NORMALIZED_LICENSES.get(url, url)


@lru_cache(maxsize=1)
def _spdx_urls_by_id() -> dict[str, str]:
    """Load the SPDX license id to URL mapping, keyed by casefolded id."""
    path = os.path.join(os.path.dirname(__file__), "spdx_licenses.json")
    with open(path, encoding="utf-8") as fp:
        licenses = json.load(fp)["licenses"]
    return {k.casefold(): v for k, v in licenses.items()}


def license_url(id_: str | None = None, link: str | None = None) -> str | None:
    """Return the URL of a license, given its SPDX id or a link to it.

    An SPDX id is looked up in the bundled SPDX license list. A link is
    normalized with :func:`normalize_cc_url`.
    """
    if id_:
        return _spdx_urls_by_id().get(id_.casefold())
    return normalize_cc_url(link)
