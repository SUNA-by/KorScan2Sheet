# PRD: KorScan2Sheet (v1.0)
오프라인 한국어 PDF·스캔 문서 → 엑셀(.xlsx/.csv)·문서(.docx) 변환기

> **현재 상태 (2026-12-28): v0.1.0 릴리스 준비 완료.** M0~M6 구현이 완료되었으며, 상세 체크리스트/DoD는 §10, 검증 스냅샷과 남은 제약은 §12를 참고한다.

## 1. 문서 목적 및 제품 비전
- **목적:** 코딩 에이전트와 기여자가 외부 추측 없이 코어 엔진, CLI, 데스크톱 GUI, 벤치마크, Windows 패키징까지 일관된 계약 아래 구현할 수 있는 단일 기준 문서(Single Source of Truth).
- **비전:** 외부 서버 업로드 없이 Windows 10/11(및 POSIX 개발 환경)에서 한국어 PDF·스캔 문서(거래명세서, 영수증, 견적서, 공문서)의 표·본문 구조를 복원해 `.xlsx`, `.csv`, `.docx`로 변환하는 완전 오프라인 오픈소스 도구.
- **커리어 포트폴리오 차별화 포인트:**
  1. 디지털/스캔 하이브리드 페이지 라우팅 + 플러그인형 OCR 어댑터 격리.
  2. 한국어 문서 특화 전처리(기울기 보정, 붉은 직인/도장 억제 옵션, 저신뢰 셀 하이라이트).
  3. 점유 매트릭스(occupancy grid) 기반 병합 셀 충돌 방지 및 엑셀 수식 인젝션 방어.
  4. 합성 한국어 데이터 기반 정량 평가 하네스(CER, 표 셀 F1, p50/p95 지연, 피크 메모리).
  5. 슬림 Windows 실행 파일(`.exe`) + 체크섬 검증 기반 모델 지연 다운로드 구조.

---

## 2. 범위 및 Non-Goals
### In-Scope (v1.0)
- **입력:** 디지털 PDF, 스캔 PDF, 혼합 PDF(디지털+스캔 공존), 이미지(`PNG`, `JPG`, `JPEG`, `TIFF`, `BMP`, `WEBP`), 멀티페이지 TIFF, 폴더 단위 배치.
- **출력:** `.xlsx`, `.docx`, `.csv`(`utf-8-sig`), `.ir.json`(중간 표현 덤프), `manifest.json`(실행 감사/통계 리포트).
- **인터페이스:** Python 라이브러리 API, CLI(`korscan2sheet`), 얇은 Windows 데스크톱 GUI(선택 설치 extra).
- **품질/배포:** 합성 한국어 벤치마크, 오프라인 네트워크 차단 검증, GitHub Actions CI 및 릴리즈 빌드.

### Non-Goals (v1.0 제외)
- 외부 클라우드 LLM/OCR API 호출(오프라인 기본 계약 위반 금지).
- 웹 SaaS 호스팅, 로그인, 결제, 라이선스 서버.
- OCR 모델 밑바닥 사전학습(Pretraining) 및 대규모 GPU 클러스터 학습.
- 필기체 난독 문서·CAD 도면의 완전 복원 보장.
- 상용 HWP/HWPX 직접 편집·변환(v2 검토 후보).

---

