"""CLI firmware observations owned by a physical switch, not a main board."""

from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
import re
from typing import Mapping


@dataclass(frozen=True)
class SwitchFirmwareInfo:
    version: str
    queried_at_utc: str
    raw_text: str
    build_date: str | None = None
    built_by: str | None = None
    build_hash: str | None = None
    firmware_type: str | None = None
    source_command: str = "fw"

    def __post_init__(self) -> None:
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("CLI firmware version is required.")
        if self.source_command != "fw":
            raise ValueError("CLI firmware must come from the fw command.")
        timestamp = datetime.fromisoformat(self.queried_at_utc.replace("Z", "+00:00"))
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError("Firmware query timestamp must include its UTC offset.")
        if not isinstance(self.raw_text, str) or not self.raw_text.strip():
            raise ValueError("The original firmware text is required.")
        if self.build_date is not None:
            date.fromisoformat(self.build_date)
        for value in (self.built_by, self.build_hash, self.firmware_type):
            if value is not None and not isinstance(value, str):
                raise ValueError("Firmware detail fields must contain text or null.")

    def as_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_mapping(cls, value: Mapping) -> "SwitchFirmwareInfo":
        if not isinstance(value, Mapping):
            raise ValueError("CLI firmware must be a JSON object.")
        return cls(**dict(value))


def parse_switch_firmware(text: str, queried_at: datetime | None = None) -> SwitchFirmwareInfo:
    """Parse the reported fw labels; missing optional details stay unavailable."""
    if re.search(r"^\s*(?:Error:|Unknown command\b|Unsupported command\b)", text, re.I | re.M):
        raise ValueError("The fw command was rejected by the device.")
    fields = {}
    labels = {
        "version": "version", "built on": "build_date", "built by": "built_by",
        "hash": "build_hash", "fw type": "firmware_type",
    }
    for line in text.splitlines():
        match = re.fullmatch(r"\s*(Version|Built on|Built by|Hash|FW type)\s*:\s*(.*?)\s*", line, re.I)
        if match:
            key = labels[match[1].lower()]
            if key in fields:
                raise ValueError("Ambiguous duplicate firmware field: " + key)
            fields[key] = match[2] or None
    if not fields.get("version"):
        raise ValueError("The fw command did not return recognizable firmware information.")
    if fields.get("build_date"):
        try:
            fields["build_date"] = date.fromisoformat(fields["build_date"].replace("/", "-")).isoformat()
        except ValueError:
            fields["build_date"] = None  # The exact original remains in raw_text.
    captured = queried_at or datetime.now(timezone.utc)
    if captured.tzinfo is None:
        raise ValueError("Firmware query timestamp must include its UTC offset.")
    return SwitchFirmwareInfo(
        **fields,
        queried_at_utc=captured.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        raw_text=text,
    )
