"""Multi-switch run start: per-switch bands, snapshots and save checks (Stage 2c)."""

import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from application.database_primary_workflow import (
    DatabasePrimaryRunWorkflow,
    MultiSwitchSetupRequiredError,
)
from application.measurement_worker import MeasurementWorker
from application.switch_setup_workflow import SwitchSetupWorkflow
from domain.database_records import SwitchSpec, UnitSpec
from domain.multi_switch_run import (
    SOURCE_CLI_READBACK,
    SOURCE_CONFIRMED_BOOT,
    SOURCE_MANUAL,
    SwitchBandExpectation,
    SwitchBandReading,
    band_expectations,
    boards_for_channels,
    build_run_switch_specs,
    channel_references,
    continuation_conflicts,
    eligible_ports,
    resolve_switch_band,
    run_band_summary,
    run_switch_for_port,
    switch_extra_targets,
)
from domain.switch_band import BandConnectionError, BandVerificationError, SwitchBandState
from domain.switch_boards import parse_switch_boards
from hardware.optical_switch import SantecOpticalSwitch
from hardware.santec_band import SantecBandClient
from infrastructure.database.memory_repositories import InMemoryRepositories
from tests.test_switch_band import BandSocket
from tests.test_switch_boards import CAPTURED_REPLY, boards_client
from tests.test_switch_setup_workflow import Clock, captured_scan, filled_rows, seeded_placeholder_unit

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
CURRENT_O = SwitchBandState("current_and_default", 0, 0, "192.0.2.15")
CURRENT_C = SwitchBandState("current_and_default", 0, 1, "192.0.2.15")
DEFAULT_ONLY_O = SwitchBandState("default_only", 0, address="192.0.2.15")
LIMITS = {
    "model": "OSX-150", "wavelength_mode": "SM", "profile_name": "test", "revision": 1,
    "too_good_below_db": 0.3, "warning_enabled": True, "warning_above_db": 2.25,
    "fail_above_db": 2.5,
}


def saved_setup():
    """A 72-channel unit with b0 main selector and b1-b4 serving 18 channels each."""
    repositories, unit, _placeholder = seeded_placeholder_unit()
    workflow = SwitchSetupWorkflow(repositories, clock=Clock())
    workflow.save(workflow.load(unit.unit_id), filled_rows(captured_scan()), "AT")
    assignments = repositories.active_for_unit(unit.unit_id)
    serials = {
        item.assignment_id: repositories.get_switch(item.switch_id).switch_serial
        for item in assignments
    }
    return repositories, unit, assignments, serials


def readings_for(states):
    return {
        board: (
            SwitchBandReading(board, error=value)
            if isinstance(value, str)
            else SwitchBandReading(board, state=value)
        )
        for board, value in states.items()
    }


class BoardBandClientTests(unittest.TestCase):
    def test_board_prefixed_reads_match_the_capture(self):
        sockets = [
            BandSocket(b"Error: Invalid register address\r\n\x03\xfb\xff\x04"),
            BandSocket(b"b1 readreg mems.band\r\n0\r\n"),
        ]
        client = SantecBandClient(socket_factory=MagicMock(side_effect=sockets))
        state = client.detect("192.0.2.15", 1)
        self.assertEqual(state.capability, "default_only")
        self.assertEqual(state.default_band, 0)
        self.assertEqual(sockets[0].sent, [b"b1 readreg mems.dband\r\n"])
        self.assertEqual(sockets[1].sent, [b"b1 readreg mems.band\r\n"])
        with self.assertRaises(ValueError):
            client.read("192.0.2.15", "mems.band", -1)


class BoardBandAdapterTests(unittest.TestCase):
    def adapter(self):
        adapter = SantecOpticalSwitch(
            band_client=MagicMock(),
            firmware_client=MagicMock(),
            cli_router=MagicMock(),
            boards_client=boards_client(parse_switch_boards(CAPTURED_REPLY)),
        )
        adapter.instrument = MagicMock()
        adapter.model = "OSX-150"
        adapter.get_ip_address = MagicMock(return_value="192.0.2.15")
        return adapter

    def test_band_reads_go_only_to_scanned_memsx_boards(self):
        adapter = self.adapter()
        adapter._band_client.detect.side_effect = lambda address, board: (
            CURRENT_C if board == 2 else DEFAULT_ONLY_O
        )
        results = adapter.get_board_band_states((0, 1, 2, 7))
        self.assertIsInstance(results[0], BandConnectionError)  # OPTx main selector
        self.assertIn("MEMSx", str(results[0]))
        self.assertIsInstance(results[7], BandConnectionError)  # not scanned
        self.assertEqual(results[1], DEFAULT_ONLY_O)
        self.assertEqual(results[2], CURRENT_C)
        self.assertEqual(
            [call.args[1] for call in adapter._band_client.detect.call_args_list], [1, 2]
        )
        adapter._band_client.write.assert_not_called()

    def test_current_band_readback_for_one_board(self):
        adapter = self.adapter()
        adapter._band_client.read.return_value = 1
        self.assertEqual(adapter.read_board_current_band(3), 1)
        adapter._band_client.read.assert_called_once_with("192.0.2.15", "mems.band", 3)
        with self.assertRaises(BandConnectionError):
            adapter.read_board_current_band(0)


