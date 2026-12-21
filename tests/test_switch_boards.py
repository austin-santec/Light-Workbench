"""CLI board inventory parsing and multi-board CLI safety gates (Stage 1)."""

import unittest
from unittest.mock import MagicMock, patch

from domain.extra_ports import (
    ExtraChannelRoutingMethod,
    ExtraPortPhaseStatus,
    PhysicalPortRouteStatus,
)
from domain.switch_band import BandConnectionError, SwitchBandState
from domain.switch_boards import (
    MultiBoardCliUnsupportedError,
    SwitchBoard,
    SwitchBoardInventory,
    SwitchBoardLayoutResult,
    parse_switch_boards,
)
from hardware.santec_boards import SantecBoardsClient
from hardware.optical_switch import SantecOpticalSwitch

# Captured from a multi-board OSX-150 on 2026-12-21.
CAPTURED_REPLY = (
    '{"b0":"12345, OPTx","b1":"10063, MEMSx","b2":"10054, MEMSx",'
    '"b3":"10085, MEMSx","b4":"10048, MEMSx"}'
)
OK_FOOTER = b"\x03\x00\x00\x04"


def single_board_inventory():
    return SwitchBoardInventory((SwitchBoard(0, "10001", "MEMSx"),))


def multi_board_inventory():
    return parse_switch_boards(CAPTURED_REPLY)


def single_board_client():
    """Boards fake for adapter tests that exercise single-switch CLI paths."""
    client = MagicMock()
    client.query.return_value = single_board_inventory()
    return client


def boards_client(inventory=None, error=None):
    client = MagicMock()
    if error is not None:
        client.query.side_effect = error
    else:
        client.query.return_value = inventory
    return client


class BoardsParserTests(unittest.TestCase):
    def test_captured_reply_parses_serials_types_and_order(self):
        inventory = parse_switch_boards(CAPTURED_REPLY)
        self.assertEqual(
            [(b.address, b.board_serial, b.board_type) for b in inventory.boards],
            [
                ("b0", "12345", "OPTx"),
                ("b1", "10063", "MEMSx"),
                ("b2", "10054", "MEMSx"),
                ("b3", "10085", "MEMSx"),
                ("b4", "10048", "MEMSx"),
            ],
        )
        self.assertTrue(inventory.is_multi_board)
        self.assertFalse(inventory.boards[0].is_mems)
        self.assertTrue(inventory.boards[1].is_mems)

    def test_boards_are_sorted_by_number_not_reply_order(self):
        inventory = parse_switch_boards(
            '{"b8":"1, MEMSx","b10":"2, MEMSx","b0":"3, OPTx"}'
        )
        self.assertEqual([b.number for b in inventory.boards], [0, 8, 10])

    def test_echo_and_prompt_lines_are_ignored(self):
        inventory = parse_switch_boards("boards\r\n" + CAPTURED_REPLY + "\r\n>")
        self.assertEqual(len(inventory.boards), 5)

    def test_single_board_is_not_multi_board(self):
        inventory = parse_switch_boards('{"b0":"10001, MEMSx"}')
        self.assertFalse(inventory.is_multi_board)

    def test_unknown_board_type_is_kept_without_band_capability(self):
        board = parse_switch_boards('{"b0":"1, NEWx"}').boards[0]
        self.assertEqual(board.board_type, "NEWx")
        self.assertFalse(board.is_mems)

    def test_malformed_replies_are_rejected(self):
        for reply in (
            "",
            "Error: unknown command",
            "{}",
            "[]",
            '{"b0":"12345"}',
            '{"b0":", OPTx"}',
            '{"b0":"12345, "}',
            '{"x0":"1, OPTx"}',
            '{"b0":1}',
            '{"b0":"1, OPTx"',
            '{"b0":"1, OPTx","b0":"2, MEMSx"}',
            '{"b1":"1, MEMSx","b01":"2, MEMSx"}',
            CAPTURED_REPLY + "\n" + CAPTURED_REPLY,
        ):
            with self.subTest(reply=reply):
                with self.assertRaises(ValueError):
                    parse_switch_boards(reply)


class FakeSocket:
    def __init__(self, response):
        self.chunks = [response]
        self.sent = []

    def settimeout(self, value):
        pass

    def sendall(self, payload):
        self.sent.append(payload)

    def recv(self, count):
        return self.chunks.pop(0) if self.chunks else b""

    def close(self):
        pass


