from __future__ import annotations

from korscan2sheet.adapters.base import BaseOCREngine, EngineCapabilities, EngineResult
from korscan2sheet.ir import PageIR, TableCell, TableIR, TextBlock

__all__ = ["MockOCREngine"]


class MockOCREngine(BaseOCREngine):
    """Deterministic offline engine used by tests, demos, and the CLI default.

    The sample page intentionally covers every postprocess/render path: Korean and
    English text wrapping, horizontal/vertical merges, a conflicting merge pair,
    formula-like text, currency/percent/date patterns, and low-confidence cells.
    """

    name = "mock"

    def is_available(self) -> bool:
        return True

    def capabilities(self) -> EngineCapabilities:
        return EngineCapabilities(
            supports_tables=True,
            supports_merge=True,
            supports_confidence=True,
            requires_models=False,
            supported_langs=["ko", "en"],
        )

    def run_page(self, page_index: int, *, image: object | None = None) -> EngineResult:
        _ = image
        suffix = f"{page_index + 1:02d}"
        page = PageIR(
            page_index=page_index,
            width=1000.0,
            height=1400.0,
            bbox_unit="px",
            route="ocr",
            engine_used=self.name,
            deskew_angle_deg=0.0,
            elapsed_ms=0,
            blocks=[
                TextBlock(
                    block_id=f"p{page_index}-b1",
                    role="heading",
                    text="거래\n명세서 (Invoice)",
                    confidence=0.99,
                    reading_order=0,
                ),
                TextBlock(
                    block_id=f"p{page_index}-b2",
                    role="paragraph",
                    text="공급자: 한국상사\nTotal: 1,234,000원",
                    confidence=0.97,
                    reading_order=1,
                ),
            ],
            tables=[
                self._sales_table(f"거래명세-{suffix}"),
                self._conflict_table(f"병합충돌-{suffix}"),
            ],
        )
        return EngineResult(page=page)

    def _sales_table(self, table_id: str) -> TableIR:
        return TableIR(
            table_id=table_id,
            n_rows=4,
            n_cols=4,
            header_rows=2,
            confidence=0.95,
            cells=[
                TableCell(row=0, col=0, col_span=2, raw_text="항목", confidence=0.99),
                TableCell(row=0, col=2, raw_text="2026.05.01", confidence=0.98),
                TableCell(row=0, col=3, raw_text="=SUM(A1:A2)", confidence=0.97),
                TableCell(row=1, col=0, raw_text="품목\n명세", confidence=0.96),
                # Deliberately low confidence so XLSX highlighting/comment paths run.
                TableCell(row=1, col=1, raw_text="수량", confidence=0.31),
                TableCell(row=1, col=2, raw_text="단가", confidence=0.95),
                TableCell(row=1, col=3, raw_text="금액", confidence=0.95),
                TableCell(row=2, col=0, row_span=2, raw_text="합계", confidence=0.99),
                TableCell(row=2, col=1, raw_text="1,234,000원", confidence=0.97),
                TableCell(row=2, col=2, raw_text="-3.5%", confidence=0.96),
                TableCell(row=2, col=3, raw_text="(12,000)", confidence=0.95),
                TableCell(row=3, col=1, raw_text="₩50,000", confidence=0.94),
                TableCell(row=3, col=2, raw_text="2026-05-01", confidence=0.93),
                TableCell(row=3, col=3, raw_text="OCR\n인식", confidence=0.42),
            ],
        )

    def _conflict_table(self, table_id: str) -> TableIR:
        # The two top-row cells overlap on (0,1)-(0,2); normalize_table must shrink
        # the second one without overwriting and emit W_MERGE_CONFLICT.
        return TableIR(
            table_id=table_id,
            n_rows=2,
            n_cols=3,
            confidence=0.9,
            cells=[
                TableCell(row=0, col=0, col_span=2, raw_text="중복\n병합", confidence=0.9),
                TableCell(row=0, col=1, col_span=2, raw_text="충돌 셀", confidence=0.9),
                TableCell(row=1, col=0, raw_text="(50,000)", confidence=0.92),
                TableCell(row=1, col=2, raw_text="비고", confidence=0.9),
            ],
        )
