"""Effect engines: what a wired pipeline node DOES when the graph runs.

The stem evaluator stays pure -- these are the injected effects, and the
entry point that boots the server decides they exist (the same law as the
clean host invoker: a runtime given no engines can refuse honestly, one
that acquired a default could touch a machine nobody chose).

Every engine takes (parameters, feeds) and returns (outputs, display):
outputs feed the wires; display is the one line the node card shows.
Lines travel as lists of [x1, y1, x2, y2] in millimetres.
"""
from __future__ import annotations

import json
from typing import Mapping


def convert_value(params: Mapping[str, object], feeds: Mapping[str, object]):
    import math
    if 'in' not in feeds:
        raise ValueError('Wire a value into Convert before running it.')
    value, target = feeds['in'], str(params.get('target_type') or '').lower()
    try:
        if target == 'any':
            converted = value
        elif target == 'text':
            converted = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
        elif target == 'number':
            if isinstance(value, bool):
                raise ValueError('a boolean is not a number')
            converted = float(value)
            if not math.isfinite(converted):
                raise ValueError('number must be finite')
        elif target == 'boolean':
            if type(value) is bool:
                converted = value
            elif type(value) is str and value.casefold() in ('true', 'false'):
                converted = value.casefold() == 'true'
            else:
                raise ValueError('use true or false')
        elif target in ('list', 'object'):
            converted = json.loads(value) if isinstance(value, str) else value
            if type(converted) is not (list if target == 'list' else dict):
                raise ValueError('JSON has the wrong shape')
        else:
            raise ValueError('Choose text, number, boolean, list, object or any as target_type.')
    except (TypeError, ValueError) as error:
        raise ValueError('Cannot convert input to %s. Use a finite number, true/false, or matching JSON.' % target) from error
    return {'out': converted}, target + ' value'


def _local_input_path(path: str, *, label: str) -> str:
    """An input file the graph names must be a local file, never a UNC share.

    A graph is data anyone can hand you; a UNC path in it makes this process
    authenticate to a remote SMB host (NTLM credential leak) and read whatever
    sits there. Local drives only, and the file must exist.
    """
    text = str(path or "").strip()
    if not text:
        raise ValueError("no %s; set it or wire a file in" % label)
    if text.startswith(("\\\\", "//")) or text.upper().startswith(("\\\\?\\UNC", "SMB:", "FILE:")):
        raise ValueError("%s must be a local file, not a network share" % label)
    from .session_files import resolve_sample_input
    text = resolve_sample_input(text) or text
    import os as _os
    if not _os.path.isfile(text):
        raise ValueError("%s does not exist: %s" % (label, text))
    return text


UPDATE_POLICY_SETTINGS = ("update_check_interval_minutes", "update_idle_minutes", "update_auto_apply_on_quit",
                          "update_preview_channel", "update_install_when_idle")  # read by application_update.default_update_policy