class MultiSwitchRunDomainTests(unittest.TestCase):
    def test_boards_for_planned_channels(self):
        _repositories, _unit, assignments, _serials = saved_setup()
        self.assertEqual(boards_for_channels(assignments, None), [1, 2, 3, 4])
        self.assertEqual(boards_for_channels(assignments, [5, 40]), [1, 3])

    def test_band_resolution_rules(self):
        readings = readings_for({1: CURRENT_O, 2: DEFAULT_ONLY_O, 3: "timed out"})
        self.assertEqual(resolve_switch_band(readings[1], confirmed=False, manual_band=None),
                         ("O band", SOURCE_CLI_READBACK))
        self.assertIsNone(resolve_switch_band(readings[2], confirmed=False, manual_band=None))
        self.assertEqual(resolve_switch_band(readings[2], confirmed=True, manual_band=None),
                         ("O band", SOURCE_CONFIRMED_BOOT))
        # An unavailable reading is never treated as default-only.
        self.assertIsNone(resolve_switch_band(readings[3], confirmed=True, manual_band=None))
        self.assertEqual(resolve_switch_band(readings[3], confirmed=False, manual_band="C band"),
                         ("C band", SOURCE_MANUAL))

    def test_snapshots_summary_and_expectations(self):
        _repositories, _unit, assignments, serials = saved_setup()
        readings = readings_for({1: CURRENT_O, 2: CURRENT_C, 3: DEFAULT_ONLY_O, 4: "timed out"})
        bands = {
            1: ("O band", SOURCE_CLI_READBACK),
            2: ("C band", SOURCE_CLI_READBACK),
            3: ("O band", SOURCE_CONFIRMED_BOOT),
            4: ("O band", SOURCE_MANUAL),
        }
        specs = build_run_switch_specs(assignments, serials, bands, readings, "AT", NOW)
        self.assertEqual([item.cli_board_number for item in specs], [0, 1, 2, 3, 4])
        self.assertIsNone(specs[0].run_band)
        self.assertEqual(specs[2].band_evidence["capability"], "current_and_default")
        self.assertEqual(specs[2].band_evidence["board"], "b2")
        self.assertEqual(specs[4].band_evidence["detection_error"], "timed out")
        self.assertEqual(specs[1].firmware["version"], "01.00.00")
        self.assertEqual(run_band_summary(specs), "Mixed")
        self.assertEqual(run_band_summary(specs[:2]), "O band")
        self.assertEqual(
            band_expectations(specs),
            (SwitchBandExpectation(1, 1, 18, "O band"), SwitchBandExpectation(2, 19, 36, "C band")),
        )

    def test_continuation_conflicts(self):
        _repositories, _unit, assignments, serials = saved_setup()
        bands = {board: ("O band", SOURCE_CLI_READBACK) for board in (1, 2, 3, 4)}
        readings = readings_for({board: CURRENT_O for board in (1, 2, 3, 4)})
        previous = build_run_switch_specs(assignments, serials, bands, readings, "AT", NOW)
        self.assertEqual(continuation_conflicts(previous, assignments, bands), [])
        changed = {**bands, 2: ("C band", SOURCE_CLI_READBACK)}
        self.assertIn("b2 is in C band", continuation_conflicts(previous, assignments, changed)[0])
        self.assertIn("setup changed", continuation_conflicts(previous, assignments[:-1], bands)[0])


class MultiSwitchRunStartTests(unittest.TestCase):
    def setUp(self):
        self.repositories, self.unit, self.assignments, self.serials = saved_setup()
        self.workflow = DatabasePrimaryRunWorkflow(
            self.repositories, lambda: SimpleNamespace(ready=True)
        )

    def start(self, **overrides):
        args = dict(
            unit_spec=UnitSpec("19300", "OSX-150-1A-072-9-FA-00B-6F", 72, "OSX-150"),
            switch_spec=SwitchSpec("typed-by-operator", "OSX-150", 72),
            installed_by="AT", initial_channel_map={c: c for c in range(1, 73)},
            tested_by="AT", wavelength_mode="SM", operating_band="Mixed",
            application_version="test", measurement_hardware={}, limit_snapshot={},
            part_number_snapshot="OSX-150-1A-072-9-FA-00B-6F", front_panel_channel_count=72,
        )
        args.update(overrides)
        return self.workflow.start_new_run(**args)

    def specs(self):
        bands = {1: ("O band", SOURCE_CLI_READBACK), 2: ("C band", SOURCE_CLI_READBACK),
                 3: ("O band", SOURCE_CLI_READBACK), 4: ("O band", SOURCE_CLI_READBACK)}
        readings = readings_for({1: CURRENT_O, 2: CURRENT_C, 3: CURRENT_O, 4: CURRENT_O})
        return build_run_switch_specs(self.assignments, self.serials, bands, readings, "AT", NOW)

    def test_run_is_anchored_on_main_selector_with_snapshots(self):
        context = self.start(run_switches=self.specs())
        self.assertEqual(context.run.assignment_id, self.assignments[0].assignment_id)
        self.assertEqual(context.run.run_number, 2)  # after the placeholder-era run
        self.assertEqual(context.run.operating_band, "Mixed")
        self.assertTrue(context.is_multi_switch)
        self.assertEqual([item.cli_board_number for item in context.run_switches], [0, 1, 2, 3, 4])
        # The operator-typed "Switch serial" is not recorded as a switch.
        self.assertIsNone(self.repositories.get_by_serial("typed-by-operator"))
        owner = run_switch_for_port(context.run_switches, 40)
        self.assertEqual((owner.cli_board_number, owner.local_port_for(40)), (3, 4))
        record = self.workflow.measurements.commit(self.workflow.measurements.prepare_measurement(
            run_id=context.run.run_id, logical_channel=40, physical_port=40,
            wavelength_1_nm=1310, wavelength_1_il_db=.5, wavelength_2_nm=1550,
            wavelength_2_il_db=.6, reference_snapshot={"r": 1}, written_by="AT",
            run_switch_id=owner.run_switch_id, local_port=4,
        ))
        self.assertEqual(record.local_port, 4)
        reloaded = self.workflow.load_run(context.run.run_id)
        self.assertEqual(len(reloaded.run_switches), 5)

    def test_multi_switch_unit_never_uses_the_single_switch_path(self):
        with self.assertRaises(MultiSwitchSetupRequiredError):
            self.start(operating_band="O band", allow_new_hardware_pairing=True)
        self.assertEqual(len(self.repositories.active_for_unit(self.unit.unit_id)), 5)

    def test_stale_snapshots_are_rejected(self):
        from dataclasses import replace

        specs = self.specs()
        stale = (replace(specs[0], assignment_id=999),) + specs[1:]
        with self.assertRaises(Exception):
            self.start(run_switches=stale)


