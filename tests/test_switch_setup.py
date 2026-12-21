import unittest
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from domain.database_records import (
    AssignmentCorrectionSpec,
    AssignmentRecord,
    AssignmentSpec,
    AttestationSpec,
    MeasurementWriteSpec,
    RunStartSpec,
    RunSwitchRecord,
    RunSwitchSpec,
    SwitchSpec,
    correction_history_entry,
    validate_active_switch_set,
    validate_measurement_run_switch,
)
from domain.switch_setup import (
    SwitchRole,
    SwitchSetupEntry,
    apply_equal_layout,
    serving_entry,
    validate_switch_setup,
)


NOW = datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc)


def layout_19259():
    rows = [SwitchSetupEntry(0, "SW-MAIN", SwitchRole.MAIN_SELECTOR, "12345", "OPTx")]
    rows += [
        SwitchSetupEntry(board, "SW-%d" % board, SwitchRole.CHANNEL_SERVING, "100%d" % board, "MEMSx")
        for board in range(1, 9)
    ]
    return apply_equal_layout(rows, 36)


class SwitchSetupValidationTests(unittest.TestCase):
    def test_equal_layout_covers_288_channels(self):
        rows = layout_19259()
        self.assertEqual(validate_switch_setup(rows, 288), [])
        self.assertEqual((rows[1].channel_start, rows[1].channel_end, rows[1].selector_output), (1, 36, 1))
        self.assertEqual((rows[8].channel_start, rows[8].channel_end, rows[8].selector_output), (253, 288, 8))
        b2 = serving_entry(rows, 37)
        self.assertEqual(b2.board_address, "b2")
        # D3: b2 local channel 1 is customer 37; local 36 is customer 72.
        self.assertEqual(b2.local_port_for(37), 1)
        self.assertEqual(b2.local_port_for(72), 36)
        with self.assertRaises(ValueError):
            b2.local_port_for(73)

    def test_gap_overlap_and_outside_ranges_are_reported(self):
        from dataclasses import replace

        rows = layout_19259()
        rows[2] = replace(rows[2], channel_start=30, channel_end=60)
        codes = {issue.code for issue in validate_switch_setup(rows, 288)}
        self.assertIn("overlap", codes)
        self.assertIn("gap", codes)
        codes = {issue.code for issue in validate_switch_setup(layout_19259(), 252)}
        self.assertEqual(codes, {"outside"})

    def test_main_selector_rules(self):
        from dataclasses import replace

        rows = layout_19259()
        missing_main = rows[1:]
        self.assertIn("main_selector", {i.code for i in validate_switch_setup(missing_main, 288)})
        moved = [replace(rows[0], cli_board_number=9)] + rows[1:]
        self.assertIn("main_selector", {i.code for i in validate_switch_setup(moved, 288)})

    def test_serials_outputs_and_extra_counts(self):
        from dataclasses import replace

        rows = layout_19259()
        rows[2] = replace(rows[2], switch_serial="sw-1", selector_output=1, extra_port_count=-1)
        rows[3] = replace(rows[3], switch_serial="")
        codes = {issue.code for issue in validate_switch_setup(rows, 288)}
        self.assertTrue({"duplicate_serial", "duplicate_output", "invalid_extra", "missing_serial"} <= codes)
        self.assertIn("missing_count", {i.code for i in validate_switch_setup(layout_19259(), None)})


def assignment(assignment_id, switch_id, role, **fields):
    return AssignmentRecord(
        assignment_id, 1, switch_id, NOW, "AT", {}, switch_role=role, **fields
    )


