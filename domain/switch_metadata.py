"""Independent results from one connection-scoped CLI metadata operation."""

from dataclasses import dataclass

from domain.switch_band import SwitchBandState
from domain.switch_firmware import SwitchFirmwareInfo


@dataclass(frozen=True)
class SwitchMetadataResult:
    band: SwitchBandState | None = None
    band_error: Exception | None = None
    firmware: SwitchFirmwareInfo | None = None
    firmware_error: Exception | None = None
