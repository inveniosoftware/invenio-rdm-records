# SPDX-FileCopyrightText: 2026 KTH Royal Institute of Technology.
# SPDX-License-Identifier: MIT

"""Test publication dates with open or unknown endpoints."""

import pytest
from marshmallow import missing

from invenio_rdm_records.resources.serializers.bibtex.schema import BibTexSchema
from invenio_rdm_records.resources.serializers.csl.schema import CSLJSONSchema
from invenio_rdm_records.resources.serializers.datacite.schema import (
    DataCite43Schema,
    DataCite45Schema,
)


@pytest.mark.parametrize(
    ("publication_date", "issued", "bibtex_date", "publication_year"),
    [
        ("2020", {"date-parts": [["2020"]]}, {"year": "2020"}, "2020"),
        (
            "2020-05/2021",
            {"date-parts": [["2020", "05"], ["2021"]]},
            {"year": "2020", "month": "may"},
            "2020",
        ),
        ("2020/", {"literal": "2020/"}, {"year": "2020"}, "2020"),
        (
            "/2020-09",
            {"literal": "/2020-09"},
            {"year": "2020", "month": "sep"},
            "2020",
        ),
        ("2020/..", {"literal": "2020/.."}, {"year": "2020"}, "2020"),
        ("../2020", {"literal": "../2020"}, {"year": "2020"}, "2020"),
        ("../..", {"literal": "../.."}, missing, missing),
    ],
)
def test_serialized_publication_date(
    publication_date, issued, bibtex_date, publication_year
):
    """Use known endpoints and preserve the original interval in CSL."""
    record = {"metadata": {"publication_date": publication_date}}

    assert CSLJSONSchema().get_issued(record) == issued
    assert BibTexSchema().get_date_published(record) == bibtex_date
    assert DataCite43Schema().get_publication_year(record) == publication_year
    assert DataCite45Schema().get_publication_year(record) == publication_year
