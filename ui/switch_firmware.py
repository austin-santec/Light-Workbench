"""Read-only firmware details and main-window query/binding callbacks."""

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from application.switch_firmware import SwitchFirmwareController
from domain.hardware_connection import HardwareCapability
from domain.support_events import SupportEventCategory
from domain.switch_band import unassigned_band_ip


def firmware_details_text(info: dict | None, status: str) -> str:
    if not info:
        return status
    names = (
        ("version", "Version"), ("build_date", "Built on"), ("built_by", "Built by"),
        ("build_hash", "Hash"), ("firmware_type", "FW type"), ("queried_at_utc", "Queried UTC"),
    )
    return "\n".join("%s: %s" % (label, info.get(key) or "Unavailable") for key, label in names)


class SwitchFirmwareDialog(QDialog):
    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Switch Firmware")
        self.resize(620, 520)
        self.setStyleSheet(window._theme_stylesheet(window.dark_mode_enabled))
        layout = QVBoxLayout(self)
        label = QLabel(
            "Connected-device observations are saved only when a new run confirms "
            "the physical Switch serial. The original Queried UTC is retained when "
            "an observation is reused. Refresh never updates a historical record."
        )
        label.setWordWrap(True)
        layout.addWidget(label)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        if not window.dark_mode_enabled:
            self.details.setStyleSheet("QPlainTextEdit { background: white; color: #202124; border: 1px solid #c7cdd1; }")
        layout.addWidget(self.details)
        self.refresh = QPushButton("Refresh Connected Firmware")
        self.refresh.clicked.connect(window.refresh_switch_firmware)
        layout.addWidget(self.refresh)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.update_details()

    def update_details(self) -> None:
        window = self.window
        controller = window.switch_firmware_controller
        snapshot = window.hardware_connection_manager.snapshot(HardwareCapability.OPTICAL_SWITCH)
        connected = snapshot.connected and snapshot.device_info.model == "OSX-150"
        lines = ["CURRENT CONNECTION (not an automatic physical-switch identification)"]
        if connected:
            lines.extend([
                "Detected main-board ID: " + (snapshot.device_info.serial_number or "Unavailable"),
                "Physical Switch serial entered: " + (window.hardware_switch_serial.text().strip() or "Not entered"),
                "SCPI identity firmware: " + (snapshot.device_info.firmware_version or "Unavailable"),
                "Switch firmware — CLI:",
                firmware_details_text(
                    controller.observation.as_dict() if controller.observation else None,
                    "Checking..." if controller.busy else controller.error or "Not collected",
                ),
            ])
        else:
            lines.append("No connected OSX-150. No CLI query will be sent.")
        context = window.database_run_context
        lines.extend(["", "LOADED RUN (historical snapshot)"])
        if context is None:
            lines.append("No database run loaded.")
        else:
            hardware = context.run.measurement_hardware.get("switch", {})
            lines.extend([
                "Physical Switch serial: " + context.switch.switch_serial,
                "SCPI identity firmware: " + str(hardware.get("firmware") or "Unavailable"),
                "Switch firmware — CLI:",
                firmware_details_text(hardware.get("cli_firmware"), str(hardware.get("cli_firmware_status") or "Not recorded")),
            ])
        self.details.setPlainText("\n".join(lines))
        self.refresh.setEnabled(connected and not window._operator_session_busy())


