"""Tiny synthetic PDF builder for offline tests (no external PDF writer dependency)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

# Each positioned item is (x, baseline distance from the top edge, text) in points.
PositionedText = tuple[float, float, str]


def _escape_pdf_text(line: str) -> bytes:
    escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return escaped.encode("latin-1", errors="replace")


def build_pdf_bytes(
    pages: Sequence[Sequence[str]] | None = None,
    *,
    page_size: tuple[float, float] = (200.0, 200.0),
) -> bytes:
    """Build a minimal valid PDF whose pages contain the given ASCII text lines."""
    page_texts: list[Sequence[str]] = list(pages) if pages is not None else [[]]
    if not page_texts:
        page_texts = [[]]
    height = page_size[1]
    streams: list[bytes] = []
    for lines in page_texts:
        stream_lines = [b"BT", b"/F1 10 Tf", f"20 {height - 30:.2f} Td".encode()]
        for index, line in enumerate(lines):
            if index:
                stream_lines.append(b"0 -14 Td")
            stream_lines.append(b"(" + _escape_pdf_text(line) + b") Tj")
        stream_lines.append(b"ET")
        streams.append(b"\n".join(stream_lines) + b"\n")
    return _assemble_pdf(streams, page_size=page_size)


def build_positioned_pdf_bytes(
    pages: Sequence[Sequence[PositionedText]],
    *,
    page_size: tuple[float, float] = (300.0, 200.0),
) -> bytes:
    """Build a PDF with explicitly positioned text runs (one text object per item)."""
    height = page_size[1]
    streams: list[bytes] = []
    for items in pages:
        stream_lines = [b"BT", b"/F1 10 Tf"]
        for x, y_from_top, text in items:
            baseline_y = height - y_from_top
            stream_lines.append(f"1 0 0 1 {x:.2f} {baseline_y:.2f} Tm".encode())
            stream_lines.append(b"(" + _escape_pdf_text(text) + b") Tj")
        stream_lines.append(b"ET")
        streams.append(b"\n".join(stream_lines) + b"\n")
    return _assemble_pdf(streams, page_size=page_size)


def _assemble_pdf(
    streams: Sequence[bytes],
    *,
    page_size: tuple[float, float],
) -> bytes:
    width, height = page_size
    objects: list[bytes] = [b"", b""]  # 1 = catalog, 2 = pages placeholder
    content_ids: list[int] = []
    for stream in streams:
        body = b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"endstream"
        content_ids.append(_add_object(objects, body))

    font_id = _add_object(
        objects,
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    )
    page_ids: list[int] = []
    for content_id in content_ids:
        body = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 "
            + f"{width:.2f} {height:.2f}".encode()
            + b"] /Resources << /Font << /F1 "
            + str(font_id).encode()
            + b" 0 R >> >> /Contents "
            + str(content_id).encode()
            + b" 0 R >>"
        )
        page_ids.append(_add_object(objects, body))

    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = b" ".join(str(page_id).encode() + b" 0 R" for page_id in page_ids)
    objects[1] = (
        b"<< /Type /Pages /Kids [" + kids + b"] /Count " + str(len(page_ids)).encode() + b" >>"
    )

    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for object_id, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f"{object_id} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_position = len(output)
    output += f"xref\n0 {len(objects) + 1}\n".encode()
    output += b"0000000000 65535 f \n"
    for offset in offsets[1:]:
        output += f"{offset:010d} 00000 n \n".encode()
    output += (
        b"trailer\n<< /Size "
        + str(len(objects) + 1).encode()
        + b" /Root 1 0 R >>\nstartxref\n"
        + str(xref_position).encode()
        + b"\n%%EOF\n"
    )
    return bytes(output)


def _add_object(objects: list[bytes], body: bytes) -> int:
    objects.append(body)
    return len(objects)


def write_pdf(
    path: Path,
    pages: Sequence[Sequence[str]] | None = None,
    *,
    page_size: tuple[float, float] = (200.0, 200.0),
) -> bytes:
    data = build_pdf_bytes(pages, page_size=page_size)
    path.write_bytes(data)
    return data


def write_positioned_pdf(
    path: Path,
    pages: Sequence[Sequence[PositionedText]],
    *,
    page_size: tuple[float, float] = (300.0, 200.0),
) -> bytes:
    data = build_positioned_pdf_bytes(pages, page_size=page_size)
    path.write_bytes(data)
    return data
