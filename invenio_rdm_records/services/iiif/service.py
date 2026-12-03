# SPDX-FileCopyrightText: 2023-2024 CERN.
# SPDX-FileCopyrightText: 2022 Universität Hamburg.
# SPDX-FileCopyrightText: 2023 Graz University of Technology.
# SPDX-License-Identifier: MIT

"""IIIF Service."""

import importlib.metadata as metadata
import io

from flask_iiif.api import IIIFImageAPIWrapper
from flask_iiif.errors import MultimediaError
from invenio_i18n import lazy_gettext as _
from invenio_records_resources.services import Service
from PIL import Image as PILImage

from ..errors import IdentifierShapeException

try:
    metadata.distribution("wand")
    from wand.exceptions import DelegateError
    from wand.image import Image

    HAS_IMAGEMAGICK = True
except (metadata.PackageNotFoundError, ImportError):
    # ImageMagick notinstalled
    HAS_IMAGEMAGICK = False

try:
    import pyvips

    HAS_VIPS = True
except ModuleNotFoundError:
    # Python module pyvips not installed
    HAS_VIPS = False
except OSError:
    # Underlying library libvips not installed
    HAS_VIPS = False


def _has_transparency(image):
    """Check whether a PIL image has an alpha channel or transparency."""
    return image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info


def _composite_on_white(image):
    """Return a PIL image with its transparency flattened onto white (RGB)."""
    flattened = PILImage.new("RGBA", image.size, (255, 255, 255, 255))
    flattened.alpha_composite(image.convert("RGBA"))
    return flattened.convert("RGB")


def _flatten_on_white(fp):
    """Return the given image with its transparency flattened onto white.

    Images without transparency are returned unchanged.
    """
    try:
        image = PILImage.open(fp)
    except (PILImage.UnidentifiedImageError, OSError):
        fp.seek(0)
        return fp

    if not _has_transparency(image):
        fp.seek(0)
        return fp

    buffer = io.BytesIO()
    _composite_on_white(image).save(buffer, format="PNG")
    buffer.seek(0)
    fp.close()
    return buffer


