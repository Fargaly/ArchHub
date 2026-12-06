"""Request court: every change in a release maps to the founder request it serves, and covers his principle, not
only his example (brief standard rules 33 and 36).

    python -B 03.TOOLS/tools/real_app_check/request_court.py check --base <sha> --head <sha> [--database <sqlite>] [--out <json>]
    python -B 03.TOOLS/tools/real_app_check/request_court.py verdict REQ-... --release <head sha> --covers principle|example_only --reviewer <who> --evidence <what was seen>

Automatic part (on the release's git diff): each commit that names a REQ-... id is mapped to that request and to the
files it changed; the request must be recorded (founder_requests, the Workshop file). Commits naming no request are
routine work and pass untouched (F4).
Not automatic: whether a change covers the principle or only the example is a judgement. It is a REQUIRED recorded
reviewer verdict per request for this exact head sha, written with `verdict`. The court FAILS a request with no
verdict, a verdict of example_only, or a verdict whose reviewer authored one of that request's commits.

Exit 1 on any FAIL. The check reads the Workshop file read-only.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[3] / "01.APP"
sys.path.insert(0, str(APP))
from nodelang import founder_requests  # noqa: E402
from nodelang.workshop_mailbox import application_history  # noqa: E402

_WINDOWLESS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NODE = {"id": "release.request_court", "params": {"git_seconds": 120, "head": "HEAD"}}


def _git(repo, *args):
    return subprocess.run(["git", "-c", "core.longpaths=true", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          encoding="utf-8", creationflags=_WINDOWLESS, timeout=NODE["params"]["git_seconds"]).stdout


def changes(repo, base, head):
    """[(sha, author, request ids, files)] for every commit in base..head."""
    rows = []
    for sha in _git(repo, "rev-list", "--reverse", base + ".." + head).split():
        author, _, message = _git(repo, "show", "-s", "--format=%an <%ae>%x00%B", sha).partition("\0")
        files = [line for line in _git(repo, "show", "--name-only", "--format=", sha).splitlines() if line.strip()]
        rows.append((sha, author.strip(), sorted(set(founder_requests.REQUEST_ID.findall(message))), files))
    return rows


def check(repo, base, head, database=None):
    head = _git(repo, "rev-parse", head).strip()
    commits = changes(repo, base, head)
    requests, routine = {}, []
    for sha, author, ids, files in commits:
        if not ids:
            routine.append(sha[:12])
        for rid in ids:
            entry = requests.setdefault(rid, {"commits": [], "authors": set(), "files": set()})
            entry["commits"].append(sha[:12])
            entry["authors"].add(author)
            entry["files"].update(files)
    report = {"head": head, "routine_commits": routine, "requests": [], "verdict": "PASS"}
    with application_history(database=database, read_only=True, existing_only=True) as history:
        for rid, entry in sorted(requests.items()):
            row = {"request": rid, "commits": entry["commits"], "files": sorted(entry["files"]), "status": "PASS"}
            record = founder_requests.get(history, rid)
            given = founder_requests.verdict(history, rid, head)
            if not record:
                row["status"], row["reason"] = "FAIL", "not a recorded founder request"
            elif not given:
                row["status"], row["reason"] = "FAIL", ("no recorded reviewer verdict for this head: run `verdict` after "
                                                        "checking the change against his principle, not his example")
            elif given["covers"] != "principle":
                row["status"], row["reason"] = "FAIL", "covers only the example case, not the principle: " + given["evidence"]
            elif any(given["reviewer"].casefold() in author.casefold() or author.casefold() in given["reviewer"].casefold()
                     for author in entry["authors"]):
                row["status"], row["reason"] = "FAIL", "the reviewer authored this change; an independent reviewer decides"
            else:
                row["reviewer"], row["evidence"] = given["reviewer"], given["evidence"]
            if record:
                row["words"] = record["words"]
            report["requests"].append(row)
    if any(row["status"] == "FAIL" for row in report["requests"]):
        report["verdict"] = "FAIL"
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("check")
    run.add_argument("--repo", default=str(Path(__file__).resolve().parents[4]))
    run.add_argument("--base", required=True)
    run.add_argument("--head", default=NODE["params"]["head"])
    run.add_argument("--database")
    run.add_argument("--out")
    given = sub.add_parser("verdict")
    given.add_argument("request")
    given.add_argument("--release", required=True)
    given.add_argument("--covers", required=True, choices=("principle", "example_only"))
    given.add_argument("--reviewer", required=True)
    given.add_argument("--evidence", required=True)
    given.add_argument("--database")
    args = parser.parse_args(argv)
    if args.command == "verdict":
        with application_history(database=args.database) as history:
            founder_requests.record_verdict(history, args.request, args.release, args.covers, args.reviewer, args.evidence)
        print(json.dumps({"recorded": args.request, "release": args.release, "covers": args.covers}))
        return 0
    report = check(args.repo, args.base, args.head, args.database)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 1 if report["verdict"] == "FAIL" else 0


if __name__ == "__main__":
    sys.exit(main())
