"""PyVISA adapter for supported Santec optical switches."""

import ipaddress
import logging
import re
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from enum import Enum
from datetime import datetime, timezone

import pyvisa

from domain.models import ConnectionState, DeviceCategory, DeviceInfo
from hardware.visa_errors import (
    SwitchCommunicationError,
    classify_switch_visa_error,
)
from hardware.santec_cli import SantecCliProfile, SantecCliRouter
from hardware.santec_band import SantecBandClient
from hardware.santec_boards import SantecBoardsClient
from hardware.santec_firmware import SantecFirmwareClient
from domain.extra_ports import PhysicalPortRouteResult, PhysicalPortRouteStatus
from domain.switch_band import BandConnectionError, SwitchBandState
from domain.switch_boards import (
    BOARD_LAYOUT_UNAVAILABLE_MESSAGE,
    MultiBoardCliUnsupportedError,
    SwitchBoardInventory,
    SwitchBoardLayoutResult,
    SwitchBoardScanResult,
)
from domain.switch_firmware import SwitchFirmwareInfo
from domain.switch_metadata import SwitchMetadataResult
from hardware.interfaces import LogicalChannelRouteResult


SWITCH_SETTLING_TIME_SECONDS = 0.25
MIN_SWITCH_CHANNEL = 1
SANTEC_USB_VENDOR_ID = "0x2428"
SANTEC_OSX100_USB_PRODUCT_ID = "0xD003"
SANTEC_OSX150_USB_PRODUCT_ID = "0xD00D"
# Compatibility alias: older callers used this name for the OSX-150 PID.
SANTEC_USB_PRODUCT_ID = SANTEC_OSX150_USB_PRODUCT_ID
SANTEC_SWITCH_USB_PRODUCT_IDS = frozenset(
    (SANTEC_OSX100_USB_PRODUCT_ID, SANTEC_OSX150_USB_PRODUCT_ID)
)
SANTEC_USB_RESOURCE_QUERY = "USB?*::INSTR"
SWITCH_WRITE_TERMINATIONS = ("\n", "\r\n")
LOG = logging.getLogger(__name__)


class SwitchDiscoveryMethod(str, Enum):
    """Ways a VISA address can enter the bounded discovery sequence."""

    MANUAL = "Manual address"
    LAST_KNOWN = "Last-known address"
    AUTOMATIC_USB = "Automatic USB discovery"


class SwitchConnectionStage(str, Enum):
    """Connection stages retained for operator-facing diagnostics."""

    DISCOVERY = "discovery"
    OPEN = "resource open"
    IDENTITY = "identity"
    MODEL = "model validation"
    CONFIGURATION = "configuration"
    READY = "ready"
    ROUTING = "channel routing"


@dataclass(frozen=True)
class SwitchConnectionDiagnostics:
    """Transient details from the most recent switch connection attempt."""

    discovery_method: str = ""
    resource_address: str = ""
    enumeration_error: str = ""
    raw_identity: str = ""
    manufacturer: str = ""
    model: str = ""
    serial_number: str = ""
    firmware_version: str = ""
    write_termination: str = ""
    configured_channel_count: int | None = None
    failure_stage: str = ""
    failed_command: str = ""
    raw_failed_response: str = ""
    user_message: str = ""
    connection_warning: str = ""
    model_detection_method: str = ""
    visa_status: str = ""
    status_code: int | None = None
    error_category: str = ""
    disconnection_certainty: str = ""
    recovery_action: str = ""


class SwitchConnectionError(RuntimeError):
    """A staged switch startup failure with preserved diagnostic context."""

    def __init__(self, diagnostics: SwitchConnectionDiagnostics):
        self.diagnostics = diagnostics
        super().__init__(diagnostics.user_message or "Optical switch connection failed.")


@dataclass(frozen=True)
class SantecSwitchProfile:
    """Command capabilities for one recognized Santec switch model."""

    model: str
    current_channel_query: str = "CLOSe?"
    configured_channel_query: str = "CFG:SWT:END?"
    channel_command: str = "CLOSe %d"
    ip_address_query: str = ":SYSTem:COMMunicate:LAN:ADDRess?"
    cli_profile: SantecCliProfile = field(default_factory=SantecCliProfile)


class SwitchIpAddressError(RuntimeError):
    """The switch answered the IP query without a usable network address."""


class SwitchModelDetection(str, Enum):
    """How a Santec switch model was resolved from its VISA identity."""

    EXPLICIT = "explicit_model"
    LEGACY_GENERIC_OSX = "legacy_generic_osx"
    MALFORMED_IDENTITY = "malformed_identity"


@dataclass(frozen=True)
class SantecSwitchProfileResolution:
    """Resolved model/profile information without opening a hardware session."""

    model: str = ""
    profile: SantecSwitchProfile | None = None
    detection_method: str = ""
    raw_model: str = ""


@dataclass(frozen=True)
class _IdentityProbe:
    instrument: object
    identity: str
    write_termination: str


# Keep recognition and command compatibility in one registry. Separate profile
# entries make it possible to diverge safely if a future firmware revision
# changes one model's commands.
SANTEC_SWITCH_PROFILES = {
    "OSX-100": SantecSwitchProfile(model="OSX-100"),
    "OSX-150": SantecSwitchProfile(model="OSX-150"),
}
NORMALIZED_SANTEC_MODEL_PATTERN = re.compile(r"OSX[- ]?(\d+)", re.IGNORECASE)
SCPI_ERROR_RESPONSE_PATTERN = re.compile(r'^-\d+\s*,\s*"')
USB_VISA_RESOURCE_PATTERN = re.compile(r"^USB\d*::", re.IGNORECASE)


def _parse_hex_resource_token(value: object) -> int | None:
    """Parse a VISA hexadecimal field with or without a ``0x`` prefix."""
    token = str(value or "").strip()
    if token.lower().startswith("0x"):
        token = token[2:]
    if not token or re.fullmatch(r"[0-9a-fA-F]+", token) is None:
        return None
    return int(token, 16)


def parse_santec_usb_resource(address: object) -> tuple[int, int] | None:
    """Return ``(vendor_id, product_id)`` for a well-formed USB VISA address.

    VISA resource fields are parsed individually so a serial number containing
    a product-ID-looking substring cannot make an unrelated resource appear to
    be a supported Santec switch.
    """
    resource = str(address or "").strip()
    if USB_VISA_RESOURCE_PATTERN.match(resource) is None:
        return None
    fields = resource.split("::")
    if len(fields) < 4:
        return None
    vendor_id = _parse_hex_resource_token(fields[1])
    product_id = _parse_hex_resource_token(fields[2])
    if vendor_id is None or product_id is None:
        return None
    return vendor_id, product_id


