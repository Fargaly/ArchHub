"""Reach the desktop applications that are already open, or say none is.

One bridge for the family that speaks COM. Word, Excel and PowerPoint
differ only in what they call the thing they hold open -- Documents,
Workbooks, Presentations -- so the difference is a table here rather than
three modules that repeat each other.

Reads attach to existing hosts. Only an authenticated owner run with
excel.open's show parameter enabled may explicitly open a workbook.
"""
from __future__ import annotations

import re
import json
import os
import shutil
import tempfile
import threading
import time
from datetime import date, time as datetime_time, timedelta
from pathlib import Path
import zipfile
import xml.etree.ElementTree as ET
from typing import Mapping


# One specification drives the executable catalogue, library and wire types.
COORDINATION_NODES = {'outlook.search': {'engine': 'outlook.search',
                    'title': 'Search correspondence',
                    'params': {'folders': ['inbox', 'sent'],
                               'since': '',
                               'keywords': [],
                               'include_body': False,
                               'include_attachments': False,
                               'limit': 100,
                               'scan_limit': 1000,
                               'store_id': ''},
                    'outputs': {'out': 'list'}},
 'outlook.read_thread': {'engine': 'outlook.read_thread',
                         'title': 'Read correspondence thread',
                         'params': {'folders': ['inbox', 'sent'],
                                    'conversation_id': '',
                                    'message_id': '',
                                    'store_id': '',
                                    'include_body': True,
                                    'include_attachments': True,
                                    'limit': 100,
                                    'scan_limit': 1000},
                         'outputs': {'out': 'list'}},
 'library.draft_email': {'engine': 'library.draft_email',
                         'title': 'Email draft',
                         'params': {'to': '',
                                    'cc': '',
                                    'subject': '',
                                    'body': '',
                                    'body_format': 'text',
                                    'attachments': [],
                                    'reply_to': '',
                                    'forward_of': '',
                                    'store_id': '',
                                    'signature': '',
                                    'signature_dir': '',
                                    'subject_case': 'UPPER',
                                    'show': False},
                         'outputs': {'out': 'object'}},
 'excel.read_table': {'engine': 'excel.read_table',
                      'title': 'Read comment tables',
                      'params': {'path': '',
                                 'sheets': [],
                                 'header_row': 1,
                                 'id_column_regex': '(?i)^(id|no\\.?|ref(?:erence)?|comment\\s*(?:id|no\\.?))$',
                                 'id_regex': '',
                                 'text_column': '',
                                 'data_only': True},
                      'outputs': {'out': 'list', 'rows': 'list', 'tables': 'list'}},
 'excel.build_workbook': {'engine': 'excel.build_workbook',
                          'title': 'Build coordination workbook',
                          'params': {'path': '',
                                     'sheets': [],
                                     'columns': [],
                                     'rows': [],
                                     'validation': {},
                                     'formulas': {},
                                     'images': [],
                                     'filters': True,
                                     'wrap': True,
                                     'overwrite': False,
                                     'grant': {}},
                          'outputs': {'out': 'string', 'file': 'string', 'attachments': 'list'}},
 'excel.write_cells': {'engine': 'excel.write_cells',
                       'title': 'Update workbook cells',
                       'params': {'path': '',
                                  'cells': [],
                                  'retry_count': 3,
                                  'retry_seconds': 0.2,
                                  'shared': False,
                                  'grant': {}},
                       'outputs': {'out': 'string', 'file': 'string'}},
 'excel.share_workbook': {'engine': 'excel.share_workbook',
                          'title': 'Share coordination workbook',
                          'params': {'path': '', 'destination': '', 'overwrite': False, 'grant': {}},
                          'outputs': {'out': 'string', 'file': 'string'}},
 'excel.open': {'engine': 'excel.open',
                'title': 'Show workbook',
                'params': {'path': '', 'show': False},
                'outputs': {'out': 'object'}},
 'word.read_document': {'engine': 'word.read_document',
                        'title': 'Read Word file',
                        'params': {'path': '', 'start': 1, 'limit': 500},
                        'outputs': {'out': 'list', 'text': 'string', 'total': 'integer'}},
 'word.write_document': {'engine': 'word.write_document',
                         'title': 'Edit Word file',
                         'params': {'path': '', 'replace': [], 'append': [], 'grant': {}},
                         'outputs': {'out': 'string', 'file': 'string', 'replaced': 'integer'}},
 'pdf.extract_text': {'engine': 'pdf.extract_text',
                      'title': 'Read PDF pages',
                      'params': {'path': '', 'pages': []},
                      'outputs': {'out': 'list'}},
 'pdf.snip': {'engine': 'pdf.snip',
              'title': 'Clip PDF evidence',
              'params': {'path': '',
                         'page': 1,
                         'phrase': '',
                         'occurrence': 1,
                         'margin': 20,
                         'dpi': 144,
                         'image_cell': 'D2',
                         'output': '',
                         'overwrite': False,
                         'grant': {}},
              'outputs': {'out': 'object', 'file': 'string', 'images': 'list'}}}
for _operation, _label, _reference in (
    ('outlook.reply_draft', 'Reply draft', 'reply_to'),
    ('outlook.forward_draft', 'Forward draft', 'forward_of'),
):
    _defaults = dict(COORDINATION_NODES['library.draft_email']['params'])
    _defaults.update(message_id='', **{_reference: ''})
    COORDINATION_NODES[_operation] = {'engine': _operation, 'title': _label, 'params': _defaults, 'outputs': {'out': 'object'}}


