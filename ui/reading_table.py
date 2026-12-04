"""In-place readings-table rendering; no acquisition or persistence behavior."""

from dataclasses import dataclass

from PyQt5.QtCore import QItemSelectionModel, Qt
from PyQt5.QtGui import QBrush, QColor
from PyQt5.QtWidgets import QTableWidget, QTableWidgetItem


@dataclass(frozen=True)
class ReadingTableRow:
    channel: int
    values: tuple[str, ...]
    failed: bool = False


class ReadingTablePresenter:
    def __init__(self, table: QTableWidget) -> None:
        self.table = table
        self.reset()

    def reset(self) -> None:
        self._source = None
        self._pending_channel = None
        self._channels = []
        self._rows_by_channel = {}

    def update_pending(self, source: object, channel: int | None) -> bool:
        """Refresh an already-rendered pending row without rebuilding the table."""
        row = self._rows_by_channel.get(channel)
        if (
            source is not self._source or channel != self._pending_channel
            or row is None or row >= self.table.rowCount()
            or any(self.table.item(row, column) is None for column in range(4))
        ):
            return False
        self._update_cells(row, (str(channel), "-", "-", "Taking measurement"))
        return True

    def refresh(
        self, source: object, headers: list[str], rows: list[ReadingTableRow],
        pending_channel: int | None, failure_background: QColor,
        failure_foreground: QColor | None,
    ) -> None:
        """Publish changed content and retain view state for the same run."""
        table = self.table
        same_source = source is self._source
        selection = table.selectionModel()
        selected = {
            self._channels[index.row()] for index in selection.selectedRows()
            if same_source and index.row() < len(self._channels)
        }
        current = selection.currentIndex()
        current_channel = (
            self._channels[current.row()]
            if same_source and current.isValid() and current.row() < len(self._channels)
            else None
        )
        scroll = (table.horizontalScrollBar().value(), table.verticalScrollBar().value())
        existing_headers = [
            table.horizontalHeaderItem(column).text()
            if table.horizontalHeaderItem(column) is not None else ""
            for column in range(table.columnCount())
        ]
        resize = existing_headers != headers or table.rowCount() != len(rows)
        updates_enabled = table.updatesEnabled()
        signals_blocked = table.blockSignals(True)
        table.setUpdatesEnabled(False)
        try:
            if existing_headers != headers:
                table.setColumnCount(len(headers))
                table.setHorizontalHeaderLabels(headers)
            if table.rowCount() != len(rows):
                table.setRowCount(len(rows))
            for index, row in enumerate(rows):
                resize = self._update_cells(
                    index, row.values,
                    QBrush(failure_background) if row.failed else QBrush(),
                    QBrush(failure_foreground)
                    if row.failed and failure_foreground is not None else QBrush(),
                ) or resize
            self._source = source
            self._pending_channel = pending_channel
            self._channels = [row.channel for row in rows]
            self._rows_by_channel = {
                channel: index for index, channel in enumerate(self._channels)
            }
            if resize:
                table.resizeColumnsToContents()
            selection.clear()
            if same_source:
                for channel in selected:
                    row_index = self._rows_by_channel.get(channel)
                    if row_index is not None:
                        selection.select(
                            table.model().index(row_index, 0),
                            QItemSelectionModel.Select | QItemSelectionModel.Rows,
                        )
                row_index = self._rows_by_channel.get(current_channel)
                if row_index is not None:
                    selection.setCurrentIndex(
                        table.model().index(row_index, min(current.column(), len(headers) - 1)),
                        QItemSelectionModel.NoUpdate,
                    )
                table.horizontalScrollBar().setValue(scroll[0])
                table.verticalScrollBar().setValue(scroll[1])
        finally:
            table.blockSignals(signals_blocked)
            table.setUpdatesEnabled(updates_enabled)

    def _update_cells(
        self, row: int, values: tuple[str, ...],
        background: QBrush | None = None, foreground: QBrush | None = None,
    ) -> bool:
        text_changed = False
        for column, value in enumerate(values[:self.table.columnCount()]):
            item = self.table.item(row, column)
            if item is None:
                item = QTableWidgetItem()
                self.table.setItem(row, column, item)
                text_changed = True
            if item.text() != value:
                item.setText(value)
                text_changed = True
            alignment = Qt.AlignCenter if column == 0 else Qt.AlignLeft | Qt.AlignVCenter
            if item.textAlignment() != alignment:
                item.setTextAlignment(alignment)
            cell_background = (background if column < 4 else None) or QBrush()
            cell_foreground = (foreground if column < 4 else None) or QBrush()
            if item.background() != cell_background:
                item.setBackground(cell_background)
            if item.foreground() != cell_foreground:
                item.setForeground(cell_foreground)
        return text_changed