def detect_santec_switch_model(identity: object) -> str | None:
    """Extract a normalized model token from a Santec identity string."""
    _manufacturer, raw_model, _serial, _firmware = _identity_fields(identity)
    match = NORMALIZED_SANTEC_MODEL_PATTERN.fullmatch(
        re.sub(r"[\s_]+", "-", raw_model.strip().upper())
    )
    return "OSX-%s" % match.group(1) if match else None


def _identity_fields(identity: object) -> tuple[str, str, str, str]:
    fields = [field.strip() for field in str(identity or "").split(",")]
    fields.extend([""] * (4 - len(fields)))
    return fields[0], fields[1], fields[2], fields[3]


def resolve_santec_switch_profile(identity: object) -> SantecSwitchProfileResolution:
    """Resolve explicit and legacy-generic Santec OSX identities.

    Older OSX-100 firmware reports ``SANTEC,OSX,<serial>,<firmware>`` while
    newer firmware may report an explicit OSX-100 model.  The generic form is
    intentionally accepted only when the manufacturer, serial, and firmware
    fields are present; an incomplete identity must not be guessed.
    """
    manufacturer, raw_model, serial, firmware = _identity_fields(identity)
    normalized_model = raw_model.strip().upper().replace("_", "-")
    normalized_model = re.sub(r"\s+", "-", normalized_model)
    if not manufacturer.upper().startswith("SANTEC"):
        return SantecSwitchProfileResolution(raw_model=raw_model)

    if not raw_model or not serial or not firmware:
        return SantecSwitchProfileResolution(
            model=detect_santec_switch_model(identity) or raw_model.upper(),
            detection_method=SwitchModelDetection.MALFORMED_IDENTITY.value,
            raw_model=raw_model,
        )

    if normalized_model == "OSX":
        return SantecSwitchProfileResolution(
            model="OSX-100",
            profile=SANTEC_SWITCH_PROFILES["OSX-100"],
            detection_method=SwitchModelDetection.LEGACY_GENERIC_OSX.value,
            raw_model=raw_model,
        )

    match = NORMALIZED_SANTEC_MODEL_PATTERN.fullmatch(normalized_model)
    if not match:
        return SantecSwitchProfileResolution(
            model=normalized_model,
            detection_method=SwitchModelDetection.MALFORMED_IDENTITY.value,
            raw_model=raw_model,
        )

    model = "OSX-%s" % match.group(1)
    return SantecSwitchProfileResolution(
        model=model,
        profile=SANTEC_SWITCH_PROFILES.get(model),
        detection_method=SwitchModelDetection.EXPLICIT.value,
        raw_model=raw_model,
    )


def extract_santec_serial(identity: object) -> str:
    """Extract the serial field from the usual comma-separated VISA IDN."""
    return _identity_fields(identity)[2]