def coordination_catalogue():
    entries = []
    for spec in COORDINATION_NODES.values():
        engine, label, defaults, outputs = spec['engine'], spec['title'], spec['params'], spec['outputs']
        interfaces, parameters = {}, {}
        for name, default in defaults.items():
            kind = ('boolean' if isinstance(default, bool) else 'integer' if isinstance(default, int)
                    else 'number' if isinstance(default, float) else 'list' if isinstance(default, list)
                    else 'object' if isinstance(default, dict) else 'string')
            parameters[name] = {'type': kind, 'editor': 'text', 'default': default}
            interfaces[name] = {'direction': 'input', 'type': kind}
        interfaces['in'] = {'direction': 'input', 'type': 'string' if engine == 'library.draft_email' else 'object'}
        interfaces.update({name: {'direction': 'output', 'type': kind} for name, kind in outputs.items()})
        entries.append({'name': label, 'engine': engine, 'category': 'Office',
                        'description': label, 'parameters': parameters, 'interfaces': interfaces})
    return tuple(entries)


def coordination_arguments(operation, params, feeds):
    if operation in ('library.draft_email', 'outlook.reply_draft', 'outlook.forward_draft') and any(
            str(name).casefold() in ('send', 'send_now', 'auto_send') for name in (*params, *feeds)):
        raise ValueError('draft-only: sending is not supported')
    defaults = COORDINATION_NODES[operation]['params']
    params = {name: params.get(name, default) for name, default in defaults.items()}
    for name in defaults:
        if name in feeds and feeds[name] is not None:
            params[name] = feeds[name]
        value = params[name]
        if isinstance(value, str) and isinstance(defaults[name], (list, dict, bool)):
            params[name] = json.loads(value)
        expected = type(defaults[name])
        if expected in (list, dict, bool) and type(params[name]) is not expected:
            raise ValueError('%s must be %s' % (name, expected.__name__))
        if expected in (int, float):
            if isinstance(params[name], bool):
                raise ValueError('%s must be numeric' % name)
            params[name] = expected(params[name])
    if 'path' in defaults and not str(params['path']).strip():
        raise ValueError('set path')
    return params


def coordination_write_request(operation, arguments):
    return {'operation': operation, **{k: v for k, v in arguments.items()
                                      if k not in ('grant', 'file_grant', 'permit')}}


def _authorize_coordination_write(operation, arguments, destination, *, owner_admitted=False):
    from .nodeslib_v2_engines import _require_file_grant, _digest_payload
    if arguments.get('grant'):
        _require_file_grant({**arguments, 'path': str(destination)}, operation='write_file',
                            input_digest=_digest_payload(coordination_write_request(operation, arguments)))
        return
    if not owner_admitted:
        raise ValueError('Office output requires this account owner Canvas run or a verified file grant')
    # Canvas already authenticates the account; its private registered workspace
    # is admitted by the SAME signed/current registry used by all host actions.
    from .workspace_roots_catalogue import read_registered_roots, root_bound_registration
    roots, _pin = read_registered_roots()
    wanted = Path(destination).resolve()
    for identity, entry in roots.items():
        base = Path(entry['path']).resolve()
        if wanted != base and wanted.is_relative_to(base):
            logical = 'workspace-roots/%s/%s' % (identity, wanted.relative_to(base).as_posix())
            _container, _digest, current = root_bound_registration(logical)
            if current.get('privacy') != 'private':
                raise ValueError('Office output requires a private registered project workspace')
            current_base = Path(current['path']).resolve()
            if wanted == current_base or not wanted.is_relative_to(current_base):
                raise ValueError('registered project workspace changed before the write')
            return
    raise ValueError('Office output is outside a registered project workspace')


def _atomic_office_output(path, writer, *, overwrite):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(suffix=path.suffix, dir=path.parent)
    os.close(descriptor)
    try:
        writer(temporary)
        if overwrite:
            os.replace(temporary, path)
        else:
            # Hard-link publication is atomic and refuses an existing destination.
            os.link(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _excel_open_book(path):
    try:
        app = _running('Excel.Application', 'excel')
    except OfficeUnreachable as unavailable:
        import logging
        logging.getLogger(__name__).debug('Excel unavailable; using closed workbook adapter: %s', unavailable)
        return None
    wanted = os.path.normcase(str(Path(path).resolve()))
    for index in range(1, int(app.Workbooks.Count) + 1):
        book = app.Workbooks.Item(index)
        if os.path.normcase(str(Path(str(book.FullName)).resolve())) == wanted:
            return book
    return None


def _read_comment_tables(params):
    import openpyxl
    book = openpyxl.load_workbook(params['path'], read_only=True, data_only=params['data_only'])
    tables, combined = [], []
    try:
        for sheet in book:
            if params['sheets'] and sheet.title not in params['sheets']:
                continue
            values = sheet.iter_rows(min_row=int(params['header_row']), values_only=True)
            columns = [str(v).strip() if v is not None else '' for v in next(values, ())]
            if not any(columns):
                continue
            if len([c for c in columns if c]) != len(set(c for c in columns if c)):
                raise ValueError('duplicate table column names: ' + sheet.title)
            id_column = next((c for c in columns if re.search(params['id_column_regex'], c)), '')
            rows = [{c: v.isoformat() if isinstance(v, (date, datetime_time)) else str(v) if isinstance(v, timedelta) else v
                     for c, v in zip(columns, row) if c} for row in values if any(v is not None for v in row)]
            if params['id_regex']:
                if not id_column:
                    raise ValueError('ID column not found: ' + sheet.title)
                rows = [r for r in rows if re.search(params['id_regex'], str(r.get(id_column) or ''))]
            text_column = params['text_column'] or next((c for c in columns if re.search(r'(?i)comment|description|remark|text', c)), '')
            if not text_column:
                candidates = [c for c in columns if c and c != id_column]
                text_column = max(candidates, key=lambda c: sum(len(str(r.get(c) or '')) for r in rows)) if candidates else ''
            tables.append({'sheet': sheet.title, 'columns': columns, 'id_column': id_column,
                           'text_column': text_column, 'rows': rows})
            combined.extend(rows)
    finally:
        book.close()
    return {'out': combined, 'rows': combined, 'tables': tables}


def _build_coordination_workbook(params, *, owner_admitted=False):
    import openpyxl
    from openpyxl.styles import Alignment, Font
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.drawing.image import Image
    from openpyxl.utils import get_column_letter
    path = Path(params['path'])
    _authorize_coordination_write('excel.build_workbook', params, path, owner_admitted=owner_admitted)
    if path.suffix.lower() != '.xlsx':
        raise ValueError('new workbook must be .xlsx')
    book = openpyxl.Workbook()
    book.remove(book.active)
    sheets = params['sheets'] or [{'name': 'Tracker', 'columns': params['columns'], 'rows': params['rows'],
                               'validation': params['validation'], 'formulas': params['formulas'], 'images': params['images']}]
    for spec in sheets:
        sheet = book.create_sheet(spec['name'])
        columns = spec.get('columns') or params['columns']
        rows = spec.get('rows', params['rows'])
        if not columns and rows and isinstance(rows[0], Mapping):
            columns = list(rows[0])
        if not columns:
            raise ValueError('workbook sheet needs columns')
        sheet.append(columns)
        for row in rows:
            values = [row.get(c) for c in columns] if isinstance(row, Mapping) else row
            sheet.append(values)
            # Text from correspondence is data, never an executable formula.
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value, str):
                    cell.data_type = 's'
        for cell in sheet[1]:
            if isinstance(cell.value, str):
                cell.data_type = 's'
            cell.font = Font(bold=True)
        for row in sheet:
            for cell in row:
                cell.alignment = Alignment(wrap_text=params['wrap'], vertical='top')
        sheet.freeze_panes = 'A2'
        if params['filters']:
            sheet.auto_filter.ref = 'A1:%s%d' % (get_column_letter(len(columns)), sheet.max_row)
        for col in range(1, len(columns) + 1):
            sheet.column_dimensions[get_column_letter(col)].width = 28
        for cells, choices in spec.get('validation', params['validation']).items():
            validation = DataValidation(type='list', formula1='"' + ','.join(choices) + '"', allow_blank=True)
            validation.error, validation.showErrorMessage = 'Choose a listed status', True
            sheet.add_data_validation(validation)
            validation.add(cells)
        for cell, formula in spec.get('formulas', params['formulas']).items():
            if not str(formula).startswith('='):
                raise ValueError('summary formula must start with =')
            sheet[cell] = formula
        for image in spec.get('images', params['images']):
            sheet.add_image(Image(image['path']), image['cell'])
    try:
        _atomic_office_output(path, book.save, overwrite=params['overwrite'])
    finally:
        book.close()
    return {'out': str(path), 'file': str(path), 'attachments': [str(path)]}


