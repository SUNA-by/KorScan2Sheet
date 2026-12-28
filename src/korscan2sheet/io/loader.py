from __future__ import annotations

import math
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Literal

import pypdfium2 as pdfium
from PIL import Image, ImageOps, UnidentifiedImageError

from korscan2sheet.core.security import (
    DEFAULT_MAX_PIXELS,
    validate_input_extension,
    validate_pixel_limit,
)
from korscan2sheet.errors import AppError, ErrorCode

__all__ = [
    "LoadedPage",
    "PageStream",
    "open_page_stream",
    "parse_pages_spec",
    "resolve_page_range",
]

SourceKind = Literal["image", "pdf"]

# PDFium error codes: 4 = incorrect password, 5 = unsupported security scheme.
_PDF_ENCRYPTED_ERROR_CODES = frozenset({4, 5})


def parse_pages_spec(spec: str | None) -> list[int] | None:
    """Parse a 1-based page selection like ``1-3,5`` into 0-based page indices.

    ``None`` means "all pages" and returns ``None``. Syntax errors raise
    ``E_INVALID_OPTION`` so CLI and library callers get the same exit code.
    """
    if spec is None:
        return None
    text = spec.strip()
    if not text:
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            "Page range is empty",
            hint="Use a 1-based page range such as 1-3,5.",
            context={"pages": spec},
        )
    indices: set[int] = set()
    for raw_token in text.split(","):
        token = raw_token.strip()
        if not token:
            raise _invalid_pages(spec, f"Empty token in page range: {spec!r}")
        if "-" in token:
            bounds = token.split("-")
            if len(bounds) != 2:
                raise _invalid_pages(spec, f"Invalid page range token: {token!r}")
            start = _parse_positive_int(bounds[0].strip(), spec)
            end = _parse_positive_int(bounds[1].strip(), spec)
            if start > end:
                raise _invalid_pages(spec, f"Page range start exceeds end: {token!r}")
            indices.update(range(start - 1, end))
        else:
            indices.add(_parse_positive_int(token, spec) - 1)
    return sorted(indices)


def resolve_page_range(spec: str | None, page_count: int) -> list[int]:
    """Return validated 0-based indices for ``spec`` against ``page_count``."""
    if page_count <= 0:
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            "Input contains no pages",
            context={"page_count": page_count},
        )
    parsed = parse_pages_spec(spec)
    if parsed is None:
        return list(range(page_count))
    for index in parsed:
        if index >= page_count:
            raise AppError(
                ErrorCode.E_INVALID_OPTION,
                f"Page {index + 1} is out of range (document has {page_count} page(s))",
                hint=f"Use page numbers between 1 and {page_count}.",
                context={"page": index + 1, "page_count": page_count},
            )
    return parsed


@dataclass
class LoadedPage:
    """One lazily decoded page image plus extracted text metadata."""

    page_index: int
    source_kind: SourceKind
    image: Image.Image | None
    width: int
    height: int
    text: str = ""
    page_width_pt: float | None = None
    page_height_pt: float | None = None
    image_coverage: float = 0.0

    def release(self) -> None:
        """Close the pixel buffer as soon as the page has been processed."""
        image = self.image
        if image is not None:
            image.close()
            self.image = None


class PageStream(Iterator[LoadedPage]):
    """Page-by-page iterator tied to a temporary workspace lifetime."""

    def __init__(
        self,
        *,
        page_count: int,
        selected_indices: list[int],
        workspace: Path,
        iterator: Iterator[LoadedPage],
    ) -> None:
        self.page_count = page_count
        self.selected_indices = selected_indices
        self.workspace = workspace
        self._iterator = iterator
        self._closed = False

    def __iter__(self) -> PageStream:
        return self

    def __next__(self) -> LoadedPage:
        if self._closed:
            raise StopIteration
        try:
            return next(self._iterator)
        except StopIteration:
            self.close()
            raise
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        close = getattr(self._iterator, "close", None)
        if close is not None:
            close()

    def __enter__(self) -> PageStream:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