class SantecOpticalSwitch:
    """Manage a supported Santec OSX switch connected through USB VISA."""

    def __init__(
        self,
        resource_address: str = "",
        last_known_address: str = "",
        address_observer: Callable[[str], None] | None = None,
        trace_callback=None,
        cli_router=None,
        band_client=None,
        firmware_client=None,
        boards_client=None,
    ):
        self.resource_manager = None
        self.instrument = None
        self.address = None
        self.identity = None
        self.resource_address = resource_address.strip()
        self.last_known_address = last_known_address.strip()
        self.address_observer = address_observer
        self.write_termination = None
        self.model = "Santec optical switch"
        self.profile = None
        self._configured_channel_count = None
        self.connection_diagnostics = SwitchConnectionDiagnostics()
        self._enumeration_error = ""
        self._manual_address_failed = False
        self._last_failure = None
        self._trace_callbacks = []
        self._trace_metadata = {}
        self._routing_lock = threading.RLock()
        self._cli_router = cli_router
        self._band_client = band_client or SantecBandClient(trace_callback=self._trace)
        self._firmware_client = firmware_client or SantecFirmwareClient(trace_callback=self._trace)
        self._boards_client = boards_client or SantecBoardsClient(trace_callback=self._trace)
        # Board layout observed on the current verified connection only.
        # Connect, verification and close discard it (boards are replaceable).
        self._board_inventory: SwitchBoardInventory | None = None
        if trace_callback is not None:
            self._trace_callbacks.append(trace_callback)

    def add_trace_callback(self, callback):
        """Subscribe a failure-isolated structured hardware trace consumer."""
        if callback is not None and callback not in self._trace_callbacks:
            self._trace_callbacks.append(callback)

    def remove_trace_callback(self, callback):
        if callback in self._trace_callbacks:
            self._trace_callbacks.remove(callback)

    def set_trace_metadata(self, **metadata):
        self._trace_metadata.update(metadata)

    def _trace(self, event, **values):
        if not self._trace_callbacks:
            return
        payload = dict(self._trace_metadata)
        payload.update({
            "event": event,
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "device_category": "optical_switch",
        })
        payload.update(values)
        for callback in tuple(self._trace_callbacks):
            try:
                callback(dict(payload))
            except Exception:
                continue

    def _communication_error(
        self,
        error,
        *,
        operation: str,
        command: str = "",
        logical_channel: int | None = None,
    ) -> SwitchCommunicationError:
        """Translate one normal switch VISA failure at the hardware boundary."""
        classification = classify_switch_visa_error(
            error,
            operation=operation,
            command=command,
            model=self.model,
            resource_address=self.address or self.resource_address,
        )
        self._trace(
            "switch_communication_failed",
            operation=operation,
            command=command,
            logical_channel=logical_channel,
            status="error",
            status_code=classification.status_code,
            visa_status=classification.status_name,
            error_category=classification.category.value,
            disconnection_certainty=classification.disconnection_certainty,
            error=str(error),
            details=classification.recovery_action,
        )
        return SwitchCommunicationError(classification)

    @staticmethod
    def _is_santec_usb_resource(address: object) -> bool:
        """Return whether a VISA address has a supported Santec USB VID/PID."""
        identifiers = parse_santec_usb_resource(address)
        if identifiers is None:
            return False
        vendor_id, product_id = identifiers
        supported_product_ids = {
            int(value, 0) for value in SANTEC_SWITCH_USB_PRODUCT_IDS
        }
        return vendor_id == int(SANTEC_USB_VENDOR_ID, 0) and product_id in supported_product_ids

    @staticmethod
    def _usb_resource_filter_reason(address: object) -> str:
        """Explain why an enumerated USB resource was not a Santec candidate."""
        resource = str(address or "").strip()
        if USB_VISA_RESOURCE_PATTERN.match(resource) is None:
            return "not_usb_resource"
        identifiers = parse_santec_usb_resource(resource)
        if identifiers is None:
            return "malformed_usb_resource"
        vendor_id, product_id = identifiers
        if vendor_id != int(SANTEC_USB_VENDOR_ID, 0):
            return "unsupported_vendor_id"
        supported_product_ids = {
            int(value, 0) for value in SANTEC_SWITCH_USB_PRODUCT_IDS
        }
        if product_id not in supported_product_ids:
            return "unsupported_product_id"
        return "not_supported"

    @staticmethod
    def _configure_instrument(instrument, write_termination: str) -> None:
        """Set the bounded probe timeout and selected SCPI line ending."""
        instrument.timeout = 2000
        instrument.read_termination = "\n"
        instrument.write_termination = write_termination

    def _base_diagnostics(
        self,
        address: str = "",
        discovery_method: str = "",
        identity: str = "",
        termination: str = "",
    ) -> SwitchConnectionDiagnostics:
        manufacturer, _raw_model, serial, firmware = _identity_fields(identity)
        resolution = resolve_santec_switch_profile(identity)
        return SwitchConnectionDiagnostics(
            discovery_method=discovery_method,
            resource_address=address,
            enumeration_error=self._enumeration_error,
            raw_identity=identity,
            manufacturer=manufacturer,
            model=resolution.model,
            serial_number=serial,
            firmware_version=firmware,
            write_termination=(
                "CRLF" if termination == "\r\n" else "LF" if termination else ""
            ),
            model_detection_method=resolution.detection_method,
        )

    def _candidate_addresses(self) -> Iterator[tuple[str, str]]:
        """Yield manual, last-known, then targeted USB VISA resources once."""
        seen = set()
        for address, method in (
            (self.resource_address, SwitchDiscoveryMethod.MANUAL.value),
            (self.last_known_address, SwitchDiscoveryMethod.LAST_KNOWN.value),
        ):
            if address and address not in seen:
                seen.add(address)
                self._trace(
                    "switch_discovery_candidate",
                    resource_address=address,
                    discovery_method=method,
                    status="candidate",
                )
                yield address, method

        try:
            listed = self.resource_manager.list_resources(SANTEC_USB_RESOURCE_QUERY)
        except pyvisa.errors.VisaIOError as error:
            classification = classify_switch_visa_error(
                error,
                operation="enumerating USB VISA resources",
                command=SANTEC_USB_RESOURCE_QUERY,
                model="Santec optical switch",
            )
            self._enumeration_error = str(error)
            LOG.info("Santec USB VISA enumeration failed: %s", error)
            self._trace(
                "switch_discovery_failed",
                operation="list_resources",
                command=SANTEC_USB_RESOURCE_QUERY,
                status="error",
                status_code=classification.status_code,
                visa_status=classification.status_name,
                error_category=classification.category.value,
                disconnection_certainty=classification.disconnection_certainty,
                error=str(error),
                details=classification.recovery_action,
            )
            return

        candidates = {
            str(address)
            for address in listed
            if str(address) not in seen and self._is_santec_usb_resource(address)
        }
        if len(candidates) > 1:
            raise RuntimeError(
                "Multiple Santec switches were detected. Select the intended VISA "
                "address in configuration or connect only that unit before retrying."
            )
        for address in listed:
            address = str(address)
            if address in seen:
                continue
            if self._is_santec_usb_resource(address):
                seen.add(address)
                self._trace(
                    "switch_discovery_candidate",
                    resource_address=address,
                    discovery_method=SwitchDiscoveryMethod.AUTOMATIC_USB.value,
                    status="candidate",
                )
                yield address, SwitchDiscoveryMethod.AUTOMATIC_USB.value
            elif USB_VISA_RESOURCE_PATTERN.match(address) is not None:
                self._trace(
                    "switch_discovery_resource_ignored",
                    resource_address=address,
                    discovery_method=SwitchDiscoveryMethod.AUTOMATIC_USB.value,
                    reason=self._usb_resource_filter_reason(address),
                    status="ignored",
                )

    def _probe_identity(
        self,
        address: str,
        discovery_method: str,
    ) -> _IdentityProbe | None:
        """Try IDN with LF then CRLF, reopening after every failed attempt."""
        for termination in SWITCH_WRITE_TERMINATIONS:
            candidate = None
            keep_candidate = False
            try:
                candidate = self.resource_manager.open_resource(address)
                self._configure_instrument(candidate, termination)
                identity = candidate.query("*IDN?").strip()
                self._trace(
                    "switch_identity_probe",
                    operation="query",
                    command="*IDN?",
                    raw_response=identity,
                    response_length=len(identity),
                    resource_address=address,
                    discovery_method=discovery_method,
                    write_termination=("CRLF" if termination == "\r\n" else "LF"),
                    status="success",
                )
                manufacturer = identity.partition(",")[0].strip().upper()
                if manufacturer.startswith("SANTEC"):
                    keep_candidate = True
                    return _IdentityProbe(candidate, identity, termination)
                self._last_failure = replace(
                    self._base_diagnostics(
                        address, discovery_method, identity, termination
                    ),
                    failure_stage=SwitchConnectionStage.IDENTITY.value,
                    failed_command="*IDN?",
                    raw_failed_response=identity,
                    user_message=(
                        "The VISA resource at %s answered *IDN?, but it did not "
                        "identify itself as a Santec switch. Response: %r"
                        % (address, identity)
                    ),
                )
            except pyvisa.errors.VisaIOError as error:
                classification = classify_switch_visa_error(
                    error,
                    operation=(
                        "opening the VISA resource"
                        if candidate is None
                        else "querying *IDN?"
                    ),
                    command="*IDN?" if candidate is not None else "",
                    model="Santec optical switch",
                    resource_address=address,
                )
                stage = (
                    SwitchConnectionStage.OPEN.value
                    if candidate is None
                    else SwitchConnectionStage.IDENTITY.value
                )
                message = (
                    "A possible OSX switch was found at %s, but its VISA session "
                    "could not be opened.\n\n%s"
                    % (address, classification.operator_message)
                    if candidate is None
                    else "The USB/VISA resource at %s opened, but the switch did "
                    "not answer *IDN? using %s.\n\n%s"
                    % (
                        address,
                        "CRLF" if termination == "\r\n" else "LF",
                        classification.operator_message,
                    )
                )
                self._last_failure = replace(
                    self._base_diagnostics(address, discovery_method),
                    failure_stage=stage,
                    failed_command="*IDN?" if candidate is not None else "",
                    user_message=message,
                    visa_status=classification.status_name,
                    status_code=classification.status_code,
                    error_category=classification.category.value,
                    disconnection_certainty=classification.disconnection_certainty,
                    recovery_action=classification.recovery_action,
                )
                LOG.info(
                    "Switch identity probe failed at %s (%r): %s",
                    address,
                    termination,
                    error,
                )
                self._trace(
                    "switch_identity_probe",
                    operation="query",
                    command="*IDN?",
                    resource_address=address,
                    discovery_method=discovery_method,
                    write_termination=("CRLF" if termination == "\r\n" else "LF"),
                    status="error",
                    status_code=classification.status_code,
                    visa_status=classification.status_name,
                    error_category=classification.category.value,
                    disconnection_certainty=classification.disconnection_certainty,
                    error=str(error),
                    details=classification.recovery_action,
                )
            finally:
                if candidate is not None and not keep_candidate:
                    candidate.close()
        if discovery_method == SwitchDiscoveryMethod.MANUAL.value:
            self._manual_address_failed = True
        if self._last_failure is not None:
            self._last_failure = replace(
                self._last_failure,
                user_message=(
                    "The USB/VISA resource at %s did not answer *IDN? with "
                    "either LF or CRLF command endings. Check that no other "
                    "application is using the switch. Last technical result: %s"
                    % (address, self._last_failure.user_message)
                ),
            )
        return None

    def _configuration_error(
        self,
        diagnostics: SwitchConnectionDiagnostics,
        message: str,
        response: str = "",
    ) -> SwitchConnectionError:
        diagnostics = replace(
            diagnostics,
            failure_stage=SwitchConnectionStage.CONFIGURATION.value,
            failed_command=self.profile.configured_channel_query,
            raw_failed_response=response,
            user_message=message,
        )
        self.connection_diagnostics = diagnostics
        return SwitchConnectionError(diagnostics)

    def _read_and_validate_channel_count(
        self,
        diagnostics: SwitchConnectionDiagnostics,
    ) -> int:
        command = self.profile.configured_channel_query
        try:
            response = self.instrument.query(command).strip()
            self._trace(
                "switch_channel_count",
                operation="query",
                command=command,
                raw_response=response,
                response_length=len(response),
                status="success",
            )
        except pyvisa.errors.VisaIOError as error:
            classification = classify_switch_visa_error(
                error,
                operation="reading the configured channel count",
                command=command,
                model=self.model,
                resource_address=diagnostics.resource_address or self.address,
            )
            self._trace(
                "switch_channel_count",
                operation="query",
                command=command,
                status="error",
                status_code=classification.status_code,
                visa_status=classification.status_name,
                error_category=classification.category.value,
                disconnection_certainty=classification.disconnection_certainty,
                error=str(error),
                details=classification.recovery_action,
            )
            diagnostics = replace(
                diagnostics,
                visa_status=classification.status_name,
                status_code=classification.status_code,
                error_category=classification.category.value,
                disconnection_certainty=classification.disconnection_certainty,
                recovery_action=classification.recovery_action,
            )
            raise self._configuration_error(
                diagnostics,
                "%s connected and identified itself, but Light Workbench could "
                "not read its configured channel count.\n\n%s"
                % (self.model, classification.operator_message),
            ) from error

        if SCPI_ERROR_RESPONSE_PATTERN.match(response):
            raise self._configuration_error(
                diagnostics,
                "%s connected and identified itself, but it rejected the "
                "configured-channel query.\n\nCommand: %s\nResponse: %s\n\n"
                "Check the switch configuration and firmware compatibility. "
                "No channel command was sent." % (self.model, command, response),
                response,
            )

        try:
            channel_count = int(response)
        except ValueError as error:
            raise self._configuration_error(
                diagnostics,
                "%s connected and identified itself, but returned an unexpected "
                "configured channel count.\n\nCommand: %s\nResponse: %r\n\n"
                "No channel command was sent." % (self.model, command, response),
                response,
            ) from error

        diagnostics = replace(diagnostics, configured_channel_count=channel_count)
        if channel_count == 0:
            raise self._configuration_error(
                diagnostics,
                "Santec %s detected and identified successfully.\n\n"
                "Serial: %s\nFirmware: %s\nVISA address: %s\n"
                "Configured channels: %d\n\nThe switch does not currently have a "
                "usable channel configuration. The configuration may have been "
                "cleared during the firmware change. Restore or load the correct "
                "switch configuration, then reconnect. No channel command was sent."
                % (
                    self.model,
                    diagnostics.serial_number or "Unknown",
                    diagnostics.firmware_version or "Unknown",
                    diagnostics.resource_address,
                    channel_count,
                ),
                response,
            )
        if channel_count < 0:
            raise self._configuration_error(
                diagnostics,
                "%s connected and identified itself, but returned an invalid "
                "negative configured channel count.\n\nCommand: %s\nResponse: %r\n\n"
                "No channel command was sent."
                % (self.model, command, response),
                response,
            )
        self.connection_diagnostics = replace(
            diagnostics,
            configured_channel_count=channel_count,
            failure_stage=SwitchConnectionStage.READY.value,
        )
        self._trace(
            "switch_configuration_validated",
            configured_channel_count=channel_count,
            model=diagnostics.model,
            firmware=diagnostics.firmware_version,
            device_serial=diagnostics.serial_number,
            resource_address=diagnostics.resource_address,
            status="success",
        )
        return channel_count

    def _require_connection(self) -> None:
        if self.instrument is None:
            raise RuntimeError("The %s is not connected." % self.model)

    def get_device_info(
        self,
        state=ConnectionState.DISCONNECTED,
        error="",
    ) -> DeviceInfo:
        """Return switch identity and the latest transient connection details."""
        diagnostics = self.connection_diagnostics
        transport_parts = []
        if diagnostics.discovery_method:
            transport_parts.append("Discovery: %s" % diagnostics.discovery_method)
        if diagnostics.write_termination:
            transport_parts.append(
                "SCPI write ending: %s" % diagnostics.write_termination
            )
        if diagnostics.configured_channel_count is not None:
            transport_parts.append(
                "Configured channels: %d" % diagnostics.configured_channel_count
            )
        if diagnostics.enumeration_error:
            transport_parts.append(
                "VISA enumeration warning: %s" % diagnostics.enumeration_error
            )
        if diagnostics.model_detection_method:
            transport_parts.append(
                "Model detection: %s" % diagnostics.model_detection_method
            )
        return DeviceInfo(
            category=DeviceCategory.OPTICAL_SWITCH,
            manufacturer=diagnostics.manufacturer or "Santec",
            model=diagnostics.model or self.model or "Unknown optical switch",
            serial_number=diagnostics.serial_number or extract_santec_serial(self.identity),
            raw_identity=diagnostics.raw_identity or self.identity or "",
            resource_address=diagnostics.resource_address or self.address or "",
            state=state,
            error=error or diagnostics.user_message,
            transport_details="; ".join(transport_parts),
            firmware_version=diagnostics.firmware_version,
            configured_channel_count=diagnostics.configured_channel_count,
            discovery_method=diagnostics.discovery_method,
            failure_stage=diagnostics.failure_stage,
            failed_command=diagnostics.failed_command,
            raw_response=diagnostics.raw_failed_response,
            connection_warning=diagnostics.connection_warning,
            model_detection_method=diagnostics.model_detection_method,
        )

    def connect(self) -> None:
        """Discover, identify, and validate one supported Santec USB switch."""
        self._board_inventory = None
        self.resource_manager = pyvisa.ResourceManager()
        self._last_failure = None
        attempted_address = False
        try:
            for address, discovery_method in self._candidate_addresses():
                attempted_address = True
                probe = self._probe_identity(address, discovery_method)
                if probe is None:
                    continue

                resolution = resolve_santec_switch_profile(probe.identity)
                model = resolution.model or detect_santec_switch_model(probe.identity)
                profile = resolution.profile
                diagnostics = self._base_diagnostics(
                    address,
                    discovery_method,
                    probe.identity,
                    probe.write_termination,
                )
                if profile is None:
                    probe.instrument.close()
                    if model:
                        diagnostics = replace(
                            diagnostics,
                            failure_stage=SwitchConnectionStage.MODEL.value,
                            user_message=(
                                "A Santec %s was detected at %s, but Light Workbench "
                                "does not yet have a verified command profile for "
                                "that model." % (model, address)
                            ),
                        )
                    else:
                        diagnostics = replace(
                            diagnostics,
                            failure_stage=SwitchConnectionStage.MODEL.value,
                            user_message=(
                                "An unknown Santec optical switch was detected at %s. "
                                "Identity: %s" % (address, probe.identity)
                            ),
                        )
                    if resolution.detection_method == (
                        SwitchModelDetection.MALFORMED_IDENTITY.value
                    ):
                        diagnostics = replace(
                            diagnostics,
                            user_message=(
                                "The Santec switch at %s returned an incomplete or "
                                "malformed identity. Expected manufacturer, model, "
                                "serial number, and firmware fields. Identity: %s"
                                % (address, probe.identity)
                            ),
                        )
                    self._last_failure = diagnostics
                    self.connection_diagnostics = diagnostics
                    self._trace(
                        "switch_model_rejected",
                        manufacturer=diagnostics.manufacturer,
                        model=diagnostics.model,
                        device_serial=diagnostics.serial_number,
                        firmware=diagnostics.firmware_version,
                        resource_address=address,
                        discovery_method=discovery_method,
                        model_detection_method=diagnostics.model_detection_method,
                        raw_response=probe.identity,
                        status="error",
                    )
                    continue

                self.instrument = probe.instrument
                self.address = address
                self.identity = probe.identity
                self.write_termination = probe.write_termination
                self.model = profile.model
                self.profile = profile
                warning = ""
                if resolution.detection_method == (
                    SwitchModelDetection.LEGACY_GENERIC_OSX.value
                ):
                    warning = (
                        "The switch reported the legacy generic Santec model "
                        "identity 'OSX'. Light Workbench resolved it as OSX-100 "
                        "using the verified OSX-100 profile."
                    )
                if (
                    self._manual_address_failed
                    and discovery_method != SwitchDiscoveryMethod.MANUAL.value
                ):
                    warning = (warning + " " if warning else "") + (
                        "The saved manual switch address did not respond; Light "
                        "Workbench connected using %s at %s."
                        % (discovery_method.lower(), address)
                    )
                diagnostics = replace(
                    diagnostics,
                    connection_warning=warning,
                    model_detection_method=resolution.detection_method,
                )
                self._configured_channel_count = self._read_and_validate_channel_count(
                    diagnostics
                )
                if discovery_method == SwitchDiscoveryMethod.AUTOMATIC_USB.value:
                    self._remember_detected_address(address)
                LOG.info(
                    "Connected %s (%s) at %s using %s and %s",
                    self.model,
                    self.identity,
                    address,
                    discovery_method,
                    self.connection_diagnostics.write_termination,
                )
                self._trace(
                    "switch_connected",
                    manufacturer=diagnostics.manufacturer,
                    model=self.model,
                    device_serial=diagnostics.serial_number,
                    firmware=diagnostics.firmware_version,
                    raw_identity=diagnostics.raw_identity,
                    resource_address=address,
                    discovery_method=discovery_method,
                    configured_channel_count=self._configured_channel_count,
                    write_termination=self.connection_diagnostics.write_termination,
                    model_detection_method=diagnostics.model_detection_method,
                    connection_warning=diagnostics.connection_warning,
                    status="success",
                )
                return

            if self._last_failure is not None:
                raise SwitchConnectionError(self._last_failure)
            if self._enumeration_error:
                diagnostics = SwitchConnectionDiagnostics(
                    enumeration_error=self._enumeration_error,
                    failure_stage=SwitchConnectionStage.DISCOVERY.value,
                    user_message=(
                        "VISA could not enumerate USB instruments. Light Workbench "
                        "also tried any saved switch address. Check the VISA runtime "
                        "and USB driver. Technical error: %s" % self._enumeration_error
                    ),
                )
            else:
                diagnostics = SwitchConnectionDiagnostics(
                    failure_stage=SwitchConnectionStage.DISCOVERY.value,
                    user_message=(
                        "No supported Santec OSX USB resource was found. Light "
                        "Workbench accepts Santec VID 0x2428 with OSX-100 PID "
                        "0xD003 or OSX-150 PID 0xD00D. Confirm that the switch is "
                        "powered on, connected by USB, and visible to the installed "
                        "VISA runtime."
                    ),
                )
            if attempted_address and not diagnostics.resource_address:
                diagnostics = replace(
                    diagnostics,
                    resource_address=self.resource_address or self.last_known_address,
                )
            self.connection_diagnostics = diagnostics
            raise SwitchConnectionError(diagnostics)
        except SwitchConnectionError:
            self.close()
            raise
        except Exception:
            self.close()
            raise

    def _remember_detected_address(self, address: str) -> None:
        if self.address_observer is None:
            return
        try:
            self.address_observer(address)
        except Exception as error:
            LOG.warning("Could not remember detected switch address: %s", error)

    def current_logical_channel(self, requested_logical_channel: int | None = None) -> int:
        """Return the logical channel reported by ``CLOSe?``."""
        self._require_connection()
        command = self.profile.current_channel_query
        try:
            response = self.instrument.query(command).strip()
        except pyvisa.errors.VisaIOError as error:
            raise self._communication_error(
                error,
                operation="querying the active logical channel",
                command=command,
                logical_channel=requested_logical_channel,
            ) from error
        self._trace(
            "switch_logical_channel_query",
            operation="query",
            command=command,
            requested_logical_channel=requested_logical_channel,
            raw_response=response,
            response_length=len(response),
            status="success",
        )
        try:
            return int(response)
        except ValueError as error:
            raise RuntimeError(
                "%s did not report a valid active logical channel. Command: %s. "
                "Response: %r"
                % (self.model, command, response)
            ) from error

    def get_ip_address(self) -> str:
        """Read and validate the connected switch's configured LAN address."""
        self._require_connection()
        command = self.profile.ip_address_query
        try:
            response = self.instrument.query(command).strip()
        except pyvisa.errors.VisaIOError as error:
            raise self._communication_error(
                error,
                operation="querying the switch LAN IP address",
                command=command,
            ) from error

        self._trace(
            "switch_ip_query",
            operation="query",
            command=command,
            raw_response=response,
            response_length=len(response),
            status="response_received",
        )
        if SCPI_ERROR_RESPONSE_PATTERN.match(response):
            raise SwitchIpAddressError(
                "%s is connected, but it rejected the LAN IP query.\n\n"
                "Command: %s\nResponse: %s\n\n"
                "The switch may not support this command on its current firmware."
                % (self.model, command, response)
            )

        address_text = response.strip().strip('"').strip()
        if not address_text:
            raise SwitchIpAddressError(
                "%s returned an empty LAN IP address for command %s."
                % (self.model, command)
            )
        try:
            address = ipaddress.ip_address(address_text)
        except ValueError as error:
            raise SwitchIpAddressError(
                "%s returned an invalid LAN IP address: %r.\n\n"
                "Command: %s" % (self.model, address_text, command)
            ) from error
        if address.is_unspecified:
            raise SwitchIpAddressError(
                "%s returned an unspecified LAN IP address (%s). Configure the "
                "switch network settings before trying again."
                % (self.model, address)
            )

        normalized = str(address)
        self._trace(
            "switch_ip_query",
            operation="query",
            command=command,
            network_address=normalized,
            response_length=len(response),
            status="success",
        )
        return normalized

    def configured_channel_count(self) -> int:
        """Return the positive channel count validated during connection."""
        self._require_connection()
        if self._configured_channel_count is None:
            self._configured_channel_count = self._read_and_validate_channel_count(
                self.connection_diagnostics
            )
        return self._configured_channel_count

    def verify_connection(self) -> DeviceInfo:
        """Refresh identity and configuration without routing or changing settings."""
        with self._routing_lock:
            self._require_connection()
            self._board_inventory = None
            try:
                identity = self.instrument.query("*IDN?").strip()
            except pyvisa.errors.VisaIOError as error:
                raise self._communication_error(
                    error, operation="verifying switch identity", command="*IDN?"
                ) from error
            resolution = resolve_santec_switch_profile(identity)
            if resolution.profile is None:
                raise RuntimeError(
                    "The connected switch returned an unsupported or malformed identity."
                )
            diagnostics = self._base_diagnostics(
                self.address, self.connection_diagnostics.discovery_method,
                identity, self.write_termination,
            )
            if identity == self.identity:
                diagnostics = replace(
                    diagnostics,
                    connection_warning=self.connection_diagnostics.connection_warning,
                )
            self.identity = identity
            self.profile = resolution.profile
            self.model = resolution.profile.model
            self._configured_channel_count = self._read_and_validate_channel_count(
                diagnostics
            )
            self._trace(
                "switch_connection_verified", command="*IDN?", raw_identity=identity,
                device_serial=diagnostics.serial_number, model=self.model, status="success",
            )
            return self.get_device_info(state=ConnectionState.CONNECTED)

    def set_channel(self, channel: int):
        """Select a logical channel and confirm the logical route."""
        with self._routing_lock:
            self._require_connection()
            if channel < MIN_SWITCH_CHANNEL:
                raise ValueError(
                    "Switch channel must be %d or greater." % MIN_SWITCH_CHANNEL
                )

            command = self.profile.channel_command % channel
            started = time.perf_counter()
            try:
                self.instrument.write(command)
            except pyvisa.errors.VisaIOError as error:
                communication_error = self._communication_error(
                    error,
                    operation="routing logical channel %d" % channel,
                    command=command,
                    logical_channel=channel,
                )
                self._trace(
                    "switch_route_failed",
                    operation="write",
                    command=command,
                    logical_channel=channel,
                    status="error",
                    status_code=communication_error.classification.status_code,
                    visa_status=communication_error.classification.status_name,
                    error_category=communication_error.classification.category.value,
                    disconnection_certainty=(
                        communication_error.classification.disconnection_certainty
                    ),
                    error=str(error),
                    elapsed_ms=(time.perf_counter() - started) * 1000.0,
                )
                raise communication_error from error
            time.sleep(SWITCH_SETTLING_TIME_SECONDS)
            reported_channel = self.current_logical_channel(
                requested_logical_channel=channel
            )
            result = LogicalChannelRouteResult(channel, reported_channel)
            if not result.confirmed:
                self._trace(
                    "switch_route_confirmation_mismatch",
                    operation="set_channel",
                    command=command,
                    requested_logical_channel=channel,
                    reported_logical_channel=reported_channel,
                    status="error",
                    elapsed_ms=(time.perf_counter() - started) * 1000.0,
                )
                raise RuntimeError(
                    "%s reported logical channel %d after logical channel %d was "
                    "requested. The route was not confirmed."
                    % (self.model, reported_channel, channel)
                )
            self._trace(
                "switch_route_completed",
                operation="set_channel",
                command=command,
                requested_logical_channel=channel,
                reported_logical_channel=reported_channel,
                status="success",
                elapsed_ms=(time.perf_counter() - started) * 1000.0,
            )
            return result

    def _read_board_layout(self, address: str) -> SwitchBoardLayoutResult:
        """Return this connection's ``boards`` layout, querying it at most once.

        A failed query is not cached, so a later operation may retry it.
        Callers hold the routing lock.
        """
        if self._board_inventory is not None:
            return SwitchBoardLayoutResult(self._board_inventory)
        try:
            inventory = self._boards_client.query(address)
        except (OSError, ValueError, RuntimeError) as error:
            self._trace(
                "switch_board_layout_read",
                device_category="optical_switch",
                network_address=address,
                error_message=str(error)[:500],
                status="error",
            )
            return SwitchBoardLayoutResult(error=str(error))
        self._board_inventory = inventory
        self._trace(
            "switch_board_layout_read",
            device_category="optical_switch",
            network_address=address,
            details="%d board(s): %s"
            % (
                len(inventory.boards),
                ", ".join(
                    "%s %s (%s)" % (board.address, board.board_type, board.board_serial)
                    for board in inventory.boards
                ),
            ),
            status="success",
        )
        return SwitchBoardLayoutResult(inventory)

    def _raise_if_multi_board(self, address: str) -> None:
        """Refuse unprefixed CLI band/fw commands on multi-board units.

        On unit 19259 the unprefixed ``fw`` answered from different boards on
        different runs, so its replies cannot be attributed. An unreadable
        layout keeps today's read behavior for single-switch compatibility.
        """
        layout = self._read_board_layout(address)
        if layout.is_multi_board:
            raise MultiBoardCliUnsupportedError(layout.inventory)

    def get_board_layout(self) -> SwitchBoardLayoutResult:
        """Read the CLI board layout for a workflow check without raising.

        Worker callers go through the connection manager, which closes the
        switch on any raised error, so CLI failures are returned instead.
        Actual USB/VISA failures while reading the IP still propagate.
        """
        with self._routing_lock:
            self._require_connection()
            if self.model != "OSX-150":
                return SwitchBoardLayoutResult(
                    error="CLI board queries are available only for OSX-150."
                )
            try:
                address = self.get_ip_address()
            except SwitchCommunicationError:
                raise
            except (OSError, ValueError, RuntimeError) as error:
                return SwitchBoardLayoutResult(error=str(error))
            return self._read_board_layout(address)

    def scan_switch_boards(self) -> SwitchBoardScanResult:
        """Re-read ``boards`` and MEMSx board fw for Switch Setup, without raising.

        The cached layout is replaced, so later routing gates use this scan.
        Only commands from the capture are sent: ``boards`` and ``b<N> fw``
        for MEMSx boards named by this scan. USB/VISA failures while reading
        the IP still propagate.
        """
        with self._routing_lock:
            self._require_connection()
            if self.model != "OSX-150":
                return SwitchBoardScanResult(
                    SwitchBoardLayoutResult(
                        error="CLI board queries are available only for OSX-150."
                    )
                )
            try:
                address = self.get_ip_address()
            except SwitchCommunicationError:
                raise
            except (OSError, ValueError, RuntimeError) as error:
                return SwitchBoardScanResult(SwitchBoardLayoutResult(error=str(error)))
            self._board_inventory = None
            layout = self._read_board_layout(address)
            firmware, errors = {}, {}
            if layout.inventory is not None:
                for board in layout.inventory.boards:
                    if not board.is_mems:
                        continue
                    try:
                        firmware[board.number] = self._firmware_client.query(
                            address, board.number
                        )
                    except (OSError, ValueError, RuntimeError) as error:
                        errors[board.number] = str(error)
                        self._trace(
                            "switch_board_firmware_read",
                            device_category="optical_switch",
                            network_address=address,
                            details=board.address,
                            error_message=str(error)[:500],
                            status="error",
                        )
            return SwitchBoardScanResult(layout, firmware, errors)

    def _memsx_board(self, address: str, board_number: int):
        """Return the scanned MEMSx board, or raise: band commands go to no other board."""
        layout = self._read_board_layout(address)
        if layout.inventory is None:
            raise BandConnectionError(address, layout.blocking_message())
        board = next(
            (item for item in layout.inventory.boards if item.number == int(board_number)),
            None,
        )
        if board is None:
            raise BandConnectionError(address, "Board b%d is not in the latest scan." % int(board_number))
        if not board.is_mems:
            raise BandConnectionError(
                address, "b%d is %s; band registers apply only to MEMSx boards." % (board.number, board.board_type)
            )
        return board

    def get_board_band_states(self, board_numbers) -> dict:
        """Read band registers of MEMSx boards; never raises per board.

        Returns ``{board: SwitchBandState | Exception}``. USB/VISA failures
        while reading the IP still propagate.
        """
        with self._routing_lock:
            self._require_connection()
            if self.model != "OSX-150":
                raise ValueError("CLI band queries are available only for OSX-150.")
            address = self.get_ip_address()
            results = {}
            for number in board_numbers:
                try:
                    self._memsx_board(address, number)
                    results[int(number)] = self._band_client.detect(address, int(number))
                except (OSError, ValueError, RuntimeError) as error:
                    results[int(number)] = error
                    self._trace(
                        "switch_board_band_read",
                        device_category="optical_switch",
                        network_address=address,
                        details="b%d" % int(number),
                        error_message=str(error)[:500],
                        status="error",
                    )
            return results

    def read_board_current_band(self, board_number: int) -> int:
        """Read one MEMSx board's current band for save-time verification."""
        with self._routing_lock:
            self._require_connection()
            address = self.get_ip_address()
            self._memsx_board(address, board_number)
            return self._band_client.read(address, "mems.band", int(board_number))

    def set_physical_port(self, physical_port: int, maximum_port: int = 64):
        """Route one physical port through the isolated engineering CLI.

        The fixed ``b0 writereg mems.ch`` command is only correct on a
        confirmed single-board unit. On multi-board units b0 is the
        mechanical main selector, so the route is refused without sending it.
        """
        with self._routing_lock:
            self._require_connection()
            network_address = self.get_ip_address()
            layout = self._read_board_layout(network_address)
            if not layout.confirmed_single_board:
                return PhysicalPortRouteResult(
                    physical_port=int(physical_port),
                    status=PhysicalPortRouteStatus.FAILED,
                    detail=layout.blocking_message(),
                    network_address=network_address,
                )
            router = self._cli_router
            if router is None:
                router = SantecCliRouter(
                    self.profile.cli_profile,
                    trace_callback=self._trace,
                )
            result = router.route(network_address, physical_port, maximum_port)
            if result.permits_provisional_measurement or result.status.value == "unverified":
                time.sleep(SWITCH_SETTLING_TIME_SECONDS)
            return result

    def route_board_port(
        self,
        selector_output: int,
        board_number: int,
        local_port: int,
        maximum_local_port: int,
    ):
        """Route one multi-board extra port (``mot.gotoch`` then ``bN mems.ch``).

        The board must be a MEMSx board in the latest ``boards`` scan; the
        caller supplies the saved selector output and refuses customer-range
        local ports. Only the existing settling time is applied: readings stay
        provisional until the operator accepts them (decision D13).
        """
        with self._routing_lock:
            self._require_connection()
            if self.model != "OSX-150":
                raise ValueError("Board routing is available only for OSX-150.")
            network_address = self.get_ip_address()
            self._memsx_board(network_address, board_number)
            router = self._cli_router
            if router is None:
                router = SantecCliRouter(self.profile.cli_profile, trace_callback=self._trace)
            result = router.route_board(
                network_address, selector_output, board_number, local_port, maximum_local_port
            )
            if result.status.value != "failed":
                time.sleep(SWITCH_SETTLING_TIME_SECONDS)
            return result

    def get_cli_firmware(self) -> SwitchFirmwareInfo:
        """Read fw from the connected OSX-150 without altering its settings."""
        with self._routing_lock:
            self._require_connection()
            if self.model != "OSX-150":
                raise ValueError("CLI firmware queries are available only for OSX-150.")
            address = self.get_ip_address()
            self._raise_if_multi_board(address)
            return self._firmware_client.query(address)

    def get_connection_metadata(self) -> SwitchMetadataResult:
        """Read band and optional fw using one fresh IP for this operation only."""
        with self._routing_lock:
            self._require_connection()
            if self.model != "OSX-150":
                raise ValueError("CLI metadata is available only for OSX-150.")
            address = ""
            try:
                address = self.get_ip_address()
            except SwitchCommunicationError:
                raise
            except (OSError, ValueError, RuntimeError) as error:
                return SwitchMetadataResult(
                    band_error=BandConnectionError(address, str(error)),
                    firmware_error=error,
                )
            band, band_error, firmware, firmware_error = None, None, None, None
            layout = self._read_board_layout(address)
            if layout.is_multi_board:
                unsupported = MultiBoardCliUnsupportedError(layout.inventory)
                return SwitchMetadataResult(
                    band_error=BandConnectionError(address, str(unsupported)),
                    firmware_error=unsupported,
                )
            try:
                band = self._band_client.detect(address)
            except (OSError, ValueError, RuntimeError) as error:
                band_error = BandConnectionError(address, str(error))
            try:
                firmware = self._firmware_client.query(address)
            except (OSError, ValueError, RuntimeError) as error:
                firmware_error = error
            return SwitchMetadataResult(band, band_error, firmware, firmware_error)

    def get_band_state(self) -> SwitchBandState:
        """Read the declared register capabilities without routing a channel."""
        with self._routing_lock:
            address = ""
            try:
                self._require_connection()
                if self.model != "OSX-150":
                    raise ValueError("CLI band control is available only for OSX-150.")
                address = self.get_ip_address()
                self._raise_if_multi_board(address)
                return self._band_client.detect(address)
            except (OSError, ValueError) as error:
                raise BandConnectionError(address, str(error)) from error

    def change_band(self, target: str, value: int) -> SwitchBandState:
        with self._routing_lock:
            state = self.get_band_state()
            # Writes need a confirmed single-board layout; an unreadable layout
            # must not let an unprefixed writereg reach an unknown board.
            layout = self._read_board_layout(state.address)
            if not layout.confirmed_single_board:
                raise BandConnectionError(state.address, layout.blocking_message())
            try:
                return self._band_client.write(state.address, state, target, value)
            except (OSError, ValueError) as error:
                raise BandConnectionError(state.address, str(error)) from error

    def read_current_band(self) -> int:
        with self._routing_lock:
            # The run requests this only after detecting the dual-register board.
            self._require_connection()
            return self._band_client.read(self.get_ip_address(), "mems.band")

    def close(self) -> None:
        """Release both the instrument session and VISA resource manager."""
        self._board_inventory = None
        if self.instrument is not None:
            self.instrument.close()
            self.instrument = None

        if self.resource_manager is not None:
            self.resource_manager.close()
            self.resource_manager = None
        self._trace("switch_closed", status="success")


# Compatibility alias retained for existing imports and application test seams.
OSX150 = SantecOpticalSwitch


__all__ = [
    "MIN_SWITCH_CHANNEL",
    "OSX150",
    "SantecOpticalSwitch",
    "SantecSwitchProfile",
    "SantecSwitchProfileResolution",
    "SantecCliProfile",
    "SANTEC_SWITCH_PROFILES",
    "SANTEC_OSX100_USB_PRODUCT_ID",
    "SANTEC_OSX150_USB_PRODUCT_ID",
    "SANTEC_SWITCH_USB_PRODUCT_IDS",
    "SANTEC_USB_PRODUCT_ID",
    "SANTEC_USB_RESOURCE_QUERY",
    "SANTEC_USB_VENDOR_ID",
    "SWITCH_SETTLING_TIME_SECONDS",
    "SwitchConnectionDiagnostics",
    "SwitchConnectionError",
    "SwitchCommunicationError",
    "SwitchIpAddressError",
    "SwitchConnectionStage",
    "SwitchDiscoveryMethod",
    "SwitchModelDetection",
    "detect_santec_switch_model",
    "extract_santec_serial",
    "parse_santec_usb_resource",
    "resolve_santec_switch_profile",
]
