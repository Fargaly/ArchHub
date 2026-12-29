"""ArchHub's pdftoppm: the calls Claude Code makes work through the real pdftoppm.exe, and what it doesn't have is refused."""
import builtins
import os
import subprocess

from PIL import Image
import pytest

from nodelang import managed_dependencies as programs
from nodelang import pdftoppm


def _pdf(path, pages=1, own=''):
    """Landscape pages of 720 x 360 points, the left half red. The size stands on the document, as CAD exports write it, and
    each page inherits it; own is added to every page."""
    draw = b'1 0 0 rg 0 0 360 360 re f'
    objects = [b'<</Type/Catalog/Pages 2 0 R>>',
               b'<</Type/Pages/MediaBox[0 0 720 360]/Count %d/Kids[%s]>>' % (
                   pages, b' '.join(b'%d 0 R' % (4 + n) for n in range(pages))),
               b'<</Length %d>>stream\n%s\nendstream' % (len(draw), draw)]
    objects += [b'<</Type/Page/Parent 2 0 R/Contents 3 0 R/Resources<<>>%s>>' % own.encode()] * pages
    body, places = b'%PDF-1.7\n', []
    for number, text in enumerate(objects, 1):
        places.append(len(body))
        body += b'%d 0 obj%s\nendobj\n' % (number, text)
    table = b''.join(b'%010d 00000 n \n' % place for place in places)
    path.write_bytes(body + b'xref\n0 %d\n0000000000 65535 f \n%strailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n' % (
        len(objects) + 1, table, len(objects) + 1, len(body)))
    return str(path)


@pytest.fixture
def folder(tmp_path):
    """Only what the test writes: the suite keeps its test profile in tmp_path itself."""
    own = tmp_path / 'pictures'
    own.mkdir()
    return own


def _written(folder):
    return sorted(file.name for file in folder.iterdir() if file.suffix != '.pdf')


