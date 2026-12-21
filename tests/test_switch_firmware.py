import json
import os
import socket
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QObject, pyqtSignal
from PyQt5.QtWidgets import QApplication

from application.hardware_connection import HardwareConnectionManager
from application.switch_firmware import SwitchFirmwareController
from application.database_primary_workflow import DatabasePrimaryRunWorkflow
from domain.database_records import SwitchSpec, UnitSpec
from domain.operator_session import OperatorSession
from domain.switch_firmware import parse_switch_firmware
from hardware.factory import HardwareFactory
from hardware.optical_switch import SantecOpticalSwitch
from hardware.santec_firmware import SantecFirmwareClient
from ilm_app import MainWindow
from infrastructure.database.memory_repositories import InMemoryRepositories
from infrastructure.database.sql_repositories import SqlRepositories
from tests import test_hardware_connection as connection_fakes
from tests import test_switch_band as band_fakes
from ui.switch_firmware import SwitchFirmwareDialog
from tests.test_switch_boards import single_board_client


NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
BODY = (
    "$ fw\r\nVersion: 00.00.00\r\nBuilt on: 2026/11/25\r\n"
    "Built by: sample.builder@example.test\r\nHash: 0123456789abcdef0123456789abcdef01234567\r\n"
    "FW type: mems_rsc_base\r\n"
)


def info():
    return parse_switch_firmware(BODY, NOW)


