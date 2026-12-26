"""Workshop tasks: one table in the Workshop mailbox SQLite, claimed atomically.

Prior art: Paperclip issues.ts checkout. A claim is one conditional UPDATE; the row
changes only when it is free, its lease expired, or the claimant already holds it.
A lease that lapses frees the task for the next agent; nothing runs on a timer.

Adapted from DeepSeek Harness 8bd07339 (MIT, (c) 2026 DeepSeek).
Every task write names the revision it read. A stale revision conflicts.
"""
import copy
import json
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
from uuid import uuid4

SCHEMA = ("CREATE TABLE IF NOT EXISTS workshop_tasks(id TEXT PRIMARY KEY, title TEXT NOT NULL, "
          "status TEXT NOT NULL CHECK(status IN ('open','claimed','done')), owner TEXT, owner_label TEXT, "
          "lease_until REAL, result TEXT, created_by TEXT NOT NULL, created_at TEXT NOT NULL, "
          "updated_at TEXT NOT NULL, session_path TEXT, purpose TEXT, project TEXT, "
          "archived INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 0, "
          "outcome TEXT, write_open INTEGER NOT NULL DEFAULT 0, capacity TEXT, members TEXT, parent_id TEXT, "
          "archive_previous TEXT, archive_revision INTEGER) STRICT")
TASKS_NODE = {'id': 'workshop.tasks', 'params': {'lease_seconds': 900, 'stale_hours': 24, 'max_runs': 2}}
UI_STATUS = {"open": "PLANNED", "claimed": "WIP", "done": "DONE"}


class TaskNotFound(ValueError):
    """The task id is not in the Workshop table."""
    code = "NOT_FOUND"

    def __init__(self, task):
        self.task = task
        super().__init__("No such Workshop task")


class TaskConflict(Exception):
    """The write named a revision that is no longer the row's revision."""
    code = "CONFLICT"

    def __init__(self, task, revision):
        self.task = task
        self.revision = revision
        super().__init__("Task write conflict")


class TaskLeaseLost(Exception):
    """The owner no longer holds the lease this write relies on."""
    code = "LEASE_LOST"

    def __init__(self, task):
        self.task = task
        super().__init__("Task lease lost")


class TaskLimitReached(Exception):
    """Another run would pass the capacity parameter."""
    code = "LIMIT_REACHED"

    def __init__(self, task):
        self.task = task
        super().__init__("LIMIT_REACHED")


class TaskCheckFailed(ValueError):
    """The session's done check did not pass; the session stays open (blocked after three tries)."""
    code = "CHECK_FAILED"

    def __init__(self, task, reason, blocked=False):
        self.task = task
        self.blocked = blocked
        lead = "Done refused, blocked after 3 failed checks: " if blocked else "Done refused, the done check failed: "
        super().__init__(lead + reason)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _add_column(history, column):
    """Two processes opening one old database together may both try the add; the second finds it done."""
    import sqlite3
    try:
        history._db.execute("ALTER TABLE workshop_tasks ADD COLUMN " + column)
    except sqlite3.OperationalError as error:
        if "duplicate column" not in str(error).lower():
            raise


def _ensure(history):
    """The task table is the association: session_path is that task's .archhub file."""
    history._db.execute(SCHEMA)
    names = {row[1] for row in history._db.execute("PRAGMA table_info(workshop_tasks)")}
    if "session_path" not in names:
        _add_column(history, "session_path TEXT")
    if "archived" not in names:
        _add_column(history, "archived INTEGER NOT NULL DEFAULT 0")
    if "archive_previous" not in names:
        _add_column(history, "archive_previous TEXT")
    if "archive_revision" not in names:
        _add_column(history, "archive_revision INTEGER")
    if "purpose" not in names:
        _add_column(history, "purpose TEXT")
    if "project" not in names:
        _add_column(history, "project TEXT")
    if "revision" not in names:
        _add_column(history, "revision INTEGER NOT NULL DEFAULT 0")
    if "outcome" not in names:
        _add_column(history, "outcome TEXT")
    if "write_open" not in names:
        _add_column(history, "write_open INTEGER NOT NULL DEFAULT 0")
    if "capacity" not in names:
        _add_column(history, "capacity TEXT")
    if "members" not in names:
        _add_column(history, "members TEXT")
    if "handover_route" not in names:
        _add_column(history, "handover_route TEXT")
    if "acceptance" not in names:
        _add_column(history, "acceptance TEXT")
    if "legacy_parent_id" not in names:
        _add_column(history, "legacy_parent_id TEXT")
    if "legacy_session_path" not in names:
        _add_column(history, "legacy_session_path TEXT")
    if "parent_id" not in names:  # Projects > tasks > subtasks: a subtask names its parent task; old rows stay top level
        _add_column(history, "parent_id TEXT")
    history._db.execute("CREATE INDEX IF NOT EXISTS workshop_tasks_open_work "
                        "ON workshop_tasks(project, status, archived, updated_at)")


def _write(history, sql, values):
    with history._transaction(write=True):
        _ensure(history)
        changed = history._db.execute(sql, values).rowcount == 1
    if changed and _ACCOUNT_PREFIX in _registered():
        follow_tasks_to_account()
    return changed


def _registered():
    from . import account_sync
    return account_sync._NAMESPACES


def _locked(history, task):
    _ensure(history)
    found = history._db.execute(
        "SELECT revision, status, owner, owner_label, lease_until, members, parent_id, outcome FROM workshop_tasks WHERE id=?", (task,)).fetchone()
    if found is None:
        return None
    return {"revision": found[0], "status": found[1], "owner": found[2],
            "parent_id": found[6], "outcome": found[7], "members": _member_list(found[5], found[2], found[3], found[4])}


def _member_list(text, owner=None, label=None, lease=None):
    """Every agent that joined the session, in join order. A row from before members holds its one owner."""
    try:
        held = json.loads(text) if text else []
    except (TypeError, ValueError, RecursionError):
        held = []
    held = [m for m in held if isinstance(m, dict) and isinstance(m.get("owner"), str)] if isinstance(held, list) else []
    if not held and owner:
        held = [{"owner": owner, "label": label or owner, "lease_until": lease}]
    return held


def _lease_active(until, now):
    return type(until) in (int, float) and now <= until < float('inf')


def member_presence(members, declarations=(), by_owner=None):
    """by_owner: the caller's one index of declarations by session, reused across every row it lists."""
    now = time.time()
    if by_owner is None:
        by_owner = {}
        for row in declarations:
            by_owner.setdefault(row.get('session'), []).append(row)
    shown = {}
    for member in members:
        rows = by_owner.get(member['owner'], [])
        native = next((row for row in rows if row.get('native_session_id') and (row.get('runtime') or row.get('app'))), {})
        identity = (native.get('runtime') or native.get('app'), native.get('native_session_id')) if native else member['owner']
        key = ':'.join(identity) if isinstance(identity, tuple) else identity
        row = shown.setdefault(key, {'id': key, 'roots': [],
            'name': native.get('display_name') or member.get('label') or member['owner'], 'live': False})
        row['live'] = row['live'] or _lease_active(member.get('lease_until'), now)
        row['roots'].extend(item['root'] for item in rows if item.get('root') and item['root'] not in row['roots'])
    return list(shown.values()) if declarations else [
        {'name': row['name'], 'live': row['live']} for row in shown.values()]


def _live(members, now=None):
    now = time.time() if now is None else now
    return [m for m in members if _lease_active(m.get("lease_until"), now)]


def _holds(row, owner):
    return (row["status"] == "claimed" and (not row.get("parent_id") or row["owner"] == owner)
            and any(m["owner"] == owner for m in _live(row["members"])))


def _seat(members, now):
    """The row's owner columns name the latest live member; none live frees the session for the next agent."""
    live = _live(members, now)
    if not live:
        return "open", None, None, None
    latest = max(live, key=lambda m: m["lease_until"])
    return "claimed", latest["owner"], latest.get("label") or latest["owner"], max(m["lease_until"] for m in live)


def _update(history, task, revision, statement, *, holder=None):
    """Apply statement(revision) only when that revision is still current.

    statement returns (sql, values). The sql names the revision it read.
    A missing row is not-found. A moved revision is a conflict. A matching
    revision whose holder no longer has the lease is lease-lost.
    """
    with history._transaction(write=True):
        row = _locked(history, task)
        if row is None:
            if revision is None:
                return False
            raise TaskNotFound(task)
        if revision is not None and int(revision) != row["revision"]:
            raise TaskConflict(task, revision)
        if holder is not None and not _holds(row, holder):
            if revision is None:
                return False
            raise TaskLeaseLost(task)
        expected = row["revision"] if revision is None else int(revision)
        sql, values = statement(expected)
        if history._db.execute(sql, values).rowcount == 1:
            if _ACCOUNT_PREFIX in _registered():
                follow_tasks_to_account()
            return True
        again = _locked(history, task)
        if again is None:
            raise TaskNotFound(task)
        if again["revision"] != expected:
            if revision is None:
                return False
            raise TaskConflict(task, revision)
        if holder is not None:
            if revision is None:
                return False
            raise TaskLeaseLost(task)
        if revision is None:
            return False
        raise TaskConflict(task, revision)


@lru_cache(maxsize=1)
def _running_build():
    from pathlib import Path
    from .quiet_update import installed_build_id
    return installed_build_id(Path(__file__).resolve().parents[1])


def verification_summary(acceptance, build):
    criteria = acceptance.get("criteria", [])
    results = acceptance.get("results", {}).get(build, {}) if build else {}
    verified = sum(results.get(item, {}).get("passed") is True for item in criteria)
    return {"verified": verified, "total": len(criteria), "build": build,
            "results": {item: results[item] for item in criteria if item in results}}


def acceptance_update(history, task, actor, change):
    """The owner names the checks and independent reviewer. Only that reviewer can attest on this build."""
    if type(change) is not dict:
        raise ValueError("Expected acceptance criteria or a verifier result.")
    with history._transaction(write=True):
        row = get(history, task)
        if not row:
            raise TaskNotFound(task)
        held = row["acceptance"]
        if set(change) == {"criteria", "reviewer"}:
            if not _holds(row, actor) or row["owner"] != actor:
                raise TaskLeaseLost(task)
            criteria = _text_list(change["criteria"], "acceptance criteria")
            reviewer = _text(change["reviewer"], "reviewer", 256)
            if len(criteria) != len(set(criteria)) or reviewer == actor or any(m["owner"] == reviewer for m in row["members"]):
                raise ValueError("Use distinct criteria and an independent reviewer.")
            if held.get("request") and held.get("principle") not in criteria:
                raise ValueError("Keep the founder's principle as a criterion: " + held["principle"])
            if held.get("reviewer") != reviewer or held.get("criteria") != criteria:
                prior = held.get("history", [])
                if held.get("criteria"):
                    prior = [*prior, {key: held[key] for key in ("criteria", "reviewer", "results")}]
                retained = {build: {k: v for k, v in results.items() if k in criteria}
                            for build, results in held.get("results", {}).items()} if held.get("reviewer") == reviewer else {}
                held = {"criteria": criteria, "reviewer": reviewer, "results": retained, "history": prior,
                        **{key: held[key] for key in ("request", "principle") if key in held}}
        elif set(change) == {"criterion", "passed", "evidence", "build"}:
            if actor != held.get("reviewer") or actor == row["owner"] or any(m["owner"] == actor for m in row["members"]):
                raise ValueError("Only the designated independent reviewer may record evidence.")
            item = _text(change["criterion"], "criterion", 500)
            build = _running_build()
            if not build or change["build"] != build or item not in held["criteria"] or type(change["passed"]) is not bool:
                raise ValueError("Check the installed build, criterion and verdict.")
            evidence = _clean_note(history, row, _text(change["evidence"], "observed evidence", 1000))
            held["results"].setdefault(build, {})[item] = {"passed": change["passed"], "evidence": evidence,
                                                          "reviewer": actor, "at": _now()}
        else:
            raise ValueError("Supply criteria and reviewer, or criterion, passed, evidence and build.")
        history._db.execute("UPDATE workshop_tasks SET acceptance=?,revision=revision+1,updated_at=? WHERE id=?",
                            (json.dumps(held), _now(), task))
        return verification_summary(held, _running_build())


def request_acceptance(history, task, acceptance):
    """A task made from a founder request starts with acceptance written against his principle (no reviewer yet)."""
    with history._transaction(write=True):
        history._db.execute("UPDATE workshop_tasks SET acceptance=?,revision=revision+1,updated_at=? WHERE id=? "
                            "AND IFNULL(acceptance,'') IN ('','{}')", (json.dumps(acceptance), _now(), task))


def reconcile_handover(history, task, actor, receipt):
    from .workshop_mailbox import record_activity
    if type(receipt) is not dict or set(receipt) != {"applied", "observation"} or type(receipt["applied"]) is not bool:
        raise ValueError("Re-read the target and report applied and observation.")
    with history._transaction(write=True):
        row = get(history, task)
        if not row or not row["parent_id"] or not _holds(row, actor) or not (row["outcome"] == "unknown" or row["write_open"]):
            raise TaskLeaseLost(task)
        observed = _clean_note(history, row, _text(receipt["observation"], "observed target result", 1000))
        outcome = "reconciled_applied" if receipt["applied"] else "reconciled_absent"
        history._db.execute("UPDATE workshop_tasks SET outcome=?,write_open=0,revision=revision+1,updated_at=? WHERE id=?",
                            (outcome, _now(), task))
        record_activity(history, actor, "reconcile", task, outcome=outcome, observation=observed)
        return {"outcome": outcome, "observation": observed}


def _settle_lapsed(history):
    """A claimed row whose lease has passed is closed, then returned to the queue.

    Interrupted when the owner was between writes. Unknown when a write was still open.
    """
    now = time.time()
    _write(history, "UPDATE workshop_tasks SET handover_route=CASE WHEN parent_id IS NOT NULL THEN "
           "json_object('previous',owner,'reason','lease_expired','revision',revision) END, "
           "outcome=CASE WHEN outcome='reconciled_applied' THEN outcome WHEN IFNULL(write_open,0)=1 OR outcome='unknown' THEN 'unknown' "
           "ELSE 'interrupted' END, status='open', owner=NULL, owner_label=NULL, lease_until=NULL, "
           # The session stays open for the next agent; every member's lease ends with it, the members stay listed.
           "members=CASE WHEN json_valid(members) THEN (SELECT json_group_array(json_set(value,'$.lease_until',NULL)) "
           "FROM json_each(workshop_tasks.members)) ELSE members END, "
           "write_open=0, revision=revision+1 WHERE status='claimed' AND lease_until IS NOT NULL "
           "AND lease_until<? AND NOT (id LIKE 'declared-%' AND " + _LIVE_ELSEWHERE + ")", (now, now))


# The row's owner is a live member of an open session (piece of work) today.
_LIVE_ELSEWHERE = ("EXISTS (SELECT 1 FROM workshop_tasks AS work, json_each(CASE WHEN json_valid(work.members) "
                   "THEN work.members ELSE '[]' END) AS member WHERE work.id NOT LIKE 'declared-%' "
                   "AND work.status!='done' AND IFNULL(work.archived,0)=0 "
                   "AND json_extract(member.value,'$.owner')=workshop_tasks.owner "
                   "AND json_extract(member.value,'$.lease_until')>=?)")


def mark_writing(history, task, owner, revision=None):
    """The holder has started a write. A lease that lapses before it finishes is outcome unknown."""
    def writing(expected):
        return ("UPDATE workshop_tasks SET write_open=1, updated_at=?, revision=revision+1 "
                "WHERE id=? AND revision=? AND status='claimed' "
                "AND (parent_id IS NULL OR (write_open=0 AND COALESCE(outcome,'') NOT IN ('unknown','reconciled_applied')))",
                (_now(), task, expected))
    return _update(history, task, revision, writing, holder=owner)


def _text(value, label, maximum):
    if type(value) is not str or not value.strip() or "\0" in value or len(value.encode("utf-8")) > maximum:
        raise ValueError("Invalid task " + label)
    return value.strip()


def rename(history, task, title, revision=None):
    """The founder edits the task name. The row keeps the full text; the list shows the short name."""
    text = _text(title, "title", 2000)
    with history._transaction(write=True):
        row = get(history, task)
        if row is None:
            raise TaskNotFound(task)
        if revision is not None and int(revision) != row["revision"]:
            raise TaskConflict(task, revision)
        if text != row["title"]:
            def statement(expected):
                return ("UPDATE workshop_tasks SET title=?, updated_at=?, revision=revision+1 WHERE id=? AND revision=?",
                        (text, _now(), task, expected))
            if not _update(history, task, revision, statement):
                raise TaskConflict(task, revision if revision is not None else row["revision"])
        if row.get('session_path'):
            from . import canvas_documents
            def retitle(document):
                from .session_files import task_context
                task_context(document, task)
                if document['properties']['taskContext']['task'] == task and not document['properties']['taskContext'].get('anchor'):
                    document['title'] = short_title(text)
                else:
                    next(n for n in document['nodes'] if n['id'] == task)['title'] = text
                return []
            canvas_documents.edit(row['session_path'], 'You', 'rename task', retitle, solve_changed=False)
    return {"ok": True, "id": task, "title": short_title(text), "description": text}


def create(history, title, creator, *, agent='', workspace='', zoom=1, parent='', fork=None, canvas_task='', piece=''):
    if piece and not parent:
        raise ValueError("A reusable work item needs its parent task.")
    task = (sha256((parent + "\0" + _text(piece, "work item", 256)).encode()).hexdigest()[:32]
            if piece else uuid4().hex)
    title = _text(title, "title", 2000)
    above = None
    if parent:
        above = get(history, _text(parent, "parent", 64))
        if above is None:
            raise TaskNotFound(parent)
    from .workspace_roots_catalogue import read_registered_roots
    if above and not workspace:
        # A subtask works in its parent's workspace: the parent's session file names it, else its project label does.
        workspace = _session_context(above.get('session_path')).get('workspace') or ''
        if not workspace and above.get('project'):
            roots, _ = read_registered_roots()
            workspace = next((key for key, value in roots.items() if value.get('label') == above['project']), '')
    canvas = get(history, canvas_task) if canvas_task else above
    if canvas_task and not canvas:
        raise TaskNotFound(canvas_task)
    if canvas and (canvas.get('archived') or not canvas.get('session_path') or fork or
                   (above and above['session_path'] != canvas['session_path'])):
        raise ValueError('Choose an open task on this canvas.')
    path = canvas['session_path'] if canvas else _start_session(task, title, zoom, agent=agent, workspace=workspace, fork=fork)
    project = ''
    if workspace:
        roots, _ = read_registered_roots()
        project = (roots.get(workspace) or {}).get('label') or workspace
    # A subtask sits in its parent's project unless its own workspace names one.
    project = project or (above or {}).get('project') or (fork or {}).get('project') or ''
    with history._transaction(write=True):
        if piece:
            existing = get(history, task)
            if existing:
                if existing["parent_id"] != parent or existing["session_path"] != path:
                    raise ValueError("This work item already belongs to another canvas.")
                return existing
        if canvas:
            from . import canvas_documents
            from .session_files import task_context, read_document, session_fields
            chosen = session_fields(read_document(path), path, task_row=canvas)['project']
            if workspace and workspace != chosen['id']:
                raise ValueError('The selected canvas belongs to another project.')
            project = chosen['label'] or canvas.get('project') or ''
        _write(history, "INSERT INTO workshop_tasks(id,title,status,created_by,created_at,updated_at,session_path,project,parent_id) "
               "VALUES(?,?,'open',?,?,?,?,?,?)", (task, title, creator, _now(), _now(), path, project or None, above and above['id']))
        if canvas:
            def add(document):
                task_context(document, canvas['id'])
                root = document['properties']['taskContext']['task']
                root_context = document['properties']['taskContext']
                if not root_context.get('anchor'):
                    if any(n['id'] == root for n in document['nodes']):
                        raise ValueError('The task id is already used by another node on this canvas.')
                    root_context['anchor'] = root
                    document['nodes'].append({'id':root, 'type':'param.value', 'title':document['title'],
                        'params':{'type':'text', 'value':document['title']}, 'workshopTask':root,
                        'position':canvas_documents.free_spot(document,480,80)})
                # A subtask sits in the row under its parent, one column right, so each parent wire has its own path.
                holder = next((n for n in document['nodes'] if above and n['id'] == above['id']), None)
                near = ((holder['position']['x'] + canvas_documents.CARD_W + canvas_documents.CARD_GAP,
                         holder['position']['y'] + canvas_documents.CARD_H + canvas_documents.CARD_GAP)
                        if holder else (480, 80))
                anchor = {'id':task, 'type':'param.value', 'title':title, 'params':{'type':'text', 'value':title},
                          'workshopTask':task, 'taskContext':{'task':task, 'agents':[agent] if agent else []},
                          'position':canvas_documents.free_spot(document, *near)}
                if above:
                    task_context(document, above['id'])
                    anchor['taskContext']['parent'] = above['id']
                document['nodes'].append(anchor)
                return wire_task_nodes(document)
            canvas_documents.edit(path, creator, 'add task to canvas', add, solve_changed=False)
    return get(history, task)


TASK_WIRE = 'task-'  # id prefix of the wires wire_task_nodes owns; it recomputes them, a hand-drawn wire is never touched


def _socket(node, side, port):
    ports = node.setdefault('ports', {'source': [], 'target': []})
    ports.setdefault('source', []), ports.setdefault('target', [])
    if not any(p.get('id') == port['id'] for p in ports[side]):
        ports[side].append(dict(port))


