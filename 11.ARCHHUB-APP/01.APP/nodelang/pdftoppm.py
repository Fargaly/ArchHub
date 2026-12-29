"""The command `pdftoppm`: pages of a PDF as pictures, on the PDFium that ArchHub already ships (pypdfium2).

Claude Code's Read tool, and scripts agents write, call this name from PATH; a Windows PC doesn't have it. This is the part of
Poppler's command they use, with the same options, file names and exit codes, not Poppler itself: an option it doesn't have
is refused by name and nothing is written. Runs as `python -I pdftoppm.py ...` through the pdftoppm.exe that
managed_dependencies makes, so it imports nothing of ArchHub.
"""
import builtins
import os
import sys

FLAGS = ('-o', '-e', '-singlefile', '-cropbox', '-hide-annotations', '-gray', '-png', '-jpeg', '-q', '-forcenum')
NUMBERS = {'-f': 0, '-l': 0, '-r': 150, '-scale-to': 0, '-x': 0, '-y': 0, '-W': 0, '-H': 0}
TEXTS = {'-upw': None, '-opw': None, '-sep': '-'}
MOST_PIXELS = 200_000_000  # one picture; a typing error in -r must not fill the memory
OPENING, WRITING, OTHER = 1, 2, 99  # Poppler's exit codes
USAGE = """pdftoppm, ArchHub's version: pages of a PDF as pictures.
Usage: pdftoppm [options] PDF-file PPM-root
  PDF-file           - reads the PDF from standard input
  -f N, -l N         first and last page
  -o, -e             only odd, only even pages
  -singlefile        only the first page, without a number in the name
  -r N               resolution in DPI, 150 when not given
  -scale-to N        the long side in pixels, instead of -r
  -x -y -W -H N      only this part of the page, in pixels
  -cropbox           the crop box of the page instead of the media box
  -hide-annotations  without comments
  -png, -jpeg        PNG or JPEG instead of PPM
  -gray              shades of gray
  -upw, -opw TEXT    what opens a locked file
  -sep TEXT          between name and page number, - when not given
  -forcenum          a number in the name also with -singlefile
  -q                 no messages
Other options of Poppler's pdftoppm are refused; so is writing to standard output."""


class Refused(Exception):
    def __init__(self, text, code=OTHER):
        super().__init__(text)
        self.code = code


def _asked(words):
    """(options, [PDF file, name of the pictures])."""
    options, files, words = {**NUMBERS, **TEXTS}, [], list(words)
    while words:
        word = words.pop(0)
        if word in FLAGS:
            options[word] = True
        elif word in NUMBERS or word in TEXTS:
            if not words:
                raise Refused('%s needs a value.' % word)
            value = words.pop(0)
            if word in NUMBERS:
                try:
                    value = float(value) if word == '-r' else int(value)
                except ValueError:
                    raise Refused('%s needs a number, not "%s".' % (word, value)) from None
                if not 0 <= value < 1_000_000 or word == '-r' and not value:
                    raise Refused('%s can\'t be %s.' % (word, value))
            options[word] = value
        elif word.startswith('-') and word != '-':
            # Never the word for what locks a file: Claude Code reads it in any message as "this PDF is protected".
            raise Refused("ArchHub's version of this command doesn't have the option %s, so nothing was written. "
                          'pdftoppm -h lists what it has.' % word)
        else:
            files.append(word)
    if len(files) != 2:
        raise Refused('Give the PDF file and the name of the pictures: pdftoppm [options] PDF-file PPM-root')
    if files[1] == '-':
        raise Refused("ArchHub's version of this command writes files, not to standard output.")
    if options.get('-png') and options.get('-jpeg'):
        raise Refused('Choose -png or -jpeg, not both.')
    return options, files


def _pages(options, count):
    first, last = max(1, options['-f']), options['-l']
    last = count if last < 1 or last > count else last
    if first > last:
        raise Refused('Wrong page range given: the first page (%d) can not be after the last page (%d).' % (first, last))
    wanted = [page for page in range(first, last + 1)
              if not (options.get('-o') and page % 2 == 0 or options.get('-e') and page % 2)]
    if not wanted:
        raise Refused('There is no page to write with this choice of odd or even pages.')
    return wanted[:1] if options.get('-singlefile') else wanted


