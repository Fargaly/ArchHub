"""Notion through Notion's own hosted MCP server, signed in with OAuth.

The founder never copies a token: ``connect()`` registers ArchHub as an OAuth
client with Notion (RFC 7591 dynamic registration), opens Notion's consent
page in the browser, receives the one-time code on a loopback port, and
keeps the resulting grant (access + refresh token) in the secrets store.
``search()`` then calls the ``notion-search`` tool of https://mcp.notion.com/mcp
with that grant, refreshing it when Notion says it expired.

Reference: developers.notion.com/guides/mcp/build-mcp-client (OAuth 2.0 +
PKCE, dynamic client registration, Streamable HTTP transport).
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from collections.abc import Callable, Mapping

from .http_server import create_http_server

MCP_URL = "https://mcp.notion.com/mcp"
AUTHORIZE_URL = "https://mcp.notion.com/authorize"
TOKEN_URL = "https://mcp.notion.com/token"
REGISTER_URL = "https://mcp.notion.com/register"
GRANT_KEY = "notion-mcp"
CALLBACK_PATH = "/notion/callback"
# Notion's edge (Cloudflare) refuses the default Python client signature (error 1010).
USER_AGENT = "ArchHub/1.0 (+https://archhub.io)"


class NotionNotConnected(RuntimeError):
    """No usable Notion grant is held: never signed in, or Notion refused it."""


class NotionToolError(RuntimeError):
    """Notion answered the tool call with an error or a body ArchHub cannot read."""


def _post(url: str, body: Mapping[str, object] | str, headers: Mapping[str, str] | None = None,
          timeout: float = 20.0, opener: Callable | None = None):
    data = body if isinstance(body, str) else json.dumps(body)
    content = "application/x-www-form-urlencoded" if isinstance(body, str) else "application/json"
    request = urllib.request.Request(url, data=data.encode("utf-8"), method="POST",
                                     headers={"Content-Type": content, "Accept": "application/json, text/event-stream",
                                              "User-Agent": USER_AGENT,
                                              **dict(headers or {})})
    with (opener or urllib.request.urlopen)(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8")
        session = response.headers.get("Mcp-Session-Id") if response.headers else None
    return raw, session


def _json_or_sse(raw: str) -> dict:
    """An MCP answer arrives as JSON or as one Server-Sent Event carrying JSON."""
    text = raw.strip()
    if text.startswith("{"):
        return json.loads(text)
    for line in text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    raise ValueError("Notion MCP answered with no JSON body")


def _fields(raw: str) -> dict:
    answer = json.loads(raw)
    if not isinstance(answer, dict):
        raise ValueError("the token address answered with no fields")
    return answer


def _ends(token: Mapping[str, object]) -> float | None:
    """When a grant ends, or None when the service does not say: it is then used until a server refuses it."""
    said = str(token.get("expires_in") or "")
    seconds = float(said) if re.fullmatch(r"[0-9]{1,12}(\.[0-9]+)?", said) else 0
    return time.time() + seconds if seconds > 0 else None


def _expired(grant: Mapping[str, object]) -> bool:
    ends = grant.get("expires_at")
    return ends is not None and float(ends) < time.time() + 30


# What a token address answers when the client itself is wrong (RFC 6749, 5.2; GitHub; Slack), with HTTP 400, 401 or 200.
_WRONG_CLIENT = {"invalid_client", "incorrect_client_credentials", "invalid_client_id", "bad_client_secret"}
_TOKEN_ERRORS = _WRONG_CLIENT | {"invalid_request", "invalid_grant", "unauthorized_client", "unsupported_grant_type",
                                 "invalid_scope"}


def _token_error(raw: str) -> str:
    """The error a token address names, when it is a known one; its other words could repeat what was sent."""
    try:
        named = _fields(raw).get("error")
    except ValueError:
        return ""
    return named if isinstance(named, str) and named in _TOKEN_ERRORS else ""


def _load_grant(load: Callable[[str], str | None], grant_key: str = GRANT_KEY) -> dict | None:
    raw = load(grant_key)
    if not raw:
        return None
    try:
        grant = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(grant, dict) or not grant.get("access_token") or grant.get("refused"):
        return None
    if _expired(grant) and not grant.get("refresh_token"):
        return None
    return grant


def _secrets():
    from app import secrets_store  # noqa: PLC0415
    return secrets_store.load_api_key, secrets_store.save_api_key


def connected(load: Callable[[str], str | None] | None = None) -> bool:
    """A usable grant is held (unexpired or refreshable, not refused). A search verifies it."""
    if load is None:
        try:
            load, _save = _secrets()
        except Exception:
            return False
    return _load_grant(load) is not None


def _pkce() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    return verifier, challenge


def _token_answer(url: str, fields: Mapping[str, str], client: Mapping[str, str] | None, opener: Callable | None) -> str:
    """Ask the token address. client (id, secret, method) is one his provider gave him, sent the way the service lists:
    basic, post, or none. No redirect is followed with it, so the secret reaches this address only."""
    headers = {}
    if client:
        from .cloud_session import open_cloud_request
        opener = opener or open_cloud_request
        if client["method"] == "client_secret_basic":   # RFC 6749, 2.3.1: each part form-encoded, then Basic
            pair = "%s:%s" % (urllib.parse.quote_plus(client["id"]), urllib.parse.quote_plus(client["secret"]))
            headers["Authorization"] = "Basic " + base64.b64encode(pair.encode("ascii")).decode("ascii")
        else:
            fields = {**fields, "client_id": client["id"],
                      **({"client_secret": client["secret"]} if client["method"] == "client_secret_post" else {})}
    raw, _ = _post(url, urllib.parse.urlencode(fields), headers, opener=opener)
    return raw


NOTION_ENDPOINTS = {"register": REGISTER_URL, "authorize": AUTHORIZE_URL, "token": TOKEN_URL}


def connect(*, timeout: float = 300.0, open_browser: Callable[[str], object] = webbrowser.open,
            opener: Callable | None = None, load: Callable | None = None, save: Callable | None = None,
            endpoints: Mapping[str, str] | None = None, grant_key: str = GRANT_KEY, label: str = "Notion",
            resource: str | None = None, client: Mapping[str, str] | None = None, return_to: str | None = None,
            stopped: Callable[[], bool] | None = None) -> dict:
    """Run the service's consent once and keep the grant (Notion unless endpoints name another MCP server).

    client and return_to: a service that registers nobody by itself; the client ID its provider gave him and the
    return address he registered there, instead of the registration.
    stopped: he pressed Cancel; the return address is free again at once and nothing is kept.
    ``resource`` is the MCP server URL (RFC 8707), sent when the endpoints came from discovery."""
    if load is None or save is None:
        load, save = _secrets()
    ep = dict(endpoints or NOTION_ENDPOINTS)
    extra = {"resource": resource} if resource else {}
    stopped = stopped or (lambda: False)
    cancelled = {"ok": False, "error": "%s sign-in was cancelled" % label}
    received: dict[str, str] = {}
    done = threading.Event()
    state = secrets.token_urlsafe(24)

    class Callback(http.server.BaseHTTPRequestHandler):
        def _page(self, status: int, text: str):
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(("<p>%s</p>" % text).encode("utf-8"))

        def do_GET(self):  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != path:
                self._page(404, "Not found."); return
            query = dict(urllib.parse.parse_qsl(parsed.query))
            # Only the pending sign-in's own answer counts, and only once; a stray or
            # replayed callback neither ends the sign-in nor claims anything.
            if query.get("state") != state or done.is_set():
                self._page(400, "This answer does not belong to ArchHub's pending %s sign-in." % label)
                return
            received.update(query)
            done.set()
            self._page(200, "%s answered. ArchHub is finishing the sign-in; you can close this tab." % label
                       if "code" in query else "%s sign-in was not allowed. You can close this tab." % label)

        def log_message(self, *args):  # silence
            return

    back = urllib.parse.urlparse(return_to or "")
    path = back.path or CALLBACK_PATH
    try:
        server = create_http_server(("127.0.0.1", back.port or 0), Callback, exclusive=bool(return_to))
    except OSError:
        if not return_to:
            raise
        return {"ok": False, "error": "The return address %s is in use on this PC. Finish or cancel the other sign-in, "
                                      "then try again" % return_to}
    redirect_uri = "http://127.0.0.1:%d%s" % (server.server_address[1], path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        if client:
            client_id = client["id"]
        elif not ep.get("register"):
            return {"ok": False, "error": "%s does not let ArchHub register itself; it cannot sign in from here" % label}
        else:
            raw, _ = _post(ep["register"], {
                "client_name": "ArchHub",
                "redirect_uris": [redirect_uri],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            }, opener=opener)
            client_id = str(json.loads(raw).get("client_id") or "")
            if not client_id:
                return {"ok": False, "error": "%s did not register ArchHub as a client" % label}
        verifier, challenge = _pkce()
        if stopped():
            return cancelled
        open_browser(ep["authorize"] + "?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri,
            "code_challenge": challenge, "code_challenge_method": "S256", "state": state, **extra,
        }))
        ends = time.monotonic() + timeout
        while not done.wait(0.2):
            if stopped():
                return cancelled
            if time.monotonic() > ends:
                return {"ok": False, "error": "%s sign-in was not completed in time" % label}
        named = received.get("iss", "" if ep.get("iss") else ep.get("issuer"))
        if ep.get("issuer") and named.rstrip("/") != ep["issuer"].rstrip("/"):   # RFC 9207: another service's code is not used
            return {"ok": False, "error": "%s sign-in was answered by another service; ArchHub did not use the answer" % label}
        if "code" not in received:
            return {"ok": False, "error": received.get("error_description") or received.get("error")
                    or "%s sign-in answered without a code" % label}
        try:
            raw = _token_answer(ep["token"], {
                "grant_type": "authorization_code", "code": received["code"], "redirect_uri": redirect_uri,
                **({} if client else {"client_id": client_id}), "code_verifier": verifier, **extra}, client, opener)
            token, wrong = _fields(raw), _token_error(raw)
        except urllib.error.HTTPError as exc:
            wrong = _token_error(exc.read(65536).decode("utf-8", "replace")) if exc.fp else ""
            if client and (exc.code == 401 or wrong in _WRONG_CLIENT):
                return {"ok": False, "error": "%s refused the client ID or the client secret (HTTP %s)" % (label, exc.code)}
            if client and 300 <= exc.code < 400:
                return {"ok": False, "error": "%s sent the sign-in on to another address; ArchHub did not follow it" % label}
            return {"ok": False, "error": "%s refused the sign-in code (HTTP %s)" % (label, exc.code)}
        except ValueError:
            return {"ok": False, "error": "%s answered the sign-in with no readable grant" % label}
        if client and wrong in _WRONG_CLIENT:   # some services say it with HTTP 200
            return {"ok": False, "error": "%s refused the client ID or the client secret (%s)" % (label, wrong)}
        if not token.get("access_token"):
            return {"ok": False, "error": "%s returned no access grant%s" % (label, wrong and " (%s)" % wrong)}
        grant = {"client_id": client_id, "access_token": token["access_token"],
                 **({"token_url": ep["token"]} if endpoints else {}), **extra,
                 "refresh_token": token.get("refresh_token") or "", "expires_at": _ends(token)}
        if stopped():
            return cancelled
        save(grant_key, json.dumps(grant))
        return {"ok": True}
    finally:
        server.shutdown()
        server.server_close()


def _refused(grant: dict, save: Callable, why: str, grant_key: str = GRANT_KEY):
    save(grant_key, json.dumps({"client_id": grant.get("client_id"), "refused": True}))   # its keys are of no use any more
    return NotionNotConnected(why)


def _refresh(grant: dict, save: Callable, opener: Callable | None, grant_key: str = GRANT_KEY,
             client: Mapping[str, str] | None = None) -> dict:
    if not grant.get("refresh_token"):
        raise _refused(grant, save, "the Notion sign-in expired; connect Notion again", grant_key)
    extra = {"resource": grant["resource"]} if grant.get("resource") else {}
    try:
        token = _fields(_token_answer(grant.get("token_url") or TOKEN_URL, {
            "grant_type": "refresh_token", "refresh_token": grant["refresh_token"],
            **({} if client else {"client_id": grant["client_id"]}), **extra}, client, opener))
    except urllib.error.HTTPError as exc:
        if exc.code in (400, 401, 403):
            raise _refused(grant, save, "Notion refused the saved sign-in; connect Notion again", grant_key) from exc
        raise
    except ValueError as exc:
        raise NotionToolError("Notion answered the refresh with no readable grant") from exc
    if not token.get("access_token"):
        raise _refused(grant, save, "the Notion sign-in expired; connect Notion again", grant_key)
    grant = {**grant, "access_token": token["access_token"],
             "refresh_token": token.get("refresh_token") or grant["refresh_token"], "expires_at": _ends(token)}
    save(grant_key, json.dumps(grant))
    return grant


def _mcp(method: str, rpc_params: Mapping[str, object], *, name: str, opener: Callable | None = None,
         load: Callable | None = None, save: Callable | None = None) -> dict:
    """One live MCP round trip on the held Notion grant. Nothing is cached."""
    if load is None or save is None:
        load, save = _secrets()
    grant = _load_grant(load)
    if grant is None:
        raise NotionNotConnected("Notion is not connected")
    if _expired(grant):
        grant = _refresh(grant, save, opener)
    for attempt in range(2):
        auth = {"Authorization": "Bearer " + grant["access_token"]}
        try:
            raw, session = _post(MCP_URL, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-03-26", "capabilities": {},
                "clientInfo": {"name": "ArchHub", "version": "1"}}}, auth, opener=opener)
            headers = {**auth, **({"Mcp-Session-Id": session} if session else {})}
            _post(MCP_URL, {"jsonrpc": "2.0", "method": "notifications/initialized"}, headers, opener=opener)
            raw, _ = _post(MCP_URL, {"jsonrpc": "2.0", "id": 2, "method": method,
                                     "params": dict(rpc_params)}, headers, opener=opener)
        except urllib.error.HTTPError as exc:
            if exc.code == 401 and attempt == 0:
                grant = _refresh(grant, save, opener)
                continue
            if exc.code == 401:
                raise _refused(grant, save, "Notion refused the refreshed sign-in; connect Notion again") from exc
            raise
        try:
            answer = _json_or_sse(raw)
        except ValueError as exc:
            raise NotionToolError("Notion answered %s with a body ArchHub cannot read" % name) from exc
        if "error" in answer:
            error = answer["error"]
            raise NotionToolError(str(error.get("message") if isinstance(error, Mapping) else error))
        result = answer.get("result")
        if not isinstance(result, Mapping):
            raise NotionToolError("Notion answered %s with no result" % name)
        if result.get("isError"):
            text = " ".join(str(block.get("text") or "") for block in result.get("content") or ()
                            if isinstance(block, Mapping)).strip()
            raise NotionToolError(text or "Notion refused the %s call" % name)
        return result
    raise NotionNotConnected("Notion refused the refreshed sign-in")


def call_tool(name: str, arguments: Mapping[str, object], *, opener: Callable | None = None,
              load: Callable | None = None, save: Callable | None = None) -> dict:
    """Call one Notion MCP tool with the held grant; refresh once if it expired."""
    return _mcp("tools/call", {"name": name, "arguments": dict(arguments)},
                name=name, opener=opener, load=load, save=save)


def list_tools(*, opener: Callable | None = None, load: Callable | None = None,
               save: Callable | None = None) -> list[dict]:
    """The connector's own tool list, read live from Notion (MCP tools/list)."""
    result = _mcp("tools/list", {}, name="tools/list", opener=opener, load=load, save=save)
    tools = result.get("tools")
    if not isinstance(tools, list):
        raise NotionToolError("Notion answered the tool list with no tools")
    rows = []
    for tool in tools:
        if isinstance(tool, Mapping) and tool.get("name"):
            schema = tool.get("inputSchema") if isinstance(tool.get("inputSchema"), Mapping) else {}
            properties = schema.get("properties") if isinstance(schema, Mapping) else {}
            inputs = [str(key) for key in properties] if isinstance(properties, Mapping) else []
            rows.append({"name": str(tool["name"]),
                         "title": str(tool.get("title") or tool.get("description") or tool["name"]),
                         "inputs": inputs})
    return rows


