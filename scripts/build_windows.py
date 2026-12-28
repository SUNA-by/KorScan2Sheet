"""Slim Windows onefile/one-dir build script for KorScan2Sheet (M6).

The default `onefile` mode produces a single downloadable `.exe` per target with
a matching `.sha256` file. `onedir` remains available as a legacy folder + `.zip`
build mode. The script never bundles OCR model weights or heavy OCR SDKs.
PyInstaller is an optional packaging tool; `--dry-run` produces the exact command
plan as JSON without requiring PyInstaller to be installed.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import subprocess
import sys
import tomllib
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

__all__ = [
    "ARCHIVE_SHA256_ALGORITHM",
    "BUILD_MODES",
    "DEFAULT_BUILD_MODE",
    "HEAVY_EXCLUDED_MODULES",
    "BuildError",
    "TargetSpec",
    "compute_sha256",
    "create_archive",
    "create_build_plan",
    "execute_build",
    "main",
    "write_sha256_file",
]

PROJECT_ROOT: Final = Path(__file__).resolve().parents[1]
SRC_DIR_NAME: Final = "src"
DEFAULT_DIST_DIR_NAME: Final = "dist"
DEFAULT_BUILD_DIR_NAME: Final = "pyinstaller"
HASH_CHUNK_SIZE: Final = 1024 * 1024
ARCHIVE_SHA256_ALGORITHM: Final = "sha256"
BUILD_MODES: Final[tuple[str, ...]] = ("onefile", "onedir")
DEFAULT_BUILD_MODE: Final = "onefile"

# Optional OCR SDKs / model runtimes are deliberately excluded from the slim bundle.
# Models are downloaded explicitly at runtime through `models download`.
HEAVY_EXCLUDED_MODULES: Final[tuple[str, ...]] = (
    "paddle",
    "paddleocr",
    "paddlepaddle",
    "pytesseract",
    "tesseract",
    "docling",
    "torch",
    "torchaudio",
    "torchvision",
    "transformers",
    "onnxruntime",
    "safetensors",
    "tensorflow",
    "keras",
    "modelscope",
    "huggingface_hub",
)
CLI_EXCLUDED_MODULES: Final[tuple[str, ...]] = (
    "PySide6",
    "shiboken6",
    "PyQt5",
    "PyQt6",
    "tkinter",
    "pytest",
    "_pytest",
    "mypy",
    "ruff",
)
COMMON_EXCLUDED_MODULES: Final[tuple[str, ...]] = ("pytest", "_pytest", "mypy", "ruff")


@dataclass(frozen=True)
class TargetSpec:
    key: str
    app_name: str
    script: str
    windowed: bool


TARGET_SPECS: Final[dict[str, TargetSpec]] = {
    "cli": TargetSpec(
        key="cli",
        app_name="korscan2sheet",
        script="src/korscan2sheet/__main__.py",
        windowed=False,
    ),
    "gui": TargetSpec(
        key="gui",
        app_name="korscan2sheet-gui",
        script="src/korscan2sheet/gui/app.py",
        windowed=True,
    ),
}


class BuildError(RuntimeError):
    def __init__(self, message: str, *, code: str = "E_BUILD_FAILED", exit_code: int = 1) -> None:
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code


def _resolve_target_specs(target: str) -> tuple[TargetSpec, ...]:
    if target == "both":
        return (TARGET_SPECS["cli"], TARGET_SPECS["gui"])
    spec = TARGET_SPECS.get(target)
    if spec is None:
        raise BuildError(f"Unsupported target: {target}", code="E_INVALID_OPTION", exit_code=2)
    return (spec,)


def _read_project_version(project_root: Path) -> str:
    try:
        payload = tomllib.loads((project_root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return "0.0.0"
    project = payload.get("project")
    if isinstance(project, dict):
        version = project.get("version")
        if isinstance(version, str) and version.strip():
            return version.strip()
    return "0.0.0"


def _resolve_against_root(project_root: Path, value: str | Path) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = project_root / path
    return path.resolve()


def _dedupe(items: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))


def _resolve_mode(mode: str) -> str:
    if mode not in BUILD_MODES:
        raise BuildError(f"Unsupported build mode: {mode}", code="E_INVALID_OPTION", exit_code=2)
    return mode


def _onefile_artifact_stem(version: str, target_key: str) -> str:
    return f"korscan2sheet-{version}-windows-{target_key}"


def _pyinstaller_command(
    spec: TargetSpec,
    *,
    mode: str,
    exe_name: str,
    python_executable: str,
    project_root: Path,
    dist_dir: Path,
    build_dir: Path,
    excluded_modules: Sequence[str],
) -> list[str]:
    entrypoint = project_root / spec.script
    work_dir = build_dir / spec.key
    argv: list[str] = [
        python_executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile" if mode == "onefile" else "--onedir",
        "--name",
        exe_name,
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(work_dir / "spec"),
        "--paths",
        str(project_root / SRC_DIR_NAME),
        "--collect-submodules",
        "korscan2sheet",
        "--log-level",
        "WARN",
        "--windowed" if spec.windowed else "--console",
    ]
    for module in excluded_modules:
        argv.extend(["--exclude-module", module])
    argv.append(str(entrypoint))
    return argv


def create_build_plan(
    target: str = "both",
    *,
    mode: str = DEFAULT_BUILD_MODE,
    project_root: str | Path | None = None,
    python_executable: str | None = None,
    dist_dir: str | Path | None = None,
    build_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Build a deterministic JSON-serializable PyInstaller command plan."""
    resolved_mode = _resolve_mode(mode)
    root = PROJECT_ROOT if project_root is None else Path(project_root).resolve()
    python = sys.executable if python_executable is None else python_executable
    dist = (
        root / DEFAULT_DIST_DIR_NAME if dist_dir is None else _resolve_against_root(root, dist_dir)
    )
    build = (
        root / "build" / DEFAULT_BUILD_DIR_NAME
        if build_dir is None
        else _resolve_against_root(root, build_dir)
    )
    specs = _resolve_target_specs(target)
    version = _read_project_version(root)

    commands: list[dict[str, Any]] = []
    output_dirs: list[str] = []
    artifacts: list[dict[str, str]] = []
    for spec in specs:
        excluded = _dedupe(
            (
                *HEAVY_EXCLUDED_MODULES,
                *COMMON_EXCLUDED_MODULES,
                *(CLI_EXCLUDED_MODULES if spec.key == "cli" else ()),
            )
        )
        if resolved_mode == "onefile":
            stem = _onefile_artifact_stem(version, spec.key)
            exe_path = dist / f"{stem}.exe"
            checksum_path = exe_path.with_name(f"{exe_path.name}.{ARCHIVE_SHA256_ALGORITHM}")
            argv = _pyinstaller_command(
                spec,
                mode=resolved_mode,
                exe_name=stem,
                python_executable=python,
                project_root=root,
                dist_dir=dist,
                build_dir=build,
                excluded_modules=excluded,
            )
            commands.append(
                {
                    "target": spec.key,
                    "entrypoint": str(root / spec.script),
                    "app_name": stem,
                    "windowed": spec.windowed,
                    "argv": argv,
                    "shell": False,
                    "cwd": str(root),
                    "output_path": str(exe_path),
                    "checksum_path": str(checksum_path),
                    "excluded_modules": list(excluded),
                }
            )
            artifacts.append(
                {
                    "target": spec.key,
                    "path": str(exe_path),
                    "sha256_path": str(checksum_path),
                    "algorithm": ARCHIVE_SHA256_ALGORITHM,
                }
            )
            continue

        argv = _pyinstaller_command(
            spec,
            mode=resolved_mode,
            exe_name=spec.app_name,
            python_executable=python,
            project_root=root,
            dist_dir=dist,
            build_dir=build,
            excluded_modules=excluded,
        )
        commands.append(
            {
                "target": spec.key,
                "entrypoint": str(root / spec.script),
                "app_name": spec.app_name,
                "windowed": spec.windowed,
                "argv": argv,
                "shell": False,
                "cwd": str(root),
                "output_dir": str(dist / spec.app_name),
                "excluded_modules": list(excluded),
            }
        )
        output_dirs.append(str(dist / spec.app_name))

    plan: dict[str, Any] = {
        "schema_version": "1.0",
        "dry_run": True,
        "target": target,
        "mode": resolved_mode,
        "platform": "windows",
        "version": version,
        "project_root": str(root),
        "python": python,
        "excluded_modules": list(_dedupe((*HEAVY_EXCLUDED_MODULES, *COMMON_EXCLUDED_MODULES))),
        "commands": commands,
        "pyinstaller_required": True,
        "pyinstaller_available": importlib.util.find_spec("PyInstaller") is not None,
    }
    if resolved_mode == "onefile":
        plan["artifacts"] = artifacts
    else:
        archive_path = dist / f"korscan2sheet-{version}-windows-{target}.zip"
        checksum_path = archive_path.with_name(f"{archive_path.name}.{ARCHIVE_SHA256_ALGORITHM}")
        plan["output_dirs"] = output_dirs
        plan["archive"] = {
            "path": str(archive_path),
            "sha256_path": str(checksum_path),
            "algorithm": ARCHIVE_SHA256_ALGORITHM,
            "members": [spec.app_name for spec in specs],
        }
    return plan


