# agent.md — Autonomous Implementation Guide (KorScan2Sheet)

이 저장소에서 작업하는 모든 코딩 에이전트는 `docs/PRD.md`를 단일 기능 명세로 삼고, 아래 규칙을 예외 없이 준수한다.

## 1. 작업 프로토콜 (항상 이 순서대로 수행)
1. **Read First:** 수정 전 대상 모듈, 관련 테스트, `docs/PRD.md`의 해당 FR/에러 코드, 기존 `docs/adr/` 문서를 먼저 읽는다.
2. **Scoped Plan:** 현재 마일스톤(M0~M6) 중 요청된 범위만 최소 단위로 계획한다. 아직 요청되지 않은 미래 마일스톤의 스텁·가짜 구현을 미리 만들지 않는다.
3. **Implement Vertical Slice:** 데이터 계약(`ir.py` / `errors.py`) → 핵심 로직 → 에러/폴백 경로 → CLI/UI 연결 → 단위/통합 테스트 순으로 완결한다.
4. **Verify Real Output:** 수정과 직접 관련된 `ruff`, `mypy`, `pytest` 및 필요 시 `scripts/check_offline.py`를 실제로 실행하고 결과를 확인한다.
5. **Report Honestly:** 섹션 8의 고정 형식으로 완료 보고서를 작성한다. 실행하지 못한 검증은 반드시 "미검증"으로 표기한다.

---

## 2. 아키텍처 경계 및 Import 규칙
허용되는 단방향 의존성만 사용한다. 역방향 또는 횡단 import는 금지한다.

| 레이어 | Import 허용 대상 | Import 절대 금지 |
| :--- | :--- | :--- |
| `errors`, `events`, `ir`, `config` | 표준 라이브러리, `pydantic`, `platformdirs` | `core`, `io`, `preprocess`, `adapters`, `postprocess`, `renderers`, `cli`, `gui` |
| `io`, `preprocess`, `postprocess` | 상위 기본 레이어, 각 도메인 전용 라이브러리 | `adapters`, `renderers`, `cli`, `gui` |
| `adapters` | 기본 레이어, `preprocess`(필요 시), 자기 SDK(함수 내부 지연 import) | `renderers`, `cli`, `gui`, 타 어댑터 |
| `renderers` | 기본 레이어, `core.security`, 포맷 라이브러리(`openpyxl`, `python-docx`) | `adapters`, `io`, `preprocess`, `cli`, `gui` |
| `core.pipeline` | `core`, `io`, `preprocess`, `adapters`, `postprocess`, `renderers` | `cli`, `gui` |
| `cli` | `core.pipeline`, `io.models`, `adapters.registry`, `bench`, `config`, `errors` | `gui`, 어댑터 내부 SDK 직접 호출 |
| `gui` | `core.pipeline`, `events`, `config`, `errors`, `adapters.registry`, `PySide6` | 어댑터 내부 SDK, 렌더러 내부 직접 조작 |

- **선택적 의존성 격리:** `paddle`, `docling`, `tesseract`, `PySide6` 등 optional extra 패키지는 절대 모듈 최상단에서 import하지 않는다. 어댑터 `is_available()` 또는 실행 메서드 내부에서 지연 import하고, 실패 시 `AppError(ErrorCode.E_ENGINE_MISSING, ...)`로 감싼다.

---

