"""Database-neutral records for future authoritative run persistence."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from types import MappingProxyType
from typing import Mapping
from uuid import UUID

from .run_purpose import normalize_run_purpose
from .switch_firmware import SwitchFirmwareInfo


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def require_utc(value: datetime, label: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{label} must include a UTC offset")
    return value.astimezone(timezone.utc)


def require_text(value: str, label: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{label} is required")
    return normalized


def require_positive(value: int, label: str) -> int:
    result = int(value)
    if result <= 0:
        raise ValueError(f"{label} must be positive")
    return result


def immutable_mapping(value: Mapping | None) -> Mapping:
    return MappingProxyType(dict(value or {}))


SWITCH_ROLE_SINGLE = "single"
SWITCH_ROLE_MAIN_SELECTOR = "main_selector"
SWITCH_ROLE_CHANNEL_SERVING = "channel_serving"
SWITCH_ROLES = frozenset(
    {SWITCH_ROLE_SINGLE, SWITCH_ROLE_MAIN_SELECTOR, SWITCH_ROLE_CHANNEL_SERVING}
)
PRIMARY_SWITCH_ROLES = frozenset({SWITCH_ROLE_SINGLE, SWITCH_ROLE_MAIN_SELECTOR})
RUN_SWITCH_ROLES = frozenset({SWITCH_ROLE_MAIN_SELECTOR, SWITCH_ROLE_CHANNEL_SERVING})
RUN_SWITCH_BANDS = frozenset({"O band", "C band"})
MIXED_OPERATING_BAND = "Mixed"


def _optional_int(value) -> int | None:
    return None if value is None else int(value)


def validate_switch_role_fields(item, allowed_roles=SWITCH_ROLES) -> str:
    """Mirror the SQL role/field CHECK constraints for assignments and run switches."""

    role = str(getattr(item, "switch_role", "") or "").strip().lower()
    if role not in allowed_roles:
        raise ValueError("Invalid switch role")
    start = _optional_int(item.channel_start)
    end = _optional_int(item.channel_end)
    output = _optional_int(item.selector_output)
    extra = _optional_int(item.extra_port_count)
    board = _optional_int(item.cli_board_number)
    if role == SWITCH_ROLE_SINGLE:
        if any(value is not None for value in (start, end, output, extra, board)):
            raise ValueError("A single-switch assignment has no board, range or output")
    elif role == SWITCH_ROLE_MAIN_SELECTOR:
        if board != 0:
            raise ValueError("The main selector must be board b0")
        if any(value is not None for value in (start, end, output, extra)):
            raise ValueError("The main selector serves no customer channels")
    else:
        if board is None or board <= 0:
            raise ValueError("A channel-serving switch needs a board above b0")
        if start is None or end is None or start <= 0 or end < start:
            raise ValueError("A channel-serving switch needs a valid channel range")
        if output is None or output <= 0:
            raise ValueError("A channel-serving switch needs a main-selector output")
        if extra is not None and extra < 0:
            raise ValueError("Extra channels cannot be negative")
    return role


def validate_run_switch_fields(run_switch_id, local_port) -> None:
    if run_switch_id is None and local_port is None:
        return
    if run_switch_id is None or local_port is None:
        raise ValueError("Run switch and local port must be recorded together")
    require_positive(run_switch_id, "Run switch ID")
    require_positive(local_port, "Local port")


LOSS_QUANTUM = Decimal("0.0001")
MEASUREMENT_ROLE_LOGICAL_CHANNEL = "logical_channel"
MEASUREMENT_ROLE_EXTRA_CANDIDATE = "extra_candidate"
MEASUREMENT_ROLES = frozenset(
    {MEASUREMENT_ROLE_LOGICAL_CHANNEL, MEASUREMENT_ROLE_EXTRA_CANDIDATE}
)


def require_loss(value, label: str) -> Decimal:
    if value is None:
        raise ValueError(f"{label} is required")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{label} must be numeric") from exc
    if not result.is_finite():
        raise ValueError(f"{label} must be finite")
    if result < 0:
        raise ValueError(f"{label} cannot be negative")
    return result.quantize(LOSS_QUANTUM, rounding=ROUND_HALF_UP)


def require_snapshot(value: Mapping | None, label: str) -> Mapping:
    snapshot = immutable_mapping(value)
    if not snapshot:
        raise ValueError(f"{label} is required")
    return snapshot


@dataclass(frozen=True)
class UnitRecord:
    unit_id: int
    main_board_serial: str
    part_number: str | None = None
    front_panel_channel_count: int | None = None
    unit_model: str | None = None
    notes: str | None = None


@dataclass(frozen=True)
class SwitchRecord:
    switch_id: int
    switch_serial: str
    switch_model: str | None
    last_reported_scpi_channel_count: int | None
    firmware_version: str | None = None
    notes: str | None = None
    cli_firmware: Mapping | None = None

    def __post_init__(self) -> None:
        if self.cli_firmware is not None:
            validated = SwitchFirmwareInfo.from_mapping(self.cli_firmware).as_dict()
            object.__setattr__(self, "cli_firmware", immutable_mapping(validated))


@dataclass(frozen=True)
class AssignmentRecord:
    assignment_id: int
    unit_id: int
    switch_id: int
    installed_at_utc: datetime
    installed_by: str
    initial_channel_map: Mapping[int, int]
    removed_at_utc: datetime | None = None
    removed_by: str | None = None
    removal_reason: str | None = None
    notes: str | None = None
    switch_role: str = "single"
    channel_start: int | None = None
    channel_end: int | None = None
    selector_output: int | None = None
    extra_port_count: int | None = None
    cli_board_number: int | None = None
    board_serial: str | None = None
    board_type: str | None = None
    board_firmware: Mapping | None = None
    correction_history: tuple = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "initial_channel_map", immutable_mapping(self.initial_channel_map))
        object.__setattr__(self, "switch_role", validate_switch_role_fields(self))
        if self.board_firmware is not None:
            object.__setattr__(self, "board_firmware", immutable_mapping(self.board_firmware))
        object.__setattr__(
            self,
            "correction_history",
            tuple(immutable_mapping(item) for item in self.correction_history or ()),
        )

    @property
    def is_primary(self) -> bool:
        """Whether this assignment anchors the unit's runs."""
        return self.switch_role in PRIMARY_SWITCH_ROLES

    def serves(self, customer_channel: int) -> bool:
        return (
            self.switch_role == SWITCH_ROLE_CHANNEL_SERVING
            and int(self.channel_start) <= int(customer_channel) <= int(self.channel_end)
        )


