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

from dataclasses import dataclass, field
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
    # Replaced channels only: customer channel -> (current local, baseline local).
    local_routes: Mapping[int, tuple] = field(default_factory=dict)
    # Readings known (from loaded history) to predate a channel's replacement.
    stale_measurement_ids: frozenset = frozenset()

    def allows(self, run_id, record) -> bool:
        port = getattr(record, "physical_port", None)
        if port is None:
            port = getattr(record, "logical_channel", None)
        if port is None:
            port = getattr(record, "channel", None)
        if port is None or int(port) not in self.ports_by_run.get(run_id, frozenset()):
            return False
        return not self.predates_replacement(record, int(port))

    def predates_replacement(self, record, channel: int) -> bool:
        """A reading taken through a local port the channel no longer uses."""

        route = self.local_routes.get(int(channel))
        if route is None:
            return False
        if hasattr(record, "local_port"):
            local = record.local_port
            return int(route[1] if local is None else local) != int(route[0])
        identity = getattr(record, "measurement_id", None)
        return identity is not None and int(identity) in self.stale_measurement_ids

    def local_port_for(self, channel: int, baseline: int) -> int:
        """Local port a regular reading of *channel* goes through now (D16)."""

        route = self.local_routes.get(int(channel))
        return int(baseline) if route is None else int(route[0])

    def eligible_run_ids(self) -> frozenset:
        return frozenset(run_id for run_id, ports in self.ports_by_run.items() if ports)


def build_multi_switch_eligibility(
    target_run_switches: Sequence,
    runs: Sequence,
    run_switches_by_run: Mapping[int, Sequence],
    main_assignment,
    attestations: Sequence = (),
    active_assignments=None,
    local_routes: Mapping | None = None,
    histories: Mapping | None = None,
) -> MultiSwitchEligibility:
    references = channel_references(target_run_switches, active_assignments)
    eligibility = MultiSwitchEligibility(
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
        dict(local_routes or {}),
    )
    if not eligibility.local_routes or not histories:
        return eligibility
    stale = frozenset(
        int(record.measurement_id)
        for rows in histories.values()
        for record in rows
        if record.logical_channel is not None
        and eligibility.predates_replacement(record, int(record.logical_channel))
    )
    from dataclasses import replace as replace_record

    return replace_record(eligibility, stale_measurement_ids=stale)


def replaced_local_routes(routings_by_serving_assignment: Mapping) -> dict:
    """Customer channel -> (current local, baseline local) for replaced channels.

    Takes each active channel-serving assignment's routing snapshot (its
    channel map is customer channel -> local port, D19).
    """

    routes = {}
    for routing in routings_by_serving_assignment.values():
        for item in routing.channel_map:
            if int(item.effective_physical_port) != int(item.initial_physical_port):
                routes[int(item.logical_channel)] = (
                    int(item.effective_physical_port),
                    int(item.initial_physical_port),
                )
    return routes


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


# -- per-switch replacement analysis (Stage 3b, D17-D19) ----------------------

SWITCH_DESIGNATED_SPARE_COUNT = 1  # user decision D18: one per switch


class _PrefilteredRuns:
    """Run-level gate for a per-switch projection whose rows are already scoped."""

    def __init__(self, run_ids):
        self._run_ids = frozenset(run_ids)

    def eligible_run_ids(self):
        return self._run_ids

    def allows(self, _run_id, _record) -> bool:
        return True

    def allows_extra(self, _run_id, _record) -> bool:
        return True


