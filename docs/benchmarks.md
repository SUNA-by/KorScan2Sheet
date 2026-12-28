# KorScan2Sheet Benchmarks

`bench` 명령은 개인정보가 없는 합성 한국어 문서를 생성해 전체 파이프라인을 실행하고,
품질 지표(`CER`, `table_cell_f1`, `merge_accuracy`), 지연시간(`p50`/`p95`/`mean`),
피크 메모리(`peak_rss_mb`)를 `report.json`과 `report.md`로 기록합니다.
이 문서의 수치는 모두 실제 실행 결과이며 추정치나 예시 수치를 기준선으로 사용하지 않습니다.

## 1. 합성 데이터셋

### 1.1 템플릿 (4종)

`src/korscan2sheet/bench/generator.py`의 `TEMPLATES` 순서로 생성됩니다.

| 이름 | 내용 |
| --- | --- |
| `invoice_simple` | 단순 거래명세서 (6행 × 5열, 헤더 1행, 병합 없음) |
| `merged_header` | 다단 병합 헤더 표 (6행 × 5열, 헤더 2행, 가로/세로 병합 포함) |
| `receipt_narrow` | 영수증형 좁은 표 (8행 × 3열, 좁은 페이지 폭) |
| `official_mixed` | 공문형 본문 + 표 혼합 (4열 표, 제목/머리글/단락/꼬리말/캡션 블록) |

### 1.2 열화 프리셋 (6종)

`src/korscan2sheet/bench/generator.py`의 `PRESETS` 순서로 생성됩니다.

| 이름 | 열화 내용 |
| --- | --- |
| `clean` | 열화 없음 |
| `rotate_3deg` | 약 3도 회전 |
| `noise_blur` | 잡음 + 블러 |
| `jpeg_lowq` | 저품질 JPEG 재압축 |
| `red_stamp` | 붉은 직인/도장 오버레이 |
| `mixed_dpi` | 혼합 해상도/스케일 |

- 생성 순서는 템플릿 우선(template-major)이며, 샘플 ID는 `<template>-<preset>`입니다.
- 각 샘플에는 동일한 `seed`에서 결정론적으로 생성한 이미지와 `PageIR` Ground Truth
  (`engine_used="synthetic_gt"`)가 함께 만들어집니다. 열화 프리셋은 이미지만 바꾸고 Ground Truth는 유지합니다.
- 생성된 PNG와 파이프라인 출력은 `tempfile.TemporaryDirectory()` 아래에서 실행 후 자동 삭제됩니다.

### 1.3 가상 데이터 원칙

- 실제 개인정보, 실제 사업자번호, 실제 거래처/금액을 사용하지 않습니다.
- 사업자번호는 항상 가상 번호 `000-00-00000`만 사용합니다.
- 회사명·품목·기관명·주소 등은 `가상` 접두사가 붙은 허구 데이터만 사용합니다.
- 한글 폰트는 시스템 폰트(`malgun.ttf` 등)를 우선 탐색하고, 없으면 Pillow 기본 폰트로 폴백합니다.
  폰트 유무와 무관하게 Ground Truth 텍스트는 동일합니다.

## 2. 지표 정의

| 지표 | 정의 |
| --- | --- |
| `cer` | Ground Truth와 예측 텍스트를 공백 정규화(연속 공백/줄바꿈을 단일 공백으로 축소, 양끝 제거)한 뒤 계산한 레벤슈타인 문자 오류율 |
| `cer_raw` | 공백 정규화 없이 계산한 CER |
| `table_cell_precision` / `table_cell_recall` / `table_cell_f1` | 표를 위치 순서로 대응시키고, 셀을 `(row, col, row_span, col_span, 공백 정규화 텍스트)` 정확 일치로 매칭한 정밀도/재현율/F1 |
| `merge_accuracy` | 병합 셀 영역 `(table_index, row, col, row_span, col_span)` 집합의 Jaccard 일치율 |
| `latency_ms.p50` / `p95` / `mean` | 샘플별 파이프라인 실행 시간(ms)의 선형 보간 백분위수와 평균 (`count`는 샘플 수) |
| `peak_rss_mb` | 벤치마크 실행 전/후 프로세스 최대 상주 메모리(RSS) 측정값의 최댓값 (MiB) |

