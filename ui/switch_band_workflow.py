"""Main-window presentation callbacks for the operator-approved band workflow."""

from datetime import datetime, timezone
from dataclasses import replace

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QDialog, QMessageBox

from application.switch_band import SwitchBandController
from domain.hardware_connection import HardwareCapability
from domain.models import ChannelMode
from domain.support_events import SupportEventCategory
from domain.switch_band import band_name, band_value
from ui.switch_band import BandChangeDialog, BandReadinessDialog


class SwitchBandWorkflowMixin:
    def _init_band_workflow(self):
        self.switch_band_controller = SwitchBandController(self.hardware_connection_manager, self)
        self.switch_band_controller.changed.connect(self._band_state_changed)
        self.switch_band_controller.finished.connect(self._band_operation_finished)
        self.hardware_connection_manager.snapshot_changed.connect(self._band_connection_changed)
        self._band_connection_key = None
        self._pending_band_start = None
        self._band_start_fresh = False
        self._active_band_readback = False
        self._run_band_evidence = {}
        self._band_issue = None
        self._band_workflow_closed = False
        self._band_start_generation = 0
        self._connection_metadata_attempted_key = None

    def _cancel_pending_band_start(self):
        self._pending_band_start = None
        self._band_start_fresh = False
        self._band_start_generation += 1
        if hasattr(self, "switch_firmware_controller"):
            self._cancel_pending_firmware_start()

    def _band_state_changed(self):
        if not self._band_workflow_closed and hasattr(self, "start_hardware_button"):
            self._update_hardware_readiness_controls()

    def _band_connection_changed(self, snapshot):
        if self._band_workflow_closed:
            return
        if snapshot.capability != HardwareCapability.OPTICAL_SWITCH:
            return
        info = snapshot.device_info
        key = (info.model, info.serial_number, info.resource_address) if snapshot.connected else None
        if key != self._band_connection_key:
            self._band_connection_key = key
            self._cancel_pending_band_start()
            self.switch_band_controller.reset()
            self._connection_metadata_attempted_key = None
            if snapshot.connected and info.model == "OSX-150":
                QTimer.singleShot(0, self.refresh_connection_metadata)
        self._refresh_band_controls()

    def _band_connected(self):
        snapshot = self.hardware_connection_manager.snapshot(HardwareCapability.OPTICAL_SWITCH)
        return snapshot.connected and snapshot.device_info.model == "OSX-150"

    def _refresh_band_controls(self):
        if not hasattr(self, "switch_band_panel"):
            return
        controller = self.switch_band_controller
        busy = self._operator_session_busy()
        connected = self._band_connected()
        self.switch_band_panel.update_state(controller, connected=connected, busy=busy)
        loaded = self.run_data is not None
        self.hardware_operating_band.setEnabled(
            not loaded and not busy and (not connected or controller.manual)
        )
        if controller.busy:
            self.start_hardware_button.setEnabled(False)
            self.retest_button.setEnabled(False)
        if not loaded and connected and controller.effective_band:
            self.hardware_operating_band.setCurrentText(controller.effective_band)

    def refresh_switch_band(self) -> None:
        if self._band_workflow_closed or not self._band_connected() or self._operator_session_busy():
            return
        self._request_band_detection()

    def refresh_connection_metadata(self) -> None:
        """Coalesce automatic collection scheduled by connection notifications."""
        if (
            self._band_workflow_closed or not self._band_connected()
            or self._operator_session_busy()
            or self._connection_metadata_attempted_key == self._band_connection_key
        ):
            return
        self._connection_metadata_attempted_key = self._band_connection_key
        self._request_band_detection()

    def change_switch_band(self) -> None:
        controller = self.switch_band_controller
        if self._operator_session_busy() or not self._band_connected():
            return
        if controller.state is None or controller.manual:
            self.refresh_switch_band()
            return
        dialog = BandChangeDialog(controller.state, self)
        if dialog.exec_() == QDialog.Accepted:
            if self._operator_session_busy():
                return
            self._discard_band_reading()
            controller.request(dialog.target.currentData(), band_value(dialog.band.currentText()))

    def _discard_band_reading(self):
        self.hardware_pending_reading = None
        self.hardware_pending_token = None
        self.database_pending_measurement = None
        self._database_persistence_payload = None
        self._database_write_request_in_flight = False
        self._database_persistence_waiting_for_ack = False
        self.clear_current_reading()

    def _band_operation_finished(self, operation, state, error):
        controller = self.switch_band_controller
        self._record_support(
            SupportEventCategory.CONNECTION, "switch.band_operation_completed",
            operation=operation, operator_initials=self._operator_initials(),
            network_address=controller.address,
            details=str(error) if error else str(state),
            status="error" if error else "success",
        )
        if error:
            dialog = BandReadinessDialog(controller.address, str(error), self)
            dialog.exec_()
            if dialog.choice == "retry":
                self._request_band_detection()
                return
            if dialog.choice == "manual":
                controller.continue_manually()
                self._record_support(
                    SupportEventCategory.OPERATOR, "switch.band_manual_selected",
                    operator_initials=self._operator_initials(), status="manual",
                )
            else:
                self._cancel_pending_band_start()
                return
        elif operation == "default":
            if state.capability == "default_only":
                QMessageBox.information(
                    self, "Restart required",
                    "Boot default is now %s. Restart the device, reconnect, and "
                    "confirm its boot band before testing. This write does not "
                    "change the current band. A newer board version has separate "
                    "mems.band / mems.dband registers and supports current-band "
                    "changes without restarting. Upgrading is recommended; you "
                    "can continue using this board after restarting."
                    % band_name(state.default_band),
                )
            else:
                message = (
                    "Boot default is now %s. It takes effect after restarting; "
                    "the current band is still %s."
                    % (band_name(state.default_band), band_name(state.current_band))
                )
                if state.current_band != state.default_band:
                    box = QMessageBox(self)
                    box.setWindowTitle("Boot default changed")
                    box.setText(message)
                    apply_now = box.addButton("Change Current Band Too", QMessageBox.AcceptRole)
                    box.addButton("Keep Current Band", QMessageBox.RejectRole)
                    box.exec_()
                    if box.clickedButton() == apply_now:
                        self._discard_band_reading()
                        controller.request("current", state.default_band)
                        return
                else:
                    QMessageBox.information(self, "Boot default changed", message)
        elif operation == "current" and state.current_band != state.default_band:
            QMessageBox.information(
                self, "Current band differs from boot default",
                "Current band: %s\nBoot default: %s\n\nRestarting the device "
                "returns it to %s. The current band will be checked before "
                "continuing or retesting a run. A run cannot contain two bands."
                % (band_name(state.current_band), band_name(state.default_band),
                   band_name(state.default_band)),
            )
        if self._pending_band_start is not None:
            args = self._pending_band_start
            self._pending_band_start = None
            self._band_start_fresh = True
            connection_key = self._band_connection_key
            generation = self._band_start_generation
            QTimer.singleShot(0, lambda: self.start_hardware(*args) if (
                not self._band_workflow_closed
                and self._band_connection_key == connection_key
                and self._band_start_generation == generation
            ) else None)

    def _band_start_gate(self, channels, retest):
        fresh, self._band_start_fresh = self._band_start_fresh, False
        if not self._band_connected():
            return True
        controller = self.switch_band_controller
        if fresh or controller.manual:
            return True
        if self.hardware_run_active:
            return False
        self._pending_band_start = (channels, retest)
        if not controller.busy:
            self._request_band_detection()
        return False

    def _band_mismatch_choice(self, expected, actual):
        box = QMessageBox(self)
        box.setWindowTitle("Run operating band mismatch")
        box.setText("This run requires %s; the device band is %s." % (expected, actual or "unavailable"))
        box.setInformativeText("A run cannot contain two bands. Start a new run or change back to the run's band.")
        new_run = box.addButton("Start New Run", QMessageBox.AcceptRole)
        change_back = box.addButton("Change Back to Run Band", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Cancel)
        box.exec_()
        if box.clickedButton() == new_run:
            return "new"
        if box.clickedButton() == change_back:
            if self._operator_session_busy():
                QMessageBox.information(self, "Workspace is busy", "Finish pending hardware or database saves before changing band.")
                return None
            state = self.switch_band_controller.state
            target = "default" if state and state.capability == "default_only" else "current"
            self._discard_band_reading()
            self.switch_band_controller.request(target, band_value(expected))
        return None

    def _prepare_band_run(self, run_mode, retest, channels):
        self._active_band_readback = False
        self._run_band_evidence = {}
        if not self._band_connected():
            return run_mode, retest
        controller = self.switch_band_controller
        continuing = (run_mode == "continue" or retest) and self.run_data is not None
        required = self.run_data.metadata.get("Operating band") if continuing else None
        state = controller.state
        if not controller.manual and state and state.capability == "default_only":
            answer = QMessageBox.question(
                self, "Confirm device boot band",
                "This board reports only its boot default (%s), not its current "
                "band. Confirm the device was restarted with this default and "
                "the default has not changed since boot. If unsure, cancel and "
                "restart/reconnect, or use Continue Without after detection fails."
                % band_name(state.default_band),
                QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
            )
            if answer != QMessageBox.Yes:
                return None
            controller.confirm_boot()
        if controller.manual:
            selected = required or self.hardware_operating_band.currentText()
            if QMessageBox.question(
                self, "Confirm manual operating band",
                "Confirm the device is currently in %s. CLI verification is "
                "unavailable; this run will record operator-selected band information."
                % selected, QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel,
            ) != QMessageBox.Yes:
                return None
            effective = selected
        else:
            effective = controller.effective_band
            if effective is None:
                return None
        if required and effective != required:
            if self._band_mismatch_choice(required, effective) != "new":
                return None
            if retest and channels:
                self.hardware_channel_mode.setCurrentText(ChannelMode.SPECIFIC_CHANNELS.value)
                self.hardware_channel_ranges.setText(", ".join(str(channel) for channel in channels))
            run_mode, retest = "new", False
        self.hardware_operating_band.setCurrentText(effective)
        source = "manual_selection" if controller.manual else (
            "cli_readback" if state.current_band is not None else "operator_confirmed_boot"
        )
        self._active_band_readback = source == "cli_readback"
        self._run_band_evidence = state.snapshot(source, effective, self._operator_initials()) if state else {
            "source": source, "run_band": effective,
            "confirmed_by": self._operator_initials(),
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        }
        return run_mode, retest

    def _band_verification_failed(self, error):
        self._band_issue = error
        self._discard_band_reading()
        if getattr(self, "_multi_switch_active_run", False):
            # Per-switch failure: the single-switch band state is not involved.
            return
        controller = self.switch_band_controller
        if error.actual and controller.state:
            controller.state = replace(controller.state, current_band=band_value(error.actual))
        else:
            controller.state = None
        controller.error = str(error)
        controller.changed.emit()

    def _resolve_failed_band_run(self):
        error, self._band_issue = self._band_issue, None
        if error is None:
            return
        if getattr(self, "_multi_switch_active_run", False):
            self._multi_switch_band_failed(error)
            return
        if error.actual is None:
            QMessageBox.warning(
                self, "Could not verify operating band",
                "This reading was not saved. The run requires %s, but its "
                "current band could not be read.\n\n%s\n\n"
                "Acquisition has stopped. Previously accepted measurements "
                "remain saved. Check the connection, then select Start Run "
                "to continue this run after band verification succeeds."
                % (error.expected, error.detail or "No valid band response was received."),
            )
            return
        if self._band_mismatch_choice(error.expected, error.actual) == "new":
            if self.run_data is not None:
                self.hardware_run_number.setValue(int(self.run_data.metadata.get("Run number") or 1) + 1)
            self.statusBar().showMessage("New run selected. Confirm the device band, then select Start Run.")
