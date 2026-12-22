"""Run-start rules for multi-board OSX-150 units (per-switch bands, snapshots).

Band rules per channel-serving MEMSx switch (proposal section 8):

* ``current_and_default`` -> the current band is used and can be re-read
  before each save (``cli_readback``);
* ``default_only`` -> the operator confirms the boot default
  (``operator_confirmed_boot``); no save-time readback;
* unavailable (timeout, malformed reply, non-MEMSx board) -> never assumed
  default-only; the operator selects the band (``manual_selection``).

The main selector has no band. Switches may differ; the run summary is the
common band or ``Mixed``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable, Mapping, Sequence

from domain.database_records import (
    MIXED_OPERATING_BAND,
    SWITCH_ROLE_CHANNEL_SERVING,
    SWITCH_ROLE_MAIN_SELECTOR,
    RunSwitchSpec,
)
from domain.switch_band import SwitchBandState, band_name

SOURCE_CLI_READBACK = "cli_readback"
SOURCE_CONFIRMED_BOOT = "operator_confirmed_boot"
SOURCE_MANUAL = "manual_selection"


@dataclass(frozen=True)
class SwitchBandReading:
    """Outcome of reading one board's band registers."""

    cli_board_number: int
    state: SwitchBandState | None = None
    error: str = ""

    @property
    def needs_confirmation(self) -> bool:
        return self.state is not None and self.state.capability == "default_only"

    @property
    def unavailable(self) -> bool:
        return self.state is None

    @property
    def detected_band(self) -> str | None:
        if self.state is None:
            return None
        if self.state.capability == "default_only":
            return band_name(self.state.default_band)
        return band_name(self.state.current_band)

    def describe(self) -> str:
        if self.state is None:
            return "unavailable (%s)" % (self.error or "no reply")
        if self.state.capability == "default_only":
            return "boot default %s (current band not readable)" % band_name(
                self.state.default_band
            )
        text = "current %s" % band_name(self.state.current_band)
        if self.state.current_band != self.state.default_band:
            text += ", boot default %s" % band_name(self.state.default_band)
        return text


@dataclass(frozen=True)
class SwitchBandExpectation:
    """Save-time check: the band a switch with current readback must still report."""

    cli_board_number: int
    channel_start: int
    channel_end: int
    band: str

    def serves(self, physical_port: int) -> bool:
        return self.channel_start <= int(physical_port) <= self.channel_end


def boards_for_channels(assignments, channels: Iterable[int] | None) -> list[int]:
    """Channel-serving boards whose ranges hold the planned channels (all if None)."""

    serving = [item for item in assignments if item.switch_role == SWITCH_ROLE_CHANNEL_SERVING]
    if channels is None:
        return sorted(int(item.cli_board_number) for item in serving)
    wanted = {int(channel) for channel in channels}
    return sorted(
        int(item.cli_board_number)
        for item in serving
        if any(item.serves(channel) for channel in wanted)
    )


def resolve_switch_band(
    reading: SwitchBandReading | None,
    *,
    confirmed: bool,
    manual_band: str | None,
) -> tuple[str, str] | None:
    """Return (run_band, source) for one switch, or None if it is not settled."""

    if reading is not None and reading.state is not None:
        if reading.state.capability == "current_and_default":
            return reading.detected_band, SOURCE_CLI_READBACK
        if confirmed:
            return reading.detected_band, SOURCE_CONFIRMED_BOOT
        return None
    if manual_band:
        return manual_band, SOURCE_MANUAL
    return None


def build_run_switch_specs(
    assignments,
    switch_serials: Mapping[int, str],
    bands: Mapping[int, tuple],
    readings: Mapping[int, SwitchBandReading],
    operator: str,
    checked_at_utc: datetime | None = None,
) -> tuple[RunSwitchSpec, ...]:
    """Snapshot every active switch; ``bands`` maps board -> (run_band, source).

    Switches not serving the planned channels still get a snapshot (with no
    band) so the run records the full installed topology.
    """

    checked = (checked_at_utc or datetime.now(timezone.utc)).isoformat()
    result = []
    for item in assignments:
        board = int(item.cli_board_number)
        firmware = dict(item.board_firmware) if item.board_firmware is not None else None
        serial = switch_serials[item.assignment_id]
        if item.switch_role == SWITCH_ROLE_MAIN_SELECTOR:
            result.append(
                RunSwitchSpec(
                    assignment_id=item.assignment_id,
                    switch_role=item.switch_role,
                    switch_serial=serial,
                    cli_board_number=board,
                    board_serial=item.board_serial,
                    board_type=item.board_type,
                    firmware=firmware,
                )
            )
            continue
        run_band, source = bands.get(board, (None, None))
        evidence = None
        if run_band is not None:
            reading = readings.get(board)
            evidence = {
                "source": source,
                "run_band": run_band,
                "checked_at_utc": checked,
                "confirmed_by": operator,
                "board": "b%d" % board,
            }
            if reading is not None and reading.state is not None:
                evidence.update(
                    reading.state.snapshot(source, run_band, operator)
                )
                evidence["board"] = "b%d" % board
            elif reading is not None and reading.error:
                evidence["detection_error"] = reading.error[:500]
        result.append(
            RunSwitchSpec(
                assignment_id=item.assignment_id,
                switch_role=item.switch_role,
                switch_serial=serial,
                cli_board_number=board,
                board_serial=item.board_serial,
                board_type=item.board_type,
                selector_output=item.selector_output,
                channel_start=item.channel_start,
                channel_end=item.channel_end,
                extra_port_count=item.extra_port_count,
                run_band=run_band,
                band_evidence=evidence,
                firmware=firmware,
            )
        )
    return tuple(result)