@dataclass(frozen=True)
class RunVoidInfo:
    """Immutable audit information for a permanently voided run."""

    voided_at_utc: datetime
    voided_by: str
    reason: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "voided_at_utc",
            require_utc(self.voided_at_utc, "Run void time"),
        )
        object.__setattr__(self, "voided_by", require_text(self.voided_by, "Run void operator"))
        object.__setattr__(self, "reason", require_text(self.reason, "Run void reason"))


@dataclass(frozen=True)
class RunRecord:
    run_id: int
    assignment_id: int
    run_number: int
    client_run_uuid: UUID
    run_started_at_utc: datetime
    tested_by: str
    wavelength_mode: str
    operating_band: str
    application_version: str
    measurement_hardware: Mapping
    limit_snapshot: Mapping
    station_number: int | None = None
    completion_status: str = "in_progress"
    run_ended_at_utc: datetime | None = None
    run_purpose: str = "production"
    analysis_status: str = "pending"
    void_info: RunVoidInfo | None = None
    superseded_by_run_id: int | None = None
    part_number_snapshot: str | None = None
    front_panel_channel_count: int | None = None
    notes: str | None = None

    def __post_init__(self) -> None:
        if self.station_number is not None:
            object.__setattr__(
                self, "station_number", require_positive(self.station_number, "Station number")
            )
        object.__setattr__(
            self,
            "measurement_hardware",
            immutable_mapping(self.measurement_hardware),
        )
        object.__setattr__(self, "limit_snapshot", immutable_mapping(self.limit_snapshot))
        if self.analysis_status == "excluded" and self.void_info is None:
            raise ValueError("Voided runs require run void information")
        if self.analysis_status != "excluded" and self.void_info is not None:
            raise ValueError("Only voided runs may contain run void information")

    @property
    def analysis_exclusion_reason(self) -> str | None:
        """Compatibility view for older read-only callers."""
        return self.void_info.reason if self.void_info is not None else None


@dataclass(frozen=True)
class MeasurementRecord:
    measurement_id: int
    measurement_uuid: UUID
    run_id: int
    logical_channel: int | None
    attempt_number: int
    wavelength_1_nm: int
    wavelength_1_il_db: Decimal
    wavelength_2_nm: int
    wavelength_2_il_db: Decimal
    reference_snapshot: Mapping
    written_at_utc: datetime
    written_by: str
    physical_port: int | None = None
    measurement_role: str = MEASUREMENT_ROLE_LOGICAL_CHANNEL
    run_switch_id: int | None = None
    local_port: int | None = None

    def __post_init__(self) -> None:
        validate_run_switch_fields(self.run_switch_id, self.local_port)
        role = str(self.measurement_role or "").strip().lower()
        if role not in MEASUREMENT_ROLES:
            raise ValueError("Invalid measurement role")
        object.__setattr__(self, "measurement_role", role)
        if role == MEASUREMENT_ROLE_LOGICAL_CHANNEL:
            if self.logical_channel is None:
                raise ValueError("Logical-channel measurements require a logical channel")
            require_positive(self.logical_channel, "Logical channel")
            if self.physical_port is None:
                object.__setattr__(self, "physical_port", int(self.logical_channel))
        elif self.logical_channel is not None:
            raise ValueError("Extra-candidate measurements cannot have a logical channel")
        require_positive(self.physical_port, "Physical port")
        object.__setattr__(
            self,
            "wavelength_1_il_db",
            require_loss(self.wavelength_1_il_db, "First insertion loss"),
        )
        object.__setattr__(
            self,
            "wavelength_2_il_db",
            require_loss(self.wavelength_2_il_db, "Second insertion loss"),
        )
        object.__setattr__(
            self,
            "reference_snapshot",
            require_snapshot(self.reference_snapshot, "Reference snapshot"),
        )


@dataclass(frozen=True)
class ReplacementRecord:
    replacement_id: int
    assignment_id: int
    logical_channel: int
    previous_physical_port: int
    replacement_physical_port: int
    reason: str
    replaced_by: str
    replaced_at_utc: datetime
    related_run_id: int | None = None
    notes: str | None = None
    source_recommendation_id: int | None = None


@dataclass(frozen=True)
class SpareEventRecord:
    spare_event_id: int
    assignment_id: int
    physical_port: int
    action: str
    recorded_by: str
    recorded_at_utc: datetime
    notes: str | None = None


@dataclass(frozen=True)
class ChannelMapRecord:
    """One baseline/effective logical-channel route for an assignment."""

    assignment_id: int
    unit_id: int
    switch_id: int
    logical_channel: int
    initial_physical_port: int
    effective_physical_port: int
    is_replaced: bool
    latest_replacement_id: int | None = None
    latest_replaced_at_utc: datetime | None = None


@dataclass(frozen=True)
class UnitSpec:
    main_board_serial: str
    part_number: str | None = None
    front_panel_channel_count: int | None = None
    unit_model: str | None = None
    notes: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "main_board_serial", require_text(self.main_board_serial, "Main-board serial")
        )
        if self.front_panel_channel_count is not None:
            require_positive(self.front_panel_channel_count, "Front-panel channel count")


