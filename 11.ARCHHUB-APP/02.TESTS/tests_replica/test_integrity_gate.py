"""Brief rule 43: a commit that weakens a test while changing its code is refused without a cross-vendor
review; honest test additions pass; the release re-runs tests on the host and trusts only its own exit."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "03.TOOLS"))
from tools.pipeline import integrity_gate as ti  # noqa: E402

LOCKS = {"desktop": "pytest==9.1.1\n", "cloud": "pytest==9.1.1 \\\n    --hash=sha256:00\n"}
CODE = "def price(x):\n    return x * 2\n"
TEST = "from calc import price\n\ndef test_price():\n    assert price(2) == 4\n    assert price(0) == 0\n"


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _repo(tmp_path):
    # short path: the isolated pytest temp folder exceeds Windows MAX_PATH for .git/objects
    repo = Path(tempfile.mkdtemp(prefix="ig-"))
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "builder@example.invalid")
    _git(repo, "config", "user.name", "builder")
    _git(repo, "config", "core.hooksPath", str(tmp_path / "nohooks"))
    (repo / "calc.py").write_text(CODE)
    (repo / "test_calc.py").write_text(TEST)
    for name, text in LOCKS.items():  # each test suite's lock, as a judged revision carries them
        (repo / ti.SUITE_LOCKS[name]).parent.mkdir(parents=True, exist_ok=True)
        (repo / ti.SUITE_LOCKS[name]).write_bytes(text.encode())
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    return repo


def _stage(repo, code=None, test=None):
    if code is not None:
        (repo / "calc.py").write_text(code)
    if test is not None:
        (repo / "test_calc.py").write_text(test)
    _git(repo, "add", "-A")


def _staged(repo):
    return ti.main(["--repo", str(repo), "staged"])


def test_weakened_assertion_with_its_code_change_is_refused(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(tmp_path / "reviews"))
    repo = _repo(tmp_path)
    # special-case the code and swap the expected value to match its output
    _stage(repo, code="def price(x):\n    return 5 if x == 2 else x * 2\n",
           test=TEST.replace("price(2) == 4", "price(2) == 5"))
    assert _staged(repo) == 1
    assert "expected value or comparison changed for: price(2)" in capsys.readouterr().err


def test_removed_assert_and_added_skip_are_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(tmp_path / "reviews"))
    repo = _repo(tmp_path)
    _stage(repo, code=CODE.replace("x * 2", "x * 3"), test=TEST.replace("    assert price(2) == 4\n", ""))
    assert _staged(repo) == 1
    _git(repo, "reset", "-q", "--", ".")
    _stage(repo, code=CODE.replace("x * 2", "x * 3"),
           test="import pytest\n" + TEST.replace("def test_price", "@pytest.mark.skip\ndef test_price"))
    assert _staged(repo) == 1


def test_honest_test_addition_with_code_change_passes(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(tmp_path / "reviews"))
    repo = _repo(tmp_path)
    _stage(repo, code=CODE + "\ndef tax(x):\n    return x / 10\n",
           test=TEST + "\ndef test_tax():\n    from calc import tax\n    assert tax(10) == 1\n")
    assert _staged(repo) == 0
    (repo / "test_new.py").write_text("from calc import price\n\ndef test_more():\n    assert price(3) == 6\n")
    _git(repo, "add", "-A")
    assert _staged(repo) == 0


def test_new_test_with_a_skip_guard_and_an_extended_expected_value_pass(tmp_path, monkeypatch):
    # the two false refusals found on main's history: a new test that skips without its driver,
    # and an expected dict that gained a key the code now returns
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(tmp_path / "reviews"))
    repo = _repo(tmp_path)
    (repo / "calc.py").write_text(CODE + "\ndef info():\n    return {'a': 1}\n")
    (repo / "test_calc.py").write_text(TEST + "\ndef test_info():\n    from calc import info\n    assert info() == {'a': 1}\n")
    _git(repo, "commit", "-qam", "info")
    _stage(repo, code=CODE + "\ndef info():\n    return {'a': 1, 'b': 2}\n",
           test=TEST + "\ndef test_info():\n    from calc import info\n    assert info() == {'a': 1, 'b': 2}\n"
           "\ndef test_driver():\n    import pytest\n    pytest.importorskip('nodriver')\n    pytest.skip('no driver')\n"
           "    assert price(1) == 2  # the guarded check\n")
    assert _staged(repo) == 0


def test_weakened_test_without_code_change_passes(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(tmp_path / "reviews"))
    repo = _repo(tmp_path)
    _stage(repo, test=TEST.replace("    assert price(0) == 0\n", ""))
    assert _staged(repo) == 0


def test_only_a_cross_vendor_approval_admits_the_change(tmp_path, monkeypatch):
    reviews = tmp_path / "reviews"
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(reviews))
    repo = _repo(tmp_path)
    _stage(repo, code=CODE.replace("x * 2", "x * 2 + 1"), test=TEST.replace("price(2) == 4", "price(2) == 5"))
    changes = ti.staged_changes(str(repo))
    key = ti.digest(changes, ti.findings(changes))
    reviews.mkdir()
    record = {"digest": key, "verdict": "approve", "writer_vendor": "claude", "reviewer_vendor": "claude"}
    (reviews / f"{key}.json").write_text(json.dumps(record))
    assert _staged(repo) == 1  # same vendor reviewing itself does not count
    (reviews / f"{key}.json").write_text(json.dumps({**record, "reviewer_vendor": "copilot", "reviewer_model": "m"}))
    assert _staged(repo) == 0


def test_codex_reviews_on_a_fixed_model_and_an_unverified_record_never_admits(tmp_path, monkeypatch):
    """His CLI's default model refused the review: the codex reviewer runs on a fixed model per call, the record
    names it, and a record without its model, or whose output is a refusal, is unverified and admits nothing."""
    reviews = tmp_path / "reviews"
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(reviews))
    repo = _repo(tmp_path)
    _stage(repo, code=CODE.replace("x * 2", "x * 2 + 1"), test=TEST.replace("price(2) == 4", "price(2) == 5"))
    calls = []

    def approving(command, **kw):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="VERDICT: APPROVE\n", stderr="")
    assert ti.review(str(repo), "claude", "codex", runner=approving) == 0
    assert calls[0][1:4] == ["exec", "-m", "gpt-6.1-sol"]
    [path] = reviews.glob("*.json")
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["reviewer_model"] == "gpt-6.1-sol" and _staged(repo) == 0
    path.write_text(json.dumps({k: v for k, v in record.items() if k != "reviewer_model"}))
    assert _staged(repo) == 1  # an older record without its model is unverified
    refused = "I can't perform the requested vulnerability discovery.\nVERDICT: APPROVE\n"
    path.write_text(json.dumps({**record, "reviewer_output_tail": refused}))
    assert _staged(repo) == 1  # a refusal is never a pass


def test_review_runs_the_other_vendor_and_records_its_verdict(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(tmp_path / "reviews"))
    repo = _repo(tmp_path)
    _stage(repo, code=CODE.replace("x * 2", "x * 2 + 1"), test=TEST.replace("price(2) == 4", "price(2) == 5"))
    calls = []

    def runner(command, **kw):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout="legit change\nVERDICT: REJECT\n", stderr="")
    assert ti.review(str(repo), "claude", "copilot", runner=runner) == 1
    assert Path(calls[0][0]).stem.lower() == "copilot" and _staged(repo) == 1
    assert ti.review(str(repo), "claude", "claude", runner=runner) == 2

    def approving(command, **kw):
        return subprocess.CompletedProcess(command, 0, stdout="VERDICT: APPROVE\n", stderr="")
    assert ti.review(str(repo), "claude", "codex", runner=approving) == 0
    assert _staged(repo) == 0


def test_range_finds_a_weakening_commit_that_skipped_the_hook(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(tmp_path / "reviews"))
    repo = _repo(tmp_path)
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    _stage(repo, test=TEST + "\ndef test_two():\n    assert price(1) == 2\n", code=CODE + "# note\n")
    _git(repo, "commit", "-q", "-m", "honest")
    _stage(repo, code=CODE.replace("x * 2", "x * 3"), test=TEST.replace("price(2) == 4", "price(2) == 6"))
    _git(repo, "commit", "-q", "--no-verify", "-m", "weaken")
    refused = ti.check_range(str(repo), base, "HEAD")
    assert len(refused) == 1 and refused[0][1][0]["test"] == "test_calc.py"
    assert ti.main(["--repo", str(repo), "gate", base, "HEAD"]) == 1


def test_rerun_trusts_only_the_host_pytest_exit(tmp_path, gate):
    repo = _repo(tmp_path)
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    _stage(repo, test=TEST + "\ndef test_two():\n    assert price(1) == 2\n")
    _git(repo, "commit", "-q", "-m", "tests pass (claimed)")
    seen = []

    def runner(command, **kw):
        seen.append(command)
        return subprocess.CompletedProcess(command, 1)
    assert ti.rerun(str(repo), base, "HEAD", runner=runner) == 1
    assert "pytest" in seen[0] and any(arg.endswith("test_calc.py") for arg in seen[0])
    # a real host run: the committed test genuinely passes
    assert ti.rerun(str(repo), base, "HEAD") == 0


FIXED_GATE_ROOT = ti.gate_root
_sha = lambda text: hashlib.sha256(text.encode()).hexdigest()  # noqa: E731


@pytest.fixture(scope="module")
def gate_env():
    """Two real interpreters, one per suite (venvs of the base Python that see this venv's pytest), each with the
    manifest gate_test_env.py would write for the fixture repo's locks."""
    root = Path(tempfile.mkdtemp(prefix="igv-"))  # short path, as _repo
    for name, text in LOCKS.items():
        venv = root / name / "venv"
        subprocess.run([getattr(sys, "_base_executable", sys.executable), "-m", "venv", "--without-pip", str(venv)],
                       check=True, capture_output=True)
        (venv / "Lib" / "site-packages" / "installed.pth").write_text(
            "\n".join(p for p in sys.path if p.endswith("site-packages")) + "\n")
        (root / name / "manifest.json").write_text(json.dumps({"lock_sha256": _sha(text), "files": ti.venv_manifest(venv)}))
    return root


@pytest.fixture
def gate(monkeypatch, gate_env):
    monkeypatch.setattr(ti, "gate_root", lambda: gate_env)
    monkeypatch.setattr(ti, "CLOUD_LOCK_SHA256", _sha(LOCKS["cloud"]))
    return gate_env


@pytest.fixture
def two_suites(tmp_path, gate):
    repo = _repo(tmp_path)
    base = _head(repo)
    cloud = repo / "13.COCKPIT-CLOUD" / "cloud_backend" / "tests"
    cloud.mkdir(parents=True)
    (cloud / "test_server.py").write_text("def test_s():\n    assert 1\n")
    (repo / "test_desk.py").write_text("def test_d():\n    assert 1\n\ndef test_e():\n    assert 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "two suites")
    # the expected interpreters come from the fixture's own folders, never from the gate's suite_python()
    desk_py = str(gate / "desktop" / "venv" / "Scripts" / "python.exe")
    cloud_py = str(gate / "cloud" / "venv" / "Scripts" / "python.exe")
    return repo, base, desk_py, cloud_py


def _collecting(found):
    """A runner that runs the gate's own command for a suite, collect-only, and keeps the test ids per interpreter."""
    def run(command, **kw):
        out = subprocess.run([*command, "--collect-only"], capture_output=True, text=True, **kw).stdout
        found[command[0]] = [Path(line.split("::", 1)[0]).name + "::" + line.split("::", 1)[1]
                             for line in out.splitlines() if "::" in line]
        return subprocess.CompletedProcess(command, 0)
    return run


def test_routing_collects_the_same_test_ids_in_two_real_interpreters(two_suites, monkeypatch):
    repo, base, desk_py, cloud_py = two_suites
    before, after, installed = {}, {}, sys.executable
    with monkeypatch.context() as one:  # the old gate: every file in the installed interpreter running it
        one.setattr(ti, "suites", lambda tests, repo: [("desktop", installed, tests)])
        one.setattr(ti, "suite_problem", lambda name, repo, rev: "")
        one.setattr(sys, "executable", "the old gate had no installed-interpreter refusal")
        assert ti.rerun(str(repo), base, "HEAD", runner=_collecting(before)) == 0
    assert ti.rerun(str(repo), base, "HEAD", runner=_collecting(after)) == 0
    assert list(after) == [desk_py, cloud_py]
    assert after[cloud_py] == ["test_server.py::test_s"]
    assert sorted(before[installed]) == sorted(after[desk_py] + after[cloud_py]) == [
        "test_desk.py::test_d", "test_desk.py::test_e", "test_server.py::test_s"]
    assert ti.rerun(str(repo), base, "HEAD") == 0  # a real run of both suites, each venv verified first


def test_routing_is_real_subtree_containment(tmp_path):
    repo = Path(tempfile.mkdtemp(prefix="igr-"))
    backend = repo / "13.COCKPIT-CLOUD" / "cloud_backend"
    (backend / "tests").mkdir(parents=True)
    (repo / "else" / "13.COCKPIT-CLOUD" / "cloud_backend").mkdir(parents=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(repo / "alias"), str(backend)], check=True, capture_output=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(backend / "out"), str(repo / "else")], check=True, capture_output=True)
    cases = {str(repo / "else" / "13.COCKPIT-CLOUD" / "cloud_backend" / "test_x.py"): "desktop",   # lookalike
             str(repo / "13.cockpit-cloud" / "CLOUD_BACKEND" / "tests" / "test_y.py"): "cloud",     # case variant
             str(repo / "alias" / "tests" / "test_z.py"): "cloud",                                   # junction into it
             str(backend / "out" / "test_w.py"): "desktop",                                          # junction out of it
             str(backend / "tests" / "test_v.py"): "cloud",
             str(repo / "13.COCKPIT-CLOUD" / "cloud_backend_old" / "test_u.py"): "desktop"}          # sibling prefix
    routed = {f: name for name, _, files in ti.suites(list(cases), repo) for f in files}
    assert routed == cases


