"""Read-only OSX-150 firmware query; never an updater or command console."""

from domain.switch_boards import board_firmware_command
from domain.switch_firmware import SwitchFirmwareInfo, parse_switch_firmware
from hardware.santec_cli_transport import SantecCliTransport


class SantecFirmwareClient(SantecCliTransport):
    response_event = "switch_cli_firmware_response"
    complete_on_idle = False

    def query(self, address: str, board_number: int | None = None) -> SwitchFirmwareInfo:
        """Read fw unprefixed, or from one board of the latest ``boards`` scan."""
        command = "fw" if board_number is None else board_firmware_command(board_number)
        body, status = self._split_response(self._exchange(address, command))
        if status is not None and status != b"\x00\x00":
            raise ValueError("Firmware query failed (CLI status %s)." % status.hex(" ").upper())
        self._text(body)  # Validate encoding/control bytes without normalizing evidence.
        return parse_switch_firmware(body.decode("ascii"))