@dataclass(frozen=True)
class SwitchSpec:
    """Physical switch identity.

    Model and SCPI channel count are required for a switch that reports its
    own SCPI identity. Internal switches of a multi-board unit pass None for
    both; an upsert never erases values already recorded.
    """

    switch_serial: str
    switch_model: str | None
    last_reported_scpi_channel_count: int | None
    firmware_version: str | None = None
    notes: str | None = None
    cli_firmware: Mapping | None = None

    def __post_init__(self) -> None:
        if self.cli_firmware is not None:
            if self.switch_model != "OSX-150":
                raise ValueError("CLI firmware is supported only for OSX-150 switches.")
            validated = SwitchFirmwareInfo.from_mapping(self.cli_firmware).as_dict()
            object.__setattr__(self, "cli_firmware", immutable_mapping(validated))
        object.__setattr__(
            self, "switch_serial", require_text(self.switch_serial, "Switch serial")
        )
        if self.switch_model is not None:
            object.__setattr__(
                self, "switch_model", require_text(self.switch_model, "Switch model")
            )
        if self.last_reported_scpi_channel_count is not None:
            require_positive(
                self.last_reported_scpi_channel_count,
                "Last reported SCPI channel count",
            )


@dataclass(frozen=True)
class AssignmentSpec:
    unit_id: int
    switch_id: int
    installed_at_utc: datetime
    installed_by: str
    initial_channel_map: Mapping[int, int]
    notes: str | None = None
    switch_role: str = "single"
    channel_start: int | None = None
    channel_end: int | None = None
    selector_output: int | None = None
    extra_port_count: int | None = None
    cli_board_number: int | None = None
    board_serial: str | None = None
    board_type: str | None = None
    board_firmware: Mapping | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "switch_role", validate_switch_role_fields(self))
        for name in ("board_serial", "board_type"):
            value = getattr(self, name)
            object.__setattr__(self, name, str(value).strip() or None if value is not None else None)
        if self.board_firmware is not None:
            object.__setattr__(self, "board_firmware", immutable_mapping(self.board_firmware))
        require_positive(self.unit_id, "Unit ID")
        require_positive(self.switch_id, "Switch ID")
        object.__setattr__(
            self, "installed_at_utc", require_utc(self.installed_at_utc, "Installation time")
        )
        object.__setattr__(self, "installed_by", require_text(self.installed_by, "Installer"))
        channel_map = {
            require_positive(logical, "Logical channel"): require_positive(
                physical, "Physical port"
            )
            for logical, physical in self.initial_channel_map.items()
        }
        object.__setattr__(self, "initial_channel_map", immutable_mapping(channel_map))


@dataclass(frozen=True)
class RunSpec:
    assignment_id: int
    run_number: int
    client_run_uuid: UUID
    run_started_at_utc: datetime
    tested_by: str
    wavelength_mode: str
    operating_band: str
    application_version: str
    measurement_hardware: Mapping = field(default_factory=dict)
    limit_snapshot: Mapping = field(default_factory=dict)
    station_number: int | None = None
    run_purpose: str = "production"
    analysis_status: str = "pending"
    void_info: RunVoidInfo | None = None
    part_number_snapshot: str | None = None
    front_panel_channel_count: int | None = None
    notes: str | None = None

    def __post_init__(self) -> None:
        require_positive(self.assignment_id, "Assignment ID")
        require_positive(self.run_number, "Run number")
        object.__setattr__(
            self, "run_started_at_utc", require_utc(self.run_started_at_utc, "Run start time")
        )
        object.__setattr__(self, "tested_by", require_text(self.tested_by, "Tested by"))
        if self.station_number is not None:
            object.__setattr__(
                self, "station_number", require_positive(self.station_number, "Station number")
            )
        mode = str(self.wavelength_mode).upper()
        if mode not in {"SM", "MM"}:
            raise ValueError("Wavelength mode must be SM or MM")
        object.__setattr__(self, "wavelength_mode", mode)
        require_text(self.operating_band, "Operating band")
        require_text(self.application_version, "Application version")
        object.__setattr__(self, "run_purpose", normalize_run_purpose(self.run_purpose))
        if self.analysis_status not in {"pending", "included", "excluded", "superseded"}:
            raise ValueError("Invalid analysis status")
        if self.analysis_status == "excluded" and self.void_info is None:
            raise ValueError("Voided runs require run void information")
        if self.analysis_status != "excluded" and self.void_info is not None:
            raise ValueError("Only voided runs may contain run void information")
        if self.front_panel_channel_count is not None:
            require_positive(self.front_panel_channel_count, "Front-panel channel count")
        object.__setattr__(
            self,
            "measurement_hardware",
            immutable_mapping(self.measurement_hardware),
        )
        object.__setattr__(self, "limit_snapshot", immutable_mapping(self.limit_snapshot))


def validate_run_switch_set(primary_assignment_id: int, run_switches) -> tuple:
    """Validate the switch snapshots of one multi-switch run.

    The run's own assignment must be the main selector snapshot, and
    channel-serving ranges, boards and selector outputs must not collide.
    An empty tuple means a single-switch run.
    """

    items = tuple(run_switches or ())
    if not items:
        return ()
    for item in items:
        if not isinstance(item, RunSwitchSpec):
            raise TypeError("Run switches must be RunSwitchSpec values")
    mains = [item for item in items if item.switch_role == SWITCH_ROLE_MAIN_SELECTOR]
    serving = [item for item in items if item.switch_role == SWITCH_ROLE_CHANNEL_SERVING]
    if len(mains) != 1 or int(mains[0].assignment_id) != int(primary_assignment_id):
        raise ValueError("A multi-switch run must be anchored on its main selector")
    if not serving:
        raise ValueError("A multi-switch run needs at least one channel-serving switch")
    for label, values in (
        ("assignment", [item.assignment_id for item in items]),
        ("board", [item.cli_board_number for item in items]),
        ("switch serial", [item.switch_serial.upper() for item in items]),
        ("selector output", [item.selector_output for item in serving]),
    ):
        if len(values) != len(set(values)):
            raise ValueError("Each run switch needs a unique %s" % label)
    ordered = sorted(serving, key=lambda item: int(item.channel_start))
    for previous, current in zip(ordered, ordered[1:]):
        if int(current.channel_start) <= int(previous.channel_end):
            raise ValueError("Run switch channel ranges overlap")
    return tuple(sorted(items, key=lambda item: int(item.cli_board_number)))


