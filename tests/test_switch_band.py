import os
import socket
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QObject, pyqtSignal
from PyQt5.QtWidgets import QApplication, QLabel, QPushButton

from application.hardware_connection import HardwareConnectionManager
from application.measurement_worker import MeasurementWorker
from application.switch_band import SwitchBandController
from domain.models import PendingMeasurementToken, ProvisionalMeasurement
from domain.operator_session import OperatorSession
from domain.switch_band import (
    BandConnectionError, BandVerificationError, SwitchBandState,
)
from hardware.factory import HardwareFactory
from hardware.optical_switch import SantecOpticalSwitch
from hardware.santec_band import SantecBandClient
from ilm_app import MainWindow
from run_data import RunData
from tests import test_effective_replacement_analysis as projection_fakes
from tests import test_hardware_connection as connection_fakes
from tests import test_measurement_worker as worker_fakes
from ui.switch_band import BandChangeDialog, BandReadinessDialog


class BandSocket:
    def __init__(self, response):
        self.chunks = list(response) if isinstance(response, list) else [response]
        self.sent = []
        self.closed = False

    def settimeout(self, value):
        pass

    def sendall(self, payload):
        self.sent.append(payload)

    def recv(self, count):
        if not self.chunks:
            return b""
        value = self.chunks.pop(0)
        if isinstance(value, Exception):
            raise value
        return value

    def close(self):
        self.closed = True


