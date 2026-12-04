"""Automatic, non-recording idle readings with asynchronous foreground handoff."""

from concurrent.futures import Future
from dataclasses import dataclass
import math
from threading import Event
from typing import Callable

from PyQt5.QtCore import QObject, QTimer, pyqtSignal

from domain.hardware_connection import HardwareBusyError, HardwareNotReadyError
from domain.measurement import calculate_insertion_loss
from domain.measurement_timing import MeasurementTimingProfile
from domain.wavelengths import MeasurementConfiguration


IDLE_LIVE_OWNER = "Idle live preview"


@dataclass(frozen=True)
class IdleLiveContext:
    device_key: tuple
    configuration: MeasurementConfiguration
    timing: MeasurementTimingProfile
    reference_id: str = ""
    reference_powers: tuple[float, float] | None = None


@dataclass(frozen=True)
class IdleLiveReading:
    context: IdleLiveContext
    values: tuple[float, float]
    unit: str


class IdleLiveController(QObject):
    """One outstanding read, no persistence, and no native calls on the GUI thread."""

    reading_ready = pyqtSignal(object)
    changed = pyqtSignal()
    failed = pyqtSignal(object, str)
    _completed = pyqtSignal(object, object)

    def __init__(self, request_read: Callable, parent=None):
        super().__init__(parent)
        self._request_read = request_read
        self.context = None
        self.enabled = True
        self.closed = False
        self._generation = 0
        self._request = None
        self._waiters = []
        self._fault_device = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.read_now)
        self._completed.connect(self._finish)

    @property
    def busy(self) -> bool:
        return self._request is not None

    def reset_error(self) -> None:
        self._fault_device = None

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        if enabled:
            self.reset_error()
        else:
            self.suspend()
        self.changed.emit()

    def set_context(self, context: IdleLiveContext | None) -> None:
        if self.closed or not self.enabled:
            context = None
        if context == self.context:
            return
        self.suspend()
        self.context = context
        self.changed.emit()
        self._schedule(0)

    def suspend(self) -> None:
        self.timer.stop()
        self._generation += 1
        self.context = None
        if self._request is not None:
            self._request[3].set()
        self.changed.emit()

    def when_idle(self, callback: Callable[[], None]) -> None:
        """Run only after acquisition/source cleanup and lease release complete."""
        request = self._request
        if request is not None and request[2].done():
            self._finish(request, request[2])
        if self.busy:
            self._waiters.append(callback)
        elif not self.closed:
            callback()

    def read_now(self) -> None:
        context = self.context
        if (
            self.busy or self.closed or not self.enabled or context is None
            or self._fault_device == context.device_key[:3]
        ):
            return
        cancelled = Event()
        try:
            future = self._request_read(context, cancelled)
        except Exception as error:
            self._fault_device = context.device_key[:3]
            self.failed.emit(context, str(error))
            self.changed.emit()
            return
        request = (self._generation, context, future, cancelled)
        self._request = request
        future.add_done_callback(lambda completed: self._completed.emit(request, completed))

    def _finish(self, request, future: Future) -> None:
        if self._request is not request:
            return
        self._request = None
        generation, context, _future, cancelled = request
        current = (
            not self.closed and not cancelled.is_set()
            and generation == self._generation and context == self.context
        )
        try:
            powers = future.result()
            if current and powers is not None:
                wavelengths = context.configuration.opm_wavelengths_nm
                raw = tuple(float(powers[value]) for value in wavelengths)
                if not all(math.isfinite(value) for value in raw):
                    raise ValueError("The meter returned a non-finite power reading.")
                if context.reference_powers is None:
                    reading = IdleLiveReading(context, raw, "dBm")
                else:
                    losses = calculate_insertion_loss(
                        dict(zip(wavelengths, context.reference_powers)),
                        dict(zip(wavelengths, raw)), wavelengths,
                    )
                    reading = IdleLiveReading(
                        context, tuple(losses[value] for value in wavelengths), "dB"
                    )
                self.reading_ready.emit(reading)
        except (HardwareBusyError, HardwareNotReadyError):
            # A foreground owner or a changed connection is a normal pause.
            pass
        except Exception as error:
            self._fault_device = context.device_key[:3]
            if not self.closed:
                self.failed.emit(context, str(error))
                self.changed.emit()
        waiters, self._waiters = self._waiters, []
        for callback in waiters:
            if not self.closed:
                callback()
        if self.context is not None:
            self._schedule(self.context.timing.live_update_pause_ms)

    def _schedule(self, delay_ms: int) -> None:
        if (
            not self.busy and not self.closed and self.enabled
            and self.context is not None
            and self._fault_device != self.context.device_key[:3]
        ):
            self.timer.start(delay_ms)

    def close(self) -> None:
        self.closed = True
        self.suspend()
        self._waiters.clear()
