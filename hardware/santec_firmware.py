"""Read-only OSX-150 firmware query; never an updater or command console."""

from domain.switch_firmware import SwitchFirmwareInfo, parse_switch_firmware
from hardware.santec_cli_transport import SantecCliTransport


class SantecFirmwareClient(SantecCliTransport):
    response_event = "switch_cli_firmware_response"
    complete_on_idle = False

    def query(self, address: str) -> SwitchFirmwareInfo:
        body, status = self._split_response(self._exchange(address, "fw"))
        if status is not None and status != b"\x00\x00":
            raise ValueError("Firmware query failed (CLI status %s)." % status.hex(" ").upper())
        self._text(body)  # Validate encoding/control bytes without normalizing evidence.
        return parse_switch_firmware(body.decode("ascii"))