def tool_settings(params: Mapping[str, object], feeds: Mapping[str, object]):
    """A tool node is its settings surface as graph parameters."""
    tool = str(params.get("tool") or "").strip()
    if not tool:
        raise ValueError("set the tool parameter")
    held = {str(key): value for key, value in params.items()}
    if tool == 'workshop':
        from .settings_owner import _APPLICATION_SETTING_SPECS, _application_setting_default
        values = {
            'stale_claim_after_idle_minutes': params.get('stale_claim_after_idle_minutes'),
            'archive_after_idle_days': params.get('archive_after_idle_days'),
            'tick_cadence_minutes': params.get('tick_cadence_minutes'),
            'auto_resume': params.get('auto_resume'),
            'resume_max_attempts': params.get('resume_max_attempts'),
            'backup_count': params.get('backup_count'),
            'backup_budget_bytes': params.get('backup_budget_bytes'),
            'recovery_timeout_seconds': params.get('recovery_timeout_seconds'),
            'instance_retry_ms': params.get('instance_retry_ms'),
            'preflight_database_ms': params.get('preflight_database_ms'),
            'broker_start_ms': params.get('broker_start_ms'),
            'home_load_ms': params.get('home_load_ms'),
            'assistant_setup_ms': params.get('assistant_setup_ms'),
            'refusal_poll_ms': params.get('refusal_poll_ms'),
            'quit_watchdog_ms': params.get('quit_watchdog_ms'),
            'account_http_ms': params.get('account_http_ms'),
            'program_wait_ms': params.get('program_wait_ms'),
            'session_minimum_validity_seconds': params.get('session_minimum_validity_seconds'),
            'session_poll_ms': params.get('session_poll_ms'),
            'worker_join_ms': params.get('worker_join_ms'),
            'host_stop_ms': params.get('host_stop_ms'),
            'host_cancel_ms': params.get('host_cancel_ms'),
            'mutation_poll_ms': params.get('mutation_poll_ms'),
            'desktop_refresh_ms': params.get('desktop_refresh_ms'),
            'archive_step_ms': params.get('archive_step_ms'),
            'cloud_shutdown_ms': params.get('cloud_shutdown_ms'),
            'update_shutdown_ms': params.get('update_shutdown_ms'),
            'export_release_ms': params.get('export_release_ms'),
            'toast_visible_ms': params.get('toast_visible_ms'),
            'voice_hold_ms': params.get('voice_hold_ms'),
            'model_request_ms': params.get('model_request_ms'),
            'model_cli_request_ms': params.get('model_cli_request_ms'),
            'keep_running_in_tray': params.get('keep_running_in_tray'),
            'update_check_interval_minutes': params.get('update_check_interval_minutes'),
            'update_idle_minutes': params.get('update_idle_minutes'),
            'update_auto_apply_on_quit': params.get('update_auto_apply_on_quit'),
            'update_preview_channel': params.get('update_preview_channel'),
            'update_install_when_idle': params.get('update_install_when_idle'),
            'forget_idle_agents_hours': params.get('forget_idle_agents_hours'),
            'log_keep_days': params.get('log_keep_days'),
            'cache_limit_gb': params.get('cache_limit_gb'),
            'conversation_retention_days': params.get('conversation_retention_days'),
        }
        from .application_update import saved_application_settings
        saved = saved_application_settings()
        for key, supplied in values.items():
            value = feeds[key] if key in feeds else supplied
            if value is None or key in UPDATE_POLICY_SETTINGS:
                # The update settings are one value in one owner file (spec 4.3): the node shows the live
                # Settings owner, never a copy saved in an older workflow. An explicit edit of the parameter
                # writes the owner (api.setNodeParam -> setApplicationSetting); running the node never does.
                value = saved.get(key, _application_setting_default(key))
            editor, bounds = _APPLICATION_SETTING_SPECS[key]
            if editor == 'boolean':
                if type(value) not in (bool, int) or value not in (0, 1):
                    raise ValueError('%s must be a boolean' % key)
                held[key] = bool(value)
            else:
                if isinstance(value, bool) or str(value) != str(int(value)) or not bounds['min'] <= int(value) <= bounds['max']:
                    raise ValueError('%s is outside its Settings bounds' % key)
                held[key] = int(value)
    return {"out": held}, "%s settings node" % tool

