"""ArchHub on any device: this PC's own Studio, opened from the account's other devices (phone train T2).

Founder 2026-12-03: "BABOOM on mobile IS ArchHub", one web app on any device. A phone or browser signed in to the same
ArchHub account opens api.archhub.io/studio/; the cloud queues each request for this PC (cloud_backend/studio_tunnel.py).
This worker takes them with an outbound long poll (the Studio server stays loopback-only, no port is opened), replays each
one on this PC's own Studio server, and posts the answer back. So the phone runs the SAME Studio, with the same owners,
the same desktop-access lock and the same Approve card as the PC.

What never leaves this PC: the per-boot Studio token, CSRF and cookie (the phone only ever sees the word "tunnel"), and
client and personal folders (a request naming one is refused, an answer row naming one is dropped).
"""
from __future__ import annotations

import base64
import json
import re
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .hook_decision import _PRIVATE_PATH

PLACEHOLDER = "tunnel"
CLAIM_PATH = "/v1/studio-tunnel/claim"
ANSWER_PATH = "/v1/studio-tunnel/%s/answer"
# The tunnel's behaviour is one node's parameters (studio.tunnel), never a literal in the code below.
TUNNEL_NODE = {'id': 'studio.tunnel', 'params': {'replay_timeout_seconds': 55.0, 'claim_wait_seconds': 25,
               'claim_timeout_seconds': 40.0, 'answer_timeout_seconds': 30.0, 'notify_timeout_seconds': 15.0,
               'offline_retry_seconds': 15.0, 'workers': 6}}
PRIVATE_TEXT = "a private folder (open ArchHub on the PC to see it)"
# The Studio's own paths; anything else is not this tunnel's to replay.
_ALLOWED = re.compile(r"^/(studio(/.*)?|assets/.*|api/.*|favicon\.svg)$")


def private(value) -> bool:
    return bool(_PRIVATE_PATH.search(value if isinstance(value, str) else json.dumps(value, default=str)))


def without_private(value):
    """A copy for the phone: rows naming a client or personal folder are dropped, other mentions are replaced."""
    if isinstance(value, dict):
        return {key: without_private(item) for key, item in value.items() if not private(str(key))}
    if isinstance(value, list):
        # A row (a dict) whose own fields name a private folder is dropped whole; deeper rows are judged by theirs.
        return [without_private(item) for item in value if not (isinstance(item, dict) and any(
            isinstance(field, str) and private(field) for field in list(item.values()) + list(item.keys())))]
    if isinstance(value, str) and private(value):
        return PRIVATE_TEXT
    return value


