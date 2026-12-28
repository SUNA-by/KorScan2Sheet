from __future__ import annotations

import base64
import tempfile
from pathlib import Path

import pytest
from PIL import Image

from korscan2sheet.errors import AppError, ErrorCode, ExitCode
from korscan2sheet.io.loader import (
    LoadedPage,
    PageStream,
    open_page_stream,
    parse_pages_spec,
    resolve_page_range,
)
from tests.pdf_factory import write_pdf

# Synthetic blank PDF protected with an RC4-40 user password ("secret"),
# generated offline once so loader tests do not require a PDF writer package.
_ENCRYPTED_PDF_BASE64 = (
    "JVBERi0xLjMKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgPGFkMjhmZjg1MTY+Cj4+CmVuZG9iagoyIDAg"
    "b2JqCjw8Ci9UeXBlIC9QYWdlcwovQ291bnQgMQovS2lkcyBbIDQgMCBSIF0KPj4KZW5kb2JqCjMgMCBvYmoK"
    "PDwKL1R5cGUgL0NhdGFsb2cKL1BhZ2VzIDIgMCBSCj4+CmVuZG9iago0IDAgb2JqCjw8Ci9UeXBlIC9QYWdl"
    "Ci9SZXNvdXJjZXMgPDwKPj4KL01lZGlhQm94IFsgMC4wIDAuMCAyMDAgMjAwIF0KL1BhcmVudCAyIDAgUgo+"
    "PgplbmRvYmoKNSAwIG9iago8PAovViAxCi9SIDIKL0xlbmd0aCA0MAovUCA0Mjk0OTY3MjkyCi9GaWx0ZXIg"
    "L1N0YW5kYXJkCi9PIDxlNWE4ZDI2ODdiZDlkMGNmZjk0NmI3YWM1NWY1MTA4MWRjZjBkMTE2NTU0YzRiZmNi"
    "MGE1ZTQ0NmY2OWVhNDhhPgovVSA8ZTg2ZmUxNTJjMDE0NGNjOGYwNzBkZTc0ZTQyZTQ2ZWJkODBkMzA5NWVk"
    "OWNkMjkwY2RiMjZlOTY2MzU1MjJlMT4KPj4KZW5kb2JqCnhyZWYKMCA2CjAwMDAwMDAwMDAgNjU1MzUgZiAK"
    "MDAwMDAwMDAxNSAwMDAwMCBuIAowMDAwMDAwMDU5IDAwMDAwIG4gCjAwMDAwMDAxMTggMDAwMDAgbiAKMDAw"
    "MDAwMDE2NyAwMDAwMCBuIAowMDAwMDAwMjYxIDAwMDAwIG4gCnRyYWlsZXIKPDwKL1NpemUgNgovUm9vdCAz"
    "IDAgUgovSW5mbyAxIDAgUgovSUQgWyA8MzUzOTYzMzIzMDYyNjI2MTY1NjMzODMyNjUzMTYyMzU2MzM2MzM2"
    "MzYxNjI2NTY2MzU2MTY2NjE2NTY2MzEzMT4gPDM1Mzk2MzMyMzA2MjYyNjE2NTYzMzgzMjY1MzE2MjM1NjMz"
    "NjMzNjM2MTYyNjU2NjM1NjE2NjYxNjU2NjMxMzE+IF0KL0VuY3J5cHQgNSAwIFIKPj4Kc3RhcnR4cmVmCjQ3"
    "NQolJUVPRgo="
)


def _write_image(
    path: Path,
    size: tuple[int, int] = (32, 24),
    color: tuple[int, int, int] | str = "white",
) -> Path:
    Image.new("RGB", size, color).save(path)
    return path


def _write_multipage_tiff(path: Path) -> Path:
    colors = ((255, 0, 0), (0, 128, 0), (0, 0, 255))
    frames = [Image.new("RGB", (24, 16), color) for color in colors]
    frames[0].save(path, save_all=True, append_images=frames[1:])
    return path


