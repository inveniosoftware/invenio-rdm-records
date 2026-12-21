# SPDX-FileCopyrightText: 2024 CERN.
# SPDX-License-Identifier: MIT

"""IIIF Tiles converter."""

from flask import current_app

try:
    import pyvips

    HAS_VIPS = True
except ModuleNotFoundError:
    # Python module pyvips not installed
    HAS_VIPS = False
except OSError:
    # Underlying library libvips not installed
    HAS_VIPS = False


class ImageConverter:
    """Base class for Image converters."""

    default_params = {}

    def __init__(self, params=None):
        """Constructor."""
        self._params = params

    @property
    def params(self):
        """Get converter parameters."""
        return (
            self._params
            or current_app.config.get("IIIF_TILES_CONVERTER_PARAMS", {})
            or self.default_params
        )

    def convert(self, in_stream, out_stream) -> bool:
        """Convert image."""
        raise NotImplementedError()


class PyVIPSImageConverter(ImageConverter):
    """PyVIPS image converter for pyramidal tifs."""

    default_params = {
        "compression": "jpeg",
        "Q": 85,
        "tile_width": 256,
        "tile_height": 256,
        "bigtiff": True,
    }

    @staticmethod
    def normalize(image):
        """Convert to 8-bit sRGB (or greyscale) without metadata, transparency on white.

        JPEG tiles can't hold alpha, CMYK or 16-bit samples, and IIPImage serves stored
        tiles as-is, so anything else is displayed with wrong colours.
        """
        grey = image.bands - image.hasalpha() == 1
        if image.get_typeof("icc-profile-data"):
            # Also replaces large embedded profiles, which are copied to every level.
            image = image.icc_transform(
                "srgb", embedded=True, intent="perceptual", depth=8
            )
        elif image.interpretation not in ("srgb", "b-w") or image.format != "uchar":
            image = image.colourspace("srgb")
        if grey:
            image = image.colourspace("b-w")
        if image.hasalpha():
            image = image.flatten(background=[255] * (image.bands - 1))
        image = image.cast("uchar").copy()
        # Not needed for display, written to every level, and some IIIF servers
        # fail to parse what libvips writes back.
        for field in image.get_fields():
            if field in (
                "exif-data",
                "xmp-data",
                "iptc-data",
                "orientation",
            ) or field.startswith("exif-"):
                image.remove(field)
        return image

    @staticmethod
    def fp_source(input_file):
        """File-like source generator for pyvips."""

        def read_handler(size):
            return input_file.read(size)

        # seek is optional, but may improve performance by reducing buffering
        def seek_handler(offset, whence):
            input_file.seek(offset, whence)
            return input_file.tell()

        source = pyvips.SourceCustom()
        source.on_read(read_handler)
        source.on_seek(seek_handler)

        return source

    @staticmethod
    def fp_target(output_file):
        """File-like target generator for pyvips."""

        def write_handler(chunk):
            return output_file.write(chunk)

        def read_handler(size):
            return output_file.read(size)

        def seek_handler(offset, whence):
            output_file.seek(offset, whence)
            return output_file.tell()

        def end_handler():
            try:
                output_file.close()
            except IOError:
                return -1
            else:
                return 0

        target = pyvips.TargetCustom()
        target.on_write(write_handler)
        target.on_read(read_handler)
        target.on_seek(seek_handler)
        target.on_end(end_handler)

        return target

    def convert(self, in_stream, out_stream):
        """Convert to ptifs."""
        if not HAS_VIPS:
            return

        try:
            source = self.fp_source(in_stream)
            target = self.fp_target(out_stream)

            image = pyvips.Image.new_from_source(source, "", access="sequential")
            image = self.normalize(image)
            image.tiffsave_target(target, tile=True, pyramid=True, **self.params)
            return True
        except Exception:
            current_app.logger.exception("Image processing with pyvips failed")
            return False