@contextmanager
def open_page_stream(
    input_path: str | Path,
    *,
    pages: str | None = None,
    dpi: int = 300,
    max_pixels: int = DEFAULT_MAX_PIXELS,
    render_images: bool = True,
) -> Iterator[PageStream]:
    """Open a PDF/image and stream selected pages one at a time.

    A ``TemporaryDirectory`` workspace is created for the stream and removed when
    the context exits, including on errors and early ``close()`` calls. Only the
    current page bitmap is kept alive; frames are decoded/rendered on demand.
    """
    path = _validate_input_path(input_path)
    suffix = validate_input_extension(path)
    with tempfile.TemporaryDirectory(prefix="korscan2sheet-") as tmp:
        workspace = Path(tmp)
        if suffix == ".pdf":
            document = _open_pdf(path)
            try:
                try:
                    page_count = len(document)
                except pdfium.PdfiumError as exc:
                    raise _corrupt_pdf(path, exc) from exc
                selected = resolve_page_range(pages, page_count)
                iterator = _iter_pdf_pages(
                    document,
                    selected,
                    dpi=dpi,
                    max_pixels=max_pixels,
                    render_images=render_images,
                )
                stream = PageStream(
                    page_count=page_count,
                    selected_indices=selected,
                    workspace=workspace,
                    iterator=iterator,
                )
                try:
                    yield stream
                finally:
                    stream.close()
            finally:
                document.close()
        else:
            frame_count = _image_frame_count(path)
            selected = resolve_page_range(pages, frame_count)
            stream = PageStream(
                page_count=frame_count,
                selected_indices=selected,
                workspace=workspace,
                iterator=_iter_image_pages(
                    path,
                    selected,
                    max_pixels=max_pixels,
                    render_images=render_images,
                ),
            )
            try:
                yield stream
            finally:
                stream.close()


def _invalid_pages(spec: str, message: str) -> AppError:
    return AppError(
        ErrorCode.E_INVALID_OPTION,
        message,
        hint="Use a 1-based page range such as 1-3,5.",
        context={"pages": spec},
    )


def _parse_positive_int(raw: str, spec: str) -> int:
    if not raw or not raw.isascii() or not raw.isdigit():
        raise _invalid_pages(spec, f"Invalid page number: {raw!r}")
    value = int(raw)
    if value < 1:
        raise _invalid_pages(spec, "Page numbers are 1-based and must be >= 1")
    return value


def _validate_input_path(input_path: str | Path) -> Path:
    path = Path(input_path)
    if not path.is_file():
        raise AppError(
            ErrorCode.E_INPUT_NOT_FOUND,
            f"Input file not found: {path.name}",
            hint="Check the input path and retry.",
            context={"input": path.name},
        )
    return path


def _open_pdf(path: Path) -> pdfium.PdfDocument:
    try:
        return pdfium.PdfDocument(path)
    except pdfium.PdfiumError as exc:
        err_code = getattr(exc, "err_code", None)
        if err_code in _PDF_ENCRYPTED_ERROR_CODES:
            raise AppError(
                ErrorCode.E_PDF_ENCRYPTED,
                "PDF is encrypted and requires a password",
                hint="Remove the password protection and retry.",
                context={"input": path.name},
                cause=exc,
            ) from exc
        raise _corrupt_pdf(path, exc) from exc
    except OSError as exc:
        raise _corrupt_pdf(path, exc) from exc


def _image_frame_count(path: Path) -> int:
    try:
        with Image.open(path) as image:
            return max(1, int(getattr(image, "n_frames", 1)))
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise _corrupt_image(path, exc) from exc


def _iter_image_pages(
    path: Path,
    indices: list[int],
    *,
    max_pixels: int,
    render_images: bool,
) -> Iterator[LoadedPage]:
    try:
        with Image.open(path) as image:
            for frame_index in indices:
                try:
                    image.seek(frame_index)
                    image.load()
                    validate_pixel_limit(image.width, image.height, max_pixels=max_pixels)
                    oriented = ImageOps.exif_transpose(image)
                    if oriented is image:
                        oriented = image.copy()
                    width, height = oriented.size
                    validate_pixel_limit(width, height, max_pixels=max_pixels)
                except AppError:
                    raise
                except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
                    raise _corrupt_image(path, exc, page_index=frame_index) from exc
                try:
                    yield LoadedPage(
                        page_index=frame_index,
                        source_kind="image",
                        image=oriented if render_images else None,
                        width=int(width),
                        height=int(height),
                    )
                finally:
                    if not render_images:
                        oriented.close()
    except AppError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        raise _corrupt_image(path, exc) from exc