@dataclass(frozen=True)
class RunStartSpec:
    """Run context before the repository allocates its per-unit run number."""

    assignment_id: int
    client_run_uuid: UUID
    run_started_at_utc: datetime
    tested_by: str
    wavelength_mode: str
    operating_band: str
    application_version: str
    measurement_hardware: Mapping = field(default_factory=dict)
    limit_snapshot: Mapping = field(default_factory=dict)
    station_number: int | None = None
    run_purpose: str = "production"
    analysis_status: str = "pending"
    void_info: RunVoidInfo | None = None
    part_number_snapshot: str | None = None
    front_panel_channel_count: int | None = None
    notes: str | None = None
    run_switches: tuple = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "run_purpose", normalize_run_purpose(self.run_purpose))
        object.__setattr__(
            self,
            "run_switches",
            validate_run_switch_set(self.assignment_id, self.run_switches),
        )
        validated = self.with_run_number(1)
        if validated.analysis_status == "superseded":
            raise ValueError("A new run cannot begin in superseded analysis state")
        for name in (
            "run_started_at_utc",
            "tested_by",
            "wavelength_mode",
            "measurement_hardware",
            "limit_snapshot",
        ):
            object.__setattr__(self, name, getattr(validated, name))

    def with_run_number(self, run_number: int) -> RunSpec:
        return RunSpec(
            assignment_id=self.assignment_id,
            run_number=run_number,
            client_run_uuid=self.client_run_uuid,
            run_started_at_utc=self.run_started_at_utc,
            tested_by=self.tested_by,
            station_number=self.station_number,
            wavelength_mode=self.wavelength_mode,
            operating_band=self.operating_band,
            application_version=self.application_version,
            measurement_hardware=self.measurement_hardware,
            limit_snapshot=self.limit_snapshot,
            run_purpose=self.run_purpose,
            analysis_status=self.analysis_status,
            void_info=self.void_info,
            part_number_snapshot=self.part_number_snapshot,
            front_panel_channel_count=self.front_panel_channel_count,
            notes=self.notes,
        )


@dataclass(frozen=True)
class PendingRunStartSpec:
    """Run fields that can be finalized after a fresh assignment is created."""

    client_run_uuid: UUID
    run_started_at_utc: datetime
    tested_by: str
    wavelength_mode: str
    operating_band: str
    application_version: str
    measurement_hardware: Mapping = field(default_factory=dict)
    limit_snapshot: Mapping = field(default_factory=dict)
    station_number: int | None = None
    run_purpose: str = "production"
    analysis_status: str = "pending"
    void_info: RunVoidInfo | None = None
    part_number_snapshot: str | None = None
    front_panel_channel_count: int | None = None
    notes: str | None = None

    def __post_init__(self) -> None:
        validated = RunStartSpec(
            assignment_id=1,
            client_run_uuid=self.client_run_uuid,
            run_started_at_utc=self.run_started_at_utc,
            tested_by=self.tested_by,
            wavelength_mode=self.wavelength_mode,
            operating_band=self.operating_band,
            application_version=self.application_version,
            measurement_hardware=self.measurement_hardware,
            limit_snapshot=self.limit_snapshot,
            station_number=self.station_number,
            run_purpose=self.run_purpose,
            analysis_status=self.analysis_status,
            void_info=self.void_info,
            part_number_snapshot=self.part_number_snapshot,
            front_panel_channel_count=self.front_panel_channel_count,
            notes=self.notes,
        )
        for name in (
            "run_started_at_utc",
            "tested_by",
            "wavelength_mode",
            "operating_band",
            "application_version",
            "measurement_hardware",
            "limit_snapshot",
            "run_purpose",
        ):
            object.__setattr__(self, name, getattr(validated, name))

    def with_assignment_id(self, assignment_id: int) -> RunStartSpec:
        return RunStartSpec(
            assignment_id=assignment_id,
            client_run_uuid=self.client_run_uuid,
            run_started_at_utc=self.run_started_at_utc,
            tested_by=self.tested_by,
            wavelength_mode=self.wavelength_mode,
            operating_band=self.operating_band,
            application_version=self.application_version,
            measurement_hardware=self.measurement_hardware,
            limit_snapshot=self.limit_snapshot,
            station_number=self.station_number,
            run_purpose=self.run_purpose,
            analysis_status=self.analysis_status,
            void_info=self.void_info,
            part_number_snapshot=self.part_number_snapshot,
            front_panel_channel_count=self.front_panel_channel_count,
            notes=self.notes,
        )


