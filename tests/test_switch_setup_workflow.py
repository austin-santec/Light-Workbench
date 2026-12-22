"""Switch Setup workflow, board scan and dialog (multi-switch Stage 2b)."""

import os
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from application.switch_setup_workflow import (
    BOARD_SERIAL_CHANGED,
    DECISION_CORRECTION,
    DECISION_SWITCH_REPLACED,
    MISSING_BOARD,
    NEW_BOARD,
    PLACEHOLDER_REMOVAL_REASON,
    SwitchSetupError,
    SwitchSetupWorkflow,
    compare_scan,
    entries_from_scan,
)
from domain.database_records import AssignmentSpec, RunStartSpec, SwitchSpec, UnitSpec
from domain.switch_boards import (
    SwitchBoardLayoutResult,
    SwitchBoardScanResult,
    board_firmware_command,
    parse_switch_boards,
)
from domain.switch_firmware import parse_switch_firmware
from domain.switch_setup import SwitchRole, apply_equal_layout
from hardware.optical_switch import SantecOpticalSwitch
from infrastructure.database.memory_repositories import InMemoryRepositories
from tests.test_switch_boards import CAPTURED_REPLY, boards_client

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)
# Captured b1 fw reply (2026-12-21); build author omitted.
BOARD_FW = "Version: 01.00.00\nBuilt on: 2026/08/24\nHash: 0dac64a5\nFW type: mems_rsc_base\n"


def captured_scan(**serial_overrides):
    reply = CAPTURED_REPLY
    for old, new in serial_overrides.items():
        reply = reply.replace(old, new)
    inventory = parse_switch_boards(reply)
    firmware = {
        board.number: parse_switch_firmware(BOARD_FW)
        for board in inventory.boards
        if board.is_mems
    }
    return SwitchBoardScanResult(SwitchBoardLayoutResult(inventory), firmware)


class Clock:
    def __init__(self):
        self.value = NOW

    def __call__(self):
        self.value += timedelta(minutes=1)
        return self.value


def seeded_placeholder_unit():
    """A 72-channel unit recorded today as one assembly-level switch with one run."""
    repositories = InMemoryRepositories()
    unit = repositories.get_or_create(
        UnitSpec("19300", "OSX-150-1A-072-9-FA-00B-6F", 72, "OSX-150")
    )
    placeholder = repositories.get_or_create(SwitchSpec("4xMEMS-1xMECH", "OSX-150", 72))
    assignment = repositories.install(
        AssignmentSpec(unit.unit_id, placeholder.switch_id, NOW - timedelta(days=1), "AT",
                       {channel: channel for channel in range(1, 73)})
    )
    run = repositories.create_next(
        RunStartSpec(assignment.assignment_id, uuid4(), NOW - timedelta(days=1), "AT",
                     "SM", "O band", "test", front_panel_channel_count=72)
    )
    repositories.finish(run.run_id, "complete", NOW - timedelta(hours=20))
    return repositories, unit, assignment


def filled_rows(scan, saved=()):
    rows = entries_from_scan(scan, saved)
    rows = [
        replace(row, switch_serial=row.switch_serial or "SW-%s" % row.board_address.upper())
        for row in rows
    ]
    return apply_equal_layout(rows, 18)


class SwitchSetupWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.repositories, self.unit, self.placeholder = seeded_placeholder_unit()
        self.workflow = SwitchSetupWorkflow(self.repositories, clock=Clock())

    def hand_over(self, attest_b1=True):
        state = self.workflow.load(self.unit.unit_id)
        rows = filled_rows(captured_scan())
        attestations = {1: "Hardware unchanged since run 1"} if attest_b1 else {}
        return self.workflow.save(state, rows, "AT", attestations=attestations)

    def test_placeholder_hand_over_with_attestation(self):
        state = self.workflow.load(self.unit.unit_id)
        self.assertIsNotNone(state.placeholder)
        self.assertEqual(state.placeholder.switch_serial, "4xMEMS-1xMECH")
        self.assertEqual(state.placeholder.run_numbers, (1,))
        self.assertFalse(state.has_saved_setup)

        record = self.hand_over()
        self.assertEqual([item.cli_board_number for item in record.active], [0, 1, 2, 3, 4])
        self.assertEqual(record.active[0].switch_role, "main_selector")
        self.assertEqual(record.active[0].board_type, "OPTx")
        self.assertIsNone(record.active[0].board_firmware)  # no OPTx fw capture
        self.assertEqual(record.active[1].board_firmware["version"], "01.00.00")
        self.assertEqual((record.active[4].channel_start, record.active[4].channel_end), (55, 72))
        (removed,) = record.removed
        self.assertEqual(removed.assignment_id, self.placeholder.assignment_id)
        self.assertEqual(removed.removal_reason, PLACEHOLDER_REMOVAL_REASON)
        (attestation,) = record.attestations
        self.assertEqual((attestation.channel_start, attestation.channel_end), (1, 18))
        self.assertEqual(self.repositories.get_active(self.unit.unit_id).cli_board_number, 0)
        # Internal switches are stored without a SCPI model/count.
        self.assertIsNone(self.repositories.get_by_serial("SW-B1").switch_model)

    def test_reload_round_trips_and_unchanged_save_is_a_no_op(self):
        self.hand_over()
        state = self.workflow.load(self.unit.unit_id)
        self.assertIsNone(state.placeholder)
        self.assertEqual([entry.switch_serial for entry in state.entries],
                         ["SW-B0", "SW-B1", "SW-B2", "SW-B3", "SW-B4"])
        self.assertIsNone(self.workflow.build_change(state, state.entries, "AT"))
        self.assertEqual(compare_scan(state.entries, captured_scan()), [])

    def test_board_only_replacement_keeps_the_assignment(self):
        self.hand_over()
        state = self.workflow.load(self.unit.unit_id)
        scan = captured_scan(**{"10054": "20054"})
        (difference,) = compare_scan(state.entries, scan)
        self.assertEqual((difference.kind, difference.cli_board_number), (BOARD_SERIAL_CHANGED, 2))
        self.assertIn("10054", difference.describe())
        before = {item.cli_board_number: item.assignment_id for item in state.assignments}
        record = self.workflow.save(state, entries_from_scan(scan, state.entries), "AT")
        (corrected,) = record.corrected
        self.assertEqual(corrected.assignment_id, before[2])
        self.assertEqual(corrected.board_serial, "20054")
        self.assertEqual(corrected.correction_history[0]["kind"], "board_replaced")
        self.assertEqual(record.removed, ())

    def test_rescan_with_only_a_new_query_time_changes_nothing(self):
        self.hand_over()
        state = self.workflow.load(self.unit.unit_id)
        rows = [
            replace(row, board_firmware=dict(row.board_firmware, queried_at_utc="2027-01-01T00:00:00Z"))
            if row.board_firmware is not None else row
            for row in entries_from_scan(captured_scan(), state.entries)
        ]
        self.assertIsNone(self.workflow.build_change(state, rows, "AT"))
        updated = [
            replace(row, board_firmware=dict(row.board_firmware, version="02.00.00"))
            if row.cli_board_number == 1 else row
            for row in rows
        ]
        (correction,) = self.workflow.build_change(state, updated, "AT").corrections
        self.assertEqual(correction.cli_board_number, 1)

    def test_correct_setup_decision_records_a_correction(self):
        self.hand_over()
        state = self.workflow.load(self.unit.unit_id)
        scan = captured_scan(**{"10054": "20054"})
        record = self.workflow.save(
            state, entries_from_scan(scan, state.entries), "AT",
            board_decisions={2: DECISION_CORRECTION},
        )
        self.assertEqual(record.corrected[0].correction_history[0]["kind"], "correction")

    def test_switch_replaced_requires_new_serial_and_reason(self):
        self.hand_over()
        state = self.workflow.load(self.unit.unit_id)
        scan = captured_scan(**{"10085": "20085"})
        rows = entries_from_scan(scan, state.entries)
        with self.assertRaisesRegex(SwitchSetupError, "new switch serial"):
            self.workflow.build_change(
                state, rows, "AT", board_decisions={3: DECISION_SWITCH_REPLACED}
            )
        rows = [replace(row, switch_serial="SW-NEW") if row.cli_board_number == 3 else row for row in rows]
        with self.assertRaisesRegex(SwitchSetupError, "reason"):
            self.workflow.build_change(state, rows, "AT")
        record = self.workflow.save(state, rows, "AT", reason="Switch 3 failed")
        self.assertEqual([item.removal_reason for item in record.removed], ["Switch 3 failed"])
        self.assertEqual(self.repositories.get_switch(record.installed[0].switch_id).switch_serial, "SW-NEW")

    def test_used_setup_correction_requires_reason(self):
        self.hand_over()
        state = self.workflow.load(self.unit.unit_id)
        state = replace(
            state,
            referenced_assignment_ids=frozenset(item.assignment_id for item in state.assignments),
        )
        rows = [replace(row, extra_port_count=2) if row.cli_board_number == 1 else row for row in state.entries]
        with self.assertRaisesRegex(SwitchSetupError, "used by earlier runs"):
            self.workflow.build_change(state, rows, "AT")
        change = self.workflow.build_change(state, rows, "AT", reason="Counted extras")
        self.assertEqual(len(change.corrections), 1)

    def test_invalid_layout_and_foreign_switch_are_rejected(self):
        state = self.workflow.load(self.unit.unit_id)
        rows = filled_rows(captured_scan())
        with self.assertRaisesRegex(SwitchSetupError, "not covered"):
            self.workflow.build_change(state, rows[:-1], "AT")
        other = self.repositories.get_or_create(UnitSpec("OTHER", None, 48))
        foreign = self.repositories.get_or_create(SwitchSpec("SW-B1", None, None))
        self.repositories.install(AssignmentSpec(other.unit_id, foreign.switch_id, NOW, "AT", {1: 1}))
        with self.assertRaisesRegex(SwitchSetupError, "another unit"):
            self.workflow.build_change(state, rows, "AT")

    def test_attestation_needs_reason_and_serving_board(self):
        state = self.workflow.load(self.unit.unit_id)
        rows = filled_rows(captured_scan())
        with self.assertRaisesRegex(SwitchSetupError, "attestation reason"):
            self.workflow.build_change(state, rows, "AT", attestations={1: " "})
        with self.assertRaisesRegex(SwitchSetupError, "not a channel-serving"):
            self.workflow.build_change(state, rows, "AT", attestations={0: "x"})

    def test_copy_layout_from_another_unit(self):
        self.hand_over()
        rows = self.workflow.copy_layout_from("19300")
        self.assertEqual([row.switch_serial for row in rows], [""] * 5)
        self.assertEqual([(row.channel_start, row.selector_output) for row in rows[1:]],
                         [(1, 1), (19, 2), (37, 3), (55, 4)])
        with self.assertRaisesRegex(SwitchSetupError, "not found"):
            self.workflow.copy_layout_from("missing")

    def test_scan_comparison_reports_new_and_missing_boards(self):
        self.hand_over()
        state = self.workflow.load(self.unit.unit_id)
        reply = CAPTURED_REPLY.replace(',"b4":"10048, MEMSx"', ',"b5":"10099, MEMSx"')
        scan = SwitchBoardScanResult(SwitchBoardLayoutResult(parse_switch_boards(reply)))
        kinds = {(item.kind, item.cli_board_number) for item in compare_scan(state.entries, scan)}
        self.assertEqual(kinds, {(MISSING_BOARD, 4), (NEW_BOARD, 5)})

    def test_single_board_and_failed_scans_cannot_seed_a_setup(self):
        single = parse_switch_boards('{"b0":"10001, MEMSx"}')
        with self.assertRaisesRegex(SwitchSetupError, "single board"):
            entries_from_scan(SwitchBoardScanResult(SwitchBoardLayoutResult(single)))
        with self.assertRaisesRegex(SwitchSetupError, "timed out"):
            entries_from_scan(SwitchBoardScanResult(SwitchBoardLayoutResult(error="timed out")))


