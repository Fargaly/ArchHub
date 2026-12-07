"""One public account projection over the existing cloud broker and custody.

No OAuth protocol or credential store lives here. Settings and the Connections
node use the same browser routes, and only provider-confirmed callbacks enroll.
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait

from . import cloud_social_oauth as broker
from . import account_sync, model_router, social_custody

NETWORKS = {
    "instagram": "Instagram", "facebook": "Facebook", "linkedin": "LinkedIn",
    "whatsapp": "WhatsApp", "telegram": "Telegram", "x": "X", "tiktok": "TikTok",
}
# How each network connects (D-075). oauth: the cloud broker plus custody, account-bound under connections/.
# linked: a device link on this PC (a QR scanned in the phone's own app) whose session follows the ArchHub account.
KINDS = {**{provider: "oauth" for provider in NETWORKS}, "whatsapp": "linked", "telegram": "linked"}


def _owner(provider):
    """The owner module of a linked network: whatsapp_link or telegram_link (one interface)."""
    from importlib import import_module
    return import_module("%s.%s_link" % (__package__, provider))


def _provider(provider):
    if type(provider) is not str or provider not in NETWORKS:
        raise ValueError("Choose a supported social network")
    return provider


def _matches(provider, account):
    if provider in ("instagram", "facebook"):
        prefix = "social-meta-ig-" if provider == "instagram" else "social-meta-page-"
        return account.get("provider") == "meta" and account.get("vault_entry", "").startswith(prefix)
    return account.get("provider") == provider


_STATUS = {"not_connected": "Not connected", "connecting": "Finish signing in in your browser",
           "choosing": "Choose the account to connect", "ready": "Saving the connection"}


def connection(provider, *, accounts=None, attempt=None, config=None):
    provider = _provider(provider)
    if KINDS[provider] == "linked":
        return _linked(provider)
    row = {"provider": provider, "name": NETWORKS[provider], "kind": "oauth", "state": "not_connected",
           "display_name": "", "blocker": "", "accounts": []}
    if accounts is None:
        accounts = model_router.list_social_credentials()["items"]
    held = [account for account in accounts if _matches(provider, account)]
    verified = [account for account in held if account.get("account_binding") == "provider-verified"]
    if verified:
        # Every verified account is its own entry; the first also fills the row's own fields.
        row["accounts"] = [{"account_id": account["account_id"], "state": "connected",
                            "display_name": account.get("display_name") or account["account_id"],
                            "custody_provider": account["provider"], "vault_entry": account["vault_entry"]}
                           for account in verified]
        first = row["accounts"][0]
        row.update(state="connected", account_id=first["account_id"], display_name=first["display_name"],
                   custody_provider=first["custody_provider"], vault_entry=first["vault_entry"])
    elif held:
        row.update(state="blocked", blocker="Reconnect through provider sign-in to verify this account")
    elif any(_matches(provider, {"provider": entry.split("-")[1], "vault_entry": entry}) for entry in (
            path[len("connections/"):-len(".json")] for path in account_sync.needs_reconnect("connections/"))):
        row.update(state="blocked", blocker="Reconnect: your ArchHub account could not open this saved connection")
    current = attempt if attempt is not None else broker.current_status(provider)
    phase = current.get("phase", "idle")
    if phase == "select_account":
        row.update(state="choosing", accounts=current.get("accounts", []))
    elif phase == "ready":
        row.update(state="ready")
    elif phase in ("starting", "signing_in", "waiting", "opening", "exchanging"):
        row.update(state="connecting")
    elif phase == "failed":
        row.update(state="blocked", blocker=current.get("error") or "Provider sign-in failed")
    if config is None:
        config = broker.status(provider)
    row["can_connect"] = config.get("state") in ("saved", "configured", "signin_required")
    blocker = config.get("blocker")
    if not blocker and config.get("state") not in ("saved", "configured", "signin_required"):
        blocker = "ArchHub cloud connection status unavailable"
    if config.get("state") == "unreachable":
        row.update(state="blocked", blocker=UNREACHABLE["blocker"])
    elif blocker:
        # The cloud's own app keys are missing: ours to fix, never the user's; the detail stays for Advanced.
        row.update(state="blocked", blocker="Needs setup on ArchHub's side", detail=blocker)
    row["status"] = _STATUS.get(row["state"]) or row.get("blocker") or _shown(row) or row["state"]
    row["review_state"] = config.get("review_state", "")
    publish_blocker = config.get("publish_blocker")
    # App review gates publishing only; connecting and reading stay open.
    row["publish_blocker"] = publish_blocker or ""
    return row


def _shown(row):
    """The name a row shows: its account, or how many it holds."""
    held = [account for account in row.get("accounts", []) if account.get("state") == "connected"]
    return "%d accounts" % len(held) if len(held) > 1 else row.get("display_name", "")


# A linked device's own states (whatsapp_link.status) in the row's words.
_LINKED = {"linked": ("connected", ""), "reconnecting": ("connected", ""), "starting": ("connecting", ""),
           "scan": ("connecting", ""), "linked_stopped": ("blocked", "Stopped on this PC; it starts again with ArchHub"),
           "logged_out": ("blocked", "Unlinked on the phone; link it again"), "failed": ("blocked", "")}


def _linked(provider, failure=""):
    """A linked network (WhatsApp D-058, Telegram D-075): one entry per account on this PC. A QR waiting to be
    scanned is carried as an image, so the phone links from inside ArchHub."""
    owner = _owner(provider)
    row = {"provider": provider, "name": NETWORKS[provider], "kind": "linked", "state": "not_connected",
           "display_name": "", "blocker": "", "accounts": [], "can_connect": True, "review_state": "",
           "publish_blocker": ""}
    for name, root in owner.numbers():
        current = owner.status(root)
        state, blocker = _LINKED.get(current.get("state"), ("not_connected", ""))
        if state == "not_connected":
            continue
        entry = {"account_id": name, "state": state, "display_name": current.get("me") or name,
                 "blocker": blocker or (current.get("error") or "")[:200]}
        if current.get("state") == "scan":
            entry["qr"] = _qr(owner.link_directory(root))
        row["accounts"].append(entry)
    connected = [entry for entry in row["accounts"] if entry["state"] == "connected"]
    waiting = [entry for entry in row["accounts"] if entry["state"] == "connecting"]
    if connected:
        row.update(state="connected", account_id=connected[0]["account_id"], display_name=connected[0]["display_name"])
    elif waiting:
        row.update(state="connecting")
    elif row["accounts"]:
        row.update(state="blocked", blocker=row["accounts"][0]["blocker"] or "Link it again")
    if failure and not connected:  # a link that could not start (Telegram before ArchHub's app id exists)
        row.update(state="blocked", blocker=failure[:200])
    if waiting and waiting[0].get("qr"):
        row["qr"] = waiting[0]["qr"]
        row["refresh_s"] = owner.__dict__[provider.upper() + "_LINK_NODE"]["params"]["qr_refresh"]  # the code rotates
    row["status"] = ("Scan the code with your phone" if row.get("qr") else None) or _STATUS.get(row["state"]) \
        or row["blocker"] or _shown(row) or row["state"]
    return row


def _qr(home):
    import base64
    try:
        return "data:image/png;base64," + base64.b64encode((home / "qr.png").read_bytes()).decode("ascii")
    except OSError:
        return ""


def _link_slot(provider, add):
    """The account slot a link goes to: the first until it is linked (its root is None, the default state root),
    then a new <provider>-accounts/<name>; False when nothing should start."""
    owner = _owner(provider)
    taken = {name: root for name, root in owner.numbers()}
    held = lambda root: owner.status(root).get("state") != "not_linked"
    if not held(taken["main"]):
        return taken["main"]
    if not add:
        return False
    for name, root in taken.items():  # a slot left unlinked earlier is used again
        if name != "main" and not held(root):
            return root
    number = 2
    while "number%d" % number in taken:
        number += 1
    return owner.account_root("number%d" % number)


UNREACHABLE = {"state": "unreachable", "blocker": "Couldn't reach ArchHub's servers"}
_LAST: dict = {}  # last cloud status per network; answers when the cloud is slow


def rows(*, budget=3.0):
    """Every network's row within `budget` seconds: the cloud calls run side by side and a slow cloud
    answers from the last known status (or "Couldn't reach ArchHub's servers"), never a stalled page."""
    deadline = time.monotonic() + budget
    pull = threading.Thread(target=_restore, name="archhub-connections-restore", daemon=True)
    pull.start()
    cloud = [provider for provider in NETWORKS if KINDS[provider] == "oauth"]
    pool = ThreadPoolExecutor(max_workers=len(cloud))
    calls = {provider: pool.submit(broker.status, provider) for provider in cloud}
    for provider, call in calls.items():
        call.add_done_callback(lambda done, provider=provider: _remember(provider, done))
    pool.shutdown(wait=False)  # late answers finish in the background and refresh _LAST
    pull.join(max(0.0, deadline - time.monotonic()))
    wait(calls.values(), timeout=max(0.0, deadline - time.monotonic()))
    accounts = model_router.list_social_credentials()["items"]
    configs = {}
    for provider, call in calls.items():
        fresh = call.result() if call.done() and call.exception() is None else None
        if call.done():
            _remember(provider, call)  # wait() can return before the done-callback ran
        configs[provider] = (fresh if isinstance(fresh, dict) and fresh.get("state") != "unreachable"
                             else _LAST.get(provider) or UNREACHABLE)
    return [connection(provider, accounts=accounts, config=configs.get(provider)) for provider in NETWORKS]


def _remember(provider, call):
    """A cloud answer, even one after the budget, becomes the last known status of that network."""
    fresh = call.result() if call.exception() is None else None
    if isinstance(fresh, dict) and fresh.get("state") != "unreachable":
        _LAST[provider] = fresh


def _restore():
    try:
        account_sync.pull_and_restore("connections/")  # the account's connections, cached on this PC first
    except Exception as missed:  # a read never fails on sync; this PC's cache answers
        logging.getLogger(__name__).warning("connections restore skipped (%s)", type(missed).__name__)


def start(provider, *, add=False):
    """Begin connecting. add=True connects another account beside those already held (D-075)."""
    provider = _provider(provider)
    if KINDS[provider] == "linked":
        slot = _link_slot(provider, add)
        started = _owner(provider).link(slot) if slot is not False else {}  # its QR shows until the phone scans it
        return _linked(provider, started.get("error", "") if started.get("state") == "failed" else "")
    # The broker refuses missing configuration before opening any browser.
    return connection(provider, attempt=broker.start(provider))


def disconnect(provider, account_id):
    """Forget one linked account on this PC (an oauth account leaves through its protected credential)."""
    provider = _provider(provider)
    if KINDS[provider] != "linked":
        raise ValueError("This account disconnects through its saved credential")
    owner = _owner(provider)
    roots = dict(owner.numbers())
    if account_id not in roots:
        raise ValueError("Choose an account this PC holds")
    owner.unlink(roots[account_id])
    return connection(provider)


def cancel(provider):
    provider = _provider(provider)
    if KINDS[provider] == "linked":
        owner = _owner(provider)
        for _, root in owner.numbers():
            if owner.status(root).get("state") == "scan":
                owner.stop(root)
        return connection(provider)
    attempt = broker._CURRENT.get(provider)
    if attempt is not None:
        attempt.cancel()
    return connection(provider)


def finish(owner, body, *, require_admission):
    if type(body) is not dict or not {"provider"} <= set(body) <= {"provider", "account_id"}:
        raise ValueError("Provider sign-in finish accepts only a discovered account")
    provider = _provider(body["provider"])
    if KINDS[provider] == "linked":  # the phone's scan finishes a device link; there is nothing to enroll
        return connection(provider)
    require_admission()
    current = broker.current_status(provider)
    if "account_id" in body:
        choices = {item["id"]: item for item in current.get("accounts", [])}
        if body["account_id"] not in choices:
            raise ValueError("Choose an account returned by the provider")
        display = choices[body["account_id"]].get("name", "")
        account_id, credential = broker.take_verified_account(provider, body["account_id"])
    else:
        display = current.get("name") or current.get("username") or ""
        account_id, credential = broker.take_verified(provider)
    custody_provider = "meta" if provider in ("instagram", "facebook") else provider
    prefix = {"instagram": "social-meta-ig-", "facebook": "social-meta-page-"}.get(provider, "social-" + provider + "-")
    vault_entry = prefix + account_id.rsplit(":", 1)[-1]
    saved = social_custody.enroll_social_account(owner, {
        "provider": custody_provider, "account_id": account_id, "vault_entry": vault_entry,
        "token": credential, "display_name": str(display or account_id)[:256]},
        require_admission=require_admission, verified=True)
    credential = None
    if saved.get("ok") is not True:
        return {"provider": provider, "name": NETWORKS[provider], "state": "blocked",
                "blocker": saved.get("error", "Saved credential reference needs confirmation")}
    return connection(provider)
