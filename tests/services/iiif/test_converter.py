# SPDX-FileCopyrightText: 2026 CERN.
# SPDX-License-Identifier: MIT

"""Tests for the pyramidal TIFF converter."""

import io

import pytest

from invenio_rdm_records.services.iiif.converter import HAS_VIPS, PyVIPSImageConverter

pytestmark = pytest.mark.skipif(not HAS_VIPS, reason="pyvips/libvips not installed")

if HAS_VIPS:
    import pyvips

RED, WHITE = [255, 0, 0], [255, 255, 255]


def _solid(values, fmt="uchar", interpretation=None, size=600):
    """Solid image with the given band values."""
    image = (pyvips.Image.black(size, size) + values).cast(fmt)
    return image.copy(interpretation=interpretation) if interpretation else image


def _convert(image, tmp_path, saver="tiffsave_buffer"):
    """Encode the image, convert it and return the output's full-res page."""
    out = tmp_path / "out.ptif"
    source = io.BytesIO(getattr(image, saver)())
    assert PyVIPSImageConverter().convert(source, out.open("w+b"))
    return out, pyvips.Image.new_from_file(str(out), page=0)


def test_convert_default_params(app, tmp_path):
    out, image = _convert(_solid(RED, size=1000), tmp_path)

    assert out.read_bytes()[:4] == b"II+\x00"  # BigTIFF
    assert (image.width, image.height, image.bands) == (1000, 1000, 3)
    assert pyvips.Image.new_from_file(str(out)).get("n-pages") == 3


@pytest.mark.parametrize(
    "build,bands,expected",
    [
        # 16-bit RGB
        (lambda: _solid([65535, 0, 0], "ushort", "rgb16"), 3, RED),
        # 16-bit greyscale
        (lambda: _solid([32896], "ushort", "grey16"), 1, [128]),
        # CMYK without a profile: magenta + yellow, via libvips' built-in CMYK profile
        (lambda: _solid([0, 255, 255, 0], interpretation="cmyk"), 3, [232, 31, 42]),
        # wide gamut with an embedded profile
        (lambda: _solid(RED, interpretation="srgb").icc_transform("p3"), 3, RED),
        # fully transparent RGBA
        (lambda: _solid([0, 0, 0, 0], interpretation="srgb"), 3, WHITE),
        # fully transparent grey + alpha
        (lambda: _solid([0, 0], interpretation="b-w"), 1, [255]),
    ],
)
def test_convert_normalizes(app, tmp_path, build, bands, expected):
    _, image = _convert(build(), tmp_path)

    assert (image.bands, image.format) == (bands, "uchar")
    # JPEG is lossy: compare the mean of each band with some tolerance
    assert [round(image[i].avg()) for i in range(bands)] == pytest.approx(
        expected, abs=3
    )


def test_convert_strips_metadata(app, tmp_path):
    image = _solid(RED, interpretation="srgb").copy()
    image.set_type(pyvips.GValue.blob_type, "xmp-data", b"<x:xmpmeta/>")
    image.set_type(pyvips.GValue.gint_type, "orientation", 6)

    _, out = _convert(image, tmp_path)

    assert "xmp-data" not in out.get_fields()
    assert out.get("orientation") == 1