class WorkerSwitchBandCheckTests(unittest.TestCase):
    def worker(self, readback):
        worker = MeasurementWorker.__new__(MeasurementWorker)
        worker.expected_operating_band = None
        worker._active_extra_target = None
        worker.expected_switch_bands = (
            SwitchBandExpectation(1, 1, 18, "O band"),
            SwitchBandExpectation(2, 19, 36, "C band"),
        )
        worker.switch = MagicMock()
        worker.switch.read_board_current_band.side_effect = readback
        return worker

    def test_only_the_owning_switch_is_checked(self):
        worker = self.worker(lambda board: {1: 0, 2: 1}[board])
        worker._verify_run_band(20)
        worker.switch.read_board_current_band.assert_called_once_with(2)
        worker._verify_run_band(50)  # b3/b4 had no readback: not checked
        self.assertEqual(worker.switch.read_board_current_band.call_count, 1)
        worker.switch.read_current_band.assert_not_called()

    def test_mismatch_and_read_failure_block_the_save(self):
        worker = self.worker(lambda board: 0)
        with self.assertRaises(BandVerificationError) as raised:
            worker._verify_run_band(20)
        self.assertEqual(raised.exception.expected, "C band on b2")
        self.assertEqual(raised.exception.actual, "O band on b2")
        worker = self.worker(OSError("timed out"))
        with self.assertRaises(BandVerificationError) as raised:
            worker._verify_run_band(5)
        self.assertIsNone(raised.exception.actual)


class MultiSwitchBandDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt5.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_one_dialog_confirms_default_only_and_manual_switches(self):
        from ui.multi_switch_run_workflow import MultiSwitchBandDialog, MultiSwitchSetup

        repositories, unit, assignments, serials = saved_setup()
        setup = MultiSwitchSetup(unit, assignments, serials)
        readings = readings_for({1: CURRENT_O, 2: DEFAULT_ONLY_O, 3: "timed out"})
        dialog = MultiSwitchBandDialog(setup, [1, 2, 3], readings, "C band")
        self.assertFalse(dialog.boot_confirmation.isHidden())
        self.assertFalse(dialog.manual_confirmation.isHidden())
        self.assertEqual(dialog.bands(), {1: ("O band", SOURCE_CLI_READBACK), 3: ("C band", SOURCE_MANUAL)})
        dialog.boot_confirmation.setChecked(True)
        self.assertEqual(dialog.bands()[2], ("O band", SOURCE_CONFIRMED_BOOT))



class MainWindowMultiSwitchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt5.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_setup_detection_readings_and_snapshot_preparation(self):
        from unittest.mock import patch

        from ilm_app import MainWindow
        from PyQt5.QtWidgets import QDialog

        repositories, unit, assignments, serials = saved_setup()
        workflow = DatabasePrimaryRunWorkflow(repositories, lambda: SimpleNamespace(ready=True))
        window = MainWindow(database_workflow=workflow)
        self.addCleanup(window.close)
        window.hardware_main_board_serial.setText("unknown")
        self.assertIsNone(window._multi_switch_setup_for_start())
        window.hardware_main_board_serial.setText(unit.main_board_serial)
        setup = window._multi_switch_setup_for_start()
        self.assertEqual(setup.main_selector.cli_board_number, 0)

        window._multi_switch_pending_start = ([1, 20], False, (1, 2))
        window._multi_switch_band_op = "op"
        with patch("ui.multi_switch_run_workflow.QTimer.singleShot"):
            window._switch_board_bands_finished(
                "op", {1: CURRENT_O, 2: BandConnectionError("192.0.2.15", "timeout")}, None
            )
        self.assertTrue(window._multi_switch_band_fresh)
        self.assertTrue(window._multi_switch_readings[2].unavailable)

        def accept(dialog):
            dialog.manual_confirmation.setChecked(True)
            dialog._manual[2].setCurrentText("C band")
            return QDialog.Accepted

        with patch("ui.multi_switch_run_workflow.MultiSwitchBandDialog.exec_", accept):
            result = window._prepare_multi_switch_run("new", False, [1, 20], setup)
        self.assertEqual(result, ("new", False))
        self.assertTrue(window._multi_switch_active_run)
        self.assertEqual(window._multi_switch_operating_band(), "Mixed")
        self.assertEqual(
            window._multi_switch_expectations, (SwitchBandExpectation(1, 1, 18, "O band"),)
        )
        b2 = next(item for item in window._multi_switch_run_switches if item.cli_board_number == 2)
        self.assertEqual(b2.band_evidence["source"], SOURCE_MANUAL)
        self.assertFalse(window._active_band_readback)
        self.assertEqual(window._run_band_evidence["run_band"], "Mixed")



