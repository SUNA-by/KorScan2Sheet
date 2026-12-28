from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = PROJECT_ROOT / "scripts" / "build_windows.py"
HEAVY_MODULES = (
    "paddle",
    "paddleocr",
    "paddlepaddle",
    "pytesseract",
    "tesseract",
    "docling",
    "torch",
    "transformers",
    "onnxruntime",
    "huggingface_hub",
)


def _load_build_module() -> ModuleType:
    module_name = "korscan2sheet_build_windows_under_test"
    existing = sys.modules.get(module_name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(module_name, SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _excluded_after_flag(argv: list[str], flag: str = "--exclude-module") -> set[str]:
    result: set[str] = set()
    for index, part in enumerate(argv):
        if part == flag:
            result.add(argv[index + 1])
    return result


@pytest.mark.parametrize(
    ("target", "expected_apps"),
    [
        ("cli", ["korscan2sheet"]),
        ("gui", ["korscan2sheet-gui"]),
        ("both", ["korscan2sheet", "korscan2sheet-gui"]),
    ],
)
def test_dry_run_main_emits_valid_json_plan_for_each_target(
    target: str,
    expected_apps: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_build_module()
    fake_python = str(tmp_path / "python.exe")
    dist_dir = tmp_path / "dist"
    build_dir = tmp_path / "build"

    code = module.main(
        [
            "--target",
            target,
            "--dry-run",
            "--dist-dir",
            str(dist_dir),
            "--build-dir",
            str(build_dir),
            "--python",
            fake_python,
        ]
    )

    assert code == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["schema_version"] == "1.0"
    assert payload["dry_run"] is True
    assert payload["target"] == target
    assert payload["mode"] == "onefile"
    assert payload["platform"] == "windows"
    assert payload["version"] == "0.1.0"
    assert payload["python"] == fake_python
    assert payload["pyinstaller_required"] is True
    assert isinstance(payload["pyinstaller_available"], bool)
    assert "archive" not in payload
    assert "output_dirs" not in payload

    target_keys = ["cli" if app == "korscan2sheet" else "gui" for app in expected_apps]
    expected_stems = [f"korscan2sheet-0.1.0-windows-{key}" for key in target_keys]
    commands = payload["commands"]
    assert [command["target"] for command in commands] == target_keys
    assert [command["app_name"] for command in commands] == expected_stems
    assert payload["artifacts"] == [
        {
            "target": key,
            "path": str(dist_dir / f"{stem}.exe"),
            "sha256_path": str(dist_dir / f"{stem}.exe.sha256"),
            "algorithm": "sha256",
        }
        for key, stem in zip(target_keys, expected_stems, strict=True)
    ]

    for command, stem in zip(commands, expected_stems, strict=True):
        argv = command["argv"]
        assert isinstance(argv, list)
        assert all(isinstance(part, str) for part in argv)
        assert command["shell"] is False
        assert command["cwd"] == str(PROJECT_ROOT)
        assert command["output_path"] == str(dist_dir / f"{stem}.exe")
        assert command["checksum_path"] == str(dist_dir / f"{stem}.exe.sha256")
        assert argv[:4] == [fake_python, "-m", "PyInstaller", "--noconfirm"]
        assert "--onefile" in argv
        assert "--onedir" not in argv
        assert "--clean" in argv
        assert argv[argv.index("--name") + 1] == stem
        assert argv[argv.index("--distpath") + 1] == str(dist_dir)
        assert argv[argv.index("--workpath") + 1] == str(build_dir / command["target"])
        assert argv[argv.index("--paths") + 1] == str(PROJECT_ROOT / "src")
        assert argv[-1] == command["entrypoint"]
        assert Path(command["entrypoint"]).is_file()

        excluded = _excluded_after_flag(argv)
        assert excluded == set(command["excluded_modules"])
        assert set(HEAVY_MODULES) <= excluded
        for excluded_module in excluded:
            assert argv.count(excluded_module) == 1

        if command["target"] == "cli":
            assert "--console" in argv
            assert "--windowed" not in argv
            assert command["windowed"] is False
            assert {"PySide6", "shiboken6", "tkinter"} <= excluded
        else:
            assert "--windowed" in argv
            assert "--console" not in argv
            assert command["windowed"] is True
            assert "PySide6" not in excluded
            assert "PySide6" not in payload["excluded_modules"]

    assert set(HEAVY_MODULES) <= set(payload["excluded_modules"])
    assert not dist_dir.exists()
    assert not build_dir.exists()


@pytest.mark.parametrize(
    ("target", "expected_apps"),
    [
        ("cli", ["korscan2sheet"]),
        ("both", ["korscan2sheet", "korscan2sheet-gui"]),
    ],
)
def test_dry_run_onedir_mode_keeps_archive_contract(
    target: str,
    expected_apps: list[str],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_build_module()
    fake_python = str(tmp_path / "python.exe")
    dist_dir = tmp_path / "dist"
    build_dir = tmp_path / "build"

    code = module.main(
        [
            "--target",
            target,
            "--mode",
            "onedir",
            "--dry-run",
            "--dist-dir",
            str(dist_dir),
            "--build-dir",
            str(build_dir),
            "--python",
            fake_python,
        ]
    )

    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "onedir"
    assert [command["app_name"] for command in payload["commands"]] == expected_apps
    assert payload["output_dirs"] == [str(dist_dir / app) for app in expected_apps]
    assert "artifacts" not in payload
    for command in payload["commands"]:
        assert command["output_dir"] == str(dist_dir / command["app_name"])
        assert "--onedir" in command["argv"]
        assert "--onefile" not in command["argv"]

    archive = payload["archive"]
    assert archive["algorithm"] == "sha256"
    assert archive["members"] == expected_apps
    assert Path(archive["path"]).name == f"korscan2sheet-0.1.0-windows-{target}.zip"
    assert Path(archive["path"]).parent == dist_dir
    assert Path(archive["sha256_path"]).name == f"korscan2sheet-0.1.0-windows-{target}.zip.sha256"
    assert not dist_dir.exists()
    assert not build_dir.exists()


def test_dry_run_does_not_require_pyinstaller(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load_build_module()
    real_find_spec = module.importlib.util.find_spec

    def fake_find_spec(name: str, *args: object, **kwargs: object) -> object:
        if name == "PyInstaller":
            return None
        return real_find_spec(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(module.importlib.util, "find_spec", fake_find_spec)

    assert (
        module.main(
            [
                "--target",
                "cli",
                "--mode",
                "onefile",
                "--dry-run",
                "--dist-dir",
                str(tmp_path / "dist"),
                "--build-dir",
                str(tmp_path / "build"),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["mode"] == "onefile"
    assert payload["pyinstaller_available"] is False
    assert payload["dry_run"] is True


def test_create_build_plan_rejects_unknown_target(tmp_path: Path) -> None:
    module = _load_build_module()
    with pytest.raises(module.BuildError) as exc_info:
        module.create_build_plan(
            "unknown",
            dist_dir=tmp_path / "dist",
            build_dir=tmp_path / "build",
        )
    assert exc_info.value.code == "E_INVALID_OPTION"
    assert exc_info.value.exit_code == 2


def test_create_build_plan_rejects_unknown_mode(tmp_path: Path) -> None:
    module = _load_build_module()
    with pytest.raises(module.BuildError) as exc_info:
        module.create_build_plan(
            "cli",
            mode="unknown",
            dist_dir=tmp_path / "dist",
            build_dir=tmp_path / "build",
        )
    assert exc_info.value.code == "E_INVALID_OPTION"
    assert exc_info.value.exit_code == 2


def test_cli_rejects_unknown_mode(tmp_path: Path) -> None:
    completed = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH),
            "--target",
            "cli",
            "--mode",
            "unknown",
            "--dry-run",
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        shell=False,
    )
    assert completed.returncode == 2
    assert "invalid choice" in completed.stderr


def test_cli_dry_run_subprocess_from_repo_root(tmp_path: Path) -> None:
    completed = subprocess.run(
        [
            sys.executable,
            str(SCRIPT_PATH),
            "--target",
            "both",
            "--mode",
            "onefile",
            "--dry-run",
            "--dist-dir",
            str(tmp_path / "dist"),
            "--build-dir",
            str(tmp_path / "build"),
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        shell=False,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["target"] == "both"
    assert payload["mode"] == "onefile"
    assert [command["target"] for command in payload["commands"]] == ["cli", "gui"]
    assert all(command["shell"] is False for command in payload["commands"])
    assert [Path(artifact["path"]).name for artifact in payload["artifacts"]] == [
        "korscan2sheet-0.1.0-windows-cli.exe",
        "korscan2sheet-0.1.0-windows-gui.exe",
    ]
    assert not (tmp_path / "dist").exists()
    assert not (tmp_path / "build").exists()


def test_compute_sha256_matches_hashlib_and_supports_chunking(tmp_path: Path) -> None:
    module = _load_build_module()
    content = b"korscan2sheet checksum payload " * 25
    artifact = tmp_path / "payload.bin"
    artifact.write_bytes(content)
    expected = hashlib.sha256(content).hexdigest()

    assert module.compute_sha256(artifact) == expected
    assert module.compute_sha256(artifact, chunk_size=7) == expected
    assert module.ARCHIVE_SHA256_ALGORITHM == "sha256"
    with pytest.raises(ValueError, match="chunk_size"):
        module.compute_sha256(artifact, chunk_size=0)


def test_write_sha256_file_creates_sha256sum_compatible_file(tmp_path: Path) -> None:
    module = _load_build_module()
    artifact = tmp_path / "korscan2sheet-0.1.0-windows-cli.exe"
    artifact.write_bytes(b"exe-bytes")
    digest = hashlib.sha256(b"exe-bytes").hexdigest()

    checksum_path = module.write_sha256_file(artifact)

    assert checksum_path == artifact.with_name(f"{artifact.name}.sha256")
    assert checksum_path.read_text(encoding="utf-8") == f"{digest}  {artifact.name}\n"

    custom_path = tmp_path / "checksums" / "custom.sha256"
    returned = module.write_sha256_file(artifact, custom_path)
    assert returned == custom_path
    assert custom_path.read_text(encoding="utf-8") == f"{digest}  {artifact.name}\n"

    with pytest.raises(module.BuildError) as exc_info:
        module.write_sha256_file(tmp_path / "missing.exe")
    assert exc_info.value.code == "E_INPUT_NOT_FOUND"
    assert exc_info.value.exit_code == 2


def test_create_archive_and_checksum_for_onedir_outputs(tmp_path: Path) -> None:
    module = _load_build_module()
    cli_dir = tmp_path / "dist" / "korscan2sheet"
    gui_dir = tmp_path / "dist" / "korscan2sheet-gui"
    (cli_dir / "_internal").mkdir(parents=True)
    gui_dir.mkdir(parents=True)
    (cli_dir / "korscan2sheet.exe").write_bytes(b"cli-exe")
    (cli_dir / "_internal" / "data.txt").write_text("cli-data", encoding="utf-8")
    (gui_dir / "korscan2sheet-gui.exe").write_bytes(b"gui-exe")

    archive_path = tmp_path / "dist" / "korscan2sheet-0.1.0-windows-both.zip"
    created = module.create_archive([cli_dir, gui_dir], archive_path)

    assert created == archive_path
    with zipfile.ZipFile(created) as archive:
        names = sorted(archive.namelist())
        assert names == [
            "korscan2sheet-gui/korscan2sheet-gui.exe",
            "korscan2sheet/_internal/data.txt",
            "korscan2sheet/korscan2sheet.exe",
        ]
        assert archive.read("korscan2sheet/_internal/data.txt") == b"cli-data"

    checksum_path = module.write_sha256_file(created)
    expected_digest = module.compute_sha256(created)
    assert checksum_path.read_text(encoding="utf-8") == f"{expected_digest}  {created.name}\n"


def test_execute_build_refuses_without_pyinstaller(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_build_module()
    plan = module.create_build_plan(
        "cli",
        dist_dir=tmp_path / "dist",
        build_dir=tmp_path / "build",
    )
    real_find_spec = module.importlib.util.find_spec

    def fake_find_spec(name: str, *args: object, **kwargs: object) -> object:
        if name == "PyInstaller":
            return None
        return real_find_spec(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(module.importlib.util, "find_spec", fake_find_spec)

    def fail_run(*args: object, **kwargs: object) -> object:
        raise AssertionError("subprocess.run must not be called when PyInstaller is missing")

    monkeypatch.setattr(module.subprocess, "run", fail_run)

    with pytest.raises(module.BuildError) as exc_info:
        module.execute_build(plan)
    assert exc_info.value.code == "E_ENGINE_MISSING"
    assert exc_info.value.exit_code == 4


def test_execute_build_onefile_runs_list_commands_without_shell_and_writes_checksums(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_build_module()
    dist_dir = tmp_path / "dist"
    plan = module.create_build_plan(
        "both",
        mode="onefile",
        dist_dir=dist_dir,
        build_dir=tmp_path / "build",
        python_executable="C:/fake/python.exe",
    )
    monkeypatch.setattr(module.importlib.util, "find_spec", lambda name: object())

    commands_by_argv = {tuple(command["argv"]): command for command in plan["commands"]}
    calls: list[dict[str, Any]] = []

    def fake_run(argv: list[str], **kwargs: object) -> SimpleNamespace:
        calls.append({"argv": argv, **kwargs})
        command = commands_by_argv[tuple(argv)]
        output_path = Path(command["output_path"])
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(f"exe-{command['target']}".encode())
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    result = module.execute_build(plan)

    assert result["ok"] is True
    assert result["dry_run"] is False
    assert result["mode"] == "onefile"
    assert result["target"] == "both"
    assert "archive" not in result
    assert len(calls) == 2
    for call, command in zip(calls, plan["commands"], strict=True):
        assert call["argv"] == command["argv"]
        assert isinstance(call["argv"], list)
        assert "--onefile" in call["argv"]
        assert call["shell"] is False
        assert call["cwd"] == command["cwd"]
        assert call["check"] is False

    artifacts = result["artifacts"]
    assert [artifact["target"] for artifact in artifacts] == ["cli", "gui"]
    for artifact in artifacts:
        exe_path = Path(artifact["path"])
        checksum_path = Path(artifact["checksum_file"])
        assert exe_path.is_file()
        assert exe_path.parent == dist_dir
        assert checksum_path == exe_path.with_name(f"{exe_path.name}.sha256")
        assert checksum_path.is_file()
        assert artifact["sha256"] == module.compute_sha256(exe_path)
        assert checksum_path.read_text(encoding="utf-8") == (
            f"{artifact['sha256']}  {exe_path.name}\n"
        )
    assert sorted(path.name for path in dist_dir.glob("*.exe")) == [
        "korscan2sheet-0.1.0-windows-cli.exe",
        "korscan2sheet-0.1.0-windows-gui.exe",
    ]
    assert sorted(path.name for path in dist_dir.glob("*.exe.sha256")) == [
        "korscan2sheet-0.1.0-windows-cli.exe.sha256",
        "korscan2sheet-0.1.0-windows-gui.exe.sha256",
    ]
    assert list(dist_dir.glob("*.zip")) == []


def test_execute_build_onefile_fails_when_executable_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_build_module()
    dist_dir = tmp_path / "dist"
    plan = module.create_build_plan(
        "cli",
        mode="onefile",
        dist_dir=dist_dir,
        build_dir=tmp_path / "build",
    )
    monkeypatch.setattr(module.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda argv, **kwargs: SimpleNamespace(returncode=0),
    )

    with pytest.raises(module.BuildError) as exc_info:
        module.execute_build(plan)
    assert exc_info.value.code == "E_BUILD_FAILED"
    assert exc_info.value.exit_code == 1
    assert not list(dist_dir.glob("*.sha256"))


def test_execute_build_onedir_runs_list_commands_without_shell_and_writes_archive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_build_module()
    dist_dir = tmp_path / "dist"
    plan = module.create_build_plan(
        "both",
        mode="onedir",
        dist_dir=dist_dir,
        build_dir=tmp_path / "build",
        python_executable="C:/fake/python.exe",
    )
    for output_dir in plan["output_dirs"]:
        target = Path(output_dir)
        target.mkdir(parents=True, exist_ok=True)
        (target / "app.exe").write_bytes(b"exe")

    monkeypatch.setattr(module.importlib.util, "find_spec", lambda name: object())

    calls: list[dict[str, Any]] = []

    def fake_run(argv: list[str], **kwargs: object) -> SimpleNamespace:
        calls.append({"argv": argv, **kwargs})
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(module.subprocess, "run", fake_run)

    result = module.execute_build(plan)

    assert result["ok"] is True
    assert result["dry_run"] is False
    assert result["mode"] == "onedir"
    assert result["target"] == "both"
    assert len(calls) == 2
    for call, command in zip(calls, plan["commands"], strict=True):
        assert call["argv"] == command["argv"]
        assert isinstance(call["argv"], list)
        assert "--onedir" in call["argv"]
        assert call["shell"] is False
        assert call["cwd"] == command["cwd"]
        assert call["check"] is False
    archive_path = Path(result["archive"])
    checksum_path = Path(result["checksum_file"])
    assert archive_path.is_file()
    assert checksum_path.is_file()
    assert archive_path.parent == dist_dir
    assert result["sha256"] == module.compute_sha256(archive_path)
    assert checksum_path.read_text(encoding="utf-8") == (
        f"{result['sha256']}  {archive_path.name}\n"
    )
    assert list(dist_dir.glob("*.zip.sha256")) == [checksum_path]


def test_execute_build_propagates_pyinstaller_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = _load_build_module()
    dist_dir = tmp_path / "dist"
    plan = module.create_build_plan(
        "cli",
        dist_dir=dist_dir,
        build_dir=tmp_path / "build",
    )
    monkeypatch.setattr(module.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(
        module.subprocess,
        "run",
        lambda argv, **kwargs: SimpleNamespace(returncode=1),
    )

    with pytest.raises(module.BuildError) as exc_info:
        module.execute_build(plan)
    assert exc_info.value.code == "E_BUILD_FAILED"
    assert exc_info.value.exit_code == 1
    assert not list(dist_dir.glob("*.exe"))
    assert not list(dist_dir.glob("*.zip"))