def search(query: str, **kw) -> list[dict]:
    """Notion search rows: id, title, url, type, from the notion-search tool."""
    result = call_tool("notion-search", {"query": query or ""}, **kw)
    rows: list[dict] = []
    texts = [block.get("text") for block in result.get("content") or ()
             if isinstance(block, Mapping) and block.get("type") == "text" and block.get("text")]
    if not texts:
        raise NotionToolError("Notion search answered with no results body")
    for text in texts:
        try:
            payload = json.loads(text)
        except ValueError as exc:
            raise NotionToolError("Notion search answered: %s" % text[:200]) from exc
        if not isinstance(payload, Mapping) or not isinstance(payload.get("results"), list):
            raise NotionToolError("Notion search answered without a results list")
        for item in payload["results"]:
            if isinstance(item, Mapping):
                rows.append({"id": item.get("id"), "title": item.get("title") or "",
                             "url": item.get("url") or "", "object": item.get("type") or "page"})
    return rows


_NOTION_ID = re.compile(r"([0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12})", re.I)


def _database_parent(database: str) -> dict:
    """An existing database (a database id or link, or its collection:// data source). Never a page."""
    text = str(database or "").strip()
    found = _NOTION_ID.search(text.rsplit("/", 1)[-1].split("?")[0]) if text else None
    if not found:
        raise ValueError("a Notion database id or link is required; ArchHub adds rows, never loose pages")
    if text.startswith("collection://"):
        return {"type": "data_source_id", "data_source_id": found.group(1)}
    return {"type": "database_id", "database_id": found.group(1)}


