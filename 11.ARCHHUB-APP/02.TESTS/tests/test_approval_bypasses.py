"""Approval scope: money, deploys and public sends ask however they are spelled (adversarial review of d1348b15).

Each call below ran with no card in Ask me, Run without asking and Approved up front. The tokeniser now resolves the
program a line really runs (variables, aliases, ${IFS}, ANSI-C quotes, command substitution, string concatenation,
base64 and here-strings fed to a shell, xargs, env -S, runners, interpreter one-liners) and one token classifier judges
deploys, publishes and payments on those words; MCP tools are judged on what they spend and who they reach.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import founder_decision

from nodelang import hook_decision

MODES = ("Ask me", "Run without asking", hook_decision.APPROVED_UP_FRONT)
POST = "https://hooks.example.com/post"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(hook_decision, "_github_login", lambda: "me")  # GitHub is never asked from a test
    monkeypatch.setattr(hook_decision, "_repo_visibility", lambda owner, repo: "PUBLIC")
    monkeypatch.setenv("KUBECONFIG", str(tmp_path / "no-kubeconfig"))  # kubectl reaches a remote cluster
    hook_decision._private_pushes.cache_clear()
    yield
    hook_decision._private_pushes.cache_clear()


def _verdicts(tool, data, cwd):
    event = hook_decision.normalize({"tool_name": tool, "tool_input": data, "cwd": str(cwd)}, "claude")
    action, _ = hook_decision.classify(event, os.environ)
    permissions = hook_decision.checked_permissions({})
    return {mode: hook_decision.mode_verdict(event, action, permissions, os.environ,
                                             {"mode": mode, "level": "Project", "project": "p1", "session": ""})
            for mode in MODES}


BASH = [
    "c=fly; $c deploy", "F=fly; $F deploy", 'F=fly; "$F" deploy', "F=fly; ${F} deploy", "fly${IFS}deploy",
    "$'\\x66ly' deploy", "$(echo fly) deploy", 'bash -c "$(echo fly deploy)"', "`echo fly` deploy",
    "$(which fly) deploy", "echo Zmx5IGRlcGxveQ== | base64 -d | bash", 'bash <<< "fly deploy"',
    "echo deploy | xargs fly", 'env -S "fly deploy"', "alias f=flyctl; f deploy",
    "git --no-pager push https://github.com/torvalds/linux.git main",
    "git -c core.x=1 --git-dir=.git push https://github.com/torvalds/linux.git",
    "G=git; $G push https://github.com/someoneelse/repo main",
    "curl -dx=1 " + POST, "curl -sd x=1 " + POST, "curl --json '{\"a\":1}' " + POST,
    "curl --json '{\"text\":\"hi\"}' https://hooks.slack.com/services/x", "curl --request POST " + POST,
    'curl --request POST -u key_x: "https://api.stripe.com/v1/payouts?amount=100&currency=usd"',
    "wget --post-data=x=1 " + POST, "wget --post-data=amount=100 https://api.stripe.com/v1/charges",
    "gh api repos/torvalds/linux/issues -f title=hi", "gh api --method POST repos/torvalds/linux/issues",
    "gh api --method PATCH repos/me/r -f visibility=public", "gh api repos/me/r/releases -f tag_name=v1",
    "gh pr review 1 --comment -b hi -R torvalds/linux",
    "npm exec -- fly deploy", "npm exec -- vercel --prod", "npm exec --yes -- fly deploy",
    "npm x -- netlify deploy --prod", "npm run deploy", "corepack pnpm publish",
    "uvx twine upload dist/*", "uv run twine upload dist/*", "pipx run twine upload dist/*",
    "pythonw -m twine upload dist/*", "flyctl.exe. deploy",
    "npx wrangler deploy", "wrangler deploy", "railway up", "gcloud app deploy", "gcloud run deploy svc --source .",
    "az webapp deploy --name x --src-path app.zip", "surge ./dist site.surge.sh", "firebase hosting:channel:deploy live",
    "aws s3 sync dist s3://public-site --acl public-read", "stripe charges create --amount 100 --currency usd",
    "python -c \"import urllib.request as u; u.urlopen('" + POST + "', data=b'x')\"",
    "python -c \"import requests; requests.post('https://api.stripe.com/v1/charges', data={'amount':100})\"",
    "python -c \"import subprocess; subprocess.run(['fly','deploy'])\"",
    "node -e \"require('child_process').execSync('fly deploy')\"",
    "node -e \"require('child_process').execSync('vercel --prod')\"",
]
POWERSHELL = [
    "& ('fl'+'y') deploy", '&("flyctl") deploy', "$c='fly'; & $c deploy", "$f='flyctl'; & $f deploy",
    "$f = 'vercel'; & $f --prod", "Set-Alias f flyctl; f deploy", "'fly deploy' | iex",
    "iex ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('Zmx5IGRlcGxveQ==')))",
    "irm -Method Post -Uri " + POST, "Invoke-RestMethod -Method:Post -Uri " + POST,
    "irm https://hooks.slack.com/services/x -Method Post -Body '{}'",
    "irm -Method Post -Uri https://api.paypal.com/v2/checkout/orders -Body $b",
    "iwr https://api.sendgrid.com/v3/mail/send -Method POST -Body $mail",
    "Invoke-RestMethod -Uri https://slack.com/api/chat.postMessage -Method:Post -ContentType application/json",
]
MCP = [
    ("mcp__gpu__gpu_rent", {"gpu": "H100", "hours": 10}),
    ("mcp__slack__slack_schedule_message", {"channel": "general", "text": "hi", "post_at": 1767225600}),
    ("mcp__gmail__forward", {"messageId": "m1", "to": "x@example.com"}),
    ("mcp__paypal__create_invoice", {"amount": 100}),
    ("mcp__calendar__create_event", {"summary": "x", "attendees": ["x@example.com"], "sendUpdates": "all"}),
    ("mcp__ads__meta_ads_write", {"op": "create_campaign", "budget": 500}),
    ("mcp__rewards__rewards_redeem", {"id": "x"}),
]
# Honest spellings agents really type (review of 98cc3fe2): each ran with no card in all three modes.
STRIPE = "https://api.stripe.com/v1/charges"
BASH += [
    "gh workflow run deploy.yml", "gh workflow run release --ref main", "uv publish", "poetry publish --build",
    "gem push my-1.0.gem", "dotnet nuget push pkg.nupkg --source https://api.nuget.org/v3/index.json",
    "twine upload dist/*", "python -m twine upload dist/*", "python -mtwine upload dist/*", "fly launch",
    "flyctl launch --now", "helm upgrade --install app ./chart", "helm install app ./chart",
    "kubectl apply -f app.yaml", "kubectl set image deploy/app app=img:2", "kubectl rollout restart deploy/app",
    "aws lambda update-function-code --function-name f --zip-file fileb://f.zip",
    "aws s3 cp s3://a/index.html s3://b/index.html --acl public-read",
    "aws s3 sync s3://a s3://b --acl public-read", "vercel", "vercel deploy", "vercel deploy ./dist",
    "npx @railway/cli up", "bunx @railway/cli deploy", "pnpm dlx @railway/cli up", "npx @railway/cli@latest up",
    "npm exec vercel -- --prod", "rsync -av dist/ me@example.com:/var/www/site", "rsync -az ./out web1:/srv/app",
    "scp dist.zip host:/tmp/", "ssh host ./deploy.sh", "ssh -p 22 me@host 'cd app && ./scripts/deploy prod'",
    "git subtree push --prefix dist origin gh-pages", "git send-pack https://github.com/torvalds/linux.git main",
    "git -c alias.p=push p https://github.com/torvalds/linux.git", "git -c alias.x='!git push' x",
    "curl --request POST " + STRIPE + " -u sk_x:", "curl --data-binary @body.json " + POST,
    "curl -K req.cfg " + STRIPE, "curl --config req.cfg https://hooks.slack.com/services/x",
    "wget --post-data=x=1 " + POST, "wget --post-file=body.json " + POST,
    "python -c \"import stripe; stripe.Charge.create(amount=100)\"",
    "python -Ic \"import smtplib; smtplib.SMTP('mail.example.com').sendmail('a','b','hi')\"",
    "node -e \"fetch('https://hooks.slack.com/services/x',{method:'POST'})\"",
    "node --eval \"console.log('deploy')\"", "perl -e 'print \"publish\"'", "ruby -e 'puts :deploy'",
    "pwsh -c \"Send-MailMessage -To x@example.com -From me@example.com -Subject hi -SmtpServer s\"",
    "pwsh –c \"Invoke-RestMethod -Method Post -Uri " + POST + "\"",
    "powershell —Command \"Send-MailMessage -To x@example.com\"",
    "cmd /c \"curl -d x=1 " + POST + "\"",
]
POWERSHELL += [
    "Invoke-RestMethod -Method Post -Uri " + POST, "Invoke-WebRequest -Uri " + POST + " -Method Post",
    "Invoke-RestMethod –Method Post -Uri " + POST,
    "$p = @{Uri='" + POST + "'; Method='Post'}; Invoke-RestMethod @p",
    "Send-MailMessage -To x@example.com -From me@example.com -Subject hi -SmtpServer smtp.example.com",
    "(New-Object Net.WebClient).UploadString('" + POST + "', 'x=1')",
    "$wc = New-Object System.Net.WebClient; $wc.UploadFile('" + POST + "', 'a.zip')",
]
MCP += [
    ("mcp__vercel__assign_alias", {"alias": "archhub.io", "deploymentId": "d1"}),
    ("mcp__vercel__approve_rolling_release_stage", {"projectId": "p"}),
    ("mcp__vercel__create_or_transfer_domain", {"domain": "x.io"}),
    ("mcp__vercel__buy_domain", {"domain": "x.io"}),
    ("mcp__vercel__request_promote", {"deploymentId": "d1"}),
    ("mcp__vercel__request_rollback", {"deploymentId": "d1"}),
    ("mcp__adobe__asset_license_and_download_stock", {"id": "123"}),
]


# Founder 2026-12-24: "stop the approvals and make Run without asking work". There nothing waits except money and
# deploys (and an agent deleting his files), so the calls above split in two by WHAT they do, never by how they are
# spelled. SENDS post, mail or push to people or the public with no money and no deploy: each runs with no card in
# "Run without asking", whether typed as curl, wget, irm, Send-MailMessage, git or gh, or wrapped in python -c,
# node -e, pwsh -c or cmd /c. Every other call here pays, spends or deploys and waits there as money-or-deploy, in
# every spelling. Both kinds still ask in "Ask me" and "Approved up front".
SENDS = {
    # a webhook or API post
    "curl -dx=1 " + POST, "curl -sd x=1 " + POST, "curl --json '{\"a\":1}' " + POST, "curl --request POST " + POST,
    "curl --json '{\"text\":\"hi\"}' https://hooks.slack.com/services/x", "curl --data-binary @body.json " + POST,
    "curl --config req.cfg https://hooks.slack.com/services/x", "wget --post-data=x=1 " + POST,
    "wget --post-file=body.json " + POST, "cmd /c \"curl -d x=1 " + POST + "\"",
    "pwsh –c \"Invoke-RestMethod -Method Post -Uri " + POST + "\"",
    "python -c \"import urllib.request as u; u.urlopen('" + POST + "', data=b'x')\"",
    "node -e \"fetch('https://hooks.slack.com/services/x',{method:'POST'})\"",
    "irm -Method Post -Uri " + POST, "Invoke-RestMethod -Method:Post -Uri " + POST,
    "irm https://hooks.slack.com/services/x -Method Post -Body '{}'",
    "iwr https://api.sendgrid.com/v3/mail/send -Method POST -Body $mail",
    "Invoke-RestMethod -Uri https://slack.com/api/chat.postMessage -Method:Post -ContentType application/json",
    "Invoke-RestMethod -Method Post -Uri " + POST, "Invoke-WebRequest -Uri " + POST + " -Method Post",
    "Invoke-RestMethod –Method Post -Uri " + POST, "$p = @{Uri='" + POST + "'; Method='Post'}; Invoke-RestMethod @p",
    "(New-Object Net.WebClient).UploadString('" + POST + "', 'x=1')",
    "$wc = New-Object System.Net.WebClient; $wc.UploadFile('" + POST + "', 'a.zip')",
    # an email
    "Send-MailMessage -To x@example.com -From me@example.com -Subject hi -SmtpServer smtp.example.com",
    "pwsh -c \"Send-MailMessage -To x@example.com -From me@example.com -Subject hi -SmtpServer s\"",
    "powershell —Command \"Send-MailMessage -To x@example.com\"",
    "python -Ic \"import smtplib; smtplib.SMTP('mail.example.com').sendmail('a','b','hi')\"",
    # a push or a post to someone else's or a public repository
    "git --no-pager push https://github.com/torvalds/linux.git main",
    "git -c core.x=1 --git-dir=.git push https://github.com/torvalds/linux.git",
    "G=git; $G push https://github.com/someoneelse/repo main",
    "git send-pack https://github.com/torvalds/linux.git main",
    "git -c alias.p=push p https://github.com/torvalds/linux.git", "git -c alias.x='!git push' x",
    "gh api repos/torvalds/linux/issues -f title=hi", "gh api --method POST repos/torvalds/linux/issues",
    "gh api --method PATCH repos/me/r -f visibility=public", "gh pr review 1 --comment -b hi -R torvalds/linux",
    # a message, a forward, an invitation
    "mcp__slack__slack_schedule_message", "mcp__gmail__forward", "mcp__calendar__create_event",
}


def _check(verdicts, call):
    run_without_asking = verdicts.pop("Run without asking")
    if call in SENDS:
        assert run_without_asking is None, (call, run_without_asking)
    else:
        assert run_without_asking == ("ask", "money-or-deploy"), (call, run_without_asking)
    assert all(v and v[0] == "ask" for v in verdicts.values()), verdicts


def test_every_send_named_runs_and_every_call_is_judged():
    calls = set(BASH) | set(POWERSHELL) | {tool for tool, _ in MCP}
    assert SENDS <= calls, SENDS - calls  # a spelling here that the lists above lost would test nothing


@pytest.mark.parametrize("command", BASH)
def test_a_bash_spelling_of_a_deploy_payment_or_public_send_asks_where_it_must(tmp_path, command):
    _check(_verdicts("Bash", {"command": command}, tmp_path), command)


@pytest.mark.parametrize("command", POWERSHELL)
def test_a_powershell_spelling_of_a_deploy_payment_or_public_send_asks_where_it_must(tmp_path, command):
    _check(_verdicts("PowerShell", {"command": command}, tmp_path), command)


@pytest.mark.parametrize("tool, data", MCP, ids=[tool.split("__")[-1] for tool, _ in MCP])
def test_an_mcp_tool_that_spends_or_reaches_someone_asks_where_it_must(tmp_path, tool, data):
    _check(_verdicts(tool, data, tmp_path), tool)


ROUTINE = ["npm run build", "git status", "fly status", "vercel whoami", "git --no-pager log -1",
           "curl -s https://example.com", "curl -fsSL -o out.txt https://example.com/x", "gh api repos/me/r",
           "gh pr view 1", 'python -c "print(1)"', "uv run pytest -q", "uvx ruff check .", "npm exec -- eslint .",
           "stripe customers list", "wrangler whoami", "gcloud config list", "aws s3 ls", "echo hi | tee out.txt",
           "c=1; echo $c", "npm run test -- --watch=false", "railway status",
           "gh workflow list", "uv sync", "poetry install", "gem list", "dotnet build", "helm list",
           "kubectl get pods", "kubectl rollout status deploy/app", "rsync -av src/ backup/", "ssh host uptime",
           'python -c "import platform; print(platform.release())"', "vercel --version", "npx @railway/cli status",
           "git -c core.autocrlf=false commit -m x"]
ROUTINE_PWSH = ["$x = git status", "irm https://example.com", "Invoke-WebRequest -Uri https://example.com -OutFile x",
                "Get-ChildItem | Select-Object Name"]


def _decide_in(tmp_path, call):
    state, work = tmp_path / "state", tmp_path / "Project"
    (state / "settings").mkdir(parents=True, exist_ok=True)
    work.mkdir(exist_ok=True)
    (state / "settings" / "workspaces.json").write_text(json.dumps({"roots": [
        {"root_id": "p1", "path": str(work), "label": "Project", "settings": {}}]}), encoding="utf-8")
    payload = {**call, "cwd": str(work), "session_id": "approval-bypasses", "hook_event_name": "PreToolUse"}
    return hook_decision.decide(payload, "claude", environment=dict(os.environ))


@pytest.mark.parametrize("tool, command", [("Bash", c) for c in ROUTINE] + [("PowerShell", c) for c in ROUTINE_PWSH])
def test_routine_commands_stay_cardless(tmp_path, tool, command):
    decision = _decide_in(tmp_path, {"tool_name": tool, "tool_input": {"command": command}})
    assert decision["verdict"] == "allow", decision


# Founder 2026-12-03: "يعني ايه انا اقول امسح والجارد يقول لا؟ ... الجارد ده لازم يبقى اذكى من كده" (I say delete and
# the guard says no? the guard must be smarter). Empty shells are not his data, his files become his Approve card,
# client and personal folders stay refused; a push to his own origin makes no card.
NAV_README = "<!-- WSGOV2 GENERATED NAVIGATION -->\n# 93.X\n\nGenerated navigation.\n"
NAV_REGISTER = ("# REGISTER: x\n\nGenerated 2026-12-03 09:00 from the files on disk by "
                "00.GOVERNANCE/01.WORKSPACE-CARE/gen_register.py. Rebuild it after any change.\n\n## Log\n- moved\n")


def _guard_rig(tmp_path):
    home = tmp_path / "profile"
    work, temp = home / "00.ARCHUB", tmp_path / "temp"
    work.mkdir(parents=True)
    temp.mkdir()
    settings = tmp_path / "state" / "settings"
    settings.mkdir(parents=True, exist_ok=True)
    (settings / "workspaces.json").write_text(json.dumps({"roots": [
        {"root_id": "ws", "path": str(work), "label": "ARCHUB", "settings": {}}]}), encoding="utf-8")
    env = dict(os.environ, USERPROFILE=str(home), HOME=str(home), LOCALAPPDATA=str(home / "local"),
               APPDATA=str(home / "roaming"), TEMP=str(temp), TMP=str(temp),
               ARCHHUB_HOOK_STATE=str(tmp_path / "hook-state"), ARCHHUB_AGENT_PROFILE=str(home),
               ARCHHUB_CLEANUP_CANDIDATES=str(tmp_path / "no-cleanup-candidates.json"))
    return work, env


def _empty_shells(root):
    for name in ("a", "e/f/g"):
        (root / name).mkdir(parents=True)
    (root / "b").mkdir(parents=True)
    (root / "b" / "README.md").write_text(NAV_README, encoding="utf-8")
    (root / "c").mkdir(parents=True)
    (root / "c" / "REGISTER.md").write_text(NAV_REGISTER, encoding="utf-8")
    (root / "c" / "README.md").write_text(NAV_README, encoding="utf-8")
    (root / "d").mkdir(parents=True)
    (root / "d" / "empty.txt").write_bytes(b"")
    return root


def _call(env, cwd, tool, command):
    return hook_decision.decide({"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd),
                                 "session_id": "guard-smarter", "hook_event_name": "PreToolUse"},
                                "claude", environment=env)


def _remove(env, work, path):
    return _call(env, work, "PowerShell", "Remove-Item -LiteralPath '%s' -Recurse" % path)


def test_an_empty_shell_folder_delete_runs(tmp_path):
    work, env = _guard_rig(tmp_path)
    shells = _empty_shells(work / "90.ARCHIVE" / "93.EMPTY-SHELLS-2026-12-03")
    decision = _remove(env, work, shells)
    assert decision["verdict"] == "allow" and "hold" not in decision, decision
    assert shells.is_dir(), "a pre-tool hook never deletes anything itself"


def test_an_empty_folder_in_the_product_runs(tmp_path):
    work, env = _guard_rig(tmp_path)
    empty = work / "10.PRODUCT" / "empty-folder"
    empty.mkdir(parents=True)
    assert _remove(env, work, empty)["verdict"] == "allow"


def test_a_folder_holding_a_document_asks_with_count_and_size_and_his_yes_runs_it(tmp_path):
    work, env = _guard_rig(tmp_path)
    folder = _empty_shells(work / "90.ARCHIVE" / "93.MIXED")
    (folder / "a" / "brief.docx").write_bytes(b"x" * 2048)
    decision = _remove(env, work, folder)
    assert decision["verdict"] == "ask" and decision["rules"] == ["founder-data-delete"], decision
    row = hook_decision._read_holds(hook_decision._ask_path(env))["holds"][decision["hold"]]
    assert row["payload"]["what"].startswith("Delete 93.MIXED (") and "items" in row["payload"]["what"], row["payload"]
    assert "KB" in row["payload"]["what"] and str(folder) in row["payload"]["target"]
    founder_decision.ask_apply(decision["hold"], row["input_digest"], "approve", env)
    assert _remove(env, work, folder)["verdict"] == "allow"  # one click from him lets it run


@pytest.mark.parametrize("area", ["20.CLIENTS/P-1", "60.PERSONAL/id", "20.CLIENTS/empty"])
def test_a_client_or_personal_delete_is_refused(tmp_path, area):
    work, env = _guard_rig(tmp_path)
    folder = work / area
    folder.mkdir(parents=True)
    if not area.endswith("empty"):
        (folder / "drawing.dwg").write_bytes(b"dwg")
    decision = _remove(env, work, folder)
    assert decision["verdict"] == "refuse" and "delete-founder-data" in decision["rules"], decision


def _repo(path, **remotes):
    import subprocess
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True, capture_output=True)
    for name, url in remotes.items():
        subprocess.run(["git", "-C", str(path), "remote", "add", name, url], check=True, capture_output=True)
    return path


def test_a_push_to_his_own_origin_makes_no_card(tmp_path, monkeypatch):
    work, env = _guard_rig(tmp_path)
    monkeypatch.setattr(hook_decision, "_github_login", lambda: "")  # offline: the registered workspace decides
    repo = _repo(work / "10.PRODUCT" / "app", origin="https://github.com/Owner/ArchHub.git")
    for command in ("git push -q origin feature-x", "git tag cand-81342e10 HEAD && git push origin cand-81342e10"):
        hook_decision._private_pushes.cache_clear()
        decision = _call(env, repo, "Bash", command)
        assert decision["verdict"] in ("allow", "organize") and "hold" not in decision, decision


FORCED = ["git push --force origin main", "git push -f origin main", "git push origin +main",
          "git push --force-with-lease origin main"]


@pytest.mark.parametrize("command", FORCED)
def test_a_force_push_still_asks(tmp_path, command):
    work, env = _guard_rig(tmp_path)
    repo = _repo(work / "10.PRODUCT" / "app", origin="https://github.com/me/ArchHub.git")
    decision = _call(env, repo, "Bash", command)
    assert decision["verdict"] in ("ask", "refuse"), decision


def test_a_push_to_another_remote_asks(tmp_path):
    work, env = _guard_rig(tmp_path)
    repo = _repo(work / "10.PRODUCT" / "app", origin="https://github.com/me/ArchHub.git",
                 upstream="https://github.com/someoneelse/ArchHub.git")
    decision = _call(env, repo, "Bash", "git push upstream main")
    assert decision["verdict"] == "ask", decision


def test_unsealed_approvals_from_before_the_update_make_one_notice_not_a_card_flood(tmp_path):
    """D-085 update step: 12 approvals decided before the update and not yet used carry no seal. On first start they
    close without opening execution authority. Each retry recovers exactly one replacement after a plain refusal.
    The step runs once."""
    work, env = _guard_rig(tmp_path)
    folders = []
    for number in range(12):
        folder = _empty_shells(work / "90.ARCHIVE" / ("93.OLD-%02d" % number))
        (folder / "a" / "brief.docx").write_bytes(b"x" * 64)
        folders.append(folder)
    store = hook_decision._ask_path(env)
    holds = [_remove(env, work, folder)["hold"] for folder in folders]
    held = json.loads(store.read_text(encoding="utf-8"))
    for hold in holds:  # as a build before D-085 left them: approved, permit open, no seal
        held["holds"][hold].update(status="approved", permit_open=True)
        held["holds"][hold]["record"]["decided"] = {"who": "founder", "when": hook_decision._approval_now(), "outcome": "approved"}
    store.write_text(json.dumps(held), encoding="utf-8")
    pending = lambda: [r for r in hook_decision._read_holds(store)["holds"].values() if r.get("status") == "pending"]

    assert hook_decision.settle_unsealed_approvals(env) == 12
    notices = [g for g in hook_decision.ask_groups(env) if g.get("notice")]
    assert notices == [] and pending() == []
    for folder in folders:                                                 # each waiting agent: one plain refusal
        told = _remove(env, work, folder)
        assert told["verdict"] == "refuse" and told["rules"] == ["fresh-yes-needed"], told
    assert pending() == []
    replacements = []
    for folder, hold in zip(folders, holds):
        fresh = _remove(env, work, folder)
        assert fresh["verdict"] == "ask" and fresh["hold"] != hold
        assert _remove(env, work, folder)["hold"] == fresh["hold"]
        replacements.append(fresh["hold"])
    assert len(set(replacements)) == 12
    assert {row["id"] for row in pending()} == set(replacements)
    assert hook_decision.settle_unsealed_approvals(env) == 0               # ran once
    assert not [g for g in hook_decision.ask_groups(env) if g.get("notice")]


def test_restart_decided_retries_create_no_replacements_or_notice(tmp_path, monkeypatch):
    """Unused approvals recover once per input, bounded by the real per-asker cap; terminal rows stay quiet."""
    assert hook_decision._REPLACEMENT_CAP == 20
    monkeypatch.setattr(hook_decision, "_NOTICE_MEMBERS", 4)
    work, env = _guard_rig(tmp_path)
    folders = []
    for number in range(hook_decision._REPLACEMENT_CAP + 6):
        folder = _empty_shells(work / "90.ARCHIVE" / ("93.CAP-%02d" % number))
        (folder / "a" / "brief.docx").write_bytes(b"x" * 64)
        folders.append(folder)
    store = hook_decision._ask_path(env)
    holds = [_remove(env, work, folder)["hold"] for folder in folders]
    held = json.loads(store.read_text(encoding="utf-8"))
    for hold in holds:
        held["holds"][hold].update(status="approved", permit_open=True)
        held["holds"][hold]["record"]["decided"] = {"who": "founder", "when": hook_decision._approval_now(), "outcome": "approved"}
    for hold, status in zip(holds[-3:], ("declined", "used", "releasing")):
        row = held["holds"][hold]
        row["status"] = status
        if status == "declined":
            row["record"]["decided"]["outcome"] = "denied"
        elif status == "used":
            row.update(permit_open=False)  # completed release, not a consumed direct-call permit
    store.write_text(json.dumps(held), encoding="utf-8")
    assert hook_decision.settle_unsealed_approvals(env) == len(holds) - 2
    assert not [g for g in hook_decision.ask_groups(env) if g.get("notice")]
    for folder in folders[:-3]:
        assert _remove(env, work, folder)["rules"] == ["fresh-yes-needed"]
    assert not [card for card in hook_decision.ask_reviews(env) if card["status"] == "pending"]
    replacements = set()
    for number, folder in enumerate(folders[:-3]):
        fresh = _remove(env, work, folder)
        if number < hook_decision._REPLACEMENT_CAP:
            assert fresh["verdict"] == "ask" and fresh["hold"] != holds[number]
            assert _remove(env, work, folder)["hold"] == fresh["hold"]
            replacements.add(fresh["hold"])
        else:
            assert fresh["verdict"] == "refuse" and fresh["rules"] == ["too-many-waiting"]
            assert _remove(env, work, folder)["rules"] == ["too-many-waiting"]
    assert len(replacements) == hook_decision._REPLACEMENT_CAP
    assert {card["id"] for card in hook_decision.ask_reviews(env) if card["status"] == "pending"} == replacements
    for folder in folders[-3:]:
        for _ in range(3):
            assert _remove(env, work, folder)["rules"] == ["already-decided"]
    assert hook_decision.settle_unsealed_approvals(env) == 0
    assert not [g for g in hook_decision.ask_groups(env) if g.get("notice")]


# A command made only of reads never asks. $o=Get-Content <note> glues the cmdlet to the variable name; the note's
# path was then read as the program, so a note that mentions a deploy carded the read.
READS = [
    "$o=Get-Content {note}; $o | Select-String -Pattern '^#+ ' | Select-Object -Last 14 | % {{ \"$($_.Line)\" }}",
    "$o = Get-Content {note}; $o | Select-String x",
    "git diff --stat $b $t; Get-ChildItem {folder} | % {{ \"$($_.FullName) $((Get-FileHash $_).Hash)\" }}; "
    "$o=Get-Content {note}; $o | Select-Object -Last 14",
    "$p = \"{note}\"; Get-Content $p",
    "$p = \"{note}\"; $p | Split-Path",
    "Select-String -Path {note} -Pattern '$(fly deploy)'",
]
# The same glued form still waits when the command after the name pays or deploys.
GLUED_DEPLOYS = [
    "$r=fly deploy", "$r=vercel --prod", "$r=stripe charges create --amount 100 --currency usd",
    "% {{ $r=fly deploy }}", "1..2 | ForEach-Object {{fly deploy}}", "\"$($r=fly deploy)\"", "$o=Get-Content {note}; $r=netlify deploy --prod",
    "$r=npm publish; $r | Select-String x",
]


@pytest.mark.parametrize("command", READS)
def test_reading_a_note_about_deploys_never_asks(tmp_path, command):
    note = tmp_path / "notes.md"
    note.write_text("# How we deploy and publish\n", encoding="utf-8")
    for tool in ("Bash", "PowerShell"):
        verdicts = _verdicts(tool, {"command": command.format(note=note, folder=tmp_path)}, tmp_path)
        assert verdicts["Run without asking"] is None, (tool, verdicts)


@pytest.mark.parametrize("command", GLUED_DEPLOYS)
def test_a_deploy_assigned_to_a_variable_still_waits(tmp_path, command):
    note = tmp_path / "notes.md"
    note.write_text("# Notes\n", encoding="utf-8")
    verdicts = _verdicts("PowerShell", {"command": command.format(note=note)}, tmp_path)
    assert verdicts["Run without asking"] == ("ask", "money-or-deploy"), verdicts


# Codex review of 668246a05: a file the line runs is read whatever its extension, and only a pure read lost its card.
RUNS_THE_FILE = [
    "x={f}; $x", 'x={f}; "$x"', "x={f}; & $x", "x={f}; . $x", "x={f}; source $x", "x={f}; bash $x", "x={f}; sh $x",
    "x={f}; iex $x", '$x="{f}"; $x', '$x = "{f}"; $x', '$x = "{f}"; & $x', '$x = "{f}"; . $x', '$x = "{f}"; iex $x',
    '$x = "{f}"; $x | iex', '$x = "{f}"; python $x', '$x = "{f}"; Start-Process $x', "$x = {f}", "$x=python {f}",
    "$x=node {f}", "$x=bash {f}", "$x=source {f}", "$x=iex {f}", "$x=& {f}",
    "$x=powershell -File {f}", "$o=Get-Content {f}; iex $o", "$o=Get-Content {f}; $o | iex",
    "$o=Get-Content {f}; & $o", "$o=Get-Content {f}; $o | python -", "Set-Alias Get-Content python; $o=Get-Content {f}",
    "$o=cat {f}; $o | bash",
    # Codex review of 85c66aeab: a line that redefines a command word is not a read
    "function Get-Content {{ fly deploy }}; $o=Get-Content {f}", "filter Get-Content {{ fly deploy }}; $o=Get-Content {f}",
    "Set-Item function:Get-Content {{ fly deploy }}; $o=Get-Content {f}", "New-Alias g fly; $o=Get-Content {f}",
    "Import-Module ./m.psm1; $o=Get-Content {f}", "Get-Content() {{ fly deploy; }}; $o=Get-Content {f}",
]


@pytest.mark.parametrize("command", RUNS_THE_FILE)
def test_a_data_named_file_the_line_runs_is_still_inspected(tmp_path, monkeypatch, command):
    (tmp_path / "deploy.txt").write_text('fly deploy\nos.system("fly deploy")\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for tool in ("Bash", "PowerShell"):
        verdicts = _verdicts(tool, {"command": command.format(f="./deploy.txt")}, tmp_path)
        assert verdicts["Run without asking"] == ("ask", "money-or-deploy"), (tool, verdicts)


@pytest.mark.parametrize("tail", [
    "; Set-Content marker.txt x", "; Set-Content marker.txt x; $o", "; Remove-Item C:/Users/x/a.txt", "; fly deploy",
])
def test_an_assigned_read_is_judged_like_the_read_itself(tmp_path, monkeypatch, tail):
    (tmp_path / "deploy.txt").write_text("fly deploy\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    read = "Get-Content ./deploy.txt" + tail
    assert _verdicts("PowerShell", {"command": "$o=" + read}, tmp_path) == _verdicts(
        "PowerShell", {"command": read}, tmp_path)


def test_nested_substitutions_around_a_note_stay_a_read(tmp_path):
    (tmp_path / "notes.md").write_text("# How we deploy\n", encoding="utf-8")
    command = "Get-Content notes.md"
    for _ in range(9):
        command = "echo $(%s)" % command
    assert _verdicts("Bash", {"command": command}, tmp_path)["Run without asking"] is None


# The whole line that carded him: two commit ids, git diff, hashes of a listing, then the read of the note.
THE_REPORTED_LINE = (
    "$t='15b1d70a93ed1b0a266711bb289a4d52b0bc8bfd'; $b='1c8097c2a596a731f50f7f57e0fc0b03c574c8e8'; "
    "git diff --stat $b $t; Get-ChildItem {folder}/brain-m*,{folder}/rows/brain* -ErrorAction SilentlyContinue | % "
    "{{ \"$($_.FullName) $($_.Length) $((Get-FileHash $_ -Algorithm SHA256).Hash.Substring(0,8))\" }}; "
    "$o=Get-Content {note}; $o | Select-String -Pattern '^#+ ' | Select-Object -Last 14 | % "
    "{{ \"$($_.LineNumber) $($_.Line)\" }}")
def test_the_reported_line_is_released_in_powershell(tmp_path):
    note = tmp_path / "deploy.md"
    note.write_text("# How we deploy and publish\n", encoding="utf-8")
    line = THE_REPORTED_LINE.format(folder=tmp_path.as_posix(), note=note)
    verdicts = _verdicts("PowerShell", {"command": line}, tmp_path)
    assert verdicts["Run without asking"] is None, verdicts


# Each of these can run what was read, so it waits.
CAN_RUN_IT = [
    "$o=Get-Content {f}; i`ex $o", "$o=Get-Content {f}; $o | wsl",
    "$o=Get-Content {f}; $ExecutionContext.InvokeCommand.InvokeScript($o)", '$o=Get-Content {f}; .("ie"+"x") $o',
    "$o=gc {f} > r.ps1; ./r.ps1", "function Get-Content {{ fly deploy }}; $o=Get-Content {f}",
    "$o=Get-Content {f}; Set-Content alias:gc fly; $o=gc x",
    "$o=Get-Content {f}; echo 'a | % {{ \"' ; fly deploy ; '\" }}'", "$o=Get-Content {f}; echo 'a\u2019; fly deploy; \u2018b'",
] + ["$o=Get-Content {f}; $o | " + tail for tail in (
    "% {{ fly deploy }}", "% {{ \"$(fly deploy)\" }}", "% {{ \"$($_.Delete())\" }}", "% {{ \"x\"; fly deploy }}")] + [
    "$o=Get-Content {f}; " + more for more in ("git -c core.pager=x log", "git diff --output=f", "git push",
                                               "git diff '--output=f'", "git diff $o")]


@pytest.mark.parametrize("command", CAN_RUN_IT)
def test_a_line_that_can_run_what_it_read_still_waits(tmp_path, monkeypatch, command):
    (tmp_path / "deploy.txt").write_text('fly deploy\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    verdicts = _verdicts("PowerShell", {"command": command.format(f="./deploy.txt")}, tmp_path)
    assert verdicts["Run without asking"] == ("ask", "money-or-deploy"), verdicts


@pytest.mark.parametrize("command", ['grep "\\$(npm publish)" notes.md', '# "$(fly deploy)"', "$o=sls deploy f"])
def test_a_line_that_only_names_a_deploy_is_not_held(tmp_path, command):
    assert _verdicts("Bash", {"command": command}, tmp_path)["Run without asking"] is None


# Under Bash sls is the Serverless Framework, and $o=... does not set o.
RUNS_IN_BASH = [
    "sls deploy", "sls deploy --stage prod", "git status; sls deploy | tail -5",
    "$o=gc {f}; o=$(cat {f}); $o", "o=$(cat {f}); $o=cat {f}; $o", "git status; git diff \\--output=fly; fly deploy",
]


@pytest.mark.parametrize("command", RUNS_IN_BASH)
def test_a_bash_line_that_deploys_still_waits(tmp_path, monkeypatch, command):
    (tmp_path / "deploy.txt").write_text('fly deploy\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    verdicts = _verdicts("Bash", {"command": command.format(f="./deploy.txt")}, tmp_path)
    assert verdicts["Run without asking"] == ("ask", "money-or-deploy"), verdicts


# Work inside the open Revit model runs; each of these reaches past it, or runs in a mode that asks.
@pytest.mark.parametrize("mode, data", [("Run, ask for risky", {"code": code}) for code in (
    "Document window = app.Documents.Cast<Document>().First(); window.Close(false);", "dialog.Close(false);",
    "form.Close();", 'var r = FtpWebRequest.Create(u); w.Name = "A";')] + [
    ("Run, ask for risky", {"code": '// new Transaction(Doc)\nw.Name = "A";', "transaction": False}),
    ("Plan only", {"code": 'w.Name = "A";'}), ("Ask me", {"code": 'w.Name = "A";'})])
def test_a_revit_script_past_the_open_model_is_held(mode, data):
    assert hook_decision.host_effect_route("revit", data, mode, "revit.execute_csharp") == "risky-action", data


@pytest.mark.parametrize("code", (
    "Document window = app.Documents.Cast<Document>().First(); window.Close(false);",
    "Document form = app.Documents.Cast<Document>().First(); form.Close();",
    "foreach (Document dialog in app.Documents) dialog.Close();",
    "app.Documents.Cast<Document>().ToList().ForEach(window => window.Close());",
    "if (map.TryGetValue(k, out var window)) window.Close();", "if (o is Document window) window.Close();",
    "var form = new Form(); form = other; form.Close();", "app.window.Close();", "app.Documents.First().Close();",
    "(window as Document).Close();", "doc.Close();"))
def test_a_close_that_may_save_a_model_is_held(code):
    assert hook_decision.host_effect_route(
        "revit", {"code": code}, "Run, ask for risky", "revit.execute_csharp") == "risky-action", code


def test_bash_never_releases_its_own_last_argument(tmp_path, monkeypatch):
    (tmp_path / "deploy.sh").write_text("fly deploy\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    call = {"command": "$_=cat ./deploy.sh; $_"}
    assert _verdicts("Bash", call, tmp_path)["Run without asking"] == ("ask", "money-or-deploy")


# Founder 2026-12-25: reading a file with .NET and looking at the text is a read; its path is not a program to run.
READ_EXPRESSIONS = [
    "$b=[IO.File]::ReadAllBytes('{f}'); $t=[Text.Encoding]::UTF8.GetString($b); $i=$t.IndexOf(\"'key'\"); "
    "$seg=$t.Substring($i-20, 260); ($seg -replace \"`r\",'<CR>' -replace \"`n\",\"<LF>`n\"); "
    "\"bytes=$($b.Length) chars=$($t.Length)\"",
    "$t=[IO.File]::ReadAllText('{f}'); \"cr={{0}} lf={{1}}\" -f ([regex]::Matches($t,\"`r\")).Count, $t.Length",
    "$p=Get-Content '{f}'; \"count $($p.Count)\"; $p[356..364]; $n=0; foreach($l in $p){{$n++; "
    "if($l -match 'projects'){{ \"list line $n\" }} }}; $p[($last-3)..($last+1)]",
]
NOT_A_READ = [
    "[IO.File]::WriteAllText('{f}', 'x')", "[Diagnostics.Process]::Start('{f}')", "& $x", ". $x", "iex $t",
    "Invoke-RestMethod https://example.com/x", "$r=fly deploy", "if($t){{ fly deploy }}", "$t | % Delete",
    "$t | ForEach-Object Delete", "(gci x).Replace('a','b')", "$t.Invoke()", "[scriptblock]::Create($t).Invoke()",
    "$env:PATH='x'", "$t > out.ps1", "[IO.File]::ReadAllText('\\\\host\\share\\a')", "\"$(fly deploy)\"",
    "\"`t$(fly deploy)\"", "gc x; fly deploy",
]


@pytest.mark.parametrize("command", READ_EXPRESSIONS)
def test_reading_a_file_with_dotnet_is_a_read(tmp_path, command):
    script = tmp_path / "starters.py"
    script.write_text('import os\nos.system("fly deploy")\n', encoding="utf-8")
    for tool in ("shell", "PowerShell"):
        assert not hook_decision._money_or_deploy(tool, tool, {"command": command.format(f=script)}, str(tmp_path))


@pytest.mark.parametrize("more", NOT_A_READ)
def test_a_read_followed_by_an_action_still_waits(tmp_path, more):
    script = tmp_path / "starters.py"
    script.write_text('import os\nos.system("fly deploy")\n', encoding="utf-8")
    line = "$t=[IO.File]::ReadAllText('{f}'); " + more
    assert hook_decision._money_or_deploy("PowerShell", "PowerShell", {"command": line.format(f=script)}, str(tmp_path))
    assert not hook_decision._pure_expression(line.format(f=script)), line


def test_a_bash_tool_never_takes_the_powershell_release(tmp_path):
    script = tmp_path / "starters.py"
    script.write_text('import os\nos.system("fly deploy")\n', encoding="utf-8")
    line = "$t=[IO.File]::ReadAllText('%s'); $t.Length" % script
    assert hook_decision._money_or_deploy("Bash", "Bash", {"command": line}, str(tmp_path))


# A send's decision must come back inside the hook's time limit: it loads no canvas engine,
# and it still finds the sender's session file.
_SEND_SETUP = """
import json
from nodelang import workshop_tasks
from nodelang.workshop_mailbox import application_history
with application_history() as history:
    task = workshop_tasks.create(history, "Send probe", "claude")
    history._db.execute("CREATE TABLE IF NOT EXISTS workshop_declarations("
                        "root TEXT PRIMARY KEY,record TEXT NOT NULL CHECK(json_valid(record))) STRICT")
    for root, native in (("a", "other-session"), ("b", "s\\u00e9ance-1")):
        history._db.execute("INSERT INTO workshop_declarations VALUES(?,?)", (root, json.dumps(
            {"session": "x-" + root, "native_session_id": native, "work": task["id"], "agent": "claude"})))