def test_parse_pages_spec_converts_to_sorted_zero_based_indices() -> None:
    assert parse_pages_spec(None) is None
    assert parse_pages_spec("1-3,5") == [0, 1, 2, 4]
    assert parse_pages_spec(" 2 , 1-2 ") == [0, 1]
    assert parse_pages_spec("4") == [3]
    assert parse_pages_spec("3-3") == [2]


@pytest.mark.parametrize(
    "spec",
    ["", "   ", "0", "3-1", "a", "1,,2", "1-", "-2", "1-2-3", "1.5"],
)
def test_parse_pages_spec_rejects_invalid_syntax(spec: str) -> None:
    with pytest.raises(AppError) as exc:
        parse_pages_spec(spec)
    assert exc.value.code == ErrorCode.E_INVALID_OPTION
    assert exc.value.exit_code == ExitCode.INPUT_ERROR


def test_resolve_page_range_validates_bounds() -> None:
    assert resolve_page_range(None, 3) == [0, 1, 2]
    assert resolve_page_range("1-3", 3) == [0, 1, 2]

    with pytest.raises(AppError) as exc:
        resolve_page_range("4", 3)
    assert exc.value.code == ErrorCode.E_INVALID_OPTION
    assert exc.value.exit_code == ExitCode.INPUT_ERROR
    assert exc.value.context["page"] == 4
    assert exc.value.context["page_count"] == 3

    with pytest.raises(AppError) as range_exc:
        resolve_page_range("1-4", 3)
    assert range_exc.value.code == ErrorCode.E_INVALID_OPTION


def test_missing_input_raises_input_not_found(tmp_path: Path) -> None:
    with pytest.raises(AppError) as exc:
        with open_page_stream(tmp_path / "missing.png"):
            pass
    assert exc.value.code == ErrorCode.E_INPUT_NOT_FOUND
    assert exc.value.exit_code == ExitCode.INPUT_ERROR


def test_unsupported_extension_raises(tmp_path: Path) -> None:
    path = tmp_path / "notes.txt"
    path.write_text("hello", encoding="utf-8")
    with pytest.raises(AppError) as exc:
        with open_page_stream(path):
            pass
    assert exc.value.code == ErrorCode.E_UNSUPPORTED_FORMAT
    assert exc.value.exit_code == ExitCode.INPUT_ERROR


@pytest.mark.parametrize(
    ("suffix", "format_name"),
    [
        (".png", "PNG"),
        (".jpg", "JPEG"),
        (".jpeg", "JPEG"),
        (".tiff", "TIFF"),
        (".tif", "TIFF"),
        (".bmp", "BMP"),
        (".webp", "WEBP"),
    ],
)
def test_supported_image_formats_load(
    tmp_path: Path,
    suffix: str,
    format_name: str,
) -> None:
    path = tmp_path / f"scan{suffix}"
    Image.new("RGB", (18, 12), (1, 2, 3)).save(path, format=format_name)

    with open_page_stream(path) as stream:
        page = next(stream)
        try:
            assert page.source_kind == "image"
            assert (page.width, page.height) == (18, 12)
            assert page.image is not None
            assert page.image.size == (18, 12)
        finally:
            page.release()


def test_single_png_loads_pixels_and_releases(tmp_path: Path) -> None:
    path = _write_image(tmp_path / "scan.png", (32, 24), (10, 20, 30))

    with open_page_stream(path) as stream:
        assert isinstance(stream, PageStream)
        assert stream.page_count == 1
        assert stream.selected_indices == [0]
        assert stream.workspace.is_dir()
        pages = list(stream)

    assert len(pages) == 1
    page = pages[0]
    assert isinstance(page, LoadedPage)
    assert page.page_index == 0
    assert page.source_kind == "image"
    assert (page.width, page.height) == (32, 24)
    assert page.text == ""
    assert page.page_width_pt is None
    assert page.image is not None
    assert page.image.size == (32, 24)
    assert page.image.getpixel((0, 0)) == (10, 20, 30)
    page.release()
    assert page.image is None


