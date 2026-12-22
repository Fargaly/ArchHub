"""Execute the real Core routes and shim pump with API doubles, never a live host."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time
from urllib import error as urlerror, request as urlrequest

import pytest

from nodelang import clean_revit_adapter as adapter, host_bridge_auth as auth

ROOT = Path(__file__).resolve().parents[2]
UNC = r"\\fixture-server\models\A project\model.rvt"
_FIXTURE_CALL = adapter._call


def _build_fixture(tmp_path_factory, no_version=False, legacy=False, core_source=None):
    output = tmp_path_factory.mktemp("revit-open-build")
    dotnet = Path(shutil.which("dotnet"))
    installed = subprocess.run([str(dotnet), "--list-sdks"], capture_output=True, text=True, check=True)
    version, sdk_root = installed.stdout.splitlines()[-1].split(" [", 1)
    csc = Path(sdk_root.rstrip("]")) / version / "Roslyn/bincore/csc.dll"
    packs = dotnet.parent / "packs/Microsoft.NETCore.App.Ref"
    reference_packs = sorted(packs.glob("10.*"))
    assert reference_packs
    references = sorted((reference_packs[-1] / "ref/net10.0").glob("*.dll"))
    assert csc.is_file() and references
    core = Path(core_source or os.environ.get("REVITOPEN_BASE_SOURCE", ROOT / "01.APP/bridges/sources/revit_mcp_core/RevitMCPCore.cs"))
    assembly = output / "RevitOpenFixture.dll"
    command = [str(dotnet), str(csc), "/nologo", "/noconfig", "/nostdlib+", "/target:exe",
               "/langversion:latest", "/out:" + str(assembly)]
    if no_version:
        command += ["/define:REVIT_NO_VERSION_API"]
    if not legacy:
        command += ["/define:REVIT2022_OR_GREATER"]
    command += ["/r:" + str(path) for path in references]
    command += [str(core), str(ROOT / "01.APP/bridges/sources/revit_mcp/RevitEventHandler.cs"),
                str(ROOT / "01.APP/bridges/sources/shared/BridgeAuth.cs"), str(ROOT / "01.APP/bridges/sources/shared/ReviewedCore.cs")]
    command += [str(ROOT / "01.APP/bridges/sources/revit_mcp/RevitMCPApp.cs"),
                str(ROOT / "01.APP/bridges/sources/shared/CoreLoader.cs")]
    command += [str(path) for path in (ROOT / "02.TESTS/tests_replica/revit_open_fixture").glob("*.cs")]
    built = subprocess.run(command, capture_output=True, text=True, timeout=300)
    assert built.returncode == 0, built.stdout + built.stderr
    runtimes = subprocess.run([str(dotnet), "--list-runtimes"], capture_output=True, text=True, check=True)
    runtime = next(row.split()[1] for row in runtimes.stdout.splitlines()
                   if row.startswith("Microsoft.NETCore.App 10."))
    (output / "RevitOpenFixture.runtimeconfig.json").write_text(json.dumps({"runtimeOptions": {
        "tfm": "net10.0", "framework": {"name": "Microsoft.NETCore.App", "version": runtime}}}), encoding="utf-8")
    return [str(dotnet), str(assembly)]


@pytest.fixture(scope="module")
def fixture_exe(tmp_path_factory):
    return _build_fixture(tmp_path_factory)


@pytest.fixture(scope="module")
def older_core_fixture_exe(tmp_path_factory):
    # Immutable pre-/exec-binding Core: compile its real router, not a mock of unknown-route.
    source = subprocess.run(["git", "show",
        "940de952f78b1587dd555fec2c8fe5cd02915bcf:11.ARCHHUB-APP/01.APP/bridges/sources/revit_mcp_core/RevitMCPCore.cs"],
        cwd=ROOT, capture_output=True, text=True, check=True).stdout
    core = tmp_path_factory.mktemp("older-revit-core") / "RevitMCPCore.cs"
    core.write_text(source, encoding="utf-8")
    return _build_fixture(tmp_path_factory, core_source=core)


@pytest.mark.parametrize("code", ["delete", "save-catch"])
def test_older_core_exec_binding_never_executes(older_core_fixture_exe, code):
    result = run(older_core_fixture_exe, "/exec-binding", {"code": code}, active=True)
    assert result["answer"]["status"] == "error", result
    assert "Unknown route" in result["answer"]["error"], result
    assert result["Calls"] == result["Starts"] == result["group_starts"] == 0
    assert result["gone"] == result["saves"] == 0


@pytest.fixture(scope="module")
def no_version_fixture_exe(tmp_path_factory):
    return _build_fixture(tmp_path_factory, no_version=True)


@pytest.fixture(scope="module")
def legacy_fixture_exe(tmp_path_factory):
    return _build_fixture(tmp_path_factory, legacy=True)


CLOUD = {"project_guid": "11111111-2222-3333-4444-555555555555",
         "model_guid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "region": "EMEA"}


def test_cloud_open_uses_guid_model_path_and_explicit_conflict_callback(fixture_exe):
    result = run(fixture_exe, body=CLOUD)
    assert result["answer"]["status"] == "ok", result
    assert result["cloud_path"] == CLOUD
    assert result["cloud_answers"] == ["KeepLocalChanges", "Cancel", "Cancel", "Cancel", "Cancel"]
    assert result["cloud_opens"] == result["Opens"] == 1 and result["Starts"] == 0


@pytest.mark.parametrize("body", [{**CLOUD, "model_guid": "bad"}, {**CLOUD, "region": ""},
    {"project_guid": CLOUD["project_guid"]}, {**CLOUD, "path": UNC}])
def test_invalid_or_ambiguous_cloud_open_never_calls_revit(fixture_exe, body):
    result = run(fixture_exe, body=body)
    assert result["answer"]["status"] == "error" and result["Opens"] == 0


def test_older_revit_refuses_cloud_open_but_keeps_visible_paths(legacy_fixture_exe):
    result = run(legacy_fixture_exe, body=CLOUD)
    assert result["answer"]["status"] == "error" and "2022" in result["answer"]["error"]
    assert result["Opens"] == 0
    assert run(legacy_fixture_exe)["answer"]["status"] == "ok"


@pytest.mark.parametrize("keep,dialog,answer", [
    (True, "TaskDialog_Unsubmitted_Changes", 1001),
    (False, "TaskDialog_Unsubmitted_Changes", None),
    (False, "TaskDialog_Other", None),
    (True, "TaskDialog_Other", None),
])
def test_cloud_unsubmitted_dialog_is_explicit_scoped_and_data_preserving(fixture_exe, keep, dialog, answer):
    body = {**CLOUD, **({"unsubmitted_changes": "keep"} if keep else {})}
    result = run(fixture_exe, body=body, open_dialog=dialog)
    assert result["open_dialog_answer"] == answer, result
    assert result["answer"]["status"] == ("ok" if answer == 1001 else "error")
    assert result["Opens"] == (1 if answer == 1001 else 0)
    assert result["modal_dialogs"] == (0 if answer == 1001 else 1)
    assert result["effect_handlers"] == 0


@pytest.mark.parametrize("dialog", ["TaskDialog_Unsubmitted_Changes", "TaskDialog_Other"])
def test_local_open_leaves_dialogs_untouched(fixture_exe, dialog):
    result = run(fixture_exe, open_dialog=dialog)
    assert result["open_dialog_answer"] is None, result
    assert result["modal_dialogs"] == 1
    assert result["effect_handlers"] == 0


@pytest.mark.parametrize("body", [{**CLOUD, "unsubmitted_changes": "discard"},
    {"path": UNC, "unsubmitted_changes": "keep"}])
def test_cloud_keep_option_cannot_discard_or_apply_to_path_open(fixture_exe, body):
    result = run(fixture_exe, body=body)
    assert result["answer"]["status"] == "error" and result["Opens"] == 0


def run(fixture_exe, route="/open", body=None, **state):
    result = subprocess.run(fixture_exe, input=json.dumps(
        {"route": route, "body": {"path": UNC, "activate": True} if body is None else body, **state}),
        capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize("path", [UNC, r"C:\fixture\a model.rvt", r"\\fixture-server\a b\العربية.rvt"])
@pytest.mark.parametrize("active", [False, True])
def test_open_preserves_path_and_runs_on_external_event_without_transaction(fixture_exe, path, active):
    result = run(fixture_exe, body={"path": path, "activate": True}, active=active)
    assert result["answer"] == {"status": "ok", "title": "Fixture", "path": path,
                                "active_view": "Default", "error": None}
    assert result["LastPath"] == path
    assert result["Opens"] == 1 and result["Starts"] == result["Calls"] == 0
    if path.startswith("\\\\"):
        assert result["LastPath"].startswith("\\\\") and not result["LastPath"].startswith("C:")


@pytest.mark.parametrize("body,method", [({}, "POST"), ({"path": " "}, "POST"),
    ({"path": UNC, "activate": False}, "POST"), ({"path": UNC, "activate": "true"}, "POST"),
    ({"path": 3}, "POST"), ({"path": UNC}, "GET")])
def test_bad_open_is_refused_before_any_api_call(fixture_exe, body, method):
    result = run(fixture_exe, body=body, method=method)
    assert result["answer"]["status"] == "error" and result["answer"]["error"]
    assert result["Opens"] == result["Starts"] == 0 and result["LastPath"] is None


@pytest.mark.parametrize("view,ok", [("Plan", True), ("Missing", False), ("Template", False),
                                     ("Duplicate", False), ("Invalid", False)])
def test_view_activation_reports_opened_document_even_if_view_refused(fixture_exe, view, ok):
    result = run(fixture_exe, body={"path": UNC, "view": view})
    answer = result["answer"]
    assert answer["status"] == ("ok" if ok else "error")
    assert answer["path"] == UNC and answer["title"] == "Fixture" and result["Opens"] == 1
    assert answer["active_view"] == ("Plan" if ok else "Default")
    assert (answer["error"] is None) == ok and result["Starts"] == 0


@pytest.mark.parametrize("state", [{"fail_open": True}, {"active": True, "modifiable": True}])
def test_open_failure_is_structured_and_does_not_write(fixture_exe, state):
    result = run(fixture_exe, **state)
    assert result["answer"]["status"] == "error" and result["answer"]["title"] is None
    assert result["answer"]["error"] and result["Opens"] == result["Starts"] == 0


@pytest.mark.parametrize("transaction,starts", [(False, 0), (True, 1)])
def test_exec_explicit_app_mode_keeps_model_transaction_default(fixture_exe, transaction, starts):
    result = run(fixture_exe, "/exec", {"code": "probe", "transaction": transaction}, active=True)
    assert result["answer"]["status"] == "ok" and result["Calls"] == 1
    assert result["Starts"] == result["Commits"] == starts
    assert result["answer"]["result"] == {"doc_null": False, "uidoc_null": False,
                                            "modifiable": bool(starts)}


@pytest.mark.parametrize("transaction", [True, False])
def test_exec_without_a_model_never_runs_user_code(fixture_exe, transaction):
    # Broker review R1: no-document exec would hand arbitrary C# the full UIApplication
    # (create/save documents). Opening a first model is the /open route's job.
    result = run(fixture_exe, "/exec", {"code": "probe", "transaction": transaction}, active=False)
    assert result["answer"]["status"] == "error" and "No active document" in result["answer"]["error"]
    assert result["Calls"] == result["Starts"] == result["Opens"] == 0


@pytest.mark.parametrize("active", [True])
def test_app_script_can_switch_documents(fixture_exe, active):
    result = run(fixture_exe, "/exec", {"code": "open", "transaction": False}, active=active)
    assert result["answer"]["status"] == "ok" and result["Opens"] == 1 and result["Starts"] == 0


@pytest.mark.parametrize("code", ["throw", "fail"])
def test_model_script_failure_rolls_back(fixture_exe, code):
    result = run(fixture_exe, "/exec", {"code": code}, active=True)
    assert result["answer"]["status"] == "error" and result["Rollbacks"] == 1 and result["Commits"] == 0


def test_transaction_start_failure_does_not_execute_script(fixture_exe):
    result = run(fixture_exe, "/exec", {"code": "probe"}, active=True, fail_start=True)
    assert result["answer"]["status"] == "error" and result["Calls"] == 0


def test_real_core_http_auth_admits_signed_open_and_refuses_unsigned_browser_and_replay(fixture_exe, monkeypatch):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    process = subprocess.Popen([*fixture_exe, str(port)], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True)
    try:
        assert process.stdout.readline().strip() == "READY"
        url = "http://localhost:%d/open" % port
        body = json.dumps({"path": UNC, "activate": True}).encode()
        secret = "revit-open-fixture-only-not-a-credential"
        headers = auth.signed_headers("POST", url, body, secret=secret)

        def request(held_headers):
            req = urlrequest.Request(url, data=body, headers=held_headers)
            try:
                with urlrequest.urlopen(req, timeout=10) as response:
                    return response.status, json.load(response)
            except urlerror.HTTPError as error:
                return error.code, json.load(error)

        assert request({})[0] == 401
        assert request({**headers, "Origin": "http://fixture.invalid"})[0] == 403
        status, answer = request(headers)
        assert status == 200 and answer["status"] == "ok" and answer["path"] == UNC
        assert request(headers)[0] == 401
        monkeypatch.setattr(auth, "ensure_secret", lambda: secret)
        monkeypatch.setattr(adapter, "_call", _FIXTURE_CALL)
        monkeypatch.setattr(adapter, "broker_sessions", lambda _: [{"port": port, "document": None}])
        answer = adapter.broker_call("revit", "/open", {"path": UNC, "activate": True})
        assert answer["ok"] and answer["document"] == "Fixture" and answer["path"] == UNC
    finally:
        process.stdin.close()
        process.wait(timeout=10)


@pytest.mark.parametrize("status", ["RolledBack", "Pending"])
def test_commit_that_revit_did_not_complete_is_reported_as_failure(fixture_exe, status):
    # Broker review R2: Commit can return RolledBack/Pending without throwing; never report ok.
    result = run(fixture_exe, "/exec", {"code": "probe"}, active=True, commit_status=status)
    assert result["answer"]["status"] == "error" and status in result["answer"]["error"]
    assert result["Calls"] == 1 and result["Commits"] == 1


def test_transaction_that_did_not_start_never_runs_the_script(fixture_exe):
    result = run(fixture_exe, "/exec", {"code": "probe"}, active=True, start_status="RolledBack")
    assert result["answer"]["status"] == "error" and "did not start" in result["answer"]["error"]
    assert result["Calls"] == result["Starts"] == result["Commits"] == 0


@pytest.mark.parametrize("code", ["throw", "fail"])
@pytest.mark.parametrize("state,expected", [({"rollback_status": "Pending"}, "rollback did not complete (Pending)"),
                                            ({"fail_rollback": True}, "rollback failed: fixture rollback refused")])
def test_incomplete_or_failed_rollback_is_reported_with_the_original_error(fixture_exe, code, state, expected):
    # Broker review R3: RollBack can return Pending without throwing; never discard it.
    result = run(fixture_exe, "/exec", {"code": code}, active=True, **state)
    assert result["answer"]["status"] == "error" and expected in result["answer"]["error"]
    assert result["Rollbacks"] == 1 and result["Commits"] == 0


def test_pending_commit_is_reported_as_unresolved_not_as_unmodified(fixture_exe):
    result = run(fixture_exe, "/exec", {"code": "probe"}, active=True, commit_status="Pending")
    assert "unresolved" in result["answer"]["error"] and "not modified" not in result["answer"]["error"]


def test_watchdog_cancels_unstarted_work_and_unknown_dialogs_stay_open(fixture_exe):
    result = subprocess.run([*fixture_exe, 'stall'], capture_output=True, text=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
    seen = json.loads(result.stdout)
    assert seen['known'] is None and seen['unknown'] is None
    assert seen['calls'] == 0 and seen['pending'] is False
    assert seen['timeout']['execution_state'] == 'not_started' and seen['timeout']['retry_safe'] is True
    assert seen['running']['execution_state'] == 'running' and seen['running']['retry_safe'] is False
    assert 'Unknown add-in "dialog"' in seen['running']['error']


@pytest.mark.parametrize("extension", ["rte", "rft", "RTE", "RFT"])
def test_open_refuses_templates_before_any_revit_api(fixture_exe, extension):
    result = run(fixture_exe, body={"path": "C:\\fixture\\model." + extension})
    assert result["answer"]["status"] == "error" and "templates" in result["answer"]["error"]
    assert result["Opens"] == result["Starts"] == result["Calls"] == 0
    assert result["LastPath"] is None


@pytest.mark.parametrize("method", ["OpenDocumentFile", "OpenAndActivateDocument"])
@pytest.mark.parametrize("extension", ["rte", "rft", "RTE", "RFT"])
@pytest.mark.parametrize("transaction", [False, True])
def test_exec_refuses_template_opening_before_compile_or_transaction(fixture_exe, method, extension, transaction):
    code = 'var path = @"C:\\fixture\\model.' + extension + '"; ctx.UIApp.' + method + '(path);'
    result = run(fixture_exe, "/exec", {"code": code, "transaction": transaction}, active=True)
    assert result["answer"]["status"] == "error" and "templates" in result["answer"]["error"]
    assert result["Calls"] == result["Starts"] == result["Opens"] == 0


def test_only_running_broker_work_can_cancel_known_dialogs(fixture_exe):
    result = subprocess.run([*fixture_exe, "dialogs"], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout) == {"queued": None, "running": 2, "unknown": None,
                                       "completed": None, "active": True, "finished": False, "pending": False}


@pytest.mark.parametrize("extension", ["rte", "rft", "RTE", "RFT"])
@pytest.mark.parametrize("code", ["external-file", "external-activate", "external-file-catch", "external-activate-catch"])
def test_exec_cancels_runtime_template_paths_even_if_script_catches(fixture_exe, extension, code):
    result = run(fixture_exe, "/exec", {"code": code, "transaction": False},
                 active=True, external_path="C:/fixture/computed." + extension)
    assert result["answer"]["status"] == "error" and "templates" in result["answer"]["error"]
    assert result["Calls"] == 1 and result["Opens"] == result["file_opens"] == 0
    assert result["opening_handlers"] == 0


@pytest.mark.parametrize("code", ["external-file", "external-activate", "throw", "fail"])
def test_exec_runtime_guard_detaches_on_success_or_failure(fixture_exe, code):
    result = run(fixture_exe, "/exec", {"code": code, "transaction": False},
                 active=True, external_path="C:/fixture/model.rvt")
    # A model opened mid-run (OpenDocumentFile raises DocumentOpened) holds the run (Codex 712a6a8b959c).
    assert result["answer"]["status"] == ("error" if code in ("throw", "fail") else "held" if code == "external-file" else "ok")
    assert result["opening_handlers"] == 0
    if code.startswith("external-"):
        assert result["Opens"] + result["file_opens"] == 1


# B11: every /exec is judged by what it DID; protection is on by default, only an exact approval receipt lifts it.
def _receipt(code, deleted=0, attempted=(), title="Fixture", version="v1"):
    import hashlib
    return {"code_sha256": hashlib.sha256(code.encode("utf-8")).hexdigest(), "deleted_count": deleted,
            "attempted": list(attempted), "document": {"path": "", "title": title, "version": version}}


@pytest.mark.parametrize("transaction", [True, False])
@pytest.mark.parametrize("flag", [None, False, 0])  # absent, or a caller trying to switch protection off
def test_a_run_that_deletes_is_rolled_back_into_one_held_result(fixture_exe, transaction, flag):
    body = {"code": "delete", "transaction": transaction, **({} if flag is None else {"hold_effects": flag})}
    result = run(fixture_exe, "/exec", body, active=True)
    answer = result["answer"]
    assert answer["status"] == "held" and answer["held"] == "risky-action", answer
    assert answer["deleted_count"] == 3 and answer["attempted"] == [] and answer["rolled_back"] is True
    assert answer["categories"] == [{"name": "Walls", "count": 2}, {"name": "Doors", "count": 1}]
    assert answer["code_sha256"] == _receipt("delete")["code_sha256"]
    document = dict(answer["document"])
    assert document.pop("incarnation") and document == {"path": "", "title": "Fixture", "version": "v1#0"}
    assert result["group_starts"] == result["group_rollbacks"] == 1 and result["group_assimilates"] == 0
    assert result["gone"] == 0 and result["effect_handlers"] == 0 and result["open_groups"] == 0


def test_a_plain_edit_commits_with_no_hold(fixture_exe):
    result = run(fixture_exe, "/exec", {"code": "probe"}, active=True)
    assert result["answer"]["status"] == "ok" and "held" not in result["answer"]
    assert result["Commits"] == 1 and result["group_assimilates"] == 1 and result["group_rollbacks"] == 0
    assert result["effect_handlers"] == 0


@pytest.mark.parametrize("kind", ["save", "save-as", "sync", "close"])
@pytest.mark.parametrize("caught", [False, True])
def test_the_scripts_own_save_is_refused_and_held_his_own_save_after_goes_through(fixture_exe, kind, caught):
    """Revit refuses a save while the run's group is open; the refusal is attributed to the script's call site."""
    count = {"save": "saves", "save-as": "saves_as", "sync": "syncs", "close": "closes"}[kind]
    code = kind + ("-catch" if caught else "")
    inside = run(fixture_exe, "/exec", {"code": code}, active=True)
    assert inside["answer"]["status"] == "held" and inside["answer"]["attempted"] == [kind], inside["answer"]
    assert inside["answer"]["deleted_count"] == 0 and inside[count] == 0
    assert inside["group_rollbacks"] == 1 and inside["effect_handlers"] == 0 and inside["open_groups"] == 0
    after = run(fixture_exe, "/exec", {"code": code}, active=True, his_after=[kind])
    assert after["answer"]["status"] == "held" and after[count] == 1  # his own, after the run: never cancelled


@pytest.mark.parametrize("kind", ["save", "close"])
def test_the_scripts_save_of_a_model_it_opened_is_cancelled_at_its_call_site(fixture_exe, kind):
    result = run(fixture_exe, "/exec", {"code": kind + "-new", "transaction": False}, active=True)
    assert result["answer"]["status"] == "held" and result["answer"]["attempted"] == ["open a model", kind], result["answer"]
    assert result["opened_saves"] == 0


@pytest.mark.parametrize("kind", ["save", "close"])
def test_a_save_that_is_not_the_scripts_own_call_is_never_cancelled(fixture_exe, kind):
    """His action admitted through a nested message pump during the run: not the script's call site."""
    result = run(fixture_exe, "/exec", {"code": kind + "-pump", "transaction": False}, active=True)
    assert result["opened_saves"] == 1, result["answer"]  # his own save or close went through, never cancelled
    assert result["answer"]["status"] == "held" and result["answer"]["attempted"] == ["open a model"]  # opened mid-run