def _picture(document, number, options):
    page = document[number - 1]
    try:
        if not options.get('-cropbox'):
            # PDFium draws the crop box, cut to the media box: one larger than any page leaves the whole media box, also one
            # the page inherits (get_mediabox would answer US Letter for that). In memory only.
            page.set_cropbox(-1e6, -1e6, 1e6, 1e6)
        width, height = page.get_size()
        # A hair less, because render rounds up: 1000 stays 1000 and never becomes 1001.
        scale = (options['-scale-to'] / max(width, height) if options['-scale-to'] else options['-r'] / 72) * (1 - 1e-9)
        if width * scale * height * scale > MOST_PIXELS:
            raise Refused('Page %d would be a picture of %d x %d pixels. Choose a lower -r.' % (number, width * scale, height * scale))
        picture = page.render(scale=scale, grayscale=bool(options.get('-gray')),
                              draw_annots=not options.get('-hide-annotations')).to_pil()
    finally:
        page.close()
    left, top = options['-x'], options['-y']
    if left or top or options['-W'] or options['-H']:
        if left >= picture.width or top >= picture.height:
            raise Refused('Page %d has %d x %d pixels, so there is nothing at -x %d -y %d.'
                          % (number, picture.width, picture.height, left, top))
        picture = picture.crop((left, top, min(picture.width, left + options['-W']) if options['-W'] else picture.width,
                                min(picture.height, top + options['-H']) if options['-H'] else picture.height))
    return picture, 72 * scale


def convert(options, source, root):
    try:
        import pypdfium2 as pdfium
        from PIL import Image
        Image.preinit()  # PNG, JPEG and PPM: to_pil and save need them
    except (ImportError, OSError):  # a file of ArchHub is missing, or Windows does not load it
        raise Refused('the part of ArchHub that draws PDF pages does not load. Run the ArchHub setup again; it repairs it.') from None
    try:
        document = pdfium.PdfDocument(sys.stdin.buffer.read() if source == '-' else source,
                                      password=options['-upw'] or options['-opw'])
    except OSError as error:
        raise Refused("Couldn't open file '%s': %s." % (source, error.strerror or 'it is not there'), OPENING) from None
    except pdfium.PdfiumError as error:
        locked = error.err_code == pdfium.raw.FPDF_ERR_PASSWORD
        raise Refused('Incorrect password' if locked else "Couldn't read '%s': it is damaged or not a PDF." % source, OPENING) from None
    try:
        document.init_forms()  # what is filled in is drawn too
        kind, ending = (('JPEG', 'jpg') if options.get('-jpeg') else ('PNG', 'png') if options.get('-png')
                        else ('PPM', 'pgm' if options.get('-gray') else 'ppm'))
        for number in _pages(options, len(document)):
            picture, dpi = _picture(document, number, options)
            numbered = '' if options.get('-singlefile') and not options.get('-forcenum') else '%s%0*d' % (
                options['-sep'], len(str(len(document))), number)
            target = '%s%s.%s' % (root, numbered, ending)
            try:
                picture.save(target, kind, dpi=(dpi, dpi))
            except OSError as error:
                raise Refused("Couldn't write '%s': %s." % (target, error.strerror or type(error).__name__), WRITING) from None
    except pdfium.PdfiumError as error:
        raise Refused("Couldn't draw '%s': %s" % (source, error)) from None
    finally:
        document.close()


def main(words=None) -> int:
    words = sys.argv[1:] if words is None else words
    if '-v' in words:  # Claude Code asks this first to see whether the command is here
        print("pdftoppm, ArchHub's version on PDFium; a part of Poppler's command. pdftoppm -h lists what it has.", file=sys.stderr)
        return 0
    if not words or {'-h', '-help', '--help', '-?'} & set(words):
        print(USAGE, file=sys.stderr)
        return 0 if words else OTHER
    try:
        options, (source, root) = _asked(words)
        convert(options, source if source == '-' else os.path.abspath(source), root)
    except Refused as refused:
        if refused.code == OTHER or '-q' not in words:
            print('pdftoppm: %s' % refused, file=sys.stderr)
        return refused.code
    except builtins.MemoryError:
        print('pdftoppm: not enough memory for this picture. Choose a lower -r.', file=sys.stderr)
        return OTHER
    except Exception as error:  # noqa: BLE001 - one plain line for the agent, never lines of code
        print("pdftoppm: couldn't turn this file into pictures (%s)." % type(error).__name__, file=sys.stderr)
        return OTHER
    return 0


if __name__ == '__main__':
    sys.exit(main())