@dataclass(frozen=True)
class MeasurementSpec:
    measurement_uuid: UUID
    run_id: int
    logical_channel: int | None
    attempt_number: int
    wavelength_1_nm: int
    wavelength_1_il_db: Decimal
    wavelength_2_nm: int
    wavelength_2_il_db: Decimal
    reference_snapshot: Mapping
    written_at_utc: datetime
    written_by: str
    physical_port: int | None = None
    measurement_role: str = MEASUREMENT_ROLE_LOGICAL_CHANNEL
    run_switch_id: int | None = None
    local_port: int | None = None

    def __post_init__(self) -> None:
        require_positive(self.run_id, "Run ID")
        validate_run_switch_fields(self.run_switch_id, self.local_port)
        role = str(self.measurement_role or "").strip().lower()
        if role not in MEASUREMENT_ROLES:
            raise ValueError("Invalid measurement role")
        object.__setattr__(self, "measurement_role", role)
        if role == MEASUREMENT_ROLE_LOGICAL_CHANNEL:
            if self.logical_channel is None:
                raise ValueError("Logical-channel measurements require a logical channel")
            require_positive(self.logical_channel, "Logical channel")
            if self.physical_port is None:
                object.__setattr__(self, "physical_port", int(self.logical_channel))
        elif self.logical_channel is not None:
            raise ValueError("Extra-candidate measurements cannot have a logical channel")
        require_positive(self.physical_port, "Physical port")
        require_positive(self.attempt_number, "Attempt number")
        require_positive(self.wavelength_1_nm, "First wavelength")
        require_positive(self.wavelength_2_nm, "Second wavelength")
        if self.wavelength_1_nm == self.wavelength_2_nm:
            raise ValueError("Measurement wavelengths must be different")
        object.__setattr__(
            self,
            "wavelength_1_il_db",
            require_loss(self.wavelength_1_il_db, "First insertion loss"),
        )
        object.__setattr__(
            self,
            "wavelength_2_il_db",
            require_loss(self.wavelength_2_il_db, "Second insertion loss"),
        )
        object.__setattr__(
            self, "written_at_utc", require_utc(self.written_at_utc, "Write time")
        )
        object.__setattr__(self, "written_by", require_text(self.written_by, "Write operator"))
        object.__setattr__(
            self,
            "reference_snapshot",
            require_snapshot(self.reference_snapshot, "Reference snapshot"),
        )


@dataclass(frozen=True)
class MeasurementWriteSpec:
    """A complete pending Write IL sample before attempt allocation."""

    measurement_uuid: UUID
    run_id: int
    logical_channel: int | None
    wavelength_1_nm: int
    wavelength_1_il_db: Decimal
    wavelength_2_nm: int
    wavelength_2_il_db: Decimal
    reference_snapshot: Mapping
    written_at_utc: datetime
    written_by: str
    physical_port: int | None = None
    measurement_role: str = MEASUREMENT_ROLE_LOGICAL_CHANNEL
    run_switch_id: int | None = None
    local_port: int | None = None

    def __post_init__(self) -> None:
        validated = self.with_attempt_number(1)
        for name in (
            "wavelength_1_il_db",
            "wavelength_2_il_db",
            "reference_snapshot",
            "written_at_utc",
            "written_by",
        ):
            object.__setattr__(self, name, getattr(validated, name))

    def with_attempt_number(self, attempt_number: int) -> MeasurementSpec:
        return MeasurementSpec(
            measurement_uuid=self.measurement_uuid,
            run_id=self.run_id,
            logical_channel=self.logical_channel,
            attempt_number=attempt_number,
            wavelength_1_nm=self.wavelength_1_nm,
            wavelength_1_il_db=self.wavelength_1_il_db,
            wavelength_2_nm=self.wavelength_2_nm,
            wavelength_2_il_db=self.wavelength_2_il_db,
            reference_snapshot=self.reference_snapshot,
            written_at_utc=self.written_at_utc,
            written_by=self.written_by,
            physical_port=self.physical_port,
            measurement_role=self.measurement_role,
            run_switch_id=self.run_switch_id,
            local_port=self.local_port,
        )


@dataclass(frozen=True)
class ConfirmedExtraPortRecord:
    """Latest accepted extra-candidate evidence for an assignment port."""

    assignment_id: int
    run_id: int
    measurement: MeasurementRecord
    front_panel_channel_count: int

    @property
    def physical_port(self) -> int:
        return int(self.measurement.physical_port)


@dataclass(frozen=True)
class ReplacementSpec:
    assignment_id: int
    logical_channel: int
    previous_physical_port: int
    replacement_physical_port: int
    reason: str
    replaced_by: str
    replaced_at_utc: datetime
    related_run_id: int | None = None
    notes: str | None = None
    source_recommendation_id: int | None = None
    is_correction: bool = False

    def __post_init__(self) -> None:
        require_positive(self.assignment_id, "Assignment ID")
        require_positive(self.logical_channel, "Logical channel")
        require_positive(self.previous_physical_port, "Previous physical port")
        require_positive(self.replacement_physical_port, "Replacement physical port")
        if self.previous_physical_port == self.replacement_physical_port:
            raise ValueError("Replacement physical port must differ from previous port")
        require_text(self.reason, "Replacement reason")
        require_text(self.replaced_by, "Replacement operator")
        object.__setattr__(
            self, "replaced_at_utc", require_utc(self.replaced_at_utc, "Replacement time")
        )
        if self.source_recommendation_id is not None:
            require_positive(
                self.source_recommendation_id, "Source recommendation ID"
            )


@dataclass(frozen=True)
class ReplacementAnalysisSpec:
    """Immutable database snapshot of one completed replacement analysis."""

    analysis_uuid: UUID
    run_id: int
    analyzed_at_utc: datetime
    analyzed_by: str
    application_version: str
    source_measurement_high_watermark_id: int
    front_panel_channel_count: int
    wavelengths: Mapping
    criteria: Mapping
    result_status: str
    result_details: Mapping

    def __post_init__(self) -> None:
        require_positive(self.run_id, "Run ID")
        require_utc(self.analyzed_at_utc, "Analysis time")
        require_text(self.analyzed_by, "Analysis operator")
        require_text(self.application_version, "Application version")
        require_positive(
            self.source_measurement_high_watermark_id,
            "Source measurement high-watermark ID",
        )
        require_positive(self.front_panel_channel_count, "Front-panel channel count")
        require_snapshot(self.wavelengths, "Analysis wavelengths")
        require_snapshot(self.criteria, "Analysis criteria")
        require_text(self.result_status, "Analysis result status")
        require_snapshot(self.result_details, "Analysis result details")


@dataclass(frozen=True)
class ReplacementAnalysisRecord:
    analysis_id: int
    analysis_uuid: UUID
    run_id: int
    analyzed_at_utc: datetime
    analyzed_by: str
    application_version: str
    source_measurement_high_watermark_id: int
    front_panel_channel_count: int
    wavelengths: Mapping
    criteria: Mapping
    result_status: str
    result_details: Mapping


