"""Transient, generation-safe fw observations; persistence happens at run start."""

from uuid import uuid4

from PyQt5.QtCore import QObject, pyqtSignal
from domain.switch_firmware import SwitchFirmwareInfo


class SwitchFirmwareController(QObject):
    changed = pyqtSignal()
    finished = pyqtSignal()

    def __init__(self, manager, parent=None) -> None:
        super().__init__(parent)
        self.manager = manager
        self.observation = None
        self.error = ""
        self.busy = False
        self.attempted = False
        self._request_id = None
        manager.switch_firmware_query_finished.connect(self._completed)

    def reset(self) -> None:
        self._request_id = None
        self.observation = None
        self.error = ""
        self.busy = False
        self.attempted = False
        self.changed.emit()

    def request(self) -> None:
        request_id = self.begin_request()
        if request_id is not None:
            self.manager.request_switch_firmware(request_id)

    def begin_request(self) -> str | None:
        """Reserve a request for standalone or coordinated collection."""
        if self.busy:
            return None
        self.busy = True
        self.attempted = True
        self.observation = None  # Failed refresh must not look like fresh evidence.
        self.error = ""
        self._request_id = uuid4().hex
        self.changed.emit()
        return self._request_id

    def _completed(self, operation_id, result, error):
        if operation_id != self._request_id:
            return
        if error is None and not isinstance(result, SwitchFirmwareInfo):
            error = ValueError("The fw query returned no valid firmware observation.")
            result = None
        self._request_id = None
        self.busy = False
        self.observation = result
        self.error = str(error or "")
        self.changed.emit()
        self.finished.emit()

    def snapshot(self) -> dict:
        if self.observation is not None:
            return {"status": "available", "details": self.observation.as_dict()}
        return {"status": "unavailable", "details": None}
