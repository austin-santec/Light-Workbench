"""Fresh, bounded COC input snapshots; independent of the displayed run."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, fields, is_dataclass
from collections.abc import Mapping
from datetime import datetime
from typing import TYPE_CHECKING

from application.database_run_read_model import DatabaseRunSnapshot, build_database_run_snapshot
from application.replacement_persistence_workflow import AssignmentRoutingSnapshot
from application.run_lifecycle_workflow import DatabaseRunUnavailableError
from domain.database_records import (
    SWITCH_ROLE_MAIN_SELECTOR,
    RunRecord,
    SwitchRecord,
    UnitRecord,
    utc_now,
)

if TYPE_CHECKING:
    from application.database_primary_workflow import DatabasePrimaryRunWorkflow


@dataclass(frozen=True)
class CocRunContext:
    unit: UnitRecord
    switch: SwitchRecord
    snapshot: DatabaseRunSnapshot
    # Multi-switch units: channels of each run that count (section 10).
    multi_switch_eligibility: object | None = None

    @property
    def run(self) -> RunRecord:
        return self.snapshot.run


@dataclass(frozen=True)
class DatabaseCocSnapshot:
    contexts: tuple[CocRunContext, ...]
    context_run_id: int
    routing: AssignmentRoutingSnapshot
    checked_at_utc: datetime
    fingerprint: str


def _snapshot_value(value):
    """Serialize immutable mapping proxies without deepcopy/pickle."""
    if is_dataclass(value):
        return {field.name: _snapshot_value(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, Mapping):
        return {str(key): _snapshot_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_snapshot_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_snapshot_value(item) for item in value)
    return value


def load_database_coc_snapshot(
    workflow: DatabasePrimaryRunWorkflow, unit_id: int
) -> DatabaseCocSnapshot:
    repositories = workflow.repositories
    read = getattr(repositories, "coc_read_session", repositories.read_session)
    with read():
        readiness = workflow.check_ready()
        if not readiness.ready:
            raise DatabaseRunUnavailableError(readiness)
        unit = repositories.get_unit(int(unit_id))
        if unit is None:
            raise ValueError("The database unit was not found.")
        runs = repositories.list_for_unit(unit.unit_id)
        eligible = tuple(run for run in runs if run.analysis_status not in {"excluded", "superseded"}
                         and run.superseded_by_run_id is None)
        active = repositories.get_active(unit.unit_id)
        candidates = tuple(run for run in eligible if active is None or run.assignment_id == active.assignment_id)
        if not candidates:
            raise ValueError("No eligible run exists for the unit's current hardware installation.")
        target = max(candidates, key=lambda run: (run.run_started_at_utc, run.run_id))
        routing = workflow.replacements.load_assignment(target.assignment_id)
        histories = repositories.history_for_runs(tuple(run.run_id for run in runs))
        eligibility = None
        if active is not None and active.switch_role == SWITCH_ROLE_MAIN_SELECTOR:
            target_switches = tuple(repositories.run_switches_for_run(target.run_id))
            if not target_switches:
                raise ValueError("The newest run of this multi-switch unit has no switch record.")
            main_runs = tuple(run for run in eligible if run.assignment_id == active.assignment_id)
            scoped_runs, _histories, eligibility = workflow.multi_switch_scope(
                unit.unit_id, active, target_switches, main_runs, {},
                active_assignments=repositories.active_for_unit(unit.unit_id),
            )
            # Only runs with a channel measured on the current switches and bands.
            eligible = tuple(
                run for run in eligible if run.run_id in eligibility.eligible_run_ids()
            )
        assignments = {}
        contexts = []
        for run in eligible:
            if run.assignment_id not in assignments:
                assignment = repositories.get_assignment(run.assignment_id)
                if assignment is None:
                    raise ValueError("COC source hardware assignment was not found.")
                assignments[run.assignment_id] = repositories.get_switch(assignment.switch_id)
            switch = assignments[run.assignment_id]
            if switch is None:
                raise ValueError("COC source switch identity was not found.")
            history = histories.get(run.run_id, ())
            if eligibility is not None:
                history = tuple(record for record in history if eligibility.allows(run.run_id, record))
            contexts.append(CocRunContext(
                unit, switch, build_database_run_snapshot(run, history), eligibility,
            ))
        # Check time is deliberately outside the fingerprint. Any source, criteria,
        # eligibility, identity or routing change requires another operator review.
        payload = {
            "unit": unit, "active": active,
            "eligibility": eligibility,
            "runs": runs, "contexts": contexts, "routing": routing,
        }
        fingerprint = hashlib.sha256(json.dumps(_snapshot_value(payload), sort_keys=True, default=str).encode("utf-8")).hexdigest()
        checked = utc_now()
    return DatabaseCocSnapshot(tuple(contexts), target.run_id, routing, checked, fingerprint)