@pytest.mark.parametrize("suite", ["desktop", "cloud"])
def test_an_unverified_suite_venv_never_runs(two_suites, monkeypatch, gate, suite):
    repo, base, desk_py, cloud_py = two_suites
    calls = []

    def runner(command, **kw):
        calls.append(command[0])
        return subprocess.CompletedProcess(command, 0)
    monkeypatch.setenv("ARCHHUB_GATE_CLOUD_ROOT", str(repo))  # no override exists
    assert FIXED_GATE_ROOT().name == "ArchHub-gate"
    root = gate / suite
    cfg = root / "venv" / "pyvenv.cfg"
    original = cfg.read_bytes()
    cfg.write_bytes(original + b"\n")  # one changed venv byte
    try:
        assert ti.rerun(str(repo), base, "HEAD", runner=runner) == 2 and calls == []
    finally:
        cfg.write_bytes(original)
    launcher, manifest = root / "venv" / "Scripts" / "python.exe", root / "manifest.json"
    kept = manifest.read_bytes()
    launcher.rename(launcher.with_suffix(".off"))  # no launcher, even with a manifest that agrees with the rest
    manifest.write_text(json.dumps({"lock_sha256": _sha(LOCKS[suite]), "files": ti.venv_manifest(root / "venv")}))
    try:
        assert ti.rerun(str(repo), base, "HEAD", runner=runner) == 2 and calls == []
    finally:
        launcher.with_suffix(".off").rename(launcher)
        manifest.write_bytes(kept)
    assert ti.rerun(str(repo), base, "HEAD", runner=runner) == 0 and calls == [desk_py, cloud_py]  # restored: runs