def _write_coordination_cells(params, *, owner_admitted=False):
    import openpyxl
    from openpyxl.styles import PatternFill
    from openpyxl.drawing.image import Image
    path = Path(params['path'])
    _authorize_coordination_write('excel.write_cells', params, path, owner_admitted=owner_admitted)
    retry_count, delay = int(params['retry_count']), float(params['retry_seconds'])
    if not 0 <= retry_count <= 10 or not 0 <= delay <= 5:
        raise ValueError('retry budget out of range')
    for change in params['cells']:
        _a1_cell(change['cell'])
        if 'fill' in change and not re.fullmatch(r'[0-9a-fA-F]{6}|[0-9a-fA-F]{8}', str(change['fill']).lstrip('#')):
            raise ValueError('fill must be RGB or ARGB hex')
        if 'image' in change and not Path(change['image']).is_file():
            raise ValueError('cell image does not exist')
    for attempt in range(retry_count + 1):
        opened = _excel_open_book(path)
        if params['shared'] and opened is None:
            raise OfficeUnreachable('shared workbook must already be open in Excel')
        if opened is not None:
            for change in params['cells']:
                sheet = opened.Worksheets.Item(change.get('sheet') or 1)
                cell = sheet.Range(change['cell'])
                if 'text' in change:
                    cell.NumberFormat = '@'
                    cell.Value2 = str(change['text'])
                if 'fill' in change:
                    color = str(change['fill']).lstrip('#')[-6:]
                    cell.Interior.Color = int.from_bytes(bytes.fromhex(color), 'little')
                if 'image' in change:
                    sheet.Shapes.AddPicture(str(Path(change['image']).resolve()), False, True,
                                            cell.Left, cell.Top, -1, -1)
            opened.Save()
            for change in params['cells']:
                if 'text' in change and str(opened.Worksheets.Item(change.get('sheet') or 1).Range(change['cell']).Value2) != str(change['text']):
                    raise OfficeUnreachable('Excel cell readback differs from requested text')
            return {'out': str(path), 'file': str(path)}
        try:
            # openpyxl cannot round-trip these parts; only the existing Excel
            # host may edit such a file, so no package content is silently lost.
            with zipfile.ZipFile(path) as archive:
                for name in archive.namelist():
                    if (name.startswith(('xl/activeX/', 'xl/slicers/', 'xl/threadedComments/', 'customXml/'))
                            or name.lower().endswith(('.vml', '.wmf', '.emf', '.svg'))):
                        raise OfficeUnreachable('open this workbook in Excel to preserve its unsupported drawing or extension content')
                    if name.startswith('xl/') and name.endswith('.xml'):
                        root = ET.fromstring(archive.read(name))
                        if any(node.tag.rsplit('}', 1)[-1] in ('sp', 'grpSp', 'cxnSp', 'extLst') for node in root.iter()):
                            raise OfficeUnreachable('open this workbook in Excel to preserve its unsupported drawing or extension content')
            # Keep embedded pictures, macros and external links in supported workbooks.
            book = openpyxl.load_workbook(path, keep_vba=path.suffix.lower() == '.xlsm', keep_links=True)
            try:
                for change in params['cells']:
                    sheet = book[change.get('sheet') or book.sheetnames[0]]
                    cell = sheet[change['cell']]
                    if 'text' in change:
                        cell.value, cell.data_type = str(change['text']), 's'
                    if 'fill' in change:
                        cell.fill = PatternFill('solid', fgColor=str(change['fill']).lstrip('#'))
                    if 'image' in change:
                        sheet.add_image(Image(change['image']), change['cell'])
                _atomic_office_output(path, book.save, overwrite=True)
            finally:
                book.close()
            return {'out': str(path), 'file': str(path)}
        except PermissionError:
            if attempt == retry_count:
                raise
            time.sleep(delay)
    raise OfficeUnreachable('workbook write was not confirmed')


