from __future__ import annotations

import hashlib
import io
import os
import random
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from korscan2sheet.errors import AppError, ErrorCode
from korscan2sheet.ir import BBox, PageIR, TableCell, TableIR, TextBlock

__all__ = [
    "FICTIONAL_BUSINESS_NUMBER",
    "PRESETS",
    "TEMPLATES",
    "SyntheticSample",
    "discover_korean_font",
    "generate_dataset",
    "generate_sample",
    "load_font",
    "normalize_presets",
    "normalize_templates",
]

TEMPLATES: tuple[str, ...] = (
    "invoice_simple",
    "merged_header",
    "receipt_narrow",
    "official_mixed",
)
PRESETS: tuple[str, ...] = (
    "clean",
    "rotate_3deg",
    "noise_blur",
    "jpeg_lowq",
    "red_stamp",
    "mixed_dpi",
)

FICTIONAL_BUSINESS_NUMBER: Final = "000-00-00000"
_GT_ENGINE_NAME: Final = "synthetic_gt"
_A4_WIDTH: Final = 1240
_A4_HEIGHT: Final = 1754
_RECEIPT_WIDTH: Final = 640
_RECEIPT_HEIGHT: Final = 1200
_BLACK: Final = (20, 20, 20)
_GRID_COLOR: Final = (55, 55, 55)
_HEADER_FILL: Final = (236, 236, 236)
_WHITE: Final = (255, 255, 255)
_STAMP_COLOR: Final = (190, 30, 40, 200)

BlockRole = Literal["heading", "paragraph", "list_item", "header", "footer", "caption"]
FontType = ImageFont.FreeTypeFont | ImageFont.ImageFont


@dataclass
class SyntheticSample:
    """One generated document image paired with its clean-layout ground truth.

    Degradation presets may rotate or resample the image, so ground-truth
    dimensions and bboxes describe the undegraded logical layout while the
    text/table structure remains the reference for OCR metrics.
    """

    sample_id: str
    template: str
    preset: str
    seed: int
    image: Image.Image
    ground_truth: PageIR

    def ground_truth_dict(self) -> dict[str, object]:
        return self.ground_truth.model_dump(mode="json")


@dataclass(frozen=True)
class _Layout:
    width: int
    height: int
    blocks: list[TextBlock]
    tables: list[TableIR]


class _FontCache:
    """Loads each font size once per rendered page."""

    def __init__(self, font_path: Path | None) -> None:
        self._font_path = font_path
        self._cache: dict[int, FontType] = {}

    def get(self, size: int) -> FontType:
        key = max(1, int(size))
        cached = self._cache.get(key)
        if cached is None:
            cached = _load_font_for_path(key, self._font_path)
            self._cache[key] = cached
        return cached


def discover_korean_font() -> Path | None:
    """Return the first loadable Korean-capable system font, if any."""
    for candidate in _font_candidates():
        if not candidate.is_file():
            continue
        try:
            ImageFont.truetype(str(candidate), 16)
        except OSError:
            continue
        return candidate
    return None


def load_font(size: int) -> FontType:
    """Load a system Korean font at ``size`` or fall back to Pillow's default."""
    return _load_font_for_path(size, discover_korean_font())


def normalize_templates(values: Sequence[str] | str | None) -> tuple[str, ...]:
    return _normalize_selection(values, TEMPLATES, "template")


def normalize_presets(values: Sequence[str] | str | None) -> tuple[str, ...]:
    return _normalize_selection(values, PRESETS, "preset")


def generate_dataset(
    templates: Sequence[str] | str | None = None,
    presets: Sequence[str] | str | None = None,
    seed: int = 42,
) -> Iterator[SyntheticSample]:
    """Yield samples deterministically in template-major, preset-minor order."""
    selected_templates = normalize_templates(templates)
    selected_presets = normalize_presets(presets)

    def _iterator() -> Iterator[SyntheticSample]:
        for template in selected_templates:
            for preset in selected_presets:
                yield generate_sample(template, preset, seed)

    return _iterator()