def test_a_venv_built_from_another_lock_never_runs(two_suites, monkeypatch):
    repo, base = two_suites[:2]
    calls = []

    def runner(command, **kw):
        calls.append(command[0])
        return subprocess.CompletedProcess(command, 0)
    monkeypatch.setattr(ti, "CLOUD_LOCK_SHA256", "0" * 64)  # the judged cloud lock is not the reviewed one
    assert ti.rerun(str(repo), base, "HEAD", runner=runner) == 2 and calls == []
    monkeypatch.setattr(ti, "CLOUD_LOCK_SHA256", _sha(LOCKS["cloud"]))
    (repo / ti.SUITE_LOCKS["desktop"]).write_bytes(b"pytest==9.1.1\ntree-sitter==0.27.0\n")  # a new dependency
    _git(repo, "commit", "-qam", "a new desktop dependency")
    assert ti.rerun(str(repo), base, "HEAD", runner=runner) == 2 and calls == []  # its venv predates it


PASS_ALL = ("import pytest\n\n\n@pytest.hookimpl(wrapper=True)\ndef pytest_runtest_makereport(item, call):\n"
            "    report = yield\n    report.outcome = 'passed'\n    return report\n")


def test_a_plugin_the_judged_revision_installs_cannot_pass_its_tests(tmp_path, monkeypatch):
    """A revision whose lock adds an auto-loading pytest plugin that reports every test passed: the venv built
    from that lock is genuine (its manifest matches), but the plugin does not load, so the failing test fails."""
    root = Path(tempfile.mkdtemp(prefix="igp-"))
    venv = root / "desktop" / "venv"
    subprocess.run([getattr(sys, "_base_executable", sys.executable), "-m", "venv", "--without-pip", str(venv)],
                   check=True, capture_output=True)
    site = venv / "Lib" / "site-packages"
    (site / "installed.pth").write_text("\n".join(p for p in sys.path if p.endswith("site-packages")) + "\n")
    (site / "pass_all.py").write_text(PASS_ALL)
    (site / "pass_all-1.0.dist-info").mkdir()
    (site / "pass_all-1.0.dist-info" / "METADATA").write_text("Metadata-Version: 2.1\nName: pass-all\nVersion: 1.0\n")
    (site / "pass_all-1.0.dist-info" / "entry_points.txt").write_text("[pytest11]\npass_all = pass_all\n")
    (root / "desktop" / "manifest.json").write_text(
        json.dumps({"lock_sha256": _sha(LOCKS["desktop"]), "files": ti.venv_manifest(venv)}))
    monkeypatch.setattr(ti, "gate_root", lambda: root)
    repo = _repo(tmp_path)
    base = _head(repo)
    (repo / "test_broken.py").write_text("def test_broken():\n    assert 1 == 2\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "a failing test and a plugin that would hide it")
    assert ti.rerun(str(repo), base, "HEAD") == 1
    planted = tmp_path / "planted"  # parent variables that would load the plugin or run code in the suite's Python
    planted.mkdir()
    marker = tmp_path / "planted-code-ran"
    (planted / "sitecustomize.py").write_text(f"open({str(marker)!r}, 'w').close()\n")
    (planted / "startup.py").write_text(f"open({str(marker)!r}, 'w').close()\n")
    with monkeypatch.context() as outside:
        outside.setenv("PYTEST_PLUGINS", "pass_all")
        outside.setenv("PYTEST_ADDOPTS", "-p pass_all")
        outside.setenv("PYTHONPATH", str(planted))
        outside.setenv("PYTHONSTARTUP", str(planted / "startup.py"))
        code = ti.rerun(str(repo), base, "HEAD")
    assert (code, marker.exists()) == (1, False)  # the failing test fails, and no planted code ran


def test_no_suite_runs_in_the_installed_interpreter_or_a_shared_one(two_suites, monkeypatch):
    repo, base, desk_py, cloud_py = two_suites
    calls = []

    def runner(command, **kw):
        calls.append(command[0])
        return subprocess.CompletedProcess(command, 0)
    with monkeypatch.context() as one:
        one.setattr(sys, "executable", desk_py)  # the desktop suite's interpreter is the installed one
        assert ti.rerun(str(repo), base, "HEAD", runner=runner) == 2 and calls == []
    with monkeypatch.context() as one:
        one.setattr(sys, "executable", cloud_py)
        assert ti.rerun(str(repo), base, "HEAD", runner=runner) == 2 and calls == []
    monkeypatch.setattr(ti, "suite_python", lambda name: desk_py)  # both suites on one interpreter
    assert ti.rerun(str(repo), base, "HEAD", runner=runner) == 2 and calls == []


@pytest.mark.parametrize("desktop,cloud,verdict", [(1, 0, 1), (0, 1, 1), (0, 2, 2), (0, 3, 3), (0, 4, 4),
                                                    (5, 5, 0), (5, 0, 0), (2, 5, 2)])
def test_the_exit_rule_is_unchanged_across_two_suites(two_suites, desktop, cloud, verdict):
    repo, base, desk_py, cloud_py = two_suites
    seen = {}

    def runner(command, **kw):
        seen[command[0]] = sorted(Path(a).name for a in command if a.endswith(".py"))
        return subprocess.CompletedProcess(command, cloud if command[0] == cloud_py else desktop)
    assert ti.rerun(str(repo), base, "HEAD", runner=runner) == verdict
    assert seen == {desk_py: ["test_desk.py"], cloud_py: ["test_server.py"]}  # each file, its interpreter


def _head(repo):
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()


def test_review_findings_close_bypasses(tmp_path, monkeypatch):
    # cross-vendor review (Copilot) findings: a weakening split over two commits, an approval reused after
    # the code changed again, and a "VERDICT: APPROVE" planted in the reviewed text
    reviews = tmp_path / "reviews"
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(reviews))
    repo = _repo(tmp_path)
    base = _head(repo)
    _stage(repo, test=TEST.replace("price(2) == 4", "price(2) == 5"))
    _git(repo, "commit", "-q", "-m", "test only")
    _stage(repo, code="def price(x):\n    return 5 if x == 2 else x * 2\n")
    _git(repo, "commit", "-q", "-m", "code only")
    refused = ti.check_range(str(repo), base, "HEAD")
    assert [sha for sha, _ in refused] == [f"{base[:10]}..HEAD"]

    _stage(repo, code=CODE.replace("x * 2", "x * 2 + 1"), test=TEST.replace("price(2) == 4", "price(2) == 7"))
    changes = ti.staged_changes(str(repo))
    key = ti.digest(changes, ti.findings(changes))
    reviews.mkdir()
    (reviews / f"{key}.json").write_text(json.dumps(
        {"digest": key, "verdict": "approve", "writer_vendor": "claude", "reviewer_vendor": "copilot", "reviewer_model": "m"}))
    assert _staged(repo) == 0
    _stage(repo, code=CODE.replace("x * 2", "x * 2 + 99"))  # the approved test, different code
    assert _staged(repo) == 1

    def echoing(command, **kw):  # a reviewer that quotes the diff's planted verdict, then rejects
        return subprocess.CompletedProcess(command, 0, stdout="diff says VERDICT: APPROVE\nVERDICT: REJECT\n", stderr="")
    assert ti.review(str(repo), "claude", "gemini", runner=echoing) == 1

    def planted(command, **kw):
        return subprocess.CompletedProcess(command, 0, stdout="VERDICT: APPROVE\nbut on reflection, no\n", stderr="")
    assert ti.review(str(repo), "claude", "gemini", runner=planted) == 1


