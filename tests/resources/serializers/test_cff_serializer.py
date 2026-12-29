# SPDX-FileCopyrightText: 2023-2024 CERN.
# SPDX-License-Identifier: MIT

"""Test CFF serializer."""

import pytest
import yaml

from invenio_rdm_records.resources.serializers import CFFSerializer


def test_cff_serializer(running_app, full_record_to_dict):
    """Test JSON CLS Serializer."""
    # if the record is created this field will be present
    full_record_to_dict["id"] = "12345-abcde"
    full_record_to_dict["metadata"]["resource_type"]["id"] = "software"
    ri = full_record_to_dict["metadata"]["related_identifiers"]
    full_record_to_dict["metadata"]["related_identifiers"] = [
        *ri,
        {
            "scheme": "url",
            "identifier": "https://github.com/citation-file-format/cff-converter-python",
            "resource_type": {"id": "software"},
            "relation_type": {"id": "issupplementto"},
        },
    ]

    serializer = CFFSerializer()
    serialized_record = serializer.serialize_object(full_record_to_dict)
    assert serialized_record == (
        "abstract: <h1>A description</h1> <p>with HTML tags</p>\n"
        "authors:\n"
        "- affiliation: CERN\n"
        "  family-names: Nielsen\n"
        "  given-names: Lars Holm\n"
        "  orcid: https://orcid.org/0000-0001-8135-3489\n"
        "- family-names: Tom\n"
        "  given-names: Blabin\n"
        "- family-names: Dirk\n"
        "  given-names: Dirkin\n"
        "cff-version: 1.2.0\n"
        "doi: 10.1234/12345-abcde\n"
        "identifiers:\n"
        "- type: other\n"
        "  value: 1924MNRAS..84..308E\n"
        "keywords:\n"
        "- http://id.nlm.nih.gov/mesh/A-D000007\n"
        "- Abdominal Injuries\n"
        "- custom\n"
        "license:\n"
        "- CC-BY-4.0\n"
        "license-url: https://customlicense.org/licenses/by/4.0/\n"
        "message: If you use this software, please cite it using the metadata from this file.\n"
        "repository-code: "
        "https://github.com/citation-file-format/cff-converter-python\n"
        "title: InvenioRDM\n"
        "type: software\n"
        "version: v1.0\n"
    )


@pytest.mark.parametrize(
    "publication_date, expected",
    [
        ("2024-05-01", "2024-05-01"),
        ("2024-05", None),
        ("2024", None),
        ("2024-05-01/2024-06-01", None),
    ],
)
def test_cff_date_released(
    running_app, full_record_to_dict, publication_date, expected
):
    """Only a full date is valid in CFF."""
    full_record_to_dict["metadata"]["publication_date"] = publication_date

    result = yaml.safe_load(CFFSerializer().serialize_object(full_record_to_dict))

    assert result.get("date-released") == expected


@pytest.mark.parametrize(
    "rights, license, license_url",
    [
        ([], None, None),
        ([{"id": "mit"}, {"id": "apache-2.0"}], ["MIT", "Apache-2.0"], None),
        # License from the vocabulary, but not in the SPDX list
        (
            [{"id": "my-license", "props": {"url": "https://example.org/my-license"}}],
            None,
            "https://example.org/my-license",
        ),
        ([{"title": {"en": "No id and no link"}}], None, None),
    ],
)
def test_cff_license(running_app, full_record_to_dict, rights, license, license_url):
    """SPDX ids are in the official case, other licenses are given by their URL."""
    full_record_to_dict["metadata"]["rights"] = rights

    result = yaml.safe_load(CFFSerializer().serialize_object(full_record_to_dict))

    assert result.get("license") == license
    assert result.get("license-url") == license_url


def test_cff_repeated_keywords(running_app, full_record_to_dict):
    """The same keyword is serialized once."""
    full_record_to_dict["metadata"]["subjects"] = [
        {"subject": "custom"},
        {"id": "http://id.nlm.nih.gov/mesh/A-D000007", "subject": "custom"},
    ]

    result = yaml.safe_load(CFFSerializer().serialize_object(full_record_to_dict))

    assert result["keywords"] == ["custom", "http://id.nlm.nih.gov/mesh/A-D000007"]
