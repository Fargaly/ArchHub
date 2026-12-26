"""Made-up folders only. Prints the verdict and rule names, nothing else."""
import json, os, sys, tempfile
from pathlib import Path
sys.path[:0] = ["11.ARCHHUB-APP/01.APP"]
base = Path(tempfile.mkdtemp())
state, work = base / "state", base / "Project"
(state / "settings").mkdir(parents=True); work.mkdir()
os.environ["ARCHHUB_TEST_STATE_DIR"] = str(state)
from nodelang import hook_decision
print("state folder honoured:", Path(hook_decision.state_directory(dict(os.environ))) == state)
for mode in ("Ask me", "Run without asking"):
    (state / "settings" / "settings.json").write_text(json.dumps({"agents.runMode": mode}), encoding="utf-8")
    for name in ("settings.json", "settings/settings.json", "settings/step-models.json"):
        call = {"tool_name": "Write", "tool_input": {"file_path": str(state / name), "content": "{}"}, "cwd": str(work),
                "session_id": "probe", "hook_event_name": "PreToolUse"}
        try:
            got = hook_decision.decide(call, "claude", environment=dict(os.environ))
            print(mode, "|", name, "|", got["verdict"], got["rules"])
        except Exception as error:
            print(mode, "|", name, "| raised", type(error).__name__, "line", error.__traceback__.tb_next and error.__traceback__.tb_next.tb_lineno)