def _answer(result: Mapping[str, object]) -> list:
    rows = []
    for block in result.get("content") or ():
        if isinstance(block, Mapping) and block.get("type") == "text" and block.get("text"):
            try:
                rows.append(json.loads(block["text"]))
            except ValueError:
                rows.append({"text": block["text"]})
    return rows


_CITATION = re.compile(r"\s*\[\^[^\]]*\]")


def action_items(page_text: str) -> list:
    """The open action items of a Notion AI meeting note: the "- [ ]" lines under its "## Action Items" heading."""
    items, inside = [], False
    for line in str(page_text or "").splitlines():
        if line.startswith("## "):
            inside = line.strip().lower() == "## action items"
            continue
        if inside and line.lstrip().startswith("- [ ]"):
            items.append(_CITATION.sub("", line.lstrip()[5:]).strip())
    return [item for item in items if item]


def meeting_notes(since: str = "", with_actions: bool = True, limit: int = 10, **kw) -> list:
    """His Notion meeting notes created after `since` (ISO time; empty = all), newest first, at most `limit`, each
    with its title, link, creation time and (with_actions) its open action items. Read only."""
    rows = []
    for answer in _answer(call_tool("notion-query-meeting-notes", {}, **kw)):
        rows.extend(answer.get("results") or [] if isinstance(answer, Mapping) else [])
    notes = [{"title": str(r.get("Title") or ""), "url": str(r.get("url") or ""), "created": str(r.get("Created time") or "")}
             for r in rows if isinstance(r, Mapping) and str(r.get("Created time") or "") > str(since or "")]
    notes = sorted(notes, key=lambda n: n["created"], reverse=True)[:max(0, int(limit))]
    for note in notes if with_actions else ():
        body = "\n".join(str(part.get("text") or "") for part in fetch_page(note["url"], **kw) if isinstance(part, Mapping))
        note["actions"] = action_items(body)
    return notes


