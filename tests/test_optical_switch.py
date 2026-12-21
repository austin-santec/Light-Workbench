import unittest
from unittest.mock import patch

from pyvisa.errors import VisaIOError

from domain.models import ConnectionState, DeviceCategory
from domain.extra_ports import PhysicalPortRouteResult, PhysicalPortRouteStatus
from hardware.interfaces import LogicalChannelRouteResult
from hardware.optical_switch import (
    OSX150 as HardwareOSX150,
    SANTEC_OSX100_USB_PRODUCT_ID,
    SANTEC_OSX150_USB_PRODUCT_ID,
    SANTEC_SWITCH_USB_PRODUCT_IDS,
    SANTEC_USB_RESOURCE_QUERY,
    SantecSwitchProfile,
    SwitchIpAddressError,
    SwitchConnectionError,
    detect_santec_switch_model,
    parse_santec_usb_resource,
    resolve_santec_switch_profile,
)
from osx150_driver import OSX150
from tests.test_switch_boards import single_board_client


class OpticalSwitchAdapterTests(unittest.TestCase):
    def test_legacy_module_reexports_hardware_adapter(self):
        self.assertIs(OSX150, HardwareOSX150)

    def test_santec_resource_filter_accepts_known_usb_product_ids(self):
        self.assertTrue(
            HardwareOSX150._is_santec_usb_resource(
                "USB0::0x2428::0xD00D::SWITCH::INSTR"
            )
        )
        self.assertTrue(
            HardwareOSX150._is_santec_usb_resource(
                "usb0::0X2428::0xd003::SWITCH::INSTR"
            )
        )
        self.assertFalse(
            HardwareOSX150._is_santec_usb_resource(
                "USB0::0x1111::0xD00D::SWITCH::INSTR"
            )
        )
        self.assertFalse(
            HardwareOSX150._is_santec_usb_resource(
                "USB0::0x2428::0x1234::D003-SERIAL::INSTR"
            )
        )
        self.assertFalse(
            HardwareOSX150._is_santec_usb_resource(
                "TCPIP0::192.0.2.10::inst0::INSTR"
            )
        )

    def test_santec_usb_resource_parser_requires_structured_fields(self):
        self.assertEqual(
            parse_santec_usb_resource("USB0::0x2428::0xD003::18::INSTR"),
            (0x2428, 0xD003),
        )
        self.assertEqual(
            parse_santec_usb_resource("USB0::2428::d00d::SWITCH::INSTR"),
            (0x2428, 0xD00D),
        )
        self.assertIsNone(parse_santec_usb_resource("USB0::0x2428::D003"))
        self.assertIsNone(parse_santec_usb_resource("TCPIP0::0x2428::0xD003"))
        self.assertEqual(
            SANTEC_SWITCH_USB_PRODUCT_IDS,
            frozenset((SANTEC_OSX100_USB_PRODUCT_ID, SANTEC_OSX150_USB_PRODUCT_ID)),
        )

    def test_santec_model_detection_is_ready_for_future_profiles(self):
        self.assertEqual(
            detect_santec_switch_model("SANTEC,OSX-150,SW-1,1.0"),
            "OSX-150",
        )
        self.assertEqual(
            detect_santec_switch_model("SANTEC,OSX-100,SW-2,1.0"),
            "OSX-100",
        )
        self.assertIsNone(detect_santec_switch_model("SANTEC,UNKNOWN,SW-3,1.0"))
        self.assertEqual(
            detect_santec_switch_model("SANTEC,OSX,19107,02.12.67"),
            None,
        )

        generic = resolve_santec_switch_profile("SANTEC,OSX,19107,02.12.67")
        self.assertEqual(generic.model, "OSX-100")
        self.assertEqual(generic.detection_method, "legacy_generic_osx")
        self.assertIsNotNone(generic.profile)
        for raw_model in ("OSX-100", "OSX100", "OSX 100"):
            resolution = resolve_santec_switch_profile(
                "SANTEC,%s,SW-100,02.12.67" % raw_model
            )
            self.assertEqual(resolution.model, "OSX-100")
            self.assertEqual(resolution.detection_method, "explicit_model")

    def test_switch_identity_reports_model_and_connection_state(self):
        switch = HardwareOSX150()

        info = switch.get_device_info(state=ConnectionState.CONNECTED)

        self.assertEqual(info.category, DeviceCategory.OPTICAL_SWITCH)
        self.assertEqual(info.model, "Santec optical switch")
        self.assertEqual(info.state, ConnectionState.CONNECTED)

    def test_supported_profile_connects_and_preserves_identity(self):
        trace_events = []
        class Instrument:
            def __init__(self, identity):
                self.identity = identity
                self.closed = False

            def query(self, command):
                if command == "*IDN?":
                    return self.identity
                if command == "CFG:SWT:END?":
                    return "48"
                if command == "CLOSe?":
                    return "2"
                if command == ":SYSTem:COMMunicate:LAN:ADDRess?":
                    return '"192.0.2.15"'
                raise AssertionError("Unexpected VISA query: %s" % command)

            def write(self, command):
                self.last_write = command

            def close(self):
                self.closed = True

        class ResourceManager:
            def __init__(self):
                self.instrument = Instrument("SANTEC,OSX-150,SW-150,1.0")

            def list_resources(self, query):
                self.query = query
                return ("USB0::0x2428::0xD00D::SW-150::INSTR",)

            def open_resource(self, _address):
                return self.instrument

            def close(self):
                pass

        switch = HardwareOSX150(trace_callback=trace_events.append)
        with patch("hardware.optical_switch.pyvisa.ResourceManager", ResourceManager):
            switch.connect()

        info = switch.get_device_info(state=ConnectionState.CONNECTED)
        self.assertEqual(info.model, "OSX-150")
        self.assertEqual(info.serial_number, "SW-150")
        self.assertEqual(info.firmware_version, "1.0")
        self.assertEqual(info.configured_channel_count, 48)
        self.assertEqual(switch.resource_manager.query, SANTEC_USB_RESOURCE_QUERY)
        self.assertEqual(switch.write_termination, "\n")
        self.assertEqual(switch.get_ip_address(), "192.0.2.15")
        with patch("hardware.optical_switch.time.sleep"):
            self.assertEqual(
                switch.set_channel(2), LogicalChannelRouteResult(2, 2)
            )
        names = [item["event"] for item in trace_events]
        self.assertIn("switch_identity_probe", names)
        self.assertIn("switch_configuration_validated", names)
        self.assertIn("switch_connected", names)
        self.assertIn("switch_route_completed", names)
        switch.close()

    def test_ip_query_accepts_ipv6_and_rejects_unspecified_or_malformed_values(self):
        class Instrument:
            def __init__(self, response):
                self.response = response

            def query(self, command):
                self.command = command
                return self.response

        switch = HardwareOSX150()
        switch.model = "OSX-150"
        switch.profile = SantecSwitchProfile(model="OSX-150")
        switch.instrument = Instrument("2001:db8::15")
        self.assertEqual(switch.get_ip_address(), "2001:db8::15")

        for response in ("0.0.0.0", "", "not-an-ip"):
            with self.subTest(response=response):
                switch.instrument = Instrument(response)
                with self.assertRaises(SwitchIpAddressError):
                    switch.get_ip_address()

    def test_direct_physical_route_uses_ip_query_and_separate_cli_capability(self):
        class Instrument:
            def query(self, command):
                if command == ":SYSTem:COMMunicate:LAN:ADDRess?":
                    return '"192.0.2.15"'
                raise AssertionError(command)

        class CliRouter:
            def __init__(self):
                self.calls = []

            def route(self, address, physical_port, maximum_port):
                self.calls.append((address, physical_port, maximum_port))
                return PhysicalPortRouteResult(
                    physical_port,
                    PhysicalPortRouteStatus.ACKNOWLEDGED,
                    response="OK",
                    network_address=address,
                )

        router = CliRouter()
        switch = HardwareOSX150(cli_router=router, boards_client=single_board_client())
        switch.model = "OSX-150"
        switch.profile = SantecSwitchProfile(model="OSX-150")
        switch.instrument = Instrument()

        with patch("hardware.optical_switch.time.sleep"):
            result = switch.set_physical_port(49, 64)

        self.assertEqual(router.calls, [("192.0.2.15", 49, 64)])
        self.assertEqual(result.status, PhysicalPortRouteStatus.ACKNOWLEDGED)

    def test_logical_route_mismatch_blocks_measurement_contract(self):
        class Instrument:
            def write(self, command):
                self.command = command

            def query(self, command):
                self.query_command = command
                return "7"

        switch = HardwareOSX150()
        switch.model = "OSX-150"
        switch.profile = SantecSwitchProfile(model="OSX-150")
        switch.instrument = Instrument()

        with patch("hardware.optical_switch.time.sleep"):
            with self.assertRaisesRegex(
                RuntimeError, "reported logical channel 7"
            ):
                switch.set_channel(3)

        self.assertEqual(switch.instrument.command, "CLOSe 3")
        self.assertEqual(switch.instrument.query_command, "CLOSe?")

    def test_ip_query_reports_scpi_rejection_without_treating_it_as_visa_loss(self):
        class Instrument:
            def query(self, _command):
                return '-113,"Undefined header"'

        switch = HardwareOSX150()
        switch.model = "OSX-100"
        switch.profile = SantecSwitchProfile(model="OSX-100")
        switch.instrument = Instrument()
        with self.assertRaisesRegex(SwitchIpAddressError, "rejected the LAN IP query"):
            switch.get_ip_address()

    def test_crlf_firmware_reopens_after_lf_timeout_and_retains_ending(self):
        class Instrument:
            def __init__(self):
                self.closed = False
                self.commands = []

            def query(self, command):
                self.commands.append((command, self.write_termination))
                if self.write_termination != "\r\n":
                    raise VisaIOError(-1073807339)
                if command == "*IDN?":
                    return "SANTEC,OSX-150,NEW-FW,03.01.02"
                if command == "CLOSe?":
                    return "3"
                if command == "CFG:SWT:END?":
                    return "48"
                raise AssertionError(command)

            def write(self, command):
                self.commands.append((command, self.write_termination))

            def close(self):
                self.closed = True

        class ResourceManager:
            def __init__(self):
                self.sessions = []
                self.closed = False

            def list_resources(self, query):
                self.query = query
                return ("USB0::0x2428::0xD00D::SWITCH::INSTR",)

            def open_resource(self, _address):
                session = Instrument()
                self.sessions.append(session)
                return session

            def close(self):
                self.closed = True

        manager = ResourceManager()
        switch = HardwareOSX150()
        with patch("hardware.optical_switch.pyvisa.ResourceManager", return_value=manager):
            switch.connect()
        self.assertEqual(len(manager.sessions), 2)
        self.assertTrue(manager.sessions[0].closed)
        self.assertFalse(manager.sessions[1].closed)
        self.assertEqual(switch.write_termination, "\r\n")
        self.assertIn("SCPI write ending: CRLF", switch.get_device_info().transport_details)
        with patch("hardware.optical_switch.time.sleep"):
            self.assertEqual(
                switch.set_channel(3), LogicalChannelRouteResult(3, 3)
            )
        self.assertIn(("CLOSe 3", "\r\n"), manager.sessions[1].commands)
        switch.close()
        self.assertTrue(manager.sessions[1].closed)
        self.assertTrue(manager.closed)

    def test_direct_address_works_when_enumeration_is_empty(self):
        class Instrument:
            def query(self, command):
                return "SANTEC,OSX-150,SW-1,03.01.02" if command == "*IDN?" else "1"

            def close(self):
                pass

        class ResourceManager:
            def __init__(self):
                self.opened = []

            def list_resources(self):
                raise AssertionError("Direct VISA connection must precede enumeration")

            def open_resource(self, address):
                self.opened.append(address)
                return Instrument()

            def close(self):
                pass

        manager = ResourceManager()
        address = "USB0::0x2428::0xD00D::SW-1::INSTR"
        switch = HardwareOSX150(resource_address=address)
        with patch("hardware.optical_switch.pyvisa.ResourceManager", return_value=manager):
            switch.connect()
        self.assertEqual(manager.opened, [address])
        self.assertEqual(switch.get_device_info().resource_address, address)
        switch.close()

    def test_connection_does_not_query_current_channel(self):
        class Instrument:
            def __init__(self):
                self.closed = False

            def query(self, command):
                if command == "*IDN?":
                    return "SANTEC,OSX-150,SW-1,03.01.02"
                if command == "CFG:SWT:END?":
                    return "48"
                raise AssertionError("Unsafe startup query: %s" % command)

            def close(self):
                self.closed = True

        class ResourceManager:
            def __init__(self):
                self.sessions = []

            def list_resources(self, query):
                return ("USB0::0x2428::0xD00D::SWITCH::INSTR",)

            def open_resource(self, _address):
                instrument = Instrument()
                self.sessions.append(instrument)
                return instrument

            def close(self):
                pass

        manager = ResourceManager()
        switch = HardwareOSX150()
        with patch("hardware.optical_switch.pyvisa.ResourceManager", return_value=manager):
            switch.connect()
        self.assertEqual(len(manager.sessions), 1)
        self.assertIs(switch.instrument, manager.sessions[0])
        self.assertEqual(switch.write_termination, "\n")
        switch.close()

    def test_failed_probes_release_all_sessions_and_manager(self):
        class Instrument:
            def __init__(self):
                self.closed = False

            def query(self, _command):
                raise VisaIOError(-1073807339)

            def close(self):
                self.closed = True

        class ResourceManager:
            def __init__(self):
                self.sessions = []
                self.closed = False

            def list_resources(self, query):
                raise VisaIOError(-1073807339)

            def open_resource(self, _address):
                session = Instrument()
                self.sessions.append(session)
                return session

            def close(self):
                self.closed = True

        manager = ResourceManager()
        switch = HardwareOSX150(resource_address="USB0::SWITCH::INSTR")
        with patch("hardware.optical_switch.pyvisa.ResourceManager", return_value=manager):
            with self.assertRaisesRegex(RuntimeError, "either LF or CRLF"):
                switch.connect()
        self.assertEqual(len(manager.sessions), 2)
        self.assertTrue(all(session.closed for session in manager.sessions))
        self.assertTrue(manager.closed)

    def test_stale_direct_address_falls_back_to_discovered_switch(self):
        found = "USB0::0x2428::0xD00D::FOUND::INSTR"
        stale = "USB0::0x2428::0xD00D::STALE::INSTR"

        class Instrument:
            def query(self, command):
                return "SANTEC,OSX-150,FOUND,03.00.85" if command == "*IDN?" else "1"

            def close(self):
                pass

        class ResourceManager:
            def __init__(self):
                self.opened = []

            def list_resources(self, query):
                return (found,)

            def open_resource(self, address):
                self.opened.append(address)
                if address == stale:
                    raise VisaIOError(-1073807343)
                return Instrument()

            def close(self):
                pass

        manager = ResourceManager()
        switch = HardwareOSX150(resource_address=stale)
        with patch("hardware.optical_switch.pyvisa.ResourceManager", return_value=manager):
            switch.connect()
        self.assertEqual(manager.opened, [stale, stale, found])
        self.assertEqual(switch.address, found)
        switch.close()

    def test_stale_osx_150_address_falls_through_to_osx_100_discovery(self):
        stale = "USB0::0x2428::0xD00D::STALE::INSTR"
        found = "USB0::0x2428::0xD003::18::INSTR"
        opened = []

        class Instrument:
            def query(self, command):
                if command == "*IDN?":
                    return "SANTEC,OSX,18,02.11.29"
                if command == "CFG:SWT:END?":
                    return "25"
                raise AssertionError(command)

            def close(self):
                pass

        class ResourceManager:
            def list_resources(self, query):
                return (found,)

            def open_resource(self, address):
                opened.append(address)
                if address == stale:
                    raise VisaIOError(-1073807343)
                return Instrument()

            def close(self):
                pass

        switch = HardwareOSX150(last_known_address=stale)
        with patch(
            "hardware.optical_switch.pyvisa.ResourceManager",
            return_value=ResourceManager(),
        ):
            switch.connect()

        self.assertEqual(opened, [stale, stale, found])
        self.assertEqual(switch.address, found)
        self.assertEqual(switch.model, "OSX-100")
        self.assertEqual(switch.get_device_info().configured_channel_count, 25)
        switch.close()

    def test_explicit_osx_100_profile_connects_and_reports_legacy_metadata(self):
        class Instrument:
            def query(self, command):
                if command == "*IDN?":
                    return "SANTEC,OSX-100,SW-100,02.12.67"
                if command == "CFG:SWT:END?":
                    return "100"
                if command == "CLOSe?":
                    return "3"
                raise AssertionError(command)

            def write(self, command):
                self.last_write = command

            def close(self):
                pass

        class ResourceManager:
            def list_resources(self, query):
                return ("USB0::0x2428::0xD00D::SW-100::INSTR",)

            def open_resource(self, _address):
                return Instrument()

            def close(self):
                pass

        switch = HardwareOSX150()
        with patch("hardware.optical_switch.pyvisa.ResourceManager", ResourceManager):
            switch.connect()

        info = switch.get_device_info(state=ConnectionState.CONNECTED)
        self.assertEqual(info.model, "OSX-100")
        self.assertEqual(info.serial_number, "SW-100")
        self.assertEqual(info.configured_channel_count, 100)
        self.assertEqual(info.model_detection_method, "explicit_model")
        with patch("hardware.optical_switch.time.sleep"):
            self.assertEqual(
                switch.set_channel(3), LogicalChannelRouteResult(3, 3)
            )
        self.assertEqual(switch.instrument.last_write, "CLOSe 3")
        switch.close()

    def test_legacy_generic_osx_identity_connects_as_osx_100_with_warning(self):
        events = []

        class Instrument:
            def query(self, command):
                if command == "*IDN?":
                    return "SANTEC,OSX,19107,02.12.67"
                if command == "CFG:SWT:END?":
                    return "100"
                if command == "CLOSe?":
                    return "3"
                raise AssertionError(command)

            def write(self, command):
                self.last_write = command

            def close(self):
                pass

        class ResourceManager:
            def list_resources(self, query):
                return ("USB0::0x2428::0xD00D::SW-100::INSTR",)

            def open_resource(self, _address):
                return Instrument()

            def close(self):
                pass

        switch = HardwareOSX150(trace_callback=events.append)
        with patch("hardware.optical_switch.pyvisa.ResourceManager", ResourceManager):
            switch.connect()

        info = switch.get_device_info(state=ConnectionState.CONNECTED)
        self.assertEqual(info.model, "OSX-100")
        self.assertEqual(info.serial_number, "19107")
        self.assertEqual(info.firmware_version, "02.12.67")
        self.assertEqual(info.configured_channel_count, 100)
        self.assertEqual(info.model_detection_method, "legacy_generic_osx")
        self.assertIn("legacy generic", info.connection_warning)
        self.assertIn("legacy_generic_osx", info.transport_details)
        connected = next(item for item in events if item["event"] == "switch_connected")
        self.assertEqual(connected["model"], "OSX-100")
        self.assertEqual(connected["model_detection_method"], "legacy_generic_osx")
        switch.close()

    def test_automatic_osx_100_d003_discovery_connects_and_remembers_address(self):
        address = "USB0::0x2428::0xD003::18::INSTR"
        remembered = []
        events = []

        class Instrument:
            def query(self, command):
                if command == "*IDN?":
                    return "SANTEC,OSX,18,02.11.29"
                if command == "CFG:SWT:END?":
                    return "25"
                raise AssertionError(command)

            def close(self):
                pass

        class ResourceManager:
            def list_resources(self, query):
                self.query = query
                return (address,)

            def open_resource(self, _address):
                return Instrument()

            def close(self):
                pass

        manager = ResourceManager()
        switch = HardwareOSX150(
            address_observer=remembered.append,
            trace_callback=events.append,
        )
        with patch("hardware.optical_switch.pyvisa.ResourceManager", return_value=manager):
            switch.connect()

        info = switch.get_device_info(state=ConnectionState.CONNECTED)
        self.assertEqual(info.model, "OSX-100")
        self.assertEqual(info.serial_number, "18")
        self.assertEqual(info.firmware_version, "02.11.29")
        self.assertEqual(info.configured_channel_count, 25)
        self.assertEqual(remembered, [address])
        self.assertEqual(switch.address, address)
        self.assertIn(
            "switch_connected",
            [event["event"] for event in events],
        )
        switch.close()

    def test_unsupported_enumerated_usb_resource_is_traced_and_not_opened(self):
        unsupported = "USB0::0x2428::0x1234::18::INSTR"
        events = []

        class ResourceManager:
            def list_resources(self, query):
                return (unsupported,)

            def open_resource(self, _address):
                raise AssertionError("Unsupported USB product must not be opened")

            def close(self):
                pass

        switch = HardwareOSX150(trace_callback=events.append)
        with patch("hardware.optical_switch.pyvisa.ResourceManager", return_value=ResourceManager()):
            with self.assertRaises(SwitchConnectionError) as caught:
                switch.connect()

        self.assertIn("No supported Santec OSX USB resource", str(caught.exception))
        ignored = next(
            event
            for event in events
            if event["event"] == "switch_discovery_resource_ignored"
        )
        self.assertEqual(ignored["reason"], "unsupported_product_id")

    def test_unsupported_explicit_osx_model_is_rejected(self):
        class Instrument:
            def query(self, command):
                if command == "*IDN?":
                    return "SANTEC,OSX-200,SW-200,1.0"
                raise AssertionError(command)

            def close(self):
                pass

        class ResourceManager:
            def list_resources(self, query):
                return ("USB0::0x2428::0xD00D::SW-200::INSTR",)

            def open_resource(self, _address):
                return Instrument()

            def close(self):
                pass

        switch = HardwareOSX150()
        with patch("hardware.optical_switch.pyvisa.ResourceManager", ResourceManager):
            with self.assertRaisesRegex(RuntimeError, "OSX-200.*does not yet"):
                switch.connect()

    def test_zero_channel_configuration_preserves_identity_and_blocks_connection(self):
        class Instrument:
            closed = False

            def query(self, command):
                if command == "*IDN?":
                    return "SANTEC,OSX-150,12345678910,03.00.85"
                if command == "CFG:SWT:END?":
                    return "0"
                raise AssertionError(command)

            def close(self):
                self.closed = True

        class ResourceManager:
            def __init__(self):
                self.instrument = Instrument()
                self.closed = False

            def list_resources(self, query):
                self.query = query
                return ("USB0::0x2428::0xD00D::12345678910::INSTR",)

            def open_resource(self, _address):
                return self.instrument

            def close(self):
                self.closed = True

        manager = ResourceManager()
        switch = HardwareOSX150()
        with patch("hardware.optical_switch.pyvisa.ResourceManager", return_value=manager):
            with self.assertRaises(SwitchConnectionError) as caught:
                switch.connect()

        diagnostics = caught.exception.diagnostics
        self.assertEqual(diagnostics.serial_number, "12345678910")
        self.assertEqual(diagnostics.firmware_version, "03.00.85")
        self.assertEqual(diagnostics.configured_channel_count, 0)
        self.assertEqual(diagnostics.failed_command, "CFG:SWT:END?")
        self.assertEqual(diagnostics.raw_failed_response, "0")
        self.assertIn("configuration may have been cleared", str(caught.exception))
        self.assertTrue(manager.instrument.closed)
        self.assertTrue(manager.closed)

    def test_last_known_address_precedes_automatic_discovery_and_is_not_manual(self):
        address = "USB0::0x2428::0xD00D::KNOWN::INSTR"

        class Instrument:
            def query(self, command):
                return (
                    "SANTEC,OSX-150,KNOWN,03.00.85"
                    if command == "*IDN?" else "48"
                )

            def close(self):
                pass

        class ResourceManager:
            def __init__(self):
                self.opened = []

            def list_resources(self, query):
                raise AssertionError("A working last-known address avoids enumeration")

            def open_resource(self, candidate):
                self.opened.append(candidate)
                return Instrument()

            def close(self):
                pass

        manager = ResourceManager()
        switch = HardwareOSX150(last_known_address=address)
        with patch("hardware.optical_switch.pyvisa.ResourceManager", return_value=manager):
            switch.connect()
        self.assertEqual(manager.opened, [address])
        self.assertEqual(switch.get_device_info().discovery_method, "Last-known address")
        switch.close()

    def test_automatic_discovery_remembers_address_only_after_valid_connection(self):
        address = "USB0::0x2428::0xD00D::AUTO::INSTR"
        remembered = []

        class Instrument:
            def query(self, command):
                return (
                    "SANTEC,OSX-150,AUTO,03.00.85"
                    if command == "*IDN?" else "48"
                )

            def close(self):
                pass

        class ResourceManager:
            def list_resources(self, query):
                self.query = query
                return (address,)

            def open_resource(self, _address):
                return Instrument()

            def close(self):
                pass

        manager = ResourceManager()
        switch = HardwareOSX150(address_observer=remembered.append)
        with patch("hardware.optical_switch.pyvisa.ResourceManager", return_value=manager):
            switch.connect()
        self.assertEqual(manager.query, SANTEC_USB_RESOURCE_QUERY)
        self.assertEqual(remembered, [address])
        self.assertEqual(
            switch.get_device_info().discovery_method,
            "Automatic USB discovery",
        )
        switch.close()


if __name__ == "__main__":
    unittest.main()