class FirmwareParserTests(unittest.TestCase):
    def test_all_screenshot_fields_preserved_with_zero_version_and_date_only(self):
        result = info()
        self.assertEqual(result.version, "00.00.00")
        self.assertEqual(result.build_date, "2026-11-25")
        self.assertEqual(result.firmware_type, "mems_rsc_base")
        self.assertEqual(result.built_by, "sample.builder@example.test")
        self.assertEqual(result.build_hash, "0123456789abcdef0123456789abcdef01234567")
        self.assertEqual(result.source_command, "fw")
        self.assertEqual(result.raw_text, BODY)
        self.assertEqual(result.queried_at_utc, "2026-12-01T12:00:00Z")

    def test_partial_firmware_does_not_invent_optional_details(self):
        result = parse_switch_firmware("Version: 00.00.00", NOW)
        self.assertIsNone(result.build_date)
        self.assertIsNone(result.built_by)
        self.assertIsNone(result.build_hash)
        self.assertIsNone(result.firmware_type)

    def test_rejection_missing_version_and_duplicate_labels_are_not_observations(self):
        for text in ("", "Unknown command fw", "Built by: AT", "Version: 1\nVersion: 2",
                     "Version: 1\nError: unsupported"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_switch_firmware(text, NOW)

    def test_unrecognized_date_stays_in_raw_text_without_timezone_guess(self):
        result = parse_switch_firmware("Version: 1\nBuilt on: unknown", NOW)
        self.assertIsNone(result.build_date)
        self.assertIn("unknown", result.raw_text)


class FirmwareHardwareTests(unittest.TestCase):
    def test_multiline_footer_query_uses_only_fw_and_handles_idle_packet_gap(self):
        connection = band_fakes.BandSocket([
            b"Version: 00.00.00\r\n", socket.timeout(),
            b"Built on: 2026/11/25\r\nFW type: mems_rsc_base\r\n\x03\x00",
            b"\x00\x04",
        ])
        result = SantecFirmwareClient(socket_factory=lambda *_: connection).query("192.0.2.15")
        self.assertEqual(result.firmware_type, "mems_rsc_base")
        self.assertEqual(connection.sent, [b"fw\r\n"])
        self.assertTrue(result.raw_text.endswith("FW type: mems_rsc_base\r\n"))
        self.assertTrue(connection.closed)

    def test_nonzero_status_binary_and_missing_version_fail_closed(self):
        for reply in (BODY.encode() + b"\x03\xfb\xff\x04", b"\x03\x00\x00\x04",
                      b"Version: 1\r\n\x03\x00", b"0\r\n\x03\x00\x00\x04"):
            with self.subTest(reply=reply):
                connection = band_fakes.BandSocket(reply)
                client = SantecFirmwareClient(socket_factory=lambda *_: connection)
                with self.assertRaises(ValueError):
                    client.query("192.0.2.15")
                self.assertTrue(connection.closed)

    def test_osx100_does_not_query_ip_or_open_cli(self):
        client = MagicMock()
        adapter = SantecOpticalSwitch(firmware_client=client, boards_client=single_board_client())
        adapter.instrument = MagicMock()
        adapter.model = "OSX-100"
        adapter.get_ip_address = MagicMock()
        with self.assertRaises(ValueError):
            adapter.get_cli_firmware()
        adapter.get_ip_address.assert_not_called()
        client.query.assert_not_called()

    def test_osx150_uses_fresh_ip_without_scpi_routing_commands(self):
        client = MagicMock()
        client.query.return_value = info()
        adapter = SantecOpticalSwitch(firmware_client=client, boards_client=single_board_client())
        adapter.instrument = MagicMock()
        adapter.model = "OSX-150"
        adapter.get_ip_address = MagicMock(return_value="192.0.2.15")
        self.assertEqual(adapter.get_cli_firmware(), info())
        client.query.assert_called_once_with("192.0.2.15")
        adapter.instrument.write.assert_not_called()

    def test_unset_ip_opens_no_socket(self):
        factory = MagicMock()
        with self.assertRaises(ValueError):
            SantecFirmwareClient(socket_factory=factory).query("192.168.99.10")
        factory.assert_not_called()

    def test_query_failure_releases_switch_lease_without_disconnecting_usb(self):
        switch = connection_fakes.FakeSwitch()
        switch.get_cli_firmware = MagicMock(side_effect=ValueError("unsupported fw"))
        manager = HardwareConnectionManager(HardwareFactory(switch_factory=lambda: switch))
        self.addCleanup(manager.close_all)
        manager.connect_switch().result(timeout=2)
        with self.assertRaises(ValueError):
            manager.request_switch_firmware("test").result(timeout=2)
        self.assertTrue(manager.switch_ready)
        self.assertEqual(switch.close_count, 0)


class FakeFirmwareManager(QObject):
    switch_firmware_query_finished = pyqtSignal(str, object, object)

    def __init__(self):
        super().__init__()
        self.requests = []

    def request_switch_firmware(self, operation_id):
        self.requests.append(operation_id)


class FirmwareUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        window = MainWindow(operator_session=OperatorSession("AT", 99))
        self.addCleanup(window.close)
        window.hardware_main_board_serial.setText("MAIN-1")
        window.hardware_switch_serial.setText("PHYSICAL-7")
        return window

    def test_controller_single_inflight_and_disconnect_discards_late_result(self):
        manager = FakeFirmwareManager()
        controller = SwitchFirmwareController(manager)
        controller.request()
        controller.request()
        self.assertEqual(len(manager.requests), 1)
        controller.reset()
        manager.switch_firmware_query_finished.emit(manager.requests[0], info(), None)
        self.assertIsNone(controller.observation)

    def test_failed_refresh_cannot_present_cached_firmware_as_fresh(self):
        manager = FakeFirmwareManager()
        controller = SwitchFirmwareController(manager)
        controller.observation = info()
        controller.request()
        self.assertIsNone(controller.observation)
        manager.switch_firmware_query_finished.emit(manager.requests[-1], None, ValueError("offline"))
        self.assertEqual(controller.snapshot(), {"status": "unavailable", "details": None})

    def test_fresh_start_is_bound_to_physical_serial_and_setup_change_cancels(self):
        window = self.window()
        with patch.object(window, "_band_connected", return_value=True), patch.object(
            window.switch_firmware_controller, "request"
        ) as request:
            self.assertFalse(window._firmware_start_gate(None, False))
            request.assert_called_once()
            window.hardware_switch_serial.setText("PHYSICAL-8")
            window.switch_firmware_controller.observation = info()
            window._firmware_finished()
            self.assertIsNone(window._pending_firmware_start)
            self.assertIsNone(window._cli_firmware_for_new_run())

    def test_query_failure_still_resumes_run_without_firmware_metadata(self):
        window = self.window()
        callbacks = []
        controller = window.switch_firmware_controller
        with patch.object(window, "_band_connected", return_value=True), patch.object(controller, "request"), patch(
            "ui.switch_firmware.QTimer.singleShot", side_effect=lambda delay, callback: callbacks.append(callback)
        ):
            self.assertFalse(window._firmware_start_gate([1], False))
            controller.error = "fw unavailable"
            window._firmware_finished()
            with patch.object(window, "start_hardware") as start:
                callbacks[-1]()
            start.assert_called_once_with([1], False)
            self.assertTrue(window._firmware_start_gate([1], False))
            self.assertIsNone(window._cli_firmware_for_new_run())

    def test_successful_start_uses_fresh_observation_without_requery_loop(self):
        window = self.window()
        callbacks, snapshots = [], []
        controller = window.switch_firmware_controller
        with patch.object(window, "_band_connected", return_value=True), patch.object(controller, "request") as request, patch(
            "ui.switch_firmware.QTimer.singleShot", side_effect=lambda delay, callback: callbacks.append(callback)
        ), patch.object(window, "_start_hardware", side_effect=lambda **kwargs: (
            window._firmware_start_gate(None, False),
            snapshots.append(window._cli_firmware_for_new_run()),
        )):
            self.assertFalse(window._firmware_start_gate(None, False))
            controller.observation = info()
            window._firmware_finished()
            callbacks[0]()
        self.assertEqual(snapshots, [info().as_dict()])
        self.assertEqual(window.hardware_switch_serial.text(), "PHYSICAL-7")
        request.assert_called_once()

    def test_clear_cancels_deferred_start_and_retains_connection_observation_for_view(self):
        window = self.window()
        controller = window.switch_firmware_controller
        callbacks = []
        with patch.object(window, "_band_connected", return_value=True), patch.object(controller, "request"), patch(
            "ui.switch_firmware.QTimer.singleShot", side_effect=lambda delay, callback: callbacks.append(callback)
        ):
            window._firmware_start_gate(None, False)
            controller.observation = info()
            window._firmware_finished()
            window.clear_workspace(confirm=False)
        with patch.object(window, "start_hardware") as start:
            callbacks[0]()
        start.assert_not_called()
        self.assertEqual(controller.observation, info())

    def test_osx100_start_skips_fw_collection(self):
        window = self.window()
        with patch.object(window, "_band_connected", return_value=False), patch.object(
            window.switch_firmware_controller, "request"
        ) as request:
            self.assertTrue(window._firmware_start_gate(None, False))
        request.assert_not_called()

    def test_details_view_is_read_only_and_never_writes_repository(self):
        window = self.window()
        window.database_workflow = MagicMock()
        dialog = SwitchFirmwareDialog(window)
        self.assertTrue(dialog.details.isReadOnly())
        self.assertIn("No connected OSX-150", dialog.details.toPlainText())
        self.assertIn("not an automatic physical-switch identification", dialog.details.toPlainText())
        self.assertEqual(window.database_workflow.mock_calls, [])
        dialog.close()


class FirmwareRepositoryTests(unittest.TestCase):
    def test_switch_latest_preserves_firmware_notes_and_scpi_value_on_failed_query(self):
        repository = InMemoryRepositories()
        first = repository.get_or_create(SwitchSpec("SW-1", "OSX-150", 48, "03.00.186", "Keep", info().as_dict()))
        second = repository.get_or_create(SwitchSpec("SW-1", "OSX-150", 48, "03.00.186"))
        self.assertEqual(first.switch_id, second.switch_id)
        self.assertEqual(second.cli_firmware["version"], "00.00.00")
        self.assertEqual(second.firmware_version, "03.00.186")
        self.assertEqual(second.notes, "Keep")
        self.assertEqual(repository.units, {})

    def test_malformed_snapshot_and_osx100_cli_metadata_are_rejected(self):
        with self.assertRaises(ValueError):
            SwitchSpec("SW-1", "OSX-100", 48, cli_firmware=info().as_dict())
        with self.assertRaises(ValueError):
            SwitchSpec("SW-1", "OSX-150", 48, cli_firmware={**info().as_dict(), "version": ""})

    def test_sql_maps_cli_json_without_replacing_scpi_firmware(self):
        row = (7, "SW-7", "OSX-150", 48, "03.00.186", "Keep", json.dumps(info().as_dict()))
        record = SqlRepositories._switch_record(row)
        self.assertEqual(record.cli_firmware["version"], "00.00.00")
        self.assertEqual(record.firmware_version, "03.00.186")
        self.assertEqual(record.switch_serial, "SW-7")

    def test_sql_update_uses_parameters_and_preserves_json_when_absent(self):
        class Cursor:
            def __init__(self):
                self.calls = []
                self.rows = [(7,), (7, "SW-7", "OSX-150", 48, "SCPI", "Keep", json.dumps(info().as_dict()))]

            def execute(self, sql, *parameters):
                self.calls.append((sql, parameters))
                return self

            def fetchone(self):
                return self.rows.pop(0)

        class Factory:
            @contextmanager
            def transaction(self):
                yield cursor

        cursor = Cursor()
        result = SqlRepositories(Factory()).get_or_create(SwitchSpec("SW-7", "OSX-150", 48, "SCPI"))
        sql, parameters = cursor.calls[1]
        self.assertIn("COALESCE(?, cli_firmware_json)", sql)
        self.assertIsNone(parameters[3])
        self.assertEqual(parameters[-1], 7)
        self.assertEqual(result.notes, "Keep")
        self.assertEqual(result.cli_firmware["version"], "00.00.00")


class FirmwareRunHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.repository = InMemoryRepositories()
        self.workflow = DatabasePrimaryRunWorkflow(
            self.repository, readiness_check=lambda: SimpleNamespace(ready=True)
        )

    def start(self, board, firmware, allow_pairing=False):
        return self.workflow.start_new_run(
            unit_spec=UnitSpec(board, "OSX-150-1A-002-09-FA-00B-3H", 2, "OSX-150"),
            switch_spec=SwitchSpec("PHYSICAL-SW-7", "OSX-150", 4, "03.00.186", cli_firmware=firmware),
            installed_by="AT", initial_channel_map={1: 1, 2: 2}, tested_by="AT",
            wavelength_mode="SM", operating_band="O band", application_version="test",
            measurement_hardware={"switch": {
                "firmware": "03.00.186",
            }},
            limit_snapshot={"model": "OSX-150", "wavelength_mode": "SM", "too_good_below_db": 0.5,
                            "warning_enabled": True, "warning_above_db": 2.25, "fail_above_db": 2.5},
            part_number_snapshot="OSX-150-1A-002-09-FA-00B-3H", front_panel_channel_count=2,
            station_number=99, run_purpose="engineering", allow_new_hardware_pairing=allow_pairing,
        )

    def test_physical_switch_retains_identity_across_units_and_old_run_keeps_snapshot(self):
        old = info().as_dict()
        current = replace(info(), version="00.00.01").as_dict()
        first = self.start("MAIN-1", old)
        second = self.start("MAIN-2", current, allow_pairing=True)
        self.assertEqual(first.switch.switch_id, second.switch.switch_id)
        self.assertNotEqual(first.unit.unit_id, second.unit.unit_id)
        loaded = self.workflow.load_run(first.run.run_id)
        self.assertEqual(loaded.run.measurement_hardware["switch"]["cli_firmware"]["version"], "00.00.00")
        self.assertEqual(loaded.switch.cli_firmware["version"], "00.00.01")
        self.assertFalse(hasattr(loaded.unit, "cli_firmware"))

    def test_failed_collection_preserves_latest_switch_but_does_not_fake_run_snapshot(self):
        first = self.start("MAIN-1", info().as_dict())
        second = self.start("MAIN-1", None)
        self.assertEqual(second.switch.switch_id, first.switch.switch_id)
        self.assertEqual(second.switch.cli_firmware["version"], "00.00.00")
        self.assertIsNone(second.run.measurement_hardware["switch"]["cli_firmware"])
        self.assertEqual(second.run.measurement_hardware["switch"]["cli_firmware_status"], "unavailable")

    def test_historical_details_use_run_snapshot_instead_of_latest_switch_firmware(self):
        first = self.start("MAIN-1", info().as_dict())
        self.start("MAIN-2", replace(info(), version="00.00.01").as_dict(), allow_pairing=True)
        context = self.workflow.load_run(first.run.run_id)
        window = MainWindow(database_workflow=self.workflow)
        self.addCleanup(window.close)
        window._apply_database_run_context(context)
        guarded = MagicMock()
        window.database_workflow = guarded
        dialog = SwitchFirmwareDialog(window)
        text = dialog.details.toPlainText()
        self.assertIn("Version: 00.00.00", text)
        self.assertNotIn("Version: 00.00.01", text)
        self.assertIn("03.00.186", text)
        self.assertEqual(guarded.mock_calls, [])
        dialog.close()


if __name__ == "__main__":
    unittest.main()
