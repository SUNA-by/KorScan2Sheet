# KorScan2Sheet

**완전 오프라인 Windows 문서·표 변환기** — 한국어 PDF·스캔 문서의 표와 본문을 복원해 `.xlsx`/`.csv`/`.docx`로 내보내는 CLI + 선택적 데스크톱 GUI입니다.

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20%7C%20POSIX-0078D6)
![Offline](https://img.shields.io/badge/Offline-network%20blocked%20by%20default-success)
![Tests](https://img.shields.io/badge/tests-318%20passed%2C%203%20skipped-brightgreen)
![Version](https://img.shields.io/badge/release-v0.1.0%20ready-blue)
![License](https://img.shields.io/badge/license-MIT-green)

> **상태 요약 (v0.1.0 릴리스 준비):** M0~M6 구현 완료 · 테스트 `318 passed, 3 skipped` ·
> `ruff check`/`ruff format --check`/`mypy src`/`scripts/check_offline.py`/`build_windows.py --target both --mode onefile --dry-run` 통과.
> 실제 PyInstaller `.exe` 빌드와 GitHub Release 게시는 `release.yml` CI에서 검증됩니다.

외부 서버 업로드나 기본 경로의 네트워크 호출 없이 동작하며, 선택적 PySide6 데스크톱 GUI와
실제 개인정보 대신 가상 데이터로 만든 합성 한국어 문서 벤치마크를 제공합니다.

## 현재 구현 상태

**M0~M6 완료 (v0.1.0 릴리스 준비 상태).**

- **M0 기반 계약:** `pyproject.toml`, Pydantic v2 기반 IR(`docs/PRD.md` §5), 구조화 에러/종료 코드,
  실행 설정, 이벤트/취소 토큰, 로깅, 오프라인 테스트 가드, CI 워크플로
- **M1 코어 파이프라인/렌더러:** `mock` OCR 어댑터, 표 병합 충돌 방어(`OccupancyGrid`), 한글 텍스트/숫자 후처리,
  XLSX/CSV/DOCX/IR/manifest 렌더링, `convert`/`inspect`
- **M2 PDF/이미지 I/O/전처리:** PDF/이미지 로더, 디지털/스캔/혼합 페이지 triage, 네이티브 PDF 텍스트·표 추출,
  전처리 프리셋(`none`, `fast`, `scan_clean`, `heavy_stamp`), 붉은 직인 억제, `fallback_grid` 폴백,
  `batch`(재개/리포트), `doctor`
- **M3 선택적 OCR 어댑터/모델 관리:** 지연 import 기반 `tesseract`/`paddle` 어댑터와 레지스트리 진단,
  `models list/verify/download`(명시적 다운로드 + SHA-256 검증; 기본 레지스트리는 미확인 URL/해시를 넣지 않음)
- **M4 합성 벤치마크/회귀 검증:** 4종 템플릿 × 6종 열화 프리셋 합성 데이터 생성기, `CER`/`table_cell_f1`/
  `merge_accuracy`/지연시간/`peak_rss_mb` 계측, `bench` CLI, `report.json`/`report.md`,
  `--baseline` 회귀 게이트(`E_QUALITY_GATE`, exit `3`), `benchmarks/baseline.json`(mock 하네스 전용), `docs/benchmarks.md`
- **M5 PySide6 얇은 데스크톱 GUI(선택 extra `gui`):** 파일/폴더 드래그&드롭 대기열, 출력 폴더/포맷/엔진/
  전처리/옵션 선택, `QThread` 백그라운드 변환·진행률·실시간 로그·취소, 출력 폴더 열기, `doctor` 탭.
  PySide6 없이도 동작하는 순수 Python 워커 컨트롤러(`gui/worker.py`)와 지연 import Qt 래퍼를 분리했습니다.
- **M6 Windows 슬림 패키징/릴리즈:** PyInstaller onefile 단일 `.exe` 빌드 스크립트(`scripts/build_windows.py`,
  `--target cli|gui|both`, `--mode onefile|onedir`, `--dry-run` JSON 계획, `.exe`/`.exe.sha256` 생성,
  무거운 OCR SDK·모델 제외; `onedir`은 레거시 `.zip` 모드로 유지), `v*` 태그/수동 실행 Release 워크플로
  (`.github/workflows/release.yml`, CLI `.exe` `--version`/`doctor` 스모크 테스트 포함), 서드파티 라이선스 고지
  (`THIRD_PARTY_NOTICES.md`), 빌드 산출물/모델 가중치 `.gitignore` 보강.

## 아키텍처: Core–Adapter–Renderer 단방향 3계층

```mermaid
flowchart TD
    subgraph ENTRY["진입점 · 얇은 어댑터"]
        CLI["cli/<br/>convert · batch · inspect · doctor · models · bench"]
        GUI["gui/<br/>순수 Python worker + 지연 import PySide6 app"]
    end

    subgraph CORE["Core · 오케스트레이션"]
        PIPE["core.pipeline / core.batch"]
        DOMAIN["io · preprocess · postprocess<br/>loader/triage · OccupancyGrid · numeric"]
        CONTRACTS["공통 계약<br/>errors · events · ir · config"]
    end

    subgraph ADAPTER["Adapter · OCR 격리"]
        REG["adapters.registry<br/>지연 조회 · 가용성 진단"]
        LOCAL["mock · fallback_grid"]
        OPT["tesseract · paddle<br/>선택 extra · 지연 import"]
    end

    subgraph RENDERER["Renderer · 출력 전용"]
        OUT["renderers<br/>xlsx · csv · docx · ir · manifest"]
    end

    CLI --> PIPE
    CLI --> REG
    GUI --> PIPE
    GUI --> REG
    PIPE --> DOMAIN
    PIPE --> REG
    PIPE --> OUT
    REG --> LOCAL
    REG -.->|"선택 시에만 import"| OPT
    OPT -.->|"런타임 SDK (번들 제외)"| SDK["pytesseract / paddleocr"]
    DOMAIN --> CONTRACTS
    REG --> CONTRACTS
    OUT --> CONTRACTS
```

- **Core (`core/`, `io/`, `preprocess/`, `postprocess/`)**: 페이지 스트리밍·triage·폴백 오케스트레이션과
  결정론적 후처리를 담당하며, Adapter 인터페이스와 Renderer 공개 함수만 호출합니다.
- **Adapter (`adapters/`)**: `BaseOCREngine` 계약으로 `mock`/`fallback_grid`/`tesseract`/`paddle`을 격리합니다.
  Adapter는 Renderer·CLI·GUI를 import하지 않고, 선택적 SDK는 실행/가용성 검사 시점에만 지연 import합니다.
- **Renderer (`renderers/`)**: `core.security`와 공통 계약 외에는 의존하지 않고 `.xlsx`/`.csv`/`.docx`/`.ir.json`/manifest를 생성합니다.
- **진입점 (`cli/`, `gui/`)**: `cli/`는 `gui`를 import하지 않고, `gui/`는 `core.pipeline`/`core.batch`/`events`/`config`/`errors`/`adapters.registry`만 사용합니다.
- **Bench (`bench/`)와 스크립트 (`scripts/`)**: 합성 데이터 생성·지표·회귀 게이트와 오프라인/패키징 검증을 담당합니다.

## 설계 의도 (Engineering Highlights)

1. **기본 오프라인 가드 (`scripts/check_offline.py`)** — `tests/conftest.py`가 기본 테스트 스위트의 모든 소켓 연결/DNS를
   차단하고, `scripts/check_offline.py`가 동일 가드를 독립적으로 검증합니다. `convert`/`batch`/`inspect`/`bench`
   실행 경로는 네트워크를 호출하지 않으며, 다운로드는 `models download` 명시 명령 + SHA-256 검증에서만 허용됩니다.
2. **결정론적 후처리 (`OccupancyGrid` + 수식 인젝션 방어)** — `postprocess/tables.py`가 모든 셀의 점유 영역을 검사해
   겹치는 병합을 안전 분할/축소하고 `W_MERGE_CONFLICT`를 남깁니다. `core/security.py`는 문자열 셀이 `=`, `+`, `-`, `@`,
   `\t`, `\r`로 시작할 때 `'`를 접두해 수식 인젝션을 막되(`--safe-formulas` 기본 ON), 정상 파싱된 음수 숫자는 보존합니다.
   한국어 숫자/통화/날짜 파싱은 ADR-0003의 보수적 규칙과 `--preserve-raw` 원본 보존을 따릅니다.
3. **지연 import 기반 선택적 OCR 어댑터·GUI 격리** — `pytesseract`, `paddleocr`/`paddlepaddle`, `PySide6`는 필수 의존성이
   아니며 모듈 최상단에서 import하지 않습니다. 미설치 시 `E_ENGINE_MISSING`(exit `4`)으로 명시 실패하고, GUI는
   `gui/worker.py`의 순수 Python 컨트롤러로 PySide6 없이 테스트되며 `gui/app.py`와 Qt 래퍼만 지연 import합니다.
   PyInstaller 슬림 번들도 무거운 OCR SDK/ML 런타임과 모델 가중치를 제외합니다.
4. **합성 한국어 문서 벤치마크 및 회귀 게이트** — 가상 데이터 기반 4종 템플릿 × 6종 열화 프리셋(24 샘플)으로
   `CER`, `table_cell_f1`, `merge_accuracy`, `p50`/`p95` 지연, `peak_rss_mb`를 측정하고 `report.json`/`report.md`로
   기록합니다. `benchmarks/baseline.json` 대비 `table_cell_f1` 하락 `> 0.02` 또는 `CER` 악화 `> 0.02` 시
   `--fail-on-regression`이 `E_QUALITY_GATE`(exit `3`)로 실패합니다.

> **`benchmarks/baseline.json` 수치 주의:** 이 파일의 수치는 `--engine mock --seed 42` 실행으로 기록한
> **mock 하네스 회귀 검증용 실측값**이며 실제 OCR 인식 품질 지표가 아닙니다
> (`engine="mock"`, `note="harness regression baseline, not OCR quality"`; 예: `cer≈0.7729`, `table_cell_f1≈0.0120`,
> `merge_accuracy=0.0`, `peak_rss_mb≈187.96`은 mock 고정 출력 기준 측정값). 실 OCR 기준선은 엔진별 파일로 분리하며,
> 이 수치로 실제 OCR 성능을 주장하지 않습니다. 자세한 내용은 [`docs/benchmarks.md`](docs/benchmarks.md)를 참고하세요.

## 요구 사항 및 설치

- Python 3.11 이상 (개발/검증 환경: Python 3.12.2)
- 기본 의존성은 `pydantic`, `platformdirs`, `PyYAML`, `openpyxl`, `python-docx`, `Pillow`, `pypdfium2`,
  `numpy`, `opencv-python-headless`이며 모두 오프라인 동작용입니다.
- 선택적 extra: `gui`(PySide6), `ocr-paddle`, `ocr-tesseract`, `ocr-docling`(실 SDK/모델은 별도 설치·검증 필요)

```bash
python -m pip install -e ".[dev]"
python -m pip install -e ".[gui]"  # PySide6 데스크톱 GUI를 실행할 때만 필요
```

## CLI 사용법

```bash
# 버전 확인
python -m korscan2sheet --version

# 단일 파일 변환 (기본 --format xlsx, --engine mock)
python -m korscan2sheet convert input.pdf --out out_dir --engine mock --format xlsx

# 변환 없이 페이지 라우팅/크기/텍스트 길이 점검
python -m korscan2sheet inspect input.pdf

# 디렉터리 일괄 변환 (batch_report.json 생성, --resume 재개 지원)
python -m korscan2sheet batch input_dir --out out_dir --glob "*.pdf" --recursive --resume

# 환경/패키지/등록 엔진 진단 (JSON)
python -m korscan2sheet doctor

# 모델 관리 (명시적 명령에서만 다운로드)
python -m korscan2sheet models list
python -m korscan2sheet models verify
python -m korscan2sheet models download <model_id>

# 합성 벤치마크 실행
python -m korscan2sheet bench --out bench_out --engine mock --seed 42

# 저장소 mock 기준선과 비교 (회귀 시 exit 3)
python -m korscan2sheet bench --out bench_out --engine mock --seed 42 \
  --baseline benchmarks/baseline.json --fail-on-regression
```

주요 `convert`/`batch` 옵션: `--format xlsx|csv|docx|ir|both`, `--engine`, `--pages 1-3,5`,
`--preprocess none|fast|scan_clean|heavy_stamp`, `--suppress-stamp`, `--allow-fallback`, `--strict`,
`--safe-formulas`(기본 ON), `--sheet-mode per_page|per_table|single`(기본 `per_page`, `convert`/`batch` 공통).
`bench` 옵션: `--out`, `--engine`, `--seed`, `--templates`, `--presets`, `--baseline`, `--fail-on-regression`.

### 데스크톱 GUI (선택 extra `gui`)

```bash
# PySide6 설치 후 실행 (python -m 또는 스크립트 엔트리포인트)
python -m korscan2sheet.gui.app
korscan2sheet-gui
```

- 파일/폴더를 드래그&드롭하거나 파일 선택 버튼으로 배치 큐에 추가하고, 출력 폴더·출력 포맷
  (`xlsx`, `csv`, `docx`, `ir`)·엔진·전처리 프리셋·`--suppress-stamp`/`--strict`/`--preserve-raw`/
  `--safe-formulas` 옵션을 선택해 변환합니다.
- 변환은 `QThread`에서 실행되며 진행률/로그/취소가 `ProgressEvent`와 `CancelToken`으로 UI와 통신합니다.
  파일 여러 개는 각각 하위 폴더에, 폴더 입력은 `batch`로 처리해 `batch_report.json`을 생성합니다.
- `환경 점검 (doctor)` 탭에서 Python/OS/의존성/엔진 가용성을 확인할 수 있습니다.
- `PySide6`는 필수 의존성이 아닙니다. 미설치 상태에서 GUI를 실행하면 `E_ENGINE_MISSING` 안내를 출력하고
  종료 코드 `4`로 종료되며, 코어 CLI와 기본 테스트 스위트는 그대로 동작합니다.

## Windows 슬림 빌드 및 릴리즈

PyInstaller는 **선택적 패키징 도구**이며 런타임/개발 필수 의존성에 추가하지 않습니다. `--dry-run`은
PyInstaller가 설치되지 않은 환경에서도 빌드 계획(리스트 인자, `shell=False`, 출력 경로, 제외 모듈)을
JSON으로 출력하고 종료 코드 `0`으로 끝납니다.

```bash
# 1) 빌드 계획만 오프라인으로 확인 (PyInstaller 불필요)
python scripts/build_windows.py --target cli --mode onefile --dry-run
python scripts/build_windows.py --target gui --mode onefile --dry-run
python scripts/build_windows.py --target both --mode onefile --dry-run

# 2) 실제 Windows 단일 .exe(onefile) 빌드 (PyInstaller를 별도로 설치한 빌드 환경에서만 실행)
python -m pip install "pyinstaller>=6.0,<7"
python scripts/build_windows.py --target both --mode onefile

# (레거시) 폴더 + zip 번들이 필요할 때만 onedir 모드 사용
python scripts/build_windows.py --target both --mode onedir
```

- `--target`: `cli`(`korscan2sheet`, 콘솔) / `gui`(`korscan2sheet-gui`, 윈도우드; PySide6 설치 필요) / `both`(기본값).
- `--mode`: `onefile`(기본값, 타깃별 단일 `.exe`) / `onedir`(레거시 폴더 + `.zip`).
- 산출물(`onefile`): `dist/korscan2sheet-<version>-windows-cli.exe`, `dist/korscan2sheet-<version>-windows-gui.exe`
  및 각 체크섬 `dist/korscan2sheet-<version>-windows-<target>.exe.sha256`(`<digest>  <filename>` 형식).
  압축 해제나 Python 설치 없이 GitHub Releases에서 `.exe`를 내려받아 바로 실행할 수 있습니다.
- 산출물(`onedir`, 레거시): `dist/korscan2sheet/`, `dist/korscan2sheet-gui/`, 아카이브
  `dist/korscan2sheet-<version>-windows-<target>.zip` 및 체크섬 `.zip.sha256`.
  `build/`는 PyInstaller 작업/스펙 디렉터리로 사용되며, `build/`·`dist/`·`*.spec`·`*.exe`·모델 가중치
  확장자(`*.pt`, `*.pth`, `*.onnx`, `*.bin`, `*.gguf` 등)는 `.gitignore`로 제외됩니다.
- 슬림 번들 원칙: `paddleocr`/`paddlepaddle`, `pytesseract`, `docling`, `torch`, `transformers`,
  `onnxruntime`, `tensorflow` 등 무거운 OCR SDK/ML 런타임은 `--exclude-module`로 제외하며 모델 가중치를
  포함하지 않습니다. CLI 타깃은 `PySide6`/`shiboken6`도 제외합니다.
- `--dry-run` 계획의 각 명령은 `[python, "-m", "PyInstaller", ...]` 리스트 인자이며 실제 실행은
  `subprocess.run(..., shell=False)`로만 수행합니다.
- **Release CI** (`.github/workflows/release.yml`): `v*` 태그 푸시 또는 `workflow_dispatch`로 트리거되며,
  `windows-latest`/Python 3.11에서 `ruff check`, `mypy src`, `pytest`, 오프라인 가드 통과 후
  `--target both --mode onefile` 빌드를 수행합니다. 빌드 직후 `dist/korscan2sheet-*-windows-cli.exe --version`과
  `doctor` 스모크 테스트로 실제 `.exe` 기동을 검증하고, `.exe`/`.exe.sha256`을 아티팩트와 GitHub Release
  (`contents: write`)에 첨부합니다. 수동 실행(`workflow_dispatch`)은 아티팩트 업로드까지만 수행하고
  GitHub Release 게시는 태그 푸시에서만 동작합니다.
- **라이선스 고지:** 필수/선택 의존성의 용도와 라이선스 요약 및 재배포 체크리스트는
  [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)를 참조하세요. 실제 번들링/외부 재배포 전에는
  포함된 정확한 버전의 공식 라이선스 전문을 재확인해 동봉해야 하며, `PySide6`(LGPL-3.0) 포함 GUI 번들은
  Qt 라이선스 의무를 별도로 검토해야 합니다.

## 지원 형식

| 구분 | 형식 |
| --- | --- |
| 입력 | PDF(디지털/스캔/혼합), PNG, JPG/JPEG, TIFF(멀티페이지 포함), BMP, WEBP |
| 변환 출력 | `.xlsx`, `.csv`(`utf-8-sig`), `.docx`, `.ir.json`, `manifest.json` |
| 배치 출력 | 파일별 출력 디렉터리 + `batch_report.json` |
| 벤치마크 출력 | `report.json`, `report.md` |

- `--format both`는 `.xlsx` + `.csv` + `.ir.json`을 함께 생성합니다.
- XLSX는 병합 셀 충돌 검증, 시트명 정리(금지문자 치환/31자 절삭/중복 접미사), 수식 인젝션 방어를 적용합니다.
  기본 `--sheet-mode per_page`는 같은 페이지의 여러 표와 텍스트를 위아래 시각 순서대로 단일 시트(`Page 1` 등)에
  1개 빈 행 간격으로 배치합니다. 표별 분리(`per_table`)와 전체 단일 시트(`single`)도 선택할 수 있습니다.
- 기본 `mock` 엔진은 하네스/테스트용 결정론적 고정 출력이며 실제 OCR 인식 품질을 제공하지 않습니다.
  실제 OCR은 `tesseract`/`paddle` 선택적 extra와 해당 SDK 설치가 필요합니다.

## 오프라인 가드

- `convert`, `batch`, `inspect`, `bench` 실행 경로와 기본 `pytest` 스위트에서는 아웃바운드 HTTP/소켓 요청이 발생하지 않습니다.
- `tests/conftest.py`가 기본 테스트에서 소켓 연결/DNS를 차단하고, `scripts/check_offline.py`로 가드 동작을 점검합니다.
- 네트워크 다운로드는 `models download` 명시 명령에서만 허용되며 SHA-256 검증을 통과해야 합니다.
- 저장소 기본 `benchmarks/baseline.json`은 `engine="mock"`인 하네스 회귀 기준선이며 OCR 품질 기준선이 아닙니다.
  실 OCR 기준선은 엔진별 파일로 분리합니다. 자세한 내용은 [`docs/benchmarks.md`](docs/benchmarks.md)를 참조하세요.

## 종료 코드

| 코드 | 의미 | 대표 에러 코드 |
| :---: | --- | --- |
| `0` | 정상 완료 (`--strict=False`일 때 경고 포함) | - |
| `2` | 입력/사용법 오류 | `E_INPUT_NOT_FOUND`, `E_UNSUPPORTED_FORMAT`, `E_PDF_ENCRYPTED`, `E_PDF_CORRUPT`, `E_INVALID_OPTION`, `E_PAGE_LIMIT_EXCEEDED` |
| `3` | 변환/품질/출력 실패 | `E_EMPTY_OUTPUT`, `E_ENGINE_RUNTIME`, `E_OUTPUT_LOCKED`, `E_QUALITY_GATE`, `E_SCHEMA_INVALID` |
| `4` | 환경/의존성/모델 오류 | `E_ENGINE_MISSING`, `E_MODEL_MISSING`, `E_MODEL_CHECKSUM`, `E_DISK_PERMISSION` |
| `130` | 사용자 취소 | `E_CANCELLED` |

## 테스트 및 검증 현황

저장소 루트에서 다음 명령으로 검증합니다.

```bash
python -m ruff check .
python -m ruff format --check .
python -m mypy src
python -m pytest -q
python scripts/check_offline.py
python scripts/build_windows.py --target both --mode onefile --dry-run
```

- 최종 확인 결과: `318 passed, 3 skipped` (skip 3건은 실제 `pytesseract`/`paddleocr` SDK 미설치 환경의 `@pytest.mark.ocr_engine` 스모크 테스트 2건과 `PySide6` 미설치 환경의 `@pytest.mark.gui` 위젯 스모크 테스트 1건)
- `ruff check`, `ruff format --check`, `mypy src`(46개 소스 파일) 통과
- 오프라인 가드 `scripts/check_offline.py` 통과
- `scripts/build_windows.py --target both --mode onefile --dry-run` JSON 계획 출력 및 exit 0 확인
- 실제 PyInstaller `.exe` 빌드와 CLI `.exe` 스모크(`--version`/`doctor`)는 `release.yml` CI에서 수행되며, 로컬 기본 검증에는 포함하지 않습니다.

## 라이선스

- 프로젝트 자체 코드와 문서는 [MIT License](LICENSE)로 배포됩니다 (Copyright (c) 2026 Jun-as2).
- 서드파티 의존성의 용도·라이선스 요약과 외부 재배포 체크리스트는 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)에
  분리되어 있으며, MIT 라이선스는 서드파티 구성요소에 적용되지 않습니다.
- `gui`/`both` Windows 번들에 포함되는 `PySide6`는 LGPL-3.0(또는 Qt 상용 라이선스)입니다. GUI 번들을 외부에 배포할 때는
  LGPL-3.0 전문 동봉, Qt 라이브러리 동적 링크/교체 가능성 보장 등 별도 고지 의무를 검토해야 합니다.
- 라이선스 선택 사유와 고지 분리 정책은 [`docs/adr/0005-project-license.md`](docs/adr/0005-project-license.md)를 참고하세요.

## 문서

- [`LICENSE`](LICENSE): MIT License 전문 (Copyright (c) 2026 Jun-as2)
- [`docs/PRD.md`](docs/PRD.md): 단일 기준 제품 요구사항, M0~M6 체크리스트/DoD, v0.1.0 검증 스냅샷
- [`docs/benchmarks.md`](docs/benchmarks.md): 합성 데이터셋, 지표, `report.json` 스키마, 회귀 기준, 기준선 정책
- [`docs/adr/`](docs/adr/): 아키텍처 결정 기록(ADR-0001~0005, Windows 슬림 패키징·프로젝트 라이선스 포함)
- [`agent.md`](agent.md): 기여/에이전트 작업 규칙, 레이어 경계, 테스트·보고 형식
- [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md): 서드파티 의존성 용도/라이선스 고지 템플릿 및 재배포 체크리스트
- [`CHANGELOG.md`](CHANGELOG.md): M0~M6 변경 사항 및 CLI/포맷/종료 코드/릴리스 준비 상태 요약