def wire_task_nodes(document):
    """Node Spec §1/§4.1: every task relationship on a session canvas is a visible wire.

    task or subtask -> its parent (the session for a top-level task); plan steps and agent steps -> their task in
    order; an agent's tool steps (the Approve-card nodes) -> the step that ran them. Every wire this makes is
    structure, not data ('inferred': drawn, never executed), so a parent's value never overwrites a subtask's.
    Reads only the file (taskContext.parent, plan_order, document order, agentWork.owner). Idempotent: an input
    that already has a wire (his own) keeps it. Returns [] for canvas_documents.edit()."""
    nodes = {n['id']: n for n in document['nodes']}
    root = ((document.get('properties') or {}).get('taskContext') or {}).get('task')
    start = 'start' if 'start' in nodes else None
    desired = {}

    def head(task):  # the node that stands for a task: its anchor, else the session for the canvas root
        node = nodes.get(task)
        if node and node['type'] == 'param.value' and node.get('workshopTask') == task:
            return task
        return start if task and task == root else None

    anchors = [n for n in document['nodes'] if n['type'] == 'param.value' and n.get('workshopTask') == n['id']]
    for node in anchors:
        _socket(node, 'source', {'id': 'value', 'type': 'string'})
        _socket(node, 'target', {'id': 'parent', 'type': 'any'})
        parent = (node.get('taskContext') or {}).get('parent')
        source = head(parent) if parent and parent != node['id'] else start
        if source and source != node['id']:
            desired[TASK_WIRE + node['id']] = {'id': TASK_WIRE + node['id'], 'from': {'node': source, 'socket': 'value'},
                                               'to': {'node': node['id'], 'socket': 'parent'}, 'inferred': True}
    plans = {}
    for node in document['nodes']:
        if node['type'] == 'note' and type(node['params'].get('plan_order')) is int:
            plans.setdefault(node.get('workshopTask', root), []).append(node)
    for task, steps in plans.items():
        previous, socket = head(task), 'value'
        for node in sorted(steps, key=lambda n: n['params']['plan_order']):
            _socket(node, 'target', {'id': 'task', 'type': 'any'})
            _socket(node, 'source', {'id': 'next', 'type': 'any'})
            if previous:
                desired[TASK_WIRE + node['id']] = {'id': TASK_WIRE + node['id'], 'from': {'node': previous, 'socket': socket},
                                                   'to': {'node': node['id'], 'socket': 'task'}, 'inferred': True}
            previous, socket = node['id'], 'next'
    for node in document['nodes']:
        work = node.get('agentWork') or {}
        owner = work.get('owner')
        if work.get('role') == 'step' and owner in nodes and owner != node['id']:
            _socket(node, 'target', {'id': 'step', 'type': 'any'})
            # Observed, like agent_work's inferred wires: shown, never executed; agent_work.project rebuilds its owner's.
            desired[TASK_WIRE + node['id']] = {'id': TASK_WIRE + node['id'], 'from': {'node': owner, 'socket': 'agent'},
                                               'to': {'node': node['id'], 'socket': 'step'}, 'inferred': True, 'agentOwner': owner}
    document['wires'] = [w for w in document['wires'] if not w['id'].startswith(TASK_WIRE) or desired.get(w['id']) == w]
    taken = {(w['to']['node'], w['to']['socket']) for w in document['wires']}
    ids = {w['id'] for w in document['wires']}
    for wire in desired.values():
        if wire['id'] not in ids and (wire['to']['node'], wire['to']['socket']) not in taken:
            document['wires'].append(wire)
            taken.add((wire['to']['node'], wire['to']['socket']))
    # Agent steps (record_step's thing.agent nodes) run in order from their task: the same wire record_step makes.
    previous = {}
    for node in document['nodes']:
        if node['type'] != 'thing.agent' or node['params'].get('workshop_step') is not True:
            continue
        task = node.get('workshopTask', root)
        first = start if task == root and start else head(task)  # record_step's own choice for the first step
        source = previous.get(task) or ((first, 'value') if first else None)
        previous[task] = (node['id'], 'result')
        if source and (node['id'], 'task') not in taken and 'wire-' + node['id'] not in ids:
            document['wires'].append({'id': 'wire-' + node['id'], 'from': {'node': source[0], 'socket': source[1]},
                                      'to': {'node': node['id'], 'socket': 'task'}})
            taken.add((node['id'], 'task'))
    _wire_work_record(document)
    return []


def _wire_work_record(document):
    """Keep one file-owned data path: project, host, ordered plan/record nodes.

    Called inside the canvas owner's atomic edit for every author. Only generated
    wires are repaired; explicit connections are checked, never overwritten.
    """
    context = (document.get('properties') or {}).get('taskContext') or {}
    root = context.get('task')
    if not root:
        return
    nodes = document['nodes']
    # Earlier versions made a planned note and a second run card for the same
    # named step. Keep the plan identity and move the recorded work onto it.
    remap = {}
    for recorded in list(nodes):
        if not recorded['params'].get('workshop_step'):
            continue
        planned = next((n for n in nodes if n is not recorded and n['title'] == recorded['title']
                        and n.get('workshopTask', root) == recorded.get('workshopTask', root)
                        and type(n['params'].get('plan_order')) is int and not n['params'].get('workshop_step')), None)
        if planned:
            order = planned['params']['plan_order']
            planned.update({k: v for k, v in recorded.items() if k not in ('id', 'position', 'params')})
            planned['params'].update(recorded['params'], plan_order=order)
            planned['params'].pop('unplanned', None)  # a planned card stays planned when its record joins it
            remap[recorded['id']] = planned['id']
            nodes.remove(recorded)
    if remap:
        collapsed = {w['id'] for w in document['wires'] if w['from']['node'] != w['to']['node']
                     and remap.get(w['from']['node'], w['from']['node']) == remap.get(w['to']['node'], w['to']['node'])
                     and w['id'].startswith((TASK_WIRE, 'record-', 'wire-step-'))}
        for wire in document['wires']:
            for end in ('from', 'to'):
                wire[end]['node'] = remap.get(wire[end]['node'], wire[end]['node'])
        document['wires'] = [w for w in document['wires'] if w['id'] not in collapsed]
        for node in nodes:
            if (node.get('agentWork') or {}).get('owner') in remap:
                node['agentWork']['owner'] = remap[node['agentWork']['owner']]
            if node.get('parent') in remap:
                node['parent'] = remap[node['parent']]
            for key in ('children', 'frameMembers'):
                if key in node:
                    node[key] = list(dict.fromkeys(remap.get(identity, identity) for identity in node[key]))
        for group in document['groups']:
            group['nodes'] = list(dict.fromkeys(remap.get(identity, identity) for identity in group['nodes']))
    by_task = {}
    for node in nodes:
        if type(node['params'].get('plan_order')) is int or node['params'].get('workshop_step'):
            by_task.setdefault(node.get('workshopTask', root), []).append(node)
        elif not node.get('fixed') and not node.get('agentWork') and node['type'] not in ('note', 'param.value'):
            by_task.setdefault(node.get('workshopTask', root), [])
    for task, steps in by_task.items():
        steps.sort(key=lambda n: (n['params'].get('plan_order', len(nodes)), nodes.index(n)))
        local = [n for n in nodes if n.get('workshopTask', root) == task]
        project_id, host_id = 'project-' + task, 'host-' + task
        project = next((n for n in local if n['id'] != project_id and n['type'] == 'param.value' and n.get('title', '').casefold() == 'project'), None)
        project = project or next((n for n in local if n['id'] == project_id), None)
        if project is None:
            project = {'id': project_id, 'type': 'param.value', 'title': 'Project', 'workshopTask': task,
                       'params': {'type': 'text', 'value': context.get('project') or ''},
                       'position': {'x': 0, 'y': 320}}
            nodes.append(project)
        hosts = [n for n in local if n['type'] == 'thing.host']
        host = next((n for n in hosts if n['id'] != host_id), None) or next(iter(hosts), None)
        if host is None:
            host = {'id': host_id, 'type': 'thing.host', 'title': 'ArchHub', 'workshopTask': task,
                    'params': {'host': '', 'document': context.get('project_folder', '')},
                    'position': {'x': 384, 'y': 320}}
            nodes.append(host)
        obsolete = {n['id'] for n in local if n['id'] in (project_id, host_id) and n is not project and n is not host}
        if obsolete:
            nodes[:] = [n for n in nodes if n['id'] not in obsolete]
            document['wires'] = [w for w in document['wires'] if not any(w[end]['node'] in obsolete for end in ('from', 'to'))]
        targets = {n['id'] for n in steps} | {host['id']}
        document['wires'] = [w for w in document['wires'] if not (
            w['to']['node'] in targets and w['id'].startswith((TASK_WIRE, 'record-', 'wire-step-')))]
        chain = [(project, 'value', None), (host, 'sessions', 'project')]
        chain += [(n, 'result' if n['params'].get('workshop_step') else 'next', 'task') for n in steps]
        for (previous, output, _), (node, _, socket) in zip(chain, chain[1:]):
            _socket(previous, 'source', {'id': output, 'type': 'any'})
            _socket(node, 'target', {'id': socket, 'type': 'any'})
            expected = {'node': previous['id'], 'socket': output}
            existing = next((w for w in document['wires'] if w['to'] == {'node': node['id'], 'socket': socket}), None)
            if existing and (existing['from'] != expected or existing.get('inferred') or existing.get('enabled') is False or existing.get('rule')):
                raise ValueError('Work record must connect project, host and ordered steps through real inputs and outputs.')
            if not existing:
                document['wires'].append({'id': 'record-' + node['id'], 'from': expected,
                                          'to': {'node': node['id'], 'socket': socket}})
        held = context if task == root else next((n.get('taskContext', {}) for n in nodes if n['id'] == task), {})
        for node in steps:
            status = (held.get('progress') or {}).get(node['title'])
            if status and not node['params'].get('workshop_step'):
                node['params']['status'] = status


_HOST_ALIASES = {'cad': 'acad', 'autocad': 'acad'}
_HOST_PROGRAMS = ('revit', 'acad', 'rhino', 'blender', 'max', 'excel', 'word', 'outlook')
# Step types that reach a program without carrying its name.
_PROGRAM_STEPS = frozenset({'host.exec', 'connector.call', 'library.tag_rooms', 'library.place_tags',
                            'library.place_on_sheet', 'library.publish_pdf', 'library.draft_email',
                            'daily.model_quantities_xlsx', 'daily.sheet_preissue_qa', 'host.read',
                            'integration.mcp_call', 'skill'})  # a saved skill may hold any of them


def _writes_a_program(node):
    from .host_brokers import BROKER_ACTIONS, HOST_EFFECT_PROGRAMS
    from .native_host_tools import HOST_TOOLS
    kind = node['type']
    prefix = _HOST_ALIASES.get(kind.split('.')[0], kind.split('.')[0])
    return (kind in _PROGRAM_STEPS or prefix in _HOST_PROGRAMS or prefix in HOST_EFFECT_PROGRAMS
            or prefix == 'powerpoint' or any(row.get('engine') == kind for row in (*BROKER_ACTIONS, *HOST_TOOLS)))


def check_work_record(document):
    """Run admission for ordinary workflow nodes, using only their real declared wires.

    Incomplete drafts remain editable. A disconnected executable branch, missing
    host/document, or unbound project cannot run and cannot be mistaken for work.
    """
    root = ((document.get('properties') or {}).get('taskContext') or {}).get('task')
    if not root:
        return
    from .canvas_documents import THING_ENGINES
    from .library_engines import library_item_ports
    from .node_params import ports as node_ports, compatible
    nodes = {n['id']: n for n in document['nodes']}
    actual = [n for n in nodes.values() if not n.get('fixed') and not n.get('agentWork')
              and not n['params'].get('workshop_step') and type(n['params'].get('plan_order')) is not int
              and n['type'] not in ('note', 'param.value')]
    if not actual:
        return
    def ports(node):
        spec = THING_ENGINES.get(node['type'])
        base = ({'source': spec['out'], 'target': spec['in']} if spec else
                library_item_ports(node.get('item', ''), node['type']))
        if node['type'] in ('script.python', 'skill'):
            base = node.get('ports') or base
        return node_ports(node, base)
    wires = [w for w in document['wires'] if not w.get('inferred') and w.get('enabled') is not False]
    for wire in wires:
        if nodes[wire['from']['node']].get('agentWork') or nodes[wire['to']['node']].get('agentWork'):
            continue
        for end, side in (('from', 'source'), ('to', 'target')):
            node = nodes[wire[end]['node']]
            if node['type'] == 'note' or node['params'].get('workshop_step'):
                continue
            if wire[end]['socket'] not in {p['id'] for p in ports(node)[side]}:
                raise ValueError('Work record has an unknown socket on ' + node['title'])
        source, target = nodes[wire['from']['node']], nodes[wire['to']['node']]
        if source['type'] != 'note' and target['type'] != 'note' and not source['params'].get('workshop_step') and not target['params'].get('workshop_step'):
            output = next(p for p in ports(source)['source'] if p['id'] == wire['from']['socket'])
            receiving = next(p for p in ports(target)['target'] if p['id'] == wire['to']['socket'])
            if not compatible(output.get('type', 'any'), receiving.get('type', 'any'), receiving['id']):
                raise ValueError('Work record wires must connect compatible input and output types.')
    for task in {n.get('workshopTask', root) for n in actual}:
        local = [n for n in actual if n.get('workshopTask', root) == task]
        hosts = [n for n in local if n['type'] == 'thing.host']
        every = [n for n in nodes.values() if n.get('workshopTask', root) == task]  # agent and fixed steps too
        if not any(n['params'].get('host') for n in hosts) and not any(map(_writes_a_program, every)):
            continue  # no program is involved: no host or document to name (the empty placeholder is ours)
        if len(hosts) != 1 or not hosts[0]['params'].get('host') or not hosts[0]['params'].get('document'):
            raise ValueError('Work record needs one explicit host and exact document location for each task.')
        host = hosts[0]
        aliases = _HOST_ALIASES
        selected_host = aliases.get(host['params']['host'], host['params']['host'])
        for node in local:
            expected_host = node['type'].split('.')[0]
            expected_host = aliases.get(expected_host, expected_host)
            if expected_host in _HOST_PROGRAMS and expected_host != selected_host:
                raise ValueError('Work record step uses the wrong host: ' + node['title'])
        if selected_host in ('revit', 'acad', 'rhino', 'blender', 'max') and len(local) > 1 and not any(
                n['type'].startswith('library.filter_') or n['type'] == 'shape.filter' for n in local):
            raise ValueError('Work record needs a visible selection/filter node between its host and ordered steps.')
        project_wire = next((w for w in wires if w['to'] == {'node': host['id'], 'socket': 'project'}), None)
        project = nodes[project_wire['from']['node']] if project_wire else None
        if not project or not project['params'].get('value'):
            raise ValueError('Work record needs a named project wired to its host.')
        reached, pending = {host['id']}, [host['id']]
        while pending:
            source = pending.pop()
            for wire in wires:
                target = wire['to']['node']
                if wire['from']['node'] == source and target not in reached:
                    reached.add(target)
                    pending.append(target)
        if any(n['id'] not in reached for n in local):
            raise ValueError('Work record has a disconnected step: connect host, visible selection/filter, ordered steps and results.')
        filters = {n['id'] for n in local if n['type'].startswith('library.filter_') or n['type'] == 'shape.filter'}
        if selected_host in ('revit', 'acad', 'rhino', 'blender', 'max') and filters:
            # Removing filters must disconnect every later operation from the host.
            # A filter on a side branch cannot admit a direct host -> tag path.
            bypass, pending = {host['id']}, [host['id']]
            while pending:
                source = pending.pop()
                for wire in wires:
                    target = wire['to']['node']
                    if wire['from']['node'] == source and target not in bypass and target not in filters:
                        bypass.add(target)
                        pending.append(target)
            if any(n['id'] in bypass for n in local if n is not host and n['id'] not in filters):
                raise ValueError('Work record steps must consume the visible filter output before tag, compare or other operations.')


def wire_existing_canvases(state_dir):
    """One-time migration: wire the task nodes already on session canvases. A marker in the app state folder
    (never a session file) records the finished pass; an interrupted pass runs again at the next start."""
    from pathlib import Path
    from . import canvas_documents
    from .session_files import sessions_directory
    marker = Path(state_dir) / 'task-wires-migrated'
    if marker.exists():
        return 0
    wired = 0
    for path in sorted(sessions_directory().glob('*.archhub')):
        try:
            before = path.stat().st_mtime_ns
            canvas_documents.edit(str(path), 'Migration', 'wire task nodes', wire_task_nodes, solve_changed=False, undoable=False)
            wired += path.stat().st_mtime_ns != before
        except (OSError, ValueError):
            continue  # an unreadable or foreign file stays exactly as it is
    marker.write_text('1\n', encoding='ascii')
    return wired


def _members_now(history, task):
    return (_locked(history, task) or {"members": []})["members"]


def claim(history, task, owner, label, lease_seconds=None, revision=None):
    """Join a shared session, or acquire or renew the exclusive claim on a child task."""
    lease_seconds = TASKS_NODE['params']['lease_seconds'] if lease_seconds is None else lease_seconds
    if type(lease_seconds) is not int or not 30 <= lease_seconds <= 86400:
        raise ValueError("Lease must be 30 to 86400 seconds")
    now = time.time()
    _settle_lapsed(history)
    shared = history._db.execute("SELECT t.session_path FROM workshop_tasks t WHERE t.id=? AND EXISTS "
                                 "(SELECT 1 FROM workshop_tasks s WHERE s.session_path=t.session_path AND s.id!=t.id)",
                                 (task,)).fetchone()
    if shared and _session_context(shared[0],task_row={'id':task}).get('removedFromCanvas'):
        raise ValueError('This task was removed from its canvas.')

    def statement(expected):
        members = _members_now(history, task)
        mine = next((m for m in members if m["owner"] == owner), None)
        if mine is None:
            mine = {"owner": owner}
            members.append(mine)
        mine.update(label=label, lease_until=now + lease_seconds, seen=now)
        mine.pop("left", None)
        _, _, _, lease = _seat(members, now)
        return ("UPDATE workshop_tasks SET status='claimed', owner=?, owner_label=?, lease_until=?, members=?, "
                "outcome=CASE WHEN parent_id IS NOT NULL AND outcome IN ('unknown','reconciled_applied') THEN outcome END, "
                "write_open=CASE WHEN owner=? THEN write_open ELSE 0 END, handover_route=NULL, "
                "updated_at=?, revision=revision+1 WHERE id=? AND revision=? "
                "AND status!='done' AND IFNULL(archived,0)=0 AND (parent_id IS NULL OR owner IS NULL OR owner=?) "
                # A resume route on a shared session never keeps its members out; only a child task is exclusive.
                "AND (parent_id IS NULL OR json_extract(handover_route,'$.previous') IS NOT ? OR owner=? "
                "OR (COALESCE(outcome,'') NOT IN ('unknown','reconciled_applied') "
                "AND COALESCE(json_extract(handover_route,'$.reason'),'') NOT IN ('paused','quota','quota_exhausted'))) "
                "AND (parent_id IS NULL OR json_extract(handover_route,'$.offered') IS NULL OR json_extract(handover_route,'$.offered')=?)",
                (owner, label, lease, json.dumps(members), owner, _now(), task, expected, owner, owner, owner, owner))
    return _update(history, task, revision, statement)


def _leave(history, task, owner, now):
    """This member's lease ends; it stays listed. The latest live member, if any, keeps the session."""
    row = _locked(history, task)
    members = row["members"]
    for member in members:
        if row["parent_id"] or member["owner"] == owner:
            member["lease_until"] = None
            member["left"] = True
    return members, _seat(members, now)


COORDINATOR_SEAT_ID = "seat-coordinator"
_RELEASE_REASONS = frozenset({"", "quota", "stalled", "manual", "paused"})


def release(history, task, owner, revision=None, *, reason="", handover=None):
    if type(reason) is not str or reason not in _RELEASE_REASONS:
        raise ValueError("Release reason must be quota, stalled, paused, or manual")
    def statement(expected):
        members, (status, holder, label, lease) = _leave(history, task, owner, time.time())
        return ("UPDATE workshop_tasks SET status=?, owner=?, owner_label=?, lease_until=?, members=?, "
                "handover_route=CASE WHEN parent_id IS NOT NULL THEN json_object('previous',owner,'reason',?,'revision',revision) END, "
                "outcome=CASE WHEN write_open=1 AND parent_id IS NOT NULL THEN 'unknown' ELSE outcome END, "
                "write_open=CASE WHEN parent_id IS NOT NULL THEN 0 ELSE write_open END, "
                "updated_at=?, revision=revision+1 WHERE id=? AND revision=? AND status='claimed'",
                (status, holder, label, lease, json.dumps(members), reason or "manual", _now(), task, expected))
    with history._transaction(write=True):
        won = _update(history, task, revision, statement, holder=owner)
        if won:
            if handover is not None:
                update_session(history, task, {"handover": handover})
            from .workshop_mailbox import record_activity
            record_activity(history, owner, "release", task, reason=reason or "manual", handover=handover is not None)
    return won


def reap_stalled(history, *, now=None, alive_fn=None, quota_fn=None):
    """Atomically release claimed tasks whose lease expired, owner died, or owner hit quota."""
    now = time.time() if now is None else float(now)
    released = []
    from .workshop_mailbox import record_activity
    with history._transaction(write=True):
        _ensure(history)
        claimed = history._db.execute(
            "SELECT id, title, owner, lease_until, session_path, revision, write_open FROM workshop_tasks "
            "WHERE status!='done' AND owner IS NOT NULL AND NOT (id LIKE 'declared-%' AND " + _LIVE_ELSEWHERE + ")",
            (now,),
        ).fetchall()
        for row_id, title, owner, lease_until, session_path, revision, write_open in claimed:
            reason = None
            if lease_until is not None and lease_until < now:
                reason = "lease_expired"
            elif alive_fn is not None and not alive_fn(owner):
                reason = "owner_dead"
            elif quota_fn is not None and quota_fn(owner):
                reason = "quota_exhausted"
            if reason is None:
                continue
            outcome = "unknown" if write_open else "interrupted"
            updated = history._db.execute(
                "UPDATE workshop_tasks SET outcome=CASE WHEN outcome IN ('unknown','reconciled_applied') THEN outcome ELSE ? END, "
                "handover_route=CASE WHEN parent_id IS NOT NULL THEN json_object('previous',owner,'reason',?,'revision',revision) END, "
                "status='open', owner=NULL, owner_label=NULL, "
                "lease_until=NULL, write_open=0, "
                "members=CASE WHEN json_valid(members) THEN (SELECT json_group_array(json_set(value,'$.lease_until',NULL)) "
                "FROM json_each(workshop_tasks.members)) ELSE members END, "
                "revision=revision+1 WHERE id=? AND revision=? AND status!='done' AND owner=?",
                (outcome, reason, row_id, revision, owner),
            ).rowcount == 1
            if not updated:
                continue
            record_activity(history, "system", "handover", row_id, previous_owner=owner, reason=reason)
            released.append({
                "id": row_id,
                "title": title,
                "previous_owner": owner,
                "reason": reason,
                "session_path": session_path,
            })
    return released


def ensure_coordinator_seat(history):
    """Ensure the reserved seat-coordinator row exists in workshop_tasks."""
    now_iso = _now()
    with history._transaction(write=True):
        _ensure(history)
        history._db.execute(
            "INSERT OR IGNORE INTO workshop_tasks(id, title, status, created_by, created_at, updated_at) "
            "VALUES(?, 'Coordinator Seat', 'open', 'system', ?, ?)",
            (COORDINATOR_SEAT_ID, now_iso, now_iso),
        )
    return get(history, COORDINATOR_SEAT_ID)


def claim_coordinator_seat(history, owner, label=None, lease_seconds=120):
    """Atomically claim the reserved seat-coordinator row if free, expired, or already held by owner."""
    if type(lease_seconds) is not int or not 30 <= lease_seconds <= 86400:
        raise ValueError("Lease must be 30 to 86400 seconds")
    ensure_coordinator_seat(history)
    reap_stalled(history)
    now = time.time()
    holder_label = label or owner
    members = json.dumps([{"owner": owner, "label": holder_label, "lease_until": now + lease_seconds, "seen": now}])
    with history._transaction(write=True):
        row = _locked(history, COORDINATOR_SEAT_ID)
        if row is None:
            return False
        return history._db.execute(
            "UPDATE workshop_tasks SET status='claimed', owner=?, owner_label=?, lease_until=?, members=?, "
            "outcome=NULL, write_open=0, updated_at=?, revision=revision+1 "
            "WHERE id=? AND revision=? AND status!='done' AND (owner IS NULL OR owner=? OR lease_until IS NULL OR lease_until<?)",
            (owner, holder_label, now + lease_seconds, members, _now(), COORDINATOR_SEAT_ID, row["revision"], owner, now),
        ).rowcount == 1