class StudioTunnel:
    def __init__(self, *, studio_url, secrets, session, device_id, opener=None):
        """studio_url: this PC's loopback Studio; secrets(): {'token','csrf','cookie'} of this boot;
        session(): {'base_url','token'} of the signed-in account, or None (then nothing is claimed)."""
        self.studio_url, self.secrets, self.session, self.device_id = studio_url, secrets, session, device_id
        self.opener = opener or urlopen
        self._stop = threading.Event()
        self._lanes = []
        self.answered, self.last_error = 0, ""

    # -- a few lanes, each one long poll then its own replay, so a slow call never holds the others ------------
    def start(self):
        for lane in range(TUNNEL_NODE["params"]["workers"]):
            thread = threading.Thread(target=self.run_forever, name="studio-tunnel-%d" % lane, daemon=True)
            thread.start()
            self._lanes.append(thread)
        return self

    def close(self, timeout_seconds=6.0):
        self._stop.set()
        for thread in self._lanes:
            thread.join(timeout_seconds / max(1, len(self._lanes)))

    def run_forever(self):
        while not self._stop.is_set():
            asked = time.monotonic()
            try:
                call = self.claim()
            except Exception as missed:  # noqa: BLE001 - offline or signed out: wait, then ask again
                self.last_error = "%s: %s" % (type(missed).__name__, missed)
                self._stop.wait(TUNNEL_NODE["params"]["offline_retry_seconds"])
                continue
            if call is None:
                # Signed out, or a cloud that answered at once instead of holding the poll: wait before asking again.
                if self.session() is None or time.monotonic() - asked < 1.0:
                    self._stop.wait(TUNNEL_NODE["params"]["offline_retry_seconds"])
                continue
            self.answer(call)

    def _cloud(self, path, body, timeout):
        held = self.session()
        if held is None:
            return None
        request = Request(held["base_url"].rstrip("/") + path, data=json.dumps(body).encode("utf-8"),
                                         method="POST", headers={"Authorization": "Bearer " + held["token"],
                                                                 "Content-Type": "application/json",
                                                                 "User-Agent": "ArchHub-desktop/2.0"})
        from .cloud_session import open_cloud_request
        with open_cloud_request(request, timeout=timeout) as reply:
            return json.loads(reply.read().decode("utf-8"))

    def claim(self):
        got = self._cloud(CLAIM_PATH, {"device_id": self.device_id, "wait_s": TUNNEL_NODE["params"]["claim_wait_seconds"]},
                          timeout=TUNNEL_NODE["params"]["claim_timeout_seconds"])
        return got.get("call") if isinstance(got, dict) else None

    def answer(self, call):
        status, headers, body = self.replay(call)
        try:
            self._cloud(ANSWER_PATH % call["id"], {"status": status, "headers": headers,
                                                   "body_b64": base64.b64encode(body).decode("ascii")},
                        timeout=TUNNEL_NODE["params"]["answer_timeout_seconds"])
            self.answered += 1
        except Exception as missed:  # noqa: BLE001 - the phone sees "did not answer in time"
            self.last_error = "%s: %s" % (type(missed).__name__, missed)

    # -- one request, replayed on this PC's own Studio ---------------------------------------------------------
    def replay(self, call):
        refused = lambda code, text: (code, {"Content-Type": "application/json"},
                                      json.dumps({"ok": False, "error": text}).encode("utf-8"))
        path, method = str(call.get("path") or ""), str(call.get("method") or "GET")
        try:
            body = base64.b64decode(str(call.get("body_b64") or ""), validate=True)
        except ValueError:
            return refused(400, "Unreadable request.")
        if method not in ("GET", "POST") or not _ALLOWED.match(path.split("?", 1)[0]):
            return refused(404, "No such route.")
        if private(path) or private(body.decode("utf-8", "replace")):
            return refused(403, "Client and personal folders stay on your PC. Open ArchHub on the PC for them.")
        held = self.secrets()
        headers = {}
        for key, value in dict(call.get("headers") or {}).items():
            low = str(key).lower()
            if low == "x-archhub-session" and value == PLACEHOLDER:
                value = held["token"]
            elif low == "x-archhub-csrf" and value == PLACEHOLDER:
                value = held["csrf"]
            headers[low] = str(value)
        headers["cookie"] = "archhub_studio=" + held["cookie"]  # this boot's cookie, added here, never sent out
        request = Request(self.studio_url + path, data=body if method == "POST" else None,
                                         method=method, headers=headers)
        try:
            with self.opener(request, timeout=TUNNEL_NODE["params"]["replay_timeout_seconds"]) as reply:
                status, kind, raw = int(reply.status), reply.headers.get("Content-Type", ""), reply.read()
                out = {k: v for k, v in reply.headers.items()
                       if k.lower() in ("content-type", "cache-control", "content-security-policy", "x-frame-options")}
        except HTTPError as refusal:
            status, kind, raw = int(refusal.code), refusal.headers.get("Content-Type", ""), refusal.read()
            out = {"Content-Type": kind} if kind else {}
        return status, out, self.outgoing(raw, kind, held)

    @staticmethod
    def outgoing(raw, kind, held):
        """The answer as it may leave this PC: no boot secret, no client or personal folder."""
        if "json" in kind:
            try:
                raw = json.dumps(without_private(json.loads(raw.decode("utf-8")))).encode("utf-8")
            except ValueError:  # unreadable JSON cannot be checked, so it does not leave
                raw = json.dumps({"ok": False, "error": "This answer could not be checked for private folders."}).encode()
        elif "event-stream" in kind:
            lines = []
            for line in raw.decode("utf-8", "replace").split("\n"):
                if line.startswith("data: "):
                    try:
                        line = "data: " + json.dumps(without_private(json.loads(line[6:])))
                    except ValueError:  # a line that is not JSON still loses any private folder
                        line = _PRIVATE_PATH.sub("a private folder", line)
                lines.append(line)
            raw = "\n".join(lines).encode("utf-8")
        for secret in (held["token"], held["csrf"], held["cookie"]):
            raw = raw.replace(secret.encode("utf-8"), PLACEHOLDER.encode("utf-8"))
        return raw


# Held for this release (security review of 6c624d49..e06f38f2 refused it: effect routes without the Approve card,
# request bodies stored in the cloud, unbound device claims). The desktop never starts or answers the tunnel; there
# is no setting for it. It returns only with those three fixed.
TUNNEL_RELEASED = False


def start_studio_tunnel(server):
    """The tunnel of one running Studio server, when this PC is signed in to an ArchHub account."""
    from .access_owner import device_id
    from .cloud_relay import load_cloud_session
    if not TUNNEL_RELEASED or load_cloud_session() is None:
        return None
    return StudioTunnel(studio_url=server.public_url, device_id=device_id(), session=load_cloud_session,
                        secrets=lambda: {"token": server.browser_session_token, "csrf": server.browser_csrf_token,
                                         "cookie": server._cookie_token}).start()


def notify_phone(kind, title):
    """Tell the account's phones (Web Push through the account): kind 'needs'. Off the caller's thread, best effort,
    inert when signed out or when Settings > Connections > Notify when something needs you is off."""
    from .cloud_relay import load_cloud_session
    from .settings_owner import declared_setting
    held = load_cloud_session()
    if held is None or declared_setting('Connections.Notify when something needs you') is False:
        return None
    title = PRIVATE_TEXT if private(str(title)) else str(title)[:120]

    def send():
        from .cloud_session import open_cloud_request
        request = Request(held["base_url"].rstrip("/") + "/v1/phone/notify", method="POST",
                                         data=json.dumps({"kind": kind, "title": title}).encode("utf-8"),
                                         headers={"Authorization": "Bearer " + held["token"],
                                                  "Content-Type": "application/json", "User-Agent": "ArchHub-desktop/2.0"})
        try:
            with open_cloud_request(request, timeout=TUNNEL_NODE["params"]["notify_timeout_seconds"]):
                pass
        except Exception as missed:  # noqa: BLE001 - the card still waits on the PC and in the Studio
            import logging
            logging.getLogger(__name__).warning("phone not told (%s)", type(missed).__name__)
    thread = threading.Thread(target=send, name="phone-notify", daemon=True)
    thread.start()
    return thread
