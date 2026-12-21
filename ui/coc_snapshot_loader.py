"""Modal progress with database work owned by a background thread."""

from collections.abc import Callable
from typing import TypeVar

from PyQt5.QtCore import QThread, QTimer, Qt
from PyQt5.QtWidgets import QDialog, QLabel, QVBoxLayout, QWidget


SnapshotValue = TypeVar("SnapshotValue")


class _CocReadThread(QThread):
    def __init__(self, task, parent):
        super().__init__(parent)
        self.task = task
        self.value = None
        self.error = None

    def run(self):
        try:
            self.value = self.task()
        except Exception as error:
            self.error = error


class _CocReadDialog(QDialog):
    complete = False

    def finish_read(self):
        self.complete = True
        self.accept()

    def reject(self):
        if self.complete:
            super().reject()

    def closeEvent(self, event):
        if not self.complete:
            event.ignore()
        else:
            super().closeEvent(event)


def read_coc_snapshot(
    task: Callable[[], SnapshotValue], parent: QWidget | None = None
) -> SnapshotValue:
    """Wait responsively; never destroy a thread that still owns a connection."""
    dialog = _CocReadDialog(parent)
    dialog.setWindowTitle("Checking COC data")
    dialog.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("Reading the latest saved unit measurements…", dialog))
    reader = _CocReadThread(task, dialog)
    dialog.reader = reader
    reader.finished.connect(dialog.finish_read)
    QTimer.singleShot(0, reader.start)
    dialog.exec_()
    reader.wait()  # finished precedes acceptance; this does not wait on database I/O.
    value, error = reader.value, reader.error
    dialog.deleteLater()
    if error is not None:
        raise error
    return value
