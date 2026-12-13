"""Court: the host-code check's C# parser is pinned, hash-locked on the installer path, and lazy.

requirements.txt pins the exact versions; build_release.ps1 checks each pinned wheel's SHA-256 in the offline
wheelhouse before the installer is built (pip's hash-checking mode is all-or-nothing for a requirements file, so the
lock is enforced where the wheelhouse is assembled). The parser is imported only when host code is judged: a plain
Bash decision imports nothing of it.

Run: python -m pytest 02.TESTS/tests_replica/test_host_code_parser_pins.py -q
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PINS = {  # version, wheel file, SHA-256 (from PyPI, 2026-12-11; both releases >= 14 days old)
    "tree-sitter": ("0.27.0", "tree_sitter-0.27.0-cp314-cp314-win_amd64.whl",
                    "9fd5b516aa6a499cc7bb43eb6e69694b41b8a09636c9bf201f9227391a013559"),
    "tree-sitter-c-sharp": ("0.24.0", "tree_sitter_c_sharp-0.24.0-cp310-abi3-win_amd64.whl",
                            "f23bfec0bb3dd7b5bc1387255a0d4c955878fb24df78135597d89e63d8295ffa"),
}


def test_requirements_pin_the_exact_parser_versions():
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    for package, (version, _wheel, _sha) in PINS.items():
        assert re.search(r"(?m)^%s==%s$" % (re.escape(package), re.escape(version)), text), package


def test_the_installer_path_checks_each_pinned_wheel_by_hash():
    build = (ROOT.parent / "15.RELEASES" / "installer" / "build_release.ps1").read_text(encoding="utf-8-sig")
    for _package, (_version, wheel, sha) in PINS.items():
        assert "'%s' = '%s'" % (wheel, sha) in build, wheel
    assert "Get-FileHash -LiteralPath $wheel -Algorithm SHA256" in build


def test_the_parser_is_the_pinned_one_and_parses_csharp():
    from importlib.metadata import version
    from nodelang.hook_decision import _csharp_parser
    assert version("tree-sitter") == PINS["tree-sitter"][0]
    assert version("tree-sitter-c-sharp") == PINS["tree-sitter-c-sharp"][0]
    assert _csharp_parser().parse(b"var d = Doc;").root_node.type == "compilation_unit"


def test_a_plain_bash_decision_imports_no_parser(tmp_path):
    """B3's hook import budget: only a host-code payload pays for a parser."""
    script = ("import sys\nfrom nodelang import hook_decision\n"
              "hook_decision.decide({'tool_name': 'Bash', 'tool_input': {'command': 'ls'}, 'cwd': r'%s'}, 'claude-code')\n"
              "print(sorted(m for m in sys.modules if m.split('.')[0] in ('tree_sitter', 'tree_sitter_c_sharp')))\n"
              % tmp_path)
    env = {"PYTHONPATH": str(ROOT / "01.APP"), "LOCALAPPDATA": str(tmp_path), "USERPROFILE": str(tmp_path),
           "HOME": str(tmp_path), "APPDATA": str(tmp_path), "SYSTEMROOT": r"C:\Windows",
           "TEMP": str(tmp_path), "TMP": str(tmp_path)}
    out = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True, text=True, env=env, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip().splitlines()[-1] == "[]", out.stdout
