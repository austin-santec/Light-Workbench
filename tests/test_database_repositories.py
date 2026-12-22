import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from config.database_config import DatabaseSettings
from domain.database_records import (
    AssignmentCorrectionSpec,
    AssignmentRemovalSpec,
    AssignmentSpec,
    PendingAttestationSpec,
    RunSwitchSpec,
    SwitchSetupChangeSpec,
    MeasurementSpec,
    MeasurementWriteSpec,
    MEASUREMENT_ROLE_EXTRA_CANDIDATE,
    ReplacementSpec,
    RunStartSpec,
    RunSpec,
    SpareEventSpec,
    SwitchSpec,
    UnitSpec,
)
from domain.unit_notes import UnitNotesConflictError
from domain.switch_firmware import parse_switch_firmware
from infrastructure.database.connection import DatabaseConnectionFactory
from infrastructure.database.memory_repositories import InMemoryRepositories
from infrastructure.database.sql_repositories import SqlRepositories


NOW = datetime(2026, 10, 14, 12, 0, tzinfo=timezone.utc)


class RepositoryContractMixin:
    repository = None

    def exercise_repository_contract(self):
        repository = self.repository
        token = uuid4().hex
        unit = repository.get_or_create(
            UnitSpec(
                main_board_serial="unit-" + token,
                part_number="OSX-150-1A-048-09-FA-00B-3H",
                front_panel_channel_count=48,
                unit_model="OSX-150",
            )
        )
        self.assertEqual(
            repository.get_or_create(
                UnitSpec(unit.main_board_serial, front_panel_channel_count=48)
            ).unit_id,
            unit.unit_id,
        )
        self.assertEqual(repository.get_unit(unit.unit_id).unit_id, unit.unit_id)
        self.assertEqual(
            repository.get_by_main_board_serial(unit.main_board_serial).unit_id,
            unit.unit_id,
        )
        switch = repository.get_or_create(
            SwitchSpec("switch-" + token, "OSX-150", 51, "03.01.23")
        )
        self.assertEqual(repository.get_switch(switch.switch_id), switch)
        self.assertEqual(repository.get_by_serial(switch.switch_serial), switch)
        # Operator notes survive the identity refresh performed at run start.
        repository.update_unit_notes(unit.unit_id, None, "Unit note")
        repository.update_switch_notes(switch.switch_id, None, "Switch note")
        self.assertEqual(
            repository.get_or_create(
                UnitSpec(unit.main_board_serial, front_panel_channel_count=48)
            ).notes,
            "Unit note",
        )
        firmware = parse_switch_firmware("Version: 00.00.00\nFW type: mems_rsc_base", NOW).as_dict()
        switch = repository.get_or_create(
            SwitchSpec(switch.switch_serial, "OSX-150", 51, "03.01.23", cli_firmware=firmware)
        )
        self.assertEqual(switch.cli_firmware["version"], "00.00.00")
        switch = repository.get_or_create(
            SwitchSpec(switch.switch_serial, "OSX-150", 51, "03.01.23")
        )
        self.assertEqual(switch.notes, "Switch note")
        self.assertEqual(dict(switch.cli_firmware), firmware)
        self.assertEqual(dict(repository.get_switch(switch.switch_id).cli_firmware), firmware)
        with self.assertRaises(UnitNotesConflictError):
            repository.update_unit_notes(unit.unit_id, None, "Lost update")
        assignment = repository.install(
            AssignmentSpec(unit.unit_id, switch.switch_id, NOW, "AT", {1: 1, 2: 2})
        )
        self.assertEqual(repository.get_active(unit.unit_id), assignment)
        self.assertEqual(
            repository.get_assignment(assignment.assignment_id), assignment
        )

        run_uuid = uuid4()
        run = repository.create(
            RunSpec(
                assignment_id=assignment.assignment_id,
                run_number=1,
                client_run_uuid=run_uuid,
                run_started_at_utc=NOW,
                tested_by="AT",
                station_number=7,
                wavelength_mode="SM",
                operating_band="O band",
                application_version="test",
                measurement_hardware={"ilm": {"model": "OP815"}},
                limit_snapshot={"too_good_db": 0.5, "failure_db": 2.5},
                front_panel_channel_count=48,
            )
        )
        self.assertEqual(repository.create(
            RunSpec(
                assignment.assignment_id, 99, run_uuid, NOW, "ignored", "SM",
                "O band", "test"
            )
        ).run_id, run.run_id)
        self.assertEqual(repository.get_by_uuid(run_uuid).run_id, run.run_id)
        self.assertEqual(repository.get(run.run_id), run)
        self.assertEqual(repository.list_for_unit(unit.unit_id), (run,))
        self.assertEqual(
            repository.get_for_unit_run_number(unit.unit_id, 1), run
        )
        self.assertEqual(repository.find_stale_in_progress(NOW + timedelta(seconds=1)), (run,))

        next_run = repository.create_next(
            RunStartSpec(
                assignment_id=assignment.assignment_id,
                client_run_uuid=uuid4(),
                run_started_at_utc=NOW,
                tested_by="AT",
                station_number=7,
                wavelength_mode="SM",
                operating_band="O band",
                application_version="test",
                measurement_hardware={"ilm": {"model": "OP815"}},
                limit_snapshot={"failure_db": 2.5},
            )
        )
        self.assertEqual(next_run.run_number, 2)
        self.assertEqual(next_run.station_number, 7)
        self.assertEqual(
            repository.create_next(
                RunStartSpec(
                    assignment.assignment_id,
                    next_run.client_run_uuid,
                    NOW,
                    "ignored",
                    "SM",
                    "O band",
                    "test",
                )
            ).run_id,
            next_run.run_id,
        )
        repository.finish(next_run.run_id, "failed", NOW + timedelta(seconds=1))
        self.assertEqual(
            repository.list_for_assignment(assignment.assignment_id),
            (run, repository.get(next_run.run_id)),
        )
        self.assertIn(run, repository.list_report_runs())
        self.assertIn(assignment, repository.list_report_assignments())
        self.assertIn(
            unit.unit_id,
            {item.unit_id for item in repository.list_report_units()},
        )
        self.assertIn(
            switch.switch_id,
            {item.switch_id for item in repository.list_report_switches()},
        )

        first = repository.append_attempt(
            MeasurementSpec(
                uuid4(), run.run_id, 1, 1, 1310, Decimal("0.6500"),
                1550, Decimal("0.5000"), {"snapshot_id": "ref-1"}, NOW,
                "AT", 1,
            )
        )
        second_uuid = uuid4()
        second = repository.append_attempt(
            MeasurementSpec(
                second_uuid, run.run_id, 1, 2, 1310, Decimal("0.6200"),
                1550, Decimal("0.4800"), {"snapshot_id": "ref-1"},
                NOW + timedelta(seconds=1), "AT", 1,
            )
        )
        self.assertEqual(repository.append_attempt(
            MeasurementSpec(
                second_uuid, run.run_id, 1, 2, 1310, Decimal("9"),
                1550, Decimal("9"), {"snapshot_id": "ignored"}, NOW, "ignored", 1,
            )
        ).measurement_id, second.measurement_id)
        self.assertEqual(repository.history_for_run(run.run_id), (first, second))
        self.assertEqual(repository.current_for_run(run.run_id), (second,))
        self.assertEqual(
            repository.snapshot_for_run(run.run_id),
            ((second,), (first, second)),
        )
        self.assertEqual(
            repository.history_for_runs(
                (run.run_id, next_run.run_id, run.run_id)
            ),
            {
                run.run_id: (first, second),
                next_run.run_id: (),
            },
        )

        next_uuid = uuid4()
        third = repository.append_next(
            MeasurementWriteSpec(
                next_uuid,
                run.run_id,
                1,
                1310,
                Decimal("0.6100"),
                1550,
                Decimal("0.4700"),
                {"snapshot_id": "ref-1"},
                NOW + timedelta(seconds=2),
                "AT",
                1,
            )
        )
        self.assertEqual(third.attempt_number, 3)
        self.assertEqual(
            repository.append_next(
                MeasurementWriteSpec(
                    next_uuid,
                    run.run_id,
                    1,
                    1310,
                    Decimal("8"),
                    1550,
                    Decimal("8"),
                    {"snapshot_id": "ignored"},
                    NOW,
                    "ignored",
                    1,
                )
            ).measurement_id,
            third.measurement_id,
        )
        self.assertEqual(repository.get_measurement_by_uuid(next_uuid), third)
        self.assertEqual(repository.history_for_run(run.run_id), (first, second, third))
        self.assertEqual(repository.current_for_run(run.run_id), (third,))
        self.assertEqual(
            repository.snapshot_for_run(run.run_id),
            ((third,), (first, second, third)),
        )

        parallel_specs = tuple(
            MeasurementWriteSpec(
                uuid4(),
                run.run_id,
                2,
                1310,
                Decimal("0.7000"),
                1550,
                Decimal("0.5500"),
                {"snapshot_id": "ref-1"},
                NOW + timedelta(seconds=3),
                "AT",
                2,
            )
            for _ in range(6)
        )
        with ThreadPoolExecutor(max_workers=6) as executor:
            parallel_records = tuple(executor.map(repository.append_next, parallel_specs))
        self.assertEqual(
            sorted(item.attempt_number for item in parallel_records),
            list(range(1, 7)),
        )

        for offset, physical_port in enumerate((49, 50, 51), start=10):
            repository.append_attempt(
                MeasurementSpec(
                    uuid4(),
                    run.run_id,
                    None,
                    1,
                    1310,
                    Decimal("0.8000"),
                    1550,
                    Decimal("0.7000"),
                    {"snapshot_id": "ref-extra"},
                    NOW + timedelta(seconds=offset),
                    "AT",
                    physical_port,
                    MEASUREMENT_ROLE_EXTRA_CANDIDATE,
                )
            )

        replacement = repository.append(
            ReplacementSpec(
                assignment.assignment_id, 1, 1, 49, "Optimization", "AT", NOW,
                run.run_id,
            )
        )
        replacement_again = repository.append(
            ReplacementSpec(
                assignment.assignment_id,
                1,
                49,
                51,
                "Replacement port failed",
                "AT",
                NOW + timedelta(seconds=4),
                run.run_id,
            )
        )
        designated = repository.append_event(
            SpareEventSpec(assignment.assignment_id, 50, "designated", "AT", NOW)
        )
        undesignated = repository.append_event(
            SpareEventSpec(
                assignment.assignment_id,
                50,
                "undesignated",
                "AT",
                NOW + timedelta(seconds=1),
            )
        )
        active_spare = repository.append_event(
            SpareEventSpec(
                assignment.assignment_id,
                49,
                "designated",
                "AT",
                NOW + timedelta(seconds=2),
            )
        )
        self.assertEqual(replacement.previous_physical_port, 1)
        self.assertEqual(replacement_again.previous_physical_port, 49)
        self.assertIn(
            third,
            repository.report_measurements_for_runs((run.run_id,)),
        )
        self.assertEqual(
            repository.report_measurements_for_runs(()),
            (),
        )
        self.assertEqual(
            repository.report_replacements_for_assignments(
                (assignment.assignment_id,)
            ),
            (replacement, replacement_again),
        )
        self.assertEqual(repository.report_replacements_for_assignments(()), ())
        self.assertEqual(
            repository.replacement_history_for_assignment(
                assignment.assignment_id
            ),
            (replacement, replacement_again),
        )
        channel_map = repository.current_channel_map(assignment.assignment_id)
        self.assertEqual(
            tuple(item.effective_physical_port for item in channel_map),
            (51, 2),
        )
        self.assertEqual(
            repository.spare_history_for_assignment(assignment.assignment_id),
            (designated, undesignated, active_spare),
        )
        self.assertEqual(
            repository.active_spares_for_assignment(assignment.assignment_id),
            (49,),
        )
        self.assertEqual(
            repository.routing_snapshot_for_assignment(assignment.assignment_id),
            (
                channel_map,
                (replacement, replacement_again),
                (designated, undesignated, active_spare),
                (49,),
            ),
        )

        finished = repository.finish(run.run_id, "complete", NOW + timedelta(minutes=1))
        self.assertEqual(finished.completion_status, "complete")
        resumed = repository.resume(run.run_id)
        self.assertEqual(resumed.completion_status, "in_progress")
        self.assertIsNone(resumed.run_ended_at_utc)
        finished = repository.finish(
            run.run_id, "complete", NOW + timedelta(minutes=1)
        )
        included = repository.set_analysis_status(run.run_id, "included")
        self.assertEqual(included.analysis_status, "included")
        self.assertEqual(repository.find_stale_in_progress(NOW + timedelta(days=1)), ())
        replacement_switch = repository.get_or_create(
            SwitchSpec("switch-replacement-" + token, "OSX-150", 51, "03.01.23")
        )
        replacement_assignment = repository.replace_active(
            assignment.assignment_id,
            AssignmentSpec(
                unit.unit_id,
                replacement_switch.switch_id,
                NOW + timedelta(minutes=2),
                "AT",
                {1: 1, 2: 2},
            ),
            NOW + timedelta(minutes=2),
            "AT",
            "Switch failed",
        )
        history = repository.history_for_unit(unit.unit_id)
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0].removal_reason, "Switch failed")
        self.assertEqual(
            repository.get_active_for_switch(replacement_switch.switch_id),
            replacement_assignment,
        )
        self.assertEqual(
            tuple(
                item.effective_physical_port
                for item in repository.current_channel_map(
                    assignment.assignment_id
                )
            ),
            (51, 2),
        )
        self.assertEqual(
            repository.replacement_history_for_assignment(
                replacement_assignment.assignment_id
            ),
            (),
        )
        self.assertEqual(
            tuple(
                item.effective_physical_port
                for item in repository.current_channel_map(
                    replacement_assignment.assignment_id
                )
            ),
            (1, 2),
        )
        self.assertEqual(
            repository.active_spares_for_assignment(
                replacement_assignment.assignment_id
            ),
            (),
        )
        continued_numbering = repository.create_next(
            RunStartSpec(
                replacement_assignment.assignment_id,
                uuid4(),
                NOW + timedelta(minutes=2),
                "AT",
                "SM",
                "O band",
                "test",
            )
        )
        self.assertEqual(continued_numbering.run_number, 3)
        repository.finish(
            continued_numbering.run_id,
            "stopped",
            NOW + timedelta(minutes=3),
        )
        removed = repository.remove(
            replacement_assignment.assignment_id,
            NOW + timedelta(minutes=4),
            "AT",
            "Removed after test",
        )
        self.assertEqual(removed.removal_reason, "Removed after test")
        self.assertIsNone(repository.get_active(unit.unit_id))
        return token


