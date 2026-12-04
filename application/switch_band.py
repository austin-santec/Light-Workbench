"""Transient band evidence and asynchronous, serialized device operations."""

from uuid import uuid4

from PyQt5.QtCore import QObject, pyqtSignal

from domain.switch_band import band_name


class SwitchBandController(QObject):
    changed = pyqtSignal()
    finished = pyqtSignal(str, object, object)

    def __init__(self, manager, parent=None) -> None:
        super().__init__(parent)
        self.manager = manager
        self._request_id = None
        self.state = None
        self.busy = False
        self.manual = False
        self.error = ""
        self.address = ""
        self.confirmed_boot_default = None
        self.restart_required = False
        manager.switch_band_operation_finished.connect(self._completed)

    def reset(self) -> None:
        self._request_id = None
        self.state = None
        self.busy = False
        self.manual = False
        self.error = ""
        self.address = ""
        self.confirmed_boot_default = None
        self.restart_required = False
        self.changed.emit()

    def request(
        self, operation: str = "detect", value: int | None = None,
        *, firmware_request_id: str | None = None,
    ) -> None:
        if self.busy:
            return
        self.busy = True
        self.manual = False
        self.error = ""
        if operation != "detect":
            self.confirmed_boot_default = None
            self.state = None
        self._request_id = uuid4().hex
        self.changed.emit()
        if firmware_request_id is not None and operation == "detect":
            self.manager.request_switch_metadata(self._request_id, firmware_request_id)
        else:
            self.manager.request_switch_band(self._request_id, operation, value)

    def _completed(self, request_id, operation, result, error):
        if request_id != self._request_id:
            return
        self._request_id = None
        self.busy = False
        self.state = result
        self.error = str(error or "")
        self.address = result.address if result else getattr(error, "address", "")
        if error:
            self.confirmed_boot_default = None
        elif operation == "default" and result.capability == "default_only":
            self.restart_required = True
        self.changed.emit()
        self.finished.emit(operation, result, error)

    def continue_manually(self) -> None:
        self.manual = True
        self.changed.emit()

    @property
    def effective_band(self) -> str | None:
        if self.manual or self.state is None or self.busy:
            return None
        if self.state.current_band is not None:
            return band_name(self.state.current_band)
        if self.confirmed_boot_default == self.state.default_band:
            return band_name(self.state.default_band)
        return None

    def confirm_boot(self) -> None:
        if self.state is None or self.state.capability != "default_only":
            raise ValueError("No default-only board is identified.")
        self.confirmed_boot_default = self.state.default_band
        self.restart_required = False
        self.changed.emit()