## 3. 저장소 구조 및 모듈 책임 (고정 트리, v0.1.0 동기화)
```text
korscan2sheet/
├── agent.md                       # 코딩 에이전트 작업 규칙/아키텍처 경계/보고 형식
├── README.md
├── CHANGELOG.md
├── LICENSE                        # MIT License (Copyright (c) 2026 Jun-as2)
├── THIRD_PARTY_NOTICES.md         # 서드파티 의존성 라이선스 고지 템플릿 (자체 라이선스 MIT와 분리)
├── .gitignore                     # 빌드 산출물/모델 가중치/캐시 제외
├── pyproject.toml                 # license: MIT / extras: ocr-paddle, ocr-docling, ocr-tesseract, gui, dev
├── docs/
│   ├── PRD.md                     # 단일 기준 명세 (루트 중복본 제거)
│   ├── benchmarks.md
│   └── adr/                       # 0001-primary-ocr-engine, 0002-gui-framework,
│                                  # 0003-numeric-parsing-strictness, 0004-windows-slim-packaging,
│                                  # 0005-project-license
├── benchmarks/
│   └── baseline.json              # mock 하네스 회귀 전용 실측 기준선 (OCR 품질 기준선 아님)
├── src/
│   └── korscan2sheet/
│       ├── __init__.py
│       ├── __main__.py            # python -m korscan2sheet
│       ├── errors.py              # 구조화된 ErrorCode, AppError, ExitCode 매핑
│       ├── logging_setup.py       # 표준/JSON 구조화 로깅 + run_id 바인딩
│       ├── config.py              # RunConfig, AppPaths(모델 캐시/설정), YAML/TOML 로드
│       ├── ir.py                  # Pydantic v2 IR 모델 및 스키마 검증
│       ├── events.py              # ProgressEvent, CancelToken 계약
│       ├── core/
│       │   ├── pipeline.py        # PipelineRunner (스트리밍 페이지 루프, 폴백 오케스트레이션)
│       │   ├── batch.py           # run_batch (재개/부분 실패 리포트, batch_report.json)
│       │   ├── triage.py          # 페이지 단위 digital / ocr / hybrid 판별기
│       │   └── security.py        # 압축폭탄/픽셀 상한, 수식 인젝션 이스케이프, 경로 검증
│       ├── io/
│       │   ├── loader.py          # PDF/이미지 디코딩, EXIF 회전 보정, 페이지 제너레이터
│       │   ├── native_pdf.py      # 디지털 PDF 텍스트·선 기반 표 직접 추출
│       │   └── models.py          # 모델 레지스트리, 명시적 다운로드, SHA-256 검증
│       ├── preprocess/
│       │   ├── ops.py             # 그레이스케일, Coarse 90도 회전, Fine Deskew, CLAHE, 이진화
│       │   ├── stamp.py           # 붉은 직인/도장 억제(HSV 마스킹, 선택적 토글)
│       │   └── pipeline.py        # 전처리 프리셋(none | fast | scan_clean | heavy_stamp)
│       ├── adapters/
│       │   ├── base.py            # BaseOCREngine, EngineCapabilities, EngineResult
│       │   ├── registry.py        # 지연 import 기반 어댑터 조회 및 가용성 진단
│       │   ├── mock.py            # 결정론적 테스트용 Mock 어댑터
│       │   ├── fallback_grid.py   # OpenCV 윤곽/라인 기반 표 그리드 휴리스틱 폴백
│       │   ├── tesseract.py       # 선택적 extra 어댑터 (kor+eng)
│       │   └── paddle.py          # 선택적 extra 어댑터 (PP-Structure 계열)
│       ├── postprocess/
│       │   ├── tables.py          # 좌표→그리드 정규화, 병합 충돌 해결(OccupancyGrid)
│       │   ├── text_ko.py         # 한글 줄바꿈 복원, 공백/특수문자 정규화
│       │   └── numeric.py         # 원화/콤마/음수괄호/퍼센트/날짜 안전 파싱(원본 보존)
│       ├── renderers/
│       │   ├── xlsx.py            # openpyxl 렌더러 (병합, 폰트, 열너비, 저신뢰 표시)
│       │   ├── csv_writer.py      # utf-8-sig CSV 내보내기
│       │   ├── docx.py            # python-docx 렌더러 (동아시아 폰트 바인딩, 병합 표)
│       │   ├── manifest.py        # manifest.json / .ir.json 직렬화
│       │   └── _common.py         # 렌더러 공통 셀 값/원본 보존/수식 방어 헬퍼
│       ├── cli/
│       │   └── main.py            # argparse CLI (convert, batch, inspect, doctor, models, bench)
│       ├── gui/
│       │   ├── app.py             # PySide6 얇은 데스크톱 UI (드래그&드롭, 배치 큐)
│       │   └── worker.py          # 순수 Python 컨트롤러 + 지연 import QThread 래퍼
│       └── bench/
│           ├── generator.py       # 개인정보 없는 합성 한국어 문서·열화 증강 생성기
│           ├── metrics.py         # CER, table_cell_f1, merge_accuracy 계산기
│           └── runner.py          # JSON/Markdown 벤치마크 리포트 + peak_rss_mb 계측
├── tests/
│   ├── conftest.py                # 오프라인 네트워크 차단 fixture, temp path helpers
│   ├── pdf_factory.py             # 통합 테스트용 합성 PDF 생성 헬퍼
│   ├── unit/                      # 모듈별 순수 단위 테스트 (build_windows/gui_worker 포함)
│   └── integration/               # PDF->IR->XLSX/DOCX/CSV 왕복 통합 테스트
├── scripts/
│   ├── build_windows.py           # PyInstaller one-dir 슬림 빌드 + .zip/.sha256
│   └── check_offline.py           # 핵심 경로 소켓 호출 0건 점검
└── .github/workflows/
    ├── ci.yml                     # ruff, format, mypy, pytest (ubuntu + windows)
    └── release.yml                # v* 태그/수동 트리거 Windows 아티팩트 빌드·해시 첨부
```