## 3. 절대 깨뜨리면 안 되는 기술 불변식 (Invariants)
1. **오프라인 기본 보장:** `convert`, `batch`, `inspect`, `bench` 실행 경로 및 기본 `pytest` 스위트에서는 어떠한 HTTP/소켓 요청도 발생해서는 안 된다. 다운로드는 `models download` 명시 명령에서만 허용하며 SHA-256 해시를 검증한다.
2. **좌표 및 IR 통일:** 모든 `TableCell`의 `row`/`col`은 0-based, `row_span`/`col_span`은 1 이상이다. `DocumentIR.schema_version` 변경 시 반드시 ADR을 추가하고 마이그레이션/호환 테스트를 작성한다.
3. **병합 충돌 방어:** `renderers/xlsx.py`와 `renderers/docx.py`는 `postprocess/tables.py`의 `OccupancyGrid` 검증을 거친 그리드만 렌더링한다. `openpyxl`의 `merge_cells`를 무검증으로 직접 호출하거나 충돌 예외를 삼키지 않는다.
4. **수식 인젝션 방어:** `--safe-formulas`(기본 ON)일 때 문자열 셀이 `=`, `+`, `-`, `@`, `\t`, `\r`로 시작하면 엑셀 수식으로 해석되지 않게 안전 처리한다. 단, 정상 파싱된 숫자 타입(`int`/`float`) 음수 값은 문자열로 망가뜨리지 않는다.
5. **실패 가시성:** `except Exception: pass`, 에러 후 빈 `.xlsx`/`.docx` 생성 뒤 `exit 0` 반환, 가짜 성공 메시지 출력은 절대 금지한다. 모든 예상 실패는 `errors.py`의 `AppError`와 지정 `ExitCode`로 전파한다.
6. **스트리밍 메모리 & 리소스 정리:** 100페이지 이상 PDF를 가정하고 전체 페이지 이미지를 리스트에 한꺼번에 적재하지 않는다. 임시 파일은 `tempfile.TemporaryDirectory()` 또는 `try/finally`로 반드시 회수한다.
7. **GUI 스레드 분리:** `gui/`는 `core/pipeline.py`를 `QThread` 워커에서 실행하며 `ProgressEvent`와 `CancelToken`으로만 통신한다. UI 이벤트 루프를 블로킹하지 않는다.
8. **Windows 안전성:** `pathlib.Path`만 사용, 문자열 경로 결합(`+ "\\" +`) 금지, `subprocess.run(..., shell=False)` 강제, 텍스트 파일 인코딩 명시(`utf-8`, CSV는 `utf-8-sig`), 파일 잠금 `PermissionError`를 `E_OUTPUT_LOCKED`로 변환.

---

## 4. 코딩 표준 및 네이밍 규율
- Python `3.11+`, 모든 모듈 최상단 `from __future__ import annotations`, 공개 함수/메서드 타입 힌트 필수.
- 린트/포맷: `ruff check` + `ruff format --check` 통과 필수.
- 타입 검사: `mypy src` 통과 목표(선택적 SDK 미설치 영역은 `TYPE_CHECKING` 또는 최소 `ignore_missing_imports`로 범위 제한, 파일 전체 `# type: ignore` 남발 금지).
- 로깅: 라이브러리 코어에서 `print()` 사용 금지(`cli`/`bench` 출력 제외). `logging_setup.py`의 구조화 로거를 통해 `run_id`, `stage`, `page_index` 컨텍스트를 남긴다.
- 주석: "무엇을 하는가"가 아닌 "왜 이 규칙/우회가 필요한가"(예: Excel 31자 제한, PUA 깨짐 기준, HSV 붉은색 경계 이유)만 짧게 작성한다.
- 불확실한 외부 라이브러리 API 시그니처는 추측하지 말고, 현재 환경에 설치된 패키지를 검사(`python -c "import inspect..."`)하거나 공식 스펙 확인 후 구현한다.

---

## 5. 테스트 및 벤치마크 규율
- **Pytest 마커 체계:**
  - 기본 실행(`pytest`): 네트워크 차단, GPU 불필요, optional extra 미설치 상태에서도 100% 실행되어야 함.
  - `@pytest.mark.ocr_engine`: 실제 외부 OCR SDK 및 모델이 설치된 환경 전용.
  - `@pytest.mark.gui`: `PySide6` 설치 환경 전용.
  - `@pytest.mark.slow`: 대량 배치/장시간 열화 벤치마크.