def complete(history, task, owner, result="", revision=None):
    """A member finishes. The session is done when no other member still holds a live lease; else it stays open.

    F344: when this would close the session and its file has a done check, the check runs first; a failure
    is a failed step on the canvas and refuses Done (three failures block it). No check is today's behaviour."""
    _settle_lapsed(history)
    held = get(history, task)
    if held and held.get("parent_id") and held.get("outcome") == "unknown":
        return False
    if held and _holds(held, owner) and held.get("session_path") and not any(m["owner"] != owner for m in _live(held["members"])):
        _done_check(task, held)

    def statement(expected):
        members, (status, holder, label, lease) = _leave(history, task, owner, time.time())
        if status == "claimed":
            return ("UPDATE workshop_tasks SET owner=?, owner_label=?, lease_until=?, members=?, updated_at=?, "
                    "revision=revision+1 WHERE id=? AND revision=? AND status='claimed'",
                    (holder, label, lease, json.dumps(members), _now(), task, expected))
        return ("UPDATE workshop_tasks SET status='done', lease_until=NULL, write_open=0, result=?, members=?, updated_at=?, "
                "revision=revision+1 WHERE id=? AND revision=? AND status='claimed'",
                (result, json.dumps(members), _now(), task, expected))
    won = _update(history, task, revision, statement, holder=owner)
    row = get(history, task)
    reconciled = bool(row and row['status'] == 'done' and row['owner'] == owner and row['result'] == result)
    if won or reconciled:
        label = next((m.get('label') for m in row['members'] if m['owner'] == owner), None)
        record_step(history, task, owner, label or row['owner_label'] or owner, None, 'done', result)
        if row['status'] == 'done':
            _file_state(row, 'done')
    return won or reconciled


def begin_run(history, task, owner, label, revision=None, lease_seconds=None):
    """Start one agent run when a slot is free. The next one waits with LIMIT_REACHED."""
    lease_seconds = TASKS_NODE['params']['lease_seconds'] if lease_seconds is None else lease_seconds
    if type(lease_seconds) is not int or not 30 <= lease_seconds <= 86400:
        raise ValueError("Lease must be 30 to 86400 seconds")
    cap = TASKS_NODE['params']['max_runs']
    if type(cap) is not int or cap < 1:
        raise ValueError("Capacity must be a positive number of runs")
    _settle_lapsed(history)
    now = time.time()
    over_cap = False
    with history._transaction(write=True):
        row = _locked(history, task)
        if row is None:
            raise TaskNotFound(task)
        if revision is not None and int(revision) != row["revision"]:
            raise TaskConflict(task, revision)
        expected = row["revision"] if revision is None else int(revision)
        running = history._db.execute(
            "SELECT COUNT(*) FROM workshop_tasks WHERE status='claimed' AND lease_until IS NOT NULL "
            "AND lease_until>=? AND id!=?", (now, task)).fetchone()[0]
        holds = row["status"] == "claimed" and row["owner"] == owner
        if row.get("parent_id") and (not _holds(row, owner) or row.get("outcome") in ("unknown", "reconciled_applied")):
            raise TaskLeaseLost(task)
        if running >= cap and not holds:
            changed = history._db.execute(
                "UPDATE workshop_tasks SET capacity='LIMIT_REACHED', updated_at=?, revision=revision+1 "
                "WHERE id=? AND revision=? AND status!='done'",
                (_now(), task, expected)).rowcount == 1
            if not changed:
                raise TaskConflict(task, expected)
            over_cap = True
        else:
            changed = history._db.execute(
                "UPDATE workshop_tasks SET status='claimed', owner=?, owner_label=?, lease_until=?, "
                "outcome=NULL, write_open=CASE WHEN parent_id IS NULL THEN 0 ELSE write_open END, capacity=NULL, updated_at=?, revision=revision+1 "
                "WHERE id=? AND revision=? AND status!='done' AND (owner IS NULL OR owner=?)",
                (owner, label, now + lease_seconds, _now(), task, expected, owner)).rowcount == 1
            if not changed:
                raise TaskConflict(task, expected)
    if over_cap:
        raise TaskLimitReached(task)
    return True


def restore_archived(history, task, revision):
    """Undo this archive only. Ended worker leases are never reactivated."""
    if type(revision) is not int:
        raise ValueError('Choose a current archived task.')
    with history._transaction(write=True):
        row = get(history, task)
        if row is None:
            raise TaskNotFound(task)
        if not row['archived'] or revision != row['revision']:
            raise TaskConflict(task, revision)
        if row['archive_previous'] is None or row['archive_revision'] is None:
            raise ValueError('The prior state of this older archive was not recorded.')
        if row['archive_revision'] != revision:
            raise TaskConflict(task, revision)
        previous = 'open' if row['archive_previous'] == 'claimed' else row['archive_previous']
        members = [{**member, 'lease_until':None} for member in row['members']]
        def restore(expected):
            return ("UPDATE workshop_tasks SET archived=0,archive_previous=NULL,archive_revision=NULL,status=?,members=?,"
                    # a supervisor's exhausted route ends with the archive: a restored task starts fresh
                    "handover_route=CASE WHEN json_extract(handover_route,'$.stale') IS NOT NULL THEN NULL ELSE handover_route END,"
                    "owner=CASE WHEN ?='done' THEN owner END,owner_label=CASE WHEN ?='done' THEN owner_label END,"
                    "lease_until=NULL,write_open=0,updated_at=?,revision=revision+1 "
                    "WHERE id=? AND archived=1 AND revision=?", (previous, json.dumps(members), previous, previous, _now(), task, expected))
        if not _update(history, task, revision, restore):
            raise TaskConflict(task, revision)
        _file_state(row, previous)
    return True


def archive(history, task, revision=None):
    """Close a task so it leaves the active list. Its .archhub file stays readable."""
    if get(history, task) is None:
        raise TaskNotFound(task)
    def statement(expected):
        return ("UPDATE workshop_tasks SET archive_previous=status, archive_revision=revision+1, "
                "status='done', archived=1, lease_until=NULL, updated_at=?, "
                "revision=revision+1 WHERE id=? AND archived=0 AND revision=?",
                (_now(), task, expected))
    won = _update(history, task, revision, statement)
    if won:
        _file_state(get(history, task), 'archived')
    return won


def _private_task_path(history, row, files):
    from pathlib import Path
    from .session_files import local_path
    task = row['id']
    if row['legacy_session_path'] or history._db.execute(
            'SELECT 1 FROM workshop_tasks WHERE parent_id=? OR legacy_parent_id=? LIMIT 1',
            (task, task)).fetchone():
        raise ValueError('Move the other tasks off this canvas before deleting it.')
    if not row['session_path']:
        return None
    path = local_path(row['session_path'])
    if path.parent != Path(files.directory).resolve() or path != Path(row['session_path']).absolute():
        raise ValueError('Only a private Workshop session file can be deleted.')
    other_paths = history._db.execute(
        'SELECT session_path,legacy_session_path FROM workshop_tasks WHERE id<>?', (task,))
    if any(other and Path(other).resolve() == path for pair in other_paths for other in pair):
        raise ValueError('Another task uses this session file.')
    return path


def _verify_task_file(path, task):
    from .session_files import read_document
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError('The private session file is missing or shared.')
    document = read_document(path)
    root = (document['properties'].get('taskContext') or {}).get('task')
    if root != task or any(_node_task(item, root) != task or
                           (item.get('taskContext') or {}).get('task', task) != task
                           for item in (*document['nodes'], *document.get('notes', []))):
        raise ValueError('This session contains work owned by another task.')
    return document['id']


def _recover_staged_file(path, staged):
    if staged.is_symlink():
        raise ValueError('The interrupted deletion path is a link.')
    if staged.exists():
        if path.exists() or not staged.is_file() or staged.stat().st_nlink != 1:
            raise ValueError('Another file occupies the interrupted deletion path.')
        staged.rename(path)


def _verify_run_history(path, identity, target):
    from .session_files import _run_rows, read_document
    if target.is_symlink() or not target.is_file() or target.stat().st_nlink != 1:
        raise ValueError('The run history is shared or unreadable.')
    for other in path.parent.glob('*.archhub'):
        if other != path and read_document(other)['id'] == identity:
            raise ValueError('Another canvas shares this run history.')
    if any(run.get('state') in ('running', 'asking', 'queued') for run in _run_rows(target)):
        raise ValueError('Finish or cancel outstanding canvas runs before deleting.')


def delete_home_task(history, task, *, revision=None, files=None, unsaved_paths=()):
    """Remove an inactive task and its private canvas. A retry completes interrupted cleanup."""
    from contextlib import ExitStack
    from pathlib import Path
    from . import canvas_documents
    from .session_files import SessionFiles, _PORTABLE_ID, runs_path
    from .workshop_mailbox import read_declarations

    if task == COORDINATOR_SEAT_ID:
        raise ValueError('The Workshop coordinator seat is reserved.')
    files = files if files is not None else SessionFiles()
    staged = None
    moved = []
    with history._lock, ExitStack() as locks:
        if history._db.in_transaction:
            raise ValueError('Delete must own its Workshop transaction.')
        try:
            with history._transaction(write=True):
                _ensure(history)
                # The receipt holds the path until both file and profile cleanup have succeeded.
                history._db.execute('CREATE TABLE IF NOT EXISTS workshop_delete_cleanup '
                                    '(task TEXT PRIMARY KEY, path TEXT NOT NULL) STRICT')
                pending = history._db.execute(
                    'SELECT path FROM workshop_delete_cleanup WHERE task=?', (task,)).fetchone()
                row = next(iter(rows(history, task, settle=False)), None)
                if not row and not pending:
                    raise TaskNotFound(task)
                if row:
                    if revision is not None and int(revision) != row['revision']:
                        raise TaskConflict(task, revision)
                    if row['write_open'] or any(not m.get('left') for m in row['members']) or _lease_active(row['lease_until'], time.time()):
                        raise ValueError('Stop active work and release task members before deleting.')
                    if _declaration_for(row, read_declarations(history._db)):
                        raise ValueError('An active Workshop agent still uses this task.')
                    path = _private_task_path(history, row, files)
                    if path and any(Path(dirty).resolve() == path for dirty in unsaved_paths if dirty):
                        raise ValueError('Save or discard the unsaved canvas changes before deleting.')
                else:
                    path = Path(pending[0])
                if path:
                    locks.enter_context(canvas_documents.locked(path))
                    database = history._db.execute('PRAGMA database_list').fetchone()[2]
                    marker = sha256((os.path.normcase(database) + chr(0) + task).encode()).hexdigest()
                    staged = path.with_name('.workshop-delete-' + marker + '.pending')
                    staged_runs = staged.with_suffix('.runs-pending')
                    if row:
                        _recover_staged_file(path, staged)
                        identity = _verify_task_file(path, task)
                        if not _PORTABLE_ID.fullmatch(identity):
                            raise ValueError('The session has a foreign run-history identifier.')
                        run_file = runs_path(path, identity)
                        if run_file.parent != path.parent or run_file != run_file.resolve():
                            raise ValueError('The session has a foreign run-history path.')
                        locks.enter_context(canvas_documents.locked(run_file))
                        _recover_staged_file(run_file, staged_runs)
                        if run_file.exists():
                            _verify_run_history(path, identity, run_file)
                            run_file.rename(staged_runs)
                            moved.append((run_file, staged_runs))
                        history._db.execute('INSERT INTO workshop_delete_cleanup VALUES (?,?)', (task, str(path)))
                        path.rename(staged)
                        moved.append((path, staged))
                if row:
                    history._db.execute('DELETE FROM workshop_tasks WHERE id=?', (task,))
        except BaseException:
            for original, temporary in reversed(moved):
                temporary.rename(original)
            raise
        if staged is not None:
            staged_runs.unlink(missing_ok=True)
            staged.unlink(missing_ok=True)
            if not path.exists():
                files.forget_path(str(path))
    if staged is not None:
        # Release the canvas lock before taking another database writer lease.
        with history._transaction(write=True):
            history._db.execute('DELETE FROM workshop_delete_cleanup WHERE task=? AND path=?', (task, str(path)))
    return {'ok': True, 'deleted': True, 'id': task}


@lru_cache(maxsize=65536)  # above the 27,000 declared rows: a smaller cache never hits on an ordered walk. pure: every Work column read matched each task against every declaration
def _declared_id(owner):
    """The id older builds gave one agent's declared row. Kept to read those rows; new work never uses it."""
    return "declared-" + sha256(("agent\0" + owner).encode()).hexdigest()[:32]


SESSION_PREFIX = "session-"


def _open_session(history, task):
    row = get(history, task) if task else None
    return row if row and row["status"] != "done" and not row.get("archived") else None


_OPEN_WORK = "status!='done' AND IFNULL(archived,0)=0 AND id NOT LIKE 'declared-%'"
_MEMBER = ("EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(members) THEN members ELSE '[]' END) "
           "WHERE json_extract(value,'$.owner')=?)")


_LIVE_MEMBER = ("EXISTS (SELECT 1 FROM json_each(CASE WHEN json_valid(members) THEN members ELSE '[]' END) "
                "WHERE json_extract(value,'$.owner')=? AND json_extract(value,'$.lease_until')>=?)")


def _own_membership(history, owner, project):
    """The open session this agent most recently worked in, in this project, unless it left it."""
    found = history._db.execute(
        "SELECT work.id FROM workshop_tasks AS work, json_each(CASE WHEN json_valid(work.members) THEN work.members "
        "ELSE '[]' END) AS member WHERE work.status!='done' AND IFNULL(work.archived,0)=0 AND work.id NOT LIKE 'declared-%' "
        "AND IFNULL(work.project,'')=? AND json_extract(member.value,'$.owner')=? "
        "AND IFNULL(json_extract(member.value,'$.left'),0)=0 "
        "ORDER BY IFNULL(json_extract(member.value,'$.seen'),0) DESC LIMIT 1", (project or "", owner)).fetchone()
    return found[0] if found else None


def _session_for(history, owner, project, request, inherited, hours, kind="refresh"):
    """The session a declare without a session id joins, or None. Never a guess. The caller states the kind.

    With a request: the agent's own session of that project and request, the starter's session when it is
    the same work, else in a registered project the one open session started for that request.
    Without a request, by kind: "refresh" (Stop, per-prompt, connector refresh) only renews the work the
    agent already has (live, else its most recent membership in this project); "start" (the session-start
    hook) may also take the starter's session or the single open session of the project active in the
    last `hours` that has no request; "alias" (the connector's startup alias) touches nothing.
    Rows from older builds (declared-*) are never joined.
    """
    now = time.time()
    if not request:
        if kind == "alias":
            return None
        mine = history._db.execute("SELECT id FROM workshop_tasks WHERE " + _OPEN_WORK + " AND IFNULL(project,'')=? AND " + _LIVE_MEMBER +
                                   " ORDER BY updated_at DESC LIMIT 1", (project or "", owner, now)).fetchone()
        if mine:
            return mine[0]
        mine = _own_membership(history, owner, project)
        if mine or kind != "start":
            return mine
    else:
        mine = history._db.execute("SELECT id FROM workshop_tasks WHERE " + _OPEN_WORK + " AND IFNULL(project,'')=? "
                                   "AND purpose=? AND " + _MEMBER + " ORDER BY updated_at DESC LIMIT 1",
                                   (project or "", request, owner)).fetchone()
        if mine:
            return mine[0]
    parent = _open_session(history, inherited)
    if parent and (parent.get("project") or "") == (project or "") and (
            not request or request in (parent.get("purpose"), parent["id"])):
        return inherited
    if not project:
        return None
    if request:
        found = history._db.execute("SELECT id FROM workshop_tasks WHERE " + _OPEN_WORK + " AND project=? "
                                    "AND purpose=? LIMIT 2", (project, request)).fetchall()
        return found[0][0] if len(found) == 1 else None
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    found = history._db.execute("SELECT id, purpose FROM workshop_tasks WHERE " + _OPEN_WORK + " AND project=? "
                                "AND updated_at>=? LIMIT 2", (project, cutoff)).fetchall()
    return found[0][0] if len(found) == 1 and not found[0][1] else None


def _leave_other_sessions(history, task, owner):
    """An agent that moves to another piece of work ends its lease in the one it left; it stays listed there."""
    current = get(history, task)
    current_path = (current or {}).get("session_path") or ""
    current_parent = (current or {}).get("parent_id") or ""
    sql = (
        "SELECT id FROM workshop_tasks WHERE " + _OPEN_WORK
        + " AND id!=? AND id!=? AND IFNULL(parent_id,'')!=? AND (? = '' OR IFNULL(parent_id,'')!=?)"
        + " AND status='claimed' AND " + _MEMBER
    )
    params = [task, current_parent, task, current_parent, current_parent, owner]
    if current_path:
        sql += " AND IFNULL(session_path,'')!=?"
        params.append(current_path)
    held = history._db.execute(sql, params).fetchall()
    for (other,) in held:
        release(history, other, owner)


def handover(history, task):
    """What a joining agent needs to continue: the work, its file, the plan and the last handover note."""
    from .canvas_documents import session_param_values
    row = get(history, task)
    context = _session_context(row.get("session_path"), task_row=row) if row else {}
    # The Session card's Context and Reply in (the session node's own values): every agent that joins gets them.
    if context.get('removedFromCanvas'):
        raise ValueError('This task was removed from its canvas.')
    held = next((entry["params"] for entry in context.get("parameters") or [] if entry.get("id") == "start"), {})
    values = {**session_param_values(), **held}
    from .session_files import read_document, resolve_project_folder
    try:
        document = read_document(row['session_path']) if row and row.get('session_path') else None
    except (OSError, ValueError):
        document = None
    if document and not held:
        shared = next((n['params'] for n in document['nodes'] if n['id'] == 'start' and n.get('fixed')), {})
        values.update(shared)
    from .settings_owner import agent_reply_language, declared_settings, reply_instruction
    values['reply_in'] = agent_reply_language(document, values['reply_in'])
    values['project_folder'] = resolve_project_folder(document, values['project_folder'])
    return {"task": task, "title": context.get('sessionTitle') or (short_title(row["title"]) if row else ""), "path": (row or {}).get("session_path") or "",
            "plan": list(context.get("plan") or []), "handover": dict(context.get("handover") or {}),
            "context": {"brief": values["brief"], "project_folder": values["project_folder"], "standard": values["standard"],
                        "reply_in": values["reply_in"]},
            # Settings > Account, Connections and Projects as this session sees them (Session > Workspace > User).
            "settings": declared_settings(document),
            "instructions": reply_instruction(values["reply_in"]) if values["reply_in"] == "Both" else "Reply in %s in this session." % values["reply_in"]}


_NO_REQUEST = {"", "unassigned", "none", "n/a", "-"}


def _request_of(request_id):
    """A placeholder request id (unassigned, none, n/a, -, empty) is no request."""
    return "" if str(request_id or "").strip().casefold() in _NO_REQUEST else request_id


def _matching_open_task(history, project, title, intent, parent=None):
    query = ("SELECT id FROM workshop_tasks WHERE " + _OPEN_WORK +
             " AND IFNULL(project,'')=? AND (lower(trim(title))=lower(trim(?)) OR (? != '' AND purpose=?))")
    values = [project, title, intent, intent]
    if parent is not None:
        query += " AND IFNULL(parent_id,'')=?"
        values.append(parent)
    rows = history._db.execute(query + " LIMIT 2", values).fetchall()
    if len(rows) > 1:
        raise ValueError("Several open tasks match. Choose the task to continue by its id.")
    return rows[0][0] if rows else None


def agent_task_session(history, title, creator, owner, *, project='', intent='', continue_task='', parent='', canvas_task='', piece=''):
    """Choose or create inside one write transaction so simultaneous agents reuse one file."""
    title = _text(title, "title", 2000)
    intent = _text(intent, "intent", 256) if intent else ''
    from .workspace_roots_catalogue import read_registered_roots
    with history._transaction(write=True):
        _ensure(history)
        enclosing = get(history, parent or canvas_task) if parent or canvas_task else None
        if (parent or canvas_task) and not enclosing:
            raise TaskNotFound(parent or canvas_task)
        canvas = get(history, canvas_task) if canvas_task else None
        if canvas_task and not canvas:
            raise TaskNotFound(canvas_task)
        if enclosing:
            if project and enclosing.get('project') and project != enclosing['project']:
                raise ValueError("The selected task belongs to another project.")
            project = enclosing.get('project') or project
        roots, _ = read_registered_roots()
        workspaces = [key for key, info in roots.items() if (info.get('label') or key) == project]
        if project and len(workspaces) != 1:
            raise ValueError("The project name must identify one registered workspace.")
        if continue_task:
            row = _open_session(history, _text(continue_task, "task", 64))
            if not row or (project and row.get('project') != project) or (parent and row['parent_id'] != parent):
                raise ValueError("Choose an open task in this project.")
            task = row['id']
        else:
            task = _matching_open_task(history, project, title, intent, parent or None)
        if task:
            if canvas and get(history, task)['session_path'] != canvas['session_path']:
                raise ValueError("The selected task belongs to another canvas.")
            view = open_session(history, task, select=False)
        else:
            workspace = workspaces[0] if workspaces else ''
            view = create_session(history, title, creator, select=False, workspace=workspace, parent=parent,
                                  canvas_task=canvas_task, piece=piece)
            task = view["taskId"]
            if intent:
                history._db.execute("UPDATE workshop_tasks SET purpose=? WHERE id=? AND IFNULL(purpose,'')=''", (intent, task))
        joined = claim(history, task, owner, creator)
        return {"task": get(history, task), "session": view, "joined": bool(joined)}


def _prefix_open_task(history, request, title):
    """Resolve a unique lowercase 8..32-hex prefix in request or title to an open non-declared task."""
    for source in (request or "", title or ""):
        tokens = list(dict.fromkeys(re.findall(r"(?<!msg-)\b[0-9a-f]{8,32}\b", source)))
        if not tokens:
            continue
        matched = set()
        ambiguous = False
        for token in tokens:
            rows = history._db.execute(
                "SELECT id FROM workshop_tasks WHERE " + _OPEN_WORK + " AND id LIKE ? || '%' LIMIT 2",
                (token,),
            ).fetchall()
            if len(rows) > 1:
                ambiguous = True
                break
            if len(rows) == 1:
                matched.add(rows[0][0])
        if not ambiguous and len(matched) == 1:
            return next(iter(matched))
    return None