def test_a_delete_in_another_open_model_is_rolled_back_too(fixture_exe):
    result = run(fixture_exe, "/exec", {"code": "delete-other", "transaction": False}, active=True, second_doc=True)
    answer = result["answer"]
    assert answer["status"] == "held" and answer["deleted_count"] == 1 and answer["other_documents"] == ["Other"], answer
    assert result["other_gone"] == 0 and result["group_starts"] == result["group_rollbacks"] == 2


@pytest.mark.parametrize("transaction", [True, False])
def test_a_delete_warning_is_answered_with_rollback_never_a_dialog(fixture_exe, transaction):
    """Founder binding: a suppressed warning is always Cancel/rollback, never OK or Revit's default button."""
    result = run(fixture_exe, "/exec", {"code": "delete-warning", "transaction": transaction}, active=True)
    answer = result["answer"]
    assert answer["status"] == "held" and answer["failures"] == ["Elements will be deleted."], answer
    assert result["gone"] == 0 and result["modal_dialogs"] == 0 and result["effect_handlers"] == 0


def test_an_unknown_dialog_is_cancelled_and_held(fixture_exe):
    result = run(fixture_exe, "/exec", {"code": "dialog"}, active=True)
    assert result["answer"]["status"] == "held" and result["answer"]["dialogs"] == ["Dialog_Revit_Unknown"]
    assert result["modal_dialogs"] == 0 and result["effect_handlers"] == 0