def compute_sha256(path: str | Path, *, chunk_size: int = HASH_CHUNK_SIZE) -> str:
    """Return the lowercase SHA-256 digest of a file without loading it all in memory."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def write_sha256_file(path: str | Path, checksum_path: str | Path | None = None) -> Path:
    """Write a sha256sum-compatible `<digest>  <filename>` checksum file."""
    artifact = Path(path)
    if not artifact.is_file():
        raise BuildError(
            f"Artifact not found for checksum: {artifact}",
            code="E_INPUT_NOT_FOUND",
            exit_code=2,
        )
    destination = (
        Path(checksum_path)
        if checksum_path is not None
        else artifact.with_name(f"{artifact.name}.sha256")
    )
    digest = compute_sha256(artifact)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(f"{digest}  {artifact.name}\n", encoding="utf-8")
    return destination


def create_archive(
    output_dirs: Sequence[str | Path],
    archive_path: str | Path,
) -> Path:
    """Create a .zip archive from built one-dir output folders."""
    if not output_dirs:
        raise BuildError("No output directories were provided for archiving")
    destination = Path(archive_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(
        destination,
        mode="w",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=9,
    ) as archive:
        for raw_dir in output_dirs:
            source_dir = Path(raw_dir)
            if not source_dir.is_dir():
                raise BuildError(
                    f"Built output directory not found: {source_dir}",
                    code="E_INPUT_NOT_FOUND",
                    exit_code=2,
                )
            for file_path in sorted(source_dir.rglob("*")):
                if not file_path.is_file():
                    continue
                arcname = (Path(source_dir.name) / file_path.relative_to(source_dir)).as_posix()
                archive.write(file_path, arcname=arcname)
    return destination


def execute_build(plan: dict[str, Any]) -> dict[str, Any]:
    """Run the planned PyInstaller commands, then write SHA-256 sidecar files."""
    if importlib.util.find_spec("PyInstaller") is None:
        raise BuildError(
            "PyInstaller is not installed. Install it only for packaging builds: "
            'python -m pip install "pyinstaller>=6.0,<7"',
            code="E_ENGINE_MISSING",
            exit_code=4,
        )
    commands = plan.get("commands")
    if not isinstance(commands, list) or not commands:
        raise BuildError("Build plan contains no PyInstaller commands")
    for command in commands:
        argv = [str(part) for part in command["argv"]]
        cwd = str(command.get("cwd") or PROJECT_ROOT)
        completed = subprocess.run(argv, cwd=cwd, shell=False, check=False)
        if completed.returncode != 0:
            raise BuildError(
                f"PyInstaller failed for target {command.get('target')!r} "
                f"with exit code {completed.returncode}"
            )

    mode = str(plan.get("mode", "onedir"))
    if mode == "onefile":
        artifacts = plan.get("artifacts")
        if not isinstance(artifacts, list) or not artifacts:
            raise BuildError("Build plan is missing onefile artifact paths")
        results: list[dict[str, str]] = []
        for artifact in artifacts:
            exe_path = Path(str(artifact["path"]))
            if not exe_path.is_file():
                raise BuildError(
                    f"Built executable not found: {exe_path}",
                    code="E_BUILD_FAILED",
                    exit_code=1,
                )
            checksum_path = write_sha256_file(exe_path, artifact.get("sha256_path"))
            results.append(
                {
                    "target": str(artifact.get("target")),
                    "path": str(exe_path),
                    "sha256": compute_sha256(exe_path),
                    "checksum_file": str(checksum_path),
                }
            )
        return {
            "ok": True,
            "dry_run": False,
            "target": plan.get("target"),
            "mode": "onefile",
            "artifacts": results,
        }

    archive_info = plan.get("archive")
    if not isinstance(archive_info, dict) or not archive_info.get("path"):
        raise BuildError("Build plan is missing archive output path")
    archive_path = Path(str(archive_info["path"]))
    created = create_archive([str(path) for path in plan["output_dirs"]], archive_path)
    checksum_path = write_sha256_file(created, archive_info.get("sha256_path"))
    return {
        "ok": True,
        "dry_run": False,
        "target": plan.get("target"),
        "mode": mode,
        "archive": str(created),
        "sha256": compute_sha256(created),
        "checksum_file": str(checksum_path),
        "output_dirs": list(plan["output_dirs"]),
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build slim Windows executables for KorScan2Sheet",
    )
    parser.add_argument(
        "--target",
        choices=("cli", "gui", "both"),
        default="both",
        help="Bundle target: cli, gui, or both (default: both)",
    )
    parser.add_argument(
        "--mode",
        choices=BUILD_MODES,
        default=DEFAULT_BUILD_MODE,
        help="Build mode: onefile (single .exe, default) or onedir (legacy folder + .zip)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Only print the planned commands/paths as JSON; do not run PyInstaller",
    )
    parser.add_argument(
        "--dist-dir",
        default=None,
        help="Output dist directory (default: <repo>/dist)",
    )
    parser.add_argument(
        "--build-dir",
        default=None,
        help="PyInstaller work/spec directory (default: <repo>/build/pyinstaller)",
    )
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="Python executable used for `python -m PyInstaller` (default: current)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        plan = create_build_plan(
            args.target,
            mode=args.mode,
            python_executable=args.python,
            dist_dir=args.dist_dir,
            build_dir=args.build_dir,
        )
        if args.dry_run:
            print(json.dumps(plan, ensure_ascii=False, indent=2))
            return 0
        result = execute_build(plan)
    except BuildError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": str(exc),
                    "code": exc.code,
                    "exit_code": exc.exit_code,
                },
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return exc.exit_code
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
