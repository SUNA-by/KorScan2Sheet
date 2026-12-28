from __future__ import annotations

from pathlib import Path

from korscan2sheet.errors import AppError, ErrorCode
from korscan2sheet.ir import DocumentIR, RunManifest

__all__ = ["RunManifest", "write_ir_json", "write_manifest"]


def write_ir_json(document: DocumentIR, path: Path) -> Path:
    """Serialize DocumentIR as UTF-8 JSON at ``path``."""
    return _write_json(path, document.model_dump_json(indent=2))


def write_manifest(manifest: RunManifest, path: Path) -> Path:
    """Serialize RunManifest as UTF-8 JSON at ``path``."""
    return _write_json(path, manifest.model_dump_json(indent=2))


def _write_json(path: Path, payload: str) -> Path:
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload + "\n", encoding="utf-8")
    except PermissionError as exc:
        raise AppError(
            ErrorCode.E_OUTPUT_LOCKED,
            f"Output file is locked or not writable: {target.name}",
            hint="Close the file and retry, or choose another output path.",
            context={"output": target.name},
            cause=exc,
        ) from exc
    return target