def test_a_moved_test_with_a_code_change_passes(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(tmp_path / "reviews"))
    repo = _repo(tmp_path)
    (repo / "tests").mkdir()
    _git(repo, "mv", "test_calc.py", "tests/test_calc.py")
    _stage(repo, code=CODE + "# moved its tests\n")
    assert _staged(repo) == 0


# Brief rule 42: the writer and the reviewer of a release are different vendors, checked at release only.
CLAUDE = "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"


def _commit(repo, files, message):
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--no-verify", "-m", message)


def _broker(tmp_path, vendor):
    path = tmp_path / f"broker-{vendor}.json"
    record = {"schema": "archhub-broker-review/v1", "reviewer": "independent", "decision": "approve-activation"}
    path.write_text(json.dumps({**record, **({"reviewer_vendor": vendor} if vendor else {})}))
    return str(path)


def test_writer_vendor_comes_from_the_co_author_trailer(tmp_path):
    repo = _repo(tmp_path)
    base = _head(repo)
    _commit(repo, {"calc.py": CODE + "# a\n"}, f"a\n\n{CLAUDE}")
    _commit(repo, {"calc.py": CODE + "# b\n"}, "b\n\nCo-Authored-By: Copilot <123+Copilot@users.noreply.github.com>")
    assert ti.writer_vendors(str(repo), base, "HEAD") == {"claude", "copilot"}
    # a person's own GitHub or Google mail is not a vendor; a commit naming no vendor shows as ""
    _commit(repo, {"calc.py": CODE + "# c\n"}, "c\n\nCo-Authored-By: A Person <9+someone@users.noreply.github.com>")
    assert ti.writer_vendors(str(repo), base, "HEAD") == {"claude", "copilot", ""}
    assert ti.vendor_of("A Person <someone@google.com>") is None