- 프로젝트 라이선스는 MIT로 확정되었다(`LICENSE`, `pyproject.toml`의 `license = { text = "MIT" }` 및 MIT classifier, ADR-0005).
  서드파티 고지는 `THIRD_PARTY_NOTICES.md`에 분리해 관리한다.
- `postprocess/stitch.py`, `adapters/docling.py`, `tests/golden/`은 v0.1.0 저장소에 포함되어 있지 않다.
- `ocr-docling` extra는 예약만 되어 있고 의존성/어댑터가 비어 있다.

---

## 4. 엔드투엔드 파이프라인 흐름
1. **입력 검증 & 보안 가드:** 경로 존재, 확장자, PDF 암호화 여부, 최대 파일 크기/페이지당 최대 픽셀 수 확인.
2. **임시 작업공간 생성:** `tempfile.TemporaryDirectory()` 기반 격리 디렉터리 확보(종료/취소/예외 시 항상 삭제).
3. **페이지 스트리밍 루프 (`for page_idx in page_range`):**
   - `CancelToken` 확인 → 취소 시 정리 후 `E_CANCELLED` 종료.
   - **Triage:** 텍스트 문자 밀도, 이미지 면적 비율, 임베딩 폰트 정상성(깨진 ToUnicode/PUA 비율)으로 `native_pdf` / `ocr` / `hybrid` 결정. `--force-ocr` 지정 시 `ocr` 강제.
   - **디지털 경로:** `native_pdf` 추출 수행. 표 미검출이거나 품질 임계값 미달이면 `ocr` 폴백.
   - **스캔 경로:** 지정 DPI(기본 `300`) 렌더링 → 전처리 프리셋 적용 → 선택된 `BaseOCREngine` 호출 → 실패 및 `--allow-fallback` 시 폴백 체인(`configured_engine` → `fallback_grid`)으로 강등하고 경고 기록.
   - **메모리 해제:** 해당 페이지 이미지 버퍼 참조를 즉시 해제해 대용량 PDF에서 OOM 방지.
4. **후처리(결정론적):** 한글 줄바꿈 보정 → 셀 좌표/병합 정규화 → `OccupancyGrid` 충돌 검사 → 선택적 다중 페이지 표 연결 → 숫자/통화 파싱(원본 문자열 보존 옵션) → 수식 인젝션 방어.
5. **렌더링:** 요청 포맷(`.xlsx`, `.docx`, `.csv`, `.ir.json`) 생성. 출력 파일이 Excel 등에서 잠겨 있을 경우(`PermissionError`) `E_OUTPUT_LOCKED`로 명시적 실패.
6. **매니페스트 & 종료 코드 판정:** `manifest.json` 기록 후 `ExitCode` 결정(`strict` 모드에서 품질 경고 존재 시 실패 코드 반환).

---

## 5. 핵심 데이터 계약 (`src/korscan2sheet/ir.py`)
모든 모델은 `Pydantic v2` 기반 `extra="forbid"`로 정의한다.

- **좌표·인덱스 규약:**
  - `schema_version`: `"1.0"` 고정
  - `page_index`: 0-based 정수
  - `bbox`: `(x0, y0, x1, y1)` float 튜플, `x0 <= x1`, `y0 <= y1`, `bbox_unit`: `"px" | "pt" | "norm_1000"`
  - `TableCell`: `row >= 0`, `col >= 0`, `row_span >= 1`, `col_span >= 1` (0-based 통일)
  - `confidence`: `0.0 ~ 1.0` float 또는 `None`(디지털 텍스트 등 엔진 미제공 시)