# Word files that are not open: a .docx is a zip of XML parts. Edits splice only the text asked for into the part's own
# bytes, so formatting, tables, pictures, comments and every other part stay exactly as they were.
_W_SPACES = ('http://schemas.openxmlformats.org/wordprocessingml/2006/main', 'http://purl.oclc.org/ooxml/wordprocessingml/main')
_W_BREAKS = {'tab': '\t', 'br': '\n', 'cr': '\n', 'noBreakHyphen': '-'}
_W_TEXT_PARTS = re.compile(r'word/(?:document|header\d*|footer\d*|footnotes|endnotes)\.xml')
_ARABIC_LETTER = re.compile('[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]')


def _docx_part(archive, name):
    raw = archive.read(name)
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')) or b'<!DOCTYPE' in raw:
        raise OfficeUnreachable('this Word file stores its text in a form ArchHub does not read: ' + getattr(name, 'filename', name))
    return raw


def _open_docx(path, suffixes=('.docx', '.docm', '.dotx', '.dotm')):
    if Path(path).suffix.lower() not in suffixes:
        raise ValueError('set a Word file: ' + ', '.join(suffixes))
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        raise OfficeUnreachable('this is not a readable Word file; it may have a password or be an old .doc') from exc
    if 'word/document.xml' not in archive.namelist():
        archive.close()
        raise OfficeUnreachable('this file holds no Word document')
    return archive


def _w(node):
    space, _, name = node.tag.rpartition('}')
    return name if space[1:] in _W_SPACES else ''


def _w_value(node, *path):
    """The w:val of the element at path below node, or ''."""
    for name in path:
        node = next((child for child in node if _w(child) == name), None)
        if node is None:
            return ''
    return next((value for key, value in node.attrib.items() if key.rsplit('}', 1)[-1] == 'val'), '')


def _w_text(node):
    parts = []
    for child in node:
        name = _w(child)
        if name == 't':
            parts.append(child.text or '')
        elif name in _W_BREAKS:
            parts.append(_W_BREAKS[name])
        elif name not in ('pPr', 'rPr', 'del', 'moveFrom') and not child.tag.endswith('}Fallback'):
            parts.append(_w_text(child))   # a tab stop inside pPr is a setting, not text
    return ''.join(parts)


def _w_blocks(parent):
    """Body paragraphs and tables in order, inside content controls too."""
    for child in parent:
        name = _w(child)
        if name in ('p', 'tbl'):
            yield name, child
        elif name in ('sdt', 'sdtContent', 'ins', 'customXml'):
            yield from _w_blocks(child)


def _docx_styles(archive):
    """Paragraph style id -> the name Word shows."""
    if 'word/styles.xml' not in archive.namelist():
        return {}
    return {next((v for k, v in style.attrib.items() if k.endswith('}styleId')), ''): _w_value(style, 'name')
            for style in ET.fromstring(_docx_part(archive, 'word/styles.xml')) if _w(style) == 'style'
            and next((v for k, v in style.attrib.items() if k.endswith('}type')), '') == 'paragraph'}


def _read_word_document(params):
    start, limit = int(params['start']), int(params['limit'])
    if start < 1 or limit < 1:
        raise ValueError('start and limit begin at 1')
    with _open_docx(params['path']) as archive:
        styles = _docx_styles(archive)
        body = next(child for child in ET.fromstring(_docx_part(archive, 'word/document.xml')) if _w(child) == 'body')
    rows = []
    for index, (name, node) in enumerate(_w_blocks(body), 1):
        if name == 'tbl':
            cells = [['\n'.join(_w_text(p) for kind, p in _w_blocks(cell) if kind == 'p') for cell in line if _w(cell) == 'tc']
                     for line in node if _w(line) == 'tr']
            rows.append({'index': index, 'kind': 'table', 'rows': cells,
                         'text': '\n'.join('\t'.join(line) for line in cells)})
            continue
        style = _w_value(node, 'pPr', 'pStyle')
        shown = styles.get(style, style)
        level = re.fullmatch(r'heading (\d)', shown, re.I)
        rows.append({'index': index, 'kind': 'heading' if level else 'paragraph', 'style': shown, 'text': _w_text(node),
                     **({'level': int(level.group(1))} if level else {})})
    asked = rows[start - 1:start - 1 + limit]
    return {'out': asked, 'text': '\n'.join(row['text'] for row in asked), 'total': len(rows)}


def _w_paragraphs(raw):
    """Every paragraph's text pieces in the part's own bytes: [start, end, text, element name, editable], plus where the
    body ends (before its section settings)."""
    from html import unescape
    from xml.parsers import expat
    parser, found, open_paragraphs, stack, body_end = expat.ParserCreate(namespace_separator=' '), [], [], [], []

    def begin(tag, _attributes):
        space, _, name = tag.rpartition(' ')
        name = name if space in _W_SPACES else ''
        at = parser.CurrentByteIndex
        if name == 'p':
            open_paragraphs.append([])
            found.append(open_paragraphs[-1])
        elif name in _W_BREAKS and open_paragraphs and stack[-1][0] == 'r':
            open_paragraphs[-1].append([at, at, _W_BREAKS[name], b'', False])
        elif name == 'sectPr' and stack and stack[-1][0] == 'body':
            body_end.append(at)
        stack.append((name, at))

    def finish(_tag):
        name, at = stack.pop()
        end = parser.CurrentByteIndex
        if name == 'p':
            open_paragraphs.pop()
        elif name == 'body' and not raw[at:raw.index(b'>', at)].endswith(b'/'):   # <w:body/> has no inside to add to
            body_end.append(end)
        elif name == 't' and open_paragraphs and end > at and not any(parent == 'moveFrom' for parent, _at in stack):
            inner = raw.index(b'>', at) + 1
            element = re.match(rb'<([^\s>]+)', raw[at:inner]).group(1)
            text = unescape(raw[inner:end].decode('utf-8'))
            open_paragraphs[-1].append([at, end, text, element, True])
    parser.StartElementHandler, parser.EndElementHandler = begin, finish
    parser.Parse(raw, True)
    return found, (body_end[0] if body_end else None)