class MultiSwitchEligibilityTests(unittest.TestCase):
    """Per-channel eligibility and COC (Stage 2d, proposal section 10)."""

    def setUp(self):
        from uuid import uuid4

        from domain.database_records import AssignmentSpec, RunStartSpec

        self.repositories = InMemoryRepositories()
        self.workflow = DatabasePrimaryRunWorkflow(
            self.repositories, lambda: SimpleNamespace(ready=True)
        )
        unit = self.repositories.get_or_create(
            UnitSpec("19300", "OSX-150-1A-072-9-FA-00B-6F", 72, "OSX-150")
        )
        self.unit = unit
        placeholder = self.repositories.get_or_create(SwitchSpec("4xMEMS-1xMECH", "OSX-150", 72))
        assignment = self.repositories.install(
            AssignmentSpec(unit.unit_id, placeholder.switch_id, NOW - timedelta(days=2), "AT",
                           {channel: channel for channel in range(1, 73)})
        )
        self.placeholder_run = self.repositories.create_next(
            RunStartSpec(assignment.assignment_id, uuid4(), NOW - timedelta(days=2), "AT",
                         "SM", "O band", "test",
                         limit_snapshot=LIMITS,
                         front_panel_channel_count=72)
        )
        for channel in (1, 2, 20):
            self.write(self.placeholder_run.run_id, channel, NOW - timedelta(days=2) + timedelta(minutes=channel))
        self.repositories.finish(self.placeholder_run.run_id, "complete", NOW - timedelta(days=1))
        setup = SwitchSetupWorkflow(self.repositories, clock=Clock())
        setup.save(setup.load(unit.unit_id), filled_rows(captured_scan()), "AT",
                   attestations={1: "Hardware unchanged since run 1"})
        self.assignments = self.repositories.active_for_unit(unit.unit_id)
        self.serials = {
            item.assignment_id: self.repositories.get_switch(item.switch_id).switch_serial
            for item in self.assignments
        }

    def write(self, run_id, channel, written_at, run_switches=()):
        owner = run_switch_for_port(run_switches, channel)
        return self.workflow.measurements.commit(self.workflow.measurements.prepare_measurement(
            run_id=run_id, logical_channel=channel, physical_port=channel,
            wavelength_1_nm=1310, wavelength_1_il_db=.5, wavelength_2_nm=1550,
            wavelength_2_il_db=.6, reference_snapshot={"r": 1}, written_by="AT",
            written_at_utc=written_at,
            run_switch_id=owner.run_switch_id if owner else None,
            local_port=owner.local_port_for(channel) if owner else None,
        ))

    def start(self, b1_band="O band", channels=(3, 21)):
        bands = {1: (b1_band, SOURCE_CLI_READBACK), 2: ("C band", SOURCE_CLI_READBACK),
                 3: ("O band", SOURCE_CLI_READBACK), 4: ("O band", SOURCE_CLI_READBACK)}
        state = {"O band": CURRENT_O, "C band": CURRENT_C}
        readings = readings_for({1: state[b1_band], 2: CURRENT_C, 3: CURRENT_O, 4: CURRENT_O})
        specs = build_run_switch_specs(self.assignments, self.serials, bands, readings, "AT", NOW)
        context = self.workflow.start_new_run(
            unit_spec=UnitSpec("19300", "OSX-150-1A-072-9-FA-00B-6F", 72, "OSX-150"),
            switch_spec=SwitchSpec("ignored", "OSX-150", 72),
            installed_by="AT", initial_channel_map={c: c for c in range(1, 73)},
            tested_by="AT", wavelength_mode="SM", operating_band=run_band_summary(specs),
            application_version="test", measurement_hardware={},
            limit_snapshot=LIMITS,
            part_number_snapshot="OSX-150-1A-072-9-FA-00B-6F", front_panel_channel_count=72,
            run_switches=specs,
        )
        for index, channel in enumerate(channels):
            self.write(context.run.run_id, channel, NOW + timedelta(minutes=index),
                       context.run_switches)
        return self.workflow.load_run(context.run.run_id)

    def test_attested_placeholder_channels_count_in_effective_analysis(self):
        context = self.start()
        eligibility = context.multi_switch_eligibility
        # b1 was attested (O band, matches); b2 was not, so channel 20 is out.
        self.assertEqual(eligibility.ports_by_run[self.placeholder_run.run_id], frozenset(range(1, 19)))
        channels = sorted(
            item.record.logical_channel for item in context.effective_projection.front_measurements
        )
        self.assertEqual(channels, [1, 2, 3, 21])
        self.assertEqual(context.effective_projection.excluded_runs, ())

    def test_band_change_on_one_switch_affects_only_its_channels(self):
        self.start()
        context = self.start(b1_band="C band", channels=(22,))
        channels = sorted(
            item.record.logical_channel for item in context.effective_projection.front_measurements
        )
        # b1 is now C band: the O-band b1 readings (1, 2, 3) no longer count; b2's do.
        self.assertEqual(channels, [21, 22])

    def test_replaced_main_selector_or_switch(self):
        from dataclasses import replace

        context = self.start()
        references = context.multi_switch_eligibility.references
        main = self.assignments[0]
        later_main = replace(main, assignment_id=999, installed_at_utc=NOW + timedelta(days=1))
        run = context.run
        self.assertEqual(eligible_ports(run, context.run_switches, references, later_main), frozenset())
        attestations = self.repositories.attestations_for_unit(self.unit.unit_id)
        self.assertEqual(
            eligible_ports(self.placeholder_run, (), references, later_main, attestations), frozenset()
        )
        # A switch replaced after the reference run drops only its channels.
        b2 = next(item for item in self.assignments if item.cli_board_number == 2)
        active = [replace(b2, assignment_id=998) if item is b2 else item for item in self.assignments]
        trimmed = channel_references(context.run_switches, active)
        self.assertNotIn(20, trimmed)
        self.assertIn(1, trimmed)
        self.assertIn(40, trimmed)

    def test_mixed_band_coc_composes_placeholder_and_per_switch_runs(self):
        from PyQt5.QtWidgets import QApplication

        from domain.coc_preparation import prepare_coc
        from ilm_app import MainWindow

        QApplication.instance() or QApplication([])
        context = self.start(channels=tuple(range(3, 73)))
        snapshot = self.workflow.load_coc_snapshot(self.unit.unit_id)
        self.assertEqual(snapshot.context_run_id, context.run.run_id)
        window = MainWindow(database_workflow=self.workflow)
        self.addCleanup(window.close)
        sources = [window._database_coc_source(item) for item in snapshot.contexts]
        self.assertTrue(all(item.per_channel_hardware for item in sources))
        placeholder = next(item for item in sources if item.run_id == self.placeholder_run.run_id)
        self.assertEqual(sorted(record.channel for record in placeholder.measurements), [1, 2])
        base = next(item for item in sources if item.run_id == context.run.run_id)
        result = prepare_coc(base, 72, source_runs=sources)
        self.assertEqual(result.validation_issues, ())
        self.assertEqual(result.excluded_runs, ())
        self.assertEqual(result.missing_channels, ())
        self.assertTrue(result.eligible)
        self.assertEqual(
            {item.source_run_number for item in result.channels if item.record.channel in (1, 2)},
            {self.placeholder_run.run_number},
        )