class AssignmentRoleRecordTests(unittest.TestCase):
    def test_role_fields_mirror_sql_checks(self):
        AssignmentSpec(1, 1, NOW, "AT", {1: 1})
        AssignmentSpec(1, 1, NOW, "AT", {}, switch_role="main_selector", cli_board_number=0)
        for fields in (
            {"switch_role": "single", "cli_board_number": 1},
            {"switch_role": "main_selector", "cli_board_number": 1},
            {"switch_role": "main_selector", "cli_board_number": 0, "channel_start": 1, "channel_end": 2},
            {"switch_role": "channel_serving", "cli_board_number": 0, "channel_start": 1, "channel_end": 2, "selector_output": 1},
            {"switch_role": "channel_serving", "cli_board_number": 1, "channel_start": 3, "channel_end": 2, "selector_output": 1},
            {"switch_role": "channel_serving", "cli_board_number": 1, "channel_start": 1, "channel_end": 2},
            {"switch_role": "bogus"},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                AssignmentSpec(1, 1, NOW, "AT", {}, **fields)

    def test_internal_switch_spec_allows_unknown_scpi_identity(self):
        spec = SwitchSpec("SW-1", None, None)
        self.assertIsNone(spec.switch_model)
        with self.assertRaises(ValueError):
            SwitchSpec("SW-1", "OSX-150", 0)

    def test_active_set_rules(self):
        main = assignment(1, 1, "main_selector", cli_board_number=0)
        b1 = assignment(2, 2, "channel_serving", cli_board_number=1, channel_start=1, channel_end=36, selector_output=1)
        b2 = assignment(3, 3, "channel_serving", cli_board_number=2, channel_start=37, channel_end=72, selector_output=2)
        single = assignment(4, 4, "single")
        validate_active_switch_set(())
        validate_active_switch_set((single,))
        validate_active_switch_set((main, b1, b2))
        overlap = assignment(5, 5, "channel_serving", cli_board_number=3, channel_start=30, channel_end=40, selector_output=3)
        same_output = assignment(5, 5, "channel_serving", cli_board_number=3, channel_start=73, channel_end=80, selector_output=2)
        for items in ((single, main, b1), (main,), (b1,), (main, b1, overlap), (main, b1, b2, same_output)):
            with self.subTest(items=[item.assignment_id for item in items]), self.assertRaises(ValueError):
                validate_active_switch_set(items)

    def test_correction_entry_records_changes_only(self):
        b2 = assignment(3, 3, "channel_serving", cli_board_number=2, channel_start=37, channel_end=72,
                        selector_output=2, extra_port_count=3, board_serial="10054", board_type="MEMSx")
        same = AssignmentCorrectionSpec(3, "correction", 2, "10054", "MEMSx", 2, 37, 72, 3)
        self.assertIsNone(correction_history_entry(b2, same, NOW, "AT"))
        entry = correction_history_entry(
            b2, AssignmentCorrectionSpec(3, "correction", 2, "10054", "MEMSx", 2, 37, 72, 4, reason="Recount"), NOW, "AT"
        )
        self.assertEqual(entry["before"], {"extra_port_count": 3})
        self.assertEqual(entry["reason"], "Recount")
        with self.assertRaisesRegex(ValueError, "different board serial"):
            correction_history_entry(
                b2,
                AssignmentCorrectionSpec(3, "board_replaced", 2, "10054", "MEMSx", 2, 37, 72, 4),
                NOW,
                "AT",
            )

    def test_attestation_requires_text_and_range(self):
        AttestationSpec(1, 2, 1, 36, "AT", NOW, "Unchanged")
        for args in ((1, 1, 1, 36, "AT", NOW, "x"), (1, 2, 36, 1, "AT", NOW, "x"), (1, 2, 1, 36, " ", NOW, "x"), (1, 2, 1, 36, "AT", NOW, " ")):
            with self.subTest(args=args[:4]), self.assertRaises(ValueError):
                AttestationSpec(*args)


def run_switches():
    return (
        RunSwitchRecord(assignment_id=1, switch_role="main_selector", switch_serial="M", cli_board_number=0,
                        run_switch_id=10, run_id=5),
        RunSwitchRecord(assignment_id=2, switch_role="channel_serving", switch_serial="A", cli_board_number=1,
                        selector_output=1, channel_start=1, channel_end=36, run_band="O band",
                        run_switch_id=11, run_id=5),
        RunSwitchRecord(assignment_id=3, switch_role="channel_serving", switch_serial="B", cli_board_number=2,
                        selector_output=2, channel_start=37, channel_end=72, run_band="C band",
                        run_switch_id=12, run_id=5),
    )


def write(channel, run_switch_id=None, local_port=None):
    return MeasurementWriteSpec(
        uuid4(), 5, channel, 1310, Decimal("0.5"), 1550, Decimal("0.6"), {"r": 1}, NOW, "AT",
        physical_port=channel, run_switch_id=run_switch_id, local_port=local_port,
    )


class RunSwitchTests(unittest.TestCase):
    def test_run_switch_set_validation(self):
        specs = tuple(
            RunSwitchSpec(**{name: getattr(item, name) for name in RunSwitchSpec.__dataclass_fields__})
            for item in run_switches()
        )
        start = RunStartSpec(1, uuid4(), NOW, "AT", "SM", "Mixed", "test", run_switches=tuple(reversed(specs)))
        self.assertEqual([item.cli_board_number for item in start.run_switches], [0, 1, 2])
        for bad in (specs[1:], specs[:1], (specs[0], specs[1], specs[1])):
            with self.subTest(count=len(bad)), self.assertRaises(ValueError):
                RunStartSpec(1, uuid4(), NOW, "AT", "SM", "Mixed", "test", run_switches=bad)
        with self.assertRaisesRegex(ValueError, "no operating band"):
            RunSwitchSpec(1, "main_selector", "M", 0, run_band="O band")
        with self.assertRaisesRegex(ValueError, "Invalid switch operating band"):
            RunSwitchSpec(2, "channel_serving", "A", 1, selector_output=1, channel_start=1, channel_end=36, run_band="Mixed")

    def test_measurement_switch_rules(self):
        switches = run_switches()
        validate_measurement_run_switch(write(5), ())
        validate_measurement_run_switch(write(40, 12, 4), switches)
        for spec, switch_set, message in (
            (write(5, 11, 5), (), "single-switch run"),
            (write(40), switches, "name its switch"),
            (write(40, 99, 4), switches, "does not belong"),
            (write(40, 11, 40), switches, "does not serve"),
            (write(40, 12, 5), switches, "local port"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                validate_measurement_run_switch(spec, switch_set)
        with self.assertRaises(ValueError):
            write(40, 12, None)


if __name__ == "__main__":
    unittest.main()
