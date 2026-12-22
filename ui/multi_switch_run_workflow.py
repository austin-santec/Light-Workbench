"""Run start for multi-board OSX-150 units: setup confirmation and per-switch bands.

Replaces the single-switch band/firmware gates when the unit has a saved
Switch Setup (an active main selector). Band evidence is read per MEMSx
board in the background; one dialog then confirms default-only switches and
lets the operator select a band for switches whose band could not be read.
"""

from __future__ import annotations

from dataclasses import replace
from uuid import uuid4

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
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
    switch_extra_targets,
)
from domain.support_events import SupportEventCategory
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


class SwitchExtraSelectionDialog(QDialog):
    """Pick the channel-serving switches whose extra ports to probe (section 9)."""

    def __init__(self, setup: MultiSwitchSetup, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Extra channels: choose switches")
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Each selected switch is routed with its selector output, then probed from "
            "the first local port above its customer channels. Readings are provisional "
            "until you write them; choose No More Physical Ports to move to the next switch."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self._boxes = {}
        for item in setup.assignments:
            if item.switch_role != SWITCH_ROLE_CHANNEL_SERVING:
                continue
            known = (
                "%d recorded" % item.extra_port_count
                if item.extra_port_count is not None
                else "not recorded"
            )
            box = QCheckBox(
                "b%d · %s · channels %d-%d · selector output %d · extra channels %s"
                % (
                    item.cli_board_number,
                    setup.serial(item),
                    item.channel_start,
                    item.channel_end,
                    item.selector_output,
                    known,
                )
            )
            self._boxes[int(item.cli_board_number)] = box
            layout.addWidget(box)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept_if_selected)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _accept_if_selected(self):
        if not self.boards():
            QMessageBox.information(self, self.windowTitle(), "Select at least one switch.")
            return
        self.accept()

    def boards(self) -> tuple:
        return tuple(sorted(board for board, box in self._boxes.items() if box.isChecked()))


