"""ArchHub's own code and screens live in one file, archhub.body (written by packaging/pack_body.py).

attach() lets this Python import, open and list them as if they lay in the install folder. Nothing is unpacked.
A name the body does not hold goes to the disk as before; the body is never written. The learned part of a
person's ArchHub is not in here: it is a separate file that an update does not touch.
"""
import collections
import errno
import hashlib
import io
import json
import marshal
import ntpath
import os
import stat
import struct
import sys
import threading
from importlib import machinery, util

NAME = 'archhub.body'
MAGIC = b'ARCHBODY'
HEAD = struct.Struct('<8sQQ')
# Unpacked blocks kept for the next read: 8 of 256 KB is 2 MB, enough for neighbouring modules. Not a choice for a person.
BLOCKS_IN_MEMORY = 8
_attached = {}


def _open_shared(path):
    """Setup can replace the body while an ArchHub process reads it: that process keeps the version it started with."""
    if os.name != 'nt':
        return open(path, 'rb')
    import _winapi
    import msvcrt
    # GENERIC_READ; share read, write and delete; OPEN_EXISTING.
    handle = _winapi.CreateFile(str(path), 0x80000000, 1 | 2 | 4, 0, 3, 0, 0)
    return open(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), 'rb')


class Body:
    def __init__(self, path):
        from compression import zstd
        self._zstd = zstd
        self.path = os.path.abspath(path)
        self.root = ntpath.dirname(self.path)
        self._start = self.root.lower() + '\\'
        self._file = _open_shared(self.path)
        magic, at, size = HEAD.unpack(self._file.read(HEAD.size))
        if magic != MAGIC:
            raise ImportError('not an ArchHub body: ' + self.path)
        self._file.seek(at)
        index = json.loads(self._unpack(self._file.read(size)))
        self.build, self.blocks = index['build'], index['blocks']
        self.python = index['python'] == util.MAGIC_NUMBER.hex()
        self.time = index['time']
        self.files = {name.lower(): row for name, row in index['files'].items()}
        self.folders = collections.defaultdict(dict)
        for name in index['files']:
            parts = name.split('/')
            for depth, part in enumerate(parts):
                self.folders['/'.join(parts[:depth]).lower()][part.lower()] = part
        self._lock = threading.Lock()
        self._warm = collections.OrderedDict()

    def _unpack(self, data):
        try:
            return self._zstd.decompress(data)
        except (self._zstd.ZstdError, EOFError) as error:  # callers already handle a file that cannot be read
            raise OSError(errno.EIO, NAME + ' is damaged', self.path) from error

    def key(self, path):
        # Set by host_addin_retarget.on_disk: Setup and the updater list, compare and remove what lies on the disk.
        return None if getattr(threading.current_thread(), 'archhub_on_disk', False) else self.name(path)

    def name(self, path):
        """The body's name for a path under the install folder, or None."""
        if not isinstance(path, (str, bytes, os.PathLike)):  # an open file's number, None: not a name
            return None
        path = os.fspath(path)
        if isinstance(path, bytes):
            path = os.fsdecode(path)
        if path.startswith('\\\\?\\'):
            path = path[4:]
        if not ntpath.isabs(path) or '..' in path or '/' in path or '\\\\' in path or '\\.' in path or path[-1:] == '\\':
            path = ntpath.abspath(path)
        if path[:len(self._start)].lower() != self._start:
            return None
        key = path[len(self._start):].replace('\\', '/').lower()
        return key if key in self.files or key in self.folders else None

    def _slice(self, block, at, size):
        with self._lock:
            data = self._warm.get(block)
            if data is None:
                start, length = self.blocks[block]
                self._file.seek(start)
                data = self._warm[block] = self._unpack(self._file.read(length))
                if len(self._warm) > BLOCKS_IN_MEMORY:
                    self._warm.popitem(last=False)
            else:
                self._warm.move_to_end(block)
            return data[at:at + size]

    def read(self, key):
        return self._slice(*self.files[key]['data'])

    def code(self, key, path):
        """Compiled code when this is the Python it was compiled by, else compiled here."""
        row = self.files[key]
        if not self.python or 'code' not in row:
            return compile(self.read(key), path, 'exec', dont_inherit=True)
        import _imp
        code = marshal.loads(self._slice(*row['code']))
        _imp._fix_co_filename(code, path)
        return code

    def stat(self, key):
        kind, size = ((stat.S_IFREG | 0o444, self.files[key]['data'][2]) if key in self.files
                      else (stat.S_IFDIR | 0o555, 0))
        nanoseconds = self.time * 10 ** 9
        return os.stat_result((kind, 0, 0, 1, 0, 0, size, self.time, self.time, self.time), {
            'st_atime_ns': nanoseconds, 'st_mtime_ns': nanoseconds, 'st_ctime_ns': nanoseconds,
            'st_atime': float(self.time), 'st_mtime': float(self.time), 'st_ctime': float(self.time),
            'st_birthtime': float(self.time), 'st_birthtime_ns': nanoseconds, 'st_reparse_tag': 0,
            'st_file_attributes': stat.FILE_ATTRIBUTE_ARCHIVE if key in self.files else stat.FILE_ATTRIBUTE_DIRECTORY})


