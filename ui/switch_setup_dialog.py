"""Switch Setup dialog for multi-board OSX-150 units.

The dialog edits rows only. Scanning goes through the connection manager
(owned by the main window) and saving through ``SwitchSetupWorkflow``; both
are injected so the dialog never talks to hardware or SQL directly.
"""

from __future__ import annotations

from dataclasses import replace

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from application.switch_setup_workflow import (
    BOARD_SERIAL_CHANGED,
    DECISION_BOARD_REPLACED,
    DECISION_CORRECTION,
    DECISION_SWITCH_REPLACED,
    SwitchSetupError,
    compare_scan,
    entries_from_scan,
)
from domain.switch_setup import (
    MAIN_SELECTOR_BOARD,
    SwitchRole,
    SwitchSetupEntry,
    apply_equal_layout,
    validate_switch_setup,
)

ROLE_NOT_USED = "Not used"
ROLE_CHANNEL_SERVING = SwitchRole.CHANNEL_SERVING.label
DECISION_LABELS = (
    (DECISION_BOARD_REPLACED, "Board replaced, same switch"),
    (DECISION_SWITCH_REPLACED, "Switch replaced (enter new serial)"),
    (DECISION_CORRECTION, "Correct setup"),
)

(
    COL_BOARD,
    COL_BOARD_SERIAL,
    COL_TYPE,
    COL_FIRMWARE,
    COL_ROLE,
    COL_SWITCH_SERIAL,
    COL_OUTPUT,
    COL_START,
    COL_END,
    COL_EXTRA,
    COL_ATTEST,
) = range(11)
HEADERS = (
    "Board",
    "Board serial",
    "Type",
    "Board fw",
    "Role",
    "Switch serial",
    "Selector output",
    "First channel",
    "Last channel",
    "Extra channels",
    "Attest unchanged",
)


def _optional_spin(maximum: int = 999) -> QSpinBox:
    """A spin box whose minimum (0) displays blank and means 'not set'."""
    spin = QSpinBox()
    spin.setRange(0, maximum)
    spin.setSpecialValueText(" ")
    return spin


def _spin_value(spin: QSpinBox):
    return spin.value() or None