def test_jpeg_applies_exif_orientation(tmp_path: Path) -> None:
    path = tmp_path / "rotated.jpg"
    image = Image.new("RGB", (40, 20), (255, 0, 0))
    exif = image.getexif()
    exif[274] = 6  # Rotate 90° CW when displaying; stored size is landscape.
    image.save(path, exif=exif)

    with open_page_stream(path) as stream:
        page = next(stream)
    try:
        assert page.image is not None
        assert (page.width, page.height) == (20, 40)
        assert page.image.size == (20, 40)
    finally:
        page.release()


def test_multipage_tiff_streams_each_frame(tmp_path: Path) -> None:
    path = _write_multipage_tiff(tmp_path / "multi.tiff")

    seen: list[tuple[int, int, int, tuple[int, int, int]]] = []
    with open_page_stream(path) as stream:
        assert stream.page_count == 3
        assert stream.selected_indices == [0, 1, 2]
        for page in stream:
            assert page.image is not None
            seen.append((page.page_index, page.width, page.height, page.image.getpixel((0, 0))))
            page.release()

    assert seen == [
        (0, 24, 16, (255, 0, 0)),
        (1, 24, 16, (0, 128, 0)),
        (2, 24, 16, (0, 0, 255)),
    ]


def test_multipage_tiff_pages_filter_selects_frames(tmp_path: Path) -> None:
    path = _write_multipage_tiff(tmp_path / "multi.tif")

    seen: list[tuple[int, tuple[int, int, int]]] = []
    with open_page_stream(path, pages="2-3") as stream:
        assert stream.page_count == 3
        assert stream.selected_indices == [1, 2]
        for page in stream:
            assert page.image is not None
            seen.append((page.page_index, page.image.getpixel((0, 0))))
            page.release()

    assert seen == [(1, (0, 128, 0)), (2, (0, 0, 255))]


def test_pdf_streams_pages_with_text_and_pt_sizes(tmp_path: Path) -> None:
    path = tmp_path / "doc.pdf"
    write_pdf(
        path,
        [["Digital text page with enough characters for triage"], []],
        page_size=(200.0, 200.0),
    )

    with open_page_stream(path, dpi=72) as stream:
        assert stream.page_count == 2
        pages = list(stream)

    assert [page.page_index for page in pages] == [0, 1]
    first, second = pages
    try:
        for page in pages:
            assert page.source_kind == "pdf"
            assert page.page_width_pt == 200.0
            assert page.page_height_pt == 200.0
            assert (page.width, page.height) == (200, 200)
            assert page.image is not None
        assert "Digital text page" in first.text
        assert first.image_coverage == 0.0
        assert second.text == ""
    finally:
        for page in pages:
            page.release()


def test_pdf_render_images_false_skips_bitmaps(tmp_path: Path) -> None:
    path = tmp_path / "doc.pdf"
    write_pdf(path, [["Inspect only text"]], page_size=(200.0, 200.0))

    with open_page_stream(path, dpi=144, render_images=False) as stream:
        page = next(stream)
        assert page.image is None
        assert (page.width, page.height) == (400, 400)
        assert "Inspect only text" in page.text


def test_pdf_image_coverage_detects_full_page_scan(tmp_path: Path) -> None:
    path = tmp_path / "scan.pdf"
    Image.new("RGB", (100, 100), "white").save(path, "PDF")

    with open_page_stream(path, dpi=72) as stream:
        page = next(stream)
        try:
            assert page.text == ""
            assert page.image_coverage == pytest.approx(1.0)
        finally:
            page.release()