- **필수 모델 구성:**
  - `WarningItem`: `code`, `message`, `page_index`, `severity("info"|"warn"|"error")`, `context(dict)`
  - `TextBlock`: `block_id`, `role("heading"|"paragraph"|"list_item"|"header"|"footer"|"caption")`, `text`, `bbox`, `confidence`, `reading_order`
  - `TableCell`: `row`, `col`, `row_span`, `col_span`, `raw_text`, `normalized_text`, `value_type("text"|"int"|"float"|"currency"|"date"|"percent")`, `parsed_value(str|int|float|None)`, `confidence`, `bbox`, `source_flags(list[str])`
  - `TableIR`: `table_id`, `n_rows`, `n_cols`, `cells`, `bbox`, `header_rows`, `continued_from_table_id(str|None)`, `confidence`
  - `PageIR`: `page_index`, `width`, `height`, `bbox_unit`, `route("native_pdf"|"ocr"|"hybrid")`, `engine_used`, `deskew_angle_deg`, `elapsed_ms`, `blocks`, `tables`, `warnings`
  - `DocumentIR`: `schema_version`, `run_id`, `source_path_name`(절대경로 대신 파일명만 기본 저장), `source_sha256`, `page_count`, `pages`, `warnings`, `created_at_utc`
  - `RunManifest`: `run_id`, `app_version`, `ir_schema_version`, `input_name`, `input_sha256`, `engine_requested`, `engine_actual_per_page`, `outputs`, `page_count`, `processed_pages`, `table_count`, `low_confidence_cell_count`, `warnings_count`, `elapsed_ms_total`, `elapsed_ms_per_page`, `exit_code`
  - `ProgressEvent`: `stage`, `page_index`, `page_count`, `percent`, `message`, `elapsed_ms`

---

## 6. 상세 기능 요구사항 (FR)

