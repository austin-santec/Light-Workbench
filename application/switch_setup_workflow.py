"""Load, compare and save the per-switch setup of a multi-board OSX-150 unit.

Saved rows are matched to active assignments by physical switch serial:

* same switch, same role -> in-place correction (D7), or a board-only
  replacement when the board serial changed (D12);
* switch no longer listed -> its assignment ends (switch replaced/removed);
* new serial -> a new assignment.

A unit whose active assignment is a single assembly record (for example a
placeholder serial) is handed over: that record ends and optional operator
attestations link its history to switches of the new setup (D11).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime

from domain.database_records import (
    CORRECTION_KIND_BOARD_REPLACED,
    CORRECTION_KIND_CORRECTION,
    SWITCH_ROLE_CHANNEL_SERVING,
    SWITCH_ROLE_SINGLE,
    AssignmentCorrectionSpec,
    AssignmentRecord,
    AssignmentRemovalSpec,
    AssignmentSpec,
    PendingAttestationSpec,
    SwitchSetupChangeRecord,
    SwitchSetupChangeSpec,
    SwitchSpec,
    serving_channel_map,
    utc_now,
)
from domain.switch_boards import SwitchBoardScanResult
from domain.switch_setup import (
    MAIN_SELECTOR_BOARD,
    SwitchRole,
    SwitchSetupEntry,
    validate_switch_setup,
)

PLACEHOLDER_REMOVAL_REASON = "Replaced by per-switch setup"

BOARD_SERIAL_CHANGED = "board_serial_changed"
NEW_BOARD = "new_board"
MISSING_BOARD = "missing_board"

DECISION_BOARD_REPLACED = "board_replaced"
DECISION_SWITCH_REPLACED = "switch_replaced"
DECISION_CORRECTION = "correction"


class SwitchSetupError(ValueError):
    """The requested setup cannot be saved; the message is operator-facing."""


@dataclass(frozen=True)
class PlaceholderRecord:
    assignment: AssignmentRecord
    switch_serial: str
    run_numbers: tuple


@dataclass(frozen=True)
class SwitchSetupState:
    unit_id: int
    main_board_serial: str
    front_panel_channel_count: int | None
    entries: tuple
    assignments: tuple
    switch_serials: dict = field(default_factory=dict)
    placeholder: PlaceholderRecord | None = None
    referenced_assignment_ids: frozenset = frozenset()

    @property
    def has_saved_setup(self) -> bool:
        return bool(self.entries)


@dataclass(frozen=True)
class BoardDifference:
    cli_board_number: int
    kind: str
    saved_board_serial: str = ""
    scanned_board_serial: str = ""
    switch_serial: str = ""

    @property
    def address(self) -> str:
        return "b%d" % self.cli_board_number

    def describe(self) -> str:
        if self.kind == BOARD_SERIAL_CHANGED:
            return "%s board serial changed from %s to %s." % (
                self.address,
                self.saved_board_serial or "(none)",
                self.scanned_board_serial,
            )
        if self.kind == NEW_BOARD:
            return "%s (%s) is not in the saved setup." % (
                self.address,
                self.scanned_board_serial,
            )
        return "%s (switch %s) was not found by the scan." % (
            self.address,
            self.switch_serial or "unknown",
        )


def _entry_from_assignment(assignment: AssignmentRecord, switch_serial: str) -> SwitchSetupEntry:
    return SwitchSetupEntry(
        cli_board_number=int(assignment.cli_board_number),
        switch_serial=switch_serial,
        role=SwitchRole(assignment.switch_role),
        board_serial=assignment.board_serial or "",
        board_type=assignment.board_type or "",
        selector_output=assignment.selector_output,
        channel_start=assignment.channel_start,
        channel_end=assignment.channel_end,
        extra_port_count=assignment.extra_port_count,
        board_firmware=(
            dict(assignment.board_firmware) if assignment.board_firmware is not None else None
        ),
    )


def entries_from_scan(
    scan: SwitchBoardScanResult, saved_entries=()
) -> list[SwitchSetupEntry]:
    """One row per scanned board, keeping saved values for boards already set up."""

    inventory = scan.layout.inventory
    if inventory is None:
        raise SwitchSetupError(scan.layout.blocking_message())
    if not inventory.is_multi_board:
        raise SwitchSetupError(
            "This switch reports a single board; Switch Setup is for multi-board units."
        )
    saved = {entry.cli_board_number: entry for entry in saved_entries}
    rows = []
    for board in inventory.boards:
        firmware = scan.firmware.get(board.number)
        firmware_dict = firmware.as_dict() if firmware is not None else None
        role = (
            SwitchRole.MAIN_SELECTOR
            if board.number == MAIN_SELECTOR_BOARD
            else SwitchRole.CHANNEL_SERVING
        )
        prior = saved.get(board.number)
        if prior is not None:
            rows.append(
                replace(
                    prior,
                    role=role,
                    board_serial=board.board_serial,
                    board_type=board.board_type,
                    board_firmware=firmware_dict if firmware_dict is not None else prior.board_firmware,
                )
            )
        else:
            rows.append(
                SwitchSetupEntry(
                    cli_board_number=board.number,
                    switch_serial="",
                    role=role,
                    board_serial=board.board_serial,
                    board_type=board.board_type,
                    board_firmware=firmware_dict,
                )
            )
    return rows


def compare_scan(saved_entries, scan: SwitchBoardScanResult) -> list[BoardDifference]:
    """Differences between a saved setup and a fresh scan, by board address."""

    inventory = scan.layout.inventory
    if inventory is None:
        return []
    scanned = {board.number: board for board in inventory.boards}
    saved = {entry.cli_board_number: entry for entry in saved_entries}
    differences = []
    for number in sorted(set(scanned) | set(saved)):
        board = scanned.get(number)
        entry = saved.get(number)
        if entry is None:
            differences.append(
                BoardDifference(number, NEW_BOARD, scanned_board_serial=board.board_serial)
            )
        elif board is None:
            differences.append(
                BoardDifference(
                    number,
                    MISSING_BOARD,
                    saved_board_serial=entry.board_serial,
                    switch_serial=entry.switch_serial,
                )
            )
        elif entry.board_serial and entry.board_serial != board.board_serial:
            differences.append(
                BoardDifference(
                    number,
                    BOARD_SERIAL_CHANGED,
                    saved_board_serial=entry.board_serial,
                    scanned_board_serial=board.board_serial,
                    switch_serial=entry.switch_serial,
                )
            )
    return differences


class SwitchSetupWorkflow:
    def __init__(self, repositories, clock=utc_now):
        self.repositories = repositories
        self._clock = clock

    def load(self, unit_id: int) -> SwitchSetupState:
        repos = self.repositories
        unit = repos.get_unit(unit_id)
        if unit is None:
            raise SwitchSetupError("The unit was not found.")
        active = repos.active_for_unit(unit.unit_id)
        serials = {}
        for assignment in active:
            switch = repos.get_switch(assignment.switch_id)
            serials[assignment.assignment_id] = switch.switch_serial if switch else ""
        placeholder = None
        entries = []
        for assignment in active:
            if assignment.switch_role == SWITCH_ROLE_SINGLE:
                runs = repos.list_for_assignment(assignment.assignment_id)
                placeholder = PlaceholderRecord(
                    assignment,
                    serials[assignment.assignment_id],
                    tuple(run.run_number for run in runs),
                )
            else:
                entries.append(
                    _entry_from_assignment(assignment, serials[assignment.assignment_id])
                )
        referenced = frozenset()
        runs = repos.list_for_unit(unit.unit_id)
        if runs and entries:
            referenced = frozenset(
                item.assignment_id
                for item in repos.run_switches_for_runs(tuple(run.run_id for run in runs))
            )
        return SwitchSetupState(
            unit_id=unit.unit_id,
            main_board_serial=unit.main_board_serial,
            front_panel_channel_count=unit.front_panel_channel_count,
            entries=tuple(sorted(entries, key=lambda entry: entry.cli_board_number)),
            assignments=tuple(active),
            switch_serials=serials,
            placeholder=placeholder,
            referenced_assignment_ids=referenced,
        )

    def copy_layout_from(self, main_board_serial: str) -> list[SwitchSetupEntry]:
        """Another unit's ranges, outputs and extra counts, without serials."""

        repos = self.repositories
        unit = repos.get_by_main_board_serial(main_board_serial)
        if unit is None:
            raise SwitchSetupError("Unit %s was not found." % str(main_board_serial).strip())
        rows = [
            assignment
            for assignment in repos.active_for_unit(unit.unit_id)
            if assignment.switch_role != SWITCH_ROLE_SINGLE
        ]
        if not rows:
            raise SwitchSetupError("Unit %s has no saved switch setup." % unit.main_board_serial)
        return [
            replace(_entry_from_assignment(item, ""), board_serial="", board_type="", board_firmware=None)
            for item in sorted(rows, key=lambda item: item.cli_board_number)
        ]

    def build_change(
        self,
        state: SwitchSetupState,
        entries,
        operator: str,
        *,
        reason: str = "",
        board_decisions: dict | None = None,
        attestations: dict | None = None,
        changed_at_utc: datetime | None = None,
    ) -> SwitchSetupChangeSpec | None:
        """Translate edited rows into one setup change, or None if nothing changed.

        ``board_decisions`` maps a board number with a changed board serial to
        board_replaced/switch_replaced/correction. ``attestations`` maps a
        channel-serving board number to the operator's attestation reason.
        """

        rows = sorted(entries, key=lambda entry: entry.cli_board_number)
        issues = validate_switch_setup(rows, state.front_panel_channel_count)
        if issues:
            raise SwitchSetupError("\n".join(issue.message for issue in issues))
        decisions = dict(board_decisions or {})
        attest = {int(key): str(value or "").strip() for key, value in (attestations or {}).items()}
        reason = str(reason or "").strip()
        repos = self.repositories
        changed_at = changed_at_utc or self._clock()

        for row in rows:
            other = repos.get_by_serial(row.switch_serial)
            if other is None:
                continue
            owner = repos.get_active_for_switch(other.switch_id)
            if owner is not None and owner.unit_id != state.unit_id:
                raise SwitchSetupError(
                    "Switch %s is installed in another unit. Remove it there first."
                    % row.switch_serial
                )

        by_serial = {}
        for assignment in state.assignments:
            if assignment.switch_role == SWITCH_ROLE_SINGLE:
                continue
            serial = state.switch_serials.get(assignment.assignment_id, "")
            by_serial[serial.upper()] = assignment

        removals, corrections, installs = [], [], []
        matched = set()
        for row in rows:
            current = by_serial.get(row.switch_serial.upper())
            if current is not None and current.switch_role == row.role.value:
                matched.add(current.assignment_id)
                decision = decisions.get(row.cli_board_number)
                if decision == DECISION_SWITCH_REPLACED:
                    raise SwitchSetupError(
                        "%s was marked as a replaced switch: enter the new switch serial."
                        % row.board_address
                    )
                board_changed = bool(current.board_serial) and (
                    (current.board_serial or "") != row.board_serial
                )
                kind = (
                    CORRECTION_KIND_BOARD_REPLACED
                    if board_changed and decision != DECISION_CORRECTION
                    else CORRECTION_KIND_CORRECTION
                )
                corrections.append(
                    AssignmentCorrectionSpec(
                        assignment_id=current.assignment_id,
                        kind=kind,
                        cli_board_number=row.cli_board_number,
                        board_serial=row.board_serial or None,
                        board_type=row.board_type or None,
                        selector_output=row.selector_output,
                        channel_start=row.channel_start,
                        channel_end=row.channel_end,
                        extra_port_count=row.extra_port_count,
                        board_firmware=row.board_firmware,
                        reason=reason or None,
                    )
                )
                continue
            switch = repos.get_or_create(SwitchSpec(row.switch_serial, None, None))
            installs.append(
                AssignmentSpec(
                    unit_id=state.unit_id,
                    switch_id=switch.switch_id,
                    installed_at_utc=changed_at,
                    installed_by=operator,
                    initial_channel_map=(
                        serving_channel_map(row.channel_start, row.channel_end)
                        if row.role.value == SWITCH_ROLE_CHANNEL_SERVING
                        else {}
                    ),
                    switch_role=row.role.value,
                    channel_start=row.channel_start,
                    channel_end=row.channel_end,
                    selector_output=row.selector_output,
                    extra_port_count=row.extra_port_count,
                    cli_board_number=row.cli_board_number,
                    board_serial=row.board_serial or None,
                    board_type=row.board_type or None,
                    board_firmware=row.board_firmware,
                )
            )
        for assignment in state.assignments:
            if assignment.switch_role == SWITCH_ROLE_SINGLE:
                removals.append(
                    AssignmentRemovalSpec(
                        assignment.assignment_id,
                        PLACEHOLDER_REMOVAL_REASON + (": " + reason if reason else ""),
                    )
                )
            elif assignment.assignment_id not in matched:
                if not reason:
                    raise SwitchSetupError(
                        "Enter a reason: switch %s is being removed or replaced."
                        % state.switch_serials.get(assignment.assignment_id, "")
                    )
                removals.append(AssignmentRemovalSpec(assignment.assignment_id, reason))

        pending_attestations = []
        if attest:
            if state.placeholder is None:
                raise SwitchSetupError("Attestations apply only to a single-record hand-over.")
            serving = {row.cli_board_number: row for row in rows if row.role is SwitchRole.CHANNEL_SERVING}
            for board, text in sorted(attest.items()):
                row = serving.get(board)
                if row is None:
                    raise SwitchSetupError("b%d is not a channel-serving switch." % board)
                if not text:
                    raise SwitchSetupError("Enter the attestation reason for b%d." % board)
                pending_attestations.append(
                    PendingAttestationSpec(
                        state.placeholder.assignment.assignment_id,
                        board,
                        row.channel_start,
                        row.channel_end,
                        text,
                    )
                )

        # Drop corrections that change nothing so an unchanged setup saves nothing.
        current_by_id = {item.assignment_id: item for item in state.assignments}
        corrections = [
            item
            for item in corrections
            if _correction_changes(current_by_id[item.assignment_id], item)
        ]
        for item in corrections:
            if item.assignment_id in state.referenced_assignment_ids and not item.reason:
                raise SwitchSetupError(
                    "Enter a reason: the setup of a switch used by earlier runs is changing."
                )
        if not (removals or corrections or installs):
            return None
        return SwitchSetupChangeSpec(
            unit_id=state.unit_id,
            changed_at_utc=changed_at,
            changed_by=operator,
            removals=tuple(removals),
            corrections=tuple(corrections),
            installs=tuple(installs),
            attestations=tuple(pending_attestations),
        )

    def save(self, state: SwitchSetupState, entries, operator: str, **options) -> SwitchSetupChangeRecord | None:
        change = self.build_change(state, entries, operator, **options)
        if change is None:
            return None
        try:
            return self.repositories.apply_switch_setup(change)
        except ValueError as error:
            raise SwitchSetupError(str(error)) from error


def _correction_changes(current: AssignmentRecord, correction: AssignmentCorrectionSpec) -> bool:
    if any(getattr(current, name) != value for name, value in correction.values().items()):
        return True
    return correction.board_firmware is not None and _firmware_identity(
        correction.board_firmware
    ) != _firmware_identity(current.board_firmware)


def _firmware_identity(firmware) -> dict:
    """Firmware details without the query time, which differs on every scan."""

    return {key: value for key, value in (firmware or {}).items() if key != "queried_at_utc"}


__all__ = [
    "BOARD_SERIAL_CHANGED",
    "DECISION_BOARD_REPLACED",
    "DECISION_CORRECTION",
    "DECISION_SWITCH_REPLACED",
    "MISSING_BOARD",
    "NEW_BOARD",
    "PLACEHOLDER_REMOVAL_REASON",
    "BoardDifference",
    "PlaceholderRecord",
    "SwitchSetupError",
    "SwitchSetupState",
    "SwitchSetupWorkflow",
    "compare_scan",
    "entries_from_scan",
]
