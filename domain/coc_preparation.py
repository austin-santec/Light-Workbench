"""Pure preparation and validation rules for production COC exports."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import math
from pathlib import Path
from typing import Mapping, Sequence

from .limit_profiles import (
    DEFAULT_MINIMUM_REPLACEMENT_IMPROVEMENT_DB,
    normalize_switch_model,
)
from .models import MeasurementRecord
from .coc_report import report_wavelengths
from .part_numbers import infer_front_panel_channel_count
from .replacements import ReplacementReading, analyze_replacements


COC_FORMAL_LIMIT_DB = 2.5
COC_OPTIMIZATION_LIMIT_DB = 2.25


@dataclass(frozen=True)
class CocSourceRun:
    """One persisted run that may contribute accepted readings to a COC."""

    run_number: int
    source_path: Path | None
    measurements: tuple[MeasurementRecord, ...]
    metadata: Mapping[str, str] = field(default_factory=dict)
    criteria: Mapping[str, object] | None = None
    source_identifier: str = ""
    run_purpose: str | None = None
    run_id: int | None = None
    assignment_id: int | None = None
    # Multi-switch units: measurements were already limited to channels
    # measured on the current switches and bands, so the run-level switch
    # serial, assignment and band checks do not apply (mixed bands allowed).
    per_channel_hardware: bool = False


@dataclass(frozen=True)
class CocPreparedChannel:
    """One final logical-channel result with its report provenance."""

    record: MeasurementRecord
    source_run_number: int
    source_path: Path | None
    physical_port: int
    physical_port_inferred: bool = False
    supplemental_override: bool = False
    source_identifier: str = ""
    source_run_id: int | None = None
    measurement_id: int | None = None
    attempt_number: int = 1
    written_at_utc: datetime | None = None


@dataclass(frozen=True)
class CocFailure:
    """A wavelength value that prevents production COC publication."""

    channel: int
    wavelength_nm: int
    value_db: float
    source_run_number: int
    physical_port: int


@dataclass(frozen=True)
class CocValidationIssue:
    """A non-measurement consistency problem that blocks COC export."""

    code: str
    message: str


@dataclass(frozen=True)
class CocPreparationResult:
    """Final report data, validation evidence, and advisory optimizations."""

    front_panel_channel_count: int
    channels: tuple[CocPreparedChannel, ...]
    missing_channels: tuple[int, ...]
    failures: tuple[CocFailure, ...]
    invalid_readings: tuple[CocValidationIssue, ...]
    validation_issues: tuple[CocValidationIssue, ...]
    optimization_channels: tuple[int, ...]
    optimization_recommendations: tuple[Mapping[str, object], ...]
    effective_criteria: Mapping[str, object]
    base_run_number: int
    template_capacity: int
    considered_run_numbers: tuple[int, ...] = ()
    contributing_run_numbers: tuple[int, ...] = ()
    excluded_runs: tuple[Mapping[str, object], ...] = ()
    report_wavelengths_nm: tuple[int, ...] = (1310, 1550)
    fail_limit_override_db: float | None = None
    original_fail_limit_db: float | None = None

    @property
    def eligible(self) -> bool:
        return not (
            self.missing_channels
            or self.failures
            or self.invalid_readings
            or self.validation_issues
        )

    @property
    def measurements(self) -> tuple[MeasurementRecord, ...]:
        return tuple(channel.record for channel in self.channels)

    @property
    def fail_limit_db(self) -> float:
        """The single publication boundary applied to every selected reading."""
        value = self.effective_criteria.get("fail_above_db")
        if value not in (None, ""):
            return float(value)
        model = normalize_switch_model(str(self.effective_criteria.get("model") or ""))
        return 0.8 if model == "OSX-100" else COC_FORMAL_LIMIT_DB

    @property
    def overridden_channels(self) -> tuple[CocPreparedChannel, ...]:
        return tuple(
            channel for channel in self.channels if channel.supplemental_override
        )

    @property
    def source_run_numbers(self) -> tuple[int, ...]:
        """Return runs that supplied the effective front-panel readings."""
        return self.contributing_run_numbers

    @property
    def supplemental_run_number(self) -> int | None:
        """Compatibility view for older callers that expected one supplement."""
        others = [
            number
            for number in self.contributing_run_numbers
            if number != self.base_run_number
        ]
        return others[-1] if len(others) == 1 else None


def prepare_coc(
    base_run: CocSourceRun,
    front_panel_channel_count: int,
    *,
    supplemental_run: CocSourceRun | Sequence[CocSourceRun] | None = None,
    compatible_runs: Sequence[CocSourceRun] = (),
    source_runs: Sequence[CocSourceRun] = (),
    completed_replacements: Sequence[Mapping[str, object]] = (),
    designated_spares: Sequence[int] = (),
    report_wavelengths_nm: Sequence[int] | None = None,
    fail_limit_override_db: float | None = None,
    admin_authorized: bool = False,
) -> CocPreparationResult:
    """Prepare a COC and advisory recovery options from compatible run history."""
    original_limit = _effective_fail_limit(base_run)
    if fail_limit_override_db is not None:
        if not admin_authorized:
            raise PermissionError("Administrator mode is required to override the COC failure limit.")
        fail_limit_override_db = float(fail_limit_override_db)
        if not math.isfinite(fail_limit_override_db) or fail_limit_override_db <= 0:
            raise ValueError("Enter a finite, positive COC failure limit in dB.")
        base_run = replace(base_run, criteria={
            **dict(base_run.criteria or {}), "fail_above_db": fail_limit_override_db,
        })
    count = int(front_panel_channel_count)
    wavelengths = report_wavelengths(_run_model(base_run), _run_mode(base_run), report_wavelengths_nm)
    if count < 1:
        raise ValueError("Front-panel channel count must be positive.")
    candidates = list(source_runs or compatible_runs)
    legacy_explicit_supplement = isinstance(supplemental_run, CocSourceRun)
    if not candidates and supplemental_run is not None:
        candidates = (
            [supplemental_run]
            if isinstance(supplemental_run, CocSourceRun)
            else list(supplemental_run)
        )
    all_sources = _unique_sources(base_run, candidates)
    validation_issues = list(_compatibility_issues(base_run, None))
    if any(
        issue.code in {
            "unsupported_wavelength_mode",
            "unsupported_supplemental_wavelength_mode",
            "unsupported_coc_model",
            "unsupported_coc_measurement_profile",
        }
        for issue in validation_issues
    ):
        return CocPreparationResult(
            front_panel_channel_count=count,
            channels=(),
            missing_channels=tuple(range(1, count + 1)),
            failures=(),
            invalid_readings=(),
            validation_issues=tuple(validation_issues),
            optimization_channels=(),
            optimization_recommendations=(),
            effective_criteria=dict(base_run.criteria or {}),
            base_run_number=base_run.run_number,
            template_capacity=45 if count <= 45 else 48,
            considered_run_numbers=(base_run.run_number,),
            report_wavelengths_nm=wavelengths,
            fail_limit_override_db=fail_limit_override_db,
            original_fail_limit_db=original_limit,
        )
    accepted_sources = [base_run]
    excluded_runs = []
    for candidate in all_sources:
        if candidate is base_run:
            continue
        issues = _compatibility_issues(base_run, candidate)
        if issues:
            if legacy_explicit_supplement:
                validation_issues.extend(issues)
                accepted_sources.append(candidate)
                continue
            excluded_runs.append(
                {
                    "run_number": candidate.run_number,
                    "source_identifier": candidate.source_identifier,
                    "codes": tuple(issue.code for issue in issues),
                    "reasons": tuple(issue.message for issue in issues),
                }
            )
            continue
        accepted_sources.append(candidate)

    replacements = _replacement_map(completed_replacements)
    selected_records = _select_latest_records(accepted_sources)

    prepared = []
    missing = []
    invalid = []
    failures = []
    assigned_ports: dict[int, int] = {}

    for logical_channel in range(1, count + 1):
        selected_entry = selected_records.get(logical_channel)
        selected = selected_entry[1] if selected_entry is not None else None
        if selected is None:
            missing.append(logical_channel)
            continue

        source = selected_entry[0]
        assert source is not None
        inferred = selected.physical_port is None
        physical_port = (
            logical_channel if selected.physical_port is None else int(selected.physical_port)
        )
        is_override = source.run_number != base_run.run_number
        expected_port = _effective_port(logical_channel, replacements)
        if inferred and expected_port != logical_channel:
            validation_issues.append(
                CocValidationIssue(
                    "stale_or_unverifiable_physical_port",
                    "Channel %d from Run %d has no persisted physical port, but "
                    "the current recorded mapping expects physical port %d."
                    % (logical_channel, source.run_number, expected_port),
                )
            )
        elif physical_port != expected_port:
            validation_issues.append(
                CocValidationIssue(
                    (
                        "unrecorded_physical_port_change"
                        if expected_port == logical_channel
                        else "stale_physical_port_mapping"
                    ),
                    "Channel %d from Run %d uses physical port %d, but the current "
                    "recorded mapping expects physical port %d."
                    % (logical_channel, source.run_number, physical_port, expected_port),
                )
            )

        if physical_port < 1:
            validation_issues.append(
                CocValidationIssue(
                    "invalid_physical_port",
                    "Channel %d has invalid physical port %d."
                    % (logical_channel, physical_port),
                )
            )
        previous_channel = assigned_ports.get(physical_port)
        if previous_channel is not None and previous_channel != logical_channel:
            validation_issues.append(
                CocValidationIssue(
                    "duplicate_active_physical_port",
                    "Physical port %d is assigned to both logical channels %d and %d."
                    % (physical_port, previous_channel, logical_channel),
                )
            )
        assigned_ports[physical_port] = logical_channel

        prepared_channel = CocPreparedChannel(
            record=selected,
            source_run_number=source.run_number,
            source_path=source.source_path,
            physical_port=physical_port,
            physical_port_inferred=inferred,
            supplemental_override=is_override,
            source_identifier=source.source_identifier,
            source_run_id=source.run_id,
            measurement_id=selected.measurement_id,
            attempt_number=selected.attempt_number,
            written_at_utc=selected.written_at_utc,
        )
        prepared.append(prepared_channel)
        for replacement in completed_replacements:
            logical = replacement.get("logical_channel", replacement.get("current_port"))
            if str(logical) != str(logical_channel):
                continue
            replaced_at = _measurement_timestamp(replacement.get("recorded_at_utc"))
            written_at = _measurement_timestamp(selected.written_at_utc)
            if replaced_at is not None and (written_at is None or written_at <= replaced_at):
                validation_issues.append(CocValidationIssue(
                    "replacement_retest_required",
                    "Channel %d requires an accepted measurement after its latest recorded replacement." % logical_channel,
                ))
        invalid.extend(_invalid_reading_issues(prepared_channel, wavelengths))
        failures.extend(
            _formal_failures(
                prepared_channel,
                _effective_fail_limit(base_run),
                wavelengths,
            )
        )

    warning_limit = _effective_warning_limit(base_run)
    fail_limit = _effective_fail_limit(base_run)
    optimization_channels = tuple(
        channel.record.channel
        for channel in prepared
        if _is_optimization_reading(channel.record, warning_limit, fail_limit, wavelengths)
    )
    recommendations = ()
    if (fail_limit_override_db is None and len(wavelengths) == 2
            and not missing and not invalid and not validation_issues):
        recommendations = _optimization_recommendations(
            prepared,
            accepted_sources,
            count,
            designated_spares,
            warning_limit=(warning_limit if warning_limit is not None else fail_limit),
            fail_limit=fail_limit,
            minimum_improvement=_effective_minimum_replacement_improvement(base_run),
            model=_run_model(base_run),
        )

    return CocPreparationResult(
        front_panel_channel_count=count,
        channels=tuple(prepared),
        missing_channels=tuple(missing),
        failures=tuple(failures),
        invalid_readings=tuple(invalid),
        validation_issues=tuple(validation_issues),
        optimization_channels=optimization_channels,
        optimization_recommendations=tuple(recommendations),
        effective_criteria=dict(base_run.criteria or {}),
        base_run_number=base_run.run_number,
        template_capacity=45 if count <= 45 or len(wavelengths) == 1 else 48,
        considered_run_numbers=tuple(
            source.run_number for source in accepted_sources
        ),
        contributing_run_numbers=tuple(
            sorted({channel.source_run_number for channel in prepared})
        ),
        excluded_runs=tuple(excluded_runs),
        report_wavelengths_nm=wavelengths,
        fail_limit_override_db=fail_limit_override_db,
        original_fail_limit_db=original_limit,
    )


def _index_last(
    measurements: Sequence[MeasurementRecord],
) -> dict[int, MeasurementRecord]:
    return {int(record.channel): record for record in measurements}


def _unique_sources(
    base_run: CocSourceRun,
    candidates: Sequence[CocSourceRun],
) -> tuple[CocSourceRun, ...]:
    result = []
    seen = set()
    for source in (base_run, *candidates):
        if not isinstance(source, CocSourceRun):
            continue
        key = source.source_identifier or ("run", source.run_id, source.run_number)
        if key in seen:
            continue
        seen.add(key)
        result.append(source)
    return tuple(result)


def _measurement_timestamp(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        timestamp = value
    else:
        try:
            timestamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        return None
    return timestamp.astimezone(timezone.utc)


def _measurement_sort_key(source, record, index):
    timestamp = _measurement_timestamp(getattr(record, "written_at_utc", None))
    measurement_id = getattr(record, "measurement_id", None)
    try:
        measurement_id = int(measurement_id) if measurement_id is not None else -1
    except (TypeError, ValueError):
        measurement_id = -1
    try:
        attempt = int(getattr(record, "attempt_number", 1) or 1)
    except (TypeError, ValueError):
        attempt = 1
    # A timestamp is authoritative when present. Legacy file records use a
    # deterministic run/attempt/order fallback rather than favorable loss.
    return (
        1 if timestamp is not None else 0,
        timestamp or datetime.min.replace(tzinfo=timezone.utc),
        source.run_number if timestamp is None else 0,
        attempt,
        measurement_id,
        index,
    )


def _select_latest_records(sources):
    selected = {}
    for source in sources:
        for index, record in enumerate(source.measurements):
            channel = int(record.channel)
            candidate = (_measurement_sort_key(source, record, index), source, record)
            prior = selected.get(channel)
            if prior is None or candidate[0] > prior[0]:
                selected[channel] = candidate
    return {
        channel: (value[1], value[2])
        for channel, value in selected.items()
    }


def _normalized_metadata(run: CocSourceRun, key: str) -> str:
    return str(run.metadata.get(key) or "").strip()


def _run_model(source_run: CocSourceRun) -> str:
    return normalize_switch_model(str((source_run.criteria or {}).get("model") or ""))


def _run_mode(source_run: CocSourceRun) -> str:
    return str(source_run.metadata.get("Wavelength mode") or "SM").strip().upper()


def _expected_wavelengths(wavelength_mode: str) -> tuple[int, int]:
    return (850, 1300) if str(wavelength_mode).upper() == "MM" else (1310, 1550)


def _effective_fail_limit(source_run: CocSourceRun) -> float:
    criteria = dict(source_run.criteria or {})
    value = criteria.get("fail_above_db")
    if value not in (None, ""):
        return float(value)
    return 0.8 if _run_model(source_run) == "OSX-100" else COC_FORMAL_LIMIT_DB


def _effective_warning_limit(source_run: CocSourceRun) -> float | None:
    criteria = dict(source_run.criteria or {})
    if not bool(criteria.get("warning_enabled", False)):
        return None
    value = criteria.get("warning_above_db")
    return None if value in (None, "") else float(value)


def _effective_minimum_replacement_improvement(source_run: CocSourceRun) -> float:
    criteria = dict(source_run.criteria or {})
    value = criteria.get("minimum_replacement_improvement_db")
    if value in (None, ""):
        return DEFAULT_MINIMUM_REPLACEMENT_IMPROVEMENT_DB
    return float(value)


def _compatibility_issues(
    base_run: CocSourceRun,
    supplemental_run: CocSourceRun | None,
) -> tuple[CocValidationIssue, ...]:
    # Run purpose is retained as provenance and reporting metadata, but it is
    # not a technical COC eligibility criterion.  Production-analysis scope
    # remains enforced by the reporting layer; this validator only evaluates
    # whether the selected measurements can form a valid COC.
    issues = []
    base_signatures = _measurement_signatures(base_run)
    base_mode = _run_mode(base_run)
    base_model = _run_model(base_run)
    if (base_model, base_mode) not in {
        ("OSX-100", "SM"),
        ("OSX-100", "MM"),
        ("OSX-150", "SM"),
    }:
        issues.append(
            CocValidationIssue(
                "unsupported_wavelength_mode",
                "COC generation supports OSX-100 SM/MM and OSX-150 SM runs only; "
                "OSX-150 MM is not supported.",
            )
        )
    if len(base_signatures) > 1:
        issues.append(
            CocValidationIssue(
                "mixed_base_measurement_profiles",
                "The base run contains mixed wavelength or source profiles.",
            )
        )
    elif base_signatures and next(iter(base_signatures)) != (
        base_mode,
        _expected_wavelengths(base_mode),
        "native",
    ):
        issues.append(
            CocValidationIssue(
                "unsupported_coc_measurement_profile",
                "COC generation requires native %s readings made with %s/%s nm sources."
                % (
                    base_mode,
                    _expected_wavelengths(base_mode)[0],
                    _expected_wavelengths(base_mode)[1],
                ),
            )
        )
    if base_model not in ("OSX-100", "OSX-150"):
        issues.append(
            CocValidationIssue(
                "unsupported_coc_model",
                "The approved bundled COC templates support OSX-100 and OSX-150 runs; "
                "the base run reports %s." % (base_model or "an unknown model"),
            )
        )
    if supplemental_run is None:
        return tuple(issues)
    per_channel = base_run.per_channel_hardware and supplemental_run.per_channel_hardware
    if (
        not per_channel
        and base_run.assignment_id is not None
        and supplemental_run.assignment_id is not None
        and base_run.assignment_id != supplemental_run.assignment_id
    ):
        issues.append(
            CocValidationIssue(
                "incompatible_assignment",
                "The runs belong to different active unit/switch assignments.",
            )
        )
    supplemental_mode = _run_mode(supplemental_run)
    supplemental_model = _run_model(supplemental_run)
    if (supplemental_model, supplemental_mode) not in {
        ("OSX-100", "SM"),
        ("OSX-100", "MM"),
        ("OSX-150", "SM"),
    }:
        issues.append(
            CocValidationIssue(
                "unsupported_supplemental_wavelength_mode",
                "The supplemental run must use an approved OSX-100 SM/MM or OSX-150 SM profile.",
            )
        )
    supplemental_signatures = _measurement_signatures(supplemental_run)
    if len(supplemental_signatures) > 1:
        issues.append(
            CocValidationIssue(
                "mixed_supplemental_measurement_profiles",
                "The supplemental run contains mixed wavelength or source profiles.",
            )
        )
    elif supplemental_signatures and next(iter(supplemental_signatures)) != (
        supplemental_mode,
        _expected_wavelengths(supplemental_mode),
        "native",
    ):
        issues.append(
            CocValidationIssue(
                "unsupported_coc_measurement_profile",
                "The supplemental run contains a non-native or mismatched wavelength profile.",
            )
        )
    elif (
        base_signatures
        and supplemental_signatures
        and base_signatures != supplemental_signatures
    ):
        issues.append(
            CocValidationIssue(
                "incompatible_measurement_profiles",
                "The selected runs use different wavelength, source, or "
                "measurement-classification profiles.",
            )
        )
    if supplemental_model != base_model or supplemental_mode != base_mode:
        issues.append(
            CocValidationIssue(
                "incompatible_measurement_profiles",
                "The selected runs must use the same switch model and wavelength mode.",
            )
        )
    for key, label, required in (
        ("Main board serial", "Main Board serial", True),
        ("Part number", "Part Number", False),
        ("Switch serial", "Switch serial", True),
        ("Operating band", "Operating band", True),
        ("Front panel channel count", "Front-panel channel count", False),
    ):
        if per_channel and key in ("Switch serial", "Operating band"):
            continue
        base_value = _normalized_metadata(base_run, key)
        supplemental_value = _normalized_metadata(supplemental_run, key)
        if required and (not base_value or not supplemental_value):
            issues.append(
                CocValidationIssue(
                    "missing_compatibility_metadata",
                    "%s must be recorded in both selected runs." % label,
                )
            )
        elif base_value and supplemental_value and base_value.casefold() != supplemental_value.casefold():
            issues.append(
                CocValidationIssue(
                    "incompatible_%s" % key.lower().replace(" ", "_"),
                    "%s does not match between Run %d (%s) and Run %d (%s)."
                    % (
                        label,
                        base_run.run_number,
                        base_value,
                        supplemental_run.run_number,
                        supplemental_value,
                    ),
                )
            )

    # Saved limits describe how a source run was assessed, not whether its raw
    # measurements exist. Select the newest compatible readings first, then
    # evaluate all of them against the report context's one criteria snapshot.
    # Model/mode, identity, assignment and band checks above still apply.
    return tuple(issues)


def _measurement_signatures(
    source_run: CocSourceRun,
) -> set[tuple[str, tuple[int, int], str]]:
    """Return the wavelength/source validity signatures present in one run."""
    return {
        (
            record.wavelength_mode,
            tuple(record.source_wavelengths_nm),
            record.measurement_classification,
        )
        for record in source_run.measurements
    }


def _replacement_map(
    completed_replacements: Sequence[Mapping[str, object]],
) -> dict[int, int]:
    result = {}
    for item in completed_replacements:
        try:
            current = int(item["current_port"])
            replacement = int(item["replacement_port"])
        except (KeyError, TypeError, ValueError):
            continue
        if current > 0 and replacement > 0:
            result[current] = replacement
    return result


def _effective_port(logical_channel: int, replacements: Mapping[int, int]) -> int:
    """Follow the append-only replacement chain for one logical channel."""
    current = int(logical_channel)
    visited = set()
    while current in replacements and current not in visited:
        visited.add(current)
        current = int(replacements[current])
    return current


def _rounded_loss(value: float) -> float:
    return float("%.4f" % float(value))


def _invalid_reading_issues(
    channel: CocPreparedChannel,
    wavelengths=None,
) -> tuple[CocValidationIssue, ...]:
    issues = []
    for wavelength in wavelengths or channel.record.opm_wavelengths_nm:
        try:
            value = channel.record.loss_for(wavelength)
        except (KeyError, TypeError, ValueError):
            issues.append(CocValidationIssue("missing_selected_wavelength", "Channel %d has no usable %d nm reading." % (channel.record.channel, wavelength)))
            continue
        if not math.isfinite(float(value)):
            issues.append(
                CocValidationIssue(
                    "non_finite_reading",
                    "Channel %d from Run %d has a non-finite %d nm reading."
                    % (channel.record.channel, channel.source_run_number, wavelength),
                )
            )
        elif _rounded_loss(value) < 0:
            issues.append(
                CocValidationIssue(
                    "negative_reading",
                    "Channel %d from Run %d has negative %d nm loss %.4f dB."
                    % (
                        channel.record.channel,
                        channel.source_run_number,
                        wavelength,
                        float(value),
                    ),
                )
            )
    return tuple(issues)


def _formal_failures(
    channel: CocPreparedChannel,
    fail_limit: float = COC_FORMAL_LIMIT_DB,
    wavelengths=None,
) -> tuple[CocFailure, ...]:
    failures = []
    for wavelength in wavelengths or channel.record.opm_wavelengths_nm:
        try:
            value = channel.record.loss_for(wavelength)
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(float(value)) and _rounded_loss(value) >= fail_limit:
            failures.append(
                CocFailure(
                    channel.record.channel,
                    wavelength,
                    float(value),
                    channel.source_run_number,
                    channel.physical_port,
                )
            )
    return tuple(failures)


def _is_optimization_reading(
    record: MeasurementRecord,
    warning_limit: float | None = COC_OPTIMIZATION_LIMIT_DB,
    fail_limit: float = COC_FORMAL_LIMIT_DB,
    wavelengths=None,
) -> bool:
    if warning_limit is None:
        return False
    try:
        values = tuple(_rounded_loss(record.loss_for(value)) for value in (wavelengths or record.opm_wavelengths_nm))
    except (KeyError, TypeError, ValueError):
        return False
    return any(
        warning_limit < value < fail_limit
        for value in values
    )


def _optimization_recommendations(
    prepared: Sequence[CocPreparedChannel],
    source_runs: Sequence[CocSourceRun],
    channel_count: int,
    designated_spares: Sequence[int],
    *,
    warning_limit: float,
    fail_limit: float,
    minimum_improvement: float,
    model: str,
) -> tuple[Mapping[str, object], ...]:
    assigned_ports = {channel.physical_port for channel in prepared}
    readings_by_port: dict[int, ReplacementReading] = {}
    latest_by_port = {}
    for source in source_runs:
        for record in source.measurements:
            port = record.physical_port
            if port is None:
                port = record.channel
            port = int(port)
            if port in assigned_ports:
                continue
            if not all(
                math.isfinite(float(value)) for value in record.ordered_losses
            ):
                continue
            key = _measurement_sort_key(source, record, 0)
            prior = latest_by_port.get(port)
            if prior is None or key > prior[0]:
                latest_by_port[port] = (key, record)
    for port, (_key, record) in latest_by_port.items():
        losses = record.ordered_losses
        readings_by_port[port] = ReplacementReading(
            port,
            float(losses[0]),
            float(losses[1]),
        )

    # Designated-spare membership is useful only when that port has a measured
    # reading; unmeasured spares cannot support an optimization recommendation.
    spare_ports = set()
    for value in designated_spares:
        try:
            port = int(value)
        except (TypeError, ValueError):
            continue
        if port > 0:
            spare_ports.add(port)
    extras = sorted(
        readings_by_port.values(),
        key=lambda reading: (reading.port not in spare_ports, reading.port),
    )
    production = [
        MeasurementRecord.from_wavelengths(
            channel.record.channel,
            dict(zip(channel.record.opm_wavelengths_nm, channel.record.ordered_losses)),
            physical_port=channel.physical_port,
            reference_snapshot=channel.record.reference_snapshot,
            wavelength_mode=channel.record.wavelength_mode,
        )
        for channel in prepared
    ]
    result = analyze_replacements(
        production,
        extras,
        channel_count,
        warning_limit,
        minimum_improvement=minimum_improvement,
        fail_limit=fail_limit,
        model=model,
        wavelengths=(
            prepared[0].record.opm_wavelengths_nm
            if prepared
            else (1310, 1550)
        ),
    )
    return tuple(result.get("recommendations", ()))


__all__ = [
    "COC_FORMAL_LIMIT_DB",
    "COC_OPTIMIZATION_LIMIT_DB",
    "CocFailure",
    "CocPreparationResult",
    "CocPreparedChannel",
    "CocSourceRun",
    "CocValidationIssue",
    "infer_front_panel_channel_count",
    "prepare_coc",
]
