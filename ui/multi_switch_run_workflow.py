"""Run start for multi-board OSX-150 units: setup confirmation and per-switch bands.

Replaces the single-switch band/firmware gates when the unit has a saved
Switch Setup (an active main selector). Band evidence is read per MEMSx
board in the background; one dialog then confirms default-only switches and
lets the operator select a band for switches whose band could not be read.
"""

from __future__ import annotations

from uuid import uuid4

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QLabel,
    QMessageBox,
    QVBoxLayout,
)

from domain.database_records import SWITCH_ROLE_CHANNEL_SERVING, SWITCH_ROLE_MAIN_SELECTOR
from domain.multi_switch_run import (
    SwitchBandReading,
    band_expectations,
    boards_for_channels,
    build_run_switch_specs,
    continuation_conflicts,
    resolve_switch_band,
    run_band_summary,
)
from domain.switch_band import BandVerificationError


class MultiSwitchSetup:
    """The active setup of a multi-switch unit, loaded once per start attempt."""

    def __init__(self, unit, assignments, switch_serials):
        self.unit = unit
        self.assignments = tuple(assignments)
        self.switch_serials = dict(switch_serials)

    @property
    def main_selector(self):
        return next(
            item for item in self.assignments if item.switch_role == SWITCH_ROLE_MAIN_SELECTOR
        )

    def serving(self, board: int):
        return next(
            item
            for item in self.assignments
            if item.switch_role == SWITCH_ROLE_CHANNEL_SERVING
            and int(item.cli_board_number) == int(board)
        )

    def serial(self, assignment) -> str:
        return self.switch_serials.get(assignment.assignment_id, "")


class MultiSwitchBandDialog(QDialog):
    """One confirmation for every switch serving the planned channels."""

    def __init__(self, setup: MultiSwitchSetup, boards, readings, default_band: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Confirm switch bands")
        self._readings = readings
        self._manual = {}
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Unit %s: confirm each switch's operating band for this run. Switches may "
            "differ; the run records each switch's band." % setup.unit.main_board_serial
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        grid = QGridLayout()
        for column, title in enumerate(("Switch", "Channels", "Band evidence", "Run band")):
            grid.addWidget(QLabel("<b>%s</b>" % title), 0, column)
        needs_confirmation = False
        for row, board in enumerate(boards, start=1):
            assignment = setup.serving(board)
            reading = readings.get(board) or SwitchBandReading(board, error="not read")
            grid.addWidget(QLabel("b%d · %s" % (board, setup.serial(assignment))), row, 0)
            grid.addWidget(
                QLabel("%d-%d" % (assignment.channel_start, assignment.channel_end)), row, 1
            )
            grid.addWidget(QLabel(reading.describe()), row, 2)
            if reading.unavailable:
                combo = QComboBox()
                combo.addItems(["O band", "C band"])
                combo.setCurrentText(default_band if default_band in ("O band", "C band") else "O band")
                self._manual[board] = combo
                grid.addWidget(combo, row, 3)
            else:
                needs_confirmation = needs_confirmation or reading.needs_confirmation
                grid.addWidget(QLabel(reading.detected_band or ""), row, 3)
        layout.addLayout(grid)
        self.boot_confirmation = QCheckBox(
            "The switches showing only a boot default were restarted with that default, "
            "and the default has not changed since boot."
        )
        self.boot_confirmation.setVisible(needs_confirmation)
        layout.addWidget(self.boot_confirmation)
        self.manual_confirmation = QCheckBox(
            "I confirm the selected band for each switch whose band could not be read "
            "(recorded as operator-selected)."
        )
        self.manual_confirmation.setVisible(bool(self._manual))
        layout.addWidget(self.manual_confirmation)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept_if_confirmed)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._boards = tuple(boards)

    def _accept_if_confirmed(self):
        if self.boot_confirmation.isVisible() and not self.boot_confirmation.isChecked():
            QMessageBox.information(self, "Confirm switch bands", "Confirm the boot defaults first.")
            return
        if self.manual_confirmation.isVisible() and not self.manual_confirmation.isChecked():
            QMessageBox.information(self, "Confirm switch bands", "Confirm the selected bands first.")
            return
        self.accept()

    def bands(self) -> dict:
        """board -> (run_band, source) for every listed switch."""
        result = {}
        for board in self._boards:
            manual = self._manual.get(board)
            settled = resolve_switch_band(
                self._readings.get(board),
                confirmed=self.boot_confirmation.isChecked(),
                manual_band=manual.currentText() if manual is not None else None,
            )
            if settled is not None:
                result[board] = settled
        return result


