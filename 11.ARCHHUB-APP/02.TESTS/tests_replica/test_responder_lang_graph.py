"""Urgent language/runtime regressions: fake people, model and PowerShell only."""
import json
import base64
import hashlib
import subprocess
import zipfile

import pytest

from nodelang import outlook_graph as graph, settings_owner as settings
from nodelang import whatsapp_responder as responder
from nodelang.meeting_voice import Darwish


@pytest.fixture
def preference(monkeypatch):
    class Scope:
        document = workspace = None
        def effective(self, level):
            return self.values
        values = {}
    scope = Scope()
    monkeypatch.setattr(settings, "preference_scope", lambda document=None: scope)
    return scope.values


@pytest.mark.parametrize("untrusted,expected", [(True, "language of the message"), (False, "Egyptian Arabic")])
def test_reply_prompt_uses_recipient_language(preference, untrusted, expected):
    class Broker:
        def local_cli_executable(self, name):
            return "fake"
        def chat(self, assistant, model, rows, **kwargs):
            assert expected in rows[0]["content"]
            if untrusted:
                assert "English when unclear" in rows[0]["content"]
                assert "Egyptian Arabic" not in rows[0]["content"]
            return {"ok": True, "text": "Hello"}
    assert responder.compose("Hello, can you help?", untrusted=untrusted, broker=Broker(),
                             agents=["local-cli/claude"])[1] == "Hello"


def test_explicit_account_preference_wins(preference):
    preference["Account.Agents reply in"] = "English"
    assert settings.people_reply_instruction(founder=True).endswith("in English.")
    preference["Account.Agents reply in"] = "Both"
    assert "both English and Arabic" in settings.people_reply_instruction()


def test_meeting_starts_without_arabic_bias():
    assert Darwish({"log": "unused", "language": "en"}).language == "en"
    assert Darwish({"log": "unused"}).language == "en"
    assert Darwish({"log": "unused", "language": "ar"}).language == "ar"


@pytest.mark.parametrize("english,arabic,expected", [(0.55, 0.45, "en"), (0.2, 0.8, "ar"), (0, 0, "en")])
def test_meeting_transcribes_in_detected_language(english, arabic, expected):
    import numpy as np
    class Whisper:
        def detect_language(self, audio):
            return None, None, [("en", english), ("ar", arabic)]
        def transcribe(self, audio, **kwargs):
            assert kwargs["language"] == expected
            return [], None
    meeting = Darwish({"log": "unused"})
    meeting.hear(Whisper(), np.zeros(8000, dtype=np.float32))
    assert meeting.language == expected


def test_graph_installs_once_windowless_then_rechecks(monkeypatch):
    monkeypatch.setattr(graph.shutil, "which", lambda name: "pwsh")
    monkeypatch.setattr(settings, "declared_setting", lambda name: 73)
    requests = []
    def run(command, **kwargs):
        assert "-NonInteractive" in command
        assert kwargs.get("creationflags", 0) == getattr(subprocess, "CREATE_NO_WINDOW", 0)
        request = json.loads(kwargs["input"])
        if request["operation"] == "setup_runtime":
            assert kwargs["timeout"] == 73
        requests.append(request["operation"])
        response = ({"ok": False, "state": "dependency-missing", "out": []} if len(requests) == 1 else
                    {"ok": True, "state": "runtime-ready" if len(requests) == 2 else "sign-in-required", "out": []})
        return subprocess.CompletedProcess(command, 0, json.dumps(response), "")
    monkeypatch.setattr(graph.subprocess, "run", run)
    assert graph.invoke("status", {})["state"] == "sign-in-required"
    assert requests == ["status", "setup_runtime", "status"]


def test_graph_failed_install_is_not_replayed(monkeypatch):
    monkeypatch.setattr(graph.shutil, "which", lambda name: "pwsh")
    calls = []
    def run(command, **kwargs):
        calls.append(json.loads(kwargs["input"])["operation"])
        return subprocess.CompletedProcess(command, 0, json.dumps(
            {"ok": False, "state": "dependency-missing", "reason": "Hash mismatch", "out": []}), "")
    monkeypatch.setattr(graph.subprocess, "run", run)
    assert graph.invoke("status", {})["state"] == "dependency-missing"
    assert calls == ["status", "setup_runtime"]


