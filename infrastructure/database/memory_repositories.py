"""In-memory implementations of database repository contracts for tests."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from threading import RLock
from uuid import UUID

from domain.database_records import (
    PRIMARY_SWITCH_ROLES,
    SWITCH_ROLE_CHANNEL_SERVING,
    AttestationRecord,
    RunSwitchRecord,
    SwitchSetupChangeRecord,
    SwitchSetupChangeSpec,
    corrected_assignment,
    range_changed,
    correction_history_entry,
    validate_active_switch_set,
    validate_measurement_run_switch,
    AssignmentRecord,
    AssignmentSpec,
    ChannelMapRecord,
    ConfirmedExtraPortRecord,
    MeasurementRecord,
    MeasurementSpec,
    MeasurementWriteSpec,
    MEASUREMENT_ROLE_EXTRA_CANDIDATE,
    MEASUREMENT_ROLE_LOGICAL_CHANNEL,
    PendingRunStartSpec,
    ReplacementAnalysisRecommendationRecord,
    ReplacementAnalysisRecommendationSpec,
    ReplacementAnalysisRecord,
    ReplacementAnalysisSpec,
    ReplacementRecord,
    ReplacementSpec,
    RunRecord,
    RunStartSpec,
    RunSpec,
    RunVoidInfo,
    SpareEventRecord,
    SpareEventSpec,
    SwitchRecord,
    SwitchSpec,
    UnitRecord,
    UnitSpec,
    require_positive,
    require_text,
    require_utc,
)
from domain.run_purpose import VALID_RUN_PURPOSES
from domain.replacements import REPLACEMENT_ANALYSIS_RULES_VERSION
from domain.unit_notes import (
    UnitNotesConflictError,
    UnitNotesNotFoundError,
    normalise_notes,
    notes_match,
)
from infrastructure.database.run_sessions import MemoryRunSessions


class InMemoryRepositories(MemoryRunSessions):
    """One shared in-memory store satisfying every repository protocol."""

    def __init__(self) -> None:
        self.units: dict[int, UnitRecord] = {}
        self.switches: dict[int, SwitchRecord] = {}
        self.assignments: dict[int, AssignmentRecord] = {}
        self.runs: dict[int, RunRecord] = {}
        self.measurements: dict[int, MeasurementRecord] = {}
        self.replacements: dict[int, ReplacementRecord] = {}
        self.spare_events: dict[int, SpareEventRecord] = {}
        self.replacement_analyses: dict[int, ReplacementAnalysisRecord] = {}
        self.run_switches: dict[int, RunSwitchRecord] = {}
        self.attestations: dict[int, AttestationRecord] = {}
        self.replacement_analysis_recommendations: dict[
            int, ReplacementAnalysisRecommendationRecord
        ] = {}
        self._next_ids: dict[str, int] = {}
        self._test_sessions = {}
        self._lock = RLock()

    @contextmanager
    def read_session(self):
        """Match the SQL load-session contract without adding persistence."""
        yield self

    @contextmanager
    def coc_read_session(self):
        with self._lock:
            yield self

    def _next(self, name: str) -> int:
        value = self._next_ids.get(name, 0) + 1
        self._next_ids[name] = value
        return value

    def get_or_create(self, spec):
        if isinstance(spec, UnitSpec):
            return self._get_or_create_unit(spec)
        if isinstance(spec, SwitchSpec):
            return self._get_or_create_switch(spec)
        raise TypeError("get_or_create requires UnitSpec or SwitchSpec")

    def _get_or_create_unit(self, spec: UnitSpec) -> UnitRecord:
        serial = require_text(spec.main_board_serial, "Main-board serial")
        count = spec.front_panel_channel_count
        if count is not None:
            count = require_positive(count, "Front-panel channel count")
        existing = next(
            (item for item in self.units.values() if item.main_board_serial == serial),
            None,
        )
        if existing is not None:
            updated = replace(
                existing,
                part_number=spec.part_number,
                front_panel_channel_count=count,
                unit_model=spec.unit_model,
            )
            self.units[existing.unit_id] = updated
            return updated
        record = UnitRecord(
            self._next("unit"),
            serial,
            spec.part_number,
            count,
            spec.unit_model,
            spec.notes,
        )
        self.units[record.unit_id] = record
        return record

    def get_by_main_board_serial(self, main_board_serial: str) -> UnitRecord | None:
        serial = str(main_board_serial or "").strip()
        return next(
            (item for item in self.units.values() if item.main_board_serial == serial),
            None,
        )

    def get_by_serial(self, switch_serial: str) -> SwitchRecord | None:
        serial = str(switch_serial or "").strip()
        return next(
            (item for item in self.switches.values() if item.switch_serial == serial),
            None,
        )

    def get_unit(self, unit_id: int) -> UnitRecord | None:
        return self.units.get(int(unit_id))

    def get_switch(self, switch_id: int) -> SwitchRecord | None:
        return self.switches.get(int(switch_id))

    def get_assignment(self, assignment_id: int) -> AssignmentRecord | None:
        return self.assignments.get(int(assignment_id))

    def _get_or_create_switch(self, spec: SwitchSpec) -> SwitchRecord:
        serial = require_text(spec.switch_serial, "Switch serial")
        model = spec.switch_model
        count = spec.last_reported_scpi_channel_count
        existing = next(
            (item for item in self.switches.values() if item.switch_serial == serial),
            None,
        )
        if existing is not None:
            updated = replace(
                existing,
                switch_model=model if model is not None else existing.switch_model,
                last_reported_scpi_channel_count=(
                    count if count is not None else existing.last_reported_scpi_channel_count
                ),
                firmware_version=(
                    spec.firmware_version
                    if spec.firmware_version is not None
                    else existing.firmware_version
                ),
                cli_firmware=(spec.cli_firmware if spec.cli_firmware is not None else existing.cli_firmware),
            )
            self.switches[existing.switch_id] = updated
            return updated
        record = SwitchRecord(
            self._next("switch"),
            serial,
            model,
            count,
            spec.firmware_version,
            spec.notes,
            spec.cli_firmware,
        )
        self.switches[record.switch_id] = record
        return record

    def update_unit_notes(
        self, unit_id: int, expected_notes: str | None, new_notes: str | None
    ) -> UnitRecord:
        """Replace unit notes only if they still equal ``expected_notes``."""
        with self._lock:
            existing = self.units.get(int(unit_id))
            if existing is None:
                raise UnitNotesNotFoundError("Unit %s was not found." % unit_id)
            if not notes_match(existing.notes, expected_notes):
                raise UnitNotesConflictError(existing.notes)
            updated = replace(existing, notes=normalise_notes(new_notes))
            self.units[existing.unit_id] = updated
            return updated

    def update_switch_notes(
        self, switch_id: int, expected_notes: str | None, new_notes: str | None
    ) -> SwitchRecord:
        """Replace switch notes only if they still equal ``expected_notes``."""
        with self._lock:
            existing = self.switches.get(int(switch_id))
            if existing is None:
                raise UnitNotesNotFoundError("Switch %s was not found." % switch_id)
            if not notes_match(existing.notes, expected_notes):
                raise UnitNotesConflictError(existing.notes)
            updated = replace(existing, notes=normalise_notes(new_notes))
            self.switches[existing.switch_id] = updated
            return updated

    def get_active(self, unit_id: int) -> AssignmentRecord | None:
        return next(
            (
                item
                for item in self.assignments.values()
                if item.unit_id == int(unit_id)
                and item.removed_at_utc is None
                and item.switch_role in PRIMARY_SWITCH_ROLES
            ),
            None,
        )

    def active_for_unit(self, unit_id: int) -> tuple[AssignmentRecord, ...]:
        return tuple(
            sorted(
                (
                    item
                    for item in self.assignments.values()
                    if item.unit_id == int(unit_id) and item.removed_at_utc is None
                ),
                key=lambda item: (
                    item.switch_role == SWITCH_ROLE_CHANNEL_SERVING,
                    item.cli_board_number if item.cli_board_number is not None else -1,
                    item.assignment_id,
                ),
            )
        )

    def _assignment_from_spec(self, spec: AssignmentSpec) -> AssignmentRecord:
        channel_map = {
            require_positive(logical, "Logical channel"): require_positive(
                physical, "Physical port"
            )
            for logical, physical in spec.initial_channel_map.items()
        }
        return AssignmentRecord(
            self._next("assignment"),
            spec.unit_id,
            spec.switch_id,
            require_utc(spec.installed_at_utc, "Installation time"),
            require_text(spec.installed_by, "Installer"),
            channel_map,
            notes=spec.notes,
            switch_role=spec.switch_role,
            channel_start=spec.channel_start,
            channel_end=spec.channel_end,
            selector_output=spec.selector_output,
            extra_port_count=spec.extra_port_count,
            cli_board_number=spec.cli_board_number,
            board_serial=spec.board_serial,
            board_type=spec.board_type,
            board_firmware=spec.board_firmware,
        )

    def _check_active_indexes(self, candidate: AssignmentRecord) -> None:
        """Mirror the SQL filtered unique indexes for one new active row."""
        for item in self.active_for_unit(candidate.unit_id):
            if item.assignment_id == candidate.assignment_id:
                continue
            if (
                item.switch_role in PRIMARY_SWITCH_ROLES
                and candidate.switch_role in PRIMARY_SWITCH_ROLES
            ):
                raise ValueError("The unit already has an active switch assignment")
            if (
                candidate.cli_board_number is not None
                and item.cli_board_number == candidate.cli_board_number
            ):
                raise ValueError("The board already has an active assignment")
            if (
                candidate.selector_output is not None
                and item.selector_output == candidate.selector_output
            ):
                raise ValueError("The selector output already has an active assignment")

    def get_active_for_switch(self, switch_id: int) -> AssignmentRecord | None:
        return next(
            (
                item
                for item in self.assignments.values()
                if item.switch_id == int(switch_id) and item.removed_at_utc is None
            ),
            None,
        )

    def history_for_unit(self, unit_id: int) -> tuple[AssignmentRecord, ...]:
        return tuple(
            sorted(
                (
                    item
                    for item in self.assignments.values()
                    if item.unit_id == int(unit_id)
                ),
                key=lambda item: (item.installed_at_utc, item.assignment_id),
            )
        )

    def install(self, spec: AssignmentSpec) -> AssignmentRecord:
        if spec.unit_id not in self.units or spec.switch_id not in self.switches:
            raise ValueError("Assignment unit and switch must already exist")
        if any(
            item.switch_id == spec.switch_id and item.removed_at_utc is None
            for item in self.assignments.values()
        ):
            raise ValueError("The switch already has an active unit assignment")
        before_next_ids = dict(self._next_ids)
        record = self._assignment_from_spec(spec)
        try:
            self._check_active_indexes(record)
        except ValueError:
            self._next_ids = before_next_ids
            raise
        self.assignments[record.assignment_id] = record
        return record

    def remove(
        self,
        assignment_id: int,
        removed_at_utc: datetime,
        removed_by: str,
        removal_reason: str,
    ) -> AssignmentRecord:
        current = self.assignments[int(assignment_id)]
        removed = require_utc(removed_at_utc, "Removal time")
        if current.removed_at_utc is not None:
            raise ValueError("The assignment has already been removed")
        if removed < current.installed_at_utc:
            raise ValueError("Removal time cannot precede installation")
        updated = replace(
            current,
            removed_at_utc=removed,
            removed_by=require_text(removed_by, "Removal operator"),
            removal_reason=require_text(removal_reason, "Removal reason"),
        )
        self.assignments[updated.assignment_id] = updated
        return updated

    def replace_active(
        self,
        assignment_id: int,
        replacement: AssignmentSpec,
        removed_at_utc: datetime,
        removed_by: str,
        removal_reason: str,
    ) -> AssignmentRecord:
        current = self.assignments[int(assignment_id)]
        removed = require_utc(removed_at_utc, "Removal time")
        if current.removed_at_utc is not None:
            raise ValueError("The assignment has already been removed")
        if replacement.unit_id != current.unit_id:
            raise ValueError("A replacement assignment must belong to the same unit")
        if replacement.switch_id == current.switch_id:
            raise ValueError("A replacement assignment must use a different switch")
        if removed < current.installed_at_utc or replacement.installed_at_utc < removed:
            raise ValueError("Replacement timing cannot precede the active assignment")
        existing_switch_assignment = self.get_active_for_switch(replacement.switch_id)
        if existing_switch_assignment is not None:
            raise ValueError("The replacement switch already has an active assignment")

        closed = replace(
            current,
            removed_at_utc=removed,
            removed_by=require_text(removed_by, "Removal operator"),
            removal_reason=require_text(removal_reason, "Removal reason"),
        )
        installed = self._assignment_from_spec(replacement)
        self.assignments[closed.assignment_id] = closed
        self.assignments[installed.assignment_id] = installed
        return installed

    def install_fresh_pairing(
        self,
        spec: AssignmentSpec,
        removed_at_utc: datetime,
        removed_by: str,
    ) -> tuple[AssignmentRecord, tuple[AssignmentRecord, ...], tuple[int, ...]]:
        """Close both sides of a conflicting pair and install a clean assignment."""
        with self._lock:
            removed = require_utc(removed_at_utc, "Pairing-change time")
            operator = require_text(removed_by, "Pairing-change operator")
            if spec.unit_id not in self.units or spec.switch_id not in self.switches:
                raise ValueError("Assignment unit and switch must already exist")
            active_for_switch = self.get_active_for_switch(spec.switch_id)
            conflicts = []
            for item in (*self.active_for_unit(spec.unit_id), active_for_switch):
                if item is not None and item.assignment_id not in {
                    value.assignment_id for value in conflicts
                }:
                    conflicts.append(item)
            if any(
                item.unit_id == spec.unit_id and item.switch_id == spec.switch_id
                for item in conflicts
            ):
                return conflicts[0], (), ()
            for item in conflicts:
                if removed < item.installed_at_utc:
                    raise ValueError("Pairing-change time cannot precede installation")

            before_assignments = dict(self.assignments)
            before_runs = dict(self.runs)
            before_test_sessions = dict(self._test_sessions)
            before_next_ids = dict(self._next_ids)
            try:
                stopped_ids = []
                for item in conflicts:
                    reason = (
                        "Main board paired with switch %s"
                        % self.switches[spec.switch_id].switch_serial
                        if item.unit_id == spec.unit_id
                        else "Switch reassigned to main board %s"
                        % self.units[spec.unit_id].main_board_serial
                    )
                    closed = replace(
                        item,
                        removed_at_utc=removed,
                        removed_by=operator,
                        removal_reason=reason,
                    )
                    self.assignments[item.assignment_id] = closed
                    for run in tuple(self.runs.values()):
                        if (
                            run.assignment_id == item.assignment_id
                            and run.completion_status == "in_progress"
                        ):
                            self._close_test_sessions(run.run_id)
                            self.runs[run.run_id] = replace(
                                run,
                                completion_status="stopped",
                                run_ended_at_utc=removed,
                                analysis_status="pending",
                            )
                            stopped_ids.append(run.run_id)
                installed = self._assignment_from_spec(spec)
                self.assignments[installed.assignment_id] = installed
                closed_records = tuple(
                    self.assignments[item.assignment_id] for item in conflicts
                )
                return installed, closed_records, tuple(sorted(stopped_ids))
            except Exception:
                self.assignments = before_assignments
                self.runs = before_runs
                self._test_sessions = before_test_sessions
                self._next_ids = before_next_ids
                raise

    def create_next_with_fresh_pairing(
        self,
        assignment: AssignmentSpec,
        run: PendingRunStartSpec,
        changed_at_utc: datetime,
        changed_by: str,
    ):
        with self._lock:
            before_assignments = dict(self.assignments)
            before_runs = dict(self.runs)
            before_test_sessions = dict(self._test_sessions)
            before_next_ids = dict(self._next_ids)
            try:
                installed, closed, stopped = self.install_fresh_pairing(
                    assignment, changed_at_utc, changed_by
                )
                record = self.create_next(
                    run.with_assignment_id(installed.assignment_id)
                )
                return record, installed, closed, stopped
            except Exception:
                self.assignments = before_assignments
                self.runs = before_runs
                self._test_sessions = before_test_sessions
                self._next_ids = before_next_ids
                raise

    def create(self, spec: RunSpec) -> RunRecord:
        existing = self.get_by_uuid(spec.client_run_uuid)
        if existing is not None:
            return existing
        if spec.assignment_id not in self.assignments:
            raise ValueError("Run assignment does not exist")
        mode = str(spec.wavelength_mode).upper()
        if mode not in {"SM", "MM"}:
            raise ValueError("Wavelength mode must be SM or MM")
        if spec.run_purpose not in VALID_RUN_PURPOSES:
            raise ValueError("Invalid run purpose")
        record = RunRecord(
            run_id=self._next("run"),
            assignment_id=spec.assignment_id,
            run_number=require_positive(spec.run_number, "Run number"),
            client_run_uuid=spec.client_run_uuid,
            run_started_at_utc=require_utc(spec.run_started_at_utc, "Run start time"),
            tested_by=require_text(spec.tested_by, "Tested by"),
            station_number=spec.station_number,
            wavelength_mode=mode,
            operating_band=require_text(spec.operating_band, "Operating band"),
            application_version=require_text(spec.application_version, "Application version"),
            measurement_hardware=spec.measurement_hardware,
            limit_snapshot=spec.limit_snapshot,
            run_purpose=spec.run_purpose,
            analysis_status=spec.analysis_status,
            void_info=spec.void_info,
            part_number_snapshot=spec.part_number_snapshot,
            front_panel_channel_count=spec.front_panel_channel_count,
            notes=spec.notes,
        )
        self.runs[record.run_id] = record
        return record

    def create_next(self, spec: RunStartSpec) -> RunRecord:
        existing = self.get_by_uuid(spec.client_run_uuid)
        if existing is not None:
            return existing
        assignment = self.assignments.get(spec.assignment_id)
        if assignment is None:
            raise ValueError("Run assignment does not exist")
        if assignment.removed_at_utc is not None:
            raise ValueError("A new run requires an active assignment")
        unit_assignment_ids = {
            item.assignment_id
            for item in self.assignments.values()
            if item.unit_id == assignment.unit_id
        }
        run_number = 1 + max(
            (
                item.run_number
                for item in self.runs.values()
                if item.assignment_id in unit_assignment_ids
            ),
            default=0,
        )
        with self._lock:
            active = {item.assignment_id: item for item in self.active_for_unit(assignment.unit_id)}
            for item in spec.run_switches:
                current = active.get(int(item.assignment_id))
                if current is None:
                    raise ValueError("Run switches must be active assignments of the run's unit")
                if current.switch_role != item.switch_role:
                    raise ValueError("A run switch must keep its assignment's role")
            record = self.create(spec.with_run_number(run_number))
            for item in spec.run_switches:
                snapshot = RunSwitchRecord(
                    **{name: getattr(item, name) for name in item.__dataclass_fields__},
                    run_switch_id=self._next("run_switch"),
                    run_id=record.run_id,
                )
                self.run_switches[snapshot.run_switch_id] = snapshot
            return record

    def get(self, run_id: int) -> RunRecord | None:
        return self.runs.get(int(run_id))

    def get_by_uuid(self, client_run_uuid) -> RunRecord | None:
        return next(
            (item for item in self.runs.values() if item.client_run_uuid == client_run_uuid),
            None,
        )

    def list_for_assignment(self, assignment_id: int) -> tuple[RunRecord, ...]:
        return tuple(
            sorted(
                (
                    item
                    for item in self.runs.values()
                    if item.assignment_id == int(assignment_id)
                ),
                key=lambda item: (item.run_number, item.run_id),
            )
        )

    def list_report_runs(self) -> tuple[RunRecord, ...]:
        return tuple(
            sorted(
                self.runs.values(),
                key=lambda item: (item.run_started_at_utc, item.run_id),
            )
        )

    def list_report_assignments(self) -> tuple[AssignmentRecord, ...]:
        return tuple(
            sorted(
                self.assignments.values(),
                key=lambda item: (item.installed_at_utc, item.assignment_id),
            )
        )

    def list_report_units(self) -> tuple[UnitRecord, ...]:
        return tuple(sorted(self.units.values(), key=lambda item: item.unit_id))

    def list_report_switches(self) -> tuple[SwitchRecord, ...]:
        return tuple(sorted(self.switches.values(), key=lambda item: item.switch_id))

    def report_measurements_for_runs(
        self, run_ids: tuple[int, ...]
    ) -> tuple[MeasurementRecord, ...]:
        selected = {int(value) for value in run_ids}
        return tuple(
            sorted(
                (
                    item
                    for item in self.measurements.values()
                    if item.run_id in selected
                ),
                key=lambda item: item.measurement_id,
            )
        )

    def report_replacements_for_assignments(
        self, assignment_ids: tuple[int, ...]
    ) -> tuple[ReplacementRecord, ...]:
        selected = {int(value) for value in assignment_ids}
        return tuple(
            sorted(
                (
                    item
                    for item in self.replacements.values()
                    if item.assignment_id in selected
                ),
                key=lambda item: item.replacement_id,
            )
        )

    def list_for_unit(self, unit_id: int) -> tuple[RunRecord, ...]:
        assignment_ids = {
            item.assignment_id
            for item in self.assignments.values()
            if item.unit_id == int(unit_id)
        }
        return tuple(
            sorted(
                (
                    item
                    for item in self.runs.values()
                    if item.assignment_id in assignment_ids
                ),
                key=lambda item: (item.run_number, item.run_id),
            )
        )

    def get_for_unit_run_number(
        self, unit_id: int, run_number: int
    ) -> RunRecord | None:
        return next(
            (
                item
                for item in self.list_for_unit(unit_id)
                if item.run_number == int(run_number)
            ),
            None,
        )

    def finish(
        self, run_id: int, completion_status: str, run_ended_at_utc: datetime, *,
        analysis_status: str | None = None, void_info: RunVoidInfo | None = None,
        timing_checkpoint=None,
    ) -> RunRecord:
        with self._lock:
            return self._finish_locked(
                run_id, completion_status, run_ended_at_utc,
                analysis_status=analysis_status, void_info=void_info,
                timing_checkpoint=timing_checkpoint,
            )

    def _finish_locked(
        self,
        run_id: int,
        completion_status: str,
        run_ended_at_utc: datetime,
        *,
        analysis_status: str | None = None,
        void_info: RunVoidInfo | None = None,
        timing_checkpoint=None,
    ) -> RunRecord:
        if completion_status not in {"complete", "stopped", "failed"}:
            raise ValueError("Invalid terminal completion status")
        current = self.runs[int(run_id)]
        if current.completion_status != "in_progress":
            if current.completion_status == completion_status:
                return current
            raise ValueError("Run already has a different terminal status")
        ended = require_utc(run_ended_at_utc, "Run end time")
        if ended < current.run_started_at_utc:
            raise ValueError("Run end time cannot precede its start")
        updated = replace(
            current,
            completion_status=completion_status,
            run_ended_at_utc=ended,
            analysis_status=analysis_status or current.analysis_status,
            void_info=(
                void_info
                if analysis_status == "excluded"
                else None
                if analysis_status is not None
                else current.void_info
            ),
        )
        self._close_test_sessions(
            updated.run_id, timing_checkpoint,
            "completed" if completion_status == "complete" else completion_status,
        )
        self.runs[updated.run_id] = updated
        return updated

    def resume(self, run_id: int) -> RunRecord:
        current = self.runs[int(run_id)]
        if current.completion_status == "in_progress":
            return current
        updated = replace(
            current,
            completion_status="in_progress",
            run_ended_at_utc=None,
        )
        self.runs[updated.run_id] = updated
        return updated

    def set_analysis_status(
        self,
        run_id: int,
        analysis_status: str,
        void_info: RunVoidInfo | None = None,
        superseded_by_run_id: int | None = None,
    ) -> RunRecord:
        if analysis_status not in {"pending", "included", "excluded", "superseded"}:
            raise ValueError("Invalid analysis status")
        if analysis_status == "excluded" and void_info is None:
            raise ValueError("Voided runs require run void information")
        if analysis_status == "superseded":
            if superseded_by_run_id is None or int(superseded_by_run_id) == int(run_id):
                raise ValueError("Superseded runs require a different replacement run")
            if int(superseded_by_run_id) not in self.runs:
                raise ValueError("The superseding run does not exist")
        elif superseded_by_run_id is not None:
            raise ValueError("Only superseded runs may identify a superseding run")
        current = self.runs[int(run_id)]
        updated = replace(
            current,
            analysis_status=analysis_status,
            void_info=(void_info if analysis_status == "excluded" else None),
            superseded_by_run_id=(
                int(superseded_by_run_id) if analysis_status == "superseded" else None
            ),
        )
        self.runs[updated.run_id] = updated
        return updated

    def void_run(self, run_id: int, void_info: RunVoidInfo) -> RunRecord:
        current = self.runs[int(run_id)]
        if current.analysis_status == "excluded":
            raise ValueError("Run is already voided")
        updated = replace(
            current,
            analysis_status="excluded",
            void_info=void_info,
            superseded_by_run_id=None,
        )
        self.runs[updated.run_id] = updated
        return updated

    def find_stale_in_progress(self, before_utc: datetime) -> tuple[RunRecord, ...]:
        cutoff = require_utc(before_utc, "Stale-run cutoff")
        return tuple(
            sorted(
                (
                    item
                    for item in self.runs.values()
                    if item.completion_status == "in_progress"
                    and item.run_started_at_utc < cutoff
                ),
                key=lambda item: item.run_started_at_utc,
            )
        )

    def append_attempt(self, spec: MeasurementSpec) -> MeasurementRecord:
        with self._lock:
            existing = self.get_measurement_by_uuid(spec.measurement_uuid)
            if existing is not None:
                return existing
            self._validate_measurement_run(spec)
            if any(
                item.run_id == spec.run_id
                and item.measurement_role == spec.measurement_role
                and self._attempt_identity(item) == self._attempt_identity(spec)
                and item.attempt_number == spec.attempt_number
                for item in self.measurements.values()
            ):
                raise ValueError("Measurement attempt number already exists")
            record = MeasurementRecord(
                measurement_id=self._next("measurement"),
                measurement_uuid=spec.measurement_uuid,
                run_id=spec.run_id,
                logical_channel=spec.logical_channel,
                attempt_number=require_positive(spec.attempt_number, "Attempt number"),
                wavelength_1_nm=require_positive(spec.wavelength_1_nm, "First wavelength"),
                wavelength_1_il_db=Decimal(spec.wavelength_1_il_db),
                wavelength_2_nm=require_positive(spec.wavelength_2_nm, "Second wavelength"),
                wavelength_2_il_db=Decimal(spec.wavelength_2_il_db),
                reference_snapshot=spec.reference_snapshot,
                written_at_utc=require_utc(spec.written_at_utc, "Write time"),
                written_by=require_text(spec.written_by, "Write operator"),
                physical_port=(
                    require_positive(spec.physical_port, "Physical port")
                    if spec.physical_port is not None
                    else None
                ),
                measurement_role=spec.measurement_role,
                run_switch_id=spec.run_switch_id,
                local_port=spec.local_port,
            )
            self.measurements[record.measurement_id] = record
            return record

    def append_next(self, spec: MeasurementWriteSpec) -> MeasurementRecord:
        with self._lock:
            existing = self.get_measurement_by_uuid(spec.measurement_uuid)
            if existing is not None:
                return existing
            self._validate_measurement_run(spec)
            attempt_number = 1 + max(
                (
                    item.attempt_number
                    for item in self.measurements.values()
                    if item.run_id == spec.run_id
                    and item.measurement_role == spec.measurement_role
                    and self._attempt_identity(item) == self._attempt_identity(spec)
                ),
                default=0,
            )
            return self.append_attempt(spec.with_attempt_number(attempt_number))

    def _run_covers_assignment(self, run, assignment_id) -> bool:
        return run.assignment_id == int(assignment_id) or any(
            item.run_id == run.run_id and item.assignment_id == int(assignment_id)
            for item in self.run_switches.values()
        )

    @staticmethod
    def _attempt_identity(item) -> tuple:
        if item.measurement_role == MEASUREMENT_ROLE_LOGICAL_CHANNEL:
            return (0, int(item.logical_channel))
        if item.run_switch_id is not None:
            return (int(item.run_switch_id), int(item.local_port))
        return (0, int(item.physical_port))

    def get_measurement_by_uuid(self, measurement_uuid) -> MeasurementRecord | None:
        return next(
            (
                item
                for item in self.measurements.values()
                if item.measurement_uuid == measurement_uuid
            ),
            None,
        )

    def _validate_measurement_run(self, spec) -> RunRecord:
        run = self.runs.get(int(spec.run_id))
        if run is None:
            raise ValueError("Measurement run does not exist")
        if run.completion_status != "in_progress":
            raise ValueError("Measurements may only be written to an in-progress run")
        expected = (1310, 1550) if run.wavelength_mode == "SM" else (850, 1300)
        actual = (int(spec.wavelength_1_nm), int(spec.wavelength_2_nm))
        if actual != expected:
            raise ValueError(
                f"{run.wavelength_mode} measurements require wavelengths "
                f"{expected[0]} nm and {expected[1]} nm"
            )
        if run.front_panel_channel_count is not None:
            boundary = int(run.front_panel_channel_count)
            if spec.measurement_role == MEASUREMENT_ROLE_LOGICAL_CHANNEL:
                if int(spec.logical_channel) > boundary:
                    raise ValueError("Logical channel exceeds the front-panel channel count")
            elif spec.run_switch_id is None and int(spec.physical_port) <= boundary:
                # A switch extra is a local port of its switch (checked below).
                raise ValueError("Extra-candidate physical port must exceed the front-panel channel count")
        validate_measurement_run_switch(spec, self.run_switches_for_run(run.run_id))
        return run

    def current_for_run(self, run_id: int) -> tuple[MeasurementRecord, ...]:
        current: dict[tuple, MeasurementRecord] = {}
        for item in self.history_for_run(run_id):
            identity = (item.measurement_role, *self._attempt_identity(item))
            prior = current.get(identity)
            if prior is None or item.attempt_number > prior.attempt_number:
                current[identity] = item
        return tuple(current[identity] for identity in sorted(current))

    def history_for_run(self, run_id: int) -> tuple[MeasurementRecord, ...]:
        return tuple(
            sorted(
                (item for item in self.measurements.values() if item.run_id == int(run_id)),
                key=lambda item: item.measurement_id,
            )
        )

    def run_switches_for_run(self, run_id: int) -> tuple[RunSwitchRecord, ...]:
        return self.run_switches_for_runs((run_id,))

    def run_switches_for_runs(self, run_ids) -> tuple[RunSwitchRecord, ...]:
        wanted = {int(value) for value in run_ids}
        return tuple(
            sorted(
                (item for item in self.run_switches.values() if item.run_id in wanted),
                key=lambda item: (item.run_id, item.cli_board_number),
            )
        )

    def attestations_for_unit(self, unit_id: int) -> tuple[AttestationRecord, ...]:
        return tuple(
            sorted(
                (
                    item
                    for item in self.attestations.values()
                    if self.assignments[item.placeholder_assignment_id].unit_id == int(unit_id)
                ),
                key=lambda item: item.attestation_id,
            )
        )

    def apply_switch_setup(self, change: SwitchSetupChangeSpec) -> SwitchSetupChangeRecord:
        """Atomically remove, correct and install a unit's switch assignments."""
        with self._lock:
            if change.unit_id not in self.units:
                raise ValueError("The unit does not exist")
            unit_assignment_ids = {
                item.assignment_id
                for item in self.assignments.values()
                if item.unit_id == change.unit_id
            }
            if any(
                run.assignment_id in unit_assignment_ids
                and run.completion_status == "in_progress"
                for run in self.runs.values()
            ):
                raise ValueError(
                    "Finish or stop the unit's in-progress run before changing its switch setup"
                )
            before_assignments = dict(self.assignments)
            before_attestations = dict(self.attestations)
            before_next_ids = dict(self._next_ids)
            try:
                active = {item.assignment_id: item for item in self.active_for_unit(change.unit_id)}
                removed, corrected, installed, attestations = [], [], [], []
                for removal in change.removals:
                    current = active.pop(int(removal.assignment_id), None)
                    if current is None:
                        raise ValueError("Only active assignments of this unit can be removed")
                    if change.changed_at_utc < current.installed_at_utc:
                        raise ValueError("Removal time cannot precede installation")
                    closed = replace(
                        current,
                        removed_at_utc=change.changed_at_utc,
                        removed_by=change.changed_by,
                        removal_reason=removal.reason,
                    )
                    self.assignments[closed.assignment_id] = closed
                    removed.append(closed)
                for correction in change.corrections:
                    current = active.get(int(correction.assignment_id))
                    if current is None:
                        raise ValueError("Only active assignments of this unit can be corrected")
                    entry = correction_history_entry(
                        current, correction, change.changed_at_utc, change.changed_by
                    )
                    if entry is None:
                        continue
                    referenced = any(
                        item.assignment_id == current.assignment_id
                        for item in self.run_switches.values()
                    )
                    if referenced and not correction.reason:
                        raise ValueError(
                            "A reason is required to correct a switch used by earlier runs"
                        )
                    if range_changed(current, correction) and any(
                        item.assignment_id == current.assignment_id
                        for item in self.replacements.values()
                    ):
                        raise ValueError(
                            "The channel range of a switch with recorded replacements cannot be corrected"
                        )
                    updated = corrected_assignment(current, correction, entry)
                    self.assignments[updated.assignment_id] = updated
                    active[updated.assignment_id] = updated
                    corrected.append(updated)
                for spec in change.installs:
                    if spec.switch_id not in self.switches:
                        raise ValueError("Assignment unit and switch must already exist")
                    if self.get_active_for_switch(spec.switch_id) is not None:
                        raise ValueError(
                            "A switch in the new setup is active in another assignment"
                        )
                    record = self._assignment_from_spec(spec)
                    self._check_active_indexes(record)
                    self.assignments[record.assignment_id] = record
                    installed.append(record)
                final = self.active_for_unit(change.unit_id)
                validate_active_switch_set(final)
                by_board = {
                    item.cli_board_number: item
                    for item in final
                    if item.cli_board_number is not None
                }
                for pending in change.attestations:
                    attested = by_board.get(int(pending.attested_cli_board_number))
                    if attested is None or not (
                        attested.serves(pending.channel_start)
                        and attested.serves(pending.channel_end)
                    ):
                        raise ValueError(
                            "An attestation must cover channels served by its switch"
                        )
                    placeholder = self.assignments.get(int(pending.placeholder_assignment_id))
                    if (
                        placeholder is None
                        or placeholder.unit_id != change.unit_id
                        or placeholder.switch_role != "single"
                        or placeholder.removed_at_utc is None
                    ):
                        raise ValueError(
                            "Attestations must name an ended single-switch record of this unit"
                        )
                    if any(
                        item.placeholder_assignment_id == placeholder.assignment_id
                        and item.attested_assignment_id == attested.assignment_id
                        for item in self.attestations.values()
                    ):
                        raise ValueError("This switch is already attested for that record")
                    record = AttestationRecord(
                        attestation_id=self._next("attestation"),
                        placeholder_assignment_id=placeholder.assignment_id,
                        attested_assignment_id=attested.assignment_id,
                        channel_start=pending.channel_start,
                        channel_end=pending.channel_end,
                        attested_by=change.changed_by,
                        attested_at_utc=change.changed_at_utc,
                        reason=pending.reason,
                    )
                    self.attestations[record.attestation_id] = record
                    attestations.append(record)
                return SwitchSetupChangeRecord(
                    active=final,
                    removed=tuple(removed),
                    corrected=tuple(corrected),
                    installed=tuple(installed),
                    attestations=tuple(attestations),
                )
            except Exception:
                self.assignments = before_assignments
                self.attestations = before_attestations
                self._next_ids = before_next_ids
                raise

    def history_for_runs(
        self, run_ids: tuple[int, ...]
    ) -> dict[int, tuple[MeasurementRecord, ...]]:
        return {
            run_id: self.history_for_run(run_id)
            for run_id in dict.fromkeys(int(value) for value in run_ids)
        }

    def snapshot_for_run(
        self, run_id: int
    ) -> tuple[tuple[MeasurementRecord, ...], tuple[MeasurementRecord, ...]]:
        with self._lock:
            history = self.history_for_run(run_id)
            current: dict[tuple[str, int], MeasurementRecord] = {}
            for item in history:
                identity = (
                    item.measurement_role,
                    int(item.logical_channel if item.logical_channel is not None else item.physical_port),
                )
                prior = current.get(identity)
                if prior is None or item.attempt_number > prior.attempt_number:
                    current[identity] = item
            latest = tuple(current[identity] for identity in sorted(current))
            return latest, history

    def append(self, spec: ReplacementSpec) -> ReplacementRecord:
        return self._append_replacement(spec)

    def _append_replacement(
        self, spec: ReplacementSpec, validated_recommendation_ids=frozenset()
    ) -> ReplacementRecord:
        with self._lock:
            assignment, switch = self._routing_context(
                spec.assignment_id, require_active=True
            )
            channel_map = {
                item.logical_channel: item
                for item in self.current_channel_map(spec.assignment_id)
            }
            route = channel_map.get(spec.logical_channel)
            if route is None:
                raise ValueError("Replacement logical channel is not in the assignment")
            if route.effective_physical_port != spec.previous_physical_port:
                raise ValueError(
                    "Previous physical port does not match the current channel map"
                )
            if any(
                item.logical_channel != spec.logical_channel
                and item.effective_physical_port == spec.replacement_physical_port
                for item in channel_map.values()
            ):
                raise ValueError("Replacement physical port is already in use")
            confirmed = {
                item.physical_port: item
                for item in self.confirmed_extra_ports_for_assignment(spec.assignment_id)
            }
            if not spec.is_correction and spec.replacement_physical_port not in confirmed:
                raise ValueError(
                    "Replacement physical port has no valid committed extra-port "
                    "measurement for this assignment"
                )
            if spec.related_run_id is not None:
                run = self.runs.get(spec.related_run_id)
                if run is None or not self._run_covers_assignment(run, spec.assignment_id):
                    raise ValueError("Related run does not belong to this assignment")
            if spec.source_recommendation_id is not None:
                recommendation = self.replacement_analysis_recommendations.get(
                    int(spec.source_recommendation_id)
                )
                if recommendation is None:
                    raise ValueError("Source replacement recommendation does not exist")
                analysis = self.replacement_analyses[recommendation.analysis_id]
                source_run = self.runs.get(analysis.run_id)
                if source_run is None or not self._run_covers_assignment(source_run, spec.assignment_id):
                    raise ValueError(
                        "Source replacement recommendation belongs to another assignment"
                    )
                if spec.source_recommendation_id not in validated_recommendation_ids:
                    try:
                        if analysis.result_details.get("source_snapshot", {}).get(
                            "analysis_rules_version"
                        ) != REPLACEMENT_ANALYSIS_RULES_VERSION:
                            raise ValueError("Analysis rules changed; calculate a new analysis")
                        self._validate_analysis_source_snapshot(
                            source_run,
                            analysis.result_details.get("source_snapshot", {}),
                            analysis.source_measurement_high_watermark_id,
                        )
                    except ValueError as error:
                        raise ValueError("Source replacement recommendation is stale: %s" % error) from error
                if (
                    recommendation.logical_channel != spec.logical_channel
                    or recommendation.candidate_physical_port
                    != spec.replacement_physical_port
                ):
                    raise ValueError(
                        "Source recommendation does not match the replacement"
                    )
                evidence_id = recommendation.candidate_measurement_id
                if evidence_id is not None and (
                    spec.replacement_physical_port not in confirmed
                    or confirmed[spec.replacement_physical_port].measurement.measurement_id
                    != evidence_id
                ):
                    raise ValueError("Source recommendation candidate evidence is stale")
                if any(
                    item.source_recommendation_id == spec.source_recommendation_id
                    for item in self.replacements.values()
                ):
                    raise ValueError("Source replacement recommendation was already used")
            history = self.replacement_history_for_assignment(spec.assignment_id)
            prior = [
                item for item in history if item.logical_channel == spec.logical_channel
            ]
            if spec.replaced_at_utc < assignment.installed_at_utc or (
                prior and spec.replaced_at_utc < prior[-1].replaced_at_utc
            ):
                raise ValueError("Replacement time precedes its assignment history")
            record = ReplacementRecord(
                self._next("replacement"),
                spec.assignment_id,
                spec.logical_channel,
                spec.previous_physical_port,
                spec.replacement_physical_port,
                spec.reason,
                spec.replaced_by,
                spec.replaced_at_utc,
                spec.related_run_id,
                spec.notes,
                spec.source_recommendation_id,
            )
            self.replacements[record.replacement_id] = record
            return record

    def append_analysis(self, spec, recommendations):
        with self._lock:
            existing = next(
                (
                    item
                    for item in self.replacement_analyses.values()
                    if item.analysis_uuid == spec.analysis_uuid
                ),
                None,
            )
            if existing is not None:
                return self._analysis_bundle(existing.analysis_id)
            run = self.runs.get(spec.run_id)
            if run is None:
                raise ValueError("Replacement analysis run does not exist")
            self._validate_analysis_source_snapshot(
                run,
                spec.result_details.get("source_snapshot", {}),
                spec.source_measurement_high_watermark_id,
            )
            analysis_id = self._next("replacement_analysis")
            record = ReplacementAnalysisRecord(
                analysis_id,
                spec.analysis_uuid,
                spec.run_id,
                spec.analyzed_at_utc,
                spec.analyzed_by,
                spec.application_version,
                spec.source_measurement_high_watermark_id,
                spec.front_panel_channel_count,
                spec.wavelengths,
                spec.criteria,
                spec.result_status,
                spec.result_details,
            )
            inserted = []
            try:
                self.replacement_analyses[analysis_id] = record
                for item in recommendations:
                    if item.analysis_id not in (None, analysis_id):
                        raise ValueError("Recommendation analysis ID does not match")
                    if item.current_measurement_id is not None:
                        current_evidence = self.measurements.get(
                            int(item.current_measurement_id)
                        )
                        current_run = (
                            self.runs.get(current_evidence.run_id)
                            if current_evidence is not None
                            else None
                        )
                        if (
                            current_evidence is None
                            or current_run is None
                            or current_run.assignment_id != run.assignment_id
                            or current_evidence.measurement_role
                            != MEASUREMENT_ROLE_LOGICAL_CHANNEL
                            or current_evidence.logical_channel != item.logical_channel
                            or current_evidence.physical_port
                            != item.current_physical_port
                        ):
                            raise ValueError(
                                "Recommendation current measurement evidence is invalid"
                            )
                    if item.candidate_measurement_id is not None:
                        confirmed = {
                            evidence.measurement.measurement_id: evidence
                            for evidence in self.confirmed_extra_ports_for_assignment(
                                run.assignment_id
                            )
                        }.get(int(item.candidate_measurement_id))
                        if (
                            confirmed is None
                            or confirmed.physical_port
                            != item.candidate_physical_port
                        ):
                            raise ValueError(
                                "Recommendation candidate measurement evidence is invalid"
                            )
                    recommendation_id = self._next("replacement_recommendation")
                    inserted_record = ReplacementAnalysisRecommendationRecord(
                        recommendation_id,
                        analysis_id,
                        item.recommendation_rank,
                        item.category,
                        item.logical_channel,
                        item.current_physical_port,
                        item.candidate_physical_port,
                        item.current_wavelength_1_il_db,
                        item.current_wavelength_2_il_db,
                        item.candidate_wavelength_1_il_db,
                        item.candidate_wavelength_2_il_db,
                        item.current_worst_loss_db,
                        item.candidate_worst_loss_db,
                        item.improvement_db,
                        item.current_measurement_id,
                        item.candidate_measurement_id,
                    )
                    self.replacement_analysis_recommendations[
                        recommendation_id
                    ] = inserted_record
                    inserted.append(recommendation_id)
            except Exception:
                self.replacement_analyses.pop(analysis_id, None)
                for recommendation_id in inserted:
                    self.replacement_analysis_recommendations.pop(
                        recommendation_id, None
                    )
                raise
            return record, tuple(
                self.replacement_analysis_recommendations[item]
                for item in inserted
            )

    def _validate_analysis_source_snapshot(self, context_run, snapshot, high_watermark):
        """Validate legacy or assignment-scoped analysis source evidence."""
        if not isinstance(snapshot, Mapping) or not snapshot.get(
            "considered_measurement_ids"
        ):
            measurement = self.measurements.get(int(high_watermark))
            if measurement is None or measurement.run_id != context_run.run_id:
                raise ValueError("Analysis source measurement does not belong to the run")
            if int(high_watermark) != self.current_measurement_high_watermark(
                context_run.run_id
            ):
                raise ValueError("Analysis source measurements are no longer current")
            return

        assignment_id = int(snapshot.get("assignment_id", 0))
        context_run_id = int(snapshot.get("context_run_id", 0))
        included_run_ids = tuple(
            sorted({int(value) for value in snapshot.get("included_run_ids", ())})
        )
        considered_ids = tuple(
            sorted(
                {int(value) for value in snapshot.get("considered_measurement_ids", ())}
            )
        )
        if (
            assignment_id != context_run.assignment_id
            or context_run_id != context_run.run_id
            or context_run.run_id not in included_run_ids
            or not considered_ids
            or int(high_watermark) != max(considered_ids)
        ):
            raise ValueError("Analysis source snapshot is inconsistent")
        included_runs = [self.runs.get(run_id) for run_id in included_run_ids]
        if any(
            run is None or run.assignment_id != assignment_id
            for run in included_runs
        ):
            raise ValueError("Analysis source runs do not belong to the assignment")
        current_measurement_ids = tuple(
            sorted(
                item.measurement_id
                for item in self.measurements.values()
                if item.run_id in included_run_ids
            )
        )
        if current_measurement_ids != considered_ids:
            raise ValueError("Analysis source measurements are no longer current")
        states = {
            int(item["run_id"]): (
                str(item.get("analysis_status") or ""),
                item.get("superseded_by_run_id"),
            )
            for item in snapshot.get("included_run_states", ())
            if isinstance(item, Mapping) and item.get("run_id") is not None
        }
        for run in included_runs:
            if states and states.get(run.run_id) != (
                run.analysis_status,
                run.superseded_by_run_id,
            ):
                raise ValueError("Analysis source run state is no longer current")
        replacement_ids = tuple(
            sorted(
                item.replacement_id
                for item in self.replacements.values()
                if item.assignment_id == assignment_id
                and (
                    item.related_run_id is None
                    or item.related_run_id in included_run_ids
                )
            )
        )
        if replacement_ids != tuple(
            sorted(int(value) for value in snapshot.get("replacement_ids", ()))
        ):
            raise ValueError("Analysis source replacements are no longer current")
        spare_event_ids = tuple(
            sorted(
                item.spare_event_id
                for item in self.spare_events.values()
                if item.assignment_id == assignment_id
            )
        )
        if spare_event_ids != tuple(
            sorted(int(value) for value in snapshot.get("spare_event_ids", ()))
        ):
            raise ValueError("Analysis source spare history is no longer current")

    def latest_analysis_for_run(self, run_id):
        analyses = [
            item for item in self.replacement_analyses.values() if item.run_id == int(run_id)
        ]
        if not analyses:
            return None
        analysis = max(analyses, key=lambda item: (item.analyzed_at_utc, item.analysis_id))
        return self._analysis_bundle(analysis.analysis_id)

    def analysis_history_for_run(self, run_id):
        analyses = sorted(
            (
                item
                for item in self.replacement_analyses.values()
                if item.run_id == int(run_id)
            ),
            key=lambda item: (item.analyzed_at_utc, item.analysis_id),
            reverse=True,
        )
        return tuple(self._analysis_bundle(item.analysis_id) for item in analyses)

    def current_measurement_high_watermark(self, run_id):
        values = [
            item.measurement_id
            for item in self.measurements.values()
            if item.run_id == int(run_id)
        ]
        return max(values) if values else None

    def _analysis_bundle(self, analysis_id):
        analysis = self.replacement_analyses[int(analysis_id)]
        recommendations = tuple(
            sorted(
                (
                    item
                    for item in self.replacement_analysis_recommendations.values()
                    if item.analysis_id == analysis.analysis_id
                ),
                key=lambda item: (item.recommendation_rank, item.recommendation_id),
            )
        )
        return analysis, recommendations

    def replacement_history_for_assignment(
        self, assignment_id: int
    ) -> tuple[ReplacementRecord, ...]:
        with self._lock:
            self._routing_context(assignment_id)
            return tuple(
                sorted(
                    (
                        item
                        for item in self.replacements.values()
                        if item.assignment_id == int(assignment_id)
                    ),
                    key=lambda item: item.replacement_id,
                )
            )

    def current_channel_map(
        self, assignment_id: int
    ) -> tuple[ChannelMapRecord, ...]:
        with self._lock:
            assignment, _switch = self._routing_context(assignment_id)
            latest = {}
            for replacement in self.replacement_history_for_assignment(assignment_id):
                prior = latest.get(replacement.logical_channel)
                if prior is None or (
                    replacement.replaced_at_utc,
                    replacement.replacement_id,
                ) > (prior.replaced_at_utc, prior.replacement_id):
                    latest[replacement.logical_channel] = replacement
            rows = []
            for logical_channel, initial_port in sorted(
                assignment.initial_channel_map.items()
            ):
                replacement = latest.get(logical_channel)
                rows.append(
                    ChannelMapRecord(
                        assignment.assignment_id,
                        assignment.unit_id,
                        assignment.switch_id,
                        logical_channel,
                        initial_port,
                        (
                            replacement.replacement_physical_port
                            if replacement is not None
                            else initial_port
                        ),
                        replacement is not None,
                        replacement.replacement_id if replacement is not None else None,
                        replacement.replaced_at_utc if replacement is not None else None,
                    )
                )
            return tuple(rows)

    def confirmed_extra_ports_for_assignment(
        self, assignment_id: int
    ) -> tuple[ConfirmedExtraPortRecord, ...]:
        with self._lock:
            self._routing_context(assignment_id)
            # Mirrors vw_ConfirmedExtraPorts (0011): a switch extra belongs to
            # its run switch's assignment, in that switch's local ports.
            eligible_runs = {
                run.run_id: run
                for run in self.runs.values()
                if run.analysis_status not in {"excluded", "superseded"}
            }
            latest: dict[int, MeasurementRecord] = {}
            for measurement in self.measurements.values():
                run = eligible_runs.get(measurement.run_id)
                if (
                    run is None
                    or measurement.measurement_role
                    != MEASUREMENT_ROLE_EXTRA_CANDIDATE
                    or run.front_panel_channel_count is None
                ):
                    continue
                if measurement.run_switch_id is not None:
                    run_switch = self.run_switches.get(int(measurement.run_switch_id))
                    if (
                        run_switch is None
                        or run_switch.assignment_id != int(assignment_id)
                        or int(measurement.local_port)
                        <= int(run_switch.channel_end) - int(run_switch.channel_start) + 1
                    ):
                        continue
                elif run.assignment_id != int(assignment_id) or int(
                    measurement.physical_port
                ) <= int(run.front_panel_channel_count):
                    continue
                port = int(measurement.physical_port)
                prior = latest.get(port)
                if prior is None or (
                    measurement.written_at_utc,
                    measurement.attempt_number,
                    measurement.measurement_id,
                ) > (
                    prior.written_at_utc,
                    prior.attempt_number,
                    prior.measurement_id,
                ):
                    latest[port] = measurement
            return tuple(
                ConfirmedExtraPortRecord(
                    int(assignment_id),
                    measurement.run_id,
                    measurement,
                    int(eligible_runs[measurement.run_id].front_panel_channel_count),
                )
                for _port, measurement in sorted(latest.items())
            )

    def append_event(self, spec: SpareEventSpec) -> SpareEventRecord:
        with self._lock:
            assignment, switch = self._routing_context(
                spec.assignment_id, require_active=True
            )
            if spec.action == "designated":
                confirmed = {
                    item.physical_port
                    for item in self.confirmed_extra_ports_for_assignment(
                        spec.assignment_id
                    )
                }
                if spec.physical_port not in confirmed:
                    raise ValueError(
                        "Spare physical port has no valid committed extra-port "
                        "measurement for this assignment"
                    )
                if spec.physical_port in {
                    item.effective_physical_port
                    for item in self.current_channel_map(spec.assignment_id)
                }:
                    raise ValueError("Mapped physical port cannot be designated as a spare")
            history = self.spare_history_for_assignment(spec.assignment_id)
            prior = [item for item in history if item.physical_port == spec.physical_port]
            current_action = prior[-1].action if prior else "undesignated"
            if current_action == spec.action:
                raise ValueError(f"Physical port is already {spec.action}")
            if spec.recorded_at_utc < assignment.installed_at_utc or (
                prior and spec.recorded_at_utc < prior[-1].recorded_at_utc
            ):
                raise ValueError("Spare event time precedes its assignment history")
            record = SpareEventRecord(
                self._next("spare_event"),
                spec.assignment_id,
                spec.physical_port,
                spec.action,
                spec.recorded_by,
                spec.recorded_at_utc,
                spec.notes,
            )
            self.spare_events[record.spare_event_id] = record
            return record

    def spare_history_for_assignment(
        self, assignment_id: int
    ) -> tuple[SpareEventRecord, ...]:
        with self._lock:
            self._routing_context(assignment_id)
            return tuple(
                sorted(
                    (
                        item
                        for item in self.spare_events.values()
                        if item.assignment_id == int(assignment_id)
                    ),
                    key=lambda item: item.spare_event_id,
                )
            )

    def active_spares_for_assignment(self, assignment_id: int) -> tuple[int, ...]:
        with self._lock:
            latest = {}
            for event in self.spare_history_for_assignment(assignment_id):
                latest[event.physical_port] = event
            return tuple(
                sorted(
                    port
                    for port, event in latest.items()
                    if event.action == "designated"
                )
            )

    def routing_snapshot_for_assignment(self, assignment_id: int):
        with self._lock:
            return (
                self.current_channel_map(assignment_id),
                self.replacement_history_for_assignment(assignment_id),
                self.spare_history_for_assignment(assignment_id),
                self.active_spares_for_assignment(assignment_id),
            )

    def apply_routing_changes(self, replacement_specs, spare_event_specs):
        """Apply one replacement approval atomically for hardware-free workflows."""
        specs = tuple(replacement_specs)
        spare_specs = tuple(spare_event_specs)
        assignment_ids = {
            spec.assignment_id for spec in (*specs, *spare_specs)
        }
        if len(assignment_ids) != 1:
            raise ValueError("Routing changes must target one assignment")
        assignment_id = next(iter(assignment_ids))
        with self._lock:
            replacements_before = dict(self.replacements)
            spares_before = dict(self.spare_events)
            ids_before = dict(self._next_ids)
            try:
                validated_ids = self._validate_recommendation_sources(specs)
                for spec in specs:
                    self._append_replacement(spec, validated_ids)
                for spec in spare_specs:
                    self.append_event(spec)
            except Exception:
                self.replacements = replacements_before
                self.spare_events = spares_before
                self._next_ids = ids_before
                raise
            return self.routing_snapshot_for_assignment(assignment_id)

    def _validate_recommendation_sources(self, specs) -> frozenset[int]:
        """Freeze source approval before applying any replacement in the batch."""
        validated = set()
        for spec in specs:
            recommendation_id = spec.source_recommendation_id
            if recommendation_id is None or recommendation_id in validated:
                continue
            recommendation = self.replacement_analysis_recommendations.get(recommendation_id)
            if recommendation is None:
                raise ValueError("Source replacement recommendation does not exist")
            analysis = self.replacement_analyses[recommendation.analysis_id]
            if analysis.result_details.get("source_snapshot", {}).get(
                "analysis_rules_version"
            ) != REPLACEMENT_ANALYSIS_RULES_VERSION:
                raise ValueError("Source replacement recommendation is stale: analysis rules changed")
            source_run = self.runs.get(analysis.run_id)
            if source_run is None or not self._run_covers_assignment(source_run, spec.assignment_id):
                raise ValueError("Source replacement recommendation belongs to another assignment")
            try:
                self._validate_analysis_source_snapshot(
                    source_run, analysis.result_details.get("source_snapshot", {}),
                    analysis.source_measurement_high_watermark_id,
                )
            except ValueError as error:
                raise ValueError("Source replacement recommendation is stale: %s" % error) from error
            validated.add(recommendation_id)
        return frozenset(validated)

    def _routing_context(self, assignment_id: int, *, require_active: bool = False):
        assignment = self.assignments.get(int(assignment_id))
        if assignment is None:
            raise ValueError("Routing assignment does not exist")
        if require_active and assignment.removed_at_utc is not None:
            raise ValueError("Routing changes require an active assignment")
        switch = self.switches.get(assignment.switch_id)
        if switch is None:
            raise ValueError("Assignment switch does not exist")
        return assignment, switch


__all__ = ["InMemoryRepositories"]
