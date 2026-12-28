from __future__ import annotations

import hashlib
import os
import re
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any, BinaryIO, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, field_validator

from korscan2sheet.config import AppPaths
from korscan2sheet.errors import AppError, ErrorCode

__all__ = [
    "DEFAULT_MODEL_REGISTRY",
    "DOWNLOAD_CHUNK_SIZE",
    "DOWNLOAD_TIMEOUT_SECONDS",
    "HASH_CHUNK_SIZE",
    "ModelDownloadOpener",
    "ModelInfo",
    "ModelRegistry",
    "ModelSpec",
    "ModelState",
    "ModelVerifyReport",
    "ModelVerifyResult",
    "VerificationState",
    "compute_sha256",
    "download_model",
    "list_models",
    "verify_all_models",
    "verify_model",
]

ModelState = Literal["missing", "present", "corrupt"]
VerificationState = Literal["ok", "missing", "corrupt"]

HASH_CHUNK_SIZE = 1024 * 1024
DOWNLOAD_CHUNK_SIZE = 1024 * 1024
DOWNLOAD_TIMEOUT_SECONDS = 60.0

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ModelSpec(BaseModel):
    """Pinned metadata for one downloadable model artifact."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    model_id: str = Field(min_length=1)
    engine: str = Field(min_length=1)
    filename: str = Field(min_length=1)
    sha256: str
    size_bytes: int = Field(ge=0)
    license: str = Field(min_length=1)
    url: str = Field(min_length=1)
    description: str = ""

    @field_validator("sha256")
    @classmethod
    def _normalize_sha256(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not _SHA256_RE.fullmatch(normalized):
            raise ValueError("sha256 must be exactly 64 hexadecimal characters")
        return normalized

    @field_validator("filename")
    @classmethod
    def _validate_filename(cls, value: str) -> str:
        if value in {".", ".."} or "/" in value or "\\" in value or Path(value).name != value:
            raise ValueError("filename must be a plain file name without directory components")
        return value

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        parsed = urllib.parse.urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("url must be an absolute http(s) URL")
        return value


# Real artifacts are pinned in M3-2 together with their official source URLs and
# SHA-256 digests. No placeholder checksums/URLs are shipped here because a fake
# digest would make verification meaningless. Callers and tests can inject a
# registry explicitly through the ``registry`` argument.
DEFAULT_MODEL_REGISTRY: dict[str, ModelSpec] = {}

ModelRegistry: TypeAlias = Mapping[str, ModelSpec] | Sequence[ModelSpec]
ModelDownloadOpener: TypeAlias = Callable[[str], Any]


class ModelInfo(BaseModel):
    """Local installation snapshot for one registry entry."""

    model_config = ConfigDict(extra="forbid")

    model_id: str
    engine: str
    filename: str
    path: Path
    installed: bool
    size_bytes: int
    expected_size_bytes: int
    sha256: str
    actual_sha256: str | None
    status: ModelState
    license: str
    url: str
    description: str = ""

    @property
    def state(self) -> ModelState:
        return self.status


class ModelVerifyResult(BaseModel):
    """Outcome of verifying one model file without raising."""

    model_config = ConfigDict(extra="forbid")

    model_id: str
    engine: str
    filename: str
    path: Path
    status: VerificationState
    expected_sha256: str
    actual_sha256: str | None = None
    expected_size_bytes: int
    size_bytes: int
    error_code: str | None = None
    message: str = ""


class ModelVerifyReport(BaseModel):
    """Aggregate result for verifying every model in a registry."""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    results: list[ModelVerifyResult]
    verified: int
    missing: int
    corrupt: int


def compute_sha256(path: str | Path, *, chunk_size: int = HASH_CHUNK_SIZE) -> str:
    """Compute a lowercase SHA-256 digest by streaming fixed-size chunks."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def list_models(
    paths: AppPaths,
    registry: ModelRegistry | None = None,
) -> list[ModelInfo]:
    """Inspect every registered model file without modifying the models directory."""
    resolved = _resolve_registry(registry)
    entries: list[ModelInfo] = []
    for model_id in sorted(resolved):
        spec = resolved[model_id]
        path = _model_path(paths, spec)
        installed, size_bytes, actual_sha256, state = _probe_model(path, spec.sha256)
        entries.append(
            ModelInfo(
                model_id=spec.model_id,
                engine=spec.engine,
                filename=spec.filename,
                path=path,
                installed=installed,
                size_bytes=size_bytes,
                expected_size_bytes=spec.size_bytes,
                sha256=spec.sha256,
                actual_sha256=actual_sha256,
                status=state,
                license=spec.license,
                url=spec.url,
                description=spec.description,
            )
        )
    return entries


