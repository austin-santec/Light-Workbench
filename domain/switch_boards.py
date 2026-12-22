"""OSX-150 CLI board inventory read from the ``boards`` command.

The captured reply (2026-12-21) is one JSON object mapping each board address
to ``"<board serial>, <board type>"``, for example
``{"b0":"12345, OPTx","b1":"10063, MEMSx"}``. Board serials identify the
electronics only; they are never physical optical-switch serials.

Parsing is deliberately strict: any other shape is rejected rather than
guessed, and unknown board types are retained without inferring capabilities.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

BOARDS_COMMAND = "boards"
MEMS_BOARD_TYPE = "MEMSx"
MECHANICAL_BOARD_TYPE = "OPTx"

MULTI_BOARD_CLI_UNSUPPORTED_MESSAGE = (
    "This unit has %d CLI boards (%s). Unprefixed CLI band, firmware and "
    "direct-port commands do not reliably reach one board on multi-board "
    "units, so Light Workbench does not send them. Select the operating band "
    "manually; per-switch band and firmware support requires Switch Setup."
)
BOARD_LAYOUT_UNAVAILABLE_MESSAGE = (
    "The switch's CLI board layout could not be confirmed (%s). Direct "
    "physical-port routing and band changes require a confirmed single-board "
    "layout."
)

_BOARD_ADDRESS = re.compile(r"b(\d{1,3})")
_IGNORED_LINES = {BOARDS_COMMAND, ">", "#", "$"}


class MultiBoardCliUnsupportedError(ValueError):
    """A CLI operation that is only qualified for single-board units."""

    def __init__(self, inventory: "SwitchBoardInventory") -> None:
        self.inventory = inventory
        super().__init__(
            MULTI_BOARD_CLI_UNSUPPORTED_MESSAGE
            % (len(inventory.boards), inventory.summary())
        )


@dataclass(frozen=True)
class SwitchBoard:
    """One CLI-addressable board as reported by ``boards``."""

    number: int
    board_serial: str
    board_type: str

    @property
    def address(self) -> str:
        return "b%d" % self.number

    @property
    def is_mems(self) -> bool:
        """Only MEMSx boards are known to expose mems.band/mems.dband."""
        return self.board_type == MEMS_BOARD_TYPE

    def to_dict(self) -> dict:
        return {
            "board": self.address,
            "board_serial": self.board_serial,
            "board_type": self.board_type,
        }


@dataclass(frozen=True)
class SwitchBoardInventory:
    """Boards in ascending address order plus the original reply text."""

    boards: tuple[SwitchBoard, ...]
    raw_text: str = ""

    @property
    def is_multi_board(self) -> bool:
        return len(self.boards) > 1

    def summary(self) -> str:
        return ", ".join(
            "%s %s" % (board.address, board.board_type) for board in self.boards
        )

    def to_dict(self) -> dict:
        return {
            "board_count": len(self.boards),
            "boards": [board.to_dict() for board in self.boards],
        }


@dataclass(frozen=True)
class SwitchBoardLayoutResult:
    """Non-raising outcome of reading the board layout for a workflow check."""

    inventory: SwitchBoardInventory | None = None
    error: str = ""

    @property
    def confirmed_single_board(self) -> bool:
        return self.inventory is not None and not self.inventory.is_multi_board

    @property
    def is_multi_board(self) -> bool:
        return self.inventory is not None and self.inventory.is_multi_board

    def blocking_message(self) -> str:
        """Explain why direct CLI routing is not permitted, or return ''."""
        if self.inventory is None:
            return BOARD_LAYOUT_UNAVAILABLE_MESSAGE % (self.error or "no reply")
        if self.inventory.is_multi_board:
            return MultiBoardCliUnsupportedError(self.inventory).args[0]
        return ""


@dataclass(frozen=True)
class SwitchBoardScanResult:
    """Fresh board layout plus per-board fw for a Switch Setup scan.

    Firmware is read only from MEMSx boards: the captured ``b<N> fw`` replies
    come from MEMSx boards, and no OPTx board reply has been captured.
    """

    layout: SwitchBoardLayoutResult
    firmware: Mapping = field(default_factory=dict)
    firmware_errors: Mapping = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "firmware", MappingProxyType(dict(self.firmware)))
        object.__setattr__(
            self, "firmware_errors", MappingProxyType(dict(self.firmware_errors))
        )


def board_firmware_command(board_number: int) -> str:
    """The captured board-prefixed fw query for a board from the latest scan."""
    number = int(board_number)
    if number < 0 or number > 999:
        raise ValueError("Invalid board number.")
    return "b%d fw" % number


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate board %s in boards reply." % key)
        result[key] = value
    return result


def parse_switch_boards(text: str) -> SwitchBoardInventory:
    """Parse one ``boards`` reply, raising ValueError for any other shape."""

    lines = [line.strip() for line in str(text).splitlines() if line.strip()]
    lines = [line for line in lines if line not in _IGNORED_LINES]
    if len(lines) != 1:
        raise ValueError("Unrecognized boards response: %s" % text)
    try:
        payload = json.loads(lines[0], object_pairs_hook=_reject_duplicate_keys)
    except json.JSONDecodeError as error:
        raise ValueError("Unrecognized boards response: %s" % text) from error
    if not isinstance(payload, dict) or not payload:
        raise ValueError("Unrecognized boards response: %s" % text)

    boards = []
    for address, value in payload.items():
        match = _BOARD_ADDRESS.fullmatch(str(address))
        if match is None or not isinstance(value, str) or "," not in value:
            raise ValueError("Unrecognized boards entry %r: %r" % (address, value))
        board_serial, board_type = (part.strip() for part in value.split(",", 1))
        if not board_serial or not board_type:
            raise ValueError("Unrecognized boards entry %r: %r" % (address, value))
        boards.append(SwitchBoard(int(match.group(1)), board_serial, board_type))
    boards.sort(key=lambda board: board.number)
    if len({board.number for board in boards}) != len(boards):
        raise ValueError("Duplicate board address in boards reply: %s" % text)
    return SwitchBoardInventory(tuple(boards), str(text))


__all__ = [
    "BOARDS_COMMAND",
    "BOARD_LAYOUT_UNAVAILABLE_MESSAGE",
    "MECHANICAL_BOARD_TYPE",
    "MEMS_BOARD_TYPE",
    "MULTI_BOARD_CLI_UNSUPPORTED_MESSAGE",
    "MultiBoardCliUnsupportedError",
    "SwitchBoard",
    "SwitchBoardInventory",
    "SwitchBoardLayoutResult",
    "SwitchBoardScanResult",
    "board_firmware_command",
    "parse_switch_boards",
]