def _w_escape(text):
    from xml.sax.saxutils import escape
    if re.search('[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]', text):
        raise ValueError('the new text holds a control character Word cannot store')
    return escape(text).encode('utf-8')


def _w_replace(raw, changes, counts):
    """Replace text inside one part; a phrase split over differently formatted runs takes the first run's formatting."""
    splices = []
    for pieces in _w_paragraphs(raw)[0]:
        touched = set()
        for number, (find, new) in enumerate(changes):
            place = 0
            while True:
                whole = ''.join(piece[2] for piece in pieces)
                at = whole.find(find, place)
                if at < 0:
                    break
                end, offset, first = at + len(find), 0, True
                for index, piece in enumerate(pieces):
                    low, high = max(at - offset, 0), min(end - offset, len(piece[2]))
                    offset += len(piece[2])
                    if low >= high:
                        continue
                    if not piece[4]:
                        raise ValueError('%r crosses a line break or tab in the document; replace each side separately' % find)
                    piece[2] = piece[2][:low] + (new if first else '') + piece[2][high:]
                    first = False
                    touched.add(index)
                counts[number] += 1
                place = at + len(new)
        for index in touched:
            start, end, text, element, _editable = pieces[index]
            prefix = element[:-1]
            opened = b'<' + element + b' xml:space="preserve">'
            splices.append((start, end, opened + (b'</' + element + b'><' + prefix + b'br/>' + opened).join(
                _w_escape(line) for line in text.split('\n'))))
    kept, place = [], 0
    for start, end, value in sorted(splices):
        kept += (raw[place:start], value)
        place = end
    return b''.join((*kept, raw[place:]))


def _w_append(raw, entries, styles):
    at = _w_paragraphs(raw)[1]
    if at is None:
        raise OfficeUnreachable('this Word file has no body to add to')
    names = {name.casefold(): identity for identity, name in styles.items()}
    added = b''
    prefix = re.search(rb'<([^\s<>/:]+:)?body[\s>]', raw).group(1) or b''
    tag = lambda text: re.sub(r'(</?)', lambda m: m.group(1) + prefix.decode(), text).encode('utf-8')  # noqa: E731
    attribute = (prefix or b'w:').decode()
    for entry in entries:
        entry = {'text': entry} if isinstance(entry, str) else entry
        text, style, setting, run = str(entry['text']), str(entry.get('style') or ''), '', ''
        if style:
            if style.casefold() not in names:
                raise ValueError('this document has no style %r; it has: %s' % (style, ', '.join(sorted(filter(None, styles.values())))))
            setting = '<pStyle %sval="%s"/>' % (attribute, names[style.casefold()])
        if _ARABIC_LETTER.search(text):
            setting, run = setting + '<bidi/>', '<rPr><rtl/></rPr>'
        for line in text.split('\n'):
            added += (tag('<p>' + ('<pPr>%s</pPr>' % setting if setting else '') + '<r>' + run + '<t xml:space="preserve">')
                      + _w_escape(line) + tag('</t></r></p>'))
    return raw[:at] + added + raw[at:]


def _new_docx():
    """The smallest package Word opens, with the headings a report needs."""
    space = 'xmlns:w="%s"' % _W_SPACES[0]
    package, kinds = 'http://schemas.openxmlformats.org/package/2006/', 'application/vnd.openxmlformats-officedocument.wordprocessingml.'
    relation = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    style = ('<w:style w:type="paragraph" w:styleId="%s"><w:name w:val="%s"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/>'
             '<w:pPr><w:keepNext/><w:spacing w:before="240" w:after="80"/>%s</w:pPr><w:rPr><w:b/><w:bCs/><w:sz w:val="%d"/><w:szCs w:val="%d"/></w:rPr></w:style>')
    return {name: (head + text).encode('utf-8') for name, text in {
        '[Content_Types].xml': '<Types xmlns="%scontent-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="%sdocument.main+xml"/>'
            '<Override PartName="/word/styles.xml" ContentType="%sstyles+xml"/></Types>' % (package, kinds, kinds),
        '_rels/.rels': '<Relationships xmlns="%srelationships"><Relationship Id="rId1" Type="%sofficeDocument" Target="word/document.xml"/></Relationships>' % (package, relation),
        'word/_rels/document.xml.rels': '<Relationships xmlns="%srelationships"><Relationship Id="rId1" Type="%sstyles" Target="styles.xml"/></Relationships>' % (package, relation),
        'word/styles.xml': '<w:styles %s><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>' % space
            + style % ('Title', 'Title', '', 48, 48)
            + ''.join(style % ('Heading%d' % n, 'heading %d' % n, '<w:outlineLvl w:val="%d"/>' % (n - 1), 36 - 4 * n, 36 - 4 * n) for n in (1, 2, 3))
            + '</w:styles>',
        'word/document.xml': '<w:document %s><w:body></w:body></w:document>' % space}.items()}


def _refuse_open_in_word(path):
    """Word keeps ~$name beside a document it has open, also when AutoSave leaves the document itself unlocked."""
    dropped = min(max(len(path.stem) - 6, 0), 2)   # Word writes ~$ over the first letters of a longer name
    owner = path.with_name('~$' + path.name[dropped:])
    if owner.exists():
        raise OfficeUnreachable('the file is open in Word; nothing was changed. Close it and run again. If it is not open '
                                'on any computer, Word left %s behind after a crash: delete that file and run again' % owner.name)


