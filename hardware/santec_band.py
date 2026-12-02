"""Allowlisted band commands and captured text-plus-status CLI replies.

Register values are textual; the observed trailing 03 <status:2 bytes> 04 frame
is separate protocol data. Unknown binary payloads are never decoded as bands.
"""

import re
import socket
import time

from domain.switch_band import SwitchBandState, band_name, unassigned_band_ip
from hardware.santec_cli import SantecCliProfile


class UnsupportedBandRegister(ValueError):
    pass


class SantecBandClient:
    def __init__(self, socket_factory=None, profile=None, trace_callback=None) -> None:
        self.socket_factory = socket_factory or socket.create_connection
        self.profile = profile or SantecCliProfile()
        self.trace_callback = trace_callback

    def _exchange(self, address: str, command: str) -> bytes:
        if not address or unassigned_band_ip(address):
            raise ValueError("Set the device IP using its physical button first.")
        profile = self.profile
        if profile.framing != "raw":
            raise ValueError("Band commands require the qualified raw CLI transport.")
        payload = (command + profile.line_termination).encode("ascii")
        connection = self.socket_factory(
            (address, profile.port), profile.connect_timeout_seconds
        )
        response = b""
        started = time.monotonic()
        try:
            connection.settimeout(profile.response_timeout_seconds)
            connection.sendall(payload)
            # Do not stop at an echoed command's newline before the value arrives.
            while len(response) < profile.max_response_bytes:
                if time.monotonic() - started > profile.response_timeout_seconds:
                    raise TimeoutError("Band response exceeded its total read deadline.")
                try:
                    chunk = connection.recv(min(512, profile.max_response_bytes - len(response)))
                except socket.timeout:
                    if not response:
                        raise
                    break
                if not chunk:
                    break
                response += chunk
                if self._split_response(response)[1] is not None:
                    break
                connection.settimeout(profile.response_idle_timeout_seconds)
            if len(response) >= profile.max_response_bytes:
                raise ValueError("Band response exceeded its bounded size.")
            if not response:
                raise ValueError("No band-register response was received.")
            if self.trace_callback:
                try:
                    self.trace_callback(
                        "switch_cli_band_response", command_name=command,
                        network_address=address, network_port=profile.port,
                        response_hex=response.hex(" ").upper(), status="received",
                    )
                except Exception:
                    # Diagnostic observers cannot change a hardware result.
                    pass
            return response
        finally:
            try:
                connection.close()
            except OSError:
                pass

    @staticmethod
    def _split_response(response: bytes) -> tuple[bytes, bytes | None]:
        """Separate the four-byte status footer observed on the physical board."""
        if len(response) >= 4 and response[-4] == 0x03 and response[-1] == 0x04:
            return response[:-4], response[-3:-1]
        return response, None

    @staticmethod
    def _text(response: bytes) -> str:
        try:
            text = response.decode("ascii", "strict").strip()
        except UnicodeDecodeError as error:
            raise ValueError(
                "Unrecognized binary band response; retry detection or use manual selection."
            ) from error
        if any(ord(char) < 32 and char not in "\t\r\n" for char in text):
            raise ValueError("Unrecognized binary band response; use manual selection.")
        return text

    def read(self, address: str, register: str) -> int:
        if register not in ("mems.band", "mems.dband"):
            raise ValueError("Unsupported band register.")
        command = "readreg " + register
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

    def detect(self, address: str) -> SwitchBandState:
        try:
            default = self.read(address, "mems.dband")
        except UnsupportedBandRegister:
            return SwitchBandState("default_only", self.read(address, "mems.band"), address=address)
        return SwitchBandState(
            "current_and_default", default, self.read(address, "mems.band"), address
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
