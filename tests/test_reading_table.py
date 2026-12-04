"""Offscreen regressions for incremental live-table rendering."""

import os
from pathlib import Path
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtGui import QBrush
from PyQt5.QtWidgets import QApplication

from domain.wavelengths import measurement_configuration
from ilm_app import DARK_DANGER, DARK_DANGER_TEXT, DANGER, MainWindow
from run_data import MeasurementRecord, RunData


class ReadingTableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow()
        self.addCleanup(self.window.close)
        self.window.live_write_mode_enabled = True
        self.window.run_data = RunData(
            Path("memory-run"),
            [MeasurementRecord(channel, 1.0, 1.1) for channel in range(1, 49)],
            {}, criteria_snapshot=self.window.limit_profiles["OSX-150"].as_dict(),
        )
        self.window.refresh_table()

    def channels(self):
        return [int(self.window.table.item(row, 0).text())
                for row in range(self.window.table.rowCount())]

    def test_live_samples_preserve_items_selection_scroll_and_pending_values(self):
        window, table = self.window, self.window.table
        window.resize(1100, 700)
        window.show()
        window.hardware_operator_required(48, 48)
        self.app.processEvents()
        table.selectRow(1)
        table.setColumnWidth(0, 600)
        table.setColumnWidth(1, 600)
        self.app.processEvents()
        table.verticalScrollBar().setValue(12)
        table.horizontalScrollBar().setValue(35)
        scroll = (table.horizontalScrollBar().value(), table.verticalScrollBar().value())
        selected = [(index.row(), index.column()) for index in table.selectedIndexes()]
        cells = [[table.item(row, column) for column in range(table.columnCount())]
                 for row in range(table.rowCount())]
        accepted = list(window.run_data.measurements)
        with patch.object(window, "refresh_table", wraps=window.refresh_table) as refresh, patch.object(
            table, "resizeColumnsToContents", wraps=table.resizeColumnsToContents
        ) as resize, patch.object(table, "setRowCount", wraps=table.setRowCount) as row_count:
            for _ in range(10):
                window.hardware_reading_ready(48, 48, 1.2, 1.3)
            self.app.processEvents()
        refresh.assert_not_called()
        resize.assert_not_called()
        row_count.assert_not_called()
        for row, items in enumerate(cells):
            for column, item in enumerate(items):
                self.assertIs(table.item(row, column), item)
        self.assertEqual(selected, [(i.row(), i.column()) for i in table.selectedIndexes()])
        self.assertEqual(scroll, (table.horizontalScrollBar().value(), table.verticalScrollBar().value()))
        self.assertEqual([table.item(47, c).text() for c in range(4)],
                         ["48", "-", "-", "Taking measurement"])
        self.assertEqual(table.item(0, 1).text(), "1.0000")
        self.assertEqual(window.run_data.measurements, accepted)
        self.assertEqual(window.hardware_pending_reading, (48, 48, 1.2, 1.3))

    def test_channel_transition_keeps_filtered_pending_and_comparison_correct(self):
        window = self.window
        window.run_data.measurements = [
            MeasurementRecord(1, 2.6, 1.1), MeasurementRecord(2, 1.0, 1.1),
        ]
        window.comparison_run_data = RunData(
            Path("comparison"), [MeasurementRecord(2, 1.5, 1.6)], {}
        )
        window.comparison_run_number = 7
        window.reading_filter.setCurrentIndex(2)
        self.assertEqual(self.channels(), [1])
        window.hardware_operator_required(2, 50)
        self.assertEqual(self.channels(), [1, 2])
        with patch.object(window, "refresh_table", wraps=window.refresh_table) as refresh:
            window.hardware_reading_ready(2, 50, 1.2, 1.3)
            refresh.assert_not_called()
            self.assertEqual([window.table.item(1, c).text() for c in (4, 5)],
                             ["1.5000", "1.6000"])
            window.hardware_operator_required(3, 51)
            refresh.assert_called_once_with()
        self.assertEqual(self.channels(), [1, 3])
        self.assertEqual(window.table.item(0, 3).text(), "FAIL at 1310 nm")
        self.assertEqual(window.table.item(1, 3).text(), "Taking measurement")

    def test_refresh_reuses_cells_and_only_resizes_for_content_or_structure(self):
        window, table = self.window, self.window.table
        original = table.item(0, 1)
        with patch.object(table, "resizeColumnsToContents", wraps=table.resizeColumnsToContents) as resize:
            window.refresh_table()
            resize.assert_not_called()
            window.run_data.measurements[0] = MeasurementRecord(1, 1.8, 1.9)
            window.refresh_table()
            resize.assert_called_once_with()
            self.assertIs(table.item(0, 1), original)
            self.assertEqual(original.text(), "1.8000")
            resize.reset_mock()
            window.comparison_run_data = RunData(Path("comparison"), [], {})
            window.comparison_run_number = 2
            window.refresh_table()
            resize.assert_called_once_with()
            self.assertEqual(table.columnCount(), 6)
            resize.reset_mock()
            window.comparison_run_data = None
            window.refresh_table()
            resize.assert_called_once_with()
            self.assertEqual(table.columnCount(), 4)

    def test_retest_restores_failure_brushes_and_resets_them_after_pass(self):
        window, table = self.window, self.window.table
        for dark in (False, True):
            with self.subTest(dark=dark):
                window.dark_mode_enabled = dark
                window.hardware_session.clear_pending()
                window.run_data.measurements[0] = MeasurementRecord(1, 2.6, 2.7)
                window.refresh_table()
                cell = table.item(0, 1)
                self.assertEqual(cell.background().color(), DARK_DANGER if dark else DANGER)
                if dark:
                    self.assertEqual(cell.foreground().color(), DARK_DANGER_TEXT)
                window.hardware_operator_required(1, 49)
                self.assertIs(table.item(0, 1), cell)
                self.assertEqual(cell.background(), QBrush())
                window.hardware_reading_ready(1, 49, 1.2, 1.3)
                window.hardware_session.clear_pending()
                window.refresh_table()
                self.assertIn("FAIL", table.item(0, 3).text())
                window.run_data.measurements[0] = MeasurementRecord(1, 1.2, 1.3)
                window.refresh_table()
                self.assertEqual(table.item(0, 3).text(), "Pass")
                self.assertEqual(cell.background(), QBrush())
                self.assertEqual(cell.foreground(), QBrush())

    def test_filter_refresh_preserves_selection_by_channel_not_row(self):
        window, table = self.window, self.window.table
        window.run_data.measurements[2] = MeasurementRecord(3, 2.6, 1.1)
        window.refresh_table()
        table.setCurrentCell(2, 1)
        table.selectRow(2)
        window.reading_filter.setCurrentIndex(2)
        self.assertEqual(self.channels(), [3])
        self.assertEqual([index.row() for index in table.selectionModel().selectedRows()], [0])
        self.assertEqual(table.currentRow(), 0)
        window.reading_filter.setCurrentIndex(0)
        self.assertEqual([index.row() for index in table.selectionModel().selectedRows()], [2])
        self.assertEqual(table.currentRow(), 2)

    def test_clear_and_new_run_do_not_reuse_old_pending_row(self):
        window = self.window
        window.hardware_operator_required(48, 48)
        window.table.selectRow(0)
        self.assertTrue(window.clear_workspace(confirm=False))
        self.assertEqual(window.table.rowCount(), 0)
        window.run_data = RunData(Path("new-run"), [], {})
        window.hardware_operator_required(1, 1)
        window.hardware_reading_ready(1, 1, 1.2, 1.3)
        self.assertEqual(self.channels(), [1])
        self.assertEqual(window.table.item(0, 3).text(), "Taking measurement")
        self.assertEqual(window.table.selectedIndexes(), [])

    def test_mm_load_changes_headers_and_live_updates_keep_comparison_values(self):
        window = self.window
        window.measurement_configuration = measurement_configuration("MM")
        window.run_data = RunData(
            Path("mm-run"), [MeasurementRecord.from_wavelengths(
                1, {850: 0.6, 1300: 0.5}, wavelength_mode="MM",
                source_wavelengths_nm=(850, 1300),
            )], {"Wavelength mode": "MM"},
        )
        window.comparison_run_data = window.run_data
        window.comparison_run_number = 2
        window.refresh_table()
        self.assertEqual(window.table.horizontalHeaderItem(1).text(), "850 nm IL (dB)")
        self.assertEqual(window.table.horizontalHeaderItem(2).text(), "1300 nm IL (dB)")
        window.hardware_operator_required(1, 1)
        with patch.object(window, "refresh_table", wraps=window.refresh_table) as refresh:
            window.hardware_reading_ready(1, 1, 0.4, 0.3)
        refresh.assert_not_called()
        self.assertEqual([window.table.item(0, column).text() for column in (4, 5)],
                         ["0.6000", "0.5000"])


if __name__ == "__main__":
    unittest.main()