def run_band_summary(run_switches: Sequence) -> str:
    """The common band of the banded switches, or ``Mixed``."""

    bands = {item.run_band for item in run_switches if item.run_band is not None}
    if len(bands) == 1:
        return next(iter(bands))
    if not bands:
        raise ValueError("No switch band was recorded for this run.")
    return MIXED_OPERATING_BAND


def band_expectations(run_switches: Sequence) -> tuple[SwitchBandExpectation, ...]:
    """Save-time checks for switches whose current band can be read back."""

    result = []
    for item in run_switches:
        evidence = item.band_evidence or {}
        if item.run_band is not None and evidence.get("source") == SOURCE_CLI_READBACK:
            result.append(
                SwitchBandExpectation(
                    int(item.cli_board_number),
                    int(item.channel_start),
                    int(item.channel_end),
                    item.run_band,
                )
            )
    return tuple(result)


def continuation_conflicts(previous_run_switches: Sequence, assignments, bands: Mapping[int, tuple]) -> list[str]:
    """Reasons a run cannot be continued with the present setup and bands."""

    reasons = []
    previous = {int(item.assignment_id): item for item in previous_run_switches}
    current = {int(item.assignment_id) for item in assignments}
    if set(previous) != current:
        reasons.append("The switch setup changed since this run started.")
        return reasons
    for item in previous_run_switches:
        if item.run_band is None:
            continue
        band, _source = bands.get(int(item.cli_board_number), (None, None))
        if band is not None and band != item.run_band:
            reasons.append(
                "b%d is in %s; this run recorded %s on that switch."
                % (item.cli_board_number, band, item.run_band)
            )
    return reasons


def run_switch_for_port(run_switches: Sequence, physical_port: int):
    """The channel-serving snapshot that serves a global port, or None."""

    for item in run_switches:
        if item.switch_role == SWITCH_ROLE_CHANNEL_SERVING and item.serves(physical_port):
            return item
    return None


# -- per-channel eligibility (proposal section 10) ---------------------------


@dataclass(frozen=True)
class ChannelReference:
    """The switch and band that a channel must have been measured under."""

    assignment_id: int
    band: str


def channel_references(target_run_switches: Sequence, active_assignments=None) -> dict:
    """Global channel -> ChannelReference from the reference run's snapshots.

    With ``active_assignments`` a channel whose serving switch was replaced
    after the reference run is dropped: no run measured the switch now there.
    """

    active_by_board = None
    if active_assignments is not None:
        active_by_board = {
            int(item.cli_board_number): int(item.assignment_id)
            for item in active_assignments
            if item.switch_role == SWITCH_ROLE_CHANNEL_SERVING
        }
    result = {}
    for item in target_run_switches:
        if item.switch_role != SWITCH_ROLE_CHANNEL_SERVING or item.run_band is None:
            continue
        if active_by_board is not None and active_by_board.get(
            int(item.cli_board_number)
        ) != int(item.assignment_id):
            continue
        for channel in range(int(item.channel_start), int(item.channel_end) + 1):
            result[channel] = ChannelReference(int(item.assignment_id), item.run_band)
    return result