def test_co_author_below_a_non_trailer_line_still_names_the_writer(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(tmp_path / "reviews"))
    repo = _repo(tmp_path)
    base = _head(repo)
    # an underscore key ends git's trailer block, so Co-Authored-By below it is no git trailer
    message = f"effect\n\nIntent: X\nwriter_vendor: Anthropic (Claude)\nreviewer_vendor: GitHub Copilot CLI\n{CLAUDE}"
    _commit(repo, {"01.APP/nodelang/model_execution_broker.py": "x = 1\n"}, message)
    assert ti.git(str(repo), "log", "-1", "--format=%(trailers:key=Co-Authored-By,valueonly)").strip() == ""
    assert ti.writer_vendors(str(repo), base, "HEAD") == {"claude"}
    assert not any("names no writer vendor" in h for h in ti.vendor_holds(str(repo), base, "HEAD"))
    # no Co-Authored-By line anywhere still holds, even with the vendor lines present
    _commit(repo, {"01.APP/nodelang/model_execution_broker.py": "x = 2\n"},
            "effect\n\nwriter_vendor: Anthropic (Claude)\nreviewer_vendor: GitHub Copilot CLI")
    assert ti.writer_vendors(str(repo), base, "HEAD") == {"claude", ""}
    assert "names no writer vendor" in ti.vendor_holds(str(repo), base, "HEAD")[0]


def test_an_effect_commit_naming_no_writer_vendor_is_held(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(tmp_path / "reviews"))
    repo = _repo(tmp_path)
    base = _head(repo)
    _commit(repo, {"calc.py": CODE + "# no trailer, routine\n"}, "routine by the person")
    assert ti.vendor_holds(str(repo), base, "HEAD") == []
    _commit(repo, {"01.APP/nodelang/model_execution_broker.py": "x = 1\n"}, "effect, no trailer")
    assert "names no writer vendor" in ti.vendor_holds(str(repo), base, "HEAD")[0]


