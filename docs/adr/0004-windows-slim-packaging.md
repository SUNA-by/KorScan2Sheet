# ADR-0004: Windows onefile 단일 `.exe` 슬림 패키징 및 서드파티 라이선스 고지

- 상태: Accepted
- 날짜: 2026-12-28
- 관련: PRD FR-14, M6, ADR-0002

## 맥락

KorScan2Sheet는 한국어 PDF·스캔 문서를 오프라인으로 변환하는 도구이며, Windows 사용자가 Python 환경 없이
CLI(`korscan2sheet`)와 선택적 데스크톱 GUI(`korscan2sheet-gui`)를 실행할 수 있어야 한다(PRD FR-14).
동시에 다음 제약을 지켜야 한다.

- OCR 모델 가중치와 무거운 OCR SDK/ML 런타임(`paddleocr`, `pytesseract`, `torch` 등)은 번들에 포함하지 않는다.
  모델은 런타임에 `models download` 명시 명령과 SHA-256 검증으로만 내려받는다(FR-12).
- `PySide6`는 선택적 extra(`gui`)이며, CLI 실행/테스트/기본 개발 환경에는 강제되지 않는다.
- PyInstaller는 선택적 패키징 도구로만 취급하며, 설치되지 않은 환경에서도 빌드 계획을 오프라인으로 검증할 수 있어야 한다.
- Windows 경로/프로세스 안전성(`pathlib.Path`, `subprocess.run(..., shell=False)` 리스트 인자)을 지켜야 한다.
- 재배포 시 서드파티 라이선스 고지 의무(특히 PySide6/Qt LGPL, PDFium/OpenCV/numpy 번들 구성요소)를 추적해야 한다.

## 결정

### 1. 빌드 스크립트와 타깃

- `scripts/build_windows.py`가 기본 `--mode onefile`로 PyInstaller `--onefile` 단일 `.exe`를 생성한다.
  레거시 `--mode onedir`은 기존 폴더 + `.zip` 번들을 생성한다.
- `--mode`는 `onefile`(기본값) / `onedir`(레거시) 두 가지를 지원한다.
- `--target`은 다음 세 가지를 지원한다.
  - `cli`: 논리 앱 이름 `korscan2sheet`, 엔트리포인트 `src/korscan2sheet/__main__.py`, `--console`.
  - `gui`: 논리 앱 이름 `korscan2sheet-gui`, 엔트리포인트 `src/korscan2sheet/gui/app.py`, `--windowed`.
  - `both`(기본값): `cli` → `gui` 순서로 두 타깃을 빌드.
- 각 명령은 `[python, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile"|"--onedir", "--name", <onefile: korscan2sheet-<version>-windows-<cli|gui> | onedir: app name>, "--distpath", <repo>/dist, "--workpath", <repo>/build/pyinstaller/<target>, "--specpath", <repo>/build/pyinstaller/<target>/spec, "--paths", <repo>/src, "--collect-submodules", "korscan2sheet", "--log-level", "WARN", "--console"|"--windowed", <제외 모듈>, <entrypoint>]` 형태의 리스트 인자로 구성한다.
- 실제 실행은 `subprocess.run(argv, cwd=<repo>, shell=False, check=False)`로만 수행한다.
- 출력은 `onefile` 모드에서 `dist/korscan2sheet-<version>-windows-<cli|gui>.exe`(타깃별 단일 실행 파일),
  `onedir` 모드에서 `dist/korscan2sheet`, `dist/korscan2sheet-gui` 폴더이다. `build/`는 작업/스펙 전용으로 두며
  `dist/`, `build/`, `*.spec`, `*.exe`는 `.gitignore`로 제외하고 저장소에 커밋하지 않는다.

### 2. 제외 모듈 목록과 `gui` extra 포함 범위

모든 타깃에 공통으로 적용되는 무거운 SDK/ML 런타임 제외 목록(`HEAVY_EXCLUDED_MODULES`):

`paddle`, `paddleocr`, `paddlepaddle`, `pytesseract`, `tesseract`, `docling`, `torch`, `torchaudio`, `torchvision`,
`transformers`, `onnxruntime`, `safetensors`, `tensorflow`, `keras`, `modelscope`, `huggingface_hub`

- 공통 개발 도구 제외(`COMMON_EXCLUDED_MODULES`): `pytest`, `_pytest`, `mypy`, `ruff`.
- `cli` 타깃 추가 제외(`CLI_EXCLUDED_MODULES`): `PySide6`, `shiboken6`, `PyQt5`, `PyQt6`, `tkinter`(+ 공통 제외).
- `gui` 타깃은 `PySide6`를 제외하지 않으며, 빌드 환경에 `gui` extra(`PySide6>=6.7`)가 설치되어 있어야 한다.
  `gui` extra의 범위는 PySide6 하나로 제한하며 OCR SDK는 포함하지 않는다.