def generate_sample(template: str, preset: str = "clean", seed: int = 42) -> SyntheticSample:
    """Generate one synthetic document image and its PageIR ground truth."""
    if template not in TEMPLATES:
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            f"Unknown benchmark template: {template}",
            hint=f"Choose from: {', '.join(TEMPLATES)}",
            context={"template": template, "allowed": list(TEMPLATES)},
        )
    if preset not in PRESETS:
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            f"Unknown degradation preset: {preset}",
            hint=f"Choose from: {', '.join(PRESETS)}",
            context={"preset": preset, "allowed": list(PRESETS)},
        )

    content_rng = random.Random(_seed_int(seed, template, "content"))
    layout = _TEMPLATE_BUILDERS[template](content_rng)
    base_image = _render_layout(layout)
    aug_rng = np.random.default_rng(_seed_int(seed, template, preset, "augment"))
    try:
        image = _apply_preset(base_image, preset, aug_rng)
    finally:
        base_image.close()

    ground_truth = PageIR(
        page_index=0,
        width=float(layout.width),
        height=float(layout.height),
        bbox_unit="px",
        route="ocr",
        engine_used=_GT_ENGINE_NAME,
        deskew_angle_deg=0.0,
        elapsed_ms=0,
        blocks=layout.blocks,
        tables=layout.tables,
        warnings=[],
    )
    return SyntheticSample(
        sample_id=f"{template}-{preset}",
        template=template,
        preset=preset,
        seed=seed,
        image=image,
        ground_truth=ground_truth,
    )


def _normalize_selection(
    values: Sequence[str] | str | None,
    allowed: Sequence[str],
    label: str,
) -> tuple[str, ...]:
    if values is None:
        return tuple(allowed)
    raw_items = [values] if isinstance(values, str) else list(values)
    selected: list[str] = []
    for raw in raw_items:
        for part in str(raw).split(","):
            item = part.strip()
            if not item:
                continue
            if item not in allowed:
                raise AppError(
                    ErrorCode.E_INVALID_OPTION,
                    f"Unknown benchmark {label}: {item}",
                    hint=f"Choose from: {', '.join(allowed)}",
                    context={label: item, "allowed": list(allowed)},
                )
            if item not in selected:
                selected.append(item)
    if not selected:
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            f"No benchmark {label} selected",
            hint=f"Choose from: {', '.join(allowed)}",
            context={"allowed": list(allowed)},
        )
    return tuple(selected)


def _font_candidates() -> list[Path]:
    candidates: list[Path] = []
    override = os.environ.get("KORSCAN2SHEET_BENCH_FONT")
    if override:
        candidates.append(Path(override).expanduser())

    windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot")
    if windir:
        windows_fonts = Path(windir) / "Fonts"
        candidates.extend(
            windows_fonts / name
            for name in (
                "malgun.ttf",
                "malgunbd.ttf",
                "gulim.ttc",
                "batang.ttc",
                "NanumGothic.ttf",
                "NanumGothicBold.ttf",
            )
        )
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        user_fonts = Path(local_appdata) / "Microsoft" / "Windows" / "Fonts"
        candidates.extend(
            user_fonts / name for name in ("malgun.ttf", "NanumGothic.ttf", "NanumGothicBold.ttf")
        )

    linux_names = (
        "NanumGothic.ttf",
        "NanumGothicBold.ttf",
        "NanumBarunGothic.ttf",
        "NotoSansCJK-Regular.ttc",
        "NotoSansCJKkr-Regular.otf",
        "UnDotum.ttf",
        "UnBatang.ttf",
    )
    for directory in (
        Path("/usr/share/fonts/truetype/nanum"),
        Path("/usr/share/fonts/truetype/noto"),
        Path("/usr/share/fonts/opentype/noto"),
        Path("/usr/share/fonts/truetype/unfonts-core"),
        Path("/usr/share/fonts/truetype/baekmuk"),
        Path("/usr/share/fonts"),
        Path.home() / ".fonts",
        Path.home() / ".local" / "share" / "fonts",
    ):
        candidates.extend(directory / name for name in linux_names)

    candidates.extend(
        (
            Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"),
            Path("/Library/Fonts/NanumGothic.ttf"),
        )
    )
    return candidates


