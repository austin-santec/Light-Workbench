import os
import threading
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtWidgets import QApplication, QDialog

from application.database_primary_workflow import DatabasePrimaryRunWorkflow
from application.run_lifecycle_workflow import DatabaseRunUnavailableError
from domain.database_records import SwitchSpec, UnitSpec, RunVoidInfo
from domain.run_data import RunData
from infrastructure.database.memory_repositories import InMemoryRepositories
from ui.coc_snapshot_loader import read_coc_snapshot


class CurrentDatabaseCocTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.repositories = InMemoryRepositories()
        self.workflow = DatabasePrimaryRunWorkflow(self.repositories, lambda: SimpleNamespace(ready=True))
        self.now = datetime(2026, 12, 18, tzinfo=timezone.utc)

    def start(self, serial="SW-CURRENT", purpose="production"):
        return self.workflow.start_new_run(
            unit_spec=UnitSpec("MB-COC", "OSX-150-1A-002-09-FA-00B-2H", 2, "OSX-150"),
            switch_spec=SwitchSpec(serial, "OSX-150", 4, "test"),
            installed_by="AT", initial_channel_map={1: 1, 2: 2}, tested_by="AT",
            wavelength_mode="SM", operating_band="O band", application_version="test",
            measurement_hardware={"planned_channels": [1, 2], "source_wavelengths_nm": [1310, 1550]},
            limit_snapshot={"model": "OSX-150", "fail_above_db": 2.5},
            part_number_snapshot="OSX-150-1A-002-09-FA-00B-2H", front_panel_channel_count=2,
            station_number=99, run_purpose=purpose, allow_new_hardware_pairing=True,
        )

    def write(self, context, channel, loss=.7, seconds=0):
        return self.workflow.measurements.commit(self.workflow.measurements.prepare_measurement(
            run_id=context.run.run_id, logical_channel=channel, physical_port=channel,
            wavelength_1_nm=1310, wavelength_1_il_db=loss, wavelength_2_nm=1550, wavelength_2_il_db=.8,
            reference_snapshot={"snapshot_id": "test"}, written_by="AT",
            written_at_utc=self.now + timedelta(seconds=seconds),
        ))

    def window(self, context):
        from ilm_app import MainWindow
        window = MainWindow(database_workflow=self.workflow)
        self.addCleanup(window.close)
        window.database_run_context = context
        window.run_data = RunData(Path("database-run"), list(context.snapshot.measurements), dict(context.snapshot.metadata))
        return window

    def test_fresh_sources_include_runs_after_displayed_run_and_later_commits(self):
        first = self.start()
        self.write(first, 1)
        window = self.window(first)
        options = window._current_coc_run_options()
        self.assertEqual([option.source.run_number for option in options], [1])
        initial = window._coc_preparation_snapshot
        second = self.start(purpose="engineering")
        self.write(second, 2, seconds=1)
        options = window._current_coc_run_options()
        self.assertEqual([option.source.run_number for option in options], [1, 2])
        self.assertEqual(window._coc_preparation_snapshot.context_run_id, second.run.run_id)
        self.assertNotEqual(initial.fingerprint, window._coc_preparation_snapshot.fingerprint)
        self.assertEqual(window.database_run_context.run.run_id, first.run.run_id)
        # A later retest in the older-numbered run must win by actual write UTC.
        self.write(first, 2, loss=2.6, seconds=2)
        options = window._current_coc_run_options()
        from domain.coc_preparation import prepare_coc
        result = prepare_coc(options[1].source, 2, source_runs=(options[0].source,))
        self.assertFalse(result.eligible)
        self.assertEqual(result.failures[0].source_run_number, 1)
        self.assertEqual(window.database_run_context.run.run_id, first.run.run_id)

    def test_fingerprint_is_stable_without_changes_and_tracks_voiding(self):
        first = self.start()
        self.write(first, 1)
        second = self.start()
        self.write(second, 2, seconds=1)
        before = self.workflow.load_coc_snapshot(first.unit.unit_id)
        unchanged = self.workflow.load_coc_snapshot(first.unit.unit_id)
        self.assertEqual(before.fingerprint, unchanged.fingerprint)
        record = self.repositories.runs[second.run.run_id]
        self.repositories.runs[record.run_id] = replace(
            record, analysis_status="excluded", void_info=RunVoidInfo(self.now, "AT", "test void"))
        after = self.workflow.load_coc_snapshot(first.unit.unit_id)
        self.assertNotEqual(before.fingerprint, after.fingerprint)
        self.assertEqual([ctx.run.run_id for ctx in after.contexts], [first.run.run_id])

    def test_limit_changes_do_not_discard_full_pass_from_older_run(self):
        first = self.start()
        self.write(first, 1)
        self.write(first, 2)
        second = self.start()
        self.write(second, 1, loss=.6, seconds=1)
        saved = self.repositories.runs[second.run.run_id]
        self.repositories.runs[saved.run_id] = replace(
            saved, limit_snapshot={**saved.limit_snapshot, "fail_above_db": 3.0,
                                   "warning_above_db": 2.5})
        window = self.window(first)
        sources = tuple(option.source for option in window._current_coc_run_options())
        base = next(item for item in sources if item.run_id == second.run.run_id)
        from domain.coc_preparation import prepare_coc
        result = prepare_coc(base, 2, source_runs=sources)
        self.assertTrue(result.eligible)
        self.assertEqual(result.missing_channels, ())
        self.assertEqual(result.excluded_runs, ())
        self.assertEqual(result.fail_limit_db, 3.0)
        self.assertEqual([item.source_run_number for item in result.channels], [2, 1])

    def test_new_installation_never_falls_back_to_old_complete_switch(self):
        first = self.start()
        self.write(first, 1)
        self.write(first, 2)
        replacement = self.start(serial="SW-REPLACED")
        snapshot = self.workflow.load_coc_snapshot(first.unit.unit_id)
        self.assertEqual(snapshot.context_run_id, replacement.run.run_id)
        window = self.window(first)
        options = window._current_coc_run_options()
        from domain.coc_preparation import prepare_coc
        current = next(option.source for option in options if option.source.run_id == replacement.run.run_id)
        result = prepare_coc(current, 2, source_runs=tuple(option.source for option in options))
        self.assertFalse(result.eligible)
        self.assertEqual(result.missing_channels, (1, 2))
        self.assertIn("incompatible_assignment", result.excluded_runs[0]["codes"])

    def test_unavailable_database_does_not_return_a_cached_export(self):
        first = self.start()
        self.write(first, 1)
        self.workflow.load_coc_snapshot(first.unit.unit_id)
        self.workflow._readiness_check = lambda: SimpleNamespace(ready=False, operator_message="Unavailable")
        with self.assertRaises(DatabaseRunUnavailableError):
            self.workflow.load_coc_snapshot(first.unit.unit_id)

    def test_read_dialog_owns_io_on_another_thread_and_propagates_errors(self):
        thread = threading.get_ident()
        self.assertNotEqual(read_coc_snapshot(threading.get_ident), thread)
        def fail():
            raise ValueError("synthetic read failure")
        with self.assertRaisesRegex(ValueError, "synthetic"):
            read_coc_snapshot(fail)

    def test_changes_during_destination_selection_block_file_creation(self):
        first = self.start()
        self.write(first, 1)
        self.write(first, 2)
        window = self.window(first)
        class AcceptedDialog:
            preparation_error = None
            def __init__(self, options, prepare, **kwargs):
                self.base_run = options[0].source
                self.preparation_result = prepare(self.base_run, 2, ())
            def exec_(self):
                return QDialog.Accepted
        def destination(*args):
            self.write(first, 1, loss=2.6, seconds=10)
            return str(Path.cwd())  # Mock exporter must never create a file here.
        window.coc_exporter.export = MagicMock()
        with patch("ilm_app.CocExportDialog", AcceptedDialog), patch.object(
            window, "_select_coc_template", return_value=Path("template.xlsx")
        ), patch("ilm_app.QFileDialog.getExistingDirectory", side_effect=destination), patch("ilm_app.QMessageBox.warning") as warning:
            window.write_coc()
        window.coc_exporter.export.assert_not_called()
        self.assertEqual(warning.call_args.args[1], "COC data changed")

    def test_single_report_uses_requested_scope_and_fresh_provenance(self):
        first = self.start()
        self.write(first, 1, loss=2.6)
        self.write(first, 2)
        window = self.window(first)
        class AcceptedDialog:
            preparation_error = None
            def __init__(self, options, prepare, **kwargs):
                self.base_run = options[0].source
                self.preparation_result = kwargs["report_prepare_callback"](
                    self.base_run, 2, (), (1550,))
            def exec_(self):
                return QDialog.Accepted
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "sample_1550only.xlsx"
            window.coc_exporter.export = MagicMock(return_value=output)
            with patch("ilm_app.CocExportDialog", AcceptedDialog), patch.object(
                window, "_select_coc_template", return_value=Path("template.xlsx")
            ) as template, patch("ilm_app.QFileDialog.getExistingDirectory", return_value=directory), patch(
                "ilm_app.QMessageBox.information"
            ), patch("ilm_app.QMessageBox.critical") as error:
                window.write_coc()
            error.assert_not_called()
            window.coc_exporter.export.assert_called_once()
            self.assertEqual(template.call_args.kwargs["report_wavelengths_nm"], (1550,))
            arguments = window.coc_exporter.export.call_args.kwargs
            self.assertEqual(arguments["report_wavelengths_nm"], (1550,))
            self.assertEqual(arguments["fail_limit_db"], 2.5)
            self.assertEqual(arguments["provenance"]["criteria_run_id"], first.run.run_id)
            self.assertEqual(arguments["provenance"]["source_runs"], (1,))
            self.assertEqual(len(arguments["provenance"]["channels"]), 2)
            self.assertTrue(arguments["provenance"]["checked_at_utc"])
            self.assertEqual(window.database_run_context.run.run_id, first.run.run_id)

    def test_admin_export_limit_is_audited_and_authorization_rechecked(self):
        from domain.operator_session import OperatorSession
        for revoke in (False, True):
            with self.subTest(revoke=revoke), tempfile.TemporaryDirectory() as directory:
                context = self.start()
                self.write(context, 1, loss=2.8)
                self.write(context, 2, loss=2.8)
                window = self.window(context)
                window.operator_session = OperatorSession("AT", 99)
                window.admin_session.is_active = True
                class AcceptedDialog:
                    preparation_error = None
                    def __init__(self, options, prepare, **kwargs):
                        self.base_run = next(item.source for item in options
                                             if item.source.run_id == context.run.run_id)
                        self.preparation_result = kwargs["override_prepare_callback"](
                            self.base_run, 2, (), (1310, 1550), 3.25)
                    def exec_(self):
                        return QDialog.Accepted
                def destination(*args):
                    if revoke:
                        window.admin_session.exit()
                    return directory
                window.coc_exporter.export = MagicMock(return_value=Path(directory) / "sample.xlsx")
                with patch("ilm_app.CocExportDialog", AcceptedDialog), patch.object(
                    window, "_select_coc_template", return_value=Path("template.xlsx")
                ), patch("ilm_app.QFileDialog.getExistingDirectory", side_effect=destination), patch(
                    "ilm_app.QMessageBox.information"
                ), patch("ilm_app.QMessageBox.warning") as warning, patch(
                    "ilm_app.QMessageBox.critical"
                ) as error:
                    window.write_coc()
                error.assert_not_called()
                if revoke:
                    window.coc_exporter.export.assert_not_called()
                    self.assertEqual(warning.call_args.args[1], "Administrator mode required")
                else:
                    window.coc_exporter.export.assert_called_once()
                    arguments = window.coc_exporter.export.call_args.kwargs
                    self.assertEqual(arguments["fail_limit_db"], 3.25)
                    audit = arguments["provenance"]
                    self.assertEqual(audit["source_criteria"]["fail_above_db"], 2.5)
                    self.assertEqual(audit["criteria"]["fail_above_db"], 3.25)
                    self.assertEqual(audit["failure_limit_override"]["original_limit_db"], 2.5)
                    self.assertEqual(audit["failure_limit_override"]["authorized_by"], "AT")
                    self.assertTrue(audit["failure_limit_override"]["authorized_at_utc"].endswith("+00:00"))
                self.assertEqual(self.repositories.runs[context.run.run_id].limit_snapshot["fail_above_db"], 2.5)
                window.close()