def trigger_emit(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Graph-run placeholder for trigger nodes; automation.py owns scheduling."""
    payload = {str(key): value for key, value in params.items()}
    return {"fire": payload, "payload": payload, "out": payload}, "trigger ready"


def control_foreach(params: Mapping[str, object], feeds: Mapping[str, object]):
    """The base For each node as a runnable graph engine."""
    from .stem_graph_evaluation import as_list, run_stem_operation
    rows = as_list(feeds.get("items") if feeds.get("items") is not None else params.get("items"))
    produced, shown = run_stem_operation("control.foreach", {}, {"items": rows})
    return {"each": produced.get("each"), "results": produced.get("results"), "out": produced.get("results")}, shown


def _lines_of(value: object) -> list:
    if isinstance(value, str):
        value = json.loads(value or "[]")
    if not isinstance(value, list):
        raise ValueError("lines input is not a list")
    return value


def sketch_lines(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Sketch image -> straight line segments (OpenCV, deterministic)."""
    import cv2
    import numpy

    path = _local_input_path(feeds.get("in") or params.get("image_path"), label="image_path")
    image = cv2.imread(path, cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise ValueError("could not read image: %s" % path)
    scale = float(params.get("mm_per_pixel") or 10.0)
    blurred = cv2.GaussianBlur(image, (5, 5), 0)
    edges = cv2.Canny(blurred, 50, 150)
    segments = cv2.HoughLinesP(
        edges,
        rho=1,
        theta=numpy.pi / 180.0,
        threshold=int(params.get("threshold") or 60),
        minLineLength=int(params.get("min_length") or 40),
        maxLineGap=int(params.get("max_gap") or 8),
    )
    lines = []
    for row in (segments if segments is not None else ()):
        x1, y1, x2, y2 = (float(v) for v in row[0])
        lines.append([x1 * scale, y1 * scale, x2 * scale, y2 * scale])
    return {"out": lines}, "%d lines from %s" % (
        len(lines), path.rsplit("\\", 1)[-1].rsplit("/", 1)[-1])


def cad_lines(params: Mapping[str, object], feeds: Mapping[str, object]):
    """DXF file -> the same line segments the sketch engine emits."""
    import ezdxf

    path = _local_input_path(feeds.get("in") or params.get("file_path"), label="file_path")
    wanted_layer = str(params.get("layer") or "").strip()
    document = ezdxf.readfile(path)
    lines = []
    for entity in document.modelspace():
        kind = entity.dxftype()
        if wanted_layer and entity.dxf.layer != wanted_layer:
            continue
        if kind == "LINE":
            s, e = entity.dxf.start, entity.dxf.end
            lines.append([s.x, s.y, e.x, e.y])
        elif kind == "LWPOLYLINE":
            points = list(entity.get_points("xy"))
            for a, b in zip(points, points[1:]):
                lines.append([a[0], a[1], b[0], b[1]])
            if entity.closed and len(points) > 2:
                lines.append([points[-1][0], points[-1][1],
                              points[0][0], points[0][1]])
    return {"out": lines}, "%d lines from %s" % (
        len(lines), path.rsplit("\\", 1)[-1].rsplit("/", 1)[-1])


def watch_lines(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Pass the lines through and show what flowed -- the founder's eyes."""
    lines = _lines_of(feeds.get("in"))
    xs = [v for line in lines for v in (line[0], line[2])]
    ys = [v for line in lines for v in (line[1], line[3])]
    extent = ""
    if lines:
        extent = " · %.1fm x %.1fm" % (
            (max(xs) - min(xs)) / 1000.0, (max(ys) - min(ys)) / 1000.0)
    return {"out": lines}, "%d lines%s" % (len(lines), extent)


def revit_sessions(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Every Revit session listening right now, or the honest zero."""
    from .clean_revit_adapter import live_sessions

    sessions = [s for s in live_sessions() if is_revit_session(s)]
    if not sessions:
        from .clean_revit_adapter import REVIT_ADDIN_ABSENT, revit_addin_years
        if not revit_addin_years():
            return {"out": []}, REVIT_ADDIN_ABSENT
        return {"out": []}, "no Revit session is listening"
    label = ", ".join(
        "%s:%s" % (s.get("document") or "no document", s["port"])
        for s in sessions)
    return {"out": sessions}, "%d session(s): %s" % (len(sessions), label)


def revit_build_walls(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Build one wall per wired line through the one Revit adapter."""
    from .clean_revit_adapter import build_walls
    return build_walls(params, _lines_of(feeds.get("in")))


class BrainSilent(Exception):
    """The brain gave us no usable answer inside the budget.

    Carried, not raised out of the engines: a card that says what the brain
    did is an answer; a card that waits out a wedged daemon is not.
    """


def _brain_call(tool: str, arguments: Mapping[str, object], *, budget: float | None = None,
                actor: str | None = None) -> str:
    from . import brain_files
    try:
        answer = brain_files.call(tool, dict(arguments))
    except ValueError as refusal:
        raise BrainSilent(str(refusal)) from refusal
    return answer if isinstance(answer, str) else json.dumps(answer)


def brain_recall(params: Mapping[str, object], feeds: Mapping[str, object]):
    """What the application's Brain holds that matches a prompt -- the founder's memory."""
    prompt = str(feeds.get("in") or params.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("set the prompt parameter or wire text in")
    try:
        answer = str(_brain_call("brain.context", {"prompt": prompt}))
    except BrainSilent as silence:
        return {"out": ""}, "no recall: %s" % silence
    try:
        facts = json.loads(answer).get("facts") or []
    except (ValueError, AttributeError):
        facts = []
    lines = ["- " + str(fact.get("text") or "").strip() for fact in facts
             if isinstance(fact, Mapping) and str(fact.get("text") or "").strip()]
    return {"out": "\n".join(lines)}, (
        "%d context line(s) for %r" % (len(lines), prompt[:32])
    )


def _brain_fact_count(answer: str) -> int:
    """How many rows the brain actually returned, never a guessed number."""
    text = answer.strip()
    if not text:
        return 0
    try:
        parsed = json.loads(text)
    except ValueError:
        return len([line for line in text.splitlines() if line.strip()])
    if isinstance(parsed, list):
        return len(parsed)
    if isinstance(parsed, dict):
        for key in ("facts", "rows", "results", "items"):
            if isinstance(parsed.get(key), list):
                return len(parsed[key])
    return len([line for line in text.splitlines() if line.strip()])


def brain_facts(params: Mapping[str, object], feeds: Mapping[str, object]):
    """How many facts the live brain holds right now.

    This card used to ask brain.list_facts with no arguments, which returns
    EVERY fact: measured on the founder's brain, 54,076 rows in 88.7 s. The
    card wanted one number and paid for the whole store, so it always ran out
    of time and read "timed out". brain.health carries the same count and
    answers in 1.8 s, so that is what a count asks for.
    """
    try:
        answer = str(_brain_call("brain.health", {}))
    except BrainSilent as silence:
        return {"out": ""}, "no fact count: %s" % silence
    try:
        health = json.loads(answer)
    except ValueError:
        return {"out": answer}, "the brain answered something this card cannot read"
    if not isinstance(health, Mapping):
        return {"out": answer}, "the brain answered something this card cannot read"
    facts = health.get("facts")
    if not isinstance(facts, int):
        return {"out": answer}, "the brain did not report a fact count"
    skills = health.get("skills")
    said = "%d fact row(s) in the brain" % facts
    if isinstance(skills, int):
        said += ", %d skill(s)" % skills
    return {"out": json.dumps({"facts": facts, "skills": skills}), "facts": facts}, said


def brain_write_reviewed(_params: Mapping[str, object], _feeds: Mapping[str, object]):
    """A reviewed workflow may carry Brain write ops; dispatch consumes the grant."""
    raise ValueError("brain.write runs only through a reviewed owner grant")


def revit_read(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Run one declared Revit read against a chosen session."""
    from .clean_revit_adapter import invoke, live_sessions

    op = str(params.get("operation") or "revit.list_walls").strip()
    sessions = [s for s in live_sessions() if s.get("revit_version")]
    if not sessions:
        raise ValueError("no Revit session is listening")
    # Verb inputs (elements, view_id, ...) ride along; operation/session are this node's own.
    # A read node never carries an approval, so a write op through it stays refused.
    arguments = {k: v for k, v in params.items()
                 if k not in ("operation", "session", "grant", "approval", "permit")}
    answer = invoke(op, {**arguments, "instance": str(params.get("session") or "").strip()})
    rows = answer.get("result") or []
    return {"out": rows}, "%d row(s) from %s" % (len(rows), op)


def autocad_verb(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Run one declared AutoCAD verb (layers, linetypes) on the live AutoCAD broker.

    A side-effect verb needs the approval wired into this node (grant socket or param).
    """
    from .clean_autocad_adapter import invoke

    op = str(params.get("operation") or "autocad.layer_list").strip()
    arguments = {k: v for k, v in params.items() if k not in ("operation", "session")}
    grant = feeds.get("grant") if isinstance(feeds, Mapping) else None
    if grant is not None and "grant" not in arguments:
        arguments["grant"] = grant
    if "_acad_effect" in params:
        # Released by its own Canvas Approve card: the grant binds exactly the reviewed layer write.
        from .clean_autocad_adapter import layer_effect
        from .hook_decision import canvas_revit_grant
        reviewed = params["_acad_effect"] if isinstance(params["_acad_effect"], Mapping) else {}
        effect = layer_effect(op, params, reviewed.get("drawing_target") or {})
        arguments = {"grant": canvas_revit_grant(op, effect), "mods_store": params.get("mods_store"), **effect}
    answer = invoke(op, {**arguments, "instance": str(params.get("session") or "").strip()})
    rows = answer.get("result")
    return {"out": rows, **({"receipt": answer["receipt"]} if answer.get("receipt") else {})}, "%s on %s" % (
        op, answer.get("document") or answer.get("port"))


def is_autocad_session(session: Mapping[str, object]) -> bool:
    """An AutoCAD broker names itself on /ping: service "acad-mcp"."""
    return session.get("service") == "acad-mcp"


def is_revit_session(session: Mapping[str, object]) -> bool:
    """Only a session that names its Revit version is a Revit session.

    Other brokers in the shared port range (AutoCAD, 3ds Max) are not Revit.
    """
    return bool(session.get("revit_version")) and not is_autocad_session(session)


def cad_lines_from_host(params: Mapping[str, object],
                        feeds: Mapping[str, object]):
    """Read line work from the LIVE AutoCAD session, not a file."""
    from .clean_revit_adapter import _call, live_sessions

    acad = [s for s in live_sessions() if is_autocad_session(s)]
    if not acad:
        raise ValueError("no AutoCAD session is listening")
    layer = str(params.get("layer") or "").strip()
    script = """
var rows = new List<Dictionary<string,object>>();
var db = Doc.Database;
using (var tr = db.TransactionManager.StartTransaction()) {
    var bt = (BlockTable)tr.GetObject(db.BlockTableId, OpenMode.ForRead);
    var ms = (BlockTableRecord)tr.GetObject(bt[BlockTableRecord.ModelSpace], OpenMode.ForRead);
    foreach (ObjectId id in ms) {
        var ent = tr.GetObject(id, OpenMode.ForRead) as Entity;
        if (ent == null) continue;
        var ln = ent as Line;
        if (ln == null) continue;
        rows.Add(new Dictionary<string,object>{
            {"x1", ln.StartPoint.X}, {"y1", ln.StartPoint.Y},
            {"x2", ln.EndPoint.X}, {"y2", ln.EndPoint.Y},
            {"layer", ent.Layer}
        });
    }
    tr.Commit();
}
result = rows;
"""
    answer = _call(acad[-1]["port"], "/exec", {
        "code": script, "transaction_name": "ArchHub read lines"})
    if answer.get("status") != "ok":
        raise ValueError("AutoCAD refused: %s" % answer.get("error"))
    lines = []
    for row in (answer.get("result") or []):
        if layer and str(row.get("layer") or "") != layer:
            continue
        lines.append([
            float(row["x1"]), float(row["y1"]),
            float(row["x2"]), float(row["y2"]),
        ])
    return {"out": lines}, "%d lines from the live drawing" % len(lines)


def connector_status(params: Mapping[str, object],
                     feeds: Mapping[str, object]):
    """One connector's real state, as a node on the canvas."""
    wanted = str(params.get("connector") or "").strip().casefold()
    catalogue = probe_connectors()
    if wanted:
        catalogue = [c for c in catalogue if c["id"] == wanted]
        if not catalogue:
            raise ValueError("no connector named %r" % wanted)
    live = [c for c in catalogue if c["state"] in ("connected", "listening")]
    return (
        {"out": catalogue},
        "%d/%d live · %s" % (
            len(live), len(catalogue),
            ", ".join("%s %s" % (c["name"], c["state"]) for c in catalogue[:4]),
        ),
    )




def _skill_description(text: str) -> str:
    """The front-matter description, including a YAML folded or literal block.

    A description written as "description: >" continues on the indented
    lines below it; reading only the first line rendered one of the five
    binding laws as a lone ">" in the composed thinking chain.
    """
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not line.startswith("description:"):
            continue
        head = line.split(":", 1)[1].strip()
        if head and head not in (">", "|", ">-", "|-"):
            return head[:240]
        parts = []
        for continuation in lines[index + 1:]:
            if continuation.strip() == "" and not parts:
                continue
            if continuation.startswith((chr(32), chr(9))):
                parts.append(continuation.strip())
            else:
                break
        return " ".join(parts)[:240]
    return ""


def _is_link(path) -> bool:
    """A symlink, a junction, or any other Windows reparse point (each can lead out of a folder)."""
    import os
    import stat
    info = os.lstat(path)
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def expected_skills_root(base, parts):
    """The skills folder at its expected place (the resolved home or app folder plus fixed names), or None when
    any folder on the way is a link, junction or reparse point, or it resolves anywhere else. Fail closed."""
    import os
    from pathlib import Path
    try:
        expected = Path(base).resolve(strict=True)
        for part in parts:
            expected = expected / part
            if _is_link(expected):
                return None
        same = os.path.normcase(str(expected.resolve(strict=True))) == os.path.normcase(str(expected))
        return expected if same and expected.is_dir() else None
    except (OSError, ValueError) as refused:
        import logging
        logging.getLogger(__name__).debug("Skills folder refused (missing, linked or redirected): %s", refused)
        return None


def contained_skill_file(manifest, entry, real_root):
    """The resolved skill file, only when it and its folder are plain (no link or junction) and stay inside
    the resolved skills root. Any error refuses: the caller skips it."""
    try:
        for part in {entry, manifest}:
            if _is_link(part):
                return None
        real = manifest.resolve(strict=True)
        real.relative_to(real_root)
        return real if real.is_file() else None
    except (OSError, ValueError) as refused:
        import logging
        logging.getLogger(__name__).debug("Skill file refused (link, outside its root, or unreadable): %s", refused)
        return None


def skills_catalogue(params: Mapping[str, object], feeds: Mapping[str, object]):
    """Every skill this machine holds, as one list any agent can read.

    The shared library: Claude's skills, Codex's skills, and anything the
    brain has minted -- one answer, one shape, so an agent mounting
    ArchHub on ANY machine asks one node instead of hunting folders.
    """
    import os
    from pathlib import Path

    wanted = str(params.get("match") or "").strip().casefold()
    home = Path(os.path.expanduser("~"))
    app = Path(__file__).resolve().parents[1]
    found = []
    seen = set()
    # The founder's live folders first (his own edits win on his own desk),
    # then the library the installer ships, so a colleague's machine holds
    # the same skills he has.
    for base, parts, source, kind, agent in (
        (home, (".claude", "skills"), "claude", "SKILL.md", "Claude Code"),
        (home, (".codex", "skills"), "codex", "SKILL.md", "Codex"),
        (app, ("skills", "claude"), "claude", "SKILL.md", "Claude Code"),
        (app, ("skills", "codex"), "codex", "SKILL.md", "Codex"),
        # Every other installed agent's own skills folder (model agnostic: any vendor's skill is adoptable).
        (home, (".agents", "skills"), "agents", "SKILL.md", "Shared agent skills"),
        (home, (".gemini", "skills"), "gemini", "SKILL.md", "Gemini CLI"),
        (home, (".gemini", "extensions"), "gemini", "gemini-extension.json", "Gemini CLI"),
        (home, (".config", "opencode", "skills"), "opencode", "SKILL.md", "OpenCode"),
        (home, (".config", "opencode", "skill"), "opencode", "SKILL.md", "OpenCode"),
        (home, (".copilot", "skills"), "copilot", "SKILL.md", "GitHub Copilot"),
        (home, (".cursor", "skills"), "cursor", "SKILL.md", "Cursor"),
        (home, (".config", "goose", "recipes"), "goose", "recipe", "Goose"),
        (Path(os.environ.get("APPDATA") or home), ("Block", "goose", "config", "recipes"), "goose", "recipe", "Goose"),
    ):
        real_root = expected_skills_root(base, parts)
        if real_root is None:
            continue
        try:
            entries = sorted(real_root.iterdir())
        except OSError:
            continue
        for entry in entries:
            if kind == "recipe":
                manifest, name = entry, entry.stem
                if entry.suffix.lower() not in (".yaml", ".yml"):
                    continue
            else:
                manifest, name = entry / kind, entry.name
            manifest = contained_skill_file(manifest, entry, real_root)
            if manifest is None:
                continue
            if (source, name) in seen:
                continue
            seen.add((source, name))
            try:
                text = manifest.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if kind == "gemini-extension.json":
                try:
                    description = str(json.loads(text).get("description") or "")[:240]
                except (ValueError, AttributeError):
                    continue
            else:
                description = _skill_description(text)
            record = {
                "name": name, "source": source, "agent": agent,
                "description": description,
                "path": str(manifest),
            }
            if wanted and wanted not in (
                name + " " + description
            ).casefold():
                continue
            found.append(record)
    return (
        {"out": found},
        "%d skill(s)%s" % (
            len(found), " matching %r" % wanted if wanted else "",
        ),
    )


def skill_read(params: Mapping[str, object], feeds: Mapping[str, object]):
    """One skill's full instructions, ready to hand to any agent."""
    name = str(params.get("skill") or "").strip()
    if not name:
        raise ValueError("set the skill parameter to a skill name")
    catalogue, _ = skills_catalogue({"match": name}, {})
    entries = catalogue["out"]
    if not entries:
        raise ValueError("no skill named %r on this machine" % name)
    exact = [e for e in entries if e["name"].casefold() == name.casefold()]
    chosen = (exact or entries)[0]
    from pathlib import Path

    body = Path(chosen["path"]).read_text(encoding="utf-8", errors="replace")
    return (
        {"out": body},
        "%s/%s · %d chars" % (chosen["source"], chosen["name"], len(body)),
    )


def thinking_chain(params: Mapping[str, object], feeds: Mapping[str, object]):
    """The founder's skills, composed into ONE ordered thinking algorithm.

    Not a pile of separate documents: the binding laws first, then the
    method skills in the order they must be obeyed, then the domain
    skills that apply to the work at hand. This is the single text an
    agent mounts to inherit how the founder works.
    """
    catalogue, _ = skills_catalogue({}, {})
    entries = {e["name"]: e for e in catalogue["out"]}
    topic = str(params.get("topic") or "").strip().casefold()
    # The spine: laws that bind EVERY agent, in the order they apply.
    spine = [
        "ship-discipline", "solution-only", "ponytail",
        "agent-failure-rca", "graphify",
    ]
    stages = []
    for name in spine:
        entry = entries.get(name)
        if entry is None:
            continue
        stages.append({
            "stage": "law", "name": name,
            "description": entry["description"],
        })
    for name, entry in sorted(entries.items()):
        if name in spine:
            continue
        haystack = (name + " " + entry["description"]).casefold()
        if topic and topic not in haystack:
            continue
        stages.append({
            "stage": "domain", "name": name,
            "description": entry["description"],
        })
    laws = [s for s in stages if s["stage"] == "law"]
    lines = ["THINKING CHAIN%s" % (" for %r" % topic if topic else "")]
    lines.append("")
    lines.append("BINDING LAWS (in order, every agent, every task):")
    for index, item in enumerate(laws, 1):
        lines.append("  %d. %s -- %s" % (index, item["name"],
                                         item["description"][:150]))
    lines.append("")
    lines.append("APPLICABLE SKILLS:")
    for item in stages:
        if item["stage"] == "law":
            continue
        lines.append("  - %s: %s" % (item["name"], item["description"][:120]))
    return (
        {"out": chr(10).join(lines)},
        "%d law(s) + %d skill(s) composed" % (
            len(laws), len(stages) - len(laws),
        ),
    )


PIPELINE_ENGINES = {
    "data.convert": convert_value,
    "vision.sketch_lines": sketch_lines,
    "cad.read_lines": cad_lines,
    "cad.host_lines": cad_lines_from_host,
    "autocad.verb": autocad_verb,
    "lines.watch": watch_lines,
    "revit.sessions": revit_sessions,
    "revit.read": revit_read,
    "revit.build_walls": revit_build_walls,
    "brain.recall": brain_recall,
    "brain.facts": brain_facts,
    "brain.write": brain_write_reviewed,
    "connector.status": connector_status,
    "skills.catalogue": skills_catalogue,
    "skills.read": skill_read,
    "skills.thinking_chain": thinking_chain,
    "tool.studio": tool_settings,
    "tool.workshop": tool_settings,
    "tool.brain": tool_settings,
    "tool.baboom": tool_settings,
    "tool.connectors": tool_settings,
    "tool.cloud": tool_settings,
    "trigger.emit": trigger_emit,
    "trigger.schedule": trigger_emit,
    "trigger.file": trigger_emit,
    "trigger.host": trigger_emit,
    "trigger.approval": trigger_emit,
    "trigger.webhook": trigger_emit,
    "control.foreach": control_foreach,
}



def probe_connectors():
    """Every connector the design names, each with its REAL state now.

    connected = answering a live handshake; listening = a port is open;
    installed = present on this machine but not attached; absent = not
    found. Nothing is guessed and nothing is hidden.
    """
    import os
    import socket
    import subprocess

    found = []

    def port_open(port, host="127.0.0.1", timeout=0.15):
        probe = socket.socket()
        probe.settimeout(timeout)
        try:
            return probe.connect_ex((host, port)) == 0
        finally:
            probe.close()

    from .clean_revit_adapter import live_sessions
    revit = []
    acad = []
    try:
        for session in live_sessions():
            if is_autocad_session(session):
                acad.append(session)
            elif is_revit_session(session):
                revit.append(session)
    except Exception:
        pass
    # Every row says whether the product can DRIVE the host, not only see it.
    # A row with no drive is never shown green: the founder's rule is that
    # nothing appears that is not wired.
    from colleague_setup import _setup_host_installations
    from .host_brokers import _running

    installed = _setup_host_installations() if not (revit and acad) else {}
    for host, name, drive, exe, sessions in (
        ("revit", "Revit", "revit.build_walls", "Revit.exe", revit),
        ("autocad", "AutoCAD", "cad.host_lines", "acad.exe", acad),
    ):
        if sessions:
            state, detail = "connected", "%d session(s)" % len(sessions)
        elif _running((exe,)):
            state, detail = "running", "open - no wire connected (broker not answering)"
        elif installed.get(host):
            state, detail = "installed", "installed - no running host detected"
        else:
            state, detail = "absent", "no installation or running host detected"
        found.append({"id": host, "name": name, "drive": drive, "state": state, "detail": detail})
    appdata = os.environ.get("APPDATA", "")
    speckle_installed = bool(appdata) and os.path.isdir(
        os.path.join(appdata, "Speckle")
    )
    # The wire is the push_speckle card (library_engines.push_speckle): it
    # commits over the Speckle server API with the stored token, so it does
    # not depend on the desktop Manager being installed.
    found.append({
        "id": "speckle", "name": "Speckle", "drive": "library.push_speckle",
        "state": "installed" if speckle_installed else "absent",
        "detail": (
            "Manager installed · push_speckle commits with the stored token"
            if speckle_installed
            else "Manager not found · push_speckle commits with the stored token"
        ),
    })
    # Every other program the founder works with: Max, Rhino, Blender, Excel,
    # Word, PowerPoint, Outlook, Notion, Dropbox and the rest of the old
    # catalogue. Each row is probed for real and names its wire; a host with
    # no wire yet says so instead of disappearing.
    from .host_brokers import probe_catalogue_rows, probe_host_rows
    found.extend(probe_host_rows())
    found.extend(probe_catalogue_rows())
    return found


from .host_brokers import ENGINES as _HOST_ENGINES  # noqa: E402

PIPELINE_ENGINES.update(_HOST_ENGINES)
from .nodeslib_v2_engines import ENGINES as _NODESLIB_V2_ENGINES  # noqa: E402
PIPELINE_ENGINES.update(_NODESLIB_V2_ENGINES)
# The node library offered 53 cards and only 22 could run: dropping one of the
# other 31 put a card in the browser's memory only, invisible to Run and gone
# on reload. These engines close 20 of that gap; the 11 that remain are named
# in library_engines.LIBRARY_ITEMS_WITHOUT_ENGINE so the library can grey them.
from .library_engines import LIBRARY_ENGINES as _LIBRARY_ENGINES  # noqa: E402
PIPELINE_ENGINES.update(_LIBRARY_ENGINES)
from .domains.selfext import run_mod_node as _run_mod_node  # noqa: E402
PIPELINE_ENGINES["mods.run"] = _run_mod_node
# The base catalogue's AI and Skill stems run on the same routes.
from .library_engines import STEM_EFFECT_ENGINES as _STEM_EFFECT_ENGINES  # noqa: E402
PIPELINE_ENGINES.update(_STEM_EFFECT_ENGINES)
from .native_host_tools import TOOL_ENGINES as _HOST_TOOL_ENGINES  # noqa: E402
PIPELINE_ENGINES.update(_HOST_TOOL_ENGINES)

__all__ = ["PIPELINE_ENGINES", "probe_connectors"]
