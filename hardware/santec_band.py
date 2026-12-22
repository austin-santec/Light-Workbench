"""Allowlisted band commands and captured text-plus-status CLI replies.

Register values are textual; the observed trailing 03 <status:2 bytes> 04 frame
is separate protocol data. Unknown binary payloads are never decoded as bands.
"""

import re

from domain.switch_band import SwitchBandState, band_name
from hardware.santec_cli_transport import SantecCliTransport


class UnsupportedBandRegister(ValueError):
    pass


class SantecBandClient(SantecCliTransport):
    response_event = "switch_cli_band_response"

    def read(self, address: str, register: str, board_number: int | None = None) -> int:
        """Read a band register, unprefixed or from one board (``b<N> readreg ...``).

        Board-prefixed reads match the 2026-12-21 capture (``b1 readreg
        mems.band`` / ``mems.dband``). Board-prefixed writes are not captured
        and are not offered here.
        """
        if register not in ("mems.band", "mems.dband"):
            raise ValueError("Unsupported band register.")
        command = "readreg " + register
        if board_number is not None:
            number = int(board_number)
            if number < 0 or number > 999:
                raise ValueError("Invalid board number.")
            command = "b%d %s" % (number, command)
        body, status = self._split_response(self._exchange(address, command))
        text = self._text(body)
        unsupported = re.search(
            r"(?:unknown|unrecognized|unsupported)\s+register\b(?!\s+(?:value|response)\b)"
            r"|\bregister\b[^\r\n]*(?:not found|not recognized|not supported|does not exist)",
            text, re.IGNORECASE,
        )
        # This exact error was captured on the default-only production board.
        # Do not broaden this to invalid values, commands or arbitrary addresses.
        invalid_address = re.fullmatch(r"(?:Error:\s*)?Invalid register address", text, re.I)
        if unsupported or invalid_address:
            raise UnsupportedBandRegister(text)
        if status is not None and status != b"\x00\x00":
            raise ValueError("Band read failed (CLI status %s): %s" % (status.hex(" ").upper(), text))
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        lines = [line for line in lines if line != command and line not in (">", "#")]
        pattern = r"(?:" + re.escape(register) + r"\s*[:=]\s*)?([01])"
        if len(lines) != 1 or not re.fullmatch(pattern, lines[0]):
            raise ValueError("Unrecognized %s response: %s" % (register, text))
        return int(re.fullmatch(pattern, lines[0]).group(1))

    def detect(self, address: str, board_number: int | None = None) -> SwitchBandState:
        try:
            default = self.read(address, "mems.dband", board_number)
        except UnsupportedBandRegister:
            return SwitchBandState(
                "default_only", self.read(address, "mems.band", board_number), address=address
            )
        return SwitchBandState(
            "current_and_default", default, self.read(address, "mems.band", board_number), address
        )

    def write(self, address: str, state: SwitchBandState, target: str, value: int) -> SwitchBandState:
        band_name(value)
        if target not in ("current", "default"):
            raise ValueError("Choose current or default band.")
        if target == "current" and state.capability != "current_and_default":
            raise ValueError("This board requires changing the boot band and restarting.")
        register = "mems.band" if target == "current" or state.capability == "default_only" else "mems.dband"
        response = self._exchange(address, "writereg %s %d" % (register, value))
        body, status = self._split_response(response)
        if status is not None and status != b"\x00\x00":
            raise ValueError("Band write failed (CLI status %s)." % status.hex(" ").upper())
        # Readback is the success criterion. Never interpret binary ACK bytes as
        # band values. An explicit textual rejection still fails the operation.
        try:
            text = self._text(body)
        except (ValueError, UnicodeError):
            text = ""
        if re.search(r"error|unknown|unrecognized|unsupported|invalid|failed", text, re.I):
            raise ValueError("The board rejected the band change: " + text)
        result = self.detect(address)
        actual = result.current_band if target == "current" else result.default_band
        if result.capability != state.capability or actual != value:
            raise ValueError("Band write could not be confirmed by register readback.")
        if target == "current" and result.default_band != state.default_band:
            raise ValueError("The boot default unexpectedly changed; refresh before testing.")
        if target == "default" and result.current_band != state.current_band:
            raise ValueError("The current band unexpectedly changed; refresh before testing.")
        return result
