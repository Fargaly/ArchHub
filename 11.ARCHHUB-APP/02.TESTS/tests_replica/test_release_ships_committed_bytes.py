"""Court: an installed build carries exactly what Git holds, and nothing retired.

(a) installer/build_release.ps1 snapshots checkout bytes. Under
    `* text=auto eol=lf` a CRLF working copy of an LF blob reads as unchanged
    to `git diff`, so a release shipped CRLF bytes whose sha256 matched no
    committed blob (cell_value_graph.py, studio/mount.jsx on 2026-10-01).
    The snapshot now refuses any clean tracked file whose bytes are not its
    HEAD blob; a candidate's content-changed files stay reviewed working bytes.
(b) Retired product files are removed only by the ownership-bound pruner;
    unconditional [InstallDelete] entries bypass its user-data protection.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "../15.RELEASES/installer" / "build_release.ps1"
# These courts execute two portable snapshot functions, not a release build.
# Prefer the installed system host over an AppX pwsh activation in a Job Object.
PWSH = shutil.which("powershell") or shutil.which("pwsh")


def _install_delete():
    text = (ROOT / "../15.RELEASES/installer" / "ArchHub.iss").read_text(encoding="utf-8")
    section = text.split("[InstallDelete]", 1)[1].split("\n[", 1)[0]
    return [line.strip() for line in section.splitlines() if line.strip().startswith("Type:")]


def test_an_upgrade_has_no_unconditional_cleanup_bypass():
    entries = _install_delete()
    assert entries == []
    assert not (ROOT / "01.APP/nodelang" / "runtime_announcement.py").exists()


def test_the_snapshot_is_held_to_committed_blobs():
    source = BUILD.read_text(encoding="utf-8")
    body = source.split("function Read-ReleaseSnapshotManifest", 1)[1].split("\nfunction ", 1)[0]
    assert "Assert-CommittedBlobBytes $selectedRoot $selectedInputs $rows -WorkingCandidate:$WorkingCandidate" in body


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "core.autocrlf=false", *args],
                   check=True, capture_output=True)


def _judge(tmp_path, repo, rows, candidate=False):
    """Run the build script's own functions (parsed from it) against ``repo``."""
    script = tmp_path / "judge.ps1"
    script.write_text(r'''
param([string]$Build, [string]$Repo, [string]$RowsJson, [switch]$Candidate)
$ErrorActionPreference = 'Stop'
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Build, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw 'build script does not parse' }
foreach ($name in 'Get-RepositoryPath', 'Get-PayloadPath', 'Get-GitBlobId', 'Assert-CommittedBlobBytes') {
    $definition = $ast.Find({ param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -ceq $name }, $true)
    if (-not $definition) { throw "missing $name" }
    . ([scriptblock]::Create($definition.Extent.Text))
}
$rows = @(($RowsJson | ConvertFrom-Json) | ForEach-Object {
    [pscustomobject]@{ Path = $_; SourcePath = (Join-Path $Repo $_) } })
try {
    Assert-CommittedBlobBytes $Repo @('.') $rows -WorkingCandidate:$Candidate
    @{ ok = $true } | ConvertTo-Json -Compress
} catch {
    @{ ok = $false; message = $_.Exception.Message } | ConvertTo-Json -Compress
}
''', encoding="utf-8")
    command = [PWSH, "-NoProfile", "-NonInteractive", "-File", str(script),
               "-Build", str(BUILD), "-Repo", str(repo), "-RowsJson", json.dumps(rows)]
    if candidate:
        command.append("-Candidate")
    result = subprocess.run(command, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@pytest.mark.skipif(PWSH is None, reason="PowerShell runs snapshot helper courts")
def test_a_crlf_copy_of_an_lf_blob_is_refused_and_git_bytes_pass(tmp_path):
    repo = tmp_path / "checkout"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / ".gitattributes").write_bytes(b"* text=auto eol=lf\n")
    (repo / "kept.py").write_bytes(b"a = 1\nb = 2\n")
    (repo / "drifted.py").write_bytes(b"c = 3\nd = 4\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=court", "-c", "user.email=court@example.invalid", "commit", "-qm", "base")

    # The hole: CRLF bytes of an LF blob read as unchanged to git diff.
    (repo / "drifted.py").write_bytes(b"c = 3\r\nd = 4\r\n")
    clean = subprocess.run(["git", "-C", str(repo), "diff", "--quiet", "HEAD", "--", "drifted.py"])
    assert clean.returncode == 0

    refused = _judge(tmp_path, repo, ["kept.py", "drifted.py"])
    assert refused["ok"] is False
    assert "not the committed blob" in refused["message"] and "drifted.py" in refused["message"]
    # A local candidate is held to the same rule for content it did not change.
    assert _judge(tmp_path, repo, ["drifted.py"], candidate=True)["ok"] is False

    (repo / "drifted.py").write_bytes(b"c = 3\nd = 4\n")
    assert _judge(tmp_path, repo, ["kept.py", "drifted.py"]) == {"ok": True}


