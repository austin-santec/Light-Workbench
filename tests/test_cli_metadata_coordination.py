"""Fake-only checks for operation-scoped IP reuse and connection-bound firmware."""

import os
import threading
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication, QMessageBox

from application.hardware_connection import HardwareConnectionManager
from application.run_preflight import RunPreflightResult
from application.database_primary_workflow import DatabasePrimaryRunWorkflow
from application.switch_firmware import SwitchFirmwareController
from domain.models import ConnectionState, DeviceCategory, DeviceInfo
from domain.operator_session import OperatorSession
from domain.switch_band import SwitchBandState
from domain.switch_metadata import SwitchMetadataResult
from domain.reference import ReferenceMethod, new_reference_snapshot
from hardware.factory import HardwareFactory
from hardware.optical_switch import SantecOpticalSwitch
from hardware.visa_errors import SwitchCommunicationError
from ilm_app import MainWindow
from infrastructure.database.memory_repositories import InMemoryRepositories
from tests.test_hardware_connection import FakeSwitch
from tests.test_switch_firmware import FakeFirmwareManager, info
from tests.test_switch_boards import single_board_client


class MetadataHardwareTests(TestCase):
    def adapter(self):
        adapter = SantecOpticalSwitch(
            band_client=MagicMock(),
            firmware_client=MagicMock(),
            boards_client=single_board_client(),
        )
        adapter.instrument = MagicMock()
        adapter.model = "OSX-150"
        adapter.get_ip_address = MagicMock(return_value="192.0.2.15")
        adapter._band_client.detect.return_value = SwitchBandState(
            "current_and_default", 0, 0, "192.0.2.15"
        )
        adapter._firmware_client.query.return_value = info()
        return adapter

    def test_combined_metadata_reads_one_ip_and_preserves_independent_results(self):
        adapter = self.adapter()
        result = adapter.get_connection_metadata()
        adapter.get_ip_address.assert_called_once_with()
        adapter._band_client.detect.assert_called_once_with("192.0.2.15")
        adapter._firmware_client.query.assert_called_once_with("192.0.2.15")
        self.assertEqual(result.firmware, info())
        self.assertEqual(result.band.current_band, 0)
        adapter.instrument.write.assert_not_called()

    def test_failed_fw_keeps_band_and_failed_band_keeps_fw(self):
        adapter = self.adapter()
        adapter._firmware_client.query.side_effect = TimeoutError("fw timeout")
        result = adapter.get_connection_metadata()
        self.assertEqual(result.band.current_band, 0)
        self.assertIsNone(result.firmware)
        self.assertIn("fw timeout", str(result.firmware_error))
        adapter._firmware_client.query.side_effect = None
        adapter._band_client.detect.side_effect = ValueError("band unsupported")
        result = adapter.get_connection_metadata()
        self.assertIsNone(result.band)
        self.assertEqual(result.firmware, info())

    def test_later_band_and_route_operations_get_fresh_ip(self):
        adapter = self.adapter()
        adapter.get_ip_address.side_effect = ["192.0.2.15", "192.0.2.16", "192.0.2.17"]
        adapter.get_connection_metadata()
        adapter._band_client.read.return_value = 0
        self.assertEqual(adapter.read_current_band(), 0)
        adapter._band_client.read.assert_called_once_with("192.0.2.16", "mems.band")
        adapter._cli_router = MagicMock()
        adapter._cli_router.route.return_value.permits_provisional_measurement = False
        adapter._cli_router.route.return_value.status.value = "failed"
        adapter.set_physical_port(49)
        adapter._cli_router.route.assert_called_once_with("192.0.2.17", 49, 64)
        self.assertEqual(adapter.get_ip_address.call_count, 3)

    def test_osx100_combined_metadata_never_reads_ip(self):
        adapter = self.adapter()
        adapter.model = "OSX-100"
        with self.assertRaises(ValueError):
            adapter.get_connection_metadata()
        adapter.get_ip_address.assert_not_called()

    def test_usb_communication_failure_is_not_misclassified_as_optional_cli_failure(self):
        adapter = self.adapter()
        error = SwitchCommunicationError(SimpleNamespace(operator_message="USB unavailable"))
        adapter.get_ip_address.side_effect = error
        with self.assertRaises(SwitchCommunicationError):
            adapter.get_connection_metadata()
        adapter._band_client.detect.assert_not_called()
        adapter._firmware_client.query.assert_not_called()
        switch = FakeSwitch()
        switch.get_connection_metadata = MagicMock(side_effect=error)
        manager = HardwareConnectionManager(HardwareFactory(switch_factory=lambda: switch))
        self.addCleanup(manager.close_all)
        manager.connect_switch().result(timeout=2)
        with self.assertRaises(SwitchCommunicationError):
            manager.request_switch_metadata("band", "firmware").result(timeout=2)
        self.assertFalse(manager.switch_ready)
        self.assertEqual(switch.close_count, 1)

    def test_manager_collects_under_one_lease_and_releases_before_results(self):
        switch = FakeSwitch()
        threads = []

        def collect():
            threads.append(threading.get_ident())
            self.assertFalse(manager.switch_ready)
            return SwitchMetadataResult(SwitchBandState("current_and_default", 0, 0), firmware=info())

        switch.get_connection_metadata = MagicMock(side_effect=collect)
        manager = HardwareConnectionManager(HardwareFactory(switch_factory=lambda: switch))
        self.addCleanup(manager.close_all)
        manager.connect_switch().result(timeout=2)
        manager.request_switch_metadata("band-id", "fw-id").result(timeout=2)
        switch.get_connection_metadata.assert_called_once_with()
        self.assertTrue(manager.switch_ready)
        self.assertEqual(switch.close_count, 0)
        self.assertNotEqual(threads, [threading.get_ident()])


class FirmwareReuseTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow(operator_session=OperatorSession("AT", 99))
        self.addCleanup(self.window.close)
        self.window.hardware_main_board_serial.setText("MAIN-1")
        self.window.hardware_switch_serial.setText("SW-1")
        self.window._firmware_connection_key = ("OSX-150", "MAIN-1", "USB")
        self.manager = FakeFirmwareManager()
        self.controller = SwitchFirmwareController(self.manager, self.window)
        self.window.switch_firmware_controller = self.controller
        self.controller.finished.connect(self.window._firmware_finished)
        self.addCleanup(patch.stopall)
        patch.object(self.window, "_band_connected", return_value=True).start()
        self.callbacks = []
        patch("ui.switch_firmware.QTimer.singleShot", side_effect=lambda delay, cb: self.callbacks.append(cb)).start()

    def complete(self, error=None):
        self.manager.switch_firmware_query_finished.emit(
            self.manager.requests[-1], None if error else info(), error,
        )

    def test_repeated_start_continue_and_retest_reuse_timestamp(self):
        self.window.refresh_switch_firmware()
        self.complete()
        for retest in (False, False, True):
            self.assertTrue(self.window._firmware_start_gate([1], retest))
            self.assertEqual(self.window._cli_firmware_for_new_run(), info().as_dict())
        self.assertEqual(len(self.manager.requests), 1)

    def test_failure_is_nonblocking_without_repeated_automatic_queries(self):
        self.window.refresh_switch_firmware()
        self.complete(ValueError("unsupported fw"))
        for _ in range(3):
            self.assertTrue(self.window._firmware_start_gate(None, False))
            self.assertIsNone(self.window._cli_firmware_for_new_run())
        self.assertEqual(len(self.manager.requests), 1)

    def test_explicit_refresh_replaces_observation_and_preserves_query_time(self):
        self.window.refresh_switch_firmware()
        self.complete()
        self.window.refresh_switch_firmware()
        self.assertIsNone(self.controller.observation)
        self.complete()
        self.assertEqual(len(self.manager.requests), 2)
        self.assertEqual(self.controller.observation.queried_at_utc, info().queried_at_utc)

    def test_first_confirmation_binds_unbound_read_and_changed_serial_requeries(self):
        self.window.hardware_switch_serial.clear()
        self.window.refresh_switch_firmware()
        self.complete()
        self.window.hardware_switch_serial.setText("SW-1")
        self.assertTrue(self.window._firmware_start_gate(None, False))
        self.window.hardware_switch_serial.setText("SW-2")
        self.assertFalse(self.window._firmware_start_gate(None, False))
        self.assertEqual(len(self.manager.requests), 2)
        self.assertIsNone(self.window._cli_firmware_for_new_run())

    def test_user_edit_away_and_back_invalidates_confirmed_observation(self):
        self.window.refresh_switch_firmware()
        self.complete()
        self.window.hardware_switch_serial.setText("SW-2")
        self.window.hardware_switch_serial.textEdited.emit("SW-2")
        self.window.hardware_switch_serial.setText("SW-1")
        self.assertIsNone(self.controller.observation)
        self.assertFalse(self.window._firmware_start_gate(None, False))
        self.assertEqual(len(self.manager.requests), 2)

    def test_same_device_verification_invalidates_observation(self):
        self.window.refresh_switch_firmware()
        self.complete()
        device = DeviceInfo(
            DeviceCategory.OPTICAL_SWITCH, model="OSX-150", serial_number="MAIN-1",
            state=ConnectionState.CONNECTED,
        )
        self.window._hardware_connection_verified(device, device)
        self.assertIsNone(self.controller.observation)
        self.assertFalse(self.window._firmware_start_gate(None, False))
        self.assertEqual(len(self.manager.requests), 2)

    def test_assigned_ip_recovery_retries_failed_firmware_once(self):
        self.window.switch_band_controller.address = "192.168.99.10"
        self.window.refresh_switch_firmware()
        self.complete(ValueError("Set IP"))
        self.window.switch_band_controller.address = "192.0.2.15"
        self.window._firmware_after_band()
        self.callbacks.pop()()
        self.complete()
        self.window._firmware_after_band()
        self.assertEqual(len(self.manager.requests), 2)
        self.assertEqual(self.callbacks, [])

    def test_automatic_connection_requests_coalesce_and_explicit_band_recheck_runs(self):
        self.window._band_connection_key = self.window._firmware_connection_key
        with patch.object(self.window, "_request_band_detection") as query:
            self.window.refresh_connection_metadata()
            self.window.refresh_connection_metadata()
            query.assert_called_once_with()
            self.window.refresh_switch_band()
            self.assertEqual(query.call_count, 2)

    def test_start_joins_matching_inflight_read_without_second_fw_request(self):
        self.window.refresh_switch_firmware()
        self.assertFalse(self.window._firmware_start_gate([1], False))
        self.complete()
        self.assertEqual(len(self.manager.requests), 1)
        self.assertTrue(self.window._firmware_start_gate([1], False))

    def test_inflight_read_for_changed_context_requires_new_query(self):
        self.window.refresh_switch_firmware()
        self.window.hardware_main_board_serial.setText("MAIN-2")
        self.assertFalse(self.window._firmware_start_gate(None, False))
        self.complete()
        self.assertEqual(len(self.manager.requests), 2)
        self.assertIsNone(self.controller.observation)
        self.complete()
        self.assertTrue(self.window._firmware_start_gate(None, False))

    def test_failed_unset_ip_recheck_coordinates_fw_with_band(self):
        self.window.switch_band_controller.address = "192.168.99.10"
        self.window.refresh_switch_firmware()
        self.complete(ValueError("Set IP"))
        with patch.object(self.window.switch_band_controller, "request") as band:
            self.window._request_band_detection()
        self.assertEqual(len(self.manager.requests), 1)  # Reserved fw joins the band request.
        self.assertIsNotNone(band.call_args.kwargs["firmware_request_id"])


class LocalStartOrderingTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow(operator_session=OperatorSession("AT", 99))
        self.addCleanup(self.window.close)
        self.window.database_workflow = MagicMock()
        self.window.hardware_main_board_serial.setText("MAIN-1")
        self.window.hardware_switch_serial.setText("SW-1")
        self.window.hardware_part_number.setCurrentText("OSX-150-1A-002-09-FA-00B-3H")

    def test_failed_local_preflight_sends_no_cli_requests(self):
        with patch.object(self.window, "_authorize_hardware_start", return_value=False), patch.object(
            self.window, "_band_start_gate"
        ) as band, patch.object(self.window, "_firmware_start_gate") as fw:
            self.window.start_hardware()
        band.assert_not_called()
        fw.assert_not_called()

    def test_declined_start_sends_no_cli_requests(self):
        with patch.object(self.window, "_authorize_hardware_start", return_value=True), patch(
            "ilm_app.QMessageBox.question", return_value=QMessageBox.No
        ), patch.object(self.window, "_band_start_gate") as band, patch.object(
            self.window, "_firmware_start_gate"
        ) as fw:
            self.window.start_hardware()
        band.assert_not_called()
        fw.assert_not_called()
        self.assertIsNone(self.window._hardware_start_intent)

    def test_async_resume_does_not_repeat_confirmation_and_revalidates(self):
        window = self.window

        def band_gate(channels, retest):
            if window._pending_band_start is None:
                window._pending_band_start = (channels, retest)
                return False
            window._pending_band_start = None
            return True

        with patch.object(window, "_authorize_hardware_start", return_value=True), patch(
            "ilm_app.QMessageBox.question", return_value=QMessageBox.Yes
        ) as confirm, patch.object(window, "_band_start_gate", side_effect=band_gate), patch.object(
            window, "_firmware_start_gate", return_value=True
        ), patch.object(window, "_run_start_preflight", return_value=RunPreflightResult()) as validate, patch.object(
            window, "_prepare_band_run", return_value=None
        ):
            window.start_hardware()
            self.assertIsNotNone(window._hardware_start_intent)
            window.start_hardware()
        confirm.assert_called_once()
        validate.assert_called_once()
        self.assertIsNone(window._hardware_start_intent)

    def test_setup_change_cancels_deferred_start(self):
        window = self.window
        with patch.object(window, "_authorize_hardware_start", return_value=True), patch(
            "ilm_app.QMessageBox.question", return_value=QMessageBox.Yes
        ), patch.object(window, "_band_start_gate", return_value=False) as band:
            window._pending_band_start = (None, False)
            window.start_hardware()
            window.hardware_run_number.setValue(2)
            window.start_hardware()
        band.assert_called_once()
        self.assertIsNone(window._hardware_start_intent)
        self.assertIn("Setup changed", window.statusBar().currentMessage())

    def test_cached_metadata_start_creates_memory_run_and_keeps_readback_guard(self):
        window = self.window
        window.database_workflow = DatabasePrimaryRunWorkflow(
            InMemoryRepositories(), readiness_check=lambda: SimpleNamespace(ready=True)
        )
        window.hardware_configured_channel_count = 2
        window.reference_session.apply(
            new_reference_snapshot(0.1, 0.2, method=ReferenceMethod.CALCULATED),
            window._reference_context_key(),
        )
        window._firmware_connection_key = ("OSX-150", "MAIN-1", "USB")
        window._firmware_cache_binding = window._firmware_binding()
        window.switch_firmware_controller.observation = info()
        window.switch_firmware_controller.attempted = True
        window.switch_band_controller.state = SwitchBandState("current_and_default", 0, 0)
        with patch.object(window, "_authorize_hardware_start", return_value=True), patch(
            "ilm_app.QMessageBox.question", return_value=QMessageBox.Yes
        ), patch.object(window, "_run_start_preflight", return_value=RunPreflightResult()), patch.object(
            window, "_band_start_gate", return_value=True
        ), patch.object(window, "_band_connected", return_value=True), patch.object(
            window, "_connected_switch_model", return_value="OSX-150"
        ), patch.object(window.hardware_controller, "start") as launch:
            window.start_hardware()
        launch.assert_called_once()
        self.assertEqual(launch.call_args.args[0].expected_operating_band, "O band")
        self.assertIsNotNone(window.database_run_context)
        self.assertEqual(
            window.database_run_context.run.measurement_hardware["switch"]["cli_firmware"],
            info().as_dict(),
        )
