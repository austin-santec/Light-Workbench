"""Qt presentation for selecting and validating COC source runs."""

from __future__ import annotations

from pathlib import Path
import math

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from domain.coc_preparation import CocPreparationResult, CocSourceRun
from domain.part_numbers import infer_front_panel_channel_count
from domain.coc_report import report_scope_label, report_wavelengths


class CocExportDialog(QDialog):
    """Choose report context and show the automatic history projection."""

    def __init__(
        self,
        run_options,
        prepare_callback,
        *,
        front_panel_count_resolver=None,
        # Retained as an ignored keyword for callers from older releases. The
        # UI no longer accepts or uses an operator-supplied count.
        initial_channel_count=None,
        current_run_path: str | Path | None = None,
        validation_blocked_callback=None,
        report_prepare_callback=None,
        refresh_sources_callback=None,
        current_unit=False,
        preferred_run_id=None,
        checked_at_utc=None,
        admin_allowed: bool = False,
        override_prepare_callback=None,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Prepare COC")
        self.resize(650, 520)
        self.run_options = list(run_options)
        self.prepare_callback = prepare_callback
        self.report_prepare_callback = report_prepare_callback
        self.refresh_sources_callback = refresh_sources_callback
        self.current_unit = current_unit
        self.preferred_run_id = preferred_run_id
        self.admin_allowed = admin_allowed
        self.override_prepare_callback = override_prepare_callback
        self.front_panel_count_resolver = (
            front_panel_count_resolver or infer_front_panel_channel_count
        )
        self.validation_blocked_callback = validation_blocked_callback
        self.current_run_path = (
            Path(current_run_path).resolve() if current_run_path else None
        )
        self.preparation_result: CocPreparationResult | None = None
        self.preparation_error: Exception | None = None

        layout = QVBoxLayout(self)
        explanation = QLabel(
            "The front-panel channel count is read from the selected run's part "
            "number. All compatible persisted run history is considered "
            "automatically; the newest saved measurement for each channel wins. "
            "A newer failure is never replaced with an older passing reading."
        )
        explanation.setWordWrap(True)
        layout.addWidget(explanation)

        form = QFormLayout()
        self.part_number_label = QLabel("Not selected")
        self.part_number_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow("Part number:", self.part_number_label)
        self.front_panel_count_label = QLabel("Unavailable")
        form.addRow("Front-panel channels:", self.front_panel_count_label)
        self.identity_label = QLabel()
        self.identity_label.setWordWrap(True)
        self.identity_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        form.addRow("Unit / switch:", self.identity_label)

        self.base_run_combo = QComboBox()
        for option in self.run_options:
            self.base_run_combo.addItem(option.label, option.source)
        form.addRow("Context run:", self.base_run_combo)
        if current_unit:
            self.base_run_combo.hide()
            form.labelForField(self.base_run_combo).hide()
        self.report_scope = QComboBox()
        form.addRow("COC wavelengths:", self.report_scope)
        self.failure_limit_override = QCheckBox("Override COC failure limit (admin)")
        self.failure_limit_input = QLineEdit()
        self.failure_limit_input.setMaximumWidth(140)
        self.failure_limit_input.setPlaceholderText("Failure limit in dB")
        self.failure_limit_input.setToolTip(
            "Export only. Enter a positive limit in dB; saved run criteria are unchanged."
        )
        self.failure_limit_input.setEnabled(False)
        form.addRow(self.failure_limit_override, self.failure_limit_input)
        self.failure_limit_override.setVisible(admin_allowed)
        self.failure_limit_input.setVisible(admin_allowed)
        self.checked_label = QLabel()
        self.set_checked_time(checked_at_utc)
        form.addRow("Source data checked:", self.checked_label)

        self.use_supplemental_checkbox = QCheckBox("Use replacement/retest run")
        self.supplemental_run_combo = QComboBox()
        self.supplemental_run_combo.setEnabled(False)
        # Retain these objects as a compatibility surface for older callers,
        # but do not expose a manual supplemental-run picker to operators.
        self.use_supplemental_checkbox.setVisible(False)
        self.supplemental_run_combo.setVisible(False)
        layout.addLayout(form)

        summary_label = QLabel("Preparation summary")
        summary_label.setObjectName("metric")
        layout.addWidget(summary_label)
        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setMinimumHeight(260)
        layout.addWidget(self.summary, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        self.write_button = QPushButton("Validate and Write COC")
        self.write_button.clicked.connect(self._validate_and_accept)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.write_button)
        layout.addLayout(buttons)

        self._choose_defaults()
        self._rebuild_report_scopes()
        self._rebuild_supplemental_options()
        self.base_run_combo.currentIndexChanged.connect(
            self._base_selection_changed
        )
        self.use_supplemental_checkbox.toggled.connect(
            self._supplemental_toggled
        )
        self.supplemental_run_combo.currentIndexChanged.connect(
            self.refresh_summary
        )
        self.refresh_summary()
        self.report_scope.currentIndexChanged.connect(self.refresh_summary)
        self.failure_limit_override.toggled.connect(self._failure_limit_toggled)
        self.failure_limit_input.textChanged.connect(self.refresh_summary)

    @property
    def fail_limit_override_db(self) -> float | None:
        if not self.failure_limit_override.isChecked():
            return None
        if not self.admin_allowed:
            raise PermissionError("Administrator mode is required to override the COC failure limit.")
        try:
            value = float(self.failure_limit_input.text())
        except ValueError as error:
            raise ValueError("Enter a finite, positive COC failure limit in dB.") from error
        if not math.isfinite(value) or value <= 0:
            raise ValueError("Enter a finite, positive COC failure limit in dB.")
        return value

    def _failure_limit_toggled(self, checked: bool) -> None:
        self.failure_limit_input.setEnabled(checked and self.admin_allowed)
        self.refresh_summary()

    def set_checked_time(self, value):
        self.checked_label.setText(value.isoformat(timespec="seconds") if value else "Saved file data")

    @property
    def report_wavelengths_nm(self):
        base = self.base_run
        model = str((base.criteria or {}).get("model") or base.metadata.get("Switch model") or "OSX-150")
        mode = base.metadata.get("Wavelength mode") or (base.measurements[0].wavelength_mode if base.measurements else "SM")
        selected = self.report_scope.currentData()
        return report_wavelengths(model, mode, (selected,) if selected else None)

    def _rebuild_report_scopes(self):
        selected = self.report_scope.currentData()
        self.report_scope.blockSignals(True)
        self.report_scope.clear()
        self.report_scope.addItem("Both wavelengths (default)", None)
        base = self.base_run
        if base is not None:
            model = str((base.criteria or {}).get("model") or base.metadata.get("Switch model") or "OSX-150")
            mode = base.metadata.get("Wavelength mode") or (base.measurements[0].wavelength_mode if base.measurements else "SM")
            if model == "OSX-150" and mode == "SM":
                self.report_scope.addItem("1310 nm only", 1310)
                self.report_scope.addItem("1550 nm only", 1550)
        index = self.report_scope.findData(selected)
        self.report_scope.setCurrentIndex(max(0, index))
        self.report_scope.blockSignals(False)

    def _prepare(self, base, count):
        others = self._other_source_runs(base)
        override = self.fail_limit_override_db
        if override is not None:
            if self.override_prepare_callback is None:
                raise PermissionError("This caller does not support administrator COC limit overrides.")
            return self.override_prepare_callback(
                base, count, others, self.report_wavelengths_nm, override,
            )
        if self.report_prepare_callback is not None:
            return self.report_prepare_callback(base, count, others, self.report_wavelengths_nm)
        if len(self.report_wavelengths_nm) != 2:
            raise ValueError("This caller does not support single-wavelength report preparation.")
        return self.prepare_callback(base, count, others)

    @property
    def base_run(self) -> CocSourceRun | None:
        return self.base_run_combo.currentData()

    @property
    def supplemental_run(self) -> CocSourceRun | None:
        if not self.use_supplemental_checkbox.isChecked():
            return None
        return self.supplemental_run_combo.currentData()

    @property
    def source_runs(self) -> tuple[CocSourceRun, ...]:
        """Return every persisted source available to the automatic projection."""
        return tuple(option.source for option in self.run_options)

    def _other_source_runs(self, base: CocSourceRun) -> tuple[CocSourceRun, ...]:
        return tuple(
            source
            for source in self.source_runs
            if source.source_identifier != base.source_identifier
            or source.run_number != base.run_number
        )

    def _choose_defaults(self):
        if self.current_unit and self.run_options:
            index = next((i for i, option in enumerate(self.run_options)
                          if option.source.run_id == self.preferred_run_id), None)
            if index is None:
                index = max(range(len(self.run_options)), key=lambda i: self.run_options[i].source.run_number)
            self.base_run_combo.setCurrentIndex(index)
            return
        def coverage(option):
            try:
                count = self._front_panel_count_for(option.source)
            except (TypeError, ValueError):
                return (0, 0, -option.source.run_number)
            channels = {
                record.channel
                for record in option.source.measurements
                if 1 <= record.channel <= count
            }
            try:
                result = self.prepare_callback(
                    option.source,
                    count,
                    self._other_source_runs(option.source),
                )
                compatible = not result.validation_issues
            except (TypeError, ValueError):
                compatible = False
            return (int(compatible), len(channels), -option.source.run_number)

        if self.run_options:
            best = max(range(len(self.run_options)), key=lambda index: coverage(self.run_options[index]))
            self.base_run_combo.setCurrentIndex(best)

    def _front_panel_count_for(self, source):
        """Resolve the selected source run's count from its saved part number."""
        part_number = str(source.metadata.get("Part number") or "").strip()
        count = self.front_panel_count_resolver(part_number)
        if count is None:
            raise ValueError(
                "The selected context run does not contain a valid OSX part number "
                "with a three-digit front-panel channel field."
            )
        return int(count)

    def _rebuild_supplemental_options(self):
        previous = self.supplemental_run_combo.currentData()
        base = self.base_run
        self.supplemental_run_combo.blockSignals(True)
        self.supplemental_run_combo.clear()
        preferred_index = -1
        for option in self.run_options:
            if base is not None and option.source.run_number == base.run_number:
                continue
            index = self.supplemental_run_combo.count()
            self.supplemental_run_combo.addItem(option.label, option.source)
            if previous is not None and option.source.run_number == previous.run_number:
                preferred_index = index
            elif (
                self.current_run_path is not None
                and option.source.source_path is not None
                and option.source.source_path.resolve() == self.current_run_path
            ):
                preferred_index = index
        if preferred_index >= 0:
            self.supplemental_run_combo.setCurrentIndex(preferred_index)
            self.use_supplemental_checkbox.setChecked(True)
        self.supplemental_run_combo.blockSignals(False)
        available = self.supplemental_run_combo.count() > 0
        self.use_supplemental_checkbox.setEnabled(available)
        if not available:
            self.use_supplemental_checkbox.setChecked(False)
        self.supplemental_run_combo.setEnabled(
            available and self.use_supplemental_checkbox.isChecked()
        )

    def _base_selection_changed(self, _index):
        self._rebuild_report_scopes()
        self._rebuild_supplemental_options()
        self.refresh_summary()

    def _supplemental_toggled(self, checked):
        self.supplemental_run_combo.setEnabled(
            checked and self.supplemental_run_combo.count() > 0
        )
        self.refresh_summary()

    def refresh_summary(self, *_args):
        base = self.base_run
        count = None
        if base is None:
            self.part_number_label.setText("Not selected")
            self.front_panel_count_label.setText("Unavailable")
            self.preparation_error = None
            self.preparation_result = None
            self.summary.setPlainText("No persisted run with written readings is available.")
            self.write_button.setEnabled(False)
            return
        self.preparation_error = None
        try:
            self.identity_label.setText("%s / %s — %s" % (
                base.metadata.get("Main board serial") or "Not recorded",
                base.metadata.get("Switch serial") or "Not recorded",
                base.metadata.get("Operating band") or "Band not recorded",
            ))
            part_number = str(base.metadata.get("Part number") or "").strip()
            count = self._front_panel_count_for(base)
            self.part_number_label.setText(part_number or "Not recorded")
            self.front_panel_count_label.setText(str(count))
            result = self._prepare(base, count)
        except Exception as error:
            # Preparation is a deliberate UI boundary: show the error in the
            # dialog while allowing the caller to record it with its attempt ID.
            self.preparation_error = error
            self.preparation_result = None
            if not str(base.metadata.get("Part number") or "").strip():
                self.part_number_label.setText("Not recorded")
            self.front_panel_count_label.setText("Unavailable" if count is None else str(count))
            self.summary.setPlainText(
                "COC preparation could not be evaluated:\n\n%s\n\n"
                "Review the preparation inputs and saved run details before continuing."
                % error
            )
            self.write_button.setEnabled(False)
            return
        self.preparation_result = result
        if not self.failure_limit_override.isChecked():
            self.failure_limit_input.blockSignals(True)
            self.failure_limit_input.setText(str(result.fail_limit_db))
            self.failure_limit_input.blockSignals(False)
        self.summary.setPlainText(format_coc_summary(result))
        self.write_button.setEnabled(True)

    def _validate_and_accept(self):
        if self.refresh_sources_callback is not None:
            try:
                options, preferred, checked, changed = self.refresh_sources_callback()
                self.set_checked_time(checked)
                if changed:
                    self.run_options = list(options)
                    self.preferred_run_id = preferred
                    self.base_run_combo.blockSignals(True)
                    self.base_run_combo.clear()
                    for option in self.run_options:
                        self.base_run_combo.addItem(option.label, option.source)
                    self._choose_defaults()
                    self.base_run_combo.blockSignals(False)
                    self._rebuild_report_scopes()
                    self.refresh_summary()
                    self.summary.setPlainText("Source data changed. Review this updated result, then validate again.\n\n" + self.summary.toPlainText())
                    return
            except Exception as error:
                self.preparation_error = error
                QMessageBox.warning(self, "Could not refresh COC data", str(error))
                return
        self.refresh_summary()
        result = self.preparation_result
        if result is None:
            return
        if not result.eligible:
            if self.validation_blocked_callback is not None:
                self.validation_blocked_callback(result)
            QMessageBox.warning(
                self,
                "COC cannot be written",
                format_coc_blocking_message(result),
            )
            return
        self.accept()


def format_coc_summary(result: CocPreparationResult) -> str:
    """Return a concise operator-readable preview of prepared report data."""
    lines = [
        "Report scope: %s" % report_scope_label(result.report_wavelengths_nm),
        "Required front-panel channels: %d" % result.front_panel_channel_count,
        "Completed channels available: %d" % len(result.channels),
        "Report metadata: Run %d" % result.base_run_number,
        (
            "COC failure boundary: below %.4f dB (administrator export override; saved %.4f dB)"
            % (result.fail_limit_db, result.original_fail_limit_db)
            if result.fail_limit_override_db is not None
            else "COC failure boundary: below %.4f dB (criteria from Run %d)"
            % (result.fail_limit_db, result.base_run_number)
        ),
        "Report pages: %d (up to 45 channels per page)" % ((result.front_panel_channel_count + 44) // 45),
        "Compatible runs considered: %s"
        % (", ".join("Run %d" % value for value in result.considered_run_numbers) or "None"),
        "Runs supplying current channels: %s"
        % (", ".join("Run %d" % value for value in result.source_run_numbers) or "None"),
        (
            "Base template: %d channels; report expanded to %d channels"
            % (result.template_capacity, result.front_panel_channel_count)
            if result.front_panel_channel_count > result.template_capacity
            else "Template: %d-channel maximum" % result.template_capacity
        ),
    ]
    if result.overridden_channels:
        lines.append("Retest/replacement overrides:")
        lines.extend(
            "  Channel %d = Run %d / Physical Port %d"
            % (
                channel.record.channel,
                channel.source_run_number,
                channel.physical_port,
            )
            for channel in result.overridden_channels
        )
    else:
        lines.append("Retest/replacement overrides: None")
    if result.excluded_runs:
        lines.append("Excluded incompatible runs:")
        lines.extend(
            "  Run %s: %s"
            % (item.get("run_number"), "; ".join(item.get("reasons", ())))
            for item in result.excluded_runs
        )

    lines.append(
        "Missing channels: %s"
        % (", ".join(map(str, result.missing_channels)) or "None")
    )
    if result.failures:
        lines.append("Formal failures:")
        lines.extend(
            "  Channel %d, %d nm: %.4f dB (Run %d, Physical Port %d)"
            % (
                failure.channel,
                failure.wavelength_nm,
                failure.value_db,
                failure.source_run_number,
                failure.physical_port,
            )
            for failure in result.failures
        )
    else:
        lines.append("Formal failures: None")
    if result.invalid_readings or result.validation_issues:
        lines.append("Validation problems:")
        lines.extend(
            "  %s" % issue.message
            for issue in result.invalid_readings + result.validation_issues
        )
    else:
        lines.append("Validation problems: None")
    lines.append(
        "Optimization-review channels: %s"
        % (", ".join(map(str, result.optimization_channels)) or "None")
    )
    lines.append(
        "Available optimization recommendations: %d"
        % len(result.optimization_recommendations)
    )
    lines.append("")
    lines.append(
        "%s COC eligible." % report_scope_label(result.report_wavelengths_nm)
        if result.eligible
        else "Resolve the items above before writing the COC."
    )
    return "\n".join(lines)


def format_coc_blocking_message(result: CocPreparationResult) -> str:
    """Return one complete validation message for a blocked export."""
    lines = ["The COC cannot be written until the following items are resolved:"]
    if result.missing_channels:
        lines.append(
            "Missing required channel(s): %s."
            % ", ".join(map(str, result.missing_channels))
        )
    lines.extend(
        "Channel %d from Run %d has %.4f dB at %d nm (Physical Port %d); "
        "the COC requires every reported value to be below %.4f dB."
        % (
            failure.channel,
            failure.source_run_number,
            failure.value_db,
            failure.wavelength_nm,
            failure.physical_port,
            result.fail_limit_db,
        )
        for failure in result.failures
    )
    lines.extend(issue.message for issue in result.invalid_readings)
    lines.extend(issue.message for issue in result.validation_issues)
    return "\n\n".join(lines)


def format_optimization_warning(result: CocPreparationResult) -> str:
    """Return the advisory text shown before an eligible optimized export."""
    lines = [
        "This COC passes the formal limit, but additional optimization is available.",
        "",
    ]
    for item in result.optimization_recommendations:
        lines.append(
            "Channel %(logical_channel)d / Physical Port %(current_physical_port)d: "
            "%(current_loss_1310_db).4f dB at 1310 nm, "
            "%(current_loss_1550_db).4f dB at 1550 nm"
            % item
        )
        lines.append(
            "  Suggested Physical Port %(candidate_physical_port)d: "
            "%(candidate_loss_1310_db).4f / %(candidate_loss_1550_db).4f dB "
            "(%(improvement_db).4f dB improvement)" % item
        )
    return "\n".join(lines)


__all__ = [
    "CocExportDialog",
    "format_coc_blocking_message",
    "format_coc_summary",
    "format_optimization_warning",
]