def _load_font_for_path(size: int, font_path: Path | None) -> FontType:
    clamped = max(1, int(size))
    if font_path is not None:
        try:
            return ImageFont.truetype(str(font_path), clamped)
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=clamped)
    except TypeError:
        # Older Pillow releases do not accept a size argument here.
        return ImageFont.load_default()


def _seed_int(*parts: object) -> int:
    payload = ":".join(str(part) for part in parts).encode("utf-8")
    return int.from_bytes(hashlib.sha256(payload).digest()[:8], "big")


def _text_block(
    block_id: str,
    role: BlockRole,
    text: str,
    bbox: BBox,
    reading_order: int,
) -> TextBlock:
    return TextBlock(
        block_id=block_id,
        role=role,
        text=text,
        bbox=bbox,
        confidence=1.0,
        reading_order=reading_order,
    )


def _build_table(
    *,
    table_id: str,
    n_rows: int,
    n_cols: int,
    x: float,
    y: float,
    col_widths: Sequence[float],
    row_heights: Sequence[float],
    cells: Sequence[tuple[int, int, int, int, str]],
    header_rows: int = 0,
) -> TableIR:
    if len(col_widths) != n_cols or len(row_heights) != n_rows:
        raise ValueError("table geometry does not match n_rows/n_cols")
    xs = [float(x)]
    for width in col_widths:
        xs.append(xs[-1] + float(width))
    ys = [float(y)]
    for height in row_heights:
        ys.append(ys[-1] + float(height))

    cells_ir: list[TableCell] = []
    for row, col, row_span, col_span, text in cells:
        cells_ir.append(
            TableCell(
                row=row,
                col=col,
                row_span=row_span,
                col_span=col_span,
                raw_text=text,
                normalized_text=text,
                value_type="text",
                confidence=1.0,
                bbox=(xs[col], ys[row], xs[col + col_span], ys[row + row_span]),
            )
        )
    return TableIR(
        table_id=table_id,
        n_rows=n_rows,
        n_cols=n_cols,
        cells=cells_ir,
        bbox=(xs[0], ys[0], xs[-1], ys[-1]),
        header_rows=header_rows,
        confidence=1.0,
    )


def _build_invoice_simple(rng: random.Random) -> _Layout:
    items = (
        ("가상 부품 A", rng.randint(1, 5), 15000),
        ("가상 케이블 B", rng.randint(1, 5), 4500),
        ("가상 모듈 C", rng.randint(1, 5), 32000),
        ("가상 포장재 D", rng.randint(1, 5), 1200),
    )
    cells: list[tuple[int, int, int, int, str]] = [
        (0, 0, 1, 1, "품목"),
        (0, 1, 1, 1, "수량"),
        (0, 2, 1, 1, "단가"),
        (0, 3, 1, 1, "금액"),
        (0, 4, 1, 1, "비고"),
    ]
    total = 0
    for row, (name, qty, price) in enumerate(items, start=1):
        amount = qty * price
        total += amount
        cells.extend(
            [
                (row, 0, 1, 1, name),
                (row, 1, 1, 1, str(qty)),
                (row, 2, 1, 1, f"{price:,}"),
                (row, 3, 1, 1, f"{amount:,}원"),
                (row, 4, 1, 1, "가상 거래"),
            ]
        )
    cells.extend(
        [
            (5, 0, 1, 1, "합계"),
            (5, 1, 1, 1, ""),
            (5, 2, 1, 1, ""),
            (5, 3, 1, 1, f"{total:,}원"),
            (5, 4, 1, 1, "부가세 별도"),
        ]
    )
    table = _build_table(
        table_id="invoice-table",
        n_rows=6,
        n_cols=5,
        x=90.0,
        y=430.0,
        col_widths=(300.0, 140.0, 220.0, 250.0, 150.0),
        row_heights=(75.0,) * 6,
        cells=cells,
        header_rows=1,
    )
    blocks = [
        _text_block("invoice-title", "heading", "거래명세서", (90.0, 70.0, 1150.0, 160.0), 0),
        _text_block(
            "invoice-supplier",
            "paragraph",
            (
                "공급자: 가상물산 주식회사\n"
                f"사업자번호: {FICTIONAL_BUSINESS_NUMBER}\n"
                "주소: 가상특별시 가상구 가상로 00"
            ),
            (90.0, 210.0, 760.0, 360.0),
            1,
        ),
        _text_block(
            "invoice-meta",
            "paragraph",
            f"작성일: 2026.01.15\n담당: 가상담당자\n문서번호: 가상-{rng.randint(100, 999)}",
            (820.0, 210.0, 1150.0, 360.0),
            2,
        ),
        _text_block(
            "invoice-note",
            "caption",
            "본 문서는 가상 벤치마크용이며 실제 거래가 아닙니다.",
            (90.0, 940.0, 1150.0, 1000.0),
            3,
        ),
    ]
    return _Layout(_A4_WIDTH, _A4_HEIGHT, blocks, [table])