@pytest.mark.parametrize("code", ["UIApp.PostCommand(id);", "UIApp.Idling += (s, e) => Doc.Delete(ids);",
                                  "ExternalEvent.Create(handler).Raise();"])
def test_calls_that_run_after_the_window_are_held_before_the_script_runs(fixture_exe, code):
    result = run(fixture_exe, "/exec", {"code": code}, active=True)
    assert result["answer"]["status"] == "held" and result["answer"]["attempted"] == ["deferred call"]
    assert result["Calls"] == 0 and result["group_starts"] == 0


def test_a_second_run_while_one_is_active_is_refused(fixture_exe):
    result = run(fixture_exe, "/exec", {"code": "delete"}, active=True, busy=True)
    assert result["answer"]["status"] == "error" and "still active" in result["answer"]["error"]
    assert result["Calls"] == 0 and result["group_starts"] == 0


def test_a_run_the_watchdog_abandoned_is_held_unverified_and_rolled_back_when_it_returns(fixture_exe):
    result = run(fixture_exe, "/exec", {"code": "delete"}, active=True, stall=True)
    assert result["answer"]["status"] == "held" and result["answer"]["unverified"] is True
    assert result["answer"]["abandoned"] is True and result["answer"]["rolled_back"] is False
    assert result["late"]["status"] == "held" and result["gone"] == 0 and result["group_rollbacks"] == 1