class BoardRoutingTests(unittest.TestCase):
    """Stage 3a: multi-board extra-port routing and records."""

    def router(self, *chunks):
        from hardware.santec_cli import SantecCliRouter

        sock = BandSocket(list(chunks))
        return SantecCliRouter(socket_factory=MagicMock(return_value=sock)), sock

    def test_selector_then_board_with_no_output_is_sent_unverified(self):
        import socket as socket_module

        from domain.extra_ports import PhysicalPortRouteStatus

        router, sock = self.router(socket_module.timeout(), socket_module.timeout())
        result = router.route_board("192.0.2.15", 2, 2, 37, 512)
        self.assertEqual(sock.sent, [b"b0 writereg mot.gotoch 2\r\n", b"b2 writereg mems.ch 37\r\n"])
        self.assertEqual(result.status, PhysicalPortRouteStatus.UNVERIFIED)
        self.assertFalse(result.permits_provisional_measurement)
        self.assertTrue(sock.closed)

    def test_error_reply_fails_and_inputs_are_bounded(self):
        import socket as socket_module

        from domain.extra_ports import PhysicalPortRouteStatus

        router, _sock = self.router(socket_module.timeout(), b"Error: Invalid register address\r\n")
        self.assertEqual(
            router.route_board("192.0.2.15", 2, 2, 37, 512).status, PhysicalPortRouteStatus.FAILED
        )
        for args in ((0, 2, 37, 512), (2, 0, 37, 512), (2, 2, 513, 512)):
            with self.assertRaises(ValueError):
                router.route_board("192.0.2.15", *args)

    def test_adapter_routes_only_scanned_memsx_boards(self):
        adapter = BoardBandAdapterTests.adapter(self)
        adapter._cli_router.route_board.return_value = SimpleNamespace(status=SimpleNamespace(value="unverified"))
        adapter.route_board_port(2, 2, 37, 512)
        adapter._cli_router.route_board.assert_called_once_with("192.0.2.15", 2, 2, 37, 512)
        with self.assertRaises(BandConnectionError):
            adapter.route_board_port(1, 0, 1, 512)

    def test_extra_targets_refuse_customer_ports(self):
        _repositories, _unit, assignments, serials = saved_setup()
        bands = {board: ("O band", SOURCE_CLI_READBACK) for board in (1, 2, 3, 4)}
        readings = readings_for({board: CURRENT_O for board in (1, 2, 3, 4)})
        specs = build_run_switch_specs(assignments, serials, bands, readings, "AT", NOW)
        specs = tuple(replace_id(item, index) for index, item in enumerate(specs, start=1))
        targets = switch_extra_targets(specs, boards=[2, 3])
        self.assertEqual([item.label for item in targets], ["b2", "b3"])
        self.assertEqual(targets[0].customer_count, 18)
        self.assertEqual(targets[0].first_local_port({19, 20}), 21)
        with self.assertRaises(ValueError):
            targets[0].check_local_port(18, 512)
        targets[0].check_local_port(19, 512)

    def test_switch_extras_are_recorded_per_switch(self):
        repositories, unit, assignments, serials = saved_setup()
        workflow = DatabasePrimaryRunWorkflow(repositories, lambda: SimpleNamespace(ready=True))
        bands = {board: ("O band", SOURCE_CLI_READBACK) for board in (1, 2, 3, 4)}
        readings = readings_for({board: CURRENT_O for board in (1, 2, 3, 4)})
        specs = build_run_switch_specs(assignments, serials, bands, readings, "AT", NOW)
        context = workflow.start_new_run(
            unit_spec=UnitSpec("19300", "OSX-150-1A-072-9-FA-00B-6F", 72, "OSX-150"),
            switch_spec=SwitchSpec("ignored", "OSX-150", 72), installed_by="AT",
            initial_channel_map={c: c for c in range(1, 73)}, tested_by="AT",
            wavelength_mode="SM", operating_band="O band", application_version="test",
            measurement_hardware={}, limit_snapshot=LIMITS,
            part_number_snapshot="OSX-150-1A-072-9-FA-00B-6F", front_panel_channel_count=72,
            run_switches=specs,
        )
        from domain.database_records import MEASUREMENT_ROLE_EXTRA_CANDIDATE

        def extra(board, local):
            owner = next(item for item in context.run_switches if item.cli_board_number == board)
            return workflow.measurements.commit(workflow.measurements.prepare_measurement(
                run_id=context.run.run_id, logical_channel=None, physical_port=local,
                measurement_role=MEASUREMENT_ROLE_EXTRA_CANDIDATE,
                wavelength_1_nm=1310, wavelength_1_il_db=.5, wavelength_2_nm=1550,
                wavelength_2_il_db=.6, reference_snapshot={"r": 1}, written_by="AT",
                run_switch_id=owner.run_switch_id, local_port=local,
            ))

        self.assertEqual(extra(2, 19).attempt_number, 1)
        self.assertEqual(extra(3, 19).attempt_number, 1)  # same local port, other switch
        self.assertEqual(extra(2, 19).attempt_number, 2)
        with self.assertRaises(ValueError):
            extra(2, 18)  # customer channel of b2



