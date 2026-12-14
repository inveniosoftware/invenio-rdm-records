#
# Copyright (C) 2026 Front Matter.
#
# Invenio-RDM-Records is free software; you can redistribute it and/or modify
# it under the terms of the MIT License; see LICENSE file for more details.

"""Tests for the Schema.org serializer helpers."""

import pytest

from invenio_rdm_records.resources.serializers.schemaorg.utils import (
    doi_as_url,
    license_url,
    normalize_cc_url,
    parse_attributes,
    unwrap,
    wrap,
)


@pytest.mark.parametrize(
    "item,expected",
    [(None, []), ("a", ["a"]), ({"a": 1}, [{"a": 1}]), ([1, 2], [1, 2])],
)
def test_wrap(item, expected):
    assert wrap(item) == expected


@pytest.mark.parametrize("lst,expected", [([], None), (["a"], "a"), ([1, 2], [1, 2])])
def test_unwrap(lst, expected):
    assert unwrap(lst) == expected


@pytest.mark.parametrize(
    "element,first,expected",
    [
        (None, True, None),
        ([], True, None),
        ({"id": "dan"}, True, "dan"),
        ([{"id": "dan"}, {"id": "eng"}], True, "dan"),
        ([{"id": "dan"}, {"id": "eng"}], False, ["dan", "eng"]),
        ([{"id": "dan"}], False, "dan"),
        (["a&amp;b"], True, "a&b"),
    ],
)
def test_parse_attributes(element, first, expected):
    assert parse_attributes(element, content="id", first=first) == expected


@pytest.mark.parametrize(
    "doi,expected",
    [
        (None, None),
        ("10.5281/ZENODO.1234", "https://doi.org/10.5281/zenodo.1234"),
        ("https://doi.org/10.5281/ZENODO.1234", "https://doi.org/10.5281/zenodo.1234"),
    ],
)
def test_doi_as_url(doi, expected):
    assert doi_as_url(doi) == expected


@pytest.mark.parametrize(
    "url,expected",
    [
        (None, None),
        ("ftp://example.org/license", None),
        ("not a url", None),
        (
            "http://creativecommons.org/licenses/by/4.0/",
            "https://creativecommons.org/licenses/by/4.0/legalcode",
        ),
        (
            # commonmeta-py 0.180 wrongly mapped this to the 2.0 legalcode
            "https://creativecommons.org/licenses/by-nd/4.0",
            "https://creativecommons.org/licenses/by-nd/4.0/legalcode",
        ),
        (
            "https://creativecommons.org/publicdomain/zero/1.0/",
            "https://creativecommons.org/publicdomain/zero/1.0/legalcode",
        ),
        ("https://opensource.org/licenses/MIT/", "https://opensource.org/licenses/MIT"),
    ],
)
def test_normalize_cc_url(url, expected):
    assert normalize_cc_url(url) == expected


@pytest.mark.parametrize(
    "id_,link,expected",
    [
        ("cc-by-4.0", None, "https://creativecommons.org/licenses/by/4.0/legalcode"),
        ("MIT", None, "https://opensource.org/licenses/MIT"),
        ("mit", "https://example.org/ignored", "https://opensource.org/licenses/MIT"),
        ("not-a-license", None, None),
        (
            None,
            "http://creativecommons.org/licenses/by-sa/4.0/",
            "https://creativecommons.org/licenses/by-sa/4.0/legalcode",
        ),
        (None, None, None),
    ],
)
def test_license_url(id_, link, expected):
    assert license_url(id_=id_, link=link) == expected
