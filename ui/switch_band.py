"""Operator presentation for band evidence and explicit band changes."""

from PyQt5.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
    QLabel, QPushButton, QVBoxLayout, QWidget,
)

from domain.switch_band import SwitchBandState, band_name, unassigned_band_ip


class SwitchBandPanel(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.summary = QLabel("Band: not checked")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        buttons = QHBoxLayout()
        self.refresh = QPushButton("Refresh Band / Retry Detection")
        self.change = QPushButton("Change Band...")
        buttons.addWidget(self.refresh)
        buttons.addWidget(self.change)
        layout.addLayout(buttons)

    def update_state(self, controller, *, connected: bool, busy: bool) -> None:
        self.setVisible(connected)
        state = controller.state
        if controller.busy:
            text = "Checking band..."
        elif controller.manual:
            text = "Band source: Manual selection (current band not verified)"
        elif state is None:
            text = "Band: unavailable — retry detection or continue manually"
        elif state.capability == "default_only":
            text = "Boot default: %s | Current readback unavailable | %s" % (
                band_name(state.default_band),
                "Boot confirmed" if controller.effective_band else "Restart/boot confirmation required",
            )
        else:
            text = "Current: %s | Boot default: %s" % (
                band_name(state.current_band), band_name(state.default_band)
            )
            if state.current_band != state.default_band:
                text += " | Restart returns to " + band_name(state.default_band)
        self.summary.setText(text)
        self.refresh.setEnabled(connected and not busy and not controller.busy)
        self.change.setEnabled(
            connected and state is not None and not busy and not controller.busy
            and not controller.manual
        )


class BandReadinessDialog(QDialog):
    def __init__(self, address: str, detail: str, parent=None) -> None:
        super().__init__(parent)
        self.choice = "cancel"
        self.setWindowTitle("Operating band detection unavailable")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        if unassigned_band_ip(address):
            explanation = (
                "The switch IP appears to be unassigned. Use the physical "
                "IP-setting button on the device, then select Recheck IP."
            )
        elif not address:
            explanation = "The switch IP could not be obtained."
        else:
            explanation = "The IP is assigned, but CLI band detection did not succeed."
        label = QLabel(
            "%s\n\nCurrent IP: %s\n\n%s\n\nContinue Without uses manual "
            "O band / C band selection in Hardware Test Setup."
            % (explanation, address or "Unavailable", detail)
        )
        label.setWordWrap(True)
        layout.addWidget(label)
        buttons = QHBoxLayout()
        for title, choice in (("Recheck IP", "retry"), ("Continue Without", "manual"), ("Cancel", "cancel")):
            button = QPushButton(title)
            button.clicked.connect(lambda checked=False, value=choice: self._choose(value))
            buttons.addWidget(button)
        layout.addLayout(buttons)

    def _choose(self, choice):
        self.choice = choice
        self.accept()


class BandChangeDialog(QDialog):
    def __init__(self, state: SwitchBandState, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Change Switch Band")
        layout = QFormLayout(self)
        self.target = QComboBox()
        if state.capability == "current_and_default":
            self.target.addItem("Current band", "current")
        self.target.addItem("Boot default (restart required)", "default")
        layout.addRow("Change:", self.target)
        self.band = QComboBox()
        self.band.addItems(["O band", "C band"])
        selected = state.current_band if state.current_band is not None else state.default_band
        self.band.setCurrentIndex(selected)
        layout.addRow("Band:", self.band)
        hint = QLabel(
            "Current-band changes apply while running. Boot-default changes "
            "take effect after restarting. A run keeps its original band."
            if state.capability == "current_and_default" else
            "This board changes band only after restarting. A newer board "
            "version has separate current/default registers and supports "
            "current-band changes without restarting. Upgrading is recommended; "
            "you can continue using this board after restarting."
        )
        hint.setWordWrap(True)
        layout.addRow(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Apply).clicked.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)