class SwitchFirmwareWorkflowMixin:
    def _init_firmware_workflow(self):
        self.switch_firmware_controller = SwitchFirmwareController(self.hardware_connection_manager, self)
        self.switch_firmware_controller.changed.connect(self._firmware_state_changed)
        self.switch_firmware_controller.finished.connect(self._firmware_finished)
        self.hardware_connection_manager.snapshot_changed.connect(self._firmware_connection_changed)
        self.switch_band_controller.finished.connect(self._firmware_after_band)
        self._firmware_connection_key = None
        self._pending_firmware_start = None
        self._firmware_start_fresh = None
        self._firmware_observation_binding = None
        self._firmware_generation = 0
        self._firmware_closed = False
        self._firmware_resume_pending = None
        self._firmware_cache_binding = None
        self._firmware_query_binding = None
        self._firmware_attempt_address = ""

    def _cancel_pending_firmware_start(self):
        self._cancel_hardware_start_intent()
        self._pending_firmware_start = None
        self._firmware_start_fresh = None
        self._firmware_observation_binding = None
        self._firmware_generation += 1
        self._firmware_resume_pending = None

    def _firmware_connection_changed(self, snapshot):
        if self._firmware_closed or snapshot.capability != HardwareCapability.OPTICAL_SWITCH:
            return
        info = snapshot.device_info
        key = (info.model, info.serial_number, info.resource_address) if snapshot.connected else None
        if key != self._firmware_connection_key:
            self._firmware_connection_key = key
            self._cancel_pending_firmware_start()
            self.switch_firmware_controller.reset()
            self._firmware_cache_binding = None
            self._firmware_query_binding = None
            self._firmware_attempt_address = ""

    def _firmware_after_band(self, *_args):
        controller = self.switch_firmware_controller
        address = self.switch_band_controller.address
        if (
            address and not unassigned_band_ip(address) and controller.error
            and address != self._firmware_attempt_address and not controller.busy
        ):
            # One retry after IP recovery; normal starts do not repeat a failed fw.
            QTimer.singleShot(0, self.refresh_switch_firmware)

    def _firmware_state_changed(self):
        if not self._firmware_closed and hasattr(self, "start_hardware_button"):
            self._update_hardware_readiness_controls()

    def _refresh_firmware_controls(self):
        if not hasattr(self, "switch_firmware_action") or not hasattr(self, "switch_firmware_button"):
            return
        context = self.database_run_context
        available = self._band_connected() or bool(context and context.switch.switch_model == "OSX-150")
        self.switch_firmware_action.setEnabled(available)
        self.switch_firmware_button.setEnabled(available)
        if self.switch_firmware_controller.busy:
            self.start_hardware_button.setEnabled(False)
            self.retest_button.setEnabled(False)

    def refresh_switch_firmware(self) -> None:
        if self._firmware_closed or not self._band_connected() or self._operator_session_busy():
            return
        self._firmware_query_binding = self._firmware_binding()
        self._firmware_attempt_address = self.switch_band_controller.address
        self.switch_firmware_controller.request()

    def _firmware_cache_matches(self, binding) -> bool:
        cached = self._firmware_cache_binding
        return bool(
            cached is not None and cached[:2] == binding[:2]
            and (not cached[2] or cached[2] == binding[2])
        )

    def _firmware_physical_serial_edited(self, value: str) -> None:
        cached = self._firmware_cache_binding
        query = self._firmware_query_binding
        confirmed = cached or query
        if confirmed is not None and confirmed[2] and confirmed[2] != value.strip():
            self._cancel_pending_firmware_start()
            self._firmware_cache_binding = None
            self._firmware_query_binding = None
            self.switch_firmware_controller.reset()

    def _request_band_detection(self) -> None:
        """Use one lease/IP for band plus fw when a new observation is needed."""
        band = self.switch_band_controller
        firmware = self.switch_firmware_controller
        if band.busy:
            return
        retry_after_unset_ip = bool(
            firmware.error and (not band.address or unassigned_band_ip(band.address))
        )
        if firmware.busy or (
            firmware.attempted and self._firmware_cache_matches(self._firmware_binding())
            and not retry_after_unset_ip
        ):
            band.request()
            return
        self._firmware_query_binding = self._firmware_binding()
        self._firmware_attempt_address = band.address
        request_id = firmware.begin_request()
        band.request(firmware_request_id=request_id)

    def show_switch_firmware(self) -> None:
        dialog = SwitchFirmwareDialog(self)
        self.switch_firmware_controller.changed.connect(dialog.update_details)
        try:
            dialog.exec_()
        finally:
            self.switch_firmware_controller.changed.disconnect(dialog.update_details)
            dialog.deleteLater()

    def _firmware_binding(self):
        return (
            self._firmware_connection_key,
            self.hardware_main_board_serial.text().strip(),
            self.hardware_switch_serial.text().strip(),
        )

    def _firmware_start_gate(self, channels, retest):
        if not self._band_connected():
            self._firmware_observation_binding = None
            return True
        binding = self._firmware_binding()
        controller = self.switch_firmware_controller
        if (
            not controller.busy and controller.attempted
            and self._firmware_cache_matches(binding)
        ):
            # The first confirmed physical serial binds an unbound connection read.
            self._firmware_cache_binding = binding
            self._firmware_observation_binding = binding
            self._firmware_resume_pending = None
            return True
        if self._firmware_start_fresh == binding:
            self._firmware_start_fresh = None
            self._firmware_resume_pending = None
            self._firmware_observation_binding = binding
            return True
        if self.hardware_run_active:
            return False
        self._pending_firmware_start = {
            "args": (channels, retest), "binding": binding,
            "generation": self._firmware_generation,
            "query_again": bool(
                controller.busy and self._firmware_query_binding is not None
                and (
                    self._firmware_query_binding[:2] != binding[:2]
                    or bool(self._firmware_query_binding[2]
                            and self._firmware_query_binding[2] != binding[2])
                )
            ),
        }
        if not controller.busy:
            self._firmware_query_binding = binding
            self._firmware_attempt_address = self.switch_band_controller.address
            controller.request()
        return False

    def _firmware_finished(self):
        controller = self.switch_firmware_controller
        self._firmware_cache_binding = self._firmware_query_binding
        self._firmware_query_binding = None
        self._firmware_attempt_address = self.switch_band_controller.address
        self._record_support(
            SupportEventCategory.CONNECTION, "switch.firmware_query_completed",
            operator_initials=self._operator_initials(),
            status="unavailable" if controller.error else "success",
            details=controller.error or controller.observation.version,
        )
        pending = self._pending_firmware_start
        if pending is None:
            return
        if pending["binding"] != self._firmware_binding():
            self._cancel_pending_firmware_start()
            self.statusBar().showMessage("Setup changed during firmware collection. Select Start Run again.")
            return
        if pending["query_again"]:
            pending["query_again"] = False
            self._firmware_query_binding = pending["binding"]
            controller.request()
            return
        self._pending_firmware_start = None
        self._firmware_start_fresh = pending["binding"]
        # fw is read-only; retain the immediately preceding band readiness check.
        self._band_start_fresh = True
        self._firmware_resume_pending = pending
        QTimer.singleShot(0, lambda: self._resume_firmware_start(pending))

    def _resume_firmware_start(self, pending):
        if (
            not self._firmware_closed and self._firmware_generation == pending["generation"]
            and self._firmware_binding() == pending["binding"]
            and self._firmware_resume_pending is pending
        ):
            self._firmware_resume_pending = None
            self.start_hardware(*pending["args"])

    def _cli_firmware_for_new_run(self):
        if not self._band_connected() or self._firmware_observation_binding != self._firmware_binding():
            return None
        observation = self.switch_firmware_controller.observation
        return observation.as_dict() if observation is not None else None