class MultiSwitchRunWorkflowMixin:
    def _init_multi_switch_run_workflow(self):
        self._multi_switch_confirmed_key = None
        self._multi_switch_pending_start = None
        self._multi_switch_band_op = ""
        self._multi_switch_readings = None
        self._multi_switch_band_fresh = False
        self._multi_switch_run_switches = ()
        self._multi_switch_expectations = ()
        self._multi_switch_active_run = False
        self._multi_switch_prepared_new_run = None
        self.hardware_connection_manager.switch_board_bands_finished.connect(
            self._switch_board_bands_finished
        )

    # -- setup detection ---------------------------------------------------

    def _multi_switch_connection_key(self):
        from application.hardware_connection import HardwareCapability

        try:
            snapshot = self.hardware_connection_manager.snapshot(HardwareCapability.OPTICAL_SWITCH)
        except Exception:
            return None
        if not snapshot.connected:
            return None
        info = snapshot.device_info
        return (info.model, info.serial_number, info.resource_address)

    def _multi_switch_setup_for_start(self):
        """The unit's active multi-switch setup, or None for single-switch units."""
        if self.database_workflow is None:
            return None
        serial = self.hardware_main_board_serial.text().strip()
        if not serial:
            return None
        repositories = self.database_workflow.repositories
        active_for_unit = getattr(repositories, "active_for_unit", None)
        if active_for_unit is None:
            return None
        try:
            unit = repositories.get_by_main_board_serial(serial)
            if unit is None:
                return None
            assignments = active_for_unit(unit.unit_id)
            if not any(item.switch_role == SWITCH_ROLE_MAIN_SELECTOR for item in assignments):
                return None
            serials = {}
            for item in assignments:
                switch = repositories.get_switch(item.switch_id)
                serials[item.assignment_id] = switch.switch_serial if switch else ""
        except Exception:
            return None
        return MultiSwitchSetup(unit, assignments, serials)

    # -- start gate --------------------------------------------------------

    def _multi_switch_start_gate(self, channels, retest, setup: MultiSwitchSetup) -> bool:
        """Return True once fresh per-switch band readings exist for this start."""
        if self._multi_switch_band_fresh:
            return True
        if self.hardware_run_active:
            return False
        key = self._multi_switch_connection_key()
        if key is None or key != self._multi_switch_confirmed_key:
            box = QMessageBox(self)
            box.setWindowTitle("Switch setup")
            box.setText("Is the switch setup of unit %s unchanged?" % setup.unit.main_board_serial)
            box.setInformativeText(
                "%d switches are recorded (main selector %s). A board scan cannot prove "
                "that the physical switches are unchanged."
                % (len(setup.assignments), setup.serial(setup.main_selector))
            )
            unchanged = box.addButton("Unchanged", QMessageBox.AcceptRole)
            edit = box.addButton("Edit...", QMessageBox.ActionRole)
            box.addButton(QMessageBox.Cancel)
            box.exec_()
            if box.clickedButton() is edit:
                self._cancel_hardware_start_intent()
                self.show_switch_setup()
                return False
            if box.clickedButton() is not unchanged:
                self._cancel_hardware_start_intent()
                return False
            self._multi_switch_confirmed_key = key
        planned = None if retest else channels
        boards = boards_for_channels(setup.assignments, planned)
        self._multi_switch_pending_start = (channels, retest, tuple(boards))
        operation_id = uuid4().hex
        self._multi_switch_band_op = operation_id
        self.statusBar().showMessage("Reading switch bands...")
        try:
            self.hardware_connection_manager.request_switch_board_bands(operation_id, boards)
        except Exception as error:
            self._switch_board_bands_finished(operation_id, None, error)
        return False

    def _switch_board_bands_finished(self, operation_id, result, error):
        if operation_id != self._multi_switch_band_op or self._multi_switch_pending_start is None:
            return
        channels, retest, boards = self._multi_switch_pending_start
        self._multi_switch_pending_start = None
        self._multi_switch_band_op = ""
        readings = {}
        for board in boards:
            value = None if error is not None else (result or {}).get(board)
            if error is not None:
                readings[board] = SwitchBandReading(board, error=str(error))
            elif isinstance(value, Exception) or value is None:
                readings[board] = SwitchBandReading(board, error=str(value or "no reply"))
            else:
                readings[board] = SwitchBandReading(board, state=value)
        self._multi_switch_readings = readings
        self._multi_switch_band_fresh = True
        QTimer.singleShot(0, lambda: self.start_hardware(channels, retest))

    def _multi_switch_consume_readings(self):
        self._multi_switch_band_fresh = False
        readings, self._multi_switch_readings = self._multi_switch_readings or {}, None
        return readings

    # -- run preparation -----------------------------------------------------

    def _prepare_multi_switch_run(self, run_mode, retest, channels, setup: MultiSwitchSetup):
        """Return (run_mode, retest), or None to cancel; sets the run's switch snapshots."""
        readings = self._multi_switch_consume_readings()
        self._active_band_readback = False
        prepared = getattr(self, "_multi_switch_prepared_new_run", None)
        self._multi_switch_prepared_new_run = None
        if prepared is not None:
            # Re-entry after a continuation was converted to a new run.
            self._multi_switch_run_switches, self._multi_switch_expectations = prepared
            self._apply_multi_switch_evidence()
            return run_mode, retest
        self._multi_switch_run_switches = ()
        self._multi_switch_expectations = ()
        boards = sorted(readings)
        dialog = MultiSwitchBandDialog(
            setup, boards, readings, self.hardware_operating_band.currentText(), self
        )
        if dialog.exec_() != QDialog.Accepted:
            self._cancel_hardware_start_intent()
            return None
        bands = dialog.bands()
        if set(bands) != set(boards):
            self._cancel_hardware_start_intent()
            return None
        continuing = (run_mode == "continue" or retest) and self.database_run_context is not None
        if continuing:
            previous = tuple(getattr(self.database_run_context, "run_switches", ()) or ())
            conflicts = (
                ["This run was recorded before the unit's switch setup existed."]
                if not previous
                else continuation_conflicts(previous, setup.assignments, bands)
            )
            if conflicts:
                answer = QMessageBox.question(
                    self,
                    "Start a new run",
                    "This run cannot be continued:\n\n%s\n\nStart a new run instead?"
                    % "\n".join(conflicts),
                    QMessageBox.Yes | QMessageBox.Cancel,
                    QMessageBox.Cancel,
                )
                if answer != QMessageBox.Yes:
                    self._cancel_hardware_start_intent()
                    return None
                run_mode, retest = "new", False
            else:
                self._multi_switch_run_switches = previous
                self._multi_switch_expectations = band_expectations(previous)
        if not self._multi_switch_run_switches:
            specs = build_run_switch_specs(
                setup.assignments,
                setup.switch_serials,
                bands,
                readings,
                self._operator_initials(),
            )
            self._multi_switch_run_switches = specs
            self._multi_switch_expectations = band_expectations(specs)
        self._apply_multi_switch_evidence()
        return run_mode, retest

    def _apply_multi_switch_evidence(self) -> None:
        summary = run_band_summary(self._multi_switch_run_switches)
        self._run_band_evidence = {
            "source": "per_switch",
            "run_band": summary,
            "switches": {
                "b%d" % item.cli_board_number: item.run_band
                for item in self._multi_switch_run_switches
                if item.run_band is not None
            },
        }
        if summary in ("O band", "C band"):
            self.hardware_operating_band.setCurrentText(summary)
        self._multi_switch_active_run = True

    def _multi_switch_operating_band(self) -> str:
        return run_band_summary(self._multi_switch_run_switches)

    def _multi_switch_band_failed(self, error: BandVerificationError) -> None:
        QMessageBox.warning(
            self,
            "Switch band check failed",
            "This reading was not saved. The run requires %s, but %s.\n\n%s\n\n"
            "Acquisition has stopped. Previously accepted measurements remain saved. "
            "Return the switch to its run band (band changes on multi-switch units are "
            "made outside Light Workbench), then select Start Run to continue, or start "
            "a new run."
            % (
                error.expected,
                ("it reports %s" % error.actual) if error.actual else "its band could not be read",
                error.detail or "",
            ),
        )


__all__ = ["MultiSwitchBandDialog", "MultiSwitchRunWorkflowMixin", "MultiSwitchSetup"]
