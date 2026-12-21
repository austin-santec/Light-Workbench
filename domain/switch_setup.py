"""Per-switch setup of a multi-board OSX-150 unit.

A multi-board unit has one main selector at CLI board b0 that every optical
path passes through, and channel-serving switches at b1..bN. Each serves one
contiguous customer-channel range, behind one main-selector output. Within a
channel-serving switch, local channel ``k`` is customer channel
``channel_start + k - 1``; local ports above the range are extra ports.

Board serials identify the electronics only (boards are replaceable). The
physical switch serial is always operator entered.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Sequence


class SwitchRole(str, Enum):
    SINGLE = "single"
    MAIN_SELECTOR = "main_selector"
    CHANNEL_SERVING = "channel_serving"

    @property
    def label(self) -> str:
        return {
            SwitchRole.SINGLE: "Single switch",
            SwitchRole.MAIN_SELECTOR: "Main selector",
            SwitchRole.CHANNEL_SERVING: "Channel-serving",
        }[self]


MAIN_SELECTOR_BOARD = 0
PRIMARY_ROLES = frozenset({SwitchRole.SINGLE, SwitchRole.MAIN_SELECTOR})


@dataclass(frozen=True)
class SwitchSetupEntry:
    """One included board/switch row of a multi-board setup."""

    cli_board_number: int
    switch_serial: str
    role: SwitchRole
    board_serial: str = ""
    board_type: str = ""
    selector_output: int | None = None
    channel_start: int | None = None
    channel_end: int | None = None
    extra_port_count: int | None = None
    board_firmware: dict | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "role", SwitchRole(self.role))
        object.__setattr__(self, "switch_serial", str(self.switch_serial or "").strip())
        object.__setattr__(self, "board_serial", str(self.board_serial or "").strip())
        object.__setattr__(self, "board_type", str(self.board_type or "").strip())

    @property
    def board_address(self) -> str:
        return "b%d" % int(self.cli_board_number)

    @property
    def customer_channel_count(self) -> int:
        if self.channel_start is None or self.channel_end is None:
            return 0
        return int(self.channel_end) - int(self.channel_start) + 1

    def serves(self, customer_channel: int) -> bool:
        return (
            self.role is SwitchRole.CHANNEL_SERVING
            and self.channel_start is not None
            and self.channel_end is not None
            and int(self.channel_start) <= int(customer_channel) <= int(self.channel_end)
        )

    def local_port_for(self, customer_channel: int) -> int:
        if not self.serves(customer_channel):
            raise ValueError(
                "%s does not serve customer channel %d"
                % (self.board_address, int(customer_channel))
            )
        return int(customer_channel) - int(self.channel_start) + 1


@dataclass(frozen=True)
class SwitchSetupIssue:
    code: str
    message: str


def apply_equal_layout(
    entries: Sequence[SwitchSetupEntry],
    channels_per_switch: int,
) -> list[SwitchSetupEntry]:
    """Fill ranges and selector outputs across channel-serving rows in order."""

    from dataclasses import replace

    if int(channels_per_switch) <= 0:
        raise ValueError("Channels per switch must be positive.")
    result = []
    next_start = 1
    output = 1
    for entry in entries:
        if entry.role is not SwitchRole.CHANNEL_SERVING:
            result.append(entry)
            continue
        result.append(
            replace(
                entry,
                channel_start=next_start,
                channel_end=next_start + int(channels_per_switch) - 1,
                selector_output=output,
            )
        )
        next_start += int(channels_per_switch)
        output += 1
    return result


def validate_switch_setup(
    entries: Iterable[SwitchSetupEntry],
    front_panel_channel_count: int | None,
) -> list[SwitchSetupIssue]:
    """Return every problem preventing the setup from being saved."""

    rows = list(entries)
    issues: list[SwitchSetupIssue] = []

    def add(code: str, message: str) -> None:
        issues.append(SwitchSetupIssue(code, message))

    mains = [row for row in rows if row.role is SwitchRole.MAIN_SELECTOR]
    serving = [row for row in rows if row.role is SwitchRole.CHANNEL_SERVING]
    if any(row.role is SwitchRole.SINGLE for row in rows):
        add("single_role", "A multi-board setup cannot contain a single-switch row.")
    if len(mains) != 1 or mains[0].cli_board_number != MAIN_SELECTOR_BOARD:
        add("main_selector", "Board b0 must be the one main selector.")
    for row in rows:
        if row.role is SwitchRole.MAIN_SELECTOR and row.cli_board_number != MAIN_SELECTOR_BOARD:
            add("main_selector", "Only b0 can be the main selector.")
        if row.role is SwitchRole.CHANNEL_SERVING and row.cli_board_number == MAIN_SELECTOR_BOARD:
            add("main_selector", "b0 cannot serve customer channels.")
    if not serving:
        add("no_channel_serving", "At least one channel-serving switch is required.")

    for row in rows:
        if not row.switch_serial:
            add("missing_serial", "%s needs a physical switch serial." % row.board_address)
    serials = [row.switch_serial.upper() for row in rows if row.switch_serial]
    if len(serials) != len(set(serials)):
        add("duplicate_serial", "Each physical switch serial can appear only once.")
    boards = [row.cli_board_number for row in rows]
    if len(boards) != len(set(boards)):
        add("duplicate_board", "Each board can appear only once.")

    outputs = []
    for row in serving:
        if row.selector_output is None or int(row.selector_output) <= 0:
            add("missing_output", "%s needs a main-selector output." % row.board_address)
        else:
            outputs.append(int(row.selector_output))
        if row.channel_start is None or row.channel_end is None:
            add("missing_range", "%s needs a customer-channel range." % row.board_address)
        elif int(row.channel_start) <= 0 or int(row.channel_end) < int(row.channel_start):
            add("invalid_range", "%s has an invalid channel range." % row.board_address)
        if row.extra_port_count is not None and int(row.extra_port_count) < 0:
            add("invalid_extra", "%s extra channels cannot be negative." % row.board_address)
    if len(outputs) != len(set(outputs)):
        add("duplicate_output", "Each main-selector output can feed only one switch.")

    if front_panel_channel_count is None:
        add("missing_count", "The front-panel channel count is unknown.")
    elif not any(issue.code in {"missing_range", "invalid_range"} for issue in issues):
        covered: dict[int, str] = {}
        for row in serving:
            for channel in range(int(row.channel_start), int(row.channel_end) + 1):
                if channel in covered:
                    add(
                        "overlap",
                        "Channel %d is assigned to both %s and %s."
                        % (channel, covered[channel], row.board_address),
                    )
                    break
                covered[channel] = row.board_address
        expected = set(range(1, int(front_panel_channel_count) + 1))
        missing = sorted(expected - set(covered))
        outside = sorted(set(covered) - expected)
        if missing:
            add(
                "gap",
                "Customer channels not covered: %s" % _ranges_text(missing),
            )
        if outside:
            add(
                "outside",
                "Channels beyond the %d front-panel channels: %s"
                % (int(front_panel_channel_count), _ranges_text(outside)),
            )
    return issues


def serving_entry(
    entries: Iterable[SwitchSetupEntry], customer_channel: int
) -> SwitchSetupEntry | None:
    for entry in entries:
        if entry.serves(customer_channel):
            return entry
    return None


def _ranges_text(values: Sequence[int]) -> str:
    parts = []
    start = previous = None
    for value in values:
        if start is None:
            start = previous = value
        elif value == previous + 1:
            previous = value
        else:
            parts.append(str(start) if start == previous else "%d-%d" % (start, previous))
            start = previous = value
    if start is not None:
        parts.append(str(start) if start == previous else "%d-%d" % (start, previous))
    return ", ".join(parts)


__all__ = [
    "MAIN_SELECTOR_BOARD",
    "PRIMARY_ROLES",
    "SwitchRole",
    "SwitchSetupEntry",
    "SwitchSetupIssue",
    "apply_equal_layout",
    "serving_entry",
    "validate_switch_setup",
]
