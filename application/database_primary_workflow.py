"""Application orchestration for SQL-primary production runs."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Mapping
from uuid import UUID

from application.database_run_read_model import (
    DatabaseRunQueryService,
    DatabaseRunIndexEntry,
    DatabaseRunSnapshot,
    build_database_run_snapshot,
)
from application.database_reporting import DatabaseReportingService
from application.measurement_persistence_workflow import MeasurementPersistenceWorkflow
from application.replacement_persistence_workflow import (
    AssignmentRoutingSnapshot,
    ReplacementPersistenceWorkflow,
)
from application.replacement_analysis_persistence import (
    ReplacementAnalysisPersistenceWorkflow,
)
from application.run_lifecycle_workflow import (
    DatabaseRunUnavailableError,
    RunLifecycleWorkflow,
)
from application.unit_notes_workflow import UnitNotesWorkflow
from application.unit_switch_workflow import (
    AssignmentResolution,
    UnitSwitchAssignmentResult,
    UnitSwitchAssignmentWorkflow,
)
from domain.unit_switch_assignments import (
    AssignmentChangeRequiredError,
)
from domain.database_records import (
    SWITCH_ROLE_CHANNEL_SERVING,
    SWITCH_ROLE_MAIN_SELECTOR,
    MeasurementRecord,
    MeasurementWriteSpec,
    RunRecord,
    SwitchSpec,
    UnitSpec,
    utc_now,
)
from domain.effective_replacement_analysis import (
    build_effective_replacement_projection,
)
from domain.limit_profiles import LimitProfile
from domain.multi_switch_run import (
    build_multi_switch_eligibility,
    build_switch_projection,
    replaced_local_routes,
)
from domain.run_sessions import RunSessionCheckpoint, RunSessionRecord
from infrastructure.database.load_metrics import (
    DatabaseLoadMetrics,
    DatabaseLoadSummary,
    activate_metrics,
)


@dataclass(frozen=True)
class DatabaseRunContext:
    """Identity, routing, and latest accepted values for one persisted run."""

    unit: object
    switch: object
    assignment: object
    snapshot: DatabaseRunSnapshot
    routing: AssignmentRoutingSnapshot
    replacement_analysis: object | None = None
    replacement_analysis_history: tuple[object, ...] = ()
    effective_projection: object | None = None
    unit_run_index: tuple[DatabaseRunIndexEntry, ...] = ()
    assignment_run_snapshots: tuple[DatabaseRunSnapshot, ...] = ()
    pairing_closed_assignment_ids: tuple[int, ...] = ()
    pairing_stopped_run_ids: tuple[int, ...] = ()
    load_operation_id: str = ""
    load_summary: DatabaseLoadSummary | None = None
    timing_sessions: tuple[RunSessionRecord, ...] = ()
    # Multi-switch runs: the switch snapshots (IL_RUN_SWITCHES); empty otherwise.
    run_switches: tuple = ()
    # Multi-switch runs: which channels of each related run count (section 10).
    multi_switch_eligibility: object | None = None

    @property
    def run(self) -> RunRecord:
        return self.snapshot.run

    @property
    def is_multi_switch(self) -> bool:
        return bool(self.run_switches)


class MultiSwitchSetupRequiredError(ValueError):
    """A multi-switch unit's run needs a confirmed switch setup and bands."""