- `ocr-paddle`, `ocr-tesseract` 어댑터와 `*.pt`/`*.pth`/`*.onnx`/`*.bin`/`*.gguf` 등 모델 가중치는 번들하지 않는다.
  `ocr-docling` extra는 예약 상태로 비어 있다.
- 제외 목록을 변경할 때는 `scripts/build_windows.py`, `tests/unit/test_build_windows.py`,
  `THIRD_PARTY_NOTICES.md`, 이 ADR을 같은 변경에서 함께 갱신한다.

### 3. `--dry-run` 계약과 종료 코드

- `--dry-run`은 PyInstaller를 import/실행하지 않고(`importlib.util.find_spec("PyInstaller")`로 존재 여부만 기록)
  다음을 JSON으로 표준출력에 기록하고 exit `0`으로 종료한다.
  - `schema_version`, `dry_run`, `target`, `mode="onefile"|"onedir"`, `platform="windows"`, `version`(`pyproject.toml`),
    `python`, `excluded_modules`, `pyinstaller_required=true`, `pyinstaller_available`
  - `commands[]`: `target`, `entrypoint`, `app_name`, `windowed`, `argv`(리스트), `shell=false`, `cwd`,
    `output_path`, `checksum_path`(onefile) 또는 `output_dir`(onedir), `excluded_modules`
  - `onefile`: `artifacts[]`(`target`, `path`, `sha256_path`, `algorithm="sha256"`)
  - `onedir`: `output_dirs[]`, `archive`(`path`, `sha256_path`, `algorithm="sha256"`, `members`)
- `--dry-run`은 `dist/`/`build/` 디렉터리를 생성하지 않으며, `tests/unit/test_build_windows.py`가 `cli`/`gui`/`both`
  계획(onefile 기본값 및 onedir 레거시), 제외 플래그, `.exe`/`.exe.sha256` 경로를 검증한다.
- 재실행 가능한 오류는 다른 CLI 계약과 동일하게 JSON(`ok=false`, `code`, `exit_code`)으로 stderr에 기록한다.
  - 잘못된 `--target`/`--mode`: `E_INVALID_OPTION`, exit `2`
  - PyInstaller 미설치 상태에서 실제 빌드 시도: `E_ENGINE_MISSING`, exit `4`
  - PyInstaller 비정상 종료/빌드 실패(onefile 산출 `.exe` 누락 포함): `E_BUILD_FAILED`, exit `1`
  - 체크섬 대상 아카이브/출력 디렉터리 누락(onedir): `E_INPUT_NOT_FOUND`, exit `2`

### 4. 실행 파일/아카이브와 SHA-256 체크섬 명명 규칙

- `onefile` 실행 파일(기본): `dist/korscan2sheet-<version>-windows-<cli|gui>.exe`
  - `<version>`은 `pyproject.toml`의 `project.version`(현재 `0.1.0`), `<cli|gui>`는 타깃 키(`both`여도 타깃별 파일명).
  - 압축 해제나 Python 설치 없이 파일 하나만 내려받아 실행할 수 있다.
  - 체크섬 sidecar: `<exe>.sha256` (예: `korscan2sheet-0.1.0-windows-cli.exe.sha256`).
- `onedir`(레거시): 아카이브 `dist/korscan2sheet-<version>-windows-<target>.zip`
  - `<target>`은 `cli`/`gui`/`both`. zip 내부 최상위 디렉터리는 각 앱 이름(`korscan2sheet/`, `korscan2sheet-gui/`)이며
    `ZIP_DEFLATED`로 저장하고 체크섬은 `<archive>.sha256`.
- 체크섬 파일 내용은 sha256sum 호환 형식 `<lowercase hex sha256><공백 2칸><파일명>\n` (UTF-8).
  해시는 1 MiB 청크 스트리밍으로 계산하며 알고리즘 식별자는 `sha256`으로 고정한다.
- Release CI는 `dist/*.exe`와 `dist/*.exe.sha256`을 함께 아티팩트 업로드 및 GitHub Release에 첨부한다.

### 5. CI 전용 PyInstaller 설치와 Release 워크플로

- PyInstaller는 `pyproject.toml`의 `dependencies`, `optional-dependencies`, `dev` extra 어디에도 추가하지 않는다.
  `--dry-run`과 단위 테스트는 PyInstaller 없이 동작해야 한다.
