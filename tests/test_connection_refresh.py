"""Explicit connection verification and unit-swap isolation, without hardware."""

import os
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from application.hardware_connection import HardwareConnectionManager
from domain.hardware_connection import HardwareCapability
from domain.models import ConnectionState, DeviceCategory, DeviceInfo
from domain.operator_session import OperatorSession
from hardware.factory import HardwareFactory
from hardware.optical_switch import SantecOpticalSwitch
from hardware.power_meter import SantecPowerMeter
from ilm_app import MainWindow
from run_data import MeasurementRecord, RunData
from tests.test_ilm_app import FakePartNumberLookupController


def switch_info(serial="10001", model="OSX-100"):
    return DeviceInfo(
        category=DeviceCategory.OPTICAL_SWITCH, model=model, serial_number=serial,
        resource_address="USB0::0x2428::0xD003::SAME::INSTR",
        state=ConnectionState.CONNECTED,
    )


class RefreshSwitch:
    def __init__(self, info):
        self.info = info
        self.present = True
        self.closed = False
        self.probes = 0
        self.threads = []

    def connect(self):
        if not self.present:
            raise RuntimeError("Device unplugged")

    def verify_connection(self):
        self.threads.append(threading.get_ident())
        self.probes += 1
        if not self.present:
            raise RuntimeError("Device unplugged")
        return self.info

    def get_device_info(self, state=ConnectionState.CONNECTED, error=""):
        return self.info.with_state(state, error)

    def close(self):
        self.closed = True


class ConnectionRefreshTests(unittest.TestCase):
    def make_manager(self):
        self.old = RefreshSwitch(switch_info())
        self.replacement = RefreshSwitch(switch_info("10002"))
        self.devices = iter((self.old, self.replacement))
        self.manager = HardwareConnectionManager(
            HardwareFactory(switch_factory=lambda: next(self.devices))
        )
        self.addCleanup(self.manager.close_all)
        self.manager.connect_switch().result(timeout=2)

    def test_same_unit_uses_fresh_probe_on_owner_thread_and_retains_session(self):
        self.make_manager()
        self.manager.connect_switch().result(timeout=2)
        self.assertEqual(self.old.probes, 1)
        self.assertNotEqual(self.old.threads[0], threading.get_ident())
        self.assertFalse(self.old.closed)
        info = self.manager.snapshot(HardwareCapability.OPTICAL_SWITCH).device_info
        self.assertEqual(info.serial_number, "10001")

    def test_unplugged_session_is_closed_and_new_device_discovered_at_same_address(self):
        self.make_manager()
        self.old.present = False
        results = self.manager.connect_switch().result(timeout=2)
        self.assertFalse(results[HardwareCapability.OPTICAL_SWITCH])
        self.assertTrue(self.old.closed)
        info = self.manager.snapshot(HardwareCapability.OPTICAL_SWITCH).device_info
        self.assertEqual(info.serial_number, "10002")

    def test_identity_change_is_published_before_new_status(self):
        self.make_manager()
        events = []
        self.manager.connection_verified.connect(
            lambda previous, current: events.append(
                ("verified", previous.serial_number, current.serial_number)
            ), Qt.DirectConnection,
        )
        self.manager.device_status_changed.connect(
            lambda info: events.append(("status", info.serial_number)),
            Qt.DirectConnection,
        )
        self.old.info = switch_info("10002")
        self.manager.connect_switch().result(timeout=2)
        self.assertEqual(events, [("verified", "10001", "10002"), ("status", "10002")])

    def test_failed_rediscovery_never_reports_old_device_ready(self):
        self.make_manager()
        self.old.present = self.replacement.present = False
        results = self.manager.connect_switch().result(timeout=2)
        self.assertIn("unplugged", results[HardwareCapability.OPTICAL_SWITCH])
        self.assertFalse(self.manager.switch_ready)

    def test_explicit_connect_does_not_probe_leased_hardware(self):
        self.make_manager()
        proxy = self.manager.create_switch_proxy(
            object(), "Red Light", connect_if_needed=False
        )
        proxy.connect()
        try:
            results = self.manager.connect_all().result(timeout=2)
            self.assertTrue(all("Red Light" in message for message in results.values()))
            self.assertEqual(self.old.probes, 0)
        finally:
            proxy.close()