@pytest.mark.parametrize("code,transaction", [("probe", True), ("delete", False)])
def test_a_commit_with_no_change_signal_is_rolled_back_and_held_as_unverified(fixture_exe, code, transaction):
    """No DocumentChanged after a commit is not "no effect": fail closed into one card."""
    result = run(fixture_exe, "/exec", {"code": code, "transaction": transaction}, active=True, silent_commit=True)
    answer = result["answer"]
    assert answer["status"] == "held" and answer["unverified"] is True and answer["deleted_count"] == 0, answer
    assert result["group_rollbacks"] == 1 and result["group_assimilates"] == 0 and result["effect_handlers"] == 0


def test_an_app_level_run_that_changes_nothing_is_kept(fixture_exe):
    result = run(fixture_exe, "/exec", {"code": "probe", "transaction": False}, active=True)
    assert result["answer"]["status"] == "ok" and result["group_assimilates"] == 1


@pytest.mark.parametrize("dirty_active,second_doc,dirty_second", [
    (True, False, False), (False, True, True), (True, True, True)])
def test_read_preserves_preexisting_unsaved_edits(fixture_exe, dirty_active, second_doc, dirty_second):
    result = run(fixture_exe, "/exec", {"code": "probe", "transaction": False}, active=True,
                 dirty_active=dirty_active, second_doc=second_doc, dirty_second=dirty_second)
    assert result["answer"]["status"] == "ok", result
    assert result["Calls"] == 1 and result["group_rollbacks"] == 0, result
    assert result["group_assimilates"] == (2 if second_doc else 1), result
    assert result["modified"] is dirty_active and result["other_modified"] is dirty_second, result
    assert result["effect_handlers"] == result["open_groups"] == 0, result