def test_the_calls_claude_code_makes_work_through_the_real_command(folder):
    programs._make_pdf_command()
    command = programs._pdf_command()
    made = command.stat().st_mtime_ns
    programs._make_pdf_command()
    assert command.stat().st_mtime_ns == made, 'the same command is not written again'
    pictures = folder / 'رسومات المشروع'  # Arabic folder with a space
    pictures.mkdir()
    source = _pdf(pictures / 'مخطط plan.pdf', pages=12)

    def run(*words):
        return subprocess.run([str(command), *words], stdin=subprocess.DEVNULL, capture_output=True, timeout=120, cwd=folder,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    here = run('-v')
    assert here.returncode == 0 and here.stderr
    done = run('-jpeg', '-r', '100', '-f', '2', '-l', '3', source, str(pictures / 'page'))
    assert done.returncode == 0 and not done.stderr, done.stderr
    assert _written(pictures) == ['page-02.jpg', 'page-03.jpg']
    with Image.open(pictures / 'page-02.jpg') as picture:
        assert picture.format == 'JPEG' and picture.size == (1000, 500), 'the size a page inherits is its size'
        assert picture.getpixel((100, 250))[1] < 40 and picture.getpixel((900, 250)) == (255, 255, 255)
    refused = run('-tiff', source, str(pictures / 'other'))
    assert refused.returncode == 99 and b'-tiff' in refused.stderr and len(_written(pictures)) == 2
    # Claude Code 2.1.358 hands the PDF over standard input
    piped = subprocess.run([str(command), '-jpeg', '-r', '100', '-cropbox', '-f', '2', '-l', '2', '-', str(pictures / 'in')],
                           input=open(source, 'rb').read(), capture_output=True, timeout=120, cwd=folder,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert piped.returncode == 0 and 'in-02.jpg' in _written(pictures), piped.stderr


@pytest.mark.parametrize('options,names,size,mode', [
    ([], ['p-1.ppm'], (1500, 750), 'RGB'),
    (['-png', '-r', '72'], ['p-1.png'], (720, 360), 'RGB'),
    (['-png', '-gray', '-scale-to', '500'], ['p-1.png'], (500, 250), 'L'),
    (['-r', '72', '-gray'], ['p-1.pgm'], (720, 360), 'L'),
    (['-png', '-r', '72', '-x', '10', '-y', '20', '-W', '100', '-H', '50'], ['p-1.png'], (100, 50), 'RGB'),
    (['-png', '-r', '72', '-singlefile'], ['p.png'], (720, 360), 'RGB'),
    (['-png', '-r', '72', '-singlefile', '-forcenum', '-sep', '_'], ['p_1.png'], (720, 360), 'RGB'),
])
def test_what_it_has_works_as_in_popplers_command(folder, options, names, size, mode):
    assert pdftoppm.main([*options, _pdf(folder / 'one.pdf'), str(folder / 'p')]) == 0
    assert _written(folder) == names
    with Image.open(folder / names[0]) as picture:
        assert picture.size == size and picture.mode == mode


@pytest.mark.parametrize('options,names', [
    (['-o'], ['p-1.png', 'p-3.png', 'p-5.png']), (['-e'], ['p-2.png', 'p-4.png']),
    (['-f', '4', '-l', '99'], ['p-4.png', 'p-5.png']), (['-singlefile', '-f', '3'], ['p.png'])])
def test_which_pages(folder, options, names):
    assert pdftoppm.main(['-png', '-r', '20', *options, _pdf(folder / 'five.pdf', pages=5), str(folder / 'p')]) == 0
    assert _written(folder) == names


def test_the_whole_sheet_is_drawn_unless_the_crop_box_is_asked_for(folder):
    source = _pdf(folder / 'cropped.pdf', own='/CropBox[0 0 180 360]')
    for options, size in ([], (720, 360)), (['-cropbox'], (180, 360)):
        assert pdftoppm.main(['-png', '-r', '72', *options, source, str(folder / 'p')]) == 0
        with Image.open(folder / 'p-1.png') as picture:
            assert picture.size == size


@pytest.mark.parametrize('words,said', [
    (['-tiff', 'IN', 'OUT'], '-tiff'), (['-mono', 'IN', 'OUT'], '-mono'), (['-rx', '100', 'IN', 'OUT'], '-rx'),
    (['-jpegopt', 'quality=90', 'IN', 'OUT'], '-jpegopt'), (['IN', '-'], 'standard output'), (['IN'], 'name of the pictures'),
    (['-r', 'fine', 'IN', 'OUT'], '-r needs a number'), (['-png', '-jpeg', 'IN', 'OUT'], 'not both'),
    (['-f', '3', 'IN', 'OUT'], 'Wrong page range'), (['-r', '99999', 'IN', 'OUT'], 'lower -r'),
    (['-x', '5000', 'IN', 'OUT'], 'nothing at -x')])
def test_what_it_does_not_have_is_refused_plainly_and_writes_nothing(folder, capsys, words, said):
    places = {'IN': _pdf(folder / 'one.pdf'), 'OUT': str(folder / 'p')}
    assert pdftoppm.main([places.get(word, word) for word in words]) == 99
    told = capsys.readouterr().err
    assert said in told and not _written(folder)
    assert 'password' not in told.lower(), 'Claude Code would call the PDF protected'


def test_a_locked_a_damaged_and_a_missing_file_are_told_apart(folder, capsys):
    from pypdf import PdfReader, PdfWriter
    writer = PdfWriter(clone_from=PdfReader(_pdf(folder / 'open.pdf')))
    writer.encrypt('key', algorithm='RC4-128')
    locked, damaged, out = folder / 'locked.pdf', folder / 'damaged.pdf', str(folder / 'p')
    writer.write(str(locked))
    damaged.write_bytes(b'not a PDF')
    assert pdftoppm.main([str(locked), out]) == 1 and 'password' in capsys.readouterr().err
    for source, said in (damaged, 'damaged or not a PDF'), (folder / 'gone.pdf', "Couldn't open file"):
        assert pdftoppm.main([str(source), out]) == 1
        told = capsys.readouterr().err
        assert said in told and 'password' not in told.lower()
    assert not _written(folder)
    assert pdftoppm.main(['-png', '-upw', 'key', str(locked), out]) == 0 and _written(folder) == ['p-1.png']


@pytest.mark.parametrize('fault,said', [
    (ImportError('No module named pypdfium2'), 'Run the ArchHub setup again'), (builtins.MemoryError(), 'Choose a lower -r'),
    (ValueError('secret inside'), "couldn't turn this file into pictures (ValueError)"),
    (OSError(5, 'secret inside'), "couldn't turn this file into pictures (OSError)")])
def test_whatever_goes_wrong_is_one_plain_line(folder, capsys, monkeypatch, fault, said):
    import sys
    if isinstance(fault, ImportError):
        monkeypatch.setitem(sys.modules, 'pypdfium2', None)  # as Python answers for a missing one
    else:
        def broken(*_words):
            raise fault
        monkeypatch.setattr(pdftoppm, '_picture', broken)
    assert pdftoppm.main([_pdf(folder / 'one.pdf'), str(folder / 'p')]) == 99
    told = capsys.readouterr().err
    assert said in told and told.count('\n') == 1 and 'Traceback' not in told and 'secret' not in told
    assert 'password' not in told.lower() and not _written(folder)


def test_a_folder_that_is_not_there_is_an_output_error(folder, capsys):
    assert pdftoppm.main([_pdf(folder / 'one.pdf'), str(folder / 'no' / 'p')]) == 2
    assert "Couldn't write" in capsys.readouterr().err and os.listdir(folder) == ['one.pdf']