@pytest.mark.parametrize("tamper,expected", [("", "runtime-ready"), ("saved", "request-failed"),
                                          ("installed", "request-failed"), ("archive", "request-failed")])
def test_real_setup_script_checks_saved_payload_without_network_or_install(tmp_path, tamper, expected):
    """Execute shipped PowerShell, substituting only Gallery IO and installation."""
    fixture = tmp_path / "fixture.zip"
    payload = {"Microsoft.Graph.Authentication.psd1": "@{ModuleVersion='2.39.0'}",
               "Microsoft.Graph.Authentication.psm1": "# fixture only"}
    with zipfile.ZipFile(fixture, "w") as archive:
        for name, value in payload.items():
            archive.writestr(name, value)
    digest = base64.b64encode(hashlib.sha512(fixture.read_bytes()).digest()).decode()
    if tamper == "archive":
        digest = "invalid hash"
    installed = tmp_path / "installed"
    removed = tmp_path / "removed"
    quote = lambda value: "'" + str(value).replace("'", "''") + "'"
    command = (
        "$script:installed=$false; $script:saved=''; "
        "function Get-Module { if ($script:installed) { [pscustomobject]@{Version=[version]'2.39.0';ModuleBase=" + quote(installed) + "} } }; "
        "function Get-PSRepository { [pscustomobject]@{SourceLocation='https://www.powershellgallery.com/api/v2'} }; "
        "function Invoke-RestMethod { [pscustomobject]@{entry=@{properties=@{PackageHashAlgorithm='SHA512';PackageHash=" + quote(digest) + "}}} }; "
        "function Invoke-WebRequest { param($Uri,$OutFile,$TimeoutSec) [IO.File]::Copy(" + quote(fixture) + ",$OutFile) }; "
        "function Save-Module { param($Name,$RequiredVersion,$Repository,$Path,[switch]$Force,$Confirm) "
        "if ($Name -ne 'Microsoft.Graph.Authentication' -or $RequiredVersion -ne '2.39.0' -or $Repository -ne 'PSGallery') { throw 'Unpinned save' }; "
        "$script:saved=Join-Path $Path ($Name+'/'+$RequiredVersion); [IO.Directory]::CreateDirectory($script:saved)|Out-Null; "
        "[IO.Compression.ZipFile]::ExtractToDirectory(" + quote(fixture) + ",$script:saved); "
        + ("[IO.File]::WriteAllText((Join-Path $script:saved 'Microsoft.Graph.Authentication.psm1'),'tampered'); " if tamper == "saved" else "") +
        "}; function Install-Module { param($Name,$RequiredVersion,$Repository,$Scope,[switch]$Force,$Confirm) "
        "if ($Scope -ne 'CurrentUser' -or $RequiredVersion -ne '2.39.0' -or $Name -ne 'Microsoft.Graph.Authentication' -or $Repository -ne 'PSGallery') { throw 'Unpinned install' }; "
        "[IO.Compression.ZipFile]::ExtractToDirectory(" + quote(fixture) + "," + quote(installed) + "); "
        + ("[IO.File]::WriteAllText(" + quote(installed / "Microsoft.Graph.Authentication.psm1") + ",'tampered'); " if tamper == "installed" else "") +
        "$script:installed=$true }; "
        "function Uninstall-Module { param($Name,$RequiredVersion,[switch]$Force,$Confirm,$ErrorAction) "
        "if ($Name -ne 'Microsoft.Graph.Authentication' -or $RequiredVersion -ne '2.39.0') { throw 'Wrong uninstall' }; "
        "[IO.File]::WriteAllText(" + quote(removed) + ",'removed'); $script:installed=$false }; "
        "function Import-Module { throw 'Unexpected import' }; "
        "function Get-MgContext { throw 'Unexpected account access' }; "
        "function Connect-MgGraph { throw 'Unexpected sign-in' }; "
        "& " + quote(graph.SCRIPT))
    harness = tmp_path / "gallery-fixture.ps1"
    harness.write_text(command, encoding="utf-8")
    result = subprocess.run([graph.shutil.which("pwsh"), "-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(harness)],
                            input=json.dumps({"operation": "setup_runtime"}), text=True, capture_output=True,
                            timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["state"] == expected
    assert removed.exists() is (tamper == "installed")
