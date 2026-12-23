"""Court: a Word file that is not open is read and edited in place, and nothing else in it changes (WORDCLOSED).

Every file here is a real .docx package; the operations run through the engines the Canvas and agents use.
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "01.APP"))

from nodelang import clean_office_adapter as office  # noqa: E402
from nodelang.pipeline_engines import PIPELINE_ENGINES  # noqa: E402

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"'
BODY = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n<w:document %s><w:body>'
    '<w:p w14:paraId="1A2B3C4D"><w:pPr><w:pStyle w:val="berschrift1"/></w:pPr><w:r><w:t>Door schedule</w:t></w:r></w:p>'
    '<w:p><w:pPr><w:tabs><w:tab w:val="left" w:pos="720"/></w:tabs></w:pPr><w:r><w:t xml:space="preserve">Fire rating is </w:t></w:r>'
    '<w:r><w:rPr><w:b/></w:rPr><w:t>60 </w:t></w:r><w:r><w:rPr><w:i/></w:rPr><w:t>minutes &amp; tested</w:t></w:r></w:p>'
    '<w:p><w:del w:id="1" w:author="A"><w:r><w:delText>old note</w:delText></w:r></w:del>'
    '<w:ins w:id="2" w:author="A"><w:r><w:t>new note</w:t></w:r></w:ins>'
    '<w:moveFrom w:id="3" w:author="A"><w:r><w:t>moved away</w:t></w:r></w:moveFrom></w:p>'
    '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>D-01</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>900</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
    '<w:p><w:r><w:t>left</w:t><w:tab/><w:t>right</w:t></w:r></w:p>'
    '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr></w:body></w:document>' % W)
PARTS = {
    'word/document.xml': BODY,
    'word/styles.xml': '<w:styles %s><w:style w:type="paragraph" w:styleId="berschrift1"><w:name w:val="heading 1"/></w:style></w:styles>' % W,
    'word/header1.xml': '<w:hdr %s><w:p><w:r><w:t>Rev A</w:t></w:r></w:p></w:hdr>' % W,
    'word/comments.xml': '<w:comments %s><w:comment w:id="0"><w:p><w:r><w:t>Rev A is wrong</w:t></w:r></w:p></w:comment></w:comments>' % W,
    'word/media/image1.png': b'\x89PNG\r\n\x1a\n\x00\x01\x02',
}


def _file(tmp_path, **changed):
    path = tmp_path / 'project' / 'spec.docx'   # the harness keeps its own folders in tmp_path
    path.parent.mkdir()
    parts = {**office._new_docx(), **PARTS, **changed}
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return path


def _parts(path):
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


@pytest.fixture
def write(monkeypatch):
    """The write itself; admission has its own test below."""
    monkeypatch.setattr(office, '_authorize_coordination_write', lambda *args, **kwargs: None)
    return lambda path, **params: PIPELINE_ENGINES['word.write_document']({'path': str(path), **params}, {})[0]


def _read(path, **params):
    return PIPELINE_ENGINES['word.read_document']({'path': str(path), **params}, {})[0]


def test_word_read_returns_headings_text_and_tables(tmp_path):
    result = _read(_file(tmp_path))
    rows = result['out']
    assert (rows[0]['kind'], rows[0]['level'], rows[0]['text']) == ('heading', 1, 'Door schedule')
    assert [row['text'] for row in rows[1:3]] == ['Fire rating is 60 minutes & tested', 'new note']
    assert rows[3]['rows'] == [['D-01', '900']]
    assert rows[4]['text'] == 'left\tright' and result['total'] == 5
    assert [row['index'] for row in _read(tmp_path / 'project' / 'spec.docx', start=2, limit=2)['out']] == [2, 3]


def test_word_write_changes_only_the_text_asked_for(tmp_path, write):
    path = _file(tmp_path)
    before = _parts(path)
    result = write(path, replace=[{'find': '60 minutes', 'with': '90 minutes <EI>'}, {'find': 'Rev A', 'with': 'Rev B'}, {'find': '900', 'with': '1000'}],
                   append=[{'text': 'Notes', 'style': 'Heading 1'}, 'أبواب الحريق'])
    after = _parts(path)
    assert result['replaced'] == 3 and list(after) == list(before)
    assert {name for name in after if after[name] != before[name]} == {'word/document.xml', 'word/header1.xml'}
    expected = (BODY.replace('<w:t>60 </w:t>', '<w:t xml:space="preserve">90 minutes &lt;EI&gt;</w:t>')
                .replace('<w:t>minutes &amp; tested</w:t>', '<w:t xml:space="preserve"> &amp; tested</w:t>')
                .replace('<w:t>900</w:t>', '<w:t xml:space="preserve">1000</w:t>')
                .replace('<w:sectPr>', '<w:p><w:pPr><w:pStyle w:val="berschrift1"/></w:pPr><w:r><w:t xml:space="preserve">Notes</w:t></w:r></w:p>'
                         '<w:p><w:pPr><w:bidi/></w:pPr><w:r><w:rPr><w:rtl/></w:rPr><w:t xml:space="preserve">أبواب الحريق</w:t></w:r></w:p><w:sectPr>'))
    assert after['word/document.xml'].decode('utf-8') == expected
    assert [row['text'] for row in _read(path)['out']][-2:] == ['Notes', 'أبواب الحريق']


@pytest.mark.parametrize('params, message', [
    ({'replace': [{'find': '900', 'with': '1'}, {'find': 'not there', 'with': 'x'}]}, 'not found'),
    ({'replace': [{'find': 'moved away', 'with': 'x'}]}, 'not found'),
    ({'replace': [{'find': 'left\tright', 'with': 'x'}]}, 'crosses a line break or tab'),
    ({'replace': [{'old': 'a', 'new': 'b'}]}, 'each replace row is'),
    ({'replace': [{'find': '', 'with': 'b'}]}, 'empty'),
    ({'append': [{'text': 'x', 'style': 'No such style'}]}, 'no style'),
    ({'append': ['bad \x01']}, 'control character'),
    ({}, 'set text to replace'),
])
def test_word_write_refuses_and_leaves_the_file_as_it_was(tmp_path, write, params, message):
    path = _file(tmp_path)
    before = path.read_bytes()
    with pytest.raises(ValueError, match=message):
        write(path, **params)
    assert path.read_bytes() == before and [p.name for p in path.parent.iterdir()] == ['spec.docx']


@pytest.mark.parametrize('part, text, message', [
    ('word/settings.xml', '<w:settings %s><w:documentProtection w:edit="readOnly" w:enforcement="1"/></w:settings>' % W, 'protected'),
    ('_xmlsignatures/sig1.xml', '<Signature/>', 'signed'),
    ('word/document.xml', '<!DOCTYPE x [<!ENTITY a "b">]>' + BODY.split('?>', 1)[1], 'does not read'),
], ids=['protected', 'signed', 'doctype'])
def test_word_write_refuses_protected_signed_and_unsafe_files(tmp_path, write, part, text, message):
    path = _file(tmp_path, **{part: text})
    before = path.read_bytes()
    with pytest.raises(office.OfficeUnreachable, match=message):
        write(path, append=['x'])
    assert path.read_bytes() == before


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows file locks')
def test_a_file_another_program_holds_is_not_touched(tmp_path, write):
    path = _file(tmp_path)
    before = path.read_bytes()
    with path.open('rb'):
        with pytest.raises(office.OfficeUnreachable, match='open in Word or locked'):
            write(path, append=['x'])
    assert path.read_bytes() == before and [p.name for p in path.parent.iterdir()] == ['spec.docx']


@pytest.mark.parametrize('name, owner', [
    ('abcdef.docx', '~$abcdef.docx'), ('abcdefg.docx', '~$bcdefg.docx'), ('door schedule.docx', '~$or schedule.docx')])
def test_a_document_word_marks_as_open_is_not_touched(tmp_path, write, name, owner):
    path = _file(tmp_path).rename(tmp_path / 'project' / name)
    before = path.read_bytes()
    (path.parent / owner).write_bytes(b'someone')
    with pytest.raises(office.OfficeUnreachable, match='open in Word') as refused:
        write(path, append=['x'])
    assert 'delete that file' in str(refused.value) and owner in str(refused.value)
    assert path.read_bytes() == before and sorted(p.name for p in path.parent.iterdir()) == sorted([name, owner])
    (path.parent / owner).unlink()
    write(path, append=['x'])
    assert _read(path)['out'][-1]['text'] == 'x'


@pytest.mark.parametrize('opened', [False, True], ids=['saved meanwhile', 'opened meanwhile'])
def test_an_edit_made_during_the_write_is_kept(tmp_path, write, monkeypatch, opened):
    path = _file(tmp_path)
    real = office._w_append

    def meanwhile(*args):
        if opened:
            (path.parent / '~$spec.docx').write_bytes(b'someone')
        else:
            path.write_bytes(path.read_bytes() + b'their edit')
        return real(*args)
    monkeypatch.setattr(office, '_w_append', meanwhile)
    with pytest.raises(office.OfficeUnreachable, match='open in Word' if opened else 'changed while'):
        write(path, append=['x'])
    assert path.read_bytes().endswith(b'their edit') is not opened
    assert not [p.name for p in path.parent.iterdir() if p.name not in ('spec.docx', '~$spec.docx')]


def test_a_document_with_a_self_closed_body_is_refused(tmp_path, write):
    path = _file(tmp_path, **{'word/document.xml': '<w:document %s><w:body/></w:document>' % W})
    before = path.read_bytes()
    with pytest.raises(office.OfficeUnreachable, match='no body'):
        write(path, append=['x'])
    assert path.read_bytes() == before


def test_a_failed_save_keeps_the_old_file(tmp_path, write, monkeypatch):
    path = _file(tmp_path)
    before = path.read_bytes()

    def full(*args, **kwargs):
        raise OSError(28, 'No space left on device')
    monkeypatch.setattr(office.zipfile.ZipFile, 'writestr', full)
    with pytest.raises(OSError, match='No space'):
        write(path, append=['x'])
    assert path.read_bytes() == before and [p.name for p in path.parent.iterdir()] == ['spec.docx']


def test_word_write_starts_a_new_document(tmp_path, write):
    path = tmp_path / 'new.docx'
    write(path, append=[{'text': 'Report', 'style': 'Title'}, {'text': 'Scope', 'style': 'heading 2'}, 'One\nTwo'])
    assert [(row['kind'], row['text']) for row in _read(path)['out']] == [
        ('paragraph', 'Report'), ('heading', 'Scope'), ('paragraph', 'One'), ('paragraph', 'Two')]
    with pytest.raises(FileNotFoundError):
        write(tmp_path / 'absent.docx', replace=[{'find': 'a', 'with': 'b'}])


def test_word_write_needs_the_same_admission_as_a_workbook(tmp_path):
    path = _file(tmp_path)
    before = path.read_bytes()
    said = []
    for name, params in (('word.write_document', {'append': ['x']}), ('excel.write_cells', {'cells': [{'cell': 'A1', 'value': 1}]})):
        with pytest.raises(ValueError) as refused:
            PIPELINE_ENGINES[name]({'path': str(path), **params}, {})
        said.append(str(refused.value))
    assert said[0] == said[1] and 'file grant' in said[0] and path.read_bytes() == before