def declared(history, root, request_id, title, status, owner, label, project="", inherited="", changed=True, kind="refresh", continue_task=""):
    """An agent's declare joins one session (a piece of work) and returns its task id, or False.

    Founder 2026-11-19: a session is the work; agents join it, they are never sessions. A declare only joins work
    that already exists (its task id, the open session of its project started for that request, its own or its
    starter's session); otherwise it stays a declaration and the agent is present on no session (False). It never
    creates a task row or an .archhub file: new work starts only from task_create or Home's "New session".
    With a request it records the step in the session it joined. A re-declare that changes nothing only renews the lease.
    """
    title = _text(title, "title", 2000)
    request = _request_of(request_id)
    if not request and not continue_task and (status == "done" or kind == "alias"):
        return False
    if kind == "refresh" and not request and not continue_task and status != "done":
        now = time.time()
        with history._transaction(write=True):
            _ensure(history)
            live_rows = history._db.execute(
                "SELECT id FROM workshop_tasks WHERE " + _OPEN_WORK
                + " AND IFNULL(project,'') IN ('',?) AND " + _LIVE_MEMBER
                + " ORDER BY (parent_id IS NOT NULL) DESC, updated_at DESC",
                (project or "", owner, now),
            ).fetchall()
            targets = [r[0] for r in live_rows]
            if not targets:
                fallback = _own_membership(history, owner, project) or (
                    _own_membership(history, owner, "") if project else None
                )
                if fallback:
                    targets = [fallback]
            if targets:
                is_placeholder = title.strip() in ("", "Session start", "Starting; task details pending")
                explicit = None if is_placeholder else (
                    _matching_open_task(history, project, title, request)
                    or _prefix_open_task(history, request, title)
                )
                if not explicit or explicit in targets:
                    renewed = [tid for tid in reversed(targets) if claim(history, tid, owner, label)]
                    return renewed[-1] if renewed else False
    task = request if request and get(history, request) else ""
    if continue_task:
        row = _open_session(history, _text(continue_task, "task", 64))
        if not row or (project and row.get("project") != project):
            raise ValueError("Choose an open task in this project.")
        task = row["id"]
    matched_prefix = ""
    if not task:
        with history._transaction(write=True):
            _ensure(history)
            task = _matching_open_task(history, project, title, request)
            if not task:
                matched_prefix = _prefix_open_task(history, request, title) or ""
                task = matched_prefix or _session_for(
                    history, owner, project, request, inherited, TASKS_NODE["params"]["stale_hours"], kind
                )
            if not task:
                return False  # no such work: a declaration only, never a new session row or file
    if status == 'done':
        row = get(history, task)
        won = complete(history, task, owner)
        if won:
            result = (row.get('result') or '') if row['owner'] == owner else ''
            record_step(history, task, owner, label, title, status, result, request=request_id)
        return task if won else False
    held = get(history, task)
    already = bool(held) and any(m["owner"] == owner for m in _live(held.get("members") or []))
    won = claim(history, task, owner, label)
    if won:
        _leave_other_sessions(history, task, owner)
    if won and (request or matched_prefix) and (changed or not already):
        record_step(history, task, owner, label, title, status, request=request_id)
    return task if won else False


_PEOPLE = {"you", "founder"}


def _human_spoke(path):
    """Whether a person wrote in this session's thread (its file's notes). An unreadable file counts as yes: it stays."""
    from .session_files import read_document
    try:
        return any(str(note.get("who") or "").strip().casefold() in _PEOPLE for note in _file_messages(read_document(path)))
    except Exception:
        return True


def retire_declared_sessions(history):
    """One-time action (founder 2026-11-19): archive the sessions an agent's declare minted in older builds.

    A row qualifies only when a declare made it (id session-..., a purpose that is the declare's request, an agent as
    creator) and no person wrote in its thread. Sessions he started (task_create, Home, "Open another task") are never
    touched, nor any file. A live member of a retired row is re-joined to its own real work session when it has one,
    else it is declared only. Returns the retired task ids.
    """
    # Read only: this runs on every boot open, and a write lock here locked out every other writer while nothing
    # qualified (test_workshop_retention_lock). Writes happen below, per retired row only.
    _ensure(history)
    with history._transaction():
        found = [dict(zip(("id", "project", "session_path"), row)) for row in history._db.execute(
            "SELECT id, project, session_path FROM workshop_tasks WHERE id LIKE 'session-%' AND IFNULL(archived,0)=0 "
            "AND IFNULL(trim(purpose),'')!='' AND IFNULL(created_by,'') NOT IN ('', 'founder', 'You')").fetchall()]
    retired = []
    for row in found:
        if row["session_path"] and _human_spoke(row["session_path"]):
            continue
        live = _live((get(history, row["id"]) or {}).get("members") or [])
        with history._transaction(write=True):
            history._db.execute("UPDATE workshop_tasks SET archived=1, lease_until=NULL, updated_at=?, revision=revision+1 "
                                "WHERE id=? AND IFNULL(archived,0)=0", (_now(), row["id"]))
        retired.append(row["id"])
        for member in live:
            with history._transaction(write=True):
                again = _session_for(history, member["owner"], row["project"] or "", "", "", TASKS_NODE["params"]["stale_hours"])
            if again:
                claim(history, again, member["owner"], member.get("label") or member["owner"])
    return retired


def record_step(history, task, owner, label, title, status, result="", request="", *, settle=True):
    """Project the existing declaration/completion into its task file, without executing it."""
    from . import canvas_documents
    from .workshop_mailbox import latest_agent_message
    row = next(iter(rows(history, task, settle=settle)), None)
    path = row.get('session_path')
    if not path:
        path = _start_session(task, row['title'], purpose=row.get('purpose') or '', generation=row['created_at'])
        for attempt in range(5):
            try:
                _bind_session(history, task, row['revision'], path)
                break
            except (ValueError, TaskConflict):
                # Another agent joined or bound the file at the same moment: use its file, or bind at the new revision.
                row = get(history, task)
                if row.get('session_path'):
                    path = row['session_path']
                    break
                if attempt == 4:
                    raise
    message = latest_agent_message(history, label + ' [' + owner + ']')
    declaration = None
    if history._db.execute("SELECT 1 FROM sqlite_master WHERE name='workshop_declarations'").fetchone():
        declaration = history._db.execute("SELECT json_extract(record,'$.runtime'),json_extract(record,'$.display_name'),record FROM workshop_declarations "
                                         "WHERE json_extract(record,'$.session')=? LIMIT 1", (owner,)).fetchone()
    def change(document):
        from .session_files import task_context
        context = task_context(document, task)
        root = document['properties']['taskContext']['task']
        current = [n for n in document['nodes'] if n['params'].get('workshop_step')
                   and n['params'].get('session') == owner and n.get('workshopTask', root) == task]
        active = next((n for n in reversed(current) if n['params'].get('status') == 'working'), None)
        active = active or (current[-1] if current else None)
        step_title = title if title is not None else active['title'] if active else row['title']
        identity = 'step-' + sha256((task + '\0' + owner + '\0' + str(step_title)).encode()).hexdigest()[:24]
        if row.get('project') and 'project' not in document['properties']:  # a set session project wins
            context['project'] = row['project']
            if not context.get('workspace'):
                from .workspace_roots_catalogue import read_registered_roots
                roots, _ = read_registered_roots()
                context['workspace'] = next((key for key, value in roots.items() if value.get('label') == row['project']), '')
        steps = [n for n in document['nodes'] if n.get('params', {}).get('workshop_step') and n.get('workshopTask',root) == task]
        node = next((n for n in document['nodes'] if n.get('workshopTask', root) == task
                     and type(n['params'].get('plan_order')) is int and n['title'] == step_title
                     and n['params'].get('session') in (None, owner)), None)  # another agent's record keeps its name
        node = node or next((n for n in steps if n['id'] == identity), None)
        if node is not None:
            node['type'] = 'thing.agent'
            identity = node['id']
        if node is None:
            previous = steps[-1] if steps else next((n for n in document['nodes'] if n['id'] == ('start' if task == root else task)), None)
            from .canvas_documents import free_spot
            node = {'id': identity, 'type': 'thing.agent', 'workshopTask':task, 'title': step_title or row['title'], 'params': {},
                    'position': free_spot(document, (previous['position']['x'] + 384) if previous else 80, 80)}
            node['params']['plan_order'] = 1 + max((n['params'].get('plan_order', -1) for n in document['nodes']
                                                  if n.get('workshopTask', root) == task), default=-1)
            if node['title'] == row['title']:  # the session itself recorded as a step: not part of its plan
                node['params']['unplanned'] = True
            document['nodes'].append(node)
        if title is not None:
            node['title'] = title
        node['params'].update(workshop_step=True, agent=label, session=owner, status=status,
                              instructions=node['title'], result=result)
        if declaration:
            node['params']['vendor'] = declaration[0] or ''
            node['params']['display_name'] = declaration[1] or label
        if message:
            node['params'].update(message_id=message[0], last_message=message[1], message_at=message[2])
        from .agent_work import project, redact, _tool
        from .agent_status import read_transcript
        import json
        detail = json.loads(declaration[2]) if declaration else {}
        try:
            transcript = read_transcript(detail.get('runtime'), detail.get('native_session_id'))
        except (OSError, ValueError):
            transcript = {}
        calls = transcript.get('calls', [])
        selected, belongs = [], False
        for call in calls:
            if _tool(call) == 'declare':
                called = call.get('input', {}).get('request_id') if isinstance(call.get('input'), dict) else None
                if called:
                    # The agent's own purpose counts once it joined this session with it.
                    belongs = called in (task, row.get('purpose'), request or None) or (
                        detail.get('work') == task and called == detail.get('request_id'))
                    belongs = belongs and call.get('input', {}).get('task') == node['title']
            if belongs:
                selected.append(call)
        transcript = {**transcript, 'calls': selected}
        detail['task_id'] = task
        # A session owns the real tool steps; old no-detail sessions keep their existing card.
        project(document, node, detail, transcript)
        foreign = {n['id'] for n in document['nodes'] if n.get('agentWork', {}).get('role') == 'step'
                   and n['agentWork'].get('owner') == node['id'] and n['agentWork'].get('task') != task}
        if foreign:
            from .session_files import checkpoint_document
            checkpoint_document(document, 'Before separating task steps')
            document['nodes'] = [n for n in document['nodes'] if n['id'] not in foreign]
            document['wires'] = [w for w in document['wires'] if w['from']['node'] not in foreign and w['to']['node'] not in foreign]
            for group in document['groups']:
                group['nodes'] = [identity for identity in group['nodes'] if identity not in foreign]
            for group in document['nodes']:
                if 'children' in group:
                    group['children'] = [identity for identity in group['children'] if identity not in foreign]
        node['params'] = redact(node['params'])
        node['title'] = redact(node['title'])
        return wire_task_nodes(document)
    canvas_documents.edit(path, label, 'agent step ' + status, change, solve_changed=False)


# A token that reads as an id, path, flag or measurement, not as words.
_JARGON = re.compile(r"[=/\\_<>{}`]|\d{3,}|[a-z][A-Z]|^[(\[]|^[A-Z][A-Z0-9]*-?\d|^[a-f0-9]{7,}$")
_TRAILING = {"in", "on", "at", "to", "for", "of", "and", "the", "a", "with", "from", "by"}


def short_title(text, limit=60):
    """A human task name: the first clause of the declared text without id/path tokens, at most `limit` chars."""
    text = re.sub(r"^\s*[A-Z0-9][A-Z0-9-]*:\s+", "", str(text or "").strip())  # a leading lane tag ("WSFIX: ")
    first = re.split(r"(?<=[.;!?])\s|\n|\s[–—-]\s|\s\(", text, maxsplit=1)[0]  # a colon keeps its clause ("Check doors: level 2")
    words = [w for w in first.split() if not _JARGON.search(w)]
    while len(words) > 1 and words[-1].casefold() in _TRAILING:
        words.pop()
    title = " ".join(words).strip(" ,;:.-") or text[:limit]
    return title if len(title) <= limit else title[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:.-") + "…"


def recorded_result(row, last):
    """The result the task stored, or the final reply that names it (last: _task_threads). Never a stand-in."""
    stored = row.get("result")
    if isinstance(stored, str) and stored.strip():
        return stored
    if row.get("status") != "done":
        return stored
    text = str(last.get(row["id"]) or "").strip()
    return text if text else (stored if isinstance(stored, str) else "")


def _declaration_task_id(declaration):
    return _root_task_id(declaration["root"], declaration["request_id"])


@lru_cache(maxsize=65536)
def _root_task_id(root, request_id):
    return "declared-" + sha256((root + "\0" + request_id).encode()).hexdigest()[:32]


# path -> ((mtime_ns, size), context): an unchanged file is not resolved, opened and parsed again on every Work column read.
_SESSION_CONTEXTS = {}


_CONTEXTS_VERSION = 2   # stamps carry the file id since version 2
_CONTEXTS_LOADED = set()
_CONTEXTS_DIRTY = {'value': False}
_CONTEXTS_LOCK = threading.RLock()


def _contexts_file():
    from .user_paths import state_directory
    return state_directory() / 'cache' / 'session-contexts.json'


_CONTEXT_LISTS = frozenset(('rules', 'pinnedMessages', 'agents', 'plan', 'workflow', 'parameters', 'activity',
                            'folders', 'references', 'checkpoints', 'fileMessages', 'readOnlyAgents', 'reviews',
                            'queuedMessages'))
_CONTEXT_DICTS = frozenset(('handover', 'progress', 'agentAccess'))
_CONTEXT_TEXTS = frozenset(('scope', 'sessionTitle', 'anchorTitle', 'delegate', 'planMode'))
# What _session_context always writes; anchorTitle appears only for a task anchored on a shared canvas.
_CONTEXT_REQUIRED = (_CONTEXT_LISTS | _CONTEXT_DICTS | _CONTEXT_TEXTS | {'homePinned', 'control'}) - {'anchorTitle'}


def _json_value(value, depth=0):
    if depth > 32:
        return False
    if value is None or isinstance(value, (str, bool, int, float)):
        return True
    if isinstance(value, list):
        return all(_json_value(item, depth + 1) for item in value)
    if isinstance(value, dict):
        return all(isinstance(key, str) and _json_value(item, depth + 1) for key, item in value.items())
    return False


def _context_shape_ok(context, choice):
    """The saved context a list consumes, field by field: every key known, every value of its type, list items
    objects or text (as the owner writes them). Anything else means the canvas is read again."""
    if not (isinstance(context, dict) and isinstance(choice, dict) and _json_value(context) and _json_value(choice)):
        return False
    # Every key the cache writer always emits must be there: a missing one silently blanked real work (scope).
    if not _CONTEXT_REQUIRED <= set(context) or 'taskContext' not in choice:
        return False
    for key, value in context.items():
        if key in _CONTEXT_LISTS:
            if not (isinstance(value, list) and all(isinstance(item, (dict, str)) for item in value)):
                return False
        elif key in _CONTEXT_DICTS:
            if not isinstance(value, dict):
                return False
        elif key in _CONTEXT_TEXTS:
            if not isinstance(value, str):
                return False
        elif key == 'homePinned':
            if not isinstance(value, bool):
                return False
        elif key == 'control':
            if not (value is None or isinstance(value, dict)):
                return False
        else:
            return False
    held = choice.get('taskContext', {})
    return isinstance(held, dict) and set(choice) <= {'taskContext', 'project'}


def _load_session_contexts():
    """Disposable acceleration (spec 3.1.5): the first Home and History read after a start reopened and validated every
    session file (1 s / 3 s for 47 / 200 canvases). Each entry is still checked against its file's size and mtime, so
    a missing, unreadable or older cache file only means the files are read once."""
    import logging
    path = _contexts_file()
    with _CONTEXTS_LOCK:
        if str(path) in _CONTEXTS_LOADED:
            return
        _CONTEXTS_LOADED.add(str(path))
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(data, dict) or data.get('version') != _CONTEXTS_VERSION or not isinstance(data.get('rows'), list):
            raise ValueError('not a version %d context file' % _CONTEXTS_VERSION)
        loaded = {}
        for row in data['rows']:
            # Each row is checked on its own: a damaged entry is skipped and its canvas is simply read again.
            if not (isinstance(row, list) and len(row) == 5):
                continue
            file, task, stamp, context, choice = row
            if (isinstance(file, str) and (task is None or isinstance(task, str)) and isinstance(stamp, list)
                    and len(stamp) == 3 and all(type(part) is int for part in stamp)
                    and _context_shape_ok(context, choice)):
                loaded[(file, task)] = (tuple(stamp), context, choice)
    except (OSError, ValueError, TypeError) as unusable:
        logging.getLogger(__name__).debug('Session context file %s not used: %s', path, unusable)
        return
    with _CONTEXTS_LOCK:
        for key, held in loaded.items():
            _SESSION_CONTEXTS.setdefault(key, held)


def _save_session_contexts():
    import logging
    from pathlib import Path
    import tempfile
    with _CONTEXTS_LOCK:
        if not _CONTEXTS_DIRTY['value']:
            return
        path = _contexts_file()
        rows_out = [[file, task, list(stamp), context, choice]
                    for (file, task), (stamp, context, choice) in _SESSION_CONTEXTS.items()]
        _CONTEXTS_DIRTY['value'] = False
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=path.parent, prefix='.session-contexts-', suffix='.tmp')
        temporary = name
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump({'version': _CONTEXTS_VERSION, 'rows': rows_out}, stream)
        os.replace(temporary, path)
    except (OSError, TypeError, ValueError) as unsaved:
        with _CONTEXTS_LOCK:
            _CONTEXTS_DIRTY['value'] = True
        # The contexts stay in memory; the next start reads the files once.
        logging.getLogger(__name__).debug('Session context file %s not saved: %s', path, unsaved)
    finally:
        if temporary:
            Path(temporary).unlink(missing_ok=True)


def _session_context(path, *, roots=None, task_row=None, documents=None, fresh=False):
    """Cache file-owned context; project names always come from the current roots. documents: the calling list's
    own path -> (stamp, parsed canvas) memo, so overlapping lists never clear each other's reuse."""
    if not isinstance(path, str) or not path:
        return {}
    _load_session_contexts()
    try:
        from .session_files import read_document, _project_of, _registered_roots
        roots = _registered_roots() if roots is None else roots
        stat = os.stat(path)
        # The file id is part of the stamp: an atomic save replaces the file (new id) even when a coarse FAT/SMB
        # timestamp tick and the size stay the same.
        stamp = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        # Only a context read once the file had been still for 2 s is kept: a file may change again within one tick.
        settled = time.time() - stat.st_mtime >= 2
        cache_key = (path, (task_row or {}).get('id'))
        with _CONTEXTS_LOCK:
            held = None if fresh else _SESSION_CONTEXTS.get(cache_key)
            if fresh:
                _SESSION_CONTEXTS.pop(cache_key, None)
        if held and held[0] == stamp and settled:
            context, choice = copy.deepcopy(held[1:])
        else:
            # One read per canvas file within one list (column() opens and closes the pass): many tasks share one
            # .archhub (24 tasks re-read it 18 times). Nothing is reused across lists.
            parsed = documents.get(path) if documents is not None else None
            if parsed is None or parsed[0] != stamp:
                parsed = (stamp, read_document(path, shared=True))
                if documents is not None:
                    documents[path] = parsed
            document = copy.deepcopy(parsed[1])
            root = (document.get('properties', {}).get('taskContext') or {}).get('task')
            identity = (task_row or {}).get('id')
            if root and identity and (identity != root or document['properties']['taskContext'].get('anchor')) and not any(
                    n['id'] == identity and n.get('workshopTask') == identity for n in document['nodes']):
                return {'removedFromCanvas': True}
            context = _held_context(document, roots=roots, task_row=task_row)
            props = document.get('properties') if isinstance(document.get('properties'), dict) else {}
            saved = props.get('taskContext') if isinstance(props.get('taskContext'), dict) else {}
            choice = {'taskContext': {key: saved.get(key) for key in ('project', 'workspace')}}
            if 'project' in props:
                choice['project'] = props['project']
            context.pop('project', None)
            context.pop('workspace', None)
            anchor = next((n for n in document['nodes'] if n['id'] == (task_row or {}).get('id') and n.get('workshopTask') == n['id']), None)
            if anchor:
                context['anchorTitle'] = anchor['title']
            context['sessionTitle'] = anchor['title'] if anchor else document['title']
            context['fileMessages'] = _file_messages(document, (task_row or {}).get('id'))
            with _CONTEXTS_LOCK:
                if settled:
                    _SESSION_CONTEXTS[cache_key] = (stamp, copy.deepcopy(context), copy.deepcopy(choice))
                    _CONTEXTS_DIRTY['value'] = True
                else:
                    _SESSION_CONTEXTS.pop(cache_key, None)
        project = _project_of(choice, roots, task_row)
        context.update(project=project['label'], workspace=project['id'])
        return context
    except (OSError, ValueError, KeyError, TypeError):
        with _CONTEXTS_LOCK:
            _SESSION_CONTEXTS.pop((path, (task_row or {}).get('id')), None)
        return {}



def _without_header(text):
    header, newline, body = str(text or '').partition('\n')
    if newline and header.startswith('To ') and header.endswith(':'):
        return re.sub(r'^(?:@[\w.-]+\s+)+', '', body)
    return text


def _bound_messages(history, task):
    """Messages whose refs name this task. Traffic addressed only to the owner stays out."""
    from .workshop_mailbox import DELIVERY_AUTHOR, DELIVERY_CATEGORY, ROOM
    if not history._db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='messages'").fetchone():
        return []
    # Display only, as the room does (nograph_server._list_messages): the stored "To <name>:" routing line stays in the file.
    return [{"id": row[0], "who": row[1], "text": _without_header(row[2]), "at": row[3]} for row in history._db.execute(
        "SELECT id, author, content, created_at FROM messages WHERE conversation_id=? AND author!=? AND category!=? "
        "AND EXISTS (SELECT 1 FROM json_each(refs) WHERE value=?) ORDER BY sequence",
        (ROOM, DELIVERY_AUTHOR, DELIVERY_CATEGORY, task))]


def _task_threads(history):
    """Every task's bound messages (as _bound_messages) and its last naming message, in ONE pass over the room.
    A per-task json_each scan cost tasks x messages on every Work column read."""
    from .workshop_mailbox import DELIVERY_AUTHOR, DELIVERY_CATEGORY, ROOM
    bound, last = {}, {}
    if not history._db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='messages'").fetchone():
        return bound, last
    # Founder 2026-11-25 'very slow': every Work column read re-scanned json_each over the whole room (~34k notes).
    # The room only grows (retention deletes old notes): an unchanged room costs one indexed count, new notes are
    # read from the last sequence, and a deletion below it rebuilds once.
    store = history._db.execute("PRAGMA database_list").fetchone()[2]
    if not store:   # an in-memory room has no identity to key a cache on
        return _thread_rows(history, ROOM, 0, math.inf, bound, last, DELIVERY_AUTHOR, DELIVERY_CATEGORY)
    place = (store, os.stat(store).st_ino)
    count, newest = history._db.execute(
        "SELECT count(*), coalesce(max(sequence), 0) FROM messages WHERE conversation_id=?", (ROOM,)).fetchone()
    with _THREADS_LOCK:
        held = _THREADS.get(place)
        if held is not None and (held[0], held[1]) == (count, newest):
            return held[2], held[3]
        after = 0
        if held is not None and newest >= held[1] and history._db.execute(
                "SELECT count(*) FROM messages WHERE conversation_id=? AND sequence<=?", (ROOM, held[1])).fetchone()[0] == held[0]:
            after, bound, last = held[1], held[2], held[3]
        _THREADS.clear()   # one store in use per process; a failed pass leaves nothing half-built behind
        _thread_rows(history, ROOM, after, newest, bound, last, DELIVERY_AUTHOR, DELIVERY_CATEGORY)
        _THREADS[place] = (count, newest, bound, last)
    return bound, last