@dataclass(frozen=True)
class ReplacementAnalysisRecommendationSpec:
    analysis_id: int | None
    recommendation_rank: int
    category: str
    logical_channel: int
    current_physical_port: int
    candidate_physical_port: int
    current_wavelength_1_il_db: Decimal
    current_wavelength_2_il_db: Decimal
    candidate_wavelength_1_il_db: Decimal
    candidate_wavelength_2_il_db: Decimal
    current_worst_loss_db: Decimal
    candidate_worst_loss_db: Decimal
    improvement_db: Decimal
    current_measurement_id: int | None = None
    candidate_measurement_id: int | None = None

    def __post_init__(self) -> None:
        if self.analysis_id is not None:
            require_positive(self.analysis_id, "Analysis ID")
        require_positive(self.recommendation_rank, "Recommendation rank")
        if self.category not in {"required", "optional"}:
            raise ValueError("Invalid replacement recommendation category")
        for value, label in (
            (self.logical_channel, "Logical channel"),
            (self.current_physical_port, "Current physical port"),
            (self.candidate_physical_port, "Candidate physical port"),
        ):
            require_positive(value, label)
        if self.current_physical_port == self.candidate_physical_port:
            raise ValueError("Recommendation ports must differ")
        for value, label in (
            (self.current_wavelength_1_il_db, "Current wavelength 1 loss"),
            (self.current_wavelength_2_il_db, "Current wavelength 2 loss"),
            (self.candidate_wavelength_1_il_db, "Candidate wavelength 1 loss"),
            (self.candidate_wavelength_2_il_db, "Candidate wavelength 2 loss"),
            (self.current_worst_loss_db, "Current worst loss"),
            (self.candidate_worst_loss_db, "Candidate worst loss"),
            (self.improvement_db, "Improvement"),
        ):
            require_loss(value, label)
        if self.current_measurement_id is not None:
            require_positive(self.current_measurement_id, "Current measurement ID")
        if self.candidate_measurement_id is not None:
            require_positive(self.candidate_measurement_id, "Candidate measurement ID")


@dataclass(frozen=True)
class ReplacementAnalysisRecommendationRecord:
    recommendation_id: int
    analysis_id: int
    recommendation_rank: int
    category: str
    logical_channel: int
    current_physical_port: int
    candidate_physical_port: int
    current_wavelength_1_il_db: Decimal
    current_wavelength_2_il_db: Decimal
    candidate_wavelength_1_il_db: Decimal
    candidate_wavelength_2_il_db: Decimal
    current_worst_loss_db: Decimal
    candidate_worst_loss_db: Decimal
    improvement_db: Decimal
    current_measurement_id: int | None = None
    candidate_measurement_id: int | None = None


@dataclass(frozen=True)
class SpareEventSpec:
    assignment_id: int
    physical_port: int
    action: str
    recorded_by: str
    recorded_at_utc: datetime
    notes: str | None = None

    def __post_init__(self) -> None:
        require_positive(self.assignment_id, "Assignment ID")
        require_positive(self.physical_port, "Spare physical port")
        if self.action not in {"designated", "undesignated"}:
            raise ValueError("Invalid spare action")
        require_text(self.recorded_by, "Spare operator")
        object.__setattr__(
            self, "recorded_at_utc", require_utc(self.recorded_at_utc, "Spare event time")
        )


@dataclass(frozen=True)
class RunSwitchSpec:
    """Immutable snapshot of one installed switch used by a multi-switch run."""

    assignment_id: int
    switch_role: str
    switch_serial: str
    cli_board_number: int
    board_serial: str | None = None
    board_type: str | None = None
    selector_output: int | None = None
    channel_start: int | None = None
    channel_end: int | None = None
    extra_port_count: int | None = None
    run_band: str | None = None
    band_evidence: Mapping | None = None
    firmware: Mapping | None = None

    def __post_init__(self) -> None:
        require_positive(self.assignment_id, "Assignment ID")
        object.__setattr__(
            self,
            "switch_role",
            validate_switch_role_fields(self, RUN_SWITCH_ROLES),
        )
        object.__setattr__(
            self, "switch_serial", require_text(self.switch_serial, "Switch serial")
        )
        if self.switch_role == SWITCH_ROLE_MAIN_SELECTOR and self.run_band is not None:
            raise ValueError("The main selector has no operating band")
        if self.run_band is not None and self.run_band not in RUN_SWITCH_BANDS:
            raise ValueError("Invalid switch operating band")
        for name in ("band_evidence", "firmware"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, immutable_mapping(value))

    def serves(self, customer_channel: int) -> bool:
        return (
            self.switch_role == SWITCH_ROLE_CHANNEL_SERVING
            and int(self.channel_start) <= int(customer_channel) <= int(self.channel_end)
        )

    def local_port_for(self, customer_channel: int) -> int:
        if not self.serves(customer_channel):
            raise ValueError("This switch does not serve the customer channel")
        return int(customer_channel) - int(self.channel_start) + 1


@dataclass(frozen=True)
class RunSwitchRecord(RunSwitchSpec):
    run_switch_id: int = 0
    run_id: int = 0

    def __post_init__(self) -> None:
        super().__post_init__()
        require_positive(self.run_switch_id, "Run switch ID")
        require_positive(self.run_id, "Run ID")


@dataclass(frozen=True)
class AttestationSpec:
    """Operator attestation that placeholder-era hardware matches one switch."""

    placeholder_assignment_id: int
    attested_assignment_id: int
    channel_start: int
    channel_end: int
    attested_by: str
    attested_at_utc: datetime
    reason: str

    def __post_init__(self) -> None:
        require_positive(self.placeholder_assignment_id, "Placeholder assignment ID")
        require_positive(self.attested_assignment_id, "Attested assignment ID")
        if self.placeholder_assignment_id == self.attested_assignment_id:
            raise ValueError("An attestation must name two different assignments")
        start = require_positive(self.channel_start, "First attested channel")
        end = require_positive(self.channel_end, "Last attested channel")
        if end < start:
            raise ValueError("The attested channel range is invalid")
        object.__setattr__(self, "attested_by", require_text(self.attested_by, "Attested by"))
        object.__setattr__(self, "reason", require_text(self.reason, "Attestation reason"))
        object.__setattr__(
            self,
            "attested_at_utc",
            require_utc(self.attested_at_utc, "Attestation time"),
        )

    def covers(self, customer_channel: int) -> bool:
        return int(self.channel_start) <= int(customer_channel) <= int(self.channel_end)


