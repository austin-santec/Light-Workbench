"""Synthetic production-shaped recovery, persistence and COC workflow."""

import os
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication, QDialog, QTableWidget

from application.database_primary_workflow import DatabasePrimaryRunWorkflow
from application.replacement_persistence_workflow import ReplacementChangeRequest
from domain.coc_preparation import prepare_coc
from domain.database_records import (
    AssignmentSpec, MeasurementSpec, MEASUREMENT_ROLE_EXTRA_CANDIDATE,
    RunSpec, SwitchSpec, UnitSpec,
)
from domain.limit_profiles import default_limit_profiles, profile_key
from infrastructure.database.memory_repositories import InMemoryRepositories
from ilm_app import MainWindow


NOW = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)


class LowLossRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.repo = InMemoryRepositories()
        self.workflow = DatabasePrimaryRunWorkflow(
            self.repo, lambda: SimpleNamespace(ready=True),
        )
        unit = self.repo.get_or_create(UnitSpec(
            "S-LOWLOSS-RECOVERY", "OSX-150-1A-036-09-FA-00B-2H", 36, "OSX-150",
        ))
        switch = self.repo.get_or_create(SwitchSpec("S-LOWLOSS-SWITCH", "OSX-150", 36))
        self.assignment = self.repo.install(AssignmentSpec(
            unit.unit_id, switch.switch_id, NOW, "AT", {ch: ch for ch in range(1, 37)},
        ))
        self.profile = default_limit_profiles()[profile_key("OSX-150", "SM")]
        self.first = self.make_run(1)
        for ch in range(1, 38):
            losses = ("7.3180", "5.8794") if ch == 26 else ("0.3004", "0.8053")
            self.repo.append_attempt(MeasurementSpec(
                uuid4(), self.first.run_id, None if ch == 37 else ch, 1,
                1310, Decimal(losses[0]), 1550, Decimal(losses[1]),
                {"snapshot_id": "synthetic-reference"}, NOW + timedelta(seconds=ch),
                "AT", ch, MEASUREMENT_ROLE_EXTRA_CANDIDATE if ch == 37 else "logical_channel",
            ))
        self.repo.finish(self.first.run_id, "complete", NOW + timedelta(minutes=1))

    def make_run(self, number):
        return self.repo.create(RunSpec(
            self.assignment.assignment_id, number, uuid4(),
            NOW + timedelta(hours=number - 1), "AT", "SM", "O band", "test",
            measurement_hardware={"switch": {"serial": "S-LOWLOSS-RECOVERY"}},
            limit_snapshot=self.profile.as_dict(), front_panel_channel_count=36,
            part_number_snapshot="OSX-150-1A-036-09-FA-00B-2H", station_number=99,
        ))

    def load(self, number):
        return self.workflow.load_for_unit("S-LOWLOSS-RECOVERY", number)

    def save_analysis(self, context):
        return self.workflow.replacement_analyses.save_result(
            run_id=context.run.run_id,
            result=context.effective_projection.to_result_dict(),
            analyzed_by="AT", application_version="test", front_panel_channel_count=36,
            wavelengths=(1310, 1550), criteria=self.profile.as_dict(), measurement_count=37,
        )

    def test_saved_low_loss_advice_records_then_requires_retest_before_coc(self):
        context = self.load(1)
        saved = self.save_analysis(context)
        reloaded = self.load(1)
        self.assertTrue(reloaded.replacement_analysis.is_current(reloaded.effective_projection.source_snapshot))
        self.assertEqual(len(reloaded.replacement_analysis_history), 1)
        self.assertFalse(self.repo.replacements)
        self.assertFalse(self.repo.spare_events)
        self.assertEqual(saved.to_result_dict()["remaining_extras"], [26])
        recommendation, = saved.recommendations
        routing = self.workflow.replacements.apply_changes(
            assignment_id=self.assignment.assignment_id, related_run_id=self.first.run_id,
            replacements=(ReplacementChangeRequest(
                26, 37, "Unknown cause of high loss", "AT",
                source_recommendation_id=recommendation.recommendation_id,
            ),), spare_operator="AT", recorded_at_utc=NOW + timedelta(minutes=2),
        )
        self.assertEqual(routing.effective_channel_map[26], 37)
        self.assertEqual(routing.active_spares, ())
        waiting = self.load(1)
        self.assertEqual(waiting.effective_projection.verifications[-1].state, "awaiting_retest")
        self.assertFalse(saved.is_current(waiting.effective_projection.source_snapshot))
        replacements = ({"current_port": 26, "replacement_port": 37},)
        self.assertFalse(prepare_coc(
            waiting.snapshot.coc_source(), 36, completed_replacements=replacements,
        ).eligible)

        second = self.make_run(2)
        self.repo.append_attempt(MeasurementSpec(
            uuid4(), second.run_id, 26, 1, 1310, Decimal("0.3004"),
            1550, Decimal("0.8053"), {"snapshot_id": "synthetic-reference"},
            second.run_started_at_utc + timedelta(seconds=1), "AT", 37,
        ))
        self.repo.finish(second.run_id, "complete", second.run_started_at_utc + timedelta(minutes=1))
        verified = self.load(2)
        projection = verified.effective_projection
        self.assertEqual(projection.verifications[-1].state, "verified_passing")
        self.assertEqual(projection.analysis_result["result_status"], "optimized")
        self.assertEqual(projection.analysis_result["remaining_extras"], [26])
        self.assertEqual(projection.analysis_result["unused_physical_ports"][0]["classification"], "failing")
        window = MainWindow(database_workflow=self.workflow)
        self.addCleanup(window.close)
        sources = tuple(
            window._database_coc_source(verified, item)
            for item in verified.assignment_run_snapshots
        )
        coc = prepare_coc(
            window._database_coc_source(verified), 36, source_runs=sources,
            completed_replacements=replacements,
        )
        self.assertTrue(coc.eligible, (coc.validation_issues, coc.missing_channels, coc.failures))
        self.assertEqual(next(item for item in coc.channels if item.record.channel == 26).physical_port, 37)
        window._apply_database_run_context(verified)
        self.assertIn("Composite pass available", window.result_status_label.text())

    def test_legacy_rules_are_historical_even_with_matching_measurement_fingerprint(self):
        context = self.load(1)
        saved = self.save_analysis(context)
        details = dict(saved.record.result_details)
        snapshot = dict(details["source_snapshot"])
        snapshot.pop("analysis_rules_version")
        details["source_snapshot"] = snapshot
        old_record = replace(saved.record, result_details=details)
        self.repo.replacement_analyses[old_record.analysis_id] = old_record
        old = self.load(1).replacement_analysis
        self.assertFalse(old.is_current(context.effective_projection.source_snapshot))
        recommendation, = old.recommendations
        with self.assertRaisesRegex(ValueError, "analysis rules changed"):
            self.workflow.replacements.apply_changes(
                assignment_id=self.assignment.assignment_id, related_run_id=self.first.run_id,
                replacements=(ReplacementChangeRequest(
                    26, 37, "Unknown cause of high loss", "AT",
                    source_recommendation_id=recommendation.recommendation_id,
                ),), spare_operator="AT", recorded_at_utc=NOW + timedelta(minutes=2),
            )
        self.assertFalse(self.repo.replacements)
        self.assertEqual(len(self.load(1).replacement_analysis_history), 1)

    def test_result_dialog_shows_failing_displaced_port_without_saving(self):
        context = self.load(1)
        self.save_analysis(context)
        context = self.load(1)
        result = context.effective_projection.to_result_dict()
        window = MainWindow(database_workflow=self.workflow)
        self.addCleanup(window.close)
        window._apply_database_run_context(context)
        self.assertIn("recovery available", window.result_status_label.text().lower())
        def inspect(dialog):
            table = dialog.findChild(QTableWidget, "analysis_unused_physical_ports")
            self.assertEqual(table.rowCount(), 1)
            self.assertEqual(table.item(0, 0).text(), "26")
            self.assertEqual(table.item(0, 2).text(), "7.3180 / 5.8794")
            self.assertEqual(table.item(0, 3).text(), "Failing")
            return QDialog.Accepted
        with patch("ilm_app.QDialog.exec_", inspect):
            window.show_iterative_analysis_result(result)
        self.assertEqual(len(self.repo.replacement_analyses), 1)
        self.assertFalse(self.repo.replacements)


if __name__ == "__main__":
    unittest.main()