@pytest.mark.parametrize("dirty_active", [False, True])
def test_newly_dirty_second_model_without_change_event_is_held(fixture_exe, dirty_active):
    result = run(fixture_exe, "/exec", {"code": "delete-other", "transaction": False}, active=True,
                 dirty_active=dirty_active, second_doc=True, silent_commit=True)
    assert result["answer"]["status"] == "held" and result["answer"]["unverified"] is True, result
    assert result["Calls"] == 1 and result["group_rollbacks"] == 2, result
    assert result["other_gone"] == result["group_assimilates"] == 0, result
    assert result["effect_handlers"] == result["open_groups"] == 0, result


@pytest.mark.parametrize("transaction", [False, True])
@pytest.mark.parametrize("second_doc", [False, True])
def test_approved_pdf_with_preexisting_unsaved_edits_runs_once_or_stays_held(
        fixture_exe, transaction, second_doc):
    result = run(fixture_exe, "/exec", {"code": "pdf-export", "transaction": transaction},
                 active=True, dirty_active=True, second_doc=second_doc, dirty_second=second_doc,
                 upfront=True, silent_commit=True, approve={"again": True})
    assert result["first"]["status"] == "ok", result
    # A dirty second model plus a wrapper commit and no event cannot prove no hidden edits.
    held = transaction and second_doc
    assert result["answer"]["status"] == ("held" if held else "ok"), result
    if held:
        assert result["answer"]["unverified"] is True and result["group_rollbacks"] == 2, result
    else:
        assert result["group_rollbacks"] == 0, result
    assert result["Calls"] == result["pdf_exports"] == 1 and result["third"]["status"] == "held", result
    assert result["modified"] is True and result["other_modified"] is second_doc, result
    assert result["saves"] == 0 and result["effect_handlers"] == result["open_groups"] == 0, result


# Approvals run the held run and the approved run in ONE bridge process (as in Revit, where the core stays loaded):
# the receipt carries the card's approval id and each model's incarnation, which only that process knows.
def approved(fixture_exe, code, transaction=True, between=(), receipt=None, again=False, forged=None, **state):
    result = run(fixture_exe, "/exec", {"code": code, "transaction": transaction}, active=True,
                 approve={"between": list(between), "receipt": receipt or {}, "again": again,
                          **({"forged": forged} if forged else {})}, **state)
    assert result["first"]["status"] == "held", result["first"]  # a card is only made for a run the bridge held
    return result


@pytest.mark.parametrize("path", [r"C:\fixture\local.rvt",
    "cloud://EMEA/11111111-2222-3333-4444-555555555555/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"])
@pytest.mark.parametrize("code,transaction,saves", [("save-catch", True, 1), ("delete-save", True, 1),
    ("probe", True, 0), ("probe", False, 0)])
def test_upfront_script_receipt_runs_once_without_second_hold(fixture_exe, path, code, transaction, saves):
    result = run(fixture_exe, "/exec", {"code": code, "transaction": transaction}, active=True,
                 model_path=path, upfront=True, approve={"again": True})
    assert result["first"]["status"] == "ok", result
    assert result["answer"]["status"] == "ok", result
    assert result["Calls"] == 1 and result["saves"] == saves, result
    assert result["third"]["status"] == "held", result
    assert result["effect_handlers"] == result["open_groups"] == 0


@pytest.mark.parametrize("between,receipt", [(["reload"], {}), (["saves_a"], {}),
    ([], {"code_sha256": "different"}), ([], {"document": {"path": "other"}}),
    ([], {"document": {"incarnation": "reopened"}}), ([], {"transaction": False})])
