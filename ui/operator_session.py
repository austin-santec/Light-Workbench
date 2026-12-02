"""Mandatory startup attribution and explicit user/station changes."""

from PyQt5.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
)

from domain.operator_session import OperatorSession


class OperatorSessionDialog(QDialog):
    def __init__(
        self,
        *,
        initials: str = "",
        station_number: int = 0,
        startup: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.identity: OperatorSession | None = None
        self.setWindowTitle("User / Station" if startup else "Change User/Station")
        self.setMinimumWidth(340)
        layout = QVBoxLayout(self)
        intro = QLabel("Confirm who is testing and the current test station.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.initials_edit = QLineEdit("" if startup else initials)
        self.initials_edit.setMaxLength(100)
        self.initials_edit.setPlaceholderText("Required")
        form.addRow("Tester initials:", self.initials_edit)
        self.station_spin = QSpinBox()
        self.station_spin.setRange(0, 9999)
        self.station_spin.setSpecialValueText("Select station")
        try:
            station = int(station_number)
        except (ValueError, TypeError):
            station = 0
        self.station_spin.setValue(station if 1 <= station <= 9999 else 0)
        form.addRow("Station:", self.station_spin)
        layout.addLayout(form)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        self.buttons = QDialogButtonBox()
        self.confirm_button = self.buttons.addButton(
            "Continue" if startup else "Apply", QDialogButtonBox.AcceptRole
        )
        self.buttons.addButton(
            "Exit" if startup else "Cancel", QDialogButtonBox.RejectRole
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.initials_edit.setFocus()

    def accept(self) -> None:
        self.station_spin.interpretText()
        try:
            identity = OperatorSession(
                self.initials_edit.text(), self.station_spin.value()
            )
        except ValueError as error:
            self.error_label.setText(str(error))
            return
        self.identity = identity
        super().accept()
