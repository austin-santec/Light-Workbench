"""Read-only OSX-150 ``boards`` query; it never addresses or changes a board."""

from domain.switch_boards import BOARDS_COMMAND, SwitchBoardInventory, parse_switch_boards
from hardware.santec_cli_transport import SantecCliTransport


class SantecBoardsClient(SantecCliTransport):
    response_event = "switch_cli_boards_response"
    # The reply is one JSON line. Idle completion matches the band reads; a
    # reply truncated at a packet gap fails strict JSON parsing instead of
    # being guessed.
    complete_on_idle = True

    def query(self, address: str) -> SwitchBoardInventory:
        body, status = self._split_response(self._exchange(address, BOARDS_COMMAND))
        if status is not None and status != b"\x00\x00":
            raise ValueError(
                "Board query failed (CLI status %s)." % status.hex(" ").upper()
            )
        return parse_switch_boards(self._text(body))