def _write_word_document(params, *, owner_admitted=False):
    path = Path(params['path'])
    _authorize_coordination_write('word.write_document', params, path, owner_admitted=owner_admitted)
    if any(not isinstance(row, dict) or 'find' not in row or 'with' not in row for row in params['replace']):
        raise ValueError('each replace row is {"find": "old text", "with": "new text"}')
    if any(not isinstance(row, str) and not (isinstance(row, dict) and 'text' in row) for row in params['append']):
        raise ValueError('each append row is text, or {"text": "...", "style": "heading 1"}')
    changes = [(str(row['find']), str(row['with'])) for row in params['replace']]
    if not changes and not params['append']:
        raise ValueError('set text to replace or paragraphs to append')
    if any(not find for find, _new in changes):
        raise ValueError('the text to find is empty')
    counts, entries = [0] * len(changes), []
    seen = None
    if path.exists():
        _refuse_open_in_word(path)
        seen = path.stat()
        with _open_docx(path, ('.docx', '.docm')) as archive:
            if any(name.startswith('_xmlsignatures/') for name in archive.namelist()):
                raise OfficeUnreachable('this Word file is signed; changing it would break the signature')
            if 'word/settings.xml' in archive.namelist() and any(
                    _w(node) == 'documentProtection' and any(key.endswith('}enforcement') and value in ('1', 'true', 'on')
                                                            for key, value in node.attrib.items())
                    for node in ET.fromstring(_docx_part(archive, 'word/settings.xml'))):
                raise OfficeUnreachable('this Word file is protected against editing')
            entries = [(info, (_docx_part if _W_TEXT_PARTS.fullmatch(info.filename) else zipfile.ZipFile.read)(archive, info)) for info in archive.infolist()]
            styles = _docx_styles(archive)
    elif changes or path.suffix.lower() != '.docx':
        raise FileNotFoundError(str(path))
    else:
        entries, styles = list(_new_docx().items()), {'Normal': 'Normal', 'Title': 'Title', **{'Heading%d' % n: 'heading %d' % n for n in (1, 2, 3)}}
    result = []
    for info, raw in entries:
        name = getattr(info, 'filename', info)
        if changes and _W_TEXT_PARTS.fullmatch(name):
            raw = _w_replace(raw, changes, counts)
        if params['append'] and name == 'word/document.xml':
            raw = _w_append(raw, params['append'], styles)
        if _W_TEXT_PARTS.fullmatch(name):
            ET.fromstring(raw)   # an edit that would not open in Word stops here, before the file is touched
        result.append((info, raw))
    missing = [find for (find, _new), count in zip(changes, counts) if not count]
    if missing:
        raise ValueError('not found in the document, nothing was changed: ' + '; '.join(missing))

    def write(temporary):
        with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED) as archive:
            for info, raw in result:
                archive.writestr(info, raw)
        if seen:   # the last step before the new file takes the old one's place
            _refuse_open_in_word(path)
            now = path.stat()
            if (now.st_size, now.st_mtime_ns) != (seen.st_size, seen.st_mtime_ns):
                raise OfficeUnreachable('the file changed while it was being edited; nothing was written. Run again')
    try:
        _atomic_office_output(path, write, overwrite=path.exists())
    except PermissionError as exc:
        raise OfficeUnreachable('the file is open in Word or locked; nothing was changed. Close it and run again') from exc
    with zipfile.ZipFile(path) as archive:
        if [archive.read(info) for info in archive.infolist()] != [raw for _info, raw in result]:
            raise OfficeUnreachable('the saved Word file differs from the requested text')
    return {'out': str(path), 'file': str(path), 'replaced': sum(counts)}


_PDF_LOCK = threading.Lock()


PDF_TEXT_KEEP = 200


def _pdf_text_cache(params):
    """R193: extracted text is kept in app state (never beside his file), keyed by path, size, mtime and pages."""
    import hashlib
    from .user_paths import state_directory
    source = Path(params['path']).resolve()
    info = source.stat()
    key = hashlib.sha256(json.dumps([str(source).casefold(), info.st_size, info.st_mtime_ns,
                                     [int(n) for n in params['pages'] or []]]).encode('utf-8')).hexdigest()
    return state_directory() / 'pdf-text' / (key + '.json')


def _pdf_coordination(operation, params, *, owner_admitted=False):
    if operation == 'pdf.extract_text':
        cache = _pdf_text_cache(params)
        try:
            return {'out': json.loads(cache.read_text(encoding='utf-8')), 'cached': True}
        except (OSError, ValueError):
            result = _pdf_read(operation, params, owner_admitted=owner_admitted)
        cache.parent.mkdir(parents=True, exist_ok=True)
        temporary = cache.with_suffix('.tmp')
        temporary.write_text(json.dumps(result['out'], ensure_ascii=False), encoding='utf-8')
        os.replace(temporary, cache)
        # R171: the cache keeps only the newest PDF_TEXT_KEEP entries, so it never grows without bound.
        kept = sorted(cache.parent.glob('*.json'), key=lambda path: path.stat().st_mtime_ns, reverse=True)
        for stale in kept[PDF_TEXT_KEEP:]:
            stale.unlink(missing_ok=True)
        return result
    return _pdf_read(operation, params, owner_admitted=owner_admitted)


