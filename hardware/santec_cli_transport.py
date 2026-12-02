"""Bounded text/status transport shared by allowlisted Santec CLI queries."""

import socket
import time

from domain.switch_band import unassigned_band_ip
from hardware.santec_cli import SantecCliProfile


class SantecCliTransport:
    response_event = "switch_cli_response"
    complete_on_idle = True

    def __init__(self, socket_factory=None, profile=None, trace_callback=None) -> None:
        self.socket_factory = socket_factory or socket.create_connection
        self.profile = profile or SantecCliProfile()
        self.trace_callback = trace_callback

    def _exchange(self, address: str, command: str) -> bytes:
        if not address or unassigned_band_ip(address):
            raise ValueError("Set the device IP using its physical button first.")
        profile = self.profile
        if profile.framing != "raw":
            raise ValueError("CLI queries require the qualified raw transport.")
        connection = self.socket_factory((address, profile.port), profile.connect_timeout_seconds)
        response = b""
        started = time.monotonic()
        try:
            connection.settimeout(profile.response_timeout_seconds)
            connection.sendall((command + profile.line_termination).encode("ascii"))
            # Neither command echoes nor individual fw lines complete the reply.
            while len(response) < profile.max_response_bytes:
                if time.monotonic() - started > profile.response_timeout_seconds:
                    raise TimeoutError("CLI response exceeded its total read deadline.")
                try:
                    chunk = connection.recv(min(512, profile.max_response_bytes - len(response)))
                except socket.timeout:
                    if not response:
                        raise
                    if self.complete_on_idle:
                        break
                    # Multiline firmware output can span packet gaps. Wait for
                    # its footer/EOF within the existing absolute deadline.
                    continue
                if not chunk:
                    break
                response += chunk
                if self._split_response(response)[1] is not None:
                    break
                connection.settimeout(profile.response_idle_timeout_seconds)
            if len(response) >= profile.max_response_bytes:
                raise ValueError("CLI response exceeded its bounded size.")
            if not response:
                raise ValueError("No CLI response was received.")
            if self.trace_callback:
                try:
                    self.trace_callback(
                        self.response_event, command_name=command,
                        network_address=address, network_port=profile.port,
                        response_hex=response.hex(" ").upper(), status="received",
                    )
                except Exception:
                    pass  # Logging cannot change a hardware result.
            return response
        finally:
            try:
                connection.close()
            except OSError:
                pass

    @staticmethod
    def _split_response(response: bytes) -> tuple[bytes, bytes | None]:
        if len(response) >= 4 and response[-4] == 0x03 and response[-1] == 0x04:
            return response[:-4], response[-3:-1]
        return response, None

    @staticmethod
    def _text(response: bytes) -> str:
        try:
            text = response.decode("ascii", "strict").strip()
        except UnicodeDecodeError as error:
            raise ValueError("Unrecognized binary CLI response; retry the query.") from error
        if any(ord(char) < 32 and char not in "\t\r\n" for char in text):
            raise ValueError("Unrecognized binary CLI response; retry the query.")
        return text
