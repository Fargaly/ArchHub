"""Court: an Excel workbook ArchHub writes reads back with the same values, and an edit changes only its own cell.

Invented rows in a temporary file, through the engines the Canvas and agents use. No Excel is asked or started.
"""
from __future__ import annotations

import sys
from pathlib import Path

import openpyxl
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "01.APP"))

from nodelang import clean_office_adapter as office  # noqa: E402
from nodelang import host_brokers  # noqa: E402
from nodelang.pipeline_engines import PIPELINE_ENGINES  # noqa: E402

COLUMNS = ['ID', 'Comment', 'Width']
ROWS = [['D-01', 'أبواب الحريق', 900], ['D-02', '=1+1', 1200.5]]


@pytest.fixture
def book(tmp_path, monkeypatch):
    """The write itself; admission is tested in test_word_documents."""
    monkeypatch.setattr(office, '_authorize_coordination_write', lambda *args, **kwargs: None)
    monkeypatch.setattr(office, '_excel_open_book', lambda path: None)
    path = tmp_path / 'project' / 'doors.xlsx'   # the harness keeps its own folders in tmp_path
    PIPELINE_ENGINES['excel.build_workbook'](
        {'path': str(path), 'sheets': [{'name': 'Doors', 'columns': COLUMNS, 'rows': ROWS},
                                       {'name': 'Notes', 'columns': ['Note'], 'rows': [['Keep']]}]}, {})
    return path


def _table(path):
    tables = PIPELINE_ENGINES['excel.read_table']({'path': str(path)}, {})[0]['tables']
    return {table['sheet']: [table['columns'], *(list(row.values()) for row in table['rows'])] for table in tables}


def _range(path, cells, sheet='Doors'):
    out, _said = host_brokers.office_read(
        {'operation': 'excel.read_range', 'file': str(path), 'sheet': sheet, 'range': cells}, {})
    return out['out']['rows']


def test_a_written_workbook_reads_back_and_an_edit_changes_one_cell(book):
    assert _table(book) == {'Doors': [COLUMNS, *ROWS], 'Notes': [['Note'], ['Keep']]}
    PIPELINE_ENGINES['excel.write_cells']({'path': str(book), 'cells': [{'sheet': 'Doors', 'cell': 'B2', 'text': 'Checked'}]}, {})
    edited = [['D-01', 'Checked', 900], ROWS[1]]
    assert _table(book) == {'Doors': [COLUMNS, *edited], 'Notes': [['Note'], ['Keep']]}
    saved = openpyxl.load_workbook(book)   # a second reader, not ArchHub's
    try:
        assert [[cell.value for cell in row] for row in saved['Doors']] == [COLUMNS, *edited]
        assert saved['Doors']['B3'].data_type == 's'   # text that looks like a formula stays text
    finally:
        saved.close()


def test_read_range_returns_the_cells_of_a_real_workbook(book):
    assert _range(book, 'A1:C3') == [COLUMNS, *ROWS]
    assert _range(book, 'B2:D4') == [['أبواب الحريق', 900, ''], ['=1+1', 1200.5, ''], ['', '', '']]
    assert _range(book, 'A2', sheet='Notes') == [['Keep']]
