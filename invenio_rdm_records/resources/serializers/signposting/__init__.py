# SPDX-FileCopyrightText: 2023 Northwestern University.
# SPDX-FileCopyrightText: 2024-2025 CERN.
# SPDX-License-Identifier: MIT

"""Signposting serializers."""

from flask_resources import BaseListSchema, MarshmallowSerializer
from flask_resources.serializers import JSONSerializer, SimpleSerializer
from werkzeug.urls import iri_to_uri

from .schema import FAIRSignpostingProfileLvl2Schema, LandingPageLvl1Schema


class FAIRSignpostingProfileLvl1Serializer(MarshmallowSerializer):
    """FAIR Signposting Profile level 1 serializer."""

    def __init__(self):
        """Initialise Serializer."""
        super().__init__(
            format_serializer_cls=SimpleSerializer,
            object_schema_cls=LandingPageLvl1Schema,
            list_schema_cls=BaseListSchema,
            encoder=self.fair_signposting_tostring,
        )

    @classmethod
    def fair_signposting_tostring(cls, record):
        """Stringify a FAIR Signposting record.

        The result is used as an HTTP Link header, which must be latin-1.
        Non-ASCII characters in the links are percent-encoded, for example
        an external DOI with a non-breaking hyphen (U+2011) gives:

            <https://doi.org/10.56737/2953%E2%80%917843> ; rel="cite-as"
        """
        links = []
        for rel, values in record.items():
            for value in values:
                href = iri_to_uri(value["href"])
                link = f'<{href}> ; rel="{rel}"'
                if "type" in value:
                    link += f' ; type="{value["type"]}"'
                if "profile" in value:
                    link += f' ; profile="{value["profile"]}"'
                links.append(link)
        return " , ".join(links)


class FAIRSignpostingProfileLvl2Serializer(MarshmallowSerializer):
    """FAIR Signposting Profile level 2 serializer."""

    def __init__(self):
        """Initialise Serializer."""
        super().__init__(
            format_serializer_cls=JSONSerializer,
            object_schema_cls=FAIRSignpostingProfileLvl2Schema,
            list_schema_cls=BaseListSchema,
        )