class _Entry:
    """os.DirEntry for a name inside the body."""
    def __init__(self, body, folder, key, name):
        self.name, self.path, self._body, self._key = name, os.path.join(folder, name), body, key

    def is_dir(self, *, follow_symlinks=True):
        return self._key not in self._body.files

    def is_file(self, *, follow_symlinks=True):
        return self._key in self._body.files

    def is_symlink(self):
        return False

    is_junction = is_symlink

    def stat(self, *, follow_symlinks=True):
        return self._body.stat(self._key)

    def inode(self):
        return 0

    def __fspath__(self):
        return self.path


class _Entries:
    def __init__(self, rows):
        self._rows = iter(rows)

    def __iter__(self):
        return self

    def __next__(self):
        return next(self._rows)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self._rows = iter(())


class _Loader(machinery.SourceFileLoader):
    body = None

    def get_code(self, fullname):
        return self.body.code(self.body.name(self.path), self.path)

    def get_data(self, path):
        key = self.body.name(path)
        return super().get_data(path) if key is None else self.body.read(key)

    def path_stats(self, path):
        key = self.body.name(path)
        if key is None:
            return super().path_stats(path)
        return {'mtime': self.body.time, 'size': self.body.stat(key).st_size}


def _wrap(body, real, mine):
    def call(path='.', *args, **options):
        key = body.key(path)
        return real(path, *args, **options) if key is None else mine(path, key, *args, **options)
    call.__name__ = getattr(real, '__name__', 'call')
    return call


