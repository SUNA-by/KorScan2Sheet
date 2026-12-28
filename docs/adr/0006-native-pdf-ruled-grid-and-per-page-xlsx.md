# ADR-0006: native_pdf ruled-grid 표 복원과 XLSX per_page 기본값 전환

## 상태
수락됨(Accepted)

## 배경
한국어 거래명세서 PDF를 `native_pdf` 경로로 변환할 때 표 누락(품목내역·합계 표), 한글 공백 소실, 병합 셀 해제, 표별 시트 분리 등 4가지 버그가 발생했다. 원인은 정렬 기반 `_extract_tables`의 컬럼 분리 임계값이 `line.height`에 의존해 헤더 행을 융합·절단한 점, PDFium이 공백 글리프를 반환하지 않는 점, `_build_table`이 모든 셀을 `1x1`로만 생성한 점, `RunConfig.sheet_mode` 기본값이 `per_table`이었던 점이다.

## 결정
1. `native_pdf.py`에 PDFium vector path 선/테두리(`type == 2`, `get_bounds()`) 기반 ruled-grid 표 추출을 추가한다. 수직/수평 헤어라인을 y/x 클러스터링·interval merge로 grid를 구성하고, 경계 커버리지(≥50%) 기준 union-find로 병합 셀(`row_span`/`col_span`)을 계산한다. 셀 텍스트는 `textpage.get_text_bounded(cell rect)`로 정확히 복원(한글 공백 포함).
2. 기존 정렬 기반 `_extract_tables`는 유지하되, ruled table bbox와 30% 이상 겹치는 후보는 제거 후 y,x 순으로 정렬해 `table_id`를 재부여한다(한 페이지 제목·당사자·품목내역·합계 총 3개 표 누락 없이 추출).
3. `_chars_to_text`/`_split_segments`의 공백 삽입 및 컬럼 분리 임계값을 문자 높이(median/max) 기반으로 개선해 한글 띄어쓰기 소실과 헤더 컬럼 융합을 완화한다.
4. XLSX 기본 `sheet_mode`를 `per_page`로 변경하고, `convert`/`batch`에 `--sheet-mode` 옵션을 공통 적용한다. `per_page`는 같은 페이지의 표/텍스트를 위아래 시각 순서로 단일 시트(`Page 1` 등)에 1개 빈 행 간격으로 배치한다. `per_table`/`single`은 호환 유지.

## 결과
- 한 페이지 다중 표 누락 없이 추출(`p1-t1` 제목 2×2, `p1-t2` 당사자 6×4, `p1-t3` 품목 9×7).
- 병합 셀(`row_span`/`col_span`)이 `OccupancyGrid`를 거쳐 XLSX `merge_cells`까지 유지(예: `순 번` 2×1, `소 계` 1×3, `합 계 금 액 (공급가액 + 세액)` 1×5).
- 한글 공백 정상 복원(`가상물산 주식회사`, `A4 복사지 80g (2,500매)`, `합 계 금 액 (공급가액 + 세액)`).
- 기본 `per_page`로 단일 시트 시각 순서 배치; 전체 테스트 328 passed, 2 skipped.

## 대안 고려
- `per_table` 기본 유지: 거부. 거래명세서 구조상 한 페이지의 여러 표를 하나의 시트로 묶는 것이 사용자 기대와 일치한다.
- `fallback_grid`(OpenCV 윤곽선) 사용: 거부. 디지털 PDF의 경우 vector rule-line 기반이 정확하고 빠르며, fallback은 스캔 PDF 전용으로 유지.

## 영향
- `config.py`, `cli/main.py`: `sheet_mode` 기본값 `per_page` 변경, `batch --sheet-mode` 추가.
- `renderers/xlsx.py`: `per_page` 중복 블록 제거 및 시각 순서 인터리브 작성.
- 기존 테스트(`test_config.py`, `test_renderers_xlsx.py`, `test_cli.py`, `test_pipeline_mock.py` preserve_raw)는 명시적 `sheet_mode="per_table"` 전달 또는 기대값 갱신.
