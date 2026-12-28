# ADR-0001: 기본 1순위 OCR/표 구조 엔진 선정

- 상태: Draft
- 날짜: 2026-12-27
- 관련: PRD FR-04, FR-12, M3

## 맥락

KorScan2Sheet는 한국어 문서(거래명세서/영수증/공문)의 표 구조를 오프라인으로 추출해야 한다.
엔진은 optional extra로 분리되어야 하며, 미설치 시 코어가 import/동작 가능해야 한다(M0/M1 불변식).

후보:
- **PaddleOCR (PP-Structure 계열)**: 표 구조/레이아웃 모델과 OCR을 함께 제공, 한국어 모델 생태계가 비교적 성숙.
- **Docling**: 문서 구조 변환 파이프라인이 통합적이나 모델/의존성 구성이 무겁고 Windows 패키징/오프라인 제약 확인이 필요.
- **Tesseract**: 설치/호출은 단순하지만 표 구조 인식이 약해 `fallback_grid` 수준 보완이 많이 필요.

## 결정 (초안)

1순위 기본 엔진 후보를 **PaddleOCR(`ocr-paddle` extra)** 로 둔다.
- 이유: 표+텍스트를 함께 다루는 경로를 M3에서 가장 현실적으로 구현 가능.
- `tesseract`는 경량 보조 어댑터로 2순위(설치 용이성)로 유지.
- `docling`은 3순위 실험 어댑터로 두고, 모델 크기/라이선스/오프라인 패키징 검증 후 승격 여부 결정.

## 결과

- M3에서 `paddle` 어댑터를 먼저 수직 슬라이스로 구현한다.
- `BaseOCREngine`/registry 계약은 특정 SDK 타입에 종속되지 않게 유지한다.
- 모든 엔진은 지연 import + `E_ENGINE_MISSING`/`E_MODEL_MISSING`으로 실패를 노출한다.

## 재검토 조건

- Paddle Windows 배포/모델 캐시/라이선스 이슈가 DoD를 막으면 ADR을 개정하고 `docling` 또는 `tesseract+fallback_grid`를 1순위로 승격한다.