def verify_model(
    model_id: str,
    paths: AppPaths,
    registry: ModelRegistry | None = None,
) -> ModelVerifyResult:
    """Verify one model file, raising typed AppError on missing or corrupt files."""
    spec = _lookup_spec(model_id, registry)
    path = _model_path(paths, spec)
    result = _verify_result(spec, path)
    if result.status == "missing":
        raise AppError(
            ErrorCode.E_MODEL_MISSING,
            f"Model file not found: {spec.filename}",
            hint=f"Run `korscan2sheet models download {spec.model_id}` explicitly to fetch it.",
            context={"model_id": spec.model_id, "path": str(path)},
        )
    if result.status == "corrupt":
        raise AppError(
            ErrorCode.E_MODEL_CHECKSUM,
            f"Model checksum verification failed: {spec.model_id}",
            hint="Delete the corrupt file and retry the explicit models download command.",
            context={
                "model_id": spec.model_id,
                "path": str(path),
                "expected_sha256": spec.sha256,
                "actual_sha256": result.actual_sha256,
            },
        )
    return result


def verify_all_models(
    paths: AppPaths,
    registry: ModelRegistry | None = None,
) -> ModelVerifyReport:
    """Verify every registered model and aggregate statuses without raising."""
    resolved = _resolve_registry(registry)
    results = [
        _verify_result(resolved[model_id], _model_path(paths, resolved[model_id]))
        for model_id in sorted(resolved)
    ]
    verified = sum(result.status == "ok" for result in results)
    missing = sum(result.status == "missing" for result in results)
    corrupt = sum(result.status == "corrupt" for result in results)
    return ModelVerifyReport(
        ok=missing == 0 and corrupt == 0,
        results=results,
        verified=verified,
        missing=missing,
        corrupt=corrupt,
    )


def download_model(
    model_id: str,
    paths: AppPaths,
    registry: ModelRegistry | None = None,
    opener: ModelDownloadOpener | None = None,
) -> Path:
    """Explicitly download and SHA-256 verify one model into the local cache.

    ``opener`` exists so tests can supply an offline byte stream. The default
    opener is the only network call site in the models module.
    """
    spec = _lookup_spec(model_id, registry)
    target = _model_path(paths, spec)
    try:
        paths.models_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise _disk_error(spec, paths.models_dir, exc) from exc

    part_path = target.with_name(f"{target.name}.part")
    active_opener: ModelDownloadOpener = opener if opener is not None else _default_opener
    placed = False
    try:
        try:
            handle = part_path.open("wb")
        except OSError as exc:
            raise _disk_error(spec, part_path, exc) from exc
        with handle:
            actual_sha256 = _stream_to_part(active_opener, spec, handle, part_path)

        if actual_sha256 != spec.sha256:
            raise AppError(
                ErrorCode.E_MODEL_CHECKSUM,
                f"Downloaded model checksum mismatch: {spec.model_id}",
                hint="The partial download was removed; verify the registry entry and retry.",
                context={
                    "model_id": spec.model_id,
                    "expected_sha256": spec.sha256,
                    "actual_sha256": actual_sha256,
                },
            )

        try:
            os.replace(part_path, target)
        except OSError as exc:
            raise _disk_error(spec, target, exc) from exc
        placed = True
    finally:
        if not placed:
            with suppress(OSError):
                part_path.unlink(missing_ok=True)
    return target


def _default_opener(url: str) -> Any:
    return urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_SECONDS)


def _resolve_registry(registry: ModelRegistry | None) -> dict[str, ModelSpec]:
    if registry is None:
        return dict(DEFAULT_MODEL_REGISTRY)
    if isinstance(registry, Mapping):
        resolved = dict(registry)
        for key, spec in resolved.items():
            if key != spec.model_id:
                raise AppError(
                    ErrorCode.E_INVALID_OPTION,
                    "Model registry key does not match ModelSpec.model_id",
                    context={"registry_key": key, "model_id": spec.model_id},
                )
        return resolved
    resolved = {}
    for spec in registry:
        if spec.model_id in resolved:
            raise AppError(
                ErrorCode.E_INVALID_OPTION,
                f"Duplicate model in registry: {spec.model_id}",
                context={"model_id": spec.model_id},
            )
        resolved[spec.model_id] = spec
    return resolved