class SwitchExtrasDialog(QDialog):
    """Read-only list of a multi-switch run's extra-port readings, per switch."""

    def __init__(self, context, wavelengths, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Switch extras - Run %d" % context.run.run_number)
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        boards = {item.run_switch_id: item for item in context.run_switches}
        rows = sorted(
            context.snapshot.switch_extras,
            key=lambda item: (boards[item.run_switch_id].cli_board_number, item.local_port),
        )
        if not rows:
            layout.addWidget(QLabel("No extra-port readings are recorded for this run."))
        self.table = QTableWidget(len(rows), 5)
        self.table.setHorizontalHeaderLabels(
            ["Switch", "Local port", "%d nm (dB)" % wavelengths[0],
             "%d nm (dB)" % wavelengths[1], "Attempt"]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        for row, item in enumerate(rows):
            switch = boards[item.run_switch_id]
            values = (
                "b%d · %s" % (switch.cli_board_number, switch.switch_serial),
                str(item.local_port),
                "%.2f" % float(item.wavelength_1_il_db),
                "%.2f" % float(item.wavelength_2_il_db),
                str(item.attempt_number),
            )
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.table)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class SwitchReplacementsDialog(QDialog):
    """Record replacements and spares per channel-serving switch (Stage 3b).

    Each switch is analysed in its own local ports: a failing channel can only
    move to an extra port of the same switch (D17), and one spare is
    suggested per switch (D18). The remap itself is done outside Light
    Workbench (D16); ticking a row records what was done.
    """

    def __init__(self, results, run_number, default_operator="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Switch replacements - Run %d" % run_number)
        self.setMinimumWidth(720)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            "Remap the switch outside Light Workbench first, then tick what was "
            "done. Channels are customer channels; ports are that switch's local ports."
        ))
        self._sections = []
        for run_switch, routing, projection in results:
            self._sections.append(self._add_section(layout, run_switch, routing, projection))
        if not results:
            layout.addWidget(QLabel("No installed channel-serving switch was used by this run."))
        form = QGridLayout()
        form.addWidget(QLabel("Operator:"), 0, 0)
        self.operator_edit = QLineEdit(default_operator or "")
        form.addWidget(self.operator_edit, 0, 1)
        form.addWidget(QLabel("Reason:"), 1, 0)
        self.reason_edit = QLineEdit("Recommended replacement")
        form.addWidget(self.reason_edit, 1, 1)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _add_section(self, layout, run_switch, routing, projection):
        start = int(run_switch.channel_start)
        offset = start - 1
        result = projection.analysis_result
        layout.addWidget(QLabel(
            "<b>b%d · %s</b> - channels %d-%d - %s"
            % (run_switch.cli_board_number, run_switch.switch_serial, start,
               int(run_switch.channel_end), result.get("status", ""))
        ))
        history = [
            "ch %d: %d \u2192 %d" % (item.logical_channel, item.previous_physical_port,
                                     item.replacement_physical_port)
            for item in routing.replacement_history
        ]
        recorded = []
        if history:
            recorded.append("Recorded: " + ", ".join(history))
        if routing.active_spares:
            recorded.append("Spare: " + ", ".join(str(port) for port in routing.active_spares))
        if recorded:
            layout.addWidget(QLabel("; ".join(recorded)))
        recommendations = list(result.get("recommendations", ()))
        table = QTableWidget(len(recommendations), 6)
        table.setHorizontalHeaderLabels(
            ["Record", "Channel", "Current local", "Replacement local",
             "Current worst (dB)", "Replacement worst (dB)"]
        )
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        rows = []
        for row, item in enumerate(recommendations):
            check = QTableWidgetItem()
            check.setCheckState(Qt.Unchecked)
            check.setFlags(check.flags() | Qt.ItemIsUserCheckable)
            table.setItem(row, 0, check)
            values = (
                str(int(item["logical_channel"]) + offset),
                str(item["current_physical_port"]),
                str(item["candidate_physical_port"]),
                "%.2f" % float(item.get("current_worst_loss_db", 0.0)),
                "%.2f" % float(item.get("candidate_worst_loss_db", 0.0)),
            )
            for column, value in enumerate(values, start=1):
                table.setItem(row, column, QTableWidgetItem(value))
            rows.append((check, int(item["logical_channel"]) + offset,
                         int(item["current_physical_port"]), int(item["candidate_physical_port"])))
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        if recommendations:
            layout.addWidget(table)
        else:
            layout.addWidget(QLabel("No worthwhile replacement for this switch."))
        spare_box = None
        spares = list(result.get("bottom_spares", ()))
        if spares and not routing.active_spares:
            port = int(spares[0]["physical_port"])
            spare_box = QCheckBox("Designate local port %d as this switch's spare" % port)
            spare_box.setProperty("spare_port", port)
            layout.addWidget(spare_box)
        return run_switch, routing, rows, spare_box

    def _accept_if_valid(self):
        if not self.operator_edit.text().strip() or not self.reason_edit.text().strip():
            QMessageBox.warning(self, "Switch replacements", "Enter an operator and a reason.")
            return
        self.accept()

    def selections(self):
        """``(run_switch, routing, replacement requests, spare ports)`` per ticked switch."""

        from application.replacement_persistence_workflow import ReplacementChangeRequest

        operator = self.operator_edit.text().strip()
        reason = self.reason_edit.text().strip()
        chosen = []
        for run_switch, routing, rows, spare_box in self._sections:
            requests = [
                ReplacementChangeRequest(
                    logical_channel=channel,
                    replacement_physical_port=candidate,
                    reason=reason,
                    replaced_by=operator,
                    expected_previous_physical_port=current,
                )
                for check, channel, current, candidate in rows
                if check.checkState() == Qt.Checked
            ]
            spares = (
                [int(spare_box.property("spare_port"))]
                if spare_box is not None and spare_box.isChecked()
                else []
            )
            if requests or spares:
                chosen.append((run_switch, routing, requests, spares))
        return chosen

    @property
    def operator(self) -> str:
        return self.operator_edit.text().strip()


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
        self._multi_switch_extra_boards = ()
        self._pending_switch_extra_results = None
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
        self._multi_switch_extra_boards = ()
        if self._is_extra_only_channel_mode():
            selection = SwitchExtraSelectionDialog(setup, self)
            if selection.exec_() != QDialog.Accepted:
                self._cancel_hardware_start_intent()
                return False
            self._multi_switch_extra_boards = selection.boards()
            boards = list(self._multi_switch_extra_boards)
        else:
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

    # -- extras test (Stage 3a) ------------------------------------------------

    def _build_switch_extras_button(self) -> QPushButton:
        button = QPushButton("Switch Extras...")
        button.setToolTip(
            "Show the extra-port readings of the loaded multi-switch run, per switch."
        )
        button.clicked.connect(self.show_switch_extras)
        self.switch_extras_button = button
        return button

    def show_switch_extras(self):
        context = self.database_run_context
        if context is None or not getattr(context, "is_multi_switch", False):
            QMessageBox.information(
                self, "Switch extras", "Load or start a multi-switch run first."
            )
            return
        SwitchExtrasDialog(
            context, self.measurement_configuration.opm_wavelengths_nm, self
        ).exec_()

    def show_switch_replacements(self):
        """Analyse and record replacements per switch of the loaded multi-switch run."""

        from domain.limit_profiles import LimitProfile

        context = self.database_run_context
        if context is None or not getattr(context, "is_multi_switch", False):
            QMessageBox.information(
                self, "Switch replacements", "Load or start a multi-switch run first."
            )
            return
        try:
            profile = LimitProfile.from_mapping(context.run.limit_snapshot)
            results = self.database_workflow.build_switch_replacement_projections(
                context.run.run_id, profile
            )
        except Exception as error:
            QMessageBox.warning(
                self, "Switch replacements", "The per-switch analysis failed:\n%s" % error
            )
            return
        dialog = SwitchReplacementsDialog(
            results, context.run.run_number, self._operator_initials(), self
        )
        if not dialog.exec_():
            return
        saved = []
        for run_switch, routing, requests, spares in dialog.selections():
            try:
                self.database_workflow.replacements.apply_changes(
                    assignment_id=routing.assignment_id,
                    related_run_id=context.run.run_id,
                    replacements=requests,
                    spares_to_designate=spares,
                    spare_operator=dialog.operator,
                )
            except ValueError as error:
                QMessageBox.critical(
                    self, "Switch replacements",
                    "Nothing more was saved for b%d:\n%s%s" % (
                        run_switch.cli_board_number,
                        getattr(error, "operator_message", error),
                        ("\n\nAlready saved: " + ", ".join(saved)) if saved else "",
                    ),
                )
                break
            saved.append("b%d" % run_switch.cli_board_number)
            self._record_support(
                SupportEventCategory.PERSISTENCE,
                "replacement.switch_records_saved",
                run_id=context.run.run_id,
                assignment_id=routing.assignment_id,
                cli_board_number=run_switch.cli_board_number,
                replacement_request_count=len(requests),
                spare_designation_count=len(spares),
                replacement_save_plan="; ".join(
                    "%d>%d" % (item.logical_channel, item.replacement_physical_port)
                    for item in requests
                )[:500],
                status="success",
            )
        if saved:
            refreshed = self.database_workflow.refresh(context.run.run_id)
            self._apply_database_run_context(refreshed, update_setup=False)
            self.statusBar().showMessage(
                "Switch replacement records saved for %s." % ", ".join(saved)
            )

    def _refresh_switch_extras_view(self):
        context = self.database_run_context
        count = len(context.snapshot.switch_extras) if context is not None else 0
        self.switch_extras_button.setText(
            "Switch Extras (%d)..." % count if count else "Switch Extras..."
        )

    def _multi_switch_extra_targets_for_request(self, extra_only) -> tuple:
        if not (self._multi_switch_active_run and extra_only and self._multi_switch_extra_boards):
            return ()
        return switch_extra_targets(
            self.database_run_context.run_switches, self._multi_switch_extra_boards
        )

    def _existing_switch_extras(self) -> dict:
        context = self.database_run_context
        if not self._multi_switch_active_run or context is None:
            return {}
        result = {}
        for item in context.snapshot.switch_extras:
            result.setdefault(int(item.run_switch_id), []).append(int(item.local_port))
        return result

    def _switch_extras_finished(self, results):
        """Keep the per-switch outcome until the run has been finished.

        Switch Setup changes are refused while a run is in progress, so the
        count is offered after the completed/stopped/failed handler ends it.
        """
        self._pending_switch_extra_results = dict(results or {})

    def _process_pending_switch_extras(self):
        """Offer to record each fully probed switch's extra count (D9)."""
        results = getattr(self, "_pending_switch_extra_results", None)
        self._pending_switch_extra_results = None
        context = self.database_run_context
        if not results or context is None:
            return
        self._refresh_switch_extras_view()
        lines, updates = [], {}
        for run_switch_id, result in sorted(results.items(), key=lambda kv: kv[1]["board"]):
            highest = result.get("highest_local_port")
            found = 0 if highest is None else int(highest) - int(result["customer_count"])
            known = result.get("known_extra_count")
            if result.get("outcome") != "complete":
                lines.append("b%d: stopped before the end; count not changed." % result["board"])
                continue
            lines.append(
                "b%d: %d extra port(s) found (recorded: %s)."
                % (result["board"], found, "none" if known is None else known)
            )
            if known != found:
                updates[int(result["board"])] = found
        if not updates:
            QMessageBox.information(self, "Extra channels", "\n".join(lines))
            return
        answer = QMessageBox.question(
            self,
            "Extra channels",
            "\n".join(lines)
            + "\n\nUpdate the recorded Extra channels value for %s?"
            % ", ".join("b%d" % board for board in sorted(updates)),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            self._record_switch_extra_counts(context.unit.unit_id, updates)
        except Exception as error:
            QMessageBox.warning(self, "Extra channels", "The count was not saved: %s" % error)

    def _record_switch_extra_counts(self, unit_id, updates):
        """Correct ``extra_port_count`` in place with a reason (D7, D9)."""
        from application.switch_setup_workflow import SwitchSetupWorkflow

        workflow = SwitchSetupWorkflow(self.database_workflow.repositories)
        state = workflow.load(unit_id)
        entries = [
            replace(entry, extra_port_count=updates[entry.cli_board_number])
            if entry.cli_board_number in updates
            else entry
            for entry in state.entries
        ]
        workflow.save(
            state,
            entries,
            self._operator_initials() or "operator",
            reason="Extra channels found by extras test",
        )
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "switch_setup.extra_counts_recorded",
            details=", ".join("b%d=%d" % item for item in sorted(updates.items())),
            status="success",
        )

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