집계 규칙:

- `cer`, `cer_raw`, `merge_accuracy`는 샘플별 값의 산술 평균입니다.
- `table_cell_f1`은 샘플별 F1의 평균이 아니라 전체 `matched_cells` / `gt_cells` / `pred_cells` 합계로 다시 계산합니다.
- `peak_rss_mb`는 프로세스 최대 메모리 하이워터마크이므로 실행 전/후 측정값 중 큰 값을 사용합니다.
  - Windows: `ctypes` + `psapi.GetProcessMemoryInfo`의 `PeakWorkingSetSize`
  - POSIX(Linux/macOS): `resource.getrusage(RUSAGE_SELF).ru_maxrss` (Linux는 KiB, macOS는 bytes를 MiB로 환산)
  - 플랫폼이 지원하지 않거나 호출이 실패하면 `null`(`report.md`에는 `N/A`)로 기록합니다.
  - 같은 프로세스에서 여러 번 호출하면 이전 실행의 최대치가 유지될 수 있으며, 지연시간과 함께 실행 환경에 따라 달라지는 참고 지표입니다.

## 3. `report.json` 스키마

`REPORT_SCHEMA_VERSION = "1.0"`.

| 필드 | 타입 | 설명 |
| --- | --- | --- |
| `schema_version` | string | 리포트 스키마 버전 (`"1.0"`) |
| `engine` | string | 사용한 OCR 엔진 이름 (기본값 `"mock"`) |
| `seed` | integer | 합성 데이터 생성 시드 |
| `templates` | string[] | 실행에 사용한 템플릿 목록 |
| `presets` | string[] | 실행에 사용한 열화 프리셋 목록 |
| `sample_count` | integer | 실행한 샘플 수 |
| `generated_at_utc` | string | 리포트 생성 시각 (ISO-8601 UTC) |
| `metrics` | object | 집계 지표 (아래 표) |
| `peak_rss_mb` | number \| null | 프로세스 최대 RSS(MiB). `metrics.peak_rss_mb`와 동일한 값 |
| `samples` | object[] | 샘플별 결과 (아래 표) |
| `baseline` | object \| null | 기준선 비교 결과. `--baseline` 미지정 시 `null` |
| `regressed` | boolean | 회귀 판정 결과. 기준선 미지정 시 `false` |
| `regressions` | string[] | 회귀 사유 목록 (사람이 읽을 수 있는 문자열) |
| `note` | string (선택) | 기준선 파일에 기록하는 메타데이터. `report.json` 생성 시에는 없음 |

`metrics` 객체:

| 필드 | 타입 | 설명 |
| --- | --- | --- |
| `cer` | number | 공백 정규화 CER 평균 |
| `cer_raw` | number | 원본 CER 평균 |
| `table_cell_precision` | number | 표 셀 정밀도 |
| `table_cell_recall` | number | 표 셀 재현율 |
| `table_cell_f1` | number | 표 셀 F1 |
| `merge_accuracy` | number | 병합 셀 영역 일치율 평균 |
| `latency_ms` | object | `{count, p50, p95, mean}` |
| `peak_rss_mb` | number \| null | 프로세스 최대 RSS(MiB) |
| `matched_cells` | integer | 정확 일치한 셀 수 합계 |
| `gt_cells` | integer | Ground Truth 셀 수 합계 |
| `pred_cells` | integer | 예측 셀 수 합계 |

`samples` 배열의 각 요소:

| 필드 | 타입 | 설명 |
| --- | --- | --- |
| `sample_id` | string | `<template>-<preset>` |
| `template` / `preset` / `seed` | string / string / integer | 샘플 메타데이터 |
| `cer` / `cer_raw` | number | 샘플 CER |
| `table_cell_precision` / `table_cell_recall` / `table_cell_f1` | number | 샘플 표 셀 점수 |
| `merge_accuracy` | number | 샘플 병합 일치율 |
| `latency_ms` | number | 샘플 파이프라인 실행 시간(ms) |
| `page_count` | integer | 예측 페이지 수 |
| `gt_table_count` / `pred_table_count` | integer | Ground Truth / 예측 표 수 |
| `gt_cell_count` / `pred_cell_count` / `matched_cell_count` | integer | 셀 수 통계 |

`baseline` 객체 (`--baseline` 지정 시):

| 필드 | 타입 | 설명 |
| --- | --- | --- |
| `path` | string | 기준선 파일 이름 |
| `threshold` | number | 회귀 허용 임계값 (`0.02`) |
| `baseline` | object | 기준선의 `{"table_cell_f1", "cer"}` |
| `current` | object | 현재 실행의 `{"table_cell_f1", "cer"}` |
| `delta` | object | `current - baseline` (`table_cell_f1`, `cer`) |
| `regressed` | boolean | 임계값 초과 회귀 여부 |
| `regressions` | string[] | 회귀 사유 목록 |

`report.md`에는 헤더 메타데이터, `Aggregate Metrics` 표(지연시간 및 `Peak RSS (MB)` 포함),
샘플별 결과 표, 기준선 비교 섹션이 기록됩니다.

## 4. 회귀 판정 기준

기준선 파일의 `metrics.table_cell_f1`과 `metrics.cer`를 현재 실행 결과와 비교합니다.

- `table_cell_f1` 하락이 `0.02` 초과: `baseline.table_cell_f1 - current.table_cell_f1 > 0.02`
- `CER` 악화가 `0.02` 초과: `current.cer - baseline.cer > 0.02`
- 부동소수점 경계 오차를 피하기 위해 `1e-9` 엡실론을 두며, 임계값과 정확히 같은 값(`0.02`)은 회귀가 아닙니다.
- 두 조건 중 하나라도 성립하면 `regressed=true`, `regressions`에 사유가 기록됩니다.
- `latency_ms`와 `peak_rss_mb`는 게이트 판정에 사용하지 않습니다(환경/프로세스 상태에 따라 변동).

CLI 동작:

- `bench --baseline <path>`만 사용하면 회귀 여부를 리포트에 기록하지만 종료 코드는 `0`입니다.
- `bench --baseline <path> --fail-on-regression`에서 회귀가 감지되면 요약 JSON에
  `"ok": false`, `"error_code": "E_QUALITY_GATE"`, `"exit_code": 3`을 출력하고 프로세스는 종료 코드 `3`으로 끝납니다.
- 기준선 파일이 없으면 `E_INPUT_NOT_FOUND`(exit `2`), JSON 파싱 실패·필수 지표 누락·범위 오류는
  `E_INVALID_OPTION`(exit `2`)으로 실패하며, 이때 출력 디렉터리는 생성되지 않습니다.

## 5. 기준선 분리 관리 정책

- **저장소 기본 기준선 `benchmarks/baseline.json`은 `mock` 엔진 전용 하네스 회귀 기준선입니다.**
  - 메타데이터: `engine="mock"`, `note="harness regression baseline, not OCR quality"`
  - 목적: 합성 데이터 생성기, 메트릭 계산, 리포트/회귀 게이트의 결정론적 동작 회귀 감지.
  - `mock` 어댑터는 이미지 내용과 무관한 고정 결과를 반환하므로 이 기준선의 CER/F1은
    실제 OCR 인식 품질을 나타내지 않습니다.
