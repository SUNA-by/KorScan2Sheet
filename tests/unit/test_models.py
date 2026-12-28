from __future__ import annotations

import hashlib
import io
import json
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from korscan2sheet.cli.main import main
from korscan2sheet.config import AppPaths
from korscan2sheet.errors import AppError, ErrorCode, ExitCode
from korscan2sheet.io import models as model_store
from korscan2sheet.io.models import (
    DEFAULT_MODEL_REGISTRY,
    ModelSpec,
    compute_sha256,
    download_model,
    list_models,
    verify_all_models,
    verify_model,
)


def _make_paths(tmp_path: Path) -> AppPaths:
    home = tmp_path / "home"
    return AppPaths(
        home=home,
        cache_dir=tmp_path / "cache",
        models_dir=home / "models",
        logs_dir=home / "logs",
    )


def _spec(
    model_id: str,
    filename: str,
    data: bytes,
    *,
    engine: str = "paddle",
    size_bytes: int | None = None,
    license_name: str = "Apache-2.0",
    url: str = "https://models.invalid/example.bin",
    description: str = "test model artifact",
) -> ModelSpec:
    return ModelSpec(
        model_id=model_id,
        engine=engine,
        filename=filename,
        sha256=hashlib.sha256(data).hexdigest(),
        size_bytes=len(data) if size_bytes is None else size_bytes,
        license=license_name,
        url=url,
        description=description,
    )


def _registry(*specs: ModelSpec) -> dict[str, ModelSpec]:
    return {spec.model_id: spec for spec in specs}


class _ProbeStream(io.BytesIO):
    def __init__(self, data: bytes, on_read: Callable[[], None] | None = None) -> None:
        super().__init__(data)
        self._on_read = on_read
        self.closed_by_download = False

    def read(self, size: int = -1) -> bytes:
        if self._on_read is not None:
            self._on_read()
        return super().read(size)

    def close(self) -> None:
        self.closed_by_download = True
        super().close()


def test_model_spec_normalizes_sha256_and_rejects_unsafe_metadata() -> None:
    digest = hashlib.sha256(b"model").hexdigest()
    spec = _spec("m1", "model.bin", b"model")
    assert spec.sha256 == digest
    upper = ModelSpec(
        model_id="m1",
        engine="paddle",
        filename="model.bin",
        sha256=digest.upper(),
        size_bytes=5,
        license="Apache-2.0",
        url="https://models.invalid/model.bin",
        description="upper digest",
    )
    assert upper.sha256 == digest

    valid = {
        "model_id": "m1",
        "engine": "paddle",
        "filename": "model.bin",
        "sha256": digest,
        "size_bytes": 5,
        "license": "Apache-2.0",
        "url": "https://models.invalid/model.bin",
        "description": "test",
    }
    invalid_overrides = [
        {"filename": "../model.bin"},
        {"filename": "nested/model.bin"},
        {"filename": "nested\\model.bin"},
        {"filename": ".."},
        {"sha256": "not-a-sha256"},
        {"sha256": "0" * 63},
        {"url": "file:///tmp/model.bin"},
        {"url": "https:///model.bin"},
        {"size_bytes": -1},
        {"model_id": ""},
    ]
    for overrides in invalid_overrides:
        with pytest.raises(ValidationError):
            ModelSpec(**{**valid, **overrides})


def test_compute_sha256_streams_in_small_chunks(tmp_path: Path) -> None:
    data = bytes(range(256)) * 17
    path = tmp_path / "payload.bin"
    path.write_bytes(data)

    expected = hashlib.sha256(data).hexdigest()
    assert compute_sha256(path) == expected
    assert compute_sha256(path, chunk_size=7) == expected

    with pytest.raises(ValueError):
        compute_sha256(path, chunk_size=0)


