"""Application workflow for viewing and maintaining SQL unit notes."""

from __future__ import annotations

from datetime import datetime

from domain.database_records import UnitRecord
from domain.unit_notes import (
    UnitNotesError,
    UnitNotesNotFoundError,
    append_note_entry,
    format_note_entry,
)


class UnitNotesWorkflow:
    """Read and save ``UNITS.notes`` without exposing SQL to the UI.

    Saves are optimistic: each call passes the notes text the operator was
    shown, and the repository rejects the save if the stored text changed.
    """

    def __init__(self, unit_repository) -> None:
        self._units = unit_repository

    def find_unit(self, main_board_serial: str) -> UnitRecord | None:
        serial = str(main_board_serial or "").strip()
        if not serial:
            raise UnitNotesError("Enter a main-board serial.")
        return self._units.get_by_main_board_serial(serial)

    def load(self, unit_id: int) -> UnitRecord:
        unit = self._units.get_unit(int(unit_id))
        if unit is None:
            raise UnitNotesNotFoundError("Unit %s was not found." % unit_id)
        return unit

    def append_note(
        self,
        unit_id: int,
        expected_notes: str | None,
        text: str,
        *,
        author: str,
        entered_at: datetime,
    ) -> UnitRecord:
        """Append one timestamped entry to the notes the operator was shown."""
        entry = format_note_entry(text, author, entered_at)
        return self._units.update_unit_notes(
            int(unit_id), expected_notes, append_note_entry(expected_notes, entry)
        )

    def replace_notes(
        self,
        unit_id: int,
        expected_notes: str | None,
        new_notes: str | None,
        *,
        admin_active: bool,
    ) -> UnitRecord:
        """Administrator-only rewrite of the complete notes text."""
        if not admin_active:
            raise UnitNotesError("Administrator mode is required to edit existing notes.")
        return self._units.update_unit_notes(int(unit_id), expected_notes, new_notes)


__all__ = ["UnitNotesWorkflow"]