class BoardsClientTests(unittest.TestCase):
    def test_sends_only_boards_and_strips_status_footer(self):
        connection = FakeSocket(CAPTURED_REPLY.encode() + b"\r\n" + OK_FOOTER)
        client = SantecBoardsClient(socket_factory=lambda *_: connection)
        inventory = client.query("192.0.2.15")
        self.assertEqual(connection.sent, [b"boards\r\n"])
        self.assertEqual(len(inventory.boards), 5)

    def test_nonzero_status_and_binary_replies_fail(self):
        for reply in (
            b"Error: unknown command\r\n\x03\xfb\xff\x04",
            b"\x01\x02\x03",
        ):
            with self.subTest(reply=reply):
                connection = FakeSocket(reply)
                client = SantecBoardsClient(socket_factory=lambda *_: connection)
                with self.assertRaises(ValueError):
                    client.query("192.0.2.15")


class AdapterGateTests(unittest.TestCase):
    def adapter(self, boards):
        adapter = SantecOpticalSwitch(
            band_client=MagicMock(),
            firmware_client=MagicMock(),
            cli_router=MagicMock(),
            boards_client=boards,
        )
        adapter.instrument = MagicMock()
        adapter.model = "OSX-150"
        adapter.get_ip_address = MagicMock(return_value="192.0.2.15")
        adapter._band_client.detect.return_value = SwitchBandState(
            "default_only", 0, address="192.0.2.15"
        )
        return adapter

    def assert_no_cli_band_fw_or_route(self, adapter):
        adapter._band_client.detect.assert_not_called()
        adapter._band_client.read.assert_not_called()
        adapter._band_client.write.assert_not_called()
        adapter._firmware_client.query.assert_not_called()
        adapter._cli_router.route.assert_not_called()

    def test_multi_board_metadata_sends_no_band_or_fw(self):
        adapter = self.adapter(boards_client(multi_board_inventory()))
        result = adapter.get_connection_metadata()
        self.assertIsNone(result.band)
        self.assertIsNone(result.firmware)
        self.assertIsInstance(result.band_error, BandConnectionError)
        self.assertIsInstance(result.firmware_error, MultiBoardCliUnsupportedError)
        self.assertIn("5 CLI boards", str(result.band_error))
        self.assert_no_cli_band_fw_or_route(adapter)

    def test_multi_board_band_state_firmware_and_writes_are_refused(self):
        adapter = self.adapter(boards_client(multi_board_inventory()))
        with self.assertRaises(BandConnectionError):
            adapter.get_band_state()
        with self.assertRaises(MultiBoardCliUnsupportedError):
            adapter.get_cli_firmware()
        with self.assertRaises(BandConnectionError):
            adapter.change_band("default", 1)
        self.assert_no_cli_band_fw_or_route(adapter)

    def test_multi_board_physical_route_fails_without_sending_b0_command(self):
        adapter = self.adapter(boards_client(multi_board_inventory()))
        with patch("hardware.optical_switch.time.sleep") as sleep:
            result = adapter.set_physical_port(289, 512)
        self.assertEqual(result.status, PhysicalPortRouteStatus.FAILED)
        self.assertIn("5 CLI boards", result.detail)
        self.assertFalse(result.permits_provisional_measurement)
        sleep.assert_not_called()
        self.assert_no_cli_band_fw_or_route(adapter)

    def test_unreadable_layout_blocks_routes_and_writes_but_keeps_reads(self):
        adapter = self.adapter(boards_client(error=TimeoutError("no reply")))
        result = adapter.set_physical_port(49, 64)
        self.assertEqual(result.status, PhysicalPortRouteStatus.FAILED)
        self.assertIn("could not be confirmed", result.detail)
        adapter._cli_router.route.assert_not_called()
        with self.assertRaises(BandConnectionError):
            adapter.change_band("default", 1)
        adapter._band_client.write.assert_not_called()
        # Reads keep the existing single-switch behavior.
        metadata = adapter.get_connection_metadata()
        self.assertIsNotNone(metadata.band)
        adapter._firmware_client.query.assert_called_once_with("192.0.2.15")

    def test_single_board_keeps_existing_commands(self):
        adapter = self.adapter(single_board_client())
        adapter._cli_router.route.return_value.permits_provisional_measurement = False
        adapter._cli_router.route.return_value.status.value = "failed"
        adapter.get_connection_metadata()
        adapter.set_physical_port(49, 64)
        adapter._band_client.detect.assert_called_once_with("192.0.2.15")
        adapter._firmware_client.query.assert_called_once_with("192.0.2.15")
        adapter._cli_router.route.assert_called_once_with("192.0.2.15", 49, 64)

    def test_layout_is_read_once_per_connection_and_cleared_on_close(self):
        boards = single_board_client()
        adapter = self.adapter(boards)
        adapter._cli_router.route.return_value.permits_provisional_measurement = False
        adapter._cli_router.route.return_value.status.value = "failed"
        adapter.get_connection_metadata()
        adapter.set_physical_port(49, 64)
        adapter.get_band_state()
        self.assertEqual(boards.query.call_count, 1)
        adapter.resource_manager = None
        adapter.close()
        adapter.instrument = MagicMock()
        adapter.get_band_state()
        self.assertEqual(boards.query.call_count, 2)

    def test_failed_layout_read_is_retried_by_the_next_operation(self):
        boards = boards_client(error=TimeoutError("no reply"))
        adapter = self.adapter(boards)
        adapter.get_board_layout()
        boards.query.side_effect = None
        boards.query.return_value = single_board_inventory()
        self.assertTrue(adapter.get_board_layout().confirmed_single_board)
        self.assertEqual(boards.query.call_count, 2)

    def test_get_board_layout_reports_errors_without_raising(self):
        adapter = self.adapter(boards_client(error=ValueError("Unrecognized")))
        layout = adapter.get_board_layout()
        self.assertIsNone(layout.inventory)
        self.assertIn("Unrecognized", layout.error)
        adapter.model = "OSX-100"
        self.assertIsNone(adapter.get_board_layout().inventory)