class BoardScanAdapterTests(unittest.TestCase):
    def adapter(self, boards):
        adapter = SantecOpticalSwitch(
            band_client=MagicMock(),
            firmware_client=MagicMock(),
            cli_router=MagicMock(),
            boards_client=boards,
        )
        adapter.instrument = MagicMock()
        adapter.model = "OSX-150"
        adapter.get_ip_address = MagicMock(return_value="192.0.2.15")
        return adapter

    def test_scan_reads_fw_only_from_memsx_boards_and_refreshes_layout(self):
        boards = boards_client(parse_switch_boards(CAPTURED_REPLY))
        adapter = self.adapter(boards)
        adapter._firmware_client.query.side_effect = lambda address, board: (
            (_ for _ in ()).throw(ValueError("no reply")) if board == 3 else parse_switch_firmware(BOARD_FW)
        )
        adapter.get_board_layout()
        result = adapter.scan_switch_boards()
        self.assertEqual(boards.query.call_count, 2)  # scan replaces the cached layout
        boards_queried = [call.args[1] for call in adapter._firmware_client.query.call_args_list]
        self.assertEqual(boards_queried, [1, 2, 3, 4])
        self.assertEqual(sorted(result.firmware), [1, 2, 4])
        self.assertEqual(result.firmware_errors, {3: "no reply"})
        adapter._band_client.write.assert_not_called()
        adapter._cli_router.route.assert_not_called()

    def test_scan_error_and_non_osx150_do_not_raise(self):
        adapter = self.adapter(boards_client(error=OSError("refused")))
        result = adapter.scan_switch_boards()
        self.assertIn("refused", result.layout.error)
        adapter._firmware_client.query.assert_not_called()
        adapter.model = "OSX-100"
        self.assertIn("OSX-150", adapter.scan_switch_boards().layout.error)

    def test_board_firmware_command_is_the_captured_form(self):
        self.assertEqual(board_firmware_command(4), "b4 fw")
        with self.assertRaises(ValueError):
            board_firmware_command(-1)


class SwitchSetupDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt5.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_scan_layout_attest_and_save(self):
        from ui.switch_setup_dialog import COL_ROLE, COL_SWITCH_SERIAL, COL_ATTEST, SwitchSetupDialog

        repositories, unit, _placeholder = seeded_placeholder_unit()
        workflow = SwitchSetupWorkflow(repositories, clock=Clock())
        state = workflow.load(unit.unit_id)
        saved = {}

        def save(entries, **options):
            saved["options"] = options
            return workflow.save(state, entries, "AT", **options)

        dialog = SwitchSetupDialog(state, save=save, copy_from=workflow.copy_layout_from)
        self.assertFalse(dialog.table.isColumnHidden(COL_ATTEST))
        requested = []
        dialog.scan_requested.connect(lambda: requested.append(True))
        dialog.scan_button.click()
        self.assertEqual(requested, [True])
        self.assertFalse(dialog.scan_button.isEnabled())
        dialog.apply_scan_result(captured_scan(), None)
        self.assertEqual(dialog.table.rowCount(), 5)
        self.assertIsNone(dialog.table.cellWidget(0, COL_ROLE))  # b0 fixed main selector
        for row in range(5):
            dialog.table.cellWidget(row, COL_SWITCH_SERIAL).setText("SW-%d" % row)
        dialog.channels_per_switch.setValue(18)
        dialog.apply_layout_button.click()
        entries = dialog.entries()
        self.assertEqual([entry.role for entry in entries][:2],
                         [SwitchRole.MAIN_SELECTOR, SwitchRole.CHANNEL_SERVING])
        self.assertEqual((entries[2].channel_start, entries[2].selector_output), (19, 2))
        self.assertEqual(entries[1].board_firmware["version"], "01.00.00")
        dialog.table.cellWidget(1, COL_ATTEST).setChecked(True)
        dialog.attestation_reason.setText("Unchanged")
        dialog.save_button.click()
        self.assertEqual(saved["options"]["attestations"], {1: "Unchanged"})
        self.assertIsNotNone(dialog.result_record)
        self.assertEqual(len(dialog.result_record.attestations), 1)

    def test_unused_board_is_excluded_and_scan_error_is_shown(self):
        from ui.switch_setup_dialog import COL_ROLE, ROLE_NOT_USED, SwitchSetupDialog

        repositories, unit, _placeholder = seeded_placeholder_unit()
        state = SwitchSetupWorkflow(repositories).load(unit.unit_id)
        dialog = SwitchSetupDialog(state, save=MagicMock())
        dialog.apply_scan_result(None, RuntimeError("Optical switch is not connected"))
        self.assertIn("not connected", dialog.scan_status.text())
        dialog.apply_scan_result(captured_scan(), None)
        dialog.table.cellWidget(4, COL_ROLE).setCurrentText(ROLE_NOT_USED)
        self.assertEqual([entry.cli_board_number for entry in dialog.entries()], [0, 1, 2, 3])
        dialog.channels_per_switch.setValue(24)
        dialog.apply_layout_button.click()
        self.assertEqual([entry.cli_board_number for entry in dialog.entries()], [0, 1, 2, 3])
        self.assertEqual(dialog.entries()[-1].channel_end, 72)

    def test_board_serial_change_offers_decisions(self):
        from ui.switch_setup_dialog import SwitchSetupDialog

        repositories, unit, _placeholder = seeded_placeholder_unit()
        workflow = SwitchSetupWorkflow(repositories, clock=Clock())
        state = workflow.load(unit.unit_id)
        workflow.save(state, filled_rows(captured_scan()), "AT")
        state = workflow.load(unit.unit_id)
        dialog = SwitchSetupDialog(state, save=MagicMock())
        self.assertTrue(dialog.table.isColumnHidden(10))
        dialog.apply_scan_result(captured_scan(**{"10054": "20054"}), None)
        self.assertFalse(dialog.differences_box.isHidden())
        self.assertEqual(dialog.board_decisions(), {2: "board_replaced"})


if __name__ == "__main__":
    unittest.main()