def damage(root):
    """'' when the body has exactly the bytes this install lists, else what is wrong. The launcher asks before it opens."""
    path, manifest, listed = os.path.join(os.path.abspath(root), NAME), os.path.join(root, 'source-manifest.tsv'), None
    try:
        if os.path.isfile(manifest):  # a checkout has neither a list nor a body
            with open(manifest, encoding='utf-8') as stream:
                listed = next((line.split('\t')[1].strip() for line in stream if line.startswith(NAME + '\t')), None)
        if not os.path.isfile(path):
            return 'the file is missing' if listed else ''
        with open(path, 'rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != listed:
                return 'it is damaged, or it belongs to another version'
    except Exception as error:  # noqa: BLE001 - damaged bytes can fail in any way
        return '%s: %s' % (type(error).__name__, error)
    return ''


def attach(root):
    """Serve <root>/archhub.body to this process. Returns it, or None where this install has no body (a checkout)."""
    path = os.path.join(os.path.abspath(root), NAME)
    if path in _attached:
        return _attached[path]
    if not os.path.isfile(path):
        return None
    try:
        body = Body(path)
    except Exception as error:  # noqa: BLE001 - the files that stay real (the safety hook's, the updater's) still work
        if sys.stderr:  # pythonw has none; the launcher shows its own message
            sys.stderr.write('%s cannot be read (%s); run ArchHub Setup again\n' % (NAME, type(error).__name__))
        return None
    real_open, real_listdir, real_scandir, real_access = io.open, os.listdir, os.scandir, os.access

    def opened(path, key, mode='r', buffering=-1, encoding=None, errors=None, newline=None, closefd=True, opener=None):
        if key not in body.files:
            raise PermissionError(13, 'Permission denied', os.fspath(path))
        if set(mode) & set('wax+'):
            raise PermissionError(13, 'part of ' + NAME + ', which only an update changes', os.fspath(path))
        raw = io.BytesIO(body.read(key))
        raw.name = os.fspath(path)
        return raw if 'b' in mode else io.TextIOWrapper(raw, encoding, errors, newline)

    def names(path, key):
        if key in body.files:
            raise OSError(errno.ENOTDIR, 'Not a directory', os.fspath(path))
        try:
            disk = real_listdir(path)
        except FileNotFoundError:
            disk = []
        mine = body.folders[key]
        return [name for name in disk if name.lower() not in mine] + list(mine.values())

    def entries(path, key):
        if key in body.files:
            raise OSError(errno.ENOTDIR, 'Not a directory', os.fspath(path))
        mine = body.folders[key]
        try:
            with real_scandir(path) as disk:
                rows = [entry for entry in disk if entry.name.lower() not in mine or entry.is_dir()]
        except FileNotFoundError:
            rows = []  # this folder lies only in the body
        have = {entry.name.lower() for entry in rows}
        rows += [_Entry(body, os.fspath(path), (key + '/' if key else '') + low, name)
                 for low, name in mine.items() if low not in have]
        return _Entries(rows)

    def access(path, key, mode, **options):
        return not mode & os.W_OK if key in body.files else (real_access(path, mode, **options) or not mode & os.W_OK)

    def on_disk_first(real, answer):
        # A folder can lie both on the disk and in the body: the disk's own answer is the complete one.
        def mine(path, key, *args, **options):
            if key in body.files:
                return answer(key)
            try:
                return real(path, *args, **options)
            except FileNotFoundError:
                return answer(key)
        return mine

    import builtins
    builtins.open = io.open = _wrap(body, real_open, opened)
    os.stat = _wrap(body, os.stat, on_disk_first(os.stat, body.stat))
    os.lstat = _wrap(body, os.lstat, on_disk_first(os.lstat, body.stat))
    os.listdir = _wrap(body, real_listdir, names)
    os.scandir = _wrap(body, real_scandir, entries)
    os.access = _wrap(body, real_access, access)
    for name, answer in (('exists', lambda path, key: True), ('lexists', lambda path, key: True),
                         ('isfile', lambda path, key: key in body.files),
                         ('isdir', lambda path, key: key not in body.files)):
        setattr(os.path, name, _wrap(body, getattr(os.path, name), answer))
    real_realpath = os.path.realpath

    def realpath(path, key, *, strict=False):
        return real_realpath(path) if strict else real_realpath(path, strict=strict)
    os.path.realpath = _wrap(body, real_realpath, realpath)

    loader = type('BodyLoader', (_Loader,), {'body': body})

    class Finder:
        @staticmethod
        def find_spec(fullname, path=None, target=None):
            last = fullname.rpartition('.')[2]
            for folder in (sys.path if path is None else path):
                base = '' if ntpath.normcase(ntpath.abspath(folder or '.')) + '\\' == body._start else body.name(folder)
                if base is None:
                    continue
                here, stem = body.folders.get(base, {}), (base + '/' if base else '') + last.lower()
                for key, name, package in ((stem + '/__init__.py', last + '\\__init__.py', True),
                                           (stem + '.py', last + '.py', False)):
                    if key in body.files and here.get(name.split('\\')[0].lower()) == name.split('\\')[0]:
                        file = ntpath.join(ntpath.abspath(folder), name)
                        return util.spec_from_file_location(
                            fullname, file, loader=loader(fullname, file),
                            submodule_search_locations=[ntpath.dirname(file)] if package else None)
                if path is not None and here.get(last.lower()) == last and stem in body.folders:
                    spec = machinery.ModuleSpec(fullname, None, is_package=True)  # a folder without __init__.py
                    spec.submodule_search_locations = [ntpath.join(ntpath.abspath(folder), last)]
                    return spec
            return None

    # Behind built-in modules and any verified fix already placed first; before the disk.
    place = sys.meta_path.index(machinery.PathFinder)
    sys.meta_path.insert(place, Finder)
    _attached[path] = body
    return body