@dataclass(frozen=True)
class AttestationRecord(AttestationSpec):
    attestation_id: int = 0

    def __post_init__(self) -> None:
        super().__post_init__()
        require_positive(self.attestation_id, "Attestation ID")


CORRECTION_KIND_CORRECTION = "correction"
CORRECTION_KIND_BOARD_REPLACED = "board_replaced"
CORRECTION_KINDS = frozenset({CORRECTION_KIND_CORRECTION, CORRECTION_KIND_BOARD_REPLACED})
CORRECTABLE_ASSIGNMENT_FIELDS = (
    "cli_board_number",
    "board_serial",
    "board_type",
    "selector_output",
    "channel_start",
    "channel_end",
    "extra_port_count",
)


@dataclass(frozen=True)
class AssignmentCorrectionSpec:
    """New values for the correctable fields of one active assignment (D7/D12).

    The switch, unit and role never change in place: a physical change ends
    the assignment and installs a new one.
    """

    assignment_id: int
    kind: str
    cli_board_number: int | None
    board_serial: str | None
    board_type: str | None
    selector_output: int | None
    channel_start: int | None
    channel_end: int | None
    extra_port_count: int | None
    board_firmware: Mapping | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        require_positive(self.assignment_id, "Assignment ID")
        kind = str(self.kind or "").strip().lower()
        if kind not in CORRECTION_KINDS:
            raise ValueError("Invalid assignment correction kind")
        object.__setattr__(self, "kind", kind)
        for name in ("board_serial", "board_type", "reason"):
            value = getattr(self, name)
            object.__setattr__(self, name, (str(value).strip() or None) if value is not None else None)
        if kind == CORRECTION_KIND_BOARD_REPLACED and not self.board_serial:
            raise ValueError("A board replacement needs the new board serial")
        if self.board_firmware is not None:
            object.__setattr__(self, "board_firmware", immutable_mapping(self.board_firmware))

    def values(self) -> dict:
        return {name: getattr(self, name) for name in CORRECTABLE_ASSIGNMENT_FIELDS}


@dataclass(frozen=True)
class AssignmentRemovalSpec:
    assignment_id: int
    reason: str

    def __post_init__(self) -> None:
        require_positive(self.assignment_id, "Assignment ID")
        object.__setattr__(self, "reason", require_text(self.reason, "Removal reason"))


@dataclass(frozen=True)
class PendingAttestationSpec:
    """An attestation whose attested switch is identified by its board in the new setup."""

    placeholder_assignment_id: int
    attested_cli_board_number: int
    channel_start: int
    channel_end: int
    reason: str

    def __post_init__(self) -> None:
        require_positive(self.placeholder_assignment_id, "Placeholder assignment ID")
        require_positive(self.attested_cli_board_number, "Attested board")
        start = require_positive(self.channel_start, "First attested channel")
        end = require_positive(self.channel_end, "Last attested channel")
        if end < start:
            raise ValueError("The attested channel range is invalid")
        object.__setattr__(self, "reason", require_text(self.reason, "Attestation reason"))


@dataclass(frozen=True)
class SwitchSetupChangeSpec:
    """One atomic change to the active switch setup of a unit.

    Applied in order: removals, corrections, installs, attestations. The
    resulting active set must be empty, one ``single`` assignment alone, or one
    ``main_selector`` with channel-serving assignments.
    """

    unit_id: int
    changed_at_utc: datetime
    changed_by: str
    removals: tuple = ()
    corrections: tuple = ()
    installs: tuple = ()
    attestations: tuple = ()

    def __post_init__(self) -> None:
        require_positive(self.unit_id, "Unit ID")
        object.__setattr__(
            self, "changed_at_utc", require_utc(self.changed_at_utc, "Setup change time")
        )
        object.__setattr__(self, "changed_by", require_text(self.changed_by, "Changed by"))
        for name, kind in (
            ("removals", AssignmentRemovalSpec),
            ("corrections", AssignmentCorrectionSpec),
            ("installs", AssignmentSpec),
            ("attestations", PendingAttestationSpec),
        ):
            items = tuple(getattr(self, name) or ())
            if any(not isinstance(item, kind) for item in items):
                raise TypeError("%s must contain %s values" % (name, kind.__name__))
            object.__setattr__(self, name, items)
        if any(int(item.unit_id) != int(self.unit_id) for item in self.installs):
            raise ValueError("Installed assignments must belong to the changed unit")
        touched = [item.assignment_id for item in self.removals] + [
            item.assignment_id for item in self.corrections
        ]
        if len(touched) != len(set(touched)):
            raise ValueError("An assignment can be removed or corrected only once per change")
        if not (self.removals or self.corrections or self.installs):
            raise ValueError("The switch setup change is empty")


@dataclass(frozen=True)
class SwitchSetupChangeRecord:
    active: tuple
    removed: tuple
    corrected: tuple
    installed: tuple
    attestations: tuple