def _lookup_spec(model_id: str, registry: ModelRegistry | None) -> ModelSpec:
    resolved = _resolve_registry(registry)
    spec = resolved.get(model_id)
    if spec is None:
        available = sorted(resolved)
        raise AppError(
            ErrorCode.E_INVALID_OPTION,
            f"Unknown model id: {model_id}",
            hint=f"Available models: {', '.join(available) or '(none)'}",
            context={"model_id": model_id, "available": available},
        )
    return spec


def _model_path(paths: AppPaths, spec: ModelSpec) -> Path:
    return paths.models_dir / spec.filename


def _probe_model(
    path: Path,
    expected_sha256: str,
) -> tuple[bool, int, str | None, ModelState]:
    if not path.is_file():
        return False, 0, None, "missing"
    try:
        size_bytes = path.stat().st_size
        actual_sha256 = compute_sha256(path)
    except OSError:
        return True, 0, None, "corrupt"
    if actual_sha256 == expected_sha256:
        return True, size_bytes, actual_sha256, "present"
    return True, size_bytes, actual_sha256, "corrupt"


def _verify_result(spec: ModelSpec, path: Path) -> ModelVerifyResult:
    installed, size_bytes, actual_sha256, state = _probe_model(path, spec.sha256)
    if not installed or state == "missing":
        return ModelVerifyResult(
            model_id=spec.model_id,
            engine=spec.engine,
            filename=spec.filename,
            path=path,
            status="missing",
            expected_sha256=spec.sha256,
            actual_sha256=actual_sha256,
            expected_size_bytes=spec.size_bytes,
            size_bytes=size_bytes,
            error_code=ErrorCode.E_MODEL_MISSING.value,
            message=f"Model file not found: {spec.filename}",
        )
    if state == "corrupt":
        message = (
            f"Model file could not be read: {spec.filename}"
            if actual_sha256 is None
            else f"SHA-256 mismatch for model '{spec.model_id}'"
        )
        return ModelVerifyResult(
            model_id=spec.model_id,
            engine=spec.engine,
            filename=spec.filename,
            path=path,
            status="corrupt",
            expected_sha256=spec.sha256,
            actual_sha256=actual_sha256,
            expected_size_bytes=spec.size_bytes,
            size_bytes=size_bytes,
            error_code=ErrorCode.E_MODEL_CHECKSUM.value,
            message=message,
        )
    return ModelVerifyResult(
        model_id=spec.model_id,
        engine=spec.engine,
        filename=spec.filename,
        path=path,
        status="ok",
        expected_sha256=spec.sha256,
        actual_sha256=actual_sha256,
        expected_size_bytes=spec.size_bytes,
        size_bytes=size_bytes,
    )


def _download_error(spec: ModelSpec, exc: BaseException) -> AppError:
    return AppError(
        ErrorCode.E_MODEL_MISSING,
        f"Failed to download model: {spec.model_id}",
        hint=(
            "Check network connectivity and the model URL, then rerun "
            "`korscan2sheet models download`."
        ),
        context={"model_id": spec.model_id, "url": spec.url},
        cause=exc,
    )


def _disk_error(spec: ModelSpec, path: Path, exc: BaseException) -> AppError:
    return AppError(
        ErrorCode.E_DISK_PERMISSION,
        f"Failed to write model file: {path.name}",
        hint="Check write permissions and free disk space for the models directory.",
        context={"model_id": spec.model_id, "path": str(path)},
        cause=exc,
    )


def _stream_to_part(
    opener: ModelDownloadOpener,
    spec: ModelSpec,
    handle: BinaryIO,
    part_path: Path,
) -> str:
    try:
        raw = opener(spec.url)
    except AppError:
        raise
    except Exception as exc:
        raise _download_error(spec, exc) from exc

    if hasattr(raw, "__enter__") and hasattr(raw, "__exit__"):
        try:
            with raw as response:
                return _copy_response(response, spec, handle, part_path)
        except AppError:
            raise
        except Exception as exc:
            raise _download_error(spec, exc) from exc

    try:
        return _copy_response(raw, spec, handle, part_path)
    finally:
        close = getattr(raw, "close", None)
        if callable(close):
            # Close failures must not mask the download result or primary error.
            with suppress(Exception):
                close()


def _copy_response(
    response: Any,
    spec: ModelSpec,
    handle: BinaryIO,
    part_path: Path,
) -> str:
    digest = hashlib.sha256()
    while True:
        try:
            chunk = response.read(DOWNLOAD_CHUNK_SIZE)
        except Exception as exc:
            raise _download_error(spec, exc) from exc
        if not chunk:
            break
        digest.update(chunk)
        try:
            handle.write(chunk)
        except OSError as exc:
            raise _disk_error(spec, part_path, exc) from exc
    return digest.hexdigest()