- **실 OCR 기준선은 별도 파일로 분리합니다.**
  - 예: `benchmarks/tesseract-baseline.json`, `benchmarks/paddle-baseline.json`처럼 엔진별 파일을 사용하고
    `benchmarks/baseline.json`(mock)을 덮어쓰지 않습니다.
  - 파일에 실제 사용한 `engine`, 모델 버전/언어, 실행 환경, 생성 명령을 메타데이터로 남깁니다.
  - 회귀 비교는 동일한 엔진·시드·템플릿·프리셋 조합끼리만 수행하며, `mock` 지표와 실 OCR 지표를
    같은 품질 기준선으로 비교하지 않습니다.
- 실 OCR 기준선은 실제 엔진과 모델이 설치된 환경에서 `bench`를 실행해 얻은 실측값만 기록합니다.

### 5.1 현재 `mock` 기준선 스냅샷 (실측)

다음 값은 저장소 루트에서 `python -m korscan2sheet bench --out <temp_dir> --engine mock --seed 42`를
실제 실행해 생성한 `benchmarks/baseline.json`의 값입니다.

- 측정 환경: Windows 11 (`Windows-11-10.0.26300-SP0`), Python 3.12.2
- 생성 시각(UTC): `2026-12-28T04:37:21+00:00`
- 엔진/시드/샘플: `mock`, seed `42`, 4개 템플릿 × 6개 프리셋 = `24` 샘플
- 주의: `mock` 하네스 회귀 기준선이며 OCR 품질 지표가 아닙니다. `cer`/`table_cell_f1`/`merge_accuracy`와
  셀 카운트는 결정론적으로 재현되지만, `latency_ms`와 `peak_rss_mb`는 해당 실행 환경의 실측 참고값입니다.

| 지표 | 실측값 |
| --- | ---: |
| `cer` | `0.7729128495674981` |
| `cer_raw` | `0.7865156782765661` |
| `table_cell_precision` | `0.013888888888888888` |
| `table_cell_recall` | `0.010638297872340425` |
| `table_cell_f1` | `0.012048192771084336` |
| `merge_accuracy` | `0.0` |
| `matched_cells` | `6` |
| `gt_cells` | `564` |
| `pred_cells` | `432` |
| `latency_ms.count` | `24` |
| `latency_ms.p50` | `129.16754999605473` |
| `latency_ms.p95` | `259.5045899986871` |
| `latency_ms.mean` | `147.26532499844325` |
| `peak_rss_mb` | `187.96484375` |

## 6. 재현 명령어

저장소 루트에서 패키지가 설치된 Python 환경(예: 프로젝트 venv)으로 실행합니다.

```bash
# 기본 mock 벤치마크 (전체 24샘플)
python -m korscan2sheet bench --out <temp_dir> --engine mock --seed 42

# 저장소 mock 기준선과 비교하고 회귀 시 exit 3으로 실패
python -m korscan2sheet bench --out <temp_dir> --engine mock --seed 42 \
  --baseline benchmarks/baseline.json --fail-on-regression

# 일부 템플릿/프리셋만 실행
python -m korscan2sheet bench --out <temp_dir> --engine mock --seed 42 \
  --templates invoice_simple receipt_narrow --presets clean rotate_3deg

# 새 기준선 파일을 만들려면 report.json을 복사하고 메타데이터를 추가
python -m korscan2sheet bench --out <temp_dir> --engine mock --seed 42
```

- `--templates`, `--presets`는 공백 또는 쉼표로 구분하며 생략 시 전체를 실행합니다.
- `bench`는 표준 출력으로 요약 JSON(`ok`, `engine`, `seed`, `sample_count`, `metrics`, `peak_rss_mb`,
  `regressed`, `regressions`, `baseline`, `report`, `report_md`, `exit_code`, `error_code`)을 출력합니다.
- 종료 코드: `0` 성공(회귀 기록 포함, `--fail-on-regression` 미사용 시), `2` 입력/기준선 오류,
  `3` `--fail-on-regression` 회귀 실패(`E_QUALITY_GATE`).
