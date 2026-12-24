"""What the release workflow does for each way it can be started: which jobs and steps run, with which rights.

These checks lived in test_goose_source.py. The Goose build is gone; the obligations on the release build are not.
"""
import re
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")
REPO = Path(__file__).resolve().parents[3]
RELEASE = [("workflow_dispatch", "release"), ("repository_dispatch", None)]
# Every step a release runs, in order. A step added to or dropped from release.yml changes this list on purpose.
RELEASE_STEPS = {
    "build": [
        "Check out selected runtime and installer",
        "Bind the approved source revision and independent broker review",
        "Use the reviewed Studio build runtime",
        "Install locked Studio build dependencies",
        "Use the Python that runs the release court and the update check",
        "Install the release court's runtime and the installer compiler",
        "Prove no hook or child the app registers opens a console window",
        "Name missing Autodesk SDKs before the engine compile",
        "Supply the runner's Rust toolchain to the ArchHub compiler",
        "Assign immutable build identity",
        "Verify independent broker review",
        "Use Setup's Python for the packed connector runtime",
        "Compile Studio and installer from verified source snapshots",
        "Prove installed users' updater accepts this build (dry run)",
        "Retain exact installer and metadata for review",
    ],
    "publish": [
        "Check out the publish check at the built revision",
        "actions/setup-python@v6",
        "Install the update parser's runtime",
        "Download this run's exact build artifact",
        "Verify and publish complete updater release",
    ],
}
# A build-only run ends differently: checksums beside the installer, and nothing that leads to a release.
BUILD_ONLY_STEPS = RELEASE_STEPS["build"][:-2] + ["Prepare build-only artifact checksums",
                                                  "Retain build-only installer and release evidence"]
KEPT_ON_FAILURE = "Retain failed snapshot and partial build for inspection"
EVIDENCE = ["ArchHub-Setup-0.exe", "release.json", "release-notes.md", "source-manifest.tsv",
            "installed-source-manifest.tsv", "studio-build.json", "BUILD_METADATA.json"]


@pytest.fixture(scope="module")
def workflow():
    return yaml.safe_load((REPO / ".github/workflows/release.yml").read_text(encoding="utf-8"))


def _evaluate(expression, context, status):
    """The subset of GitHub expressions used here, including the implicit success guard."""
    if expression is None:
        return status == "success"
    text = str(expression).strip()
    if text.startswith("${{") and text.endswith("}}"):
        text = text[3:-2]
    checks = {"success": status == "success", "failure": status == "failure", "cancelled": status == "cancelled", "always": True}
    if not any(f"{name}()" in text for name in checks) and status != "success":
        return False
    for name, value in checks.items():
        text = text.replace(f"{name}()", repr(value))
    def reference(match):
        name = match[0]
        step, output, _key = name.partition(".outputs.")
        if output and f"{step}.outcome" in context:
            return repr(context.get(name, ""))
        return repr(context[name])

    text = re.sub(r"\b(?:github|inputs|steps)(?:\.[a-zA-Z_][a-zA-Z0-9_-]*)+", reference, text)
    text = re.sub(r"!(?!=)", " not ", text).replace("&&", " and ").replace("||", " or ")
    return bool(eval(text.strip(), {"__builtins__": {}}, {}))


def _ran(workflow, event, mode, results=None):
    """Run step guards in source order, exposing only already-completed step outputs."""
    results = results or {}
    ran, statuses = {}, {}
    triggers = workflow.get("on", workflow.get(True))
    defaults = {f"inputs.{name}": spec.get("default", False if spec["type"] == "boolean" else "")
                for name, spec in triggers["workflow_dispatch"]["inputs"].items()}
    for name, job in workflow["jobs"].items():
        needs = job.get("needs", [])
        needs = [needs] if isinstance(needs, str) else needs
        context = {**defaults, "github.event_name": event, "github.ref": "refs/heads/main",
                   "inputs.mode": mode}
        if not all(statuses.get(need) == "success" for need in needs) or not _evaluate(job.get("if"), context, "success"):
            continue
        ran[name], status = [], "success"
        for step in job["steps"]:
            step_id = step.get("id")
            outcome, outputs = "skipped", {}
            if _evaluate(step.get("if"), context, status):
                ran[name].append(step.get("name", step.get("uses", "")))
                outcome, outputs = results.get(step_id, ("success", {}))
                if outcome in ("failure", "cancelled"):
                    status = outcome
            if step_id:
                context[f"steps.{step_id}.outcome"] = outcome
                context.update({f"steps.{step_id}.outputs.{key}": value for key, value in outputs.items()})
        statuses[name] = status
    return ran


def test_a_build_only_run_reads_the_repository_and_never_publishes(workflow):
    ran = _ran(workflow, "workflow_dispatch", "build")
    assert set(ran) == {"build"}
    assert workflow["permissions"] == {"contents": "read"}
    job = workflow["jobs"]["build"]
    assert job["permissions"] == {"contents": "read"}
    steps = [step for step in job["steps"] if step.get("name") in ran["build"]]
    body = yaml.safe_dump(steps, width=10**6)
    assert "build_release.ps1" in body
    for forbidden in ("publish_release", "gh release", "GH_TOKEN", "github.token", "persist-credentials: true"):
        assert forbidden not in body, forbidden
    uploads = [step for step in steps if step.get("uses", "").startswith("actions/upload-artifact@")]
    assert len(uploads) == 1