| ID | 영역 | 상세 사양 및 수락 기준 (AC) | 우선순위 | v0.1.0 상태 |
| :--- | :--- | :--- | :--- | :--- |
| FR-01 | CLI | `convert`, `batch`, `inspect`, `doctor`, `models list\|download\|verify`, `bench` 서브커맨드 제공. `--format xlsx,docx,csv,ir`, `--engine`, `--dpi`, `--pages`, `--preprocess`, `--suppress-stamp`, `--sheet-mode`, `--preserve-raw`, `--safe-formulas`, `--conf-threshold`, `--stitch-tables`, `--strict`, `--json-logs`, `--overwrite`, `--allow-fallback` 지원 | P0 | 부분 충족 — 서브커맨드와 핵심 옵션 구현. `--dpi`, CLI `--preserve-raw`, `--conf-threshold`, `--stitch-tables`, `--json-logs`, `--overwrite`는 v0.1.0 CLI 미노출 |
| FR-02 | 페이지 Triage | 디지털/스캔/혼합 PDF를 페이지 단위로 분리 판정. 깨진 한글 인코딩(PUA/대체문자 `` 다수) 검출 시 `ocr`로 전환. `inspect` 명령은 변환 없이 판정 결과만 출력 | P0 | 구현 — `core/triage.py`, `inspect` 명령, `--force-ocr` |
| FR-03 | 전처리 | EXIF 회전 보정, 90/180/270 coarse 회전, 미세 기울기(`-15 ~ +15도` deskew), CLAHE 대비 보정, 적응형 이진화, `heavy_stamp` 프리셋의 붉은 직인 HSV 억제 제공 | P0 | 구현 — `preprocess/ops.py`, `stamp.py`, `pipeline.py` 4종 프리셋 |
| FR-04 | 어댑터 레지스트리 | `BaseOCREngine` 추상 클래스 + `EngineCapabilities(supports_tables, supports_merge, supports_confidence, requires_models, supported_langs)`. 미설치 SDK는 import 시점이 아닌 선택 시점에만 검사해 명확한 `E_ENGINE_MISSING` 반환 | P0 | 구현 — `mock`, `fallback_grid`, 지연 import `tesseract`/`paddle` + `registry.py` 진단 |
| FR-05 | 병합 충돌 해결 | `OccupancyGrid`로 모든 `TableCell`의 점유 영역 검사. 겹침/범위 초과 시 덮어쓰기 금지, 안전 분할 또는 span 축소 후 `WarningItem(code="W_MERGE_CONFLICT")` 기록 | P0 | 구현 — `postprocess/tables.py`, 렌더러 공통 검증 |
| FR-06 | 한국어 숫자/텍스트 | 한글 줄바꿈 연결 휴리스틱, `1,234,000원` / `₩50,000` / `(12,000)` / `-3.5%` / `2026.05.01` 안전 파싱. `--preserve-raw` 켜면 원본 문자열 유지 및 보조 값 컬럼 분리 옵션 제공 | P0 | 구현 — 파서/렌더러/GUI 옵션 지원(`RunConfig.preserve_raw`), CLI `--preserve-raw` 플래그는 미노출 |
| FR-07 | XLSX 렌더러 | `sheet-mode`: `per_page`(기본) \| `per_table` \| `single`. `per_page`는 같은 페이지의 여러 표와 텍스트를 시각 순서대로 단일 시트(`Page 1` 등)에 1개 빈 행 간격으로 배치하고, `per_table`은 표별 시트, `single`은 전체 단일 시트(`All`)로 출력. 시트명 금지 문자 치환, 31자 절삭, 중복 시 접미사(`_2`) 부여. 한국어 기본 폰트(`Malgun Gothic` 및 폴백), 열 너비 자동 조정(상한 60, 하한 8), 저신뢰 셀(`confidence` 미만) 연한 노란 배경 + 셀 메모 표시. Excel 수식 인젝션 방어(`=`, `+`, `-`, `@`, `\t`, `\r` 선두 문자열에 `'` 접두사 옵션 기본 ON, 단 정상 음수 숫자 타입 셀은 예외) | P0 | 구현 — `renderers/xlsx.py`, `core/security.py` |
| FR-08 | CSV 렌더러 | 기본 `utf-8-sig` 인코딩, 표별 파일 분리, 수식 인젝션 방어 동일 적용 | P0 | 구현 — `renderers/csv_writer.py` |
| FR-09 | DOCX 렌더러 | `reading_order`/y좌표 순서대로 제목/단락/표 배치, `w:eastAsia` 폰트 XML 바인딩, `row_span`/`col_span` 병합 적용, 저신뢰 요약 부록/푸터 출처 기록 | P1 | 구현 — `renderers/docx.py` |
| FR-10 | 다중 페이지 표 연결 | `--stitch-tables` 활성화 시 직전 페이지 하단 표와 다음 페이지 상단 표의 열 수·헤더 유사도 검사로 연속 표 결합 후보 표시 또는 단일 시트 연결 | P2 | 미구현 — `RunConfig.stitch_tables` 필드만 존재, v0.1.0 범위 제외 |
| FR-11 | 배치 처리 | `batch <dir> --out <dir> --glob ... --resume`: `manifest.json`의 해시·버전 기준 이미 성공한 파일 스킵, 파일 1건 실패해도 나머지 계속 처리 후 종합 리포트 + 부분 실패 종료 코드 반환 | P1 | 구현 — `core/batch.py`, `--glob`/`--recursive`/`--resume`, `batch_report.json` |
| FR-12 | 모델 관리 | 자동 백그라운드 다운로드 금지. `models list/download/verify` 명시적 명령으로만 내려받고 SHA-256 검증 실패 시 즉시 파일 삭제 및 오류 반환. 캐시 경로는 OS 표준 사용자 데이터 경로(`platformdirs`) 또는 `KORSCAN2SHEET_HOME` 환경변수 | P1 | 구현 — `io/models.py`, 기본 레지스트리는 미확인 URL/해시를 넣지 않아 실 모델 항목 없음 |
| FR-13 | 데스크톱 GUI | `gui` extra(PySide6). 파일/폴더 드래그&드롭, 옵션 토글, 실시간 진행률/로그, 취소 버튼, 완료 후 폴더 열기, `doctor` 환경 점검 탭. **UI 스레드에서 파이프라인 직접 실행 금지** | P1 | 구현 — `gui/worker.py`(순수 Python) + `gui/app.py`(지연 PySide6); 실제 PySide6 위젯 스모크는 미설치 환경이라 skip |
| FR-14 | Windows 패키징 | 모델 가중치를 제외하고 슬림 one-dir `.exe` 빌드(`scripts/build_windows.py`). 장경로/한글 파일명/공백 경로 실행 확인. 실행 시 콘솔 숨김(GUI) 및 CLI 별도 엔트리포인트 제공 | P2 | 부분 검증 — 스크립트/Release CI/단위 테스트/`--dry-run` 완료. 실제 `.exe` 빌드·장경로/한글/공백 경로·`doctor` 스모크는 빌드 환경 미검증 |