def test_default_registry_has_no_placeholder_entries(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)

    assert DEFAULT_MODEL_REGISTRY == {}
    assert list_models(paths) == []
    report = verify_all_models(paths)
    assert report.ok is True
    assert report.results == []
    assert (report.verified, report.missing, report.corrupt) == (0, 0, 0)


def test_list_models_reports_missing_present_and_corrupt(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    paths.models_dir.mkdir(parents=True)
    present_data = b"present-model"
    corrupt_data = b"corrupt-model"
    present_spec = _spec("a_present", "present.bin", present_data)
    missing_spec = _spec("b_missing", "missing.bin", b"missing-model")
    corrupt_spec = _spec("c_corrupt", "corrupt.bin", corrupt_data)
    registry = _registry(present_spec, missing_spec, corrupt_spec)
    (paths.models_dir / present_spec.filename).write_bytes(present_data)
    (paths.models_dir / corrupt_spec.filename).write_bytes(b"tampered")

    entries = list_models(paths, registry=registry)

    assert [entry.model_id for entry in entries] == ["a_present", "b_missing", "c_corrupt"]
    by_id = {entry.model_id: entry for entry in entries}
    present = by_id["a_present"]
    assert present.status == "present"
    assert present.state == "present"
    assert present.installed is True
    assert present.path == paths.models_dir / "present.bin"
    assert present.size_bytes == len(present_data)
    assert present.expected_size_bytes == len(present_data)
    assert present.sha256 == present_spec.sha256
    assert present.actual_sha256 == present_spec.sha256
    assert present.engine == "paddle"
    assert present.license == "Apache-2.0"
    assert present.url == present_spec.url
    assert present.description == "test model artifact"

    missing = by_id["b_missing"]
    assert missing.status == "missing"
    assert missing.installed is False
    assert missing.path == paths.models_dir / "missing.bin"
    assert not missing.path.exists()
    assert missing.size_bytes == 0
    assert missing.actual_sha256 is None

    corrupt = by_id["c_corrupt"]
    assert corrupt.status == "corrupt"
    assert corrupt.installed is True
    assert corrupt.size_bytes == len(b"tampered")
    assert corrupt.actual_sha256 == hashlib.sha256(b"tampered").hexdigest()
    assert corrupt.actual_sha256 != corrupt.sha256


def test_verify_model_returns_ok_and_raises_typed_errors(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    paths.models_dir.mkdir(parents=True)
    good_data = b"good-model"
    good_spec = _spec("good", "good.bin", good_data)
    missing_spec = _spec("missing", "missing.bin", b"missing-model")
    corrupt_spec = _spec("corrupt", "corrupt.bin", b"corrupt-model")
    registry = _registry(good_spec, missing_spec, corrupt_spec)
    (paths.models_dir / good_spec.filename).write_bytes(good_data)
    (paths.models_dir / corrupt_spec.filename).write_bytes(b"tampered")

    result = verify_model("good", paths, registry=registry)
    assert result.status == "ok"
    assert result.error_code is None
    assert result.expected_sha256 == good_spec.sha256
    assert result.actual_sha256 == good_spec.sha256
    assert result.path == paths.models_dir / "good.bin"
    assert result.size_bytes == len(good_data)

    with pytest.raises(AppError) as missing_exc:
        verify_model("missing", paths, registry=registry)
    assert missing_exc.value.code == ErrorCode.E_MODEL_MISSING
    assert missing_exc.value.exit_code == ExitCode.ENVIRONMENT_ERROR
    assert int(missing_exc.value.exit_code) == 4
    assert missing_exc.value.context["model_id"] == "missing"
    assert missing_exc.value.context["path"] == str(paths.models_dir / "missing.bin")

    with pytest.raises(AppError) as corrupt_exc:
        verify_model("corrupt", paths, registry=registry)
    assert corrupt_exc.value.code == ErrorCode.E_MODEL_CHECKSUM
    assert corrupt_exc.value.exit_code == ExitCode.ENVIRONMENT_ERROR
    assert corrupt_exc.value.context["model_id"] == "corrupt"
    assert corrupt_exc.value.context["expected_sha256"] == corrupt_spec.sha256
    assert corrupt_exc.value.context["actual_sha256"] == hashlib.sha256(b"tampered").hexdigest()

    with pytest.raises(AppError) as unknown_exc:
        verify_model("unknown", paths, registry=registry)
    assert unknown_exc.value.code == ErrorCode.E_INVALID_OPTION
    assert unknown_exc.value.exit_code == ExitCode.INPUT_ERROR


def test_verify_all_models_aggregates_statuses(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    paths.models_dir.mkdir(parents=True)
    good_data = b"good-model"
    good_spec = _spec("good", "good.bin", good_data)
    missing_spec = _spec("missing", "missing.bin", b"missing-model")
    corrupt_spec = _spec("corrupt", "corrupt.bin", b"corrupt-model")
    registry = _registry(good_spec, missing_spec, corrupt_spec)
    (paths.models_dir / good_spec.filename).write_bytes(good_data)
    (paths.models_dir / corrupt_spec.filename).write_bytes(b"tampered")

    report = verify_all_models(paths, registry=registry)

    assert report.ok is False
    assert [result.model_id for result in report.results] == ["corrupt", "good", "missing"]
    assert [result.status for result in report.results] == ["corrupt", "ok", "missing"]
    assert report.verified == 1
    assert report.missing == 1
    assert report.corrupt == 1

    clean_registry = _registry(good_spec)
    clean_report = verify_all_models(paths, registry=clean_registry)
    assert clean_report.ok is True
    assert clean_report.verified == 1
    assert (clean_report.missing, clean_report.corrupt) == (0, 0)


def test_list_models_rejects_mismatched_registry_key(tmp_path: Path) -> None:
    spec = _spec("real-id", "model.bin", b"data")
    with pytest.raises(AppError) as exc:
        list_models(_make_paths(tmp_path), registry={"other-id": spec})
    assert exc.value.code == ErrorCode.E_INVALID_OPTION


def test_download_model_streams_to_part_verifies_and_replaces_atomically(
    tmp_path: Path,
) -> None:
    paths = _make_paths(tmp_path)
    paths.models_dir.mkdir(parents=True)
    data = b"model-bytes-" * 128
    spec = _spec("paddle_ko", "paddle_ko.bin", data)
    registry = _registry(spec)
    target = paths.models_dir / spec.filename
    part_path = paths.models_dir / f"{spec.filename}.part"
    target.write_bytes(b"stale-old-model")

    observed: dict[str, Any] = {}

    def on_read() -> None:
        observed["target_content_during_read"] = target.read_bytes()
        observed["part_exists_during_read"] = part_path.exists()
        observed["part_size_during_read"] = part_path.stat().st_size

    stream = _ProbeStream(data, on_read)
    opened_urls: list[str] = []

    def opener(url: str) -> _ProbeStream:
        opened_urls.append(url)
        return stream

    result = download_model(spec.model_id, paths, registry=registry, opener=opener)

    assert result == target
    assert opened_urls == [spec.url]
    assert observed["target_content_during_read"] == b"stale-old-model"
    assert observed["part_exists_during_read"] is True
    assert stream.closed_by_download is True
    assert target.read_bytes() == data
    assert not part_path.exists()
    assert compute_sha256(target) == spec.sha256
    listed = list_models(paths, registry=registry)
    assert listed[0].status == "present"


def test_download_model_checksum_mismatch_deletes_part_and_preserves_target(
    tmp_path: Path,
) -> None:
    paths = _make_paths(tmp_path)
    paths.models_dir.mkdir(parents=True)
    spec = _spec("paddle_ko", "paddle_ko.bin", b"expected-good-bytes")
    registry = _registry(spec)
    target = paths.models_dir / spec.filename
    part_path = paths.models_dir / f"{spec.filename}.part"
    target.write_bytes(b"existing-good-model")

    def opener(url: str) -> io.BytesIO:
        assert url == spec.url
        return io.BytesIO(b"tampered-download")

    with pytest.raises(AppError) as exc:
        download_model(spec.model_id, paths, registry=registry, opener=opener)

    assert exc.value.code == ErrorCode.E_MODEL_CHECKSUM
    assert exc.value.exit_code == ExitCode.ENVIRONMENT_ERROR
    assert int(exc.value.exit_code) == 4
    assert exc.value.context["model_id"] == "paddle_ko"
    assert exc.value.context["expected_sha256"] == spec.sha256
    assert exc.value.context["actual_sha256"] == hashlib.sha256(b"tampered-download").hexdigest()
    assert not part_path.exists()
    assert list(paths.models_dir.glob("*.part")) == []
    assert target.read_bytes() == b"existing-good-model"


def test_download_model_checksum_mismatch_without_existing_target_leaves_no_file(
    tmp_path: Path,
) -> None:
    paths = _make_paths(tmp_path)
    spec = _spec("fresh", "fresh.bin", b"expected-good-bytes")
    registry = _registry(spec)

    def opener(url: str) -> io.BytesIO:
        return io.BytesIO(b"tampered-download")

    with pytest.raises(AppError) as exc:
        download_model(spec.model_id, paths, registry=registry, opener=opener)

    assert exc.value.code == ErrorCode.E_MODEL_CHECKSUM
    target = paths.models_dir / spec.filename
    assert not target.exists()
    assert not (paths.models_dir / f"{spec.filename}.part").exists()


def test_download_model_opener_failure_cleans_part_and_maps_error(tmp_path: Path) -> None:
    paths = _make_paths(tmp_path)
    spec = _spec("offline", "offline.bin", b"expected-good-bytes")
    registry = _registry(spec)

    def opener(url: str) -> io.BytesIO:
        raise OSError("offline test failure")

    with pytest.raises(AppError) as exc:
        download_model(spec.model_id, paths, registry=registry, opener=opener)

    assert exc.value.code == ErrorCode.E_MODEL_MISSING
    assert exc.value.exit_code == ExitCode.ENVIRONMENT_ERROR
    assert exc.value.context["model_id"] == "offline"
    assert exc.value.context["url"] == spec.url
    assert isinstance(exc.value.__cause__, OSError)
    assert not (paths.models_dir / spec.filename).exists()
    assert not (paths.models_dir / f"{spec.filename}.part").exists()


def _install_cli_registry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    registry: dict[str, ModelSpec],
) -> Path:
    home = tmp_path / "cli-home"
    monkeypatch.setenv("KORSCAN2SHEET_HOME", str(home))
    monkeypatch.setattr(model_store, "DEFAULT_MODEL_REGISTRY", dict(registry))
    models_dir = home / "models"
    models_dir.mkdir(parents=True)
    return models_dir


def test_cli_models_list_outputs_json_statuses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    present_data = b"present-model"
    present_spec = _spec("a_present", "present.bin", present_data)
    missing_spec = _spec("b_missing", "missing.bin", b"missing-model")
    corrupt_spec = _spec("c_corrupt", "corrupt.bin", b"corrupt-model")
    registry = _registry(present_spec, missing_spec, corrupt_spec)
    models_dir = _install_cli_registry(tmp_path, monkeypatch, registry)
    (models_dir / present_spec.filename).write_bytes(present_data)
    (models_dir / corrupt_spec.filename).write_bytes(b"tampered")

    code = main(["models", "list"])
    captured = capsys.readouterr()

    assert code == 0
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["models_dir"] == str(models_dir)
    assert payload["count"] == 3
    by_id = {entry["model_id"]: entry for entry in payload["models"]}
    assert by_id["a_present"]["status"] == "present"
    assert by_id["a_present"]["installed"] is True
    assert by_id["b_missing"]["status"] == "missing"
    assert by_id["b_missing"]["installed"] is False
    assert by_id["b_missing"]["path"] == str(models_dir / "missing.bin")
    assert by_id["c_corrupt"]["status"] == "corrupt"
    assert by_id["c_corrupt"]["actual_sha256"] == hashlib.sha256(b"tampered").hexdigest()


def test_cli_models_verify_reports_json_and_exit_codes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    present_data = b"present-model"
    present_spec = _spec("a_present", "present.bin", present_data)
    missing_spec = _spec("b_missing", "missing.bin", b"missing-model")
    corrupt_spec = _spec("c_corrupt", "corrupt.bin", b"corrupt-model")
    registry = _registry(present_spec, missing_spec, corrupt_spec)
    models_dir = _install_cli_registry(tmp_path, monkeypatch, registry)
    (models_dir / present_spec.filename).write_bytes(present_data)
    (models_dir / corrupt_spec.filename).write_bytes(b"tampered")

    code = main(["models", "verify", "a_present"])
    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["result"]["model_id"] == "a_present"
    assert payload["result"]["status"] == "ok"

    code = main(["models", "verify", "b_missing"])
    captured = capsys.readouterr()
    assert code == int(ExitCode.ENVIRONMENT_ERROR) == 4
    assert captured.out == ""
    error = json.loads(captured.err)
    assert error["code"] == ErrorCode.E_MODEL_MISSING.value
    assert error["exit_code"] == 4

    code = main(["models", "verify", "c_corrupt"])
    captured = capsys.readouterr()
    assert code == 4
    assert captured.out == ""
    error = json.loads(captured.err)
    assert error["code"] == ErrorCode.E_MODEL_CHECKSUM.value
    assert error["exit_code"] == 4

    code = main(["models", "verify"])
    captured = capsys.readouterr()
    assert code == 4
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["ok"] is False
    assert payload["verified"] == 1
    assert payload["missing"] == 1
    assert payload["corrupt"] == 1
    assert payload["exit_code"] == 4
    statuses = {result["model_id"]: result["status"] for result in payload["results"]}
    assert statuses == {"a_present": "ok", "b_missing": "missing", "c_corrupt": "corrupt"}


def test_cli_models_verify_all_success_returns_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    data = b"present-model"
    spec = _spec("a_present", "present.bin", data)
    models_dir = _install_cli_registry(tmp_path, monkeypatch, _registry(spec))
    (models_dir / spec.filename).write_bytes(data)

    code = main(["models", "verify"])
    captured = capsys.readouterr()

    assert code == 0
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["verified"] == 1
    assert payload["missing"] == 0
    assert payload["corrupt"] == 0
    assert payload["exit_code"] == 0


def test_cli_models_download_checksum_failure_returns_environment_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    spec = _spec("bad", "bad.bin", b"expected-good-bytes")
    models_dir = _install_cli_registry(tmp_path, monkeypatch, _registry(spec))

    def fake_urlopen(url: str, timeout: float | None = None) -> io.BytesIO:
        assert url == spec.url
        return io.BytesIO(b"tampered-download")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    code = main(["models", "download", "bad"])
    captured = capsys.readouterr()

    assert code == 4
    assert captured.out == ""
    error = json.loads(captured.err)
    assert error["code"] == ErrorCode.E_MODEL_CHECKSUM.value
    assert error["exit_code"] == 4
    assert not (models_dir / "bad.bin").exists()
    assert not (models_dir / "bad.bin.part").exists()


def test_cli_models_download_unknown_id_is_input_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _install_cli_registry(tmp_path, monkeypatch, {})

    code = main(["models", "download", "unknown"])
    captured = capsys.readouterr()

    assert code == int(ExitCode.INPUT_ERROR) == 2
    assert captured.out == ""
    error = json.loads(captured.err)
    assert error["code"] == ErrorCode.E_INVALID_OPTION.value
    assert error["exit_code"] == 2