def _build_merged_header(rng: random.Random) -> _Layout:
    branches = ("가상 지점 A", "가상 지점 B", "가상 지점 C")
    cells: list[tuple[int, int, int, int, str]] = [
        (0, 0, 2, 1, "구분"),
        (0, 1, 1, 2, "상반기"),
        (0, 3, 1, 2, "하반기"),
        (1, 1, 1, 1, "수량"),
        (1, 2, 1, 1, "금액"),
        (1, 3, 1, 1, "수량"),
        (1, 4, 1, 1, "금액"),
    ]
    total = 0
    for offset, branch in enumerate(branches):
        row = 2 + offset
        h1_qty = rng.randint(1, 9)
        h1_amount = h1_qty * rng.choice((10000, 15000, 20000))
        h2_qty = rng.randint(1, 9)
        h2_amount = h2_qty * rng.choice((12000, 18000, 25000))
        total += h1_amount + h2_amount
        cells.extend(
            [
                (row, 0, 1, 1, branch),
                (row, 1, 1, 1, str(h1_qty)),
                (row, 2, 1, 1, f"{h1_amount:,}원"),
                (row, 3, 1, 1, str(h2_qty)),
                (row, 4, 1, 1, f"{h2_amount:,}원"),
            ]
        )
    cells.extend([(5, 0, 1, 4, "총합계"), (5, 4, 1, 1, f"{total:,}원")])
    table = _build_table(
        table_id="merged-header-table",
        n_rows=6,
        n_cols=5,
        x=90.0,
        y=380.0,
        col_widths=(220.0, 210.0, 210.0, 210.0, 210.0),
        row_heights=(80.0, 80.0, 75.0, 75.0, 75.0, 80.0),
        cells=cells,
        header_rows=2,
    )
    blocks = [
        _text_block(
            "merged-title", "heading", "분기별 납품 집계표", (90.0, 70.0, 1150.0, 160.0), 0
        ),
        _text_block(
            "merged-supplier",
            "paragraph",
            f"공급자: 가상물산 주식회사\n사업자번호: {FICTIONAL_BUSINESS_NUMBER}",
            (90.0, 210.0, 760.0, 330.0),
            1,
        ),
        _text_block(
            "merged-meta",
            "paragraph",
            "기준 분기: 2026년\n작성: 가상담당자",
            (840.0, 210.0, 1150.0, 330.0),
            2,
        ),
        _text_block(
            "merged-note",
            "caption",
            "집계 기준: 가상 납품 실적",
            (90.0, 890.0, 1150.0, 950.0),
            3,
        ),
    ]
    return _Layout(_A4_WIDTH, _A4_HEIGHT, blocks, [table])