---

## 7. 에러 코드 및 종료 코드 계약 (`errors.py`)
| ExitCode | 의미 | 대표 ErrorCode |
| :---: | :--- | :--- |
| `0` | 정상 완료 (`--strict=False`일 때 경고 포함 허용) | - |
| `2` | 입력/사용법 오류 | `E_INPUT_NOT_FOUND`, `E_UNSUPPORTED_FORMAT`, `E_PDF_ENCRYPTED`, `E_PDF_CORRUPT`, `E_INVALID_OPTION`, `E_PAGE_LIMIT_EXCEEDED` |
| `3` | 변환/품질/출력 실패 | `E_EMPTY_OUTPUT`, `E_ENGINE_RUNTIME`, `E_OUTPUT_LOCKED`, `E_QUALITY_GATE`, `E_SCHEMA_INVALID` |
| `4` | 환경/의존성/모델 오류 | `E_ENGINE_MISSING`, `E_MODEL_MISSING`, `E_MODEL_CHECKSUM`, `E_DISK_PERMISSION` |
| `130` | 사용자 취소 | `E_CANCELLED` |

---

## 8. 비기능 요구사항 (NFR) 및 보안
- **엄격한 오프라인:** `convert`, `batch`, `inspect`, `bench`, `pytest` 기본 경로에서 아웃바운드 네트워크 호출 0건(소켓 차단 테스트 통과 필수).
- **프라이버시/저장소 위생:** 실제 개인정보·사업자번호·영수증·계약서 커밋 금지. `manifest.json` 및 로그에 사용자 절대경로·환경변수 시크릿 노출 최소화.
- **리소스 안전성:** 페이지 단위 스트리밍 처리. 기본 이미지 디코딩 픽셀 상한(예: 4,000만 px 초과 시 경고/거부)으로 메모리 고갈 및 압축 폭탄 방어.
- **Windows 호환성:** 모든 파일 조작은 `pathlib.Path`, 모든 외부 프로세스 호출은 `shell=False` 리스트 인자, 모든 텍스트 파일 I/O는 `encoding="utf-8"`(Excel용 CSV는 `utf-8-sig`) 명시.

---

## 9. 벤치마크 및 품질 게이트 (`bench/`)
- **합성 데이터셋 생성기 (`generator.py`):** 가상 회사명·가상 품목·가상 사업자번호(`000-00-00000`)로 생성한 4종 템플릿(단순 거래명세서, 다단 병합 헤더 표, 영수증형 좁은 표, 공문형 본문+표 혼합).
- **열화 프리셋:** `clean`, `rotate_3deg`, `noise_blur`, `jpeg_lowq`, `red_stamp`, `mixed_dpi`.
- **측정 지표 (`metrics.py`):**
  - `CER`: 공백 정규화 전/후 레벤슈타인 기반 문자 오류율
  - `table_cell_f1`: `(row, col, row_span, col_span, normalized_text)` 정확 일치 기준 F1
  - `merge_accuracy`: 병합 셀 영역 일치율
  - `latency_ms_p50`, `latency_ms_p95`, `peak_rss_mb`
- **회귀 기준(구현됨):** `benchmarks/baseline.json` 대비 `table_cell_f1` 하락 `0.02` 초과 또는 `CER` 악화 `0.02` 초과 시 `E_QUALITY_GATE`(exit `3`)로 실패(`bench --baseline ... --fail-on-regression`).
- **기준선 주의:** 저장소의 `benchmarks/baseline.json`은 `--engine mock --seed 42` 실측값으로 생성한 **mock 하네스 회귀 검증용 기준선**이며 실제 OCR 품질 지표가 아니다(`note="harness regression baseline, not OCR quality"`). 실 OCR 기준선은 엔진별 파일로 분리한다.

---

## 10. 단계별 구현 마일스톤 (M0 → M6) 및 체크리스트 (v0.1.0 동기화)
각 마일스톤은 단독 실행·테스트 가능한 수직 슬라이스로 완료한다. 아래 체크 상태는 2026-12-28 v0.1.0 저장소와 검증 결과를 기준으로 한다.