class SwitchSetupDialog(QDialog):
    scan_requested = pyqtSignal()

    def __init__(self, state, *, save, copy_from=None, parent=None) -> None:
        super().__init__(parent)
        self.state = state
        self._save = save
        self._copy_from = copy_from
        self._scan_differences = []
        self._decision_boxes = {}
        self.result_record = None
        self.setWindowTitle("Switch Setup — %s" % state.main_board_serial)
        self.setMinimumWidth(1250)

        layout = QVBoxLayout(self)
        count = state.front_panel_channel_count
        self.summary = QLabel(
            "Unit %s · %s front-panel channels. b0 is the main selector that every "
            "channel passes through; each other switch serves one customer-channel range."
            % (state.main_board_serial, count if count is not None else "unknown")
        )
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.placeholder_label = QLabel()
        self.placeholder_label.setWordWrap(True)
        layout.addWidget(self.placeholder_label)
        if state.placeholder is not None:
            runs = state.placeholder.run_numbers
            self.placeholder_label.setText(
                "Current record: single switch %s with %s. Saving ends that record "
                "(\"Replaced by per-switch setup\"); its runs are kept unchanged. Tick "
                "\"Attest unchanged\" only for switches whose hardware was the same during "
                "those runs, and give the attestation reason below."
                % (
                    state.placeholder.switch_serial,
                    (
                        "no runs"
                        if not runs
                        else "%d run%s (run%s %s)"
                        % (
                            len(runs),
                            "" if len(runs) == 1 else "s",
                            "" if len(runs) == 1 else "s",
                            ", ".join(str(item) for item in runs),
                        )
                    ),
                )
            )
        else:
            self.placeholder_label.hide()

        self.differences_box = QWidget()
        self.differences_layout = QVBoxLayout(self.differences_box)
        self.differences_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.differences_box)
        self.differences_box.hide()

        self.table = QTableWidget(0, len(HEADERS))
        self.table.setHorizontalHeaderLabels(HEADERS)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnHidden(COL_ATTEST, state.placeholder is None)
        layout.addWidget(self.table)

        tools = QHBoxLayout()
        self.scan_button = QPushButton("Scan Boards")
        self.scan_button.clicked.connect(self._request_scan)
        tools.addWidget(self.scan_button)
        tools.addWidget(QLabel("Channels per switch:"))
        self.channels_per_switch = QSpinBox()
        self.channels_per_switch.setRange(1, 999)
        self.channels_per_switch.setValue(36)
        tools.addWidget(self.channels_per_switch)
        self.apply_layout_button = QPushButton("Apply Layout")
        self.apply_layout_button.setToolTip(
            "Fill outputs and contiguous ranges for channel-serving switches in board order."
        )
        self.apply_layout_button.clicked.connect(self._apply_layout)
        tools.addWidget(self.apply_layout_button)
        self.copy_button = QPushButton("Copy From Unit...")
        self.copy_button.setEnabled(copy_from is not None)
        self.copy_button.clicked.connect(self._copy_layout)
        tools.addWidget(self.copy_button)
        tools.addStretch(1)
        layout.addLayout(tools)

        self.scan_status = QLabel()
        self.scan_status.setWordWrap(True)
        layout.addWidget(self.scan_status)

        self.reason = QLineEdit()
        self.reason.setPlaceholderText(
            "Reason for change (required when a switch is replaced or a used setup is corrected)"
        )
        layout.addWidget(self.reason)
        self.attestation_reason = QLineEdit()
        self.attestation_reason.setPlaceholderText(
            "Attestation reason, e.g. hardware unchanged since the listed runs"
        )
        self.attestation_reason.setVisible(state.placeholder is not None)
        layout.addWidget(self.attestation_reason)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.save_button = QPushButton("Save")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self._save_clicked)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)

        self.set_entries(state.entries)
        if not state.entries:
            self.scan_status.setText("No saved setup. Scan the boards to begin.")

    # -- rows ------------------------------------------------------------

    def set_entries(self, entries) -> None:
        self.table.setRowCount(0)
        for entry in sorted(entries, key=lambda item: item.cli_board_number):
            self._add_row(entry)
        self.save_button.setEnabled(self.table.rowCount() > 0)

    def _add_row(self, entry: SwitchSetupEntry) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        board_item = QTableWidgetItem(entry.board_address)
        board_item.setData(Qt.UserRole, (entry.cli_board_number, entry.board_firmware))
        board_item.setFlags(board_item.flags() & ~Qt.ItemIsEditable)
        self.table.setItem(row, COL_BOARD, board_item)
        for column, text in (
            (COL_BOARD_SERIAL, entry.board_serial),
            (COL_TYPE, entry.board_type),
            (COL_FIRMWARE, (entry.board_firmware or {}).get("version") or ""),
        ):
            item = QTableWidgetItem(text or "")
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, column, item)
        if entry.cli_board_number == MAIN_SELECTOR_BOARD:
            role_item = QTableWidgetItem(SwitchRole.MAIN_SELECTOR.label)
            role_item.setFlags(role_item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(row, COL_ROLE, role_item)
        else:
            combo = QComboBox()
            combo.addItems((ROLE_CHANNEL_SERVING, ROLE_NOT_USED))
            combo.setCurrentText(
                ROLE_CHANNEL_SERVING
                if entry.role is SwitchRole.CHANNEL_SERVING
                else ROLE_NOT_USED
            )
            combo.currentTextChanged.connect(lambda _text, r=row: self._role_changed(r))
            self.table.setCellWidget(row, COL_ROLE, combo)
        serial = QLineEdit(entry.switch_serial)
        serial.setPlaceholderText("Physical switch serial")
        self.table.setCellWidget(row, COL_SWITCH_SERIAL, serial)
        for column, value in (
            (COL_OUTPUT, entry.selector_output),
            (COL_START, entry.channel_start),
            (COL_END, entry.channel_end),
        ):
            spin = _optional_spin()
            spin.setValue(int(value or 0))
            self.table.setCellWidget(row, column, spin)
        extra = QSpinBox()
        extra.setRange(-1, 999)
        extra.setSpecialValueText("Not set")
        extra.setValue(-1 if entry.extra_port_count is None else int(entry.extra_port_count))
        extra.setToolTip("Optional: local ports beyond this switch's customer range.")
        self.table.setCellWidget(row, COL_EXTRA, extra)
        attest = QCheckBox()
        self.table.setCellWidget(row, COL_ATTEST, attest)
        self._role_changed(row)

    def _row_role(self, row: int) -> SwitchRole | None:
        widget = self.table.cellWidget(row, COL_ROLE)
        if widget is None:
            return SwitchRole.MAIN_SELECTOR
        return SwitchRole.CHANNEL_SERVING if widget.currentText() == ROLE_CHANNEL_SERVING else None

    def _role_changed(self, row: int) -> None:
        serving = self._row_role(row) is SwitchRole.CHANNEL_SERVING
        for column in (COL_OUTPUT, COL_START, COL_END, COL_EXTRA, COL_ATTEST):
            widget = self.table.cellWidget(row, column)
            if widget is not None:
                widget.setEnabled(serving)
        serial = self.table.cellWidget(row, COL_SWITCH_SERIAL)
        if serial is not None:
            serial.setEnabled(self._row_role(row) is not None)

    def entries(self) -> list[SwitchSetupEntry]:
        """The included rows (b0 plus channel-serving), as setup entries."""
        rows = []
        for row in range(self.table.rowCount()):
            role = self._row_role(row)
            if role is None:
                continue
            board, firmware = self.table.item(row, COL_BOARD).data(Qt.UserRole)
            serving = role is SwitchRole.CHANNEL_SERVING
            extra = self.table.cellWidget(row, COL_EXTRA).value()
            rows.append(
                SwitchSetupEntry(
                    cli_board_number=int(board),
                    switch_serial=self.table.cellWidget(row, COL_SWITCH_SERIAL).text(),
                    role=role,
                    board_serial=self.table.item(row, COL_BOARD_SERIAL).text(),
                    board_type=self.table.item(row, COL_TYPE).text(),
                    selector_output=_spin_value(self.table.cellWidget(row, COL_OUTPUT)) if serving else None,
                    channel_start=_spin_value(self.table.cellWidget(row, COL_START)) if serving else None,
                    channel_end=_spin_value(self.table.cellWidget(row, COL_END)) if serving else None,
                    extra_port_count=(None if extra < 0 else extra) if serving else None,
                    board_firmware=firmware,
                )
            )
        return rows

    def _all_rows(self) -> list[SwitchSetupEntry]:
        """Every row including unused boards, for re-laying out the table."""
        included = {entry.cli_board_number: entry for entry in self.entries()}
        rows = []
        for row in range(self.table.rowCount()):
            board, firmware = self.table.item(row, COL_BOARD).data(Qt.UserRole)
            rows.append(
                included.get(int(board))
                or SwitchSetupEntry(
                    cli_board_number=int(board),
                    switch_serial=self.table.cellWidget(row, COL_SWITCH_SERIAL).text(),
                    role=SwitchRole.SINGLE,  # marker for "not used"
                    board_serial=self.table.item(row, COL_BOARD_SERIAL).text(),
                    board_type=self.table.item(row, COL_TYPE).text(),
                    board_firmware=firmware,
                )
            )
        return rows

    def attested_boards(self) -> dict:
        reason = self.attestation_reason.text().strip()
        result = {}
        if self.state.placeholder is None:
            return result
        for row in range(self.table.rowCount()):
            box = self.table.cellWidget(row, COL_ATTEST)
            if box is not None and box.isEnabled() and box.isChecked():
                board, _firmware = self.table.item(row, COL_BOARD).data(Qt.UserRole)
                result[int(board)] = reason
        return result

    # -- actions ---------------------------------------------------------

    def _apply_layout(self) -> None:
        rows = self._all_rows()
        laid_out = apply_equal_layout(rows, self.channels_per_switch.value())
        unused = {row.cli_board_number for row in rows if row.role is SwitchRole.SINGLE}
        self.set_entries(laid_out)
        for row in range(self.table.rowCount()):
            board, _firmware = self.table.item(row, COL_BOARD).data(Qt.UserRole)
            widget = self.table.cellWidget(row, COL_ROLE)
            if widget is not None and int(board) in unused:
                widget.setCurrentText(ROLE_NOT_USED)
        self._show_issues()

    def _copy_layout(self) -> None:
        serial, accepted = QInputDialog.getText(
            self, "Copy From Unit", "Main board serial of the unit to copy:"
        )
        if not accepted or not serial.strip():
            return
        try:
            copied = self._copy_from(serial.strip())
        except SwitchSetupError as error:
            QMessageBox.warning(self, "Copy From Unit", str(error))
            return
        current = {row.cli_board_number: row for row in self._all_rows()}
        merged = []
        for entry in copied:
            existing = current.pop(entry.cli_board_number, None)
            if existing is not None:
                entry = replace(
                    entry,
                    switch_serial=existing.switch_serial,
                    board_serial=existing.board_serial,
                    board_type=existing.board_type,
                    board_firmware=existing.board_firmware,
                )
            merged.append(entry)
        merged.extend(current.values())
        self.set_entries(merged)
        self.scan_status.setText(
            "Copied ranges, outputs and extra channels from %s. Enter or check each switch serial."
            % serial.strip()
        )

    def _request_scan(self) -> None:
        self.scan_button.setEnabled(False)
        self.scan_status.setText("Scanning boards...")
        self.scan_requested.emit()

    def apply_scan_result(self, result, error) -> None:
        """Merge a manager scan result into the table and show differences."""
        self.scan_button.setEnabled(True)
        if error is not None:
            self.scan_status.setText("Board scan failed: %s" % error)
            return
        try:
            rows = entries_from_scan(result, self._all_rows_for_scan())
        except SwitchSetupError as error:
            self.scan_status.setText(str(error))
            return
        # A first setup has nothing saved to compare against.
        self._scan_differences = (
            compare_scan(self.state.entries, result) if self.state.has_saved_setup else []
        )
        self.set_entries(rows)
        notes = ["Scanned %d board(s)." % len(rows)]
        for board, message in sorted(result.firmware_errors.items()):
            notes.append("b%d fw unavailable: %s" % (board, message))
        self.scan_status.setText(" ".join(notes))
        self._show_differences()

    def _all_rows_for_scan(self):
        rows = self._all_rows() if self.table.rowCount() else list(self.state.entries)
        return [row for row in rows if row.role is not SwitchRole.SINGLE] + [
            replace(row, role=SwitchRole.CHANNEL_SERVING)
            for row in rows
            if row.role is SwitchRole.SINGLE
        ]

    def _show_differences(self) -> None:
        while self.differences_layout.count():
            item = self.differences_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self._decision_boxes = {}
        if not self._scan_differences:
            self.differences_box.hide()
            return
        title = QLabel("<b>The scan differs from the saved setup:</b>")
        self.differences_layout.addWidget(title)
        for difference in self._scan_differences:
            line = QHBoxLayout()
            holder = QWidget()
            holder.setLayout(line)
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(QLabel(difference.describe()))
            if difference.kind == BOARD_SERIAL_CHANGED:
                combo = QComboBox()
                for value, label in DECISION_LABELS:
                    combo.addItem(label, value)
                self._decision_boxes[difference.cli_board_number] = combo
                line.addWidget(combo)
            line.addStretch(1)
            self.differences_layout.addWidget(holder)
        self.differences_box.show()

    def board_decisions(self) -> dict:
        return {board: combo.currentData() for board, combo in self._decision_boxes.items()}

    def _show_issues(self) -> bool:
        issues = validate_switch_setup(self.entries(), self.state.front_panel_channel_count)
        if issues:
            self.scan_status.setText("\n".join(issue.message for issue in issues))
        return not issues

    def _save_clicked(self) -> None:
        try:
            self.result_record = self._save(
                self.entries(),
                reason=self.reason.text(),
                board_decisions=self.board_decisions(),
                attestations=self.attested_boards(),
            )
        except SwitchSetupError as error:
            QMessageBox.warning(self, "Switch Setup", str(error))
            return
        self.accept()


__all__ = ["SwitchSetupDialog"]