def _build_receipt_narrow(rng: random.Random) -> _Layout:
    item_names = (
        "가상 음료",
        "가상 간식",
        "가상 생수",
        "가상 도시락",
        "가상 과자",
        "가상 커피",
    )
    cells: list[tuple[int, int, int, int, str]] = [
        (0, 0, 1, 1, "품목"),
        (0, 1, 1, 1, "수량"),
        (0, 2, 1, 1, "금액"),
    ]
    total = 0
    for row, name in enumerate(item_names, start=1):
        qty = rng.randint(1, 3)
        price = rng.choice((1200, 1800, 2500, 3500, 4200))
        amount = qty * price
        total += amount
        cells.extend(
            [
                (row, 0, 1, 1, name),
                (row, 1, 1, 1, str(qty)),
                (row, 2, 1, 1, f"{amount:,}원"),
            ]
        )
    cells.extend([(7, 0, 1, 1, "합계"), (7, 1, 1, 1, ""), (7, 2, 1, 1, f"{total:,}원")])
    table = _build_table(
        table_id="receipt-table",
        n_rows=8,
        n_cols=3,
        x=40.0,
        y=320.0,
        col_widths=(250.0, 110.0, 200.0),
        row_heights=(55.0,) * 8,
        cells=cells,
        header_rows=1,
    )
    blocks = [
        _text_block("receipt-title", "heading", "가상 영수증", (40.0, 50.0, 600.0, 120.0), 0),
        _text_block(
            "receipt-header",
            "paragraph",
            (f"가상편의점\n사업자번호: {FICTIONAL_BUSINESS_NUMBER}\n전화: 000-0000-0000"),
            (40.0, 150.0, 600.0, 280.0),
            1,
        ),
        _text_block(
            "receipt-footer",
            "caption",
            "감사합니다. 본 영수증은 가상 데이터입니다.",
            (40.0, 790.0, 600.0, 850.0),
            2,
        ),
    ]
    return _Layout(_RECEIPT_WIDTH, _RECEIPT_HEIGHT, blocks, [table])


def _build_official_mixed(rng: random.Random) -> _Layout:
    doc_number = rng.randint(100, 999)
    cells: list[tuple[int, int, int, int, str]] = [
        (0, 0, 1, 1, "구분"),
        (0, 1, 1, 1, "내용"),
        (0, 2, 1, 1, "담당"),
        (0, 3, 1, 1, "일정"),
        (1, 0, 1, 1, "1"),
        (1, 1, 1, 1, "가상 납품 계획 제출"),
        (1, 2, 1, 1, "가상담당자 A"),
        (1, 3, 1, 1, "2026.02.15"),
        (2, 0, 1, 1, "2"),
        (2, 1, 1, 1, "가상 검수 일정 협의"),
        (2, 2, 1, 1, "가상담당자 B"),
        (2, 3, 1, 1, "2026.02.28"),
        (3, 0, 1, 1, "3"),
        (3, 1, 1, 1, "가상 정산 자료 제출"),
        (3, 2, 1, 1, "가상담당자 C"),
        (3, 3, 1, 1, "2026.03.10"),
    ]
    table = _build_table(
        table_id="official-table",
        n_rows=4,
        n_cols=4,
        x=90.0,
        y=620.0,
        col_widths=(160.0, 500.0, 220.0, 180.0),
        row_heights=(65.0, 70.0, 70.0, 70.0),
        cells=cells,
        header_rows=1,
    )
    blocks = [
        _text_block(
            "official-title", "heading", "가상 업무 안내문", (90.0, 70.0, 1150.0, 160.0), 0
        ),
        _text_block(
            "official-header",
            "header",
            (f"문서번호: 가상-2026-{doc_number:03d}\n시행일: 2026.02.01\n수신: 가상 협력사"),
            (90.0, 200.0, 1150.0, 320.0),
            1,
        ),
        _text_block(
            "official-body-1",
            "paragraph",
            (
                "가상기관에서는 가상 협력사를 대상으로 2026년 상반기 납품 일정을 "
                "아래와 같이 안내합니다."
            ),
            (90.0, 360.0, 1150.0, 440.0),
            2,
        ),
        _text_block(
            "official-body-2",
            "paragraph",
            (
                "각 사업장은 첨부된 가상 기준표를 확인하고 기한 내에 "
                "가상 담당자에게 회신해 주시기 바랍니다."
            ),
            (90.0, 460.0, 1150.0, 540.0),
            3,
        ),
        _text_block("official-footer", "footer", "가상기관장", (840.0, 930.0, 1150.0, 990.0), 4),
        _text_block(
            "official-caption",
            "caption",
            "본 문서는 가상 벤치마크 데이터입니다.",
            (90.0, 930.0, 720.0, 990.0),
            5,
        ),
    ]
    return _Layout(_A4_WIDTH, _A4_HEIGHT, blocks, [table])