### M0 — 스캐폴딩 & 기반 계약
- [x] `pyproject.toml`, `src/korscan2sheet` 레이어 트리, `errors.py`/`ir.py`/`config.py`/`events.py`/`logging_setup.py`
- [x] `tests/conftest.py` 오프라인 가드, `scripts/check_offline.py`, `.github/workflows/ci.yml`
- [x] **DoD:** `ruff check`, `ruff format --check`, `mypy src`, `pytest` 통과

### M1 — 코어 파이프라인 & 렌더러
- [x] `mock` 어댑터, `postprocess/tables.py`(OccupancyGrid), `text_ko.py`, `numeric.py`, `core/security.py`
- [x] `renderers/xlsx.py`, `csv_writer.py`, `docx.py`, `manifest.py`, `core/pipeline.py`, `cli convert/inspect`
- [x] **DoD:** 병합 충돌·수식 인젝션·한글 폰트·잠금 파일 예외(`E_OUTPUT_LOCKED`) 테스트 통과

### M2 — PDF/이미지 I/O & 전처리
- [x] `io/loader.py`, `io/native_pdf.py`, `core/triage.py`, `preprocess/{ops,stamp,pipeline}.py`, `adapters/fallback_grid.py`
- [x] `batch`(재개/리포트), `doctor`, 디지털 PDF 텍스트·표 직접 추출
- [x] **DoD:** 디지털/스캔/혼합 합성 PDF 종단 변환, 임시파일 잔여 0건 테스트 통과

### M3 — 선택적 OCR 어댑터 & 모델 관리
- [x] 지연 import `tesseract`/`paddle` 어댑터와 `adapters/registry.py` 진단(미설치 시 `E_ENGINE_MISSING`)
- [x] `models list`/`verify`/`download`, `io/models.py` SHA-256 검증, 기본 레지스트리는 미확인 URL/해시 미등록
- [x] **DoD(미설치 환경):** 코어 import 및 `mock`/`fallback_grid` 정상 동작, 기본 테스트 통과(`pytesseract`/`paddleocr` 미설치로 실제 SDK 스모크 2건 skip)
- [ ] **DoD(실 SDK 설치 환경):** 실제 `pytesseract`/`paddleocr` SDK와 모델을 설치한 환경의 스모크 테스트 미검증

### M4 — 합성 벤치마크 & 회귀 검증
- [x] `bench/generator.py`(4종 템플릿 × 6종 열화 프리셋), `metrics.py`(CER/table_cell_f1/merge_accuracy), `runner.py`(JSON/Markdown 리포트, `peak_rss_mb`)
- [x] `bench` CLI, `--baseline`/`--fail-on-regression`(`E_QUALITY_GATE`, exit `3`), `benchmarks/baseline.json`, `docs/benchmarks.md`
- [x] **DoD:** 단일 명령으로 리포트 재현 생성, 저장소 mock 기준선 무회귀 통합 테스트 통과
- [x] **주의:** `benchmarks/baseline.json`은 mock 하네스 회귀 전용 실측값이며 실제 OCR 품질 지표가 아님

### M5 — Windows 데스크톱 GUI
- [x] `gui/worker.py`(순수 Python `ConversionController`, `CancelToken`/`ProgressEvent` 브리지, 구조화 결과), `gui/app.py`(지연 import PySide6, 드래그&드롭/배치 큐/옵션/진행률/로그/취소/`doctor` 탭)
- [x] `korscan2sheet-gui` 스크립트 엔트리포인트, PySide6 미설치 시 `E_ENGINE_MISSING`(exit `4`) 안내
- [x] **DoD(비-Qt 로직):** mock 변환·진행률·취소(`E_CANCELLED`)·손상 파일 `AppError`·배치·미설치 진단 단위 테스트 통과
- [ ] **DoD(PySide6 설치 환경):** 실제 위젯 표시/QThread 시그널/드래그&드롭 통합 스모크 미검증(`@pytest.mark.gui` 1건 skip)

