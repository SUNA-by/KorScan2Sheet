from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from korscan2sheet.adapters.registry import list_engines
from korscan2sheet.errors import AppError, ErrorCode
from korscan2sheet.events import ProgressEvent
from korscan2sheet.gui import worker as worker_module
from korscan2sheet.gui.worker import ConversionOutcome, ConversionRequest

__all__ = ["create_main_window", "main", "open_output_folder"]

_MAIN_WINDOW_CLASS: Any = None
_PYSIDE6_HINT = 'Install PySide6 optional GUI extra: pip install -e ".[gui]"'
_SUPPORTED_FILE_FILTER = (
    "Documents (*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp);;All Files (*)"
)


def create_main_window(parent: Any = None) -> Any:
    """Lazily build the PySide6 main window (raises E_ENGINE_MISSING without PySide6)."""
    worker_module.ensure_pyside6_available()
    window_cls = _load_main_window_class()
    return window_cls(parent)


def main(argv: Sequence[str] | None = None) -> int:
    """GUI entry point; reports E_ENGINE_MISSING and exits 4 when PySide6 is absent."""
    try:
        worker_module.ensure_pyside6_available()
        return _run_qt_app(argv)
    except AppError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False), file=sys.stderr)
        return int(exc.exit_code)


def open_output_folder(path: str | Path) -> None:
    """Open an output folder using the platform shell without shell=True."""
    target = Path(path)
    if not target.is_dir():
        raise AppError(
            ErrorCode.E_INPUT_NOT_FOUND,
            f"Output folder not found: {target.name}",
            hint="Run a conversion first or check the output folder path.",
            context={"output_dir": target.name},
        )
    try:
        if sys.platform == "win32":
            startfile = getattr(os, "startfile", None)
            if startfile is None:
                raise OSError("os.startfile is unavailable")
            startfile(str(target))
        elif sys.platform == "darwin":
            subprocess.run(["open", str(target)], check=False, shell=False)
        else:
            subprocess.run(["xdg-open", str(target)], check=False, shell=False)
    except OSError as exc:
        raise AppError(
            ErrorCode.E_ENGINE_RUNTIME,
            f"Failed to open output folder: {type(exc).__name__}",
            hint="Open the folder manually from your file manager.",
            context={"output_dir": target.name},
            cause=exc,
        ) from exc


def _run_qt_app(argv: Sequence[str] | None) -> int:
    try:
        from PySide6 import QtWidgets
    except Exception as exc:
        raise AppError(
            ErrorCode.E_ENGINE_MISSING,
            "PySide6 could not be imported",
            hint=_PYSIDE6_HINT,
            context={"dependency": "PySide6", "error": type(exc).__name__},
            cause=exc,
        ) from exc
    app = QtWidgets.QApplication.instance()
    if app is None:
        args = list(sys.argv if argv is None else argv)
        app = QtWidgets.QApplication(args or ["korscan2sheet-gui"])
    window = create_main_window()
    window.show()
    return int(app.exec())


