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


# Founder 2026-12-24: in "Run without asking" a public send or post with no money in it runs with no card. These are
# those calls; every other call here still asks in every mode, and all of them still ask in the other modes.
RUNS_IN_RUN_WITHOUT_ASKING = {
    'git --no-pager push https://github.com/torvalds/linux.git main',
    'git -c core.x=1 --git-dir=.git push https://github.com/torvalds/linux.git',
    'G=git; $G push https://github.com/someoneelse/repo main',
    'curl -dx=1 https://hooks.example.com/post',
    'curl -sd x=1 https://hooks.example.com/post',
    'curl --json \'{"a":1}\' https://hooks.example.com/post',
    'curl --json \'{"text":"hi"}\' https://hooks.slack.com/services/x',
    'curl --request POST https://hooks.example.com/post',
    'wget --post-data=x=1 https://hooks.example.com/post',
    'gh api repos/torvalds/linux/issues -f title=hi',
    'gh api --method POST repos/torvalds/linux/issues',
    'gh api --method PATCH repos/me/r -f visibility=public',
    'gh pr review 1 --comment -b hi -R torvalds/linux',
    'python -c "import urllib.request as u; u.urlopen(\'https://hooks.example.com/post\', data=b\'x\')"',
    'git send-pack https://github.com/torvalds/linux.git main',
    'git -c alias.p=push p https://github.com/torvalds/linux.git',
    "git -c alias.x='!git push' x",
    'curl --data-binary @body.json https://hooks.example.com/post',
    'curl --config req.cfg https://hooks.slack.com/services/x',
    'wget --post-file=body.json https://hooks.example.com/post',
    'pwsh –c "Invoke-RestMethod -Method Post -Uri https://hooks.example.com/post"',
    'cmd /c "curl -d x=1 https://hooks.example.com/post"',
    'irm -Method Post -Uri https://hooks.example.com/post',
    'Invoke-RestMethod -Method:Post -Uri https://hooks.example.com/post',
    "irm https://hooks.slack.com/services/x -Method Post -Body '{}'",
    'iwr https://api.sendgrid.com/v3/mail/send -Method POST -Body $mail',
    'Invoke-RestMethod -Uri https://slack.com/api/chat.postMessage -Method:Post -ContentType application/json',
    'Invoke-RestMethod -Method Post -Uri https://hooks.example.com/post',
    'Invoke-WebRequest -Uri https://hooks.example.com/post -Method Post',
    'Invoke-RestMethod –Method Post -Uri https://hooks.example.com/post',
    "$p = @{Uri='https://hooks.example.com/post'; Method='Post'}; Invoke-RestMethod @p",
    'Send-MailMessage -To x@example.com -From me@example.com -Subject hi -SmtpServer smtp.example.com',
    "(New-Object Net.WebClient).UploadString('https://hooks.example.com/post', 'x=1')",
    "$wc = New-Object System.Net.WebClient; $wc.UploadFile('https://hooks.example.com/post', 'a.zip')",
    'mcp__slack__slack_schedule_message',
    'mcp__gmail__forward',
    'mcp__calendar__create_event',
}


def _check(verdicts, call):
    if call in RUNS_IN_RUN_WITHOUT_ASKING:
        assert verdicts.pop("Run without asking") is None, call
    assert all(v and v[0] == "ask" for v in verdicts.values()), verdicts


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
    hook_decision.ask_apply(decision["hold"], row["input_digest"], "approve", env)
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
    ("nhs 943 476 5919", ["UK_NHS"]),
    ("943-476-5918", []),
    ("GB82 WEST 1234 5698 7654 32", ["IBAN_CODE"]),
    ("gb82west12345698765432", ["IBAN_CODE"]),
    ("DE89 3704 0044 0532 0130 00 2 days", ["IBAN_CODE"]),
    ("GB83 WEST 1234 5698 7654 32", []),
    ("XX82WEST12345698765432", []),
    ("phone +1 212 555 0188", []),
    ("passport 912345678", []),
    ("report-2026-12-25.pdf", []),
    ("someone@example.com paid with 4111111111111111, ssn 219-09-9999", ["CREDIT_CARD", "EMAIL_ADDRESS", "US_SSN"]),
])
def test_the_personal_data_scan_answers_as_presidio_did(monkeypatch, text, kinds):
    import tldextract  # its bundled suffix list only: a test writes no cache into the profile and calls nobody
    monkeypatch.setattr(tldextract, "extract", tldextract.TLDExtract(cache_dir=None, suffix_list_urls=()))
    state, found = hook_decision.scan_pii(text)
    assert (state, sorted(row["rule"] for row in found)) == ("ok", kinds)


def test_a_file_hand_over_is_decided_without_loading_spacy_or_presidio(tmp_path):
    report = tmp_path / "report-2026-12-25.pdf"
    report.write_bytes(b"%PDF-1.4\n%%EOF\n")
    payload = {"hook_event_name": "PreToolUse", "session_id": "s", "cwd": str(tmp_path), "tool_name": "SendUserFile",
               "tool_input": {"files": [str(report)], "caption": "report"}}
    script = ("import json, sys\nfrom nodelang import hook_decision as h\nscan, seen = h.scan_pii, []\n"
              "h.scan_pii = lambda text: seen.append(scan(text)) or seen[-1]\n"
              "h.decide(json.load(sys.stdin), 'claude')\n"
              "print(json.dumps([[s for s, _ in seen], sorted({'spacy', 'presidio_analyzer'} & set(sys.modules))]))")
    env = {**os.environ, "PYTHONPATH": str(Path(hook_decision.__file__).parents[1]), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-c", script], env=env, input=json.dumps(payload), capture_output=True,
                          text=True, timeout=300)
    assert json.loads(done.stdout.splitlines()[-1]) == [["ok"], []], done.stderr[-2000:]


def test_a_call_with_no_session_file_is_decided_without_loading_the_canvas_engines(tmp_path):
    payload = {"hook_event_name": "PreToolUse", "session_id": "no-session-file", "cwd": str(tmp_path),
               "tool_name": "Bash", "tool_input": {"command": "npm test"}}
    script = ("import json, sys\nfrom nodelang import hook_decision as h\n"
              "verdict = h.decide(json.load(sys.stdin), 'claude')['verdict']\n"
              "print(json.dumps([verdict, sorted({'nodelang.canvas_documents', 'nodelang.session_files'}"
              " & set(sys.modules))]))")
    env = {**os.environ, "PYTHONPATH": str(Path(hook_decision.__file__).parents[1]), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, "-c", script], env=env, input=json.dumps(payload), capture_output=True,
                          text=True, timeout=300)
    assert json.loads(done.stdout.splitlines()[-1]) == ["allow", []], done.stderr[-2000:]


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
