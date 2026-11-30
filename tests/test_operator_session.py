import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QSettings
from PyQt5.QtWidgets import QApplication, QDialog

from domain.operator_session import LAST_STATION_SETTING, OperatorSession
from ilm_app import MainWindow, main
from run_data import RunData
from ui.operator_session import OperatorSessionDialog


class OperatorSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.settings = QSettings(
            str(Path(self.temporary.name) / "settings.ini"), QSettings.IniFormat
        )

    def window(self):
        window = MainWindow(operator_session=OperatorSession("AT", 3))
        window.settings = self.settings
        self.addCleanup(window.close)
        return window

    def loaded_run(self, window):
        window.run_data = RunData(
            Path("historical.csv"), [],
            {"Tested by": "JB", "Station number": "7"},
        )
        window._restore_operator_setup()

    def test_validation_normalizes_initials_and_requires_positive_station(self):
        self.assertEqual(OperatorSession(" at ", 99), OperatorSession("AT", 99))
        for initials, station in [(" ", 1), ("AT", 0), ("AT", -1),
                                  ("AT", 10000), ("AT", True), ("AT", 1.5)]:
            with self.subTest(initials=initials, station=station):
                with self.assertRaises(ValueError):
                    OperatorSession(initials, station)

    def test_startup_dialog_always_blanks_initials_and_validates_input(self):
        dialog = OperatorSessionDialog(initials="OLD", station_number=99, startup=True)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.initials_edit.text(), "")
        self.assertEqual(dialog.station_spin.value(), 99)
        dialog.accept()
        self.assertIsNone(dialog.identity)
        self.assertTrue(dialog.error_label.text())
        dialog.initials_edit.setText(" at ")
        dialog.station_spin.setValue(0)
        dialog.accept()
        self.assertIsNone(dialog.identity)
        dialog.station_spin.setValue(2)
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertEqual(dialog.identity, OperatorSession("AT", 2))

    def test_invalid_saved_station_is_not_silently_accepted(self):
        for value in (None, "invalid", -5, 10000):
            dialog = OperatorSessionDialog(station_number=value, startup=True)
            self.assertEqual(dialog.station_spin.value(), 0)
            dialog.close()

    def test_session_is_read_only_in_setup_and_survives_workspace_clear(self):
        window = self.window()
        self.assertEqual(window.hardware_tested_by.text(), "AT")
        self.assertTrue(window.hardware_tested_by.isReadOnly())
        self.assertEqual(window._station_number_value(), 3)
        self.assertFalse(window.hardware_station_number.isEnabled())
        self.loaded_run(window)
        reference_session = window.reference_session
        manager = window.hardware_connection_manager
        self.assertTrue(window.clear_workspace(confirm=False))
        self.assertEqual(window.hardware_tested_by.text(), "AT")
        self.assertEqual(window._station_number_value(), 3)
        self.assertIs(window.reference_session, reference_session)
        self.assertIs(window.hardware_connection_manager, manager)
        self.assertEqual(window.operator_session, OperatorSession("AT", 3))

    def test_loaded_identity_remains_separate_from_current_session(self):
        window = self.window()
        self.loaded_run(window)
        self.assertEqual(window.hardware_tested_by.text(), "JB")
        self.assertEqual(window._station_number_value(), 7)
        self.assertEqual(window._operator_initials(), "AT")
        self.assertIn("AT", window.operator_session_label.text())
        self.assertIn("3", window.operator_session_label.text())
        with patch("ilm_app.OperatorSessionDialog") as dialog_type:
            dialog_type.return_value.exec_.return_value = QDialog.Accepted
            dialog_type.return_value.identity = OperatorSession("CD", 9)
            window.change_operator_session()
        self.assertEqual(window.operator_session, OperatorSession("CD", 9))
        self.assertEqual(window.hardware_tested_by.text(), "JB")
        self.assertEqual(window._station_number_value(), 7)
        self.assertEqual(window.run_data.metadata["Tested by"], "JB")
        self.assertEqual(self.settings.value(LAST_STATION_SETTING, type=int), 9)
        self.assertEqual(self.settings.allKeys(), [LAST_STATION_SETTING])
        window._restore_station_session_default()
        self.assertEqual(window.hardware_tested_by.text(), "CD")
        self.assertEqual(window._station_number_value(), 9)
        self.assertEqual(window.run_data.metadata["Tested by"], "JB")

    def test_menu_placement_and_cancel_preserves_session(self):
        window = self.window()
        names = [action.text() for action in window.menuBar().actions()]
        self.assertEqual(names[names.index("Help") - 1], "User")
        with patch("ilm_app.OperatorSessionDialog") as dialog_type:
            dialog_type.return_value.exec_.return_value = QDialog.Rejected
            window.change_operator_action.trigger()
        self.assertEqual(dialog_type.call_args.kwargs["initials"], "AT")
        self.assertEqual(dialog_type.call_args.kwargs["station_number"], 3)
        self.assertEqual(window.operator_session, OperatorSession("AT", 3))
        self.assertEqual(self.settings.allKeys(), [])

    def test_busy_states_prevent_identity_changes(self):
        window = self.window()
        for field in ("_database_write_request_in_flight", "database_pending_measurement",
                      "_pending_timing_finish", "_pending_timing_start"):
            with self.subTest(field=field):
                original = getattr(window, field)
                setattr(window, field, True)
                with patch("ilm_app.OperatorSessionDialog") as dialog_type, patch(
                    "ilm_app.QMessageBox.information"
                ):
                    window.change_operator_session()
                setattr(window, field, original)
                dialog_type.assert_not_called()
        with patch.object(window.hardware_connection_manager, "snapshot",
                          return_value=SimpleNamespace(owner="Live IL")):
            self.assertTrue(window._operator_session_busy())
        for controller in (window.hardware_controller, window.reference_controller):
            with patch.object(controller, "worker", MagicMock()):
                self.assertTrue(window._operator_session_busy())
        self.assertFalse(window._operator_session_busy())

    def test_busy_recheck_after_dialog_preserves_identity(self):
        window = self.window()
        with patch.object(window, "_operator_session_busy", side_effect=[False, True]), patch(
            "ilm_app.OperatorSessionDialog"
        ) as dialog_type, patch("ilm_app.QMessageBox.information"):
            dialog_type.return_value.exec_.return_value = QDialog.Accepted
            dialog_type.return_value.identity = OperatorSession("CD", 8)
            window.change_operator_session()
        self.assertEqual(window.operator_session, OperatorSession("AT", 3))
        self.assertEqual(self.settings.allKeys(), [])

    def test_mismatch_prompt_supports_new_continue_and_cancel(self):
        window = self.window()
        self.loaded_run(window)
        for selected, expected in [(0, "new"), (1, "continue"), (2, None)]:
            box = MagicMock()
            buttons = [object(), object(), object()]
            box.addButton.side_effect = buttons
            box.clickedButton.return_value = buttons[selected]
            with self.subTest(expected=expected), patch("ilm_app.QMessageBox", return_value=box):
                self.assertEqual(window._choose_session_mismatch_mode(), expected)
            self.assertEqual(window.run_data.metadata["Tested by"], "JB")

    def test_new_start_uses_session_and_decline_restores_loaded_identity(self):
        window = self.window()
        self.loaded_run(window)
        seen = []

        def decline_start(**kwargs):
            seen.append((window.hardware_tested_by.text(), window._station_number_value()))
            return False

        with patch.object(window, "choose_hardware_run_mode", return_value="new"), patch.object(
            window, "_authorize_hardware_start", side_effect=decline_start
        ) as authorize:
            window.start_hardware()
            self.assertTrue(authorize.called)
        self.assertEqual(seen, [("AT", 3)])
        self.assertEqual(window.hardware_tested_by.text(), "JB")
        self.assertEqual(window._station_number_value(), 7)

    def test_retest_mismatch_cancel_stops_before_preflight(self):
        window = self.window()
        self.loaded_run(window)
        with patch.object(window, "_choose_session_mismatch_mode", return_value=None), patch.object(
            window, "_authorize_hardware_start"
        ) as authorize:
            window.start_hardware(channels=[1], retest=True)
        authorize.assert_not_called()

    def test_new_run_from_retest_keeps_selected_channels(self):
        window = self.window()
        self.loaded_run(window)
        with (
            patch.object(window, "_choose_session_mismatch_mode", return_value="new"),
            patch.object(window, "_authorize_hardware_start", return_value=False),
        ):
            window.start_hardware(channels=[2, 5], retest=True)
        self.assertEqual(window.hardware_channel_ranges.text(), "2, 5")
        self.assertEqual(
            window.hardware_channel_mode.currentText(), "Specific channels/ranges"
        )

    def test_main_prompts_before_database_and_exit_never_constructs_window(self):
        with ExitStack() as stack:
            logger = stack.enter_context(patch("ilm_app.SupportLoggingService.create_default"))
            stack.enter_context(patch("ilm_app.set_support_logging_service"))
            stack.enter_context(patch("ilm_app.install_exception_hooks"))
            app = stack.enter_context(patch("ilm_app.QApplication"))
            app.return_value.exec_.return_value = 0
            stack.enter_context(patch("ilm_app.bundled_asset_path", return_value=None))
            stack.enter_context(patch("ilm_app.QSettings", return_value=self.settings))
            stack.enter_context(patch("ilm_app.sys.argv", ["ilm_app.py"]))
            dialog_type = stack.enter_context(patch("ilm_app.OperatorSessionDialog"))
            database = stack.enter_context(patch(
                "infrastructure.database.runtime.build_database_primary_workflow"
            ))
            main_window = stack.enter_context(patch("ilm_app.MainWindow"))
            dialog_type.return_value.exec_.return_value = QDialog.Rejected
            self.assertEqual(main(), 0)
            database.assert_not_called()
            main_window.assert_not_called()
            logger.return_value.shutdown.assert_called_once_with()

            dialog_type.return_value.exec_.return_value = QDialog.Accepted
            identity = OperatorSession("AT", 99)
            dialog_type.return_value.identity = identity
            self.assertEqual(main(), 0)
            self.assertIs(main_window.call_args.kwargs["operator_session"], identity)
            self.assertEqual(self.settings.value(LAST_STATION_SETTING, type=int), 99)
            self.assertEqual(main(), 0)
            self.assertTrue(dialog_type.call_args.kwargs["startup"])
            self.assertEqual(dialog_type.call_args.kwargs["station_number"], 99)
            self.assertNotIn("initials", dialog_type.call_args.kwargs)


if __name__ == "__main__":
    unittest.main()