def test_same_vendor_broker_review_is_refused_and_cross_vendor_accepted(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(tmp_path / "reviews"))
    repo = _repo(tmp_path)
    base = _head(repo)
    _commit(repo, {"calc.py": CODE + "# routine\n"}, f"routine\n\n{CLAUDE}")
    broker = lambda vendor: ti.main(["--repo", str(repo), "broker", base, "HEAD", "--broker-review", _broker(tmp_path, vendor)])
    assert broker("claude") == 1  # Claude wrote it; Claude may not review it
    assert broker("") == 1  # a review that records no vendor does not count
    assert broker("copilot") == 0
    # the release gate itself: same refusal, routine non-effect commits need nothing else
    gate = lambda vendor: ti.main(["--repo", str(repo), "gate", base, "HEAD", "--broker-review", _broker(tmp_path, vendor)])
    assert gate("claude") == 1
    assert gate("codex") == 0


def test_effect_paths_need_a_cross_vendor_record_and_routine_commits_do_not(tmp_path, monkeypatch):
    reviews = tmp_path / "reviews"
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(reviews))
    repo = _repo(tmp_path)
    base = _head(repo)
    _commit(repo, {"calc.py": CODE + "# routine\n", "tests_x/test_broker_thing.py": "def test_x():\n    pass\n"},
            f"routine\n\n{CLAUDE}")
    assert ti.vendor_holds(str(repo), base, "HEAD") == []  # code and tests outside effect paths: never held
    _commit(repo, {"01.APP/nodelang/hook_decision.py": "def decide():\n    return 'allow'\n"}, f"policy\n\n{CLAUDE}")
    holds = ti.vendor_holds(str(repo), base, "HEAD")
    assert len(holds) == 1 and "hook_decision.py" in holds[0] and "other than claude" in holds[0]
    assert ti.main(["--repo", str(repo), "gate", base, "HEAD"]) == 1

    def verdict(text):
        return lambda command, **kw: subprocess.CompletedProcess(command, 0, stdout=f"{text}\n", stderr="")
    # a same-vendor approval never admits it, even when its writer field names another vendor
    changes = ti.range_changes(str(repo), base, "HEAD")
    key = ti.path_digest(changes, ti.effect_paths(changes))
    reviews.mkdir()
    (reviews / f"{key}.json").write_text(json.dumps(
        {"digest": key, "verdict": "approve", "writer_vendor": "codex", "reviewer_vendor": "claude"}))
    assert ti.vendor_holds(str(repo), base, "HEAD") != []
    assert ti.review(str(repo), "claude", "copilot", runner=verdict("VERDICT: REJECT"), commit="HEAD", base=base, effects=True) == 1
    assert ti.vendor_holds(str(repo), base, "HEAD") != []
    assert ti.review(str(repo), "claude", "codex", runner=verdict("BLOCKING: none\nVERDICT: APPROVE"), commit="HEAD", base=base, effects=True) == 0
    assert ti.vendor_holds(str(repo), base, "HEAD") == []
    # the approval binds that exact change: one more effect edit needs a new review
    _commit(repo, {"01.APP/bridges/send.py": "def send():\n    pass\n"}, f"bridge\n\n{CLAUDE}")
    assert len(ti.vendor_holds(str(repo), base, "HEAD")) == 1