_THREADS, _THREADS_LOCK = {}, threading.Lock()


def _thread_rows(history, room, after, newest, bound, last, delivery_author, delivery_category):
    """_task_threads' pass over the room notes after one sequence, in sequence order."""
    from .provenance import EVIDENCE, from_message_row
    for message, author, content, category, task, created, evidence in history._db.execute(
            "SELECT m.id, m.author, m.content, m.category, r.value, m.created_at, m.evidence FROM messages m, json_each(m.refs) r "
            "WHERE m.conversation_id=? AND m.sequence>? AND m.sequence<=? AND json_valid(m.refs) ORDER BY m.sequence",
            (room, after, newest)):
        last[task] = content
        thread = bound.setdefault(task, [])
        if author != delivery_author and category != delivery_category and not (thread and thread[-1]["id"] == message):
            source = from_message_row(evidence) if EVIDENCE in evidence else None   # an agent answer's provenance
            thread.append({"id": message, "who": author, "text": _without_header(content), "at": created,
                           **({"provenance": source} if source else {})})
    return bound, last


def _is_stale(row, blocked_work, by_owner, hours):
    """A declared task whose owner has not been live for `hours`, or a session with no live member and no
    activity for `hours` that is not waiting for the founder. Never deleted or archived; Continue still works.
    blocked_work / by_owner: built once per list (a scan of every declaration per row was rows x 6000)."""
    if str(row["id"]).startswith(SESSION_PREFIX) and row["status"] != "done":
        if _live(row.get("members") or []):
            return False
        if row["id"] in blocked_work:
            return False
        seen = datetime.fromisoformat(row.get("updated_at") or "1970-01-01T00:00:00+00:00")
        seen = seen if seen.tzinfo else seen.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - seen >= timedelta(hours=hours)
    if not str(row["id"]).startswith("declared-") or row["status"] == "done":
        return False
    mine = by_owner.get(row.get("owner"), [])
    if any(item.get("current") for item in mine):
        return False
    latest = max([row.get("updated_at") or ""] + [item.get("updated_at") or "" for item in mine])
    if not latest:
        return True
    seen = datetime.fromisoformat(latest)
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - seen >= timedelta(hours=hours)


def _summary(title, status, result):
    """One plain line each: what it is, state, latest result, next step."""
    state = {"WIP": "In progress", "PLANNED": "Planned, not started", "DONE": "Done",
             "IN REVIEW": "Needs you", "stale": "Stale, not in progress"}.get(status, status)
    latest = (result or "").split("\n", 1)[0].strip() or "No result yet"
    nxt = {"stale": "Still searchable; nobody is working on it", "DONE": "Nothing further",
           "PLANNED": "Not started", "IN REVIEW": "Waiting for a decision"}.get(status, "Keep going")
    return "\n".join((short_title(title) or "Untitled task", state, latest[:200], nxt))


def _declaration_index(declarations):
    """Candidates by the ids a declaration can match, built once per read: every row searched every declaration."""
    by_id, by_session = {}, {}
    for position, item in enumerate(declarations):
        keys = {item.get("work")}
        if item.get("root") and item.get("request_id"):
            keys.add(_declaration_task_id(item))
        if item.get("session"):
            keys.add(_declared_id(item["session"]))
            if not item.get("work"):
                by_session.setdefault(item["session"], []).append(position)
        for key in keys - {None, ""}:
            by_id.setdefault(key, []).append(position)
    return declarations, by_id, by_session


def _declaration_for(row, declarations, index=None):
    """The declaration this task row projects: the old root id, or this agent's current purpose.
    index (_declaration_index): only the declarations that can match this row are tested, in their original order."""
    if index is not None:
        _, by_id, by_session = index
        positions = set(by_id.get(row["id"], ()))
        if row["id"].startswith(SESSION_PREFIX):
            positions.update(by_session.get(row.get("owner"), ()))
        declarations = [declarations[position] for position in sorted(positions)]
    matched = []
    for item in declarations:
        if item.get("work") == row["id"]:
            matched.append(item)
        elif item.get("root") and item.get("request_id") and _declaration_task_id(item) == row["id"]:
            matched.append(item)
        elif not item.get("work") and row["id"].startswith(SESSION_PREFIX) and item.get("session") == row.get("owner"):
            matched.append(item)
        elif item.get("session") and _declared_id(item["session"]) == row["id"]:
            if not row.get("purpose") or item.get("request_id") in (None, "", row.get("purpose")):
                matched.append(item)
    current = [item for item in matched if item.get("current")]
    return (current or matched or [None])[0]


_NO_SELF_RESUME = frozenset({"paused", "quota", "quota_exhausted"})


def _supervisor_settings():
    """Settings > Workshop: Resume stopped work (auto_resume), Resume attempts (resume_max_attempts) and the
    interrupted-session age (archive_interrupted_hours); one owner each, the tool.workshop node parameters."""
    from .application_update import saved_application_settings
    from .library_engines import LIBRARY_ITEM_ENGINES
    params, saved = LIBRARY_ITEM_ENGINES["tool_workshop"]["params"], saved_application_settings()
    # shortcut: archive_interrupted_hours is that Settings row once it lands; until then the task stale_hours.
    hours = saved.get("archive_interrupted_hours") or params.get("archive_interrupted_hours") or TASKS_NODE["params"]["stale_hours"]
    return (saved.get("auto_resume", params["auto_resume"]), int(saved.get("resume_max_attempts", params["resume_max_attempts"])),
            float(hours))


def _seed_interrupted_sessions(history, since, now):
    """A top-level session whose lease lapsed between writes (outcome interrupted, every member gone) gets a route
    naming its last member, so the supervisor below resumes it like a child task. Older than `since`: left to the
    archiver. An unknown write outcome is never resumed here: a shared session has no reconcile step to stop a repeat."""
    found = history._db.execute(
        "SELECT id, revision, outcome, members FROM workshop_tasks WHERE parent_id IS NULL AND status='open' "
        "AND IFNULL(archived,0)=0 AND handover_route IS NULL AND outcome='interrupted' "
        "AND session_path IS NOT NULL AND id NOT LIKE 'declared-%' AND id!=? AND updated_at>=? AND json_valid(members) "
        "AND NOT EXISTS (SELECT 1 FROM json_each(members) WHERE json_extract(value,'$.lease_until')>=?)",
        (COORDINATOR_SEAT_ID, since, now)).fetchall()
    for task, revision, outcome, members in found:
        last = max(json.loads(members or "[]") or [{}], key=lambda m: m.get("seen") or 0).get("owner")
        if last:
            with history._transaction(write=True):
                history._db.execute("UPDATE workshop_tasks SET handover_route=?, revision=revision+1 WHERE id=? AND revision=? "
                                    "AND handover_route IS NULL AND status='open'",
                                    (json.dumps({"previous": last, "reason": outcome, "revision": revision}), task, revision))


def offer_handovers(history, declarations, paused=None, *, now=None):
    """The session supervisor (founder: sessions must run on their own; nobody pushes them). Through ordinary
    Workshop delivery, for each stopped piece of work (lease expired, owner dead, released, interrupted):
    1. its owner, when still live and allowed to claim again, is asked to resume it, with the reason;
    2. else its nominated successor, a named agent, then any live agent of any vendor in its project;
    3. after resume_max_attempts offers nobody claimed (each waits one lease), it is archived as stale with the
       reason on its card (archive is a move; Restore brings it back).
    Each offer is one compare-and-set on the row revision, so parallel supervisors send exactly one. Resuming
    re-runs agent work only: effects still pass the Approve card. With auto_resume off only step 2's named
    successors are offered, as before."""
    from .workshop_mailbox import _send, record_activity
    now = time.time() if now is None else float(now)
    auto, most, hours = _supervisor_settings()
    since = datetime.fromtimestamp(now - hours * 3600, timezone.utc).isoformat()
    if auto:
        _seed_interrupted_sessions(history, since, now)
    window = TASKS_NODE["params"]["lease_seconds"]
    live = {r["session"]: r for r in declarations if r.get("current") and r.get("session")}
    pending = history._db.execute(
        "SELECT id,project,session_path,revision,handover_route,outcome,updated_at FROM workshop_tasks "
        "WHERE handover_route IS NOT NULL AND status='open' AND IFNULL(archived,0)=0 "
        "ORDER BY updated_at").fetchall()
    for task, project, path, revision, raw, outcome, updated in pending:
        route = json.loads(raw)
        if not path or (not auto and not project):
            continue
        if auto and not route.get("tried") and (updated or "") < since:
            continue  # older than the interrupted-session age when first seen: the archiver's, never woken here
        context = _session_context(path, task_row={"id": task, "project": project})
        if context.get("removedFromCanvas"):
            continue
        if auto and route.get("offered") and now - float(route.get("offered_at") or 0) < window:
            continue  # the offered agent has one lease to claim it
        tried = [t.get("to") for t in route.get("tried") or []]
        reason = route.get("reason") or "stopped"
        if auto and len(tried) >= most:
            stale = "Archived as stale: nobody resumed it after %d attempts (%s)." % (len(tried), reason)
            route.update(stale=stale)
            route.pop("offered", None)
            with history._transaction(write=True):   # archive(), its reason and the activity: one revision check
                won = history._db.execute(
                    "UPDATE workshop_tasks SET archive_previous=status, archive_revision=revision+1, status='done', "
                    "archived=1, lease_until=NULL, handover_route=?, result=?, updated_at=?, revision=revision+1 "
                    "WHERE id=? AND revision=? AND status='open' AND archived=0",
                    (json.dumps(route), stale, _now(), task, revision)).rowcount == 1
                if won:
                    record_activity(history, "system", "archive_stale", task, reason=reason, attempts=len(tried))
            if won:
                _file_state(get(history, task), 'archived')
            continue
        nominated = (context.get("handover") or {}).get("successor")
        names = context.get("agents") or []
        previous = live.get(route["previous"])
        owner_may = (auto and previous is not None and (previous.get("project") or "") == (project or "")
                     and outcome not in ("unknown", "reconciled_applied") and reason not in _NO_SELF_RESUME)
        # Ranked: the owner, the nominated successor, the session's named agents, then any live agent in the project
        # (auto only); without auto, the nominee or the named agents only, as before.
        ranks = lambda r: (0 if r is previous else 1 if nominated in (r.get("session"), r.get("agent"))
                           else 2 if (r.get("session") in names or r.get("agent") in names) else 3)
        candidates = sorted((r for r in live.values()
                             if (r is previous and owner_may) or (r is not previous and project and r.get("project") == project
                                                                  and r["session"] != route["previous"])),
                            key=lambda r: (ranks(r), r["session"]))
        candidates = [r for r in candidates if auto or ranks(r) == (1 if nominated else 2)]
        if candidates:
            from .session_files import read_document
            try:
                document = read_document(path)
            except (OSError, ValueError):
                continue
            session = next((n for n in document["nodes"] if n.get("fixed") and n["type"] == "thing.session"), {})
            read_only = set(session.get("params", {}).get("read_only_agents") or [])
            candidates = [r for r in candidates if read_only.isdisjoint(
                (r.get("agent"), r.get("session"), r.get("display_name")))]
        if paused:
            candidates = [r for r in candidates if r.get("runtime") and r.get("native_session_id")
                          and not paused(r["runtime"], r["native_session_id"])]
        if not auto and any(r["session"] == route.get("offered") for r in candidates):
            continue
        # Untried recipients first; an eligible one already tried is asked again while attempts remain.
        candidates.sort(key=lambda r: r["session"] in tried)
        with history._transaction(write=True):
            candidate = candidates[0] if candidates else None
            if not candidate and not route.get("offered"):
                continue
            if candidate:
                route.update(offered=candidate["session"], offered_at=now)
                if auto:
                    route["tried"] = (route.get("tried") or []) + [{"to": candidate["session"], "at": now}]
            else:
                route.pop("offered", None)
            changed = history._db.execute(
                "UPDATE workshop_tasks SET handover_route=?,revision=revision+1 WHERE id=? AND revision=? "
                "AND status='open' AND archived=0", (json.dumps(route), task, revision)).rowcount
            if not changed or not candidate:
                continue
            attempt = " (attempt %d of %d)" % (len(route["tried"]), most) if auto else ""
            if candidate is previous:
                text = ("Resume task %s%s: it stopped (%s). Claim the same task again and continue from its session "
                        "file. Effects still wait for the Approve card." % (task, attempt, reason))
            else:
                text = ("Workshop handover for task " + task + attempt + ": it stopped (" + reason + "). Read its handover "
                        "and claim the same task before resuming. Reconcile any unknown external result before another effect.")
            _send(history, {"to": candidate["agent"], "text": text,
                            "idempotency_key": "task-handover-" + task + "-" + str(revision)},
                  {"sender": "Workshop", "sender_key": "workshop", "sender_label": "Workshop"},
                  queued=(task,), explicit=[candidate], sender_binding={"project": project} if project else None)
            if auto:
                record_activity(history, "system", "resume", task, to=candidate["session"], reason=reason,
                                attempt=len(route["tried"]), owner=candidate is previous)


def maintain_tasks(history, paused=None):
    if history._db.execute("SELECT 1 FROM sqlite_master WHERE name='workshop_tasks'").fetchone():
        from .workshop_mailbox import read_declarations
        _ensure(history)
        declarations = read_declarations(history._db, include_archived=True, shared=True)
        paused_sessions = set()
        if paused:
            owners = {r[0] for r in history._db.execute(
                "SELECT DISTINCT owner FROM workshop_tasks WHERE parent_id IS NOT NULL AND status='claimed'")}
            for declaration in declarations:
                if (declaration.get("session") in owners and declaration.get("runtime") and declaration.get("native_session_id")
                        and paused(declaration["runtime"], declaration["native_session_id"])):
                    paused_sessions.add(declaration["session"])
        reap_stalled(history, quota_fn=paused_sessions.__contains__ if paused_sessions else None)
        _settle_lapsed(history)
        offer_handovers(history, declarations, paused)
        fold_declarations(history, declarations)


def column(history, project=None, stale_hours=None, *, include_archived=False, settle=True):
    """Studio Work rows. Declaration fields fill the view. A project shows only its own tasks.
    Stale declared work leaves in-progress. Within one list each shared canvas file is read once."""
    try:
        return _column(history, project, stale_hours, include_archived=include_archived, settle=settle, documents={})
    finally:
        _save_session_contexts()


def _column(history, project=None, stale_hours=None, *, include_archived=False, settle=True, documents=None):
    from .workshop_mailbox import read_declarations
    hours = TASKS_NODE["params"]["stale_hours"] if stale_hours is None else stale_hours
    declarations = read_declarations(history._db, include_archived=True, shared=True)
    if settle:
        fold_declarations(history, declarations)
    live = {}
    for item in declarations:
        if not item.get("current"):
            continue
        if item.get("session"):
            live[_declared_id(item["session"])] = item["status"]
        if item.get("root") and item.get("request_id"):
            live[_declaration_task_id(item)] = item["status"]
        if item.get("work"):
            live[item["work"]] = "blocked" if "blocked" in (item["status"], live.get(item["work"])) else item["status"]
    blocked_work = {item["work"] for item in declarations
                    if item.get("work") and item.get("current") and item.get("status") == "blocked"}
    by_owner = {}
    for item in declarations:
        by_owner.setdefault(item.get('session'), []).append(item)

    def state(row):
        if _is_stale(row, blocked_work, by_owner, hours):
            return "stale"
        if row["status"] == "done":
            return "DONE"
        if row["status"] == "open" and row.get("outcome") in ("interrupted", "unknown") and live.get(row["id"]) != "blocked":
            # The run record settled this task when its lease lapsed; a claim clears it. An older declaration of the
            # agent that lost it still saying "working" is not a live agent on it (founder 2026-11-26).
            return "PLANNED"
        if live.get(row["id"]) == "blocked":
            return "IN REVIEW"
        if live.get(row["id"]) == "working" or (row["status"] == "claimed" and not row["lease_expired"]):
            return "WIP"
        return "PLANNED"
    current = _current_session()
    built = []
    threads, last = _task_threads(history)
    listed = rows(history, include_archived=include_archived, settle=settle)
    index = _declaration_index(declarations)
    working = {m["owner"] for row in listed if not row["id"].startswith("declared-") and row["status"] != "done"
               and not row.get("archived") for m in _live(row.get("members") or [])}
    from .session_files import _registered_roots
    roots = _registered_roots()
    for row in listed:
        if row["id"].startswith("declared-") and row.get("owner") in working:
            continue
        declaration = _declaration_for(row, declarations, index)
        session = _session_context(row.get("session_path"), roots=roots, task_row=row, documents=documents)
        try:
            item = _column_entry(row, session, declaration, project, state, last, threads, live, current,
                                 declarations, by_owner)
        except (TypeError, AttributeError, KeyError, ValueError):
            # Anything unusable in a saved context: the authoritative canvas is read once and the row rebuilt.
            session = _session_context(row.get("session_path"), roots=roots, task_row=row, documents=documents,
                                       fresh=True)
            item = _column_entry(row, session, declaration, project, state, last, threads, live, current,
                                 declarations, by_owner)
        if item is not None:
            built.append(item)
    return built


def _column_entry(row, session, declaration, project, state, last, threads, live, current, declarations, by_owner):
    """One Work row from a task and its session context; None when the row is not shown."""
    if session.get("removedFromCanvas"):
        return None
    if project and project not in (session.get("workspace"), session.get("project", row.get("project"))):
        return None
    paths = [item for item in ((declaration or {}).get("paths") or []) if isinstance(item, str)]
    shown = "ARCHIVED" if row.get("archived") else state(row)
    result = recorded_result(row, last)
    waiting = "limit reached" if row.get("capacity") == "LIMIT_REACHED" and shown == "PLANNED" else (
        row.get("outcome") if shown == "PLANNED" and row.get("outcome") in ("interrupted", "unknown") else "")
    bound = threads.get(row["id"], [])
    delegate = session.get("delegate") if isinstance(session.get("delegate"), str) else ""
    owner = (row["owner_label"] if row["id"] in live or not row["lease_expired"] else None) or delegate or None
    read_only = [item for item in session.get("readOnlyAgents") or [] if isinstance(item, str) and item]
    agents = [item for item in session.get("agents") or [] if isinstance(item, str) and item]
    label = owner or ((declaration or {}).get("agent") if declaration else None)
    if isinstance(label, str) and label and label not in agents:
        agents.insert(0, label)
    for ro_agent in read_only:
        if ro_agent not in agents:
            agents.append(ro_agent)
    agent_access = {a: ("read-only" if a in read_only else "edit") for a in agents}
    plan = list(session.get("plan") or [])
    if not plan and (declaration or owner or shown in ("WIP", "IN REVIEW", "DONE")):
        plan = [{"title": short_title(row["title"]), "status": {"WIP": "working", "IN REVIEW": "blocked", "DONE": "done"}.get(shown, "")}]
    activity = list(session.get("activity") or [])
    if not activity and (declaration or row.get("result") or owner):
        activity = [{"id": row["id"], "status": shown, "output": row.get("result") or ""}]
    if row.get("handover_route") and shown == "PLANNED":
        waiting = "Handover offered" if row["handover_route"].get("offered") else "Waiting for a successor"
    elif shown == "ARCHIVED" and (row.get("handover_route") or {}).get("stale"):
        waiting = row["handover_route"]["stale"]   # the supervisor's reason, on the card
    return ({'id': row['id'], 'title': short_title(session.get('anchorTitle') or row['title']), 'description': session.get('anchorTitle') or row['title'],
         'owner': owner, 'revision': row.get('revision') or 0,
         'status': shown, 'rowState': waiting, 'outcome': row.get('outcome') or '',
         'capacity': row.get('capacity') or '',
         'stale': shown == "stale", 'result': result, 'project': session.get('project', row.get('project') or ''), 'parent': row.get('parent_id') or '',
         'summary': _summary(row['title'], shown, result),
         'messages': [], 'fileMessages': list(session.get("fileMessages") or []), 'agentLog': [dict(entry) for entry in bound], 'steps': [],
         'reviews': list(session.get("reviews") or []), 'queuedMessages': list(session.get("queuedMessages") or []),
         **({'planMode': session['planMode']} if session.get('planMode') else {}),
         **({'control': session['control']} if isinstance(session.get('control'), dict) else {}),
         'declarations': [declaration] if declaration else [],
         'scope': session.get("scope") or (" · ".join(paths) if paths else ""),
         'rules': list(session.get("rules") or []),
         'pinnedMessages': list(session.get('pinnedMessages') or []),
         'homePinned': session.get('homePinned') is True, 'workspace': session.get('workspace') or '',
         'agents': agents, 'readOnlyAgents': read_only, 'agentAccess': agent_access,
         'folders': list(session.get("folders") or []) or paths,
         # Every agent on this piece of work, lead (first to join) first; live while its lease runs.
         'members': member_presence(row.get('members') or [], declarations, by_owner),
         'references': list(session.get("references") or []),
         'session': row.get("session_path") or ((declaration or {}).get("session") if declaration else "") or "",
         'verification': verification_summary(row.get('acceptance') or {}, _running_build()),
         'plan': plan, 'planInferred': not bool(session.get('plan')), 'handover': session.get('handover') or {}, 'sessionTitle': session.get('sessionTitle') or short_title(row['title']), 'progress': session.get("progress") or {},
         'checkpoints': list(session.get("checkpoints") or []),
         'workflow': list(session.get("workflow") or []), 'activity': activity,
         'updated_at': row['updated_at'], 'sessionPath': row.get('session_path'),
         'sessionOpen': bool(row.get('session_path') and row['session_path'] == current),
         'inProgress': shown in ("WIP", "IN REVIEW")})


