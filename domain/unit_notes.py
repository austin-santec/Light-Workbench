"""Pure rules for operator-maintained unit notes stored in ``UNITS.notes``.

Notes remain one free-form ``NVARCHAR(MAX)`` value so no schema change is
required. Operators append timestamped entries; only an administrator may
rewrite the whole text. Every save names the text it was based on so a
concurrent change is rejected instead of silently overwritten.
"""

from __future__ import annotations

from datetime import datetime

NOTE_ENTRY_TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M"


class UnitNotesError(ValueError):
    """Base class for unit-notes validation and save failures."""


class UnitNotesConflictError(UnitNotesError):
    """The stored notes changed after the operator's copy was loaded."""

    def __init__(self, current_notes: str | None) -> None:
        super().__init__(
            "These notes were changed by someone else after they were opened. "
            "The latest notes have been reloaded; your draft was kept."
        )
        self.current_notes = current_notes


class UnitNotesNotFoundError(UnitNotesError):
    """The requested unit or switch record does not exist."""


def normalise_notes(value: str | None) -> str | None:
    """Store blank notes as NULL and strip only trailing whitespace."""
    text = str(value or "").rstrip()
    return text or None


def notes_match(stored: str | None, expected: str | None) -> bool:
    """Compare notes using the same normalisation applied when saving."""
    return normalise_notes(stored) == normalise_notes(expected)


def format_note_entry(text: str, author: str, entered_at: datetime) -> str:
    """Return one appended entry with a local-time and author header."""
    body = str(text or "").strip()
    if not body:
        raise UnitNotesError("Enter a note before adding it.")
    name = str(author or "").strip()
    if not name:
        raise UnitNotesError("Enter who is adding the note.")
    stamp = entered_at.strftime(NOTE_ENTRY_TIMESTAMP_FORMAT)
    return "[%s] %s\n%s" % (stamp, name, body)


def append_note_entry(existing: str | None, entry: str) -> str:
    """Append an entry after any existing text, separated by a blank line."""
    current = normalise_notes(existing)
    return entry if current is None else current + "\n\n" + entry


__all__ = [
    "NOTE_ENTRY_TIMESTAMP_FORMAT",
    "UnitNotesConflictError",
    "UnitNotesError",
    "UnitNotesNotFoundError",
    "append_note_entry",
    "format_note_entry",
    "normalise_notes",
    "notes_match",
]