def test_only_a_release_run_reaches_the_publish_job(workflow):
    for event, mode in RELEASE:
        ran = _ran(workflow, event, mode)
        assert set(ran) == {"build", "publish"}, (event, set(ran))
        published = [step for step in workflow["jobs"]["publish"]["steps"]
                     if "publish_release.ps1" in step.get("run", "")]
        assert len(published) == 1 and published[0]["name"] in ran["publish"]
    assert "build" in workflow["jobs"]["publish"]["needs"]
    modes = workflow.get("on", workflow.get(True))["workflow_dispatch"]["inputs"]["mode"]
    assert modes["default"] == "release" and "build" in modes["options"]
    for mode in [*(name for name in modes["options"] if name != "release"), "unexpected"]:
        assert "publish" not in _ran(workflow, "workflow_dispatch", mode), mode


def test_a_failed_build_never_publishes(workflow):
    source = next(step for step in workflow["jobs"]["build"]["steps"] if step.get("id") == "source")
    for event, mode in RELEASE:
        ran = _ran(workflow, event, mode, {"source": ("failure", {})})
        assert set(ran) == {"build"} and source["name"] in ran["build"]
        assert not any("build_release.ps1" in step.get("run", "") for step in workflow["jobs"]["build"]["steps"]
                       if step.get("name") in ran["build"])


@pytest.mark.parametrize("event,mode", [("workflow_dispatch", "build"), *RELEASE])
def test_the_installer_build_uses_locked_studio_dependencies_and_the_x64_toolchain(workflow, event, mode):
    steps = workflow["jobs"]["build"]["steps"]
    ran = _ran(workflow, event, mode)["build"]
    checkout = next(step for step in steps if step.get("uses", "").startswith("actions/checkout@"))
    install = next(step for step in steps if step.get("run", "").strip().startswith("npm "))
    packaging = next(step for step in steps if "build_release.ps1" in step.get("run", "")
                     and "vcvars64.bat" in step["run"])
    assert install["run"].split()[:2] == ["npm", "ci"]  # the lock file decides, never a fresh resolve
    assert install["working-directory"] == checkout["with"]["path"] + "/11.ARCHHUB-APP"
    node = next(step for step in steps if step.get("uses", "").startswith("actions/setup-node@"))
    assert ran.index(node["name"]) < ran.index(install["name"]) < ran.index(packaging["name"])
    run = packaging["run"]
    assert "Microsoft.VisualStudio.Component.VC.Tools.x86.x64" in run
    assert "VC/Auxiliary/Build/vcvars64.bat" in run
    assert "03.TOOLS/tools/archhub-compiler/target/msvc" in run
    assert run.index("'setup_x64.bat'") < run.index("build_release.ps1 `")


def _uploads(workflow, ran):
    return [step for step in workflow["jobs"]["build"]["steps"]
            if step.get("name") in ran and step.get("uses", "").startswith("actions/upload-artifact@")]


@pytest.mark.parametrize("event,mode,steps", [
    *((event, mode, RELEASE_STEPS) for event, mode in RELEASE),
    ("workflow_dispatch", "build", {"build": BUILD_ONLY_STEPS}),
])
def test_every_step_runs_in_order(workflow, event, mode, steps):
    assert _ran(workflow, event, mode) == steps
    for name in RELEASE_STEPS:
        assert not [step for step in workflow["jobs"][name]["steps"] if step.get("continue-on-error")], name


@pytest.mark.parametrize("event,mode,artifact,extra", [
    *((event, mode, "archhub-installer-", []) for event, mode in RELEASE),
    ("workflow_dispatch", "build", "archhub-build-", ["ArchHub-Setup-0.exe.sha256"]),
])
def test_the_uploaded_files_are_exactly_these(workflow, event, mode, artifact, extra):
    [upload] = _uploads(workflow, _ran(workflow, event, mode)["build"])
    assert upload["with"]["name"].startswith(artifact)
    assert upload["with"]["if-no-files-found"] == "error"
    assert sorted(upload["with"]["path"].split()) == sorted("release-output/" + name for name in EVIDENCE + extra)


@pytest.mark.parametrize("outcome", ["failure", "cancelled"])
def test_a_stopped_installer_build_never_uploads_an_installer_or_publishes(workflow, outcome):
    for event, mode in [*RELEASE, ("workflow_dispatch", "build")]:
        ran = _ran(workflow, event, mode, {"installer": (outcome, {})})
        assert set(ran) == {"build"}, (event, mode)
        kept = [KEPT_ON_FAILURE] if outcome == "failure" and mode != "build" else []
        assert [step["name"] for step in _uploads(workflow, ran["build"])] == kept, (event, mode)


def test_the_ways_to_start_the_workflow_are_known(workflow):
    modes = workflow.get("on", workflow.get(True))["workflow_dispatch"]["inputs"]["mode"]["options"]
    # "hotfix" is the in-place fix channel, on the branches that carry its job.
    assert modes == ["release", "build", "verify-published"] + ["hotfix"] * ("hotfix" in workflow["jobs"])
    assert set(_ran(workflow, "workflow_dispatch", "verify-published")) == {"verify-published"}
