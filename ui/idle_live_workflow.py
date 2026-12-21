"""Main-window idle preview presentation and foreground handoff."""

import math

from application.idle_live import IdleLiveContext, IdleLiveController
from domain.hardware_connection import HardwareCapability
from domain.models import DeviceCategory
from domain.support_events import SupportEventCategory, SupportLogLevel


class IdleLiveWorkflowMixin:
    def _init_idle_live(self):
        self._idle_epoch = 0
        self._idle_foreground_depth = 0
        self._idle_action_pending = False
        self._idle_closing = False
        self._idle_remote_pending = False
        self._idle_displayed = False
        self.idle_live = IdleLiveController(
            self.hardware_connection_manager.read_idle_preview, self
        )
        self.idle_live.reading_ready.connect(self._idle_reading_ready)
        self.idle_live.changed.connect(self._idle_state_changed)
        self.idle_live.failed.connect(self._idle_failed)
        self.idle_live_checkbox.toggled.connect(self._idle_enabled_changed)
        self.hardware_connection_manager.connection_verified.connect(self._idle_verified)
        self.reference_controller.thread_finished.connect(self._sync_idle_live)
        self.hardware_controller.thread_finished.connect(self._sync_idle_live)
        self._sync_idle_live()

    def _idle_enabled_changed(self, enabled):
        self.idle_live.set_enabled(enabled)
        self._sync_idle_live()

    def _idle_verified(self, _previous, current):
        if current.category in (DeviceCategory.POWER_METER, DeviceCategory.OPTICAL_SWITCH):
            self._invalidate_idle_live()
            self.idle_live.reset_error()
            self._sync_idle_live()

    def _invalidate_idle_live(self):
        if hasattr(self, "idle_live"):
            self._idle_epoch += 1
            self.idle_live.suspend()

    def _idle_can_run(self):
        return bool(
            not self._idle_closing and not self._idle_remote_pending
            and self._hardware_start_intent is None
            and not self._idle_foreground_depth and not self._idle_action_pending
            and not self._operator_session_busy()
            and self.hardware_connection_manager.measurement_ready
            and self.measurement_configuration.is_supported
            and self._pending_band_start is None
            and self._pending_firmware_start is None
            and not self._band_start_fresh
            and self._firmware_resume_pending is None
        )

    def _idle_context(self):
        info = self.hardware_connection_manager.snapshot(
            HardwareCapability.MEASUREMENT
        ).device_info
        snapshot = self.reference_session.snapshot
        powers = None
        reference_id = ""
        if (
            self.reference_session.is_valid
            and self._reference_hardware_matches_snapshot()
            and snapshot is not None
        ):
            values = (float(snapshot.reference_1310_dbm), float(snapshot.reference_1550_dbm))
            if all(math.isfinite(value) for value in values):
                powers, reference_id = values, snapshot.snapshot_id
        return IdleLiveContext(
            (info.model, info.serial_number, info.resource_address, self._idle_epoch),
            self.measurement_configuration, self.active_timing_profile,
            reference_id, powers,
        )

    def _sync_idle_live(self):
        if not hasattr(self, "idle_live"):
            return
        self.idle_live.set_context(self._idle_context() if self._idle_can_run() else None)

    def _idle_state_changed(self):
        if self._idle_displayed:
            self._idle_displayed = False
            self.clear_current_reading()
            self.hardware_live_indicator.hide()
            self.hardware_live_indicator.setToolTip(
                "The ILM is continuously updating the current channel reading."
            )

    def _idle_reading_ready(self, reading):
        if (
            not self._idle_can_run() or not self.idle_live.enabled
            or reading.context != self.idle_live.context
            or reading.context != self._idle_context()
        ):
            return
        # Do not create a pending run sample or alter current_loss_*: this
        # display can never be committed by Write IL or used by run persistence.
        self.clear_current_reading()
        self._idle_displayed = True
        self.hardware_live_indicator.setVisible(True)
        self.hardware_live_indicator.setToolTip("Live preview - not recorded")
        for label, wavelength, value in zip(
            (self.demo_1310_label, self.demo_1550_label),
            reading.context.configuration.opm_wavelengths_nm, reading.values,
        ):
            label.setText("%d nm: %.4f %s" % (wavelength, value, reading.unit))
        self.reading_status_label.setText(
            "Live preview - not recorded"
            + ("; calculate reference to display IL" if reading.unit == "dBm" else "")
        )

    def _idle_failed(self, context, message):
        info = self.hardware_connection_manager.snapshot(
            HardwareCapability.MEASUREMENT
        ).device_info
        if context.device_key[:3] != (info.model, info.serial_number, info.resource_address):
            return
        text = (
            "Live preview unavailable: %s "
            "Reconnect the ILM or toggle Live preview to retry." % message
        )
        if not self.hardware_run_active:
            self.clear_current_reading(status=text)
            self._idle_displayed = False
            self.hardware_live_indicator.hide()
        self.statusBar().showMessage(text, 12000)
        self._record_support(
            SupportEventCategory.MEASUREMENT, "measurement.idle_preview_failed",
            level=SupportLogLevel.WARNING, details=message, status="stopped",
        )

    def _yield_idle_live(self, action):
        """Run a foreground action after the preview pair has cleaned up."""
        if not hasattr(self, "idle_live") or self._idle_foreground_depth:
            return False
        if self._idle_action_pending or self._idle_closing:
            return True
        self._idle_action_pending = True
        epoch = self._idle_epoch
        self.idle_live.suspend()
        if self.idle_live.busy:
            self.statusBar().showMessage("Finishing live preview before continuing...")

        def resume_action():
            self._idle_action_pending = False
            if self._idle_closing:
                return
            if epoch != self._idle_epoch:
                self.statusBar().showMessage(
                    "Hardware or workspace changed. Select the action again."
                )
                self._sync_idle_live()
                return
            self._idle_foreground_depth += 1
            try:
                action()
            finally:
                self._idle_foreground_depth -= 1
                self._sync_idle_live()

        self.idle_live.when_idle(resume_action)
        return True
