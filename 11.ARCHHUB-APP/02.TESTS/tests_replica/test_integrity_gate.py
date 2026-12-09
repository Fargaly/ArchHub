"""Brief rule 43: a commit that weakens a test while changing its code is refused without a cross-vendor
review; honest test additions pass; the release re-runs tests on the host and trusts only its own exit."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "03.TOOLS"))
from tools.pipeline import integrity_gate as ti  # noqa: E402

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
    (reviews / f"{key}.json").write_text(json.dumps({**record, "reviewer_vendor": "copilot"}))
    assert _staged(repo) == 0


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


def test_rerun_trusts_only_the_host_pytest_exit(tmp_path):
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
        {"digest": key, "verdict": "approve", "writer_vendor": "claude", "reviewer_vendor": "copilot"}))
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
    assert ti.review(str(repo), "claude", "copilot", runner=verdict("BLOCKING: none\nVERDICT: APPROVE"), commit="HEAD", base=base, effects=True) == 0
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
    legacy = {"digest": key, "verdict": "approve", "writer_vendor": "claude", "reviewer_vendor": "codex", "reviewer_exit": 0}
    for record in (legacy, {**legacy, "blocking": ["x"]}, {**legacy, "blocking": [], "reviewer_exit": 1}):
        (reviews / f"{key}.json").write_text(json.dumps(record))
        assert len(ti.vendor_holds(str(repo), base, "HEAD")) == 1, record
    (reviews / f"{key}.json").write_text(json.dumps({**legacy, "blocking": []}))
    assert ti.vendor_holds(str(repo), base, "HEAD") == []
    # --base without --commit would label a staged diff as a range: refused
    assert ti.review(str(repo), "claude", "codex", runner=lambda c, **k: None, base=base, effects=True) == 2