def _write_spec(run_id, channel, run_switch_id=None, local_port=None, **overrides):
    values = dict(
        measurement_uuid=uuid4(),
        run_id=run_id,
        logical_channel=channel,
        physical_port=channel,
        wavelength_1_nm=1310,
        wavelength_1_il_db=Decimal("0.5"),
        wavelength_2_nm=1550,
        wavelength_2_il_db=Decimal("0.6"),
        reference_snapshot={"reference": "test"},
        written_at_utc=NOW,
        written_by="AT",
        run_switch_id=run_switch_id,
        local_port=local_port,
    )
    values.update(overrides)
    return MeasurementWriteSpec(**values)


def _run_start(assignment_id, run_switches=(), **overrides):
    values = dict(
        assignment_id=assignment_id,
        client_run_uuid=uuid4(),
        run_started_at_utc=NOW,
        tested_by="AT",
        wavelength_mode="SM",
        operating_band="O band",
        application_version="test",
        front_panel_channel_count=72,
        run_switches=run_switches,
    )
    values.update(overrides)
    return RunStartSpec(**values)


class MultiSwitchContractMixin:
    """Contract for multi-board units shared by the memory and SQL backends."""

    def exercise_multi_switch_contract(self):
        repository = self.repository
        token = uuid4().hex
        unit = repository.get_or_create(
            UnitSpec("multi-" + token, "OSX-150-1A-072-9-FA-00B-6F", 72, "OSX-150")
        )
        placeholder_switch = repository.get_or_create(
            SwitchSpec("placeholder-" + token, "OSX-150", 72)
        )
        placeholder = repository.install(
            AssignmentSpec(
                unit.unit_id,
                placeholder_switch.switch_id,
                NOW,
                "AT",
                {channel: channel for channel in range(1, 73)},
            )
        )
        old_run = repository.create_next(_run_start(placeholder.assignment_id))
        repository.append_next(_write_spec(old_run.run_id, 5))
        repository.finish(old_run.run_id, "complete", NOW + timedelta(minutes=1))

        internal = {}
        for name in ("main", "b1", "b2"):
            # Internal switches report no SCPI identity: model and count unknown.
            internal[name] = repository.get_or_create(
                SwitchSpec("%s-%s" % (name, token), None, None)
            )
        self.assertIsNone(internal["b1"].switch_model)
        changed_at = NOW + timedelta(minutes=5)

        def serving(name, board, start, end, output, extra=None, board_serial=None):
            return AssignmentSpec(
                unit.unit_id,
                internal[name].switch_id,
                changed_at,
                "AT",
                {channel: channel - start + 1 for channel in range(start, end + 1)},
                switch_role="channel_serving",
                cli_board_number=board,
                channel_start=start,
                channel_end=end,
                selector_output=output,
                extra_port_count=extra,
                board_serial=board_serial or "100%d" % board,
                board_type="MEMSx",
            )

        main_spec = AssignmentSpec(
            unit.unit_id,
            internal["main"].switch_id,
            changed_at,
            "AT",
            {},
            switch_role="main_selector",
            cli_board_number=0,
            board_serial="12345",
            board_type="OPTx",
        )
        result = repository.apply_switch_setup(
            SwitchSetupChangeSpec(
                unit_id=unit.unit_id,
                changed_at_utc=changed_at,
                changed_by="AT",
                removals=(
                    AssignmentRemovalSpec(
                        placeholder.assignment_id, "Replaced by per-switch setup"
                    ),
                ),
                installs=(
                    serving("b2", 2, 37, 72, 2, extra=3),
                    main_spec,
                    serving("b1", 1, 1, 36, 1),
                ),
                attestations=(
                    PendingAttestationSpec(
                        placeholder.assignment_id, 1, 1, 36, "Hardware unchanged since run 1"
                    ),
                ),
            )
        )
        self.assertEqual(
            [item.switch_role for item in result.active],
            ["main_selector", "channel_serving", "channel_serving"],
        )
        self.assertEqual([item.cli_board_number for item in result.active], [0, 1, 2])
        self.assertEqual(result.removed[0].removal_reason, "Replaced by per-switch setup")
        main, b1, b2 = result.active
        self.assertEqual(repository.get_active(unit.unit_id), main)
        self.assertEqual(repository.active_for_unit(unit.unit_id), result.active)
        (attestation,) = repository.attestations_for_unit(unit.unit_id)
        self.assertEqual(attestation.attested_assignment_id, b1.assignment_id)
        self.assertEqual((attestation.channel_start, attestation.channel_end), (1, 36))
        self.assertEqual(attestation.attested_by, "AT")

        snapshots = (
            RunSwitchSpec(
                assignment_id=main.assignment_id,
                switch_role="main_selector",
                switch_serial="main-" + token,
                cli_board_number=0,
                board_serial="12345",
                board_type="OPTx",
            ),
            RunSwitchSpec(
                assignment_id=b1.assignment_id,
                switch_role="channel_serving",
                switch_serial="b1-" + token,
                cli_board_number=1,
                selector_output=1,
                channel_start=1,
                channel_end=36,
                run_band="O band",
                band_evidence={"source": "cli_readback"},
            ),
            RunSwitchSpec(
                assignment_id=b2.assignment_id,
                switch_role="channel_serving",
                switch_serial="b2-" + token,
                cli_board_number=2,
                selector_output=2,
                channel_start=37,
                channel_end=72,
                extra_port_count=3,
                run_band="C band",
            ),
        )
        with self.assertRaisesRegex(ValueError, "main selector"):
            _run_start(b1.assignment_id, snapshots)
        run = repository.create_next(
            _run_start(main.assignment_id, snapshots, operating_band="Mixed")
        )
        self.assertEqual(run.run_number, 2)
        self.assertEqual(run.operating_band, "Mixed")
        run_switches = repository.run_switches_for_run(run.run_id)
        self.assertEqual([item.cli_board_number for item in run_switches], [0, 1, 2])
        self.assertEqual(run_switches[1].band_evidence["source"], "cli_readback")
        self.assertEqual(
            repository.run_switches_for_runs((run.run_id, old_run.run_id)), run_switches
        )
        self.assertEqual(repository.run_switches_for_run(old_run.run_id), ())
        b2_snapshot = run_switches[2]

        measured = repository.append_next(
            _write_spec(run.run_id, 40, b2_snapshot.run_switch_id, 4)
        )
        self.assertEqual((measured.run_switch_id, measured.local_port), (b2_snapshot.run_switch_id, 4))
        retest = repository.append_next(
            _write_spec(run.run_id, 40, b2_snapshot.run_switch_id, 4)
        )
        self.assertEqual(retest.attempt_number, 2)
        current = repository.current_for_run(run.run_id)
        self.assertEqual([item.measurement_id for item in current], [retest.measurement_id])
        self.assertEqual(current[0].local_port, 4)
        for bad, message in (
            (_write_spec(run.run_id, 40, b2_snapshot.run_switch_id, 5), "local port"),
            (_write_spec(run.run_id, 40, run_switches[1].run_switch_id, 40), "serve"),
            (_write_spec(run.run_id, 40), "name its switch"),
            (
                _write_spec(
                    run.run_id,
                    None,
                    b2_snapshot.run_switch_id,
                    37,
                    physical_port=73,
                    measurement_role=MEASUREMENT_ROLE_EXTRA_CANDIDATE,
                ),
                "physical port",
            ),
            (
                _write_spec(
                    run.run_id,
                    None,
                    b2_snapshot.run_switch_id,
                    36,
                    physical_port=36,
                    measurement_role=MEASUREMENT_ROLE_EXTRA_CANDIDATE,
                ),
                "customer channel",
            ),
        ):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    repository.append_next(bad)

        # Stage 3a: extras are per switch; equal local ports never collide.
        def switch_extra(snapshot, local):
            return repository.append_next(
                _write_spec(
                    run.run_id, None, snapshot.run_switch_id, local,
                    physical_port=local, measurement_role=MEASUREMENT_ROLE_EXTRA_CANDIDATE,
                )
            )

        self.assertEqual(switch_extra(b2_snapshot, 37).attempt_number, 1)
        self.assertEqual(switch_extra(run_switches[1], 37).attempt_number, 1)
        self.assertEqual(switch_extra(b2_snapshot, 37).attempt_number, 2)
        current_extras = [
            (item.run_switch_id, item.local_port, item.attempt_number)
            for item in repository.current_for_run(run.run_id)
            if item.measurement_role == MEASUREMENT_ROLE_EXTRA_CANDIDATE
        ]
        self.assertEqual(
            sorted(current_extras),
            sorted([(b2_snapshot.run_switch_id, 37, 2), (run_switches[1].run_switch_id, 37, 1)]),
        )

        # Stage 3b: a switch's extras, replacements and spares are its own,
        # in local ports (migration 0011 view; D17-D19).
        def confirmed(assignment):
            return [
                item.physical_port
                for item in repository.confirmed_extra_ports_for_assignment(
                    assignment.assignment_id
                )
            ]

        self.assertEqual(confirmed(b2), [37])
        self.assertEqual(confirmed(b1), [37])
        self.assertEqual(confirmed(main), [])
        with self.assertRaisesRegex(ValueError, "extra-port measurement"):
            repository.append(
                ReplacementSpec(b2.assignment_id, 41, 5, 38, "Failing", "AT",
                                changed_at + timedelta(seconds=1), run.run_id)
            )
        replaced = repository.append(
            ReplacementSpec(b2.assignment_id, 40, 4, 37, "Failing", "AT",
                            changed_at + timedelta(seconds=1), run.run_id)
        )
        self.assertEqual(replaced.related_run_id, run.run_id)
        self.assertEqual(
            {
                item.logical_channel: item.effective_physical_port
                for item in repository.current_channel_map(b2.assignment_id)
            }[40],
            37,
        )
        moved = repository.append_next(
            _write_spec(run.run_id, 40, b2_snapshot.run_switch_id, 37,
                        written_at_utc=changed_at + timedelta(seconds=2))
        )
        self.assertEqual((moved.local_port, moved.attempt_number), (37, 3))

        with self.assertRaisesRegex(ValueError, "in-progress"):
            repository.apply_switch_setup(
                SwitchSetupChangeSpec(
                    unit_id=unit.unit_id,
                    changed_at_utc=changed_at,
                    changed_by="AT",
                    removals=(AssignmentRemovalSpec(b2.assignment_id, "test"),),
                )
            )
        repository.finish(run.run_id, "complete", NOW + timedelta(minutes=10))

        def correction(assignment, kind="correction", reason=None, **values):
            fields = {
                name: getattr(assignment, name)
                for name in (
                    "cli_board_number",
                    "board_serial",
                    "board_type",
                    "selector_output",
                    "channel_start",
                    "channel_end",
                    "extra_port_count",
                )
            }
            fields.update(values)
            return AssignmentCorrectionSpec(
                assignment.assignment_id, kind, reason=reason, **fields
            )

        corrected_at = NOW + timedelta(minutes=20)
        with self.assertRaisesRegex(ValueError, "reason is required"):
            repository.apply_switch_setup(
                SwitchSetupChangeSpec(
                    unit_id=unit.unit_id,
                    changed_at_utc=corrected_at,
                    changed_by="AT",
                    corrections=(correction(b2, extra_port_count=5),),
                )
            )
        changed = repository.apply_switch_setup(
            SwitchSetupChangeSpec(
                unit_id=unit.unit_id,
                changed_at_utc=corrected_at,
                changed_by="AT",
                corrections=(
                    correction(b2, reason="Recounted extra ports", extra_port_count=5),
                    correction(
                        b1,
                        kind="board_replaced",
                        reason="Board swapped",
                        board_serial="20001",
                    ),
                ),
            )
        )
        by_board = {item.cli_board_number: item for item in changed.active}
        self.assertEqual(by_board[2].extra_port_count, 5)
        self.assertEqual(by_board[2].assignment_id, b2.assignment_id)
        (entry,) = by_board[2].correction_history
        self.assertEqual(entry["kind"], "correction")
        self.assertEqual(dict(entry["before"]), {"extra_port_count": 3})
        self.assertEqual(dict(entry["after"]), {"extra_port_count": 5})
        self.assertEqual(by_board[1].board_serial, "20001")
        self.assertEqual(by_board[1].correction_history[0]["kind"], "board_replaced")
        # Run snapshots keep the values actually used.
        self.assertEqual(repository.run_switches_for_run(run.run_id)[2].extra_port_count, 3)

        extra_switch = repository.get_or_create(SwitchSpec("extra-" + token, None, None))
        rejected = (
            AssignmentSpec(unit.unit_id, extra_switch.switch_id, corrected_at, "AT", {1: 1}),
            serving("b1", 3, 73, 80, 3),
        )
        rejected = (
            rejected[0],
            AssignmentSpec(
                unit.unit_id,
                extra_switch.switch_id,
                corrected_at,
                "AT",
                {},
                switch_role="channel_serving",
                cli_board_number=3,
                channel_start=30,
                channel_end=40,
                selector_output=3,
            ),
        )
        for spec in rejected:
            with self.subTest(install=spec.switch_role):
                with self.assertRaises(Exception):
                    repository.apply_switch_setup(
                        SwitchSetupChangeSpec(
                            unit_id=unit.unit_id,
                            changed_at_utc=corrected_at,
                            changed_by="AT",
                            installs=(spec,),
                        )
                    )
                self.assertEqual(repository.active_for_unit(unit.unit_id), changed.active)
        return token, unit, tuple(
            switch.switch_serial
            for switch in (placeholder_switch, *internal.values(), extra_switch)
        )


