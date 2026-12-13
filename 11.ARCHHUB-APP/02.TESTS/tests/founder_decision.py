"""The test process plays the running Studio server (D-085): it takes the process's one decision capability first
(02.TESTS/conftest.py imports this module before any test), hands it to the server's route holder as
NoGraphServer.__init__ does, and decides as the founder the way the Approve route and the WhatsApp path do.
Production code never imports this."""
from nodelang import hook_decision, nograph_server

CAPABILITY = hook_decision.open_decision_capability()
hook_decision.serve_decisions(None, CAPABILITY)   # holding the broker pipe is what makes a process the server
nograph_server._give_capability(CAPABILITY)


def ask_apply(root, digest, decision, environment=None, decided_by='founder', **kw):
    return hook_decision.ask_apply(root, digest, decision, environment, decided_by=decided_by,
                                   capability=CAPABILITY, **kw)


def group_apply(group_id, decision, environment=None, decided_by='founder', **kw):
    return hook_decision.group_apply(group_id, decision, environment, decided_by=decided_by,
                                     capability=CAPABILITY, **kw)


def server_started(monkeypatch=None):
    """What NoGraphServer.__init__ does at start: the route functions (answerApproval, the WhatsApp decision path,
    setPermissions) hold the server's capability, as in the running app."""
    nograph_server._give_capability(CAPABILITY)


def server_stopped():
    """No server holds the capability in this process (the routes decide nothing)."""
    nograph_server._drop_capability()


BRIDGE_KEY = b"test-only bridge key, never shipped" + b"." * 8


def bridge_signs_rows(monkeypatch):
    """TEST-ONLY signing helper: plays the bridge this server spawned (D-085 rev 2) by signing each row the server
    reads with the test key it was handed. Product code has no permissive default: unsigned rows decide nothing."""
    import hashlib
    import hmac
    from nodelang import whatsapp_approvals as wa
    wa.set_bridge_key(BRIDGE_KEY)
    unsigned = wa._candidates

    def signed(*args, **kwargs):
        return [dict(event, sig=hmac.new(BRIDGE_KEY, wa.bridge_event_material(event), hashlib.sha256).hexdigest())
                for event in unsigned(*args, **kwargs)]
    monkeypatch.setattr(wa, '_candidates', signed)


def bridge_sends(store, message_ids):
    """The REAL bridge dispatch (authorize.outboxDispatcher, run in Node with this run's key on its stdin) sends every
    approved outbox row; a stubbed WhatsApp socket answers each send with the next of message_ids. Nothing here signs:
    whatever the dispatcher writes (state, message id, sig) is what the app then reads (B13)."""
    import json
    import shutil
    import subprocess
    from pathlib import Path
    from nodelang import whatsapp_link
    node = shutil.which("node")
    assert node, "Node.js is needed: the bridge's dispatch runs for real"
    here = (Path(whatsapp_link.__file__).resolve().parent.parent / "bridges" / "whatsapp").as_uri()
    code = ("import { DatabaseSync } from 'node:sqlite';"
            "import { outboxDispatcher, readKey } from '%s/authorize.mjs';"
            "const key = await readKey(process.stdin); const db = new DatabaseSync(process.argv[1]);"
            "for (const c of ['done INTEGER', 'sig TEXT']) if (!db.prepare('PRAGMA table_info(outbox)').all()"
            ".some((x) => x.name === c.split(' ')[0])) db.exec('ALTER TABLE outbox ADD COLUMN ' + c);"
            "const ids = JSON.parse(process.argv[2]); let n = 0;"
            "const whatsapp = { sendMessage: async () => ({ key: { id: ids[n++] } }) };"
            "const dispatch = outboxDispatcher(db, { historyPage: 50, historyPerHour: 20, historySpacingS: 30 }, key);"
            "while (n < ids.length && db.prepare(\"SELECT 1 FROM outbox WHERE state = 'approved'\").get())"
            " await dispatch(whatsapp, { authorized: () => true, admitted: () => true, now: Date.now() / 1000 });"
            "db.close();" % here)
    run = subprocess.run([node, "--input-type=module", "-e", code, str(store), json.dumps(list(message_ids))],
                         input=BRIDGE_KEY.hex() + "\n", capture_output=True, text=True, encoding="utf-8", timeout=60,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    assert run.returncode == 0, run.stderr[-800:]


def his_numbers(monkeypatch, ids):
    """TEST-ONLY, for tests about something else: his numbers as already confirmed in Studio (whatsapp_link's sealed
    founder record has its own real-path tests in test_whatsapp_reaction_vouch.py)."""
    from nodelang import whatsapp_link
    monkeypatch.setattr(whatsapp_link, "founder_jids", lambda base=None: set(ids))


def server_request(request):
    """An Approve/Deny request as the running server sends it to decide()."""
    return {**request, 'capability': CAPABILITY}