def fold_declarations(history, declarations):
    """Hide superseded declare rows using only the reversible archive flag.

    One pass per owner over prebuilt indexes: Home calls this on every refresh, and a quadratic scan
    over thousands of declarations took over 20 s on a real store."""
    held = rows(history, settle=False)
    by_id = {r['id']: r for r in held}
    declared, legacy_ids = {}, {}
    for r in held:
        if r['id'].startswith('declared-') and r.get('owner'):
            declared.setdefault(r['owner'], []).append(r)
    for d in declarations:
        if d.get('session') and d.get('root') and d.get('request_id'):
            legacy_ids.setdefault(d['session'], set()).add(_declaration_task_id(d))
    for owner in {d.get('session') for d in declarations if d.get('session')}:
        canonical = _declared_id(owner)
        ids = {canonical} | legacy_ids.get(owner, set())
        candidates = [by_id[i] for i in ids if i in by_id] + [r for r in declared.get(owner, []) if r['id'] not in ids]
        if not candidates:
            continue
        keep = next((r['id'] for r in candidates if r['id'] == canonical),
                    max(candidates, key=lambda r: (not r['archived'], r['updated_at'], r['created_at'], r['id']))['id'])
        for row in candidates:
            if row['id'] != keep and not row['archived']:
                _write(history, 'UPDATE workshop_tasks SET archived=1, revision=revision+1 WHERE id=? AND archived=0', (row['id'],))


_STEP_REFRESHES = {}
_STEP_REFRESH_LOCK = threading.Lock()


def refresh_steps(path):
    """Coalesce head/read polls per canvas; concurrent requests never queue behind projection."""
    from pathlib import Path
    key = str(Path(path).absolute())
    with _STEP_REFRESH_LOCK:
        held = _STEP_REFRESHES.get(key)
        if held is None:
            if len(_STEP_REFRESHES) >= 128:
                old = next((k for k, v in _STEP_REFRESHES.items() if not v['lock'].locked()), None)
                if old is not None:
                    _STEP_REFRESHES.pop(old)
            held = _STEP_REFRESHES.setdefault(key, {'lock': threading.Lock(), 'checked': float('-inf'), 'signature': None})
    if not held['lock'].acquire(blocking=False):
        return
    try:
        if time.monotonic() - held['checked'] < 1:
            return
        _refresh_steps(path, held)
        held['checked'] = time.monotonic()
    finally:
        held['lock'].release()


def _refresh_steps(path, held):
    from .session_files import read_document, task_context
    from .agent_status import transcript_path
    from .workshop_mailbox import latest_agent_message
    from pathlib import Path

    def stamp(target):
        try:
            stat = Path(target).stat()
            return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns
        except OSError as error:
            return ('unavailable', error.errno)

    document = read_document(path, shared=True)
    step_nodes = [node for node in document['nodes'] if node.get('params', {}).get('workshop_step')]
    if not step_nodes:
        return
    from .workshop_mailbox import application_history, profile_database
    if not profile_database().is_file():
        return
    with application_history(read_only=True, existing_only=True) as history:
        # Query only this canvas's tasks, never every task in the Workshop on a request.
        tasks = {node.get('workshopTask', document['properties'].get('taskContext', {}).get('task')) for node in step_nodes}
        bound = {r['id']: r['revision'] for task in tasks if task for r in rows(history, task, settle=False)
                 if r.get('session_path') == str(path)}
        if not bound:
            return
        declarations = history._db.execute("SELECT 1 FROM sqlite_master WHERE name='workshop_declarations'").fetchone()
        inputs = []
        for node in step_nodes:
            p = node['params']
            task = node.get('workshopTask', document['properties'].get('taskContext', {}).get('task'))
            if task not in bound:
                continue
            try:
                task_context(document, task)
            except ValueError:
                continue  # its task card was removed; Undo may bring it back
            declaration = history._db.execute("SELECT record FROM workshop_declarations WHERE json_extract(record,'$.session')=? LIMIT 1",
                                               (p['session'],)).fetchone() if declarations else None
            detail = json.loads(declaration[0]) if declaration else {}
            native = transcript_path(detail.get('runtime'), detail.get('native_session_id'))
            inputs.append((node['id'], bound[task], declaration,
                           latest_agent_message(history, p['agent'] + ' [' + p['session'] + ']'),
                           str(native), stamp(native) if native else None))
        signature = (stamp(path), inputs)
        if held['signature'] == signature:
            return  # avoid canvas_documents.edit's large defensive copy when nothing changed
        for node in step_nodes:
            if node['id'] not in {item[0] for item in inputs}:
                continue
            p = node['params']
            task = node.get('workshopTask', document['properties'].get('taskContext', {}).get('task'))
            record_step(history, task, p['session'], p['agent'], node['title'], p['status'], p.get('result', ''), settle=False)
        held['signature'] = (stamp(path), inputs)


def set_status(history, task, status, revision=None):
    """The founder's board move: PLANNED frees the task, DONE closes it, whoever holds it."""
    if status == "PLANNED":
        def planned(expected):
            return ("UPDATE workshop_tasks SET status='open', owner=NULL, owner_label=NULL, "
                    "lease_until=NULL, handover_route=NULL, updated_at=?, revision=revision+1 WHERE id=? AND revision=?",
                    (_now(), task, expected))
        won = _update(history, task, revision, planned)
        if won:
            _file_state(get(history, task), 'open')
        return won
    if status == "DONE":
        def finished(expected):
            return ("UPDATE workshop_tasks SET status='done', lease_until=NULL, updated_at=?, "
                    "revision=revision+1 WHERE id=? AND revision=?",
                    (_now(), task, expected))
        won = _update(history, task, revision, finished)
        if won:
            _file_state(get(history, task), 'done')
        return won
    raise ValueError("An agent claims a task; the board sets PLANNED or DONE")


COLUMNS = ("id", "title", "status", "owner", "owner_label", "lease_until", "result",
           "created_by", "created_at", "updated_at", "session_path", "archived", "purpose", "project",
           "revision", "outcome", "write_open", "capacity", "members", "parent_id", "archive_previous", "archive_revision", "legacy_session_path", "legacy_parent_id", "acceptance", "handover_route")


def rows(history, task=None, *, include_archived=True, settle=True):
    if not history._db.execute("SELECT 1 FROM sqlite_master WHERE name='workshop_tasks'").fetchone():
        return []
    if settle:
        reap_stalled(history)
        _settle_lapsed(history)
        _ensure(history)
    # A reader can see an older schema until the next writer migrates it.
    present = {row[1] for row in history._db.execute("PRAGMA table_info(workshop_tasks)")}
    defaults = {'archived': '0', 'revision': '0', 'write_open': '0'}
    fields = ','.join(name if name in present else defaults.get(name, 'NULL') for name in COLUMNS)
    archived = 'IFNULL(archived,0)' if 'archived' in present else '0'
    now = time.time()
    # A lookup by id still finds an archived task. A list hides it unless asked.
    show = 1 if include_archived or task is not None else 0
    found = [dict(zip(COLUMNS, row)) for row in history._db.execute(
        f"SELECT {fields} FROM workshop_tasks WHERE (? IS NULL OR id=?) "
        f"AND (? OR {archived}=0) ORDER BY created_at DESC LIMIT 500", (task, task, show))]
    for row in found:
        row["acceptance"] = json.loads(row["acceptance"] or "{}")
        row["handover_route"] = json.loads(row["handover_route"] or "{}")
        row["lease_expired"] = row["status"] == "claimed" and not _lease_active(row["lease_until"], now)
        row["members"] = _member_list(row["members"], row["owner"], row["owner_label"], row["lease_until"])
    return found


def get(history, task, *, settle=True):
    """settle=False for callers that only read: settling takes three write transactions (BEGIN IMMEDIATE)."""
    return next(iter(rows(history, task, settle=settle)), None)


def bound_session_path(task, database=None):
    """The session file a task row owns, read strictly read-only: no settle, reap, create or migrate.
    A missing mailbox, table or task gives None."""
    import sqlite3
    from contextlib import closing
    from pathlib import Path
    if not isinstance(task, str) or not task:
        return None
    if database is None:
        from .workshop_mailbox import profile_database
        database = profile_database()
    path = Path(database)
    if not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workshop_tasks'").fetchone():
                return None
            row = connection.execute("SELECT session_path FROM workshop_tasks WHERE id=?", (task,)).fetchone()
    except sqlite3.Error as unreadable:  # fail closed: no binding, and nothing written
        import logging
        logging.getLogger(__name__).warning("Workshop task binding unreadable: %s", unreadable)
        return None
    return (row[0] if row else None) or None


def _current_session():
    """The file the founder has open. SessionFiles is the only owner of that choice."""
    from .session_files import SessionFiles
    try:
        return SessionFiles().current_path()
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def _node_task(node, root):
    return node.get('workshopTask') or (node.get('agentWork') or {}).get('task') or root


def _read_only_agents_of(document, held):
    found = []
    for node in document.get("nodes") or []:
        if node.get("id") == "start" and node.get("fixed"):
            raw = (node.get("params") or {}).get("read_only_agents")
            if isinstance(raw, list):
                found.extend(item for item in raw if isinstance(item, str) and item.strip())
    if isinstance(held.get("readOnlyAgents"), list):
        found.extend(item for item in held["readOnlyAgents"] if isinstance(item, str) and item.strip())
    return list(dict.fromkeys(item.strip() for item in found))


def _sync_read_only_agents(document, held, names):
    clean = list(dict.fromkeys(item.strip() for item in names if isinstance(item, str) and item.strip()))
    if clean:
        held["readOnlyAgents"] = list(clean)
    else:
        held.pop("readOnlyAgents", None)
    for node in document.get("nodes") or []:
        if node.get("id") == "start" and node.get("fixed"):
            node.setdefault("params", {})["read_only_agents"] = list(clean)


def _held_context(document, *, roots=None, task_row=None):
    props = document.get("properties") if isinstance(document.get("properties"), dict) else {}
    from .session_files import _project_of, _registered_roots, session_plan, task_context
    task = (task_row or {}).get('id')
    root = (props.get('taskContext') or {}).get('task')
    held = task_context(document, task)
    project = _project_of(props, _registered_roots() if roots is None else roots, task_row)
    nodes = [n for n in document.get("nodes") or [] if not task or _node_task(n, root) == task]
    read_only = _read_only_agents_of(document, held)
    agents = list(held["agents"]) if isinstance(held.get("agents"), list) else []
    for node in nodes:
        if node.get("type") == "thing.agent":
            name = str((node.get("params") or {}).get("agent") or ('' if node.get('fixed') else node.get("title")) or "")
            if name and name not in agents:
                agents.append(name)
    for ro_name in read_only:
        if ro_name not in agents:
            agents.append(ro_name)
    return {
        "scope": "" if held.get("scope") == document["id"] else (held.get("scope") or ""),
        "rules": held["rules"] if isinstance(held.get("rules"), list) else [],
        "pinnedMessages": list(held.get('pinnedMessages') or []),
        "workspace": project['id'],
        **({"project": project['label']} if 'project' in props or held.get('project') or held.get('workspace') else {}),
        "homePinned": (held.get('pinned') is True if task and task != root else
                       props['pinned'] if type(props.get('pinned')) is bool else held.get('homePinned') is True),
        "agents": agents,
        "readOnlyAgents": read_only,
        "agentAccess": {name: ("read-only" if name in read_only else "edit") for name in agents},
        "plan": session_plan(document, task),
        "handover": held["handover"] if isinstance(held.get("handover"), dict) else {},
        "progress": {**(held["progress"] if isinstance(held.get("progress"), dict) else {}),
                     **{n['title']: n['params']['status'] for n in nodes if n['params'].get('workshop_step') and 'status' in n['params']}},
        "workflow": [{"id": node["id"], "type": node.get("type", ""), "title": node.get("title", "")} for node in nodes],
        "parameters": [{"id": node["id"], "params": node.get("params") or {}} for node in nodes],
        "activity": [{"id": node["id"], "status": node["result"].get("status", ""), "output": node["result"].get("output"),
                      **({"error": node["result"]["error"]} if node["result"].get("error") else {})}
                     for node in nodes if isinstance(node.get("result"), dict)],
        "folders": list(held["folders"]) if isinstance(held.get("folders"), list) else [],
        "references": list(held["references"]) if isinstance(held.get("references"), list) else [],
        "delegate": held["delegate"] if isinstance(held.get("delegate"), str) else "",
        "planMode": held["planMode"] if held.get("planMode") in ("Run on its own", "Confirm each step", "Keep planning") else "",
        "reviews": [dict(item) for item in (held.get("reviews") or []) if isinstance(item, dict)],
        "queuedMessages": [dict(item) for item in (held.get("queuedMessages") or []) if isinstance(item, dict)],
        "control": dict(held["control"]) if isinstance(held.get("control"), dict) else None,
        "checkpoints": [{key: row[key] for key in ("id", "title", "at")} for row in props.get("checkpoints", [])],
    }


_TASK_ROLE = "task"


def _task_message(note):
    """A task chat line is a note marked role task. Canvas annotations are not."""
    return isinstance(note, dict) and note.get("role") == _TASK_ROLE


def _file_messages(document, task=None):
    found = []
    for index, note in enumerate(document.get("notes") or []):
        if task and note.get('workshopTask', document['properties']['taskContext']['task']) != task:
            continue
        if not _task_message(note) or not isinstance(note.get("text"), str):
            continue
        found.append({"id": note["id"] if isinstance(note.get("id"), str) and note["id"] else "note-%d" % index,
                      "role": _TASK_ROLE,
                      "who": note["who"] if isinstance(note.get("who"), str) and note["who"] else "Agent",
                      "text": note["text"]})
    return found


def _view(task, path, document):
    return {"id": document["id"], "path": path, "taskId": task, "messages": _file_messages(document, task), **_held_context(document, task_row={'id':task})}


def _stamp(path, task, document):
    """Record which task this file belongs to. Scope, rules, agents, plan and progress already in it stay."""
    from .session_files import write_document
    props = dict(document.get("properties") or {})
    held = dict(props.get("taskContext") or {})
    held["task"] = task
    held.setdefault("scope", "")
    props["taskContext"] = held
    document["properties"] = props
    write_document(path, document)
    return document


def _show(task, path, document, *, select=True):
    """Remember the file. Only an explicit open moves the canvas the founder has selected."""
    from .session_files import SessionFiles
    view = _view(task, str(path), document)
    files = SessionFiles()
    files.remember(path, document)
    if select:
        files._current(document["id"], path)
    return view


def _bind_session(history, task, revision, target):
    def statement(expected, target=target):
        return ("UPDATE workshop_tasks SET session_path=?, updated_at=?, revision=revision+1 "
                "WHERE id=? AND revision=? AND session_path IS NULL",
                (target, _now(), task, expected))
    if not _update(history, task, revision, statement):
        raise ValueError("Task already has a session file")


def session_filename(task):
    """Legacy task ids may contain characters Windows cannot use in a filename."""
    safe = re.fullmatch(r'[A-Za-z0-9_-]{1,128}', task) and not re.fullmatch(r'CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]', task, re.I)
    return (task if safe else 'task-' + sha256(task.encode()).hexdigest()) + '.archhub'


def _start_session(task, title, zoom=1, *, purpose='', generation='', agent='', workspace='', fork=None):
    from . import canvas_documents
    from .session_files import document_path, sessions_directory
    directory = sessions_directory()
    identity = 'task-' + sha256((task + ('\0' + purpose + '\0' + generation if purpose else '')).encode()).hexdigest()
    path = directory / session_filename(identity if purpose else task)
    if fork is None and not path.exists():
        path = document_path(directory, {'id': identity, 'title': title})
    creating = not path.exists()
    def start(document):
        context = document.setdefault('properties', {}).setdefault('taskContext', {})
        if context.get('task', task) != task:
            raise ValueError('Session file belongs to another task')
        context['task'] = task
        if creating:
            document['id'] = identity
        if not document['nodes']:
            document['viewport']['zoom'] = zoom
            context.update(workspace=workspace, agents=[agent] if agent else [])
            fixed = [('start', 'thing.session', 'Session', {'value': title, 'workspace': workspace}, 80, 80),
                     ('fixed-agent', 'thing.agent', agent or 'No agent yet', {'agent': agent, 'reference': True}, -220, 40),
                     ('fixed-you', 'thing.you', 'You', {}, -220, 215),
                     ('fixed-workshop', 'thing.workshop', 'Workshop', {'thread': task}, -220, 395)]
            for node_id, kind, label, params, x, y in fixed:
                ports = {'source': [{'id': 'value' if node_id == 'start' else 'agent' if kind == 'thing.agent' else 'profile' if kind == 'thing.you' else 'rules',
                                     'type': 'string' if node_id in ('start', 'fixed-agent') else 'list' if kind == 'thing.workshop' else 'any'}],
                         'target': [{'id': 'value', 'type': 'any'}, {'id': 'agent', 'type': 'string'}, {'id': 'profile', 'type': 'any'}, {'id': 'rules', 'type': 'list'}] if node_id == 'start' else []}
                node = {'id': node_id, 'type': kind, 'title': label, 'fixed': True,
                        'params': params, 'ports': ports, 'position': {'x': x, 'y': y}}
                if node_id == 'start':  # its Parameters, Tools and Context panels (canvas_documents.SESSION_PARAMS)
                    node['params'] = {**params, **canvas_documents.session_param_values()}
                    node['paramDefs'] = canvas_documents.session_param_defs()
                    ports['source'] += [{'id': port['id'], 'type': port['type']}
                                        for port in canvas_documents.THING_ENGINES['thing.session']['out'][4:]]
                document['nodes'].append(node)
            for node_id, socket in [('fixed-agent', 'agent'), ('fixed-you', 'profile'), ('fixed-workshop', 'rules')]:
                document['wires'].append({'id': 'fixed-' + socket, 'from': {'node': node_id, 'socket': socket},
                                          'to': {'node': 'start', 'socket': socket}})
            if fork is not None:
                document['nodes'].extend(fork['nodes'])
                document['wires'].extend(fork['wires'])
                document['groups'].extend(fork['groups'])
        return []
    canvas_documents.edit(path, 'Workshop', 'create task workflow', start,
                          create_title=title, solve_changed=False)
    return str(path)


def backfill_sessions(history):
    """Prepare files without a mailbox write lock, then bind all missing rows atomically."""
    _ensure(history)
    retire_declared_sessions(history)
    missing = history._db.execute(
        "SELECT id,title,purpose,created_at FROM workshop_tasks WHERE (session_path IS NULL OR trim(session_path)='') "
        "AND IFNULL(archived,0)=0"
    ).fetchall()
    prepared = [(task, _start_session(task, title, purpose=purpose or '', generation=created)) for task, title, purpose, created in missing]
    if not prepared:
        return 0
    changed = 0
    with history._transaction(write=True):
        for task, path in prepared:
            changed += history._db.execute(
                "UPDATE workshop_tasks SET session_path=?, revision=revision+1 WHERE id=? "
                "AND (session_path IS NULL OR trim(session_path)='')", (path, task)).rowcount
    return changed


def relocate_sessions(state_dir, moved):
    """Relocate bindings in one owner transaction, preserving task and document identity."""
    from pathlib import Path
    from .workshop_mailbox import application_history
    database = Path(state_dir) / 'workshop/messages.sqlite3'
    if not database.exists():
        return
    with application_history(database=database) as history, history._transaction(write=True):
        if not history._db.execute("SELECT 1 FROM sqlite_master WHERE name='workshop_tasks'").fetchone():
            return
        _ensure(history)
        for old, new in moved:
            history._db.execute("UPDATE workshop_tasks SET session_path=?, updated_at=?, revision=revision+1 "
                                "WHERE session_path=?", (str(new), _now(), str(old)))


def open_session(history, task, path=None, *, select=True, zoom=1):
    """Open this task's own .archhub file. A first path binds it; a later open reads that same file."""
    from .session_files import local_path, read_document, sessions_directory
    sessions_directory()
    row = get(history, task)
    if row is None:
        raise ValueError("No such Workshop task")
    bound = row.get("session_path")
    if bound:
        document = read_document(bound)
        if (row.get('legacy_session_path') and not any(n['id'] == task for n in document['nodes'])
                and _legacy_undo(document, task)):
            return move_legacy_child(history, task, restore=True, select=select)
        return _show(task, bound, document, select=select)
    if path is not None:
        target = str(local_path(path))
        holder = history._db.execute("SELECT id FROM workshop_tasks WHERE session_path=? AND id!=?", (target, task)).fetchone()
        if holder:
            raise ValueError("Session file belongs to another task")
        document = read_document(target)
        document = _stamp(target, task, document)
        _bind_session(history, task, row.get("revision"), target)
        return _show(task, target, document, select=select)
    target = _start_session(task, row['title'], zoom, purpose=row.get('purpose') or '', generation=row['created_at'])
    document = read_document(target)
    _bind_session(history, task, row.get("revision"), target)
    return _show(task, target, document, select=select)


def _legacy_undo(document, task):
    for entry in reversed(document['properties'].get('history', [])):
        nodes = entry.get('undo', {}).get('nodes', {})
        if task in nodes:
            previous = nodes[task] or {}
            return entry['op'] == 'undo' and previous.get('taskContext', {}).get('legacyDigest')
    return None


