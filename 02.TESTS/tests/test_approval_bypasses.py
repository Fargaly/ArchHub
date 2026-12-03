"""Approval scope: money, deploys and public sends ask however they are spelled (adversarial review of d1348b15).

Each call below ran with no card in Ask me, Run without asking and Approved up front. The tokeniser now resolves the
program a line really runs (variables, aliases, ${IFS}, ANSI-C quotes, command substitution, string concatenation,
base64 and here-strings fed to a shell, xargs, env -S, runners, interpreter one-liners) and one token classifier judges
deploys, publishes and payments on those words; MCP tools are judged on what they spend and who they reach.
"""
import json
import os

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


@pytest.mark.parametrize("command", BASH)
def test_a_bash_spelling_of_a_deploy_payment_or_public_send_asks_in_every_mode(tmp_path, command):
    verdicts = _verdicts("Bash", {"command": command}, tmp_path)
    assert all(v and v[0] == "ask" for v in verdicts.values()), verdicts


@pytest.mark.parametrize("command", POWERSHELL)
def test_a_powershell_spelling_of_a_deploy_payment_or_public_send_asks_in_every_mode(tmp_path, command):
    verdicts = _verdicts("PowerShell", {"command": command}, tmp_path)
    assert all(v and v[0] == "ask" for v in verdicts.values()), verdicts


@pytest.mark.parametrize("tool, data", MCP, ids=[tool.split("__")[-1] for tool, _ in MCP])
def test_an_mcp_tool_that_spends_or_reaches_someone_asks_in_every_mode(tmp_path, tool, data):
    verdicts = _verdicts(tool, data, tmp_path)
    assert all(v and v[0] == "ask" for v in verdicts.values()), verdicts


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