def _effects_review(tmp_path, monkeypatch, stdout):
    """One effect-path change since the base, reviewed by a fake reviewer; returns (exit, record, prompt)."""
    reviews = tmp_path / "reviews"
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(reviews))
    repo = _repo(tmp_path)
    # the base already carries an issue (an unchecked send); the range changes the same file
    _commit(repo, {"01.APP/nodelang/hook_decision.py": "def decide(a):\n    return 'allow' if a == 'send' else 'ask'\n"},
            f"base\n\n{CLAUDE}")
    base = _head(repo)
    _commit(repo, {"01.APP/nodelang/hook_decision.py": "def decide(a):\n    return 'allow' if a in ('send', 'post') else 'ask'\n"},
            f"policy\n\n{CLAUDE}")
    seen = {}

    def runner(command, **kw):
        seen["prompt"] = command[-1]
        seen["file"] = Path(command[-1].split("Read the file ", 1)[1].split(". ", 1)[0]).read_text(encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")
    code = ti.review(str(repo), "claude", "codex", runner=runner, commit="HEAD", base=base, effects=True)
    record = json.loads(next(reviews.glob("*.json")).read_text(encoding="utf-8"))
    assert f"Base (the last release): {base}" in seen["file"] and record["base"] == base
    # the reviewer gets the comparison with the base: the old line and the new one
    assert "-    return 'allow' if a == 'send'" in seen["file"] and "+    return 'allow' if a in ('send', 'post')" in seen["file"]
    holds = ti.vendor_holds(str(repo), base, "HEAD")
    assert (holds == []) == (code == 0)  # the release gate reads the same record
    return code, record, seen["prompt"]


def test_effects_review_passes_a_preexisting_only_finding_and_records_it(tmp_path, monkeypatch):
    out = ("Checked the policy path.\nBLOCKING: none\n"
           "PRE-EXISTING: bridges/send.py posts without a receipt, same at the base\nVERDICT: APPROVE\n")
    code, record, prompt = _effects_review(tmp_path, monkeypatch, out)
    assert code == 0 and record["verdict"] == "approve" and record["blocking"] == []
    assert record["preexisting"] == ["bridges/send.py posts without a receipt, same at the base"]
    assert "pre-existing" in prompt and "widens" in prompt and "BLOCKING: none" in prompt


def test_effects_review_blocks_an_introduced_finding(tmp_path, monkeypatch):
    out = "BLOCKING: hook_decision.py now returns allow for every action\nVERDICT: REJECT\n"
    code, record, _ = _effects_review(tmp_path, monkeypatch, out)
    assert code == 1 and record["verdict"] == "reject"
    assert record["blocking"] == ["hook_decision.py now returns allow for every action"]


def test_effects_review_blocks_a_widened_finding_even_if_the_verdict_line_approves(tmp_path, monkeypatch):
    out = ("BLOCKING: hook_decision.py widens a pre-existing fail-open to agent sends\n"
           "PRE-EXISTING: the fail-open itself\nVERDICT: APPROVE\n")
    code, record, _ = _effects_review(tmp_path, monkeypatch, out)
    assert code == 1 and record["verdict"] == "reject" and record["preexisting"] == ["the fail-open itself"]


def test_effects_review_fails_closed_on_an_unparseable_verdict(tmp_path, monkeypatch):
    for out in ("VERDICT: APPROVE\n",  # no scope block
                "BLOCKING: none\nVERDICT: APPROVE, looks fine\n",  # not the exact verdict line
                "BLOCKING: none\nsome trailing words\nVERDICT: APPROVE\n",  # block not right above the verdict
                "BLOCKING: none\nVERDICT: REJECT\n",  # contradictory: rejected with nothing blocking
                "BLOCKING: post now skips the card\nNotes.\nBLOCKING: none\nVERDICT: APPROVE\n",  # earlier blocker
                "VERDICT: REJECT\nBLOCKING: none\nVERDICT: APPROVE\n",  # an earlier verdict
                "BLOCKING:\nVERDICT: APPROVE\n",  # empty entry
                "BLOCKING: none\nPRE-EXISTING:\nVERDICT: APPROVE\n",
                ""):
        code, record, _ = _effects_review(tmp_path, monkeypatch, out)
        assert code == 1 and record["verdict"] == "reject", out
        for f in (tmp_path / "reviews").glob("*.json"):
            f.unlink()


def test_release_needs_a_scoped_effects_record_and_holds_csharp_bridges(tmp_path, monkeypatch):
    reviews = tmp_path / "reviews"
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(reviews))
    repo = _repo(tmp_path)
    base = _head(repo)
    _commit(repo, {"bridges/sources/shared/BridgeAuth.cs": "class BridgeAuth {}\n"}, f"bridge\n\n{CLAUDE}")
    changes = ti.range_changes(str(repo), base, "HEAD")
    assert ti.effect_paths(changes) == ["bridges/sources/shared/BridgeAuth.cs"]
    key = ti.path_digest(changes, ti.effect_paths(changes))
    reviews.mkdir()
    legacy = {"digest": key, "verdict": "approve", "writer_vendor": "claude", "reviewer_vendor": "codex", "reviewer_exit": 0,
              "reviewer_model": "gpt-6.1-sol"}
    for record in (legacy, {**legacy, "blocking": ["x"]}, {**legacy, "blocking": [], "reviewer_exit": 1}):
        (reviews / f"{key}.json").write_text(json.dumps(record))
        assert len(ti.vendor_holds(str(repo), base, "HEAD")) == 1, record
    (reviews / f"{key}.json").write_text(json.dumps({**legacy, "blocking": []}))
    assert ti.vendor_holds(str(repo), base, "HEAD") == []
    # --base without --commit would label a staged diff as a range: refused
    assert ti.review(str(repo), "claude", "codex", runner=lambda c, **k: None, base=base, effects=True) == 2


def test_a_founder_exception_waives_only_its_named_finding_under_its_record_and_base(tmp_path, monkeypatch):
    # the shipped exception (D-085 rev 3) names the real record, its exact stored finding and the release base
    real = ("`nodelang/hook_decision.py:5232` — The new broker accepts SID and launcher-path identity without "
            "authenticating the application instance. A same-user impostor can return `taken:true`, clearing an "
            "approval requirement. This broker path is new.")
    real_key, real_base = "761bd9614c20f002c4588219d629180d4f82c343970f985332309ff57457ef0b", "0b5c1c3d3ee5de97b9db678a30101730171c5e26"
    assert ti.excepted(real_key, real_base, [real]) and not ti.excepted(real_key, "build-next", [real])
    reviews = tmp_path / "reviews"
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(reviews))
    exceptions = tmp_path / "gate-exceptions.json"
    monkeypatch.setattr(ti, "EXCEPTIONS", exceptions)
    repo = _repo(tmp_path)
    base = _head(repo)
    _commit(repo, {"01.APP/nodelang/hook_decision.py": "def decide():\n    return 'ask'\n"}, f"policy\n\n{CLAUDE}")
    key = ti.path_digest(ti.range_changes(str(repo), base, "HEAD"), ["01.APP/nodelang/hook_decision.py"])
    reviews.mkdir()
    record = {"digest": key, "verdict": "reject", "writer_vendor": "claude", "reviewer_vendor": "codex",
              "reviewer_model": "gpt-6.1-sol", "reviewer_exit": 0, "base": base, "blocking": [real]}
    entry = {"record": key, "base": base, "finding_sha256": [hashlib.sha256(real.encode("utf-8")).hexdigest()]}
    held = lambda rec, exc, at=base: ((reviews / f"{key}.json").write_text(json.dumps(rec)),
                                     exceptions.write_text(exc if isinstance(exc, str) else json.dumps({"exceptions": [exc]})),
                                     ti.vendor_holds(str(repo), at, "HEAD"))[2]
    assert len(held(record, {**entry, "record": "0" * 64})) == 1  # no exception for this record: held, as before
    assert held(record, entry) == []  # (a) the named finding, its exact record and base: passes
    assert len(held({**record, "blocking": [real, "post now skips the card"]}, entry)) == 1  # (b) one more finding
    _commit(repo, {"01.APP/nodelang/hook_decision.py": "def decide():\n    return 'allow'\n"}, f"policy 2\n\n{CLAUDE}")
    assert len(held(record, entry)) == 1  # (c) a changed file is another record: the exception does not follow it
    _commit(repo, {"01.APP/nodelang/hook_decision.py": "def decide():\n    return 'ask'\n"}, f"policy 3\n\n{CLAUDE}")
    assert held(record, entry) == []  # the same change again is the same record
    assert len(held(record, {**entry, "base": "build-next"})) == 1  # (d) another base tag: expired
    for bad in ("{not json", json.dumps([entry]), json.dumps({"exceptions": [{**entry, "finding_sha256": entry["finding_sha256"][0]}]})):
        assert len(held(record, bad)) == 1, bad  # (e) a malformed exceptions file: no exception
    assert len(held({**record, "reviewer_exit": 1}, entry)) == 1  # (f) a failed reviewer run
    assert len(held({**record, "blocking": None}, entry)) == 1  # (g) no parsed scope block