class SwitchExtrasWorkerTests(unittest.TestCase):
    def test_extras_only_probes_each_switch_through_board_routing(self):
        from domain.extra_ports import (
            ExtraChannelRoutingMethod,
            PhysicalPortRouteResult,
            PhysicalPortRouteStatus,
        )
        from domain.multi_switch_run import SwitchExtraTarget
        from tests.test_measurement_worker import ExtraPortSwitch, FakePowerMeter

        class BoardSwitch(ExtraPortSwitch):
            def __init__(self):
                super().__init__()
                self.board_routes = []

            def configured_channel_count(self):
                return 72

            def route_board_port(self, output, board, local, ceiling):
                self.board_routes.append((output, board, local, ceiling))
                return PhysicalPortRouteResult(
                    local, PhysicalPortRouteStatus.UNVERIFIED, network_address="192.0.2.15"
                )

        switch = BoardSwitch()
        worker = MeasurementWorker(
            FakePowerMeter(),
            switch,
            [],
            {1310: 0.72, 1550: 0.28},
            front_panel_channel_count=72,
            extra_only=True,
            extra_channel_routing_method=ExtraChannelRoutingMethod.SCPI_MAPPED,
            extra_port_safety_limit=512,
            switch_extra_targets=(
                SwitchExtraTarget(12, 2, 2, 18, 3),
                SwitchExtraTarget(13, 3, 3, 18, None),
            ),
            existing_switch_extras={12: [19]},
        )
        tokens, finished, failures, phases = [], [], [], []
        worker.failed.connect(failures.append)
        worker.reading_token_ready.connect(tokens.append)
        worker.switch_extras_finished.connect(finished.append)
        worker.extra_port_phase_changed.connect(lambda status, candidate, details: phases.append(details))
        worker.operator_required.connect(lambda *_args: worker.continue_current())
        worker.reading_ready.connect(lambda *_args: worker.write_current())

        def confirm(candidate, _result):
            same_board = [item for item in switch.board_routes if item[1] == switch.board_routes[-1][1]]
            worker.extra_port_action("no_more" if len(same_board) > 1 else "proceed_unverified")

        worker.extra_port_confirmation_required.connect(confirm)
        worker.run()

        self.assertEqual(failures, [])
        # b2 skips its recorded local port 19; b3 starts at 19. Selector output first.
        self.assertEqual(
            switch.board_routes,
            [(2, 2, 20, 512), (2, 2, 21, 512), (3, 3, 19, 512), (3, 3, 20, 512)],
        )
        self.assertEqual(switch.physical_routes, [])  # never the single-board route
        self.assertEqual([(t.run_switch_id, t.physical_port) for t in tokens], [(12, 20), (13, 19)])
        self.assertEqual(
            finished[-1],
            {
                12: {"board": 2, "outcome": "complete", "highest_local_port": 20,
                     "customer_count": 18, "known_extra_count": 3},
                13: {"board": 3, "outcome": "complete", "highest_local_port": 19,
                     "customer_count": 18, "known_extra_count": None},
            },
        )
        self.assertIn("b2", {item.get("switch") for item in phases})


