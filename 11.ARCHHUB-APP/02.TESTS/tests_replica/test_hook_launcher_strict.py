"""The native hook launcher never fails open (Codex security review of B9, findings 2, 3, 4 and 8).

Run as the agent runs it: the exe built from THIS tree's crate (its pinned toolchain), an installed layout in a temp
root, the call on stdin. Every failure is a canonical deny in the vendor's own format plus a Home health record:
- arguments: non-finite, out-of-range, duplicate or unknown options, and any panic;
- one deadline through pipe EOF: a grandchild still holding the answer pipe is a deny on time, and the whole process
  tree is gone when the launcher returns (Windows Job Object, kill on close);
- output: duplicate keys, extra fields in a deny, an answer past the 4 MiB cap; only the re-serialised canonical
  answer is ever printed;
- the release ships the launcher's sha256 (runtime/hooks/provenance.json) built with the pinned Rust toolchain.
"""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[2]
CRATE = APP / "03.TOOLS" / "tools" / "codex-hook-launcher"
PAYLOAD = {"session_id": "s1", "cwd": "", "hook_event_name": "PreToolUse", "tool_name": "Bash",
           "tool_use_id": "c1", "turn_id": "t1", "tool_input": {"command": "git status --short"}}
DENY = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                               "permissionDecisionReason": "held"}}


@pytest.fixture(scope="module")
def launcher_exe():
    """Built from this tree's crate, in the crate folder so its rust-toolchain.toml picks the compiler."""
    sys.path.insert(0, str(APP / "03.TOOLS"))
    from tools.pipeline.strict_check import _environment, node_parameter, rust_root
    env = _environment(owner=APP / "03.TOOLS")
    env["RUSTFLAGS"] = str(node_parameter("compiler_rustflags"))
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    cargo = Path(env.get("CARGO_HOME", str(rust_root(APP / "03.TOOLS") / "cargo"))) / "bin" / "cargo.exe"
    build = APP / ".cache" / "cargo-hook-launcher-strict"
    subprocess.run([str(cargo), "--offline", "build", "--locked", "--release", "--manifest-path", str(CRATE / "Cargo.toml"),
                    "--target-dir", str(build)], cwd=CRATE, env=env, check=True, timeout=900)
    return build / "release" / "codex_hook_launcher.exe"


def _install(tmp_path, child, launcher_exe):
    root = tmp_path / "ArchHub"
    (root / ".venv" / "Scripts").mkdir(parents=True)
    shutil.copyfile(sys.executable, root / ".venv" / "Scripts" / "python.exe")
    venv = Path(sys.executable).resolve().parents[1]
    if (venv / "pyvenv.cfg").is_file():
        shutil.copyfile(venv / "pyvenv.cfg", root / ".venv" / "pyvenv.cfg")
    (root / "nodelang").mkdir()
    (root / "nodelang" / "hook_decision.py").write_text(child, encoding="utf-8")
    (root / "runtime" / "hooks").mkdir(parents=True)
    shutil.copyfile(launcher_exe, root / "runtime" / "hooks" / "codex_hook_launcher.exe")
    return root / "runtime" / "hooks" / "codex_hook_launcher.exe"


def _run(exe, args=("--within", "30"), env=None):
    started = time.monotonic()
    done = subprocess.run([str(exe), *args], input=json.dumps(dict(PAYLOAD, cwd=str(Path.cwd()))).encode(),
                          capture_output=True, timeout=120, env={**os.environ, **(env or {})})
    assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
    return json.loads(done.stdout), time.monotonic() - started


def _launcher_denied(out):
    """The launcher's own canonical deny (Codex/Claude format): exactly the three fields, with cause and fix."""
    assert set(out) == {"hookSpecificOutput"}, out
    hook = out["hookSpecificOutput"]
    assert set(hook) == {"hookEventName", "permissionDecision", "permissionDecisionReason"}, out
    assert hook["hookEventName"] == "PreToolUse" and hook["permissionDecision"] == "deny", out
    assert hook["permissionDecisionReason"].startswith("ArchHub safety check failed: ") and "retry the call" in hook["permissionDecisionReason"]
    return hook["permissionDecisionReason"]