class AdapterRefreshTests(unittest.TestCase):
    def test_switch_verification_reads_identity_and_count_without_routing(self):
        switch = SantecOpticalSwitch()
        instrument = Mock()
        instrument.query.side_effect = ["SANTEC,OSX-100,10002,02.12.67", "56"]
        switch.instrument = instrument
        switch.address = "USB::SAME"
        switch.write_termination = "\n"
        info = switch.verify_connection()
        self.assertEqual(info.serial_number, "10002")
        self.assertEqual(info.configured_channel_count, 56)
        self.assertEqual(
            [call.args[0] for call in instrument.query.call_args_list],
            ["*IDN?", "CFG:SWT:END?"],
        )
        instrument.write.assert_not_called()

    def test_multiple_automatic_switch_candidates_require_selection(self):
        resource_manager = Mock()
        resource_manager.list_resources.return_value = (
            "USB0::0x2428::0xD003::A::INSTR",
            "USB0::0x2428::0xD00D::B::INSTR",
        )
        switch = SantecOpticalSwitch()
        with patch(
            "hardware.optical_switch.pyvisa.ResourceManager",
            return_value=resource_manager,
        ):
            with self.assertRaisesRegex(RuntimeError, "Multiple Santec switches"):
                switch.connect()
        resource_manager.open_resource.assert_not_called()
        resource_manager.close.assert_called_once()

    def test_meter_checks_usb_presence_and_open_session_without_measurement(self):
        driver = Mock()
        driver.usb_serial = "METER-1"
        driver.find_devices.return_value = [(0, "OP815", "METER-1")]
        expected = DeviceInfo(
            category=DeviceCategory.POWER_METER, serial_number="METER-1",
            state=ConnectionState.CONNECTED,
        )
        driver.get_device_info.return_value = expected
        meter = SantecPowerMeter(driver=driver)
        self.assertEqual(meter.verify_connection().serial_number, "METER-1")
        driver.current_wavelength_details.assert_called_once_with()
        driver.measure_both_wavelengths.assert_not_called()
        driver.set_remote_control.assert_not_called()
        driver.find_devices.return_value = [(0, "OP815", "METER-2")]
        with self.assertRaisesRegex(RuntimeError, "missing, changed, or ambiguous"):
            meter.verify_connection()
        self.assertEqual(driver.current_wavelength_details.call_count, 1)

    def test_multiple_meters_do_not_open_a_console_selection_prompt(self):
        driver = Mock()
        driver.find_devices.return_value = [(0, "OP815", "A"), (1, "OP815", "B")]
        with self.assertRaisesRegex(RuntimeError, "Multiple ILMs"):
            SantecPowerMeter(driver=driver).connect()
        driver.connect.assert_not_called()


class WorkspaceRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_window(self):
        self.lookup = FakePartNumberLookupController()
        self.window = MainWindow(
            part_lookup_controller=self.lookup,
            operator_session=OperatorSession("AT", 99),
        )
        self.addCleanup(self.window.close)
        return self.window

    def load_run(self, window, serial="10001"):
        window.run_data = RunData(
            Path("saved.csv"), [MeasurementRecord(1, 1.0, 1.1, 1)],
            {"Main board serial": serial,
             "Part number": "OSX-100-1A-048-09-FA-00B-3H"},
        )
        window.hardware_main_board_serial.setText(serial)
        window.hardware_switch_serial.setText("OLD-SWITCH")
        window.hardware_part_number.setCurrentText(window.run_data.metadata["Part number"])
        window.table.setRowCount(1)
        window.comparison_run_data = window.run_data
        window.replacement_analysis = object()

    def test_confirmed_swap_clears_every_run_view_then_autofills_new_unit(self):
        window = self.make_window()
        self.load_run(window)
        self.lookup.start("10001", Path("old"))
        window._active_part_lookup_request = 1
        window._pending_band_start = ((1,), False)
        window.switch_band_controller._request_id = "old-band"
        window.switch_firmware_controller._request_id = "old-fw"
        with patch.object(
            window.hardware_connection_manager, "close_all"
        ) as disconnect, patch.object(
            window.reference_session, "invalidate"
        ) as invalidate:
            window._hardware_connection_verified(switch_info(), switch_info("10002"))
            window._hardware_device_status_changed(switch_info("10002"))
            disconnect.assert_not_called()
            invalidate.assert_not_called()
        self.assertIsNone(window.run_data)
        self.assertIsNone(window.comparison_run_data)
        self.assertIsNone(window.replacement_analysis)
        self.assertEqual(window.table.rowCount(), 0)
        self.assertEqual(window.hardware_main_board_serial.text(), "10002")
        self.assertEqual(window.hardware_switch_serial.text(), "")
        self.assertEqual(window.hardware_tested_by.text(), "AT")
        self.assertEqual(window.hardware_station_number.value(), 99)
        self.assertEqual(window.hardware_run_number.value(), 1)
        self.assertIsNone(window._pending_band_start)
        self.assertIsNone(window.switch_band_controller._request_id)
        self.assertIsNone(window.switch_firmware_controller._request_id)
        window.hardware_connection_manager.switch_band_operation_finished.emit(
            "old-band", "detect", object(), None
        )
        window.hardware_connection_manager.switch_firmware_query_finished.emit(
            "old-fw", object(), None
        )
        self.assertIsNone(window.switch_band_controller.state)
        self.assertIsNone(window.switch_firmware_controller.observation)
        self.lookup.succeeded.emit(1, "10001", "OLD-PART")
        self.assertEqual(window.hardware_part_number.currentText(), "")
        request_id, serial, _ = self.lookup.requests[-1]
        self.lookup.succeeded.emit(request_id, serial, "OSX-100-NEW-PART")
        self.assertEqual(window.hardware_part_number.currentText(), "OSX-100-NEW-PART")

    def test_same_unit_keeps_loaded_run_and_table(self):
        window = self.make_window()
        self.load_run(window)
        run = window.run_data
        window._hardware_connection_verified(switch_info(), switch_info())
        window._hardware_device_status_changed(switch_info())
        self.assertIs(window.run_data, run)
        self.assertEqual(window.table.rowCount(), 1)
        self.assertEqual(window.hardware_switch_serial.text(), "OLD-SWITCH")

    def test_real_manager_queued_signals_clear_swapped_run_before_autofill(self):
        window = self.make_window()
        old = RefreshSwitch(switch_info())
        new = RefreshSwitch(switch_info("10002"))
        devices = iter((old, new))
        window.hardware_connection_manager.hardware_factory = HardwareFactory(
            switch_factory=lambda: next(devices),
        )
        self.load_run(window)
        window.hardware_connection_manager.connect_switch().result(timeout=2)
        self.app.processEvents()
        self.assertIsNotNone(window.run_data)
        old.present = False
        window._start_hardware_connection_operation(
            window.hardware_connection_manager.connect_switch
        )
        # Queue a barrier behind the explicit operation; real hardware is never used.
        window.hardware_connection_manager._submit(lambda: None).result(timeout=2)
        self.app.processEvents()
        self.assertIsNone(window.run_data)
        self.assertEqual(window.table.rowCount(), 0)
        self.assertEqual(window.hardware_main_board_serial.text(), "10002")
        self.assertFalse(window._hardware_connection_operation_active)

    def test_same_serial_with_changed_model_clears_workspace(self):
        window = self.make_window()
        self.load_run(window)
        window._hardware_connection_verified(switch_info(), switch_info(model="OSX-150"))
        window._hardware_device_status_changed(switch_info(model="OSX-150"))
        self.assertIsNone(window.run_data)
        self.assertEqual(self.lookup.requests[-1][2].name, "OSX-150")

    def test_same_unit_keeps_inflight_matching_part_lookup(self):
        window = self.make_window()
        window._hardware_device_status_changed(switch_info())
        request_id = self.lookup.requests[-1][0]
        window._hardware_connection_verified(switch_info(), switch_info())
        window._hardware_device_status_changed(switch_info())
        self.lookup.succeeded.emit(request_id, "10001", "CURRENT-PART")
        self.assertEqual(window.hardware_part_number.currentText(), "CURRENT-PART")

    def test_explicit_verification_refills_manually_cleared_workspace(self):
        window = self.make_window()
        window._hardware_device_status_changed(switch_info())
        window.clear_workspace(confirm=False)
        self.assertEqual(window.hardware_main_board_serial.text(), "")
        window._hardware_connection_verified(switch_info(), switch_info())
        window._hardware_device_status_changed(switch_info())
        self.assertEqual(window.hardware_main_board_serial.text(), "10001")

    def test_changed_meter_identity_invalidates_reference_without_clearing_run(self):
        window = self.make_window()
        self.load_run(window)
        run = window.run_data
        old = DeviceInfo(
            category=DeviceCategory.POWER_METER, model="OP815", serial_number="M1"
        )
        new = DeviceInfo(
            category=DeviceCategory.POWER_METER, model="OP815", serial_number="M2"
        )
        with patch.object(window, "invalidate_reference") as invalidate:
            window._hardware_connection_verified(old, new)
        self.assertTrue(invalidate.call_args.kwargs["clear_all"])
        self.assertIs(window.run_data, run)

    def test_first_connect_clears_incompatible_loaded_history(self):
        window = self.make_window()
        self.load_run(window)
        window._hardware_connection_verified(
            DeviceInfo(category=DeviceCategory.OPTICAL_SWITCH), switch_info("10002")
        )
        window._hardware_device_status_changed(switch_info("10002"))
        self.assertIsNone(window.run_data)
        self.assertEqual(window.hardware_main_board_serial.text(), "10002")

    def test_unconfirmed_disconnect_retains_history(self):
        window = self.make_window()
        self.load_run(window)
        run = window.run_data
        window._hardware_device_status_changed(
            switch_info().with_state(ConnectionState.DISCONNECTED)
        )
        self.assertIs(window.run_data, run)
        self.assertEqual(window.table.rowCount(), 1)

    def test_pending_save_prevents_connect_and_readiness_during_verification(self):
        window = self.make_window()
        operation = Mock()
        window.database_pending_measurement = object()
        with patch("ilm_app.QMessageBox.warning"):
            window._start_hardware_connection_operation(operation)
        operation.assert_not_called()
        window.database_pending_measurement = None
        window._start_hardware_connection_operation(operation)
        operation.assert_called_once_with()
        self.assertTrue(window._hardware_connection_operation_active)
        self.assertFalse(window.start_hardware_button.isEnabled())
        self.assertFalse(window.load_run_button.isEnabled())
        with patch.object(window.run_repository, "load_csv") as load:
            window.load_path(Path("old.csv"))
        load.assert_not_called()
        with patch.object(window, "_band_start_gate") as gate:
            window.start_hardware()
        gate.assert_not_called()
        window._hardware_connection_operation_finished("Connect", {})
        self.assertFalse(window._hardware_connection_operation_active)


if __name__ == "__main__":
    unittest.main()