def add_row(database: str, properties: Mapping[str, object], content: str = "", **kw) -> list:
    """Add one row to an existing Notion database (R138: rows in his databases, never loose pages)."""
    if not isinstance(properties, Mapping) or not properties:
        raise ValueError("a row needs its properties (at least the title)")
    page = {"properties": dict(properties), **({"content": str(content)} if content else {})}
    return _answer(call_tool("notion-create-pages", {"parent": _database_parent(database), "pages": [page]}, **kw))


def _page_id(page: str) -> str:
    found = _NOTION_ID.search(str(page or "").rsplit("/", 1)[-1].split("?")[0])
    if not found:
        raise ValueError("the Notion page id or link is required")
    return found.group(1)


def update_row(page: str, properties: Mapping[str, object], **kw) -> list:
    """Change properties of one existing Notion database row."""
    page_id = _page_id(page)
    if not isinstance(properties, Mapping) or not properties:
        raise ValueError("name the properties to change")
    return _answer(call_tool("notion-update-page", {"page_id": page_id, "command": "update_properties",
                                                     "properties": dict(properties)}, **kw))


def fetch_page(page: str, **kw) -> list:
    """One existing page as Notion-flavoured Markdown (its body, properties and child-page tags)."""
    return _answer(call_tool("notion-fetch", {"id": _page_id(page)}, **kw))


