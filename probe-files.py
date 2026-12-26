"""Runs the settings-file cases as the CI driver does. Prints outcomes, exception classes, verdicts and rule names only."""
import collections
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

app = Path("11.ARCHHUB-APP").resolve()
scratch = Path(tempfile.mkdtemp(prefix="ci-test-"))
env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
for key, suffix in (("USERPROFILE", "profile"), ("HOME", "profile"), ("LOCALAPPDATA", "profile/AppData/Local"),
                    ("APPDATA", "profile/AppData/Roaming"), ("TEMP", "temp"), ("TMP", "temp")):
    (scratch / suffix).mkdir(parents=True, exist_ok=True)
    env[key] = str(scratch / suffix)
raw = scratch / "raw.xml"
done = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
                       "02.TESTS/tests/test_approval_bypasses.py", "-k", "hold_the_run_mode or which_model_runs",
                       "--junitxml=" + str(raw), "-o", "junit_logging=no"],
                      cwd=app, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600)
print("exit", done.returncode)
seen = collections.Counter()
for case in ET.parse(raw).iter("testcase"):
    bad = next((part for part in case if part.tag in ("failure", "error")), None)
    if bad is None:
        seen["passed"] += 1
        continue
    text = (bad.get("message") or "") + "\n" + (bad.text or "")
    kind = re.match(r"\w+", bad.get("message") or "")
    rules = re.search(r"'rules': (\[[a-z', -]*\])", text)
    verdict = re.search(r"'verdict': '([a-z]+)'", text)
    where = re.findall(r"([a-z_]+\.py):(\d+): (\w+)?", text)[-1:]
    seen[" | ".join(map(str, (case.get("name").split("[")[0], bad.tag, kind and kind.group(), verdict and verdict.group(1),
                              rules and rules.group(1), where)))] += 1
for line, count in seen.items():
    print(count, "x", line)
