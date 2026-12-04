"""Unit notes: run-start preservation, optimistic saves, workflow, and dialog."""

import os
import unittest
from contextlib import contextmanager
from datetime import datetime
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication

from application.unit_notes_workflow import UnitNotesWorkflow
from domain.database_records import SwitchSpec, UnitSpec
from domain.unit_notes import (
    UnitNotesConflictError,
    UnitNotesError,
    UnitNotesNotFoundError,
    append_note_entry,
    format_note_entry,
    normalise_notes,
)
from infrastructure.database.memory_repositories import InMemoryRepositories
from infrastructure.database.sql_repositories import SqlRepositories
from ui.unit_notes import UnitNotesDialog

ENTERED = datetime(2026, 11, 18, 14, 32)


class UnitNotesRulesTests(unittest.TestCase):
    def test_entry_has_timestamp_and_author_header(self):
        self.assertEqual(
            format_note_entry("  Swapped port 4 to 40.  ", " AT ", ENTERED),
            "[2026-11-18 14:32] AT\nSwapped port 4 to 40.",
        )

    def test_blank_text_or_author_is_rejected(self):
        with self.assertRaises(UnitNotesError):
            format_note_entry("   ", "AT", ENTERED)
        with self.assertRaises(UnitNotesError):
            format_note_entry("note", " ", ENTERED)

    def test_append_separates_entries_and_handles_empty_notes(self):
        self.assertEqual(append_note_entry(None, "B"), "B")
        self.assertEqual(append_note_entry("   ", "B"), "B")
        self.assertEqual(append_note_entry("A\n\n", "B"), "A\n\nB")

    def test_blank_notes_normalise_to_null(self):
        self.assertIsNone(normalise_notes(" \n "))
        self.assertEqual(normalise_notes("  keep leading\n"), "  keep leading")


class MemoryRepositoryNotesTests(unittest.TestCase):
    def setUp(self):
        self.repository = InMemoryRepositories()

    def test_identity_refresh_preserves_existing_unit_and_switch_notes(self):
        unit = self.repository.get_or_create(
            UnitSpec("MB-1", "PN-A", 2, "OSX-150", notes="Keep this")
        )
        switch = self.repository.get_or_create(
            SwitchSpec("SW-1", "OSX-150", 4, notes="Switch note")
        )
        # Run start builds specs without notes; this previously wrote NULL.
        refreshed_unit = self.repository.get_or_create(UnitSpec("MB-1", "PN-B", 2, "OSX-150"))
        refreshed_switch = self.repository.get_or_create(
            SwitchSpec("SW-1", "OSX-150", 8, "03.01")
        )
        self.assertEqual(refreshed_unit.unit_id, unit.unit_id)
        self.assertEqual(refreshed_unit.part_number, "PN-B")
        self.assertEqual(refreshed_unit.notes, "Keep this")
        self.assertEqual(refreshed_switch.last_reported_scpi_channel_count, 8)
        self.assertEqual(refreshed_switch.notes, "Switch note")

    def test_notes_update_requires_the_loaded_text(self):
        unit = self.repository.get_or_create(UnitSpec("MB-1", notes="A"))
        updated = self.repository.update_unit_notes(unit.unit_id, "A", "A\n\nB")
        self.assertEqual(updated.notes, "A\n\nB")
        with self.assertRaises(UnitNotesConflictError) as raised:
            self.repository.update_unit_notes(unit.unit_id, "A", "lost update")
        self.assertEqual(raised.exception.current_notes, "A\n\nB")
        self.assertEqual(self.repository.get_unit(unit.unit_id).notes, "A\n\nB")

    def test_switch_notes_update_and_missing_records(self):
        switch = self.repository.get_or_create(SwitchSpec("SW-1", "OSX-150", 4))
        self.assertEqual(
            self.repository.update_switch_notes(switch.switch_id, None, "S").notes, "S"
        )
        with self.assertRaises(UnitNotesNotFoundError):
            self.repository.update_unit_notes(999, None, "x")
        with self.assertRaises(UnitNotesNotFoundError):
            self.repository.update_switch_notes(999, None, "x")