def move_legacy_child(history, task, canvas=None, *, as_subtask=False, restore=False, select=False):
    """Explicit, single-task migration. The original file is the reversal source."""
    from pathlib import Path
    from . import canvas_documents
    from .session_files import read_document, task_context
    with history._transaction(write=True):
        row = get(history, task)
        if not row or row['archived'] or type(as_subtask) is not bool:
            raise ValueError('Choose an active saved task.')
        target_id = canvas or row['parent_id']
        destination_row = get(history, target_id) if target_id else None
        if not restore:
            if not destination_row or destination_row['archived'] or target_id == task:
                raise ValueError('Choose another active destination task.')
            if (row['project'] or '') != (destination_row['project'] or ''):
                raise ValueError('Choose a canvas in this project.')
            if history._db.execute('SELECT 1 FROM workshop_tasks WHERE parent_id=? LIMIT 1', (task,)).fetchone():
                raise ValueError('Move the child tasks first.')
        parent_id = (target_id if as_subtask or canvas is None else None) if not restore else row['legacy_parent_id']
        old = row['legacy_session_path']
        current = row['session_path']
        target = current if restore else destination_row['session_path']
        if not current or not target:
            raise ValueError('Both tasks need saved files.')
        if not restore and old and current == target:
            if row['parent_id'] != parent_id:
                raise ValueError('This task is already on that canvas with a different parent.')
            task_context(read_document(target), task)
            return _show(task, target, read_document(target), select=select)
        if old and not restore:
            raise ValueError('Undo the current move first.')
        if restore and not old:
            raise ValueError('This child has no migration to reverse.')
        source = old if restore else current
        if Path(source).resolve() == Path(target).resolve() or Path(source).resolve().parent != Path(target).resolve().parent:
            raise ValueError('Choose separate task files in the same folder.')
        if history._db.execute('SELECT 1 FROM workshop_tasks WHERE session_path=? AND id!=?', (source, task)).fetchone():
            raise ValueError('The child file already has another task.')
        op = 'join legacy child ' + task
        with canvas_documents.locked(source):
            child = read_document(source)
            context = child['properties'].get('taskContext', {})
            if context.get('task') != task or context.get('anchor'):
                raise ValueError('Expected a standalone child canvas.')
            digest = sha256(Path(source).read_bytes()).hexdigest()
            def join(doc):
                from .session_files import _project_of, _registered_roots
                roots = _registered_roots()
                if _project_of(child['properties'], roots, row) != _project_of(doc['properties'], roots, destination_row):
                    raise ValueError('Choose a canvas in this project.')
                task_context(doc, target_id)
                anchor = next((n for n in doc['nodes'] if n['id'] == task), None)
                if anchor:
                    previous = anchor.get('taskContext', {})
                    if previous.get('legacyDigest') == digest and previous.get('parent') == parent_id:
                        return []  # retry after the file write but before the mailbox commit
                    raise ValueError('A different node already uses this child id.')
                nodes = [n for n in child['nodes'] if not n.get('fixed')]
                fixed = {n['id'] for n in child['nodes'] if n.get('fixed')}
                fixed_wires = {'fixed-agent', 'fixed-profile', 'fixed-rules'}
                wires = [w for w in child['wires'] if w['id'] not in fixed_wires]
                if any(w[end]['node'] in fixed for w in wires for end in ('from','to')):
                    raise ValueError('The child has custom wiring to its session controls.')
                if any(n.get('workshopTask', task) != task for n in nodes):
                    raise ValueError('The child contains work owned by another task.')
                if any(n['type'].startswith('trigger.') or n.get('taskContext') for n in nodes):
                    raise ValueError('The child contains a trigger or nested task.')
                for key, items in [('nodes',nodes), ('wires',wires), ('groups',child['groups']), ('notes',child['notes'])]:
                    taken = {item['id'] for item in doc[key] if item.get('id')}
                    if any(item.get('id') in taken or item.get('id') == task for item in items):
                        raise ValueError('Canvas identifiers overlap. Both files were preserved.')
                doc['nodes'].append({'id':task, 'type':'param.value', 'title':row['title'],
                    'workshopTask':task, 'params':{'type':'text', 'value':row['title']},
                    'position':canvas_documents.free_spot(doc,480,80),
                    'taskContext':{**context, 'parent':parent_id, 'legacyDigest':digest}})
                doc['nodes'].extend({**n, 'workshopTask':task} for n in nodes)
                doc['wires'].extend(wires)
                doc['groups'].extend(child['groups'])
                for index,note in enumerate(child['notes']):
                    if _task_message(note) and note.get('workshopTask', task) != task:
                        raise ValueError('The child contains another task’s messages.')
                    if _task_message(note):
                        identity = note.get('id') or ('note-%d' % index)
                        if not note.get('id') and any(n.get('id') == identity for n in doc['notes']):
                            raise ValueError('A message identifier is already in use on this canvas.')
                        note = {**note, 'id':identity, 'workshopTask':task}
                    doc['notes'].append(note)
                return wire_task_nodes(doc)
            if restore:
                doc = read_document(target)
                anchor = next((n for n in doc['nodes'] if n['id'] == task), None)
                if anchor:
                    if anchor.get('taskContext', {}).get('legacyDigest') != digest:
                        raise ValueError('The original child changed. Both versions were preserved.')
                    canvas_documents.undo_last(target, 'Workshop', expected_op=op)
                elif _legacy_undo(doc, task) != digest:
                    raise ValueError('Missing migration history. Both files were preserved.')
            else:
                canvas_documents.edit(target, 'Workshop', op, join, solve_changed=False)
            destination = source if restore else target
            if not _write(history, 'UPDATE workshop_tasks SET session_path=?,legacy_session_path=?,parent_id=?,legacy_parent_id=?,revision=revision+1,updated_at=? WHERE id=? AND revision=?',
                   (destination, None if restore else source, parent_id, None if restore else row['parent_id'], _now(), task, row['revision'])):
                raise ValueError('The task changed. Retry its migration.')
    return _show(task, destination, read_document(destination), select=select)




def checkpoint_session(history, task, identity=None, label=None):
    """Checkpoint the task's existing session through the document owner."""
    from .session_files import checkpoint, restore_checkpoint
    view = open_session(history, task, select=False)
    if identity is None:
        return checkpoint(view["path"], label)
    document = restore_checkpoint(view["path"], identity)
    return _show(task, view["path"], document, select=False)


def pin_message(history, task, message, pinned):
    """Pin a reference to an existing task message, without copying its content."""
    from . import canvas_documents
    from .session_files import read_document
    if type(pinned) is not bool or type(message) is not str:
        raise ValueError('Choose a task message and pin state.')
    row = get(history, task)
    if not row:
        raise ValueError('No such Workshop task')
    path = row['session_path']
    bound = {item['id'] for item in _bound_messages(history, task)}
    def change(document):
        if message not in bound | {item['id'] for item in _file_messages(document, task)}:
            raise ValueError('That message does not belong to this task.')
        from .session_files import task_context
        context = task_context(document, task)
        held = [identity for identity in context.get('pinnedMessages', []) if identity != message]
        if pinned:
            if len(held) >= 80:
                raise ValueError('Pin at most 80 task messages.')
            held.append(message)
        context['pinnedMessages'] = held
        return []
    canvas_documents.edit(path, 'You', 'pin task message' if pinned else 'unpin task message', change, solve_changed=False)
    return _show(task, path, read_document(path), select=False)


_PLAN_MODES = ("Run on its own", "Confirm each step", "Keep planning")


def _ensure_task_file(history, task):
    row = get(history, str(task))
    if row is None:
        raise ValueError("No such Workshop task")
    if not row.get("session_path"):
        open_session(history, str(task), select=False)
        row = get(history, str(task))
    return row


def _agent_label(name):
    from .agent_runtime_registry import AGENT_APPS
    key = {"claude-code": "claude", "gemini-cli": "gemini"}.get(name, name)
    return dict(AGENT_APPS).get(key, name)


def reassign_task(history, task, agent=''):
    """Reopen a stopped or stale task for continuation in its same session, notifying the chosen agent."""
    from . import canvas_documents
    from .session_files import task_context
    from .workshop_live import FOUNDER
    from .workshop_mailbox import _send, record_activity
    task = _short_text(str(task), "id", 120)
    successor = _short_text(agent, "agent", 120) if isinstance(agent, str) and agent.strip() else ""
    label = _agent_label(successor) if successor else ""
    row = _ensure_task_file(history, task)
    previous_owner = row.get("owner") or ""
    members = [{**m, "lease_until": None, "left": True} for m in (row.get("members") or [])]

    def statement(expected):
        return (
            "UPDATE workshop_tasks SET archived=0, archive_previous=NULL, archive_revision=NULL, "
            "status='open', owner=NULL, owner_label=NULL, lease_until=NULL, write_open=0, "
            "outcome=NULL, capacity=NULL, handover_route=NULL, members=?, updated_at=?, revision=revision+1 "
            "WHERE id=? AND revision=?",
            (json.dumps(members), _now(), task, expected),
        )

    with history._transaction(write=True):
        if not _update(history, task, row["revision"], statement):
            raise ValueError("The task changed. Refresh Workshop and retry.")
        record_activity(history, "You", "reassign", task, previous_owner=previous_owner, successor=label or successor)
    updated = get(history, task)
    _file_state(updated, "open")
    path = updated.get("session_path")
    dispatch_to = [label or "BABOOM"]
    if path:
        def assign_successor(document):
            held = task_context(document, task)
            if successor:
                held["delegate"] = successor
                existing = [a for a in (held.get("agents") or []) if a not in (successor, label)]
                held["agents"] = [label, *existing]
                ro = [a for a in _read_only_agents_of(document, held) if a not in (successor, label)]
                _sync_read_only_agents(document, held, ro)
                handover_note = dict(held.get("handover") or {})
                handover_note["successor"] = label
                held["handover"] = handover_note
                for node in document["nodes"]:
                    if node.get("id") == "fixed-agent" and node.get("fixed"):
                        node["title"] = label
                        node.setdefault("params", {})["agent"] = label
            elif held.get("agents"):
                dispatch_to[0] = held["agents"][0]
            return []
        canvas_documents.edit(path, "You", "reassign task", assign_successor, solve_changed=False)
    _send(history, {"to": str(dispatch_to[0]),
                    "text": "Continue task %s (%s) in its existing session." % (task, updated["title"])},
          {"sender": FOUNDER, "sender_key": "app:founder", "sender_label": FOUNDER},
          queued=(task,))
    with _THREADS_LOCK:
        _THREADS.clear()
    return get(history, task)


def set_task_delegate(history, task, agent):
    """Assign the task's delegate in its existing session file and notify that agent to continue it."""
    from . import canvas_documents
    from .session_files import task_context
    from .workshop_live import FOUNDER
    from .workshop_mailbox import _send
    task = _short_text(str(task), "id", 120)
    chosen = _short_text(agent, "delegate", 120)
    label = _agent_label(chosen)
    row = _ensure_task_file(history, task)
    path = row["session_path"]

    def change(document):
        held = task_context(document, task)
        held["delegate"] = chosen
        existing = [item for item in (held.get("agents") or []) if item not in (chosen, label)]
        held["agents"] = [label, *existing]
        ro = [item for item in _read_only_agents_of(document, held) if item not in (chosen, label)]
        _sync_read_only_agents(document, held, ro)
        for node in document["nodes"]:
            if node.get("id") == "fixed-agent" and node.get("fixed"):
                node["title"] = label
                node.setdefault("params", {})["agent"] = label
        return []

    canvas_documents.edit(path, "You", "set task delegate", change, solve_changed=False)
    with history._transaction(write=True):
        _write(history,
               "UPDATE workshop_tasks SET archived=0, status=CASE WHEN status='done' THEN 'open' ELSE status END, "
               "outcome=CASE WHEN outcome IN ('interrupted','unknown') THEN NULL ELSE outcome END, "
               "updated_at=?, revision=revision+1 WHERE id=?",
               (_now(), task))
    _send(history, {"to": str(label),
                    "text": "Assigned to continue task %s (%s) in its existing session." % (task, row["title"])},
          {"sender": FOUNDER, "sender_key": "app:founder", "sender_label": FOUNDER},
          queued=(task,))
    with _THREADS_LOCK:
        _THREADS.clear()
    return get(history, task)


def set_task_agent_access(history, task, agent, access="edit"):
    """Grant or revoke edit vs read-only access for an agent in the task's own .archhub session file."""
    from . import canvas_documents
    from .session_files import task_context
    task = _short_text(str(task), "id", 120)
    chosen = _short_text(agent, "agent", 120)
    label = _agent_label(chosen)
    if access in ("edit", "write", True):
        mode = "edit"
    elif access in ("read-only", "readonly", "read"):
        mode = "read-only"
    elif access in ("remove", "revoke", "none", False):
        mode = "remove"
    else:
        raise ValueError("Choose edit, read-only or remove for agent access.")
    row = _ensure_task_file(history, task)
    path = row["session_path"]

    def change(document):
        held = task_context(document, task)
        current_agents = [item for item in (held.get("agents") or []) if isinstance(item, str) and item]
        current_ro = _read_only_agents_of(document, held)
        filtered_agents = [item for item in current_agents if item not in (chosen, label)]
        filtered_ro = [item for item in current_ro if item not in (chosen, label)]
        if mode == "edit":
            held["agents"] = [*filtered_agents, label] if filtered_agents else [label]
            _sync_read_only_agents(document, held, filtered_ro)
        elif mode == "read-only":
            held["agents"] = [*filtered_agents, label] if filtered_agents else [label]
            _sync_read_only_agents(document, held, [*filtered_ro, label])
            if held.get("delegate") in (chosen, label):
                held.pop("delegate", None)
        else:
            held["agents"] = filtered_agents
            _sync_read_only_agents(document, held, filtered_ro)
            if held.get("delegate") in (chosen, label):
                held.pop("delegate", None)
            next_edit = next((a for a in filtered_agents if a not in filtered_ro), "")
            for node in document["nodes"]:
                if node.get("id") == "fixed-agent" and node.get("fixed"):
                    if (node.get("params") or {}).get("agent") in (chosen, label):
                        node["title"] = next_edit or "No agent yet"
                        node.setdefault("params", {})["agent"] = next_edit
        return []

    canvas_documents.edit(path, "You", "set task agent access", change, solve_changed=False)
    with history._transaction(write=True):
        _write(history, "UPDATE workshop_tasks SET updated_at=?, revision=revision+1 WHERE id=?", (_now(), task))
    return get(history, task)


def queue_task_message(history, task, text):
    """Queue a message on the task's session file for explicit send or withdrawal."""
    from . import canvas_documents
    task = _short_text(str(task), "id", 120)
    body = _short_text(text, "queued message", 4000)
    row = _ensure_task_file(history, task)
    path = row["session_path"]
    entry = {"id": "qmsg-" + uuid4().hex[:12], "text": body, "state": "queued", "at": _now()}

    def change(document):
        from .session_files import task_context
        held = task_context(document, task)
        queued = [dict(item) for item in (held.get("queuedMessages") or []) if isinstance(item, dict)]
        if len(queued) >= 40:
            raise ValueError("Send or withdraw queued messages before adding more.")
        queued.append(entry)
        held["queuedMessages"] = queued
        return []

    canvas_documents.edit(path, "You", "queue task message", change, solve_changed=False)
    return entry


def settle_queued_message(history, task, message_id, send_now):
    """Send a queued task message into the Workshop room bound to this task, or withdraw it."""
    from . import canvas_documents
    from .workshop_live import FOUNDER
    from .workshop_mailbox import _send
    task = _short_text(str(task), "id", 120)
    msg_id = _short_text(message_id, "queued message id", 120)
    if type(send_now) is not bool:
        raise ValueError("Choose whether to send or withdraw the queued message.")
    row = _ensure_task_file(history, task)
    path = row["session_path"]
    found_text = []

    def inspect_or_withdraw(document):
        from .session_files import task_context
        held = task_context(document, task)
        queued = [dict(item) for item in (held.get("queuedMessages") or []) if isinstance(item, dict)]
        match = next((item for item in queued if item.get("id") == msg_id), None)
        if match is None:
            raise ValueError("No such queued message on this task.")
        if not send_now:
            held["queuedMessages"] = [item for item in queued if item.get("id") != msg_id]
        else:
            found_text.append((match["text"], (held.get("agents") or [None])[0] or row.get("owner_label") or "*"))
        return []

    canvas_documents.edit(path, "You", "settle queued message", inspect_or_withdraw, solve_changed=False)
    if not send_now:
        return {"ok": True, "id": msg_id, "withdrawn": True}
    text, target = found_text[0]
    sent = _send(history, {"to": str(target), "text": text},
                 {"sender": FOUNDER, "sender_key": "app:founder", "sender_label": FOUNDER},
                 queued=(task,))

    def mark_sent(document):
        from .session_files import task_context
        held = task_context(document, task)
        held["queuedMessages"] = [
            {**item, "state": "sent", "messageId": sent["message_id"], "delivery": {"state": "started"}}
            if item.get("id") == msg_id else item
            for item in (held.get("queuedMessages") or []) if isinstance(item, dict)
        ]
        return []

    canvas_documents.edit(path, "You", "deliver queued message", mark_sent, solve_changed=False)
    with _THREADS_LOCK:
        _THREADS.clear()
    return {"ok": True, "id": msg_id, "message_id": sent["message_id"], "state": "sent"}


def steer_task(history, task, instruction):
    """Send a steering instruction or Pause/Continue control note to the task's Workshop thread."""
    from . import canvas_documents
    from .workshop_live import FOUNDER
    from .workshop_mailbox import _send
    task = _short_text(str(task), "id", 120)
    text = _short_text(instruction, "steer instruction", 2000)
    row = _ensure_task_file(history, task)
    path = row["session_path"]
    target = row.get("owner_label") or "*"
    control = {"request": text, "state": "requested", "at": _now()} if text in ("Pause", "Continue") else None

    def change(document):
        from .session_files import task_context
        held = task_context(document, task)
        nonlocal target
        if target == "*" and held.get("agents"):
            target = held["agents"][0]
        if control is not None:
            held["control"] = control
        return []

    canvas_documents.edit(path, "You", "steer task", change, solve_changed=False)
    sent = _send(history, {"to": str(target), "text": text},
                 {"sender": FOUNDER, "sender_key": "app:founder", "sender_label": FOUNDER},
                 queued=(task,))
    with _THREADS_LOCK:
        _THREADS.clear()
    return {"ok": True, "task": task, "message_id": sent["message_id"], **({"control": control} if control else {})}


def set_task_plan_mode(history, task, mode):
    from . import canvas_documents
    task = _short_text(str(task), "id", 120)
    if mode not in _PLAN_MODES:
        raise ValueError("Choose Run on its own, Confirm each step or Keep planning.")
    row = _ensure_task_file(history, task)

    def change(document):
        from .session_files import task_context
        task_context(document, task)["planMode"] = mode
        return []

    canvas_documents.edit(row["session_path"], "You", "set task plan mode", change, solve_changed=False)
    return {"ok": True, "task": task, "planMode": mode}


def add_task_review(history, task, scope, comment):
    from . import canvas_documents
    task = _short_text(str(task), "id", 120)
    clean_scope = _short_text(scope, "review scope", 80)
    clean_comment = _short_text(comment, "review comment", 2000)
    row = _ensure_task_file(history, task)
    entry = {"scope": clean_scope, "comment": clean_comment, "resolved": False, "at": _now()}

    def change(document):
        from .session_files import task_context
        held = task_context(document, task)
        reviews = [dict(item) for item in (held.get("reviews") or []) if isinstance(item, dict)]
        if len(reviews) >= 80:
            raise ValueError("Resolve or archive older review findings first.")
        reviews.append(entry)
        held["reviews"] = reviews
        return []

    canvas_documents.edit(row["session_path"], "You", "add task review", change, solve_changed=False)
    return entry


def resolve_task_review(history, task, index, resolved):
    from . import canvas_documents
    task = _short_text(str(task), "id", 120)
    if type(index) is not int or index < 0 or type(resolved) is not bool:
        raise ValueError("Choose an existing review finding and resolved state.")
    row = _ensure_task_file(history, task)

    def change(document):
        from .session_files import task_context
        held = task_context(document, task)
        reviews = [dict(item) for item in (held.get("reviews") or []) if isinstance(item, dict)]
        if index >= len(reviews):
            raise ValueError("No such review finding on this task.")
        reviews[index]["resolved"] = resolved
        held["reviews"] = reviews
        return []

    canvas_documents.edit(row["session_path"], "You", "resolve task review", change, solve_changed=False)
    return {"ok": True, "task": task, "index": index, "resolved": resolved}


def duplicate_home_task(history, task, path, files):
    from pathlib import Path
    from . import canvas_documents
    from .agent_work import redact
    from .session_files import (_project_of, _registered_roots, file_parameters, local_path,
                                read_document, resolve_file_parameter, resolve_sample_input)

    row = None
    if task:
        row = get(history, task)
        if not row or not row.get('session_path'):
            raise ValueError('This task has no saved session.')
        bound = local_path(row['session_path'])
        if path and local_path(path) != bound:
            raise ValueError('The selected task file changed. Open Home again.')
        path = bound
    else:
        path = local_path(path)
        if path.parent != Path(files.directory).resolve() and path not in {Path(r['path']).resolve() for r in files.recent()}:
            raise ValueError('Choose a saved Home session.')
    source = read_document(path)
    root_task = (source['properties'].get('taskContext') or {}).get('task')
    fixed = {'start', 'fixed-agent', 'fixed-workshop', 'fixed-you'}
    steps = {n['id']: n for n in source['nodes'] if n['id'] not in fixed and not n.get('fixed')
             and (not task or _node_task(n, root_task) == task) and n.get('workshopTask') != n['id']
             and n['type'] != 'thing.session' and not n['type'].startswith('trigger.')}
    if not steps:
        raise ValueError('It has no steps to copy yet.')
    first = next(iter(steps))
    successors = {key: list(n.get('children', [])) + list(n.get('frameMembers', [])) for key, n in steps.items()}
    for wire in source['wires']:
        if wire['from']['node'] in steps:
            successors[wire['from']['node']].append(wire['to']['node'])
    selected, pending = set(), [first]
    while pending:
        key = pending.pop()
        if key in steps and key not in selected:
            selected.add(key)
            pending.extend(successors[key])

    # File-local node and socket ids preserve group aliases, typed wires and parameters.
    # New task ownership, fixed nodes, execution results and authority come from the destination.
    fields = ('id', 'type', 'item', 'title', 'params', 'paramDefs', 'ports', 'position', 'children',
              'frameMembers', 'parent', 'budget', 'loop', 'frozen', 'bypassed', 'approvalRequired',
              'collapsed', 'parameterPresentation', 'portVisibility')
    authority = {'authorization','credentialref','apikey','permissions','permission','grants','grant',
                 'approved','approvalid','lease','leaseuntil','claims','capabilityhandle',
                 'read_only_agents','native_session_id'}
    authority_keys = {k.replace('_', '') for k in authority}
    nodes = []
    for key, original in steps.items():
        if key not in selected:
            continue
        node = redact({k: original[k] for k in fields if k in original})
        # Only parameter bindings confer execution authority. Nested records are user data.
        node['params'] = {k:v for k,v in node['params'].items()
                          if k.casefold().replace('-', '').replace('_', '') not in authority_keys}
        for name in file_parameters(node):
            if name in node['params'] and not resolve_sample_input(node['params'][name]):
                node['params'][name] = resolve_file_parameter(node['params'][name], str(path))
        if 'paramDefs' in node:
            node['paramDefs'] = [p for p in node['paramDefs'] if p.get('id') in node['params']]
        if node.get('parent') not in selected:
            node.pop('parent', None)
        for field in ('children', 'frameMembers'):
            if field in node:
                node[field] = [child for child in node[field] if child in selected]
        if not canvas_documents.is_pure(node['type'], node['params']):
            node.update(frozen=True, approvalRequired=True)
        nodes.append(node)
    wires = [redact({k:v for k,v in w.items() if k in ('id','from','to','rule','enabled','label','color','style','matching','order','missing','units','conversion','route')})
             for w in source['wires'] if w['to']['node'] in selected and (w['from']['node'] in selected
             or (w['from']['node'] == 'start' and w['to']['node'] == first and task))]
    # Join a detached entry step to the fresh Start only through a declared compatible input.
    from .node_params import compatible
    entry = steps[first]
    targets = entry.get('ports', {}).get('target', [])
    if targets and not any(w['to']['node'] == first for w in wires):
        port = targets[0]
        if compatible('string', port.get('type', 'any'), port['id']):
            wires.append({'id':uuid4().hex, 'from':{'node':'start','socket':'value'},
                          'to':{'node':first,'socket':port['id']}})
    groups = [{'id':g['id'], 'nodes':[key for key in g['nodes'] if key in selected]}
              for g in source['groups'] if g['id'] in selected]
    title = (row['title'] if task else source['title'])[:1993] + ' (fork)'
    project = _project_of(source.get('properties') or {}, _registered_roots(), row)
    created = create(history, title, 'founder', workspace=project['id'],
                     fork={'nodes':nodes, 'wires':wires, 'groups':groups, 'project':project['label']})
    return {'ok':True, 'taskId':created['id'], 'path':created['session_path']}


