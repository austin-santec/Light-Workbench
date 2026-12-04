"""Automatic preview uses fake hardware and never creates run data."""

import os
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QElapsedTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from application.hardware_connection import HardwareConnectionManager
from application.idle_live import IdleLiveContext, IdleLiveController
from domain.hardware_connection import HardwareBusyError, HardwareCapability
from domain.measurement_timing import MeasurementTimingProfile
from domain.reference import new_reference_snapshot, ReferenceMethod
from domain.wavelengths import measurement_configuration
from hardware.factory import HardwareFactory
from ilm_app import MainWindow
from run_data import MeasurementRecord, RunData
from tests.test_hardware_connection import RemoteFakeMeter, FakeSwitch


def wait_until(predicate, timeout=2000):
    elapsed = QElapsedTimer()
    elapsed.start()
    while not predicate() and elapsed.elapsed() < timeout:
        QTest.qWait(1)
    if not predicate():
        raise AssertionError("Timed out waiting for the fake hardware workflow")


def context(mode="SM", **changes):
    base = IdleLiveContext(
        ("OP815", "METER-1", "USB", 0), measurement_configuration(mode),
        MeasurementTimingProfile("standard", "Standard", live_update_pause_ms=50),
    )
    return replace(base, **changes)


class IdleControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.requests, self.readings, self.errors = [], [], []
        def request(ctx, cancel):
            future = Future()
            self.requests.append((ctx, cancel, future))
            return future
        self.controller = IdleLiveController(request)
        self.addCleanup(self.controller.close)
        self.controller.reading_ready.connect(self.readings.append)
        self.controller.failed.connect(lambda ctx, message: self.errors.append(message))

    def read(self, ctx=None):
        self.controller.set_context(ctx or context())
        self.controller.timer.stop()
        self.controller.read_now()
        return self.requests[-1][2]

    def test_raw_power_until_valid_reference_then_il_and_mm_labels(self):
        self.read().set_result({1310: -1.0, 1550: -2.0})
        self.assertEqual((self.readings[-1].unit, self.readings[-1].values), ("dBm", (-1.0, -2.0)))
        self.read(context(reference_id="ref", reference_powers=(0.1, 0.2))).set_result({1310: -1.0, 1550: -2.0})
        self.assertEqual(self.readings[-1].unit, "dB")
        self.assertEqual(self.readings[-1].values, (1.1, 2.2))
        self.read(context("MM")).set_result({850: -3.0, 1300: -4.0})
        self.assertEqual(self.readings[-1].context.configuration.opm_wavelengths_nm, (850, 1300))

    def test_only_one_read_outstanding_and_pause_applies_after_pair(self):
        future = self.read()
        for _ in range(10):
            self.controller.read_now()
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(self.controller.timer.isActive())
        future.set_result({1310: -1, 1550: -2})
        self.assertEqual(self.controller.timer.interval(), 50)
        self.assertTrue(self.controller.timer.isActive())

    def test_context_change_discards_old_pair_before_starting_new_read(self):
        old = self.read()
        self.controller.set_context(context(reference_id="new", reference_powers=(0, 0)))
        self.assertTrue(self.requests[0][1].is_set())
        old.set_result({1310: -1, 1550: -2})
        self.assertEqual(self.readings, [])
        self.controller.timer.stop()
        self.controller.read_now()
        self.requests[-1][2].set_result({1310: -3, 1550: -4})
        self.assertEqual(self.readings[-1].values, (3, 4))

    def test_foreground_handoff_waits_for_completion_and_discards_preview(self):
        future = self.read()
        action = Mock()
        self.controller.suspend()
        self.controller.when_idle(action)
        action.assert_not_called()
        future.set_result({1310: -1, 1550: -2})
        action.assert_called_once_with()
        self.assertEqual(self.readings, [])
        self.assertFalse(self.controller.timer.isActive())

    def test_completed_future_can_be_drained_without_waiting_for_queued_signal(self):
        future = self.read()
        self.controller._completed.disconnect(self.controller._finish)
        future.set_result({1310: -1, 1550: -2})
        self.controller.suspend()
        action = Mock()
        self.controller.when_idle(action)
        action.assert_called_once_with()
        self.assertFalse(self.controller.busy)

    def test_one_error_stops_retries_until_explicit_retry(self):
        self.read().set_exception(RuntimeError("lost communication"))
        self.controller.read_now()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.errors, ["lost communication"])
        self.assertFalse(self.controller.timer.isActive())
        self.controller.set_enabled(False)
        self.controller.set_enabled(True)
        self.read().set_result({1310: -1, 1550: -2})
        self.assertEqual(len(self.readings), 1)

    def test_close_cancels_late_results_and_pending_foreground_actions(self):
        future = self.read()
        action = Mock()
        self.controller.suspend()
        self.controller.when_idle(action)
        self.controller.close()
        future.set_result({1310: -1, 1550: -2})
        action.assert_not_called()
        self.assertEqual(self.readings, [])

    def test_invalid_or_partial_pairs_are_never_published(self):
        for powers in ({1310: float("nan"), 1550: -2}, {1310: -1}):
            self.controller.reset_error()
            self.read().set_result(powers)
        self.assertFalse(self.readings)
        self.assertEqual(len(self.errors), 2)


