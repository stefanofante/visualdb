"""Clipboard handlers complete after NiceGUI's synchronous write call."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from nicegui import ui

from dbvisual.app.components.grid import SheetGrid
from dbvisual.app.components import analysis_view


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_sheet_copy_confirms_after_synchronous_clipboard_write(monkeypatch):
    write = Mock(return_value=None)
    monkeypatch.setattr(ui.clipboard, "write", write)
    grid = SimpleNamespace(_shown_rows=AsyncMock(return_value=[{"x": 1}]),
                           to_tsv=Mock(return_value="x\n1"), _exported=Mock())
    await SheetGrid.copy_tsv(grid)
    write.assert_called_once_with("x\n1")
    grid._exported.assert_called_once_with("Copied", 1)


@pytest.mark.anyio
async def test_analysis_copy_confirms_after_synchronous_clipboard_write(monkeypatch):
    write, notify = Mock(return_value=None), Mock()
    monkeypatch.setattr(ui.clipboard, "write", write)
    monkeypatch.setattr(ui, "notify", notify)
    frozen = SimpleNamespace(title="Analysis", summary="one row")
    monkeypatch.setattr(analysis_view, "freeze", lambda _: frozen)
    monkeypatch.setattr(analysis_view, "rows_tsv", lambda _: "x\n1")
    await analysis_view.AnalysisView._export_rows(SimpleNamespace(session=None), "tsv")
    write.assert_called_once_with("x\n1")
    notify.assert_called_once_with("Copied: one row", type="positive")