class _FakeCursor:
    def __init__(self, rows):
        self.rows = list(rows)
        self.statements = []

    def execute(self, sql, *parameters):
        self.statements.append((" ".join(sql.split()), parameters))
        return self

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None


class _FakeFactory:
    def __init__(self, cursor):
        self.cursor = cursor

    @contextmanager
    def transaction(self):
        yield self.cursor


class SqlRepositoryNotesStatementTests(unittest.TestCase):
    def test_unit_identity_refresh_update_does_not_write_notes(self):
        cursor = _FakeCursor([(7,), (7, "MB-1", "PN", 2, "OSX-150", "Keep")])
        record = SqlRepositories(_FakeFactory(cursor)).get_or_create(
            UnitSpec("MB-1", "PN", 2, "OSX-150")
        )
        updates = [sql for sql, _ in cursor.statements if sql.startswith("UPDATE")]
        self.assertEqual(len(updates), 1)
        self.assertNotIn("notes", updates[0])
        self.assertEqual(record.notes, "Keep")

    def test_switch_identity_refresh_update_does_not_write_notes(self):
        cursor = _FakeCursor([(3,), (3, "SW-1", "OSX-150", 4, None, "Keep", None)])
        SqlRepositories(_FakeFactory(cursor)).get_or_create(
            SwitchSpec("SW-1", "OSX-150", 4)
        )
        updates = [sql for sql, _ in cursor.statements if sql.startswith("UPDATE")]
        self.assertEqual(len(updates), 1)
        self.assertNotIn("notes", updates[0])

    def test_notes_update_locks_row_and_rejects_changed_text(self):
        cursor = _FakeCursor([("changed elsewhere",)])
        with self.assertRaises(UnitNotesConflictError):
            SqlRepositories(_FakeFactory(cursor)).update_unit_notes(7, "old", "new")
        self.assertIn("UPDLOCK, HOLDLOCK", cursor.statements[0][0])
        self.assertFalse(any(sql.startswith("UPDATE") for sql, _ in cursor.statements))

    def test_notes_update_writes_normalised_text_when_unchanged(self):
        cursor = _FakeCursor([("old",), (7, "MB-1", None, None, None, "old\n\nnew")])
        record = SqlRepositories(_FakeFactory(cursor)).update_unit_notes(
            7, "old", "old\n\nnew  \n"
        )
        update_sql, parameters = cursor.statements[1]
        self.assertTrue(update_sql.startswith("UPDATE dbo.UNITS SET notes = ?"))
        self.assertEqual(parameters, ("old\n\nnew", 7))
        self.assertEqual(record.notes, "old\n\nnew")


class UnitNotesWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.repository = InMemoryRepositories()
        self.workflow = UnitNotesWorkflow(self.repository)
        self.unit = self.repository.get_or_create(UnitSpec("MB-1"))

    def test_find_unit_never_creates_a_unit(self):
        self.assertIsNone(self.workflow.find_unit("UNKNOWN"))
        self.assertEqual(self.workflow.find_unit(" MB-1 ").unit_id, self.unit.unit_id)
        self.assertEqual(len(self.repository.units), 1)
        with self.assertRaises(UnitNotesError):
            self.workflow.find_unit("  ")

    def test_append_adds_entries_in_order(self):
        first = self.workflow.append_note(
            self.unit.unit_id, None, "One", author="AT", entered_at=ENTERED
        )
        second = self.workflow.append_note(
            self.unit.unit_id, first.notes, "Two", author="JB", entered_at=ENTERED
        )
        self.assertEqual(
            second.notes,
            "[2026-11-18 14:32] AT\nOne\n\n[2026-11-18 14:32] JB\nTwo",
        )

    def test_append_from_stale_copy_is_rejected(self):
        self.workflow.append_note(
            self.unit.unit_id, None, "One", author="AT", entered_at=ENTERED
        )
        with self.assertRaises(UnitNotesConflictError):
            self.workflow.append_note(
                self.unit.unit_id, None, "Two", author="JB", entered_at=ENTERED
            )

    def test_replace_requires_admin(self):
        with self.assertRaises(UnitNotesError):
            self.workflow.replace_notes(self.unit.unit_id, None, "x", admin_active=False)
        self.assertIsNone(self.repository.get_unit(self.unit.unit_id).notes)
        self.assertEqual(
            self.workflow.replace_notes(
                self.unit.unit_id, None, "x", admin_active=True
            ).notes,
            "x",
        )


class UnitNotesDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.repository = InMemoryRepositories()
        self.workflow = UnitNotesWorkflow(self.repository)
        self.unit = self.repository.get_or_create(UnitSpec("MB-1", notes="Existing"))

    def _dialog(self, *, admin=False):
        return UnitNotesDialog(
            self.workflow, self.unit, author="AT", admin_active=admin,
            clock=lambda: ENTERED,
        )

    def test_shows_read_only_history_and_appends_note(self):
        dialog = self._dialog()
        self.assertTrue(dialog.history_edit.isReadOnly())
        self.assertEqual(dialog.history_edit.toPlainText(), "Existing")
        self.assertFalse(dialog.edit_button.isVisibleTo(dialog))
        dialog.new_note_edit.setPlainText("Checked port 4")
        self.assertTrue(dialog.add_note())
        expected = "Existing\n\n[2026-11-18 14:32] AT\nChecked port 4"
        self.assertEqual(self.repository.get_unit(self.unit.unit_id).notes, expected)
        self.assertEqual(dialog.history_edit.toPlainText(), expected)
        self.assertEqual(dialog.new_note_edit.toPlainText(), "")

    def test_conflict_reloads_latest_notes_and_keeps_draft(self):
        dialog = self._dialog()
        self.repository.update_unit_notes(self.unit.unit_id, "Existing", "Other station")
        dialog.new_note_edit.setPlainText("My draft")
        with patch("ui.unit_notes.QMessageBox.warning") as warning:
            self.assertFalse(dialog.add_note())
        warning.assert_called_once()
        self.assertEqual(dialog.history_edit.toPlainText(), "Other station")
        self.assertEqual(dialog.new_note_edit.toPlainText(), "My draft")
        # A retry is now based on the reloaded text and succeeds.
        self.assertTrue(dialog.add_note())
        self.assertTrue(
            self.repository.get_unit(self.unit.unit_id).notes.startswith(
                "Other station\n\n[2026-11-18 14:32] AT\nMy draft"
            )
        )

    def test_missing_author_is_reported_without_saving(self):
        dialog = self._dialog()
        dialog.author_edit.clear()
        dialog.new_note_edit.setPlainText("note")
        with patch("ui.unit_notes.QMessageBox.warning") as warning:
            self.assertFalse(dialog.add_note())
        warning.assert_called_once()
        self.assertEqual(self.repository.get_unit(self.unit.unit_id).notes, "Existing")

    def test_admin_can_edit_existing_notes(self):
        dialog = self._dialog(admin=True)
        self.assertTrue(dialog.edit_button.isVisibleTo(dialog))
        self.assertTrue(dialog.toggle_existing_edit())
        self.assertFalse(dialog.history_edit.isReadOnly())
        self.assertFalse(dialog.add_button.isEnabled())
        dialog.history_edit.setPlainText("Corrected")
        self.assertTrue(dialog.toggle_existing_edit())
        self.assertTrue(dialog.history_edit.isReadOnly())
        self.assertEqual(self.repository.get_unit(self.unit.unit_id).notes, "Corrected")

    def test_non_admin_cannot_enter_edit_mode(self):
        dialog = self._dialog()
        self.assertFalse(dialog.toggle_existing_edit())
        self.assertTrue(dialog.history_edit.isReadOnly())


if __name__ == "__main__":
    unittest.main()