- **필수 경계값 테스트 (관련 모듈 수정 시 반드시 추가):**
  - 표/병합: 단일 셀, 가로 병합, 세로 병합, 2x2 병합, **겹치는 병합 충돌**, 범위 초과 span, 빈 테이블.
  - 한국어/숫자: 한글+영문 혼합, 줄바꿈 분절, `1,234,000원`, `(50,000)` 회계 음수, `=SUM(A1:A2)` 수식 인젝션 시도, 31자 초과·금지문자 포함 시트명 중복.
  - 파일/예외: 존재하지 않는 파일, 손상 PDF, 암호화 PDF, 잠긴 출력 파일(`PermissionError` 모킹), 취소 토큰 즉시 중단, 임시 디렉터리 잔여 0건.
- **정직한 지표:** 벤치마크 수치(`CER`, `table_cell_f1`, 속도)는 스크립트 실측 결과만 문서에 적는다. 예시/추정 수치를 실제 결과처럼 기록하지 않는다.
- 테스트가 실패할 때 테스트 기대값을 무작정 느슨하게 바꾸거나 `skip` 처리해 통과시키지 않는다. 원인 버그를 고친다.

---

## 6. 보안·라이선스·저장소 위생
- 커밋 전 반드시 확인: API 키/토큰, 모델 가중치(`.pt`, `.pth`, `.onnx`, `.bin`, `.gguf`), 빌드 산출물(`dist/`, `build/`, `.exe`), 실제 개인정보·영수증·계약서 이미지, 개인 절대경로(`C:\Users\...`, `/Users/...`).
- 샘플 문서와 테스트 픽스처는 반드시 `bench/generator.py`로 만든 가상 데이터 또는 라이선스가 명확한 공개 데이터만 사용한다.
- 외부 코드/가중치/폰트 도입 시 `THIRD_PARTY_NOTICES.md`에 출처와 라이선스(MIT, Apache-2.0, BSD, SIL OFL 등 호환 여부)를 기록한다.

---

## 7. 금지 사항 (Anti-Patterns)
- 요청과 무관한 파일 대규모 리팩터링 또는 코드 스타일 일괄 변경.
- "나중에 구현" 수준의 `pass` / `NotImplementedError`를 완료된 마일스톤(DoD 충족)으로 보고하는 행위.
- `core/` 또는 `postprocess/` 안에 LLM/원격 API 호출 추가.
- `dist/`나 수백 MB 가중치를 설치 파일/리포지토리에 번들링.
- 실행하지 않은 명령어를 통과했다고 보고하거나, 경고/실패 로그를 잘라내 숨기는 행위.

---

## 8. 작업 완료 보고 형식 (고정 템플릿)
모든 마일스톤/작업 종료 시 아래 5개 항목을 빠짐없이 보고한다.

1. **변경 요약:** 수정/생성한 파일 경로와 핵심 책임 (한 줄씩).
2. **충족한 요구사항:** 연결된 PRD ID(`FR-xx`, `M#`) 및 불변식 준수 여부.
3. **실행 및 검증 결과:** 실제 실행한 명령어(`ruff`, `mypy`, `pytest`, `check_offline.py` 등)와 종료 상태·핵심 출력 수치.
4. **미검증/남은 리스크:** 현재 환경 한계로 확인하지 못한 항목(예: Windows 실제 Excel 파일 잠금, GPU/실 OCR 모델 미설치).
5. **다음 권장 작업 & ADR 제안:** 바로 이어할 수직 슬라이스 1개 및 문서 보완이 필요한 설계 결정.

---

## 9. Git 및 릴리즈 규율
- 커밋 메시지는 Conventional Commits(`feat:`, `fix:`, `test:`, `docs:`, `ci:`, `build:`, `refactor:`)를 사용한다.
- 마일스톤 단위 또는 기능 슬라이스 단위로 작게 커밋하고, `git status` 및 `git diff --stat`으로 의도치 않은 파일이 섞이지 않았는지 점검한다.
- IR 스키마, CLI 옵션, 종료 코드 변경 시 `docs/PRD.md`와 `CHANGELOG.md`를 같은 PR/커밋에서 함께 갱신한다.