def edit_page(page: str, *, replace: str = "", updates: list | None = None, insert: str = "",
              position: Mapping[str, object] | None = None, **kw) -> list:
    """Change the body of one existing page: replace all of it, search-and-replace parts, or insert blocks.
    Child pages and databases are never deleted (allow_deleting_content stays off; Notion refuses instead)."""
    chosen = [name for name, value in (("replace", replace), ("updates", updates), ("insert", insert)) if value]
    if len(chosen) != 1:
        raise ValueError("give exactly one of replace (whole body), updates [{old_str, new_str}] or insert")
    args: dict[str, object] = {"page_id": _page_id(page), "allow_async": False}
    if replace:
        args.update(command="replace_content", new_str=str(replace))
    elif insert:
        args.update(command="insert_content", content=str(insert), **({"position": dict(position)} if position else {}))
    else:
        if not isinstance(updates, list) or not all(isinstance(u, Mapping) and u.get("old_str") for u in updates):
            raise ValueError("updates is a list of {old_str, new_str}")
        args.update(command="update_content", content_updates=[
            {"old_str": str(u["old_str"]), "new_str": str(u.get("new_str") or ""),
             **({"replace_all_matches": True} if u.get("replace_all_matches") else {})} for u in updates])
    return _answer(call_tool("notion-update-page", args, **kw))
