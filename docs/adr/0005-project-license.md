# ADR-0005: 프로젝트 라이선스 MIT 확정 및 서드파티 고지 분리 정책

- 상태: Accepted
- 날짜: 2026-12-28
- 관련: PRD FR-14, M6, ADR-0004, `LICENSE`, `THIRD_PARTY_NOTICES.md`

## 맥락

v0.1.0 GitHub 공개를 앞두고 저장소에 `LICENSE` 파일이 없었고 `pyproject.toml`의 라이선스 표기는
`Proprietary`로 남아 있었다. 라이선스가 확정되지 않으면 외부 사용자가 코드를 합법적으로 재사용/기여할 수 없고,
GitHub 공개 저장소의 라이선스 표시와 패키지 메타데이터도 일관되지 않는다.

동시에 KorScan2Sheet는 자체 코드 외에 다음 구성요소를 포함하거나 선택적으로 사용한다.

- 필수 런타임 의존성 9종(MIT/BSD/Apache-2.0/HPND 계열)
- 선택적 OCR 어댑터(`pytesseract` Apache-2.0, `paddleocr`/`paddlepaddle` Apache-2.0)
- 선택적 GUI extra `PySide6`(LGPL-3.0 또는 Qt 상용 라이선스)
- 빌드 전용 PyInstaller(GPL-2.0-or-later with Bootloader Exception)와 번들 바이너리(PDFium, OpenBLAS, Qt 등)

## 결정

### 1. 프로젝트 자체 라이선스: MIT

- KorScan2Sheet 자체 코드와 문서는 **MIT License**로 배포한다.
- 저장소 루트 `LICENSE` 파일에 표준 MIT License 전문을 둔다. 연도는 `2026`으로 고정한다.
- 저작권자 표기는 별도 실명/이메일을 하드코딩하지 않고, 작업 환경의 `git config user.name` 값을 사용한다.
  값이 없으면 `KorScan2Sheet Contributors`로 기재한다(현재 릴리스 기준: `Jun-as2`).
- `pyproject.toml`은 `license = { text = "MIT" }`로 두고 `classifiers`에
  `"License :: OSI Approved :: MIT License"`를 추가한다.

### 2. MIT 선택 사유

- **최소 마찰:** 개인·소규모 포트폴리오/도구 저장소에 널리 쓰이는 짧고 이해하기 쉬운 허용 라이선스이며,
  GitHub 라이선스 감지/표시가 표준적으로 동작한다.
- **의존성 호환성:** 필수 의존성(MIT, BSD-3-Clause, Apache-2.0, HPND 계열)과 MIT는 양방향 호환된다.
  Apache-2.0의 특허 조항이나 NOTICE 관리 부담을 프로젝트 자체 라이선스에 추가하지 않아도 된다.
- **번들 배포 단순성:** PyInstaller one-dir 번들 및 `.zip` 재배포 시 MIT 고지문 1개를 동봉하는 것으로 충분하다.
- **기여 유도:** 포트폴리오 공개 목적에서 코드 재사용/수정/배포를 허용하는 것이 유리하다.

### 3. 서드파티 고지 분리 정책

- MIT는 **프로젝트 자체 코드에만** 적용된다. 서드파티 패키지/바이너리/모델은 각자의 라이선스를 유지하며,
  MIT가 이를 재라이선스하지 않는다.
- 서드파티 의존성의 용도·라이선스 요약, 번들 제외 항목, 외부 재배포 전 체크리스트는
  `THIRD_PARTY_NOTICES.md`에 단일 문서로 분리해 유지한다(ADR-0004의 고지 절차를 그대로 따른다).
- `THIRD_PARTY_NOTICES.md` 상단과 `README.md` 라이선스 섹션에서 본 프로젝트 라이선스(MIT)와
  서드파티 고지의 역할이 다르다는 점을 명시한다.
- `PySide6`는 `gui` extra 및 `gui`/`both` Windows 번들에만 포함되며 LGPL-3.0(또는 Qt 상용 라이선스)이 적용된다.
  GUI 번들을 외부 배포할 때는 LGPL-3.0 전문 동봉, Qt 라이브러리 동적 링크/교체 가능성 보장 등 별도 의무를
  검토해야 하며, 이 의무는 MIT 라이선스로 대체되지 않는다.
- `THIRD_PARTY_NOTICES.md`는 템플릿/요약이며 법률 자문이 아니다. 실제 번들/배포 전 공식 라이선스 전문을
  포함된 정확한 버전 기준으로 재확인하고 동봉한다.

### 4. 변경 시 동기화 범위

라이선스 또는 저작권자 표기를 변경할 때는 다음 파일을 같은 변경에서 함께 갱신한다.

- `LICENSE`
- `pyproject.toml`(`license`, `classifiers`)
- `README.md`(License 배지, 라이선스 섹션)
- `THIRD_PARTY_NOTICES.md`(프로젝트 자체 라이선스 안내)
- `docs/PRD.md`, `CHANGELOG.md`, 이 ADR

## 결과

- 저장소 루트에 `LICENSE`(MIT, 2026, `Jun-as2`)가 추가되고 `pyproject.toml`이 `MIT`로 표기된다.
- GitHub 저장소 공개 시 라이선스가 MIT로 표시되며, 외부 사용자는 MIT 조건 하에 코드를 재사용할 수 있다.
- 서드파티 라이선스(특히 PySide6 LGPL)는 `THIRD_PARTY_NOTICES.md`와 Release 번들 고지로 분리 관리한다.

## 재검토 조건

- 특허/상표/법인 정책으로 Apache-2.0 또는 다른 라이선스가 필요해지면 이 ADR을 개정하고 `LICENSE`,
  `pyproject.toml`, `README.md`를 동시에 변경한다.
- `PySide6` GUI 번들을 상용 라이선스 없이 재배포하게 되어 LGPL 의무 대응이 부담되면,
  GUI 배포 전략을 ADR-0004 재검토 조건과 함께 다시 검토한다.
- 서드파티 의존성 추가/교체로 고지 의무가 바뀌면 `THIRD_PARTY_NOTICES.md`와 이 ADR을 갱신한다.