@pytest.mark.skipif(PWSH is None, reason="PowerShell runs snapshot helper courts")
def test_a_candidates_reviewed_change_and_new_files_are_not_held_to_head(tmp_path):
    repo = tmp_path / "checkout"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / ".gitattributes").write_bytes(b"* text=auto eol=lf\n")
    (repo / "edited.py").write_bytes(b"e = 5\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=court", "-c", "user.email=court@example.invalid", "commit", "-qm", "base")
    (repo / "edited.py").write_bytes(b"e = 6\r\n")
    (repo / "added.py").write_bytes(b"f = 7\r\n")

    assert _judge(tmp_path, repo, ["edited.py", "added.py"], candidate=True) == {"ok": True}
    # A public release never gets that allowance (its inputs must be committed).
    assert _judge(tmp_path, repo, ["edited.py"])["ok"] is False


@pytest.mark.skipif(not PWSH, reason="PowerShell is required for the release snapshot")
def test_public_snapshot_bytes_are_independent_of_checkout_location(tmp_path):
    import hashlib

    repo = tmp_path / "first checkout"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "--local", "core.longpaths", "true")
    content = b"portable release input\n"
    (repo / "NOTICE").write_bytes(content)
    _git(repo, "add", "NOTICE")
    _git(repo, "-c", "user.name=court", "-c", "user.email=court@example.invalid", "commit", "-qm", "snapshot")
    script = tmp_path / "snapshot.ps1"
    script.write_text(r"""
param($Build, $selectedRoot, $Destination, [switch]$Local)
$ErrorActionPreference = 'Stop'
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile($Build, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw 'build script does not parse' }
foreach ($fn in $ast.EndBlock.Statements) {
    if ($fn -is [System.Management.Automation.Language.FunctionDefinitionAst]) { . ([scriptblock]::Create($fn.Extent.Text)) }
}
$selectedInputs = $acompilerInputs = @('NOTICE')
$BuildId = 'provenance-test'
$sourceRevision = git -C $selectedRoot rev-parse HEAD
$utf8 = [Text.UTF8Encoding]::new($false)
$plainDirectories = [Collections.Generic.HashSet[string]]::new()
$candidateClock = [Diagnostics.Stopwatch]::StartNew()
$candidateBuffer = [byte[]]::new(4096)
$snapshot = Read-ReleaseSnapshotManifest -WorkingCandidate:$Local
[IO.File]::WriteAllBytes($Destination, $snapshot.Bytes)
""", encoding="utf-8")

    def snapshot(*extra):
        dest = tmp_path / "snapshot.tsv"
        subprocess.run([PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script),
                        str(BUILD), str(repo), str(dest), *extra], check=True, capture_output=True)
        return dest.read_bytes()

    first = snapshot()
    repo = repo.rename(tmp_path / "second checkout")
    assert snapshot() == first
    assert b"selected_root\t.\n" in first
    assert first.splitlines()[-1].decode() == f"selected\tNOTICE\t{len(content)}\t{hashlib.sha256(content).hexdigest()}"
    assert f"selected_root\t{repo}\n".encode() in snapshot("-Local")
