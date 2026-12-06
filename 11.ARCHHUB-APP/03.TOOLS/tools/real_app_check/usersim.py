"""USERSIM (D-012): persona runs on the built app, isolated, as a building block of the release gate.

    python -B 03.TOOLS/tools/real_app_check/usersim.py run --persona personas/<id>.json --out <new dir> [real_app_check options]
    python -B 03.TOOLS/tools/real_app_check/usersim.py verdict --candidate <dir> [--baseline <dir>] [--out usersim-verdict.json]

`run` hands the persona to real_app_check (hidden desktop, run-only profile, installed bytes never changed) with
scenarios/persona.mjs, which writes usersim.json. `verdict` refuses a release ONLY on a freeze, the app exiting or
hanging, or a lost job (DONE on the last good build, not DONE on the candidate). Every other BROKEN, UNREACHED or
missing-baseline row is reported, never blocking (D-020/F4: checks are building blocks, not a review stage).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read_run(folder: Path) -> dict:
    """usersim.json plus the run-level facts from real_app_check's report.json."""
    sim_file, report_file = folder / "usersim.json", folder / "report.json"
    sim = json.loads(sim_file.read_text(encoding="utf-8")) if sim_file.exists() else None
    report = json.loads(report_file.read_text(encoding="utf-8")) if report_file.exists() else {}
    return {"sim": sim, "report": report}


def verdict(candidate: dict, baseline: dict | None = None) -> dict:
    sim, report = candidate["sim"], candidate["report"]
    refuse, reported = [], []
    if sim is None:
        refuse.append("the persona run left no usersim.json: the app or the run ended before the persona worked")
    elif sim.get("froze"):
        refuse.append("FREEZE: " + "; ".join(j["job"] + " (" + j["detail"] + ")" for j in sim["jobs"] if j["outcome"] == "FREEZE"))
    if report.get("probe_timed_out"):
        refuse.append("the app stopped answering: the persona run hit its time limit")
    if report and not report.get("app_windows_on_desktop"):
        refuse.append("the app window was gone from its desktop")
    jobs = {j["id"]: j for j in (sim or {}).get("jobs", [])}
    base = {j["id"]: j for j in ((baseline or {}).get("sim") or {}).get("jobs", [])}
    for job_id, row in jobs.items():
        if row["outcome"] == "DONE":
            continue
        if base.get(job_id, {}).get("outcome") == "DONE":
            refuse.append("LOST JOB: " + row["job"] + " worked on the last good build, now " + row["outcome"] + " (" + row["detail"] + ")")
        elif row["outcome"] != "FREEZE":
            reported.append(row["outcome"] + ": " + row["job"] + (" (" + row["detail"] + ")" if row["detail"] else ""))
    for job_id, row in base.items():
        if job_id not in jobs and row.get("outcome") == "DONE":
            refuse.append("LOST JOB: " + row["job"] + " is no longer attempted")
    return {"result": "REFUSE" if refuse else "PASS", "refuse": refuse, "reported": reported,
            "persona": (sim or {}).get("persona"),
            "jobs": [{"job": j["job"], "outcome": j["outcome"], "detail": j["detail"]} for j in jobs.values()]}


def run(persona: Path, out: Path, extra: list[str]) -> int:
    persona = persona if persona.is_absolute() else (HERE / persona)
    json.loads(persona.read_text(encoding="utf-8"))  # refuse a broken persona before the app starts
    env = {**os.environ, "USERSIM_PERSONA": str(persona.resolve())}
    command = [sys.executable, "-B", str(HERE / "real_app_check.py"), "--scenario", str(HERE / "scenarios" / "persona.mjs"),
               "--out", str(out), *extra]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # windowless: never a console on his screen
    return subprocess.run(command, env=env, creationflags=flags).returncode


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run")
    r.add_argument("--persona", required=True, type=Path)
    r.add_argument("--out", required=True, type=Path)
    v = sub.add_parser("verdict")
    v.add_argument("--candidate", required=True, type=Path)
    v.add_argument("--baseline", type=Path)
    v.add_argument("--out", type=Path)
    args, extra = parser.parse_known_args(argv)
    if args.command == "run":
        run(args.persona, args.out, extra)
        result = verdict(read_run(args.out))
    else:
        result = verdict(read_run(args.candidate), read_run(args.baseline) if args.baseline else None)
    text = json.dumps(result, indent=1, ensure_ascii=False)
    target = args.out if args.command == "verdict" else args.out / "usersim-verdict.json"
    if target:
        target.write_text(text, encoding="utf-8")
    print(text)
    return 1 if result["result"] == "REFUSE" else 0


if __name__ == "__main__":
    sys.exit(main())