def _pdf_read(operation, params, *, owner_admitted=False):
    import pypdfium2 as pdfium
    with _PDF_LOCK, pdfium.PdfDocument(params['path']) as document:
        if operation == 'pdf.extract_text':
            pages = params['pages'] or list(range(1, len(document) + 1))
            rows = []
            for number in pages:
                if not 1 <= int(number) <= len(document):
                    raise ValueError('PDF page out of range')
                page = document[int(number) - 1]
                text = page.get_textpage()
                try:
                    rows.append({'page': int(number), 'text': text.get_text_bounded(), 'path': params['path']})
                finally:
                    text.close()
                    page.close()
            return {'out': rows}
        number, dpi, margin = int(params['page']), int(params['dpi']), float(params['margin'])
        if not 1 <= number <= len(document) or not 36 <= dpi <= 600 or not 0 <= margin <= 500:
            raise ValueError('PDF page/dpi/margin out of range')
        if not params['phrase'] or int(params['occurrence']) < 1:
            raise ValueError('set phrase and positive occurrence')
        page = document[number - 1]
        text = page.get_textpage()
        search = text.search(params['phrase'])
        try:
            hit = None
            for _ in range(int(params['occurrence'])):
                hit = search.get_next()
                if hit is None:
                    raise ValueError('phrase not found on PDF page')
            boxes = list(text.get_rect(i) for i in range(text.count_rects(*hit)))
            left = max(0, min(b[0] for b in boxes) - margin)
            bottom = max(0, min(b[1] for b in boxes) - margin)
            right = min(page.get_width(), max(b[2] for b in boxes) + margin)
            top = min(page.get_height(), max(b[3] for b in boxes) + margin)
            output = Path(params['output'])
            _authorize_coordination_write(operation, params, output, owner_admitted=owner_admitted)
            if output.exists() and not params['overwrite']:
                raise FileExistsError(str(output))
            output.parent.mkdir(parents=True, exist_ok=True)
            bitmap = page.render(scale=dpi / 72, crop=(left, bottom, page.get_width() - right, page.get_height() - top))
            try:
                image = bitmap.to_pil()
                try:
                    _atomic_office_output(output, lambda temporary: image.save(temporary, format='PNG'), overwrite=params['overwrite'])
                finally:
                    image.close()
            finally:
                bitmap.close()
            return {'file': str(output), 'images': [{'path': str(output), 'cell': params['image_cell']}], 'out': {'file': str(output), 'page': number,
                    'phrase': params['phrase'], 'bounds': [left, bottom, right, top], 'path': params['path']}}
        finally:
            search.close()
            text.close()
            page.close()


def coordination_invoke(operation, params, *, owner_admitted=False):
    """Typed Office/PDF actions at the existing adapter boundary."""
    if operation == 'excel.read_table':
        return _read_comment_tables(params)
    if operation == 'excel.build_workbook':
        return _build_coordination_workbook(params, owner_admitted=owner_admitted)
    if operation == 'excel.write_cells':
        return _write_coordination_cells(params, owner_admitted=owner_admitted)
    if operation == 'excel.share_workbook':
        target = Path(params['destination'])
        _authorize_coordination_write(operation, params, target, owner_admitted=owner_admitted)
        _atomic_office_output(target, lambda temporary: shutil.copyfile(params['path'], temporary), overwrite=params['overwrite'])
        return {'out': str(target), 'file': str(target)}
    if operation == 'excel.open':
        if Path(params['path']).suffix.lower() not in ('.xlsx', '.xlsm', '.xlsb', '.xls', '.csv', '.xltx', '.xltm'):
            raise ValueError('excel.open requires a workbook file')
        if not params['show']:
            return {'out': {'path': params['path'], 'opened': False}}
        if not owner_admitted:
            raise ValueError('show workbook requires this account owner Canvas run')
        if not Path(params['path']).is_file():
            raise FileNotFoundError(params['path'])
        os.startfile(str(Path(params['path']).resolve()))  # user-visible: the run asked to show the workbook
        return {'out': {'path': params['path'], 'opened': True}}
    if operation == 'word.read_document':
        return _read_word_document(params)
    if operation == 'word.write_document':
        return _write_word_document(params, owner_admitted=owner_admitted)
    if operation in ('pdf.extract_text', 'pdf.snip'):
        return _pdf_coordination(operation, params, owner_admitted=owner_admitted)
    raise OfficeUnreachable('unsupported coordination operation: ' + operation)


class OfficeUnreachable(RuntimeError):
    """No running application answered, and that is a fact worth recording."""


# host -> (COM identity, the collection it holds open, what one is called)
_HOSTS: dict[str, tuple[str, str, str]] = {
    "word": ("Word.Application", "Documents", "document"),
    "excel": ("Excel.Application", "Workbooks", "workbook"),
    "powerpoint": ("PowerPoint.Application", "Presentations", "presentation"),
}

# Reads that answer with what the application holds open.
_OPEN_READS: dict[str, str] = {
    "word.list_documents": "word",
    "excel.list_workbooks": "excel",
    "powerpoint.list_presentations": "powerpoint",
}

# Reads that answer about the inside of one open item. The named item wins
# when it is named; otherwise the one in front of the founder does, because
# a read that silently picks a different document is worse than one that
# fails.
_INSIDE_READS: dict[str, tuple[str, str, str]] = {
    "excel.list_worksheets": ("excel", "workbook", "worksheets"),
    "excel.read_range": ("excel", "workbook", "range"),
    "powerpoint.list_slides": ("powerpoint", "presentation", "slides"),
    "word.list_paragraphs": ("word", "document", "paragraphs"),
}


def _running(prog_id: str, host: str):
    try:
        import pythoncom
        import win32com.client as client
    except ImportError as exc:
        raise OfficeUnreachable(
            "this runtime has no COM support, so %s cannot be reached" % host
        ) from exc
    pythoncom.CoInitialize()
    try:
        return client.GetActiveObject(prog_id)
    except Exception as exc:  # noqa: BLE001
        raise OfficeUnreachable("no running %s answered" % host) from exc


def _text(value: object) -> str:
    try:
        return str(value)
    except Exception:  # noqa: BLE001
        return ""


def _a1_cell(cell: str) -> tuple[int, int]:
    match = re.fullmatch(r"([A-Za-z]+)([1-9][0-9]*)", cell.strip())
    if not match:
        raise OfficeUnreachable("Excel range must use A1 notation")
    col = 0
    for ch in match.group(1).upper():
        col = col * 26 + ord(ch) - 64
    return int(match.group(2)), col


def _range_bounds(value: object) -> tuple[int, int, int, int]:
    text = str(value or "").strip()
    if not text:
        raise OfficeUnreachable("set Excel range")
    parts = text.split(":", 1)
    start = _a1_cell(parts[0])
    end = _a1_cell(parts[-1])
    r1, c1 = min(start[0], end[0]), min(start[1], end[1])
    r2, c2 = max(start[0], end[0]), max(start[1], end[1])
    return r1, c1, r2, c2