def test_upfront_script_binding_changes_refuse_before_execution(fixture_exe, between, receipt):
    result = run(fixture_exe, "/exec", {"code": "save-catch"}, active=True, upfront=True,
                 approve={"between": between, "receipt": receipt})
    assert result["first"]["status"] == "ok", result
    assert_nothing_kept(result)
    assert result["Calls"] == 0


@pytest.mark.parametrize("code,transaction", [("unhide", True), ("pdf-export", False)])
def test_upfront_unhide_and_pdf_export_do_not_hold_again(fixture_exe, code, transaction):
    result = run(fixture_exe, "/exec", {"code": code, "transaction": transaction}, active=True,
                 upfront=True, approve={"again": True})
    assert result["first"]["status"] == result["answer"]["status"] == "ok", result
    assert result["Calls"] == 1 and result["saves"] == 0
    assert result["unhides"] == (1 if code == "unhide" else 0)
    assert result["pdf_exports"] == (1 if code == "pdf-export" else 0)
    assert result["third"]["status"] == "held"


@pytest.mark.parametrize("code", ["unhide", "pdf-export"])
def test_upfront_script_receipt_covers_missing_change_event(fixture_exe, code):
    result = run(fixture_exe, "/exec", {"code": code}, active=True, upfront=True,
                 silent_commit=True, approve={"again": True})
    assert result["first"]["status"] == result["answer"]["status"] == "ok", result
    assert result["Calls"] == 1 and result["third"]["status"] == "held"


@pytest.mark.parametrize("path", ["C:/fixture/local.rvt",
    "cloud://EMEA/11111111-2222-3333-4444-555555555555/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"])
@pytest.mark.parametrize("code", ["delete", "delete-other"])
@pytest.mark.parametrize("transaction", [True, False])
def test_multi_model_silent_commit_is_rolled_back(fixture_exe, path, code, transaction):
    result = run(fixture_exe, "/exec", {"code": code, "transaction": transaction}, active=True, second_doc=True, model_path=path,
                 upfront=True, silent_commit=True, approve={})
    assert_nothing_kept(result)
    assert result["Calls"] == 1 and result["group_rollbacks"] == 2


@pytest.mark.parametrize("transaction", [True, False])
@pytest.mark.parametrize("code", ["pdf-export", "image-export"])
@pytest.mark.parametrize("path", ["C:/fixture/local.rvt",
    "cloud://EMEA/11111111-2222-3333-4444-555555555555/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"])
def test_multi_model_export_without_committed_change_runs_once(fixture_exe, transaction, code, path):
    result = run(fixture_exe, "/exec", {"code": code, "transaction": transaction},
                 active=True, second_doc=True, model_path=path, upfront=True, silent_commit=True, approve={"again": True})
    assert result["answer"]["status"] == "ok", result
    assert result["Calls"] == result["pdf_exports"] + result["image_exports"] == 1 and result["third"]["status"] == "held"


@pytest.mark.parametrize("path", ["C:/fixture/local.rvt",
    "cloud://EMEA/11111111-2222-3333-4444-555555555555/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"])
