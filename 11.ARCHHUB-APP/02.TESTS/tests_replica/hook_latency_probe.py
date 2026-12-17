"""Bounded real-hook probe: 12 fake read agents, no tool execution or approval changes.

Prints evidence to stdout; writes no report/config files. Run through run-heavy.
Uses the installed interpreter and either installed or candidate decision script.
"""
import argparse
import concurrent.futures
import cProfile
import io
import json
import os
from pathlib import Path
import pstats
import runpy
import subprocess
import sys
import time
import uuid
import tempfile
import shutil


def event(kind, agent=0):
    return {"hook_event_name": "PreToolUse", "session_id": "hook-latency-" + uuid.uuid4().hex,
            "cwd": str(Path(__file__).resolve().parents[3]),
            "tool_name": "Read" if kind == "read" else "mcp__archhub_agent_coordination__send",
            "tool_input": {"file_path": str(Path(__file__).resolve())} if kind == "read" else
                          {"to": "*", "text": "Routine hook latency probe 20261217, fake agent %s" % agent}}


def child(root, kind):
    sys.path.insert(0, str(root))
    payload = json.dumps(event(kind)).encode()
    sys.stdin = io.TextIOWrapper(io.BytesIO(payload), encoding="utf-8")
    sys.argv = [str(root / "nodelang/hook_decision.py"), "--vendor", "codex"]
    profile = cProfile.Profile()
    started = time.perf_counter()
    profile.enable()
    try:
        runpy.run_path(sys.argv[0], run_name="__main__")
    except SystemExit as result:
        code = result.code
    finally:
        profile.disable()
    stats = pstats.Stats(profile)
    rows = []
    for (filename, line, name), (_cc, nc, own, total, _callers) in stats.stats.items():
        if ("hook_decision" in filename or "credential_lock" in filename or
                "baboom_reactions" in filename or "session_files" in filename or
                "workshop_mailbox" in filename or "secrets_store" in filename or
                "keyring" in filename or "resolver_registry" in filename) and (total > .001 or name == "<module>"):
            rows.append({"file": Path(filename).name, "line": line, "function": name,
                         "calls": nc, "own_ms": round(own * 1000, 3), "total_ms": round(total * 1000, 3)})
    print("PROBE " + json.dumps({"kind": kind, "code": code, "elapsed_ms": round((time.perf_counter()-started)*1000, 3),
                                "stages": sorted(rows, key=lambda r: r["total_ms"], reverse=True)[:45]}))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    parser.add_argument("--child", choices=("read", "send"))
    parser.add_argument("--profile", choices=("read", "send"))
    parser.add_argument("--agents", type=int, default=12)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--startup-only", action="store_true")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--warm-test", type=Path)
    parser.add_argument("--broker-profile", action="store_true")
    parser.add_argument("--native-launcher", type=Path)
    parser.add_argument("--guards", action="store_true")
    args = parser.parse_args()
    if args.guards:
        governance = Path.home() / "00.ARCHUB/00.GOVERNANCE/03.AGENT-HOOKS"
        for script in ("ledger_guard.py", "install_guard.py", "persist_gate.py"):
            payload = event("read")
            if script == "persist_gate.py":
                payload.update(hook_event_name="Stop", last_assistant_message="Waiting for a reviewer")
            started = time.perf_counter()
            result = subprocess.run([str(args.python), "-X", "importtime", str(governance / "hook_entry.py"),
                                     str(governance / script)], input=json.dumps(payload), capture_output=True,
                                    text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            imports = [line for line in result.stderr.splitlines() if line.startswith("import time:")]
            print(json.dumps({"guard": script, "process_ms": round((time.perf_counter()-started)*1000, 3),
                              "returncode": result.returncode, "output": result.stdout,
                              "import_tail": imports[-8:]}))
        return
    if args.serve:
        import site
        site.addsitedir(str(args.python.parent.parent / "Lib/site-packages"))
        sys.path.insert(0, str(args.root))
        from nodelang import hook_decision as hooks
        profiles = []
        if args.broker_profile:
            original = hooks._broker_read_decision
            def measured(request, environment):
                profile = cProfile.Profile()
                try:
                    return profile.runcall(original, request, environment)
                finally:
                    profiles.append(profile)
            hooks._broker_read_decision = measured
        capability = hooks.open_decision_capability()
        hooks.serve_decisions(capability=capability)
        hooks.decide(event("read"), "codex")
        print("READY", flush=True)
        sys.stdin.readline()
        if profiles:
            stats = pstats.Stats(profiles[0])
            for profile in profiles[1:]:
                stats.add(profile)
            rows = sorted(({"function": name, "file": Path(filename).name, "calls": nc,
                            "own_ms": round(own*1000, 3), "total_ms": round(total*1000, 3)}
                           for (filename, _line, name), (_cc, nc, own, total, _callers) in stats.stats.items()),
                          key=lambda row: row["total_ms"], reverse=True)[:30]
            print("SERVER_PROFILE " + json.dumps(rows), file=sys.stderr, flush=True)
        return
    if args.warm_test or args.native_launcher:
        with tempfile.TemporaryDirectory(prefix="hook-latency-", dir=args.root.parent / ".cache") as directory:
            env = dict(os.environ, ARCHHUB_TEST_STATE_DIR=directory,
                       ARCHHUB_HOOK_PROOF_ROOT=str(args.python.parent.parent.parent))
            state = Path(directory)
            (state / "settings").mkdir()
            (state / "settings/permissions.json").write_text(json.dumps({"tools": {"Read": "Allowed"}}))
            # Same order of approval-store size as the founder's measured 1.21 MB; routine reads must not parse it.
            (state / "settings/ask-approvals.json").write_text(json.dumps({"holds": {
                "fake-pending": {"status": "pending", "padding": "x" * 1211594}}}))
            server_python = args.python.with_name("pythonw.exe")
            if args.native_launcher:
                # Generated fixture only: the real production exe and two small interpreter launch files.
                # Libraries stay in the installed dependency owner; no app or multi-GB environment is copied.
                fixture = state / "candidate"
                (fixture / "runtime/hooks").mkdir(parents=True)
                (fixture / ".venv/Scripts").mkdir(parents=True)
                native = fixture / "runtime/hooks/codex_hook_launcher.exe"
                shutil.copyfile(args.native_launcher, native)
                server_python = fixture / ".venv/Scripts/pythonw.exe"
                shutil.copyfile(args.python.with_name("pythonw.exe"), server_python)
                shutil.copyfile(args.python.parent.parent / "pyvenv.cfg", fixture / ".venv/pyvenv.cfg")
            server = subprocess.Popen([str(server_python), __file__, "--root", str(args.root),
                                       "--python", str(args.python), "--serve"]
                                      + (["--broker-profile"] if args.broker_profile else []),
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      text=True, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as reader:
                    ready = reader.submit(server.stdout.readline).result(timeout=30)
                if ready.strip() != "READY":
                    raise RuntimeError("Broker did not become ready: " + ready + server.stderr.read()[-2000:])
                if args.native_launcher:
                    def native_call(index):
                        payload = event("read", index)
                        payload["session_id"] = "hook-latency-native-" + str(index % 12)
                        started = time.perf_counter()
                        command = [str(native), "--after", "codex", "--within", "30"] if args.startup_only else [str(native), "--within", "30"]
                        result = subprocess.run(command, input=json.dumps(payload),
                                                capture_output=True, text=True, env=env, timeout=25,
                                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                        decision = json.loads(result.stdout)
                        passed = result.returncode == 0 and (decision.get("hookSpecificOutput") or {}).get("permissionDecision") not in ("deny", "ask")
                        return {"ms": round((time.perf_counter()-started)*1000, 3), "passed": passed,
                                "reason": (decision.get("hookSpecificOutput") or {}).get("permissionDecisionReason", "")}
                    # The fixture is a newly copied executable. Warm its executable pages/OS loader once before
                    # measuring routine hooks; every timed sample still starts a fresh production process.
                    warmup = [native_call(index) for index in range(3)]
                    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
                        rows = list(pool.map(native_call, range(36)))
                    times = sorted(row["ms"] for row in rows)
                    print(json.dumps({"production_native": True, "startup_only": args.startup_only,
                                      "agents": 12, "calls": len(rows),
                                      "passed": sum(row["passed"] for row in rows), "p50_ms": times[17],
                                      "p95_ms": times[34], "max_ms": times[-1], "warmup": warmup, "rows": rows}))
                    if not all(row["passed"] for row in rows) or times[34] >= 1000:
                        raise SystemExit("Production native routine-read p95 budget failed")
                    return
                result = subprocess.run([str(args.warm_test),
                                         "warm_broker_one" if args.broker_profile else "warm_broker_load",
                                         "--ignored", "--nocapture"],
                                        capture_output=True, text=True, env=env, timeout=90,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                print(json.dumps({"native_test_exit": result.returncode, "stdout": result.stdout, "stderr": result.stderr[-3000:]}))
            finally:
                try:
                    _server_output, server_error = server.communicate(input="stop\n", timeout=10)
                    if server_error:
                        print(server_error)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.communicate(timeout=5)
        return
    if args.child:
        child(args.root, args.child)
        return
    if args.profile:
        started = time.perf_counter()
        result = subprocess.run([str(args.python), __file__, "--root", str(args.root), "--child", args.profile],
                                capture_output=True, text=True, timeout=90,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        print(json.dumps({"process_ms": round((time.perf_counter()-started)*1000, 3),
                          "returncode": result.returncode, "stdout": result.stdout, "stderr": result.stderr[-3000:]}))
        return
    assert 1 <= args.agents <= 12 and 1 <= args.rounds <= 5

    def invoke(index):
        started = time.perf_counter()
        try:
            command = ([str(args.python), "-c", "pass"] if args.startup_only else
                       [str(args.python), str(args.root / "nodelang/hook_decision.py"), "--vendor", "codex"])
            result = subprocess.run(command,
                                    input=json.dumps(event("read", index)), capture_output=True, text=True, timeout=25,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            decision = {} if args.startup_only else json.loads(result.stdout)
            hook = decision.get("hookSpecificOutput") or {}
            passed = result.returncode == 0 and hook.get("permissionDecision") not in ("deny", "ask")
            return {"ms": round((time.perf_counter()-started)*1000, 3), "passed": passed,
                    "returncode": result.returncode, "stderr": result.stderr[-300:]}
        except (subprocess.TimeoutExpired, ValueError) as error:
            return {"ms": round((time.perf_counter()-started)*1000, 3), "passed": False, "error": type(error).__name__}

    started = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.agents) as pool:
        rows = list(pool.map(invoke, range(args.agents * args.rounds)))
    times = sorted(row["ms"] for row in rows)
    import math
    print(json.dumps({"root": str(args.root), "agents": args.agents, "calls": len(rows),
                      "passed": sum(row["passed"] for row in rows), "p50_ms": times[math.ceil(len(times)*.5)-1],
                      "p95_ms": times[math.ceil(len(times)*.95)-1], "max_ms": times[-1],
                      "wall_ms": round((time.perf_counter()-started)*1000, 3), "rows": rows}))


if __name__ == "__main__":
    main()