@pytest.mark.parametrize("args, cause", [
    (("--within", "inf"), "--within"), (("--within", "NaN"), "--within"), (("--within", "1e400"), "--within"),
    (("--within", "-1"), "--within"), (("--within", "0"), "--within"), (("--within", "100000"), "--within"),
    (("--within", "+30"), "--within"), (("--within",), "--within"),
    (("--within", "30", "--within", "30"), "twice"), (("--within", "30", "--bogus", "1"), "--bogus"),
    (("--within", "30", "stray"), "stray"), (("--within", "30", "--vendor", "cursor"), "cursor"),
    (("--after", "claude-code", "--within", "30", "--vendor", "codex"), "--vendor"),
    (("--after", "cursor", "--within", "30"), "cursor")])
def test_bad_arguments_are_a_deny_with_a_home_notice(tmp_path, launcher_exe, args, cause):
    from nodelang import hook_health
    exe = _install(tmp_path, "print('{}')", launcher_exe)
    reason = _launcher_denied(_run(exe, args)[0])
    assert cause in reason
    assert cause in hook_health.health()["cause"]


def test_codex_after_tool_answers_and_reaches_the_hook_only_with_a_pending_card(tmp_path, launcher_exe):
    """Codex has PostToolUse too, and there a deny blocks and replaces the tool result: `--after codex` answers {},
    starts no Python without this session's pending-card marker, and with one it reaches the hook decision."""
    from nodelang import hook_health
    sentinel = tmp_path / "started.txt"
    exe = _install(tmp_path, "open(%r, 'w').write('started'); print('{}')" % str(sentinel), launcher_exe)
    args = ("--after", "codex", "--within", "30")
    assert _run(exe, args)[0] == {} and not sentinel.exists()
    marker = Path(hook_health.marker(os.environ, "codex", PAYLOAD["session_id"]))
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("", encoding="utf-8")
    assert _run(exe, args)[0] == {} and sentinel.read_text() == "started"
    assert hook_health.health() is None   # an after-tool answer never records a failure


def test_a_panic_is_a_deny(tmp_path, launcher_exe):
    from nodelang import hook_health
    exe = _install(tmp_path, "print('{}')", launcher_exe)
    reason = _launcher_denied(_run(exe, env={"ARCHHUB_TEST_LAUNCHER_PANIC": "1"})[0])
    assert "the launcher failed" in reason and hook_health.health()


def test_a_call_that_never_arrives_is_a_deny_within_the_limit(tmp_path, launcher_exe):
    """The limit counts from the launch: a caller that never closes stdin gets the launcher's own deny, not silence."""
    exe = _install(tmp_path, "print('{}')", launcher_exe)
    child = subprocess.Popen([str(exe), "--within", "3"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    started = time.monotonic()
    out = child.stdout.readline()  # stdin stays open
    waited = time.monotonic() - started
    child.stdin.close()
    child.wait(timeout=30)
    assert "did not arrive in time" in _launcher_denied(json.loads(out))
    assert waited < 3, waited


_PID = ctypes.windll.kernel32 if os.name == "nt" else None


def _alive(pid):
    handle = _PID.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    _PID.GetExitCodeProcess(handle, ctypes.byref(code))
    _PID.CloseHandle(handle)
    return code.value == 259  # STILL_ACTIVE


@pytest.mark.parametrize("pipe, then", [("1", "print('{}', flush=True)"), ("subprocess.DEVNULL", "import time; time.sleep(30)")],
                         ids=["grandchild-holds-the-answer-pipe", "child-hangs-grandchild-detached"])
def test_one_deadline_through_pipe_eof_and_the_whole_tree_dies(tmp_path, launcher_exe, pipe, then):
    """No answer is complete before the pipe's EOF, and no process the decision started outlives the launcher."""
    pid_file = tmp_path / "grandchild.pid"
    grandchild = "import os, time; open(%r, 'w').write(str(os.getpid())); time.sleep(40)" % str(pid_file)
    child = ("import subprocess, sys\n"
             "g = subprocess.Popen([sys.executable, '-c', %r], stdout=%s)\n"
             "%s\n" % (grandchild, pipe, then))
    exe = _install(tmp_path, child, launcher_exe)
    out, took = _run(exe, ("--within", "3"))
    assert "gave no answer within 2 s" in _launcher_denied(out)
    assert took < 15, took
    deadline = time.monotonic() + 5
    while _alive(int(pid_file.read_text())) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _alive(int(pid_file.read_text())), "the grandchild outlived the launcher"


@pytest.mark.parametrize("answer, cause", [
    # a duplicate key: a last-wins reader would see allow
    ('{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", '
     '"permissionDecisionReason": "x", "permissionDecision": "allow"}}', "unrecognised answer"),
    # an extra field riding on a deny
    ('{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", '
     '"permissionDecisionReason": "x", "updatedInput": {"command": "rm -rf /"}}}', "unrecognised answer"),
    ('{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "n", "n": 01}}', "unrecognised answer"),
    ('{"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": "n"}}', "unrecognised answer"),
    # a recognised prefix, then more than the cap: no EOF inside the cap
    ("{}" + " " * (4 * 1024 * 1024 + 16), "larger than"),
], ids=["duplicate-key", "extra-field-on-deny", "bad-number", "wrong-event", "past-the-cap"])
def test_only_a_strict_answer_passes(tmp_path, launcher_exe, answer, cause):
    exe = _install(tmp_path, "import sys; sys.stdout.write(%r)" % answer, launcher_exe)
    assert cause in _launcher_denied(_run(exe)[0])


def test_a_deny_is_re_emitted_canonically(tmp_path, launcher_exe):
    exe = _install(tmp_path, "print(' ' + %r)" % json.dumps(DENY), launcher_exe)
    out, _ = _run(exe)
    assert out == DENY


def _claude(decision):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                   "permissionDecisionReason": decision + " reason"}}