def _read_xlsx_range(path: object, sheet: object, wanted_range: object) -> dict[str, object]:
    file = str(path or "").strip()
    if not file:
        raise OfficeUnreachable("set Excel fixture file")
    if str(file).startswith(("\\\\", "//")):
        raise OfficeUnreachable("Excel fixture file must be local")
    r1, c1, r2, c2 = _range_bounds(wanted_range)
    wanted_sheet = str(sheet or "Sheet1").strip() or "Sheet1"
    cells: dict[tuple[int, int], str] = {}
    with zipfile.ZipFile(file) as zf:
        workbook = ET.fromstring(zf.read("xl/workbook.xml"))
        ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
              "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
        sheet_id = None
        for node in workbook.findall(".//m:sheet", ns):
            if node.attrib.get("name") == wanted_sheet:
                sheet_id = node.attrib.get("{%s}id" % ns["r"])
                break
        if sheet_id is None:
            raise OfficeUnreachable("worksheet not found: %s" % wanted_sheet)
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        target = None
        for rel in rels:
            if rel.attrib.get("Id") == sheet_id:
                target = rel.attrib.get("Target")
                break
        if not target:
            raise OfficeUnreachable("worksheet relationship missing")
        worksheet = ET.fromstring(zf.read("xl/" + target.lstrip("/")))
        for cell in worksheet.findall(".//m:c", ns):
            ref = cell.attrib.get("r", "")
            try:
                row, col = _a1_cell(ref)
            except OfficeUnreachable:
                continue
            inline = cell.find(".//m:t", ns)
            cells[(row, col)] = "" if inline is None or inline.text is None else inline.text
    rows = [[cells.get((row, col), "") for col in range(c1, c2 + 1)] for row in range(r1, r2 + 1)]
    return {"host": "excel", "workbook": file, "sheet": wanted_sheet, "range": str(wanted_range), "rows": rows, "count": len(rows)}


def _active_item(application, collection_name: str, wanted: str, noun: str):
    """The item the caller named, or the one the application has in front."""
    collection = getattr(application, collection_name)
    wanted = str(wanted or "").strip().lower()
    names = []
    for index in range(int(collection.Count)):
        item = collection.Item(index + 1)
        name = _text(getattr(item, "Name", ""))
        names.append(name)
        if wanted and wanted in name.lower():
            return item
    if wanted:
        raise OfficeUnreachable(
            "no open %s matches %r; open ones are %s"
            % (noun, wanted, ", ".join(names) or "none")
        )
    if not names:
        raise OfficeUnreachable("no %s is open" % noun)
    return collection.Item(1)


def _rows_inside(host: str, kind: str, item) -> list[dict]:
    if kind == "worksheets":
        sheets = item.Worksheets
        return [{
            "name": _text(getattr(sheets.Item(i + 1), "Name", "")),
            "index": i + 1,
        } for i in range(int(sheets.Count))]
    if kind == "slides":
        slides = item.Slides
        rows = []
        for i in range(int(slides.Count)):
            slide = slides.Item(i + 1)
            title = ""
            try:
                if int(slide.Shapes.HasTitle) == -1:
                    title = _text(slide.Shapes.Title.TextFrame.TextRange.Text)
            except Exception:  # noqa: BLE001
                title = ""
            rows.append({
                "index": i + 1,
                "title": title,
                "shapes": int(getattr(slide.Shapes, "Count", 0) or 0),
            })
        return rows
    if kind == "paragraphs":
        paragraphs = item.Paragraphs
        rows = []
        # A document can hold thousands of paragraphs, and answering with
        # all of them turns one read into a payload nobody asked for. The
        # bound is stated in the answer rather than hidden by it.
        limit = 200
        total = int(paragraphs.Count)
        for i in range(min(total, limit)):
            text = _text(paragraphs.Item(i + 1).Range.Text).strip()
            rows.append({"index": i + 1, "text": text})
        if total > limit:
            rows.append({
                "index": -1,
                "text": "... %d more paragraphs not read" % (total - limit),
            })
        return rows
    raise OfficeUnreachable("this adapter cannot read %s" % kind)


def invoke(op_id: str, arguments: Mapping[str, object], *, owner_admitted=False) -> dict:
    """Carry out one declared read against an already-open application."""
    if op_id in COORDINATION_NODES:
        return coordination_invoke(op_id, arguments, owner_admitted=owner_admitted)
    if op_id == "excel.read_range":
        return _read_xlsx_range(arguments.get("file"), arguments.get("sheet"), arguments.get("range"))

    host = _OPEN_READS.get(op_id)
    if host is not None:
        prog_id, collection_name, noun = _HOSTS[host]
        application = _running(prog_id, host)
        collection = getattr(application, collection_name)
        rows = []
        for index in range(int(collection.Count)):
            item = collection.Item(index + 1)
            rows.append({
                "name": _text(getattr(item, "Name", "")),
                "full_name": _text(getattr(item, "FullName", "")),
                "saved": bool(getattr(item, "Saved", True)),
                "read_only": bool(getattr(item, "ReadOnly", False)),
            })
        return {"host": host, noun + "s": rows, "count": len(rows)}

    inside = _INSIDE_READS.get(op_id)
    if inside is None:
        raise OfficeUnreachable(
            "this adapter does not yet carry out %s" % op_id
        )
    host, argument_name, kind = inside
    prog_id, collection_name, noun = _HOSTS[host]
    application = _running(prog_id, host)
    item = _active_item(
        application, collection_name, arguments.get(argument_name), noun
    )
    rows = _rows_inside(host, kind, item)
    return {
        "host": host,
        noun: _text(getattr(item, "Name", "")),
        kind: rows,
        "count": len(rows),
    }


__all__ = ["OfficeUnreachable", "invoke"]