def _load_main_window_class() -> Any:
    global _MAIN_WINDOW_CLASS
    if _MAIN_WINDOW_CLASS is not None:
        return _MAIN_WINDOW_CLASS
    worker_module.ensure_pyside6_available()
    try:
        from PySide6 import QtCore, QtWidgets
    except Exception as exc:
        raise AppError(
            ErrorCode.E_ENGINE_MISSING,
            "PySide6 could not be imported",
            hint=_PYSIDE6_HINT,
            context={"dependency": "PySide6", "error": type(exc).__name__},
            cause=exc,
        ) from exc

    class FileDropListWidget(QtWidgets.QListWidget):
        paths_dropped = QtCore.Signal(list)

        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.setAcceptDrops(True)
            self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
            self.setMinimumHeight(120)
            self.setToolTip("파일 또는 폴더를 드래그&드롭하세요")

        def dragEnterEvent(self, event: Any) -> None:
            mime = event.mimeData()
            if mime.hasUrls() and any(url.isLocalFile() for url in mime.urls()):
                event.acceptProposedAction()
            else:
                event.ignore()

        def dragMoveEvent(self, event: Any) -> None:
            mime = event.mimeData()
            if mime.hasUrls() and any(url.isLocalFile() for url in mime.urls()):
                event.acceptProposedAction()
            else:
                event.ignore()

        def dropEvent(self, event: Any) -> None:
            paths = [
                url.toLocalFile()
                for url in event.mimeData().urls()
                if url.isLocalFile() and url.toLocalFile()
            ]
            if paths:
                self.paths_dropped.emit(paths)
                event.acceptProposedAction()
            else:
                event.ignore()

    class MainWindow(QtWidgets.QMainWindow):
        def __init__(self, parent: Any = None) -> None:
            super().__init__(parent)
            self.setWindowTitle("KorScan2Sheet")
            self.resize(980, 780)
            self._worker: Any = None
            self._last_outcome: ConversionOutcome | None = None
            self._last_output_dir: Path | None = None
            self._build_ui()
            self._refresh_engines()
            self._refresh_doctor()

        def _build_ui(self) -> None:
            central = QtWidgets.QWidget(self)
            self.setCentralWidget(central)
            root_layout = QtWidgets.QVBoxLayout(central)
            tabs = QtWidgets.QTabWidget(central)
            root_layout.addWidget(tabs)

            convert_tab = QtWidgets.QWidget(tabs)
            tabs.addTab(convert_tab, "변환")
            convert_layout = QtWidgets.QVBoxLayout(convert_tab)

            input_group = QtWidgets.QGroupBox("입력 파일/폴더 (드래그&드롭)", convert_tab)
            input_layout = QtWidgets.QVBoxLayout(input_group)
            self.queue_list = FileDropListWidget(input_group)
            self.queue_list.paths_dropped.connect(self._on_paths_dropped)
            input_layout.addWidget(self.queue_list)
            input_buttons = QtWidgets.QHBoxLayout()
            self.add_files_button = QtWidgets.QPushButton("파일 선택", input_group)
            self.add_files_button.clicked.connect(self._add_files)
            self.add_folder_button = QtWidgets.QPushButton("폴더 선택", input_group)
            self.add_folder_button.clicked.connect(self._add_folder)
            self.remove_button = QtWidgets.QPushButton("선택 제거", input_group)
            self.remove_button.clicked.connect(self._remove_selected)
            self.clear_button = QtWidgets.QPushButton("목록 비우기", input_group)
            self.clear_button.clicked.connect(self._clear_queue)
            for button in (
                self.add_files_button,
                self.add_folder_button,
                self.remove_button,
                self.clear_button,
            ):
                input_buttons.addWidget(button)
            input_buttons.addStretch(1)
            input_layout.addLayout(input_buttons)
            convert_layout.addWidget(input_group)

            output_group = QtWidgets.QGroupBox("출력 폴더", convert_tab)
            output_layout = QtWidgets.QHBoxLayout(output_group)
            self.output_edit = QtWidgets.QLineEdit(output_group)
            self.output_edit.setPlaceholderText("변환 결과를 저장할 폴더 경로")
            self.browse_output_button = QtWidgets.QPushButton("찾아보기...", output_group)
            self.browse_output_button.clicked.connect(self._choose_output_dir)
            output_layout.addWidget(self.output_edit, 1)
            output_layout.addWidget(self.browse_output_button)
            convert_layout.addWidget(output_group)

            options_group = QtWidgets.QGroupBox("옵션", convert_tab)
            options_layout = QtWidgets.QGridLayout(options_group)
            options_layout.addWidget(QtWidgets.QLabel("출력 포맷", options_group), 0, 0)
            format_row = QtWidgets.QHBoxLayout()
            self.format_checks: dict[str, Any] = {}
            for fmt in worker_module.ALL_FORMATS:
                check = QtWidgets.QCheckBox(fmt, options_group)
                check.setChecked(fmt == "xlsx")
                self.format_checks[fmt] = check
                format_row.addWidget(check)
            format_row.addStretch(1)
            options_layout.addLayout(format_row, 0, 1)

            options_layout.addWidget(QtWidgets.QLabel("OCR 엔진", options_group), 1, 0)
            self.engine_combo = QtWidgets.QComboBox(options_group)
            options_layout.addWidget(self.engine_combo, 1, 1)

            options_layout.addWidget(QtWidgets.QLabel("전처리 프리셋", options_group), 2, 0)
            self.preprocess_combo = QtWidgets.QComboBox(options_group)
            self.preprocess_combo.addItems(["none", "fast", "scan_clean", "heavy_stamp"])
            self.preprocess_combo.setCurrentText("scan_clean")
            options_layout.addWidget(self.preprocess_combo, 2, 1)

            options_layout.addWidget(QtWidgets.QLabel("세부 옵션", options_group), 3, 0)
            toggle_row = QtWidgets.QHBoxLayout()
            self.suppress_stamp_check = QtWidgets.QCheckBox("--suppress-stamp", options_group)
            self.strict_check = QtWidgets.QCheckBox("--strict", options_group)
            self.preserve_raw_check = QtWidgets.QCheckBox("--preserve-raw", options_group)
            self.safe_formulas_check = QtWidgets.QCheckBox("--safe-formulas", options_group)
            self.safe_formulas_check.setChecked(True)
            for check in (
                self.suppress_stamp_check,
                self.strict_check,
                self.preserve_raw_check,
                self.safe_formulas_check,
            ):
                toggle_row.addWidget(check)
            toggle_row.addStretch(1)
            options_layout.addLayout(toggle_row, 3, 1)
            convert_layout.addWidget(options_group)

            progress_row = QtWidgets.QHBoxLayout()
            self.progress_bar = QtWidgets.QProgressBar(convert_tab)
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
            self.status_label = QtWidgets.QLabel("대기 중", convert_tab)
            progress_row.addWidget(self.progress_bar, 1)
            progress_row.addWidget(self.status_label)
            convert_layout.addLayout(progress_row)

            action_row = QtWidgets.QHBoxLayout()
            self.start_button = QtWidgets.QPushButton("변환 시작", convert_tab)
            self.start_button.clicked.connect(self._start_conversion)
            self.cancel_button = QtWidgets.QPushButton("취소", convert_tab)
            self.cancel_button.setEnabled(False)
            self.cancel_button.clicked.connect(self._cancel_conversion)
            self.open_output_button = QtWidgets.QPushButton("출력 폴더 열기", convert_tab)
            self.open_output_button.setEnabled(False)
            self.open_output_button.clicked.connect(self._open_output_folder)
            action_row.addWidget(self.start_button)
            action_row.addWidget(self.cancel_button)
            action_row.addStretch(1)
            action_row.addWidget(self.open_output_button)
            convert_layout.addLayout(action_row)

            log_group = QtWidgets.QGroupBox("실시간 로그", convert_tab)
            log_layout = QtWidgets.QVBoxLayout(log_group)
            self.log_view = QtWidgets.QPlainTextEdit(log_group)
            self.log_view.setReadOnly(True)
            self.log_view.setMaximumBlockCount(2000)
            log_layout.addWidget(self.log_view)
            convert_layout.addWidget(log_group, 1)

            doctor_tab = QtWidgets.QWidget(tabs)
            tabs.addTab(doctor_tab, "환경 점검 (doctor)")
            doctor_layout = QtWidgets.QVBoxLayout(doctor_tab)
            doctor_buttons = QtWidgets.QHBoxLayout()
            self.refresh_doctor_button = QtWidgets.QPushButton("새로고침", doctor_tab)
            self.refresh_doctor_button.clicked.connect(self._refresh_doctor)
            doctor_buttons.addWidget(self.refresh_doctor_button)
            doctor_buttons.addStretch(1)
            doctor_layout.addLayout(doctor_buttons)
            self.doctor_view = QtWidgets.QPlainTextEdit(doctor_tab)
            self.doctor_view.setReadOnly(True)
            doctor_layout.addWidget(self.doctor_view, 1)

        def _append_log(self, message: str) -> None:
            timestamp = datetime.now().strftime("%H:%M:%S")
            self.log_view.appendPlainText(f"[{timestamp}] {message}")

        def _add_paths(self, paths: Sequence[str]) -> None:
            existing = {
                self.queue_list.item(index).text() for index in range(self.queue_list.count())
            }
            added = 0
            for raw_path in paths:
                text = str(raw_path).strip()
                if not text or text in existing:
                    continue
                self.queue_list.addItem(text)
                existing.add(text)
                added += 1
            if added:
                self._append_log(f"입력 {added}건을 대기열에 추가했습니다.")

        def _on_paths_dropped(self, paths: Any) -> None:
            self._add_paths([str(path) for path in paths])

        def _add_files(self, _checked: bool = False) -> None:
            files, _selected_filter = QtWidgets.QFileDialog.getOpenFileNames(
                self,
                "입력 파일 선택",
                "",
                _SUPPORTED_FILE_FILTER,
            )
            if files:
                self._add_paths(files)

        def _add_folder(self, _checked: bool = False) -> None:
            folder = QtWidgets.QFileDialog.getExistingDirectory(self, "입력 폴더 선택", "")
            if folder:
                self._add_paths([folder])

        def _remove_selected(self, _checked: bool = False) -> None:
            for item in list(self.queue_list.selectedItems()):
                self.queue_list.takeItem(self.queue_list.row(item))

        def _clear_queue(self, _checked: bool = False) -> None:
            self.queue_list.clear()

        def _choose_output_dir(self, _checked: bool = False) -> None:
            start_dir = self.output_edit.text().strip() or str(Path.home())
            folder = QtWidgets.QFileDialog.getExistingDirectory(
                self,
                "출력 폴더 선택",
                start_dir,
            )
            if folder:
                self.output_edit.setText(folder)

        def _refresh_engines(self) -> None:
            previous = self.engine_combo.currentData()
            self.engine_combo.clear()
            try:
                diagnostics = list_engines()
            except Exception as exc:
                diagnostics = []
                self._append_log(f"엔진 진단 실패: {type(exc).__name__}: {exc}")
            for diagnostic in diagnostics:
                status = "사용 가능" if diagnostic.available else f"미사용: {diagnostic.reason}"
                self.engine_combo.addItem(f"{diagnostic.name} ({status})", diagnostic.name)
            if not diagnostics:
                self.engine_combo.addItem("mock", "mock")
            if isinstance(previous, str):
                index = self.engine_combo.findData(previous)
                if index >= 0:
                    self.engine_combo.setCurrentIndex(index)
                    return
            mock_index = self.engine_combo.findData("mock")
            if mock_index >= 0:
                self.engine_combo.setCurrentIndex(mock_index)

        def _refresh_doctor(self, _checked: bool = False) -> None:
            try:
                report = worker_module.collect_doctor_report()
                text = json.dumps(report, ensure_ascii=False, indent=2)
            except Exception as exc:
                text = f"환경 점검 실패: {type(exc).__name__}: {exc}"
            self.doctor_view.setPlainText(text)

        def _selected_sources(self) -> list[Path]:
            return [
                Path(self.queue_list.item(index).text()) for index in range(self.queue_list.count())
            ]

        def _selected_formats(self) -> tuple[str, ...]:
            return tuple(
                fmt for fmt in worker_module.ALL_FORMATS if self.format_checks[fmt].isChecked()
            )

        def _start_conversion(self, _checked: bool = False) -> None:
            if self._worker is not None and self._worker.isRunning():
                self._append_log("이미 변환이 실행 중입니다.")
                return
            sources = self._selected_sources()
            if not sources:
                self._append_log("대기열이 비어 있습니다. 파일 또는 폴더를 추가하세요.")
                QtWidgets.QMessageBox.warning(
                    self, "입력 없음", "변환할 파일이나 폴더를 추가하세요."
                )
                return
            output_text = self.output_edit.text().strip()
            if not output_text:
                self._append_log("출력 폴더를 지정하세요.")
                QtWidgets.QMessageBox.warning(self, "출력 폴더 없음", "출력 폴더를 선택하세요.")
                return
            formats = self._selected_formats()
            if not formats:
                self._append_log("출력 포맷을 하나 이상 선택하세요.")
                QtWidgets.QMessageBox.warning(
                    self,
                    "출력 포맷 없음",
                    "출력 포맷을 하나 이상 선택하세요.",
                )
                return
            engine_data = self.engine_combo.currentData()
            engine = (
                str(engine_data)
                if isinstance(engine_data, str) and engine_data
                else (self.engine_combo.currentText().strip() or "mock")
            )
            request = ConversionRequest(
                sources=tuple(sources),
                output_dir=Path(output_text),
                formats=formats,
                engine=engine,
                preprocess=self.preprocess_combo.currentText(),
                suppress_stamp=self.suppress_stamp_check.isChecked(),
                strict=self.strict_check.isChecked(),
                preserve_raw=self.preserve_raw_check.isChecked(),
                safe_formulas=self.safe_formulas_check.isChecked(),
            )
            self._last_outcome = None
            self._last_output_dir = None
            self.progress_bar.setValue(0)
            self.status_label.setText("실행 중")
            self.start_button.setEnabled(False)
            self.cancel_button.setEnabled(True)
            self.open_output_button.setEnabled(False)
            self._append_log(
                f"변환 시작: 입력 {len(sources)}건, 엔진 {engine}, 포맷 {','.join(formats)}"
            )
            try:
                worker = worker_module.create_qt_worker(
                    request,
                    progress_callback=self._on_progress,
                    completed_callback=self._on_completed,
                    parent=self,
                )
            except AppError as exc:
                self.start_button.setEnabled(True)
                self.cancel_button.setEnabled(False)
                self.status_label.setText("시작 실패")
                self._append_log(f"워커 생성 실패 [{exc.code.value}]: {exc.message}")
                QtWidgets.QMessageBox.warning(self, "실행 실패", str(exc))
                return
            self._worker = worker
            worker.start()

        def _on_progress(self, event: ProgressEvent) -> None:
            percent = max(0, min(100, int(round(float(event.percent)))))
            self.progress_bar.setValue(percent)
            self.status_label.setText(f"{event.stage.value} ({percent}%)")
            page_info = ""
            if event.page_index is not None:
                total = f"/{event.page_count}" if event.page_count is not None else ""
                page_info = f" page {event.page_index + 1}{total}"
            message = f"[{event.stage.value}] {event.percent:.1f}%{page_info} {event.message}"
            self._append_log(message.rstrip())

        def _on_completed(self, outcome: ConversionOutcome) -> None:
            self._last_outcome = outcome
            self.start_button.setEnabled(True)
            self.cancel_button.setEnabled(False)
            for path in outcome.outputs:
                self._append_log(f"출력: {path}")
            if outcome.ok:
                self.progress_bar.setValue(100)
                self.status_label.setText("완료")
                self._append_log(f"완료: {outcome.message} (경고 {outcome.warnings}건)")
                output_dir = Path(self.output_edit.text().strip())
                self._last_output_dir = output_dir
                self.open_output_button.setEnabled(output_dir.is_dir())
                return
            if outcome.status == "cancelled":
                self.status_label.setText("취소됨")
                self._append_log(
                    f"취소됨 [{outcome.error_code or 'E_CANCELLED'}]: {outcome.message}"
                )
                return
            error_code = outcome.error_code or "UNKNOWN"
            self.status_label.setText("실패")
            self._append_log(f"실패 [{error_code}] exit {outcome.exit_code}: {outcome.message}")
            if outcome.error is not None and outcome.error.hint:
                self._append_log(f"힌트: {outcome.error.hint}")
            QtWidgets.QMessageBox.warning(
                self,
                "변환 실패",
                f"[{error_code}] {outcome.message}",
            )

        def _cancel_conversion(self, _checked: bool = False) -> None:
            if self._worker is None or not self._worker.isRunning():
                self._append_log("취소할 작업이 없습니다.")
                return
            self._worker.cancel()
            self.cancel_button.setEnabled(False)
            self.status_label.setText("취소 요청 중...")
            self._append_log("취소를 요청했습니다.")

        def _open_output_folder(self, _checked: bool = False) -> None:
            if self._last_output_dir is None:
                self._append_log("열 출력 폴더가 없습니다.")
                return
            try:
                open_output_folder(self._last_output_dir)
            except AppError as exc:
                self._append_log(f"출력 폴더 열기 실패 [{exc.code.value}]: {exc.message}")
                QtWidgets.QMessageBox.warning(self, "폴더 열기 실패", str(exc))

        def closeEvent(self, event: Any) -> None:
            if self._worker is not None and self._worker.isRunning():
                self._worker.cancel()
                self._worker.wait(3000)
            super().closeEvent(event)

    _MAIN_WINDOW_CLASS = MainWindow
    return MainWindow


if __name__ == "__main__":
    raise SystemExit(main())
