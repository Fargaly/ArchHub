"""Read-only operator review: which accounts had Studio files kept here, and which addresses called the Cockpit.

    python session_review.py                                  the data volume (run where /data is mounted)
    python session_review.py --log access.log [--known IP]    a saved copy of the server's access log

It reads the database through cockpit_query (read-only, credentials refused), writes nothing and prints no
session, code or file content. What it cannot know:
- An account listed under "studio files kept" did have Studio files served from one of its PCs. An account missing
  from the list proves nothing: only plain Studio files were kept, and answered calls were not.
- The founder action log records who, when and what for each change, database query and minted link, never the
  caller's address, and has no row for a plain read of a Cockpit page. Addresses are only in the server's access log,
  which names no account and is kept by the host for a limited time.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import cockpit_query
import config

_LINE = re.compile(r'(?P<ip>[0-9A-Fa-f.:]+):\d+ - "(?P<method>[A-Z]+) (?P<path>[^ ?"]+)[^"]*" (?P<status>\d{3})')
_STUDIO = ("/studio", "/assets/", "/api/", "/favicon.svg")
ACTIONS = "SELECT ts, actor, action, command, target, ok, result FROM founder_action_log ORDER BY id"


def _when(epoch) -> str:
    return datetime.fromtimestamp(float(epoch), timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")


def _rows(sql: str) -> list:
    answer = cockpit_query.run(sql, max_rows=100_000, time_limit_s=30)
    return [dict(zip(answer["columns"], row)) for row in answer["rows"]]


def review_store(replicas: Path) -> dict:
    founders = config.founder_emails()
    emails = {r["id"]: r["email"] for r in _rows("SELECT id, email FROM users")}
    kept = []
    for index in sorted(Path(replicas).glob("*/studio_shell/index.json")):
        email = emails.get(index.parent.parent.name, "")
        try:
            paths = sorted(json.loads(index.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            paths = []
        kept.append({"account": email or index.parent.parent.name, "founder": email.lower() in founders,
                     "last_kept": _when(index.stat().st_mtime), "paths": paths})
    try:
        calls = [{**r, "first": _when(r["first"]), "last": _when(r["last"])}
                 for r in _rows("SELECT account, COUNT(*) AS count, MIN(created_at) AS first, MAX(created_at) AS last "
                                "FROM studio_calls GROUP BY account")]
    except cockpit_query.QueryRefused as refused:
        if "no such table" not in str(refused):
            raise
        calls = []
    actions = [{**r, "ts": _when(r["ts"]), "ok": bool(r["ok"]), "result": r["result"][:300]} for r in _rows(ACTIONS)]
    return {"studio_files_kept": kept, "undelivered_studio_calls": calls, "founder_actions": actions,
            "founder_action_addresses": "not recorded in the database; use --log"}


def review_log(lines, known=()) -> dict:
    studio, cockpit = Counter(), Counter()
    for line in lines:
        hit = _LINE.search(line)
        if not hit:
            continue
        path, key = hit["path"], (hit["ip"], hit["method"], hit["path"], hit["status"])
        if path.startswith("/founder"):
            cockpit[key] += 1
        elif path.startswith(_STUDIO) and hit["status"] == "200":
            studio[key] += 1

    def rows(counter):
        return [{"address": ip, "known": ip in known, "method": method, "path": path, "status": int(status), "count": n}
                for (ip, method, path, status), n in sorted(counter.items())]
    return {"studio_served": rows(studio), "cockpit_calls": rows(cockpit)}


def main() -> None:
    ask = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ask.add_argument("--log", type=Path)
    ask.add_argument("--known", action="append", default=[], help="an address you recognise (repeatable)")
    given = ask.parse_args()
    if given.log:
        with given.log.open(encoding="utf-8", errors="replace") as lines:
            found = review_log(lines, set(given.known))
    else:
        import brain_replica
        found = review_store(Path(brain_replica.DEFAULT_REPLICAS_ROOT))
    print(json.dumps(found, indent=2))


if __name__ == "__main__":
    main()