class WorkerGateTests(unittest.TestCase):
    def worker(self, layout, **kwargs):
        from application.measurement_worker import MeasurementWorker
        from tests.test_measurement_worker import ExtraPortSwitch, FakePowerMeter

        switch = ExtraPortSwitch()
        switch.get_board_layout = lambda: layout
        worker = MeasurementWorker(
            FakePowerMeter(),
            switch,
            kwargs.pop("channels", None),
            {1310: 0.72, 1550: 0.28},
            front_panel_channel_count=2,
            extra_channel_routing_method=ExtraChannelRoutingMethod.CLI_DIRECT,
            extra_port_safety_limit=4,
            **kwargs,
        )
        worker.operator_required.connect(lambda *_args: worker.continue_current())
        worker.reading_ready.connect(lambda *_args: worker.write_current())
        return worker, switch

    def test_multi_board_full_pass_does_not_offer_cli_extras(self):
        worker, switch = self.worker(
            SwitchBoardLayoutResult(multi_board_inventory()),
            offer_extra_ports=True,
        )
        offers, phases = [], []
        worker.extra_port_offer_required.connect(
            lambda _count, details: offers.append(details)
        )
        worker.extra_port_phase_changed.connect(
            lambda status, _candidate, details: phases.append((status, details))
        )
        worker.run()
        self.assertEqual(offers, [])
        self.assertEqual(switch.physical_routes, [])
        self.assertEqual(switch.logical_routes, [1, 2])
        self.assertIn(
            (ExtraPortPhaseStatus.NOT_OFFERED.value, "multi_board_unit"),
            [(status, details.get("reason")) for status, details in phases],
        )

    def test_multi_board_extra_only_fails_with_explanation(self):
        worker, switch = self.worker(
            SwitchBoardLayoutResult(multi_board_inventory()),
            channels=[],
            extra_only=True,
        )
        failures = []
        worker.failed.connect(failures.append)
        worker.run()
        self.assertEqual(switch.physical_routes, [])
        self.assertEqual(len(failures), 1)
        self.assertIn("5 CLI boards", str(failures[0]))

    def test_confirmed_single_board_still_offers_extras(self):
        worker, switch = self.worker(
            SwitchBoardLayoutResult(single_board_inventory()),
            offer_extra_ports=True,
        )
        offers = []
        worker.extra_port_offer_required.connect(
            lambda _count, details: (
                offers.append(details),
                worker.choose_extra_port_testing(False),
            )
        )
        worker.run()
        self.assertEqual(len(offers), 1)


if __name__ == "__main__":
    unittest.main()