_TEMPLATE_BUILDERS: dict[str, Callable[[random.Random], _Layout]] = {
    "invoice_simple": _build_invoice_simple,
    "merged_header": _build_merged_header,
    "receipt_narrow": _build_receipt_narrow,
    "official_mixed": _build_official_mixed,
}


def _render_layout(layout: _Layout) -> Image.Image:
    fonts = _FontCache(discover_korean_font())
    image = Image.new("RGB", (layout.width, layout.height), _WHITE)
    draw = ImageDraw.Draw(image)
    for block in sorted(layout.blocks, key=lambda item: item.reading_order):
        _draw_block(draw, block, fonts)
    for table in layout.tables:
        _draw_table(draw, table, fonts)
    return image


def _draw_block(draw: ImageDraw.ImageDraw, block: TextBlock, fonts: _FontCache) -> None:
    if block.bbox is None:
        return
    x0, y0, x1, y1 = block.bbox
    max_size = max(12, min(46, int((y1 - y0) * 0.55)))
    align: Literal["left", "center"] = "center" if block.role in {"heading", "caption"} else "left"
    _draw_text_in_box(
        draw,
        block.text,
        block.bbox,
        fonts,
        max_font_size=max_size,
        min_font_size=11,
        padding=10,
        align=align,
    )


def _draw_table(draw: ImageDraw.ImageDraw, table: TableIR, fonts: _FontCache) -> None:
    if table.bbox is None:
        return
    for cell in sorted(table.cells, key=lambda item: (item.row, item.col)):
        bbox = cell.bbox if cell.bbox is not None else table.bbox
        fill = _HEADER_FILL if cell.row < table.header_rows else _WHITE
        draw.rectangle(bbox, fill=fill, outline=_GRID_COLOR, width=2)
        if not cell.raw_text:
            continue
        max_size = max(12, min(32, int((bbox[3] - bbox[1]) * 0.45)))
        _draw_text_in_box(
            draw,
            cell.raw_text,
            bbox,
            fonts,
            max_font_size=max_size,
            min_font_size=10,
            padding=8,
            align="left",
        )