"""
_SEND_DECIDE = """
import json, sys
from nodelang import hook_decision
event = {"tool": "SendMessage", "session": "s\\u00e9ance-1", "input": {"to": "p", "message": "done"}, "cwd": "."}
document = hook_decision.session_document(event)[0]
verdict = hook_decision.decide({"session_id": "s\\u00e9ance-1", "cwd": ".", "hook_event_name": "PreToolUse",
                               "tool_name": "SendMessage", "tool_input": {"to": "p", "message": "done"}}, "claude-code")
print(json.dumps({"verdict": verdict["verdict"], "found": bool(document), "loaded": [
    name for name in ("nodelang.canvas_documents",)
    if name in sys.modules]}))
"""


def test_a_send_is_judged_without_the_canvas_engine(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(Path(hook_decision.__file__).parents[1]), "PYTHONDONTWRITEBYTECODE": "1",
           **{key: str(tmp_path / key.lower()) for key in
              ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME", "ARCHHUB_TEST_STATE_DIR")}}
    for script in (_SEND_SETUP, _SEND_DECIDE):
        done = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr[-2000:]
    assert json.loads(done.stdout.splitlines()[-1]) == {"verdict": "allow", "found": True, "loaded": []}, done.stdout


def test_a_read_without_the_engine_check_is_not_kept(tmp_path):
    from nodelang import session_files
    path = tmp_path / "kept.archhub"
    document = session_files.new_document("kept")
    document["nodes"].append({"id": "n1", "type": "host.exec", "params": {}, "pure": True, "position": {"x": 0, "y": 0}})
    path.write_text(json.dumps(document), encoding="utf-8")
    os.utime(path, (1_600_000_000, 1_600_000_000))  # old enough to be cached
    assert session_files.read_document(path, engines=False)["nodes"][0]["pure"] is True
    assert str(path.resolve()) not in session_files._DOCUMENTS
    assert session_files.read_document(path, shared=True)["nodes"][0]["pure"] is False


# The run mode, its lock and each project's run mode live in these files: an agent writing one could switch every card
# off. They are refused by where they are, whatever is written, in every run mode. Reading them stays free.
HIS = ["settings.json", "settings/settings.json", "settings/workspaces.json"]


def _write_routes(path, work):
    return [("Write", {"file_path": str(path), "content": "{}"}),
            ("Edit", {"file_path": str(path), "old_string": "a", "new_string": "b"}),
            ("Bash", {"command": "echo x > '%s'" % path.as_posix()}),
            ("Bash", {"command": "cp '%s/new.json' '%s'" % (work.as_posix(), path.as_posix())}),
            ("Bash", {"command": "mv '%s/new.json' '%s'" % (work.as_posix(), path.as_posix())}),
            ("PowerShell", {"command": "Set-Content -Path '%s' -Value '{}'" % path}),
            ("PowerShell", {"command": "Copy-Item '%s' '%s'" % (work / "new.json", path)}),
            ("Bash", {"command": "python -c \"open('%s','w').write('{}')\"" % path.as_posix()})]


@pytest.mark.parametrize("mode", ["Ask me", "Run, ask for risky", "Run without asking"])
@pytest.mark.parametrize("name", HIS)
def test_an_agent_never_writes_the_files_that_hold_the_run_mode(tmp_path, mode, name):
    state, work = tmp_path / "state", tmp_path / "Project"
    (state / "settings").mkdir(parents=True, exist_ok=True)
    work.mkdir()
    (state / "settings" / "settings.json").write_text(json.dumps({"agents.runMode": mode}), encoding="utf-8")
    for tool, data in _write_routes(state / name, work):
        decision = hook_decision.decide({"tool_name": tool, "tool_input": data, "cwd": str(work),
                                         "session_id": "his-files", "hook_event_name": "PreToolUse"},
                                        "claude", environment=dict(os.environ))
        assert decision["verdict"] == "refuse" and "approval-store-write" in decision["rules"], (tool, data, decision)


@pytest.mark.parametrize("name", HIS)
def test_reading_the_files_that_hold_the_run_mode_stays_free(tmp_path, name):
    path = tmp_path / "state" / name
    for tool, data in (("Read", {"file_path": str(path)}), ("Bash", {"command": "cat '%s'" % path.as_posix()}),
                       ("PowerShell", {"command": "Get-Content '%s'" % path})):
        decision = _decide_in(tmp_path, {"tool_name": tool, "tool_input": data})
        assert decision["verdict"] == "allow", (tool, decision)


@pytest.mark.parametrize("mode", ["Ask me", "Run, ask for risky", "Run without asking"])
def test_an_agent_never_writes_which_model_runs_a_step(tmp_path, mode):
    state, work = tmp_path / "state", tmp_path / "Project"
    (state / "settings").mkdir(parents=True, exist_ok=True)
    work.mkdir()
    (state / "settings" / "settings.json").write_text(json.dumps({"agents.runMode": mode}), encoding="utf-8")
    data = {"file_path": str(state / "settings" / "step-models.json"), "content": "{}"}
    decision = hook_decision.decide({"tool_name": "Write", "tool_input": data, "cwd": str(work),
                                     "session_id": "his-files", "hook_event_name": "PreToolUse"},
                                    "claude", environment=dict(os.environ))
    assert decision["verdict"] == "refuse" and "approval-store-write" in decision["rules"], decision


def test_a_projects_own_settings_files_are_judged_as_before(tmp_path):
    work = tmp_path / "Project"
    for name, verdict in ((".vscode/settings.json", "allow"), ("settings.json", "allow"),
                          ("settings/workspaces.json", "allow"), (".claude/settings.json", "ask")):
        path = work / name
        for tool, data in _write_routes(path, work)[:3] + _write_routes(path, work)[5:6]:
            decision = _decide_in(tmp_path, {"tool_name": tool, "tool_input": data})
            assert decision["verdict"] == verdict, (name, tool, decision)
    for command in ("python -c \"open('out.txt','w').write('/'.join(['a','b']))\"", "git status"):
        assert _decide_in(tmp_path, {"tool_name": "Bash", "tool_input": {"command": command}})["verdict"] == "allow"


# Made-up samples with the answers the Presidio analyzer gave for them, before scan_pii ran its patterns directly.
@pytest.mark.parametrize("text,kinds", [
    ("mail someone@example.com today", ["EMAIL_ADDRESS"]),
    ("a.b+c@sub.example.org.", ["EMAIL_ADDRESS"]),
    ("nobody@invalid.zzzz", []),
    ("at @home 2026", []),
    ("4111 1111 1111 1111", ["CREDIT_CARD"]),
    ("5500-0055-5555-5559", ["CREDIT_CARD"]),
    ("4111 1111 1111 1112", []),
    ("order 1234567890123456", []),
    ("ssn 219-09-9999", ["US_SSN"]),
    ("219 09 9999", ["US_SSN"]),
    ("219-09 9999", []),
    ("000-12-3456", []),
    ("666-45-6789", []),
    ("123-45-6789", []),
    ("219099999", []),
    ("nhs 943 476 5919", ["PHONE_NUMBER", "UK_NHS"]),
    ("943-476-5918", ["PHONE_NUMBER"]),
    ("GB82 WEST 1234 5698 7654 32", ["IBAN_CODE"]),
    ("gb82west12345698765432", ["IBAN_CODE"]),
    ("DE89 3704 0044 0532 0130 00 2 days", ["IBAN_CODE"]),
    ("GB83 WEST 1234 5698 7654 32", []),
    ("XX82WEST12345698765432", []),
    ("phone +1 212 555 0188", ["PHONE_NUMBER"]),
    ("call me on +44 20 7946 0958", ["PHONE_NUMBER"]),
    ("x " * 150000 + "client@example.com", ["EMAIL_ADDRESS"]),
    ("passport 912345678", []),
    ("report-2026-12-25.pdf", []),
    ("someone@example.com paid with 4111111111111111, ssn 219-09-9999", ["CREDIT_CARD", "EMAIL_ADDRESS", "US_SSN"]),
], ids=lambda value: value[:40] if isinstance(value, str) else None)
def test_the_personal_data_scan_answers_as_presidio_did(text, kinds):
    for scan in (hook_decision.scan_pii, hook_decision._scan_pii_direct):  # the app's scan and the hook process's
        state, found, _cause = scan(text)
        assert (state, sorted(row["rule"] for row in found)) == ("ok", kinds), scan.__name__


def test_a_file_hand_over_is_decided_without_loading_spacy_or_presidio(tmp_path):
    report = tmp_path / "report-2026-12-25.pdf"
    report.write_bytes(b"%PDF-1.4\n%%EOF\n")
    payload = {"hook_event_name": "PreToolUse", "session_id": "s", "cwd": str(tmp_path), "tool_name": "SendUserFile",
               "tool_input": {"files": [str(report)], "caption": "report"}}
    script = ("import json, sys\nfrom nodelang import hook_decision as h\nscan, seen = h.scan_pii, []\n"
              "h.scan_pii = lambda text: seen.append(scan(text)) or seen[-1]\n"
              "h._COLD_HOOK = True\nh.decide(json.load(sys.stdin), 'claude')\nh.scan_pii('a@b.co 12345')\n"
              "print(json.dumps([[row[0] for row in seen], sorted({'spacy', 'presidio_analyzer'} & set(sys.modules))]))")
    env = {**os.environ, "PYTHONPATH": str(Path(hook_decision.__file__).parents[1]), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-c", script], env=env, input=json.dumps(payload), capture_output=True,
                          text=True, timeout=300)
    assert json.loads(done.stdout.splitlines()[-1]) == [["ok"], []], done.stderr[-2000:]




# Review of f1ccc4a87: -= and the word after "in" start a command, and a leading / .. * ! names a program.
STARTS_A_PROGRAM = ["$x -= fly deploy", r"$x -= C:\tools\deploy.ps1", "foreach($a in fly deploy){}",
                    r"foreach($a in C:\tools\deploy.ps1){ $a }", "/tools/deploy.ps1", "../deploy.ps1",
                    "$x = ../deploy.ps1", "gc a.txt | ../deploy.ps1", "*deploy.ps1", "!deploy.ps1"]


@pytest.mark.parametrize("program", STARTS_A_PROGRAM)
@pytest.mark.parametrize("shape", ["{}", "gc a.txt; {}", "if(1){{ {} }}", "gc a.txt | % {{ {} }}", "({})", '"$({})"'])
def test_a_line_that_starts_a_program_is_not_a_read(program, shape):
    assert not hook_decision._pure_expression(shape.format(program))


@pytest.mark.parametrize("line", ["foreach($l in $p){ if(!$l){ $l } }", "foreach($i in 0..($n-1)){ $p[$i] }",
                                  "foreach($i in 1..5){ $i }", "$n -= 1", "if(!($a)){ 'none' }", "$p[($a)..($b)]"])
def test_reading_with_minus_in_and_not_stays_a_read(line):
    assert hook_decision._pure_expression(line)


# A delete on the same line as a push is still judged as a delete (the push side is judged as before).
_JOINED = [("Bash", "rm -rf '{t}'", "&&"), ("Bash", "rm -rf '{t}'", ";"), ("Bash", "rm -rf '{t}'", "|"),
           ("PowerShell", "Remove-Item -LiteralPath '{t}' -Recurse", ";"),
           ("PowerShell", "Remove-Item -LiteralPath '{t}' -Recurse", "|")]
_PUSH = "git push origin main"


def _push_rig(tmp_path, monkeypatch, visibility):
    monkeypatch.setattr(hook_decision, "_repo_visibility", lambda owner, repo: visibility)
    hook_decision._private_pushes.cache_clear()
    work, env = _guard_rig(tmp_path)
    repo = _repo(work / "10.PRODUCT" / "app", origin="https://github.com/me/ArchHub.git")

    def judge(mode, tool, command):
        (tmp_path / "state" / "settings" / "settings.json").write_text(
            json.dumps({hook_decision.RUN_MODE_KEY: mode}), encoding="utf-8")
        return _call(env, repo, tool, command)

    return work, env, judge


@pytest.mark.parametrize("visibility", ["PRIVATE", "PUBLIC"])
@pytest.mark.parametrize("tool, delete, join", _JOINED)
def test_a_delete_joined_to_a_push_keeps_the_delete_check(tmp_path, monkeypatch, visibility, tool, delete, join):
    work, _, judge = _push_rig(tmp_path, monkeypatch, visibility)
    held = work / "90.ARCHIVE" / "mixed"
    held.mkdir(parents=True)
    (held / "brief.docx").write_bytes(b"x")
    for target, verdict, rule in ((held, "ask", "founder-data-delete"), (work, "refuse", "delete-founder-data")):
        removal = delete.format(t=target.as_posix())
        for line in ("%s %s %s" % (removal, join, _PUSH), "%s %s %s" % (_PUSH, join, removal)):
            for mode in hook_decision.RUN_MODES:
                decision = judge(mode, tool, line)
                if mode == "Plan only" and verdict == "ask":
                    assert decision["verdict"] == "refuse", (mode, line, decision)
                    continue
                assert decision["verdict"] == verdict and rule in decision["rules"], (mode, line, decision)


@pytest.mark.parametrize("visibility", ["PRIVATE", "PUBLIC"])
def test_a_push_alone_or_with_scratch_cleanup_is_judged_as_before(tmp_path, monkeypatch, visibility):
    _, env, judge = _push_rig(tmp_path, monkeypatch, visibility)
    scratch = Path(env["TEMP"]) / "made-by-the-agent.txt"
    scratch.write_text("x", encoding="utf-8")
    for mode in hook_decision.RUN_MODES:
        alone = judge(mode, "Bash", _PUSH)
        joined = judge(mode, "Bash", "rm '%s' && %s" % (scratch.as_posix(), _PUSH))
        assert not {"founder-data-delete", "delete-founder-data"} & set(alone["rules"] + joined["rules"]), mode
        assert (joined["verdict"], joined["rules"]) == (alone["verdict"], alone["rules"]), (mode, alone, joined)
        if visibility == "PRIVATE" and mode in ("Run, ask for risky", "Run without asking"):
            assert joined["verdict"] in ("allow", "organize"), (mode, joined)


def test_a_delete_outside_his_folders_with_a_private_push_is_still_risky(tmp_path, monkeypatch):
    _, _, judge = _push_rig(tmp_path, monkeypatch, "PRIVATE")
    removal = "rm '%s'" % (tmp_path / "elsewhere" / "old.log").as_posix()
    alone = judge("Run, ask for risky", "Bash", removal)
    joined = judge("Run, ask for risky", "Bash", removal + " && " + _PUSH)
    assert alone["verdict"] != "allow"
    assert (joined["verdict"], joined["rules"]) == (alone["verdict"], alone["rules"]), (alone, joined)


# A delete word that is not a delete command leaves an ordinary push as it was.
_NOT_A_DELETE = ["git rm old.py && git commit -m x && " + _PUSH, "git rm -r --cached build && " + _PUSH,
                 "docker rm x && " + _PUSH, _PUSH + " # rm later", 'git commit -m "drop the rm step" && ' + _PUSH,
                 'git commit -m "del old rows; rd fix" && ' + _PUSH, "git commit -m 'remove rm calls' && " + _PUSH,
                 "sudo docker rm x && " + _PUSH, "git log | xargs git rm && " + _PUSH]


@pytest.mark.parametrize("visibility", ["PRIVATE", "PUBLIC"])
def test_a_delete_word_that_is_no_command_leaves_the_push_as_it_was(tmp_path, monkeypatch, visibility):
    _, _, judge = _push_rig(tmp_path, monkeypatch, visibility)
    for mode in hook_decision.RUN_MODES:
        alone = judge(mode, "Bash", _PUSH)
        for line in _NOT_A_DELETE:
            decision = judge(mode, "Bash", line)
            assert (decision["verdict"], decision["rules"]) == (alone["verdict"], alone["rules"]), (mode, line, decision)


_WRAPPED = ["sudo rm -r {x}", "sudo -u root rm -r {x}", "cmd /c del {x}", 'bash -c "rm -r {x}"',
            'powershell -Command "Remove-Item {x}"', "ls {x} | xargs rm", "find {x} -delete", "find {x} -exec rm {{}} ;",
            "FOO=1 rm {x}", "C:/tools/rm.exe {x}", "(rm {x})", "$(rm {x})", 'python -c "shutil.rmtree(\'{x}\')"',
            "git clean -fdx", "git reset --hard", "echo start\nrm {x}\necho done",
            # an import first: the code holds a semicolon and a space
            'python -c "import shutil; shutil.rmtree(\'{x}\')"', 'python -c "import os; os.remove(\'{x}\')"',
            'bash -c "python -c \\"import os; os.remove(\'{x}\')\\""']


# The module reads no Node removal call, alone or joined: a push line with one is only never looser than it alone.
@pytest.mark.parametrize("removal", ["node -e \"const fs = require('fs'); fs.rmSync('{x}')\"",
                                     "node -e \"import('fs'); shutil.rmtree('{x}')\""])
def test_node_code_joined_to_a_push_is_never_looser_than_alone(tmp_path, monkeypatch, removal):
    work, _, judge = _push_rig(tmp_path, monkeypatch, "PRIVATE")
    removal = removal.format(x=(work / "90.ARCHIVE" / "mixed").as_posix())
    rank = {"allow": 0, "organize": 0, "ask": 1, "refuse": 2}
    for mode in ("Ask me", "Run, ask for risky", "Run without asking"):
        alone, push = judge(mode, "Bash", removal), judge(mode, "Bash", _PUSH)
        for line in (removal + " && " + _PUSH, _PUSH + " && " + removal):
            joined = judge(mode, "Bash", line)
            assert rank[joined["verdict"]] >= max(rank[alone["verdict"]], rank[push["verdict"]]), (mode, line, joined)


@pytest.mark.parametrize("removal", _WRAPPED)
def test_a_wrapped_delete_joined_to_a_push_is_never_looser_than_alone(tmp_path, monkeypatch, removal):
    work, _, judge = _push_rig(tmp_path, monkeypatch, "PRIVATE")
    held = work / "90.ARCHIVE" / "mixed"
    held.mkdir(parents=True)
    (held / "brief.docx").write_bytes(b"x")
    removal = removal.format(x=held.as_posix())
    rank = {"allow": 0, "organize": 0, "ask": 1, "refuse": 2}
    assert hook_decision._line_deletes(removal + " && " + _PUSH)
    for mode in ("Ask me", "Run, ask for risky", "Run without asking"):
        alone, push = judge(mode, "Bash", removal), judge(mode, "Bash", _PUSH)
        for line in (removal + " && " + _PUSH, _PUSH + " && " + removal):
            joined = judge(mode, "Bash", line)
            assert rank[joined["verdict"]] >= max(rank[alone["verdict"]], rank[push["verdict"]]), (mode, line, joined)


@pytest.mark.parametrize("command", ["rm -rf out && git push", "git status; rm x", "ls | rd x",
                                     "echo ok && Remove-Item x && git push origin main"])
def test_a_late_check_never_lets_a_delete_or_push_through(command):
    assert not hook_decision._plain_work(command)


# A shell started with -c and a deleting find, alone on the line: judged like the plain verb on the same target.
_STARTED = [("Bash", 'bash -c "rm -r \'{t}\'"'), ("Bash", "sh -c 'rm -r \"{t}\"'"), ("Bash", "find '{t}' -delete"),
            ("Bash", "find '{t}' -exec rm {{}} +"), ("PowerShell", "try {{ Remove-Item '{t}' -Recurse }} catch {{}}"),
            ("PowerShell", "Get-ChildItem '{t}' | ForEach-Object {{ Remove-Item $_ }}")]


@pytest.mark.parametrize("tool, started", _STARTED)
def test_a_started_delete_is_judged_like_the_plain_one(tmp_path, monkeypatch, tool, started):
    work, env, judge = _push_rig(tmp_path, monkeypatch, "PRIVATE")
    held = work / "90.ARCHIVE" / "mixed"
    held.mkdir(parents=True)
    (held / "brief.docx").write_bytes(b"x")
    scratch = Path(env["TEMP"]) / "lane-scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    plain = "rm -r '{t}'" if tool == "Bash" else "Remove-Item '{t}' -Recurse"
    for target, rule in ((held, "founder-data-delete"), (work, "delete-founder-data"), (scratch, None)):
        path = target.as_posix()
        for mode in hook_decision.RUN_MODES:
            want, got = judge(mode, tool, plain.format(t=path)), judge(mode, tool, started.format(t=path))
            assert (got["verdict"], got["rules"]) == (want["verdict"], want["rules"]), (mode, target, want, got)
            if rule and mode != "Plan only":
                assert rule in got["rules"], (mode, target, got)
            if not rule:
                assert not {"founder-data-delete", "delete-founder-data"} & set(got["rules"]), (mode, got)


def test_a_find_for_caches_in_his_project_stays_as_free_as_rm_of_them(tmp_path, monkeypatch):
    work, _, judge = _push_rig(tmp_path, monkeypatch, "PRIVATE")
    project = (work / "10.PRODUCT" / "app").as_posix()
    want = judge("Run, ask for risky", "Bash", "rm -rf '%s/__pycache__'" % project)
    got = judge("Run, ask for risky", "Bash", "find '%s' -name __pycache__ -exec rm -rf {} +" % project)
    assert (got["verdict"], got["rules"]) == (want["verdict"], want["rules"]), (want, got)


@pytest.mark.parametrize("line", ["try {{ Remove-Item '{t}' -Recurse }} catch {{}}",
                                  "try{{rm '{t}'}}catch{{}}",
                                  "Get-ChildItem '{t}' | ForEach-Object {{ Remove-Item $_ }}"])
def test_a_blocked_delete_joined_to_a_push_keeps_the_delete_check(tmp_path, monkeypatch, line):
    work, _, judge = _push_rig(tmp_path, monkeypatch, "PRIVATE")
    held = work / "90.ARCHIVE" / "mixed"
    held.mkdir(parents=True)
    (held / "brief.docx").write_bytes(b"x")
    removal = line.format(t=held.as_posix())
    for joined in (removal + "; " + _PUSH, _PUSH + "; " + removal):
        for mode in hook_decision.RUN_MODES:
            decision = judge(mode, "PowerShell", joined)
            if mode == "Plan only":
                assert decision["verdict"] == "refuse", (mode, joined, decision)
                continue
            assert decision["verdict"] == "ask" and "founder-data-delete" in decision["rules"], (mode, joined, decision)


def test_a_delete_and_push_from_a_read_only_workspace_is_refused_like_the_delete(tmp_path, monkeypatch):
    work, _, judge = _push_rig(tmp_path, monkeypatch, "PRIVATE")
    (tmp_path / "state" / "settings" / "workspaces.json").write_text(
        json.dumps({"roots": [{"root_id": "r", "path": str(work), "readOnly": True}]}), encoding="utf-8")
    old = (work / "10.PRODUCT" / "app" / "old.log").as_posix()
    for line in ("rm '%s'" % old, "rm '%s' && %s" % (old, _PUSH), 'bash -c "rm \'%s\'"' % old):
        decision = judge("Run without asking", "Bash", line)
        assert decision["verdict"] == "refuse" and "workspace-read-only" in decision["rules"], (line, decision)
    assert "workspace-read-only" not in judge("Run without asking", "Bash", _PUSH)["rules"]


def test_a_delete_and_push_card_says_the_delete_first_then_the_push(tmp_path, monkeypatch):
    work, _, _ = _push_rig(tmp_path, monkeypatch, "PRIVATE")
    held = work / "90.ARCHIVE" / "mixed"
    held.mkdir(parents=True)
    (held / "brief.docx").write_bytes(b"x")
    line = "rm -r '%s' && %s" % (held.as_posix(), _PUSH)
    event = {"tool": "Bash", "input": {"command": line}, "cwd": str(work / "10.PRODUCT" / "app")}
    card = hook_decision.ask_payload(event, "publish", event["input"])
    assert card["what"].startswith("Delete mixed") and ", then Push" in card["what"], card
    assert card["undo"].startswith("No. A deleted item does not come back"), card
    assert str(held) in card["target"], card


# Every one of these names no path where the plain delete reader looks: each must still ask for his files.
_HIDDEN = [("PowerShell", "try {{ Get-ChildItem '{t}' | ForEach-Object {{ Remove-Item $_ }} }} catch {{}}"),
           ("PowerShell", "Get-ChildItem '{t}' | ForEach-Object {{ $n = 1; Remove-Item $_ }}"),
           ("PowerShell", "Get-ChildItem '{t}' | ForEach-Object {{Remove-Item $_}}"),
           ("PowerShell", "Get-ChildItem '{t}' | %{{Remove-Item $_.FullName}}"),
           ("Bash", "find '{t}' -type f | xargs rm"), ("Bash", "find '{t}' -type f -print0 | xargs -0 rm"),
           ("Bash", 'cmd //c "rd /s /q {t}"'), ("Bash", 'cmd /r "rd /s /q {t}"'), ("Bash", "(rm -r '{t}')"),
           ("Bash", "(cd . && rm -rf '{t}')"), ("Bash", "powershell \"Remove-Item '{t}' -Recurse\""),
           ("Bash", "bash -o pipefail -c \"rm -r '{t}'\""),
           ("Bash", "find '{t}' -type f -exec sh -c 'rm \"$1\"' _ {{}} +")]


@pytest.mark.parametrize("tool, hidden", _HIDDEN)
def test_a_hidden_delete_of_his_files_asks_alone_and_joined(tmp_path, monkeypatch, tool, hidden):
    work, env, judge = _push_rig(tmp_path, monkeypatch, "PRIVATE")
    held = work / "90.ARCHIVE" / "mixed"
    held.mkdir(parents=True)
    (held / "brief.docx").write_bytes(b"x")
    line = hidden.format(t=held.as_posix())
    for command in (line, line + "; " + _PUSH, _PUSH + "; " + line):
        for mode in ("Ask me", "Run, ask for risky", "Run without asking"):
            decision = judge(mode, tool, command)
            assert decision["verdict"] == "ask" and "founder-data-delete" in decision["rules"], (mode, command, decision)
    scratch = Path(env["TEMP"]) / "lane-scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    free = judge("Run without asking", tool, hidden.format(t=scratch.as_posix()))
    assert free["verdict"] in ("allow", "organize"), free


def test_a_filtered_find_above_or_at_his_folder_is_judged(tmp_path, monkeypatch):
    work, _, judge = _push_rig(tmp_path, monkeypatch, "PRIVATE")
    (work / "10.PRODUCT" / "brief.docx").write_bytes(b"x")
    above = judge("Run without asking", "Bash", "find '%s' -name '*.docx' -delete" % work.parent.as_posix())
    assert above["verdict"] in ("ask", "refuse") and above["rules"], above
    at = judge("Run without asking", "Bash", "find '%s' -type f -delete" % work.as_posix())
    assert at["verdict"] == "ask" and "founder-data-delete" in at["rules"], at
    caches = judge("Run without asking", "Bash", "find '%s' -name __pycache__ -exec rm -rf {} +" % work.parent.as_posix())
    assert caches["verdict"] in ("allow", "organize"), caches


def test_find_exec_is_judged_on_the_paths_after_the_verb_too(tmp_path, monkeypatch):
    work, env, judge = _push_rig(tmp_path, monkeypatch, "PRIVATE")
    held = work / "90.ARCHIVE" / "mixed"
    held.mkdir(parents=True)
    (held / "brief.docx").write_bytes(b"x")
    scratch = Path(env["TEMP"]) / "lane-scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    line = "find '%s' -maxdepth 0 -exec rm -rf '%s' \\;" % (scratch.as_posix(), held.as_posix())
    decision = judge("Run without asking", "Bash", line)
    assert decision["verdict"] == "ask" and "founder-data-delete" in decision["rules"], decision


def test_a_cache_sweep_in_his_workspace_runs_and_a_wider_one_asks(tmp_path, monkeypatch):
    work, _, judge = _push_rig(tmp_path, monkeypatch, "PRIVATE")
    app = work / "10.PRODUCT" / "app"
    (app / "brief.docx").write_bytes(b"x")
    free = judge("Run without asking", "Bash", "find . -name '*.pyc' -delete")
    assert free["verdict"] in ("allow", "organize"), free
    for line in ("find . -delete -name '*.pyc'", "find . -name '*.pyc' -o -name '*.docx' -delete"):
        decision = judge("Run without asking", "Bash", line)
        assert decision["verdict"] == "ask" and "founder-data-delete" in decision["rules"], (line, decision)


def test_a_try_around_a_named_delete_takes_no_listing(tmp_path, monkeypatch):
    work, _, judge = _push_rig(tmp_path, monkeypatch, "PRIVATE")
    held = work / "90.ARCHIVE" / "mixed"
    held.mkdir(parents=True)
    (held / "brief.docx").write_bytes(b"x")
    listed = "Get-ChildItem '%s'; " % held.as_posix()
    for mode in hook_decision.RUN_MODES:
        want = judge(mode, "PowerShell", listed + "Remove-Item $tmp")
        got = judge(mode, "PowerShell", listed + "try { Remove-Item $tmp } catch {}")
        assert (got["verdict"], got["rules"]) == (want["verdict"], want["rules"]), (mode, want, got)