class InMemoryRepositoryTests(
    RepositoryContractMixin, MultiSwitchContractMixin, unittest.TestCase
):
    def setUp(self):
        self.repository = InMemoryRepositories()

    def test_49_channel_unit_can_be_assigned_and_started(self):
        part_number = "OSX-100-1A-049-09-FA-00B-2H"
        unit = self.repository.get_or_create(
            UnitSpec("19243", part_number, 49, "OSX-100")
        )
        switch = self.repository.get_or_create(SwitchSpec("SW-49", "OSX-100", 50))
        channel_map = {channel: channel for channel in range(1, 50)}
        assignment = self.repository.install(
            AssignmentSpec(unit.unit_id, switch.switch_id, NOW, "AT", channel_map)
        )
        run = self.repository.create(
            RunSpec(
                assignment_id=assignment.assignment_id,
                run_number=1,
                client_run_uuid=uuid4(),
                run_started_at_utc=NOW,
                tested_by="AT",
                wavelength_mode="SM",
                operating_band="O band",
                application_version="test",
                front_panel_channel_count=49,
            )
        )
        self.assertEqual(run.front_panel_channel_count, 49)
        self.assertEqual(len(assignment.initial_channel_map), 49)
        self.assertEqual(assignment.initial_channel_map[49], 49)

    def test_complete_repository_contract(self):
        self.exercise_repository_contract()

    def test_multi_switch_contract(self):
        self.exercise_multi_switch_contract()

    def test_duplicate_active_assignment_is_rejected(self):
        unit = self.repository.get_or_create(UnitSpec("unit"))
        first = self.repository.get_or_create(SwitchSpec("switch-1", "OSX-150", 48))
        second = self.repository.get_or_create(SwitchSpec("switch-2", "OSX-150", 48))
        self.repository.install(AssignmentSpec(unit.unit_id, first.switch_id, NOW, "AT", {1: 1}))
        with self.assertRaisesRegex(ValueError, "already has"):
            self.repository.install(
                AssignmentSpec(unit.unit_id, second.switch_id, NOW, "AT", {1: 1})
            )

    def test_failed_operation_does_not_partially_append(self):
        with self.assertRaises(ValueError):
            self.repository.append_event(SpareEventSpec(999, 1, "invalid", "AT", NOW))
        self.assertEqual(self.repository.spare_events, {})