def _iter_pdf_pages(
    document: pdfium.PdfDocument,
    indices: list[int],
    *,
    dpi: int,
    max_pixels: int,
    render_images: bool,
) -> Iterator[LoadedPage]:
    scale = dpi / 72.0
    for page_index in indices:
        try:
            pdf_page = document.get_page(page_index)
        except pdfium.PdfiumError as exc:
            raise _corrupt_pdf_page(page_index, exc) from exc
        try:
            try:
                raw_width_pt, raw_height_pt = pdf_page.get_size()
                width_pt = float(raw_width_pt)
                height_pt = float(raw_height_pt)
                textpage = pdf_page.get_textpage()
                try:
                    text = textpage.get_text_range()
                finally:
                    textpage.close()
                coverage = _pdf_image_coverage(pdf_page, width_pt, height_pt)
                expected_width = max(1, math.ceil(width_pt * scale))
                expected_height = max(1, math.ceil(height_pt * scale))
                validate_pixel_limit(expected_width, expected_height, max_pixels=max_pixels)
                if render_images:
                    bitmap = pdf_page.render(scale=scale)
                    try:
                        rendered = bitmap.to_pil().copy()
                    finally:
                        bitmap.close()
                    width = int(rendered.width)
                    height = int(rendered.height)
                    validate_pixel_limit(width, height, max_pixels=max_pixels)
                    image: Image.Image | None = rendered
                else:
                    width = expected_width
                    height = expected_height
                    image = None
            except AppError:
                raise
            except pdfium.PdfiumError as exc:
                raise _corrupt_pdf_page(page_index, exc) from exc
        finally:
            pdf_page.close()
        yield LoadedPage(
            page_index=page_index,
            source_kind="pdf",
            image=image,
            width=width,
            height=height,
            text=text,
            page_width_pt=width_pt,
            page_height_pt=height_pt,
            image_coverage=coverage,
        )


def _pdf_image_coverage(
    pdf_page: pdfium.PdfPage,
    width_pt: float,
    height_pt: float,
) -> float:
    page_area = width_pt * height_pt
    if page_area <= 0:
        return 0.0
    covered = 0.0
    try:
        for obj in pdf_page.get_objects():
            if not isinstance(obj, pdfium.PdfImage):
                continue
            try:
                left, bottom, right, top = obj.get_bounds()
                clipped_width = max(0.0, min(float(right), width_pt) - max(float(left), 0.0))
                clipped_height = max(0.0, min(float(top), height_pt) - max(float(bottom), 0.0))
                covered += clipped_width * clipped_height
            finally:
                obj.close()
    except pdfium.PdfiumError:
        return 0.0
    return min(1.0, covered / page_area)


def _corrupt_pdf(path: Path, exc: BaseException) -> AppError:
    return AppError(
        ErrorCode.E_PDF_CORRUPT,
        "Failed to open PDF: file is corrupt or unsupported",
        hint="Check that the PDF is valid and not truncated.",
        context={"input": path.name},
        cause=exc,
    )


def _corrupt_pdf_page(page_index: int, exc: BaseException) -> AppError:
    return AppError(
        ErrorCode.E_PDF_CORRUPT,
        f"Failed to read PDF page {page_index + 1}",
        hint="Check that the PDF is valid and not truncated.",
        context={"page_index": page_index},
        cause=exc,
    )


def _corrupt_image(
    path: Path,
    exc: BaseException,
    *,
    page_index: int | None = None,
) -> AppError:
    context: dict[str, object] = {"input": path.name}
    if page_index is not None:
        context["page_index"] = page_index
    return AppError(
        ErrorCode.E_PDF_CORRUPT,
        "Failed to decode image: file is corrupt or unsupported",
        hint="Check that the image is valid and not truncated.",
        context=context,
        cause=exc,
    )