def switch_local_measurements(
    serving_switch,
    runs,
    measurements_by_run,
    run_switches_by_run,
    eligibility,
):
    """One switch's readings re-indexed to its local space.

    Customer readings become ``logical_channel = channel - start + 1`` with
    ``physical_port`` = the local port actually measured (``local_port``, or
    the baseline for placeholder-era rows); extras of the same switch keep
    their local port. Only eligible customer readings are kept (section 10).
    """

    from dataclasses import replace as replace_record

    from domain.database_records import (
        MEASUREMENT_ROLE_EXTRA_CANDIDATE,
        MEASUREMENT_ROLE_LOGICAL_CHANNEL,
    )

    start, end = int(serving_switch.channel_start), int(serving_switch.channel_end)
    assignment_id = int(serving_switch.assignment_id)
    result = {}
    for run in runs:
        switch_ids = {
            int(item.run_switch_id)
            for item in run_switches_by_run.get(run.run_id, ())
            if int(item.assignment_id) == assignment_id
        }
        rows = []
        for record in measurements_by_run.get(run.run_id, ()):
            if record.measurement_role == MEASUREMENT_ROLE_LOGICAL_CHANNEL:
                channel = int(record.logical_channel)
                if not start <= channel <= end:
                    continue
                if not eligibility.allows(run.run_id, record):
                    continue
                local = (
                    int(record.local_port)
                    if record.local_port is not None
                    else channel - start + 1
                )
                rows.append(
                    replace_record(
                        record, logical_channel=channel - start + 1, physical_port=local
                    )
                )
            elif (
                record.measurement_role == MEASUREMENT_ROLE_EXTRA_CANDIDATE
                and record.run_switch_id is not None
                and int(record.run_switch_id) in switch_ids
            ):
                rows.append(record)
        if rows:
            result[run.run_id] = tuple(rows)
    return result


def build_switch_projection(
    context_run,
    serving_switch,
    runs,
    measurements_by_run,
    run_switches_by_run,
    eligibility,
    routing,
    profile,
):
    """Replacement analysis for one channel-serving switch, in local ports.

    Logical channels in the result are local (1..customer count); add
    ``channel_start - 1`` for the customer channel. Candidates are that
    switch's own extras only (D17); one designated spare (D18).
    """

    from dataclasses import replace as replace_record

    from domain.effective_replacement_analysis import build_effective_replacement_projection

    start = int(serving_switch.channel_start)
    count = int(serving_switch.channel_end) - start + 1
    local = switch_local_measurements(
        serving_switch, runs, measurements_by_run, run_switches_by_run, eligibility
    )
    local_context = replace_record(context_run, front_panel_channel_count=count)
    replacements = tuple(
        replace_record(
            row,
            assignment_id=context_run.assignment_id,
            logical_channel=int(row.logical_channel) - start + 1,
        )
        for row in routing.replacement_history
    )
    # Baseline map plus the replacements visible to the context run, as the
    # single-switch projection does (later activity must not leak backwards).
    return build_effective_replacement_projection(
        context_run=local_context,
        # Every run is seen in this switch's local space (its customer count).
        runs=tuple(
            replace_record(run, front_panel_channel_count=count)
            for run in runs
            if run.run_id in local or run.run_id == context_run.run_id
        ),
        measurements_by_run=local,
        effective_channel_map=(
            {
                int(item.logical_channel) - start + 1: int(item.initial_physical_port)
                for item in routing.channel_map
            }
            # Switches installed before 3b have no stored map: local = baseline.
            or {local_channel: local_channel for local_channel in range(1, count + 1)}
        ),
        replacements=replacements,
        active_spares=routing.active_spares,
        spare_event_ids=tuple(event.spare_event_id for event in routing.spare_history),
        profile=profile,
        bottom_spare_count=SWITCH_DESIGNATED_SPARE_COUNT,
        multi_switch=_PrefilteredRuns(set(local) | {context_run.run_id}),
    )


__all__ = [
    "SWITCH_DESIGNATED_SPARE_COUNT",
    "build_switch_projection",
    "switch_local_measurements",
    "SwitchExtraTarget",
    "switch_extra_targets",
    "ChannelReference",
    "MultiSwitchEligibility",
    "build_multi_switch_eligibility",
    "replaced_local_routes",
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