def create_session(history, title, creator="founder", *, select=True, zoom=1, agent='', workspace='', parent='', canvas_task='', piece=''):
    """A new task and the .archhub file that holds its session; parent makes it a subtask of that task."""
    if type(agent) is not str or len(agent) > 80 or '\0' in agent:
        raise ValueError('Choose a task agent.')
    if type(workspace) is not str or len(workspace) > 128:
        raise ValueError('Choose a registered task workspace.')
    if workspace:
        from .settings_owner import SettingsOwner
        SettingsOwner(None)._workspace(workspace)
    row = create(history, title, creator, agent=agent, workspace=workspace, zoom=zoom, parent=parent, canvas_task=canvas_task, piece=piece)
    return open_session(history, row["id"], select=select, zoom=zoom)


_SESSION_FIELDS = {"materializePlan", "scope", "rules", "agents", "readOnlyAgents", "delegate", "plan", "handover", "progress", "nodes", "parameters", "messages", "folders", "references", "homePinned", "project"}
_HANDOVER = ("done", "next", "results", "summary", "next_step", "files_touched", "blocker", "resume_prompt", "successor", "updated_at")
# A drive-letter or UNC path; inner folders may hold spaces, the last part ends at a space.
_ABSOLUTE = re.compile(
    r"(?:\b[A-Za-z]:|\\\\[^\\/\s\"'<>|*?:]+)(?:\\[^\\/\n\"'<>|*?:]+)*\\(?:[^\\/\s\"'<>|*?:,](?:(?!\.[A-Za-z0-9]{1,8}\s|[.;)!?]\s)[^\\/\n\"'<>|*?:,])*(?=[.,;)!?](?:\s|$)|[/\\\n]|$)|[^\\/\s\"'<>|*?:]+)"   # C:\a b\c.txt, \\server\share, C:\John Smith
    r"|\b[A-Za-z]:(?:/(?:(?!\.[A-Za-z0-9]{1,8}\s|[.;)!?]\s)[^\\/\n\"'<>|*?:])+)*/(?:[^\\/\s\"'<>|*?:,](?:(?!\.[A-Za-z0-9]{1,8}\s|[.;)!?]\s)[^\\/\n\"'<>|*?:,])*(?=[.,;)!?](?:\s|$)|[/\\\n]|$)|[^\\/\s\"'<>|*?:]+)"      # C:/John Smith/b.txt
    r"|(?<![\w/.~-])/[A-Za-z](?:/(?:(?!\.[A-Za-z0-9]{1,8}\s|[.;)!?]\s)[^/\n\"'<>|*?:])+)*/(?:[^/\s\"'<>|*?:,](?:(?!\.[A-Za-z0-9]{1,8}\s|[.;)!?]\s)[^/\n\"'<>|*?:,])*(?=[.,;)!?](?:\s|$)|[/\n]|$)|[^/\s\"'<>|*?:]+)")   # /c/Users/John Smith/a.txt


def _clean_note(history, row, text):
    """A handover note is shared with any agent: every absolute path becomes relative to the project root
    or is dropped, and environment values and secret-shaped text are removed."""
    import os
    from pathlib import PureWindowsPath
    from .agent_work import redact
    roots = []
    if row.get("project"):
        from .workspace_roots_catalogue import read_registered_roots
        registered, _ = read_registered_roots()
        roots = [PureWindowsPath(item["path"]) for item in registered.values()
                 if (item.get("label") or item.get("root_id")) == row["project"] and item.get("path")]

    def place(match):
        whole = match.group(0)
        path = whole.rstrip(".,;:)")
        found = PureWindowsPath(path[1].upper() + ":" + path[2:]) if path.startswith("/") else PureWindowsPath(path)
        root = next((base for base in roots if found.is_relative_to(base)), None)
        return (found.relative_to(root).as_posix() if root else "[path removed]") + whole[len(path):]
    text = _ABSOLUTE.sub(place, text)
    for value in os.environ.values():
        if len(value) >= 12 and value in text:
            text = text.replace(value, "[removed]")
    return redact(text)


_NODE_TYPES = {"note", "thing.agent"}
_SECRET_NAME = re.compile(r"(^|_)(password|secret|token|api_key|private_key|credential)(_|$)", re.I)


def _short_text(value, label, limit):
    if type(value) is not str or not value.strip() or "\0" in value or len(value) > limit:
        raise ValueError("Invalid task " + label)
    return value.strip()


def _plain(value, depth=0):
    if depth > 4:
        raise ValueError("Task value is too deep")
    if value is None or type(value) is bool or type(value) is str:
        if type(value) is str and (len(value) > 4000 or "\0" in value):
            raise ValueError("Task text is too long")
        return value
    if type(value) is int:
        return value
    if type(value) is float:
        if value != value or abs(value) == float("inf"):
            raise ValueError("Task number must be finite")
        return value
    if type(value) is list:
        if len(value) > 40:
            raise ValueError("Task list is too long")
        return [_plain(item, depth + 1) for item in value]
    if type(value) is dict:
        if len(value) > 40 or any(type(key) is not str or not key or len(key) > 80 for key in value):
            raise ValueError("Task object is too large")
        return {key: _plain(item, depth + 1) for key, item in value.items()}
    raise ValueError("Task value must be text, a number, or a short list")


def _text_list(value, label):
    if type(value) is not list or len(value) > 40:
        raise ValueError("Task " + label + " must be a short list")
    return [_short_text(item, label, 500) for item in value]


def _session_list(value, label):
    if type(value) is not list or len(value) > 40:
        raise ValueError("Task " + label + " must be a short list")
    return [_plain(item) for item in value]


def _merge_params(node, params):
    if type(params) is not dict or len(params) > 40:
        raise ValueError("Node parameters must be a short object")
    cleaned = {}
    for key, value in params.items():
        if type(key) is not str or not key or len(key) > 80 or "\0" in key or _SECRET_NAME.search(key):
            raise ValueError("Parameter name is invalid")
        cleaned[key] = _plain(value)
    node["params"] = {**node.get("params", {}), **cleaned}


def _apply_nodes(document, specs):
    if type(specs) is not list or len(specs) > 40:
        raise ValueError("Task nodes must be a short list")
    nodes = {node["id"]: node for node in document["nodes"]}
    for index, spec in enumerate(specs):
        if type(spec) is not dict or type(spec.get("id")) is not str or not spec["id"] or len(spec["id"]) > 80 or "\0" in spec["id"]:
            raise ValueError("Each node needs an id")
        kind = spec.get("type") or (nodes[spec["id"]]["type"] if spec["id"] in nodes else "note")
        if kind not in _NODE_TYPES:
            raise ValueError("Task node type must be note or thing.agent")
        node = nodes.get(spec["id"])
        if node is None:
            node = {"id": spec["id"], "type": kind, "title": spec.get("title") or spec["id"], "params": {},
                    "position": {"x": 48, "y": 48 + index * 72}}
            if kind == "thing.agent":
                node["params"] = {"agent": spec.get("title") or spec["id"], "instructions": ""}
                node["ports"] = {"source": [{"id": "result", "type": "any"}], "target": [{"id": "task", "type": "any"}]}
            document["nodes"].append(node)
            nodes[spec["id"]] = node
        elif spec.get("type") and node.get("type") != kind:
            raise ValueError("Node type is already set")
        if spec.get("title"):
            node["title"] = _short_text(spec["title"], "node title", 200)
        if "params" in spec:
            _merge_params(node, spec["params"])
        if "result" in spec:
            result = spec["result"]
            if type(result) is not dict:
                raise ValueError("Node result must be an object")
            node["result"] = {"status": _short_text(str(result.get("status") or "Idle"), "result status", 80),
                              "output": _plain(result.get("output")), "error": result.get("error") or ""}
            if type(node["result"]["error"]) is not str or len(node["result"]["error"]) > 500:
                raise ValueError("Node result error must be short text")


def _apply_parameters(document, rows):
    if type(rows) is not list or len(rows) > 40:
        raise ValueError("Parameters must name nodes")
    nodes = {node["id"]: node for node in document["nodes"]}
    for row in rows:
        if type(row) is not dict or row.get("id") not in nodes:
            raise ValueError("Parameter names a node that is not in this task")
        _merge_params(nodes[row["id"]], row.get("params"))


def _apply_messages(document, rows, task):
    if type(rows) is not list or len(rows) > 80:
        raise ValueError("Task messages must be a short list")
    messages = []
    for index, row in enumerate(rows):
        if type(row) is not dict:
            raise ValueError("Each message needs text")
        text = _short_text(row.get("text"), "message", 4000)
        who = _short_text(row.get("who") or "Agent", "message author", 80)
        note_id = row.get("id") if type(row.get("id")) is str and row["id"] and len(row["id"]) <= 80 else "msg-%d" % index
        messages.append({"id": note_id, "workshopTask":task, "role": _TASK_ROLE, "who": who, "text": text})
    kept = [note for note in (document.get("notes") or []) if not _task_message(note) or note.get("workshopTask",document["properties"]["taskContext"]["task"]) != task]
    document["notes"] = kept + messages


def _write_plan_nodes(document, titles, task):
    from .canvas_documents import free_spot
    root = document['properties']['taskContext']['task']
    steps = sorted((n for n in document['nodes'] if type(n['params'].get('plan_order')) is int
                    and n.get('workshopTask', root) == task),
                   key=lambda n: n['params']['plan_order'])
    # Match unchanged steps first so inserting one at the start preserves every existing node and wire.
    matched = []
    for title in titles:
        node = next((n for n in steps if n['title'] == title), None)
        matched.append(node)
        if node is not None:
            steps.remove(node)
    for order, title in enumerate(titles):
        node = matched[order] or next((n for n in steps if not n['params'].get('workshop_step')), None)
        if node in steps:
            steps.remove(node)
        if node is None:
            node = {'id': uuid4().hex, 'type': 'note', 'params': {}, 'position': free_spot(document, 480, 80)}
            document['nodes'].append(node)
        node['title'] = title
        node['workshopTask'] = task
        node['params']['plan_order'] = order
        node['params'].pop('unplanned', None)
    recorded = [n for n in steps if n['params'].get('workshop_step')]
    for offset, node in enumerate(recorded, len(titles)):
        node['params']['plan_order'] = offset
    steps = [n for n in steps if not n['params'].get('workshop_step')]
    removed = {n['id'] for n in steps}
    if removed:  # the generated task wires go with their step; wire_task_nodes rewires the rest below
        document['wires'] = [w for w in document['wires'] if not (w['id'].startswith((TASK_WIRE, 'record-')) and
                             (w['from']['node'] in removed or w['to']['node'] in removed))]
        if any(w[end]['node'] in removed for w in document['wires'] for end in ('from', 'to')) or any(
                n.get('parent') or n.get('children') or n.get('frameMembers') for n in steps):
            raise ValueError('Remove the connected or grouped step on its canvas to update its connections.')
        document['nodes'] = [n for n in document['nodes'] if n['id'] not in removed]
    wire_task_nodes(document)


def update_session(history, task, values):
    """Write this task's parameters, plan, agents and progress into its .archhub file."""
    from .session_files import read_document
    if type(values) is not dict or set(values) - _SESSION_FIELDS:
        raise ValueError("Unsupported task session fields")
    row = get(history, task)
    if row is None:
        raise ValueError("No such Workshop task")
    if not row.get("session_path"):
        open_session(history, task, select=False)
        row = get(history, task)
    path = row["session_path"]
    from . import canvas_documents
    from .session_files import _registered_roots, _set_project
    def change(document):
        props = dict(document.get("properties") or {})
        from .session_files import task_context
        held = task_context(document, task)
        root = props['taskContext']['task']
        if task != root and 'project' in values:
            raise ValueError('Change the project on the canvas itself.')
        if 'homePinned' in values:
            if type(values['homePinned']) is not bool:
                raise ValueError('Choose whether to show this task at the top of Home.')
            (props if task == root else held)['pinned'] = values['homePinned']  # the session's one pinned value (session model)
            held.pop('homePinned', None)
        if "scope" in values:
            held["scope"] = _short_text(values["scope"], "scope", 200)
        if "rules" in values:
            held["rules"] = _text_list(values["rules"], "rules")
        if "agents" in values:
            held["agents"] = _text_list(values["agents"], "agents")
        if "readOnlyAgents" in values:
            _sync_read_only_agents(document, held, _text_list(values["readOnlyAgents"], "readOnlyAgents"))
        if "delegate" in values:
            if values["delegate"] in (None, ""):
                held.pop("delegate", None)
            else:
                held["delegate"] = _short_text(values["delegate"], "delegate", 120)
        if "materializePlan" in values:
            expected = _text_list(values["materializePlan"], "plan")
            if "plan" in values or held.get("plan") != expected:
                raise ValueError("The plan changed. Reopen the task before editing its steps.")
            _write_plan_nodes(document, expected, task)
            held.pop("plan", None)
        elif "plan" in values:
            _write_plan_nodes(document, _text_list(values["plan"], "plan"), task)
            held.pop("plan", None)
        if "handover" in values:
            note = values["handover"]
            if type(note) is not dict or not note or set(note) - set(_HANDOVER):
                raise ValueError("A handover note says what is done, what is next and where the results are")
            cleaned_handover = {}
            for key in _HANDOVER:
                if key not in note:
                    continue
                val = note[key]
                if key == "files_touched" and type(val) is list:
                    if len(val) > 40:
                        raise ValueError("Task handover files_touched must be a short list")
                    cleaned_handover[key] = [
                        _short_text(_clean_note(history, row, _short_text(item, "handover files_touched", 500)),
                                    "handover files_touched", 500)
                        for item in val
                    ]
                else:
                    cleaned_handover[key] = _short_text(
                        _clean_note(history, row, _short_text(val, "handover " + key, 8000)),
                        "handover " + key, 1000)
            held["handover"] = cleaned_handover
        if "folders" in values:
            held["folders"] = _session_list(values["folders"], "folders")
        if "references" in values:
            held["references"] = _session_list(values["references"], "references")
        if "progress" in values:
            progress = values["progress"]
            if type(progress) is not dict:
                raise ValueError("Task progress must be an object")
            held["progress"] = _plain(progress)
        held["task"] = task
        if task == root:
            props["taskContext"] = held
        if "project" in values:
            _set_project(props, values["project"], _registered_roots())
        document["properties"] = props
        if 'nodes' in values or 'parameters' in values:
            existing = {n['id']:n for n in document['nodes']}
            for key in ('nodes', 'parameters'):
                specs = values.get(key, [])
                if not isinstance(specs, list):
                    raise ValueError('Task nodes and parameters must be lists.')
                for spec in specs:
                    node = existing.get(spec.get('id')) if isinstance(spec, dict) and isinstance(spec.get('id'), str) else None
                    if node and _node_task(node, root) != task:
                        raise ValueError('This node belongs to another task on the canvas.')
            if 'nodes' in values:
                _apply_nodes(document, values['nodes'])
                for node in document['nodes']:
                    if node['id'] not in existing:
                        node['workshopTask'] = task
            if 'parameters' in values:
                _apply_parameters(document, values['parameters'])
        if "messages" in values:
            _apply_messages(document, values["messages"], task)
        return []
    canvas_documents.edit(path, 'You', 'update task session', change, solve_changed=False)
    return _show(task, path, read_document(path), select=False)


# ------------------------------------------------ session model (ONE BUILD 1) --
def _file_state(row, state):
    """The task's lifecycle lands in its session file's one state field (open / done / archived)."""
    if not row or not row.get('session_path'):
        return
    from pathlib import Path
    from .session_files import set_session_fields
    if not Path(row['session_path']).exists():
        return False  # a file moved away outside the app: the task row stays the record until it is reopened
    from .session_files import read_document
    path = row['session_path']
    root_context = read_document(path)['properties']['taskContext']
    if root_context['task'] == row['id'] and not root_context.get('anchor'):
        set_session_fields(path, {'state': state}, by='Workshop')
    else:
        from . import canvas_documents
        from .session_files import task_context
        def change(document):
            task_context(document, row['id'])['state'] = state
            return []
        canvas_documents.edit(path, 'Workshop', 'update task state', change, solve_changed=False)
    return True


def _check_passes(document, check, row):
    """Evaluate a check and its inputs without running effects from the session file."""
    if 'node' in check:
        from .enforce import guard_effect
        from .session_files import run_document
        ran = run_document(document, invoke=guard_effect, roots=[check['node']], pure_only=True)
        result = ran['results'].get(check['node']) or {}
        error = next((step['error'] for step in ran['results'].values() if step['status'] == 'Error'), '')
        return result.get('status') == 'Done', str(error or result.get('error') or result.get('status') or 'did not run')
    # A shared .archhub file can carry any command; completing a task is not an Approve card.
    return False, 'A command check cannot run without approval; use a node check.'


def _done_check(task, row):
    """F344: refuse Done until the session's check passes. The result is a step on the canvas."""
    from . import canvas_documents
    from .session_files import DONE_CHECK_TRIES, read_document
    path = row['session_path']
    try:
        document = read_document(path)
    except FileNotFoundError:
        return
    from .session_files import task_context
    context = task_context(document, task)
    check = (document['properties'] if document['properties']['taskContext']['task'] == task else context).get('doneCheck')
    if not check:
        return
    if check.get('blocked'):
        raise TaskCheckFailed(task, check.get('lastError') or 'the check failed', blocked=True)
    passed, reason = _check_passes(document, check, row)
    outcome = {}

    def change(document):
        held = (document['properties'] if document['properties']['taskContext']['task'] == task else task_context(document, task))['doneCheck']
        held['tries'] = 0 if passed else held.get('tries', 0) + 1
        held['blocked'] = not passed and held['tries'] >= DONE_CHECK_TRIES
        if passed:
            held.pop('lastError', None)
        else:
            held['lastError'] = reason
        outcome.update(held)
        node = next((n for n in document['nodes'] if n['id'] == check.get('node', 'done-check')), None)
        if node is None:
            right = max([n['position']['x'] for n in document['nodes']] or [0])
            node = {'id': 'done-check', 'type': 'note', 'title': 'Done check', 'params': {'command': check['command']},
                    'position': {'x': right + 384, 'y': 80}}
            document['nodes'].append(node)
        if node['id'] == 'done-check' and 'command' in check:
            node['params']['command'] = check['command']
        node['result'] = {'status': 'Done' if passed else 'Error', 'error': '' if passed else reason,
                          'output': {'tries': held['tries'], 'blocked': held['blocked']}}
        return []
    canvas_documents.edit(path, 'Done check', 'done check passed' if passed else 'done check failed', change, solve_changed=False)
    if not passed:
        raise TaskCheckFailed(task, reason, blocked=outcome['blocked'])


# D-051 (F426): tasks follow the ArchHub account, so every task moves to another PC with nothing lost.
# The live claim (owner, lease, seats, write lock) is an agent on this PC and stays here; a claimed task
# arrives as open. The task's .archhub file travels in the sessions/ namespace; the task names it by file name.
_ACCOUNT_PREFIX = "tasks/"
_ACCOUNT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,150}")
_ACCOUNT_FIELDS = ("id", "title", "status", "result", "created_by", "created_at", "updated_at", "purpose", "project",
                   "archived", "revision", "outcome", "parent_id", "acceptance", "archive_previous", "archive_revision")
_FOLLOW_TIMER = []


def _account_record(row):
    record = dict(zip(_ACCOUNT_FIELDS, row[:-1]))
    record["status"] = "open" if record["status"] == "claimed" else record["status"]
    record["session"] = os.path.basename(row[-1].replace("\\", "/")) if row[-1] else ""
    return record


def _account_items():
    from . import account_sync
    from .workshop_mailbox import application_history
    with application_history(read_only=True) as history:
        _ensure(history)
        rows = history._db.execute("SELECT " + ",".join(_ACCOUNT_FIELDS) + ",session_path FROM workshop_tasks").fetchall()
    return {_ACCOUNT_PREFIX + row[0] + ".json": ({}, account_sync.canonical(_account_record(row)))
            for row in rows if _ACCOUNT_ID.fullmatch(row[0] or "")}


def _account_cache(logical, content):
    """The account's copy of one task lands in this PC's Workshop; a live claim here is kept."""
    from .session_files import sessions_directory
    from .workshop_mailbox import application_history
    record = json.loads(content)
    if not _ACCOUNT_ID.fullmatch(str(record.get("id") or "")) or _ACCOUNT_PREFIX + record["id"] + ".json" != logical:
        raise ValueError("The account item does not match its task id")
    if record.get("status") not in ("open", "done") or not str(record.get("title") or "").strip():
        raise ValueError("The account item is not a task")
    name = os.path.basename(str(record.get("session") or ""))
    values = {field: record.get(field) for field in _ACCOUNT_FIELDS}
    values["archived"], values["revision"] = int(values["archived"] or 0), int(values["revision"] or 0)
    values["created_by"] = values["created_by"] or "account"
    values["created_at"] = values["created_at"] or _now()
    values["updated_at"] = values["updated_at"] or _now()
    values["session_path"] = str(sessions_directory() / name) if name.endswith(".archhub") else None
    columns = list(values)
    with application_history() as history:
        with history._transaction(write=True):
            _ensure(history)
            history._db.execute(
                "INSERT INTO workshop_tasks(" + ",".join(columns) + ") VALUES(" + ",".join("?" * len(columns)) + ") "
                "ON CONFLICT(id) DO UPDATE SET " + ",".join(c + "=excluded." + c for c in columns if c not in ("id", "status")) +
                ", status=CASE WHEN workshop_tasks.status='claimed' AND excluded.status='open' THEN 'claimed' "
                "ELSE excluded.status END", [values[c] for c in columns])


def _account_drop(logical, meta):
    """Removed on another PC: archived here (restorable), never deleted."""
    from .workshop_mailbox import application_history
    task = logical[len(_ACCOUNT_PREFIX):-len(".json")]
    with application_history() as history:
        _write(history, "UPDATE workshop_tasks SET archived=1, lease_until=NULL, revision=revision+1, updated_at=? "
                        "WHERE id=? AND archived=0", (_now(), task))


def register_tasks_sync():
    """The tasks/ namespace of the account-sync owner (idempotent), next to settings/ and sessions/."""
    from . import account_sync
    account_sync.register(_ACCOUNT_PREFIX, items=_account_items, cache=_account_cache, drop=_account_drop,
                          conflict_copies=False)


def follow_tasks_to_account(delay=20.0):
    """A burst of task writes reaches the account once, a few seconds later (inert when signed out)."""
    if _FOLLOW_TIMER:
        return
    from . import account_sync

    def send():
        _FOLLOW_TIMER.clear()
        try:
            account_sync.pull_and_restore(_ACCOUNT_PREFIX)
        except Exception as missed:  # an unreached account is carried at the next follow or sign-in
            import logging
            logging.getLogger(__name__).warning("tasks not yet on the ArchHub account (%s); retried at the next "
                                                "change or sign-in", type(missed).__name__)
    timer = threading.Timer(delay, send)
    timer.daemon = True
    _FOLLOW_TIMER.append(timer)
    timer.start()