### M6 — Windows 패키징 & 릴리즈 자동화
- [x] `scripts/build_windows.py`(`--target cli|gui|both`, `--dry-run` JSON, PyInstaller one-dir, 무거운 OCR SDK/ML 런타임 제외, `.zip`/`.sha256`), `tests/unit/test_build_windows.py`
- [x] `.github/workflows/release.yml`(`v*` 태그/`workflow_dispatch`, `windows-latest`/Python 3.11, 검증→슬림 빌드→아티팩트/Release 첨부, `contents: write`)
- [x] `THIRD_PARTY_NOTICES.md`, `.gitignore`, `README.md`/`CHANGELOG.md` 최종 갱신, `docs/adr/0004-windows-slim-packaging.md`
- [x] **DoD(로컬 오프라인 검증):** `scripts/build_windows.py --target cli|gui|both --dry-run` exit `0`, Release CI 명령 정합성 및 YAML 구문 확인
- [ ] **DoD(클린 Windows 실행 스모크):** PyInstaller/PySide6 설치 환경의 실제 one-dir `.exe` 빌드, 장경로/한글/공백 경로 실행, `doctor`/GUI 실행은 미검증(Release CI 또는 로컬 빌드 환경에서 수행 필요)

---

## 11. ADR 결정 현황
- [ADR-0001: 기본 1순위 OCR/표 구조 엔진 선정](adr/0001-primary-ocr-engine.md) — 상태: Draft. `paddle` 1순위, `tesseract` 보조, `docling` 3순위 후보. M3에서 `paddle`/`tesseract` 지연 import 어댑터 구현, `ocr-docling` extra는 빈 상태.
- [ADR-0002: GUI 프레임워크 선정](adr/0002-gui-framework.md) — 상태: Draft. `PySide6` 선택 extra(`gui`) 확정, M5/M6 구현에 반영.
- [ADR-0003: 숫자/통화/날짜 파싱 강도](adr/0003-numeric-parsing-strictness.md) — 상태: Accepted. 보수적 파싱 + 원본 보존, M1 `postprocess/numeric.py` 구현에 반영.
- [ADR-0004: Windows one-dir 슬림 패키징 및 서드파티 라이선스 고지](adr/0004-windows-slim-packaging.md) — 상태: Accepted. M6 `scripts/build_windows.py`, `release.yml`, `THIRD_PARTY_NOTICES.md` 구현에 반영.
- [ADR-0005: 프로젝트 라이선스 MIT 확정 및 서드파티 고지 분리 정책](adr/0005-project-license.md) — 상태: Accepted. `LICENSE`(MIT, 2026, `Jun-as2`), `pyproject.toml`(`MIT`/MIT classifier), `README.md`·`THIRD_PARTY_NOTICES.md` 라이선스 안내에 반영.

---

## 12. v0.1.0 릴리스 준비 스냅샷 및 남은 제약
### 검증 스냅샷 (2026-12-28, 로컬 오프라인 환경)
- `python -m pytest -q`: `312 passed, 3 skipped` (skip: 미설치 `pytesseract`/`paddleocr` 어댑터 스모크 2건, 미설치 `PySide6` GUI 스모크 1건)
- `python -m ruff check .`, `python -m ruff format --check .`, `python -m mypy src`(46개 소스 파일) 통과
- `python scripts/check_offline.py` 통과
- `python scripts/build_windows.py --target cli --dry-run` 및 `gui`/`both` dry-run JSON 계획 출력, exit `0`
- GitHub Actions YAML(`ci.yml`, `release.yml`) 구문 파싱 및 실행 명령 정합성 확인

### 알려진 제약 / 공개 전 남은 작업
- 실제 PyInstaller one-dir `.exe` 빌드와 GitHub Release 게시는 로컬에서 실행하지 않았다(PyInstaller 미설치, 원격 push/태그 미수행).
- 실제 OCR SDK(`pytesseract`, `paddleocr`/`paddlepaddle`)와 PySide6 위젯 통합은 미검증이다(모두 선택적 extra).
- FR-10 다중 페이지 표 연결(`--stitch-tables`)과 FR-01의 일부 CLI 옵션은 v0.1.0 범위에서 미구현/미노출이다.
- 프로젝트 라이선스는 MIT로 확정되었다. 루트 `LICENSE`(Copyright (c) 2026 Jun-as2)와 `pyproject.toml`(`MIT`/MIT classifier)를 추가·갱신했으며, 서드파티 고지는 `THIRD_PARTY_NOTICES.md`에 분리했다(ADR-0005).
- `THIRD_PARTY_NOTICES.md`는 고지 템플릿이므로 외부 재배포 전 공식 라이선스 전문 재확인/동봉이 필요하다.