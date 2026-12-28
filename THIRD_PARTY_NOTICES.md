# Third-Party Notices (서드파티 라이선스 고지)

> **프로젝트 자체 라이선스:** KorScan2Sheet의 자체 코드와 문서는 [MIT License](LICENSE)(Copyright (c) 2026 Jun-as2)로
> 배포됩니다. 이 문서는 그와 별개로, 프로젝트가 의존하거나 선택적으로 사용하는 **서드파티 소프트웨어의 라이선스 고지**를
> 정리한 것입니다. MIT 라이선스는 서드파티 구성요소에 적용되지 않습니다.

KorScan2Sheet는 아래 오픈소스 소프트웨어에 의존합니다. 이 문서는 **고지 템플릿 및 안내**이며
법률 자문이 아닙니다. 실제 Windows 슬림 번들(`dist/`)을 외부에 배포하거나 재배포하기 전에,
번들에 포함된 정확한 버전의 공식 라이선스 전문과 저작권 고지를 각 배포 패키지/저장소에서
다시 확인하고 동봉해야 합니다.

- 확인 기준: `pyproject.toml`의 `0.1.0` 의존성 선언 및 개발 환경에 설치된 메타데이터(2026-12-28).
- 라이선스 표기는 패키지 메타데이터와 공개 저장소를 기준으로 한 요약이며, 버전 업그레이드 시 달라질 수 있습니다.
- `scripts/build_windows.py`는 OCR 모델 가중치와 무거운 OCR SDK(`paddleocr`, `paddlepaddle`, `pytesseract`,
  `torch`, `transformers` 등)를 번들에서 제외합니다. 해당 구성요소는 사용자가 별도로 설치/다운로드해야 하며,
  이 고지 파일의 적용을 받지 않을 수 있으므로 사용자가 직접 라이선스를 준수해야 합니다.

## 1. 필수 런타임 의존성

| 패키지 | 선언 범위 (`pyproject.toml`) | 용도 | 라이선스(요약) | 비고 / 확인 사항 |
| --- | --- | --- | --- | --- |
| `pydantic` | `>=2.7,<3` | IR 스키마 검증, 설정 모델 | MIT | `pydantic-core`(MIT), `annotated-types`(MIT), `typing-extensions`(PSF-2.0), `typing-inspection`(MIT) 전이 의존 |
| `platformdirs` | `>=4.2` | OS별 사용자 데이터/캐시 경로 결정 | MIT | - |
| `PyYAML` | `>=6.0.1` | 모델 레지스트리/설정 YAML 파싱 | MIT | - |
| `openpyxl` | `>=3.1,<4` | `.xlsx` 렌더링 | MIT | `et-xmlfile`(MIT) 전이 의존 |
| `python-docx` | `>=1.1,<2` | `.docx` 렌더링 | MIT | `lxml`(BSD-3-Clause), `typing-extensions`(PSF-2.0) 전이 의존 |
| `Pillow` | `>=10,<13` | 이미지 로드/처리, 합성 벤치마크 이미지 생성 | MIT-CMU (HPND 계열) | `PIL` 패키지에 자체 라이선스 고지 포함 |
| `pypdfium2` | `>=4.30,<6` | PDF 페이지 렌더링(네이티브 PDF 추출 포함) | BSD-3-Clause / Apache-2.0 (패키지), PDFium은 BSD-3-Clause | PDFium 바이너리 및 제3자 고지(`pypdfium2` 배포물에 포함된 라이선스 파일) 확인 필요 |
| `numpy` | `>=1.26,<3` | 수치 연산, 이미지 배열 처리 | BSD-3-Clause (및 번들 구성요소별 라이선스: 0BSD, MIT, Zlib, CC0-1.0 등) | Windows 휠에 포함된 OpenBLAS 등 번들 라이브러리 고지 확인 필요 |
| `opencv-python-headless` | `>=4.9,<6` | 전처리/표 검출(`cv2`), 폴백 그리드 | Apache-2.0 (OpenCV) | 래퍼 패키지 및 번들 FFmpeg/제3자 구성요소 고지 확인 필요(headless 빌드) |

## 2. 선택적 의존성 (`extras`)