def eligible_ports(
    candidate_run,
    candidate_run_switches: Sequence,
    references: Mapping[int, ChannelReference],
    main_assignment,
    attestations: Sequence = (),
) -> frozenset:
    """Global channels of *candidate_run* that count for the current hardware.

    * A multi-switch run counts on a channel if it shares the main selector
      assignment and the switch serving that channel had the same assignment
      and band.
    * A run without switch snapshots (placeholder era) counts only on channels
      an attestation covers, for the assignment now serving them, in that run's
      band, and only while the main selector installed at the attestation is
      still installed (D10, D11).
    """

    if candidate_run_switches:
        if int(candidate_run.assignment_id) != int(main_assignment.assignment_id):
            return frozenset()
        ports = set()
        for item in candidate_run_switches:
            if item.switch_role != SWITCH_ROLE_CHANNEL_SERVING or item.run_band is None:
                continue
            for channel in range(int(item.channel_start), int(item.channel_end) + 1):
                reference = references.get(channel)
                if (
                    reference is not None
                    and reference.assignment_id == int(item.assignment_id)
                    and reference.band == item.run_band
                ):
                    ports.add(channel)
        return frozenset(ports)
    ports = set()
    band = candidate_run.operating_band
    for attestation in attestations:
        if int(attestation.placeholder_assignment_id) != int(candidate_run.assignment_id):
            continue
        if main_assignment.installed_at_utc > attestation.attested_at_utc:
            continue  # main selector replaced since the attestation
        for channel in range(int(attestation.channel_start), int(attestation.channel_end) + 1):
            reference = references.get(channel)
            if (
                reference is not None
                and reference.assignment_id == int(attestation.attested_assignment_id)
                and reference.band == band
            ):
                ports.add(channel)
    return frozenset(ports)


@dataclass(frozen=True)
class MultiSwitchEligibility:
    """Which channels of each run count for the unit's current switches."""

    references: Mapping[int, ChannelReference]
    ports_by_run: Mapping[int, frozenset]

    def allows(self, run_id, record) -> bool:
        port = getattr(record, "physical_port", None)
        if port is None:
            port = getattr(record, "logical_channel", None)
        if port is None:
            port = getattr(record, "channel", None)
        return port is not None and int(port) in self.ports_by_run.get(run_id, frozenset())

    def eligible_run_ids(self) -> frozenset:
        return frozenset(run_id for run_id, ports in self.ports_by_run.items() if ports)


def build_multi_switch_eligibility(
    target_run_switches: Sequence,
    runs: Sequence,
    run_switches_by_run: Mapping[int, Sequence],
    main_assignment,
    attestations: Sequence = (),
    active_assignments=None,
) -> MultiSwitchEligibility:
    references = channel_references(target_run_switches, active_assignments)
    return MultiSwitchEligibility(
        references,
        {
            run.run_id: eligible_ports(
                run,
                run_switches_by_run.get(run.run_id, ()),
                references,
                main_assignment,
                attestations,
            )
            for run in runs
        },
    )


# -- multi-board extra-port targets (proposal section 9) -----------------------


@dataclass(frozen=True)
class SwitchExtraTarget:
    """One channel-serving switch whose extra ports an extras-only run probes."""

    run_switch_id: int
    cli_board_number: int
    selector_output: int
    customer_count: int
    known_extra_count: int | None = None

    @property
    def label(self) -> str:
        return "b%d" % self.cli_board_number

    def first_local_port(self, existing_local_ports=()) -> int:
        """First unprobed local port above the customer range."""
        existing = {int(port) for port in existing_local_ports}
        port = self.customer_count + 1
        while port in existing:
            port += 1
        return port

    def check_local_port(self, local_port: int, ceiling: int) -> None:
        port = int(local_port)
        if port <= self.customer_count:
            raise ValueError(
                "Local port %d is a customer channel of %s; only extra ports are routed."
                % (port, self.label)
            )
        if port > int(ceiling):
            raise ValueError("Local port %d exceeds the extra-port safety limit %d." % (port, ceiling))


def switch_extra_targets(run_switches: Sequence, boards: Iterable[int] | None = None):
    """Targets for the selected channel-serving switches of a run (all if None)."""

    wanted = None if boards is None else {int(board) for board in boards}
    result = []
    for item in run_switches:
        if item.switch_role != SWITCH_ROLE_CHANNEL_SERVING:
            continue
        if wanted is not None and int(item.cli_board_number) not in wanted:
            continue
        result.append(
            SwitchExtraTarget(
                int(item.run_switch_id),
                int(item.cli_board_number),
                int(item.selector_output),
                int(item.channel_end) - int(item.channel_start) + 1,
                item.extra_port_count,
            )
        )
    return tuple(sorted(result, key=lambda target: target.cli_board_number))


__all__ = [
    "SwitchExtraTarget",
    "switch_extra_targets",
    "ChannelReference",
    "MultiSwitchEligibility",
    "build_multi_switch_eligibility",
    "channel_references",
    "eligible_ports",
    "SOURCE_CLI_READBACK",
    "SOURCE_CONFIRMED_BOOT",
    "SOURCE_MANUAL",
    "SwitchBandExpectation",
    "SwitchBandReading",
    "band_expectations",
    "boards_for_channels",
    "build_run_switch_specs",
    "continuation_conflicts",
    "resolve_switch_band",
    "run_band_summary",
    "run_switch_for_port",
]