class BandClientTests(unittest.TestCase):
    def client(self, *responses):
        sockets = [BandSocket(response) for response in responses]
        factory = MagicMock(side_effect=sockets)
        return SantecBandClient(socket_factory=factory), sockets, factory

    def test_detect_current_and_default_with_strict_echo_handling(self):
        client, sockets, factory = self.client(
            [b"readreg mems.dband\r\n", b"0\r\n", socket.timeout()],
            b"mems.band = 1\r\n",
        )
        state = client.detect("192.0.2.15")
        self.assertEqual(state, SwitchBandState("current_and_default", 0, 1, "192.0.2.15"))
        self.assertEqual(sockets[0].sent, [b"readreg mems.dband\r\n"])
        self.assertEqual(sockets[1].sent, [b"readreg mems.band\r\n"])
        self.assertTrue(all(item.closed for item in sockets))
        self.assertEqual(factory.call_args.args[0], ("192.0.2.15", 2323))

    def test_only_explicit_unsupported_register_selects_default_only(self):
        client, _, _ = self.client(b"Unknown register mems.dband\n", b"1\n")
        state = client.detect("192.0.2.15")
        self.assertEqual(state.capability, "default_only")
        self.assertEqual(state.default_band, 1)
        self.assertIsNone(state.current_band)
        for response in (b"2\n", b"unknown command readreg\n", b"Invalid register value mems.dband\n", b"\x03\x00\x01", socket.timeout()):
            with self.subTest(response=response):
                client, sockets, factory = self.client(response)
                with self.assertRaises((ValueError, OSError)):
                    client.detect("192.0.2.15")
                self.assertEqual(factory.call_count, 1)
                self.assertTrue(sockets[0].closed)

    def test_unset_ip_never_opens_a_socket(self):
        client, _, factory = self.client()
        with self.assertRaises(ValueError):
            client.detect("192.168.99.10")
        factory.assert_not_called()

    def test_recorded_default_only_replies_include_binary_status_footer(self):
        client, sockets, _ = self.client(
            b"Error: Invalid register address\r\n\x03\xfb\xff\x04",
            b"0\r\n\x03\x00\x00\x04",
        )
        state = client.detect("192.0.2.15")
        self.assertEqual(state.capability, "default_only")
        self.assertEqual(state.default_band, 0)
        self.assertIsNone(state.current_band)
        self.assertEqual(sockets[0].sent, [b"readreg mems.dband\r\n"])
        self.assertEqual(sockets[1].sent, [b"readreg mems.band\r\n"])

    def test_success_footer_and_fragmented_reply_preserve_text_value(self):
        for value in (0, 1):
            client, _, _ = self.client([
                b"readreg mems.band\r\n", str(value).encode() + b"\r\n\x03",
                b"\x00", b"\x00\x04",
            ])
            self.assertEqual(client.read("192.0.2.15", "mems.band"), value)

    def test_dual_register_detection_accepts_success_status_footers(self):
        client, _, _ = self.client(
            b"0\r\n\x03\x00\x00\x04", b"1\r\n\x03\x00\x00\x04"
        )
        state = client.detect("192.0.2.15")
        self.assertEqual(state.capability, "current_and_default")
        self.assertEqual(state.default_band, 0)
        self.assertEqual(state.current_band, 1)

    def test_invalid_register_address_is_exact_unsupported_response(self):
        client, _, _ = self.client(b"Error: Invalid register address\r\n", b"1\r\n")
        self.assertEqual(client.detect("192.0.2.15").default_band, 1)

    def test_status_footer_never_becomes_a_band_value(self):
        for response in (
            b"\x03\x00\x00\x04", b"0\r\n\x03\x00",
            b"0\r\n\x03\xfb\xff\x04", b"0\r\n\x03\x01\x00\x04",
            b"0\r\n\x80\x03\x00\x00\x04",
        ):
            with self.subTest(response=response):
                client, _, _ = self.client(response)
                with self.assertRaises(ValueError):
                    client.read("192.0.2.15", "mems.band")

    def test_failed_read_status_does_not_identify_default_only_board(self):
        client, _, factory = self.client(b"Error: Invalid register value\r\n\x03\xfb\xff\x04")
        with self.assertRaises(ValueError):
            client.detect("192.0.2.15")
        self.assertEqual(factory.call_count, 1)

    def test_failed_write_status_stops_before_readback(self):
        client, _, factory = self.client(b"\x03\xfb\xff\x04")
        with self.assertRaises(ValueError):
            client.write("192.0.2.15", SwitchBandState("current_and_default", 0, 0), "current", 1)
        self.assertEqual(factory.call_count, 1)

    def test_change_current_reads_back_without_changing_default(self):
        client, sockets, _ = self.client(b"OK\n", b"0\n", b"1\n")
        result = client.write("192.0.2.15", SwitchBandState("current_and_default", 0, 0), "current", 1)
        self.assertEqual(result.current_band, 1)
        self.assertEqual(result.default_band, 0)
        self.assertEqual(sockets[0].sent, [b"writereg mems.band 1\r\n"])

    def test_change_default_uses_correct_register_for_each_board(self):
        client, sockets, _ = self.client(b"OK\n", b"1\n", b"0\n")
        result = client.write("192.0.2.15", SwitchBandState("current_and_default", 0, 0), "default", 1)
        self.assertEqual(result.default_band, 1)
        self.assertEqual(result.current_band, 0)
        self.assertEqual(sockets[0].sent, [b"writereg mems.dband 1\r\n"])
        client, sockets, _ = self.client(b"OK\n", b"Unknown register\n", b"1\n")
        result = client.write("192.0.2.15", SwitchBandState("default_only", 0), "default", 1)
        self.assertIsNone(result.current_band)
        self.assertEqual(sockets[0].sent, [b"writereg mems.band 1\r\n"])

    def test_rejects_wrong_readback_and_implicit_changes_to_other_band(self):
        for responses in ((b"OK\n", b"0\n", b"0\n"), (b"OK\n", b"1\n", b"1\n")):
            client, _, _ = self.client(*responses)
            with self.assertRaises(ValueError):
                client.write("192.0.2.15", SwitchBandState("current_and_default", 0, 0), "current", 1)
        client, _, factory = self.client()
        with self.assertRaises(ValueError):
            client.write("192.0.2.15", SwitchBandState("default_only", 0), "current", 1)
        factory.assert_not_called()

    def test_adapter_queries_current_ip_and_preserves_channel_routing(self):
        client = MagicMock()
        adapter = SantecOpticalSwitch(band_client=client)
        adapter.instrument = MagicMock()
        adapter.model = "OSX-150"
        adapter.get_ip_address = MagicMock(return_value="192.0.2.15")
        adapter.get_band_state()
        client.detect.assert_called_once_with("192.0.2.15")
        adapter.instrument.write.assert_not_called()
        adapter.get_ip_address.return_value = "192.0.2.16"
        adapter.read_current_band()
        client.read.assert_called_once_with("192.0.2.16", "mems.band")


class FakeBandManager(QObject):
    switch_band_operation_finished = pyqtSignal(str, str, object, object)

    def __init__(self):
        super().__init__()
        self.requests = []

    def request_switch_band(self, request_id, operation, value):
        self.requests.append((request_id, operation, value))


class BandWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        window = MainWindow(operator_session=OperatorSession("AT", 99))
        self.addCleanup(window.close)
        return window

    def test_controller_rejects_late_results_and_requires_boot_confirmation(self):
        manager = FakeBandManager()
        controller = SwitchBandController(manager)
        controller.request()
        request_id = manager.requests[-1][0]
        controller.reset()
        manager.switch_band_operation_finished.emit(request_id, "detect", SwitchBandState("default_only", 1), None)
        self.assertIsNone(controller.state)
        controller.request()
        request_id = manager.requests[-1][0]
        manager.switch_band_operation_finished.emit(request_id, "detect", SwitchBandState("default_only", 1), None)
        self.assertIsNone(controller.effective_band)
        controller.confirm_boot()
        self.assertEqual(controller.effective_band, "C band")
        controller.continue_manually()
        self.assertIsNone(controller.effective_band)

    def test_readiness_dialog_shows_address_or_unavailable_and_all_choices(self):
        for address in ("192.168.99.10", ""):
            dialog = BandReadinessDialog(address, "test query failure")
            labels = " ".join(item.text() for item in dialog.findChildren(QLabel))
            self.assertIn(address or "Unavailable", labels)
            self.assertIn("test query failure", labels)
            self.assertEqual(
                [button.text() for button in dialog.findChildren(QPushButton)],
                ["Recheck IP", "Continue Without", "Cancel"],
            )
            dialog.close()

    def test_change_dialog_offers_both_registers_only_on_dual_board(self):
        for capability, current, count in (("default_only", None, 1), ("current_and_default", 0, 2)):
            dialog = BandChangeDialog(SwitchBandState(capability, 0, current))
            self.assertEqual(dialog.target.count(), count)
            self.assertEqual(dialog.target.itemData(count - 1), "default")
            dialog.close()

    def test_assigned_ip_success_has_no_readiness_popup_and_keeps_loaded_band(self):
        window = self.window()
        window.run_data = RunData(Path("test.csv"), [], {"Operating band": "O band"})
        window.hardware_operating_band.setCurrentText("O band")
        state = SwitchBandState("current_and_default", 0, 1, "192.0.2.15")
        window.switch_band_controller.state = state
        with patch("ui.switch_band_workflow.BandReadinessDialog") as prompt:
            window._band_operation_finished("detect", state, None)
            window._refresh_band_controls()
        prompt.assert_not_called()
        self.assertEqual(window.hardware_operating_band.currentText(), "O band")
        self.assertFalse(window.hardware_operating_band.isEnabled())

    def test_manual_fallback_retains_user_selection_and_records_source(self):
        window = self.window()
        window.hardware_operating_band.setCurrentText("C band")
        controller = window.switch_band_controller
        controller.address = "192.168.99.10"
        with patch("ui.switch_band_workflow.BandReadinessDialog") as prompt:
            prompt.return_value.choice = "manual"
            window._band_operation_finished("detect", None, ValueError("Unset IP"))
        self.assertTrue(controller.manual)
        with patch.object(window, "_band_connected", return_value=True), patch(
            "ui.switch_band_workflow.QMessageBox.question", return_value=16384
        ):
            self.assertEqual(window._prepare_band_run("new", False, None), ("new", False))
        self.assertEqual(window._run_band_evidence["source"], "manual_selection")
        self.assertEqual(window._run_band_evidence["run_band"], "C band")
        self.assertFalse(window._active_band_readback)

    def test_mismatched_resume_never_relabels_original_run(self):
        window = self.window()
        window.run_data = RunData(Path("test.csv"), [], {"Operating band": "O band"})
        window.switch_band_controller.state = SwitchBandState("current_and_default", 0, 1)
        with patch.object(window, "_band_connected", return_value=True), patch.object(
            window, "_band_mismatch_choice", return_value="new"
        ):
            self.assertEqual(window._prepare_band_run("continue", False, None), ("new", False))
        self.assertEqual(window.run_data.metadata["Operating band"], "O band")
        self.assertEqual(window._run_band_evidence["run_band"], "C band")

    def test_default_write_can_explicitly_apply_current_too(self):
        window = self.window()
        controller = window.switch_band_controller
        state = SwitchBandState("current_and_default", 1, 0)
        controller.state = state
        selected = object()
        with patch("ui.switch_band_workflow.QMessageBox") as message, patch.object(controller, "request") as request:
            message.return_value.addButton.side_effect = [selected, object()]
            message.return_value.clickedButton.return_value = selected
            window._band_operation_finished("default", state, None)
        request.assert_called_once_with("current", 1)

    def test_active_acquisition_blocks_band_editor(self):
        window = self.window()
        with patch("ilm_app.MainWindow.hardware_run_active", new_callable=PropertyMock, return_value=True), patch(
            "ui.switch_band_workflow.BandChangeDialog"
        ) as dialog:
            window.change_switch_band()
        dialog.assert_not_called()

    def test_default_only_write_warns_restart_and_does_not_claim_current_band(self):
        window = self.window()
        state = SwitchBandState("default_only", 1)
        controller = window.switch_band_controller
        controller.state = state
        with patch("ui.switch_band_workflow.QMessageBox.information") as message:
            window._band_operation_finished("default", state, None)
        self.assertIn("Restart", message.call_args.args[2])
        self.assertIn("newer board", message.call_args.args[2])
        self.assertIsNone(controller.effective_band)

    def test_resume_requires_fresh_detection_and_cancel_does_not_resume(self):
        window = self.window()
        with patch.object(window, "_band_connected", return_value=True), patch.object(
            window.switch_band_controller, "request"
        ) as request:
            self.assertFalse(window._band_start_gate([1], True))
        request.assert_called_once_with()
        self.assertEqual(window._pending_band_start, ([1], True))
        with patch("ui.switch_band_workflow.BandReadinessDialog") as dialog:
            dialog.return_value.choice = "cancel"
            window._band_operation_finished("detect", None, ValueError("No IP"))
        self.assertIsNone(window._pending_band_start)

    def test_start_controls_recover_after_background_band_check(self):
        window = self.window()
        controller = window.switch_band_controller
        with patch.object(type(window.hardware_connection_manager), "run_ready", new_callable=PropertyMock, return_value=True), patch.object(
            window.hardware_connection_manager, "request_switch_band"
        ):
            controller.request()
            self.assertFalse(window.start_hardware_button.isEnabled())
            controller._completed(
                controller._request_id, "detect",
                SwitchBandState("current_and_default", 0, 0), None,
            )
            self.assertTrue(window.start_hardware_button.isEnabled())

    def test_new_run_snapshot_contains_band_provenance(self):
        from application.run_start import prepare_hardware_run

        window = self.window()
        window._run_band_evidence = {"source": "manual_selection", "run_band": "C band"}
        preparation = prepare_hardware_run(
            retest=False, requested_channels=None, channel_mode="Full configured pass"
        )
        snapshot = window._database_measurement_hardware_snapshot(preparation)
        self.assertEqual(snapshot["switch"]["band"], window._run_band_evidence)

    def test_clear_workspace_cancels_queued_start_and_keeps_band_evidence(self):
        window = self.window()
        controller = window.switch_band_controller
        controller.state = SwitchBandState("current_and_default", 0, 1)
        window._pending_band_start = (None, False)
        callbacks = []
        with patch("ui.switch_band_workflow.QTimer.singleShot", side_effect=lambda delay, callback: callbacks.append(callback)):
            window._band_operation_finished("detect", controller.state, None)
            self.assertTrue(window.clear_workspace(confirm=False))
        with patch.object(window, "start_hardware") as start:
            callbacks[0]()
        start.assert_not_called()
        self.assertEqual(controller.state.current_band, 1)

    def test_mid_run_mismatch_updates_hardware_display_without_relabeling_run(self):
        window = self.window()
        window.run_data = RunData(Path("test.csv"), [], {"Operating band": "O band"})
        window.switch_band_controller.state = SwitchBandState("current_and_default", 0, 0)
        window.hardware_pending_reading = (1, 1, 1.0, 1.1)
        window._band_verification_failed(BandVerificationError("O band", "C band"))
        self.assertEqual(window.switch_band_controller.state.current_band, 1)
        self.assertEqual(window.run_data.metadata["Operating band"], "O band")
        self.assertIsNone(window.hardware_pending_reading)

    def test_ui_database_retry_goes_back_through_band_guard(self):
        window = self.window()
        token = PendingMeasurementToken("retry", uuid4(), 1, 1, 1)
        provisional = ProvisionalMeasurement(token, 1.0, 1.1)
        window._database_persistence_payload = provisional
        window._database_persistence_waiting_for_ack = True
        window._active_band_readback = True
        with patch.object(window, "_hardware_command") as command, patch.object(
            window, "_persist_database_payload"
        ) as persist:
            self.assertTrue(window._request_database_write())
        command.assert_called_once_with("write_current", provisional)
        persist.assert_not_called()
        window._database_write_request_in_flight = False
        window._database_persistence_payload = None
        window._database_persistence_waiting_for_ack = False

    def test_failed_band_transport_keeps_usb_connection_and_releases_lease(self):
        switch = connection_fakes.FakeSwitch()
        switch.get_band_state = MagicMock(side_effect=BandConnectionError("192.0.2.15", "CLI timeout"))
        manager = HardwareConnectionManager(HardwareFactory(switch_factory=lambda: switch))
        self.addCleanup(manager.close_all)
        manager.connect_switch().result(timeout=2)
        with self.assertRaises(BandConnectionError):
            manager.request_switch_band("test").result(timeout=2)
        self.assertTrue(manager.switch_ready)
        self.assertEqual(switch.close_count, 0)


