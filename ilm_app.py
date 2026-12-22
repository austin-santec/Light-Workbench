"""PyQt5 desktop viewer for insertion-loss run data."""

import sys
import time
import traceback
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from PyQt5.QtCore import (
    QItemSelectionModel,
    QSettings,
    QTimer,
    Qt,
    QUrl,
    pyqtSignal,
)
from PyQt5.QtGui import QColor, QDesktopServices, QIcon, QKeySequence, QPixmap
from PyQt5.QtWidgets import (
    QAction,
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QFileDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QInputDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QToolButton,
    QMenu,
    QKeySequenceEdit,
    QLineEdit,
    QSpinBox,
    QSizePolicy,
    QShortcut,
    QSplitter,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QPlainTextEdit,
    QProgressDialog,
    QRadioButton,
    QButtonGroup,
    QScrollArea,
)

from application.run_controller import HardwareRunController
from application.hardware_connection import HardwareConnectionManager
from application.support_logging import (
    SupportLoggingService,
    get_support_logging_service,
    install_exception_hooks,
    set_support_logging_service,
)
from application.live_controller import LiveILReadingController
from application.hardware_planning import parse_hardware_channels
from application.hardware_session import HardwareRunSession
from application.run_start import (
    build_hardware_run_request,
    evaluate_extra_port_offer_eligibility,
    prepare_hardware_run,
)
from application.run_preflight import (
    RunPreflightIssueCategory,
    validate_run_preflight,
)
from application.admin_session import AdminSession
from application.part_number_lookup import (
    PartNumberLookupController,
    classify_part_lookup_error,
)
from application.coc_workflow import CocRunOption, CocWorkflow
from application.database_primary_workflow import DatabaseRunContext
from application.database_health_monitor import DatabaseHealthMonitor
from application.replacement_persistence_workflow import (
    ReplacementBatchValidationError,
)
from application.run_lifecycle_workflow import DatabaseRunUnavailableError
from application.reference_session import ReferenceSession
from infrastructure.database.connection import DatabaseConnectionError
from domain.measurement import (
    calculate_insertion_loss,
    format_dark_reference_error,
    validate_insertion_loss,
    validate_reference_measurements,
)
from domain.reference import ReferenceMethod, new_reference_snapshot
from domain.wavelengths import (
    MM_WAVELENGTH_PROFILE,
    SM_SOURCE_PROFILE,
    SM_WAVELENGTH_PROFILE,
    MeasurementClassification,
    SourceCapabilityProfile,
    configuration_from_metadata,
    measurement_configuration,
    profile_from_metadata,
    source_profile_for_mode,
    wavelength_profile,
)
from domain.hardware_connection import (
    HardwareBusyError,
    HardwareCapability,
    HardwareNotReadyError,
    RemoteControlState,
)
from domain.models import (
    ChannelMode,
    ConnectionState,
    DeviceCategory,
    DeviceInfo,
    MeasurementPersistenceAcknowledgement,
    PendingMeasurementToken,
    ProvisionalMeasurement,
)
from domain.extra_ports import (
    ExtraChannelRoutingMethod,
    ExtraPortPhaseStatus,
    PhysicalPortRouteStatus,
)
from domain.limit_profiles import (
    LimitProfile,
    default_limit_profiles,
    legacy_limit_profile,
    normalize_switch_model,
    profile_key,
    resolve_loaded_run_profile,
)
from domain.comparison import comparison_values, index_measurements
from domain.measurement_attempts import (
    latest_attempt_for_channel,
    new_measurement_attempt,
    normalise_attempts,
)
from domain.raw_export import MAX_COPY_DECIMAL_PLACES, format_raw_measurements
from domain.part_numbers import parse_osx_part_number
from domain.operator_session import LAST_STATION_SETTING, OperatorSession
from domain.database_records import (
    MEASUREMENT_ROLE_EXTRA_CANDIDATE,
    MEASUREMENT_ROLE_LOGICAL_CHANNEL,
    SwitchSpec,
    UnitSpec,
)
from domain.unit_switch_assignments import (
    AssignmentChangeRequiredError,
    NewHardwarePairingConfirmationRequired,
)
from domain.coc_preparation import CocSourceRun
from domain.run_purpose import (
    RUN_PURPOSE_OPTIONS,
    normalize_run_purpose,
    run_purpose_label,
)
from domain.run_status import (
    COMPLETION_COMPLETE,
    COMPLETION_INCOMPLETE,
    COMPLETION_IN_PROGRESS,
    COMPLETION_INTERRUPTED,
    COMPLETION_UNKNOWN,
    RESULT_COMPOSITE,
    RESULT_FAIL_RECOVERABLE,
    RESULT_FAIL_UNRECOVERABLE,
    RESULT_PASS,
    RESULT_PASS_OPTIMIZATION,
    RESULT_PASS_REVIEW,
    RESULT_REVIEW,
    RESULT_SUPPLEMENTAL,
    assess_run_status,
    planned_channels_from_metadata,
    utc_now,
)
from domain.timing import SwitchTestTimer
from domain.timing import format_duration
from domain.run_sessions import RunSessionCheckpoint, summarize_run_timing
from application.run_session_timing import RunSessionClock, TimingCheckpointWriter
from hardware.factory import HardwareFactory
from infrastructure.coc_exporter import (
    COC_TEMPLATE_45_FILENAME,
    COC_TEMPLATE_48_FILENAME,
    DEFAULT_PART_LOOKUP_PARENT,
    DEFAULT_PART_LOOKUP_ROOT,
    FileCocExporter,
)
from infrastructure.run_repository import DEFAULT_RUN_ROOT, FileRunRepository
from infrastructure.unit_repository import FileUnitRepository
from infrastructure.limit_profile_repository import LimitProfileRepository
from infrastructure.timing_profile_repository import TimingProfileRepository
from infrastructure.support_bundle import export_support_bundle
from hardware.optical_switch import OSX150
from hardware.power_meter import SantecPowerMeter, SimulatedPowerMeter
from run_data import MeasurementRecord, RunData
from domain.replacements import (
    ReplacementReading,
    analyze_replacements,
    effective_replacements,
    legacy_replacement_history,
    new_replacement_event,
    new_replacement_void_event,
    normalise_completed_replacements,
    normalise_replacement_history,
    recommendation_category,
)
from tools.dependency_check import DependencyReport, collect_dependency_report
from ui.red_light_test import RedLightTestDialog
from config.app_info import APP_NAME, APP_TAGLINE, APP_VERSION, about_text
from ui.live_il_reading import LiveILReadingDialog, LiveILReadingWorker
from ui.power_measurement_diagnostics import PowerMeasurementDiagnosticsDialog
from ui.hardware_status import HardwareStatusPanel
from ui.support_logs import LoggingStatusDialog, SupportBundleDialog
from ui.admin_config import AdminConfigDialog, AdminPasswordDialog
from ui.timing_profiles import TimingProfilesDialog
from ui.reading_history import ReadingHistoryDialog
from ui.coc_export_dialog import CocExportDialog, format_optimization_warning
from ui.coc_snapshot_loader import read_coc_snapshot
from domain.coc_report import report_wavelengths
from ui.switch_ip import SwitchIpAddressDialog
from ui.database_reports import DatabaseReportsDialog
from ui.database_replacements import DatabaseReplacementDialog
from ui.database_status import DatabaseStatusIndicator
from ui.collapsible_group_box import CollapsibleGroupBox
from ui.unit_folder_lookup import UnitFolderLookupDialog
from ui.unit_notes import UnitNotesDialog
from ui.operator_session import OperatorSessionDialog
from ui.switch_band import SwitchBandPanel
from ui.switch_band_workflow import SwitchBandWorkflowMixin
from ui.switch_firmware import SwitchFirmwareWorkflowMixin
from ui.switch_setup_workflow import SwitchSetupWorkflowMixin
from domain.multi_switch_run import run_switch_for_port
from ui.multi_switch_run_workflow import MultiSwitchRunWorkflowMixin
from ui.idle_live_workflow import IdleLiveWorkflowMixin
from ui.reading_table import ReadingTablePresenter, ReadingTableRow
from application.idle_live import IDLE_LIVE_OWNER
from domain.support_events import SupportEventCategory, SupportLogLevel
from config.app_config import DEFAULT_PATHS
from domain.measurement_timing import (
    MeasurementTimingProfile,
    default_measurement_timing_profiles,
)


ACCENT = "#e60013"
DANGER = QColor("#ffe1dc")
DEFAULT_READ_SHORTCUT = "Return"
KEYPAD_ENTER_SHORTCUT = "Enter"
FILTER_ALL = 0
FILTER_WITHIN_LIMIT = 1
FILTER_ANY_OVER_LIMIT = 2
NORMAL_BRANDING_ASSET = "C&C lulu.png"
ADMIN_BRANDING_ASSET = "C&C lulu white eyes.png"


def bundled_asset_path(filename):
    """Return an asset path in source or a packaged PyInstaller build."""
    roots = [Path(__file__).resolve().parent]
    if getattr(sys, "_MEIPASS", None):
        roots.insert(0, Path(sys._MEIPASS))
    return next(
        (
            root_path / "assets" / filename
            for root_path in roots
            if (root_path / "assets" / filename).is_file()
        ),
        None,
    )


FILTER_1310_OVER_LIMIT = 3
FILTER_1550_OVER_LIMIT = 4
FILTER_BOTH_OVER_LIMIT = 5
STANDARD_PART_NUMBERS = [
    "OSX-150-1A-008-09-FA-00B-1H",
    "OSX-150-1A-012-09-FA-00B-2HD",
    "OSX-150-1A-016-PM-FA-00B-2H",
    "OSX-150-1A-048-09-FA-00B-3H",
    "OSX-150-1A-036-09-FA-00B-2H",
]

LIGHT_STYLESHEET = """
QMainWindow { background: #eceff1; }
QWidget#central_widget { background: #eceff1; }
QGroupBox { background: #f7f8f9; font-weight: 600; border: 1px solid #c7cdd1; border-radius: 6px; margin-top: 12px; padding: 12px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; color: #e60013; }
QDialog, QMessageBox, QInputDialog, QProgressDialog { background: white; color: #202124; font-size: 13px; }
QDialog QLabel, QMessageBox QLabel, QInputDialog QLabel, QProgressDialog QLabel { color: #202124; font-size: 13px; }
QPushButton { background: #e60013; color: white; border: none; border-radius: 4px; padding: 8px 14px; font-weight: 600; }
QPushButton:hover { background: #b80010; }
QPushButton:disabled { background: #8b000b; color: #f3c7ca; }
QToolButton { background: #e60013; color: white; border: none; border-radius: 4px; padding: 8px 12px; font-weight: 600; }
QToolButton:hover { background: #b80010; }
QToolButton:disabled { background: #8b000b; color: #f3c7ca; }
QToolButton#collapse_toggle { background: transparent; color: #e60013; border: none; padding: 2px 6px; font-size: 11px; }
QToolButton#collapse_toggle:hover { background: #ffe8e8; }
QPushButton#hardware_primary_control { padding: 11px 20px; font-size: 16px; font-weight: 800; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { background: white; }
QDoubleSpinBox { padding: 5px; }
QTableWidget { background: white; border: 1px solid #c8d5d6; gridline-color: #dbe4e5; }
QHeaderView::section { background: #e4eeee; padding: 7px; border: none; font-weight: 600; }
QLabel#title { color: #e60013; font-size: 22px; font-weight: 700; }
QLabel#subtitle { color: #587073; }
QLabel#metric { color: #a6000d; font-size: 14px; font-weight: 700; }
QLabel#reading { color: #164e6b; font-size: 28px; font-weight: 800; }
QLabel#reading_channel { color: #587073; font-size: 16px; font-weight: 700; }
QLabel#reading_status { color: #587073; font-size: 16px; font-weight: 600; }
QLabel#live_indicator { color: #e60013; font-size: 14px; font-weight: 800; }
QLabel#button_title { color: white; font-size: 14px; font-weight: 800; }
QLabel#button_shortcut { color: #ffe8e8; font-size: 8px; font-weight: 500; }
QScrollArea#info_scroll_area { border: none; background: transparent; }
QWidget#info_scroll_viewport, QWidget#info_panel { background: #eceff1; }
QScrollBar:vertical { background: #e1e4e6; width: 12px; margin: 0; }
QScrollBar::handle:vertical { background: #aeb7bb; min-height: 24px; border-radius: 5px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
"""

DARK_STYLESHEET = """
QMainWindow, QWidget#central_widget { background: #202124; color: #e8eaed; }
QWidget { color: #e8eaed; }
QMenuBar { background: #292b2f; color: #e8eaed; border-bottom: 1px solid #454a52; }
QMenuBar::item { background: transparent; padding: 5px 9px; }
QMenuBar::item:selected, QMenu::item:selected { background: #e60013; color: white; }
QMenu { background: #2d3035; color: #e8eaed; border: 1px solid #4a4f57; }
QMenu::item { padding: 6px 24px 6px 12px; }
QGroupBox { background: #2b2e33; color: #e8eaed; font-weight: 600; border: 1px solid #4a4f57; border-radius: 6px; margin-top: 12px; padding: 12px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 5px; color: #e60013; }
QDialog, QMessageBox, QInputDialog, QProgressDialog { background: #202124; color: #e8eaed; font-size: 13px; }
QDialog QLabel, QMessageBox QLabel, QInputDialog QLabel, QProgressDialog QLabel { color: #e8eaed; font-size: 13px; }
QPushButton { background: #e60013; color: white; border: none; border-radius: 4px; padding: 8px 14px; font-weight: 600; }
QPushButton:hover { background: #b80010; }
QPushButton:disabled { background: #8b000b; color: #f3c7ca; }
QToolButton { background: #e60013; color: white; border: none; border-radius: 4px; padding: 8px 12px; font-weight: 600; }
QToolButton:hover { background: #b80010; }
QToolButton:disabled { background: #8b000b; color: #f3c7ca; }
QToolButton#collapse_toggle { background: transparent; color: #ff6670; border: none; padding: 2px 6px; font-size: 11px; }
QToolButton#collapse_toggle:hover { background: #3a2529; }
QPushButton#hardware_primary_control { padding: 11px 20px; font-size: 16px; font-weight: 800; }
QPushButton#hardware_primary_control QLabel#button_title { font-size: 16px; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit { background: #373a40; color: #e8eaed; border: 1px solid #5a6069; selection-background-color: #e60013; selection-color: white; }
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled { background: #2b2e33; color: #9299a3; }
QComboBox QAbstractItemView { background: #373a40; color: #e8eaed; selection-background-color: #e60013; }
QDoubleSpinBox { padding: 5px; }
QTableWidget { background: #25272b; alternate-background-color: #2b2e33; color: #e8eaed; border: 1px solid #4a4f57; gridline-color: #454a52; selection-background-color: #8b000b; selection-color: white; }
QHeaderView::section { background: #3a3e45; color: #f0f2f4; padding: 7px; border: none; font-weight: 600; }
QStatusBar { background: #292b2f; color: #c7cdd4; }
QLabel#title { color: #e60013; font-size: 22px; font-weight: 700; }
QLabel#subtitle { color: #b3bbc5; }
QLabel#metric { color: #ff6670; font-size: 14px; font-weight: 700; }
QLabel#reading { color: #8bc9ee; font-size: 28px; font-weight: 800; }
QLabel#reading_channel { color: #b3bbc5; font-size: 16px; font-weight: 700; }
QLabel#reading_status { color: #b3bbc5; font-size: 16px; font-weight: 600; }
QLabel#live_indicator { color: #e60013; font-size: 14px; font-weight: 800; }
QLabel#button_title { color: white; font-size: 14px; font-weight: 800; }
QLabel#button_shortcut { color: #ffe8e8; font-size: 8px; font-weight: 500; }
QScrollArea#info_scroll_area { border: none; background: transparent; }
QWidget#info_scroll_viewport, QWidget#info_panel { background: #202124; }
QScrollBar:vertical { background: #2b2e33; width: 12px; margin: 0; }
QScrollBar::handle:vertical { background: #5a6069; min-height: 24px; border-radius: 5px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QToolTip { background: #373a40; color: #e8eaed; border: 1px solid #5a6069; }
"""

DARK_DANGER = QColor("#5b1f25")
DARK_DANGER_TEXT = QColor("#ffd7d7")


def format_channel_summary(channels):
    """Format an over-limit count together with its channel numbers."""
    channels = list(channels)
    count = len(channels)
    if not channels:
        return "0 (-)"
    return "%d (%s)" % (count, ", ".join(str(channel) for channel in channels))


class DependencyCheckDialog(QDialog):
    """Display a diagnostic report without adding it to run or COC metadata."""

    def __init__(self, report: DependencyReport, parent=None):
        super().__init__(parent)
        self.report = report
        self.setWindowTitle("%s - Dependency Check" % APP_NAME)
        self.resize(780, 520)

        layout = QVBoxLayout(self)
        summary = QLabel(
            "Overall status: %s\nComputer: %s\nChecked: %s"
            % (report.overall_status, report.computer_name, report.checked_at)
        )
        summary.setWordWrap(True)
        dark_mode = bool(getattr(parent, "dark_mode_enabled", False))
        summary.setStyleSheet(
            "font-size: 15px; font-weight: 700; color: %s;"
            % (
                "#e60013"
                if report.overall_status == "ACTION REQUIRED"
                else ("#8bc9ee" if dark_mode else "#164e6b")
            )
        )
        layout.addWidget(summary)

        self.report_view = QPlainTextEdit()
        self.report_view.setReadOnly(True)
        self.report_view.setPlainText(report.as_text())
        layout.addWidget(self.report_view, 1)

        button_layout = QHBoxLayout()
        self.copy_button = QPushButton("Copy Report")
        self.copy_button.clicked.connect(self.copy_report)
        button_layout.addWidget(self.copy_button)
        button_layout.addStretch()
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.accept)
        button_layout.addWidget(close_button)
        layout.addLayout(button_layout)

    def copy_report(self):
        QApplication.clipboard().setText(self.report.as_text())
        self.copy_button.setText("Report Copied")


class AboutDialog(QDialog):
    """Display Light Workbench project and release information."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("About %s" % APP_NAME)
        self.setMinimumSize(500, 360)

        layout = QVBoxLayout(self)
        title = QLabel(APP_NAME)
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(
            "font-size: 26px; font-weight: 800; color: #e60013;"
        )
        layout.addWidget(title)

        self.tagline_label = QLabel(APP_TAGLINE)
        self.tagline_label.setAlignment(Qt.AlignCenter)
        dark_mode = bool(getattr(parent, "dark_mode_enabled", False))
        self.tagline_label.setStyleSheet(
            "font-size: 14px; font-style: italic; color: %s;"
            % ("#b3bbc5" if dark_mode else "#164e6b")
        )
        layout.addWidget(self.tagline_label)

        self.about_view = QPlainTextEdit()
        self.about_view.setReadOnly(True)
        self.about_view.setPlainText(about_text())
        layout.addWidget(self.about_view, 1)

        button_layout = QHBoxLayout()
        self.copy_button = QPushButton("Copy")
        self.copy_button.clicked.connect(self.copy_about)
        button_layout.addWidget(self.copy_button)
        button_layout.addStretch()
        close_button = QPushButton("OK")
        close_button.clicked.connect(self.accept)
        button_layout.addWidget(close_button)
        layout.addLayout(button_layout)

    def copy_about(self):
        QApplication.clipboard().setText(about_text())
        self.copy_button.setText("Copied")


class CompletedReplacementDialog(QDialog):
    """Record manual replacements while preserving an append-only history."""

    def __init__(
        self,
        records=None,
        recommendations=None,
        designated_spares=None,
        history=None,
        operator="",
        context=None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Manage Port Replacements")
        self.setMinimumSize(760, 650)
        self.default_operator = str(operator or "").strip()
        self.context = dict(context or {})
        self.history = normalise_replacement_history(history if history is not None else records)
        self._original_events = {
            event["event_id"]: event
            for event in self.history
            if event.get("event_type") == "replacement_recorded"
        }
        initial_records = effective_replacements(self.history)
        self._row_records = []
        self._last_detail_row = -1
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Current Port", "Replacement Port"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._show_selected_details)

        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                "Record port replacements performed outside Light Workbench. "
                "This dialog does not change or verify the OSX mapping."
            )
        )
        layout.addWidget(self.table, 1)

        detail_layout = QFormLayout()
        self.reason_edit = QLineEdit()
        self.reason_edit.setPlaceholderText("Example: Excessive insertion loss")
        self.operator_edit = QLineEdit(self.default_operator)
        self.operator_edit.setPlaceholderText("Initials")
        self.details_edit = QLineEdit()
        self.details_edit.setPlaceholderText("Optional additional details")
        detail_layout.addRow("Reason:", self.reason_edit)
        detail_layout.addRow("Operator:", self.operator_edit)
        detail_layout.addRow("Details:", self.details_edit)
        layout.addLayout(detail_layout)

        row_buttons = QHBoxLayout()
        add_button = QPushButton("Add Replacement")
        add_button.clicked.connect(self.add_row)
        row_buttons.addWidget(add_button)
        replace_again_button = QPushButton("Replace Again...")
        replace_again_button.clicked.connect(self.replace_again)
        row_buttons.addWidget(replace_again_button)
        remove_button = QPushButton("Void Selected")
        remove_button.setToolTip(
            "Mark the selected saved replacement inactive without deleting its history."
        )
        remove_button.clicked.connect(self.remove_selected_row)
        row_buttons.addWidget(remove_button)
        row_buttons.addStretch()
        layout.addLayout(row_buttons)

        spare_layout = QFormLayout()
        self.spare_ports_edit = QLineEdit()
        self.spare_ports_edit.setPlaceholderText("Example: 41, 46")
        self.spare_ports_edit.setToolTip(
            "Enter physical spare ports separated by commas."
        )
        self.spare_ports_edit.setText(
            ", ".join(str(port) for port in sorted(designated_spares or []))
        )
        spare_layout.addRow("Designated spare ports:", self.spare_ports_edit)
        layout.addLayout(spare_layout)

        layout.addWidget(QLabel("Append-only audit history:"))
        self.history_table = QTableWidget(0, 6)
        self.history_table.setHorizontalHeaderLabels(
            ["Current", "Replacement", "Reason", "Operator", "Recorded", "Event"]
        )
        self.history_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.history_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.history_table, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept_records)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        if not initial_records:
            initial_records = [
                {
                    "current_port": item["current_physical_port"],
                    "replacement_port": item["candidate_physical_port"],
                }
                for item in (recommendations or [])
            ]
        if initial_records:
            for record in initial_records:
                self.add_row(record)
        else:
            self.add_row()
        self._refresh_history_table()

    def add_row(self, record=None):
        self._sync_selected_details()
        row = self.table.rowCount()
        self.table.insertRow(row)
        values = record or {}
        current_port = values.get("current_port", values.get("original_physical_port", 0))
        replacement_port = values.get(
            "replacement_port", values.get("replacement_physical_port", 0)
        )
        for column, value in enumerate((current_port, replacement_port)):
            spin = QSpinBox()
            spin.setRange(0, 256)
            spin.setSpecialValueText("")
            spin.setValue(int(value or 0))
            self.table.setCellWidget(row, column, spin)
        self._row_records.append(dict(values))
        self.table.selectRow(row)
        self._show_selected_details()

    def _sync_selected_details(self):
        row = self._last_detail_row
        if row < 0:
            row = self.table.currentRow()
        if row < 0 or row >= len(self._row_records):
            return
        record = self._row_records[row]
        record["current_port"] = self.table.cellWidget(row, 0).value()
        record["replacement_port"] = self.table.cellWidget(row, 1).value()
        record["reason"] = self.reason_edit.text().strip()
        record["operator"] = self.operator_edit.text().strip()
        record["reason_details"] = self.details_edit.text().strip()

    def _show_selected_details(self):
        previous_row = self._last_detail_row
        if 0 <= previous_row < len(self._row_records):
            record = self._row_records[previous_row]
            record["reason"] = self.reason_edit.text().strip()
            record["operator"] = self.operator_edit.text().strip()
            record["reason_details"] = self.details_edit.text().strip()
        row = self.table.currentRow()
        if row < 0 or row >= len(self._row_records):
            self.reason_edit.clear()
            self.operator_edit.setText(self.default_operator)
            self.details_edit.clear()
            self._last_detail_row = -1
            return
        self._last_detail_row = row
        record = self._row_records[row]
        self.reason_edit.setText(str(record.get("reason") or ""))
        self.operator_edit.setText(
            str(record.get("operator") or self.default_operator or "")
        )
        self.details_edit.setText(str(record.get("reason_details") or ""))

    def replace_again(self):
        self._sync_selected_details()
        row = self.table.currentRow()
        if row < 0 or row >= len(self._row_records):
            return
        previous = self._row_records[row]
        if not previous.get("event_id"):
            QMessageBox.information(
                self,
                "Replacement history unavailable",
                "Save this replacement first, then use Replace Again.",
            )
            return
        self.add_row(
            {
                "current_port": previous.get("replacement_port", 0),
                "replacement_port": 0,
                "root_port": previous.get("root_port", previous.get("current_port")),
                "previous_record_id": previous.get("event_id"),
            }
        )

    def remove_selected_row(self):
        self._sync_selected_details()
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)
            self._row_records.pop(row)

    def _build_history(self):
        self._sync_selected_details()
        original_active = {
            event_id: event
            for event_id, event in self._original_events.items()
            if event_id in {
                record.get("event_id") for record in effective_replacements(self.history)
            }
        }
        retained_ids = {
            record.get("event_id")
            for record in self._row_records
            if record.get("event_id")
        }
        new_history = list(self.history)
        for event_id, event in original_active.items():
            if event_id not in retained_ids:
                new_history.append(
                    new_replacement_void_event(
                        event_id,
                        self.default_operator or "Not recorded",
                        "Removed from active replacements",
                    )
                )

        for record in self._row_records:
            current_port = record.get("current_port", 0)
            replacement_port = record.get("replacement_port", 0)
            if not current_port and not replacement_port:
                continue
            if not current_port or not replacement_port:
                raise ValueError(
                    "Complete both port fields in each replacement row, or remove the blank row."
                )
            event_id = record.get("event_id")
            original = self._original_events.get(event_id) if event_id else None
            if original:
                unchanged = (
                    int(original.get("root_port") or original["current_port"])
                    == int(current_port)
                    and int(original["replacement_port"]) == int(replacement_port)
                    and str(original.get("reason") or "") == str(record.get("reason") or "")
                    and str(original.get("operator") or "") == str(record.get("operator") or "")
                    and str(original.get("reason_details") or "")
                    == str(record.get("reason_details") or "")
                )
                if unchanged:
                    continue
                new_history.append(
                    new_replacement_void_event(
                        event_id,
                        record.get("operator") or self.default_operator or "Not recorded",
                        "Corrected replacement record",
                    )
                )
                current_port = original["current_port"]
                root_port = original.get("root_port", current_port)
                previous_record_id = original.get("previous_record_id")
            else:
                root_port = record.get("root_port", current_port)
                previous_record_id = record.get("previous_record_id")
                if previous_record_id:
                    previous_event = self._original_events.get(previous_record_id)
                    if previous_event and int(previous_event["replacement_port"]) != int(current_port):
                        raise ValueError(
                            "A repeated replacement must start from the previous replacement port."
                        )
            new_history.append(
                new_replacement_event(
                    current_port,
                    replacement_port,
                    record.get("reason"),
                    record.get("operator") or self.default_operator,
                    reason_details=record.get("reason_details"),
                    previous_record_id=previous_record_id,
                    root_port=root_port,
                    source_run_number=self.context.get("source_run_number"),
                    main_board_serial=self.context.get("main_board_serial"),
                    switch_serial=self.context.get("switch_serial"),
                    record_id=event_id if not original else None,
                )
            )
        return normalise_replacement_history(new_history)

    def accept_records(self):
        try:
            self.history = self._build_history()
            self.records = effective_replacements(self.history)
            normalise_completed_replacements(self.records)
            self.designated_spares = self._spares_from_edit()
            replacement_ports = {
                record["replacement_port"] for record in self.records
            }
            unlisted_spares = sorted(
                replacement_ports.difference(self.designated_spares)
            )
            if self.designated_spares and unlisted_spares:
                response = QMessageBox.question(
                    self,
                    "Replacement is not a designated spare",
                    "Port(s) %s are used as replacements but are not designated "
                    "spares. Add them to the designated-spare list?"
                    % ", ".join(str(port) for port in unlisted_spares),
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.Yes,
                )
                if response == QMessageBox.Yes:
                    self.designated_spares = sorted(
                        set(self.designated_spares).union(unlisted_spares)
                    )
        except ValueError as error:
            QMessageBox.warning(self, "Invalid replacement or spare record", str(error))
            return
        self.accept()

    def _refresh_history_table(self):
        self.history_table.setRowCount(0)
        for event in self.history:
            row = self.history_table.rowCount()
            self.history_table.insertRow(row)
            if event.get("event_type") == "replacement_recorded":
                values = (
                    event.get("current_port", ""),
                    event.get("replacement_port", ""),
                    event.get("reason", ""),
                    event.get("operator", ""),
                    event.get("recorded_at_utc", "") or "Not recorded",
                    "Recorded",
                )
            else:
                values = (
                    "",
                    "",
                    event.get("reason", ""),
                    event.get("operator", ""),
                    event.get("recorded_at_utc", "") or "Not recorded",
                    "Voided",
                )
            for column, value in enumerate(values):
                self.history_table.setItem(row, column, QTableWidgetItem(str(value)))

    def _spares_from_edit(self):
        values = []
        seen = set()
        raw_value = self.spare_ports_edit.text().strip()
        if not raw_value:
            return values
        for value in raw_value.replace(";", ",").split(","):
            value = value.strip()
            if not value:
                continue
            try:
                port = int(value)
            except ValueError:
                raise ValueError("Designated spare ports must be whole numbers.")
            if port < 1 or port > 256:
                raise ValueError("Designated spare ports must be between 1 and 256.")
            if port not in seen:
                values.append(port)
                seen.add(port)
        return sorted(values)


class ShortcutButton(QPushButton):
    """A primary action button with a compact live shortcut label."""

    def __init__(self, title, parent=None):
        super().__init__("", parent)
        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("button_title")
        self.title_label.setAlignment(Qt.AlignCenter)
        self.title_label.setWordWrap(True)
        self.title_label.setMinimumWidth(0)
        self.title_label.setAttribute(Qt.WA_TransparentForMouseEvents)

        self.shortcut_label = QLabel("[Unassigned]", self)
        self.shortcut_label.setObjectName("button_shortcut")
        self.shortcut_label.setAlignment(Qt.AlignCenter)
        self.shortcut_label.setMinimumWidth(0)
        self.shortcut_label.setAttribute(Qt.WA_TransparentForMouseEvents)

        button_layout = QVBoxLayout(self)
        button_layout.setContentsMargins(8, 4, 8, 4)
        button_layout.setSpacing(0)
        button_layout.addWidget(self.title_label)
        button_layout.addWidget(self.shortcut_label)
        self.setAccessibleName(title)

    def set_shortcut(self, shortcut):
        """Display a QKeySequence or string in brackets under the title."""
        text = shortcut.toString() if isinstance(shortcut, QKeySequence) else str(shortcut)
        self.shortcut_label.setText("[%s]" % (text or "Unassigned"))

    def set_title(self, title):
        """Update the visible and accessible action title."""
        self.title_label.setText(str(title))
        self.setAccessibleName(str(title))


class MainWindow(
    IdleLiveWorkflowMixin,
    SwitchFirmwareWorkflowMixin,
    SwitchBandWorkflowMixin,
    SwitchSetupWorkflowMixin,
    MultiSwitchRunWorkflowMixin,
    QMainWindow,
):
    reference_values_changed = pyqtSignal(float, float)

    def __init__(
        self,
        initial_path: str | None = None,
        support_logger=None,
        part_lookup_controller=None,
        database_workflow=None,
        database_settings=None,
        database_health_probe=None,
        database_health_task_runner=None,
        operator_session: OperatorSession | None = None,
        database_connectivity_probe=None,
    ):
        super().__init__()
        # The normal GUI entry point always supplies a confirmed session.
        # Optional injection preserves embedded/test window construction.
        self.operator_session = operator_session
        self.support_logger = support_logger or get_support_logging_service()
        self.current_run_workflow = None
        self._hardware_connection_operation_active = False
        self._hardware_identity_mismatch = False
        self._hardware_start_intent = None
        self._hardware_start_waiting = False
        self._connection_change_message = ""
        self._post_run_recommendation_prompt_workflow_id = None
        self._post_run_recommendation_prompted = False
        self._last_run_status_key = None
        self._active_planned_channels = None
        self._active_extra_only = False
        self._run_terminal_status = None
        self._run_completion_reason = ""
        self._run_completed_at_utc = ""
        self._run_purpose_editable = True
        self._station_session_default = None
        self._station_editable = True
        self._loaded_run_profile_unavailable = False
        self._loaded_run_profile_reason = ""
        self.reference_workflow = None
        self._support_log_size_warning_shown = False
        self.run_data: RunData | None = None
        self.database_workflow = database_workflow
        self.database_settings = database_settings
        self.database_health_monitor = DatabaseHealthMonitor(
            enabled=bool(
                database_settings is not None
                and getattr(database_settings, "enabled", False)
                and database_health_probe is not None
            ),
            probe=database_health_probe,
            connectivity_probe=database_connectivity_probe,
            support_logger=self.support_logger,
            task_runner=database_health_task_runner,
            parent=self,
        )
        self.database_run_context: DatabaseRunContext | None = None
        self.database_pending_measurement = None
        self.hardware_pending_token = None
        self._last_measurement_acknowledgement = None
        self._database_persistence_payload = None
        self._database_write_request_in_flight = False
        self._database_persistence_waiting_for_ack = False
        self.admin_session = AdminSession()
        self.reference_session = ReferenceSession()
        self.active_run_reference_snapshot = None
        self.pending_reading_validation = None
        self._syncing_reference_widgets = False
        self.limit_profile_repository = LimitProfileRepository()
        self.limit_profiles = default_limit_profiles()
        self.extra_channel_routing_method = ExtraChannelRoutingMethod.CLI_DIRECT
        self.limit_profile_error = None
        try:
            self.limit_profiles = self.limit_profile_repository.load_profiles()
            self.extra_channel_routing_method = (
                self.limit_profile_repository.load_extra_channel_routing_method()
            )
        except (OSError, ValueError, TypeError) as error:
            self.limit_profile_error = str(error)
        self.timing_profile_repository = TimingProfileRepository()
        self.timing_profiles = default_measurement_timing_profiles()
        self.active_timing_profile_id = "standard"
        self.timing_profile_error = None
        try:
            self.timing_profiles, self.active_timing_profile_id = (
                self.timing_profile_repository.load()
            )
        except (OSError, ValueError, TypeError) as error:
            self.timing_profile_error = str(error)
        self.active_timing_profile = self.timing_profiles.get(
            self.active_timing_profile_id,
            self.timing_profiles["standard"],
        )
        self.active_limit_profile = self.limit_profiles[profile_key("OSX-150", "SM")]
        self._wavelength_mode_selection_method = "application_default_sm"
        self.ilm_source_profile = source_profile_for_mode(
            "SM", origin=self._wavelength_mode_selection_method
        )
        self.measurement_configuration = measurement_configuration(
            "SM",
            self.ilm_source_profile,
            mode_selection_method=self._wavelength_mode_selection_method,
        )
        # Keep adapter selection in one composition point. Passing the module
        # aliases preserves the existing test seam while allowing future
        # workstation-specific hardware configurations.
        self.hardware_factory = HardwareFactory(
            power_meter_factory=SantecPowerMeter,
            switch_factory=self._create_switch_adapter,
        )
        self.hardware_connection_manager = HardwareConnectionManager(
            self.hardware_factory,
            self,
            support_logger=self.support_logger,
        )
        self._init_band_workflow()
        self._init_firmware_workflow()
        self._init_switch_setup_workflow()
        self._init_multi_switch_run_workflow()
        self.hardware_connection_manager.device_status_changed.connect(
            self._hardware_device_status_changed
        )
        self.hardware_connection_manager.connection_verified.connect(
            self._hardware_connection_verified
        )
        self.hardware_connection_manager.snapshot_changed.connect(
            self._hardware_connection_snapshot_changed
        )
        self.hardware_connection_manager.operation_finished.connect(
            self._hardware_connection_operation_finished
        )
        self.hardware_connection_manager.measurement_remote_mode_finished.connect(
            self._measurement_remote_mode_finished
        )
        self.hardware_connection_manager.switch_ip_query_finished.connect(
            self._switch_ip_query_finished
        )
        self.coc_exporter = FileCocExporter(self.support_logger)
        self.part_lookup_controller = part_lookup_controller or PartNumberLookupController(
            self.coc_exporter.find_part_number,
            self,
        )
        self.part_lookup_controller.succeeded.connect(
            self._automatic_part_lookup_succeeded
        )
        self.part_lookup_controller.failed.connect(self._automatic_part_lookup_failed)
        self._device_connection_states = {}
        self._connected_switch_serial = ""
        self._connected_switch_lookup_model = ""
        self._switch_ip_query_operation_id = ""
        self._active_part_lookup_request = None
        self._part_lookup_requests = {}
        self.run_repository = FileRunRepository(self.support_logger)
        self.unit_repository = FileUnitRepository(self.support_logger)
        self.coc_workflow = CocWorkflow(
            self.run_repository,
            self.unit_repository,
        )
        self.demo_meter: SimulatedPowerMeter | None = None
        self.demo_channel = 0
        self.demo_measurement = None
        self.current_loss_1310 = None
        self.current_loss_1550 = None
        self.current_reading_channel = None
        self.hardware_thread = None
        self.hardware_worker = None
        self.hardware_controller = HardwareRunController(self)
        self.reference_controller = LiveILReadingController(
            self,
            worker_factory=LiveILReadingWorker,
        )
        self.reference_controller.connected.connect(self._reference_meter_connected)
        self.reference_controller.reference_ready.connect(
            self._reference_calculation_ready
        )
        self.reference_controller.failed.connect(self._reference_calculation_failed)
        # Live Write Mode is session-only and is the normal first-launch
        # workflow.
        self.live_write_mode_enabled = True
        self.reference_progress = None
        self.run_recorder = None
        self.unit_directory = None
        self.unit_record = {}
        self.replacement_analysis = None
        self.replacement_analysis_history = ()
        self.replacement_analysis_stale = False
        self.replacement_history = []
        self.completed_replacements = []
        self.designated_spares = []
        self.hardware_session = HardwareRunSession()
        self.switch_test_timer = None
        self._database_session_clock = None
        self._pending_timing_finish = None
        self._pending_timing_start = None
        self._timing_error = ""
        self.timing_checkpoint_timer = QTimer(self)
        self.timing_checkpoint_timer.setInterval(30000)
        self.timing_checkpoint_timer.timeout.connect(self._checkpoint_database_timing)
        self.timing_checkpoint_writer = None
        if self.database_workflow is not None:
            self.timing_checkpoint_writer = TimingCheckpointWriter(
                self.database_workflow, self
            )
            self.timing_checkpoint_writer.succeeded.connect(self._timing_checkpoint_saved)
            self.timing_checkpoint_writer.failed.connect(self._timing_checkpoint_failed)
        self.displayed_records = []
        self.comparison_run_data = None
        self.comparison_run_number = None
        self.settings = QSettings("Light Workbench", "LightWorkbench")
        self._migrate_legacy_settings()
        self.switch_visa_address = str(
            self.settings.value("switch_visa_address", "") or ""
        ).strip()
        self.dark_mode_enabled = self.settings.value(
            "dark_mode",
            True,
            type=bool,
        )
        self.continue_shortcut = None
        self.keypad_enter_shortcut = None
        self.retest_shortcut = None
        self.setWindowTitle(APP_NAME)
        self.resize(1120, 720)
        self._build_ui()
        self._refresh_operator_session_display()
        self.database_health_monitor.state_changed.connect(
            self._database_health_state_changed
        )
        self._database_health_state_changed(self.database_health_monitor.snapshot)
        QTimer.singleShot(0, self.database_health_monitor.start)
        self.hardware_status_panel.remote_mode_requested.connect(
            self._request_ilm_remote_mode
        )
        self._refresh_admin_branding()
        self._connect_hardware_controller()
        self._init_idle_live()
        self._record_support(
            SupportEventCategory.APPLICATION,
            "application.main_window_ready",
            status="success",
        )
        if self.support_logger is not None and self.support_logger.status().fallback_active:
            QTimer.singleShot(0, self._show_degraded_logging_warning)
        if self.support_logger is not None:
            QTimer.singleShot(0, self._warn_if_support_logs_exceed_limit)
            self.support_log_size_timer = QTimer(self)
            self.support_log_size_timer.setInterval(30000)
            self.support_log_size_timer.timeout.connect(
                self._warn_if_support_logs_exceed_limit
            )
            self.support_log_size_timer.start()
        if initial_path:
            self.load_path(Path(initial_path))

    # Compatibility properties keep existing UI/test call sites stable while
    # the actual hardware workflow state lives in one application-layer model.
    @property
    def hardware_retest(self):
        return self.hardware_session.retest

    @hardware_retest.setter
    def hardware_retest(self, value):
        self.hardware_session.retest = bool(value)

    @property
    def hardware_pending_reading(self):
        return self.hardware_session.pending_reading

    @hardware_pending_reading.setter
    def hardware_pending_reading(self, value):
        self.hardware_session.pending_reading = value

    @property
    def hardware_pending_channel(self):
        return self.hardware_session.pending_channel

    @hardware_pending_channel.setter
    def hardware_pending_channel(self, value):
        self.hardware_session.pending_channel = value

    @property
    def hardware_pending_physical_port(self):
        return self.hardware_session.pending_physical_port

    @hardware_pending_physical_port.setter
    def hardware_pending_physical_port(self, value):
        self.hardware_session.pending_physical_port = value

    @property
    def hardware_manual_channel_order(self):
        return self.hardware_session.manual_channel_order

    @hardware_manual_channel_order.setter
    def hardware_manual_channel_order(self, value):
        self.hardware_session.manual_channel_order = bool(value)

    @property
    def hardware_full_pass(self):
        return self.hardware_session.full_pass

    @hardware_full_pass.setter
    def hardware_full_pass(self, value):
        self.hardware_session.full_pass = bool(value)

    @property
    def hardware_configured_channel_count(self):
        return self.hardware_session.configured_channel_count

    @hardware_configured_channel_count.setter
    def hardware_configured_channel_count(self, value):
        self.hardware_session.configured_channel_count = value

    @property
    def hardware_run_active(self):
        """Compatibility view of the controller-owned hardware lifecycle."""
        return self.hardware_controller.is_active or self.hardware_thread is not None

    @property
    def reference_thread(self):
        """Compatibility view of the shared reference controller thread."""
        return self.reference_controller.thread

    @property
    def reference_worker(self):
        """Compatibility view of the shared reference controller worker."""
        return self.reference_controller.worker

    def _connect_hardware_controller(self):
        """Connect controller events to the existing UI handlers."""
        self.hardware_controller.channel_selection_required.connect(
            self.hardware_channel_selection_required
        )
        self.hardware_controller.continuation_selection_required.connect(
            self.hardware_continuation_selection_required
        )
        self.hardware_controller.channel_configuration_ready.connect(
            self.hardware_channel_configuration_ready
        )
        self.hardware_controller.operator_required.connect(
            self.hardware_operator_required
        )
        # Database-backed runs use one atomic payload containing the displayed
        # values and their worker token.  Keeping the legacy four-value signal
        # available on the controller preserves compatibility for lightweight
        # callers without exposing the UI to the token-delivery race.
        self.hardware_controller.provisional_measurement_ready.connect(
            self.hardware_provisional_measurement_ready
        )
        self.hardware_controller.persistence_requested.connect(
            self.hardware_persistence_requested
        )
        self.hardware_controller.persistence_request_rejected.connect(
            self.hardware_persistence_request_rejected
        )
        self.hardware_controller.device_status_changed.connect(
            self._hardware_device_status_changed
        )
        self.hardware_controller.extra_port_offer_required.connect(
            self.hardware_extra_port_offer_required
        )
        self.hardware_controller.extra_port_phase_changed.connect(
            self.hardware_extra_port_phase_changed
        )
        self.hardware_controller.extra_port_confirmation_required.connect(
            self.hardware_extra_port_confirmation_required
        )
        self.hardware_controller.extra_port_issue.connect(
            self.hardware_extra_port_issue
        )
        self.hardware_controller.switch_extras_finished.connect(
            self._switch_extras_finished
        )
        self.hardware_controller.progress_changed.connect(
            self.hardware_progress_changed
        )
        self.hardware_controller.completed.connect(self.hardware_completed)
        self.hardware_controller.stopped.connect(self.hardware_stopped)
        self.hardware_controller.failed.connect(self.hardware_failed)
        self.hardware_controller.band_verification_failed.connect(self._band_verification_failed)
        self.hardware_controller.thread_finished.connect(
            self.hardware_thread_finished
        )

    def _hardware_device_status_changed(self, device_info):
        """Render transient device identity reported by the run controller."""
        category = device_info.category
        previous_state = self._device_connection_states.get(
            category,
            ConnectionState.DISCONNECTED,
        )
        # The switch metadata handler owns its transition bookkeeping because
        # it also uses that transition to start the automatic part lookup.
        if category != DeviceCategory.OPTICAL_SWITCH:
            self._device_connection_states[category] = device_info.state
        required_measurement_categories = {
            DeviceCategory.POWER_METER,
        }
        if self.hardware_connection_manager.has_separate_laser:
            required_measurement_categories.add(DeviceCategory.LASER_SOURCE)
        if (
            category in required_measurement_categories
            and device_info.state in {ConnectionState.DISCONNECTED, ConnectionState.ERROR}
            and previous_state in {ConnectionState.CONNECTED, ConnectionState.IN_USE}
        ):
            self.invalidate_reference(
                "Reference invalidated because measurement hardware was disconnected.",
                clear_all=True,
            )
        if hasattr(self, "hardware_status_panel"):
            self.hardware_status_panel.set_device_status(device_info)
        if device_info.connection_warning:
            self.statusBar().showMessage(device_info.connection_warning, 8000)
        self._handle_connected_switch_metadata(device_info)

    def _handle_connected_measurement_capability(self, device_info):
        """Retained as a compatibility seam; hardware identity is not mode detection."""
        return None

    def _hardware_connection_verified(
        self, previous: DeviceInfo, current: DeviceInfo
    ) -> None:
        """Unload another unit before the manager publishes fresh autofill data."""
        if self._band_workflow_closed:
            return
        if current.category in {DeviceCategory.POWER_METER, DeviceCategory.LASER_SOURCE}:
            if previous.serial_number and (
                previous.serial_number != current.serial_number
                or previous.model != current.model
            ):
                self.invalidate_reference(
                    "Reference invalidated because measurement hardware changed.",
                    clear_all=True,
                )
            return
        if current.category != DeviceCategory.OPTICAL_SWITCH:
            return
        serial = self.coc_exporter.normalise_serial(current.serial_number)
        model = normalize_switch_model(current.model)
        if not serial or model not in ("OSX-100", "OSX-150"):
            return

        # These observations and deferred starts belong to the previous check,
        # even if the same board has rebooted and retained its USB address.
        self._cancel_pending_band_start()
        self.switch_band_controller.reset()
        self.switch_firmware_controller.reset()
        self._band_connection_key = None
        self._firmware_connection_key = None
        self._switch_ip_query_operation_id = ""

        identities = []
        if previous.serial_number:
            identities.append((previous.serial_number, previous.model))
        if self._connected_switch_serial:
            identities.append((
                self._connected_switch_serial, self._connected_switch_lookup_model
            ))
        if self.run_data is not None:
            metadata = self.run_data.metadata
            identities.append((
                metadata.get("Main board serial", ""),
                metadata.get("Part number", ""),
            ))
        identities.append((
            self.hardware_main_board_serial.text(),
            self.hardware_part_number.currentText(),
        ))
        changed_from = None
        for old_serial, old_model in identities:
            old_serial = self.coc_exporter.normalise_serial(old_serial)
            old_model = normalize_switch_model(old_model)
            if old_serial and (
                old_serial.casefold() != serial.casefold()
                or old_model in ("OSX-100", "OSX-150") and old_model != model
            ):
                changed_from = old_serial
                break
        self._hardware_identity_mismatch = False
        if changed_from is not None:
            if not self.clear_workspace(confirm=False):
                self._hardware_identity_mismatch = True
                self.statusBar().showMessage(
                    "Finish the pending save, then use Connect Hardware again "
                    "to load the new unit."
                )
                return
            self._connected_switch_serial = ""
            self._connected_switch_lookup_model = ""
            self._connection_change_message = (
                "Connected unit changed from %s to %s. Previous workspace cleared."
                % (changed_from, serial)
            )
            self.statusBar().showMessage(self._connection_change_message, 10000)
            self._record_support(
                SupportEventCategory.WORKFLOW, "workspace.unit_changed",
                unit_serial=serial, model=model, status="cleared",
                details=self._connection_change_message,
            )
        if self.run_data is None and not self.hardware_main_board_serial.text().strip():
            # Explicit verification can refill a manually cleared workspace even
            # when the same connection is retained. Ordinary lease events cannot.
            self._device_connection_states[current.category] = ConnectionState.CONNECTING

    def _handle_connected_switch_metadata(self, device_info):
        """Autofill setup metadata once for each real switch connection."""
        category = device_info.category
        previous_state = self._device_connection_states.get(
            category,
            ConnectionState.DISCONNECTED,
        )
        self._device_connection_states[category] = device_info.state
        if (
            category != DeviceCategory.OPTICAL_SWITCH
            or device_info.state != ConnectionState.CONNECTED
        ):
            return

        model = normalize_switch_model(device_info.model)
        if model not in ("OSX-100", "OSX-150"):
            return
        serial = self.coc_exporter.normalise_serial(device_info.serial_number)
        if not serial:
            return

        serial_changed = serial.casefold() != self._connected_switch_serial.casefold()
        model_changed = bool(self._connected_switch_lookup_model) and (
            model != self._connected_switch_lookup_model
        )
        new_connection = previous_state in (
            ConnectionState.DISCONNECTED,
            ConnectionState.CONNECTING,
            ConnectionState.ERROR,
        )
        if not serial_changed and not model_changed and not new_connection:
            return
        self._connected_switch_serial = serial
        self._connected_switch_lookup_model = model
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "metadata.main_board_serial_detected",
            model=model,
            unit_serial=serial,
            lookup_mode="automatic",
            status="detected",
        )

        if self.run_data is not None or self.hardware_run_active:
            reason = (
                "active_run" if self.hardware_run_active else "loaded_historical_run"
            )
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "metadata.autofill_skipped",
                model=model,
                unit_serial=serial,
                lookup_mode="automatic",
                reason=reason,
                status="skipped",
            )
            self.statusBar().showMessage(
                "Connected %s serial %s was not copied into the loaded run metadata."
                % (model, serial),
                8000,
            )
            return

        current_serial = self.coc_exporter.normalise_serial(
            self.hardware_main_board_serial.text()
        )
        form_serial_changed = current_serial.casefold() != serial.casefold()
        self._active_part_lookup_request = None
        if form_serial_changed or model_changed:
            self.hardware_main_board_serial.setText(serial)
            self.hardware_part_number.setCurrentText("")
            self.metadata_labels["Part number"].setText("-")
        elif self.hardware_part_number.currentText().strip():
            return

        self._start_automatic_part_lookup(serial, model)

    def _start_automatic_part_lookup(self, serial, model):
        try:
            request_id = self.part_lookup_controller.start(
                serial,
                self.coc_exporter.part_lookup_roots(
                    model, DEFAULT_PART_LOOKUP_PARENT
                )[0],
                switch_model=model,
            )
        except Exception as error:
            self._show_automatic_part_lookup_failure(
                serial,
                model,
                classify_part_lookup_error(error),
                str(error),
            )
            return
        self._active_part_lookup_request = request_id
        self._part_lookup_requests[request_id] = (serial, model)
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "metadata.part_lookup_started",
            model=model,
            unit_serial=serial,
            lookup_mode="automatic",
            lookup_request_id=request_id,
            status="started",
        )

    def _automatic_part_lookup_is_current(self, request_id, serial, model):
        if request_id != self._active_part_lookup_request:
            return False
        if self.run_data is not None or self.hardware_run_active:
            return False
        current_serial = self.coc_exporter.normalise_serial(
            self.hardware_main_board_serial.text()
        )
        if current_serial.casefold() != serial.casefold():
            return False
        try:
            if self._part_lookup_model() != model:
                return False
        except ValueError:
            return False
        return not self.hardware_part_number.currentText().strip()

    def _automatic_part_lookup_succeeded(self, request_id, serial, part_number):
        serial, model = self._part_lookup_requests.pop(
            request_id,
            (serial, "OSX"),
        )
        if not self._automatic_part_lookup_is_current(request_id, serial, model):
            self._record_stale_part_lookup(request_id, serial, model)
            return
        self._active_part_lookup_request = None
        self._apply_part_number_result(part_number, update_run_data=False)
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "metadata.part_lookup_succeeded",
            model=model,
            unit_serial=serial,
            part_number=part_number,
            lookup_mode="automatic",
            lookup_request_id=request_id,
            status="success",
        )
        self.statusBar().showMessage(
            "Main board serial %s detected; part number %s found."
            % (serial, part_number),
            8000,
        )

    def _automatic_part_lookup_failed(
        self,
        request_id,
        serial,
        failure_category,
        message,
    ):
        serial, model = self._part_lookup_requests.pop(
            request_id,
            (serial, "OSX"),
        )
        if not self._automatic_part_lookup_is_current(request_id, serial, model):
            self._record_stale_part_lookup(request_id, serial, model)
            return
        self._active_part_lookup_request = None
        self._show_automatic_part_lookup_failure(
            serial,
            model,
            failure_category,
            message,
            request_id=request_id,
        )

    def _show_automatic_part_lookup_failure(
        self,
        serial,
        model,
        failure_category,
        message,
        *,
        request_id=None,
    ):
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "metadata.part_lookup_failed",
            level=SupportLogLevel.WARNING,
            model=model,
            unit_serial=serial,
            lookup_mode="automatic",
            lookup_request_id=request_id,
            reason=failure_category,
            error_message=message,
            status="error",
        )
        detail = " ".join(str(message).split())
        self.statusBar().showMessage(
            "%s connected and main board serial %s was detected, but the part-number "
            "lookup failed: %s Enter the part number manually or use Lookup Part "
            "Number to retry." % (model, serial, detail),
            12000,
        )

    def _record_stale_part_lookup(self, request_id, serial, model):
        if self._active_part_lookup_request == request_id:
            self._active_part_lookup_request = None
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "metadata.part_lookup_result_ignored",
            level=SupportLogLevel.WARNING,
            model=model,
            unit_serial=serial,
            lookup_mode="automatic",
            lookup_request_id=request_id,
            reason="stale_or_protected_metadata",
            status="ignored",
        )

    def _hardware_connection_snapshot_changed(self, _snapshot):
        """Apply capability readiness to only hardware-dependent controls."""
        if (
            hasattr(self, "hardware_status_panel")
            and _snapshot.capability == HardwareCapability.MEASUREMENT
        ):
            self.hardware_status_panel.set_remote_mode_state(
                _snapshot.remote_control_state,
                connected=_snapshot.connected,
                busy=bool(_snapshot.owner and _snapshot.owner != IDLE_LIVE_OWNER),
            )
        self._sync_reference_context()
        if self.run_data is None:
            model = self._connected_switch_model()
            profile = self.limit_profiles.get(
                profile_key(model, self.measurement_configuration.wavelength_profile.code)
            )
            if profile is not None and hasattr(self, "criteria_profile_label"):
                self._set_active_limit_profile(profile)
        self._update_hardware_readiness_controls()

    def _request_ilm_remote_mode(self, enabled: bool):
        """Request an OP815 local/remote transition through the manager."""
        if self._yield_idle_live(lambda: self._request_ilm_remote_mode(enabled)):
            return
        self._idle_remote_pending = True
        self._record_support(
            SupportEventCategory.CONNECTION,
            "connection.measurement_remote_mode_requested",
            requested_remote=bool(enabled),
            status="requested",
        )
        self.hardware_connection_manager.set_measurement_remote_mode(enabled)

    def _measurement_remote_mode_finished(self, result):
        """Render the result of a non-disconnecting remote-mode transition."""
        self._idle_remote_pending = False
        if result.error:
            QMessageBox.warning(
                self,
                "ILM Remote Mode",
                "Light Workbench could not change the ILM control mode:\n\n%s"
                % result.error,
            )
        else:
            state_text = (
                "Remote"
                if result.state == RemoteControlState.REMOTE
                else "Local"
                if result.state == RemoteControlState.LOCAL
                else result.state.value.title()
            )
            self.statusBar().showMessage(
                "ILM remote mode changed to %s. The current reference was retained."
                % state_text,
                5000,
            )
        self._update_hardware_readiness_controls()

    def _update_hardware_readiness_controls(self):
        self._refresh_database_timing()
        if not hasattr(self, "start_hardware_button"):
            return
        run_available = (
            self.hardware_connection_manager.run_ready
            and not self.hardware_run_active
            and not self._hardware_connection_operation_active
            and not self._hardware_identity_mismatch
        )
        self.start_hardware_button.setEnabled(run_available)
        self.start_hardware_button.setToolTip(
            "Start a run using the connected measurement hardware and optical switch."
            if run_available
            else "Connect the measurement hardware and optical switch before starting a run."
        )
        reference_available = (
            self.hardware_connection_manager.measurement_ready
            and not self.hardware_run_active
            and self.reference_thread is None
            and not self._hardware_connection_operation_active
        )
        self.calculate_reference_button.setEnabled(reference_available)
        self.calculate_reference_button.setToolTip(
            "Calculate both reference offsets using the connected measurement hardware."
            if reference_available
            else "Connect the measurement hardware before calculating a reference."
        )
        self._refresh_reference_controls()
        self._set_run_purpose_editable(self._run_purpose_editable)
        self._set_station_editable(self._station_editable)
        measurement_snapshot = self.hardware_connection_manager.snapshot(
            HardwareCapability.MEASUREMENT
        )
        ilm_remote_mode_blocked = (
            measurement_snapshot.connected
            and measurement_snapshot.remote_control_supported
            and not measurement_snapshot.remote_ready
        )
        for action in (
            getattr(self, "live_il_action", None),
            getattr(self, "power_diagnostics_action", None),
        ):
            if action is not None:
                action.setEnabled(not ilm_remote_mode_blocked)
        self.retest_button.setEnabled(
            bool(self.run_data and self.run_data.measurements)
            and run_available
        )
        if hasattr(self, "clear_workspace_action"):
            self.clear_workspace_action.setEnabled(
                not self.hardware_run_active
                and not self._hardware_connection_operation_active
                and self.reference_thread is None
                and not self._database_write_request_in_flight
                and self.database_pending_measurement is None
            )
        self._refresh_void_run_control()

        self._refresh_band_controls()
        self._refresh_firmware_controls()
        self._sync_idle_live()

    def _set_run_purpose_editable(self, editable: bool):
        """Keep purpose immutable for loaded history and active runs."""

        self._run_purpose_editable = bool(editable)
        if hasattr(self, "hardware_run_purpose"):
            self.hardware_run_purpose.setEnabled(
                self._run_purpose_editable and not self.hardware_run_active
            )

    def _set_station_editable(self, editable: bool):
        """Keep a loaded database run's station immutable."""

        self._station_editable = bool(editable)
        if hasattr(self, "hardware_station_number"):
            self.hardware_station_number.setEnabled(
                self._station_editable
                and not self.hardware_run_active
                and self.operator_session is None
            )

    def _station_number_selection_changed(self, value):
        if getattr(self, "_station_editable", True) and int(value) > 0:
            self._station_session_default = int(value)

    def _set_station_number(self, value, *, editable=True):
        self.hardware_station_number.blockSignals(True)
        try:
            self.hardware_station_number.setValue(
                int(value) if value is not None and int(value) > 0 else 0
            )
        except (TypeError, ValueError):
            self.hardware_station_number.setValue(0)
        finally:
            self.hardware_station_number.blockSignals(False)
        self._set_station_editable(editable)

    def _station_number_value(self):
        value = int(self.hardware_station_number.value())
        return value if value > 0 else None

    def _restore_station_session_default(self):
        if self.operator_session is not None:
            self.hardware_tested_by.setText(self.operator_session.initials)
            self._set_station_number(
                self.operator_session.station_number, editable=False
            )
            return
        self._set_station_number(self._station_session_default, editable=True)

    def _operator_initials(self) -> str:
        """Attribute new actions to the session, never a loaded run's author."""
        if self.operator_session is not None:
            return self.operator_session.initials
        return self.hardware_tested_by.text().strip()

    def _operator_session_busy(self) -> bool:
        return bool(
            self.hardware_run_active
            or self._hardware_connection_operation_active
            or self.reference_controller.thread is not None
            or self.reference_controller.worker is not None
            or self._database_write_request_in_flight
            or self.database_pending_measurement is not None
            or self._pending_timing_finish is not None
            or self._pending_timing_start is not None
            or self.switch_band_controller.busy
            or self.switch_firmware_controller.busy
            or any(
                self.hardware_connection_manager.snapshot(capability).owner not in ("", IDLE_LIVE_OWNER)
                for capability in HardwareCapability
            )
        )

    def _refresh_operator_session_display(self) -> None:
        identity = self.operator_session
        self.operator_session_label.setText(
            "User: %s  |  Station: %s" % (identity.initials, identity.station_number)
            if identity is not None else "User / Station: not set"
        )
        self.hardware_tested_by.setReadOnly(identity is not None)
        if identity is not None:
            self._restore_operator_setup()

    def _restore_operator_setup(self) -> None:
        if self.run_data is None:
            self._restore_station_session_default()
        else:
            self.hardware_tested_by.setText(
                self.run_data.metadata.get("Tested by", "")
            )
            self._set_station_number(
                self.run_data.metadata.get("Station number"), editable=False
            )

    def change_operator_session(self) -> None:
        if self._operator_session_busy():
            QMessageBox.information(
                self, "User / Station is busy",
                "Finish the active acquisition, reference calculation, hardware "
                "tool, or pending database save before changing user or station.",
            )
            return
        identity = self.operator_session
        dialog = OperatorSessionDialog(
            initials=identity.initials if identity else "",
            station_number=identity.station_number if identity else 0,
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted or dialog.identity is None:
            return
        # Recheck after the modal event loop, which can process worker signals.
        if self._operator_session_busy():
            QMessageBox.information(
                self, "User / Station is busy",
                "The workspace became busy. Finish the operation and try again.",
            )
            return
        self.operator_session = dialog.identity
        self.settings.setValue(
            LAST_STATION_SETTING, dialog.identity.station_number
        )
        self._refresh_operator_session_display()

    def _choose_session_mismatch_mode(self) -> str | None:
        """Offer a new run without rewriting an existing run's attribution."""
        identity = self.operator_session
        if identity is None or self.run_data is None:
            return "continue"
        saved_tester = str(self.run_data.metadata.get("Tested by", "")).strip()
        try:
            saved_station = int(self.run_data.metadata.get("Station number") or 0) or None
        except (TypeError, ValueError):
            saved_station = None
        if (
            saved_tester.upper() == identity.initials
            and saved_station == identity.station_number
        ):
            return "continue"
        choice = QMessageBox(self)
        choice.setWindowTitle("Different user or station")
        choice.setText("This run was started by a different user or station.")
        choice.setInformativeText(
            "Original run: %s, station %s\nCurrent session: %s, station %s\n\n"
            "A new run records the current user and station. Continuing keeps "
            "the original run tester/station; new measurements are attributed "
            "to the current user."
            % (
                saved_tester or "Not recorded",
                saved_station or "Not recorded",
                identity.initials,
                identity.station_number,
            )
        )
        new_button = choice.addButton("Start New Run", QMessageBox.AcceptRole)
        continue_button = choice.addButton(
            "Continue Original Run", QMessageBox.ActionRole
        )
        choice.addButton(QMessageBox.Cancel)
        choice.setDefaultButton(new_button)
        choice.exec_()
        if choice.clickedButton() == new_button:
            return "new"
        if choice.clickedButton() == continue_button:
            return "continue"
        return None

    def _run_purpose_selection_changed(self, *_args):
        if not hasattr(self, "hardware_run_purpose"):
            return
        purpose = str(self.hardware_run_purpose.currentData() or "production")
        if purpose == "production":
            self.run_purpose_notice_label.clear()
            self.run_purpose_notice_label.hide()
        else:
            self.run_purpose_notice_label.setText(
                "%s is retained as run provenance. It does not block technically "
                "eligible COC or replacement analysis." % run_purpose_label(purpose)
            )
            self.run_purpose_notice_label.show()
        if hasattr(self, "run_purpose_status_label"):
            self.run_purpose_status_label.setText(
                "Purpose: %s" % run_purpose_label(purpose)
            )

    def _set_run_purpose(self, value, *, editable: bool):
        """Apply a persisted purpose without changing it through UI signals."""

        try:
            purpose = normalize_run_purpose(value)
        except ValueError:
            purpose = "production"
        index = self.hardware_run_purpose.findData(purpose)
        if index >= 0:
            self.hardware_run_purpose.blockSignals(True)
            try:
                self.hardware_run_purpose.setCurrentIndex(index)
            finally:
                self.hardware_run_purpose.blockSignals(False)
        self._run_purpose_selection_changed()
        self._set_run_purpose_editable(editable)

    def _hardware_connection_operation_finished(self, operation_name, results):
        if self._band_workflow_closed:
            return
        self._hardware_connection_operation_active = False
        if hasattr(self, "connect_hardware_button"):
            self.connect_hardware_button.setEnabled(True)
        self.set_open_csv_available(not self.hardware_run_active)
        failures = [
            "%s: %s" % (self._hardware_capability_label(capability), message)
            for capability, message in results.items()
            if message
        ]
        if failures:
            QMessageBox.warning(
                self,
                operation_name,
                "The hardware operation completed with the following issue(s):\n\n"
                + "\n\n".join(failures),
            )
        else:
            self.statusBar().showMessage(
                self._connection_change_message or "%s completed." % operation_name, 10000
            )
        self._connection_change_message = ""
        self._update_hardware_readiness_controls()
        if (
            operation_name.startswith("Connect")
            and HardwareCapability.OPTICAL_SWITCH in results
            and not results[HardwareCapability.OPTICAL_SWITCH]
            and self._band_connected()
        ):
            QTimer.singleShot(0, self.refresh_connection_metadata)

    @staticmethod
    def _hardware_capability_label(capability):
        return {
            HardwareCapability.MEASUREMENT: "Measurement hardware",
            HardwareCapability.LASER_SOURCE: "Laser source",
            HardwareCapability.OPTICAL_SWITCH: "Optical switch",
        }.get(capability, str(capability))

    def _start_hardware_connection_operation(self, operation):
        if self._yield_idle_live(lambda: self._start_hardware_connection_operation(operation)):
            return
        if self._operator_session_busy():
            QMessageBox.warning(
                self,
                "Workspace is busy",
                "Finish the active acquisition, reference calculation, hardware "
                "tool, or pending save before changing connections.",
            )
            return
        self._hardware_connection_operation_active = True
        self._connection_change_message = ""
        self._cancel_pending_band_start()
        self.connect_hardware_button.setEnabled(False)
        self.set_open_csv_available(False)
        self._update_hardware_readiness_controls()
        operation()

    def _create_switch_adapter(self):
        """Create a switch using separate manual and remembered addresses."""
        return OSX150(
            resource_address=self.switch_visa_address,
            last_known_address=str(
                self.settings.value("last_switch_visa_address", "") or ""
            ).strip(),
            address_observer=self._remember_automatically_detected_switch,
        )

    def _record_support(self, category, event, **fields):
        """Best-effort UI event recording that never changes an operator action."""
        if self.support_logger is None:
            return False
        try:
            return self.support_logger.record(category, event, **fields)
        except Exception:
            return False

    def _new_workflow(self, workflow_type):
        if self.support_logger is None:
            return None
        return self.support_logger.new_workflow(workflow_type)

    def _meter_proxy_for_workflow(
        self,
        owner_token,
        owner_label,
        workflow,
        *,
        connect_if_needed,
    ):
        meter = self.hardware_connection_manager.create_power_meter_proxy(
            owner_token,
            owner_label,
            connect_if_needed=connect_if_needed,
        )
        if workflow is not None:
            meter.set_trace_metadata(
                workflow_id=workflow.workflow_id,
                workflow_type=workflow.workflow_type,
            )
        return meter

    def _switch_proxy_for_workflow(
        self,
        owner_token,
        owner_label,
        workflow,
        *,
        connect_if_needed,
    ):
        switch = self.hardware_connection_manager.create_switch_proxy(
            owner_token,
            owner_label,
            connect_if_needed=connect_if_needed,
        )
        if workflow is not None:
            switch.set_trace_metadata(
                workflow_id=workflow.workflow_id,
                workflow_type=workflow.workflow_type,
            )
        return switch

    @staticmethod
    def _remember_automatically_detected_switch(address):
        """Persist successful automatic discovery from the worker thread."""
        QSettings("Light Workbench", "LightWorkbench").setValue(
            "last_switch_visa_address", address
        )

    def _build_ui(self):
        self.setStyleSheet(self._theme_stylesheet(self.dark_mode_enabled))

        self.open_csv_action = QAction("Open CSV Run...", self)
        self.open_csv_action.triggered.connect(self.open_csv)
        file_menu = self.menuBar().addMenu("File")
        file_menu.addAction(self.open_csv_action)
        self.clear_workspace_action = QAction("Clear Workspace...", self)
        self.clear_workspace_action.setToolTip(
            "Clear loaded run data and setup fields without disconnecting hardware "
            "or invalidating the session reference."
        )
        self.clear_workspace_action.triggered.connect(
            lambda _checked=False: self.clear_workspace()
        )
        file_menu.addAction(self.clear_workspace_action)
        data_output_action = QAction("Data Output Folder", self)
        data_output_action.triggered.connect(self.open_data_output_folder)
        file_menu.addAction(data_output_action)

        edit_menu = self.menuBar().addMenu("Edit")
        keybinds_action = QAction("Keybinds...", self)
        keybinds_action.triggered.connect(self.show_keybind_dialog)
        edit_menu.addAction(keybinds_action)
        self.admin_mode_action = QAction("Admin Mode...", self)
        self.admin_mode_action.setCheckable(True)
        self.admin_mode_action.triggered.connect(self.toggle_admin_mode)
        edit_menu.addAction(self.admin_mode_action)
        self.admin_config_action = QAction("Admin Config...", self)
        self.admin_config_action.setEnabled(False)
        self.admin_config_action.triggered.connect(self.show_admin_config)
        edit_menu.addAction(self.admin_config_action)
        self.timing_profiles_action = QAction("Timing Profiles...", self)
        self.timing_profiles_action.setEnabled(False)
        self.timing_profiles_action.triggered.connect(self.show_timing_profiles)
        edit_menu.addAction(self.timing_profiles_action)

        tools_menu = self.menuBar().addMenu("Tools")
        switch_address_action = QAction("Switch VISA Address...", self)
        switch_address_action.triggered.connect(self.choose_switch_visa_address)
        tools_menu.addAction(switch_address_action)
        self.get_switch_ip_action = QAction("Get IP...", self)
        self.get_switch_ip_action.setToolTip(
            "Read the LAN address from the already-connected optical switch."
        )
        self.get_switch_ip_action.triggered.connect(self.show_switch_ip)
        tools_menu.addAction(self.get_switch_ip_action)
        self.lookup_unit_folder_action = QAction("Lookup Unit Folder...", self)
        self.lookup_unit_folder_action.triggered.connect(self.show_unit_folder_lookup)
        tools_menu.addAction(self.lookup_unit_folder_action)
        self.unit_notes_action = QAction("Unit Notes...", self)
        self.unit_notes_action.setToolTip(
            "View or add notes for a database unit by main-board serial."
        )
        self.unit_notes_action.setEnabled(self.database_workflow is not None)
        self.unit_notes_action.triggered.connect(self.show_unit_notes_lookup)
        tools_menu.addAction(self.unit_notes_action)
        self.switch_firmware_action = QAction("Switch Firmware...", self)
        self.switch_firmware_action.triggered.connect(self.show_switch_firmware)
        self.switch_firmware_action.setEnabled(False)
        tools_menu.addAction(self.switch_firmware_action)
        self.database_reports_action = QAction("Database Reports...", self)
        self.database_reports_action.setEnabled(self.database_workflow is not None)
        self.database_reports_action.triggered.connect(self.show_database_reports)
        tools_menu.addAction(self.database_reports_action)
        dependency_action = QAction("Check Dependencies...", self)
        dependency_action.triggered.connect(self.show_dependency_check)
        tools_menu.addAction(dependency_action)
        red_light_action = QAction("Red Light Test...", self)
        red_light_action.triggered.connect(self.show_red_light_test)
        tools_menu.addAction(red_light_action)
        self.live_il_action = QAction("Live IL Reading...", self)
        self.live_il_action.triggered.connect(self.show_live_il_reading)
        tools_menu.addAction(self.live_il_action)
        self.power_diagnostics_action = QAction(
            "Power Measurement Diagnostics...",
            self,
        )
        self.power_diagnostics_action.triggered.connect(
            self.show_power_measurement_diagnostics
        )
        tools_menu.addAction(self.power_diagnostics_action)
        self.live_write_mode_action = QAction("Live Write Mode", self)
        self.live_write_mode_action.setCheckable(True)
        self.live_write_mode_action.setChecked(self.live_write_mode_enabled)
        self.live_write_mode_action.triggered.connect(self.toggle_live_write_mode)
        tools_menu.addAction(self.live_write_mode_action)
        self.dark_mode_action = QAction("Dark Mode", self)
        self.dark_mode_action.setCheckable(True)
        self.dark_mode_action.setChecked(self.dark_mode_enabled)
        self.dark_mode_action.triggered.connect(self.toggle_dark_mode)
        tools_menu.addAction(self.dark_mode_action)

        lookup_folder_action = QAction("Part Number Lookup Folder", self)
        lookup_folder_action.triggered.connect(self.open_part_lookup_folder)
        file_menu.addAction(lookup_folder_action)
        template_action = QAction("COC Template...", self)
        template_action.triggered.connect(self.choose_coc_template)
        file_menu.addAction(template_action)
        self.write_coc_action = QAction("Write COC...", self)
        self.write_coc_action.triggered.connect(self.write_coc)
        self.write_coc_action.setEnabled(False)
        file_menu.addAction(self.write_coc_action)
        file_menu.addAction("Exit", self.close)

        user_menu = self.menuBar().addMenu("User")
        self.change_operator_action = QAction("Change User/Station...", self)
        self.change_operator_action.triggered.connect(self.change_operator_session)
        user_menu.addAction(self.change_operator_action)

        help_menu = self.menuBar().addMenu("Help")
        instructions_action = QAction("IL Instructions", self)
        instructions_action.triggered.connect(self.show_il_instructions)
        help_menu.addAction(instructions_action)
        self.support_logs_menu = help_menu.addMenu("Support Logs")
        self.open_logs_action = QAction("Open Logs Folder", self)
        self.open_logs_action.triggered.connect(self.open_support_logs_folder)
        self.support_logs_menu.addAction(self.open_logs_action)
        self.export_support_bundle_action = QAction("Export Support Bundle...", self)
        self.export_support_bundle_action.triggered.connect(
            self.export_support_bundle_dialog
        )
        self.support_logs_menu.addAction(self.export_support_bundle_action)
        self.copy_logs_path_action = QAction("Copy Logs Folder Path", self)
        self.copy_logs_path_action.triggered.connect(self.copy_support_logs_path)
        self.support_logs_menu.addAction(self.copy_logs_path_action)
        self.logging_status_action = QAction("Logging Status...", self)
        self.logging_status_action.triggered.connect(self.show_logging_status)
        self.support_logs_menu.addAction(self.logging_status_action)
        about_action = QAction("About", self)
        about_action.triggered.connect(self.show_about)
        help_menu.addAction(about_action)

        central = QWidget()
        central.setObjectName("central_widget")
        root = QVBoxLayout(central)
        header = QHBoxLayout()
        titles = QVBoxLayout()
        title = QLabel(APP_NAME)
        title.setObjectName("title")
        titles.addWidget(title)

        self.logo_label = QLabel()
        self.logo_label.setObjectName("company_logo")
        self.logo_label.setAlignment(Qt.AlignCenter)
        self.logo_label.setToolTip("C&C Lulu")
        self.logo_label.setMaximumSize(140, 56)
        header.addWidget(self.logo_label)
        header.addLayout(titles)
        header.addStretch()
        self.operator_session_label = QLabel()
        self.operator_session_label.setToolTip(
            "Current session user and station. Loaded runs retain their original "
            "tester and station. Change these under User > Change User/Station."
        )
        header.addWidget(self.operator_session_label)
        wavelength_mode_widget = QWidget()
        wavelength_mode_widget.setObjectName("wavelength_mode_header")
        wavelength_mode_layout = QVBoxLayout(wavelength_mode_widget)
        wavelength_mode_layout.setContentsMargins(0, 0, 0, 0)
        wavelength_mode_layout.setSpacing(1)
        wavelength_mode_title = QLabel("Wavelength mode")
        wavelength_mode_title.setObjectName("wavelength_mode_title")
        wavelength_mode_layout.addWidget(wavelength_mode_title)
        self.sm_mode_radio = QRadioButton("SM (1310/1550)")
        self.mm_mode_radio = QRadioButton("MM (850/1300)")
        self.wavelength_mode_group = QButtonGroup(self)
        self.wavelength_mode_group.addButton(self.sm_mode_radio)
        self.wavelength_mode_group.addButton(self.mm_mode_radio)
        self.sm_mode_radio.setChecked(True)
        wavelength_mode_layout.addWidget(self.sm_mode_radio)
        wavelength_mode_layout.addWidget(self.mm_mode_radio)
        self.sm_mode_radio.toggled.connect(self._wavelength_mode_changed)
        self.mm_mode_radio.toggled.connect(self._wavelength_mode_changed)
        header.addWidget(wavelength_mode_widget)
        self.database_status_indicator = DatabaseStatusIndicator(
            server=getattr(self.database_settings, "server", ""),
            database=getattr(self.database_settings, "database", ""),
            parent=central,
        )
        self.database_status_indicator.apply_theme(self.dark_mode_enabled)
        self.database_status_indicator.clicked.connect(
            self._request_database_health_check
        )
        header.addWidget(self.database_status_indicator)
        self.hardware_status_panel = HardwareStatusPanel(central)
        self.hardware_status_panel.set_laser_visible(
            self.hardware_connection_manager.has_separate_laser
        )
        header.addWidget(self.hardware_status_panel)
        self.connect_hardware_button = QToolButton()
        self.connect_hardware_button.setText("Connect Hardware...")
        self.connect_hardware_button.setPopupMode(QToolButton.MenuButtonPopup)
        self.connect_hardware_button.setToolTip(
            "Connect all hardware required for a normal IL run, or use the "
            "menu to connect one hardware capability."
        )
        self.connect_hardware_button.clicked.connect(
            lambda: self._start_hardware_connection_operation(
                self.hardware_connection_manager.connect_all
            )
        )
        hardware_menu = QMenu(self.connect_hardware_button)
        connect_all_action = hardware_menu.addAction("Connect All Required Hardware")
        connect_all_action.triggered.connect(
            lambda: self._start_hardware_connection_operation(
                self.hardware_connection_manager.connect_all
            )
        )
        connect_measurement_action = hardware_menu.addAction(
            "Connect Measurement Hardware"
        )
        connect_measurement_action.triggered.connect(
            lambda: self._start_hardware_connection_operation(
                self.hardware_connection_manager.connect_measurement_hardware
            )
        )
        connect_switch_action = hardware_menu.addAction("Connect Optical Switch")
        connect_switch_action.triggered.connect(
            lambda: self._start_hardware_connection_operation(
                self.hardware_connection_manager.connect_switch
            )
        )
        hardware_menu.addSeparator()
        disconnect_measurement_action = hardware_menu.addAction(
            "Disconnect Measurement Hardware"
        )
        disconnect_measurement_action.triggered.connect(
            lambda: self._start_hardware_connection_operation(
                self.hardware_connection_manager.disconnect_measurement_hardware
            )
        )
        disconnect_switch_action = hardware_menu.addAction(
            "Disconnect Optical Switch"
        )
        disconnect_switch_action.triggered.connect(
            lambda: self._start_hardware_connection_operation(
                self.hardware_connection_manager.disconnect_switch
            )
        )
        disconnect_all_action = hardware_menu.addAction("Disconnect All Hardware")
        disconnect_all_action.triggered.connect(
            lambda: self._start_hardware_connection_operation(
                self.hardware_connection_manager.disconnect_all
            )
        )
        self.connect_hardware_button.setMenu(hardware_menu)
        header.addWidget(self.connect_hardware_button)
        self.open_csv_button = QPushButton("Open Existing CSV")
        self.open_csv_button.clicked.connect(self.open_csv)
        header.addWidget(self.open_csv_button)
        root.addLayout(header)

        self.file_label = QLabel("No run loaded")
        self.file_label.setObjectName("subtitle")
        root.addWidget(self.file_label)

        hardware_setup_box = CollapsibleGroupBox("Hardware test setup")
        self.hardware_setup_box = hardware_setup_box
        self.hardware_setup_toggle_button = hardware_setup_box.toggle_button
        hardware_setup_layout = QGridLayout()
        hardware_setup_box.set_content_layout(hardware_setup_layout)
        hardware_setup_layout.addWidget(QLabel("Channel mode:"), 0, 0)
        self.hardware_channel_mode = QComboBox()
        self.hardware_channel_mode.addItems([mode.value for mode in ChannelMode])
        self.hardware_channel_mode.currentIndexChanged.connect(
            self.update_channel_mode_controls
        )
        hardware_setup_layout.addWidget(self.hardware_channel_mode, 0, 1)
        self.channel_mode_context = QWidget()
        channel_mode_context_layout = QHBoxLayout(self.channel_mode_context)
        channel_mode_context_layout.setContentsMargins(0, 0, 0, 0)
        channel_mode_context_layout.setSpacing(8)
        self.hardware_channel_label = QLabel("Channel:")
        channel_mode_context_layout.addWidget(self.hardware_channel_label)
        self.hardware_single_channel = QSpinBox()
        self.hardware_single_channel.setRange(1, 2_147_483_647)
        self.hardware_single_channel.setValue(1)
        channel_mode_context_layout.addWidget(self.hardware_single_channel)
        self.manual_channel_order_checkbox = QCheckBox(
            "Choose channel order manually"
        )
        self.manual_channel_order_checkbox.setToolTip(
            "Optional full-pass mode for scattered channels; repeated channels "
            "replace their previous saved result."
        )
        channel_mode_context_layout.addWidget(self.manual_channel_order_checkbox)
        channel_mode_context_layout.addStretch()
        hardware_setup_layout.addWidget(
            self.channel_mode_context,
            0,
            2,
            1,
            2,
        )
        self.extra_channel_routing_label = QLabel()
        self.extra_channel_routing_label.setWordWrap(True)
        self.extra_channel_routing_label.setStyleSheet("color: #d89b00;")
        hardware_setup_layout.addWidget(
            self.extra_channel_routing_label,
            5,
            0,
            1,
            4,
        )
        self.hardware_channel_ranges_label = QLabel("Channels/ranges:")
        hardware_setup_layout.addWidget(self.hardware_channel_ranges_label, 1, 0)
        self.hardware_channel_ranges = QLineEdit()
        self.hardware_channel_ranges.setPlaceholderText("Example: 1, 9, 10-15, 27")
        hardware_setup_layout.addWidget(self.hardware_channel_ranges, 1, 1, 1, 3)

        hardware_setup_layout.addWidget(QLabel("Main board serial:"), 2, 0)
        self.hardware_main_board_serial = QLineEdit()
        hardware_setup_layout.addWidget(self.hardware_main_board_serial, 2, 1)
        self.lookup_part_number_button = QPushButton("Lookup Part Number")
        self.lookup_part_number_button.clicked.connect(self.lookup_part_number)
        hardware_setup_layout.addWidget(self.lookup_part_number_button, 2, 2, 1, 2)

        hardware_setup_layout.addWidget(QLabel("Switch serial:"), 3, 0)
        self.hardware_switch_serial = QLineEdit()
        self.hardware_switch_serial.textEdited.connect(self._firmware_physical_serial_edited)
        hardware_setup_layout.addWidget(self.hardware_switch_serial, 3, 1)
        hardware_setup_layout.addWidget(QLabel("Part number:"), 3, 2)
        self.hardware_part_number = QComboBox()
        self.hardware_part_number.setEditable(True)
        self.hardware_part_number.addItems(STANDARD_PART_NUMBERS)
        self.hardware_part_number.setCurrentIndex(-1)
        self.hardware_part_number.lineEdit().setPlaceholderText(
            "Type, select, or look up part number"
        )
        self.hardware_part_number.setToolTip(
            "Type a part number, choose a standard part number, or use lookup."
        )
        hardware_setup_layout.addWidget(self.hardware_part_number, 3, 3)

        self.reference_first_label = QLabel("1310 ref:")
        self.reference_1310_spin = QDoubleSpinBox()
        self.reference_1310_spin.setRange(-100.0, 100.0)
        self.reference_1310_spin.setDecimals(2)
        self.reference_1310_spin.setSingleStep(0.01)
        self.reference_1310_spin.setValue(0.00)
        self.reference_1310_spin.setSuffix(" dBm")

        hardware_setup_layout.addWidget(QLabel("Operating band:"), 4, 2)
        self.hardware_operating_band = QComboBox()
        self.hardware_operating_band.addItems(["O band", "C band"])
        self.hardware_operating_band.setCurrentText("O band")
        hardware_setup_layout.addWidget(self.hardware_operating_band, 4, 3)
        switch_buttons = QWidget()
        switch_buttons_layout = QHBoxLayout(switch_buttons)
        switch_buttons_layout.setContentsMargins(0, 0, 0, 0)
        switch_buttons_layout.addWidget(self._build_switch_setup_button())
        switch_buttons_layout.addWidget(self._build_switch_extras_button())
        hardware_setup_layout.addWidget(switch_buttons, 4, 0, 1, 2)
        self.reference_second_label = QLabel("1550 ref:")
        self.reference_1550_spin = QDoubleSpinBox()
        self.reference_1550_spin.setRange(-100.0, 100.0)
        self.reference_1550_spin.setDecimals(2)
        self.reference_1550_spin.setSingleStep(0.01)
        self.reference_1550_spin.setValue(0.00)
        self.reference_1550_spin.setSuffix(" dBm")
        self.reference_1310_spin.valueChanged.connect(self.emit_reference_values)
        self.reference_1550_spin.valueChanged.connect(self.emit_reference_values)
        self.reference_1310_spin.valueChanged.connect(self._reference_values_changed_by_admin)
        self.reference_1550_spin.valueChanged.connect(self._reference_values_changed_by_admin)
        self.calculate_reference_button = QPushButton("Calculate Reference")
        self.calculate_reference_button.setToolTip(
            "Connect to the ILM/OP815 and calculate both reference offsets."
        )
        self.calculate_reference_button.clicked.connect(self.calculate_reference)
        self.apply_manual_reference_button = QPushButton("Apply Manual Reference")
        self.apply_manual_reference_button.setToolTip(
            "Admin Mode only: authorize the displayed reference values for production runs."
        )
        self.apply_manual_reference_button.clicked.connect(self.apply_manual_reference)
        hardware_setup_layout.addWidget(QLabel("Tested by:"), 6, 0)
        self.hardware_tested_by = QLineEdit()
        self.hardware_tested_by.setPlaceholderText("Initials")
        self.hardware_tested_by.setMaximumWidth(90)
        self.hardware_tested_by.setToolTip(
            "Session initials for a new run; original tester for a loaded run. "
            "Use User > Change User/Station to change the active user."
        )
        hardware_setup_layout.addWidget(self.hardware_tested_by, 6, 1)
        hardware_setup_layout.addWidget(QLabel("Station:"), 6, 2)
        self.hardware_station_number = QSpinBox()
        self.hardware_station_number.setRange(0, 9999)
        self.hardware_station_number.setSpecialValueText("Not recorded")
        self.hardware_station_number.setToolTip(
            "Session station for a new run; original station for a loaded run. "
            "Use User > Change User/Station to change the active station."
        )
        self.hardware_station_number.valueChanged.connect(
            self._station_number_selection_changed
        )
        hardware_setup_layout.addWidget(self.hardware_station_number, 6, 3)
        self.reference_status_label = QLabel("Reference status: Not referenced")
        self.reference_status_label.setWordWrap(True)
        hardware_setup_layout.addWidget(QLabel("Run purpose:"), 8, 2)
        self.hardware_run_purpose = QComboBox()
        for label, value in RUN_PURPOSE_OPTIONS:
            self.hardware_run_purpose.addItem(label, value)
        self.hardware_run_purpose.setToolTip(
            "Choose why this run is being performed. Purpose is retained for "
            "reporting and does not replace technical eligibility checks."
        )
        self.hardware_run_purpose.currentIndexChanged.connect(
            self._run_purpose_selection_changed
        )
        hardware_setup_layout.addWidget(self.hardware_run_purpose, 8, 3)
        self.run_purpose_notice_label = QLabel()
        self.run_purpose_notice_label.setWordWrap(True)
        self.run_purpose_notice_label.setStyleSheet("color: #d89b00;")
        hardware_setup_layout.addWidget(
            self.run_purpose_notice_label,
            8,
            0,
            1,
            2,
        )
        hardware_setup_layout.addWidget(QLabel("Run number:"), 7, 0)
        self.hardware_run_number = QSpinBox()
        self.hardware_run_number.setRange(1, 9999)
        self.hardware_run_number.setValue(1)
        self.hardware_run_number.setToolTip(
            "Select which numbered test run belongs to this unit."
        )
        hardware_setup_layout.addWidget(self.hardware_run_number, 7, 1)
        self.load_run_button = QPushButton("Load Run")
        self.load_run_button.setToolTip(
            "Load the selected numbered run for the current unit."
        )
        self.load_run_button.clicked.connect(self.load_selected_unit_run)
        hardware_setup_layout.addWidget(self.load_run_button, 7, 2, 1, 2)
        self.front_panel_channel_count_label = QLabel(
            "Front-panel channels: Not available"
        )
        self.front_panel_channel_count_label.setToolTip(
            "Derived from the three-digit channel field in the part number; "
            "this value is not editable."
        )
        hardware_setup_layout.addWidget(
            self.front_panel_channel_count_label,
            9,
            2,
            1,
            2,
        )
        self.hardware_part_number.currentTextChanged.connect(
            self._refresh_front_panel_channel_count_label
        )
        self.switch_band_panel = SwitchBandPanel()
        self.switch_band_panel.setVisible(False)
        self.switch_band_panel.refresh.clicked.connect(self.refresh_switch_band)
        self.switch_band_panel.change.clicked.connect(self.change_switch_band)
        hardware_setup_layout.addWidget(self.switch_band_panel, 10, 0, 1, 4)
        self._scale_hardware_setup_fonts(hardware_setup_box, 1.2)
        self._refresh_reference_controls()
        self._refresh_wavelength_mode_ui()
        self._refresh_front_panel_channel_count_label()
        self._run_purpose_selection_changed()
        self._set_run_purpose_editable(True)
        self.update_channel_mode_controls(self.hardware_channel_mode.currentIndex())
        controls_box = QGroupBox("Hardware controls")
        self.hardware_controls_box = controls_box
        controls_layout = QVBoxLayout(controls_box)
        controls_layout.setSpacing(8)

        hardware_button_grid = QGridLayout()
        hardware_button_grid.setHorizontalSpacing(8)
        hardware_button_grid.setVerticalSpacing(8)
        hardware_button_grid.setColumnStretch(0, 1)
        hardware_button_grid.setColumnStretch(1, 1)

        self.start_hardware_button = QPushButton("Start Run")
        self.start_hardware_button.setObjectName("hardware_primary_control")
        self.start_hardware_button.setToolTip(
            "Start a real OP815 and supported Santec OSX-100/OSX-150 hardware run."
        )
        self.start_hardware_button.clicked.connect(self.start_hardware)
        self.stop_hardware_button = QPushButton("Stop run")
        self.stop_hardware_button.setObjectName("hardware_primary_control")
        self.stop_hardware_button.setToolTip("Stop the hardware run and keep completed readings.")
        self.stop_hardware_button.setEnabled(False)
        self.stop_hardware_button.clicked.connect(self.stop_hardware)
        hardware_button_grid.addWidget(self.start_hardware_button, 0, 0)
        hardware_button_grid.addWidget(self.stop_hardware_button, 0, 1)

        self.continue_hardware_button = ShortcutButton("Read IL")
        self.continue_hardware_button.setToolTip("Read both wavelengths for the current channel.")
        self.continue_hardware_button.setObjectName("hardware_primary_control")
        self.continue_hardware_button.setEnabled(False)
        self.continue_hardware_button.clicked.connect(self.continue_hardware)
        self.write_hardware_button = ShortcutButton("Write IL")
        self.write_hardware_button.setToolTip("Accept and save the current IL reading.")
        self.write_hardware_button.setObjectName("hardware_primary_control")
        self.write_hardware_button.setEnabled(False)
        self.write_hardware_button.clicked.connect(self.write_hardware)
        hardware_button_grid.addWidget(self.continue_hardware_button, 1, 0)
        hardware_button_grid.addWidget(self.write_hardware_button, 1, 1)

        self.retry_extra_port_button = QPushButton("Retry Current Port")
        self.retry_extra_port_button.clicked.connect(self.retry_extra_port)
        self.no_more_extra_ports_button = QPushButton("No More Physical Ports")
        self.no_more_extra_ports_button.clicked.connect(self.no_more_extra_ports)
        self.stop_extra_testing_button = QPushButton("Stop Extra Testing")
        self.stop_extra_testing_button.clicked.connect(self.stop_extra_testing)
        self.change_hardware_channel_button = QPushButton("Change Channel...")
        self.change_hardware_channel_button.setToolTip(
            "Change the channel being measured without stopping the run."
        )
        self.change_hardware_channel_button.setEnabled(False)
        self.change_hardware_channel_button.clicked.connect(
            self.change_hardware_channel
        )

        self.retest_button = QPushButton("Retest selected")
        self.retest_button.setToolTip("Retest the selected completed channels.")
        self.retest_button.setEnabled(False)
        self.retest_button.clicked.connect(self.retest_selected)
        hardware_button_grid.addWidget(self.change_hardware_channel_button, 2, 0)
        hardware_button_grid.addWidget(self.retest_button, 2, 1)
        self.demo_channel_label = QLabel("No hardware run active")
        self.demo_channel_label.setWordWrap(True)
        # Retain the internal status target for existing run updates, but keep
        # it out of the hardware-controls layout so the controls stay compact.
        self.demo_channel_label.setVisible(False)
        self.write_coc_button = QPushButton("Write COC...")
        self.write_coc_button.setToolTip("Write the current run to a copied XLSX COC template.")
        self.write_coc_button.clicked.connect(self.write_coc)
        self.write_coc_button.setEnabled(False)
        self.copy_raw_data_button = QPushButton("Copy Raw Data...")
        self.copy_raw_data_button.setToolTip(
            "Copy completed channel readings as tab-separated text for Excel."
        )
        self.copy_raw_data_button.clicked.connect(self.copy_raw_data)
        self.copy_raw_data_button.setEnabled(False)
        hardware_button_grid.addWidget(self.write_coc_button, 3, 0)
        hardware_button_grid.addWidget(self.copy_raw_data_button, 3, 1)
        controls_layout.addLayout(hardware_button_grid)

        extra_controls_layout = QVBoxLayout()
        extra_controls_layout.setSpacing(8)
        for button in (
            self.retry_extra_port_button,
            self.no_more_extra_ports_button,
            self.stop_extra_testing_button,
        ):
            button.setVisible(False)
            button.setEnabled(False)
            button.setMinimumWidth(0)
            button.setMinimumHeight(42)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            extra_controls_layout.addWidget(button)
        controls_layout.addLayout(extra_controls_layout)

        standard_hardware_buttons = (
            self.start_hardware_button,
            self.stop_hardware_button,
            self.continue_hardware_button,
            self.write_hardware_button,
            self.change_hardware_channel_button,
            self.retest_button,
            self.write_coc_button,
            self.copy_raw_data_button,
        )
        for button in standard_hardware_buttons:
            button.setMinimumWidth(0)
            button.setMinimumHeight(48)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        controls_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.update_shortcuts()

        readings_box = QGroupBox("Current readings")
        self.current_readings_box = readings_box
        readings_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        readings_layout = QVBoxLayout(readings_box)
        readings_layout.setSpacing(5)
        self.current_channel_label = QLabel("Channel: -")
        self.current_channel_label.setObjectName("reading_channel")
        current_reading_header = QHBoxLayout()
        current_reading_header.addWidget(self.current_channel_label)
        current_reading_header.addStretch()
        self.idle_live_checkbox = QCheckBox("Live preview")
        self.idle_live_checkbox.setChecked(True)
        self.idle_live_checkbox.setToolTip(
            "Automatically cycle the ILM sources and wavelengths while idle. "
            "Shows power until a valid session reference is available; never records data."
        )
        current_reading_header.addWidget(self.idle_live_checkbox)
        self.hardware_live_indicator = QLabel("● LIVE")
        self.hardware_live_indicator.setObjectName("live_indicator")
        self.hardware_live_indicator.setToolTip(
            "The ILM is continuously updating the current channel reading."
        )
        self.hardware_live_indicator.setVisible(False)
        current_reading_header.addWidget(self.hardware_live_indicator)
        self.demo_1310_label = QLabel("1310 nm: -")
        self.demo_1310_label.setObjectName("reading")
        self.demo_1550_label = QLabel("1550 nm: -")
        self.demo_1550_label.setObjectName("reading")
        self.reading_status_label = QLabel("No reading yet")
        self.reading_status_label.setObjectName("reading_status")
        readings_layout.addLayout(current_reading_header)
        readings_layout.addWidget(self.demo_1310_label)
        readings_layout.addWidget(self.demo_1550_label)
        readings_layout.addWidget(self.reading_status_label)
        reference_box = QGroupBox("Reference")
        self.reference_box = reference_box
        reference_box.setObjectName("reference_panel")
        reference_layout = QGridLayout(reference_box)
        reference_layout.setContentsMargins(6, 6, 6, 6)
        reference_layout.addWidget(self.reference_first_label, 0, 0)
        reference_layout.addWidget(self.reference_1310_spin, 0, 1)
        reference_layout.addWidget(self.reference_second_label, 1, 0)
        reference_layout.addWidget(self.reference_1550_spin, 1, 1)
        reference_layout.addWidget(self.calculate_reference_button, 2, 0, 1, 2)
        reference_layout.addWidget(self.apply_manual_reference_button, 3, 0, 1, 2)
        reference_layout.addWidget(self.reference_status_label, 4, 0, 1, 2)
        # Keep the existing reference actions and values while allowing this
        # panel to share a row with Hardware Controls at the default width.
        for reference_widget in (
            self.reference_1310_spin,
            self.reference_1550_spin,
            self.calculate_reference_button,
            self.apply_manual_reference_button,
        ):
            reference_policy = reference_widget.sizePolicy()
            reference_policy.setHorizontalPolicy(QSizePolicy.Ignored)
            reference_widget.setSizePolicy(reference_policy)
            reference_widget.setMinimumWidth(0)
        reference_box.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        table_panel = QWidget()
        table_panel_layout = QVBoxLayout(table_panel)
        table_filter_layout = QHBoxLayout()
        table_filter_layout.addWidget(QLabel("Show readings:"))
        self.reading_filter = QComboBox()
        self.reading_filter.addItems(
            [
                "All channels",
                "Within warning limit",
                "Any wavelength over limit",
                "1310 nm over limit",
                "1550 nm over limit",
                "Both wavelengths over limit",
            ]
        )
        self.reading_filter.currentIndexChanged.connect(
            lambda _index: self.refresh_table()
        )
        table_filter_layout.addWidget(self.reading_filter)
        table_filter_layout.addWidget(QLabel("Compare with:"))
        self.comparison_run_combo = QComboBox()
        self.comparison_run_combo.setMinimumWidth(150)
        self.comparison_run_combo.addItem("No comparison", None)
        self.comparison_run_combo.currentIndexChanged.connect(
            self.load_comparison_run
        )
        self.comparison_run_combo.setEnabled(False)
        table_filter_layout.addWidget(self.comparison_run_combo)
        self.completion_status_label = QLabel("Run: Not started")
        self.result_status_label = QLabel("Result: Not evaluated")
        self.run_purpose_status_label = QLabel("Purpose: Production")
        for status_label in (
            self.completion_status_label,
            self.result_status_label,
            self.run_purpose_status_label,
        ):
            status_label.setObjectName("run_status")
            status_label.setToolTip("No run is loaded.")
            status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        table_filter_layout.addWidget(self.completion_status_label)
        table_filter_layout.addWidget(self.result_status_label)
        table_filter_layout.addWidget(self.run_purpose_status_label)
        table_filter_layout.addStretch()
        table_panel_layout.addLayout(table_filter_layout)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Channel", "1310 nm IL (dB)", "1550 nm IL (dB)", "Status"])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.reading_table_presenter = ReadingTablePresenter(self.table)
        self._refresh_wavelength_mode_ui()
        table_panel_layout.addWidget(self.table)

        info_panel = QWidget()
        info_panel.setObjectName("info_panel")
        self.info_panel = info_panel
        info_layout = QVBoxLayout(info_panel)

        analysis_box = QGroupBox("Analysis")
        analysis_layout = QGridLayout(analysis_box)
        analysis_layout.setVerticalSpacing(7)
        analysis_layout.setColumnStretch(1, 1)
        # Keep the compatibility criteria widgets available to existing logic,
        # but keep implementation details out of the operator-facing panel.
        self.limit_spin = QDoubleSpinBox()
        self.limit_spin.setRange(-100.0, 100.0)
        self.limit_spin.setDecimals(4)
        self.limit_spin.setSingleStep(0.1)
        self.limit_spin.setValue(2.0)
        self.limit_spin.setSuffix(" dB")
        self.limit_spin.setReadOnly(True)
        self.limit_spin.setButtonSymbols(QDoubleSpinBox.NoButtons)
        self.limit_spin.setToolTip("Read-only compatibility display; edit criteria in Admin Config.")
        self.criteria_profile_label = QLabel("Connect hardware to load model criteria")
        self.criteria_profile_label.setWordWrap(True)
        self.select_over_limit_button = QPushButton("Select Failures")
        self.select_over_limit_button.clicked.connect(self.select_over_limit)
        self.limit_spin.hide()
        self.criteria_profile_label.hide()
        self.select_over_limit_button.hide()
        self.metric_labels = {}
        self.metric_title_labels = {}
        for row, (key, display) in enumerate(
            (
                ("total", "Front-panel channels"),
                ("over_limit", "Failed channels"),
                ("over_1310", "1310 nm failed"),
                ("over_1550", "1550 nm failed"),
                ("over_both", "Both wavelengths failed"),
                ("too_good", "Too-good channels"),
                ("optimization", "Optimization warnings"),
            ),
            start=0,
        ):
            label = QLabel("-")
            label.setObjectName("metric")
            label.setWordWrap(True)
            label.setMinimumWidth(0)
            self.metric_labels[key] = label
            title_label = QLabel(display + ":")
            self.metric_title_labels[key] = title_label
            analysis_layout.addWidget(title_label, row, 0)
            analysis_layout.addWidget(label, row, 1, 1, 2)
        info_layout.addWidget(analysis_box)

        replacement_box = QGroupBox("Replacement analysis")
        replacement_layout = QVBoxLayout(replacement_box)
        self.replacement_summary_label = QLabel("Not run")
        self.replacement_summary_label.setWordWrap(True)
        self.replacement_analysis_button = QPushButton("Analyze Replacements")
        self.replacement_analysis_button.clicked.connect(
            lambda _checked=False: self.show_replacement_analysis(
                launch_source="manual_button"
            )
        )
        self.replacement_analysis_button.setEnabled(False)
        self.replacement_analysis_history_button = QPushButton(
            "Analysis History..."
        )
        self.replacement_analysis_history_button.setToolTip(
            "View saved replacement analyses and which recommendations were used."
        )
        self.replacement_analysis_history_button.clicked.connect(
            self.show_replacement_analysis_history
        )
        self.replacement_analysis_history_button.setEnabled(False)
        self.completed_replacements_label = QLabel("No completed replacements recorded")
        self.completed_replacements_label.setWordWrap(True)
        self.record_replacements_button = QPushButton("Manage Port Replacements...")
        self.record_replacements_button.clicked.connect(
            self.show_completed_replacements
        )
        self.record_replacements_button.setEnabled(False)
        self.start_verification_run_button = QPushButton(
            "Start Replacement Verification Run..."
        )
        self.start_verification_run_button.setToolTip(
            "Start a selected-channel run for replacements that still need retesting."
        )
        self.start_verification_run_button.clicked.connect(
            self.start_replacement_verification_run
        )
        self.start_verification_run_button.setEnabled(False)
        self.copy_replacement_notes_button = QPushButton("Copy Replacement Notes")
        self.copy_replacement_notes_button.setToolTip(
            "Copy the completed port swaps in a format ready to paste into Unit Editor notes."
        )
        self.copy_replacement_notes_button.clicked.connect(
            self.copy_replacement_notes
        )
        self.copy_replacement_notes_button.setEnabled(False)
        replacement_layout.addWidget(self.replacement_summary_label)
        analysis_buttons = QHBoxLayout()
        analysis_buttons.addWidget(self.replacement_analysis_button)
        analysis_buttons.addWidget(self.replacement_analysis_history_button)
        replacement_layout.addLayout(analysis_buttons)
        replacement_layout.addWidget(self.completed_replacements_label)
        replacement_buttons = QHBoxLayout()
        replacement_buttons.addWidget(self.record_replacements_button)
        replacement_buttons.addWidget(self.start_verification_run_button)
        replacement_buttons.addWidget(self.copy_replacement_notes_button)
        replacement_layout.addLayout(replacement_buttons)
        info_layout.addWidget(replacement_box)

        metadata_box = QGroupBox("Run information")
        metadata_layout = QFormLayout(metadata_box)
        self.switch_firmware_button = QPushButton("Switch Firmware...")
        self.switch_firmware_button.clicked.connect(self.show_switch_firmware)
        self.switch_firmware_button.setEnabled(False)
        metadata_layout.addRow(self.switch_firmware_button)
        self.metadata_labels = {}
        for key in (
            "Part number",
            "Main board serial",
            "Switch serial",
            "Operating band",
            "Tested by",
            "Station number",
            "Run number",
            "Run purpose",
            "Analysis status",
            "Void details",
            "Source file",
        ):
            label = QLabel("-")
            label.setWordWrap(True)
            self.metadata_labels[key] = label
            metadata_layout.addRow(key + ":", label)
        self.view_history_button = QPushButton("View Reading History...")
        self.view_history_button.setToolTip(
            "View every accepted reading and retest saved for this run."
        )
        self.view_history_button.clicked.connect(self.show_reading_history)
        self.run_timing_label = QLabel("Not available")
        self.run_timing_label.setWordWrap(True)
        metadata_layout.addRow("Test timing:", self.run_timing_label)
        self.timing_history_button = QPushButton("View Test Sessions...")
        self.timing_history_button.clicked.connect(self.show_test_session_history)
        self.timing_history_button.setEnabled(False)
        metadata_layout.addRow(self.timing_history_button)
        self.retry_timing_button = QPushButton("Retry Timing Save")
        self.retry_timing_button.clicked.connect(self.retry_timing_save)
        self.retry_timing_button.setEnabled(False)
        metadata_layout.addRow(self.retry_timing_button)
        self.view_history_button.setEnabled(False)
        metadata_layout.addRow(self.view_history_button)
        self.unit_notes_button = QPushButton("Unit Notes...")
        self.unit_notes_button.setToolTip(
            "View or add notes saved for this run's unit."
        )
        self.unit_notes_button.clicked.connect(self.show_loaded_unit_notes)
        self.unit_notes_button.setEnabled(False)
        metadata_layout.addRow(self.unit_notes_button)
        self.void_run_button = QPushButton("Void Run from Analysis...")
        self.void_run_button.setToolTip(
            "Administrator-only permanent exclusion of a retained database run."
        )
        self.void_run_button.clicked.connect(self.void_loaded_database_run)
        self.void_run_button.setEnabled(False)
        metadata_layout.addRow(self.void_run_button)
        info_layout.addWidget(metadata_box)
        info_layout.addStretch()
        self.info_scroll_area = QScrollArea()
        self.info_scroll_area.setObjectName("info_scroll_area")
        self.info_scroll_area.setWidgetResizable(True)
        self.info_scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.info_scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.info_scroll_area.viewport().setObjectName("info_scroll_viewport")
        self.info_scroll_area.setWidget(info_panel)

        # Keep setup and the readings table in one column, while the controls
        # and operator-facing analysis remain together in the other column.
        # This prevents the narrow default window from forcing the three
        # top-level hardware panels into an overcrowded row.
        workspace_splitter = QSplitter(Qt.Horizontal)
        workspace_splitter.setObjectName("workspace_splitter")
        workspace_splitter.setChildrenCollapsible(False)
        self.workspace_splitter = workspace_splitter
        # Preserve the established attribute for compatibility with existing
        # callers and tests that use the main content splitter.
        self.content_splitter = workspace_splitter

        left_column = QWidget()
        left_column.setObjectName("workspace_left_column")
        left_column.setMinimumWidth(500)
        self.workspace_left_column = left_column
        left_layout = QVBoxLayout(left_column)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)
        left_layout.addWidget(hardware_setup_box)
        left_layout.addWidget(table_panel, 1)

        right_column = QWidget()
        right_column.setObjectName("workspace_right_column")
        right_column.setMinimumWidth(500)
        self.workspace_right_column = right_column
        right_layout = QVBoxLayout(right_column)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)
        right_layout.addWidget(readings_box)

        controls_reference_row = QWidget()
        controls_reference_row.setObjectName("controls_reference_row")
        self.controls_reference_row = controls_reference_row
        controls_reference_layout = QHBoxLayout(controls_reference_row)
        controls_reference_layout.setContentsMargins(0, 0, 0, 0)
        controls_reference_layout.setSpacing(6)
        controls_reference_layout.addWidget(controls_box, 3)
        controls_reference_layout.addWidget(reference_box, 2)
        right_layout.addWidget(controls_reference_row)
        right_layout.addWidget(self.info_scroll_area, 1)

        workspace_splitter.addWidget(left_column)
        workspace_splitter.addWidget(right_column)
        saved_splitter_state = self.settings.value("workspace_splitter_state")
        if saved_splitter_state:
            workspace_splitter.restoreState(saved_splitter_state)
        else:
            # Keep enough width on the right for the side-by-side controls and
            # reference panels while preserving a larger table column.
            workspace_splitter.setSizes([580, 520])
        workspace_splitter.splitterMoved.connect(
            lambda _position, _index: self._save_workspace_splitter_state()
        )
        root.addWidget(workspace_splitter, 1)

        self.setCentralWidget(central)
        self.setStatusBar(QStatusBar())
        self.admin_mode_indicator = QLabel("")
        self.admin_mode_indicator.setStyleSheet("color: #e60013; font-weight: 800;")
        self.statusBar().addPermanentWidget(self.admin_mode_indicator)
        self.statusBar().showMessage("Ready. Open a saved CSV run to begin.")
        self._update_hardware_readiness_controls()

    def _save_workspace_splitter_state(self):
        """Remember the operator's main workspace column proportions."""
        if hasattr(self, "workspace_splitter"):
            self.settings.setValue(
                "workspace_splitter_state", self.workspace_splitter.saveState()
            )

    def _scale_hardware_setup_fonts(self, setup_box, scale):
        """Scale only the fonts contained in the Hardware test setup box."""
        # Use one absolute target size for every descendant. The collapsible
        # content wrapper adds another inheritance level, so multiplying each
        # widget's current font would scale nested controls more than once.
        application_font = QApplication.font()
        target_point_size = application_font.pointSizeF() * scale
        target_pixel_size = application_font.pixelSize()
        widgets = [*setup_box.findChildren(QWidget), setup_box]
        for widget in widgets:
            font = widget.font()
            if font.pointSizeF() > 0:
                font.setPointSizeF(target_point_size)
            elif font.pixelSize() > 0 and target_pixel_size > 0:
                font.setPixelSize(round(target_pixel_size * scale))
            widget.setFont(font)

    def _theme_stylesheet(self, dark_mode):
        """Return the stylesheet for the selected application appearance."""
        return DARK_STYLESHEET if dark_mode else LIGHT_STYLESHEET

    def _connected_switch_model(self):
        """Return the detected supported switch model, with test fallback."""
        try:
            snapshot = self.hardware_connection_manager.snapshot(
                HardwareCapability.OPTICAL_SWITCH
            )
            device_info = snapshot.device_info
            model = normalize_switch_model(getattr(device_info, "model", ""))
            if model in self.limit_profiles:
                return model
        except (AttributeError, KeyError, TypeError):
            pass
        # Existing fake hardware adapters do not expose identity. Keep their
        # historical OSX-150-compatible behavior while real devices must match.
        return "OSX-150"

    def _reference_hardware_identity(self):
        """Return the stable identity used to key a session reference."""
        try:
            info = self.hardware_connection_manager.snapshot(
                HardwareCapability.MEASUREMENT
            ).device_info
            laser_info = None
            if self.hardware_connection_manager.has_separate_laser:
                laser_info = self.hardware_connection_manager.snapshot(
                    HardwareCapability.LASER_SOURCE
                ).device_info
            return (
                info.model,
                info.serial_number,
                info.resource_address,
                getattr(laser_info, "model", ""),
                getattr(laser_info, "serial_number", ""),
            )
        except (AttributeError, KeyError, TypeError):
            return ()

    def _reference_context_key(self):
        """Return the connected measurement configuration cache key."""
        try:
            measurement = self.hardware_connection_manager.snapshot(
                HardwareCapability.MEASUREMENT
            )
            if not measurement.connected:
                return None
            if self.hardware_connection_manager.has_separate_laser:
                laser = self.hardware_connection_manager.snapshot(
                    HardwareCapability.LASER_SOURCE
                )
                if not laser.connected:
                    return None
        except (AttributeError, KeyError, TypeError):
            return None
        identity = self._reference_hardware_identity()
        if not identity:
            return None
        configuration = self.measurement_configuration
        return (
            *identity,
            configuration.wavelength_profile.code,
            tuple(configuration.opm_wavelengths_nm),
            tuple(configuration.source_wavelengths_nm),
            tuple(configuration.source_ids),
            configuration.source_profile.profile_id,
        )

    def _sync_reference_context(self):
        """Select a cached reference without importing historical run data."""
        previous_key = self.reference_session.active_key
        previous_snapshot = self.reference_session.snapshot
        context_key = self._reference_context_key()
        if context_key is None:
            self.reference_session.activate(
                None,
                "Connect measurement hardware before using a reference.",
            )
            if previous_snapshot is not None or previous_key is not None:
                self._record_support(
                    SupportEventCategory.MEASUREMENT,
                    "reference.context_unavailable",
                    reference_state=self.reference_session.state,
                    reason=self.reference_session.reason,
                    status="unavailable",
                )
            return
        snapshot = self.reference_session.activate(
            context_key,
            "No reference has been calculated for this hardware and wavelength mode.",
        )
        if snapshot is not None:
            self._apply_reference_snapshot_to_widgets(snapshot)
            if previous_key != context_key or (
                previous_snapshot is None
                or previous_snapshot.snapshot_id != snapshot.snapshot_id
            ):
                self._record_support(
                    SupportEventCategory.MEASUREMENT,
                    "reference.context_activated",
                    reference_snapshot_id=snapshot.snapshot_id,
                    reference_method=snapshot.method,
                    wavelength_mode=snapshot.wavelength_mode,
                    status="active",
                )
        elif previous_key != context_key or previous_snapshot is not None:
            self._record_support(
                SupportEventCategory.MEASUREMENT,
                "reference.context_unavailable",
                wavelength_mode=self.measurement_configuration.wavelength_profile.code,
                reason=self.reference_session.reason,
                status="unavailable",
            )

    def _reference_hardware_matches_snapshot(self):
        snapshot = self.reference_session.snapshot
        if snapshot is None:
            return False
        context_key = self._reference_context_key()
        return bool(context_key) and context_key == self.reference_session.active_key

    def _selected_wavelength_mode(self):
        return "MM" if self.mm_mode_radio.isChecked() else "SM"

    def _set_wavelength_mode(self, mode, *, invalidate=True):
        profile = wavelength_profile(mode)
        configuration = measurement_configuration(
            profile.mode,
            source_profile_for_mode(
                profile.mode,
                origin=self._wavelength_mode_selection_method,
            ),
            mode_selection_method=self._wavelength_mode_selection_method,
        )
        changed = (
            configuration.wavelength_profile.code
            != self.measurement_configuration.wavelength_profile.code
        )
        self.measurement_configuration = configuration
        self.sm_mode_radio.blockSignals(True)
        self.mm_mode_radio.blockSignals(True)
        try:
            self.sm_mode_radio.setChecked(profile.code == "SM")
            self.mm_mode_radio.setChecked(profile.code == "MM")
        finally:
            self.sm_mode_radio.blockSignals(False)
            self.mm_mode_radio.blockSignals(False)
        self._refresh_wavelength_mode_ui()
        if changed:
            # Mode changes select a separate session reference, if available;
            # they do not destroy the reference cached for the other mode.
            self._sync_reference_context()
            self.clear_current_reading(status="Wavelength mode changed")

    def _wavelength_mode_changed(self, checked):
        if not checked:
            return
        reference_active = (
            self.reference_controller.thread is not None
            or self.reference_controller.worker is not None
        )
        if self.hardware_run_active or reference_active:
            prior = self.measurement_configuration.wavelength_profile.code
            self._set_wavelength_mode(prior, invalidate=False)
            QMessageBox.information(
                self,
                "Wavelength mode locked",
                "Stop the active hardware operation before changing wavelength mode.",
            )
            return
        self._wavelength_mode_selection_method = "operator_selected"
        self._set_wavelength_mode(self._selected_wavelength_mode())

    def _refresh_wavelength_mode_ui(self):
        if not hasattr(self, "reference_first_label"):
            return
        profile = self.measurement_configuration.wavelength_profile
        first, second = profile.opm_wavelengths_nm
        self.reference_first_label.setText(profile.reference_label(0))
        self.reference_second_label.setText(profile.reference_label(1))
        if hasattr(self, "demo_1310_label"):
            self.demo_1310_label.setText("%d nm: -" % first)
            self.demo_1550_label.setText("%d nm: -" % second)
        if hasattr(self, "reading_filter"):
            self.reading_filter.setItemText(FILTER_1310_OVER_LIMIT, "%d nm over limit" % first)
            self.reading_filter.setItemText(FILTER_1550_OVER_LIMIT, "%d nm over limit" % second)
        if hasattr(self, "metric_title_labels"):
            self.metric_title_labels["over_1310"].setText("%d nm failed:" % first)
            self.metric_title_labels["over_1550"].setText("%d nm failed:" % second)
        if hasattr(self, "hardware_status_panel"):
            self.hardware_status_panel.set_test_mode(profile.short_label)
        if self.run_data is None and hasattr(self, "criteria_profile_label"):
            active = self.limit_profiles.get(
                profile_key(self._connected_switch_model(), profile.code)
            )
            if active is not None:
                self._set_active_limit_profile(active)
        if self.run_data is not None:
            self.refresh_table()

    def _uses_approved_limit_profile(self):
        """Return whether the active run has mode-aware limit criteria."""
        if self.run_data is not None:
            return self._profile_for_current_run() is not None
        return self.active_limit_profile is not None

    def _refresh_reference_controls(self):
        """Lock production reference fields except for an authenticated admin."""
        if not hasattr(self, "reference_1310_spin"):
            return
        editable = self.admin_session.is_active and not self.hardware_run_active
        for widget in (self.reference_1310_spin, self.reference_1550_spin):
            widget.setReadOnly(not editable)
            widget.setButtonSymbols(
                QAbstractSpinBox.UpDownArrows if editable else QAbstractSpinBox.NoButtons
            )
        self.apply_manual_reference_button.setEnabled(editable)
        snapshot = self.reference_session.snapshot
        if self.reference_session.is_valid and snapshot is not None:
            label = "Reference status: %s" % (
                "Calculated"
                if snapshot.method == ReferenceMethod.CALCULATED.value
                else "Admin manual"
            )
        else:
            label = "Reference status: %s" % self.reference_session.reason
        self.reference_status_label.setText(label)
        self._sync_idle_live()

    def _reference_values_changed_by_admin(self, *_values):
        if self._syncing_reference_widgets:
            return
        if self.admin_session.is_active and not self.hardware_run_active:
            self.reference_session.invalidate(
                "Manual values changed; press Apply Manual Reference in Admin Mode."
            )
            self._update_hardware_readiness_controls()

    def _reference_snapshot_context(self):
        identity = self._reference_hardware_identity()
        return {
            "meter_model": identity[0] if identity else "",
            "meter_serial": identity[1] if len(identity) > 1 else "",
            "meter_resource_address": identity[2] if len(identity) > 2 else "",
            "laser_model": identity[3] if len(identity) > 3 else "",
            "laser_serial": identity[4] if len(identity) > 4 else "",
            "operator_initials": self._operator_initials()
            if hasattr(self, "hardware_tested_by") else "",
        }

    def _apply_reference_snapshot_to_widgets(self, snapshot):
        self._syncing_reference_widgets = True
        try:
            self.reference_1310_spin.setValue(snapshot.reference_1310_dbm)
            self.reference_1550_spin.setValue(snapshot.reference_1550_dbm)
        finally:
            self._syncing_reference_widgets = False

    def apply_calculated_reference(self, reference_1310, reference_1550):
        """Authorize a newly completed measurement-based reference."""
        snapshot = new_reference_snapshot(
            reference_1310,
            reference_1550,
            method=ReferenceMethod.CALCULATED,
            measurement_configuration=self.measurement_configuration,
            **self._reference_snapshot_context(),
        )
        self.reference_session.apply(snapshot, self._reference_context_key())
        self._apply_reference_snapshot_to_widgets(snapshot)
        self._record_support(
            SupportEventCategory.MEASUREMENT,
            "reference.snapshot_applied",
            reference_snapshot_id=snapshot.snapshot_id,
            reference_method=snapshot.method,
            reference_state=self.reference_session.state,
            reference_established_at=snapshot.established_at,
            meter_model=snapshot.meter_model,
            meter_serial=snapshot.meter_serial,
            wavelength_mode=snapshot.wavelength_mode,
            opm_wavelengths_nm=list(snapshot.opm_wavelengths_nm),
            source_wavelengths_nm=list(snapshot.source_wavelengths_nm),
            measurement_classification=snapshot.measurement_classification,
            references_by_wavelength=snapshot.as_dict().get(
                "references_by_wavelength"
            ),
            status="success",
        )
        self._update_hardware_readiness_controls()
        return snapshot

    def apply_diagnostic_calculated_reference(
        self, measured_powers, reference_1310, reference_1550
    ):
        """Apply a diagnostic baseline only after validating its raw power."""
        wavelengths = self.measurement_configuration.opm_wavelengths_nm
        validation = validate_reference_measurements(
            measured_powers, wavelengths=wavelengths
        )
        if not validation.valid:
            message = format_dark_reference_error(
                measured_powers, wavelengths=wavelengths
            )
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "reference.failed",
                level=SupportLogLevel.ERROR,
                validation_reason=validation.reason,
                invalid_wavelength=",".join(
                    str(value) for value in validation.invalid_wavelengths
                ),
                measured_power_dbm={
                    str(wavelength): measured_powers[wavelength]
                    for wavelength in validation.invalid_wavelengths
                },
                threshold_dbm=-40.0,
                error_message=message,
                status="error",
            )
            QMessageBox.critical(self, "Reference calculation failed", message)
            return False
        self.apply_calculated_reference(reference_1310, reference_1550)
        return True

    def apply_manual_reference(self):
        """Authorize manually entered references only from Admin Mode."""
        if not self.admin_session.is_active:
            return
        snapshot = new_reference_snapshot(
            self.reference_1310_spin.value(),
            self.reference_1550_spin.value(),
            method=ReferenceMethod.MANUAL_ADMIN,
            measurement_configuration=self.measurement_configuration,
            **self._reference_snapshot_context(),
        )
        self.reference_session.apply(snapshot, self._reference_context_key())
        self._record_support(
            SupportEventCategory.OPERATOR,
            "reference.manual_admin_applied",
            admin_mode=True,
            reference_snapshot_id=snapshot.snapshot_id,
            reference_method=snapshot.method,
            reference_state=self.reference_session.state,
            reference_established_at=snapshot.established_at,
            wavelength_mode=snapshot.wavelength_mode,
            opm_wavelengths_nm=list(snapshot.opm_wavelengths_nm),
            source_wavelengths_nm=list(snapshot.source_wavelengths_nm),
            measurement_classification=snapshot.measurement_classification,
            references_by_wavelength=snapshot.as_dict().get(
                "references_by_wavelength"
            ),
            status="success",
        )
        self._update_hardware_readiness_controls()
        self.statusBar().showMessage("Admin manual reference applied.", 5000)

    def invalidate_reference(self, reason, *, clear_all=False):
        """Invalidate session authorization without changing run history."""
        self.reference_session.invalidate(reason, clear_all=clear_all)
        self._record_support(
            SupportEventCategory.MEASUREMENT,
            "reference.invalidated",
            reference_state=self.reference_session.state,
            reference_invalidation_reason=str(reason),
            reference_session_cleared=bool(clear_all),
            status="invalidated",
        )
        if hasattr(self, "reference_status_label"):
            self._refresh_reference_controls()

    def _profile_for_current_run(self):
        """Resolve the run snapshot or the current model/mode profile."""
        if self.run_data is not None and self._loaded_run_profile_unavailable:
            return None
        if self.run_data is not None and self.run_data.criteria_snapshot:
            try:
                return LimitProfile.from_mapping(self.run_data.criteria_snapshot)
            except (ValueError, TypeError, KeyError):
                pass
        if self.run_data is not None:
            model = normalize_switch_model(
                self.run_data.criteria_snapshot.get("model", "")
                if self.run_data.criteria_snapshot
                else self._connected_switch_model()
            )
            mode = self.run_data.wavelength_mode
            profile = self.limit_profiles.get(profile_key(model, mode))
            if profile is not None:
                return profile
            # Unsnapshotted legacy callers still use the former warning limit.
            return legacy_limit_profile(self.limit_spin.value())
        return self.active_limit_profile

    def _set_active_limit_profile(self, profile):
        self.active_limit_profile = profile
        display_warning = (
            "not applicable" if not profile.warning_enabled
            else "%.4f dB" % profile.warning_above_db
        )
        self.criteria_profile_label.setText(
            "%s r%s\nToo-good < %.4f dB; warning > %s; fail > %.4f dB"
            % (
                profile.profile_name,
                profile.revision,
                profile.too_good_below_db,
                display_warning,
                profile.fail_above_db,
            )
        )
        # Retain the old widget value as a compatibility view for old callers.
        compatibility_limit = (
            profile.warning_above_db
            if profile.warning_enabled and profile.warning_above_db is not None
            else profile.fail_above_db
        )
        self.limit_spin.blockSignals(True)
        self.limit_spin.setValue(compatibility_limit)
        self.limit_spin.blockSignals(False)

    def _set_limits_unavailable(self, reason):
        """Clear stale criteria after a loaded run fails profile resolution."""
        self.active_limit_profile = None
        self._loaded_run_profile_unavailable = True
        self._loaded_run_profile_reason = str(reason or "Unknown criteria error")
        if hasattr(self, "criteria_profile_label"):
            self.criteria_profile_label.setText(
                "Limits unavailable: %s" % self._loaded_run_profile_reason
            )
        self.statusBar().showMessage(
            "Loaded run; limits unavailable: %s" % self._loaded_run_profile_reason,
            10000,
        )

    def toggle_admin_mode(self):
        """Enter or leave the session-only administrator mode."""
        if self.admin_session.is_active:
            self.admin_session.exit()
            self.admin_mode_action.setText("Admin Mode...")
            self.admin_mode_action.setChecked(False)
            self.admin_mode_indicator.setText("")
            self.admin_config_action.setEnabled(False)
            self.timing_profiles_action.setEnabled(False)
            self._refresh_admin_branding()
            self.statusBar().showMessage("Admin mode disabled.")
            self._record_support(
                SupportEventCategory.OPERATOR,
                "admin.mode_exited",
                admin_mode=False,
                status="success",
            )
            self._refresh_reference_controls()
            self._refresh_void_run_control()
            return
        dialog = AdminPasswordDialog(self)
        if dialog.exec_() != QDialog.Accepted:
            return
        if not self.admin_session.authenticate(dialog.password):
            QMessageBox.warning(self, "Admin Mode", "The admin password was not accepted.")
            self._record_support(
                SupportEventCategory.OPERATOR,
                "admin.mode_activation_failed",
                admin_mode=False,
                status="failed",
            )
            return
        self.admin_mode_action.setText("Exit Admin Mode")
        self.admin_mode_action.setChecked(True)
        self.admin_mode_indicator.setText("ADMIN MODE")
        self.admin_config_action.setEnabled(True)
        self.timing_profiles_action.setEnabled(True)
        self._refresh_admin_branding()
        self.statusBar().showMessage("ADMIN MODE active for this session.")
        self._record_support(
            SupportEventCategory.OPERATOR,
            "admin.mode_activated",
            admin_mode=True,
            status="success",
        )
        self._refresh_reference_controls()
        self._refresh_void_run_control()

    def _refresh_admin_branding(self):
        """Show the white-eyes Lulu variant only during Admin Mode."""
        filename = (
            ADMIN_BRANDING_ASSET
            if self.admin_session.is_active
            else NORMAL_BRANDING_ASSET
        )
        asset_path = bundled_asset_path(filename)
        if asset_path is None and self.admin_session.is_active:
            asset_path = bundled_asset_path(NORMAL_BRANDING_ASSET)
        if asset_path is None:
            if hasattr(self, "logo_label"):
                self.logo_label.hide()
            return

        icon = QIcon(str(asset_path))
        self.setWindowIcon(icon)
        application = QApplication.instance()
        if application is not None:
            application.setWindowIcon(icon)
        if hasattr(self, "logo_label"):
            logo = QPixmap(str(asset_path))
            self.logo_label.setPixmap(
                logo.scaled(132, 52, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            )
            self.logo_label.show()

    def show_admin_config(self):
        """Open model criteria configuration after admin authentication."""
        if not self.admin_session.is_active:
            return
        self._record_support(
            SupportEventCategory.OPERATOR,
            "admin.config_opened",
            admin_mode=True,
            status="started",
        )
        previous_profiles = dict(self.limit_profiles)
        dialog = AdminConfigDialog(
            self.limit_profiles,
            self.limit_profile_repository,
            self,
            extra_channel_routing_method=self.extra_channel_routing_method,
        )
        if dialog.exec_() != QDialog.Accepted:
            return
        try:
            self.limit_profiles = self.limit_profile_repository.load_profiles()
            self.extra_channel_routing_method = (
                self.limit_profile_repository.load_extra_channel_routing_method()
            )
            self.limit_profile_error = None
        except (OSError, ValueError, TypeError) as error:
            self.limit_profile_error = str(error)
            self._record_support(
                SupportEventCategory.OPERATOR,
                "admin.config_validation_failed",
                admin_mode=True,
                error_type=type(error).__name__,
                error_message=str(error),
                status="failed",
            )
            QMessageBox.warning(self, "Invalid admin config", str(error))
            return
        if self.run_data is None or not self.run_data.criteria_snapshot:
            self._set_active_limit_profile(
                self.limit_profiles.get(
                    profile_key(
                        self._connected_switch_model(),
                        self.measurement_configuration.wavelength_profile.code,
                    )
                )
            )
        self.refresh_analysis()
        self._record_support(
            SupportEventCategory.OPERATOR,
            "admin.config_saved",
            admin_mode=True,
            criteria_profile="OSX-100/OSX-150 SM/MM",
            profiles_updated=len(self.limit_profiles),
            extra_channel_routing_method=(
                self.extra_channel_routing_method.value
            ),
            status="success",
        )
        self.statusBar().showMessage("Admin criteria configuration reloaded.")

    def show_timing_profiles(self):
        """Open the administrator-only production timing profile editor."""
        if self._yield_idle_live(self.show_timing_profiles):
            return
        if not self.admin_session.is_active:
            return
        if self.hardware_run_active:
            QMessageBox.information(
                self,
                "Timing profile locked",
                "Stop the active hardware run before changing timing profiles.",
            )
            return
        self._record_support(
            SupportEventCategory.OPERATOR,
            "admin.timing_profiles_opened",
            admin_mode=True,
            active_profile=self.active_timing_profile_id,
            status="started",
        )
        dialog = TimingProfilesDialog(
            self.timing_profiles,
            self.timing_profile_repository,
            self.active_timing_profile_id,
            self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return
        try:
            self.timing_profiles, self.active_timing_profile_id = (
                self.timing_profile_repository.load()
            )
            self.active_timing_profile = self.timing_profiles[
                self.active_timing_profile_id
            ]
            self.timing_profile_error = None
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.timing_profile_error = str(error)
            self._record_support(
                SupportEventCategory.OPERATOR,
                "admin.timing_profiles_validation_failed",
                admin_mode=True,
                error_type=type(error).__name__,
                error_message=str(error),
                status="failed",
            )
            QMessageBox.warning(self, "Invalid timing profiles", str(error))
            return
        self._record_support(
            SupportEventCategory.OPERATOR,
            "admin.timing_profiles_saved",
            admin_mode=True,
            active_profile=self.active_timing_profile_id,
            **self.active_timing_profile.as_dict(),
            status="success",
        )
        self.statusBar().showMessage(
            "Timing profile '%s' is active for future runs."
            % self.active_timing_profile.name
        )

    def _database_health_state_changed(self, snapshot):
        """Render one main-thread health snapshot without opening a connection."""

        if hasattr(self, "database_status_indicator"):
            self.database_status_indicator.set_snapshot(snapshot)

    def _request_database_health_check(self):
        """Queue an operator-requested probe without blocking the GUI thread."""

        self.database_health_monitor.request_check("manual")

    def _database_preflight_observed(self, result):
        """Let a real readiness check update the advisory health indicator."""

        self.database_health_monitor.report_operation_result(result)

    def _database_operation_succeeded(self):
        """Let a completed SQL workflow refresh the advisory health indicator."""

        self.database_health_monitor.report_operation_ready()

    def toggle_dark_mode(self, enabled):
        """Apply and persist the operator's light/dark appearance choice."""
        self.dark_mode_enabled = bool(enabled)
        if hasattr(self, "dark_mode_action"):
            self.dark_mode_action.setChecked(self.dark_mode_enabled)
        self.settings.setValue("dark_mode", self.dark_mode_enabled)
        self.setStyleSheet(self._theme_stylesheet(self.dark_mode_enabled))
        if hasattr(self, "database_status_indicator"):
            self.database_status_indicator.apply_theme(self.dark_mode_enabled)
        self._refresh_reading_status_color()
        self.statusBar().showMessage(
            "Dark mode enabled." if self.dark_mode_enabled else "Light mode enabled."
        )

    def _apply_run_mode_controls(self):
        """Update button and shortcut labels for the current session mode."""
        if hasattr(self, "live_write_mode_action"):
            self.live_write_mode_action.setChecked(self.live_write_mode_enabled)
        if hasattr(self, "continue_hardware_button"):
            title = "Live Reading" if self.live_write_mode_enabled else "Read IL"
            self.continue_hardware_button.title_label.setText(title)
            self.continue_hardware_button.setAccessibleName(title)
            self.continue_hardware_button.setToolTip(
                "Start continuous IL updates for the current channel; "
                "updates begin automatically when the channel is routed. "
                "Use Write IL when the reading is ready."
                if self.live_write_mode_enabled
                else "Read both wavelengths for the current channel."
            )
        if hasattr(self, "write_shortcut") and self.write_shortcut is not None:
            self.write_shortcut.setEnabled(True)

    def toggle_live_write_mode(self, enabled):
        """Enable continuous IL updates until the operator writes a reading."""
        enabled = bool(enabled)
        if self.hardware_run_active:
            self.live_write_mode_action.setChecked(self.live_write_mode_enabled)
            self.statusBar().showMessage(
                "Live Write Mode cannot be changed during an active hardware run."
            )
            return
        if enabled:
            confirmation = QMessageBox.question(
                self,
                "Enable Live Write Mode?",
                "After each channel is routed, the ILM will automatically keep "
                "updating the displayed values. Nothing will be saved until "
                "you press Write IL.\n\n"
                "Live Write Mode will turn off when Light Workbench closes.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if confirmation != QMessageBox.Yes:
                self.live_write_mode_action.setChecked(False)
                return
        self.live_write_mode_enabled = enabled
        self._apply_run_mode_controls()
        self.statusBar().showMessage(
            "Live Write Mode enabled: live readings start automatically; write when ready."
            if enabled
            else "Live Write Mode disabled: Read IL and Write IL are separate steps."
        )

    def open_csv(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open insertion-loss CSV",
            str(DEFAULT_RUN_ROOT),
            "CSV files (*.csv);;All files (*.*)",
        )
        if path:
            self.load_path(Path(path))

    def clear_workspace(self, *, confirm=True):
        """Return run-specific UI state to startup defaults without side effects.

        This is deliberately an unload operation, not a persistence operation.
        Connected hardware, the database-health monitor, application settings,
        wavelength mode, and the session reference bank remain untouched.
        """

        if self._pending_timing_finish is not None:
            QMessageBox.warning(self, "Timing save pending", "Use Retry Timing Save before clearing this run.")
            return False
        reference_active = (
            self.reference_controller.thread is not None
            or self.reference_controller.worker is not None
        )
        persistence_active = bool(
            self._database_write_request_in_flight
            or self.database_pending_measurement is not None
        )
        if self.hardware_run_active or reference_active or persistence_active:
            QMessageBox.information(
                self,
                "Workspace is busy",
                "Stop the active run, reference calculation, or database write "
                "before clearing the workspace.",
            )
            return False

        if confirm:
            choice = QMessageBox.question(
                self,
                "Clear workspace?",
                "Clear the loaded run, setup fields, readings, analysis, and "
                "table from this window?\n\n"
                "Saved database and CSV data will not be deleted. Connected "
                "hardware and the current session reference will be retained.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if choice != QMessageBox.Yes:
                return False

        unloaded_run_id = (
            self.database_run_context.run.run_id
            if self.database_run_context is not None
            else None
        )
        self._invalidate_idle_live()
        # Cancel any delayed Start Run queued behind band detection.
        self._cancel_pending_band_start()
        self._band_issue = None
        self._active_part_lookup_request = None
        self.current_run_workflow = None
        self._post_run_recommendation_prompt_workflow_id = None
        self._post_run_recommendation_prompted = False
        self._last_run_status_key = None
        self._active_planned_channels = None
        self._active_extra_only = False
        self._run_terminal_status = None
        self._run_completion_reason = ""
        self._run_completed_at_utc = ""
        self._loaded_run_profile_unavailable = False
        self._loaded_run_profile_reason = ""
        self.active_run_reference_snapshot = None

        self.database_run_context = None
        self.database_pending_measurement = None
        self.hardware_pending_token = None
        self._last_measurement_acknowledgement = None
        self._database_persistence_payload = None
        self._database_write_request_in_flight = False
        self._database_persistence_waiting_for_ack = False

        self.run_data = None
        self.run_recorder = None
        self.unit_directory = None
        self.unit_record = {}
        self.replacement_analysis = None
        self.replacement_analysis_history = ()
        self.replacement_analysis_stale = False
        self.replacement_history = []
        self.completed_replacements = []
        self.designated_spares = []
        self.switch_test_timer = None
        self.displayed_records = []
        self.comparison_run_data = None
        self.comparison_run_number = None
        self.demo_measurement = None
        self.hardware_session = HardwareRunSession()

        self.hardware_channel_mode.setCurrentText(
            ChannelMode.FULL_CONFIGURED_PASS.value
        )
        self.hardware_single_channel.setValue(1)
        self.hardware_channel_ranges.clear()
        self.manual_channel_order_checkbox.setChecked(False)
        self.hardware_main_board_serial.clear()
        self.hardware_switch_serial.clear()
        self.hardware_part_number.setCurrentIndex(-1)
        self.hardware_operating_band.setCurrentText("O band")
        self.hardware_tested_by.clear()
        self._station_session_default = None
        self._set_station_number(None, editable=True)
        self._refresh_operator_session_display()
        self.hardware_run_number.setValue(1)
        self._set_run_purpose("production", editable=True)
        self._refresh_band_controls()
        self.update_channel_mode_controls(self.hardware_channel_mode.currentIndex())
        self._refresh_front_panel_channel_count_label()

        self.comparison_run_combo.blockSignals(True)
        try:
            self.comparison_run_combo.clear()
            self.comparison_run_combo.addItem("No comparison", None)
            self.comparison_run_combo.setEnabled(False)
        finally:
            self.comparison_run_combo.blockSignals(False)
        self.reading_filter.blockSignals(True)
        try:
            self.reading_filter.setCurrentIndex(FILTER_ALL)
        finally:
            self.reading_filter.blockSignals(False)

        wavelengths = self.measurement_configuration.opm_wavelengths_nm
        self.table.clearContents()
        self.table.setRowCount(0)
        self.reading_table_presenter.reset()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(
            [
                "Channel",
                "%d nm IL (dB)" % wavelengths[0],
                "%d nm IL (dB)" % wavelengths[1],
                "Status",
            ]
        )
        self.file_label.setText("No run loaded")
        for label in self.metadata_labels.values():
            label.setText("-")
        for label in self.metric_labels.values():
            label.setText("-")
        self.completion_status_label.setText("Run: Not started")
        self.result_status_label.setText("Result: Not evaluated")
        self.run_purpose_status_label.setText("Purpose: Production")
        for label in (
            self.completion_status_label,
            self.result_status_label,
            self.run_purpose_status_label,
        ):
            label.setToolTip("No run is loaded.")
            label.setStyleSheet("")

        self.clear_current_reading()
        self.hardware_live_indicator.setVisible(False)
        self.demo_channel_label.setText("No hardware run active")
        self._finish_extra_port_ui()
        self.stop_hardware_button.setEnabled(False)
        self.continue_hardware_button.setEnabled(False)
        self.write_hardware_button.setEnabled(False)
        self.change_hardware_channel_button.setEnabled(False)
        self.retest_button.setEnabled(False)
        self.replacement_summary_label.setText("Not run")
        self.completed_replacements_label.setText(
            "No completed replacements recorded"
        )
        self.replacement_analysis_button.setEnabled(False)
        self.replacement_analysis_history_button.setEnabled(False)
        self.record_replacements_button.setEnabled(False)
        self.start_verification_run_button.setEnabled(False)
        self.copy_replacement_notes_button.setEnabled(False)
        self.view_history_button.setEnabled(False)
        self.void_run_button.setEnabled(False)
        self.refresh_coc_controls()
        self._refresh_wavelength_mode_ui()
        self.set_open_csv_available(True)
        self._update_hardware_readiness_controls()

        self._record_support(
            SupportEventCategory.OPERATOR,
            "workspace.cleared",
            run_id=unloaded_run_id,
            details=(
                "Run-specific UI state cleared; hardware connections and session "
                "reference retained."
            ),
            status="success",
        )
        self.statusBar().showMessage(
            "Workspace cleared. Hardware connections and reference retained.",
            7000,
        )
        return True

    def open_data_output_folder(self):
        """Open the directory containing saved measurement-run folders."""
        try:
            DEFAULT_RUN_ROOT.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            QMessageBox.warning(
                self,
                "Data Output Folder",
                "Could not create or access the data output folder:\n%s" % error,
            )
            return

        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(DEFAULT_RUN_ROOT))):
            QMessageBox.warning(
                self,
                "Data Output Folder",
                "Could not open the data output folder in File Explorer.",
            )

    def _migrate_legacy_settings(self):
        """Preserve preferences saved by the former application branding."""
        legacy = QSettings("Santec", "ILMTester")
        for key in (
            "coc_template_path",
            "continue_key",
            "write_key",
        ):
            if self.settings.value(key, None) is None:
                value = legacy.value(key, None)
                if value is not None:
                    self.settings.setValue(key, value)

    def show_dependency_check(self):
        """Show non-destructive environment and hardware diagnostics."""
        dialog = DependencyCheckDialog(collect_dependency_report(), self)
        dialog.exec_()

    def choose_switch_visa_address(self):
        """Save an optional direct VISA address for the next switch connection."""
        address, accepted = QInputDialog.getText(
            self,
            "Switch VISA Address",
            "Optional manual VISA address for a Santec OSX-100/OSX-150. Leave blank to try "
            "the last working address and then automatic USB discovery. Changes "
            "apply to the next switch connection:",
            text=self.switch_visa_address,
        )
        if not accepted:
            return
        self.switch_visa_address = address.strip()
        self.settings.setValue("switch_visa_address", self.switch_visa_address)
        self.statusBar().showMessage(
            "Switch VISA address saved for the next connection."
            if self.switch_visa_address
            else "Switch VISA address cleared; automatic discovery will be used.",
            5000,
        )

    def show_about(self):
        """Show the current Light Workbench version and capabilities."""
        AboutDialog(self).exec_()

    def show_il_instructions(self):
        """Open the bundled IL operator guide in the system web browser."""
        guide_roots = [Path(__file__).resolve().parent]
        if getattr(sys, "_MEIPASS", None):
            guide_roots.insert(0, Path(sys._MEIPASS))
        guide_path = next(
            (
                root_path / "ILM_READING_GUIDE.html"
                for root_path in guide_roots
                if (root_path / "ILM_READING_GUIDE.html").is_file()
            ),
            None,
        )
        if guide_path is None:
            QMessageBox.warning(
                self,
                "IL Instructions",
                "The IL instruction guide could not be found.",
            )
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(guide_path))):
            QMessageBox.warning(
                self,
                "IL Instructions",
                "Could not open the IL instruction guide in a web browser.",
            )

    def show_red_light_test(self):
        """Open the red-light test setup without connecting automatically."""
        if self.hardware_run_active:
            QMessageBox.warning(
                self,
                "Hardware run active",
                "Stop the current hardware run before opening a Red Light Test.",
            )
            return
        owner_token = object()
        workflow = self._new_workflow("red_light_test")
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "tool.red_light_opened",
            workflow_id=workflow.workflow_id if workflow else "",
            workflow_type="red_light_test",
            status="opened",
        )
        RedLightTestDialog(
            self,
            switch_factory=lambda: self._switch_proxy_for_workflow(
                owner_token,
                "Red Light Test",
                workflow,
                connect_if_needed=True,
            ),
        ).exec_()
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "tool.red_light_closed",
            workflow_id=workflow.workflow_id if workflow else "",
            workflow_type="red_light_test",
            status="closed",
        )

    def show_live_il_reading(self):
        """Open the meter-only live IL reader without touching run data."""
        if self._yield_idle_live(self.show_live_il_reading):
            return
        if self.hardware_run_active:
            QMessageBox.warning(
                self,
                "Hardware run active",
                "Stop the current hardware run before starting a Live IL Reading.",
            )
            return
        owner_token = object()
        workflow = self._new_workflow("live_il")
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "tool.live_il_opened",
            workflow_id=workflow.workflow_id if workflow else "",
            workflow_type="live_il",
            status="opened",
        )
        dialog = LiveILReadingDialog(
            self,
            reference_1310=self.reference_1310_spin.value(),
            reference_1550=self.reference_1550_spin.value(),
            meter_factory=lambda: self._meter_proxy_for_workflow(
                owner_token,
                "Live IL Reading",
                workflow,
                connect_if_needed=True,
            ),
            support_logger=self.support_logger,
            workflow_id=workflow.workflow_id if workflow else "",
            measurement_configuration_value=self.measurement_configuration,
            measurement_timing=self.active_timing_profile,
        )
        self.reference_values_changed.connect(dialog.set_reference_values)
        dialog.references_changed.connect(self.set_reference_values)
        dialog.exec_()
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "tool.live_il_closed",
            workflow_id=workflow.workflow_id if workflow else "",
            workflow_type="live_il",
            status="closed",
        )

    def show_switch_ip(self):
        """Read the connected switch LAN address through the manager."""
        if self._switch_ip_query_operation_id:
            return

        snapshot = self.hardware_connection_manager.snapshot(
            HardwareCapability.OPTICAL_SWITCH
        )
        if snapshot.owner:
            QMessageBox.information(
                self,
                "Optical switch busy",
                "The optical switch is currently in use by %s. Stop or close "
                "that operation before querying its IP address." % snapshot.owner,
            )
            return
        if not snapshot.connected:
            QMessageBox.information(
                self,
                "Optical switch not connected",
                "Connect the optical switch first, then choose Tools > Get IP...",
            )
            return

        operation_id = (
            self.support_logger.new_operation_id("switch-ip")
            if self.support_logger is not None
            else "switch-ip-%s" % uuid.uuid4().hex
        )
        self._switch_ip_query_operation_id = operation_id
        self.get_switch_ip_action.setEnabled(False)
        info = snapshot.device_info
        command = ":SYSTem:COMMunicate:LAN:ADDRess?"
        self._record_support(
            SupportEventCategory.CONNECTION,
            "switch.ip_query_started",
            operation_id=operation_id,
            model=info.model,
            device_serial=info.serial_number,
            resource_address=info.resource_address,
            command=command,
            status="started",
        )
        self.hardware_connection_manager.query_switch_ip(operation_id)

    def _refresh_unit_notes_control(self):
        if hasattr(self, "unit_notes_button"):
            self.unit_notes_button.setEnabled(
                self.database_workflow is not None
                and self.database_run_context is not None
            )

    def _unit_notes_database_ready(self) -> bool:
        """Run the bounded readiness check used before SQL dialogs open."""
        if self.database_workflow is None:
            QMessageBox.information(
                self,
                "Unit Notes",
                "Unit notes require the database, which is not configured "
                "for this application session.",
            )
            return False
        try:
            readiness = self.database_workflow.check_ready()
        except Exception as error:
            QMessageBox.warning(self, "Unit Notes", str(error))
            return False
        self._database_preflight_observed(readiness)
        if not getattr(readiness, "ready", False):
            QMessageBox.warning(
                self,
                "Unit Notes",
                getattr(readiness, "operator_message", "The database is unavailable."),
            )
            return False
        return True

    def show_loaded_unit_notes(self):
        """Open notes for the unit of the loaded database run."""
        context = self.database_run_context
        if context is None or not self._unit_notes_database_ready():
            return
        try:
            unit = self.database_workflow.unit_notes.load(context.unit.unit_id)
        except Exception as error:
            QMessageBox.warning(self, "Unit Notes", str(error))
            return
        self._open_unit_notes_dialog(unit)

    def show_unit_notes_lookup(self):
        """Find an existing database unit by serial; never create one."""
        if not self._unit_notes_database_ready():
            return
        context = self.database_run_context
        default_serial = (
            context.unit.main_board_serial
            if context is not None
            else self._current_hardware_identity().get("Main board serial", "")
        )
        serial, accepted = QInputDialog.getText(
            self, "Unit Notes", "Main board serial:", text=default_serial
        )
        serial = str(serial or "").strip()
        if not accepted or not serial:
            return
        try:
            unit = self.database_workflow.unit_notes.find_unit(serial)
        except Exception as error:
            QMessageBox.warning(self, "Unit Notes", str(error))
            return
        if unit is None:
            QMessageBox.information(
                self,
                "Unit Notes",
                "No database unit has main-board serial %s.\n\n"
                "A unit is created when its first database run starts." % serial,
            )
            return
        self._open_unit_notes_dialog(unit)

    def _open_unit_notes_dialog(self, unit):
        dialog = UnitNotesDialog(
            self.database_workflow.unit_notes,
            unit,
            author=self._operator_initials(),
            admin_active=self.admin_session.is_active,
            parent=self,
        )
        dialog.exec_()
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "unit_notes.dialog_closed",
            unit_serial=unit.main_board_serial,
            # Note text is never logged; only whether a save occurred.
            status="changed" if dialog.loaded_notes != unit.notes else "unchanged",
        )

    def show_database_reports(self):
        """Open read-only SQL reporting after a bounded readiness check."""
        if self.database_workflow is None:
            QMessageBox.information(
                self,
                "Database Reports",
                "Database reporting is not configured for this application session.",
            )
            return
        try:
            readiness = self.database_workflow.check_ready()
        except Exception as error:
            QMessageBox.warning(self, "Database Reports", str(error))
            return
        self._database_preflight_observed(readiness)
        if not getattr(readiness, "ready", False):
            QMessageBox.warning(
                self,
                "Database Reports",
                getattr(readiness, "operator_message", "The database is unavailable."),
            )
            return
        dialog = DatabaseReportsDialog(self.database_workflow.reporting, self)
        dialog.apply_theme(self.dark_mode_enabled)
        dialog.exec_()

    def _switch_ip_query_finished(self, operation_id, address, error):
        """Present one manager-owned IP result on the GUI thread."""
        if operation_id != self._switch_ip_query_operation_id:
            return
        self._switch_ip_query_operation_id = ""
        self.get_switch_ip_action.setEnabled(True)
        snapshot = self.hardware_connection_manager.snapshot(
            HardwareCapability.OPTICAL_SWITCH
        )
        info = snapshot.device_info
        fields = {
            "operation_id": operation_id,
            "model": info.model,
            "device_serial": info.serial_number,
            "resource_address": info.resource_address,
            "command": ":SYSTem:COMMunicate:LAN:ADDRess?",
        }
        if error is not None:
            if isinstance(error, HardwareNotReadyError):
                message = (
                    "The optical switch is no longer connected. Reconnect it and "
                    "try again."
                )
            elif isinstance(error, HardwareBusyError):
                message = str(error)
            else:
                message = "Could not read the optical switch LAN IP address.\n\n%s" % error
            self._record_support(
                SupportEventCategory.CONNECTION,
                "switch.ip_query_failed",
                level=SupportLogLevel.WARNING,
                error_type=type(error).__name__,
                error_message=str(error),
                status="error",
                **fields,
            )
            QMessageBox.warning(self, "Get IP", message)
            return

        self._record_support(
            SupportEventCategory.CONNECTION,
            "switch.ip_query_completed",
            network_address=address,
            status="success",
            **fields,
        )
        dialog = SwitchIpAddressDialog(
            address,
            model=info.model,
            serial_number=info.serial_number,
            parent=self,
        )
        dialog.copied.connect(
            lambda: self._record_support(
                SupportEventCategory.CONNECTION,
                "switch.ip_query_copied_to_clipboard",
                network_address=address,
                status="success",
                **fields,
            )
        )
        dialog.exec_()

    def show_power_measurement_diagnostics(self):
        """Open the non-recording raw-power diagnostic tool."""
        if self._yield_idle_live(self.show_power_measurement_diagnostics):
            return
        if self.hardware_run_active:
            QMessageBox.warning(
                self,
                "Hardware run active",
                "Stop the current hardware run before starting Power "
                "Measurement Diagnostics.",
            )
            return
        owner_token = object()
        workflow = self._new_workflow("power_diagnostics")
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "tool.power_diagnostics_opened",
            workflow_id=workflow.workflow_id if workflow else "",
            workflow_type="power_diagnostics",
            status="opened",
        )
        dialog = PowerMeasurementDiagnosticsDialog(
            self,
            reference_1310=self.reference_1310_spin.value(),
            reference_1550=self.reference_1550_spin.value(),
            meter_factory=lambda: self._meter_proxy_for_workflow(
                owner_token,
                "Power Measurement Diagnostics",
                workflow,
                connect_if_needed=True,
            ),
            switch_factory=lambda: self._switch_proxy_for_workflow(
                owner_token,
                "Power Measurement Diagnostics",
                workflow,
                connect_if_needed=True,
            ),
            support_logger=self.support_logger,
            workflow_id=workflow.workflow_id if workflow else "",
            measurement_configuration_value=self.measurement_configuration,
            measurement_timing=self.active_timing_profile,
        )
        dialog.references_changed.connect(self.set_reference_values)
        dialog.calculated_references_applied.connect(
            self.apply_diagnostic_calculated_reference
        )
        dialog.exec_()
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "tool.power_diagnostics_closed",
            workflow_id=workflow.workflow_id if workflow else "",
            workflow_type="power_diagnostics",
            status="closed",
        )

    def emit_reference_values(self):
        self.reference_values_changed.emit(
            self.reference_1310_spin.value(), self.reference_1550_spin.value()
        )

    def set_reference_values(self, reference_1310, reference_1550):
        """Apply shared reference values without causing a signal feedback loop."""
        self.reference_1310_spin.blockSignals(True)
        self.reference_1550_spin.blockSignals(True)
        try:
            self.reference_1310_spin.setValue(reference_1310)
            self.reference_1550_spin.setValue(reference_1550)
        finally:
            self.reference_1310_spin.blockSignals(False)
            self.reference_1550_spin.blockSignals(False)
        self.reference_values_changed.emit(
            self.reference_1310_spin.value(), self.reference_1550_spin.value()
        )

    def calculate_reference(self):
        """Calculate references directly, without opening the Live IL window."""
        if self._yield_idle_live(self.calculate_reference):
            return
        if self.hardware_run_active:
            QMessageBox.warning(
                self,
                "Hardware run active",
                "Stop the current hardware run before calculating a reference.",
            )
            return
        if self.reference_thread is not None:
            return
        if not self.hardware_connection_manager.measurement_ready:
            QMessageBox.warning(
                self,
                "Measurement hardware not connected",
                "Connect the measurement hardware before calculating a reference.",
            )
            return
        self.reference_session.begin_calculation(self._reference_context_key())
        self._refresh_reference_controls()
        owner_token = object()
        self.reference_workflow = self._new_workflow("reference_calculation")
        meter = self._meter_proxy_for_workflow(
            owner_token,
            "Reference calculation",
            self.reference_workflow,
            connect_if_needed=False,
        )
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "reference.started",
            workflow_id=(
                self.reference_workflow.workflow_id
                if self.reference_workflow
                else ""
            ),
            workflow_type="reference_calculation",
            status="started",
        )

        progress = QProgressDialog(
            "Calculating reference offset...",
            None,
            0,
            0,
            self,
        )
        progress.setWindowTitle("Calculate Reference")
        progress.setWindowModality(Qt.ApplicationModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.show()
        self.reference_progress = progress
        self.calculate_reference_button.setEnabled(False)

        try:
            self.reference_controller.start(
                lambda meter=meter: meter,
                self.measurement_configuration,
                measurement_timing=self.active_timing_profile,
            )
        except Exception as error:
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "reference.failed",
                level=SupportLogLevel.ERROR,
                workflow_id=(
                    self.reference_workflow.workflow_id
                    if self.reference_workflow
                    else ""
                ),
                error_type=type(error).__name__,
                error_message=str(error),
                status="error",
            )
            self._close_reference_progress()
            self.reference_session.calculation_failed(
                "Reference calculation failed: %s" % error
            )
            if self.reference_session.is_valid:
                self._record_support(
                    SupportEventCategory.MEASUREMENT,
                    "reference.previous_retained",
                    reference_snapshot_id=self.reference_session.snapshot.snapshot_id,
                    status="active",
                )
            self._refresh_reference_controls()
            self._update_hardware_readiness_controls()
            QMessageBox.critical(self, "Reference calculation", str(error))

    def _reference_meter_connected(self, _description):
        """Start the offset measurement after the meter connection succeeds."""
        self.reference_controller.calculate_reference()

    def _reference_calculation_ready(self, reference_1310, reference_1550):
        wavelengths = self.measurement_configuration.opm_wavelengths_nm
        self._record_support(
            SupportEventCategory.MEASUREMENT,
            "reference.completed",
            workflow_id=(
                self.reference_workflow.workflow_id
                if self.reference_workflow
                else ""
            ),
            workflow_type="reference_calculation",
            wavelength_mode=self.measurement_configuration.wavelength_profile.code,
            references_by_wavelength={
                str(wavelengths[0]): reference_1310,
                str(wavelengths[1]): reference_1550,
            },
            source_wavelengths_nm=list(
                self.measurement_configuration.source_wavelengths_nm
            ),
            measurement_classification=(
                self.measurement_configuration.classification.value
            ),
            both_wavelengths_complete=True,
            status="success",
        )
        self.apply_calculated_reference(reference_1310, reference_1550)
        self.statusBar().showMessage(
            "Reference calculated. Measurement hardware remains connected.",
            5000,
        )
        self._finish_reference_calculation()

    def _reference_calculation_failed(self, message):
        if self.reference_worker is None:
            return
        validation_reason = (
            "dark_reference"
            if "below the expected signal level" in str(message)
            else ""
        )
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "reference.failed",
            level=SupportLogLevel.ERROR,
            workflow_id=(
                self.reference_workflow.workflow_id
                if self.reference_workflow
                else ""
            ),
            error_message=message,
            validation_reason=validation_reason,
            **({"threshold_dbm": -40.0} if validation_reason else {}),
            status="error",
        )
        self._finish_reference_calculation()
        self.reference_session.calculation_failed(
            "Reference calculation failed: %s" % message
        )
        if self.reference_session.is_valid:
            self._record_support(
                SupportEventCategory.MEASUREMENT,
                "reference.previous_retained",
                reference_snapshot_id=self.reference_session.snapshot.snapshot_id,
                status="active",
            )
        self._refresh_reference_controls()
        QMessageBox.critical(self, "Reference calculation failed", message)

    def _finish_reference_calculation(self):
        """Stop the temporary meter worker and close its progress popup."""
        self.reference_controller.stop_and_wait()
        self._close_reference_progress()
        self._update_hardware_readiness_controls()

    def _close_reference_progress(self):
        if self.reference_progress is not None:
            self.reference_progress.close()
            self.reference_progress.deleteLater()
            self.reference_progress = None

    def update_channel_mode_controls(self, mode_index):
        """Show only the channel selector used by the selected run mode."""
        mode = self.hardware_channel_mode.currentText().strip()
        single_channel_mode = mode == ChannelMode.SINGLE_CHANNEL.value
        channel_ranges_mode = mode == ChannelMode.SPECIFIC_CHANNELS.value
        full_pass_mode = mode == ChannelMode.FULL_CONFIGURED_PASS.value
        extra_only_mode = mode == ChannelMode.EXTRA_CHANNELS_ONLY.value
        self.hardware_channel_label.setVisible(single_channel_mode)
        self.hardware_single_channel.setVisible(single_channel_mode)
        self.hardware_channel_ranges_label.setVisible(channel_ranges_mode)
        self.hardware_channel_ranges.setVisible(channel_ranges_mode)
        self.manual_channel_order_checkbox.setVisible(full_pass_mode)
        self.channel_mode_context.setVisible(full_pass_mode or single_channel_mode)
        self.extra_channel_routing_label.setVisible(extra_only_mode)
        if extra_only_mode:
            self._refresh_extra_channel_routing_hint()

    def _is_extra_only_channel_mode(self, value=None):
        """Recognize the UI and persisted forms of the extra-only mode."""
        if value is None:
            value = self.hardware_channel_mode.currentText()
        return str(value or "").strip() in {
            ChannelMode.EXTRA_CHANNELS_ONLY.value,
            "extra_channels_only",
        }

    def _loaded_run_is_extra_only(self):
        if self.database_run_context is not None:
            value = self.database_run_context.run.measurement_hardware.get(
                "channel_mode", ""
            )
            return self._is_extra_only_channel_mode(value)
        if self.run_data is not None:
            return self._is_extra_only_channel_mode(
                self.run_data.metadata.get("Channel mode")
            )
        return False

    def _refresh_extra_channel_routing_hint(self):
        if not hasattr(self, "extra_channel_routing_label"):
            return
        method = self.extra_channel_routing_method
        if self._loaded_run_is_extra_only():
            method = self._extra_channel_routing_method_for_run("continue")
        method_label = (
            "SCPI mapped channels"
            if method is ExtraChannelRoutingMethod.SCPI_MAPPED
            else "CLI tunnel probing"
        )
        self.extra_channel_routing_label.setText(
            "Extra-only run: %s. Testing starts after the part-number front-panel "
            "channel count."
            % method_label
        )
        self.extra_channel_routing_label.setToolTip(
            "The routing method is controlled by Admin Config for a new run and "
            "is restored from the run metadata when continuing an existing "
            "extra-only run. OSX-150 only."
        )

    def _part_lookup_model(self) -> str | None:
        """Use the displayed unit's identity, never a fake OSX-150 fallback."""
        models = set()
        if self.run_data is not None:
            metadata = self.run_data.metadata
            criteria = self.run_data.criteria_snapshot or {}
            candidates = [criteria.get("model")]
            candidates.extend(
                metadata.get(key)
                for key in ("Switch model", "Unit model", "Model")
            )
            part_number = metadata.get("Part number", "")
        else:
            candidates = []
            part_number = self.hardware_part_number.currentText()
            serial = self.coc_exporter.normalise_serial(
                self.hardware_main_board_serial.text()
            )
            state = self._device_connection_states.get(DeviceCategory.OPTICAL_SWITCH)
            if (
                state in {ConnectionState.CONNECTED, ConnectionState.IN_USE}
                and serial.casefold() == self._connected_switch_serial.casefold()
            ):
                candidates.append(self._connected_switch_lookup_model)
        for candidate in candidates:
            model = normalize_switch_model(candidate)
            if model in {"OSX-100", "OSX-150"}:
                models.add(model)
        try:
            models.add(parse_osx_part_number(part_number).model)
        except ValueError:
            pass
        if len(models) > 1:
            raise ValueError(
                "The unit's saved/detected model and part number disagree. "
                "Confirm the unit identity before looking up its part number."
            )
        return next(iter(models), None)

    def show_unit_folder_lookup(self):
        """Prefill connected identity only; allow independent manual searches."""
        state = self._device_connection_states.get(DeviceCategory.OPTICAL_SWITCH)
        connected = state in {ConnectionState.CONNECTED, ConnectionState.IN_USE}
        dialog = UnitFolderLookupDialog(
            self.coc_exporter.find_unit_folders,
            connected_serial=self._connected_switch_serial if connected else "",
            connected_model=self._connected_switch_lookup_model if connected else None,
            parent=self,
        )
        dialog.exec_()

    def open_part_lookup_folder(self):
        """Open the model's lookup directory, or the shared parent if unknown."""
        try:
            roots = self.coc_exporter.part_lookup_roots(
                self._part_lookup_model(), DEFAULT_PART_LOOKUP_PARENT
            )
        except ValueError as error:
            QMessageBox.warning(self, "Part Number Lookup Folder", str(error))
            return
        lookup_root = roots[0] if len(roots) == 1 else Path(DEFAULT_PART_LOOKUP_PARENT)
        if not lookup_root.is_dir():
            QMessageBox.warning(
                self,
                "Part Number Lookup Folder",
                "The designated part-number lookup folder is not available:\n%s"
                % lookup_root,
            )
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(lookup_root))):
            QMessageBox.warning(
                self,
                "Part Number Lookup Folder",
                "Could not open the designated folder in File Explorer:\n%s"
                % lookup_root,
            )
            return
        self.statusBar().showMessage(
            "Opened part-number lookup folder: %s" % lookup_root
        )

    def choose_coc_template(self):
        model = "OSX-150"
        mode = "SM"
        if self.run_data is not None:
            model = normalize_switch_model(
                str((self.run_data.criteria_snapshot or {}).get("model") or model)
            )
            mode = self.run_data.wavelength_mode
        current = self.coc_template_path(45, model, mode)
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select XLSX COC template",
            str(current.parent),
            "Excel workbooks (*.xlsx)",
        )
        if selected:
            try:
                profile = self.coc_exporter.inspect_template_profile(selected)
            except (OSError, RuntimeError, ValueError) as error:
                QMessageBox.warning(self, "Invalid COC template", str(error))
                return
            self.settings.setValue(
                self._coc_template_setting_key(
                    profile.model, profile.wavelength_mode, profile.capacity
                ),
                selected,
            )
            self.statusBar().showMessage(
                "%s %s %d-channel COC template selected: %s"
                % (profile.model, profile.wavelength_mode, profile.capacity, selected)
            )

    def lookup_part_number(self):
        serial = self.hardware_main_board_serial.text().strip()
        self._active_part_lookup_request = None
        self._record_support(
            SupportEventCategory.OPERATOR,
            "metadata.part_lookup_started",
            unit_serial=self.coc_exporter.normalise_serial(serial),
            lookup_mode="manual",
            status="started",
        )
        try:
            part_number = self.coc_exporter.find_part_number(
                serial,
                switch_model=self._part_lookup_model(),
                lookup_parent=DEFAULT_PART_LOOKUP_PARENT,
            )
        except (OSError, LookupError, ValueError) as error:
            self._record_support(
                SupportEventCategory.OPERATOR,
                "metadata.part_lookup_failed",
                level=SupportLogLevel.WARNING,
                unit_serial=self.coc_exporter.normalise_serial(serial),
                lookup_mode="manual",
                reason=classify_part_lookup_error(error),
                error_type=type(error).__name__,
                error_message=str(error),
                status="error",
            )
            QMessageBox.warning(self, "Part number lookup", str(error))
            return

        self._apply_part_number_result(part_number, update_run_data=True)
        normalized_serial = self.coc_exporter.normalise_serial(serial)
        self._record_support(
            SupportEventCategory.OPERATOR,
            "metadata.part_lookup_succeeded",
            unit_serial=normalized_serial,
            part_number=part_number,
            lookup_mode="manual",
            status="success",
        )
        self.statusBar().showMessage(
            "Part number found for Main Board serial %s."
            % normalized_serial
        )

    def _apply_part_number_result(self, part_number, *, update_run_data):
        """Apply a completed lookup on the UI thread."""
        self.hardware_part_number.setCurrentText(part_number)
        self.metadata_labels["Part number"].setText(part_number)
        if update_run_data and self.run_data is not None:
            self.run_data.metadata["Part number"] = part_number

    @staticmethod
    def _coc_template_setting_key(model, wavelength_mode, capacity):
        """Return the settings key for one complete COC template profile."""
        normalized_model = normalize_switch_model(model) or "UNKNOWN"
        normalized_mode = str(wavelength_mode or "SM").strip().upper()
        return "coc_template_%s_%s_%d_path" % (
            normalized_model.lower().replace("-", "_"),
            normalized_mode,
            int(capacity),
        )

    def coc_template_path(
        self, front_panel_channel_count=45, switch_model="OSX-150", wavelength_mode="SM", report_wavelengths_nm=None
    ):
        """Resolve the validated template for a model, mode, and capacity."""
        model = normalize_switch_model(switch_model)
        mode = str(wavelength_mode or "SM").strip().upper()
        if report_wavelengths_nm is not None and len(report_wavelengths_nm) == 1:
            filename = self.coc_exporter.template_filename_for_profile(model, mode, front_panel_channel_count, report_wavelengths_nm)
            roots = [Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)), Path(sys.executable).parent] if getattr(sys, "frozen", False) else [Path(__file__).resolve().parent]
            return next((root / "Templates" / filename for root in roots if (root / "Templates" / filename).is_file()), roots[0] / "Templates" / filename)
        capacity = 45 if int(front_panel_channel_count) <= 45 else 48
        configured = self.settings.value(
            self._coc_template_setting_key(model, mode, capacity), ""
        )
        if configured and Path(configured).is_file():
            try:
                profile = self.coc_exporter.inspect_template_profile(configured)
                if (
                    profile.model == model
                    and profile.wavelength_mode == mode
                    and profile.capacity == capacity
                ):
                    return Path(configured)
            except (OSError, RuntimeError, ValueError):
                pass

        # Migrate the former single-template preference only when its actual
        # workbook capacity matches the report being prepared.
        legacy_configured = self.settings.value("coc_template_path", "")
        if model == "OSX-150" and mode == "SM" and legacy_configured and Path(legacy_configured).is_file():
            try:
                legacy_profile = self.coc_exporter.inspect_template_profile(legacy_configured)
            except (OSError, RuntimeError, ValueError):
                legacy_profile = None
            if (
                legacy_profile is not None
                and legacy_profile.model == model
                and legacy_profile.wavelength_mode == mode
                and legacy_profile.capacity == capacity
            ):
                self.settings.setValue(
                    self._coc_template_setting_key(model, mode, capacity),
                    legacy_configured,
                )
                return Path(legacy_configured)

        roots = []
        if getattr(sys, "frozen", False):
            roots.extend(
                [
                    Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)),
                    Path(sys.executable).parent,
                ]
            )
        else:
            roots.append(Path(__file__).resolve().parent)
        filename = self.coc_exporter.template_filename_for_profile(
            model, mode, capacity
        )
        for root in roots:
            candidate = root / "Templates" / filename
            if candidate.is_file():
                return candidate
        return roots[0] / "Templates" / filename

    def _unit_metadata(self, metadata=None):
        """Return only identity fields that belong to the physical unit."""
        metadata = metadata or {}
        return {
            key: str(metadata.get(key) or "").strip()
            for key in ("Main board serial", "Part number")
        }

    def _load_unit_state(self, unit_directory):
        """Load shared replacements and spares for the active unit."""
        self.unit_directory = unit_directory
        if unit_directory is None:
            self.unit_record = {}
            self.replacement_history = []
            self.completed_replacements = []
            self.designated_spares = []
            self.refresh_comparison_runs()
            return
        try:
            self.unit_record = self.unit_repository.load_record(unit_directory)
        except (OSError, ValueError, TypeError, KeyError):
            self.unit_record = {}
        self.replacement_history = list(
            self.unit_record.get("replacement_history", [])
        )
        self.completed_replacements = effective_replacements(self.replacement_history)
        self.designated_spares = list(
            self.unit_record.get("designated_spares", [])
        )
        if self.run_data is not None:
            self.run_data.completed_replacements = list(self.completed_replacements)
        self.refresh_comparison_runs()

    def refresh_comparison_runs(self, *, refresh_table=True):
        """Refresh the optional previous-run selector for the active unit."""
        if not hasattr(self, "comparison_run_combo"):
            return

        selected_path = self.comparison_run_combo.currentData()
        self.comparison_run_combo.blockSignals(True)
        self.comparison_run_combo.clear()
        self.comparison_run_combo.addItem("No comparison", None)

        current_run_number = None
        if self.run_data is not None:
            try:
                current_run_number = int(self.run_data.metadata.get("Run number"))
            except (TypeError, ValueError):
                current_run_number = None

        if self.database_run_context is not None:
            for entry in self.database_run_context.unit_run_index:
                if current_run_number == entry.run_number:
                    continue
                self.comparison_run_combo.addItem(
                    "Run %d" % entry.run_number,
                    "database:%d" % entry.run_id,
                )

        run_entries = [
            item
            for item in self.unit_record.get("runs", [])
            if isinstance(item, dict)
        ]
        if self.unit_directory is not None and self.database_run_context is None:
            def run_sort_key(item):
                try:
                    return int(item.get("run_number", 0))
                except (TypeError, ValueError):
                    return 0

            for run_entry in sorted(run_entries, key=run_sort_key):
                try:
                    run_number = int(run_entry.get("run_number"))
                except (TypeError, ValueError):
                    continue
                if current_run_number == run_number:
                    continue
                directory_name = str(run_entry.get("directory") or "").strip()
                csv_name = str(run_entry.get("csv_file") or "").strip()
                if not directory_name or not csv_name:
                    continue
                csv_path = Path(self.unit_directory) / directory_name / csv_name
                if not csv_path.is_file():
                    continue
                self.comparison_run_combo.addItem(
                    "Run %d" % run_number,
                    str(csv_path),
                )

        self.comparison_run_combo.setEnabled(
            self.comparison_run_combo.count() > 1
        )
        if selected_path:
            selected_index = self.comparison_run_combo.findData(selected_path)
            if selected_index >= 0:
                self.comparison_run_combo.setCurrentIndex(selected_index)
            else:
                self.comparison_run_data = None
                self.comparison_run_number = None
        elif self.comparison_run_data is not None:
            self.comparison_run_data = None
            self.comparison_run_number = None
        self.comparison_run_combo.blockSignals(False)
        if refresh_table:
            self.refresh_table()

    def load_comparison_run(self, _index):
        """Load or clear the read-only comparison run selected by the user."""
        if self._hardware_connection_operation_active:
            return
        selected_path = self.comparison_run_combo.currentData()
        if not selected_path:
            self.comparison_run_data = None
            self.comparison_run_number = None
            self.refresh_table()
            return

        try:
            if str(selected_path).startswith("database:"):
                if self.database_workflow is None:
                    raise ValueError("Database workflow is unavailable")
                context = self.database_workflow.load_run(
                    int(str(selected_path).split(":", 1)[1]),
                    load_source="comparison",
                )
                metadata = self._database_metadata(context)
                comparison_data = RunData(
                    Path("database-run-%d" % context.run.run_id),
                    list(context.snapshot.measurements),
                    metadata,
                    criteria_snapshot=dict(context.run.limit_snapshot),
                    measurement_attempts=list(context.snapshot.measurement_attempts),
                )
            else:
                comparison_data = self.run_repository.load_csv(Path(selected_path))
        except (OSError, ValueError) as error:
            self.comparison_run_combo.blockSignals(True)
            self.comparison_run_combo.setCurrentIndex(0)
            self.comparison_run_combo.blockSignals(False)
            self.comparison_run_data = None
            self.comparison_run_number = None
            QMessageBox.warning(
                self,
                "Could not load comparison run",
                str(error),
            )
            self.refresh_table()
            return

        if self.run_data is not None:
            current_signature = (
                self.run_data.wavelength_mode,
                self.run_data.opm_wavelengths_nm,
                self.run_data.measurements[0].measurement_classification
                if self.run_data.measurements else "native",
                self.run_data.measurements[0].source_wavelengths_nm
                if self.run_data.measurements else (1310, 1550),
            )
            comparison_signature = (
                comparison_data.wavelength_mode,
                comparison_data.opm_wavelengths_nm,
                comparison_data.measurements[0].measurement_classification
                if comparison_data.measurements else "native",
                comparison_data.measurements[0].source_wavelengths_nm
                if comparison_data.measurements else (1310, 1550),
            )
            if comparison_signature != current_signature:
                self.comparison_run_combo.blockSignals(True)
                self.comparison_run_combo.setCurrentIndex(0)
                self.comparison_run_combo.blockSignals(False)
                self.comparison_run_data = None
                self.comparison_run_number = None
                QMessageBox.information(
                    self,
                    "Incompatible comparison run",
                    "Runs can only be compared when wavelength mode, OPM "
                    "wavelengths, source profile, and measurement "
                    "classification match.",
                )
                self.refresh_table()
                return

        self.comparison_run_data = comparison_data
        try:
            self.comparison_run_number = int(
                comparison_data.metadata.get(
                    "Run number",
                    self.comparison_run_combo.currentText().split()[-1],
                )
            )
        except (TypeError, ValueError):
            self.comparison_run_number = None
        self.refresh_table()
        self.statusBar().showMessage(
            "Comparing the current run with %s."
            % self.comparison_run_combo.currentText()
        )

    def persist_unit_record(self):
        """Persist device-level replacements, spares, and the active run index."""
        if self.database_run_context is not None:
            return
        if self.unit_directory is None:
            return
        metadata = (
            self.run_data.metadata
            if self.run_data is not None
            else self._current_hardware_identity()
        )
        run_number = None
        run_directory = None
        switch_serial = metadata.get("Switch serial", "")
        if self.run_data is not None:
            try:
                run_number = int(self.run_data.metadata.get("Run number", 1))
            except (TypeError, ValueError):
                run_number = None
            switch_serial = self.run_data.metadata.get("Switch serial", switch_serial)
            if self.run_recorder is not None:
                run_directory = self.run_recorder.directory
            elif self.run_data.source_path:
                source_path = Path(self.run_data.source_path)
                if (
                    source_path.parent.is_dir()
                    and source_path.parent.parent == Path(self.unit_directory)
                    and source_path.parent.name.startswith("Run-")
                ):
                    run_directory = source_path.parent
        self.unit_repository.save_record(
            self.unit_directory,
            self._unit_metadata(metadata),
            self.completed_replacements,
            self.designated_spares,
            run_number,
            run_directory,
            switch_serial=switch_serial,
            replacement_history=self.replacement_history,
        )
        self.unit_record = self.unit_repository.load_record(self.unit_directory)

    def ensure_unit_state_for_current_fields(self):
        """Create or load the shared unit context when upgrading a legacy run."""
        if self.unit_directory is not None:
            return
        candidate = self.unit_repository.unit_directory_for_metadata(
            DEFAULT_RUN_ROOT,
            self._current_hardware_identity(),
        )
        if (candidate / "unit.json").is_file():
            self._load_unit_state(candidate)
        else:
            self.unit_directory = candidate
            self.unit_record = {}

    def _run_lookup_unit_directory(self, metadata):
        """Choose the active loaded unit before falling back to the default root.

        A loaded unit may be nested under a descriptive folder or moved with
        sample data.  Its persisted identity is used to keep numbered-run
        navigation in that directory while preventing a stale unit context
        from being used after the setup identity changes.
        """
        if self.unit_directory is not None:
            candidate = Path(self.unit_directory)
            try:
                if (candidate / "unit.json").is_file():
                    record = self.unit_repository.load_record(candidate)
                    if self.unit_repository.unit_identity_matches(record, metadata):
                        return candidate
            except (AttributeError, OSError, TypeError, ValueError, KeyError):
                pass
        return self.unit_repository.unit_directory_for_metadata(
            DEFAULT_RUN_ROOT,
            metadata,
        )

    def load_selected_unit_run(self):
        """Load a numbered run for the unit identified in setup fields."""
        if self._hardware_connection_operation_active:
            self.statusBar().showMessage("Wait for hardware connection verification to finish.")
            return
        if self.hardware_run_active:
            self.statusBar().showMessage("Stop the active hardware run first.")
            return
        metadata = self._current_hardware_identity()
        if self.database_workflow is not None:
            ui_load_started = time.perf_counter()
            try:
                context = self.database_workflow.load_for_unit(
                    metadata.get("Main board serial", ""),
                    self.hardware_run_number.value(),
                )
            except DatabaseRunUnavailableError as error:
                self._database_preflight_observed(error.preflight_result)
                QMessageBox.critical(
                    self,
                    "Database unavailable",
                    str(error),
                )
                return
            except (ValueError, OSError, RuntimeError) as error:
                QMessageBox.information(self, "Run not found", str(error))
                return
            ui_stage_timings = self._apply_database_run_context(context)
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "database.run_load_ui_completed",
                operation_id=context.load_operation_id,
                status="success",
                load_source="unit_run_number",
                elapsed_ms=max(0, int((time.perf_counter() - ui_load_started) * 1000)),
                stage_timings_ms=ui_stage_timings,
            )
            self.statusBar().showMessage("Database run loaded.")
            return
        unit_directory = self._run_lookup_unit_directory(metadata)
        run_number = self.hardware_run_number.value()
        csv_path = self.run_repository.find_run_csv_for_number(
            unit_directory,
            run_number,
            metadata.get("Switch serial", ""),
        )
        if csv_path is None:
            available = self.unit_repository.available_run_numbers(unit_directory)
            available_text = ", ".join(str(number) for number in available)
            QMessageBox.information(
                self,
                "Run not found",
                "No Run %d was found for this unit.\n\n"
                "Searched unit folder:\n%s\n\nAvailable runs: %s"
                % (
                    run_number,
                    unit_directory,
                    available_text or "none",
                ),
            )
            return
        self.load_path(csv_path)

    def load_path(self, path: Path):
        if self._hardware_connection_operation_active:
            self.statusBar().showMessage("Wait for hardware connection verification to finish.")
            return
        self._invalidate_idle_live()
        self._cancel_pending_band_start()
        try:
            run_data = self.run_repository.load_csv(path)
        except (OSError, ValueError) as error:
            self._sync_idle_live()
            QMessageBox.critical(self, "Could not open run", str(error))
            return

        self.database_run_context = None
        self._set_run_purpose(
            run_data.metadata.get("run_purpose"),
            editable=False,
        )
        self.database_pending_measurement = None
        self.hardware_pending_token = None
        self._last_measurement_acknowledgement = None
        self._database_persistence_payload = None
        self._database_write_request_in_flight = False
        self._database_persistence_waiting_for_ack = False
        self.run_data = run_data
        self.run_recorder = None
        self._loaded_run_profile_unavailable = False
        self._loaded_run_profile_reason = ""
        self.active_limit_profile = self.limit_profiles.get(
            profile_key("OSX-150", "SM")
        )
        self._active_planned_channels = None
        self._run_completion_reason = ""
        self._run_terminal_status = None
        self._run_completed_at_utc = ""
        # A loaded run has no live switch-capacity observation. Do not reuse
        # the physical count from a previously completed hardware session.
        self.hardware_session.full_pass = False
        self.hardware_session.retest = False
        self.hardware_session.configured_channel_count = None
        try:
            loaded_configuration = configuration_from_metadata(
                run_data.metadata,
                fallback_source_profile=self.ilm_source_profile,
            )
            self._wavelength_mode_selection_method = (
                loaded_configuration.mode_selection_method
            )
            self.ilm_source_profile = loaded_configuration.source_profile
            self.measurement_configuration = loaded_configuration
            self.sm_mode_radio.blockSignals(True)
            self.mm_mode_radio.blockSignals(True)
            try:
                self.sm_mode_radio.setChecked(
                    loaded_configuration.wavelength_profile.code == "SM"
                )
                self.mm_mode_radio.setChecked(
                    loaded_configuration.wavelength_profile.code == "MM"
                )
            finally:
                self.sm_mode_radio.blockSignals(False)
                self.mm_mode_radio.blockSignals(False)
            self._refresh_wavelength_mode_ui()
        except ValueError:
            self._set_wavelength_mode("SM", invalidate=False)
        self._load_unit_state(self.unit_repository.infer_unit_directory(path))
        # File-backed runs retain their legacy/session-local analysis only.
        # Database analysis history is loaded by _apply_database_run_context;
        # never reference database-only context objects from this path.
        self.replacement_analysis_history = ()
        self.replacement_analysis_stale = False
        self.replacement_analysis = run_data.replacement_analysis
        self.switch_test_timer = None
        self.clear_current_reading()
        self.file_label.setText(str(path))
        self.metadata_labels["Source file"].setText(path.name)
        self.hardware_part_number.setCurrentText(
            run_data.metadata.get("Part number", "")
        )
        self.hardware_main_board_serial.setText(
            run_data.metadata.get("Main board serial", "")
        )
        self.hardware_switch_serial.setText(
            run_data.metadata.get(
                "Switch serial",
                run_data.metadata.get("Switch serial (last 5 digits)", ""),
            )
        )
        operating_band = run_data.metadata.get("Operating band", "O band")
        if self.hardware_operating_band.findText(operating_band) < 0:
            operating_band = "O band"
        self.hardware_operating_band.setCurrentText(operating_band)
        self.hardware_tested_by.setText(run_data.metadata.get("Tested by", ""))
        self._set_station_number(
            run_data.metadata.get("Station number"), editable=False
        )
        try:
            self.hardware_run_number.setValue(
                max(1, int(run_data.metadata.get("Run number", 1)))
            )
        except (TypeError, ValueError):
            self.hardware_run_number.setValue(1)
        self.metadata_labels["Part number"].setText(
            run_data.metadata.get("Part number", "Not recorded")
        )
        for key in (
            "Main board serial", "Switch serial", "Operating band", "Tested by",
            "Station number",
        ):
            value = run_data.metadata.get(key)
            if value is None and key == "Switch serial":
                value = run_data.metadata.get("Switch serial (last 5 digits)")
            self.metadata_labels[key].setText(value or "Not recorded")
        self.metadata_labels["Run number"].setText(
            str(self.hardware_run_number.value())
        )
        stored_purpose = run_data.metadata.get("run_purpose")
        self.metadata_labels["Run purpose"].setText(
            run_purpose_label(stored_purpose)
            if stored_purpose
            else "Not recorded"
        )
        loaded_run_id = ""
        payload = {}
        json_path = self.run_repository.find_json_path(path)
        if json_path.is_file():
            try:
                payload = self.run_repository.load_json(json_path)
                loaded_run_id = str(payload.get("run_id") or "")
                saved_run_status = payload.get("run_status", {})
                if isinstance(saved_run_status, dict):
                    run_data.run_status = dict(saved_run_status)
                    self._run_terminal_status = str(
                        saved_run_status.get("completion_status") or ""
                    ) or None
                    self._run_completion_reason = str(
                        saved_run_status.get("completion_reason") or ""
                    )
                    self._run_completed_at_utc = str(
                        saved_run_status.get("completed_at_utc") or ""
                    )
                try:
                    run_data.measurement_attempts = normalise_attempts(
                        payload.get(
                            "measurement_attempts",
                            payload.get("attempts", []),
                        ),
                        run_data.measurements,
                        run_id=str(Path(path).resolve()),
                    )
                except (ValueError, TypeError, KeyError):
                    # An older diagnostic-only ``attempts`` list may not have
                    # complete reading values. Keep the run loadable and
                    # synthesize history from the accepted table below.
                    run_data.measurement_attempts = []
                completed_replacements = payload.get("completed_replacements", [])
                saved_history = payload.get("replacement_history")
                if isinstance(saved_history, list):
                    saved_history = normalise_replacement_history(saved_history)
                else:
                    saved_history = legacy_replacement_history(
                        completed_replacements
                        if isinstance(completed_replacements, list)
                        else []
                    )
                legacy_replacements = effective_replacements(saved_history)
                if self.unit_directory is None and legacy_replacements:
                    self.replacement_history = saved_history
                    self.completed_replacements = legacy_replacements
                    run_data.completed_replacements = list(legacy_replacements)
                switch_test_sessions = payload.get("switch_test_sessions", [])
                run_data.switch_test_sessions = (
                    switch_test_sessions
                    if isinstance(switch_test_sessions, list)
                    else []
                )
                if self.unit_directory is None:
                    self.completed_replacements = run_data.completed_replacements
                physical_ports = {
                    int(item["channel"]): item.get("physical_port")
                    for item in payload.get("measurements", [])
                    if item.get("physical_port") is not None
                }
                references = {
                    int(item["channel"]): item.get("reference")
                    for item in payload.get("measurements", [])
                    if isinstance(item, dict) and item.get("reference")
                }
                if physical_ports or references:
                    run_data.measurements = [
                        MeasurementRecord.from_wavelengths(
                            record.channel,
                            record.losses_by_wavelength,
                            physical_port=physical_ports.get(
                                record.channel, record.physical_port
                            ),
                            reference_snapshot=references.get(
                                record.channel, record.reference_snapshot
                            ),
                            wavelength_mode=record.wavelength_mode,
                            measurement_classification=record.measurement_classification,
                            source_wavelengths_nm=record.source_wavelengths_nm,
                            source_ids=record.source_ids,
                        )
                        for record in run_data.measurements
                    ]
            except (AttributeError, OSError, ValueError, TypeError, KeyError):
                payload = {}
                self.statusBar().showMessage(
                    "Loaded CSV; the companion run.json could not be read."
                )
        profile_resolution = resolve_loaded_run_profile(
            payload.get("criteria"),
            run_data.metadata,
            run_data.wavelength_mode,
            self.limit_profiles,
            criteria_present=(
                "criteria" in payload and payload.get("criteria") is not None
            ),
            legacy_warning_limit=payload.get("warning_limit_db"),
        )
        profile = profile_resolution.profile
        if profile is not None:
            run_data.criteria_snapshot = profile.as_dict()
            run_data.warning_limit = profile.warning_above_db
            self._set_active_limit_profile(profile)
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "run.loaded_criteria_resolved",
                criteria_source=profile_resolution.source,
                switch_model=profile.model,
                wavelength_mode=profile.wavelength_mode,
                criteria_profile=profile.profile_name,
                criteria_revision=profile.revision,
                too_good_limit_db=profile.too_good_below_db,
                fail_limit_db=profile.fail_above_db,
                status="success",
            )
        else:
            run_data.criteria_snapshot = None
            run_data.warning_limit = None
            self._set_limits_unavailable(profile_resolution.reason)
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "run.loaded_criteria_unavailable",
                criteria_source=profile_resolution.source,
                wavelength_mode=run_data.wavelength_mode,
                reason=profile_resolution.reason,
                status="warning",
            )
        if not run_data.measurement_attempts:
            run_data.measurement_attempts = normalise_attempts(
                [],
                run_data.measurements,
                run_id=str(Path(path).resolve()),
            )
        run_data.attempts = [
            attempt.as_dict() for attempt in run_data.measurement_attempts
        ]
        # Historical references remain attached to their saved readings.  They
        # must never replace or invalidate the independent session reference
        # bank used for new acquisition.
        self._sync_reference_context()
        self.run_recorder = self.run_repository.recorder_from_existing(
            path,
            metadata=run_data.metadata,
            limit=self.limit_spin.value(),
            criteria_snapshot=run_data.criteria_snapshot,
            measurement_attempts=run_data.measurement_attempts,
            run_id=loaded_run_id or None,
            replacement_analysis=run_data.replacement_analysis,
            switch_test_sessions=run_data.switch_test_sessions,
            completed_replacements=run_data.completed_replacements,
        )
        run_data.source_path = self.run_recorder.csv_path
        self.switch_test_timer = SwitchTestTimer(
            run_data.metadata,
            run_data.switch_test_sessions,
        )
        self.refresh_analysis()
        self.refresh_replacement_summary()
        self.statusBar().showMessage("Loaded %d measurements." % len(run_data.measurements))

    def start_demo(self):
        channel_count = self.demo_channel_count.value()
        configuration = self.measurement_configuration
        wavelengths = configuration.opm_wavelengths_nm
        readings = []
        reference_1310 = self.reference_1310_spin.value()
        reference_1550 = self.reference_1550_spin.value()
        for channel in range(1, channel_count + 1):
            loss_1310 = 1.25 + (channel % 5) * 0.08
            loss_1550 = 1.05 + (channel % 4) * 0.07
            if channel % 7 == 0:
                loss_1310 += 0.85
            if channel % 9 == 0:
                loss_1550 += 1.1
            readings.append({
                wavelengths[0]: reference_1310 - loss_1310,
                wavelengths[1]: reference_1550 - loss_1550,
            })

        self.demo_meter = SimulatedPowerMeter(readings)
        self.demo_meter.configure_measurement(configuration)
        self.demo_meter.connect()
        self.demo_channel = 1
        self.demo_measurement = None
        self.clear_current_reading(self.demo_channel)
        self._loaded_run_profile_unavailable = False
        self._loaded_run_profile_reason = ""
        self.run_data = RunData(
            Path("Simulation"),
            [],
            {
                "Operating band": "O band",
                "Tested by": self.hardware_tested_by.text().strip(),
                "Station number": "",
                "Mode": "Simulation",
                "Run number": "1",
                "Wavelength mode": configuration.wavelength_profile.code,
                "OPM wavelengths nm": ",".join(str(value) for value in wavelengths),
                "Source wavelengths nm": ",".join(
                    str(value) for value in configuration.source_wavelengths_nm
                ),
                "Source IDs": ",".join(str(value) for value in configuration.source_ids),
                "Source profile": configuration.source_profile.profile_id,
                "Source profile origin": configuration.source_profile.origin,
                "Measurement classification": configuration.classification.value,
            },
        )
        self.run_recorder = self.run_repository.new_recorder(
            metadata={
                "Operating band": "O band",
                "Tested by": self.hardware_tested_by.text().strip(),
                "Station number": "",
                "Mode": "Simulation",
                "Run number": "1",
                "Wavelength mode": configuration.wavelength_profile.code,
                "OPM wavelengths nm": ",".join(str(value) for value in wavelengths),
                "Source wavelengths nm": ",".join(
                    str(value) for value in configuration.source_wavelengths_nm
                ),
                "Source IDs": ",".join(str(value) for value in configuration.source_ids),
                "Source profile": configuration.source_profile.profile_id,
                "Source profile origin": configuration.source_profile.origin,
                "Measurement classification": configuration.classification.value,
            },
            limit=self.limit_spin.value(),
        )
        self.replacement_analysis = None
        self.run_data.replacement_analysis = None
        self.replacement_history = []
        self.completed_replacements = []
        self.designated_spares = []
        self.unit_directory = None
        self.unit_record = {}
        self.refresh_comparison_runs()
        self.run_data.completed_replacements = []
        self.switch_test_timer = None
        self.run_data.source_path = self.run_recorder.csv_path
        self.file_label.setText(str(self.run_recorder.csv_path))
        self.metadata_labels["Main board serial"].setText("SIMULATED")
        self.metadata_labels["Switch serial"].setText("SIMULATED")
        self.metadata_labels["Operating band"].setText("O band")
        self.metadata_labels["Tested by"].setText(
            self.hardware_tested_by.text().strip() or "Not recorded"
        )
        self.hardware_run_number.setValue(1)
        self.metadata_labels["Run number"].setText("1")
        self.metadata_labels["Source file"].setText("Simulation")
        self.demo_channel_label.setText(
            "Channel 1 of %d - ready to measure" % channel_count
        )
        self.measure_demo_button.setEnabled(True)
        self.accept_demo_button.setEnabled(False)
        self.retest_button.setEnabled(False)
        self.refresh_analysis()
        self.refresh_replacement_summary()
        self.statusBar().showMessage("Simulation started. No hardware is connected.")

    def measure_demo(self):
        if self.demo_meter is None or self.demo_channel == 0:
            return
        measurements = self.demo_meter.measure_both_wavelengths()
        wavelengths = self.measurement_configuration.opm_wavelengths_nm
        self.demo_measurement = calculate_insertion_loss(
            {
                wavelengths[0]: self.reference_1310_spin.value(),
                wavelengths[1]: self.reference_1550_spin.value(),
            },
            measurements,
            wavelengths,
        )
        self.set_current_reading_channel(self.demo_channel)
        self.current_loss_1310 = self.demo_measurement[wavelengths[0]]
        self.current_loss_1550 = self.demo_measurement[wavelengths[1]]
        self.refresh_current_reading()
        self.accept_demo_button.setEnabled(True)
        self.demo_channel_label.setText("Channel %d - review reading" % self.demo_channel)

    def accept_demo(self):
        if self.run_data is None or self.demo_measurement is None:
            return
        configuration = self.measurement_configuration
        wavelengths = configuration.opm_wavelengths_nm
        record = MeasurementRecord.from_wavelengths(
            self.demo_channel,
            self.demo_measurement,
            wavelength_mode=configuration.wavelength_profile.code,
            measurement_classification=configuration.classification.value,
            source_wavelengths_nm=configuration.source_wavelengths_nm,
            source_ids=configuration.source_ids,
        )
        self._accept_measurement_record(record)
        if self.demo_channel >= self.demo_channel_count.value():
            self.demo_channel_label.setText("Demo run complete")
            self.measure_demo_button.setEnabled(False)
            self.retest_button.setEnabled(True)
        else:
            self.demo_channel += 1
            self.demo_channel_label.setText(
                "Channel %d of %d - ready to measure"
                % (self.demo_channel, self.demo_channel_count.value())
            )
        self.demo_measurement = None
        self.accept_demo_button.setEnabled(False)
        self.refresh_analysis()
        self.scroll_to_channel(record.channel)

    def retest_selected(self):
        if self.hardware_run_active or self.run_data is None:
            return
        selected_rows = sorted(
            {index.row() for index in self.table.selectionModel().selectedRows()}
        )
        channels = [
            self.displayed_records[row].channel
            for row in selected_rows
            if row < len(self.displayed_records)
        ]
        if not channels:
            QMessageBox.information(
                self,
                "Select channels",
                "Select one or more completed channels in the table first.",
            )
            return

        if (
            self.demo_meter is not None
            and self.run_data.metadata.get("Mode") == "Simulation"
        ):
            self.retest_demo_channels(channels)
            return

        self.start_hardware(channels=channels, retest=True)

    def retest_demo_channels(self, channels):
        for channel in channels:
            self.demo_channel = channel
            self.measure_demo()
            if self.demo_measurement is None:
                return
            configuration = self.measurement_configuration
            record = MeasurementRecord.from_wavelengths(
                channel,
                self.demo_measurement,
                wavelength_mode=configuration.wavelength_profile.code,
                measurement_classification=configuration.classification.value,
                source_wavelengths_nm=configuration.source_wavelengths_nm,
                source_ids=configuration.source_ids,
            )
            self._accept_measurement_record(record, write_context="retest")
            self.demo_measurement = None
        self.refresh_analysis()
        self.retest_button.setEnabled(True)
        self.statusBar().showMessage("Selected simulation channels retested and saved.")

    def choose_hardware_run_mode(self):
        """Ask whether Start Run should continue or replace the loaded run."""
        try:
            loaded_run_number = int(self.run_data.metadata.get("Run number", 1))
        except (AttributeError, TypeError, ValueError):
            loaded_run_number = 1
        selected_run_number = self.hardware_run_number.value()
        if selected_run_number != loaded_run_number:
            choice = QMessageBox.question(
                self,
                "Start another run",
                "Run %d is loaded, but Run %d is selected.\n\n"
                "Start a new Run %d for this unit?"
                % (loaded_run_number, selected_run_number, selected_run_number),
                QMessageBox.Yes | QMessageBox.Cancel,
                QMessageBox.Yes,
            )
            return "new" if choice == QMessageBox.Yes else None
        choice = QMessageBox(self)
        choice.setWindowTitle("Choose run mode")
        choice.setText("A run is already loaded or paused.")
        choice.setInformativeText(
            "Continue editing that run, or start a separate new run?"
        )
        continue_button = choice.addButton(
            "Continue/Edit Current Run",
            QMessageBox.AcceptRole,
        )
        new_button = choice.addButton("Start New Run", QMessageBox.ActionRole)
        cancel_button = choice.addButton(QMessageBox.Cancel)
        choice.setDefaultButton(continue_button)
        choice.exec_()
        clicked_button = choice.clickedButton()
        if clicked_button == continue_button:
            return "continue"
        if clicked_button == new_button:
            return "new"
        if clicked_button == cancel_button:
            return None
        return None

    def _refresh_front_panel_channel_count_label(self, *_args):
        """Display the read-only production count derived from the part number."""
        if not hasattr(self, "front_panel_channel_count_label"):
            return
        part_number = self.hardware_part_number.currentText().strip()
        try:
            count = parse_osx_part_number(part_number).front_panel_channel_count
        except ValueError:
            self.front_panel_channel_count_label.setText(
                "Front-panel channels: Not available"
            )
            return
        self.hardware_single_channel.setMaximum(
            max(
                1,
                count,
                int(self.hardware_configured_channel_count or 0),
            )
        )
        self.front_panel_channel_count_label.setText(
            "Front-panel channels: %d" % count
        )

    def _current_hardware_identity(self):
        """Return the editable identity fields used to name a hardware run."""
        return {
            "Part number": self.hardware_part_number.currentText().strip(),
            "Main board serial": self.hardware_main_board_serial.text().strip(),
            "Switch serial": self.hardware_switch_serial.text().strip(),
            "Operating band": self.hardware_operating_band.currentText().strip(),
            "Tested by": self.hardware_tested_by.text().strip(),
            "Station number": (
                str(self._station_number_value())
                if self._station_number_value() is not None
                else ""
            ),
        }

    @property
    def database_run_active(self):
        return self.database_run_context is not None

    def _database_measurement_hardware_snapshot(
        self,
        preparation,
        front_panel_channel_count=None,
        extra_channel_routing_method=None,
        measurement_timing=None,
    ):
        meter = self.hardware_connection_manager.snapshot(
            HardwareCapability.MEASUREMENT
        ).device_info
        switch = self.hardware_connection_manager.snapshot(
            HardwareCapability.OPTICAL_SWITCH
        ).device_info
        planned = (
            list(self._active_planned_channels)
            if self._active_planned_channels is not None
            else []
        )
        routing_method = ExtraChannelRoutingMethod.parse(
            extra_channel_routing_method or self.extra_channel_routing_method
        )
        return {
            "ilm": {
                "model": meter.model,
                "serial": meter.serial_number,
                "firmware": meter.firmware_version,
            },
            "switch": {
                "model": switch.model,
                "serial": switch.serial_number,
                "firmware": switch.firmware_version,
                "scpi_configured_channel_count": switch.configured_channel_count,
                "band": dict(self._run_band_evidence),
            },
            "channel_mode": (
                "extra_channels_only"
                if preparation.extra_only
                else preparation.plan.mode.value
                if preparation.plan is not None
                else "Retest"
            ),
            "planned_channels": planned,
            "measurement_classification": (
                self.measurement_configuration.classification.value
            ),
            "opm_wavelengths_nm": list(
                self.measurement_configuration.opm_wavelengths_nm
            ),
            "source_wavelengths_nm": list(
                self.measurement_configuration.source_wavelengths_nm
            ),
            "source_ids": list(self.measurement_configuration.source_ids),
            "source_profile": (
                self.measurement_configuration.source_profile.profile_id
            ),
            "source_profile_origin": (
                self.measurement_configuration.source_profile.origin
            ),
            "mode_selection_method": self._wavelength_mode_selection_method,
            "timing_profile": (
                measurement_timing or self.active_timing_profile
            ).as_dict(),
            "extra_channel_routing": {
                "method": routing_method.value,
                "front_panel_channel_count": front_panel_channel_count,
                "scpi_configured_channel_count": switch.configured_channel_count,
            },
        }

    def _measurement_timing_snapshot(self):
        """Return the immutable timing values selected for a new run."""
        return self.active_timing_profile.as_dict()

    def _measurement_timing_for_run(self, run_mode):
        """Resolve the timing snapshot that governs this hardware operation.

        New runs use the administrator's current profile. Continuations and
        retests keep the profile captured by the original run so changing the
        active administrator setting cannot silently change an existing run.
        Legacy runs without a snapshot use the shipped Standard profile.
        """
        if run_mode == "new":
            return self.active_timing_profile

        fallback = self.timing_profiles.get("standard")
        if fallback is None:
            fallback = MeasurementTimingProfile("standard", "Standard").validate()
        snapshot = None
        if self.database_run_context is not None:
            hardware = self.database_run_context.run.measurement_hardware
            if hasattr(hardware, "get"):
                snapshot = hardware.get("timing_profile")
        if snapshot is None and self.run_data is not None:
            snapshot = self.run_data.metadata.get("timing_profile")
        if snapshot is None:
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "timing_profile.snapshot_missing",
                run_mode=run_mode,
                fallback_profile=fallback.profile_id,
                status="warning",
            )
            return fallback
        try:
            return MeasurementTimingProfile.from_dict(snapshot, fallback=fallback)
        except (TypeError, ValueError) as error:
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "timing_profile.snapshot_invalid",
                run_mode=run_mode,
                fallback_profile=fallback.profile_id,
                error_type=type(error).__name__,
                error_message=str(error),
                status="warning",
            )
            return fallback

    def _extra_channel_routing_method_for_run(self, run_mode):
        """Return immutable saved provenance for continuations when available."""
        if run_mode == "new":
            return self.extra_channel_routing_method
        value = None
        if self.database_run_context is not None:
            routing = self.database_run_context.run.measurement_hardware.get(
                "extra_channel_routing", {}
            )
            if hasattr(routing, "get"):
                value = routing.get("method")
        if value is None and self.run_data is not None:
            value = self.run_data.metadata.get("Extra channel routing method")
        if value:
            try:
                return ExtraChannelRoutingMethod.parse(value)
            except ValueError:
                self._record_support(
                    SupportEventCategory.WORKFLOW,
                    "extra_ports.saved_routing_method_invalid",
                    saved_value=str(value),
                    fallback=ExtraChannelRoutingMethod.SCPI_MAPPED.value,
                    status="warning",
                )
        return ExtraChannelRoutingMethod.SCPI_MAPPED

    def _database_metadata(self, context, snapshot=None):
        snapshot = snapshot or context.snapshot
        run = snapshot.run
        hardware = run.measurement_hardware
        routing = hardware.get("extra_channel_routing", {})
        if not hasattr(routing, "get"):
            routing = {}
        metadata = dict(snapshot.metadata)
        metadata.update(
            {
                "Mode": "Real hardware",
                "Main board serial": context.unit.main_board_serial,
                "Switch serial": context.switch.switch_serial,
                "Part number": run.part_number_snapshot
                or context.unit.part_number
                or "",
                "Switch model": context.switch.switch_model,
                "Run number": str(run.run_number),
                "Run purpose": run_purpose_label(run.run_purpose),
                "run_purpose": run.run_purpose,
                "OPM wavelengths nm": ",".join(
                    str(value)
                    for value in hardware.get(
                        "opm_wavelengths_nm",
                        (1310, 1550) if run.wavelength_mode == "SM" else (850, 1300),
                    )
                ),
                "Source wavelengths nm": ",".join(
                    str(value)
                    for value in hardware.get("source_wavelengths_nm", ())
                ),
                "Source IDs": ",".join(
                    str(value) for value in hardware.get("source_ids", ())
                ),
                "Source profile": str(hardware.get("source_profile") or ""),
                "Source profile origin": str(
                    hardware.get("source_profile_origin") or ""
                ),
                "Mode selection method": str(
                    hardware.get("mode_selection_method") or "manual_operator_selection"
                ),
                "Measurement classification": str(
                    hardware.get("measurement_classification") or "native"
                ),
                "Channel mode": str(hardware.get("channel_mode") or ""),
                "Planned channels": ",".join(
                    str(value) for value in hardware.get("planned_channels", ())
                ),
                "Extra channel routing method": str(
                    routing.get("method") or ""
                ),
                "SCPI-configured channels": str(
                    routing.get("scpi_configured_channel_count")
                    or routing.get("configured_channel_count")
                    or ""
                ),
            }
        )
        metadata["Planned channel count"] = str(
            len(hardware.get("planned_channels", ()))
        )
        return metadata

    def _database_coc_source(self, context, snapshot=None):
        snapshot = snapshot or context.snapshot
        run = snapshot.run
        front_panel_count = run.front_panel_channel_count
        eligibility = getattr(context, "multi_switch_eligibility", None)
        logical_measurements = tuple(
            record
            for record in snapshot.measurements
            if (
                front_panel_count is None
                or int(record.channel) <= int(front_panel_count)
            )
            and (eligibility is None or eligibility.allows(run.run_id, record))
        )
        return CocSourceRun(
            run_number=run.run_number,
            source_path=None,
            source_identifier="database-run:%d" % run.run_id,
            measurements=logical_measurements,
            metadata=self._database_metadata(context, snapshot),
            criteria=dict(run.limit_snapshot),
            run_purpose=run.run_purpose,
            run_id=run.run_id,
            assignment_id=run.assignment_id,
            per_channel_hardware=eligibility is not None,
        )

    def _apply_database_run_context(self, context, *, update_setup=True):
        """Publish one committed database snapshot to existing UI consumers."""
        self._invalidate_idle_live()
        if update_setup:
            self._cancel_pending_band_start()
            self._band_issue = None
        publication_started = time.perf_counter()
        ui_stage_timings = {}
        previous_analysis_id = (
            self.database_run_context.replacement_analysis.record.analysis_id
            if self.database_run_context is not None
            and self.database_run_context.replacement_analysis is not None
            else None
        )
        previous_freshness = (
            "stale" if self.replacement_analysis_stale else "current"
        )
        self.database_run_context = context
        self.database_pending_measurement = None
        self.hardware_pending_token = None
        self._last_measurement_acknowledgement = None
        metadata = self._database_metadata(context)
        self.run_data = RunData(
            Path("database-run-%d" % context.run.run_id),
            list(context.snapshot.measurements),
            metadata,
            criteria_snapshot=dict(context.run.limit_snapshot),
            measurement_attempts=list(context.snapshot.measurement_attempts),
        )
        self.run_recorder = None
        self.unit_directory = None
        self.unit_record = {}
        self.replacement_history = []
        replacement_by_id = {
            item.replacement_id: item
            for item in context.routing.replacement_history
        }
        self.completed_replacements = [
            {
                "current_port": item.initial_physical_port,
                "replacement_port": item.effective_physical_port,
                "logical_channel": item.logical_channel,
                "reason": (
                    replacement_by_id[item.latest_replacement_id].reason
                    if item.latest_replacement_id in replacement_by_id
                    else ""
                ),
                "operator": (
                    replacement_by_id[item.latest_replacement_id].replaced_by
                    if item.latest_replacement_id in replacement_by_id
                    else ""
                ),
                "recorded_at_utc": (
                    replacement_by_id[item.latest_replacement_id]
                    .replaced_at_utc.isoformat()
                    if item.latest_replacement_id in replacement_by_id
                    else ""
                ),
                "reason_details": (
                    replacement_by_id[item.latest_replacement_id].notes or ""
                    if item.latest_replacement_id in replacement_by_id
                    else ""
                ),
            }
            for item in context.routing.channel_map
            if item.effective_physical_port != item.initial_physical_port
        ]
        self.designated_spares = list(context.routing.active_spares)
        self.run_data.completed_replacements = list(self.completed_replacements)
        planned = context.run.measurement_hardware.get("planned_channels", ())
        self._active_planned_channels = tuple(int(value) for value in planned) or None
        self._active_extra_only = self._loaded_run_is_extra_only()
        status = context.run.completion_status
        self._run_terminal_status = {
            "complete": COMPLETION_COMPLETE,
            "stopped": COMPLETION_INCOMPLETE,
            "failed": COMPLETION_INTERRUPTED,
        }.get(status, COMPLETION_IN_PROGRESS)
        self._run_completed_at_utc = (
            context.run.run_ended_at_utc.isoformat()
            if context.run.run_ended_at_utc is not None
            else ""
        )
        if update_setup:
            self.hardware_main_board_serial.setText(context.unit.main_board_serial)
            self.hardware_switch_serial.setText(context.switch.switch_serial)
            self.hardware_part_number.setCurrentText(metadata["Part number"])
            self.hardware_operating_band.setCurrentText(context.run.operating_band)
            self.hardware_tested_by.setText(context.run.tested_by)
            self._set_station_number(context.run.station_number, editable=False)
            self.hardware_run_number.setValue(context.run.run_number)
            self._set_wavelength_mode(context.run.wavelength_mode, invalidate=False)
            saved_channel_mode = str(metadata.get("Channel mode") or "")
            if saved_channel_mode in {
                ChannelMode.FULL_CONFIGURED_PASS.value,
                ChannelMode.SINGLE_CHANNEL.value,
                ChannelMode.SPECIFIC_CHANNELS.value,
                ChannelMode.EXTRA_CHANNELS_ONLY.value,
                "extra_channels_only",
            }:
                self.hardware_channel_mode.setCurrentText(
                    ChannelMode.EXTRA_CHANNELS_ONLY.value
                    if saved_channel_mode == "extra_channels_only"
                    else saved_channel_mode
                )
        self._set_run_purpose(context.run.run_purpose, editable=False)
        self.file_label.setText(
            "Database: %s / Run %d"
            % (context.unit.main_board_serial, context.run.run_number)
        )
        self.metadata_labels["Source file"].setText("SQL Server")
        for key in (
            "Part number",
            "Main board serial",
            "Switch serial",
            "Operating band",
            "Tested by",
            "Station number",
            "Run number",
            "Run purpose",
        ):
            self.metadata_labels[key].setText(metadata.get(key) or "Not recorded")
        if context.run.analysis_status == "excluded":
            self.metadata_labels["Analysis status"].setText(
                "Voided - excluded from analysis"
            )
            info = context.run.void_info
            self.metadata_labels["Void details"].setText(
                "%s by %s: %s"
                % (
                    info.voided_at_utc.isoformat() if info else "Unknown time",
                    info.voided_by if info else "Unknown operator",
                    info.reason if info else "No reason recorded",
                )
            )
        else:
            self.metadata_labels["Analysis status"].setText(
                str(context.run.analysis_status).title()
            )
            self.metadata_labels["Void details"].setText("Not voided")
        self.replacement_analysis_history = context.replacement_analysis_history
        self.replacement_analysis_stale = False
        if context.replacement_analysis is not None:
            source_state = (
                context.effective_projection.fingerprint
                if context.effective_projection is not None
                else context.snapshot.measurement_high_watermark_id
            )
            self.replacement_analysis_stale = not context.replacement_analysis.is_current(
                source_state
            )
            self.replacement_analysis = (
                None
                if self.replacement_analysis_stale
                else context.replacement_analysis.to_result_dict()
            )
        else:
            self.replacement_analysis = None
        current_analysis_id = (
            context.replacement_analysis.record.analysis_id
            if context.replacement_analysis is not None
            else None
        )
        current_freshness = (
            "stale"
            if context.replacement_analysis is not None
            and self.replacement_analysis_stale
            else "current"
            if context.replacement_analysis is not None
            else "not_analyzed"
        )
        if (
            current_analysis_id != previous_analysis_id
            or current_freshness != previous_freshness
        ):
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "replacement.analysis_freshness_changed",
                run_id=context.run.run_id,
                analysis_id=current_analysis_id,
                freshness=current_freshness,
                status="updated",
            )
        self.run_data.replacement_analysis = self.replacement_analysis
        self.clear_current_reading()
        ui_stage_timings["context_state_publication"] = max(
            0,
            int((time.perf_counter() - publication_started) * 1000),
        )
        comparison_started = time.perf_counter()
        self.refresh_comparison_runs(refresh_table=False)
        ui_stage_timings["comparison_selector"] = max(
            0,
            int((time.perf_counter() - comparison_started) * 1000),
        )
        self.refresh_analysis(stage_timings=ui_stage_timings)
        self._refresh_void_run_control()
        self._database_operation_succeeded()
        ui_stage_timings["context_publication"] = max(
            0,
            int((time.perf_counter() - publication_started) * 1000),
        )
        return ui_stage_timings

    def _refresh_void_run_control(self):
        if not hasattr(self, "void_run_button"):
            return
        context = self.database_run_context
        enabled = bool(
            context is not None
            and self.admin_session.is_active
            and not self.hardware_run_active
            and context.run.analysis_status != "excluded"
            and not self._database_write_request_in_flight
            and self.database_pending_measurement is None
        )
        self.void_run_button.setEnabled(enabled)

    def void_loaded_database_run(self):
        """Collect an administrator reason and permanently void the loaded run."""
        context = self.database_run_context
        self._refresh_void_run_control()
        if context is None or not self.void_run_button.isEnabled():
            return
        operator = (
            self._operator_initials()
            or context.run.tested_by
            or "Administrator"
        )
        dialog = QDialog(self)
        dialog.setWindowTitle("Void Run from Analysis")
        dialog.setMinimumWidth(560)
        layout = QFormLayout(dialog)
        for label, value in (
            ("Unit serial:", context.unit.main_board_serial),
            ("Switch serial:", context.switch.switch_serial),
            ("Assignment ID:", context.assignment.assignment_id),
            ("Run number:", context.run.run_number),
            ("Completion status:", context.run.completion_status),
            ("Accepted measurements:", len(context.snapshot.measurement_attempts)),
            ("Administrator/operator:", operator),
        ):
            layout.addRow(label, QLabel(str(value)))
        warning = QLabel(
            "This run and its readings will remain in the database, but they "
            "will no longer contribute to effective run status, replacement "
            "analysis, or COC generation."
        )
        warning.setWordWrap(True)
        layout.addRow(warning)
        reason = QPlainTextEdit()
        reason.setPlaceholderText("Required reason for voiding this entire run")
        reason.setMaximumHeight(90)
        layout.addRow("Reason:", reason)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        while dialog.exec_() == QDialog.Accepted:
            value = reason.toPlainText().strip()
            if not value:
                QMessageBox.warning(dialog, "Reason required", "Enter a reason.")
                continue
            self._record_support(
                SupportEventCategory.OPERATOR,
                "run.void_requested",
                run_id=context.run.run_id,
                assignment_id=context.run.assignment_id,
                operator=operator,
                status="requested",
            )
            try:
                refreshed = self.database_workflow.void_run(
                    context.run.run_id,
                    voided_by=operator,
                    reason=value,
                )
                self._apply_database_run_context(refreshed, update_setup=False)
                self._record_support(
                    SupportEventCategory.PERSISTENCE,
                    "run.void_completed",
                    run_id=context.run.run_id,
                    assignment_id=context.run.assignment_id,
                    operator=operator,
                    status="success",
                )
                QMessageBox.information(
                    self,
                    "Run voided",
                    "The run remains in the database and is now excluded from analysis.",
                )
            except (OSError, RuntimeError, TypeError, ValueError) as error:
                self._record_support(
                    SupportEventCategory.PERSISTENCE,
                    "run.void_failed",
                    level=SupportLogLevel.ERROR,
                    run_id=context.run.run_id,
                    error_type=type(error).__name__,
                    error_message=str(error),
                    status="error",
                )
                QMessageBox.critical(
                    self,
                    "Could not void run",
                    "The database was not changed:\n%s" % error,
                )
            return

    def _restore_hardware_identity(self, metadata):
        """Restore loaded identity values after declining an update."""
        self.hardware_part_number.setCurrentText(metadata.get("Part number", ""))
        self.hardware_main_board_serial.setText(
            metadata.get("Main board serial", "")
        )
        self.hardware_switch_serial.setText(
            metadata.get(
                "Switch serial",
                metadata.get("Switch serial (last 5 digits)", ""),
            )
        )
        operating_band = metadata.get("Operating band", "O band")
        if self.hardware_operating_band.findText(operating_band) < 0:
            operating_band = "O band"
        self.hardware_operating_band.setCurrentText(operating_band)
        self.hardware_tested_by.setText(metadata.get("Tested by", ""))
        self._set_station_number(metadata.get("Station number"), editable=False)

    def confirm_existing_run_identity(self):
        """Offer to update a loaded run's identity before continuing it."""
        if self.run_data is None:
            return True

        saved_identity = {
            key: self.run_data.metadata.get(key, "")
            for key in (
                "Part number",
                "Main board serial",
                "Switch serial",
                "Operating band",
                "Tested by",
            )
        }
        current_identity = self._current_hardware_identity()
        changed = [
            key
            for key in saved_identity
            if str(saved_identity[key] or "").strip()
            != str(current_identity[key] or "").strip()
        ]
        if not changed:
            return True

        changed_text = ", ".join(changed)
        choice = QMessageBox(self)
        choice.setWindowTitle("Update loaded run information?")
        choice.setText("The loaded run information has changed.")
        choice.setInformativeText(
            "Changed fields: %s\n\nUpdate the saved run before continuing?"
            % changed_text
        )
        update_button = choice.addButton(
            "Update Saved Information",
            QMessageBox.AcceptRole,
        )
        keep_button = choice.addButton(
            "Keep Saved Information",
            QMessageBox.DestructiveRole,
        )
        cancel_button = choice.addButton(QMessageBox.Cancel)
        choice.setDefaultButton(update_button)
        choice.exec_()
        clicked_button = choice.clickedButton()
        if clicked_button == cancel_button:
            return False
        if clicked_button == keep_button:
            self._restore_hardware_identity(saved_identity)
            return True

        serials_changed = any(
            str(saved_identity[key] or "").strip()
            != str(current_identity[key] or "").strip()
            for key in ("Main board serial", "Switch serial")
        )
        rename_files = QMessageBox.No
        if serials_changed:
            rename_files = QMessageBox.question(
                self,
                "Rename run files?",
                "Rename the run folder, CSV, JSON, and COC workbook to match "
                "the updated serial numbers?\n\n"
                "The original run timestamp will be preserved.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
        new_metadata = dict(self.run_data.metadata)
        new_metadata.update(current_identity)
        try:
            if rename_files == QMessageBox.Yes:
                if self.run_recorder is None:
                    self.run_recorder = self.run_repository.recorder_from_existing(
                        self.run_data.source_path,
                        metadata=self.run_data.metadata,
                        limit=self.limit_spin.value(),
                        criteria_snapshot=self.run_data.criteria_snapshot,
                        measurement_attempts=self.run_data.measurement_attempts,
                        replacement_analysis=self.run_data.replacement_analysis,
                        completed_replacements=self.run_data.completed_replacements,
                    )
                new_metadata = self.run_recorder.rename_for_metadata(new_metadata)
                self.run_data.source_path = self.run_recorder.csv_path
            else:
                self.run_data.metadata = new_metadata
                self.persist_run_metadata()
        except (OSError, ValueError, TypeError) as error:
            QMessageBox.critical(
                self,
                "Could not update run information",
                str(error),
            )
            return False

        self.run_data.metadata = new_metadata
        if self.run_recorder is not None:
            self.run_recorder.metadata = dict(new_metadata)
        self.file_label.setText(str(self.run_data.source_path))
        self.metadata_labels["Source file"].setText(self.run_data.source_path.name)
        self.metadata_labels["Part number"].setText(
            new_metadata.get("Part number") or "Not recorded"
        )
        self.metadata_labels["Main board serial"].setText(
            new_metadata.get("Main board serial") or "Not recorded"
        )
        self.metadata_labels["Switch serial"].setText(
            new_metadata.get("Switch serial") or "Not recorded"
        )
        self.metadata_labels["Tested by"].setText(
            new_metadata.get("Tested by") or "Not recorded"
        )
        if rename_files == QMessageBox.Yes:
            self.persist_run_metadata()
        self.statusBar().showMessage("Loaded run information updated.")
        return True

    def start_hardware(self, channels=None, retest=False):
        if self._yield_idle_live(lambda: self.start_hardware(channels, retest)):
            return
        if self._hardware_connection_operation_active or self._hardware_identity_mismatch:
            self.statusBar().showMessage(
                "Verify the hardware connection before starting this run."
            )
            return
        try:
            self._hardware_start_waiting = False
            return self._start_hardware(channels=channels, retest=retest)
        finally:
            # A declined/blocked new-run start must not leave session values
            # displayed as if they belonged to the historical loaded run.
            if not self._hardware_start_waiting:
                self._cancel_hardware_start_intent()
            self._refresh_band_controls()

    def _cancel_hardware_start_intent(self) -> None:
        self._hardware_start_intent = None
        self._hardware_start_waiting = False
        if self.operator_session is not None:
            self._restore_operator_setup()
        if self.run_data is not None:
            self.hardware_operating_band.setCurrentText(
                self.run_data.metadata.get("Operating band", "O band")
            )

    def _hardware_start_signature(self):
        metadata = self._current_hardware_identity()
        metadata.pop("Operating band", None)  # Fresh detection may fill this field.
        reference = self.reference_session.snapshot
        return (
            id(self.run_data), tuple(sorted(metadata.items())),
            self.hardware_run_number.value(), self.hardware_run_purpose.currentData(),
            self.hardware_channel_mode.currentText(), self.hardware_single_channel.value(),
            self.hardware_channel_ranges.text(), self.manual_channel_order_checkbox.isChecked(),
            self.measurement_configuration, self.active_timing_profile,
            tuple(sorted((key, repr(profile.as_dict())) for key, profile in self.limit_profiles.items())),
            self.operator_session, self.admin_session.is_active,
            reference.snapshot_id if reference is not None else "",
            self.reference_session.is_valid,
        )

    def _start_hardware(self, channels=None, retest=False, *, run_mode_override=None):
        if self._pending_timing_finish is not None:
            QMessageBox.warning(self, "Timing save pending", "Use Retry Timing Save before starting another test session.")
            return
        if self.hardware_run_active:
            return
        intent = self._hardware_start_intent
        if intent is not None:
            if intent["signature"] != self._hardware_start_signature():
                self.statusBar().showMessage("Setup changed during hardware checks. Select Start Run again.")
                return
            run_mode, retest, channels = intent["run_mode"], intent["retest"], intent["channels"]
            selected_extra_only = self._is_extra_only_channel_mode()
        else:
            selected_extra_only = self._is_extra_only_channel_mode()
            run_mode = run_mode_override or "new"
            if not retest and self.run_data is not None and run_mode_override is None:
                run_mode = self.choose_hardware_run_mode()
                if run_mode is None:
                    return
            if self.run_data is not None and (retest or run_mode == "continue"):
                session_mode = self._choose_session_mismatch_mode()
                if session_mode is None:
                    return
                if session_mode == "new":
                    if retest and channels:
                        # A retest converted to a new run must keep its explicit
                        # channel selection rather than becoming a full pass.
                        self.hardware_channel_mode.setCurrentText(
                            ChannelMode.SPECIFIC_CHANNELS.value
                        )
                        self.hardware_channel_ranges.setText(
                            ", ".join(str(channel) for channel in channels)
                        )
                        selected_extra_only = False
                    run_mode = "new"
                    retest = False
            selected_extra_only = self._is_extra_only_channel_mode()
            if (
                selected_extra_only
                and run_mode == "continue"
                and not self._loaded_run_is_extra_only()
            ):
                QMessageBox.warning(
                    self,
                    "Start a separate extra-only run",
                    "Extra channels only is an independent run mode. Choose a new "
                    "run number instead of continuing a front-panel run.",
                )
                return
            if run_mode == "new" and not retest:
                self._restore_station_session_default()
            if not self._authorize_hardware_start(
                retest=retest,
                require_station_number=(
                    self.database_workflow is not None
                    and run_mode == "new"
                    and not retest
                ),
            ):
                return
            if run_mode == "continue" and not self.confirm_existing_run_identity():
                return
            if run_mode == "new":
                self._set_run_purpose_editable(True)
            purpose = str(self.hardware_run_purpose.currentData() or "production")
            confirmation_routing_method = self._extra_channel_routing_method_for_run(
                run_mode
            )
            confirmation_text = (
                (
                    "This will create an extra-channel-only run using %s. Front-panel "
                    "channels will not be measured.\n\nRun purpose: %s\n\nStart "
                    "the hardware run?"
                    % (
                        confirmation_routing_method.label,
                        run_purpose_label(purpose),
                    )
                )
                if selected_extra_only
                else (
                    "This will use the connected measurement hardware and optical "
                    "switch, and it will move the switch.\n\nRun purpose: %s\n\n"
                    "Start the hardware run?"
                    % run_purpose_label(purpose)
                )
            )
            confirmation = QMessageBox.question(
                self,
                "Start real hardware run",
                confirmation_text,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if confirmation != QMessageBox.Yes:
                return

            # Keep operator decisions across asynchronous checks; never replay dialogs.
            self._hardware_start_intent = {
                "run_mode": run_mode, "retest": retest, "channels": channels,
                "signature": self._hardware_start_signature(),
            }

        confirmation_routing_method = self._extra_channel_routing_method_for_run(run_mode)
        selected_identity = self._current_hardware_identity()
        selected_run_number = self.hardware_run_number.value()
        selected_unit_directory = None
        if self.database_workflow is None:
            selected_unit_directory = self.unit_repository.unit_directory_for_metadata(
                DEFAULT_RUN_ROOT,
                selected_identity,
            )
        if self.database_workflow is not None and run_mode == "continue":
            if self.database_run_context is None:
                QMessageBox.warning(
                    self,
                    "Legacy run is read-only",
                    "File-backed runs can be viewed and exported, but new accepted "
                    "readings must be stored in SQL Server. Start a new database run.",
                )
                return
            if self.database_run_context.run.completion_status == "complete":
                QMessageBox.warning(
                    self,
                    "Run is closed",
                    "A completed run cannot be continued as an unfinished pass. "
                    "Use Retest selected for corrections, or start a new run for "
                    "optimization readings.",
                )
                return
        if self.database_workflow is not None and retest and self.database_run_context is None:
            QMessageBox.warning(
                self, "Database run required", "Load the database run before retesting."
            )
            return
        if self.database_workflow is None and not retest and run_mode == "new":
            if selected_run_number in self.unit_repository.available_run_numbers(
                selected_unit_directory
            ):
                QMessageBox.warning(
                    self,
                    "Run already exists",
                    "Run %d already exists for this unit. Load it to continue, "
                    "or choose a different run number."
                    % selected_run_number,
                )
                return
            target_csv = self.run_repository.run_csv_for_number(
                selected_unit_directory,
                selected_run_number,
                selected_identity.get("Switch serial", ""),
            )
            if target_csv.is_file():
                QMessageBox.warning(
                    self,
                    "Run already exists",
                    "Run %d already exists for this unit. Load it or choose a "
                    "different run number before starting."
                    % selected_run_number,
                )
                return

        continuing_existing = run_mode == "continue"
        if continuing_existing and (
            self.run_data.wavelength_mode
            != self.measurement_configuration.wavelength_profile.code
        ):
            QMessageBox.warning(
                self,
                "Wavelength mode mismatch",
                "This run was created in %s mode. Select %s mode before "
                "continuing it."
                % (self.run_data.wavelength_mode, self.run_data.wavelength_mode),
            )
            return
        profile = None
        if continuing_existing or retest:
            snapshot = self.run_data.criteria_snapshot if self.run_data else None
            if snapshot:
                try:
                    candidate = LimitProfile.from_mapping(snapshot)
                    if candidate.wavelength_mode == self.measurement_configuration.wavelength_profile.code:
                        profile = candidate
                except (ValueError, TypeError, KeyError):
                    profile = None
        if profile is None:
            if self.limit_profile_error:
                QMessageBox.warning(
                    self,
                    "Limit profiles unavailable",
                    "The configured limit profiles could not be loaded:\n%s" % self.limit_profile_error,
                )
                return
            model = self._connected_switch_model()
            profile = self.limit_profiles.get(
                profile_key(model, self.measurement_configuration.wavelength_profile.code)
            )
            if profile is None:
                QMessageBox.warning(
                    self,
                    "Unsupported switch model",
                    "No limit profile is configured for the connected switch model: %s" % model,
                )
                return
        if profile is not None:
            self._set_active_limit_profile(profile)
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "run.criteria_snapshot_resolved",
                switch_model=profile.model,
                criteria_profile=profile.profile_name,
                criteria_revision=profile.revision,
                too_good_limit_db=profile.too_good_below_db,
                fail_limit_db=profile.fail_above_db,
                warning_enabled=profile.warning_enabled,
                criteria_snapshot=profile.as_dict(),
                status="success",
            )
        else:
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "run.criteria_unavailable_for_wavelength_mode",
                wavelength_mode="MM",
                status="not_applicable",
            )
        try:
            preparation = prepare_hardware_run(
                retest=retest,
                requested_channels=channels,
                channel_mode=self.hardware_channel_mode.currentText(),
                single_channel=self.hardware_single_channel.value(),
                channel_ranges=self.hardware_channel_ranges.text(),
                manual_channel_order=self.manual_channel_order_checkbox.isChecked(),
            )
        except ValueError as error:
            QMessageBox.warning(self, "Invalid channel selection", str(error))
            return

        if run_mode == "continue" and (
            preparation.extra_only != self._loaded_run_is_extra_only()
        ):
            QMessageBox.warning(
                self,
                "Channel mode mismatch",
                "Select the same channel mode used by the loaded run before "
                "continuing it. Start a new run to use Extra channels only "
                "after a front-panel run.",
            )
            return

        channels = preparation.channels

        part_details = None
        try:
            part_details = parse_osx_part_number(
                selected_identity.get("Part number", "")
            )
        except ValueError:
            # Admin mode can intentionally bypass normal metadata preflight.
            # Without a valid part number the legacy configured-count pass is
            # retained, but optional physical-port probing is not offered.
            part_details = None

        connected_model = normalize_switch_model(self._connected_switch_model())
        if part_details is not None:
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "run.front_panel_count_resolved",
                part_number=part_details.value,
                front_panel_channel_count=part_details.front_panel_channel_count,
                status="resolved_from_part_number",
            )
        if preparation.extra_only and (
            part_details is None
            or normalize_switch_model(part_details.model) != "OSX-150"
            or connected_model == "OSX-100"
        ):
            QMessageBox.warning(
                self,
                "Extra channels only is unavailable",
                "Extra channels only is supported for OSX-150 units only. "
                "OSX-100 does not have an extra-channel workflow.",
            )
            return

        if (
            (preparation.full_pass or preparation.extra_only)
            and part_details is not None
        ):
            connected_switch_info = self.hardware_connection_manager.snapshot(
                HardwareCapability.OPTICAL_SWITCH
            ).device_info
            configured_count = connected_switch_info.configured_channel_count
            if (
                configured_count is not None
                and int(configured_count) < part_details.front_panel_channel_count
            ):
                self._record_support(
                    SupportEventCategory.HARDWARE,
                    "switch.scpi_channel_count_mismatch",
                    level=SupportLogLevel.WARNING,
                    front_panel_channel_count=part_details.front_panel_channel_count,
                    configured_channel_count=int(configured_count),
                    reason_code="scpi_count_below_front_panel_count",
                    status="blocked",
                )
                QMessageBox.warning(
                    self,
                    "Switch configuration is too small",
                    "The part number requires %d front-panel channels, but the "
                    "connected switch reports only %d configured logical channels. "
                    "No run was started."
                    % (
                        part_details.front_panel_channel_count,
                        int(configured_count),
                    ),
                )
                return
            if (
                configured_count is not None
                and int(configured_count) > part_details.front_panel_channel_count
            ):
                self._record_support(
                    SupportEventCategory.HARDWARE,
                    "switch.scpi_channel_count_mismatch",
                    level=SupportLogLevel.WARNING,
                    front_panel_channel_count=part_details.front_panel_channel_count,
                    configured_channel_count=int(configured_count),
                    reason_code="scpi_count_above_front_panel_count",
                    status="diagnostic_only",
                )
            if (
                preparation.extra_only
                and confirmation_routing_method
                is ExtraChannelRoutingMethod.SCPI_MAPPED
                and int(configured_count or 0)
                <= part_details.front_panel_channel_count
            ):
                QMessageBox.warning(
                    self,
                    "No SCPI-mapped extra channels",
                    "The connected switch has no configured SCPI channels above "
                    "the %d front-panel channels. Configure the extra logical "
                    "channels or select CLI direct routing in Admin Config."
                    % part_details.front_panel_channel_count,
                )
                return

        extra_routing_method = confirmation_routing_method
        measurement_timing = self._measurement_timing_for_run(
            "continue" if retest else run_mode
        )

        # Multi-board units with a saved Switch Setup read band per switch; the
        # single-switch band and firmware gates would only hit the Stage 1
        # multi-board refusals.
        multi_switch_setup = self._multi_switch_setup_for_start()
        self._multi_switch_active_run = False
        if multi_switch_setup is not None:
            if not self._multi_switch_start_gate(channels, retest, multi_switch_setup):
                self._hardware_start_waiting = self._multi_switch_pending_start is not None
                return
        else:
            if not self._band_start_gate(channels, retest):
                self._hardware_start_waiting = self._pending_band_start is not None
                return
            if not self._firmware_start_gate(channels, retest):
                self._hardware_start_waiting = self._pending_firmware_start is not None
                return
        # Hardware/reference state may have changed while asynchronous work ran.
        result = self._run_start_preflight(
            require_station_number=self.database_workflow is not None and run_mode == "new" and not retest
        )
        if not (result.is_valid_for_admin if self.admin_session.is_active else result.is_valid_for_normal_operator):
            self._show_preflight_blocked(result)
            return
        if multi_switch_setup is not None:
            band_preparation = self._prepare_multi_switch_run(
                run_mode, retest, channels, multi_switch_setup
            )
        else:
            band_preparation = self._prepare_band_run(run_mode, retest, channels)
        if band_preparation is None:
            return
        if band_preparation != (run_mode, retest):
            self._hardware_start_intent = None
            if multi_switch_setup is not None:
                # Keep the confirmed snapshots: only the run mode changed.
                prepared = (self._multi_switch_run_switches, self._multi_switch_expectations)
                self._multi_switch_band_fresh = True
                self._multi_switch_readings = None
                self._multi_switch_prepared_new_run = prepared
            else:
                self._band_start_fresh = True
            return self._start_hardware(channels, False, run_mode_override="new")
        selected_extra_only = self._is_extra_only_channel_mode()
        purpose = str(self.hardware_run_purpose.currentData() or "production")
        confirmation_routing_method = self._extra_channel_routing_method_for_run(run_mode)
        selected_identity = self._current_hardware_identity()

        self._active_extra_only = preparation.extra_only
        if retest:
            self._active_planned_channels = self._status_planned_channels()
        elif run_mode == "continue" and self.run_data is not None:
            self._active_planned_channels = self._status_planned_channels()
        elif preparation.extra_only:
            self._active_planned_channels = None
        else:
            self._active_planned_channels = (
                tuple(int(channel) for channel in channels)
                if channels is not None
                else (
                    tuple(range(1, part_details.front_panel_channel_count + 1))
                    if part_details is not None
                    else None
                )
            )
        self._run_terminal_status = (
            self._run_terminal_status
            if retest
            else COMPLETION_IN_PROGRESS
        )
        self._run_completion_reason = "The run is active."

        owner_token = object()
        self.current_run_workflow = self._new_workflow("hardware_run")
        self._post_run_recommendation_prompt_workflow_id = None
        self._post_run_recommendation_prompted = False
        workflow_id = (
            self.current_run_workflow.workflow_id
            if self.current_run_workflow
            else ""
        )
        meter = self._meter_proxy_for_workflow(
            owner_token,
            "Hardware run",
            self.current_run_workflow,
            connect_if_needed=False,
        )
        switch = self._switch_proxy_for_workflow(
            owner_token,
            "Hardware run",
            self.current_run_workflow,
            connect_if_needed=False,
        )

        if self.database_workflow is not None and not retest and run_mode == "new":
            try:
                if part_details is None:
                    raise ValueError(
                        "A valid OSX part number is required for a database run."
                    )
                switch_info = self.hardware_connection_manager.snapshot(
                    HardwareCapability.OPTICAL_SWITCH
                ).device_info
                physical_count = (
                    switch_info.configured_channel_count
                    or self.hardware_configured_channel_count
                )
                if not physical_count:
                    raise ValueError(
                        "The connected switch did not report its physical channel count."
                    )
                database_run_args = {
                    "unit_spec": UnitSpec(
                        main_board_serial=selected_identity.get(
                            "Main board serial", ""
                        ),
                        part_number=part_details.value,
                        front_panel_channel_count=(
                            part_details.front_panel_channel_count
                        ),
                        unit_model=part_details.model,
                    ),
                    "switch_spec": SwitchSpec(
                        switch_serial=selected_identity.get("Switch serial", ""),
                        switch_model=self._connected_switch_model(),
                        last_reported_scpi_channel_count=int(physical_count),
                        firmware_version=switch_info.firmware_version or None,
                        cli_firmware=self._cli_firmware_for_new_run(),
                    ),
                    "installed_by": self._operator_initials(),
                    "initial_channel_map": {
                        channel: channel
                        for channel in range(
                            1, part_details.front_panel_channel_count + 1
                        )
                    },
                    "tested_by": self._operator_initials(),
                    "station_number": self._station_number_value(),
                    "wavelength_mode": (
                        self.measurement_configuration.wavelength_profile.code
                    ),
                    "operating_band": (
                        self.hardware_operating_band.currentText().strip()
                        or "O band"
                    ),
                    "application_version": APP_VERSION,
                    "measurement_hardware": (
                        self._database_measurement_hardware_snapshot(
                            preparation,
                            part_details.front_panel_channel_count,
                            extra_routing_method,
                            measurement_timing,
                        )
                    ),
                    "limit_snapshot": profile.as_dict(),
                    "part_number_snapshot": part_details.value,
                    "front_panel_channel_count": (
                        part_details.front_panel_channel_count
                    ),
                    "run_purpose": purpose,
                }
                if self._multi_switch_active_run:
                    database_run_args["run_switches"] = self._multi_switch_run_switches
                    database_run_args["operating_band"] = self._multi_switch_operating_band()
                try:
                    context = self.database_workflow.start_new_run(
                        **database_run_args
                    )
                except NewHardwarePairingConfirmationRequired as conflict:
                    self._record_support(
                        SupportEventCategory.WORKFLOW,
                        "hardware_pairing.conflict_detected",
                        destination_main_board_serial=(
                            conflict.destination_main_board_serial
                        ),
                        requested_switch_serial=conflict.requested_switch_serial,
                        source_main_board_serial=conflict.source_main_board_serial,
                        destination_switch_serial=conflict.destination_switch_serial,
                        source_assignment_id=conflict.source_assignment_id,
                        destination_assignment_id=conflict.destination_assignment_id,
                        status="confirmation_required",
                    )
                    if conflict.source_main_board_serial:
                        pairing_summary = (
                            "Switch %s is currently assigned to main board %s."
                            % (
                                conflict.requested_switch_serial,
                                conflict.source_main_board_serial,
                            )
                        )
                    else:
                        pairing_summary = (
                            "Switch %s is not currently assigned to another main "
                            "board, but the destination main board has a different "
                            "active switch."
                            % conflict.requested_switch_serial
                        )
                    message = (
                        "%s\n\nIt will now be associated with main board %s as a "
                        "new hardware pairing. Any unfinished run on an assignment "
                        "that must be closed will be marked stopped.\n\n"
                        "Light Workbench assumes the required external module-map "
                        "reset was completed before installing the switch."
                        % (pairing_summary, conflict.destination_main_board_serial)
                    )
                    if conflict.destination_switch_serial:
                        message += (
                            "\n\nThe destination main board is currently paired "
                            "with switch %s; that pairing will also be closed."
                            % conflict.destination_switch_serial
                        )
                    self._record_support(
                        SupportEventCategory.OPERATOR,
                        "hardware_pairing.confirmation_shown",
                        destination_main_board_serial=(
                            conflict.destination_main_board_serial
                        ),
                        requested_switch_serial=conflict.requested_switch_serial,
                        status="shown",
                    )
                    confirmation = QMessageBox.question(
                        self,
                        "Use switch with this main board?",
                        message,
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No,
                    )
                    if confirmation != QMessageBox.Yes:
                        self._record_support(
                            SupportEventCategory.OPERATOR,
                            "hardware_pairing.confirmation_cancelled",
                            destination_main_board_serial=(
                                conflict.destination_main_board_serial
                            ),
                            requested_switch_serial=conflict.requested_switch_serial,
                        source_assignment_id=conflict.source_assignment_id,
                        destination_assignment_id=conflict.destination_assignment_id,
                            status="cancelled",
                        )
                        return
                    self._record_support(
                        SupportEventCategory.OPERATOR,
                        "hardware_pairing.confirmation_accepted",
                        destination_main_board_serial=(
                            conflict.destination_main_board_serial
                        ),
                        requested_switch_serial=conflict.requested_switch_serial,
                        source_assignment_id=conflict.source_assignment_id,
                        destination_assignment_id=conflict.destination_assignment_id,
                        status="accepted",
                    )
                    try:
                        context = self.database_workflow.start_new_run(
                            **database_run_args,
                            allow_new_hardware_pairing=True,
                        )
                    except Exception:
                        self._record_support(
                            SupportEventCategory.WORKFLOW,
                            "hardware_pairing.transaction_failed",
                            level=SupportLogLevel.ERROR,
                            destination_main_board_serial=(
                                conflict.destination_main_board_serial
                            ),
                            requested_switch_serial=conflict.requested_switch_serial,
                            source_assignment_id=conflict.source_assignment_id,
                            destination_assignment_id=conflict.destination_assignment_id,
                            status="rolled_back",
                        )
                        raise
                    self.statusBar().showMessage(
                        "Fresh hardware pairing created; unfinished conflicting runs were stopped."
                    )
                    for assignment_id in context.pairing_closed_assignment_ids:
                        self._record_support(
                            SupportEventCategory.WORKFLOW,
                            "hardware_pairing.assignment_closed",
                            assignment_id=assignment_id,
                            status="success",
                        )
                    for run_id in context.pairing_stopped_run_ids:
                        self._record_support(
                            SupportEventCategory.WORKFLOW,
                            "hardware_pairing.run_stopped",
                            run_id=run_id,
                            status="success",
                        )
                    self._record_support(
                        SupportEventCategory.WORKFLOW,
                        "hardware_pairing.identity_map_created",
                        assignment_id=context.assignment.assignment_id,
                        channel_count=len(context.assignment.initial_channel_map),
                        status="success",
                    )
                    self._record_support(
                        SupportEventCategory.WORKFLOW,
                        "hardware_pairing.assignment_created",
                        assignment_id=context.assignment.assignment_id,
                        status="success",
                    )
                    self._record_support(
                        SupportEventCategory.WORKFLOW,
                        "hardware_pairing.transaction_completed",
                        assignment_id=context.assignment.assignment_id,
                        run_id=context.run.run_id,
                        source_assignment_id=conflict.source_assignment_id,
                        destination_assignment_id=conflict.destination_assignment_id,
                        identity_map_channel_count=len(
                            context.assignment.initial_channel_map
                        ),
                        closed_assignment_count=len(
                            context.pairing_closed_assignment_ids
                        ),
                        stopped_run_count=len(context.pairing_stopped_run_ids),
                        status="success",
                    )
                except AssignmentChangeRequiredError:
                    reason, accepted = QInputDialog.getText(
                        self,
                        "Record switch replacement",
                        "This unit already has a different switch assigned. "
                        "Enter the reason the previous switch was removed:",
                    )
                    if not accepted or not reason.strip():
                        return
                    context = self.database_workflow.start_new_run(
                        **database_run_args,
                        switch_replacement_reason=reason.strip(),
                    )
                selected_run_number = context.run.run_number
                self._apply_database_run_context(context, update_setup=False)
                self.hardware_run_number.setValue(selected_run_number)
            except DatabaseRunUnavailableError as error:
                self._database_preflight_observed(error.preflight_result)
                self._record_support(
                    SupportEventCategory.CONNECTION,
                    "database.run_start_blocked",
                    level=SupportLogLevel.ERROR,
                    station_number=self._station_number_value(),
                    error_message=str(error),
                    status="blocked",
                )
                QMessageBox.critical(self, "Database unavailable", str(error))
                return
            except Exception as error:
                self._record_support(
                    SupportEventCategory.WORKFLOW,
                    "database.run_start_failed",
                    level=SupportLogLevel.ERROR,
                    station_number=self._station_number_value(),
                    error_type=type(error).__name__,
                    error_message=str(error),
                    status="error",
                )
                QMessageBox.critical(
                    self,
                    "Could not create database run",
                    "The hardware run was not started because its database record "
                    "could not be created:\n%s" % error,
                )
                return
        elif (
            self.database_workflow is not None
            and self.database_run_context is not None
            and (continuing_existing or retest)
            and self.database_run_context.run.completion_status != "in_progress"
        ):
            try:
                context = self.database_workflow.resume_run(
                    self.database_run_context.run.run_id
                )
                self._apply_database_run_context(context, update_setup=False)
            except Exception as error:
                self._record_support(
                    SupportEventCategory.CONNECTION,
                    "database.run_resume_failed",
                    level=SupportLogLevel.ERROR,
                    error_type=type(error).__name__,
                    error_message=str(error),
                    status="error",
                )
                QMessageBox.critical(
                    self,
                    "Could not resume database run",
                    "The run remains closed and no hardware operation was started:\n%s"
                    % error,
                )
                return
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "run.started",
            workflow_id=workflow_id,
            workflow_type="hardware_run",
            run_number=selected_run_number,
            unit_serial=selected_identity.get("Main board serial"),
            switch_serial=selected_identity.get("Switch serial"),
            operator_initials=self._operator_initials(),
            station_number=self._station_number_value(),
            run_purpose=purpose,
            retest=retest,
            live_write_mode=self.live_write_mode_enabled,
            timing_profile=measurement_timing.as_dict(),
            status="started",
        )

        self.hardware_session.begin(
            retest=retest,
            plan=preparation.plan,
        )
        self.active_run_reference_snapshot = dict(
            self.reference_session.snapshot.as_dict()
        )
        if self.database_workflow is not None:
            self.run_recorder = None
            self.switch_test_timer = SwitchTestTimer(
                self.run_data.metadata,
                self.run_data.switch_test_sessions,
            )
            # _apply_database_run_context already restored the latest saved
            # analysis. Preserve it when resuming/retesting an existing run;
            # a newly created run has no analysis history and remains empty.
            if self.database_run_context is None:
                self.replacement_analysis = None
                self.replacement_analysis_history = ()
                self.replacement_analysis_stale = False
        elif not retest and run_mode == "new":
            self._loaded_run_profile_unavailable = False
            self._loaded_run_profile_reason = ""
            self.run_data = RunData(
                self.unit_repository.run_directory_for_number(
                    selected_unit_directory,
                    selected_run_number,
                    selected_identity.get("Switch serial", ""),
                ),
                [],
                {
                    "Mode": "Real hardware",
                    "Part number": self.hardware_part_number.currentText().strip(),
                    "Main board serial": self.hardware_main_board_serial.text().strip(),
                    "Switch serial": self.hardware_switch_serial.text().strip(),
                    "Operating band": self.hardware_operating_band.currentText().strip() or "O band",
                    "Tested by": self.hardware_tested_by.text().strip(),
                    "Run purpose": purpose,
                    "run_purpose": purpose,
                    "Run number": str(selected_run_number),
                    "Wavelength mode": self.measurement_configuration.wavelength_profile.code,
                    "OPM wavelengths nm": ",".join(
                        str(value)
                        for value in self.measurement_configuration.opm_wavelengths_nm
                    ),
                    "Source wavelengths nm": ",".join(
                        str(value)
                        for value in self.measurement_configuration.source_wavelengths_nm
                    ),
                    "Source IDs": ",".join(
                        str(value) for value in self.measurement_configuration.source_ids
                    ),
                    "Source profile": self.measurement_configuration.source_profile.profile_id,
                    "Source profile origin": (
                        self.measurement_configuration.source_profile.origin
                    ),
                    "Timing profile": measurement_timing.name,
                    "timing_profile": measurement_timing.as_dict(),
                    "Mode selection method": self._wavelength_mode_selection_method,
                    "Measurement classification": (
                        self.measurement_configuration.classification.value
                    ),
                    "Extra channel routing method": extra_routing_method.value,
                    "Front-panel channel count": (
                        str(part_details.front_panel_channel_count)
                        if part_details is not None
                        else ""
                    ),
                    "Configured channel count": str(
                        self.hardware_connection_manager.snapshot(
                            HardwareCapability.OPTICAL_SWITCH
                        ).device_info.configured_channel_count
                        or ""
                    ),
                    "Channel mode": (
                        "extra_channels_only"
                        if preparation.extra_only
                        else preparation.plan.mode.value
                        if preparation.plan is not None
                        else "Retest"
                    ),
                    "Planned channels": (
                        ",".join(str(channel) for channel in self._active_planned_channels)
                        if self._active_planned_channels is not None
                        else ""
                    ),
                    "Planned channel count": (
                        str(len(self._active_planned_channels))
                        if self._active_planned_channels is not None
                        else ""
                    ),
                    "completion_status": COMPLETION_IN_PROGRESS,
                    "completion_reason": "The run is active.",
                },
                criteria_snapshot=profile.as_dict() if profile is not None else None,
            )
            self._load_unit_state(selected_unit_directory)
            self.run_recorder = self.run_repository.new_recorder(
                metadata=self.run_data.metadata,
                limit=self.limit_spin.value(),
                criteria_snapshot=profile.as_dict() if profile is not None else None,
                directory=self.run_data.source_path,
            )
            self.switch_test_timer = SwitchTestTimer(
                self.run_data.metadata,
                self.run_data.switch_test_sessions,
            )
            self.replacement_analysis = None
            self.run_data.replacement_analysis = None
            self.run_data.completed_replacements = list(self.completed_replacements)
            self.run_data.source_path = self.run_recorder.csv_path
        elif not retest:
            if self.run_recorder is None:
                self.run_recorder = self.run_repository.recorder_from_existing(
                    self.run_data.source_path,
                    metadata=self.run_data.metadata,
                    limit=self.limit_spin.value(),
                    criteria_snapshot=self.run_data.criteria_snapshot,
                    measurement_attempts=self.run_data.measurement_attempts,
                    replacement_analysis=self.run_data.replacement_analysis,
                    switch_test_sessions=self.run_data.switch_test_sessions,
                    completed_replacements=self.run_data.completed_replacements,
                )
            self.run_data.source_path = self.run_recorder.csv_path
            self.replacement_analysis = self.run_data.replacement_analysis
            if self.unit_directory is None:
                self._load_unit_state(selected_unit_directory)
            self.run_data.completed_replacements = list(self.completed_replacements)

        if continuing_existing:
            self.file_label.setText(str(self.run_data.source_path))
            self.metadata_labels["Source file"].setText(
                self.run_data.source_path.name
            )
        else:
            self.file_label.setText("Hardware run - not yet saved")
            self.metadata_labels["Source file"].setText("Hardware run")
        self.metadata_labels["Part number"].setText(
            self.run_data.metadata.get("Part number", "Not recorded")
        )
        self.metadata_labels["Main board serial"].setText(
            self.run_data.metadata.get("Main board serial", "Connected instrument")
        )
        self.metadata_labels["Switch serial"].setText(
            self.run_data.metadata.get("Switch serial", "Connected instrument")
        )
        self.metadata_labels["Operating band"].setText(
            self.run_data.metadata.get("Operating band", "O band")
        )
        self.metadata_labels["Tested by"].setText(
            self.run_data.metadata.get("Tested by", "Not recorded")
        )
        self.metadata_labels["Station number"].setText("Not recorded")
        self.metadata_labels["Run number"].setText(
            self.run_data.metadata.get("Run number", str(selected_run_number))
        )
        self.metadata_labels["Run purpose"].setText(run_purpose_label(purpose))
        self.refresh_analysis()

        request = build_hardware_run_request(
            preparation,
            expected_operating_band=(
                self.run_data.metadata.get("Operating band")
                if self._active_band_readback else None
            ),
            expected_switch_bands=(
                self._multi_switch_expectations if self._multi_switch_active_run else ()
            ),
            switch_extra_targets=self._multi_switch_extra_targets_for_request(
                preparation.extra_only
            ),
            existing_switch_extras=self._existing_switch_extras(),
            meter=meter,
            switch=switch,
            reference_powers=dict(
                zip(
                    self.measurement_configuration.opm_wavelengths_nm,
                    (
                        self.reference_session.snapshot.reference_1310_dbm,
                        self.reference_session.snapshot.reference_1550_dbm,
                    ),
                )
            ),
            existing_channels=(
                [record.channel for record in self.run_data.measurements]
                if continuing_existing
                else None
            ),
            resume_existing=continuing_existing,
            live_write_mode=self.live_write_mode_enabled,
            live_write_interval=measurement_timing.live_update_pause_seconds,
            measurement_timing=measurement_timing,
            support_logger=self.support_logger,
            workflow_id=workflow_id,
            reference_snapshot=self.active_run_reference_snapshot,
            measurement_configuration=self.measurement_configuration,
            front_panel_channel_count=(
                part_details.front_panel_channel_count
                if part_details is not None
                and (preparation.full_pass or preparation.extra_only)
                else None
            ),
            # Multi-switch units test extras only in Extra channels only mode (D3).
            offer_extra_ports=(
                not self._multi_switch_active_run
                and evaluate_extra_port_offer_eligibility(
                    full_pass=preparation.full_pass,
                    extra_only=preparation.extra_only,
                    manual_channel_order=preparation.manual_channel_order,
                    retest=retest,
                    run_mode=run_mode,
                    has_part_number=part_details is not None,
                    supports_extra_channels=(
                        part_details is not None
                        and normalize_switch_model(part_details.model) == "OSX-150"
                    ),
                ).eligible
            ),
            run_mode=run_mode,
            retest=retest,
            existing_extra_physical_ports=(
                tuple(
                    sorted(
                        {
                            int(record.physical_port or record.channel)
                            for record in (self.run_data.measurements or ())
                            if part_details is not None
                            and int(record.channel)
                            > part_details.front_panel_channel_count
                            and int(record.physical_port or record.channel)
                            > part_details.front_panel_channel_count
                        }
                    )
                )
                if run_mode == "continue" and self.run_data is not None
                else ()
            ),
            existing_extra_logical_channels=(
                tuple(
                    sorted(
                        {
                            int(record.channel)
                            for record in (self.run_data.measurements or ())
                            if part_details is not None
                            and int(record.channel)
                            > part_details.front_panel_channel_count
                        }
                    )
                )
                if run_mode == "continue" and self.run_data is not None
                else ()
            ),
            extra_channel_routing_method=extra_routing_method,
            persistence_run_id=(
                self.database_run_context.run.run_id
                if self.database_workflow is not None
                and self.database_run_context is not None
                else None
            ),
            effective_channel_map=(
                {
                    item.logical_channel: item.effective_physical_port
                    for item in self.database_run_context.routing.channel_map
                }
                if self.database_run_context is not None
                else {
                    int(item["logical_channel"]): int(item["replacement_port"])
                    for item in self.completed_replacements
                    if item.get("logical_channel") is not None
                    and item.get("replacement_port") is not None
                }
            ),
        )
        if not self.begin_switch_test_session(partial=continuing_existing or retest):
            return
        try:
            self.hardware_controller.start(request)
        except (RuntimeError, OSError) as error:
            if self._database_session_clock is not None:
                self._finish_database_run("failed")
            self.finish_switch_test_session()
            if (
                self.database_workflow is not None
                and self.database_run_context is not None
                and self.database_run_context.run.completion_status == "in_progress"
                and not continuing_existing
                and not retest
            ):
                try:
                    self.database_run_context = self.database_workflow.finish_run(
                        self.database_run_context.run.run_id,
                        "failed",
                    )
                except Exception as database_error:
                    self._record_support(
                        SupportEventCategory.CONNECTION,
                        "database.run_finish_failed",
                        level=SupportLogLevel.ERROR,
                        error_type=type(database_error).__name__,
                        error_message=str(database_error),
                        status="error",
                    )
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "run.start_failed",
                level=SupportLogLevel.ERROR,
                workflow_id=workflow_id,
                error_type=type(error).__name__,
                error_message=str(error),
                status="error",
            )
            QMessageBox.critical(self, "Hardware unavailable", str(error))
            return
        self.hardware_thread = self.hardware_controller.thread
        self.hardware_worker = self.hardware_controller.worker
        self.live_write_mode_action.setEnabled(False)
        self.start_hardware_button.setEnabled(False)
        self.stop_hardware_button.setEnabled(True)
        self.set_open_csv_available(False)
        self.continue_hardware_button.setEnabled(False)
        self.write_hardware_button.setEnabled(False)
        self.change_hardware_channel_button.setEnabled(False)
        self.retest_button.setEnabled(False)
        self.statusBar().showMessage("Starting hardware run...")
        self.refresh_run_status(include_composite=False)
        self._update_hardware_readiness_controls()

    def _run_start_preflight(self, *, require_station_number=None):
        """Collect current UI state and validate it without side effects."""
        reference = self.reference_session.snapshot
        if require_station_number is None:
            require_station_number = self.database_workflow is not None
        return validate_run_preflight(
            admin_mode=self.admin_session.is_active,
            metadata=self._current_hardware_identity(),
            run_number=self.hardware_run_number.value(),
            channel_mode=self.hardware_channel_mode.currentText(),
            single_channel=self.hardware_single_channel.value(),
            channel_ranges=self.hardware_channel_ranges.text(),
            manual_channel_order=self.manual_channel_order_checkbox.isChecked(),
            hardware_ready=self.hardware_connection_manager.run_ready,
            reference_valid=self.reference_session.is_valid,
            reference_state=self.reference_session.state,
            reference_method=reference.method if reference is not None else "",
            reference_hardware_matches=(
                self._reference_hardware_matches_snapshot()
                if reference is not None
                else False
            ),
            wavelengths=self.measurement_configuration.opm_wavelengths_nm,
            require_station_number=require_station_number,
        )

    @staticmethod
    def _preflight_issue_details(issues):
        """Format structured issues for a technician-friendly popup."""
        lines = []
        seen = set()
        for issue in issues:
            detail = issue.label
            if issue.category is not RunPreflightIssueCategory.METADATA:
                detail = "%s: %s" % (issue.label, issue.message)
            if detail not in seen:
                lines.append("- " + detail)
                seen.add(detail)
        return "\n".join(lines)

    def _focus_preflight_issue(self, issues):
        focus_widgets = {
            "main_board_serial": self.hardware_main_board_serial,
            "switch_serial": self.hardware_switch_serial,
            "part_number": self.hardware_part_number,
            "operating_band": self.hardware_operating_band,
            "tested_by": self.hardware_tested_by,
            "station_number": self.hardware_station_number,
            "run_number": self.hardware_run_number,
            "channel_mode": self.hardware_channel_mode,
            "single_channel": self.hardware_single_channel,
            "channel_ranges": self.hardware_channel_ranges,
            "reference_1310": self.reference_1310_spin,
            "hardware": self.connect_hardware_button,
        }
        for issue in issues:
            widget = focus_widgets.get(issue.field_id)
            if widget is not None:
                widget.setFocus()
                break

    def _show_preflight_blocked(self, result):
        issues = result.issues
        reference_only = all(
            issue.category is RunPreflightIssueCategory.REFERENCE
            for issue in issues
        )
        hardware_only = all(
            issue.category is RunPreflightIssueCategory.HARDWARE
            for issue in issues
        )
        if reference_only:
            title = "Reference required"
            intro = "Calculate an authorized reference before starting the run:"
        elif hardware_only:
            title = "Hardware not ready"
            intro = "Connect the required hardware before starting the run:"
        else:
            title = "Hardware test setup incomplete"
            intro = "Complete the following before starting the run:"
        QMessageBox.warning(
            self,
            title,
            "%s\n\n%s" % (intro, self._preflight_issue_details(issues)),
            QMessageBox.Ok,
        )
        self._focus_preflight_issue(issues)

    def _authorize_hardware_start(
        self, *, retest=False, require_station_number=None
    ):
        """Apply role policy to one production start before any side effect."""
        result = self._run_start_preflight(
            require_station_number=require_station_number
        )
        issue_codes = ", ".join(issue.code for issue in result.issues)
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "run.preflight_started",
            admin_mode=self.admin_session.is_active,
            run_number=self.hardware_run_number.value(),
            station_number=self._station_number_value(),
            channel_mode=self.hardware_channel_mode.currentText(),
            retest=retest,
            details=issue_codes,
            status="started",
        )

        if result.non_metadata_issues:
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "run.preflight_blocked",
                admin_mode=self.admin_session.is_active,
                run_number=self.hardware_run_number.value(),
                station_number=self._station_number_value(),
                channel_mode=self.hardware_channel_mode.currentText(),
                retest=retest,
                details=issue_codes,
                status="blocked",
            )
            self._show_preflight_blocked(result)
            return False

        if result.metadata_issues:
            blocking_metadata_issues = tuple(
                issue
                for issue in result.metadata_issues
                if not issue.admin_metadata_bypassable
            )
            if blocking_metadata_issues:
                self._record_support(
                    SupportEventCategory.WORKFLOW,
                    "run.preflight_blocked",
                    admin_mode=self.admin_session.is_active,
                    run_number=self.hardware_run_number.value(),
                    station_number=self._station_number_value(),
                    channel_mode=self.hardware_channel_mode.currentText(),
                    retest=retest,
                    details=issue_codes,
                    status="blocked",
                )
                self._show_preflight_blocked(result)
                return False
            if not self.admin_session.is_active:
                self._record_support(
                    SupportEventCategory.WORKFLOW,
                    "run.preflight_blocked",
                    admin_mode=False,
                    run_number=self.hardware_run_number.value(),
                    station_number=self._station_number_value(),
                    channel_mode=self.hardware_channel_mode.currentText(),
                    retest=retest,
                    details=issue_codes,
                    status="blocked",
                )
                self._show_preflight_blocked(result)
                return False
            if not self.confirm_hardware_setup_complete(result.metadata_issues):
                self._record_support(
                    SupportEventCategory.WORKFLOW,
                    "run.preflight_blocked",
                    admin_mode=True,
                    run_number=self.hardware_run_number.value(),
                    station_number=self._station_number_value(),
                    channel_mode=self.hardware_channel_mode.currentText(),
                    retest=retest,
                    details=issue_codes,
                    status="blocked",
                )
                return False

        self._record_support(
            SupportEventCategory.WORKFLOW,
            "run.preflight_passed",
            admin_mode=self.admin_session.is_active,
            run_number=self.hardware_run_number.value(),
            station_number=self._station_number_value(),
            channel_mode=self.hardware_channel_mode.currentText(),
            retest=retest,
            details=issue_codes,
            status="success",
        )
        return True

    def confirm_hardware_setup_complete(self, metadata_issues=None):
        """Offer the metadata-only bypass to an authenticated administrator."""
        if metadata_issues is None:
            result = self._run_start_preflight()
            metadata_issues = result.metadata_issues
        if not metadata_issues:
            return True
        if not self.admin_session.is_active:
            return False

        missing_metadata = [issue.label for issue in metadata_issues]
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "run.admin_metadata_warning_shown",
            admin_mode=True,
            details=", ".join(missing_metadata),
            status="shown",
        )
        choice = QMessageBox(self)
        choice.setWindowTitle("Hardware test setup incomplete")
        choice.setText("The following metadata is missing:")
        choice.setInformativeText("\n".join("- %s" % item for item in missing_metadata))
        return_button = choice.addButton(
            "Return to Setup",
            QMessageBox.RejectRole,
        )
        continue_button = choice.addButton(
            "Continue Without Metadata",
            QMessageBox.AcceptRole,
        )
        choice.setDefaultButton(return_button)
        choice.exec_()
        if choice.clickedButton() != continue_button:
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "run.admin_returned_to_setup",
                admin_mode=True,
                details=", ".join(missing_metadata),
                status="blocked",
            )
            return False
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "run.admin_continued_without_metadata",
            admin_mode=True,
            choice="continue_without_metadata",
            details=", ".join(missing_metadata),
            status="accepted",
        )
        return True

    def _refresh_database_timing(self):
        if not hasattr(self, "run_timing_label"):
            return
        context = self.database_run_context
        self.timing_history_button.setEnabled(context is not None)
        self.retry_timing_button.setEnabled(bool(self._pending_timing_finish or self._timing_error))
        if context is None:
            self.run_timing_label.setText("Not available for this data source")
            return
        summary = summarize_run_timing(context.run, context.timing_sessions)
        def duration(value):
            return "Not available" if value is None else format_duration(value / 1000)
        self.run_timing_label.setText(
            "Active: %s | Elapsed: %s | Stopped: %s\nSessions: %d | %s%s"
            % (duration(summary.active_duration_ms), duration(summary.elapsed_ms),
               duration(summary.stopped_ms), summary.session_count,
               summary.timing_quality.replace("_", " "),
               (" | Save pending: " + self._timing_error) if self._timing_error else "")
        )
        self.run_timing_label.setToolTip(
            "Active includes cable movement and waiting while testing. Explicit stops are excluded. "
            "Provisional values are last-saved checkpoints; partial/estimated timing is not an exact full-run total."
        )

    def show_test_session_history(self):
        if self.database_run_context is None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Test Session History (UTC)")
        dialog.resize(1000, 420)
        layout = QVBoxLayout(dialog)
        note = QLabel("Read-only saved sessions. Interrupted sessions end at their last durable checkpoint, not at application restart.")
        note.setWordWrap(True)
        layout.addWidget(note)
        table = QTableWidget(0, 6)
        table.setHorizontalHeaderLabels(["Session", "Started (UTC)", "Ended (UTC)", "Active time", "End reason", "Timing quality"])
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        for row, session in enumerate(self.database_run_context.timing_sessions):
            table.insertRow(row)
            values = (
                session.session_id, session.started_at_utc.isoformat(),
                session.ended_at_utc.isoformat() if session.ended_at_utc else "Open",
                format_duration(session.active_duration_ms / 1000),
                session.end_reason or "In progress", session.timing_quality,
            )
            for column, value in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(str(value)))
        table.resizeColumnsToContents()
        table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(table)
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        dialog.exec_()

    def _checkpoint_database_timing(self):
        if self._database_session_clock is not None and self._pending_timing_finish is None:
            self.timing_checkpoint_writer.submit(self._database_session_clock.checkpoint())

    def _timing_checkpoint_saved(self, saved):
        context = self.database_run_context
        if context is None or context.run.run_id != saved.run_id:
            return
        sessions = {s.session_id: s for s in context.timing_sessions}
        current = sessions.get(saved.session_id)
        if current is None or (current.ended_at_utc is None and saved.active_duration_ms >= current.active_duration_ms):
            sessions[saved.session_id] = saved
            self.database_run_context = replace(context, timing_sessions=tuple(sessions.values()))
        if (
            self._pending_timing_finish is None
            and self._database_session_clock is not None
            and self._database_session_clock.client_session_uuid == saved.client_session_uuid
        ):
            self._timing_error = ""
        self._refresh_database_timing()

    def _timing_checkpoint_failed(self, checkpoint, message):
        clock = self._database_session_clock
        if clock is None or clock.client_session_uuid != checkpoint.client_session_uuid:
            return
        self._timing_error = message
        self._record_support(SupportEventCategory.CONNECTION, "database.timing_checkpoint_failed", level=SupportLogLevel.ERROR, error_message=message, status="error")
        self._refresh_database_timing()

    def _save_timing_finish(self, status):
        if self._pending_timing_finish is None:
            checkpoint = self._database_session_clock.stop()
            self._pending_timing_finish = (checkpoint, status)
        return self.retry_timing_save()

    def retry_timing_save(self):
        if self._pending_timing_finish is None:
            self._checkpoint_database_timing()
            return True
        checkpoint, status = self._pending_timing_finish
        self.timing_checkpoint_timer.stop()
        try:
            if self._pending_timing_start is not None:
                clock, partial = self._pending_timing_start
                # Resolve an uncertain start commit using its original UUID.
                started = self.database_workflow.begin_test_session(
                    clock.run_id, clock.client_session_uuid, clock.started_at_utc,
                    partial=partial,
                )
                # SQL DATETIME2(3) may round a zero-duration uncertain start
                # slightly forward. Settle it at that saved precision.
                checkpoint = replace(
                    checkpoint,
                    checkpoint_at_utc=max(checkpoint.checkpoint_at_utc, started.started_at_utc),
                )
                self._pending_timing_finish = (checkpoint, status)
            if status is None:
                self.database_workflow.end_test_session(checkpoint, "stopped")
                context = self.database_workflow.refresh(checkpoint.run_id)
            else:
                context = self.database_workflow.finish_run(checkpoint.run_id, status, timing_checkpoint=checkpoint)
            self._database_session_clock = None
            self._pending_timing_finish = None
            self._pending_timing_start = None
            self._timing_error = ""
            self._apply_database_run_context(context, update_setup=False)
            self._refresh_database_timing()
            self.set_open_csv_available(not self.hardware_run_active)
            return True
        except Exception as error:
            self._timing_error = str(error)
            self._record_support(
                SupportEventCategory.CONNECTION, "database.timing_finish_failed",
                level=SupportLogLevel.ERROR, run_id=checkpoint.run_id,
                completion_status=status or "timing_only",
                error_type=type(error).__name__, error_message=str(error), status="error",
            )
            self._refresh_database_timing()
            self.set_open_csv_available(False)
            QMessageBox.critical(self, "Test timing save failed", "The session's final timing/status is still pending. Accepted readings remain saved. Use Retry Timing Save before continuing or closing.\n%s" % error)
            return False

    def begin_switch_test_session(self, *, partial=False):
        """Start timing one real switch-test session."""
        if self.run_data is None:
            return False
        if self.database_run_context is not None:
            clock = RunSessionClock(self.database_run_context.run.run_id)
            try:
                saved = self.database_workflow.begin_test_session(
                    clock.run_id, clock.client_session_uuid, clock.started_at_utc,
                    partial=partial and not self.database_run_context.timing_sessions,
                )
                if saved.ended_at_utc is not None:
                    raise ValueError("This timing session already ended; start a new session.")
            except ValueError as error:
                QMessageBox.critical(self, "Could not start test timing", "No hardware test was started.\n%s" % error)
                return False
            except Exception as error:
                # The connection may have failed after commit. Keep the UUID
                # and settle this never-acquired session with zero active time.
                self._database_session_clock = clock
                self._pending_timing_start = (
                    clock, partial and not self.database_run_context.timing_sessions
                )
                self._pending_timing_finish = (
                    RunSessionCheckpoint(clock.run_id, clock.client_session_uuid, clock.started_at_utc, 0),
                    "failed",
                )
                self._timing_error = str(error)
                self._refresh_database_timing()
                QMessageBox.critical(self, "Could not start test timing", "No hardware test was started. The database start outcome is uncertain; use Retry Timing Save before trying again.\n%s" % error)
                return False
            self._database_session_clock = clock
            self._timing_checkpoint_saved(saved)
            self._timing_error = ""
            self.timing_checkpoint_timer.start()
        if (
            self.switch_test_timer is None
            or self.switch_test_timer.metadata is not self.run_data.metadata
        ):
            self.switch_test_timer = SwitchTestTimer(
                self.run_data.metadata,
                self.run_data.switch_test_sessions,
            )
        self.switch_test_timer.start_session()
        self.run_data.switch_test_sessions = self.switch_test_timer.sessions
        self.persist_run_metadata()
        return True

    def finish_switch_test_session(self):
        """Stop timing the current real switch-test session and save it."""
        if self._database_session_clock is not None and self._pending_timing_finish is None:
            # Incomplete-coverage/cleanup paths can end acquisition without
            # declaring the run complete. Preserve that lifecycle distinction.
            self._save_timing_finish(None)
        if self.switch_test_timer is None or not self.switch_test_timer.active:
            return
        self.switch_test_timer.stop_session()
        self.run_data.switch_test_sessions = self.switch_test_timer.sessions
        try:
            self.persist_run_metadata()
        except (OSError, ValueError, TypeError) as error:
            self.statusBar().showMessage(
                "Switch timing updated in memory but could not be saved: %s" % error
            )

    def hardware_channel_configuration_ready(self, channel_count):
        self.hardware_session.set_configured_channel_count(channel_count)
        self._refresh_front_panel_channel_count_label()
        if self.hardware_full_pass and not self.hardware_retest:
            try:
                front_panel_count = parse_osx_part_number(
                    self.hardware_part_number.currentText().strip()
                ).front_panel_channel_count
            except ValueError:
                front_panel_count = int(channel_count)
            self._active_planned_channels = tuple(
                range(1, int(front_panel_count) + 1)
            )
            if self.run_data is not None:
                self.run_data.metadata["Channel mode"] = "Full configured pass"
                self.run_data.metadata["Planned channels"] = ",".join(
                    str(channel) for channel in self._active_planned_channels
                )
                self.run_data.metadata["Planned channel count"] = str(front_panel_count)
                self._store_run_status(self._calculate_run_status(include_composite=False))
        self.refresh_run_status(include_composite=False)

    def hardware_continuation_selection_required(
        self,
        channel_count,
        completed_channels,
        default_channel,
    ):
        """Choose where a loaded full-pass run should resume."""
        if self.hardware_worker is None:
            return
        channel, accepted = QInputDialog.getInt(
            self,
            "Continue Existing Run",
            (
                "%d of %d channels already have saved readings.\n"
                "Choose the first channel to measure or retest:"
                % (len(completed_channels), channel_count)
            ),
            default_channel,
            1,
            channel_count,
            1,
        )
        if accepted:
            self._hardware_command("select_resume_channel", channel)
        else:
            self._hardware_command("stop")

    def hardware_channel_selection_required(self, channel_count, completed_channels):
        """Ask for the next channel during an optional manual-order pass."""
        if self.hardware_worker is None:
            return

        completed_count = len(completed_channels)
        if completed_count >= channel_count:
            prompt = (
                "All configured channels have been tested. Enter a channel "
                "to retest, or click Cancel to finish the pass."
            )
        else:
            prompt = (
                "Choose the next channel to test.\n"
                "%d of %d channels have been tested; repeated channels are "
                "allowed."
                % (completed_count, channel_count)
            )

        channel, accepted = QInputDialog.getInt(
            self,
            "Choose next channel",
            prompt,
            1,
            1,
            channel_count,
            1,
        )
        if accepted:
            self._hardware_command("select_next_channel", channel)
        elif completed_count >= channel_count:
            self._hardware_command("finish_manual_pass")
        else:
            self._hardware_command("stop")

    def change_hardware_channel(self):
        """Replace the current uncommitted hardware step with another channel."""
        if self.hardware_worker is None:
            return

        maximum_channel = self.hardware_configured_channel_count or max(
            1, self.hardware_single_channel.maximum()
        )
        current_channel = self.hardware_pending_channel or 1
        channel, accepted = QInputDialog.getInt(
            self,
            "Change Channel",
            "Enter the channel to measure next:",
            current_channel,
            1,
            maximum_channel,
            1,
        )
        if not accepted:
            return

        resume_interrupted = False
        if self.hardware_full_pass and not self.hardware_manual_channel_order:
            choice = QMessageBox(self)
            choice.setWindowTitle("After the channel change")
            choice.setText(
                "After channel %d is written, how should the full pass continue?"
                % channel
            )
            choice.setInformativeText(
                "Continue sequentially from the selected channel, or return to "
                "the channel that was interrupted?"
            )
            sequential_button = choice.addButton(
                "Continue sequentially",
                QMessageBox.AcceptRole,
            )
            resume_button = choice.addButton(
                "Resume interrupted channel",
                QMessageBox.ActionRole,
            )
            cancel_button = choice.addButton(QMessageBox.Cancel)
            choice.setDefaultButton(sequential_button)
            choice.exec_()
            clicked_button = choice.clickedButton()
            if clicked_button is None or clicked_button == cancel_button:
                return
            resume_interrupted = clicked_button == resume_button

        self.hardware_session.clear_pending()
        self.continue_hardware_button.setEnabled(False)
        self.write_hardware_button.setEnabled(False)
        self.change_hardware_channel_button.setEnabled(False)
        self.clear_current_reading(channel, "Changing to channel %d..." % channel)
        self.refresh_table()
        self.demo_channel_label.setText(
            "Changing to channel %d without stopping the run" % channel
        )
        self._record_support(
            SupportEventCategory.OPERATOR,
            "run.channel_change_requested",
            workflow_id=(
                self.current_run_workflow.workflow_id
                if self.current_run_workflow
                else ""
            ),
            logical_channel=channel,
            choice=(
                "resume_interrupted"
                if resume_interrupted
                else "continue_sequentially"
            ),
            status="requested",
        )
        self._hardware_command("change_channel", channel, resume_interrupted)

    def hardware_operator_required(self, channel, physical_port):
        self.hardware_session.set_pending_channel(channel, physical_port)
        self.pending_reading_validation = None
        self.hardware_live_indicator.setVisible(self.live_write_mode_enabled)
        if self.hardware_session.extra_port_active and self.hardware_session.extra_switch_label:
            instruction = "%s extra local port %d — pending" % (
                self.hardware_session.extra_switch_label,
                physical_port,
            )
        elif self.hardware_session.extra_port_active:
            instruction = (
                "SCPI-mapped extra channel %d routed to physical port %d — pending"
                % (channel, physical_port)
                if self.hardware_session.extra_channel_routing_method
                == ExtraChannelRoutingMethod.SCPI_MAPPED.value
                else "Extra physical port %d — pending" % physical_port
            )
        else:
            instruction = (
                "Move cable to this channel; live reading is active"
                if self.live_write_mode_enabled
                else "Move cable, then read values"
            )
        self.clear_current_reading(channel, instruction)
        self.continue_hardware_button.setEnabled(
            not self.live_write_mode_enabled
        )
        self.write_hardware_button.setEnabled(False)
        self.change_hardware_channel_button.setEnabled(
            not self.hardware_session.extra_port_active
        )
        self.refresh_table()
        self.demo_channel_label.setText(
            "Channel %d routed to physical port %d - move cable, then %s"
            % (
                channel,
                physical_port,
                "live reading is active"
                if self.live_write_mode_enabled
                else "read",
            )
        )

    def hardware_extra_port_offer_required(self, front_panel_count, details=None):
        """Offer the optional engineering phase once the required pass is done."""
        details = details or {}
        routing_method = ExtraChannelRoutingMethod.parse(
            details.get("routing_method")
        )
        configured_count = details.get("configured_channel_count")
        if details.get("decision_kind") == "cli_ip_readiness":
            extra_only = bool(details.get("extra_only"))
            readiness = details.get("ip_readiness_state")
            address = details.get("network_address") or "unavailable"
            message = QMessageBox(self)
            message.setIcon(QMessageBox.Warning)
            if readiness == "unassigned":
                message.setWindowTitle("Switch IP address is not configured")
                message.setText(
                    "The switch is still using the unassigned address %s." % address
                )
                message.setInformativeText(
                    "Set the switch IP address with the switch's front-panel control, "
                    "then choose Recheck IP before starting CLI extra-channel testing."
                )
            else:
                message.setWindowTitle("Could not read switch IP address")
                message.setText("The switch IP address could not be read.")
                detail = details.get("error_message") or (
                    "No additional error details were provided."
                )
                message.setInformativeText(
                    "%s\n\nCorrect the switch connection or IP configuration, "
                    "then choose Recheck IP." % detail
                )
            recheck = message.addButton("Recheck IP", QMessageBox.ActionRole)
            stop_text = "Stop Extra Testing" if extra_only else "Finish Run"
            stop = message.addButton(stop_text, QMessageBox.RejectRole)
            message.setDefaultButton(recheck)
            message.setEscapeButton(stop)
            message.exec_()
            retry = message.clickedButton() == recheck
            self._record_support(
                SupportEventCategory.OPERATOR,
                "extra_ports.cli_ip_readiness_decision",
                extra_only=extra_only,
                ip_readiness_state=readiness,
                network_address=address,
                choice=(
                    "recheck_ip"
                    if retry
                    else "stop_extra_testing"
                    if extra_only
                    else "finish_run"
                ),
                routing_method=routing_method.value,
                status="retry_requested" if retry else "stopped",
            )
            self._hardware_command(
                "extra_port_action", "retry_ip_check" if retry else "stop"
            )
            return
        message = QMessageBox(self)
        message.setIcon(QMessageBox.Question)
        message.setWindowTitle("Front-panel testing complete")
        message.setText(
            "All %d front-panel channels have been measured." % front_panel_count
        )
        if routing_method is ExtraChannelRoutingMethod.SCPI_MAPPED:
            first_extra = int(front_panel_count) + 1
            final_extra = int(configured_count)
            message.setInformativeText(
                "The switch reports %d additional SCPI-mapped channels, %d-%d. "
                "Would you like to test them?\n\nRouting method: %s\n\n"
                "Extra-channel readings are used for spare-port and replacement "
                "analysis. They do not count as front-panel channels and are not "
                "written directly to the COC."
                % (
                    final_extra - int(front_panel_count),
                    first_extra,
                    final_extra,
                    routing_method.label,
                )
            )
        else:
            message.setInformativeText(
                "Would you like to test additional physical ports using the "
                "switch's engineering interface?\n\nRouting method: %s\n\n"
                "Extra-port readings are used for spare-port and replacement "
                "analysis. They do not count as front-panel channels and are not "
                "written directly to the COC."
                % routing_method.label
            )
        test_button = message.addButton("Test Extra Ports", QMessageBox.ActionRole)
        finish_button = message.addButton("Finish Run", QMessageBox.AcceptRole)
        message.setDefaultButton(finish_button)
        message.setEscapeButton(finish_button)
        message.exec_()
        enabled = message.clickedButton() == test_button
        self._record_support(
            SupportEventCategory.OPERATOR,
            "extra_ports.offer_decision",
            front_panel_channel_count=front_panel_count,
            configured_channel_count=configured_count,
            routing_method=routing_method.value,
            choice="test_extra_ports" if enabled else "finish_run",
            status="accepted" if enabled else "declined",
        )
        self._hardware_command("choose_extra_port_testing", enabled)

    def hardware_extra_port_phase_changed(self, status, candidate, details):
        highest = (details or {}).get("highest_confirmed_extra_port")
        routing_method = ExtraChannelRoutingMethod.parse(
            (details or {}).get("routing_method")
        )
        self.hardware_session.set_extra_port_phase(
            status,
            candidate,
            highest,
            routing_method,
        )
        self.hardware_session.extra_switch_label = (details or {}).get("switch")
        active = status == ExtraPortPhaseStatus.IN_PROGRESS.value
        self.write_hardware_button.set_title(
            "Write & Continue" if active else "Write IL"
        )
        self.retry_extra_port_button.setText(
            "Retry Current Channel"
            if routing_method is ExtraChannelRoutingMethod.SCPI_MAPPED
            else "Retry Current Port"
        )
        for button in (self.retry_extra_port_button, self.stop_extra_testing_button):
            button.setVisible(active)
            button.setEnabled(active)
        cli_active = active and routing_method is ExtraChannelRoutingMethod.CLI_DIRECT
        self.no_more_extra_ports_button.setVisible(cli_active)
        self.no_more_extra_ports_button.setEnabled(cli_active)
        if active:
            self.change_hardware_channel_button.setEnabled(False)
            self.statusBar().showMessage(
                "%s extra local port %d — pending"
                % (self.hardware_session.extra_switch_label, candidate)
                if self.hardware_session.extra_switch_label
                else "%s %d — pending"
                % (
                    "SCPI-mapped extra channel"
                    if routing_method is ExtraChannelRoutingMethod.SCPI_MAPPED
                    else "Extra physical port",
                    candidate,
                )
            )
        elif status == ExtraPortPhaseStatus.SAFETY_CEILING_REACHED.value:
            self.statusBar().showMessage(
                "Internal extra-port safety limit reached; front-panel readings remain saved."
            )
        elif (details or {}).get("reason") in (
            "multi_board_unit",
            "board_layout_unavailable",
        ):
            self.statusBar().showMessage(
                "Front-panel testing complete; extra physical ports were not "
                "offered. %s" % (details or {}).get("message", "")
            )
        elif (details or {}).get("reason") == "no_scpi_mapped_extra_channels":
            self.statusBar().showMessage(
                "Front-panel testing complete; no additional SCPI-mapped channels "
                "are configured."
            )
        elif (
            (details or {}).get("reason")
            == "all_scpi_mapped_extra_channels_measured"
        ):
            self.statusBar().showMessage(
                "All configured SCPI-mapped extra channels already have accepted "
                "measurements."
            )

    def hardware_extra_port_confirmation_required(self, candidate, result):
        message = QMessageBox(self)
        message.setIcon(QMessageBox.Warning)
        message.setWindowTitle("Physical-port route unverified")
        message.setText(
            "The command for physical port %d was sent, but the route was not verified."
            % candidate
        )
        message.setInformativeText(self._extra_port_confirmation_detail(result))
        proceed = message.addButton("Proceed Unverified", QMessageBox.ActionRole)
        retry = message.addButton("Retry Current Port", QMessageBox.ActionRole)
        no_more = message.addButton("No More Physical Ports", QMessageBox.DestructiveRole)
        stop = message.addButton("Stop Extra Testing", QMessageBox.RejectRole)
        message.setDefaultButton(stop)
        message.setEscapeButton(stop)
        message.exec_()
        clicked = message.clickedButton()
        action = (
            "proceed_unverified"
            if clicked == proceed
            else "retry"
            if clicked == retry
            else "no_more"
            if clicked == no_more
            else "stop"
        )
        self._hardware_command("extra_port_action", action)

    @staticmethod
    def _extra_port_confirmation_detail(result):
        detail = result.detail or "No recognized acknowledgement was received."
        if result.response_type == "binary" and result.response_hex:
            detail += "\nResponse: %s" % result.response_hex
        return "%s\n\nProceed only if you have independently confirmed the route." % detail

    def hardware_extra_port_issue(self, candidate, issue_kind, detail):
        if issue_kind == "safety_ceiling":
            QMessageBox.warning(self, "Internal extra-port safety limit reached", detail)
            self._hardware_command("extra_port_action", "stop")
            return
        routing_method = ExtraChannelRoutingMethod.parse(
            self.hardware_session.extra_channel_routing_method
        )
        message = QMessageBox(self)
        message.setIcon(QMessageBox.Warning)
        if routing_method is ExtraChannelRoutingMethod.SCPI_MAPPED:
            message.setWindowTitle("SCPI-mapped extra channel was not saved")
            message.setText("Mapped channel %d was not saved." % candidate)
            message.setInformativeText(
                "%s\n\nThe configured channel could not be routed, verified, or "
                "measured. Correct the switch configuration or retry the channel."
                % detail
            )
            retry = message.addButton(
                "Retry Current Channel", QMessageBox.ActionRole
            )
            no_more = None
        else:
            message.setWindowTitle("Extra physical port could not be confirmed")
            message.setText("Physical port %d was not saved." % candidate)
            message.setInformativeText(
                "%s\n\nThis can mean the port is not installed, the optical "
                "connection is not ready, or routing was not confirmed." % detail
            )
            retry = message.addButton("Retry Current Port", QMessageBox.ActionRole)
            no_more = message.addButton(
                "No More Physical Ports", QMessageBox.DestructiveRole
            )
        stop = message.addButton("Stop Extra Testing", QMessageBox.RejectRole)
        message.setDefaultButton(stop)
        message.setEscapeButton(stop)
        message.exec_()
        clicked = message.clickedButton()
        action = (
            "retry"
            if clicked == retry
            else "no_more"
            if no_more is not None and clicked == no_more
            else "stop_failed"
        )
        self._hardware_command("extra_port_action", action)

    def retry_extra_port(self):
        self._discard_extra_port_provisional("retry")

    def no_more_extra_ports(self):
        self._discard_extra_port_provisional("no_more")

    def stop_extra_testing(self):
        self._discard_extra_port_provisional("stop")

    def _discard_extra_port_provisional(self, action):
        if not self.hardware_session.extra_port_active:
            return
        candidate = self.hardware_session.extra_port_candidate
        self.database_pending_measurement = None
        self.hardware_session.clear_pending()
        self.pending_reading_validation = None
        self.continue_hardware_button.setEnabled(False)
        self.write_hardware_button.setEnabled(False)
        self._record_support(
            SupportEventCategory.OPERATOR,
            "extra_ports.provisional_discarded",
            logical_channel=(
                candidate
                if self.hardware_session.extra_channel_routing_method
                == ExtraChannelRoutingMethod.SCPI_MAPPED.value
                else None
            ),
            physical_port=candidate,
            routing_method=self.hardware_session.extra_channel_routing_method,
            choice=action,
            reading_state="discarded",
            status="requested",
        )
        self._hardware_command("extra_port_action", action)

    def continue_hardware(self):
        if (
            self.hardware_worker is not None
            and self.continue_hardware_button.isEnabled()
        ):
            self.continue_hardware_button.setEnabled(False)
            self.change_hardware_channel_button.setEnabled(False)
            if self.hardware_pending_reading is None:
                self._record_support(
                    SupportEventCategory.OPERATOR,
                    "measurement.read_requested",
                    workflow_id=(
                        self.current_run_workflow.workflow_id
                        if self.current_run_workflow
                        else ""
                    ),
                    logical_channel=self.hardware_pending_channel,
                    status="requested",
                )
                self._hardware_command("continue_current")
            else:
                self._record_support(
                    SupportEventCategory.OPERATOR,
                    "measurement.repeat_requested",
                    workflow_id=(
                        self.current_run_workflow.workflow_id
                        if self.current_run_workflow
                        else ""
                    ),
                    logical_channel=self.hardware_pending_channel,
                    repeated_reading=True,
                    status="requested",
                )
                self._hardware_command("read_current")

    def write_hardware(self):
        if self.hardware_pending_reading is not None:
            wavelengths = self.measurement_configuration.opm_wavelengths_nm
            validation = validate_insertion_loss(
                {
                    wavelengths[0]: self.hardware_pending_reading[2],
                    wavelengths[1]: self.hardware_pending_reading[3],
                },
                wavelengths,
            )
            if not validation.valid:
                self._record_negative_loss_write_attempt(validation)
                QMessageBox.warning(
                    self,
                    "Invalid insertion-loss reading",
                    self._negative_loss_message(validation),
                )
                self.write_hardware_button.setEnabled(False)
                return False
        if (
            self.database_workflow is not None
            and self.hardware_controller.is_active
        ):
            return self._request_database_write()
        return self._commit_and_advance_hardware()

    def _request_database_write(self):
        """Ask the worker to lock the displayed sample before saving it."""
        if self._database_write_request_in_flight:
            self._record_support(
                SupportEventCategory.OPERATOR,
                "measurement.write_click_ignored",
                logical_channel=self.hardware_pending_channel,
                reason="persistence_request_in_flight",
                status="ignored",
            )
            return False
        provisional = self._database_persistence_payload
        if (
            provisional is not None
            and self._database_persistence_waiting_for_ack
        ):
            if self._active_band_readback:
                self._database_write_request_in_flight = True
                self.write_hardware_button.setEnabled(False)
                self._hardware_command("write_current", provisional)
                return True
            # The worker is already blocked on this token after a prior
            # database failure. Retry persistence directly; sending another
            # write decision would be interpreted as an invalid command while
            # the worker is waiting for the acknowledgement.
            return self._persist_database_payload(provisional)
        if provisional is None:
            # The combined payload is required for a database-backed live
            # write.  This also protects against a token arriving after the
            # legacy four-value reading signal.
            self._record_support(
                SupportEventCategory.MEASUREMENT,
                "measurement.write_rejected_not_ready",
                logical_channel=self.hardware_pending_channel,
                reason="provisional_measurement_token_not_ready",
                status="rejected",
            )
            self.write_hardware_button.setEnabled(False)
            return False
        self._database_write_request_in_flight = True
        self.write_hardware_button.setEnabled(False)
        self.continue_hardware_button.setEnabled(False)
        self.change_hardware_channel_button.setEnabled(False)
        self._hardware_command("write_current", provisional)
        return True

    def hardware_persistence_requested(self, provisional):
        """Persist the exact sample after the worker accepts its token."""
        if not isinstance(provisional, ProvisionalMeasurement):
            return
        self._database_persistence_payload = provisional
        self._database_persistence_waiting_for_ack = True
        self._persist_database_payload(provisional)

    def _persist_database_payload(self, provisional):
        """Commit a worker-locked payload and acknowledge it after success."""
        self._database_write_request_in_flight = True
        try:
            committed = self.commit_hardware_reading(provisional)
        except Exception as error:
            self._database_write_request_in_flight = False
            QMessageBox.critical(
                self,
                "Could not save reading",
                "The reading was not committed to the run:\n%s\n\n"
                "The completed reading is still pending. Correct the database "
                "problem, then press Write IL again to retry it." % error,
            )
            self.write_hardware_button.setEnabled(True)
            return False
        if not committed:
            self._database_write_request_in_flight = False
            self.write_hardware_button.setEnabled(False)
            return False
        acknowledgement = self._last_measurement_acknowledgement
        if acknowledgement is None:
            self._database_write_request_in_flight = False
            self.write_hardware_button.setEnabled(True)
            return False
        self._database_persistence_payload = None
        self._database_write_request_in_flight = False
        self._database_persistence_waiting_for_ack = False
        self.continue_hardware_button.setEnabled(False)
        self.write_hardware_button.setEnabled(False)
        self.change_hardware_channel_button.setEnabled(False)
        self._hardware_command(
            "acknowledge_persisted_measurement",
            acknowledgement,
        )
        return True

    def hardware_persistence_request_rejected(self, provisional, reason):
        """Discard a stale write request and wait for the current sample."""
        if not isinstance(provisional, ProvisionalMeasurement):
            return
        current_token = self.hardware_pending_token
        self._database_write_request_in_flight = False
        self._database_persistence_waiting_for_ack = False
        if current_token is None or current_token == provisional.token:
            self._database_persistence_payload = None
            self.hardware_pending_token = None
            self.write_hardware_button.setEnabled(False)
            self.demo_channel_label.setText(
                "Reading refreshed before it could be saved; waiting for the "
                "current reading"
            )
        self._record_support(
            SupportEventCategory.MEASUREMENT,
            "measurement.persistence_request_rejected",
            operation_id=provisional.token.operation_id,
            measurement_uuid=str(provisional.token.measurement_uuid),
            logical_channel=provisional.token.logical_channel,
            physical_port=provisional.token.physical_port,
            reason=reason,
            status="rejected",
        )

    def _commit_and_advance_hardware(self):
        """Save a pending reading and let the worker continue to the next step."""
        if (
            self.database_workflow is not None
            and self.hardware_controller.is_active
        ):
            return self._request_database_write()
        if self.hardware_worker is None or self.hardware_pending_reading is None:
            return False
        if self.database_workflow is not None:
            # Establish the worker's write-wait state before performing the
            # synchronous UI/database commit.  The matching acknowledgement
            # below then releases the worker only after the commit succeeds.
            self._hardware_command("write_current")
        try:
            committed = self.commit_hardware_reading()
        except Exception as error:
            QMessageBox.critical(
                self,
                "Could not save reading",
                "The reading was not committed to the run:\n%s\n\n"
                "The completed reading is still pending. Correct the database "
                "problem, then press Write IL again to retry it." % error,
            )
            self.write_hardware_button.setEnabled(True)
            return False
        if not committed:
            return False
        self.continue_hardware_button.setEnabled(False)
        self.write_hardware_button.setEnabled(False)
        self.change_hardware_channel_button.setEnabled(False)
        if self.database_workflow is not None:
            acknowledgement = getattr(self, "_last_measurement_acknowledgement", None)
            if acknowledgement is None:
                # A database-backed worker always supplies a token.  Keep a
                # safe fallback for lightweight tests and older injected
                # workers; it still cannot advance a strict worker unless the
                # identifiers match.
                self.write_hardware_button.setEnabled(True)
                return False
            self._hardware_command(
                "acknowledge_persisted_measurement",
                acknowledgement,
            )
        else:
            self._hardware_command("write_current")
        return True

    def _hardware_command(self, command, *args):
        """Send a worker command through the controller when it owns the run.

        The fallback preserves lightweight UI tests and compatibility with
        older callers that inject a fake worker directly.
        """
        if self.hardware_controller.is_active:
            return getattr(self.hardware_controller, command)(*args)
        if self.hardware_worker is not None:
            return getattr(self.hardware_worker, command)(*args)
        return None

    def commit_hardware_reading(self, provisional_measurement=None):
        if isinstance(provisional_measurement, ProvisionalMeasurement):
            token = provisional_measurement.token
            self.hardware_pending_reading = (
                token.logical_channel,
                token.physical_port,
                provisional_measurement.first_loss_db,
                provisional_measurement.second_loss_db,
            )
            self.hardware_pending_token = token
        channel, physical_port, first_loss, second_loss = self.hardware_pending_reading
        if self.run_data is None:
            return False
        configuration = self.measurement_configuration
        wavelengths = configuration.opm_wavelengths_nm
        losses = {wavelengths[0]: first_loss, wavelengths[1]: second_loss}
        validation = validate_insertion_loss(losses, wavelengths)
        if not validation.valid:
            self._record_negative_loss_write_attempt(validation)
            return False
        token = self.hardware_pending_token
        if token is None:
            # Direct UI/test callers may not have a worker token.  Generate a
            # stable token once and reuse it across database retries.
            fallback_uuid = uuid.uuid4()
            token = PendingMeasurementToken(
                operation_id="measurement-" + fallback_uuid.hex,
                measurement_uuid=fallback_uuid,
                run_id=(
                    self.database_run_context.run.run_id
                    if self.database_run_context is not None
                    else None
                ),
                logical_channel=int(channel),
                physical_port=int(physical_port),
            )
            self.hardware_pending_token = token
        if (
            token.logical_channel != int(channel)
            or token.physical_port != int(physical_port)
            or (
                self.database_run_context is not None
                and token.run_id is not None
                and token.run_id != self.database_run_context.run.run_id
            )
        ):
            raise RuntimeError(
                "The displayed measurement no longer matches the active run. "
                "Take a new reading before writing it."
            )
        record = MeasurementRecord.from_wavelengths(
            channel,
            losses,
            physical_port=physical_port,
            reference_snapshot=(
                dict(self.active_run_reference_snapshot)
                if self.active_run_reference_snapshot
                else None
            ),
            wavelength_mode=configuration.wavelength_profile.code,
            measurement_classification=configuration.classification.value,
            source_wavelengths_nm=configuration.source_wavelengths_nm,
            source_ids=configuration.source_ids,
        )
        if self.database_workflow is not None:
            if self.database_run_context is None:
                raise RuntimeError(
                    "No database run is active; the reading was not accepted."
                )
            front_panel_count = self.database_run_context.run.front_panel_channel_count
            switch_extra = getattr(token, "run_switch_id", None) is not None
            is_extra_candidate = switch_extra or (
                front_panel_count is not None
                and int(channel) > int(front_panel_count)
            )
            if not is_extra_candidate:
                routing = self.database_workflow.replacements.load_assignment(
                    self.database_run_context.run.assignment_id
                )
                current_map = {
                    item.logical_channel: item.effective_physical_port
                    for item in routing.channel_map
                }
                expected_physical_port = int(
                    current_map.get(int(channel), int(channel))
                )
                if expected_physical_port != int(physical_port):
                    self._record_support(
                        SupportEventCategory.PERSISTENCE,
                        "measurement.mapping_changed_before_commit",
                        logical_channel=channel,
                        routed_physical_port=physical_port,
                        current_effective_physical_port=expected_physical_port,
                        assignment_id=self.database_run_context.run.assignment_id,
                        status="rejected",
                    )
                    raise RuntimeError(
                        "The documented mapping for logical channel %d changed "
                        "from physical port %d to %d before this reading was saved. "
                        "Take a new reading using the current mapping."
                        % (channel, physical_port, expected_physical_port)
                    )
            run_switch_id = local_port = None
            if switch_extra:
                # A switch extra port: physical_port is that switch's local port.
                run_switch_id, local_port = int(token.run_switch_id), int(physical_port)
            elif self.database_run_context.is_multi_switch and not is_extra_candidate:
                owner = run_switch_for_port(
                    self.database_run_context.run_switches, physical_port
                )
                if owner is None:
                    raise ValueError(
                        "Channel %s (port %s) is not served by any switch of this run."
                        % (channel, physical_port)
                    )
                run_switch_id = owner.run_switch_id
                local_port = owner.local_port_for(physical_port)
                eligibility = self.database_run_context.multi_switch_eligibility
                if eligibility is not None:
                    # A recorded replacement moves the channel to another
                    # local port of the same switch (D16, D17).
                    local_port = eligibility.local_port_for(physical_port, local_port)
            if self.database_pending_measurement is None:
                self.database_pending_measurement = (
                    self.database_workflow.measurements.prepare_measurement(
                        run_id=self.database_run_context.run.run_id,
                        logical_channel=(None if is_extra_candidate else channel),
                        physical_port=physical_port,
                        measurement_role=(
                            MEASUREMENT_ROLE_EXTRA_CANDIDATE
                            if is_extra_candidate
                            else MEASUREMENT_ROLE_LOGICAL_CHANNEL
                        ),
                        wavelength_1_nm=wavelengths[0],
                        wavelength_1_il_db=first_loss,
                        wavelength_2_nm=wavelengths[1],
                        wavelength_2_il_db=second_loss,
                        reference_snapshot=(
                            dict(self.active_run_reference_snapshot)
                            if self.active_run_reference_snapshot
                            else {}
                        ),
                        written_by=(
                            self._operator_initials()
                            or self.run_data.metadata.get("Tested by", "")
                        ),
                        measurement_uuid=token.measurement_uuid,
                        run_switch_id=run_switch_id,
                        local_port=local_port,
                    )
                )
            self._last_measurement_acknowledgement = None
            self._record_support(
                SupportEventCategory.MEASUREMENT,
                "measurement.commit_started",
                operation_id=token.operation_id,
                measurement_uuid=str(token.measurement_uuid),
                logical_channel=channel,
                physical_port=physical_port,
                status="started",
            )
            try:
                _, context = self.database_workflow.commit_measurement(
                    self.database_pending_measurement
                )
            except Exception as error:
                self._record_support(
                    SupportEventCategory.MEASUREMENT,
                    "measurement.commit_failed",
                    operation_id=token.operation_id,
                    measurement_uuid=str(token.measurement_uuid),
                    logical_channel=channel,
                    physical_port=physical_port,
                    error_type=type(error).__name__,
                    error_message=str(error),
                    status="error",
                )
                raise
            measurement_uuid = str(
                self.database_pending_measurement.measurement_uuid
            )
            self._apply_database_run_context(context, update_setup=False)
            if switch_extra:
                committed = next(
                    item
                    for item in context.snapshot.switch_extras
                    if str(item.measurement_uuid) == measurement_uuid
                )
                attempt = SimpleNamespace(
                    attempt_id=measurement_uuid,
                    attempt_number=committed.attempt_number,
                    replaces_attempt_id=None,
                )
                self._refresh_switch_extras_view()
            else:
                attempt = next(
                    item
                    for item in self.run_data.measurement_attempts
                    if item.attempt_id == measurement_uuid
                )
            self._checkpoint_database_timing()
            self._record_support(
                SupportEventCategory.MEASUREMENT,
                "measurement.commit_succeeded",
                operation_id=token.operation_id,
                measurement_uuid=measurement_uuid,
                logical_channel=channel,
                physical_port=physical_port,
                attempt_number=attempt.attempt_number,
                status="success",
            )
            if is_extra_candidate:
                self._record_support(
                    SupportEventCategory.MEASUREMENT,
                    "measurement.extra_candidate_confirmed",
                    operation_id=token.operation_id,
                    measurement_uuid=measurement_uuid,
                    assignment_id=self.database_run_context.run.assignment_id,
                    run_id=self.database_run_context.run.run_id,
                    physical_port=physical_port,
                    status="success",
                )
            self._last_measurement_acknowledgement = (
                MeasurementPersistenceAcknowledgement(
                    operation_id=token.operation_id,
                    measurement_uuid=token.measurement_uuid,
                    run_id=self.database_run_context.run.run_id,
                    logical_channel=int(channel),
                    physical_port=int(physical_port),
                    attempt_number=int(attempt.attempt_number),
                )
            )
        else:
            attempt = self._accept_measurement_record(record)
        self._record_support(
            SupportEventCategory.MEASUREMENT,
            "measurement.written",
            workflow_id=(
                self.current_run_workflow.workflow_id
                if self.current_run_workflow
                else ""
            ),
            run_number=self.run_data.metadata.get("Run number"),
            unit_serial=self.run_data.metadata.get("Main board serial"),
            switch_serial=self.run_data.metadata.get("Switch serial"),
            operator_initials=self.run_data.metadata.get("Tested by"),
            logical_channel=channel,
            physical_port=physical_port,
            wavelength_mode=configuration.wavelength_profile.code,
            first_wavelength_nm=wavelengths[0],
            first_loss_db=first_loss,
            second_wavelength_nm=wavelengths[1],
            second_loss_db=second_loss,
            measurement_classification=configuration.classification.value,
            attempt_id=attempt.attempt_id,
            operation_id=token.operation_id,
            measurement_uuid=str(token.measurement_uuid),
            database_run_id=(
                self.database_run_context.run.run_id
                if self.database_run_context is not None
                else None
            ),
            attempt_number=attempt.attempt_number,
            replaces_attempt_id=attempt.replaces_attempt_id,
            retest=attempt.attempt_number > 1,
            reading_state="written",
            both_wavelengths_complete=True,
            measurement_count=len(self.run_data.measurements),
            status="success",
        )
        self.hardware_session.clear_pending()
        self.refresh_analysis()
        if getattr(token, "run_switch_id", None) is None:
            self.scroll_to_channel(channel)
        return True

    def _accept_measurement_record(self, record, *, write_context="initial"):
        """Append one accepted reading and atomically save its latest projection."""
        if self.run_data is None:
            raise ValueError("No run is loaded.")
        prior = latest_attempt_for_channel(
            self.run_data.measurement_attempts,
            record.channel,
        )
        attempt = new_measurement_attempt(
            record,
            prior=prior,
            operator_initials=(
                self._operator_initials()
                or self.run_data.metadata.get("Tested by", "")
            ),
            write_context=write_context,
            run_id=(
                self.run_recorder.run_id
                if self.run_recorder is not None
                else str(Path(self.run_data.source_path).resolve())
            ),
        )
        updated_measurements = [
            existing
            for existing in self.run_data.measurements
            if existing.channel != record.channel
        ]
        updated_measurements.append(record)
        updated_measurements.sort(key=lambda existing: existing.channel)
        updated_attempts = [
            existing
            for existing in self.run_data.measurement_attempts
        ]
        updated_attempts.append(attempt)
        self.run_data.measurements = updated_measurements
        self.run_data.measurement_attempts = updated_attempts
        self.run_data.attempts = [attempt.as_dict() for attempt in updated_attempts]
        self._store_run_status(
            self._calculate_run_status(include_composite=False)
        )
        if self.run_recorder is not None:
            self.run_recorder.metadata = dict(self.run_data.metadata)
            self.run_recorder.save(
                updated_measurements,
                measurement_attempts=updated_attempts,
            )
        return attempt

    def show_keybind_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Keybinds")
        layout = QGridLayout(dialog)
        layout.addWidget(QLabel("Read IL Values:"), 0, 0)
        read_edit = QKeySequenceEdit(self.continue_shortcut.key())
        layout.addWidget(read_edit, 0, 1)
        layout.addWidget(QLabel("Write IL Values:"), 1, 0)
        write_edit = QKeySequenceEdit(self.write_shortcut.key())
        layout.addWidget(write_edit, 1, 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.Save | QDialogButtonBox.Cancel,
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons, 2, 0, 1, 2)
        if dialog.exec_() == QDialog.Accepted:
            self.settings.setValue("continue_key", read_edit.keySequence().toString())
            self.settings.setValue("write_key", write_edit.keySequence().toString())
            self.update_shortcuts()

    def update_shortcuts(self):
        """Apply and persist the operator-configured action shortcuts."""
        # Clear each Python reference before scheduling Qt's deferred object
        # deletion. In particular, the keypad-Enter alias is only recreated
        # for the Return binding; retaining its old wrapper caused a crash
        # when a user changed Return -> - -> Enter across dialog saves.
        old_continue_shortcut = self.continue_shortcut
        self.continue_shortcut = None
        if old_continue_shortcut is not None:
            old_continue_shortcut.deleteLater()

        old_keypad_shortcut = self.keypad_enter_shortcut
        self.keypad_enter_shortcut = None
        if old_keypad_shortcut is not None:
            old_keypad_shortcut.deleteLater()

        old_write_shortcut = getattr(self, "write_shortcut", None)
        self.write_shortcut = None
        if old_write_shortcut is not None:
            old_write_shortcut.deleteLater()

        continue_key = self.settings.value(
            "continue_key",
            DEFAULT_READ_SHORTCUT,
        )
        # Older builds used the Qt keypad-Enter name as the default. Treat
        # that exact saved value as the normal keyboard Enter/Return shortcut
        # so existing users receive the corrected binding automatically.
        if continue_key == KEYPAD_ENTER_SHORTCUT:
            continue_key = DEFAULT_READ_SHORTCUT
            self.settings.setValue("continue_key", continue_key)

        self.continue_shortcut = QShortcut(
            QKeySequence(continue_key),
            self,
        )
        self.continue_shortcut.setContext(Qt.ApplicationShortcut)
        self.continue_shortcut.activated.connect(self.continue_hardware)
        # Keep keypad Enter useful when the configured read shortcut is the
        # normal keyboard Enter/Return key.
        if QKeySequence(continue_key) == QKeySequence(DEFAULT_READ_SHORTCUT):
            self.keypad_enter_shortcut = QShortcut(
                QKeySequence(KEYPAD_ENTER_SHORTCUT),
                self,
            )
            self.keypad_enter_shortcut.setContext(Qt.ApplicationShortcut)
            self.keypad_enter_shortcut.activated.connect(self.continue_hardware)
        self.write_shortcut = QShortcut(
            QKeySequence(self.settings.value("write_key", "+")),
            self,
        )
        self.write_shortcut.setContext(Qt.ApplicationShortcut)
        self.write_shortcut.activated.connect(self.write_hardware)
        self.write_shortcut.setEnabled(True)
        self.settings.setValue(
            "continue_key",
            self.continue_shortcut.key().toString(),
        )
        self.settings.setValue(
            "write_key",
            self.write_shortcut.key().toString(),
        )
        self.continue_hardware_button.set_shortcut(self.continue_shortcut.key())
        self.write_hardware_button.set_shortcut(self.write_shortcut.key())
        self._apply_run_mode_controls()

    def hardware_reading_ready(self, channel, _physical_port, loss_1310, loss_1550):
        """Present a legacy reading that has no atomic worker token."""
        self._present_hardware_reading(
            channel,
            _physical_port,
            loss_1310,
            loss_1550,
            token=None,
        )

    def hardware_provisional_measurement_ready(self, provisional):
        """Present one reading and its worker identity as an atomic payload."""
        if not isinstance(provisional, ProvisionalMeasurement):
            return
        token = provisional.token
        if (
            token.logical_channel <= 0
            or token.physical_port <= 0
        ):
            self._record_support(
                SupportEventCategory.MEASUREMENT,
                "measurement.token_mismatch",
                level=SupportLogLevel.ERROR,
                operation_id=token.operation_id,
                logical_channel=token.logical_channel,
                physical_port=token.physical_port,
                reason="invalid_provisional_identity",
                status="error",
            )
            return
        self._database_persistence_payload = (
            provisional if self.database_workflow is not None else None
        )
        self._database_write_request_in_flight = False
        self._present_hardware_reading(
            token.logical_channel,
            token.physical_port,
            provisional.first_loss_db,
            provisional.second_loss_db,
            token=token,
        )

    def _present_hardware_reading(
        self,
        channel,
        _physical_port,
        loss_1310,
        loss_1550,
        *,
        token=None,
    ):
        wavelengths = self.measurement_configuration.opm_wavelengths_nm
        try:
            self.database_pending_measurement = None
            self.hardware_pending_token = token
            self._last_measurement_acknowledgement = None
            self.hardware_session.set_pending_reading(
                channel,
                _physical_port,
                loss_1310,
                loss_1550,
            )
            validation = validate_insertion_loss(
                {wavelengths[0]: loss_1310, wavelengths[1]: loss_1550},
                wavelengths,
            )
        except Exception as error:
            # A completed sample must not leave the UI looking as if it is
            # still measuring if presentation/validation fails.
            self.hardware_session.clear_pending()
            self.pending_reading_validation = None
            self.clear_current_reading(
                channel,
                "Measurement completed but could not be processed",
            )
            self.continue_hardware_button.setEnabled(False)
            self.write_hardware_button.setEnabled(False)
            self.change_hardware_channel_button.setEnabled(False)
            self.hardware_live_indicator.setVisible(False)
            self._record_support(
                SupportEventCategory.MEASUREMENT,
                "measurement.completed_processing_failed",
                level=SupportLogLevel.ERROR,
                logical_channel=channel,
                physical_port=_physical_port,
                wavelength_mode=(
                    self.measurement_configuration.wavelength_profile.code
                ),
                opm_wavelengths_nm=list(wavelengths),
                error_type=type(error).__name__,
                error_message=str(error),
                stack_trace=traceback.format_exc(),
                status="error",
            )
            QMessageBox.critical(
                self,
                "Measurement could not be displayed",
                "The hardware completed the reading, but Light Workbench "
                "could not process it. The reading was not written.\n\n"
                "Stop this run and contact engineering support if the problem "
                "continues.\n\nTechnical error: %s" % error,
            )
            return
        self.pending_reading_validation = validation
        self._record_support(
            SupportEventCategory.MEASUREMENT,
            "measurement.presented",
            workflow_id=(
                self.current_run_workflow.workflow_id
                if self.current_run_workflow
                else ""
            ),
            logical_channel=channel,
            physical_port=_physical_port,
            wavelength_mode=self.measurement_configuration.wavelength_profile.code,
            first_wavelength_nm=wavelengths[0],
            first_loss_db=loss_1310,
            second_wavelength_nm=wavelengths[1],
            second_loss_db=loss_1550,
            measurement_classification=(
                self.measurement_configuration.classification.value
            ),
            reading_state="temporary",
            both_wavelengths_complete=True,
            validation_reason=validation.reason,
            invalid_wavelength=",".join(
                str(value) for value in validation.invalid_wavelengths
            ),
            status="success" if validation.valid else "warning",
        )
        self.set_current_reading_channel(channel)
        self.current_loss_1310 = loss_1310
        self.current_loss_1550 = loss_1550
        self.refresh_current_reading()
        if not validation.valid:
            self.reading_status_label.setText(
                "Invalid negative loss - check the reference or current connection"
            )
            self._refresh_reading_status_color()
        self.demo_1310_label.setText("%d nm: %.4f dB" % (wavelengths[0], loss_1310))
        self.demo_1550_label.setText("%d nm: %.4f dB" % (wavelengths[1], loss_1550))
        self.continue_hardware_button.setEnabled(not self.live_write_mode_enabled)
        self.write_hardware_button.setEnabled(validation.valid)
        self.change_hardware_channel_button.setEnabled(
            not self.hardware_session.extra_port_active
        )
        self.hardware_live_indicator.setVisible(self.live_write_mode_enabled)
        if validation.valid:
            self.demo_channel_label.setText(
                "Channel %d live reading - write when ready" % channel
                if self.live_write_mode_enabled
                else "Channel %d measured - read again or write values" % channel
            )
        else:
            self.demo_channel_label.setText(
                "Invalid negative loss - check the reference or current connection"
            )
        self.refresh_pending_table_row()
        # In Live Write Mode the table may receive many readings before the
        # operator accepts one. Keep the operator's current scroll position
        # until Write IL commits the pending reading.
        if not self.live_write_mode_enabled:
            self.scroll_to_channel(channel)

    @staticmethod
    def _negative_loss_message(validation):
        details = []
        if validation.rounded_losses:
            for wavelength in validation.invalid_wavelengths:
                details.append(
                    "%d nm insertion loss: %.4f dB"
                    % (wavelength, validation.rounded_losses[wavelength])
                )
        return (
            "Negative insertion loss was detected. This indicates that the "
            "reference or the current measurement may be incorrect.\n\n%s\n\n"
            "Check the cable connection and reference, then retest."
            % ("\n".join(details) or "Check both wavelength values.")
        )

    def _record_negative_loss_write_attempt(self, validation):
        self._record_support(
            SupportEventCategory.OPERATOR,
            "measurement.write_rejected_negative_loss",
            workflow_id=(
                self.current_run_workflow.workflow_id
                if self.current_run_workflow
                else ""
            ),
            logical_channel=self.hardware_pending_channel,
            physical_port=self.hardware_pending_physical_port,
            validation_reason=validation.reason,
            invalid_wavelength=",".join(
                str(value) for value in validation.invalid_wavelengths
            ),
            status="rejected",
        )
    def hardware_progress_changed(self, current, total):
        if self.hardware_manual_channel_order:
            self.demo_channel_label.setText(
                "Manual pass: %d of %d unique channels complete"
                % (current, total)
            )
        else:
            self.demo_channel_label.setText(
                "Hardware channel %d of %d saved" % (current, total)
            )

    def _post_run_replacement_offer_context(self):
        """Return context only when a full run has all accepted readings."""
        if (
            not self.hardware_full_pass
            or self.hardware_retest
            or self.run_data is None
            or not self._uses_approved_limit_profile()
        ):
            return None

        try:
            part_context = self._front_panel_channel_context_for_active_run()
        except ValueError:
            return None
        planned_count = part_context["front_panel_channel_count"]
        accepted_channels = {
            int(record.channel) for record in self.run_data.measurements
        }
        planned_channels = set(range(1, int(planned_count) + 1))
        if not planned_channels.issubset(accepted_channels):
            return None
        return {
            "workflow_id": (
                self.current_run_workflow.workflow_id
                if self.current_run_workflow is not None
                else ""
            ),
            "planned_channel_count": int(planned_count),
            "front_panel_channel_count": part_context[
                "front_panel_channel_count"
            ],
            "part_number": part_context["part_number"],
            "measurement_count": len(self.run_data.measurements),
        }

    def _replacement_support_identity(self):
        """Return stable run identity fields for replacement support events."""
        metadata = self.run_data.metadata if self.run_data is not None else {}
        return {
            "run_number": metadata.get("Run number", ""),
            "unit_serial": metadata.get("Main board serial", ""),
            "switch_serial": metadata.get("Switch serial", ""),
            "operator_initials": self._operator_initials(),
        }

    def _schedule_post_run_replacement_offer(self):
        """Offer advisory replacement analysis after a successful full pass."""
        context = self._post_run_replacement_offer_context()
        if context is None:
            return
        workflow_id = context["workflow_id"]
        if self._post_run_recommendation_prompted:
            return
        self._post_run_recommendation_prompted = True
        self._post_run_recommendation_prompt_workflow_id = workflow_id
        QTimer.singleShot(
            0,
            lambda: self._offer_post_run_replacement_analysis(context),
        )

    def _offer_post_run_replacement_analysis(self, context):
        """Show one post-run offer without changing run or replacement data."""
        if (
            context["workflow_id"]
            and (
                self.current_run_workflow is None
                or self.current_run_workflow.workflow_id != context["workflow_id"]
            )
        ):
            return

        identity = self._replacement_support_identity()
        common = dict(
            workflow_id=context["workflow_id"],
            planned_channel_count=context["planned_channel_count"],
            front_panel_channel_count=context["front_panel_channel_count"],
            configured_channel_count=context["planned_channel_count"],
            part_number=context["part_number"],
            measurement_count=context["measurement_count"],
            launch_source="post_run_prompt",
            **identity,
        )
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "replacement.post_run_prompt_offered",
            status="offered",
            **common,
        )
        choice = QMessageBox.question(
            self,
            "Optimization recommendations",
            "The full configured pass is complete. Would you like to review "
            "optimization recommendations?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if choice == QMessageBox.Yes:
            self._record_support(
                SupportEventCategory.OPERATOR,
                "replacement.post_run_prompt_accepted",
                status="accepted",
                **common,
            )
            self.show_replacement_analysis(launch_source="post_run_prompt")
        else:
            self._record_support(
                SupportEventCategory.OPERATOR,
                "replacement.post_run_prompt_declined",
                status="declined",
                **common,
            )

    def _record_replacement_analysis_result(self, result, launch_source):
        """Record advisory analysis details without persisting recommendations."""
        if self.current_run_workflow is None:
            workflow_id = ""
        else:
            workflow_id = self.current_run_workflow.workflow_id
        identity = self._replacement_support_identity()
        try:
            part_context = self._front_panel_channel_context_for_active_run()
        except ValueError:
            part_context = {}
        recommendations = list(result.get("recommendations", []))
        required_count = sum(
            recommendation_category(item, result.get("warning_limit_db"))
            == "required"
            for item in recommendations
        )
        optional_count = len(recommendations) - required_count
        spares = list(result.get("bottom_spares", []))
        production_count = sum(
            record.channel <= result.get("designed_channel_count", 0)
            for record in self.run_data.measurements
        )
        common = dict(
            workflow_id=workflow_id,
            launch_source=launch_source,
            measurement_count=len(self.run_data.measurements),
            designed_channel_count=result.get("designed_channel_count"),
            production_channel_count=production_count,
            extra_candidate_count=len(result.get("extra_ports", [])),
            required_recommendation_count=required_count,
            optional_recommendation_count=optional_count,
            designated_spare_count=len(spares),
            recommendation_count=len(recommendations),
            analysis_status=result.get("status", ""),
            front_panel_channel_count=part_context.get(
                "front_panel_channel_count",
                result.get("designed_channel_count"),
            ),
            configured_channel_count=part_context.get(
                "scpi_configured_channel_count"
            ),
            part_number=part_context.get("part_number", ""),
            status="completed",
            **identity,
        )
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "replacement.analysis_completed",
            **common,
        )
        for rank, item in enumerate(recommendations, start=1):
            category = recommendation_category(
                item, result.get("warning_limit_db")
            )
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "replacement.recommendation_generated",
                workflow_id=workflow_id,
                launch_source=launch_source,
                recommendation_rank=rank,
                recommendation_category=category,
                logical_channel=item.get("logical_channel"),
                current_physical_port=item.get("current_physical_port"),
                candidate_physical_port=item.get("candidate_physical_port"),
                current_loss_1310_db=item.get("current_loss_1310_db"),
                current_loss_1550_db=item.get("current_loss_1550_db"),
                current_worst_loss_db=item.get("current_worst_loss_db"),
                candidate_loss_1310_db=item.get("candidate_loss_1310_db"),
                candidate_loss_1550_db=item.get("candidate_loss_1550_db"),
                candidate_worst_loss_db=item.get("candidate_worst_loss_db"),
                improvement_db=item.get("improvement_db"),
                status="advisory",
                **identity,
            )
        for rank, spare in enumerate(spares, start=1):
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "replacement.designated_spare_recommended",
                workflow_id=workflow_id,
                launch_source=launch_source,
                spare_rank=rank,
                physical_port=spare.get("physical_port"),
                spare_worst_loss_db=spare.get("worst_loss_db"),
                spare_within_limits=spare.get("within_optimization_limit"),
                spare_too_good=spare.get("too_good"),
                status="advisory",
                **identity,
            )

    def _front_panel_channel_context_for_active_run(self):
        """Resolve the active run's product count and available physical count."""
        if self.run_data is None:
            raise ValueError("Load or start a run before resolving front-panel channels.")
        part_number = str(
            self.run_data.metadata.get("Part number")
            or self.hardware_part_number.currentText()
            or ""
        ).strip()
        details = parse_osx_part_number(part_number)
        configured_count = None
        if self.hardware_full_pass and self.hardware_configured_channel_count:
            configured_count = int(self.hardware_configured_channel_count)
            if details.front_panel_channel_count > configured_count:
                raise ValueError(
                    "The part number specifies %d front-panel channels, but the "
                    "connected switch reports only %d configured physical channels."
                    % (details.front_panel_channel_count, configured_count)
                )
        return {
            "part_number": details.value,
            "model": details.model,
            "front_panel_channel_count": details.front_panel_channel_count,
            "scpi_configured_channel_count": configured_count,
        }

    def _reconcile_database_completion(self):
        """Return persisted planned channels missing at worker completion.

        The worker cannot see the database transaction.  Refreshing here is
        the final defense against marking a run complete from a UI-side
        progress counter or an incomplete in-memory projection.
        """
        if self.database_workflow is None or self.database_run_context is None:
            return ()
        if self._active_extra_only:
            return ()
        try:
            context = self.database_workflow.refresh(
                self.database_run_context.run.run_id
            )
            self._apply_database_run_context(context, update_setup=False)
        except Exception as error:
            self._record_support(
                SupportEventCategory.MEASUREMENT,
                "run.completion_reconciliation",
                level=SupportLogLevel.ERROR,
                error_type=type(error).__name__,
                error_message=str(error),
                status="error",
            )
            return None
        planned = self._status_planned_channels()
        if not planned:
            return None
        persisted = {
            int(record.channel)
            for record in self.database_run_context.snapshot.measurements
        }
        missing = tuple(channel for channel in planned if channel not in persisted)
        self._record_support(
            SupportEventCategory.MEASUREMENT,
            "run.completion_reconciliation",
            run_id=self.database_run_context.run.run_id,
            planned_channel_count=len(planned),
            persisted_channel_count=len(persisted),
            missing_channels=list(missing),
            status="success" if not missing else "blocked",
        )
        return missing

    def hardware_completed(self):
        missing = self._reconcile_database_completion()
        if missing is None or missing:
            missing_text = (
                ", ".join(str(channel) for channel in (missing or ()))
                or "unknown"
            )
            self._run_terminal_status = COMPLETION_INCOMPLETE
            self._run_completion_reason = (
                "Completion was blocked because persisted coverage could not be "
                "verified. Missing planned channels: %s." % missing_text
            )
            self._run_completed_at_utc = utc_now()
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "run.completion_blocked",
                missing_channels=list(missing or ()),
                reason=self._run_completion_reason,
                status="blocked",
            )
            self.finish_switch_test_session()
            self.hardware_live_indicator.setVisible(False)
            self.continue_hardware_button.setEnabled(False)
            self.write_hardware_button.setEnabled(False)
            self.change_hardware_channel_button.setEnabled(False)
            self._finish_extra_port_ui()
            self.stop_hardware_button.setEnabled(False)
            self.retest_button.setEnabled(True)
            self.active_run_reference_snapshot = None
            self._set_run_purpose_editable(False)
            self.refresh_run_status(include_composite=False)
            self.statusBar().showMessage(
                "Run remains open because persisted coverage is incomplete."
            )
            QMessageBox.warning(
                self,
                "Run completion blocked",
                "Light Workbench did not mark this run complete because the "
                "database does not contain every planned channel.\n\n"
                "Missing channels: %s\n\n"
                "The run remains available for retesting."
                % missing_text,
            )
            return
        saved_complete = self._finish_database_run("complete")
        if self._pending_switch_extra_results:
            QTimer.singleShot(0, self._process_pending_switch_extras)
        self._run_terminal_status = COMPLETION_COMPLETE if saved_complete else COMPLETION_INTERRUPTED
        self._run_completion_reason = (
            "Every planned channel has an accepted reading." if saved_complete
            else "Measurements finished; final database timing/status save is pending."
        )
        self._run_completed_at_utc = utc_now()
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "run.completed",
            workflow_id=(
                self.current_run_workflow.workflow_id
                if self.current_run_workflow
                else ""
            ),
            measurement_count=(len(self.run_data.measurements) if self.run_data else 0),
            station_number=self._station_number_value(),
            status="success",
        )
        self.finish_switch_test_session()
        self.hardware_live_indicator.setVisible(False)
        self.continue_hardware_button.setEnabled(False)
        self.write_hardware_button.setEnabled(False)
        self.change_hardware_channel_button.setEnabled(False)
        self._finish_extra_port_ui()
        self.stop_hardware_button.setEnabled(False)
        self.retest_button.setEnabled(True)
        self.active_run_reference_snapshot = None
        self._set_run_purpose_editable(False)
        self.refresh_run_status(include_composite=False)
        self.statusBar().showMessage(
            ("Hardware run complete. Readings are saved in SQL Server." if saved_complete
             else "Test ended. Final timing/status save is pending; use Retry Timing Save.")
            if self.database_workflow is not None
            else "Hardware run complete. CSV and JSON are saved."
        )
        if saved_complete and not self._active_extra_only:
            self._schedule_post_run_replacement_offer()

    def hardware_stopped(self):
        self._finish_database_run("stopped")
        if self._pending_switch_extra_results:
            QTimer.singleShot(0, self._process_pending_switch_extras)
        self._run_terminal_status = COMPLETION_INCOMPLETE
        self._run_completion_reason = "The run was manually stopped before completion."
        self._run_completed_at_utc = utc_now()
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "run.stopped",
            workflow_id=(
                self.current_run_workflow.workflow_id
                if self.current_run_workflow
                else ""
            ),
            measurement_count=(len(self.run_data.measurements) if self.run_data else 0),
            station_number=self._station_number_value(),
            status="stopped",
        )
        self.finish_switch_test_session()
        self.hardware_live_indicator.setVisible(False)
        self.continue_hardware_button.setEnabled(False)
        self.write_hardware_button.setEnabled(False)
        self.change_hardware_channel_button.setEnabled(False)
        self._finish_extra_port_ui()
        self.stop_hardware_button.setEnabled(False)
        self.retest_button.setEnabled(bool(self.run_data and self.run_data.measurements))
        self.active_run_reference_snapshot = None
        self._set_run_purpose_editable(False)
        self.refresh_run_status(include_composite=False)
        self.statusBar().showMessage("Hardware run stopped. Completed readings remain visible.")

    def hardware_failed(self, message):
        self._finish_database_run("failed")
        if self._pending_switch_extra_results:
            QTimer.singleShot(0, self._process_pending_switch_extras)
        self._run_terminal_status = COMPLETION_INTERRUPTED
        self._run_completion_reason = str(message or "Hardware run failed.")
        self._run_completed_at_utc = utc_now()
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "run.failed",
            level=SupportLogLevel.ERROR,
            workflow_id=(
                self.current_run_workflow.workflow_id
                if self.current_run_workflow
                else ""
            ),
            error_message=message,
            measurement_count=(len(self.run_data.measurements) if self.run_data else 0),
            station_number=self._station_number_value(),
            status="error",
        )
        self.finish_switch_test_session()
        self.hardware_live_indicator.setVisible(False)
        self.continue_hardware_button.setEnabled(False)
        self.write_hardware_button.setEnabled(False)
        self.change_hardware_channel_button.setEnabled(False)
        self._finish_extra_port_ui()
        self.stop_hardware_button.setEnabled(False)
        self.active_run_reference_snapshot = None
        self._set_run_purpose_editable(False)
        self.refresh_run_status(include_composite=False)
        if self._band_issue is None:
            QMessageBox.critical(self, "Hardware run stopped", message)

    def _finish_extra_port_ui(self):
        self.write_hardware_button.set_title("Write IL")
        for button in (
            self.retry_extra_port_button,
            self.no_more_extra_ports_button,
            self.stop_extra_testing_button,
        ):
            button.setEnabled(False)
            button.setVisible(False)

    def _finish_database_run(self, completion_status):
        if self.database_workflow is None or self.database_run_context is None:
            return True
        if self.database_run_context.run.completion_status != "in_progress":
            return True
        if self._database_session_clock is not None or self._pending_timing_finish is not None:
            return self._save_timing_finish(completion_status)
        try:
            context = self.database_workflow.finish_run(
                self.database_run_context.run.run_id,
                completion_status,
            )
            self._apply_database_run_context(context, update_setup=False)
            return True
        except Exception as error:
            self._record_support(
                SupportEventCategory.CONNECTION,
                "database.run_finish_failed",
                level=SupportLogLevel.ERROR,
                completion_status=completion_status,
                error_type=type(error).__name__,
                error_message=str(error),
                status="error",
            )
            QMessageBox.critical(
                self,
                "Database status update failed",
                "The readings already accepted by SQL Server remain saved, but "
                "the run could not be marked %s:\n%s\n\nContact engineering "
                "support before starting another run."
                % (completion_status, error),
            )
            return False

    def stop_hardware(self):
        if self.hardware_controller.is_active:
            self.hardware_controller.stop()
        elif self.hardware_worker is not None:
            self.hardware_worker.stop()

    def hardware_thread_finished(self):
        # This is a fallback for shutdown paths where the worker's queued
        # stopped/failed signal cannot be delivered before the thread closes.
        self.finish_switch_test_session()
        # The worker belongs to the worker thread. Calling worker.deleteLater()
        # from this main-thread slot after the event loop has stopped can race
        # with Qt's deferred-delete handling and trigger a native Qt abort.
        # The worker is therefore left to Qt/Python ownership after the thread
        # has fully finished; only the main-thread QThread wrapper is deferred.
        finished_thread = self.hardware_thread
        self.hardware_thread = None
        self.hardware_worker = None
        self.active_run_reference_snapshot = None
        if finished_thread is not None:
            finished_thread.deleteLater()
        self._update_hardware_readiness_controls()
        self.live_write_mode_action.setEnabled(True)
        self.hardware_live_indicator.setVisible(False)
        self.change_hardware_channel_button.setEnabled(False)
        self.set_open_csv_available(True)

        if self._band_issue is not None:
            QTimer.singleShot(0, self._resolve_failed_band_run)

    def hardware_measurement_token_ready(self, token):
        """Retain the worker identity for the currently displayed sample."""
        if not isinstance(token, PendingMeasurementToken):
            return
        if self.hardware_pending_reading is None:
            return
        channel, physical_port, _first_loss, _second_loss = (
            self.hardware_pending_reading
        )
        if (
            token.logical_channel != int(channel)
            or token.physical_port != int(physical_port)
        ):
            self._record_support(
                SupportEventCategory.MEASUREMENT,
                "measurement.token_mismatch",
                level=SupportLogLevel.ERROR,
                operation_id=token.operation_id,
                logical_channel=token.logical_channel,
                physical_port=token.physical_port,
                displayed_channel=channel,
                displayed_physical_port=physical_port,
                status="error",
            )
            self.hardware_pending_token = None
            return
        self.hardware_pending_token = token

    def set_open_csv_available(self, available):
        """Keep CSV loading disabled while a hardware run owns the UI."""
        available = (
            available and self._pending_timing_finish is None
            and not self._hardware_connection_operation_active
        )
        self.open_csv_button.setEnabled(available)
        self.open_csv_action.setEnabled(available)
        self.load_run_button.setEnabled(available)

    def closeEvent(self, event):
        self._idle_closing = True
        self.idle_live.suspend()
        if self.idle_live.busy:
            event.ignore()
            self.idle_live.when_idle(lambda: QTimer.singleShot(0, self.close))
            return
        try:
            self._close_window_event(event)
        finally:
            if event.isAccepted():
                self.idle_live.close()
            else:
                self._idle_closing = False
                self._sync_idle_live()

    def _close_window_event(self, event):
        if hasattr(self, "support_log_size_timer"):
            self.support_log_size_timer.stop()
        self._record_support(
            SupportEventCategory.APPLICATION,
            "application.close_requested",
            status="requested",
        )
        if self.reference_worker is not None and self.reference_thread is not None:
            if not self.reference_controller.stop_and_wait():
                QMessageBox.warning(
                    self,
                    "Reference calculation",
                    "The reference meter is still disconnecting. "
                    "Please try closing the application again shortly.",
                )
                event.ignore()
                return
            self._close_reference_progress()
            self._update_hardware_readiness_controls()
        if self.hardware_run_active:
            if self.hardware_controller.is_active:
                if not self.hardware_controller.stop_and_wait():
                    QMessageBox.warning(
                        self,
                        "Hardware run",
                        "The hardware run is still stopping. "
                        "Please try closing the application again shortly.",
                    )
                    event.ignore()
                    return
            elif self.hardware_worker is not None and self.hardware_thread is not None:
                self.hardware_worker.stop()
                self.hardware_thread.quit()
                if not self.hardware_thread.wait(5000):
                    QMessageBox.warning(
                        self,
                        "Hardware run",
                        "The hardware run is still stopping. "
                        "Please try closing the application again shortly.",
                    )
                    event.ignore()
                    return
            self.finish_switch_test_session()
        if self._database_session_clock is not None and self._pending_timing_finish is None:
            if not self._save_timing_finish("stopped"):
                event.ignore()
                return
        if self._pending_timing_finish is not None and not self.retry_timing_save():
            event.ignore()
            return
        self.timing_checkpoint_timer.stop()
        if self.timing_checkpoint_writer is not None:
            self.timing_checkpoint_writer.close()
        try:
            self._record_support(
                SupportEventCategory.CONNECTION,
                "connection.application_cleanup_requested",
                status="requested",
            )
            self.hardware_connection_manager.close_all()
        except Exception as error:
            QMessageBox.warning(
                self,
                "Hardware disconnect",
                "Light Workbench could not safely disconnect all hardware:\n%s"
                % error,
            )
            event.ignore()
            return
        if hasattr(self, "part_lookup_controller"):
            self.part_lookup_controller.close()
        if hasattr(self, "database_health_monitor"):
            self.database_health_monitor.stop()
        self._record_support(
            SupportEventCategory.APPLICATION,
            "application.close_completed",
            status="success",
        )
        self._save_workspace_splitter_state()
        self._band_workflow_closed = True
        self._firmware_closed = True
        self._cancel_pending_firmware_start()
        self.switch_firmware_controller.reset()
        self.switch_band_controller.reset()
        if self.support_logger is not None:
            self.support_logger.flush(0.5)
        event.accept()

    def _status_planned_channels(self):
        """Return the saved or active plan, independent of table filtering."""
        if self._active_planned_channels:
            return tuple(self._active_planned_channels)
        if self.run_data is None:
            return None
        metadata = dict(self.run_data.metadata)
        saved_status = self.run_data.run_status or {}
        if "Planned channel count" not in metadata:
            count = saved_status.get("planned_channel_count")
            if count not in (None, ""):
                metadata["Planned channel count"] = count
        return planned_channels_from_metadata(metadata)

    def _status_front_panel_count(self):
        if self.run_data is None:
            return None
        part_number = str(
            self.run_data.metadata.get("Part number")
            or self.hardware_part_number.currentText()
            or ""
        ).strip()
        try:
            return parse_osx_part_number(part_number).front_panel_channel_count
        except (TypeError, ValueError):
            return None

    def _status_current_source(self):
        """Adapt the active run to the existing COC source boundary."""
        if self.run_data is None:
            return None
        if self.database_run_context is not None:
            return self._database_coc_source(self.database_run_context)
        try:
            run_number = int(self.run_data.metadata.get("Run number", 1))
        except (TypeError, ValueError):
            run_number = 1
        return CocSourceRun(
            run_number=run_number,
            source_path=Path(self.run_data.source_path),
            measurements=tuple(self.run_data.measurements),
            metadata=dict(self.run_data.metadata),
            criteria=dict(self.run_data.criteria_snapshot or {}) or None,
        )

    def _status_composite_candidate(self):
        """Build the latest-measurement projection across compatible run history."""
        if self.run_data is None or not self.run_data.measurements:
            return None, ()
        front_panel_count = self._status_front_panel_count()
        if front_panel_count is None:
            return None, ()
        current = self._status_current_source()
        if current is None:
            return None, ()
        try:
            options = self._coc_run_options()
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            return None, ()
        others = []
        for option in options:
            other = option.source
            same_source = (
                bool(other.source_identifier and current.source_identifier)
                and other.source_identifier == current.source_identifier
            ) or (
                other.source_path is not None
                and current.source_path is not None
                and other.source_path.resolve() == current.source_path.resolve()
            )
            if not same_source:
                others.append(other)
        try:
            result = self.coc_workflow.prepare(
                current,
                front_panel_count,
                source_runs=tuple(others),
                completed_replacements=self.completed_replacements,
                designated_spares=self.designated_spares,
            )
        except (OSError, ValueError, TypeError, KeyError):
            return None, ()
        other_numbers = tuple(
            number
            for number in result.considered_run_numbers
            if number != current.run_number
        )
        return result, other_numbers

    def _calculate_run_status(self, *, include_composite=True):
        if self.run_data is None:
            return assess_run_status((), legacy=False)
        profile = self._profile_for_current_run()
        composite_result = None
        compatible_runs = ()
        if include_composite and not self.hardware_run_active:
            composite_result, compatible_runs = self._status_composite_candidate()
        persisted_status = self.run_data.run_status or {}
        terminal_status = self._run_terminal_status or persisted_status.get(
            "completion_status"
        )
        legacy = not bool(
            self._status_planned_channels()
            or persisted_status.get("completion_status")
        )
        return assess_run_status(
            self.run_data.measurements,
            planned_channels=self._status_planned_channels(),
            active=(self.hardware_run_active and terminal_status == COMPLETION_IN_PROGRESS),
            terminal_status=terminal_status,
            profile=profile,
            front_panel_channel_count=self._status_front_panel_count(),
            replacement_analysis=self.replacement_analysis,
            composite_result=composite_result,
            effective_result=composite_result,
            effective_run_numbers=(
                tuple(composite_result.source_run_numbers)
                if composite_result is not None
                else ()
            ),
            compatible_run_numbers=compatible_runs,
            completion_reason=self._run_completion_reason
            or str(persisted_status.get("completion_reason") or ""),
            completed_at_utc=self._run_completed_at_utc
            or str(persisted_status.get("completed_at_utc") or ""),
            extra_only=self._active_extra_only or self._loaded_run_is_extra_only(),
            legacy=legacy,
        )

    def _store_run_status(self, assessment):
        """Keep the model and additive persistence metadata synchronized."""
        if self.run_data is None:
            return
        self.run_data.run_status = assessment.as_dict()
        self.run_data.metadata.update(
            {
                "completion_status": assessment.completion_status,
                "completion_reason": assessment.completion_reason,
                "completed_channel_count": str(assessment.completed_channel_count),
            }
        )
        if assessment.planned_channel_count is not None:
            self.run_data.metadata["planned_channel_count"] = str(
                assessment.planned_channel_count
            )
            self.run_data.metadata["Planned channel count"] = str(
                assessment.planned_channel_count
            )
        if assessment.completed_at_utc:
            self.run_data.metadata["completed_at_utc"] = assessment.completed_at_utc

    def refresh_run_status(self, *, include_composite=True):
        """Refresh the two compact status labels above the readings table."""
        assessment = self._calculate_run_status(
            include_composite=include_composite,
        )
        self._store_run_status(assessment)
        if not hasattr(self, "completion_status_label"):
            return assessment
        completion_text = "Run: %s" % assessment.completion_display
        result_text = "Result: %s" % assessment.result_label
        self.completion_status_label.setText(completion_text)
        self.result_status_label.setText(result_text)
        if self.database_run_context is not None:
            purpose_value = self.database_run_context.run.run_purpose
        else:
            purpose_value = (
                self.run_data.metadata.get("run_purpose")
                if self.run_data is not None
                else None
            )
        purpose_text = (
            run_purpose_label(purpose_value)
            if purpose_value
            else "Not recorded"
        )
        self.run_purpose_status_label.setText("Purpose: %s" % purpose_text)
        self.run_purpose_status_label.setToolTip(
            "Purpose recorded with this run: %s" % purpose_text
        )
        tooltip = assessment.tooltip()
        self.completion_status_label.setToolTip(tooltip)
        self.result_status_label.setToolTip(tooltip)

        completion_colors = {
            COMPLETION_COMPLETE: ("#72d19a", "#28704a"),
            COMPLETION_IN_PROGRESS: ("#8ecbff", "#14649a"),
            COMPLETION_INCOMPLETE: ("#ffd166", "#946200"),
            COMPLETION_INTERRUPTED: ("#ff8f86", "#a33b2f"),
        }
        result_colors = {
            RESULT_PASS: ("#72d19a", "#28704a"),
            RESULT_PASS_OPTIMIZATION: ("#ffd166", "#946200"),
            RESULT_PASS_REVIEW: ("#ffd166", "#946200"),
            RESULT_COMPOSITE: ("#72d19a", "#28704a"),
            RESULT_SUPPLEMENTAL: ("#8ecbff", "#14649a"),
            RESULT_FAIL_RECOVERABLE: ("#ffd166", "#946200"),
            RESULT_FAIL_UNRECOVERABLE: ("#ff8f86", "#a33b2f"),
            RESULT_REVIEW: ("#ff8f86", "#a33b2f"),
        }
        default_color = ("#d7dbe2", "#555b66")
        for label, colors in (
            (
                self.completion_status_label,
                completion_colors.get(assessment.completion_status, default_color),
            ),
            (
                self.result_status_label,
                result_colors.get(assessment.result_status, default_color),
            ),
        ):
            label.setStyleSheet("color: %s;" % (colors[0] if self.dark_mode_enabled else colors[1]))

        key = (
            assessment.completion_status,
            assessment.result_status,
            assessment.completed_channel_count,
            assessment.planned_channel_count,
            assessment.compatible_run_numbers,
            purpose_text,
        )
        if key != self._last_run_status_key and self.run_data is not None:
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "run.status_assessed",
                completion_status=assessment.completion_status,
                result_status=assessment.result_status,
                planned_channel_count=assessment.planned_channel_count,
                completed_channel_count=assessment.completed_channel_count,
                run_purpose=(
                    str(purpose_value or "")
                    if purpose_value
                    else "not_recorded"
                ),
                compatible_run_numbers=",".join(
                    str(value) for value in assessment.compatible_run_numbers
                ),
                status="success",
            )
            self._last_run_status_key = key
        return assessment

    def refresh_analysis(self, *, stage_timings=None):
        """Refresh derived displays while calculating composite status once."""
        profile = (
            self._profile_for_current_run()
            if self.run_data is not None
            else None
        )
        if profile is not None:
            self._set_active_limit_profile(profile)
        status_started = time.perf_counter()
        self.refresh_run_status()
        if stage_timings is not None:
            stage_timings["status_composite"] = max(
                0,
                int((time.perf_counter() - status_started) * 1000),
            )
        if self.run_data is None:
            return
        analysis_started = time.perf_counter()
        if profile is None:
            self.metric_labels["total"].setText(str(len(self.run_data.measurements)))
            for key, label in self.metric_labels.items():
                if key != "total":
                    label.setText("Limits unavailable")
            if stage_timings is not None:
                stage_timings["analysis_calculation"] = max(
                    0,
                    int((time.perf_counter() - analysis_started) * 1000),
                )
            table_started = time.perf_counter()
            self.refresh_current_reading()
            self.refresh_table()
            if stage_timings is not None:
                stage_timings["table_analysis_refresh"] = max(
                    0,
                    int((time.perf_counter() - table_started) * 1000),
                )
            controls_started = time.perf_counter()
            self.refresh_replacement_summary()
            self.refresh_coc_controls()
            if stage_timings is not None:
                stage_timings["analysis_controls"] = max(
                    0,
                    int((time.perf_counter() - controls_started) * 1000),
                )
            return
        summary = self.run_data.analysis_with_profile(profile)
        for key, label in self.metric_labels.items():
            if key in ("over_1310", "over_1550", "over_both"):
                label.setText(format_channel_summary(summary[key + "_channels"]))
            else:
                label.setText(str(summary[key]))
        if stage_timings is not None:
            stage_timings["analysis_calculation"] = max(
                0,
                int((time.perf_counter() - analysis_started) * 1000),
            )
        table_started = time.perf_counter()
        self.refresh_current_reading()
        self.refresh_table()
        if stage_timings is not None:
            stage_timings["table_analysis_refresh"] = max(
                0,
                int((time.perf_counter() - table_started) * 1000),
            )
        controls_started = time.perf_counter()
        self.refresh_replacement_summary()
        self.refresh_coc_controls()
        if stage_timings is not None:
            stage_timings["analysis_controls"] = max(
                0,
                int((time.perf_counter() - controls_started) * 1000),
            )

    def refresh_replacement_summary(self):
        """Refresh the replacement-analysis status shown beside the table."""
        has_measurements = bool(self.run_data and self.run_data.measurements)
        limits_available = self._uses_approved_limit_profile()
        run_is_voided = bool(
            self.database_run_context
            and self.database_run_context.run.analysis_status == "excluded"
        )
        self.replacement_analysis_button.setEnabled(
            has_measurements and limits_available and not run_is_voided
        )
        self.record_replacements_button.setEnabled(
            has_measurements
            or self.unit_directory is not None
            or self.database_run_context is not None
        )
        projection = (
            self.database_run_context.effective_projection
            if self.database_run_context is not None
            else None
        )
        self.start_verification_run_button.setEnabled(
            bool(
                projection
                and not self.hardware_run_active
                and self.database_run_context.assignment.removed_at_utc is None
                and any(
                    item.state == "awaiting_retest"
                    for item in projection.verifications
                )
            )
        )
        self.copy_replacement_notes_button.setEnabled(
            bool(self.completed_replacements)
        )
        self.replacement_analysis_history_button.setEnabled(
            bool(self.database_run_context and self.replacement_analysis_history)
        )
        if self.completed_replacements:
            lines = [
                "Completed replacements: %d" % len(self.completed_replacements)
            ]
            lines.extend(
                "Current Port %d -> Replacement Port %d"
                % (
                    record["current_port"],
                    record["replacement_port"],
                )
                for record in self.completed_replacements
            )
        else:
            lines = ["No completed replacements recorded"]
        lines.append(
            "Designated spare ports: %s"
            % (
                ", ".join(str(port) for port in self.designated_spares)
                if self.designated_spares
                else "none"
            )
        )
        self.completed_replacements_label.setText("\n".join(lines))
        if not limits_available:
            self.replacement_summary_label.setText(
                "Not available: no limit profile is configured for this model and mode."
            )
            return
        if run_is_voided:
            self.replacement_summary_label.setText(
                "Voided - excluded from analysis. Saved analyses remain available in history."
            )
            return

        if self.replacement_analysis_stale:
            self.replacement_summary_label.setText(
                "Saved analysis is stale because source data or analysis rules changed. "
                "Run Analyze Replacements again to create a current snapshot."
            )
            return

        result = self.replacement_analysis
        if not result:
            self.replacement_summary_label.setText("Not run")
            return
        iterative_status = result.get("analysis_result_status") or result.get(
            "result_status"
        )
        if iterative_status:
            verification = result.get("replacement_verification", ())
            awaiting = sum(
                1
                for item in verification
                if item.get("verification_state") == "awaiting_retest"
            )
            verified = sum(
                1
                for item in verification
                if str(item.get("verification_state") or "").startswith("verified_")
            )
            source_runs = result.get("source_runs", ())
            summary_lines = [
                "Optimization: %s" % str(iterative_status).replace("_", " ").title(),
                "Source runs: %s"
                % (", ".join(str(value) for value in source_runs) or "current run"),
                "Valid effective channels: %d"
                % int(result.get("valid_effective_channel_count", 0)),
                "Verified replacements: %d" % verified,
                "Replacements awaiting retest: %d" % awaiting,
                "Unused physical ports (projected): %d"
                % len(result.get("remaining_extras", ())),
            ]
            if result.get("review_issues"):
                summary_lines.append(
                    "Review: " + "; ".join(result.get("review_issues", ()))
                )
            if result.get("low_loss_warnings"):
                summary_lines.append(
                    "Advisory: " + "; ".join(result["low_loss_warnings"])
                )
            self.replacement_summary_label.setText("\n".join(summary_lines))
            # Continue below so recommendation details remain visible.
        if not result.get("applicable"):
            if not iterative_status:
                self.replacement_summary_label.setText(
                    result.get("status", "Not applicable")
                )
            return

        recommendations = result.get("recommendations", [])
        required_recommendations = [
            item
            for item in recommendations
            if recommendation_category(item, result.get("warning_limit_db")) == "required"
        ]
        optional_recommendations = [
            item
            for item in recommendations
            if recommendation_category(item, result.get("warning_limit_db")) == "optional"
        ]
        spare_ports = [
            str(spare["physical_port"])
            for spare in result.get("bottom_spares", [])
        ]
        too_good_spares = [
            str(spare["physical_port"])
            for spare in result.get("bottom_spares", [])
            if spare.get("too_good")
        ]
        lines = ([self.replacement_summary_label.text()] if iterative_status else []) + [
            "Required replacements: %d" % len(required_recommendations),
            "Optional Replacements: %d" % len(optional_recommendations),
            "Recommended designated spares: %s"
            % (", ".join(spare_ports) if spare_ports else "none"),
        ]
        if too_good_spares:
            lines.append(
                "Too-good spare warning: %s"
                % ", ".join(too_good_spares)
            )
        for title, categorized in (
            ("Required replacements", required_recommendations),
            ("Optional Replacements", optional_recommendations),
        ):
            if categorized:
                lines.append(title + ":")
                for recommendation in categorized:
                    lines.append(
                        "Logical %d: physical %d -> %d (improve %.4f dB)"
                        % (
                            recommendation["logical_channel"],
                            recommendation["current_physical_port"],
                            recommendation["candidate_physical_port"],
                            recommendation["improvement_db"],
                        )
                    )
        self.replacement_summary_label.setText("\n".join(lines))

    def show_completed_replacements(self):
        """Record manually completed replacements without using switch queries."""
        identity = self._current_hardware_identity()
        if not any(
            str(identity.get(key) or "").strip()
            for key in ("Main board serial", "Part number")
        ):
            QMessageBox.information(
                self,
                "Unit information required",
                "Enter a main board serial or part number before recording replacements.",
            )
            return
        if self.unit_directory is None and self.database_run_context is None:
            self.ensure_unit_state_for_current_fields()
        if self.unit_directory is None and self.database_run_context is None:
            QMessageBox.information(
                self,
                "Unit information required",
                "Enter a main board serial or load a unit before recording replacements.",
            )
            return

        recommendations = []
        if self.replacement_analysis:
            recommendations = self.replacement_analysis.get("recommendations", [])
        if self.database_run_context is not None:
            self._show_database_replacements(recommendations)
            return
        dialog = CompletedReplacementDialog(
            self.completed_replacements,
            recommendations,
            self.designated_spares,
            history=self.replacement_history,
            operator=self._operator_initials(),
            context={
                "source_run_number": (
                    self.run_data.metadata.get("Run number")
                    if self.run_data is not None
                    else None
                ),
                "main_board_serial": self.hardware_main_board_serial.text().strip(),
                "switch_serial": self.hardware_switch_serial.text().strip(),
            },
            parent=self,
        )
        if dialog.exec_() != QDialog.Accepted:
            return

        self.replacement_history = list(dialog.history)
        self.completed_replacements = effective_replacements(
            self.replacement_history
        )
        self.designated_spares = list(dialog.designated_spares)
        if self.run_data is not None:
            self.run_data.completed_replacements = list(
                self.completed_replacements
            )
        self.persist_unit_record()
        self._record_support(
            SupportEventCategory.OPERATOR,
            "replacement.records_saved",
            run_number=(
                self.run_data.metadata.get("Run number")
                if self.run_data is not None
                else None
            ),
            unit_serial=(
                self.run_data.metadata.get("Main board serial")
                if self.run_data is not None
                else self.hardware_main_board_serial.text().strip()
            ),
            measurement_count=len(self.completed_replacements),
            details="%d active replacement(s); %d designated spare(s)."
            % (len(self.completed_replacements), len(self.designated_spares)),
            status="success",
        )
        self.refresh_replacement_summary()
        self.refresh_run_status()
        self.statusBar().showMessage(
            "Completed replacements and designated spares saved to the unit record."
        )

    def start_replacement_verification_run(self):
        """Review and start a normal selected-channel run for recorded swaps."""
        context = self.database_run_context
        projection = context.effective_projection if context is not None else None
        if context is None or projection is None:
            QMessageBox.information(
                self,
                "Verification run unavailable",
                "Load a database-backed run with recorded replacements first.",
            )
            return
        if context.assignment.removed_at_utc is not None:
            QMessageBox.information(
                self,
                "Historical switch assignment",
                "This run belongs to a removed switch assignment. Its replacement "
                "history is available for review, but it cannot start a verification run.",
            )
            return
        pending = tuple(
            item
            for item in projection.verifications
            if item.state == "awaiting_retest"
        )
        if not pending:
            QMessageBox.information(
                self,
                "No verification required",
                "All current replacement mappings already have valid retest evidence.",
            )
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Start Replacement Verification Run")
        dialog.resize(720, 360)
        layout = QVBoxLayout(dialog)
        message = QLabel(
            "Only the logical channels for replacements awaiting verification "
            "will be tested. Light Workbench will not change or verify switch mappings."
        )
        message.setWordWrap(True)
        layout.addWidget(message)
        table = QTableWidget(len(pending), 4)
        table.setHorizontalHeaderLabels(
            ["Logical", "Previous Port", "Current Port", "Source Analysis"]
        )
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.horizontalHeader().setStretchLastSection(True)
        for row, item in enumerate(pending):
            replacement = item.replacement
            values = (
                replacement.logical_channel,
                replacement.previous_physical_port,
                replacement.replacement_physical_port,
                replacement.source_recommendation_id or "Manual",
            )
            for column, value in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(str(value)))
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Start Run")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec_() != QDialog.Accepted:
            return
        channels = sorted(
            {item.replacement.logical_channel for item in pending}
        )
        self.hardware_channel_mode.setCurrentText(ChannelMode.SPECIFIC_CHANNELS.value)
        self.hardware_channel_ranges.setText(", ".join(str(value) for value in channels))
        try:
            next_run_number = 1 + max(
                item.run.run_number
                for item in self.database_workflow.list_for_unit(
                    context.unit.unit_id
                )
            )
        except (OSError, RuntimeError, TypeError, ValueError):
            next_run_number = context.run.run_number + 1
        self.hardware_run_number.setValue(next_run_number)
        self._set_run_purpose_editable(True)
        self._set_station_editable(True)
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "replacement.verification_run_started",
            assignment_id=context.run.assignment_id,
            source_run_id=context.run.run_id,
            logical_channels=",".join(str(value) for value in channels),
            status="requested",
        )
        self.start_hardware()

    def _show_database_replacements(self, recommendations):
        """Open the SQL-aware editor without converting audit rows to legacy events."""
        context = self.database_run_context
        if context is None or self.database_workflow is None:
            return
        analysis = self.replacement_analysis or {}
        recommended_spares = [
            item["physical_port"] for item in analysis.get("bottom_spares", [])
        ]
        measured_ports = [
            item.physical_port
            for item in context.routing.confirmed_extra_ports
        ]
        model = self.database_workflow.replacements.build_editor_model(
            snapshot=context.routing,
            related_run_id=context.run.run_id,
            recommendations=recommendations,
            recommended_spares=recommended_spares,
            measured_physical_ports=measured_ports,
            default_operator=self._operator_initials(),
            unit_label=context.unit.main_board_serial,
            switch_label="%s %s"
            % (context.switch.switch_model, context.switch.switch_serial),
        )
        dialog = DatabaseReplacementDialog(model, self)
        while True:
            if dialog.exec_() != QDialog.Accepted:
                return
            try:
                self._persist_database_routing_changes(dialog)
            except Exception as error:
                validation = (
                    error
                    if isinstance(error, ReplacementBatchValidationError)
                    else None
                )
                self._record_support(
                    SupportEventCategory.PERSISTENCE,
                    "replacement.database_save_failed",
                    level=SupportLogLevel.ERROR,
                    assignment_id=context.assignment.assignment_id,
                    run_number=context.run.run_number,
                    unit_serial=context.unit.main_board_serial,
                    status="error",
                    committed=False,
                    reason_code=(validation.code if validation else "persistence_error"),
                    logical_channel=(validation.logical_channel if validation else None),
                    expected_previous_physical_port=(
                        validation.expected_previous_physical_port
                        if validation
                        else None
                    ),
                    actual_previous_physical_port=(
                        validation.actual_previous_physical_port
                        if validation
                        else None
                    ),
                    proposed_replacement_physical_port=(
                        validation.proposed_replacement_physical_port
                        if validation
                        else None
                    ),
                    details="%s: %s" % (type(error).__name__, error),
                )
                message = (
                    "No replacement or spare changes were committed.\n\n%s"
                    % (validation.operator_message if validation else error)
                )
                message += "\n\nThe queued records were retained so you can correct and retry."
                QMessageBox.critical(self, "Could not save replacement records", message)
                # Re-enter the same dialog with its authoritative pending model
                # intact.  The user may correct the queue or cancel.
                dialog.setResult(QDialog.Rejected)
                continue
            break
        try:
            refreshed = self.database_workflow.refresh(context.run.run_id)
            self._apply_database_run_context(refreshed, update_setup=False)
        except Exception as error:
            self._record_support(
                SupportEventCategory.PERSISTENCE,
                "replacement.database_reload_failed",
                level=SupportLogLevel.ERROR,
                run_number=context.run.run_number,
                unit_serial=context.unit.main_board_serial,
                status="error",
                details="Routing changes committed, but reload failed: %s: %s"
                % (type(error).__name__, error),
            )
            QMessageBox.critical(
                self,
                "Replacement records saved; refresh failed",
                "The atomic database save completed, but Light Workbench could not "
                "reload the authoritative routing state:\n%s\n\nClose this run and "
                "reconnect before making another routing change." % error,
            )
            return
        self._record_support(
            SupportEventCategory.OPERATOR,
            "replacement.records_saved",
            run_number=context.run.run_number,
            unit_serial=context.unit.main_board_serial,
            measurement_count=len(dialog.replacement_requests),
            details=(
                "%d replacement(s), %d spare designation(s), and %d spare "
                "undesignation(s) appended."
                % (
                    len(dialog.replacement_requests),
                    len(dialog.spares_to_designate),
                    len(dialog.spares_to_undesignate),
                )
            ),
            status="success",
        )
        self.statusBar().showMessage(
            "Replacement history and designated spares reloaded from SQL Server."
        )

    def _persist_database_routing_changes(self, dialog):
        """Atomically append explicitly approved SQL routing documentation."""
        context = self.database_run_context
        if context is None or self.database_workflow is None:
            raise ValueError("No database-backed unit is loaded")
        plan = self.database_workflow.replacements.plan_changes(
            assignment_id=context.assignment.assignment_id,
            related_run_id=context.run.run_id,
            replacements=dialog.replacement_requests,
            spares_to_designate=dialog.spares_to_designate,
            spares_to_undesignate=dialog.spares_to_undesignate,
            spare_operator=dialog.spare_operator,
        )
        mapping_summary = "; ".join(
            "%d:%d>%d" % item for item in plan.request_summary
        )[:500]
        self._record_support(
            SupportEventCategory.PERSISTENCE,
            "replacement.database_save_plan",
            assignment_id=context.assignment.assignment_id,
            run_id=context.run.run_id,
            replacement_request_count=len(plan.replacement_specs),
            spare_designation_count=len(dialog.spares_to_designate),
            spare_undesignation_count=len(dialog.spares_to_undesignate),
            replacement_save_plan=mapping_summary,
            status="validated",
        )
        self.database_workflow.replacements.apply_plan(plan)

    def copy_replacement_notes(self):
        """Copy completed physical-port swaps for pasting into Unit Editor."""
        if not self.completed_replacements:
            return
        lines = []
        for record in self.completed_replacements:
            line = "%d \u2192 %d" % (
                record["current_port"],
                record["replacement_port"],
            )
            if record.get("reason") or record.get("operator"):
                line += " - %s - %s - %s" % (
                    record.get("reason") or "Reason not recorded",
                    record.get("operator") or "Operator not recorded",
                    (record.get("recorded_at_utc") or "Date not recorded"),
                )
            lines.append(line)
        notes = "Port replacements completed:\n" + "\n".join(lines)
        QApplication.clipboard().setText(notes)
        self.statusBar().showMessage(
            "Replacement notes copied. Paste them into the Unit Editor notes."
        )

    def copy_raw_data(self):
        """Copy accepted readings from the active run as Excel-compatible TSV."""
        if self.run_data is None or not self.run_data.measurements:
            QMessageBox.information(
                self,
                "No raw data",
                "There are no completed readings to copy from this run.",
            )
            return

        decimal_places, accepted = QInputDialog.getInt(
            self,
            "Copy Raw Data",
            "Decimal places (0-%d):" % MAX_COPY_DECIMAL_PLACES,
            2,
            0,
            MAX_COPY_DECIMAL_PLACES,
            1,
        )
        if not accepted:
            return

        try:
            raw_data = format_raw_measurements(
                self.run_data.measurements, decimal_places=decimal_places
            )
        except ValueError as error:
            QMessageBox.information(self, "No raw data", str(error))
            return

        QApplication.clipboard().setText(raw_data)
        self._record_support(
            SupportEventCategory.EXPORT,
            "export.raw_data_copied",
            file_type="clipboard_tsv",
            measurement_count=len(self.run_data.measurements),
            run_number=self.run_data.metadata.get("Run number"),
            unit_serial=self.run_data.metadata.get("Main board serial"),
            status="success",
        )
        self.statusBar().showMessage(
            "%d completed channel reading(s) copied to clipboard (%d decimal places)."
            % (len(self.run_data.measurements), decimal_places)
        )

    def show_replacement_analysis_history(self):
        """Show immutable database analysis snapshots and recommendation usage."""
        if self.database_run_context is None or not self.replacement_analysis_history:
            QMessageBox.information(
                self,
                "Replacement analysis history",
                "No database replacement analyses have been saved for this run.",
            )
            return

        used_recommendation_ids = {
            item.source_recommendation_id
            for item in self.database_run_context.routing.replacement_history
            if item.source_recommendation_id is not None
        }
        dialog = QDialog(self)
        dialog.setWindowTitle("Replacement Analysis History")
        dialog.setMinimumSize(900, 500)
        layout = QVBoxLayout(dialog)
        layout.addWidget(
            QLabel(
                "Saved analyses are append-only. A recommendation is marked used "
                "only when a replacement record explicitly references it."
            )
        )
        history_table = QTableWidget(0, 12, dialog)
        history_table.setHorizontalHeaderLabels(
            [
                "Analysis ID",
                "Analyzed UTC",
                "Operator",
                "Result",
                "Assignment",
                "Context run",
                "Source runs",
                "State",
                "Source measurement",
                "Recommendations",
                "Used",
                "Verification",
            ]
        )
        history_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        history_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        history_table.setSelectionMode(QAbstractItemView.SingleSelection)
        recommendation_table = QTableWidget(0, 6, dialog)
        recommendation_table.setHorizontalHeaderLabels(
            [
                "Logical",
                "Current port",
                "Proposed port",
                "Category",
                "Improvement dB",
                "Used",
            ]
        )
        recommendation_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        recommendation_table.setEditTriggers(QAbstractItemView.NoEditTriggers)

        def set_recommendations(row):
            recommendation_table.setRowCount(0)
            if row < 0 or row >= len(self.replacement_analysis_history):
                return
            analysis = self.replacement_analysis_history[row]
            for item in analysis.recommendations:
                recommendation_row = recommendation_table.rowCount()
                recommendation_table.insertRow(recommendation_row)
                values = (
                    item.logical_channel,
                    item.current_physical_port,
                    item.candidate_physical_port,
                    item.category,
                    "%.4f" % float(item.improvement_db),
                    "Yes" if item.recommendation_id in used_recommendation_ids else "No",
                )
                for column, value in enumerate(values):
                    recommendation_table.setItem(
                        recommendation_row, column, QTableWidgetItem(str(value))
                    )

        newest_analysis_id = max(
            item.record.analysis_id for item in self.replacement_analysis_history
        )
        current_fingerprint = (
            self.database_run_context.effective_projection.fingerprint
            if self.database_run_context.effective_projection is not None
            else self.database_run_context.snapshot.measurement_high_watermark_id
        )
        for analysis in self.replacement_analysis_history:
            row = history_table.rowCount()
            history_table.insertRow(row)
            used = sum(
                item.recommendation_id in used_recommendation_ids
                for item in analysis.recommendations
            )
            snapshot = analysis.record.result_details.get("source_snapshot", {})
            source_runs = snapshot.get("included_run_numbers", ())
            verification_rows = analysis.record.result_details.get(
                "replacement_verification", ()
            )
            awaiting = sum(
                item.get("verification_state") == "awaiting_retest"
                for item in verification_rows
            )
            verified = sum(
                str(item.get("verification_state", "")).startswith("verified_")
                for item in verification_rows
            )
            verification_text = (
                "%d verified; %d awaiting" % (verified, awaiting)
                if verification_rows
                else "None"
            )
            is_current = analysis.is_current(current_fingerprint)
            state = (
                "Current"
                if is_current and analysis.record.analysis_id == newest_analysis_id
                else "Stale"
                if analysis.record.analysis_id == newest_analysis_id
                else "Historical"
            )
            values = (
                analysis.record.analysis_id,
                analysis.record.analyzed_at_utc.isoformat(),
                analysis.record.analyzed_by,
                analysis.record.result_status,
                snapshot.get("assignment_id", "Legacy"),
                snapshot.get("context_run_number", self.database_run_context.run.run_number),
                ", ".join(str(value) for value in source_runs) or "Legacy",
                state,
                analysis.record.source_measurement_high_watermark_id,
                len(analysis.recommendations),
                "%d/%d" % (used, len(analysis.recommendations)),
                verification_text,
            )
            for column, value in enumerate(values):
                history_table.setItem(row, column, QTableWidgetItem(str(value)))

        history_table.itemSelectionChanged.connect(
            lambda: set_recommendations(history_table.currentRow())
        )
        layout.addWidget(history_table, 1)
        layout.addWidget(QLabel("Recommendations in selected analysis:"))
        layout.addWidget(recommendation_table, 1)
        if history_table.rowCount():
            history_table.selectRow(0)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        dialog.exec_()

    def show_replacement_analysis(self, launch_source="manual_button"):
        """Calculate advisory replacements using the existing operator workflow."""
        context = self.database_run_context
        if context is not None and getattr(context, "is_multi_switch", False):
            # Multi-switch units are analysed and recorded per switch (Stage 3b).
            self.show_switch_replacements()
            return
        if not isinstance(launch_source, str) or not launch_source.strip():
            launch_source = "manual_button"
        if self.run_data is None or not self.run_data.measurements:
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "replacement.analysis_failed",
                launch_source=launch_source,
                failure_stage="no_measurements",
                status="blocked",
            )
            QMessageBox.information(
                self,
                "No measurements",
                "Complete or load a run before analyzing replacement ports.",
            )
            return
        try:
            part_context = self._front_panel_channel_context_for_active_run()
        except ValueError as error:
            self._record_support(
                SupportEventCategory.WORKFLOW,
                "replacement.analysis_failed",
                launch_source=launch_source,
                failure_stage="front_panel_count_resolution",
                reason_code="invalid_part_number_or_channel_count",
                error_message=str(error),
                status="blocked",
            )
            QMessageBox.information(
                self,
                "Front-panel channel count unavailable",
                "%s\n\nUse Lookup Part Number or enter the correct part number "
                "before analyzing replacements." % error,
            )
            return

        identity = self._replacement_support_identity()
        workflow_id = (
            self.current_run_workflow.workflow_id
            if self.current_run_workflow
            else ""
        )
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "replacement.analysis_started",
            workflow_id=workflow_id,
            launch_source=launch_source,
            measurement_count=len(self.run_data.measurements),
            front_panel_channel_count=part_context["front_panel_channel_count"],
            configured_channel_count=part_context[
                "scpi_configured_channel_count"
            ],
            part_number=part_context["part_number"],
            status="started",
            **identity,
        )

        dialog = QDialog(self)
        dialog.setWindowTitle("Analyze replacement ports")
        dialog.setMinimumWidth(600)
        layout = QFormLayout(dialog)

        part_number_label = QLabel(part_context["part_number"])
        part_number_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addRow("Part number:", part_number_label)
        front_panel_count_label = QLabel(
            str(part_context["front_panel_channel_count"])
        )
        layout.addRow("Front-panel channels:", front_panel_count_label)

        minimum_improvement_text_label = QLabel("Minimum worthwhile improvement:")
        minimum_improvement_label = QLabel(
            "%.4f dB (Admin Config)"
            % self.active_limit_profile.minimum_replacement_improvement_db
        )
        minimum_improvement_label.setToolTip(
            "This threshold is controlled by the administrator for the active model and wavelength mode."
        )
        layout.addRow(minimum_improvement_text_label, minimum_improvement_label)
        is_150_profile = self.active_limit_profile.model == "OSX-150"
        minimum_improvement_text_label.setVisible(is_150_profile)
        minimum_improvement_label.setVisible(is_150_profile)

        bottom_spare_count = QSpinBox()
        bottom_spare_count.setRange(0, 20)
        bottom_spare_count.setValue(2)
        layout.addRow("Recommended designated spares:", bottom_spare_count)

        detected_extras_label = QLabel()
        detected_extras_label.setWordWrap(True)
        layout.addRow("Measured extra ports:", detected_extras_label)

        def update_detected_extras():
            projection = (
                self.database_run_context.effective_projection
                if self.database_run_context is not None
                else None
            )
            if projection is not None:
                ports = [
                    item.record.physical_port or item.record.logical_channel
                    for item in projection.extra_measurements
                ]
            else:
                ports = [
                    record.physical_port
                    if record.physical_port is not None
                    else record.channel
                    for record in self.run_data.measurements
                    if record.channel > part_context["front_panel_channel_count"]
                ]
            detected_extras_label.setText(
                ", ".join(str(port) for port in sorted(ports))
                if ports
                else "None detected; analysis will be not applicable."
            )

        update_detected_extras()
        layout.addRow(
            QLabel(
                "A full pass supplies these readings automatically. The minimum "
                "improvement prevents small, impractical swaps from being recommended."
            )
        )

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)

        while True:
            if dialog.exec_() != QDialog.Accepted:
                self._record_support(
                    SupportEventCategory.OPERATOR,
                    "replacement.analysis_canceled",
                    workflow_id=workflow_id,
                    launch_source=launch_source,
                    cancellation_stage="channel_count",
                    status="canceled",
                    **identity,
                )
                return
            try:
                if self.database_run_context is not None:
                    projection = self.database_workflow.build_replacement_projection(
                        self.database_run_context.run.run_id,
                        self.active_limit_profile,
                        bottom_spare_count=bottom_spare_count.value(),
                    )
                    result = projection.to_result_dict()
                    self._record_support(
                        SupportEventCategory.WORKFLOW,
                        "replacement.effective_projection_built",
                        assignment_id=projection.context_run.assignment_id,
                        context_run_id=projection.context_run.run_id,
                        included_run_count=len(projection.included_runs),
                        excluded_run_count=len(projection.excluded_runs),
                        effective_measurement_count=len(projection.front_measurements),
                        extra_measurement_count=len(projection.extra_measurements),
                        state_fingerprint=projection.fingerprint,
                        status="success",
                    )
                    for source_run in projection.included_runs:
                        self._record_support(
                            SupportEventCategory.WORKFLOW,
                            "replacement.source_run_included",
                            context_run_id=projection.context_run.run_id,
                            source_run_id=source_run.run_id,
                            source_run_number=source_run.run_number,
                            status="included",
                        )
                    for source_run, reason in projection.excluded_runs:
                        self._record_support(
                            SupportEventCategory.WORKFLOW,
                            "replacement.source_run_excluded",
                            context_run_id=projection.context_run.run_id,
                            source_run_id=source_run.run_id,
                            source_run_number=source_run.run_number,
                            reason=reason,
                            status="excluded",
                        )
                    for verification in projection.verifications:
                        event_name = (
                            "replacement.awaiting_verification"
                            if verification.state == "awaiting_retest"
                            else "replacement.verified"
                        )
                        self._record_support(
                            SupportEventCategory.WORKFLOW,
                            event_name,
                            replacement_id=verification.replacement.replacement_id,
                            logical_channel=verification.replacement.logical_channel,
                            physical_port=verification.replacement.replacement_physical_port,
                            verification_state=verification.state,
                            status="evaluated",
                        )
                else:
                    production_records = [
                        record
                        for record in self.run_data.measurements
                        if record.channel
                        <= part_context["front_panel_channel_count"]
                    ]
                    readings = [
                        ReplacementReading(
                            record.physical_port
                            if record.physical_port is not None
                            else record.channel,
                            record.ordered_losses[0],
                            record.ordered_losses[1],
                        )
                        for record in self.run_data.measurements
                        if record.channel
                        > part_context["front_panel_channel_count"]
                    ]
                    result = analyze_replacements(
                        production_records,
                        readings,
                        part_context["front_panel_channel_count"],
                        self.active_limit_profile.warning_above_db
                        if self.active_limit_profile.warning_enabled
                        else self.active_limit_profile.fail_above_db,
                        self.active_limit_profile.minimum_replacement_improvement_db,
                        bottom_spare_count.value(),
                        fail_limit=self.active_limit_profile.fail_above_db,
                        model=self.active_limit_profile.model,
                        too_good_limit=self.active_limit_profile.too_good_below_db,
                        wavelengths=self.run_data.opm_wavelengths_nm,
                    )
                self._record_replacement_analysis_result(result, launch_source)
                self._record_support(
                    SupportEventCategory.WORKFLOW,
                    "replacement.iterative_analysis_completed",
                    result_status=(
                        result.get("analysis_result_status")
                        or result.get("result_status")
                        or result.get("status")
                    ),
                    recommendation_count=len(result.get("recommendations", ())),
                    source_run_count=len(result.get("source_runs", ())),
                    status="success",
                )
                if self.database_run_context is not None:
                    try:
                        run = self.database_run_context.run
                        criteria = dict(self.run_data.criteria_snapshot or {})
                        criteria["replacement_analysis"] = {
                            "warning_limit_db": result.get("warning_limit_db"),
                            "optimization_limit_db": result.get("optimization_limit_db"),
                            "fail_limit_db": result.get("fail_limit_db"),
                            "too_good_below_db": result.get("too_good_below_db"),
                            "minimum_improvement_db": result.get(
                                "minimum_improvement_db"
                            ),
                            "bottom_spare_count": result.get("bottom_spare_count"),
                        }
                        persisted = self.database_workflow.replacement_analyses.save_result(
                            run_id=run.run_id,
                            result=result,
                            analyzed_by=(
                                self._operator_initials() or str(run.tested_by).strip()
                                or "Unknown"
                            ),
                            application_version=APP_VERSION,
                            front_panel_channel_count=part_context[
                                "front_panel_channel_count"
                            ],
                            wavelengths=tuple(self.run_data.opm_wavelengths_nm),
                            criteria=criteria,
                            measurement_count=int(
                                result.get(
                                    "valid_effective_channel_count",
                                    len(self.run_data.measurements),
                                )
                            ),
                        )
                        refreshed = self.database_workflow.refresh(run.run_id)
                        self._apply_database_run_context(
                            refreshed, update_setup=False
                        )
                        self.statusBar().showMessage(
                            "Replacement analysis saved to SQL Server."
                        )
                        self._record_support(
                            SupportEventCategory.PERSISTENCE,
                            "replacement.analysis_saved",
                            analysis_id=persisted.record.analysis_id,
                            run_id=run.run_id,
                            result_status=persisted.record.result_status,
                            recommendation_count=len(persisted.recommendations),
                            status="success",
                        )
                    except (OSError, RuntimeError, TypeError, ValueError) as error:
                        self._record_support(
                            SupportEventCategory.PERSISTENCE,
                            "replacement.analysis_persistence_failed",
                            level=SupportLogLevel.ERROR,
                            launch_source=launch_source,
                            run_number=self.database_run_context.run.run_number,
                            error_type=type(error).__name__,
                            error_message=str(error),
                            status="error",
                        )
                        QMessageBox.critical(
                            self,
                            "Could not save replacement analysis",
                            "The analysis was calculated but was not published because "
                            "its database snapshot could not be saved:\n%s\n\n"
                            "The run remains available. Reopen Analyze Replacements "
                            "and retry after correcting the database issue." % error,
                        )
                        self.statusBar().showMessage(
                            "Replacement analysis was not saved; the run remains available."
                        )
                        return
                else:
                    self.apply_replacement_analysis(result)
                self.show_iterative_analysis_result(
                    self.replacement_analysis or result
                )
                return
            except (OSError, ValueError, TypeError) as error:
                self._record_support(
                    SupportEventCategory.WORKFLOW,
                    "replacement.analysis_failed",
                    workflow_id=workflow_id,
                    launch_source=launch_source,
                    failure_stage="calculation",
                    error_type=type(error).__name__,
                    error_message=str(error),
                    status="error",
                    **identity,
                )
                QMessageBox.warning(dialog, "Invalid replacement analysis", str(error))

    def apply_replacement_analysis(self, result):
        """Publish a calculated analysis for the active file-backed run."""
        if self.run_data is None:
            return
        self.replacement_analysis_stale = False
        self.replacement_analysis = result
        self.run_data.replacement_analysis = result
        self.refresh_replacement_summary()
        self.refresh_run_status()
        self.statusBar().showMessage(
            "Replacement analysis calculated for the current run."
        )

    def show_iterative_analysis_result(self, result):
        """Present effective-state summary, advice, verification, and provenance."""
        if not result:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Replacement Analysis Result")
        dialog.resize(980, 760)
        root = QVBoxLayout(dialog)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)

        source_snapshot = result.get("source_snapshot", {})
        status = result.get("analysis_result_status") or result.get(
            "result_status", result.get("status", "Unknown")
        )
        verification_rows = tuple(result.get("replacement_verification", ()))
        verified_count = sum(
            str(item.get("verification_state", "")).startswith("verified_")
            for item in verification_rows
        )
        awaiting_count = sum(
            item.get("verification_state") == "awaiting_retest"
            for item in verification_rows
        )
        recommendation_rows = tuple(result.get("recommendations", ()))
        required_count = sum(
            str(item.get("category", "")).lower() == "required"
            for item in recommendation_rows
        )
        optional_count = len(recommendation_rows) - required_count
        composite, _compatible = self._status_composite_candidate()
        coc_text = "Unavailable"
        if composite is not None:
            if composite.eligible:
                coc_text = "Available"
            else:
                reasons = []
                if composite.missing_channels:
                    reasons.append("missing channels")
                if composite.failures:
                    reasons.append("failing measurements")
                if composite.invalid_readings or composite.validation_issues:
                    reasons.append("validation review")
                coc_text = "Blocked - " + ", ".join(reasons or ["requirements not met"])
        summary = QGroupBox("Summary")
        summary_layout = QFormLayout(summary)
        summary_values = (
            ("Context run", source_snapshot.get("context_run_number", "Current")),
            ("Source runs", ", ".join(str(value) for value in result.get("source_runs", ())) or "Current"),
            ("Assignment", source_snapshot.get("assignment_id", "Not recorded")),
            ("Switch serial", source_snapshot.get("switch_serial") or "Not recorded"),
            ("Front-panel channels", result.get("designed_channel_count", "Not recorded")),
            ("Valid effective channels", result.get("valid_effective_channel_count", 0)),
            ("Missing channels", ", ".join(str(value) for value in result.get("missing_channels", ())) or "None"),
            ("Verified replacements", verified_count),
            ("Replacements awaiting retest", awaiting_count),
            ("Unused physical ports (projected)", len(result.get("remaining_extras", ()))),
            ("Required recommendations", required_count),
            ("Optional recommendations", optional_count),
            ("Optimization", str(status).replace("_", " ").title()),
            ("COC", coc_text),
            ("Snapshot state", "Stale" if self.replacement_analysis_stale else "Current"),
        )
        for label, value in summary_values:
            summary_layout.addRow(label + ":", QLabel(str(value)))
        if result.get("low_loss_warnings"):
            advisory = QLabel("; ".join(result["low_loss_warnings"]))
            advisory.setWordWrap(True)
            summary_layout.addRow("Low-loss advisory (nonblocking):", advisory)
        layout.addWidget(summary)

        recommendations = QGroupBox("Recommendations")
        recommendation_layout = QVBoxLayout(recommendations)
        recommendation_table = QTableWidget(len(recommendation_rows), 7)
        recommendation_table.setHorizontalHeaderLabels(
            ["Logical", "Current", "Proposed", "Category", "Improvement", "Current IL", "Candidate IL"]
        )
        recommendation_table.setEditTriggers(QTableWidget.NoEditTriggers)
        for row, item in enumerate(recommendation_rows):
            current_il = "%.4f / %.4f" % (
                item["current_loss_1310_db"], item["current_loss_1550_db"]
            )
            candidate_il = "%.4f / %.4f" % (
                item["candidate_loss_1310_db"], item["candidate_loss_1550_db"]
            )
            values = (
                item["logical_channel"], item["current_physical_port"],
                item["candidate_physical_port"], item.get("category", "optional"),
                "%.4f" % item["improvement_db"], current_il, candidate_il,
            )
            provenance = (
                "Current: Run %s, Measurement %s; Candidate: Run %s, Measurement %s"
                % (
                    item.get("current_source_run_number", "?"),
                    item.get("current_measurement_id", "?"),
                    item.get("candidate_source_run_number", "?"),
                    item.get("candidate_measurement_id", "?"),
                )
            )
            for column, value in enumerate(values):
                cell = QTableWidgetItem(str(value))
                cell.setToolTip(provenance)
                recommendation_table.setItem(row, column, cell)
        recommendation_table.horizontalHeader().setStretchLastSection(True)
        recommendation_layout.addWidget(recommendation_table)
        layout.addWidget(recommendations)

        unused_rows = tuple(result.get("unused_physical_ports", ()))
        unused_box = QGroupBox("Unused physical ports after recommended replacements")
        unused_layout = QVBoxLayout(unused_box)
        unused_layout.addWidget(QLabel(
            "Projected changes require replacement recording and verification retesting. "
            "Unused ports are not automatically designated as spares."
        ))
        unused_table = QTableWidget(len(unused_rows), 5)
        unused_table.setObjectName("analysis_unused_physical_ports")
        unused_table.setHorizontalHeaderLabels(
            ["Physical port", "State", "IL (wavelength 1 / 2)", "Classification", "Source run"]
        )
        unused_table.setEditTriggers(QTableWidget.NoEditTriggers)
        for row, item in enumerate(unused_rows):
            measurement = item.get("measurement") or {}
            loss_text = (
                "%.4f / %.4f" % (
                    measurement["wavelength_1_il_db"], measurement["wavelength_2_il_db"]
                ) if measurement else "Not measured"
            )
            values = (
                item["physical_port"], item["state"].replace("_", " ").title(),
                loss_text, item["classification"].replace("_", " ").title(),
                measurement.get("run_number", "-"),
            )
            for column, value in enumerate(values):
                unused_table.setItem(row, column, QTableWidgetItem(str(value)))
        unused_table.resizeColumnsToContents()
        unused_table.horizontalHeader().setStretchLastSection(True)
        unused_layout.addWidget(unused_table)
        layout.addWidget(unused_box)

        verification = QGroupBox("Replacement verification")
        verification_layout = QVBoxLayout(verification)
        verification_table = QTableWidget(len(verification_rows), 8)
        verification_table.setHorizontalHeaderLabels(
            [
                "Logical", "Previous", "Current", "Replaced UTC", "Operator",
                "Retest run", "State", "Current IL",
            ]
        )
        verification_table.setEditTriggers(QTableWidget.NoEditTriggers)
        for row, item in enumerate(verification_rows):
            retest = item.get("retest") or {}
            current_il = (
                "%.4f / %.4f"
                % (
                    float(retest["wavelength_1_il_db"]),
                    float(retest["wavelength_2_il_db"]),
                )
                if retest
                else "-"
            )
            values = (
                item.get("logical_channel"), item.get("previous_physical_port"),
                item.get("current_physical_port"), item.get("replaced_at_utc"),
                item.get("replaced_by"), item.get("retest_run_number", "-"),
                str(item.get("verification_state", "")).replace("_", " ").title(),
                current_il,
            )
            for column, value in enumerate(values):
                verification_table.setItem(row, column, QTableWidgetItem(str(value)))
        verification_table.horizontalHeader().setStretchLastSection(True)
        verification_layout.addWidget(verification_table)
        layout.addWidget(verification)

        provenance_box = QGroupBox("Source provenance")
        provenance_layout = QVBoxLayout(provenance_box)
        provenance_lines = [
            "Included runs: %s" % (", ".join(str(value) for value in result.get("source_runs", ())) or "Current run"),
            "Selected measurements: %s" % (", ".join(str(value) for value in source_snapshot.get("selected_measurement_ids", ())) or "Not recorded"),
            "Effective measurements used: %s" % result.get("valid_effective_channel_count", 0),
            "Attempts superseded by newer measurements: %s" % source_snapshot.get("superseded_attempt_count", 0),
            "State fingerprint: %s" % source_snapshot.get("state_fingerprint_sha256", "Legacy analysis"),
        ]
        for item in result.get("excluded_runs", ()):
            provenance_lines.append(
                "Excluded Run %s: %s" % (item.get("run_number"), item.get("reason"))
            )
        provenance_label = QLabel("\n".join(provenance_lines))
        provenance_label.setWordWrap(True)
        provenance_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        provenance_layout.addWidget(provenance_label)
        layout.addWidget(provenance_box)

        scroll.setWidget(content)
        root.addWidget(scroll)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        root.addWidget(buttons)
        dialog.exec_()

    def refresh_coc_controls(self):
        """Enable current-run and persisted-unit outputs independently."""
        self._refresh_band_controls()
        self._refresh_firmware_controls()
        current_readings = bool(self.run_data and self.run_data.measurements)
        history_available = bool(
            self.run_data and self.run_data.measurement_attempts
        )
        self.view_history_button.setEnabled(history_available)
        self._refresh_unit_notes_control()
        persisted_readings = bool(
            current_readings
            and self.run_data is not None
            and (
                self.database_run_context is not None
                or Path(self.run_data.source_path).is_file()
            )
        )
        if self.unit_directory is not None:
            try:
                persisted_readings = persisted_readings or bool(
                    self.unit_repository.available_run_numbers(self.unit_directory)
                )
            except OSError:
                pass
        active_mode = (
            self.run_data.wavelength_mode
            if self.run_data is not None
            else self.measurement_configuration.wavelength_profile.code
        )
        run_criteria = (
            self.run_data.criteria_snapshot if self.run_data is not None else None
        )
        active_model = normalize_switch_model(
            str(
                (run_criteria or {}).get("model")
                or self._connected_switch_model()
                or "OSX-150"
            )
        )
        try:
            self.coc_exporter.template_filename_for_profile(
                active_model, active_mode, 45
            )
            coc_profile_supported = True
        except (ValueError, TypeError):
            coc_profile_supported = False
        coc_eligible = (
            persisted_readings
            and coc_profile_supported
            and self._uses_approved_limit_profile()
            and not (
                self.database_run_context is not None
                and self.database_run_context.run.analysis_status == "excluded"
            )
        )
        if self.database_run_context is not None:
            # A historical/empty/voided displayed run identifies the unit only.
            # Fresh preparation decides availability against current database data.
            coc_eligible = self.run_data is not None
        self.write_coc_button.setEnabled(coc_eligible)
        self.copy_raw_data_button.setEnabled(current_readings)
        self.write_coc_action.setEnabled(coc_eligible)

    def show_reading_history(self):
        """Open the read-only accepted-reading history for the active run."""
        if self.run_data is None or not self.run_data.measurement_attempts:
            QMessageBox.information(
                self,
                "Reading History",
                "This run has no accepted readings to display.",
            )
            return
        dialog = ReadingHistoryDialog(self.run_data.measurement_attempts, self)
        dialog.exec_()

    def persist_run_metadata(self):
        """Save metadata changes without changing the current measurement rows."""
        if self.run_data is None:
            return
        self.refresh_run_status(include_composite=False)
        if self.database_run_context is not None:
            return
        if self.run_recorder is None:
            self.run_recorder = self.run_repository.recorder_from_existing(
                self.run_data.source_path,
                metadata=self.run_data.metadata,
                limit=self.limit_spin.value(),
                measurement_attempts=self.run_data.measurement_attempts,
                replacement_analysis=self.run_data.replacement_analysis,
                switch_test_sessions=self.run_data.switch_test_sessions,
                completed_replacements=self.completed_replacements,
            )
        else:
            self.run_recorder.metadata = dict(self.run_data.metadata)
            self.run_recorder.limit = self.limit_spin.value()
            self.run_recorder.criteria_snapshot = self.run_data.criteria_snapshot
            self.run_recorder.measurement_attempts = list(
                self.run_data.measurement_attempts
            )
            self.run_recorder.replacement_analysis = self.run_data.replacement_analysis
            self.run_recorder.completed_replacements = list(
                self.completed_replacements
            )
            self.run_recorder.switch_test_sessions = list(
                self.run_data.switch_test_sessions
            )
        self.run_recorder.save(self.run_data.measurements)
        self.persist_unit_record()

    def _current_coc_run_options(self):
        """Read fresh report inputs without changing historical status refreshes."""
        if self.database_run_context is not None:
            unit_id = self.database_run_context.unit.unit_id
            self._coc_preparation_snapshot = read_coc_snapshot(
                lambda: self.database_workflow.load_coc_snapshot(unit_id), self
            )
            return [
                CocRunOption(self._database_coc_source(context))
                for context in self._coc_preparation_snapshot.contexts
            ]
        return self._coc_run_options()

    def _coc_run_options(self):
        """Return the loaded context's sources for existing status/file workflows."""
        if self.database_run_context is not None:
            context = self.database_run_context
            current = context.run
            snapshots = tuple(
                snapshot
                for snapshot in context.assignment_run_snapshots
                if snapshot.run.analysis_status not in {"excluded", "superseded"}
                and snapshot.run.superseded_by_run_id is None
                and (snapshot.run.run_started_at_utc, snapshot.run.run_id)
                <= (current.run_started_at_utc, current.run_id)
            )
            return [
                CocRunOption(self._database_coc_source(context, snapshot))
                for snapshot in snapshots
                if snapshot.measurements
            ]
        options = []
        if self.unit_directory is not None:
            options = self.coc_workflow.available_runs(self.unit_directory)
        current_path = Path(self.run_data.source_path) if self.run_data else None
        if current_path is not None and current_path.is_file():
            known_paths = {option.source.source_path.resolve() for option in options}
            if current_path.resolve() not in known_paths:
                try:
                    source = self.coc_workflow.load_source(
                        current_path,
                        fallback_run_number=int(
                            self.run_data.metadata.get("Run number", 1)
                        ),
                    )
                except (OSError, ValueError, TypeError, KeyError):
                    source = None
                if source is not None and source.measurements:
                    options.append(CocRunOption(source))
                    options.sort(key=lambda option: option.source.run_number)
        return options

    @staticmethod
    def _resolve_coc_front_panel_count(part_number):
        """Resolve a COC count from the selected context run's part number."""
        return parse_osx_part_number(part_number).front_panel_channel_count

    def _confirm_coc_optimization(self, result):
        message = QMessageBox(self)
        message.setIcon(QMessageBox.Warning)
        message.setWindowTitle("COC optimization available")
        message.setText(format_optimization_warning(result))
        return_button = message.addButton("Return to Run", QMessageBox.RejectRole)
        write_button = message.addButton("Write COC Anyway", QMessageBox.AcceptRole)
        message.setDefaultButton(return_button)
        message.exec_()
        return message.clickedButton() is write_button

    def _select_coc_template(
        self, front_panel_channel_count, switch_model="OSX-150", wavelength_mode="SM", report_wavelengths_nm=None
    ):
        model = normalize_switch_model(switch_model)
        mode = str(wavelength_mode or "SM").strip().upper()
        wavelengths = report_wavelengths(model, mode, report_wavelengths_nm)
        if len(wavelengths) == 1:
            template = self.coc_template_path(front_panel_channel_count, model, mode, wavelengths)
        else:
            template = self.coc_template_path(front_panel_channel_count, model, mode)
        required_capacity = 45 if front_panel_channel_count <= 45 or len(wavelengths) == 1 else 48
        if template.is_file():
            try:
                profile = self.coc_exporter.inspect_template_profile(template)
            except (OSError, RuntimeError, ValueError):
                profile = None
            if (
                profile is not None
                and profile.model == model
                and profile.wavelength_mode == mode
                and profile.capacity == required_capacity
                and profile.wavelengths_nm == wavelengths
            ):
                return template

        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Select %s %s %d-channel XLSX COC template"
            % (model, mode, required_capacity),
            str(template.parent),
            "Excel workbooks (*.xlsx)",
        )
        if not selected:
            return None
        profile = self.coc_exporter.inspect_template_profile(selected)
        if (
            profile.model != model
            or profile.wavelength_mode != mode
            or profile.capacity != required_capacity
            or profile.wavelengths_nm != wavelengths
        ):
            raise ValueError(
                "The selected template is %s %s with capacity %d; "
                "%s %s with capacity %d is required."
                % (
                    profile.model,
                    profile.wavelength_mode,
                    profile.capacity,
                    model,
                    mode,
                    required_capacity,
                )
            )
        if len(wavelengths) == 1:
            return Path(selected)
        self.settings.setValue(
            self._coc_template_setting_key(model, mode, required_capacity),
            selected,
        )
        return Path(selected)

    def _persist_coc_export_metadata(self, base_run, metadata):
        """Persist report provenance without changing accepted measurements."""
        payload = {}
        json_path = self.run_repository.find_json_path(base_run.source_path)
        if json_path.is_file():
            try:
                payload = self.run_repository.load_json(json_path)
            except (OSError, ValueError, TypeError, KeyError):
                payload = {}
        criteria = dict(base_run.criteria or {}) or None
        warning_limit = (
            criteria.get("warning_above_db")
            if criteria and criteria.get("warning_above_db") is not None
            else criteria.get("fail_above_db", 2.5) if criteria else 2.5
        )
        recorder = self.run_repository.recorder_from_existing(
            base_run.source_path,
            metadata=metadata,
            limit=float(warning_limit),
            criteria_snapshot=criteria,
            measurement_attempts=payload.get(
                "measurement_attempts",
                payload.get("attempts", []),
            ),
            run_id=payload.get("run_id"),
            switch_test_sessions=payload.get("switch_test_sessions", []),
            completed_replacements=payload.get("completed_replacements", []),
        )
        recorder.save(list(base_run.measurements))

    def _new_coc_attempt_id(self):
        """Create a support-log correlation ID for one explicit COC attempt."""
        try:
            if self.support_logger is not None:
                return self.support_logger.new_operation_id("coc")
        except Exception:
            pass
        return "coc-" + uuid.uuid4().hex

    def _record_coc_event(
        self,
        event,
        attempt_id,
        *,
        level=SupportLogLevel.INFO,
        **fields,
    ):
        """Record a COC event with the attempt ID as its operation correlation."""
        fields["coc_attempt_id"] = attempt_id
        return self._record_support(
            SupportEventCategory.EXPORT,
            event,
            level=level,
            operation_id=attempt_id,
            **fields,
        )

    def _record_coc_terminal(self, attempt_id, outcome, stage, **fields):
        """Record the one canonical terminal outcome for a COC attempt."""
        level = (
            SupportLogLevel.ERROR
            if outcome == "failed"
            else SupportLogLevel.WARNING
            if outcome in ("blocked", "partial_success")
            else SupportLogLevel.INFO
        )
        self._record_coc_event(
            "export.coc_attempt_completed",
            attempt_id,
            level=level,
            outcome=outcome,
            failure_stage=stage,
            **fields,
        )

    @staticmethod
    def _bounded_coc_text(value, limit=3000):
        """Keep validation details useful without allowing unbounded log text."""
        return str(value or "")[:limit]

    def _coc_result_log_fields(self, result):
        """Return bounded, structured validation evidence for support logging."""
        failure_details = [
            "channel=%d,wavelength=%d,value=%.4f,run=%d,physical_port=%d"
            % (
                failure.channel,
                failure.wavelength_nm,
                failure.value_db,
                failure.source_run_number,
                failure.physical_port,
            )
            for failure in result.failures[:50]
        ]
        issues = list(result.invalid_readings) + list(result.validation_issues)
        channel_sources = "; ".join(
            "channel=%d,run=%d,measurement=%s,attempt=%d,physical_port=%d,"
            "written_at=%s"
            % (
                channel.record.channel,
                channel.source_run_number,
                channel.measurement_id
                if channel.measurement_id is not None
                else "legacy",
                channel.attempt_number,
                channel.physical_port,
                channel.written_at_utc.isoformat()
                if channel.written_at_utc is not None
                else "legacy",
            )
            for channel in result.channels[:48]
        )
        return {
            "run_number": result.base_run_number,
            "source_run_numbers": ",".join(
                str(value) for value in result.source_run_numbers
            ),
            "considered_run_numbers": ",".join(
                str(value) for value in result.considered_run_numbers
            ),
            "excluded_run_numbers": ",".join(
                str(item.get("run_number")) for item in result.excluded_runs
            ),
            "channel_sources": self._bounded_coc_text(channel_sources),
            "front_panel_channel_count": result.front_panel_channel_count,
            "template_capacity": result.template_capacity,
            "measurement_count": len(result.measurements),
            "missing_channels": ",".join(
                str(channel) for channel in result.missing_channels[:48]
            ),
            "failure_details": self._bounded_coc_text("; ".join(failure_details)),
            "validation_issue_codes": self._bounded_coc_text(
                ",".join(issue.code for issue in issues[:50])
            ),
            "validation_issue_details": self._bounded_coc_text(
                "; ".join(
                    "%s: %s" % (issue.code, issue.message)
                    for issue in issues[:50]
                )
            ),
        }

    def _coc_failure_message(self, stage, error):
        """Format a technician-friendly export error with technical details."""
        if isinstance(error, PermissionError):
            guidance = "Close any open workbook and verify write permissions."
        elif isinstance(error, FileNotFoundError):
            guidance = "Verify that the selected template and output folder still exist."
        elif stage == "template_selection":
            guidance = "Select a valid template with the required channel capacity."
        else:
            guidance = "Verify the template, output folder, and available disk space."
        technical_error = "%s: %s" % (type(error).__name__, error)
        return (
            "The COC operation could not continue during %s.\n\n"
            "Reason: %s\n\n"
            "Suggested action: %s\n\n"
            "Technical error: %s"
            % (stage.replace("_", " "), technical_error, guidance, technical_error)
        )

    def write_coc(self):
        """Prepare, validate, and write a complete COC from persisted runs."""
        attempt_id = self._new_coc_attempt_id()
        self._coc_preparation_snapshot = None
        if self.run_data is None:
            self._record_coc_terminal(
                attempt_id,
                "blocked",
                "precondition",
                reason_code="no_run_loaded",
                reason="Load or start a run before preparing a COC.",
            )
            QMessageBox.information(self, "No run loaded", "Load or start a run first.")
            return
        if self._database_write_request_in_flight or self._database_persistence_waiting_for_ack:
            self._record_coc_terminal(attempt_id, "blocked", "precondition", reason_code="pending_measurement_save")
            QMessageBox.information(self, "Measurement save pending", "Finish the pending database save before preparing a COC.")
            return
        try:
            options = self._current_coc_run_options()
        except Exception as error:
            self._record_coc_terminal(
                attempt_id,
                "failed",
                "source_discovery",
                reason_code="source_discovery_failed",
                error_type=type(error).__name__,
                error_message=str(error),
            )
            QMessageBox.critical(
                self,
                "Could not prepare COC",
                self._coc_failure_message("source_discovery", error),
            )
            return
        if not options:
            self._record_coc_terminal(
                attempt_id,
                "blocked",
                "precondition",
                reason_code="no_persisted_written_data",
                reason=(
                    "No persisted run with written readings is available "
                    "for this unit."
                ),
            )
            QMessageBox.information(
                self,
                "No written run data",
                "No persisted run with written readings is available for this unit.",
            )
            return

        self._record_coc_event(
            "export.coc_preparation_started",
            attempt_id,
            measurement_count=sum(len(option.source.measurements) for option in options),
            source_runs=",".join(
                str(option.source.run_number) for option in options[:50]
            ),
            status="started",
        )

        def prepare(base, count, supplemental, wavelengths=None, failure_limit_override=None):
            snapshot = self._coc_preparation_snapshot
            replacements = self.completed_replacements
            spares = self.designated_spares
            if snapshot is not None:
                by_id = {item.replacement_id: item for item in snapshot.routing.replacement_history}
                replacements = [
                    {"current_port": item.logical_channel, "replacement_port": item.effective_physical_port,
                     "logical_channel": item.logical_channel,
                     "recorded_at_utc": by_id[item.latest_replacement_id].replaced_at_utc.isoformat()}
                    for item in snapshot.routing.channel_map if item.latest_replacement_id in by_id
                ]
                spares = snapshot.routing.active_spares
            return self.coc_workflow.prepare(
                base,
                count,
                source_runs=supplemental,
                completed_replacements=replacements,
                designated_spares=spares,
                report_wavelengths_nm=wavelengths,
                fail_limit_override_db=failure_limit_override,
                admin_authorized=self.admin_session.is_active,
            )

        def refresh_sources():
            previous = self._coc_preparation_snapshot
            options = self._current_coc_run_options()
            current = self._coc_preparation_snapshot
            return options, current.context_run_id, current.checked_at_utc, current.fingerprint != previous.fingerprint

        def record_blocked_validation(result):
            self._record_coc_event(
                "export.coc_validation_blocked",
                attempt_id,
                **self._coc_result_log_fields(result),
                status="blocked",
            )

        try:
            dialog = CocExportDialog(
                options,
                prepare,
                front_panel_count_resolver=self._resolve_coc_front_panel_count,
                current_run_path=(
                    None
                    if self.database_run_context is not None
                    else self.run_data.source_path
                ),
                validation_blocked_callback=record_blocked_validation,
                report_prepare_callback=prepare,
                refresh_sources_callback=refresh_sources if self._coc_preparation_snapshot is not None else None,
                current_unit=self._coc_preparation_snapshot is not None,
                preferred_run_id=self._coc_preparation_snapshot.context_run_id if self._coc_preparation_snapshot else None,
                checked_at_utc=self._coc_preparation_snapshot.checked_at_utc if self._coc_preparation_snapshot else None,
                admin_allowed=self.admin_session.is_active,
                override_prepare_callback=prepare,
                parent=self,
            )
        except Exception as error:
            self._record_coc_terminal(
                attempt_id,
                "failed",
                "preparation",
                reason_code="preparation_dialog_failed",
                error_type=type(error).__name__,
                error_message=str(error),
            )
            QMessageBox.critical(
                self,
                "Could not prepare COC",
                self._coc_failure_message("preparation", error),
            )
            return
        try:
            dialog_result = dialog.exec_()
        except Exception as error:
            self._record_coc_terminal(
                attempt_id,
                "failed",
                "preparation",
                reason_code="preparation_dialog_failed",
                error_type=type(error).__name__,
                error_message=str(error),
            )
            QMessageBox.critical(
                self,
                "Could not prepare COC",
                self._coc_failure_message("preparation", error),
            )
            return
        if dialog_result != QDialog.Accepted:
            preparation_error = getattr(dialog, "preparation_error", None)
            if preparation_error is not None:
                error = preparation_error
                self._record_coc_terminal(
                    attempt_id,
                    "failed",
                    "preparation",
                    reason_code="preparation_failed",
                    error_type=type(error).__name__,
                    error_message=str(error),
                )
                QMessageBox.critical(
                    self,
                    "Could not prepare COC",
                    self._coc_failure_message("preparation", error),
                )
                return
            self._record_coc_event(
                "export.coc_preparation_canceled",
                attempt_id,
                operator_choice="cancel",
                status="canceled",
            )
            self._record_coc_terminal(
                attempt_id,
                "canceled",
                "preparation",
                reason_code="operator_canceled",
                operator_choice="cancel",
            )
            return
        result = dialog.preparation_result
        base_run = dialog.base_run
        if result is None or base_run is None:
            self._record_coc_terminal(
                attempt_id,
                "failed",
                "preparation",
                reason_code="missing_preparation_result",
            )
            QMessageBox.critical(
                self,
                "Could not prepare COC",
                (
                    "The COC preparation did not produce a complete result. "
                    "Review the saved run data and try again."
                ),
            )
            return
        if not result.eligible:
            self._record_coc_terminal(
                attempt_id,
                "blocked",
                "validation",
                reason_code="preparation_not_eligible",
                **self._coc_result_log_fields(result),
            )
            QMessageBox.warning(
                self,
                "COC cannot be written",
                "The selected COC data is not eligible for export.",
            )
            return

        coc_model = normalize_switch_model(
            str((base_run.criteria or {}).get("model") or "")
        )
        coc_mode = str(
            base_run.metadata.get("Wavelength mode")
            or (
                base_run.measurements[0].wavelength_mode
                if base_run.measurements
                else "SM"
            )
        ).strip().upper()

        if result.optimization_recommendations:
            self._record_coc_event(
                "export.coc_optimization_confirmation_shown",
                attempt_id,
                **self._coc_result_log_fields(result),
                recommendation_count=len(result.optimization_recommendations),
                status="warning",
            )
            if not self._confirm_coc_optimization(result):
                self._record_coc_event(
                    "export.coc_preparation_canceled",
                    attempt_id,
                    operator_choice="return_to_run",
                    status="canceled",
                )
                self._record_coc_terminal(
                    attempt_id,
                    "canceled",
                    "optimization_confirmation",
                    reason_code="operator_returned_to_run",
                    operator_choice="return_to_run",
                    **self._coc_result_log_fields(result),
                )
                return

        serial = str(base_run.metadata.get("Main board serial") or "").strip()
        part_number = str(base_run.metadata.get("Part number") or "").strip()
        tested_by = str(base_run.metadata.get("Tested by") or "").strip()
        if not part_number and serial:
            try:
                part_number = self.coc_exporter.find_part_number(
                    serial,
                    switch_model=coc_model,
                    lookup_parent=DEFAULT_PART_LOOKUP_PARENT,
                )
            except (OSError, LookupError, ValueError):
                pass

        template = None
        output_path = None
        destination = (
            base_run.source_path.parent
            if base_run.source_path is not None
            else None
        )
        try:
            template = self._select_coc_template(
                result.front_panel_channel_count,
                coc_model,
                coc_mode,
                **({"report_wavelengths_nm": result.report_wavelengths_nm} if len(result.report_wavelengths_nm) == 1 else {}),
            )
            if template is None:
                self._record_coc_event(
                    "export.coc_preparation_canceled",
                    attempt_id,
                    operator_choice="template_selection_cancel",
                    status="canceled",
                )
                self._record_coc_terminal(
                    attempt_id,
                    "canceled",
                    "template_selection",
                    reason_code="operator_canceled_template_selection",
                    operator_choice="cancel",
                    **self._coc_result_log_fields(result),
                )
                return
            if destination is None:
                selected_destination = QFileDialog.getExistingDirectory(
                    self,
                    "Select COC output folder",
                    str(DEFAULT_RUN_ROOT),
                )
                if not selected_destination:
                    self._record_coc_terminal(
                        attempt_id,
                        "canceled",
                        "destination_selection",
                        reason_code="operator_canceled_destination_selection",
                        operator_choice="cancel",
                        **self._coc_result_log_fields(result),
                    )
                    return
                destination = Path(selected_destination)
            if self._coc_preparation_snapshot is not None:
                previous = self._coc_preparation_snapshot
                self._current_coc_run_options()
                if previous.fingerprint != self._coc_preparation_snapshot.fingerprint:
                    self._record_coc_terminal(attempt_id, "blocked", "revalidation", reason_code="source_data_changed")
                    QMessageBox.warning(self, "COC data changed", "Saved data or mapping changed while preparing the report. Select Write COC again to review the latest result.")
                    return
            if result.fail_limit_override_db is not None and not self.admin_session.is_active:
                self._record_coc_terminal(attempt_id, "blocked", "authorization", reason_code="admin_required")
                QMessageBox.warning(self, "Administrator mode required", "Administrator mode must remain active to export with a custom COC failure limit.")
                return
            self._record_coc_event(
                "export.coc_started",
                attempt_id,
                run_number=result.base_run_number,
                measurement_count=len(result.measurements),
                destination=destination,
                template_path=template,
                front_panel_channel_count=result.front_panel_channel_count,
                template_capacity=result.template_capacity,
                source_run_numbers=",".join(
                    str(value) for value in result.source_run_numbers
                ),
                considered_run_numbers=",".join(
                    str(value) for value in result.considered_run_numbers
                ),
                excluded_run_numbers=",".join(
                    str(item.get("run_number")) for item in result.excluded_runs
                ),
                switch_model=coc_model,
                wavelength_mode=coc_mode,
                details="Report wavelengths: %s nm; failure limit: %g dB; admin override: %s"
                % ("/".join(map(str, result.report_wavelengths_nm)), result.fail_limit_db,
                   result.fail_limit_override_db is not None),
                status="started",
            )
            output_path = self.coc_exporter.export(
                template,
                destination,
                list(result.measurements),
                part_number,
                serial,
                tested_by=tested_by,
                front_panel_channel_count=result.front_panel_channel_count,
                coc_attempt_id=attempt_id,
                switch_model=coc_model,
                wavelength_mode=coc_mode,
                **({"report_wavelengths_nm": result.report_wavelengths_nm} if len(result.report_wavelengths_nm) == 1 else {}),
                provenance={
                    "report_wavelengths_nm": result.report_wavelengths_nm,
                    "publication_fail_limit_db": result.fail_limit_db,
                    "criteria_run_id": base_run.run_id,
                    "criteria_run_number": base_run.run_number,
                    "criteria": dict(result.effective_criteria),
                    "source_criteria": dict(base_run.criteria or {}),
                    "failure_limit_override": (
                        {"original_limit_db": result.original_fail_limit_db,
                         "export_limit_db": result.fail_limit_db,
                         "authorized_by": self._operator_initials(),
                         "authorized_at_utc": datetime.now(timezone.utc).isoformat()}
                        if result.fail_limit_override_db is not None else None
                    ),
                    "checked_at_utc": self._coc_preparation_snapshot.checked_at_utc.isoformat() if self._coc_preparation_snapshot else None,
                    "source_runs": result.source_run_numbers,
                    "channels": [{"channel": item.record.channel, "run_id": item.source_run_id,
                                  "run_number": item.source_run_number, "measurement_id": item.measurement_id,
                                  "attempt": item.attempt_number} for item in result.channels],
                },
                fail_limit_db=result.fail_limit_db,
            )
            override_text = "; ".join(
                "Channel %d = Run %d / Physical Port %d"
                % (
                    channel.record.channel,
                    channel.source_run_number,
                    channel.physical_port,
                )
                for channel in result.overridden_channels
            ) or "None"
            source_runs = [
                "Run %d" % run_number
                for run_number in result.source_run_numbers
            ] or ["Run %d" % result.base_run_number]
            metadata = dict(base_run.metadata)
            metadata.update(
                {
                    "Part number": part_number,
                    "Main board serial": self.coc_exporter.normalise_serial(serial),
                    "Tested by": tested_by,
                    "Station number": str(
                        base_run.metadata.get("Station number") or "Not recorded"
                    ),
                    "COC output file": output_path.name,
                    "COC output path": str(output_path),
                    "COC exported at": datetime.now().isoformat(timespec="seconds"),
                    "COC template": str(template),
                    "COC switch model": coc_model,
                    "COC wavelength mode": coc_mode,
                    "COC report wavelengths nm": ",".join(map(str, result.report_wavelengths_nm)),
                    "COC failure limit dB": str(result.fail_limit_db),
                    "COC wavelength pair": "%d/%d nm"
                    % tuple(result.report_wavelengths_nm)
                    if len(result.report_wavelengths_nm) == 2
                    else "",
                    "COC front panel channels": str(result.front_panel_channel_count),
                    "COC base run": "Run %d" % result.base_run_number,
                    "COC base run purpose": str(
                        base_run.run_purpose
                        or base_run.metadata.get("run_purpose")
                        or "not recorded"
                    ),
                    "COC source runs": ", ".join(source_runs),
                    "COC retest/replacement overrides": override_text,
                }
            )
            if base_run.source_path is not None:
                self._persist_coc_export_metadata(base_run, metadata)
            if (
                base_run.source_path is not None
                and Path(self.run_data.source_path).resolve()
                == base_run.source_path.resolve()
            ):
                self.run_data.metadata.update(metadata)
                if self.run_recorder is not None:
                    self.run_recorder.metadata = dict(metadata)
        except Exception as error:
            error_fields = {
                "error_type": type(error).__name__,
                "error_message": str(error),
                "destination": output_path or destination or "",
                "template_path": template or "",
                "status": "error",
                **self._coc_result_log_fields(result),
            }
            if output_path is not None and Path(output_path).is_file():
                self._record_coc_event(
                    "export.coc_metadata_persistence_failed",
                    attempt_id,
                    level=SupportLogLevel.ERROR,
                    **error_fields,
                )
                self._record_coc_terminal(
                    attempt_id,
                    "partial_success",
                    "metadata_persistence",
                    reason_code="metadata_persistence_failed",
                    partial_success=True,
                    **error_fields,
                )
                QMessageBox.warning(
                    self,
                    "COC partially saved",
                    (
                        "The COC workbook was created here:\n%s\n\n"
                        "However, the COC provenance metadata could not be saved. "
                        "Keep this file and contact engineering support.\n\n"
                        "Technical error: %s"
                    ) % (output_path, error_fields["error_message"]),
                )
            else:
                self._record_coc_event(
                    "export.coc_failed",
                    attempt_id,
                    level=SupportLogLevel.ERROR,
                    **error_fields,
                )
                failure_stage = (
                    "template_selection" if template is None else "workbook_export"
                )
                self._record_coc_terminal(
                    attempt_id,
                    "failed",
                    failure_stage,
                    reason_code="coc_export_failed",
                    **error_fields,
                )
                QMessageBox.critical(
                    self,
                    "Could not write COC",
                    self._coc_failure_message(failure_stage, error),
                )
            return

        self._record_coc_terminal(
            attempt_id,
            "success",
            "completed",
            destination=output_path,
            template_path=template,
            **self._coc_result_log_fields(result),
        )
        QMessageBox.information(
            self,
            "COC written",
            "The COC was written here:\n%s" % output_path,
        )
        self.statusBar().showMessage("COC written: %s" % output_path.name)

    def set_current_reading_channel(self, channel):
        """Identify the channel associated with the displayed readings."""
        self.current_reading_channel = channel
        if channel is None:
            self.current_channel_label.setText("Channel: -")
        else:
            self.current_channel_label.setText("Channel: %d" % channel)

    def _refresh_reading_status_color(self):
        """Keep the live-reading status readable in either theme."""
        if self.current_loss_1310 is None or self.current_loss_1550 is None:
            color = "#b3bbc5" if self.dark_mode_enabled else "#587073"
        elif self.pending_reading_validation is not None and not self.pending_reading_validation.valid:
            color = "#ff8f86" if self.dark_mode_enabled else "#a33b2f"
        elif not self._uses_approved_limit_profile():
            color = "#72d19a" if self.dark_mode_enabled else "#28704a"
        else:
            assessment = self._profile_for_current_run().classify(
                self.current_loss_1310,
                self.current_loss_1550,
                self.measurement_configuration.opm_wavelengths_nm,
            )
            if assessment.is_fail:
                color = "#ff8f86" if self.dark_mode_enabled else "#a33b2f"
            else:
                color = "#72d19a" if self.dark_mode_enabled else "#28704a"
        self.reading_status_label.setStyleSheet("color: %s;" % color)

    def clear_current_reading(self, channel=None, status="No reading yet"):
        """Clear stale values while optionally showing the routed channel."""
        self.set_current_reading_channel(channel)
        self.current_loss_1310 = None
        self.current_loss_1550 = None
        self.pending_reading_validation = None
        wavelengths = self.measurement_configuration.opm_wavelengths_nm
        self.demo_1310_label.setText("%d nm: -" % wavelengths[0])
        self.demo_1550_label.setText("%d nm: -" % wavelengths[1])
        self.reading_status_label.setText(status)
        self._refresh_reading_status_color()

    def refresh_current_reading(self):
        if self.current_loss_1310 is None or self.current_loss_1550 is None:
            return
        if not self._uses_approved_limit_profile():
            self.reading_status_label.setText("Limits unavailable")
            self._refresh_reading_status_color()
            return
        assessment = self._profile_for_current_run().classify(
            self.current_loss_1310,
            self.current_loss_1550,
            self.measurement_configuration.opm_wavelengths_nm,
        )
        if assessment.is_fail:
            status = "FAIL at %s" % ", ".join(
                "%d nm" % wavelength for wavelength in assessment.fail_wavelengths
            )
        elif assessment.is_too_good and assessment.is_optimization:
            status = "Too good, please verify; optimization warning"
        elif assessment.is_too_good:
            status = "Too good, please verify"
        elif assessment.is_optimization:
            status = "Optimization warning"
        else:
            status = "Pass"
        self.reading_status_label.setText(status)
        self._refresh_reading_status_color()

    def scroll_to_channel(self, channel):
        for row_index in range(self.table.rowCount()):
            item = self.table.item(row_index, 0)
            if item is not None and item.text() == str(channel):
                QTimer.singleShot(
                    0,
                    lambda target=item: self.table.scrollToItem(
                        target,
                        QAbstractItemView.PositionAtBottom,
                    ),
                )
                return

    def record_matches_filter(self, record, limit):
        """Return whether a saved record belongs in the selected table view."""
        filter_index = self.reading_filter.currentIndex()
        profile = self._profile_for_current_run()
        if profile is None:
            return True
        assessment = profile.classify(
            *record.ordered_losses,
            record.opm_wavelengths_nm,
        )
        first_wavelength, second_wavelength = record.opm_wavelengths_nm
        over_1310 = first_wavelength in assessment.fail_wavelengths
        over_1550 = second_wavelength in assessment.fail_wavelengths
        if filter_index == FILTER_WITHIN_LIMIT:
            return not over_1310 and not over_1550
        if filter_index == FILTER_ANY_OVER_LIMIT:
            return over_1310 or over_1550
        if filter_index == FILTER_1310_OVER_LIMIT:
            return over_1310
        if filter_index == FILTER_1550_OVER_LIMIT:
            return over_1550
        if filter_index == FILTER_BOTH_OVER_LIMIT:
            return over_1310 and over_1550
        return True

    def refresh_pending_table_row(self) -> None:
        """Keep repeated provisional samples out of the full-table refresh path."""
        if self.run_data is None:
            return
        if not self.reading_table_presenter.update_pending(
            self.run_data, self.hardware_pending_channel
        ):
            # A channel transition can change filtered membership or add a row.
            self.refresh_table()

    def refresh_table(self):
        if self.run_data is None:
            return
        limits_available = self._uses_approved_limit_profile()
        profile = self._profile_for_current_run() if limits_available else None
        wavelengths = self.run_data.opm_wavelengths_nm
        if not limits_available and self.reading_filter.currentIndex() != FILTER_ALL:
            self.reading_filter.blockSignals(True)
            self.reading_filter.setCurrentIndex(FILTER_ALL)
            self.reading_filter.blockSignals(False)
        comparison_records = {}
        if self.comparison_run_data is not None:
            comparison_records = index_measurements(
                self.comparison_run_data.measurements
            )
        headers = [
            "Channel",
            "%d nm IL (dB)" % wavelengths[0],
            "%d nm IL (dB)" % wavelengths[1],
            "Status",
        ]
        if self.comparison_run_data is not None:
            run_label = (
                "Run %s"
                % (
                    self.comparison_run_number
                    if self.comparison_run_number is not None
                    else "comparison"
                )
            )
            headers.extend(
                [
                    "%s %d nm IL (dB)" % (run_label, wavelengths[0]),
                    "%s %d nm IL (dB)" % (run_label, wavelengths[1]),
                ]
            )
        records = list(self.run_data.measurements)
        pending_channel = self.hardware_pending_channel
        records = [
            record
            for record in records
            if record.channel == pending_channel
            or self.record_matches_filter(
                record, profile.fail_above_db if profile is not None else 0.0
            )
        ]
        if pending_channel is not None and all(
            record.channel != pending_channel for record in records
        ):
            records.append(
                MeasurementRecord.from_wavelengths(
                    pending_channel,
                    {wavelengths[0]: 0.0, wavelengths[1]: 0.0},
                    wavelength_mode=self.run_data.wavelength_mode,
                    measurement_classification=(
                        self.measurement_configuration.classification.value
                    ),
                    source_wavelengths_nm=(
                        self.measurement_configuration.source_wavelengths_nm
                    ),
                    source_ids=self.measurement_configuration.source_ids,
                )
            )
        self.displayed_records = records
        rows = []
        for record in records:
            is_pending = record.channel == self.hardware_pending_channel
            comparison_display_values = (
                comparison_values(comparison_records, record.channel, wavelengths=wavelengths)
                if self.comparison_run_data is not None else ()
            )
            if is_pending:
                values = [str(record.channel), "-", "-", "Taking measurement"]
                values.extend(comparison_display_values)
                rows.append(ReadingTableRow(record.channel, tuple(values)))
                continue
            flagged = False
            if profile is None:
                status = "Limits unavailable"
            else:
                assessment = profile.classify(
                    *record.ordered_losses,
                    record.opm_wavelengths_nm,
                )
                flagged = assessment.is_fail
                status_parts = []
                if assessment.is_fail:
                    status_parts.append(
                        "FAIL at " + ", ".join("%d nm" % wavelength for wavelength in assessment.fail_wavelengths)
                    )
                if assessment.is_too_good:
                    status_parts.append("Too good, please verify")
                if assessment.is_optimization and not assessment.is_fail:
                    status_parts.append("Optimization warning")
                status = "; ".join(status_parts) if status_parts else "Pass"
            values = [
                str(record.channel),
                "%.4f" % record.loss_for(wavelengths[0]),
                "%.4f" % record.loss_for(wavelengths[1]),
                status,
            ]
            values.extend(comparison_display_values)
            rows.append(ReadingTableRow(record.channel, tuple(values), flagged))
        self.reading_table_presenter.refresh(
            self.run_data, headers, rows, pending_channel,
            DARK_DANGER if self.dark_mode_enabled else DANGER,
            DARK_DANGER_TEXT if self.dark_mode_enabled else None,
        )

    def select_over_limit(self):
        if self.run_data is None:
            return
        profile = self._profile_for_current_run()
        self.reading_filter.setCurrentIndex(FILTER_ANY_OVER_LIMIT)
        self.table.clearSelection()
        selected = 0
        for row_index, record in enumerate(self.displayed_records):
            if (
                record.channel != self.hardware_pending_channel
                and profile.classify(
                    *record.ordered_losses,
                    record.opm_wavelengths_nm,
                ).is_fail
            ):
                index = self.table.model().index(row_index, 0)
                self.table.selectionModel().select(
                    index,
                    QItemSelectionModel.Select | QItemSelectionModel.Rows,
                )
                selected += 1
        self.statusBar().showMessage(
            "%d failed channel(s) selected for retest." % selected
        )

    def _show_degraded_logging_warning(self):
        if self.support_logger is None:
            return
        status = self.support_logger.status()
        if not status.fallback_active:
            return
        self.statusBar().showMessage(
            "Support logging is degraded. Testing can continue; see Help > "
            "Support Logs > Logging Status for details.",
            12000,
        )

    def _warn_if_support_logs_exceed_limit(self):
        """Ask the operator to archive or delete logs without auto-deleting."""
        if self.support_logger is None or self._support_log_size_warning_shown:
            return
        status = self.support_logger.status()
        if not status.over_size_limit:
            return
        self._support_log_size_warning_shown = True
        QMessageBox.warning(
            self,
            "Support logs exceed 500 MB",
            "The Light Workbench support logs now exceed 500 MB.\n\n"
            "Logs are retained indefinitely. Please use Open Logs Folder or "
            "Export Support Bundle to archive the logs, then delete older log "
            "files when appropriate.",
        )

    def _support_log_folder(self):
        if self.support_logger is None:
            return DEFAULT_PATHS.support_log_root
        status = self.support_logger.status()
        return Path(status.active_folder)

    def open_support_logs_folder(self):
        folder = self._support_log_folder()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            QMessageBox.warning(
                self,
                "Support Logs",
                "The support log folder could not be created:\n%s" % error,
            )
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            QMessageBox.warning(
                self,
                "Support Logs",
                "The support log folder could not be opened:\n%s" % folder,
            )
            return
        self._record_support(
            SupportEventCategory.OPERATOR,
            "support_logs.folder_opened",
            destination=folder,
            status="success",
        )

    def copy_support_logs_path(self):
        folder = self._support_log_folder()
        QApplication.clipboard().setText(str(folder))
        self.statusBar().showMessage("Support logs folder path copied.", 5000)
        self._record_support(
            SupportEventCategory.OPERATOR,
            "support_logs.path_copied",
            destination=folder,
            status="success",
        )

    def show_logging_status(self):
        if self.support_logger is None:
            QMessageBox.information(
                self,
                "Support Logging Status",
                "Support logging was not initialized for this application session.",
            )
            return
        LoggingStatusDialog(self.support_logger.status(), self).exec_()

    def export_support_bundle_dialog(self):
        if self.support_logger is None:
            QMessageBox.warning(
                self,
                "Export Support Bundle",
                "Support logging is not available in this session.",
            )
            return
        dialog = SupportBundleDialog(self)
        if dialog.exec_() != QDialog.Accepted:
            return
        suggested = "LightWorkbench-Support-%s.zip" % datetime.now().strftime(
            "%Y%m%d-%H%M%S"
        )
        selected, _ = QFileDialog.getSaveFileName(
            self,
            "Export Support Bundle",
            str(Path.home() / "Documents" / suggested),
            "ZIP archives (*.zip)",
        )
        if not selected:
            return
        if not self.support_logger.flush(2.0):
            QMessageBox.warning(
                self, "Could not flush support logs",
                "The support logs could not be flushed before export. "
                "Check Help > Support Logs > Logging Status, then retry export.",
            )
            return
        try:
            try:
                dependency_report = collect_dependency_report().as_text()
            except Exception as error:
                dependency_report = "Dependency report unavailable: %s" % error
            status = self.support_logger.status()
            result = export_support_bundle(
                selected,
                log_root=status.active_folder,
                start_date=dialog.start_date,
                end_date=dialog.end_date,
                application_name=APP_NAME,
                application_version=APP_VERSION,
                dependency_report=dependency_report,
                configuration_summary={
                    "application_version": APP_VERSION,
                    "dark_mode": bool(self.dark_mode_enabled),
                    "live_write_mode": bool(self.live_write_mode_enabled),
                    "run_root": str(DEFAULT_RUN_ROOT),
                    "support_log_root": status.active_folder,
                    "support_log_fallback_active": status.fallback_active,
                },
            )
        except Exception as error:
            self._record_support(
                SupportEventCategory.EXPORT,
                "export.support_bundle_failed",
                level=SupportLogLevel.ERROR,
                error_type=type(error).__name__,
                error_message=str(error),
                status="error",
            )
            QMessageBox.critical(self, "Export Support Bundle", str(error))
            return
        self._record_support(
            SupportEventCategory.EXPORT,
            "export.support_bundle_completed",
            destination=result.path,
            selected_start_date=dialog.start_date.isoformat(),
            selected_end_date=dialog.end_date.isoformat(),
            file_count=result.included_file_count,
            status="success",
        )
        QMessageBox.information(
            self,
            "Support Bundle Exported",
            "The support bundle was written here:\n%s" % result.path,
        )


def main():
    support_logger = SupportLoggingService.create_default()
    set_support_logging_service(support_logger)
    install_exception_hooks(support_logger)
    support_logger.record(
        SupportEventCategory.APPLICATION,
        "application.started",
        application_name=APP_NAME,
        details="Support logging initialized.",
        status="started",
    )
    app = QApplication(sys.argv)
    icon_path = bundled_asset_path(NORMAL_BRANDING_ASSET)
    if icon_path:
        app.setWindowIcon(QIcon(str(icon_path)))
    if "--check-dependencies" in sys.argv[1:]:
        dialog = DependencyCheckDialog(collect_dependency_report())
        dialog.show()
        try:
            return app.exec_()
        finally:
            support_logger.shutdown()
            set_support_logging_service(None)
    settings = QSettings("Light Workbench", "LightWorkbench")
    sign_in = OperatorSessionDialog(
        startup=True, station_number=settings.value(LAST_STATION_SETTING, 0)
    )
    if sign_in.exec_() != QDialog.Accepted or sign_in.identity is None:
        support_logger.shutdown()
        set_support_logging_service(None)
        return 0
    settings.setValue(LAST_STATION_SETTING, sign_in.identity.station_number)
    from infrastructure.database.runtime import build_database_primary_workflow

    try:
        database_workflow = build_database_primary_workflow(support_logger)
    except DatabaseConnectionError as error:
        QMessageBox.critical(
            None,
            "Database configuration unavailable",
            "%s\n\nCorrect the database configuration and restart Light Workbench."
            % error.operator_message,
        )
        support_logger.shutdown()
        set_support_logging_service(None)
        return 1
    window = MainWindow(
        sys.argv[1] if len(sys.argv) > 1 else None,
        support_logger=support_logger,
        database_workflow=database_workflow,
        database_settings=database_workflow.database_settings,
        database_health_probe=database_workflow.check_health,
        database_connectivity_probe=database_workflow.check_connectivity,
        operator_session=sign_in.identity,
    )
    window.showMaximized()
    try:
        return app.exec_()
    finally:
        support_logger.shutdown()
        set_support_logging_service(None)


if __name__ == "__main__":
    raise SystemExit(main())