class IIIFService(Service):
    """IIIF service.

    This is just a thin layer on top of Flask-IIIF API.
    """

    def __init__(self, config, records_service, records_media_files_service):
        """Constructor."""
        super().__init__(config)
        self._records_service = records_service
        self._records_media_files_service = records_media_files_service

    def _iiif_uuid(self, uuid):
        """Split the uuid content.

        We assume the uuid is build as `<record|draft>:<pid_value>`.
        """
        try:
            type_, id_ = uuid.split(":")
            return type_, id_

        except ValueError as e:
            raise IdentifierShapeException(uuid, "<record|draft>:<pid_value>") from e

    def _iiif_image_uuid(self, uuid):
        """Split the uuid content.

        We assume the uuid is build as `<record|draft>:<pid_value>:<key>`.
        """
        try:
            type_, id_, key = uuid.split(":", 2)
            return type_, id_, key

        except ValueError as e:
            raise IdentifierShapeException(
                uuid, "<record|draft>:<pid_value>:<key>"
            ) from e

    def file_service(self, type_):
        """Get the correct instance of the file service, draft vs record."""
        return (
            self._records_service.files
            if type_ == "record"
            else self._records_service.draft_files
        )

    def media_files_service(self, type_):
        """Get the correct instance of the media files service, draft vs record."""
        return (
            self._records_media_files_service.files
            if type_ == "record"
            else self._records_media_files_service.draft_files
        )

    def read_record(self, identity, uuid):
        """Read the correct version of the record and its files."""
        type_, id_ = self._iiif_uuid(uuid)
        read = (
            self._records_service.read
            if type_ == "record"
            else self._records_service.read_draft
        )
        return read(identity=identity, id_=id_)

    def _open_image(self, file_):
        fp = file_.get_stream("rb")
        mimetype = file_.data["mimetype"]
        is_pdf = mimetype == "application/pdf"
        # If the file is not a PDF or text, return the file
        if mimetype not in {"application/pdf", "text/plain"}:
            return fp

        # If Wand (ImageMagick) or PyVIPS is installed, extract the first page
        if HAS_VIPS:  # prefer PyVIPS since it doesn't load the whole file in memory

            def _seek_handler(offset, whence):
                fp.seek(offset, whence)
                return fp.tell()

            source = pyvips.SourceCustom()
            source.on_read(fp.read)
            source.on_seek(_seek_handler)

            # PyVIPS returns by default the first page of the PDF
            first_page = pyvips.Image.new_from_source(source, "", access="sequential")
            # Convert to memory to be able to return a file-like object
            first_page_buf = io.BytesIO(first_page.write_to_memory())
            fp.close()
            if is_pdf:
                # PDF pages have no background of their own, so they render
                # transparent; flatten onto white like a PDF viewer does, as
                # otherwise transparent areas turn black in JPEG output.
                first_page_buf = _flatten_on_white(first_page_buf)
            return first_page_buf
        elif HAS_IMAGEMAGICK:
            try:
                # Only read the first page; otherwise ImageMagick renders every
                # page of the PDF into memory.
                if is_pdf:
                    first_page = Image(blob=fp, format="pdf[0]")
                else:
                    first_page = Image(blob=fp)
                first_page_buf = io.BytesIO()
                with first_page.convert(format="png") as converted:
                    converted.save(file=first_page_buf)
                first_page_buf.seek(0)
                fp.close()
                if is_pdf:
                    first_page_buf = _flatten_on_white(first_page_buf)
                return first_page_buf

            except DelegateError as e:
                # This can happen with unsupported file types; e.g. it has been observed
                # with PDF files
                raise MultimediaError(
                    _(
                        "The requested file cannot be transformed into PNG: %(filename)s",
                        filename=file_["key"],
                    )
                )

        return fp

    def get_file(self, identity, uuid, key=None):
        """Get the file for the given `uuid`.

        If the `uuid` has the shape `<record|draft>:<pid_value>:<key>`, then the
        `key` argument is ignored.
        If it is of the shape `<record|draft>:<pid_value>` however, the `key`
        argument is required.

        Raises:
            FileKeyNotFoundError: If the record has no file for the `key`
        """
        if key:
            type_, id_ = self._iiif_uuid(uuid)
        else:
            type_, id_, key = self._iiif_image_uuid(uuid)

        service = self.file_service(type_)
        # TODO: add cache and check if the metadata is present
        return service.get_file_content(id_=id_, file_key=key, identity=identity)

    def image_api(
        self,
        identity,
        uuid,
        region,
        size,
        rotation,
        quality,
        image_format,
    ):
        """Run the IIIF image API workflow.

        Raises:
            FileKeyNotFoundError: If the record has no file for the `key`
        """
        # Validate IIIF parameters
        IIIFImageAPIWrapper.validate_api(
            uuid=uuid,
            region=region,
            size=size,
            rotation=rotation,
            quality=quality,
            image_format=image_format,
        )

        type_, id_, key = self._iiif_image_uuid(uuid)
        service = self.file_service(type_)
        # TODO: check cache before this
        file_ = service.get_file_content(id_=id_, file_key=key, identity=identity)
        data = self._open_image(file_)
        # TODO: include image magic for pdf
        image = IIIFImageAPIWrapper.open_image(data)
        image.apply_api(
            region=region,
            size=size,
            rotation=rotation,
            quality=quality,
        )
        if image_format.lower() in ("jpg", "jpeg"):
            # JPEG has no alpha channel; flatten onto white instead of letting
            # the RGB conversion turn transparent pixels black.
            if _has_transparency(image.image):
                image.image = _composite_on_white(image.image)
        # prepare image to be serve
        to_serve = image.serve(image_format=image_format)
        image.close_image()
        return to_serve