@unittest.skipUnless(
    os.environ.get("LWB_TEST_SQL_CONNECTION_STRING"),
    "Set LWB_TEST_SQL_CONNECTION_STRING to run SQL repository integration tests",
)
class SqlRepositoryIntegrationTests(
    RepositoryContractMixin, MultiSwitchContractMixin, unittest.TestCase
):
    def setUp(self):
        connection_string = os.environ["LWB_TEST_SQL_CONNECTION_STRING"]

        def connector(_generated, **kwargs):
            import pyodbc

            return pyodbc.connect(
                connection_string,
                timeout=kwargs.get("timeout", 10),
                autocommit=False,
            )

        self.repository = SqlRepositories(
            DatabaseConnectionFactory(DatabaseSettings(enabled=True), connector)
        )

    def test_complete_repository_contract(self):
        token = self.exercise_repository_contract()
        self._delete_fixture(
            "unit-" + token,
            ("switch-" + token, "switch-replacement-" + token),
        )

    def test_multi_switch_contract(self):
        token, unit, switch_serials = self.exercise_multi_switch_contract()
        self._delete_fixture(unit.main_board_serial, switch_serials)

    def test_sql_injection_like_serial_is_stored_as_data(self):
        token = uuid4().hex
        unit_serial = "unit-'; DROP TABLE dbo.UNITS;--" + token
        record = self.repository.get_or_create(UnitSpec(unit_serial))
        self.assertEqual(record.main_board_serial, unit_serial)
        self._delete_fixture(unit_serial, ("unused-switch-" + token,))

    def _delete_fixture(self, unit_serial, switch_serials):
        import pyodbc

        connection = pyodbc.connect(
            os.environ["LWB_TEST_SQL_CONNECTION_STRING"], timeout=10
        )
        cursor = connection.cursor()
        try:
            cursor.execute(
                "DELETE FROM dbo.REPLACEMENT_ANALYSIS_RECOMMENDATIONS "
                "WHERE analysis_id IN (SELECT analysis_id FROM dbo.REPLACEMENT_ANALYSES "
                "WHERE run_id IN (SELECT run_id FROM dbo.IL_RUNS WHERE assignment_id IN "
                "(SELECT assignment_id FROM dbo.UNIT_SWITCH_ASSIGNMENTS WHERE unit_id IN "
                "(SELECT unit_id FROM dbo.UNITS WHERE main_board_serial = ?))))",
                unit_serial,
            )
            cursor.execute(
                "DELETE FROM dbo.REPLACEMENT_ANALYSES WHERE run_id IN "
                "(SELECT run_id FROM dbo.IL_RUNS WHERE assignment_id IN "
                "(SELECT assignment_id FROM dbo.UNIT_SWITCH_ASSIGNMENTS WHERE unit_id IN "
                "(SELECT unit_id FROM dbo.UNITS WHERE main_board_serial = ?)))",
                unit_serial,
            )
            cursor.execute(
                "DELETE FROM dbo.DESIGNATED_SPARES WHERE assignment_id IN "
                "(SELECT assignment_id FROM dbo.UNIT_SWITCH_ASSIGNMENTS WHERE unit_id IN "
                "(SELECT unit_id FROM dbo.UNITS WHERE main_board_serial = ?))",
                unit_serial,
            )
            cursor.execute(
                "DELETE FROM dbo.CHANNEL_REPLACEMENTS WHERE assignment_id IN "
                "(SELECT assignment_id FROM dbo.UNIT_SWITCH_ASSIGNMENTS WHERE unit_id IN "
                "(SELECT unit_id FROM dbo.UNITS WHERE main_board_serial = ?))",
                unit_serial,
            )
            cursor.execute(
                "DELETE FROM dbo.IL_MEASUREMENTS WHERE run_id IN "
                "(SELECT run_id FROM dbo.IL_RUNS WHERE assignment_id IN "
                "(SELECT assignment_id FROM dbo.UNIT_SWITCH_ASSIGNMENTS WHERE unit_id IN "
                "(SELECT unit_id FROM dbo.UNITS WHERE main_board_serial = ?)))",
                unit_serial,
            )
            cursor.execute(
                "DELETE FROM dbo.IL_RUN_SWITCHES WHERE run_id IN "
                "(SELECT run_id FROM dbo.IL_RUNS WHERE assignment_id IN "
                "(SELECT assignment_id FROM dbo.UNIT_SWITCH_ASSIGNMENTS WHERE unit_id IN "
                "(SELECT unit_id FROM dbo.UNITS WHERE main_board_serial = ?)))",
                unit_serial,
            )
            cursor.execute(
                "DELETE FROM dbo.ASSIGNMENT_ATTESTATIONS WHERE placeholder_assignment_id IN "
                "(SELECT assignment_id FROM dbo.UNIT_SWITCH_ASSIGNMENTS WHERE unit_id IN "
                "(SELECT unit_id FROM dbo.UNITS WHERE main_board_serial = ?))",
                unit_serial,
            )
            cursor.execute(
                "DELETE FROM dbo.IL_RUNS WHERE assignment_id IN "
                "(SELECT assignment_id FROM dbo.UNIT_SWITCH_ASSIGNMENTS WHERE unit_id IN "
                "(SELECT unit_id FROM dbo.UNITS WHERE main_board_serial = ?))",
                unit_serial,
            )
            cursor.execute(
                "DELETE FROM dbo.UNIT_SWITCH_ASSIGNMENTS WHERE unit_id IN "
                "(SELECT unit_id FROM dbo.UNITS WHERE main_board_serial = ?)",
                unit_serial,
            )
            for switch_serial in switch_serials:
                cursor.execute(
                    "DELETE FROM dbo.SWITCHES WHERE switch_serial = ?",
                    switch_serial,
                )
            cursor.execute("DELETE FROM dbo.UNITS WHERE main_board_serial = ?", unit_serial)
            connection.commit()
        finally:
            cursor.close()
            connection.close()


if __name__ == "__main__":
    unittest.main()
