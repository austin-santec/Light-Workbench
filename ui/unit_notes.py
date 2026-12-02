"""Dialog for viewing and adding SQL unit notes."""

from __future__ import annotations

from datetime import datetime

from PyQt5.QtGui import QTextCursor
from PyQt5.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
)

from domain.unit_notes import UnitNotesConflictError, UnitNotesError

_DARK_EDIT_STYLE = (
    "QPlainTextEdit { background: #373a40; color: #e8eaed; "
    "border: 1px solid #5a6069; }"
)
_READ_ONLY_HINT = "Existing notes are read-only. Add a new note below."
_ADMIN_EDIT_HINT = (
    "Administrator edit: changes replace the complete saved notes text."
)


class UnitNotesDialog(QDialog):
    """Show a unit's notes and append timestamped entries.

    The dialog keeps the exact notes text it loaded and passes it with every
    save, so a concurrent change is reported instead of overwritten.
    Rewriting existing notes is offered only while administrator mode is active.
    """

    def __init__(
        self,
        workflow,
        unit,
        *,
        author: str = "",
        admin_active: bool = False,
        clock=None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.workflow = workflow
        self.unit = unit
        self._loaded_notes = unit.notes
        self._admin_active = bool(admin_active)
        self._editing_existing = False
        self._clock = clock or (lambda: datetime.now().astimezone())
        self.setWindowTitle("Unit Notes - %s" % unit.main_board_serial)
        self.resize(640, 560)

        layout = QVBoxLayout(self)
        identity = [unit.main_board_serial]
        if unit.part_number:
            identity.append(unit.part_number)
        self.identity_label = QLabel("Unit: " + "  |  ".join(identity))
        layout.addWidget(self.identity_label)

        layout.addWidget(QLabel("Saved notes:"))
        self.history_edit = QPlainTextEdit()
        self.history_edit.setReadOnly(True)
        self.history_edit.setPlaceholderText("No notes have been saved for this unit.")
        layout.addWidget(self.history_edit, 3)
        self.mode_label = QLabel(_READ_ONLY_HINT)
        self.mode_label.setWordWrap(True)
        layout.addWidget(self.mode_label)

        layout.addWidget(QLabel("New note:"))
        self.new_note_edit = QPlainTextEdit()
        self.new_note_edit.setPlaceholderText("Type a note to add to this unit.")
        layout.addWidget(self.new_note_edit, 2)
        form = QFormLayout()
        self.author_edit = QLineEdit(str(author or "").strip())
        self.author_edit.setPlaceholderText("Required")
        form.addRow("Added by:", self.author_edit)
        layout.addLayout(form)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.add_button = self.buttons.addButton(
            "Add Note", QDialogButtonBox.ActionRole
        )
        self.add_button.clicked.connect(self.add_note)
        self.edit_button = self.buttons.addButton(
            "Edit Existing Notes", QDialogButtonBox.ActionRole
        )
        self.edit_button.setToolTip("Administrator-only edit of the saved notes text.")
        self.edit_button.setVisible(self._admin_active)
        self.edit_button.clicked.connect(self.toggle_existing_edit)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        if getattr(parent, "dark_mode_enabled", False):
            self.history_edit.setStyleSheet(_DARK_EDIT_STYLE)
            self.new_note_edit.setStyleSheet(_DARK_EDIT_STYLE)
        self._show_notes(self._loaded_notes)
        self.new_note_edit.setFocus()

    @property
    def loaded_notes(self) -> str | None:
        return self._loaded_notes

    def _show_notes(self, notes: str | None) -> None:
        self._loaded_notes = notes
        self.history_edit.setPlainText(notes or "")
        self.history_edit.moveCursor(QTextCursor.End)

    def add_note(self) -> bool:
        if self._editing_existing:
            return False
        try:
            self.unit = self.workflow.append_note(
                self.unit.unit_id,
                self._loaded_notes,
                self.new_note_edit.toPlainText(),
                author=self.author_edit.text(),
                entered_at=self._clock(),
            )
        except UnitNotesConflictError as error:
            self._show_notes(error.current_notes)
            QMessageBox.warning(self, "Unit Notes", str(error))
            return False
        except UnitNotesError as error:
            QMessageBox.warning(self, "Unit Notes", str(error))
            return False
        except Exception as error:  # Database boundary: report, keep the draft.
            QMessageBox.warning(
                self, "Unit Notes", "The note could not be saved:\n%s" % error
            )
            return False
        self._show_notes(self.unit.notes)
        self.new_note_edit.clear()
        return True

    def toggle_existing_edit(self) -> bool:
        if not self._admin_active:
            return False
        if not self._editing_existing:
            self._set_existing_edit(True)
            return True
        try:
            self.unit = self.workflow.replace_notes(
                self.unit.unit_id,
                self._loaded_notes,
                self.history_edit.toPlainText(),
                admin_active=self._admin_active,
            )
        except UnitNotesConflictError as error:
            self._set_existing_edit(False)
            self._show_notes(error.current_notes)
            QMessageBox.warning(
                self,
                "Unit Notes",
                str(error).replace("your draft was kept", "reapply your edit"),
            )
            return False
        except UnitNotesError as error:
            QMessageBox.warning(self, "Unit Notes", str(error))
            return False
        except Exception as error:  # Database boundary: report, keep the edit.
            QMessageBox.warning(
                self, "Unit Notes", "The notes could not be saved:\n%s" % error
            )
            return False
        self._set_existing_edit(False)
        self._show_notes(self.unit.notes)
        return True

    def _set_existing_edit(self, editing: bool) -> None:
        self._editing_existing = editing
        self.history_edit.setReadOnly(not editing)
        self.edit_button.setText("Save Edits" if editing else "Edit Existing Notes")
        self.mode_label.setText(_ADMIN_EDIT_HINT if editing else _READ_ONLY_HINT)
        self.add_button.setEnabled(not editing)
        self.new_note_edit.setEnabled(not editing)

    def reject(self) -> None:
        if self._editing_existing and (
            self.history_edit.toPlainText().rstrip()
            != (self._loaded_notes or "").rstrip()
        ):
            answer = QMessageBox.question(
                self,
                "Unit Notes",
                "Discard the unsaved edits to the existing notes?",
            )
            if answer != QMessageBox.Yes:
                return
        elif self.new_note_edit.toPlainText().strip():
            answer = QMessageBox.question(
                self, "Unit Notes", "Discard the note that has not been added?"
            )
            if answer != QMessageBox.Yes:
                return
        super().reject()


__all__ = ["UnitNotesDialog"]