class PreviewMeter(RemoteFakeMeter):
    def __init__(self):
        super().__init__()
        self.configuration = measurement_configuration("SM")
        self.samples = 0
        self.sources_on = False
        self.block = None
        self.started = threading.Event()
        self.finished_read = threading.Event()

    def configure_measurement(self, value):
        self.call_threads.append(threading.get_ident())
        self.configuration = value

    def configure_timing(self, value):
        self.call_threads.append(threading.get_ident())
        self.timing = value

    def measure_both_wavelengths(self):
        self.call_threads.append(threading.get_ident())
        self.samples += 1
        self.sources_on = True
        self.started.set()
        try:
            if self.block is not None and not self.block.wait(3):
                raise RuntimeError("Fake read was not released")
            if self.fail_measurement:
                raise RuntimeError("meter communication lost")
            first, second = self.configuration.opm_wavelengths_nm
            return {first: -1.0, second: -2.0}
        finally:
            self.sources_on = False
            self.finished_read.set()


class PreviewManagerTests(unittest.TestCase):
    def setUp(self):
        self.meter = PreviewMeter()
        self.manager = HardwareConnectionManager(HardwareFactory(power_meter_factory=lambda: self.meter))
        self.addCleanup(self.manager.close_all)
        self.manager.connect_measurement_hardware().result(timeout=2)
        info = self.manager.snapshot(HardwareCapability.MEASUREMENT).device_info
        self.ctx = context(device_key=(info.model, info.serial_number, info.resource_address, 0))

    def test_read_uses_owner_thread_and_releases_lease_after_sources_off(self):
        result = self.manager.read_idle_preview(self.ctx, threading.Event()).result(timeout=2)
        self.assertEqual(result, {1310: -1, 1550: -2})
        self.assertFalse(self.meter.sources_on)
        self.assertEqual(self.manager.snapshot(HardwareCapability.MEASUREMENT).owner, "")
        self.assertEqual(len(set(self.meter.call_threads)), 1)
        self.assertNotEqual(self.meter.call_threads[0], threading.get_ident())
        self.assertEqual(self.meter.close_count, 0)

    def test_cancelled_or_replaced_device_request_does_not_measure(self):
        cancel = threading.Event()
        cancel.set()
        self.assertIsNone(self.manager.read_idle_preview(self.ctx, cancel).result(timeout=2))
        changed = replace(self.ctx, device_key=("OP815", "OTHER", "USB", 1))
        self.assertIsNone(self.manager.read_idle_preview(changed, threading.Event()).result(timeout=2))
        self.assertEqual(self.meter.samples, 0)

    def test_foreground_lease_cannot_be_stolen_by_preview(self):
        token = object()
        self.manager.acquire(HardwareCapability.MEASUREMENT, token, "Reference", connect_if_needed=False)
        try:
            with self.assertRaises(HardwareBusyError):
                self.manager.read_idle_preview(self.ctx, threading.Event()).result(timeout=2)
            self.assertEqual(self.meter.samples, 0)
        finally:
            self.manager.release(HardwareCapability.MEASUREMENT, token)

    def test_acquisition_failure_cleans_up_and_requires_reconnect(self):
        self.meter.fail_measurement = True
        with self.assertRaisesRegex(RuntimeError, "communication lost"):
            self.manager.read_idle_preview(self.ctx, threading.Event()).result(timeout=2)
        self.assertFalse(self.meter.sources_on)
        self.assertFalse(self.manager.measurement_ready)
        self.assertEqual(self.meter.close_count, 1)


class IdlePreviewUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow()
        self.meter = PreviewMeter()
        self.window.hardware_connection_manager.hardware_factory = HardwareFactory(
            power_meter_factory=lambda: self.meter, switch_factory=FakeSwitch,
        )
        self.addCleanup(self.cleanup_window)

    def cleanup_window(self):
        if self.meter.block is not None:
            self.meter.block.set()
        self.window.close()
        wait_until(lambda: self.window.idle_live.closed)

    def connect(self):
        self.window.hardware_connection_manager.connect_measurement_hardware().result(timeout=2)
        wait_until(lambda: self.window._idle_displayed)

    def test_connect_automatically_shows_raw_power_without_recording(self):
        self.connect()
        self.assertIn("dBm", self.window.demo_1310_label.text())
        self.assertIn("calculate reference", self.window.reading_status_label.text())
        self.assertIsNone(self.window.run_data)
        self.assertIsNone(self.window.current_loss_1310)
        self.assertIsNone(self.window.hardware_pending_token)
        self.assertEqual(self.window.table.rowCount(), 0)
        self.assertFalse(self.window.write_hardware_button.isEnabled())

    def test_session_reference_changes_preview_to_il_and_historical_values_do_not(self):
        self.connect()
        self.window.reference_1310_spin.setValue(5)
        self.window.reference_1550_spin.setValue(6)
        self.window._sync_idle_live()
        self.assertIsNone(self.window.idle_live.context.reference_powers)
        snapshot = new_reference_snapshot(0.1, 0.2, method=ReferenceMethod.CALCULATED)
        self.window.reference_session.apply(snapshot, self.window._reference_context_key())
        self.window._refresh_reference_controls()
        wait_until(lambda: "1.1000 dB" in self.window.demo_1310_label.text())
        self.assertIn("2.2000 dB", self.window.demo_1550_label.text())

    def test_clear_and_load_keep_table_separate_from_preview(self):
        self.connect()
        self.window.run_data = RunData(Path("saved.csv"), [MeasurementRecord(1, 1, 1, 1)], {})
        self.window.table.setRowCount(1)
        self.window._invalidate_idle_live()
        self.window._sync_idle_live()
        wait_until(lambda: self.window._idle_displayed)
        self.assertEqual(self.window.table.rowCount(), 1)
        self.assertTrue(self.window.clear_workspace(confirm=False))
        wait_until(lambda: self.window._idle_displayed)
        self.assertEqual(self.window.table.rowCount(), 0)
        self.assertIsNone(self.window.run_data)

    def test_preview_lease_does_not_disable_foreground_actions(self):
        self.meter.block = threading.Event()
        self.window.hardware_connection_manager.connect_all().result(timeout=2)
        wait_until(self.meter.started.is_set)
        self.app.processEvents()
        self.assertTrue(self.window.calculate_reference_button.isEnabled())
        self.assertTrue(self.window.start_hardware_button.isEnabled())
        self.assertFalse(self.window._operator_session_busy())

    def test_start_handoff_waits_for_cleanup_without_blocking_gui(self):
        self.meter.block = threading.Event()
        self.window.hardware_connection_manager.connect_measurement_hardware().result(timeout=2)
        wait_until(self.meter.started.is_set)
        with patch.object(self.window, "_start_hardware") as start:
            self.window.start_hardware()
            start.assert_not_called()
            self.assertTrue(self.window._idle_action_pending)
            self.meter.block.set()
            wait_until(lambda: start.call_count == 1)
            self.assertTrue(self.meter.finished_read.is_set())

    def test_pause_and_local_mode_stop_preview_remote_mode_resumes(self):
        self.connect()
        self.window.idle_live_checkbox.setChecked(False)
        wait_until(lambda: not self.window.idle_live.busy)
        self.assertFalse(self.window.idle_live.timer.isActive())
        self.window.idle_live_checkbox.setChecked(True)
        wait_until(lambda: self.window._idle_displayed)
        self.window._request_ilm_remote_mode(False)
        wait_until(lambda: not self.meter.remote and not self.window._idle_remote_pending)
        self.assertIsNone(self.window.idle_live.context)
        self.window._request_ilm_remote_mode(True)
        wait_until(lambda: self.window._idle_displayed)

    def test_close_during_preview_waits_for_cleanup_and_never_restarts(self):
        self.meter.block = threading.Event()
        self.window.hardware_connection_manager.connect_measurement_hardware().result(timeout=2)
        wait_until(self.meter.started.is_set)
        self.assertFalse(self.window.close())
        self.assertFalse(self.meter.close_count)
        self.meter.block.set()
        wait_until(lambda: self.window.idle_live.closed)
        self.assertFalse(self.meter.sources_on)
        self.assertEqual(self.meter.close_count, 1)
        self.assertFalse(self.window.idle_live.timer.isActive())

    def test_failed_file_load_resumes_preview(self):
        self.connect()
        with patch.object(self.window.run_repository, "load_csv", side_effect=OSError("missing")):
            with patch("ilm_app.QMessageBox.critical"):
                self.window.load_path(Path("missing.csv"))
        wait_until(lambda: self.window._idle_displayed)
        self.assertIsNotNone(self.window.idle_live.context)

    def test_foreground_tool_holds_preview_until_dialog_returns(self):
        self.connect()

        def foreground():
            self.assertFalse(self.window.idle_live.busy)
            self.assertIsNone(self.window.idle_live.context)
            self.window._sync_idle_live()
            self.app.processEvents()
            self.assertIsNone(self.window.idle_live.context)
            self.assertNotIn("not recorded", self.window.hardware_live_indicator.toolTip())

        action = Mock(side_effect=foreground)
        self.assertTrue(self.window._yield_idle_live(action))
        wait_until(lambda: action.call_count == 1)
        wait_until(lambda: self.window._idle_displayed)

    def test_workspace_change_cancels_pending_foreground_action(self):
        self.meter.block = threading.Event()
        self.window.hardware_connection_manager.connect_measurement_hardware().result(timeout=2)
        wait_until(self.meter.started.is_set)
        action = Mock()
        self.window._yield_idle_live(action)
        self.assertTrue(self.window.clear_workspace(confirm=False))
        self.meter.block.set()
        wait_until(lambda: not self.window._idle_action_pending)
        action.assert_not_called()
        wait_until(lambda: self.window._idle_displayed)

    def test_preview_failure_shows_actionable_message_without_reconnect_loop(self):
        self.meter.fail_measurement = True
        self.window.hardware_connection_manager.connect_measurement_hardware().result(timeout=2)
        wait_until(lambda: "Live preview unavailable" in self.window.reading_status_label.text())
        self.assertIn("Reconnect the ILM", self.window.reading_status_label.text())
        self.assertFalse(self.window.idle_live.timer.isActive())
        self.assertEqual(self.meter.samples, 1)
        self.assertFalse(self.window.hardware_live_indicator.isVisible())
        self.assertIsNone(self.window.hardware_pending_token)


if __name__ == "__main__":
    unittest.main()