def _draw_text_in_box(
    draw: ImageDraw.ImageDraw,
    text: str,
    bbox: BBox,
    fonts: _FontCache,
    *,
    max_font_size: int,
    min_font_size: int,
    padding: int,
    align: Literal["left", "center"],
) -> None:
    x0, y0, x1, y1 = bbox
    max_width = max(1.0, x1 - x0 - padding * 2)
    max_height = max(1.0, y1 - y0 - padding * 2)
    chosen_size = min_font_size
    chosen_font = fonts.get(min_font_size)
    chosen_lines = _wrap_text(draw, text, chosen_font, max_width)
    for size in range(max_font_size, min_font_size - 1, -1):
        font = fonts.get(size)
        lines = _wrap_text(draw, text, font, max_width)
        total_height = size * 1.25 * len(lines)
        widest = max((_text_width(draw, line, font) for line in lines), default=0.0)
        if widest <= max_width and total_height <= max_height:
            chosen_size = size
            chosen_font = font
            chosen_lines = lines
            break

    line_height = chosen_size * 1.25
    total_height = line_height * len(chosen_lines)
    start_y = y0 + padding + max(0.0, (max_height - total_height) / 2.0)
    for index, line in enumerate(chosen_lines):
        width = _text_width(draw, line, chosen_font)
        if align == "center":
            x = x0 + padding + max(0.0, (max_width - width) / 2.0)
        else:
            x = x0 + padding
        draw.text((x, start_y + index * line_height), line, font=chosen_font, fill=_BLACK)


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: FontType,
    max_width: float,
) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph:
            lines.append("")
            continue
        if _text_width(draw, paragraph, font) <= max_width:
            lines.append(paragraph)
            continue
        current = ""
        for char in paragraph:
            candidate = current + char
            if current and _text_width(draw, candidate, font) > max_width:
                lines.append(current)
                current = char
            else:
                current = candidate
        if current:
            lines.append(current)
    return lines or [""]


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: FontType) -> float:
    if not text:
        return 0.0
    return float(draw.textlength(text, font=font))


def _apply_preset(image: Image.Image, preset: str, rng: np.random.Generator) -> Image.Image:
    if preset == "clean":
        return image.copy()
    if preset == "rotate_3deg":
        return image.rotate(
            3.0,
            resample=Image.Resampling.BICUBIC,
            expand=True,
            fillcolor=_WHITE,
        )
    if preset == "noise_blur":
        blurred = image.filter(ImageFilter.GaussianBlur(radius=1.2))
        try:
            pixels = np.asarray(blurred, dtype=np.float32)
            noise = rng.normal(0.0, 12.0, size=pixels.shape).astype(np.float32)
            noisy = np.clip(pixels + noise, 0.0, 255.0).astype(np.uint8)
            return Image.fromarray(noisy)
        finally:
            blurred.close()
    if preset == "jpeg_lowq":
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=25)
        buffer.seek(0)
        with Image.open(buffer) as decoded:
            return decoded.convert("RGB")
    if preset == "red_stamp":
        return _apply_red_stamp(image, rng)
    if preset == "mixed_dpi":
        width, height = image.size
        small = image.resize(
            (max(1, int(width * 0.55)), max(1, int(height * 0.55))),
            resample=Image.Resampling.BILINEAR,
        )
        try:
            return small.resize((width, height), resample=Image.Resampling.BICUBIC)
        finally:
            small.close()
    raise AppError(
        ErrorCode.E_INVALID_OPTION,
        f"Unknown degradation preset: {preset}",
        context={"preset": preset},
    )


def _apply_red_stamp(image: Image.Image, rng: np.random.Generator) -> Image.Image:
    width, height = image.size
    radius = max(50, int(min(width, height) * 0.075))
    center_x = int(width * 0.72 + float(rng.integers(-20, 21)))
    center_y = int(height * 0.78 + float(rng.integers(-20, 21)))
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    try:
        draw = ImageDraw.Draw(overlay)
        draw.ellipse(
            (
                center_x - radius,
                center_y - radius,
                center_x + radius,
                center_y + radius,
            ),
            outline=_STAMP_COLOR,
            width=max(4, radius // 8),
        )
        inset = max(6, radius // 5)
        draw.ellipse(
            (
                center_x - radius + inset,
                center_y - radius + inset,
                center_x + radius - inset,
                center_y + radius - inset,
            ),
            outline=_STAMP_COLOR,
            width=max(2, radius // 16),
        )
        label = "가상확인"
        font = load_font(max(16, int(radius * 0.38)))
        label_width = float(draw.textlength(label, font=font))
        draw.text(
            (center_x - label_width / 2, center_y - radius * 0.24),
            label,
            font=font,
            fill=_STAMP_COLOR,
        )
        base = image.convert("RGBA")
        try:
            return Image.alpha_composite(base, overlay).convert("RGB")
        finally:
            base.close()
    finally:
        overlay.close()
