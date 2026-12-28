# Changelog

KorScan2Sheet의 주요 변경 사항을 기록합니다. 형식은 [Keep a Changelog](https://keepachangelog.com/ko/1.1.0/)를 따르며,
버전은 `pyproject.toml`의 `0.1.0`을 기준으로 합니다.

## [0.1.1] - 2026-12-28

### Fixed
- 디지털 PDF(`native_pdf`)에 vector 선/테두리 기반 ruled-grid 표 추출을 추가해 한 페이지의 제목·거래 당사자·품목내역·합계 표를 누락 없이 추출하고, 병합 셀(`row_span`/`col_span`)을 IR까지 유지.
- PDFium 문자 박스 간격 기반 단어 공백 복원과 문자 높이 기준 컬럼 분리 임계값 적용으로 한글 띄어쓰기 소실 및 헤더 컬럼 융합 완화.
- `OccupancyGrid` 검증을 통과한 병합 셀이 XLSX 병합 셀까지 그대로 반영.
- 한 페이지의 여러 표와 텍스트를 시각 순서대로 단일 시트(`Page 1` 등)에 1개 빈 행 간격으로 배치하는 `sheet_mode="per_page"`를 기본값으로 변경. `batch`에도 `--sheet-mode` 옵션 추가(기존 `per_table`/`single` 호환 유지).
- 거래명세서 구조 회귀 테스트 추가(단일 시트, 품목 5행+소계+합계, 한글 띄어쓰기/병합 셀 유지). 전체 테스트 328 passed, 2 skipped.

### Changed
- XLSX 기본 `sheet_mode`를 `per_table`에서 `per_page`로 변경.
- `convert`/`batch` CLI에 `--sheet-mode per_page|per_table|single` 옵션 공통 적용.

## [Unreleased]

### Fixed
- 디지털 PDF(`native_pdf`)에 vector 선/테두리 기반 ruled-grid 표 추출을 추가해 한 페이지의 제목·거래 당사자·품목내역·합계 표를 누락 없이 추출하고, 병합 셀(`row_span`/`col_span`)을 IR까지 유지.
- PDFium 문자 박스 간격 기반 단어 공백 복원과 문자 높이 기준 컬럼 분리 임계값 적용으로 한글 띄어쓰기 소실 및 헤더 컬럼 융합 완화.
- `OccupancyGrid` 검증을 통과한 병합 셀이 XLSX 병합 셀까지 그대로 반영.

### Changed
- XLSX 기본 `sheet_mode`를 `per_page`로 변경하고 `batch`에도 `--sheet-mode` 옵션 추가. 같은 페이지의 표/텍스트를 시각 순서대로 단일 시트에 배치하며 `per_table`/`single`은 호환 유지.

## [0.1.0] - 2026-12-28 (M0~M6 완료, 릴리스 준비 상태)

### M0 — 스캐폴딩 및 기반 계약
- `pyproject.toml` 패키지 구성, `src/korscan2sheet` 레이어 트리, `python -m korscan2sheet` 진입점 추가.
- Pydantic v2 기반 IR 스키마(`DocumentIR`, `PageIR`, `TableIR`, `TableCell`, `RunManifest` 등) 정의.
- 구조화 에러(`AppError`, `ErrorCode`)와 종료 코드 매핑(`ExitCode`) 정의.
- `RunConfig`, `AppPaths`, 이벤트/취소 토큰, 구조화 로깅 유틸리티 추가.
- 오프라인 네트워크 차단 fixture(`tests/conftest.py`), `scripts/check_offline.py`, GitHub Actions CI 구성.

### M1 — 코어 파이프라인 및 렌더러
- `mock` OCR 어댑터와 `PipelineRunner` 페이지 처리 파이프라인 추가.
- 표 정규화 및 병합 충돌 방어(`OccupancyGrid`, `W_MERGE_CONFLICT`) 구현.
- 한국어 텍스트 줄바꿈/공백 정규화 및 원화·괄호 음수·퍼센트·날짜 안전 파싱 추가.
- XLSX/CSV/DOCX/IR/manifest 렌더러 추가.
  - XLSX: 병합 셀, 시트명 정리, 열 너비 자동 조정, 저신뢰 셀 강조, 수식 인젝션 방어(`--safe-formulas`, 기본 ON)
  - CSV: `utf-8-sig` 인코딩, 표별 분리, 수식 인젝션 방어
  - DOCX: 동아시아 폰트 바인딩, 병합 표, 저신뢰 셀 요약
- 잠긴 출력 파일/디렉터리 `PermissionError`를 `E_OUTPUT_LOCKED`로 변환.
- `convert`, `inspect` CLI 서브커맨드 추가.

### M2 — PDF/이미지 I/O 및 전처리
- PDF/이미지 로더(EXIF 회전 보정, 멀티페이지 TIFF 스트리밍)와 페이지 triage 추가.
- 디지털 PDF 네이티브 텍스트·표 추출 경로 추가.
- 전처리 프리셋(`none`, `fast`, `scan_clean`, `heavy_stamp`)과 기울기 보정, CLAHE, 이진화, 붉은 직인 HSV 억제 추가.
- OpenCV 윤곽/라인 기반 `fallback_grid` 폴백 어댑터 및 `--allow-fallback` 경로 추가.
- `batch` CLI(`--glob`, `--recursive`, `--resume`, `batch_report.json`)와 `doctor` CLI 추가.
- 파일 1건 실패 시 나머지 계속 처리 후 부분 실패 종료 코드 반환.

### M3 — 선택적 OCR 어댑터 및 모델 관리
- 지연 import 기반 어댑터 레지스트리(`mock`, `fallback_grid`, `tesseract`, `paddle`) 및 가용성 진단 추가.
- `ocr-tesseract`/`ocr-paddle` optional extra 정의, 미설치 환경에서 `E_ENGINE_MISSING`으로 명시 실패.
- 모델 관리 모듈(`io/models.py`) 추가: 레지스트리, 로컬 상태 점검, SHA-256 검증, 명시적 다운로드.
- `models list`, `models verify`, `models download` CLI 추가.
- 미확인 URL/SHA-256을 기본 레지스트리에 하드코딩하지 않고, 검증된 아티팩트만 등록하는 정책 적용.

### M4 — 합성 벤치마크 및 회귀 검증
- 합성 한국어 문서 생성기(`bench/generator.py`) 추가.
  - 템플릿 4종: `invoice_simple`, `merged_header`, `receipt_narrow`, `official_mixed`
  - 열화 프리셋 6종: `clean`, `rotate_3deg`, `noise_blur`, `jpeg_lowq`, `red_stamp`, `mixed_dpi`
  - 가상 데이터 원칙: 가상 사업자번호 `000-00-00000`, 허구 상호/품목/기관만 사용, 결정론적 시드 생성
- 평가 지표(`bench/metrics.py`) 추가: `CER`(공백 정규화/원본), `table_cell_f1`, `merge_accuracy`, 지연시간 `p50`/`p95`/`mean`.
- 벤치마크 러너(`bench/runner.py`) 추가: `report.json`/`report.md` 생성, 임시 작업공간 자동 정리, `--baseline` 회귀 비교.
- 프로세스 피크 RSS 계측(`peak_rss_mb`) 추가: Windows `ctypes`/`psapi`, POSIX `resource`, 미지원 시 `null`.
- `bench` CLI 서브커맨드 추가(`--out`, `--engine`, `--seed`, `--templates`, `--presets`, `--baseline`, `--fail-on-regression`).
- 회귀 게이트: 기준선 대비 `table_cell_f1` 하락 `> 0.02` 또는 `CER` 악화 `> 0.02` 시 `E_QUALITY_GATE`, 종료 코드 `3`.
- 실측 `mock` 하네스 기준선 `benchmarks/baseline.json` 추가
  (`engine="mock"`, `note="harness regression baseline, not OCR quality"`).
- 벤치마크 문서 `docs/benchmarks.md` 추가 및 `README.md`를 M0~M4 완료 상태로 갱신.
- 통합 테스트에 `peak_rss_mb` 검증 및 저장소 mock 기준선 무회귀 검증 추가.

### M5 — PySide6 얇은 데스크톱 GUI
- 순수 Python 워커 컨트롤러(`gui/worker.py`) 추가: `PipelineRunner`/`run_batch` 실행, `CancelToken` 취소 전달,
  `ProgressEvent` 콜백 브리지, 완료/취소/예외(`AppError`) 구조화 결과(`ConversionOutcome`) 반환.
- PySide6 지연 import QThread 래퍼 팩토리(`create_qt_worker`) 추가. PySide6 미설치 시 `E_ENGINE_MISSING`(exit `4`) 안내.
- `gui/app.py` 추가: 파일/폴더 드래그&드롭 대기열, 출력 폴더·포맷·엔진·전처리·옵션 토글, 시작/취소,
  진행률 바·실시간 로그, 출력 폴더 열기, `doctor` 탭을 갖춘 `create_main_window()`/`main()` 구현.
- `pyproject.toml`에 `korscan2sheet-gui` 스크립트 엔트리포인트 추가(`gui` extra의 `PySide6`는 선택 의존성 유지).
- PySide6 없이 실행 가능한 워커/진단 단위 테스트(`tests/unit/test_gui_worker.py`) 및 `@pytest.mark.gui` 위젯 스모크 테스트 추가.

### M6 — Windows 슬림 패키징, Release CI, 라이선스 고지 및 문서 최종화
- `scripts/build_windows.py` 추가: PyInstaller one-dir 슬림 빌드(`--target cli|gui|both`),
  `--dry-run` JSON 계획 출력(리스트 인자·`shell=False`·출력 경로·제외 모듈, PyInstaller 미설치에서도 exit 0),
  `.zip` 아카이브 및 `<digest>  <filename>` 형식 `.sha256` 체크섬 생성 헬퍼.
- 슬림 번들 정책: `paddleocr`/`paddlepaddle`, `pytesseract`, `docling`, `torch`, `transformers`,
  `onnxruntime` 등 무거운 OCR SDK/ML 런타임을 `--exclude-module`로 제외하고 모델 가중치는 번들하지 않음.
  `cli` 타깃은 `PySide6`/`shiboken6`도 제외하며, `gui` 타깃은 `--windowed`로 빌드.
- `.github/workflows/release.yml` 추가: `v*` 태그 푸시/`workflow_dispatch` 트리거, `windows-latest`·Python 3.11에서
  `ruff check`/`mypy src`/`pytest`/오프라인 가드 후 슬림 빌드 수행, `.zip`·`.sha256`을 아티팩트 및
  GitHub Release(`contents: write`)에 첨부.
- `THIRD_PARTY_NOTICES.md` 추가: 필수 의존성 9종 및 선택적 의존성(`PySide6`, `pytesseract`, `paddleocr`/
  `paddlepaddle`)의 용도·라이선스 요약, 번들 제외 항목, 외부 재배포 전 공식 라이선스 전문 재확인 체크리스트.
- `.gitignore` 신규 보강: `build/`, `dist/`, `*.spec`, `*.exe`, `*.msi`, `*.part`, 모델 가중치 확장자
  (`*.pt`, `*.pth`, `*.onnx`, `*.bin`, `*.gguf`, `*.safetensors`, `*.ckpt`, `*.traineddata`), 캐시/가상환경 제외.
- `tests/unit/test_build_windows.py` 추가: `--dry-run`(cli/gui/both) JSON·명령 인자·제외 플래그 검증,
  PyInstaller 미설치 dry-run/실빌드 거부, 체크섬/아카이브 헬퍼, `shell=False` 실행 흐름 단위 테스트.
- `docs/adr/0004-windows-slim-packaging.md` 추가: one-dir 슬림 패키징 정책(제외 모듈, `gui` extra 범위, CI 전용
  PyInstaller, `.zip`/`.sha256` 명명 규칙)과 `THIRD_PARTY_NOTICES.md` 라이선스 고지 절차 기록.
- `README.md` 최종 갱신: M0~M6 아키텍처 요약(Mermaid 3계층 단방향 다이어그램), 설계 의도(Engineering Highlights),
  Windows 슬림 빌드(`--dry-run`/실빌드), 릴리즈/라이선스 안내, mock 기준선 주의 문구.
- 문서 정리: 루트 중복 `PRD.md` 제거(내용 동일 확인 후 `docs/PRD.md`로 단일화), `docs/PRD.md` M0~M6 체크리스트/DoD 및
  v0.1.0 검증 스냅샷 동기화, `agent.md` 파일명 표기 통일, CI에 `scripts/check_offline.py` 단계 추가,
  `.gitattributes`로 텍스트 LF/바이너리 규칙 고정.

### 라이선스 확정 및 공개 준비
- 프로젝트 라이선스를 **MIT**로 확정하고 루트 `LICENSE` 파일 추가(연도 2026, 저작권자 `git config user.name` 기준 `Jun-as2`).
- `pyproject.toml` 라이선스 표기 `Proprietary` → `MIT`, `classifiers`에 `License :: OSI Approved :: MIT License` 추가.
- `docs/adr/0005-project-license.md` 추가: MIT 선택 사유, 저작권자 표기 규칙, 서드파티 의존성/PySide6 LGPL 분리 고지 정책 기록.
- `README.md`에 MIT License 배지·라이선스 섹션 추가, `THIRD_PARTY_NOTICES.md` 상단에 프로젝트 자체 라이선스(MIT) 명시,
  `docs/PRD.md` 저장소 트리/ADR 현황/남은 제약을 라이선스 확정 상태로 동기화.

### v0.1.0 릴리스 준비 상태
- M0~M6 구현 및 오프라인 기본 검증 완료(`ruff check`, `ruff format --check`, `mypy src`, `pytest -q`,
  `scripts/check_offline.py`, `scripts/build_windows.py --target cli --dry-run`).
- 실제 PyInstaller `.exe` 번들 빌드와 GitHub Release 게시는 로컬에서 수행하지 않았으며, PyInstaller 설치 환경
  또는 `v*` 태그 푸시 시 Release CI에서 검증/게시됩니다.
- 실 OCR 기준선(`benchmarks/`), 서명된 인증서, 자동 업데이트는 v0.1.0 범위에 포함하지 않습니다.
- 외부 재배포 전 `THIRD_PARTY_NOTICES.md` 체크리스트에 따라 공식 라이선스 전문 확인 및 동봉이 필요합니다.

## CLI 요약

| 명령 | 주요 옵션 |
| --- | --- |
| `convert <input> --out <dir>` | `--format xlsx\|csv\|docx\|ir\|both`, `--engine`, `--sheet-mode`, `--pages`, `--force-ocr`, `--preprocess`, `--suppress-stamp`, `--allow-fallback`, `--strict`, `--safe-formulas/--no-safe-formulas` |
| `batch <input_dir> --out <dir>` | `--glob`, `--recursive`, `--resume`, `--format`, `--engine`, `--pages`, `--preprocess`, `--suppress-stamp`, `--allow-fallback`, `--strict`, `--safe-formulas/--no-safe-formulas` |
| `inspect <input>` | `--pages`, `--force-ocr` |
| `doctor` | 없음 (Python/OS/핵심 패키지/등록 엔진 JSON 출력) |
| `models list` | 없음 |
| `models verify [model_id]` | 생략 시 전체 레지스트리 검증 |
| `models download <model_id>` | 명시적 다운로드 + SHA-256 검증 |
| `bench --out <dir>` | `--engine`, `--seed`, `--templates`, `--presets`, `--baseline`, `--fail-on-regression` |
| `korscan2sheet-gui` / `python -m korscan2sheet.gui.app` | PySide6 선택 extra `gui` 필요 (미설치 시 `E_ENGINE_MISSING`, exit `4`) |

## 빌드/릴리즈 명령 요약

| 명령 | 설명 |
| --- | --- |
| `python scripts/build_windows.py --target cli\|gui\|both --dry-run` | PyInstaller 없이 빌드 명령/경로/제외 모듈 JSON 계획 출력, exit `0` |
| `python scripts/build_windows.py --target both` | PyInstaller 필요(빌드 전용 `>=6.0,<7`), `dist/` one-dir 산출물 + `.zip` + `.zip.sha256` 생성 |
| `v*` 태그 푸시 / `workflow_dispatch` | `.github/workflows/release.yml`에서 검증→슬림 빌드→아티팩트/Release 첨부 |

## 포맷 요약

- 입력: PDF(디지털/스캔/혼합), PNG, JPG/JPEG, TIFF(멀티페이지 포함), BMP, WEBP
- 출력: `.xlsx`, `.csv`(`utf-8-sig`), `.docx`, `.ir.json`, `manifest.json`, `batch_report.json`
- 벤치마크: `report.json`(schema `1.0`, `metrics`/`peak_rss_mb`/`samples`/`baseline`/`regressed`/`regressions`), `report.md`

## 종료 코드 요약

| 코드 | 의미 | 대표 에러 코드 |
| :---: | --- | --- |
| `0` | 정상 완료 | - |
| `2` | 입력/사용법 오류 | `E_INPUT_NOT_FOUND`, `E_UNSUPPORTED_FORMAT`, `E_PDF_ENCRYPTED`, `E_PDF_CORRUPT`, `E_INVALID_OPTION`, `E_PAGE_LIMIT_EXCEEDED` |
| `3` | 변환/품질/출력 실패 | `E_EMPTY_OUTPUT`, `E_ENGINE_RUNTIME`, `E_OUTPUT_LOCKED`, `E_QUALITY_GATE`, `E_SCHEMA_INVALID` |
| `4` | 환경/의존성/모델 오류 | `E_ENGINE_MISSING`, `E_MODEL_MISSING`, `E_MODEL_CHECKSUM`, `E_DISK_PERMISSION` |
| `130` | 사용자 취소 | `E_CANCELLED` |