class BandAcquisitionTests(unittest.TestCase):
    def test_band_change_before_write_discards_sample_and_cleans_up(self):
        meter, switch = worker_fakes.FakePowerMeter(), worker_fakes.FakeSwitch()
        switch.read_current_band = MagicMock(side_effect=[0, 1])
        worker = MeasurementWorker(meter, switch, [1], {1310: 0.0, 1550: 0.0},
                                   expected_operating_band="O band", persistence_run_id=1)
        worker.operator_required.connect(lambda *_: worker.continue_current())
        worker.provisional_measurement_ready.connect(worker.write_current)
        persisted, errors = [], []
        worker.persistence_requested.connect(persisted.append)
        worker.band_verification_failed.connect(errors.append)
        worker.run()
        self.assertEqual(persisted, [])
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].actual, "C band")
        self.assertTrue(meter.closed)
        self.assertTrue(switch.closed)

    def test_database_retry_checks_band_again_with_same_sample(self):
        switch = worker_fakes.FakeSwitch()
        switch.read_current_band = MagicMock(side_effect=[0, 1])
        worker = MeasurementWorker(worker_fakes.FakePowerMeter(), switch, [1], {},
                                   expected_operating_band="O band", persistence_run_id=1)
        token = PendingMeasurementToken("test", uuid4(), 1, 1, 1)
        provisional = ProvisionalMeasurement(token, 1.0, 1.1)
        worker._writeable_provisional_measurements[token.measurement_uuid] = provisional
        emitted = []
        worker.persistence_requested.connect(emitted.append)
        with patch.object(worker, "_wait_for_read_or_write", side_effect=[provisional, provisional]):
            with self.assertRaises(BandVerificationError):
                worker._wait_for_persistence_ack(token)
        self.assertEqual(emitted, [provisional])

    def test_manual_mode_does_not_claim_or_require_readback(self):
        switch = worker_fakes.FakeSwitch()
        switch.read_current_band = MagicMock(side_effect=AssertionError("manual mode"))
        worker = MeasurementWorker(worker_fakes.FakePowerMeter(), switch, [1], {})
        worker._verify_run_band()
        switch.read_current_band.assert_not_called()

    def test_other_band_measurements_and_extras_are_excluded_from_projection(self):
        first = projection_fakes.run(1, 1)
        second = replace(projection_fakes.run(2, 2), operating_band="C band")
        rows = [projection_fakes.measurement(1, first, 1, 1, 1.0),
                projection_fakes.measurement(2, first, 3, 3, 1.0),
                projection_fakes.measurement(3, second, 2, 2, 1.0)]
        projector = projection_fakes.EffectiveReplacementProjectionTests()
        result = projector.project(second, [first, second], rows)
        self.assertEqual(result.missing_channels, (1,))
        self.assertEqual(result.extra_measurements, ())
        self.assertEqual(result.excluded_runs[0][1], "different operating band")
        self.assertEqual(result.source_snapshot["operating_band"], "C band")


if __name__ == "__main__":
    unittest.main()