@pytest.mark.parametrize("between", [None, "reload", "switch", "reopen"])
@pytest.mark.parametrize("two_processes", [False, True])
def test_upfront_script_real_broker_receipt_reaches_core_once(fixture_exe, monkeypatch, tmp_path, path, between, two_processes):
    from nodelang import host_brokers as brokers, hook_decision as hooks
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    state = tmp_path / "model.json"
    process = subprocess.Popen([*fixture_exe, str(port), str(state), path], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True)
    other = None
    sessions = [{"port": port, "pid": 1}]
    sent, routes = [], []
    def transport(port, route, body, timeout):
        sent.append(body)
        routes.append(route)
        return _FIXTURE_CALL(port, route, body, timeout=timeout)
    monkeypatch.setattr(auth, "ensure_secret", lambda: "revit-open-fixture-only-not-a-credential")
    monkeypatch.setattr(adapter, "_call", transport)
    monkeypatch.setattr(brokers, "broker_sessions", lambda *a, **k: sessions)
    body = {"code": "save-catch", "transaction_name": "ArchHub"}
    # The claimed row _release_ask supplies for the upfront card: no bridge-generated effects facts exist yet.
    token = None
    try:
        assert process.stdout.readline().strip() == "READY"
        if two_processes:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                other_port = probe.getsockname()[1]
            other_state = tmp_path / "other-process.json"
            other = subprocess.Popen([*fixture_exe, str(other_port), str(other_state), path],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            assert other.stdout.readline().strip() == "READY"
            sessions.insert(0, {"port": other_port, "pid": 2})
        replay = {"kind": "connector", "connector": "archhub.commands", "action": "revit_execute_csharp",
                  "arguments": {**body, "port": port}}
        binding = brokers.script_card_binding(replay)
        assert binding and binding["document"]["path"] == path and "version" not in binding["document"]
        sent.clear(); routes.clear()
        token = hooks._CLAIMED_ASK.set({"row": {"id": "upfront-http", "replay": replay, "script_binding": binding}})
        if between:
            state.with_name(state.name + "." + between).write_text(between)
        if between in ("switch", "reopen"):
            with pytest.raises(brokers.BridgeRefused, match="Fixture") as error:
                brokers.broker_call("revit", "/exec", body, timeout=10)
            assert routes == ["/exec-binding"]
            if between == "switch":
                assert "Other" in str(error.value)
            for _ in range(100):
                try:
                    model = json.loads(state.read_text())
                    break
                except (FileNotFoundError, ValueError):
                    time.sleep(0.01)
            assert model["Calls"] == model["gone"] == model["other_gone"] == 0
            assert model["saved_by_title"] == {}
            return
        answer = brokers.broker_call("revit", "/exec", body, timeout=10)
        assert answer["status"] == "ok", answer
        assert len(sent) == 2 and routes == ["/exec-binding", "/exec"]
        receipt = json.loads(sent[1]["effects_receipt"])
        assert receipt["document"]["path"] == path and receipt["attempted"] == ["save"]
        assert receipt["code_sha256"] == hashlib.sha256(body["code"].encode()).hexdigest()
        # Reuse the signed receipt against the same process: it must not execute again.
        assert _FIXTURE_CALL(port, "/exec", sent[1], timeout=10)["status"] == "held"
        model = {}
        for _ in range(100):
            try:
                model = json.loads(state.read_text())
                if model["Calls"] == 1:
                    break
            except (FileNotFoundError, ValueError):
                pass
            time.sleep(0.01)
        assert model["Calls"] == model["active_saves"] == 1
    finally:
        if token is not None:
            hooks._CLAIMED_ASK.reset(token)
        process.stdin.close()
        process.wait(timeout=10)
        if other is not None:
            other.stdin.close()
            other.wait(timeout=10)
            assert not other_state.exists(), "the unapproved Revit process received a request"


@pytest.mark.parametrize("code,state", [("delete-other", {"second_doc": True}),
    ("save-new", {}), ("sync-catch", {}), ("save-as-catch", {})])
def test_upfront_script_does_not_approve_other_models_or_other_persistence(fixture_exe, code, state):
    result = run(fixture_exe, "/exec", {"code": code}, active=True, upfront=True, approve={}, **state)
    assert result["first"]["status"] == "ok", result
    assert_nothing_kept(result)


# Codex effects judge c5b633f161a4: a receipt ArchHub did not issue is no approval. The caller copies every fact of a
# genuine receipt (code, model, counts, an approval id) but cannot make ArchHub's MAC: the run is held, nothing deleted.
@pytest.mark.parametrize("forged", ["object", "no_mac", "wrong_key"])
def test_a_receipt_archhub_did_not_issue_is_refused_and_the_run_is_held(fixture_exe, forged):
    result = approved(fixture_exe, "delete", forged=forged)
    assert result["answer"]["status"] == "held" and result["answer"]["deleted_count"] == 3, result["answer"]
    assert result["gone"] == 0 and result["group_assimilates"] == 0


def assert_nothing_kept(result):
    assert result["answer"]["status"] == "held", result["answer"]
    assert result["gone"] == 0 and result["other_gone"] == 0 and result["group_assimilates"] == 0, result
    assert result["saves"] == 0 and result["saves_as"] == 0 and result["syncs"] == 0 and result["saved_by_title"] == {}
    assert result["effect_handlers"] == result["open_groups"] == 0


@pytest.mark.parametrize("code,transaction,between,receipt,second_doc", [
    ("delete", True, [], {"document": {"title": "Elsewhere"}}, False),
    ("delete", True, [], {"document": {"path": "C:/fixture/elsewhere.rvt"}}, False),
    ("delete", True, [], {"document": {"version": "v0#0"}}, False),
    ("delete", True, [], {"document": {"incarnation": "another-open"}}, False),
    ("delete", True, [], {"code_sha256": "0" * 64}, False),
    ("delete", True, [], {"approval_id": None}, False),
    ("save-catch", True, ["reload"], None, False), ("save-catch", True, ["saves_a"], None, False),
    ("save-new", False, ["version_error"], None, False),
])
def test_mismatched_or_missing_approval_binding_never_runs(fixture_exe, code, transaction, between, receipt, second_doc):
    result = approved(fixture_exe, code, transaction=transaction, between=between, receipt=receipt,
                      **({"second_doc": True} if second_doc else {}))
    assert_nothing_kept(result)
    assert result["Calls"] == 1
    assert result["answer"]["reason"]


def test_an_approval_used_again_is_refused_again_and_nothing_runs(fixture_exe):
    result = approved(fixture_exe, "delete", again=True)
    assert result["answer"]["status"] == "ok" and result["gone"] == 3
    assert result["Calls"] == 2 and result["group_assimilates"] == 1
    assert result["third"]["status"] == "held" and "already used" in result["third"]["reason"]
    assert result["effect_handlers"] == result["open_groups"] == 0


@pytest.mark.parametrize("code,transaction", [("delete", True), ("delete", False),
    ("ctx.UIApp.PostCommand(command);", False), ("ctx.UIApp.Idling += handler;", False)])
def test_exact_approval_continues_once(fixture_exe, code, transaction):
    result = approved(fixture_exe, code, transaction=transaction, again=True)
    assert result["answer"]["status"] == "ok", result
    assert result["Calls"] == (2 if code == "delete" else 1)
    assert result["gone"] == (3 if code == "delete" else 0)
    assert result["third"]["status"] == "held" and "already used" in result["third"]["reason"]
    assert result["effect_handlers"] == result["open_groups"] == 0


def test_no_version_api_refuses_approved_receipt(no_version_fixture_exe):
    result = approved(no_version_fixture_exe, "delete")
    assert result["first"]["document"]["version"] is None
    assert_nothing_kept(result)
    assert result["Calls"] == 1


@pytest.mark.parametrize("between,receipt", [(["other_ids"], None), (["other_model"], None),
    ([], {"bound": {"deleted": []}})])
def test_unapproved_deletes_make_a_new_hold(fixture_exe, between, receipt):
    result = approved(fixture_exe, "delete", between=between, receipt=receipt, second_doc=True)
    assert_nothing_kept(result)
    assert result["Calls"] == 2 and result["answer"]["deleted_count"] == 3


def test_unapproved_save_makes_a_new_hold(fixture_exe):
    result = approved(fixture_exe, "delete-save", receipt={"attempted": []})
    assert_nothing_kept(result)
    assert result["Calls"] == 2 and result["answer"]["attempted"] == ["save"]


@pytest.mark.parametrize("code,field", [("save-catch", "saves"), ("sync-catch", "syncs")])
def test_approved_direct_persistence_runs_once_after_groups_end(fixture_exe, code, field):
    result = approved(fixture_exe, code, again=True)
    assert result["answer"]["status"] == "ok", result
    assert result[field] == 1, result
    assert len(result["answer"]["approved_done"]) == 1 and result["answer"]["approved_left_to_you"] == []
    assert result["third"]["status"] == "held" and "already used" in result["third"]["reason"]
    assert result["Calls"] == 2 and result["open_groups"] == result["effect_handlers"] == 0


@pytest.mark.parametrize("code", ["save", "save-as-catch", "sync", "close"])
@pytest.mark.parametrize("between", [["reload"], ["saves_a"], ["version_error"]])
def test_changed_model_never_runs_approved_direct_persistence(fixture_exe, code, between):
    result = approved(fixture_exe, code, between=between)
    assert_nothing_kept(result)
    assert result["Calls"] == 1


def test_sync_needs_its_kind_on_the_approved_card(fixture_exe):
    result = approved(fixture_exe, "sync-catch", receipt={"attempted": ["save"]})
    assert_nothing_kept(result)
    assert result["answer"]["attempted"] == ["sync"]


def test_unapproved_deferred_effect_is_held_before_execution(fixture_exe):
    result = approved(fixture_exe, "ctx.UIApp.PostCommand(command);", transaction=False,
                      receipt={"attempted": []})
    assert_nothing_kept(result)
    assert result["Calls"] == 0 and result["answer"]["attempted"] == ["deferred call"]


def test_the_held_run_still_names_the_model_his_card_shows(fixture_exe):
    """The card is unchanged: the held run still names the model and version the script tried to save."""
    result = approved(fixture_exe, "save-catch")
    [target] = result["first"]["targets"]
    assert (target["kind"], target["path"], target["title"], target["version"]) == ("save", "", "Fixture", "v1#0")
    assert target["incarnation"]
    assert result["answer"]["status"] == "ok" and result["Calls"] == 2
    assert result["saves"] == 1 and result["answer"]["approved_left_to_you"] == []
    assert result["answer"]["approved_done"] == [{"kind": "save", "title": "Fixture"}]


def test_a_delete_in_a_model_the_script_opened_is_undone_by_closing_it_unsaved(fixture_exe):
    """Codex 712a6a8b959c: model B is opened mid-run (no group), so the run is held and B, which the run changed, is
    closed without saving: its delete is gone with it. Reopening on approval remains a new unprotected effect."""
    result = approved(fixture_exe, "save-new-delete", transaction=False)
    first = result["first"]
    assert first["status"] == "held" and "open a model" in first["attempted"] and first["not_undone"] == [], first
    assert_nothing_kept(result)


@pytest.mark.parametrize("change", [None, "change_b", "saves_b"])
def test_an_open_model_whose_group_cannot_start_is_never_replayed_after_approve(fixture_exe, change):
    """Codex 712a6a8b959c: B open but refusing its transaction group. Approving runs nothing and saves nothing."""
    result = approved(fixture_exe, "save-new", transaction=False, between=["b_no_group"] + ([change] if change else []))
    assert_nothing_kept(result)
    assert result["Calls"] == 1 and "could not protect" in result["answer"]["reason"]


def test_a_second_model_that_refuses_its_group_holds_the_run_and_nothing_is_deleted(fixture_exe):
    """The red case: a delete in a model with no group survived a held run. Now nothing runs at all."""
    result = run(fixture_exe, "/exec", {"code": "delete-other", "transaction": False}, active=True, second_doc=True,
                 second_refuses_group=True)
    answer = result["answer"]
    assert answer["status"] == "held" and answer["attempted"] == ["change a model ArchHub could not protect"], answer
    assert result["other_gone"] == 0 and result["gone"] == 0 and result["Calls"] == 0  # the script never ran
    assert result["group_starts"] == result["group_rollbacks"] == 1                     # A's group, rolled back


# Codex 712a6a8b959c: approval covers only the exact elements and model the card showed.
def test_the_held_run_names_the_exact_elements_and_approving_deletes_only_those(fixture_exe):
    result = approved(fixture_exe, "delete", second_doc=True)
    [bound] = result["first"]["bound"]["deleted"]
    assert (bound["title"], bound["ids"]) == ("Fixture", ["11", "12", "21"]), bound
    assert result["answer"]["status"] == "ok" and result["Calls"] == 2
    assert result["gone"] == 3 and result["other_gone"] == 0 and result["group_assimilates"] == 2


def test_a_save_revit_did_not_name_the_model_of_is_never_guessed(fixture_exe):
    """Two models open and Revit refused the save without saying which: approving it saves nothing."""
    result = approved(fixture_exe, "save-catch", second_doc=True)
    assert result["first"]["targets"] == [{"kind": "save", "path": None, "title": None, "version": None, "incarnation": None}]
    assert result["answer"]["status"] == "ok" and result["Calls"] == 2
    assert result["saves"] == 0 and result["saved_by_title"] == {}
    assert "could not tell" in result["answer"]["approved_left_to_you"][0]["reason"]


@pytest.mark.parametrize("code", ["sync", "sync-catch", "save", "save-catch", "save-as-catch", "delete-save"])
def test_approved_save_and_sync_run_but_save_as_stays_manual(fixture_exe, code):
    result = approved(fixture_exe, code)
    assert result["Calls"] == 2 and result["group_assimilates"] == 1
    assert result["answer"]["status"] == ("error" if code in ("save", "sync") else "ok")
    assert result["gone"] == (3 if code == "delete-save" else 0)
    assert result["saves"] == (1 if code in ("save", "save-catch", "delete-save") else 0)
    assert result["syncs"] == (1 if code.startswith("sync") else 0)
    assert result["saves_as"] == result["closes"] == 0
    assert bool(result["answer"]["approved_left_to_you"]) == (code == "save-as-catch")
    assert len(result["answer"]["approved_done"]) == (0 if code == "save-as-catch" else 1)


def test_approved_close_stays_manual_per_coordinator_scope(fixture_exe):
    result = approved(fixture_exe, "close-catch", again=True)
    assert result["closes"] == result["saves"] == 0
    assert result["answer"]["approved_done"] == [] and result["answer"]["approved_left_to_you"]
    assert result["third"]["status"] == "held" and "already used" in result["third"]["reason"]


@pytest.mark.parametrize("code", ["save-catch", "sync-catch"])
def test_a_version_change_as_groups_end_refuses_persistence(fixture_exe, code):
    result = approved(fixture_exe, code, between=["change_on_assimilate"])
    assert result["saves"] == result["syncs"] == 0
    assert result["answer"]["approved_done"] == []
    assert "changed" in result["answer"]["approved_left_to_you"][0]["reason"]


@pytest.mark.parametrize("code,between", [("save-new", []), ("save-new", ["change_b"]),
    ("save-new", ["saves_b"]), ("save-new", ["reopen_b"]), ("save-new-gone", [])])
def test_opened_models_and_save_targets_remain_bounded(fixture_exe, code, between):
    result = approved(fixture_exe, code, transaction=False, between=between)
    assert result["Calls"] == 2
    assert result["saves"] == 0 and result["saved_by_title"] == {}
    assert result["opened_saves"] == (2 if code == "save-new-gone" else 0)  # the script's two closes
    assert result["other_gone"] == 0 and result["effect_handlers"] == result["open_groups"] == 0
