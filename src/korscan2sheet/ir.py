from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = "1.0"
BBox = tuple[float, float, float, float]


class WarningItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    page_index: int | None = Field(default=None, ge=0)
    severity: Literal["info", "warn", "error"] = "warn"
    context: dict[str, Any] = Field(default_factory=dict)


class TextBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    block_id: str
    role: Literal["heading", "paragraph", "list_item", "header", "footer", "caption"]
    text: str
    bbox: BBox | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    reading_order: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _validate_bbox(self) -> TextBlock:
        _validate_bbox(self.bbox)
        return self


class TableCell(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row: int = Field(ge=0)
    col: int = Field(ge=0)
    row_span: int = Field(default=1, ge=1)
    col_span: int = Field(default=1, ge=1)
    raw_text: str = ""
    normalized_text: str = ""
    value_type: Literal["text", "int", "float", "currency", "date", "percent"] = "text"
    parsed_value: str | int | float | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    bbox: BBox | None = None
    source_flags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_bbox(self) -> TableCell:
        _validate_bbox(self.bbox)
        return self


class TableIR(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_id: str
    n_rows: int = Field(ge=0)
    n_cols: int = Field(ge=0)
    cells: list[TableCell] = Field(default_factory=list)
    bbox: BBox | None = None
    header_rows: int = Field(default=0, ge=0)
    continued_from_table_id: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate(self) -> TableIR:
        _validate_bbox(self.bbox)
        for cell in self.cells:
            if cell.row + cell.row_span > self.n_rows:
                raise ValueError(
                    f"cell row range exceeds table rows: {cell.row}+{cell.row_span} > {self.n_rows}"
                )
            if cell.col + cell.col_span > self.n_cols:
                raise ValueError(
                    f"cell col range exceeds table cols: {cell.col}+{cell.col_span} > {self.n_cols}"
                )
        return self


class PageIR(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page_index: int = Field(ge=0)
    width: float = Field(gt=0)
    height: float = Field(gt=0)
    bbox_unit: Literal["px", "pt", "norm_1000"] = "px"
    route: Literal["native_pdf", "ocr", "hybrid"]
    engine_used: str
    deskew_angle_deg: float = 0.0
    elapsed_ms: int = Field(default=0, ge=0)
    blocks: list[TextBlock] = Field(default_factory=list)
    tables: list[TableIR] = Field(default_factory=list)
    warnings: list[WarningItem] = Field(default_factory=list)


class DocumentIR(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    run_id: str
    source_path_name: str
    source_sha256: str
    page_count: int = Field(ge=0)
    pages: list[PageIR] = Field(default_factory=list)
    warnings: list[WarningItem] = Field(default_factory=list)
    created_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")
    def _validate(self) -> DocumentIR:
        if self.schema_version != SCHEMA_VERSION:
            raise ValueError(f"Unsupported schema_version: {self.schema_version}")
        if self.page_count != len(self.pages):
            raise ValueError(
                f"page_count ({self.page_count}) does not match pages length ({len(self.pages)})"
            )
        return self


class RunManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    app_version: str
    ir_schema_version: str = SCHEMA_VERSION
    input_name: str
    input_sha256: str
    engine_requested: str
    engine_actual_per_page: list[str] = Field(default_factory=list)
    outputs: list[str] = Field(default_factory=list)
    page_count: int = Field(ge=0)
    processed_pages: int = Field(ge=0)
    table_count: int = Field(ge=0)
    low_confidence_cell_count: int = Field(ge=0)
    warnings_count: int = Field(ge=0)
    elapsed_ms_total: int = Field(default=0, ge=0)
    elapsed_ms_per_page: list[int] = Field(default_factory=list)
    exit_code: int


def _validate_bbox(bbox: BBox | None) -> None:
    if bbox is None:
        return
    if len(bbox) != 4:
        raise ValueError("bbox must have 4 values: (x0, y0, x1, y1)")
    x0, y0, x1, y1 = bbox
    if x0 > x1 or y0 > y1:
        raise ValueError(f"invalid bbox coordinates: {bbox}")