@pytest.mark.parametrize("vendor, canonical, answer", [
    ("claude", "claude-code", {}), ("claude", "claude-code", _claude("allow")),
    ("claude", "claude-code", {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow"}}),
    ("claude", "claude-code", _claude("ask")), ("claude", "claude-code", _claude("deny")),
    ("claude", "claude-code", {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "note"}}),
    ("gemini", "gemini-cli", {}), ("gemini", "gemini-cli", {"decision": "allow"}),
    ("gemini", "gemini-cli", {"decision": "deny", "reason": "no"}), ("gemini", "gemini-cli", {"systemMessage": "note"}),
    ("codex", "codex", {}), ("codex", "codex", _claude("deny")),
])
def test_each_vendor_passes_its_own_answers_to_its_own_decision(tmp_path, launcher_exe, vendor, canonical, answer):
    child = "import json, sys; print(json.dumps(%r) if sys.argv[1:] == ['--vendor', %r] else 'wrong vendor')" % (answer, canonical)
    exe = _install(tmp_path, child, launcher_exe)
    assert _run(exe, ("--vendor", vendor, "--within", "30"))[0] == answer


def test_a_gemini_ask_goes_out_as_a_deny_naming_the_card(tmp_path, launcher_exe):
    """Gemini has no "ask" (its hooks reference: allow | deny | block): a held card must not reach it as unknown."""
    exe = _install(tmp_path, "print('{\"decision\": \"ask\", \"reason\": \"card c1\"}')", launcher_exe)
    assert _run(exe, ("--vendor", "gemini", "--within", "30"))[0] == {"decision": "deny", "reason": "card c1"}


def test_a_held_gemini_call_runs_once_after_his_approve_like_codex(tmp_path, launcher_exe):
    """End to end through the registered entry (launcher --vendor gemini) and this tree's real hook decision:
    held -> a deny naming the card -> his Approve in the app -> the identical retry passes once -> held again.
    D-085 rev 2 (B10 merge): a held call needs the running app, so B10's real server process runs from this tree's
    venv launcher (the one the hook trusts), and his Approve is Studio's answerApproval route (session and CSRF)."""
    import re
    from urllib.request import urlopen
    from nodelang import hook_decision
    from test_approval_end_to_end import _SERVER, _approve_in_studio, _wait
    root = tmp_path / "Tree"
    nodelang = APP / "01.APP" / "nodelang"
    shutil.copytree(nodelang, root / "nodelang", ignore=shutil.ignore_patterns("studio", "__pycache__", "assets", "samples"))
    shutil.copytree(nodelang.parent / "app", root / "app", ignore=shutil.ignore_patterns("__pycache__"))
    (root / ".venv" / "Scripts").mkdir(parents=True)
    shutil.copyfile(sys.executable, root / ".venv" / "Scripts" / "python.exe")
    shutil.copyfile(Path(sys.executable).with_name("pythonw.exe"), root / ".venv" / "Scripts" / "pythonw.exe")
    shutil.copyfile(Path(sys.executable).resolve().parents[1] / "pyvenv.cfg", root / ".venv" / "pyvenv.cfg")
    # the tree's venv sees this venv's packages (pywin32 for the broker pipe), as the installed venv has its own
    packages = root / ".venv" / "Lib" / "site-packages"
    packages.mkdir(parents=True)
    (packages / "archhub_test_packages.pth").write_text(
        "import site; site.addsitedir(%r)\n" % str(Path(sys.prefix) / "Lib" / "site-packages"), encoding="utf-8")
    (root / "runtime" / "hooks").mkdir(parents=True)
    exe = root / "runtime" / "hooks" / "codex_hook_launcher.exe"
    shutil.copyfile(launcher_exe, exe)
    state = tmp_path / "e2e-state"
    (state / "settings").mkdir(parents=True)
    env = dict(os.environ, ARCHHUB_TEST_STATE_DIR=str(state))
    settings = hook_decision._settings_dir(env)
    settings.mkdir(parents=True, exist_ok=True)
    (settings / "settings.json").write_text(json.dumps({hook_decision.RUN_MODE_KEY: "Ask me"}), encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    call = {"session_id": "gemini-s1", "cwd": str(outside), "hook_event_name": "BeforeTool", "tool_name": "write_file",
            "tool_input": {"file_path": str(outside / "a.txt"), "content": "hello"}}

    def gemini(event=call):
        done = subprocess.run([str(exe), "--vendor", "gemini", "--within", "30"], input=json.dumps(event).encode(),
                              capture_output=True, timeout=120, env=env)
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    def held(out):
        assert set(out) == {"decision", "reason"} and out["decision"] == "deny", out  # Gemini has no "ask"
        holds = json.loads(hook_decision._ask_path(env).read_text(encoding="utf-8"))["holds"]
        card = next(row for row in holds.values() if "(%s)" % row["id"] in out["reason"])
        assert card["status"] == "pending" and "Held for approval" in out["reason"]
        return card

    ready = tmp_path / "ready.json"
    server = subprocess.Popen([str(root / ".venv" / "Scripts" / "pythonw.exe"), "-B", "-c", _SERVER, str(nodelang.parent),
                               str(state), str(ready)], env=env, cwd=str(tmp_path))
    try:
        boot = _wait(ready)
        page = urlopen(boot["url"] + "/studio/studio.html?bootstrap=" + boot["bootstrap"], timeout=30).read().decode()
        studio = json.loads(re.search(r"window\.ARCHHUB_BOOT = (\{.*?\});", page).group(1))
        app = {"url": boot["url"], "token": studio["token"], "csrf": studio["csrf"], "env": env, "dir": tmp_path}
        card = held(gemini())
        assert held(gemini())["id"] == card["id"]                   # waiting: the same card, not a second one
        assert _approve_in_studio(app, card)["result"]["status"] == "approved"
        changed = dict(call, tool_input=dict(call["tool_input"], content="changed"))
        assert gemini(changed)["decision"] == "deny"                # a changed call is not the approved one
        assert gemini() == {}                                       # the identical retry runs
        again = held(gemini())                                      # once
        assert again["id"] != card["id"]
    finally:
        server.kill()
        server.wait(timeout=30)


@pytest.mark.parametrize("child", ["print('Traceback')", "import sys; sys.exit(1)",
                                   "print('{\"hookSpecificOutput\": {\"hookEventName\": \"PreToolUse\", \"permissionDecision\": \"maybe\", \"permissionDecisionReason\": \"x\"}}')",
                                   "print('{\"decision\": \"approve\", \"reason\": \"x\"}')"],
                         ids=["garbage", "crash", "unknown-claude-decision", "unknown-gemini-decision"])
@pytest.mark.parametrize("vendor, canonical", [("claude", "claude-code"), ("gemini", "gemini-cli"), ("codex", "codex")])
def test_a_failure_is_a_deny_in_that_vendors_own_shape_naming_it(tmp_path, launcher_exe, child, vendor, canonical):
    from nodelang import hook_health
    exe = _install(tmp_path, child, launcher_exe)
    out, _ = _run(exe, ("--vendor", vendor, "--within", "30"))
    if vendor == "gemini":
        assert set(out) == {"decision", "reason"} and out["decision"] == "deny", out
        reason = out["reason"]
        assert reason.startswith("ArchHub safety check failed: the hook decision exited ")
    else:
        reason = _launcher_denied(out)
    assert "Review channel repair" in reason
    assert hook_health.health()["vendor"] == canonical


def test_the_installed_source_manifest_lists_the_launcher_with_its_hash(tmp_path):
    """Setup verifies every row of source-manifest.tsv against the installed bytes (prune, quiet_update), so a swapped
    launcher no longer matches the inventory of the build that installed it."""
    import hashlib
    from nodelang import host_addin_retarget as inventory
    source = tmp_path / "selected"
    for name in (inventory.LEGACY_IDENTITY_FILE, "nodelang/data/baboom/persona.json", "app/__init__.py", "app/credential_lock.py",
                 "app/secrets_store.py", "bridges/rhino/archhub_mcp.py", "bridges/blender/archhub_mcp/__init__.py",
                 "bridges/sources/max_mcp/max_mcp_startup.py"):
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text("{}", encoding="utf-8")
    launcher = source / "runtime" / "hooks" / "codex_hook_launcher.exe"
    launcher.parent.mkdir(parents=True)
    launcher.write_bytes(b"MZ launcher bytes")
    (source / "runtime" / "hooks" / "provenance.json").write_text("{}", encoding="utf-8")
    manifest = tmp_path / "installed-source-manifest.tsv"
    inventory.write_manifest(source, tmp_path / "hosts", manifest)
    lines = manifest.read_text(encoding="utf-8").splitlines()
    assert lines[:2] == [inventory.HEADER, "path\tsha256"]
    expected = "runtime/hooks/codex_hook_launcher.exe\t" + hashlib.sha256(b"MZ launcher bytes").hexdigest()
    assert expected in lines
    rows = inventory.manifest_rows(manifest.read_bytes())   # Setup's own reader accepts the row
    assert rows["runtime/hooks/codex_hook_launcher.exe"] == hashlib.sha256(b"MZ launcher bytes").hexdigest()
    assert not any(name.startswith("runtime/") and name != "runtime/hooks/codex_hook_launcher.exe" for name in rows)
    assert not inventory.valid_row("runtime/node.exe", "0" * 64)  # only the launcher joins the inventory


def test_the_release_ships_the_launcher_hash_from_the_pinned_toolchain(tmp_path):
    from tools.pipeline import package_hook_launcher
    root = tmp_path / "selected"
    shutil.copytree(CRATE, root / "tools" / "codex-hook-launcher", ignore=shutil.ignore_patterns("target"))
    pin = (CRATE / "rust-toolchain.toml").read_text(encoding="utf-8")
    channel = pin.split('channel = "', 1)[1].split('"', 1)[0]
    assert channel.count(".") == 2 and channel.replace(".", "").isdigit(), pin  # an exact version, never "stable"
    provenance = package_hook_launcher.package(root, APP / "03.TOOLS", target=tmp_path / "target")
    shipped = json.loads((root / "runtime" / "hooks" / "provenance.json").read_text(encoding="utf-8"))
    assert shipped == provenance
    exe = root / "runtime" / "hooks" / "codex_hook_launcher.exe"
    import hashlib
    assert shipped["executable_sha256"] == hashlib.sha256(exe.read_bytes()).hexdigest()
    assert "tools/codex-hook-launcher/rust-toolchain.toml" in shipped["sources"]
    assert shipped["rustc"].startswith("rustc %s " % channel), shipped["rustc"]
