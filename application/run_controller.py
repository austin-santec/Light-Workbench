"""Controller for the real hardware-run lifecycle.

The controller owns the Qt thread and measurement worker. The UI receives
operator-facing signals from this class and sends commands back through queued
signals, so it does not call worker methods across thread boundaries directly.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from PyQt5.QtCore import QObject, QThread, Qt, pyqtSignal, pyqtSlot

from application.timing import LIVE_WRITE_INTERVAL_SECONDS
from domain.extra_ports import ExtraChannelRoutingMethod
from domain.measurement_timing import MeasurementTimingProfile
from domain.models import RunState
from domain.wavelengths import MeasurementConfiguration
from hardware.interfaces import OpticalSwitch, PowerMeter
from application.measurement_worker import MeasurementWorker


@dataclass(frozen=True)
class HardwareRunRequest:
    """Inputs needed to start one hardware measurement workflow."""

    power_meter_factory: Callable[[], PowerMeter]
    switch_factory: Callable[[], OpticalSwitch]
    channels: Sequence[int] | None
    reference_powers: Mapping[int, float]
    manual_channel_order: bool = False
    existing_channels: Sequence[int] | None = None
    resume_existing: bool = False
    resume_full_pass: bool = False
    live_write_mode: bool = False
    live_write_interval: float = LIVE_WRITE_INTERVAL_SECONDS
    measurement_timing: MeasurementTimingProfile | None = None
    support_logger: object | None = None
    workflow_id: str = ""
    reference_snapshot: Mapping[str, object] | None = None
    measurement_configuration: MeasurementConfiguration | None = None
    front_panel_channel_count: int | None = None
    offer_extra_ports: bool = False
    extra_only: bool = False
    run_mode: str = "new"
    retest: bool = False
    existing_extra_physical_ports: Sequence[int] | None = None
    existing_extra_logical_channels: Sequence[int] | None = None
    extra_channel_routing_method: ExtraChannelRoutingMethod = (
        ExtraChannelRoutingMethod.SCPI_MAPPED
    )
    persistence_run_id: int | None = None
    effective_channel_map: Mapping[int, int] | None = None
    expected_operating_band: str | None = None
    expected_switch_bands: Sequence | None = None
    switch_extra_targets: Sequence | None = None
    existing_switch_extras: Mapping[int, Sequence[int]] | None = None


class HardwareRunController(QObject):
    """Own one real hardware run and expose a UI-safe command boundary."""

    channel_selection_required = pyqtSignal(int, object)
    continuation_selection_required = pyqtSignal(int, object, int)
    channel_configuration_ready = pyqtSignal(int)
    operator_required = pyqtSignal(int, int)
    reading_ready = pyqtSignal(int, int, float, float)
    reading_token_ready = pyqtSignal(object)
    provisional_measurement_ready = pyqtSignal(object)
    persistence_requested = pyqtSignal(object)
    persistence_request_rejected = pyqtSignal(object, str)
    progress_changed = pyqtSignal(int, int)
    completed = pyqtSignal()
    stopped = pyqtSignal()
    failed = pyqtSignal(str)
    band_verification_failed = pyqtSignal(object)
    thread_finished = pyqtSignal()
    state_changed = pyqtSignal(object)
    device_status_changed = pyqtSignal(object)
    extra_port_offer_required = pyqtSignal(int, object)
    extra_port_phase_changed = pyqtSignal(str, int, object)
    extra_port_confirmation_required = pyqtSignal(int, object)
    extra_port_issue = pyqtSignal(int, str, str)
    switch_extras_finished = pyqtSignal(object)

    # These signals are connected to worker slots after the worker enters its
    # thread. Qt queues UI commands safely into the worker thread.
    _continue_requested = pyqtSignal()
    _read_requested = pyqtSignal()
    _write_requested = pyqtSignal(object)
    _persistence_ack_requested = pyqtSignal(object)
    _select_next_requested = pyqtSignal(int)
    _select_resume_requested = pyqtSignal(int)
    _change_requested = pyqtSignal(int, bool)
    _finish_manual_requested = pyqtSignal()
    _stop_requested = pyqtSignal()
    _choose_extra_ports_requested = pyqtSignal(bool)
    _extra_port_action_requested = pyqtSignal(str)

    def __init__(self, parent=None, worker_factory=MeasurementWorker):
        super().__init__(parent)
        self.worker_factory = worker_factory
        self.thread: QThread | None = None
        self.worker: QObject | None = None
        self.state = RunState.IDLE
        self._live_write_mode = False
        self._command_connections: list[tuple[Any, Any]] = []

    @property
    def is_active(self) -> bool:
        """Whether this controller still owns a worker or its thread."""
        return self.worker is not None or self.thread is not None

    def _set_state(self, state: RunState) -> None:
        if self.state == state:
            return
        self.state = state
        self.state_changed.emit(state)

    def start(self, request: HardwareRunRequest) -> None:
        """Create and start the worker for one requested hardware run."""
        if self.is_active:
            raise RuntimeError("A hardware run is already active.")

        self._live_write_mode = bool(request.live_write_mode)
        self._set_state(RunState.STARTING)
        meter = None
        switch = None
        worker = None
        thread = None
        try:
            meter = request.power_meter_factory()
            switch = request.switch_factory()
            worker = self.worker_factory(
                meter,
                switch,
                request.channels,
                request.reference_powers,
                manual_channel_order=request.manual_channel_order,
                existing_channels=request.existing_channels,
                resume_existing=request.resume_existing,
                resume_full_pass=request.resume_full_pass,
                live_write_mode=request.live_write_mode,
                live_write_interval=request.live_write_interval,
                measurement_timing=request.measurement_timing,
                support_logger=request.support_logger,
                workflow_id=request.workflow_id,
                measurement_configuration_value=request.measurement_configuration,
                front_panel_channel_count=request.front_panel_channel_count,
                offer_extra_ports=request.offer_extra_ports,
                extra_only=request.extra_only,
                run_mode=request.run_mode,
                retest=request.retest,
                existing_extra_physical_ports=request.existing_extra_physical_ports,
                existing_extra_logical_channels=(
                    request.existing_extra_logical_channels
                ),
                extra_channel_routing_method=request.extra_channel_routing_method,
                persistence_run_id=request.persistence_run_id,
                effective_channel_map=request.effective_channel_map,
                expected_operating_band=request.expected_operating_band,
                expected_switch_bands=request.expected_switch_bands,
                switch_extra_targets=request.switch_extra_targets,
                existing_switch_extras=request.existing_switch_extras,
            )
            thread = QThread(self)
            worker.moveToThread(thread)
            self.worker = worker
            self.thread = thread
            self._connect_worker(worker, thread)
            thread.started.connect(worker.run)
            thread.start()
        except Exception:
            # Release adapters if setup fails before the worker can run. This
            # matters when a Qt connection or thread allocation fails after
            # the worker has been constructed but before thread.start().
            devices = (
                (getattr(worker, "power_meter", None), getattr(worker, "switch", None))
                if worker is not None
                else (meter, switch)
            )
            for device in devices:
                if device is not None:
                    try:
                        device.close()
                    except Exception:
                        pass
            if thread is not None and not thread.isRunning():
                thread.deleteLater()
            self.worker = None
            self.thread = None
            self._set_state(RunState.IDLE)
            raise

    def _connect_worker(self, worker: QObject, thread: QThread) -> None:
        worker.band_verification_failed.connect(self.band_verification_failed)
        worker.channel_selection_required.connect(self._relay_channel_selection)
        worker.continuation_selection_required.connect(
            self._relay_continuation_selection
        )
        worker.channel_configuration_ready.connect(
            self.channel_configuration_ready
        )
        worker.operator_required.connect(self._relay_operator_required)
        worker.reading_ready.connect(self._relay_reading_ready)
        worker.reading_token_ready.connect(self.reading_token_ready)
        worker.provisional_measurement_ready.connect(
            self.provisional_measurement_ready
        )
        worker.persistence_requested.connect(self.persistence_requested)
        worker.persistence_request_rejected.connect(
            self.persistence_request_rejected
        )
        worker.progress_changed.connect(self.progress_changed)
        worker.device_status_changed.connect(self.device_status_changed)
        worker.extra_port_offer_required.connect(self.extra_port_offer_required)
        worker.extra_port_phase_changed.connect(self.extra_port_phase_changed)
        worker.extra_port_confirmation_required.connect(
            self.extra_port_confirmation_required
        )
        worker.extra_port_issue.connect(self.extra_port_issue)
        worker.switch_extras_finished.connect(self.switch_extras_finished)
        worker.completed.connect(self._worker_completed)
        worker.stopped.connect(self._worker_stopped)
        worker.failed.connect(self._worker_failed)
        worker.completed.connect(thread.quit)
        worker.stopped.connect(thread.quit)
        worker.failed.connect(thread.quit)

        command_connections = [
            (self._continue_requested, worker.continue_current),
            (self._read_requested, worker.read_current),
            (self._write_requested, worker.write_current),
            (
                self._persistence_ack_requested,
                worker.acknowledge_persisted_measurement,
            ),
            (self._select_next_requested, worker.select_next_channel),
            (self._select_resume_requested, worker.select_resume_channel),
            (self._change_requested, worker.change_channel),
            (self._finish_manual_requested, worker.finish_manual_pass),
            (self._stop_requested, worker.stop),
            (self._choose_extra_ports_requested, worker.choose_extra_port_testing),
            (self._extra_port_action_requested, worker.extra_port_action),
        ]
        for signal, slot in command_connections:
            # MeasurementWorker.run intentionally blocks on threading.Event
            # objects. Its command slots only set those thread-safe events,
            # so direct delivery is required while its event loop is busy.
            signal.connect(slot, type=Qt.DirectConnection)
        self._command_connections = command_connections
        thread.finished.connect(self._thread_finished)

    def _relay_channel_selection(self, channel_count, completed_channels):
        self._set_state(RunState.WAITING_FOR_CABLE)
        self.channel_selection_required.emit(channel_count, completed_channels)

    def _relay_continuation_selection(
        self,
        channel_count,
        completed_channels,
        default_channel,
    ):
        self._set_state(RunState.WAITING_FOR_CABLE)
        self.continuation_selection_required.emit(
            channel_count,
            completed_channels,
            default_channel,
        )

    def _relay_operator_required(self, channel, physical_port):
        self._set_state(RunState.WAITING_FOR_CABLE)
        self.operator_required.emit(channel, physical_port)

    def _relay_reading_ready(self, channel, physical_port, loss_1310, loss_1550):
        self._set_state(
            RunState.READING if self._live_write_mode else RunState.READY_TO_WRITE
        )
        self.reading_ready.emit(channel, physical_port, loss_1310, loss_1550)

    def _worker_completed(self):
        self._set_state(RunState.COMPLETED)
        self.completed.emit()

    def _worker_stopped(self):
        self._set_state(RunState.STOPPED)
        self.stopped.emit()

    def _worker_failed(self, message):
        self._set_state(RunState.FAILED)
        self.failed.emit(message)

    def _disconnect_commands(self) -> None:
        for signal, slot in self._command_connections:
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._command_connections = []

    @pyqtSlot()
    def _thread_finished(self):
        # Do not call worker.deleteLater() after the worker thread's event loop
        # has stopped. This preserves the shutdown ordering that avoids native
        # Qt crashes with the vendor hardware DLL.
        self._disconnect_commands()
        thread = self.thread
        self.worker = None
        self.thread = None
        self._set_state(RunState.IDLE)
        if thread is not None:
            thread.deleteLater()
        self.thread_finished.emit()

    def _invoke_command(self, signal, *args) -> None:
        if self.worker is not None:
            signal.emit(*args)

    def continue_current(self) -> None:
        self._invoke_command(self._continue_requested)

    def read_current(self) -> None:
        self._invoke_command(self._read_requested)

    def select_next_channel(self, channel: int) -> None:
        self._invoke_command(self._select_next_requested, int(channel))

    def select_resume_channel(self, channel: int) -> None:
        self._invoke_command(self._select_resume_requested, int(channel))

    def change_channel(self, channel: int, resume_interrupted: bool = False) -> None:
        self._invoke_command(
            self._change_requested,
            int(channel),
            bool(resume_interrupted),
        )

    def finish_manual_pass(self) -> None:
        self._invoke_command(self._finish_manual_requested)

    def write_current(self, provisional_measurement=None) -> None:
        self._set_state(RunState.WRITING)
        self._invoke_command(self._write_requested, provisional_measurement)

    def acknowledge_persisted_measurement(self, acknowledgement) -> None:
        """Release the worker after the exact sample is persisted."""
        self._set_state(RunState.WRITING)
        self._invoke_command(self._persistence_ack_requested, acknowledgement)

    def stop(self) -> None:
        if self.worker is not None:
            self._set_state(RunState.STOPPING)
            self._invoke_command(self._stop_requested)

    def choose_extra_port_testing(self, enabled: bool) -> None:
        self._invoke_command(self._choose_extra_ports_requested, bool(enabled))

    def extra_port_action(self, action: str) -> None:
        self._invoke_command(self._extra_port_action_requested, str(action))

    def stop_and_wait(self, timeout_ms: int = 5000) -> bool:
        """Request stop and wait during application shutdown."""
        self.stop()
        if self.thread is None:
            return True
        return self.thread.wait(timeout_ms)