def test_loader_rejects_out_of_range_pages(tmp_path: Path) -> None:
    path = tmp_path / "two.pdf"
    write_pdf(path, [[], []])

    with pytest.raises(AppError) as exc:
        with open_page_stream(path, pages="3"):
            pass
    assert exc.value.code == ErrorCode.E_INVALID_OPTION
    assert exc.value.context["page"] == 3
    assert exc.value.context["page_count"] == 2


def test_image_pixel_limit_exceeded(tmp_path: Path) -> None:
    path = _write_image(tmp_path / "big.png", (100, 100), "white")

    with pytest.raises(AppError) as exc:
        with open_page_stream(path, max_pixels=9_999) as stream:
            list(stream)
    assert exc.value.code == ErrorCode.E_PAGE_LIMIT_EXCEEDED
    assert exc.value.exit_code == ExitCode.INPUT_ERROR
    assert exc.value.context["pixels"] == 10_000


def test_pdf_pixel_limit_exceeded(tmp_path: Path) -> None:
    path = tmp_path / "page.pdf"
    write_pdf(path, [[]], page_size=(200.0, 200.0))

    with pytest.raises(AppError) as exc:
        with open_page_stream(path, dpi=72, max_pixels=39_999) as stream:
            list(stream)
    assert exc.value.code == ErrorCode.E_PAGE_LIMIT_EXCEEDED
    assert exc.value.context["pixels"] == 40_000
    assert exc.value.context["max_pixels"] == 39_999


def test_corrupt_pdf_raises_pdf_corrupt(tmp_path: Path) -> None:
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.4\nthis is not a valid pdf\n")

    with pytest.raises(AppError) as exc:
        with open_page_stream(path):
            pass
    assert exc.value.code == ErrorCode.E_PDF_CORRUPT
    assert exc.value.exit_code == ExitCode.INPUT_ERROR


def test_corrupt_image_raises_pdf_corrupt(tmp_path: Path) -> None:
    truncated = tmp_path / "truncated.png"
    truncated.write_bytes(b"\x89PNG\r\n\x1a\nnotreally")
    with pytest.raises(AppError) as exc:
        with open_page_stream(truncated) as stream:
            list(stream)
    assert exc.value.code == ErrorCode.E_PDF_CORRUPT
    assert exc.value.exit_code == ExitCode.INPUT_ERROR

    garbage = tmp_path / "garbage.webp"
    garbage.write_bytes(b"this is not an image")
    with pytest.raises(AppError) as garbage_exc:
        with open_page_stream(garbage):
            pass
    assert garbage_exc.value.code == ErrorCode.E_PDF_CORRUPT


def test_encrypted_pdf_raises_pdf_encrypted(tmp_path: Path) -> None:
    path = tmp_path / "encrypted.pdf"
    path.write_bytes(base64.b64decode(_ENCRYPTED_PDF_BASE64))

    with pytest.raises(AppError) as exc:
        with open_page_stream(path):
            pass
    assert exc.value.code == ErrorCode.E_PDF_ENCRYPTED
    assert exc.value.exit_code == ExitCode.INPUT_ERROR
    assert exc.value.__cause__ is not None


def test_temp_workspace_is_removed_on_success_error_and_early_close(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    image_path = _write_image(tmp_path / "sample.png", (16, 16), "white")

    with open_page_stream(image_path) as stream:
        workspace = stream.workspace
        assert workspace.is_dir()
        assert workspace.parent == scratch
        list(stream)
    assert not workspace.exists()
    assert list(scratch.iterdir()) == []

    with pytest.raises(RuntimeError):
        with open_page_stream(image_path) as failing_stream:
            next(failing_stream)
            assert failing_stream.workspace.is_dir()
            raise RuntimeError("consumer failure")
    assert list(scratch.iterdir()) == []

    with open_page_stream(image_path) as early_stream:
        page = next(early_stream)
        early_workspace = early_stream.workspace
        page.release()
        early_stream.close()
        assert early_workspace.is_dir()
    assert not early_workspace.exists()
    assert list(scratch.iterdir()) == []