class DatabasePrimaryRunWorkflow:
    """Keep Qt and hardware code independent from SQL and connection details."""

    def __init__(
        self,
        repositories,
        readiness_check,
        support_logger=None,
        *,
        database_settings=None,
        health_check=None,
        connectivity_check=None,
    ) -> None:
        self.repositories = repositories
        self._readiness_check = readiness_check
        self._health_check = health_check or readiness_check
        self._connectivity_check = connectivity_check
        self._support_logger = support_logger
        self.database_settings = database_settings
        self.assignments = UnitSwitchAssignmentWorkflow(
            repositories, repositories, repositories
        )
        self.lifecycle = RunLifecycleWorkflow(repositories, readiness_check)
        self.measurements = MeasurementPersistenceWorkflow(repositories)
        self.queries = DatabaseRunQueryService(repositories, repositories)
        self.reporting = DatabaseReportingService(repositories, self.queries)
        self.replacements = ReplacementPersistenceWorkflow(repositories)
        self.replacement_analyses = ReplacementAnalysisPersistenceWorkflow(repositories)
        self.unit_notes = UnitNotesWorkflow(repositories)

    def check_ready(self):
        return self._readiness_check()

    def check_health(self):
        """Run the quiet readiness probe used by the background monitor."""

        return self._health_check()

    def check_connectivity(self):
        """Use a lightweight probe when composed, otherwise retain full checking."""

        return (
            self._connectivity_check()
            if self._connectivity_check is not None
            else self.check_health()
        )

    def start_new_run(
        self,
        *,
        unit_spec: UnitSpec,
        switch_spec: SwitchSpec,
        installed_by: str,
        initial_channel_map: Mapping[int, int],
        tested_by: str,
        wavelength_mode: str,
        operating_band: str,
        application_version: str,
        measurement_hardware: Mapping,
        limit_snapshot: Mapping,
        part_number_snapshot: str | None,
        front_panel_channel_count: int | None,
        station_number: int | None = None,
        run_purpose: str = "production",
        started_at_utc: datetime | None = None,
        switch_replacement_reason: str | None = None,
        allow_new_hardware_pairing: bool = False,
        run_switches: tuple = (),
    ) -> DatabaseRunContext:
        readiness = self.check_ready()
        if not getattr(readiness, "ready", False):
            raise DatabaseRunUnavailableError(readiness)
        # The same confirmed physical-switch observation owns both the latest
        # switch value and this new run's snapshot, for every application caller.
        measurement_hardware = dict(measurement_hardware)
        switch_hardware = dict(measurement_hardware.get("switch") or {})
        switch_hardware["cli_firmware"] = (
            dict(switch_spec.cli_firmware) if switch_spec.cli_firmware is not None else None
        )
        switch_hardware["cli_firmware_status"] = (
            "available" if switch_spec.cli_firmware is not None
            else "unavailable" if switch_spec.switch_model == "OSX-150" else "not_applicable"
        )
        measurement_hardware["switch"] = switch_hardware
        started = started_at_utc or utc_now()
        existing_unit = self.repositories.get_by_main_board_serial(unit_spec.main_board_serial)
        existing_primary = (
            self.repositories.get_active(existing_unit.unit_id)
            if existing_unit is not None
            else None
        )
        multi_switch_unit = (
            existing_primary is not None
            and existing_primary.switch_role == SWITCH_ROLE_MAIN_SELECTOR
        )
        if run_switches or multi_switch_unit:
            return self._start_multi_switch_run(
                unit_spec=unit_spec,
                run_switches=tuple(run_switches),
                tested_by=tested_by,
                wavelength_mode=wavelength_mode,
                operating_band=operating_band,
                application_version=application_version,
                measurement_hardware=measurement_hardware,
                limit_snapshot=limit_snapshot,
                part_number_snapshot=part_number_snapshot,
                front_panel_channel_count=front_panel_channel_count,
                station_number=station_number,
                run_purpose=run_purpose,
                started_at_utc=started,
            )
        pairing_conflict = self.assignments.requires_new_pairing(
            unit_spec, switch_spec
        )
        if (
            pairing_conflict is not None
            and not allow_new_hardware_pairing
            and not str(switch_replacement_reason or "").strip()
        ):
            raise pairing_conflict
        if pairing_conflict is not None and allow_new_hardware_pairing:
            unit = self.repositories.get_or_create(unit_spec)
            switch = self.repositories.get_or_create(switch_spec)
            assignment_spec = self.assignments.build_assignment_spec(
                unit,
                switch,
                installed_at_utc=started,
                installed_by=installed_by,
                initial_channel_map=initial_channel_map,
            )
            pending_run = self.lifecycle.prepare_start_spec(
                tested_by=tested_by,
                wavelength_mode=wavelength_mode,
                operating_band=operating_band,
                application_version=application_version,
                measurement_hardware=measurement_hardware,
                limit_snapshot=limit_snapshot,
                part_number_snapshot=part_number_snapshot,
                front_panel_channel_count=front_panel_channel_count,
                station_number=station_number,
                run_purpose=run_purpose,
                started_at_utc=started,
            )
            record, installed, closed, stopped = (
                self.repositories.create_next_with_fresh_pairing(
                    assignment_spec,
                    pending_run,
                    started,
                    installed_by,
                )
            )
            assignment = UnitSwitchAssignmentResult(
                unit,
                switch,
                installed,
                AssignmentResolution.FRESH_PAIRING,
                previous_assignment=closed[0] if closed else None,
                previous_assignments=closed,
                stopped_run_ids=stopped,
            )
        else:
            try:
                assignment = self.assignments.resolve(
                    unit_spec,
                    switch_spec,
                    installed_at_utc=started,
                    installed_by=installed_by,
                    initial_channel_map=initial_channel_map,
                )
            except AssignmentChangeRequiredError:
                if not str(switch_replacement_reason or "").strip():
                    raise
                assignment = self.assignments.replace_switch(
                    unit_spec,
                    switch_spec,
                    changed_at_utc=started,
                    changed_by=installed_by,
                    removal_reason=str(switch_replacement_reason).strip(),
                    initial_channel_map=initial_channel_map,
                )
        if pairing_conflict is not None and allow_new_hardware_pairing:
            context = self._context(record, assignment)
            return replace(
                context,
                pairing_closed_assignment_ids=tuple(
                    item.assignment_id for item in assignment.previous_assignments
                ),
                pairing_stopped_run_ids=assignment.stopped_run_ids,
            )
        run = self.lifecycle.start_run(
            assignment_id=assignment.assignment.assignment_id,
            tested_by=tested_by,
            wavelength_mode=wavelength_mode,
            operating_band=operating_band,
            application_version=application_version,
            measurement_hardware=measurement_hardware,
            limit_snapshot=limit_snapshot,
            part_number_snapshot=part_number_snapshot,
            front_panel_channel_count=front_panel_channel_count,
            station_number=station_number,
            run_purpose=run_purpose,
            started_at_utc=started,
        )
        return self._context(run, assignment)

    def _start_multi_switch_run(self, *, unit_spec, run_switches, **run_fields) -> DatabaseRunContext:
        """Anchor a multi-switch run on the main selector with switch snapshots.

        The physical "Switch serial" entered for single-switch runs is not
        used: the saved Switch Setup defines the installed switches, and no
        assignment is created or replaced here.
        """
        if not run_switches:
            raise MultiSwitchSetupRequiredError(
                "This unit has a multi-switch setup. Confirm the switch setup and "
                "per-switch bands to start a run."
            )
        unit = self.repositories.get_or_create(unit_spec)
        primary = self.repositories.get_active(unit.unit_id)
        main = next(
            item for item in run_switches if item.switch_role == SWITCH_ROLE_MAIN_SELECTOR
        )
        if (
            primary is None
            or primary.switch_role != SWITCH_ROLE_MAIN_SELECTOR
            or primary.assignment_id != main.assignment_id
        ):
            raise MultiSwitchSetupRequiredError(
                "The unit's switch setup changed. Reopen Switch Setup, then start the run again."
            )
        switch = self.repositories.get_switch(primary.switch_id)
        spec = replace(
            self.lifecycle.prepare_start_spec(**run_fields).with_assignment_id(
                primary.assignment_id
            ),
            run_switches=run_switches,
        )
        run = self.repositories.create_next(spec)
        return self._context(
            run,
            UnitSwitchAssignmentResult(unit, switch, primary, AssignmentResolution.REUSED),
        )

    def load_for_unit(
        self, main_board_serial: str, run_number: int
    ) -> DatabaseRunContext:
        metrics = self._begin_load("unit_run_number")
        with activate_metrics(metrics):
            try:
                with self._read_session():
                    with self._stage(metrics, "database_readiness"):
                        self._require_ready()
                    with self._stage(metrics, "unit_run_lookup"):
                        unit = self.repositories.get_by_main_board_serial(
                            main_board_serial
                        )
                        if unit is None:
                            raise ValueError(
                                "No database unit matches that main-board serial."
                            )
                        run = self.repositories.get_for_unit_run_number(
                            unit.unit_id, run_number
                        )
                        if run is None:
                            available = self.repositories.list_for_unit(unit.unit_id)
                            numbers = ", ".join(
                                str(item.run_number) for item in available
                            ) or "none"
                            raise ValueError(
                                f"No Run {int(run_number)} was found for this unit. "
                                f"Available runs: {numbers}."
                            )
                    context = self._context(run, load_metrics=metrics)
                return self._complete_load(metrics, context)
            except Exception:
                self._fail_load(metrics)
                raise

    def load_run(
        self, run_id: int, *, load_source: str = "run_id"
    ) -> DatabaseRunContext:
        metrics = self._begin_load(load_source)
        with activate_metrics(metrics):
            try:
                with self._read_session():
                    with self._stage(metrics, "database_readiness"):
                        self._require_ready()
                    with self._stage(metrics, "run_lookup"):
                        run = self.repositories.get(run_id)
                        if run is None:
                            raise ValueError("Run was not found")
                    context = self._context(run, load_metrics=metrics)
                return self._complete_load(metrics, context)
            except Exception:
                self._fail_load(metrics)
                raise

    def refresh(self, run_id: int) -> DatabaseRunContext:
        return self.load_run(run_id, load_source="refresh")

    def load_coc_snapshot(self, unit_id: int):
        """Read current unit COC sources without publishing another loaded run."""
        from application.coc_database import load_database_coc_snapshot

        return load_database_coc_snapshot(self, unit_id)

    def list_for_unit(self, unit_id: int) -> tuple[DatabaseRunContext, ...]:
        with self._read_session():
            self._require_ready()
            return tuple(
                self._context(run)
                for run in self.repositories.list_for_unit(int(unit_id))
            )

    def list_for_assignment(
        self, assignment_id: int
    ) -> tuple[DatabaseRunContext, ...]:
        with self._read_session():
            self._require_ready()
            return tuple(
                self._context(run)
                for run in self.repositories.list_for_assignment(int(assignment_id))
            )

    def commit_measurement(
        self, pending: MeasurementWriteSpec
    ) -> tuple[MeasurementRecord, DatabaseRunContext]:
        record = self.measurements.commit(pending)
        return record, self.refresh(record.run_id)

    def finish_run(
        self, run_id: int, status: str, *, timing_checkpoint: RunSessionCheckpoint | None = None
    ) -> DatabaseRunContext:
        run = self.lifecycle.finish_run(run_id, status, timing_checkpoint=timing_checkpoint)
        return self._context(run)

    def begin_test_session(
        self, run_id: int, client_session_uuid: UUID, started_at_utc: datetime,
        *, partial: bool = False,
    ) -> RunSessionRecord:
        return self.repositories.begin_test_session(
            run_id, client_session_uuid, started_at_utc, partial=partial
        )

    def checkpoint_test_session(self, checkpoint: RunSessionCheckpoint) -> RunSessionRecord:
        return self.repositories.checkpoint_test_session(checkpoint)

    def end_test_session(self, checkpoint: RunSessionCheckpoint, end_reason: str) -> None:
        self.repositories.end_test_session(checkpoint, end_reason)

    def test_sessions_for_runs(self, run_ids: tuple[int, ...]) -> tuple[RunSessionRecord, ...]:
        return self.repositories.test_sessions_for_runs(run_ids)

    def resume_run(self, run_id: int) -> DatabaseRunContext:
        self._require_ready()
        run = self.lifecycle.resume_run(run_id)
        return self._context(run)

    def void_run(
        self,
        run_id: int,
        *,
        voided_by: str,
        reason: str,
    ) -> DatabaseRunContext:
        """Permanently exclude a retained run and refresh authoritative state."""
        self._require_ready()
        run = self.lifecycle.void_run(
            run_id,
            voided_by=voided_by,
            reason=reason,
        )
        return self._context(run)

    def build_replacement_projection(
        self,
        run_id: int,
        profile,
        *,
        bottom_spare_count: int = 2,
        load_metrics: DatabaseLoadMetrics | None = None,
        context_run: RunRecord | None = None,
        routing_snapshot: AssignmentRoutingSnapshot | None = None,
    ):
        """Coordinate assignment data for the pure effective-state projector."""
        with self._read_session():
            with self._stage(load_metrics, "projection_source_data"):
                run = context_run or self.repositories.get(int(run_id))
                if run is None:
                    raise ValueError("Run was not found")
                routing = routing_snapshot or self.replacements.load_assignment(
                    run.assignment_id
                )
                runs, histories = self._load_assignment_measurements(
                    run.assignment_id,
                    load_metrics,
                )
                eligibility = None
                reader = getattr(self.repositories, "run_switches_for_run", None)
                run_switches = tuple(reader(run.run_id)) if reader else ()
                if run_switches:
                    main = self.repositories.get_assignment(run.assignment_id)
                    runs, histories, eligibility = self.multi_switch_scope(
                        main.unit_id, main, run_switches, runs, histories
                    )
        with self._stage(load_metrics, "projection_calculation"):
            return self._build_replacement_projection(
                run,
                runs,
                histories,
                routing,
                profile,
                bottom_spare_count,
                eligibility,
            )

    def _load_assignment_measurements(
        self,
        assignment_id: int,
        load_metrics: DatabaseLoadMetrics | None = None,
    ) -> tuple[
        tuple[RunRecord, ...],
        dict[int, tuple[MeasurementRecord, ...]],
    ]:
        """Return all assignment runs and histories through one bulk query."""
        runs = self.repositories.list_for_assignment(int(assignment_id))
        run_ids = tuple(item.run_id for item in runs)
        histories = self.repositories.history_for_runs(run_ids)
        if load_metrics is not None:
            load_metrics.set_count("related_run_count", len(runs))
            load_metrics.set_count(
                "projection_measurement_row_count",
                sum(len(rows) for rows in histories.values()),
            )
            load_metrics.set_count(
                "projection_measurement_query_count",
                1 if run_ids else 0,
            )
        return runs, histories

    def multi_switch_scope(
        self,
        unit_id: int,
        main_assignment,
        reference_run_switches,
        runs,
        histories,
        active_assignments=None,
    ):
        """Add attested placeholder-era runs and per-channel eligibility.

        Runs under the main selector are already in *runs*; placeholder runs
        are added only when an attestation names their assignment.
        """
        attestations = tuple(self.repositories.attestations_for_unit(int(unit_id)))
        known = {item.run_id for item in runs}
        extra = []
        for placeholder_id in sorted({item.placeholder_assignment_id for item in attestations}):
            extra.extend(
                item
                for item in self.repositories.list_for_assignment(int(placeholder_id))
                if item.run_id not in known
            )
        histories = dict(histories)
        if extra:
            histories.update(self.repositories.history_for_runs(tuple(item.run_id for item in extra)))
        all_runs = tuple(
            sorted((*runs, *extra), key=lambda item: (item.run_started_at_utc, item.run_id))
        )
        by_run = {}
        for item in self.repositories.run_switches_for_runs(tuple(item.run_id for item in runs)):
            by_run.setdefault(item.run_id, []).append(item)
        eligibility = build_multi_switch_eligibility(
            reference_run_switches,
            all_runs,
            by_run,
            main_assignment,
            attestations,
            active_assignments,
            local_routes=replaced_local_routes(self.serving_routings(unit_id, active_assignments)),
            histories=histories,
        )
        return all_runs, histories, eligibility

    def serving_routings(self, unit_id: int, active_assignments=None) -> dict:
        """Routing snapshot of each active channel-serving switch of the unit."""

        active = (
            active_assignments
            if active_assignments is not None
            else self.repositories.active_for_unit(int(unit_id))
        )
        return {
            item.assignment_id: self.replacements.load_assignment(item.assignment_id)
            for item in active
            if item.switch_role == SWITCH_ROLE_CHANNEL_SERVING
        }

    def build_switch_replacement_projections(self, run_id: int, profile) -> tuple:
        """Per-switch replacement analysis of a multi-switch run (Stage 3b).

        Returns ``(run_switch, routing, projection)`` per channel-serving switch
        of the run that is still installed. Channels and ports in each
        projection are that switch's local numbers (D17-D19).
        """

        with self._read_session():
            run = self.repositories.get(int(run_id))
            if run is None:
                raise ValueError("Run was not found")
            run_switches = tuple(self.repositories.run_switches_for_run(run.run_id))
            if not run_switches:
                raise ValueError("This run has no switch records.")
            main = self.repositories.get_assignment(run.assignment_id)
            active = tuple(self.repositories.active_for_unit(main.unit_id))
            runs, histories = self._load_assignment_measurements(run.assignment_id)
            runs, histories, eligibility = self.multi_switch_scope(
                main.unit_id, main, run_switches, runs, histories, active_assignments=active
            )
            by_run = {}
            for item in self.repositories.run_switches_for_runs(tuple(r.run_id for r in runs)):
                by_run.setdefault(item.run_id, []).append(item)
            active_ids = {item.assignment_id for item in active}
            routings = self.serving_routings(main.unit_id, active)
        results = []
        for run_switch in sorted(run_switches, key=lambda item: item.cli_board_number):
            if (
                run_switch.switch_role != SWITCH_ROLE_CHANNEL_SERVING
                or run_switch.assignment_id not in active_ids
            ):
                continue
            routing = routings[run_switch.assignment_id]
            results.append(
                (
                    run_switch,
                    routing,
                    build_switch_projection(
                        run, run_switch, runs, histories, by_run, eligibility, routing, profile
                    ),
                )
            )
        return tuple(results)

    @staticmethod
    def _build_replacement_projection(
        run: RunRecord,
        runs: tuple[RunRecord, ...],
        histories: dict[int, tuple[MeasurementRecord, ...]],
        routing: AssignmentRoutingSnapshot,
        profile: LimitProfile,
        bottom_spare_count: int,
        multi_switch=None,
    ):
        return build_effective_replacement_projection(
            multi_switch=multi_switch,
            context_run=run,
            runs=runs,
            measurements_by_run=histories,
            # Rebuild the effective map inside the projection from the assignment
            # baseline plus only replacement records visible to the context run.
            # Passing today's map would leak later replacement activity into a
            # historical analysis.
            effective_channel_map={
                item.logical_channel: item.initial_physical_port
                for item in routing.channel_map
            },
            replacements=routing.replacement_history,
            active_spares=routing.active_spares,
            spare_event_ids=tuple(
                event.spare_event_id for event in routing.spare_history
            ),
            profile=profile,
            bottom_spare_count=bottom_spare_count,
        )

    def _require_ready(self) -> None:
        result = self.check_ready()
        if not getattr(result, "ready", False):
            raise DatabaseRunUnavailableError(result)

    def _context(
        self,
        run: RunRecord,
        assignment_result: UnitSwitchAssignmentResult | None = None,
        load_metrics: DatabaseLoadMetrics | None = None,
    ) -> DatabaseRunContext:
        with self._read_session():
            with self._stage(load_metrics, "hardware_identity"):
                if assignment_result is None:
                    assignment = self.repositories.get_assignment(run.assignment_id)
                    if assignment is None:
                        raise ValueError("Run assignment was not found")
                    unit = self.repositories.get_unit(assignment.unit_id)
                    switch = self.repositories.get_switch(assignment.switch_id)
                else:
                    assignment = assignment_result.assignment
                    unit = assignment_result.unit
                    switch = assignment_result.switch
            if unit is None or switch is None:
                raise ValueError("Run hardware identity is incomplete")
            with self._stage(load_metrics, "routing_snapshot"):
                routing = self.replacements.load_assignment(assignment.assignment_id)
            with self._stage(load_metrics, "projection_source_data"):
                runs, histories = self._load_assignment_measurements(
                    assignment.assignment_id,
                    load_metrics,
                )
                run_switches_reader = getattr(self.repositories, "run_switches_for_run", None)
                run_switches = (
                    tuple(run_switches_reader(run.run_id)) if run_switches_reader else ()
                )
                eligibility = None
                if run_switches:
                    runs, histories, eligibility = self.multi_switch_scope(
                        unit.unit_id, assignment, run_switches, runs, histories
                    )
            with self._stage(load_metrics, "measurement_snapshot"):
                assignment_snapshots = tuple(
                    build_database_run_snapshot(
                        related_run,
                        histories.get(related_run.run_id, ()),
                    )
                    for related_run in runs
                )
                snapshot = next(
                    (
                        item
                        for item in assignment_snapshots
                        if item.run.run_id == run.run_id
                    ),
                    None,
                )
                if snapshot is None:
                    raise ValueError("Run was not found in its assignment history")
            projection = None
            try:
                profile = LimitProfile.from_mapping(run.limit_snapshot)
                with self._stage(load_metrics, "projection_calculation"):
                    projection = self._build_replacement_projection(
                        run,
                        runs,
                        histories,
                        routing,
                        profile,
                        2,
                        eligibility,
                    )
            except (KeyError, TypeError, ValueError):
                pass
            with self._stage(load_metrics, "unit_run_index"):
                unit_run_index = tuple(
                    DatabaseRunIndexEntry.from_record(item)
                    for item in self.repositories.list_for_unit(unit.unit_id)
                )
            with self._stage(load_metrics, "replacement_analysis_history"):
                analysis_history = self.replacement_analyses.history_for_run(run.run_id)
                latest_analysis = analysis_history[0] if analysis_history else None
            with self._stage(load_metrics, "timing_sessions"):
                timing_sessions = self.repositories.test_sessions_for_runs((run.run_id,))
        context = DatabaseRunContext(
            unit=unit,
            switch=switch,
            assignment=assignment,
            snapshot=snapshot,
            routing=routing,
            replacement_analysis=latest_analysis,
            replacement_analysis_history=analysis_history,
            effective_projection=projection,
            unit_run_index=unit_run_index,
            assignment_run_snapshots=assignment_snapshots,
            timing_sessions=timing_sessions,
            run_switches=run_switches,
            multi_switch_eligibility=eligibility,
        )
        if load_metrics is not None:
            load_metrics.set_count(
                "measurement_history_count", len(snapshot.measurement_attempts)
            )
            load_metrics.set_count(
                "current_measurement_count", len(snapshot.measurements)
            )
            load_metrics.set_count(
                "replacement_history_count", len(routing.replacement_history)
            )
            load_metrics.set_count(
                "designated_spare_event_count", len(routing.spare_history)
            )
            load_metrics.set_count("active_spare_count", len(routing.active_spares))
            load_metrics.set_count("persisted_analysis_count", len(analysis_history))
            load_metrics.set_count(
                "persisted_recommendation_count",
                sum(len(item.recommendations) for item in analysis_history),
            )
        return context

    @contextmanager
    def _read_session(self):
        """Use a repository-provided load scope, with fake compatibility."""
        session = getattr(self.repositories, "read_session", None)
        if session is None:
            yield
            return
        with session():
            yield

    @staticmethod
    @contextmanager
    def _stage(metrics: DatabaseLoadMetrics | None, name: str):
        if metrics is None:
            yield
            return
        started = metrics.begin_stage(name)
        try:
            yield
        except Exception:
            metrics.failure_stage = str(name)
            raise
        finally:
            metrics.end_stage(name, started)

    def _begin_load(self, source: str) -> DatabaseLoadMetrics:
        metrics = DatabaseLoadMetrics(str(source))
        if self._support_logger is not None:
            self._support_logger.record(
                "workflow",
                "database.run_load_started",
                operation_id=metrics.operation_id,
                status="started",
                load_source=metrics.source,
            )
        return metrics

    def _complete_load(
        self, metrics: DatabaseLoadMetrics, context: DatabaseRunContext
    ) -> DatabaseRunContext:
        metrics.finish()
        summary = metrics.summary()
        self._record_load_event(
            "database.run_load_completed", metrics, summary, "info"
        )
        return replace(
            context,
            load_operation_id=summary.operation_id,
            load_summary=summary,
        )

    def _fail_load(self, metrics: DatabaseLoadMetrics) -> None:
        metrics.failure_stage = (
            metrics.failure_stage or metrics.current_stage or "unknown"
        )
        metrics.finish()
        summary = metrics.summary()
        self._record_load_event(
            "database.run_load_failed", metrics, summary, "error"
        )

    def _record_load_event(
        self,
        event: str,
        metrics: DatabaseLoadMetrics,
        summary: DatabaseLoadSummary,
        level: str,
    ) -> None:
        if self._support_logger is None:
            return
        fields = summary.support_fields()
        fields["status"] = "failed" if event.endswith("failed") else "success"
        self._support_logger.record(
            "workflow",
            event,
            level=level,
            operation_id=metrics.operation_id,
            **fields,
        )


__all__ = ["DatabasePrimaryRunWorkflow", "DatabaseRunContext"]
