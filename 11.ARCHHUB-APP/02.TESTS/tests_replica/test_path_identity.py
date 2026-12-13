"""path_identity.canonical_path: every spelling of one target compares equal; another folder never does.
Temp folders only."""
import ctypes
import os

import pytest

from nodelang.path_identity import canonical_path, same_target, within

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows path forms")


@pytest.fixture()
def tree(tmp_path):
    target = tmp_path / "Project Folder" / "settings"
    target.mkdir(parents=True)
    (target / "config.json").write_text("{}", encoding="utf-8")
    other = tmp_path / "Other"
    other.mkdir()
    return tmp_path, target


def test_aliases_of_one_target_compare_equal(tree):
    _root, target = tree
    file = target / "config.json"
    base = canonical_path(file)
    spellings = [
        str(target / ".." / "settings" / "config.json"),               # the .. alias
        str(file).upper(), str(file).lower(),                         # case variants
        str(file) + ".", str(file) + " ", str(file) + "::$DATA",      # trailing dot/space, a stream
        "\\\\?\\" + str(file),                                         # extended-length
        "\\\\localhost\\%s$\\%s" % (str(file)[0].lower(), str(file)[3:]),  # this machine's admin share
        str(file).replace("\\", "/"),
    ]
    for spelling in spellings:
        assert canonical_path(spelling) == base, spelling
    assert canonical_path(str(target) + "\\") == canonical_path(target)  # a trailing separator
    assert canonical_path("config.json", cwd=target) == base               # relative to a folder
    assert canonical_path("settings\\..\\settings\\config.json", cwd=target.parent) == base


def test_a_junction_and_an_8dot3_name_resolve_to_the_same_target(tree):
    import _winapi
    root, target = tree
    link = root / "link"
    _winapi.CreateJunction(str(target), str(link))
    assert canonical_path(link / "config.json") == canonical_path(target / "config.json")
    assert canonical_path(link / "not-yet.json") == canonical_path(target / "not-yet.json")  # a file to be created
    assert within(link / "x" / "y.json", target)
    buffer = ctypes.create_unicode_buffer(1024)
    if ctypes.windll.kernel32.GetShortPathNameW(str(target.parent), buffer, 1024) and \
            buffer.value.lower() != str(target.parent).lower():
        assert canonical_path(buffer.value + "\\settings\\config.json") == canonical_path(target / "config.json")


def test_a_different_folder_never_compares_equal(tree):
    root, target = tree
    assert not same_target(root / "Other" / "config.json", target / "config.json")
    assert not within(root / "Other", target)
    assert not within(str(target) + "-copy", target)  # a sibling whose name starts the same
    assert canonical_path(root / "Other") != canonical_path(target)


def test_the_result_is_stable_and_never_empty_for_a_path():
    assert canonical_path("C:\\") == canonical_path("c:/") == "c:\\"
    assert canonical_path("") == ""
