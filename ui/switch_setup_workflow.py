"""Main-window integration for the multi-board Switch Setup dialog."""

from __future__ import annotations

from uuid import uuid4

from PyQt5.QtWidgets import QMessageBox, QPushButton

from application.switch_setup_workflow import SwitchSetupError, SwitchSetupWorkflow
from domain.database_records import UnitSpec
from domain.part_numbers import parse_osx_part_number
from domain.support_events import SupportEventCategory
from ui.switch_setup_dialog import SwitchSetupDialog


class SwitchSetupWorkflowMixin:
    def _init_switch_setup_workflow(self):
        self._switch_setup_dialog = None
        self._switch_setup_scan_id = ""
        self.hardware_connection_manager.switch_board_scan_finished.connect(
            self._switch_board_scan_finished
        )

    def _build_switch_setup_button(self) -> QPushButton:
        button = QPushButton("Switch Setup...")
        button.setToolTip(
            "Record the internal switches of a multi-board OSX-150: main selector, "
            "channel ranges, selector outputs and physical serials."
        )
        button.clicked.connect(self.show_switch_setup)
        self.switch_setup_button = button
        return button

    def _switch_setup_unit(self, repositories):
        """Return the database unit for the entered identity, creating it on request."""
        serial = self.hardware_main_board_serial.text().strip()
        if not serial:
            raise SwitchSetupError("Enter or detect the main board serial first.")
        unit = repositories.get_by_main_board_serial(serial)
        if unit is not None and unit.front_panel_channel_count is not None:
            return unit
        try:
            part = parse_osx_part_number(self.hardware_part_number.currentText())
        except ValueError as error:
            raise SwitchSetupError(
                "Look up the part number first: %s" % error
            ) from error
        if unit is None:
            answer = QMessageBox.question(
                self,
                "Switch Setup",
                "Unit %s is not in the database yet. Create it with part number %s "
                "(%d front-panel channels)?"
                % (serial, part.value, part.front_panel_channel_count),
            )
            if answer != QMessageBox.Yes:
                return None
        return repositories.get_or_create(
            UnitSpec(
                main_board_serial=serial,
                part_number=part.value,
                front_panel_channel_count=part.front_panel_channel_count,
                unit_model=part.model,
            )
        )

    def show_switch_setup(self) -> None:
        if self.database_workflow is None:
            QMessageBox.information(
                self, "Switch Setup", "Switch Setup requires the database to be enabled."
            )
            return
        operator = self._operator_initials()
        if not operator:
            QMessageBox.information(
                self, "Switch Setup", "Enter Tested by before changing the switch setup."
            )
            return
        repositories = self.database_workflow.repositories
        workflow = SwitchSetupWorkflow(repositories)
        try:
            unit = self._switch_setup_unit(repositories)
            if unit is None:
                return
            state = workflow.load(unit.unit_id)
        except SwitchSetupError as error:
            QMessageBox.information(self, "Switch Setup", str(error))
            return
        except Exception as error:  # database unavailable or similar
            QMessageBox.warning(self, "Switch Setup", "Could not load the setup: %s" % error)
            return

        def save(entries, **options):
            try:
                return workflow.save(state, entries, operator, **options)
            except SwitchSetupError:
                raise
            except Exception as error:
                raise SwitchSetupError("The setup could not be saved: %s" % error) from error

        def copy_from(main_board_serial):
            try:
                return workflow.copy_layout_from(main_board_serial)
            except SwitchSetupError:
                raise
            except Exception as error:
                raise SwitchSetupError(str(error)) from error

        dialog = SwitchSetupDialog(state, save=save, copy_from=copy_from, parent=self)
        dialog.scan_requested.connect(self._request_switch_board_scan)
        self._switch_setup_dialog = dialog
        try:
            accepted = dialog.exec_()
        finally:
            self._switch_setup_dialog = None
            self._switch_setup_scan_id = ""
        record = dialog.result_record
        if not accepted:
            return
        if record is None:
            self.statusBar().showMessage("Switch setup unchanged.", 5000)
            return
        self._record_support(
            SupportEventCategory.WORKFLOW,
            "switch_setup.saved",
            unit_serial=state.main_board_serial,
            status="success",
            details="%d active; %d installed, %d corrected, %d removed, %d attested"
            % (
                len(record.active),
                len(record.installed),
                len(record.corrected),
                len(record.removed),
                len(record.attestations),
            ),
        )
        self.statusBar().showMessage(
            "Switch setup saved for %s (%d switches)."
            % (state.main_board_serial, len(record.active)),
            8000,
        )

    def _request_switch_board_scan(self) -> None:
        dialog = self._switch_setup_dialog
        if dialog is None:
            return
        operation_id = uuid4().hex
        self._switch_setup_scan_id = operation_id
        try:
            self.hardware_connection_manager.request_switch_board_scan(operation_id)
        except Exception as error:
            self._switch_setup_scan_id = ""
            dialog.apply_scan_result(None, error)

    def _switch_board_scan_finished(self, operation_id, result, error) -> None:
        dialog = self._switch_setup_dialog
        if dialog is None or operation_id != self._switch_setup_scan_id:
            return
        self._switch_setup_scan_id = ""
        dialog.apply_scan_result(result, error)


__all__ = ["SwitchSetupWorkflowMixin"]
