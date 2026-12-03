"""Band capabilities and evidence, distinct from a run's immutable band."""

from dataclasses import dataclass
from datetime import datetime, timezone


def band_name(value: int) -> str:
    if type(value) is not int or value not in (0, 1):
        raise ValueError("Band must be 0 (O band) or 1 (C band).")
    return ("O band", "C band")[value]


def band_value(name: str) -> int:
    if name not in ("O band", "C band"):
        raise ValueError("Select O band or C band.")
    return 0 if name == "O band" else 1


def unassigned_band_ip(address: str) -> bool:
    # The operator identifies the unset IPv4 address by its final two octets.
    return str(address).strip().endswith(".99.10")


@dataclass(frozen=True)
class SwitchBandState:
    capability: str  # default_only or current_and_default
    default_band: int
    current_band: int | None = None
    address: str = ""

    def __post_init__(self) -> None:
        band_name(self.default_band)
        if self.capability not in ("default_only", "current_and_default"):
            raise ValueError("Unknown band capability.")
        if self.capability == "current_and_default":
            band_name(self.current_band)
        elif self.current_band is not None:
            raise ValueError("A default-only board cannot report its current band.")

    def snapshot(self, source: str, run_band: str, operator: str) -> dict:
        band_value(run_band)
        return {
            "capability": self.capability,
            "default_band": self.default_band,
            "current_band": self.current_band,
            "network_address": self.address,
            "run_band": run_band,
            "source": source,
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "confirmed_by": operator,
        }


class BandVerificationError(RuntimeError):
    """A pending reading cannot be accepted under the run's saved band."""

    def __init__(self, expected: str, actual: str | None, detail: str = "") -> None:
        self.expected = expected
        self.actual = actual
        self.detail = detail
        message = (
            "Could not verify operating band (run requires %s). This reading was not saved."
            % expected
            if actual is None
            else "Run requires %s; device band is %s." % (expected, actual)
        )
        super().__init__(message + (" " + detail if detail else ""))


class BandConnectionError(RuntimeError):
    def __init__(self, address: str, detail: str) -> None:
        self.address = address
        super().__init__(detail)