- `.github/workflows/release.yml`이 `v*` 태그 푸시와 `workflow_dispatch`에서만 `python -m pip install "pyinstaller>=6.0,<7"`로
  빌드 전용 설치를 수행한다.
- Release 워크플로는 `windows-latest`, Python `3.11`, `QT_QPA_PLATFORM=offscreen`, `PYTHONUTF8=1`에서 다음 순서를 강제한다.
  1. `python -m pip install -e ".[dev,gui]"` 후 Ruff(`check`, `format --check`), `mypy src`, `pytest`, `scripts/check_offline.py`
  2. `python scripts/build_windows.py --target both --mode onefile --dry-run` 검증
  3. `python scripts/build_windows.py --target both --mode onefile` 실제 빌드
  4. `dist/korscan2sheet-*-windows-cli.exe --version` 및 `doctor` 스모크 테스트로 실제 `.exe` 기동 검증
  5. `dist/*.exe`, `dist/*.exe.sha256`을 `actions/upload-artifact@v4`로 업로드
  6. 태그 푸시(`refs/tags/v*`)에서만 `softprops/action-gh-release@v2`로 GitHub Release 게시(`permissions: contents: write`).
     `workflow_dispatch`는 아티팩트 업로드까지만 수행한다.
- `.github/workflows/ci.yml`은 `ubuntu-latest`/`windows-latest`, Python 3.11에서 `.[dev]`만 설치해
  Ruff, mypy, pytest, `scripts/check_offline.py`를 검증한다(PySide6/PyInstaller 미설치 상태에서 기본 스위트 통과).

### 6. 서드파티 라이선스 고지 절차

- `THIRD_PARTY_NOTICES.md`를 단일 고지 문서로 유지한다.
  - 필수 의존성 9종(`pydantic`, `platformdirs`, `PyYAML`, `openpyxl`, `Pillow`, `pypdfium2`, `numpy`,
    `opencv-python-headless`, `python-docx`)과 선택적 의존성(`PySide6`, `pytesseract`, `paddleocr`/`paddlepaddle`)의
    용도·라이선스 요약을 기록한다.
  - 번들 제외 항목(OCR SDK/모델 가중치, CLI 타깃의 PySide6), 빌드 도구(PyInstaller 부트로더 예외), 전이 의존/번들
    바이너리(PDFium, OpenBLAS, Qt 등) 주의사항을 기록한다.
  - 외부 재배포 전 포함된 정확한 버전의 공식 라이선스 전문/`NOTICE`를 재확인해 동봉하는 체크리스트를 유지한다.
- `gui`/`both` 타깃은 `PySide6`(LGPL-3.0 또는 Qt 상용 라이선스)를 포함하므로 LGPL-3.0 전문 동봉, Qt 라이브러리
  동적 링크/교체 가능성 보장 등 의무를 배포 전 별도 검토한다.
- 의존성 추가/버전 변경/번들 정책 변경 시 `pyproject.toml`, `scripts/build_windows.py`, 이 ADR, `THIRD_PARTY_NOTICES.md`를
  함께 갱신한다.

## 결과

- `scripts/build_windows.py`와 `release.yml`이 onefile 단일 `.exe` 정책을 구현하며, `tests/unit/test_build_windows.py`가
  dry-run 계획(onefile/onedir), 제외 모듈, `shell=False` 실행, `.exe`/`.exe.sha256` 및 레거시 아카이브/체크섬 헬퍼를 검증한다.
- 기본 테스트 스위트는 PyInstaller/PySide6/실 OCR SDK 없이 100% 오프라인으로 실행된다.
- 2026-12-28 v0.1.0 기준 Windows CI(`release.yml`)가 onefile `.exe` 빌드, CLI `--version`/`doctor` 스모크, 아티팩트 업로드,
  태그 푸시 GitHub Release 게시를 검증한다.

## 재검토 조건

- onefile 실행 시 임시 압축 해제 오버헤드로 시작 시간/백신 오탐이 허용 불가하거나 PySide6 LGPL 의무 대응이 부담되면
  GUI 배포 전략(onedir + 설치 프로그램, 별도 설치형 GUI, Tauri sidecar 등)을 별도 ADR로 재검토한다.
- 실 OCR 엔진을 번들에 포함해야 하는 제품 요구가 생기면 이 ADR을 개정하고 라이선스/용량/모델 배포 정책을 재결정한다.
- PyInstaller 메이저 버전 변경 또는 실행 파일/아카이브 명명·체크섬 규칙 변경 시 Release 자산 이름과 문서를 동시에 갱신한다.