class SwitchExtrasSnapshotTests(unittest.TestCase):
    def test_switch_extras_are_kept_out_of_channel_projections(self):
        from application.database_run_read_model import build_database_run_snapshot

        repositories, unit, assignments, serials = saved_setup()
        workflow = DatabasePrimaryRunWorkflow(repositories, lambda: SimpleNamespace(ready=True))
        bands = {board: ("O band", SOURCE_CLI_READBACK) for board in (1, 2, 3, 4)}
        readings = readings_for({board: CURRENT_O for board in (1, 2, 3, 4)})
        specs = build_run_switch_specs(assignments, serials, bands, readings, "AT", NOW)
        context = workflow.start_new_run(
            unit_spec=UnitSpec("19300", "OSX-150-1A-072-9-FA-00B-6F", 72, "OSX-150"),
            switch_spec=SwitchSpec("ignored", "OSX-150", 72), installed_by="AT",
            initial_channel_map={c: c for c in range(1, 73)}, tested_by="AT",
            wavelength_mode="SM", operating_band="O band", application_version="test",
            measurement_hardware={}, limit_snapshot=LIMITS,
            part_number_snapshot="OSX-150-1A-072-9-FA-00B-6F", front_panel_channel_count=72,
            run_switches=specs,
        )
        from domain.database_records import MEASUREMENT_ROLE_EXTRA_CANDIDATE

        b2 = next(item for item in context.run_switches if item.cli_board_number == 2)
        b1 = next(item for item in context.run_switches if item.cli_board_number == 1)
        commit = workflow.measurements.commit
        prepare = workflow.measurements.prepare_measurement
        common = dict(wavelength_1_nm=1310, wavelength_1_il_db=.5, wavelength_2_nm=1550,
                      wavelength_2_il_db=.6, reference_snapshot={"r": 1}, written_by="AT")
        commit(prepare(run_id=context.run.run_id, logical_channel=19, physical_port=19,
                       run_switch_id=b2.run_switch_id, local_port=1, **common))
        commit(prepare(run_id=context.run.run_id, logical_channel=None, physical_port=19,
                       measurement_role=MEASUREMENT_ROLE_EXTRA_CANDIDATE,
                       run_switch_id=b2.run_switch_id, local_port=19, **common))
        commit(prepare(run_id=context.run.run_id, logical_channel=None, physical_port=19,
                       measurement_role=MEASUREMENT_ROLE_EXTRA_CANDIDATE,
                       run_switch_id=b1.run_switch_id, local_port=19, **common))
        loaded = workflow.load_run(context.run.run_id)
        self.assertEqual([item.channel for item in loaded.snapshot.measurements], [19])
        self.assertEqual(
            sorted((item.run_switch_id, item.local_port) for item in loaded.snapshot.switch_extras),
            sorted([(b1.run_switch_id, 19), (b2.run_switch_id, 19)]),
        )
        self.assertEqual(len(loaded.snapshot.measurement_attempts), 1)

        from PyQt5.QtWidgets import QApplication

        from ui.multi_switch_run_workflow import SwitchExtrasDialog

        QApplication.instance() or QApplication([])
        dialog = SwitchExtrasDialog(loaded, (1310, 1550))
        self.assertEqual(dialog.table.rowCount(), 2)
        self.assertTrue(dialog.table.item(0, 0).text().startswith("b1"))

    def test_extra_count_is_recorded_as_audited_correction(self):
        from ilm_app import MainWindow
        from PyQt5.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        repositories, unit, assignments, _serials = saved_setup()
        workflow = DatabasePrimaryRunWorkflow(repositories, lambda: SimpleNamespace(ready=True))
        window = MainWindow(database_workflow=workflow)
        self.addCleanup(window.close)
        window._record_switch_extra_counts(unit.unit_id, {2: 5})
        b2 = next(item for item in repositories.active_for_unit(unit.unit_id) if item.cli_board_number == 2)
        self.assertEqual(b2.extra_port_count, 5)
        b2_before = next(item for item in assignments if item.cli_board_number == 2)
        self.assertEqual(b2.assignment_id, b2_before.assignment_id)  # corrected in place