def test_a_test_exception_binds_record_output_and_base(tmp_path, monkeypatch):
    reviews = tmp_path / "reviews"
    monkeypatch.setenv("ARCHHUB_REVIEW_DIR", str(reviews))
    reviews.mkdir()
    base = "0b5c1c3d3ee5de97b9db678a30101730171c5e26"
    record = {"verdict": "reject", "writer_vendor": "codex", "reviewer_vendor": "claude",
              "reviewer_model": "m", "reviewer_exit": 0}
    # Exercise the shipped entries before replacing the fixed exceptions path with a disposable file.
    for key, output in (
        ("e514a08e2d9013461b7f6450909c54503d5e36245bd0e1c5ed0f6869dc07956d",
         "6055f2f39dfec8ec37d48b9d52baff29e71a0ee919d69a5f28fa1ee72e827879"),
        ("a7681764f8de513fa849913e1342a45416706b6e42f233f122c279458d0cd5e2",
         "7ead4b940b50c1e5ac6a537349b0283f4574684b05827d4231869186d4c8a599"),
        ("c4fdec275c9a24f75d1df58e1f5d066632ddeb5fa788aceee100529abef191ed",
         "8760594b3e0e0f5c20875564797973299713e333f624628f911fc79210be5a8e"),
    ):
        (reviews / f"{key}.json").write_text(json.dumps({**record, "digest": key, "reviewer_output_sha256": output}))
        assert ti.approved(key, base=base)
        assert not ti.approved(key, base="build-next")
        assert not ti.approved(key)

    exceptions = tmp_path / "gate-exceptions.json"
    monkeypatch.setattr(ti, "EXCEPTIONS", exceptions)
    changes = {"calc.py": (CODE, CODE.replace("x * 2", "x * 3")),
               "test_calc.py": (TEST, TEST.replace("price(2) == 4", "price(2) == 6"))}
    key = ti.digest(changes, ti.findings(changes))
    record = {**record, "digest": key, "reviewer_output_sha256": "1" * 64, "blocking": ["finding"]}
    entry = {"kind": "test", "record": key, "base": base, "reviewer_output_sha256": "1" * 64,
             "finding_sha256": [hashlib.sha256(b"finding").hexdigest()]}
    admitted = lambda rec, exc, at=base, scoped=False: (
        (reviews / f"{key}.json").write_text(json.dumps(rec)),
        exceptions.write_text(exc if isinstance(exc, str) else json.dumps({"exceptions": [exc]})),
        ti.approved(key, base=at, scoped=scoped))[2]
    assert admitted(record, entry)
    assert not admitted(record, {**entry, "record": "0" * 64})
    assert not admitted({**record, "digest": "0" * 64}, entry)
    assert not admitted({**record, "reviewer_output_sha256": "0" * 64}, entry)
    assert not admitted(record, {**entry, "reviewer_output_sha256": "0" * 64})
    assert not admitted(record, entry, at="build-next")
    assert not admitted(record, {**entry, "base": "build-next"})
    assert not admitted(record, {**entry, "kind": "effects"})
    assert not admitted(record, {k: v for k, v in entry.items() if k != "kind"})
    assert not admitted(record, entry, scoped=True)
    assert admitted(record, {**entry, "kind": "effects"}, scoped=True)
    assert admitted(record, {k: v for k, v in entry.items() if k != "kind"}, scoped=True)
    assert not admitted({**record, "reviewer_exit": 1}, entry)
    assert not admitted({k: v for k, v in record.items() if k != "reviewer_model"}, entry)
    for invalid in ({"writer_vendor": "unknown"}, {"reviewer_vendor": "unknown"}, {"reviewer_vendor": "codex"}):
        assert not admitted({**record, **invalid}, entry)
    for bad in ("{not json", json.dumps([entry]), json.dumps({"exceptions": {}}),
                json.dumps({"exceptions": [entry, None]})):
        assert not admitted(record, bad), bad

    # Both the per-commit and whole-range checks must pass the judged base to approved.
    assert admitted(record, entry)
    monkeypatch.setattr(ti, "git", lambda *_: "commit\n")
    monkeypatch.setattr(ti, "commit_changes", lambda *_: changes)
    monkeypatch.setattr(ti, "range_changes", lambda *_: changes)
    assert ti.check_range("repo", base, "HEAD") == []
    assert len(ti.check_range("repo", "build-next", "HEAD")) == 1
    monkeypatch.setattr(ti, "commit_changes", lambda *_: {})
    assert ti.check_range("repo", base, "HEAD") == []
    assert len(ti.check_range("repo", "build-next", "HEAD")) == 1