| extra | 패키지 | 용도 | 라이선스(요약) | 비고 / 확인 사항 |
| --- | --- | --- | --- | --- |
| `gui` | `PySide6` (`>=6.7`) | 데스크톱 GUI | LGPL-3.0 (또는 Qt 상용 라이선스) | PySide6/Shiboken6/Qt 런타임 동적 링크. 번들 배포 시 LGPL-3.0 전문 동봉, Qt 라이브러리 교체/재링크 가능성 보장, 수정 사항 고지 등 의무 확인 필요 |
| `ocr-tesseract` | `pytesseract` (`>=0.3.10`) | Tesseract OCR 어댑터(지연 import) | Apache-2.0 | Tesseract OCR 바이너리/언어 데이터(`*.traineddata`)는 별도 설치·배포되며 자체 라이선스(Apache-2.0 등) 확인 필요 |
| `ocr-paddle` | `paddleocr` (`>=2.7,<3`), `paddlepaddle` (`>=2.6,<3`) | PaddleOCR 어댑터(지연 import) | Apache-2.0 | 모델 가중치(`*.pdparams` 등)와 PaddlePaddle 런타임은 번들에 포함하지 않으며, 별도 다운로드/설치 시 각각의 라이선스와 모델 라이선스 확인 필요 |
| `ocr-docling` | (현재 선언된 패키지 없음) | 예약된 선택 extra | 해당 없음 | 향후 의존성 추가 시 이 표를 갱신해야 함 |

- `scripts/build_windows.py --target cli`는 `PySide6`, `shiboken6`을 명시적으로 제외합니다.
- `--target gui`/`both`는 `PySide6`를 포함하므로 LGPL-3.0 고지 및 소스/라이선스 동봉 요건을 반드시 검토해야 합니다.

## 3. 빌드/개발 도구 (런타임 의존성 아님)

| 도구 | 용도 | 라이선스(요약) | 비고 |
| --- | --- | --- | --- |
| `PyInstaller` (`>=6.0,<7`, 릴리스 워크플로에서만 설치) | Windows one-dir 슬림 번들 생성 | GPL-2.0-or-later with Bootloader Exception | 동결 실행 파일에 포함되는 부트로더에 적용. 예외 조항에 따라 독점/비공개 배포 가능하나 공식 라이선스 전문 확인 필요 |
| `pytest`, `ruff`, `mypy`, `types-PyYAML` | 테스트/린트/타입 검사(개발 전용) | 각 프로젝트 라이선스(MIT 등) | 번들에 포함되지 않으며 `build_windows.py`에서 제외 |

## 4. 번들에 포함되지 않는 항목

- OCR 모델 가중치(`*.pt`, `*.pth`, `*.onnx`, `*.bin`, `*.gguf`, `*.safetensors` 등)와 대용량 OCR SDK는
  `scripts/build_windows.py`의 `HEAVY_EXCLUDED_MODULES`로 제외되며, 저장소에도 커밋하지 않습니다(`.gitignore`).
- Tesseract 실행 파일/언어 데이터, PaddleOCR/PaddlePaddle 런타임, Docling 관련 패키지는 포함되지 않습니다.
- `PySide6`는 CLI 타깃에서 제외되며 GUI 타깃을 빌드할 때만 포함됩니다.

## 5. 외부 재배포 전 체크리스트

1. 실제 번들에 포함된 Python 패키지 목록과 버전을 고정하고, 각 패키지의 공식 라이선스 파일을 확인합니다.
   예: `python -m pip show <package>` 및 배포 아카이브 내 `LICENSE*`/`COPYING*`/`NOTICE*` 파일.
2. MIT/BSD/Apache-2.0 패키지의 저작권 고지와 라이선스 전문을 배포물(예: 설치 디렉터리의 `licenses/` 또는
   문서)에 동봉합니다. Apache-2.0 구성요소의 `NOTICE` 파일이 있으면 함께 포함합니다.
3. `PySide6`/Qt를 포함해 배포하는 경우 LGPL-3.0 전문, Qt 라이브러리의 동적 링크 상태, 교체 가능성 안내,
   필요한 경우 소스 제공/서면 제안을 준비합니다. 상용 라이선스 사용 여부도 검토합니다.
4. `pypdfium2`(PDFium), `numpy`(OpenBLAS 등), `opencv-python-headless`에 번들된 바이너리 구성요소의
   제3자 라이선스 고지를 확인합니다.
5. 생성한 `.zip`과 `.sha256` 체크섬을 함께 게시하고, 체크섬이 실제 아티팩트와 일치하는지 확인합니다.
6. 본 문서의 라이선스 요약은 템플릿이므로 배포 전 법무/라이선스 담당자의 최종 검토를 권장합니다.
