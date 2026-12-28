# ADR-0002: GUI 프레임워크 선정

- 상태: Draft
- 날짜: 2026-12-27
- 관련: PRD FR-13, FR-14, M5, M6

## 맥락

데스크톱 GUI는 Windows 10/11 오프라인 환경에서 동작해야 하며, 파이프라인은 QThread 워커에서 실행되어야 한다(PRD FR-13).
또한 모델 가중치를 제외한 슬림 one-dir `.exe` 패키징이 필요하다(FR-14).

후보:
- **PySide6 (Qt for Python)**: 성숙한 네이티브 위젯, 스레드/시그널 모델이 명확, PyInstaller 생태계와 궁합이 좋음. LGPL 라이선스 고지 필요.
- **Tauri**: 배포 용량은 유리하나 Python 파이프라인과의 브리지(사이드카/IPC) 복잡도가 커지고 Windows WebView2/디버깅 이슈가 M5 범위를 키움.

## 결정 (초안)

M5/M6 기본 GUI 프레임워크를 **PySide6**로 확정한다.

## 근거

- PRD가 이미 `PySide6`를 명시하며 `QThread + ProgressEvent + CancelToken` 패턴과 직접 맞는다.
- Python 단일 런타임으로 코어/GUI를 묶기 쉬워 오프라인/패키징 리스크가 낮다.
- Tauri 전환은 제품-런타임 분리 요구가 생길 때(v2 이후) 별도 ADR로 재평가한다.

## 결과

- `gui/`는 `PySide6`를 optional extra(`gui`)로만 의존한다.
- `gui` 미설치 상태에서도 코어/CLI import와 기본 pytest는 통과해야 한다.
- 릴리즈 시 `THIRD_PARTY_NOTICES.md`에 Qt/PySide6 라이선스 고지를 포함한다.

## 재검토 조건

- PyInstaller + PySide6 번들 크기/시작 시간이 허용 불가하면 Tauri sidecar 구조를 ADR로 재검토.
