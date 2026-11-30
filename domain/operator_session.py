"""Operator attribution for one desktop session, independent of authentication."""

from dataclasses import dataclass


LAST_STATION_SETTING = "operator_session/last_station"


@dataclass(frozen=True)
class OperatorSession:
    initials: str
    station_number: int

    def __post_init__(self) -> None:
        initials = str(self.initials or "").strip().upper()
        if not initials or len(initials) > 100:
            raise ValueError("Enter tester initials (1 to 100 characters).")
        if (
            isinstance(self.station_number, bool)
            or not isinstance(self.station_number, int)
            or not 1 <= self.station_number <= 9999
        ):
            raise ValueError("Select a station number from 1 to 9999.")
        object.__setattr__(self, "initials", initials)