class SwitchReplacementTests(unittest.TestCase):
    """Per-switch replacements and spares in local ports (Stage 3b, D17-D19)."""

    def setUp(self):
        from domain.database_records import MEASUREMENT_ROLE_EXTRA_CANDIDATE

        self.repositories, self.unit, assignments, serials = saved_setup()
        self.workflow = DatabasePrimaryRunWorkflow(
            self.repositories, lambda: SimpleNamespace(ready=True)
        )
        bands = {board: ("O band", SOURCE_CLI_READBACK) for board in (1, 2, 3, 4)}
        readings = readings_for({board: CURRENT_O for board in (1, 2, 3, 4)})
        specs = build_run_switch_specs(assignments, serials, bands, readings, "AT", NOW)
        context = self.workflow.start_new_run(
            unit_spec=UnitSpec("19300", "OSX-150-1A-072-9-FA-00B-6F", 72, "OSX-150"),
            switch_spec=SwitchSpec("ignored", "OSX-150", 72), installed_by="AT",
            initial_channel_map={c: c for c in range(1, 73)}, tested_by="AT",
            wavelength_mode="SM", operating_band="O band", application_version="test",
            measurement_hardware={}, limit_snapshot=LIMITS,
            part_number_snapshot="OSX-150-1A-072-9-FA-00B-6F", front_panel_channel_count=72,
            run_switches=specs,
        )
        self.run = context.run
        self.b1 = next(item for item in context.run_switches if item.cli_board_number == 1)
        self.b2 = next(item for item in context.run_switches if item.cli_board_number == 2)
        self.minute = 0
        for channel in range(19, 37):
            self.write(channel, 3.0 if channel == 20 else .5, self.b2, channel - 18)
        for local, loss in ((19, .4), (20, .45)):
            self.write(None, loss, self.b2, local, MEASUREMENT_ROLE_EXTRA_CANDIDATE)
        self.write(None, .3, self.b1, 21, MEASUREMENT_ROLE_EXTRA_CANDIDATE)

    def write(self, channel, loss, run_switch, local, role=None):
        from domain.database_records import MEASUREMENT_ROLE_LOGICAL_CHANNEL

        self.minute += 1
        return self.workflow.measurements.commit(self.workflow.measurements.prepare_measurement(
            run_id=self.run.run_id, logical_channel=channel,
            physical_port=channel if channel is not None else local,
            measurement_role=role or MEASUREMENT_ROLE_LOGICAL_CHANNEL,
            wavelength_1_nm=1310, wavelength_1_il_db=loss, wavelength_2_nm=1550,
            wavelength_2_il_db=loss, reference_snapshot={"r": 1}, written_by="AT",
            written_at_utc=NOW + timedelta(minutes=self.minute),
            run_switch_id=run_switch.run_switch_id, local_port=local,
        ))

    def projection_for(self, board):
        from domain.limit_profiles import LimitProfile

        results = self.workflow.build_switch_replacement_projections(
            self.run.run_id, LimitProfile.from_mapping(LIMITS)
        )
        return next(item for item in results if item[0].cli_board_number == board)

    def record(self, channel, local, spares=()):
        from application.replacement_persistence_workflow import ReplacementChangeRequest

        return self.workflow.replacements.apply_changes(
            assignment_id=self.b2.assignment_id, related_run_id=self.run.run_id,
            replacements=[ReplacementChangeRequest(channel, local, "Failing", "AT")],
            spares_to_designate=spares, spare_operator="AT",
            recorded_at_utc=NOW + timedelta(hours=1),
        )

    def test_serving_switch_map_is_customer_channel_to_local_port(self):
        routing = self.workflow.replacements.load_assignment(self.b2.assignment_id)
        self.assertEqual(dict(routing.effective_channel_map), {c: c - 18 for c in range(19, 37)})
        self.assertEqual(
            [item.physical_port for item in routing.confirmed_extra_ports], [19, 20]
        )

    def test_analysis_uses_only_that_switch_and_one_spare(self):
        _switch, _routing, projection = self.projection_for(2)
        result = projection.analysis_result
        self.assertEqual(
            [(item["logical_channel"], item["current_physical_port"], item["candidate_physical_port"])
             for item in result["recommendations"]],
            [(2, 2, 19)],  # local channel 2 = customer 20; b1's better extra is not offered
        )
        self.assertEqual([item["physical_port"] for item in result["bottom_spares"]], [20])

    def test_recorded_replacement_moves_the_channel_and_retires_old_readings(self):
        from application.replacement_persistence_workflow import ReplacementBatchValidationError

        with self.assertRaises(ReplacementBatchValidationError):
            self.record(20, 21)  # b1's extra port is not one of b2's
        snapshot = self.record(20, 19, spares=(20,))
        self.assertEqual(snapshot.effective_channel_map[20], 19)
        self.assertEqual(snapshot.active_spares, (20,))

        context = self.workflow.load_run(self.run.run_id)
        eligibility = context.multi_switch_eligibility
        self.assertEqual(dict(eligibility.local_routes), {20: (19, 2)})
        self.assertEqual(eligibility.local_port_for(20, 2), 19)
        self.assertEqual(eligibility.local_port_for(21, 3), 3)
        self.assertNotIn(20, [item.channel for item in context.snapshot.measurements
                              if eligibility.allows(self.run.run_id, item)])
        _switch, _routing, projection = self.projection_for(2)
        self.assertEqual(
            [item.state for item in projection.verifications], ["awaiting_retest"]
        )

        self.minute = 120  # after the replacement was recorded
        self.write(20, .45, self.b2, 19)  # retest through the new local port
        context = self.workflow.load_run(self.run.run_id)
        self.assertIn(20, [item.channel for item in context.snapshot.measurements
                           if context.multi_switch_eligibility.allows(self.run.run_id, item)])
        _switch, _routing, projection = self.projection_for(2)
        self.assertEqual([item.state for item in projection.verifications], ["verified_passing"])

    def test_window_records_ticked_rows_per_switch(self):
        from unittest.mock import patch

        from PyQt5.QtCore import Qt
        from PyQt5.QtWidgets import QApplication

        from ilm_app import MainWindow
        from ui.multi_switch_run_workflow import SwitchReplacementsDialog

        QApplication.instance() or QApplication([])
        window = MainWindow(database_workflow=self.workflow)
        self.addCleanup(window.close)
        window.database_run_context = self.workflow.load_run(self.run.run_id)
        seen = {}

        def tick_and_save(dialog):
            sections = {item[0].cli_board_number: item for item in dialog._sections}
            _switch, _routing, rows, spare_box = sections[2]
            seen["rows"] = [(channel, current, candidate) for _c, channel, current, candidate in rows]
            rows[0][0].setCheckState(Qt.Checked)
            spare_box.setChecked(True)
            dialog.operator_edit.setText("AT")
            return 1

        with patch.object(SwitchReplacementsDialog, "exec_", tick_and_save), \
                patch.object(window, "_apply_database_run_context") as applied:
            window.show_replacement_analysis()
        self.assertEqual(seen["rows"], [(20, 2, 19)])
        routing = self.workflow.replacements.load_assignment(self.b2.assignment_id)
        self.assertEqual(routing.effective_channel_map[20], 19)
        self.assertEqual(routing.active_spares, (20,))
        (replacement,) = routing.replacement_history
        self.assertEqual(replacement.related_run_id, self.run.run_id)
        applied.assert_called_once()

    def test_range_of_a_switch_with_replacements_cannot_be_corrected(self):
        from dataclasses import replace

        self.record(20, 19)
        self.repositories.finish(
            self.run.run_id, "complete", datetime.now(timezone.utc) + timedelta(hours=2)
        )
        setup = SwitchSetupWorkflow(self.repositories, clock=Clock())
        state = setup.load(self.unit.unit_id)
        rows = [
            replace(row, channel_end=35) if row.cli_board_number == 2
            else replace(row, channel_start=36) if row.cli_board_number == 3
            else row
            for row in state.entries
        ]
        with self.assertRaisesRegex(ValueError, "recorded replacements"):
            setup.save(state, rows, "AT", reason="Range typo")


def replace_id(item, run_switch_id):
    from domain.database_records import RunSwitchRecord

    fields = {name: getattr(item, name) for name in item.__dataclass_fields__}
    return RunSwitchRecord(run_switch_id=run_switch_id, run_id=1, **fields)


if __name__ == "__main__":
    unittest.main()