def correction_history_entry(
    current: AssignmentRecord,
    correction: AssignmentCorrectionSpec,
    corrected_at_utc: datetime,
    corrected_by: str,
) -> dict | None:
    """Return the audit entry for a correction, or None when nothing changes."""

    before = {name: getattr(current, name) for name in CORRECTABLE_ASSIGNMENT_FIELDS}
    after = correction.values()
    changed = {name for name in CORRECTABLE_ASSIGNMENT_FIELDS if before[name] != after[name]}
    firmware_changed = (
        correction.board_firmware is not None
        and dict(correction.board_firmware) != dict(current.board_firmware or {})
    )
    if not changed and not firmware_changed:
        return None
    if correction.kind == CORRECTION_KIND_BOARD_REPLACED and "board_serial" not in changed:
        raise ValueError("A board replacement must record a different board serial")
    entry = {
        "kind": correction.kind,
        "corrected_at_utc": require_utc(corrected_at_utc, "Correction time").isoformat(),
        "corrected_by": require_text(corrected_by, "Corrected by"),
        "reason": correction.reason,
        "before": {name: before[name] for name in sorted(changed)},
        "after": {name: after[name] for name in sorted(changed)},
    }
    if firmware_changed:
        entry["board_firmware_before"] = (
            dict(current.board_firmware) if current.board_firmware is not None else None
        )
        entry["board_firmware_after"] = dict(correction.board_firmware)
    return entry


def serving_channel_map(channel_start: int, channel_end: int) -> dict:
    """Baseline routes of a channel-serving switch: customer channel -> local port.

    Replacements and spares of that switch are recorded against this map in
    local port numbers (user decision D19).
    """

    start, end = int(channel_start), int(channel_end)
    return {channel: channel - start + 1 for channel in range(start, end + 1)}


def range_changed(current, correction) -> bool:
    return (
        current.switch_role == SWITCH_ROLE_CHANNEL_SERVING
        and (
            correction.channel_start != current.channel_start
            or correction.channel_end != current.channel_end
        )
    )


def corrected_assignment(
    current: AssignmentRecord, correction: AssignmentCorrectionSpec, entry: dict | None
) -> AssignmentRecord:
    """Apply a validated correction to an in-memory assignment record."""

    from dataclasses import replace

    if entry is None:
        return current
    extra = {}
    if range_changed(current, correction):
        extra["initial_channel_map"] = serving_channel_map(
            correction.channel_start, correction.channel_end
        )
    return replace(
        current,
        **correction.values(),
        **extra,
        board_firmware=(
            correction.board_firmware
            if correction.board_firmware is not None
            else current.board_firmware
        ),
        correction_history=tuple(current.correction_history) + (entry,),
    )


def validate_active_switch_set(assignments) -> None:
    """Mirror the SQL active-set indexes plus the single/multi exclusivity rule."""

    items = tuple(assignments)
    roles = [item.switch_role for item in items]
    singles = roles.count(SWITCH_ROLE_SINGLE)
    mains = roles.count(SWITCH_ROLE_MAIN_SELECTOR)
    serving = roles.count(SWITCH_ROLE_CHANNEL_SERVING)
    if singles and (mains or serving or singles > 1):
        raise ValueError("A single-switch assignment must be the unit's only active switch")
    if mains > 1:
        raise ValueError("A unit can have only one active main selector")
    if serving and not mains:
        raise ValueError("Channel-serving switches need an active main selector")
    if mains and not serving:
        raise ValueError("A main selector needs at least one channel-serving switch")
    for label, values in (
        ("switch", [item.switch_id for item in items]),
        ("board", [item.cli_board_number for item in items if item.cli_board_number is not None]),
        (
            "selector output",
            [item.selector_output for item in items if item.selector_output is not None],
        ),
    ):
        if len(values) != len(set(values)):
            raise ValueError("Each active %s can be used only once per unit" % label)
    ordered = sorted(
        (item for item in items if item.switch_role == SWITCH_ROLE_CHANNEL_SERVING),
        key=lambda item: int(item.channel_start),
    )
    for previous, current in zip(ordered, ordered[1:]):
        if int(current.channel_start) <= int(previous.channel_end):
            raise ValueError("Active channel-serving ranges overlap")


def validate_measurement_run_switch(spec, run_switches) -> None:
    """Check a measurement's switch identity against its run's switch snapshots.

    Single-switch runs (no snapshots) never name a run switch. On a
    multi-switch run every customer-channel measurement names the
    channel-serving switch whose range holds its routed global port, at the
    matching local port. An extra-port candidate names a channel-serving
    switch and stores ``physical_port = local_port`` above that switch's
    customer count (proposal section 7.5).
    """

    items = tuple(run_switches or ())
    if not items:
        if spec.run_switch_id is not None:
            raise ValueError("A single-switch run cannot record a run switch")
        return
    if spec.run_switch_id is None:
        raise ValueError("A multi-switch run measurement must name its switch")
    run_switch = next(
        (item for item in items if int(item.run_switch_id) == int(spec.run_switch_id)),
        None,
    )
    if run_switch is None:
        raise ValueError("The measurement switch does not belong to this run")
    if spec.measurement_role != MEASUREMENT_ROLE_LOGICAL_CHANNEL:
        if run_switch.switch_role != SWITCH_ROLE_CHANNEL_SERVING:
            raise ValueError("Extra ports belong to a channel-serving switch")
        customer_count = int(run_switch.channel_end) - int(run_switch.channel_start) + 1
        if spec.local_port is None or int(spec.physical_port) != int(spec.local_port):
            raise ValueError("A switch extra port stores its local port as the physical port")
        if int(spec.local_port) <= customer_count:
            raise ValueError(
                "Local port %d is a customer channel of b%d, not an extra port"
                % (int(spec.local_port), int(run_switch.cli_board_number))
            )
        return
    port = int(spec.physical_port)
    if not run_switch.serves(port):
        raise ValueError("The measurement switch does not serve this channel")
    local = int(spec.local_port)
    customer_count = int(run_switch.channel_end) - int(run_switch.channel_start) + 1
    # Baseline local port, or an extra port the channel was replaced onto
    # (replacements stay on the same switch, D17).
    if local != run_switch.local_port_for(port) and local <= customer_count:
        raise ValueError("The local port does not match the switch channel range")


__all__ = [name for name in globals() if name.endswith(("Record", "Spec"))]
