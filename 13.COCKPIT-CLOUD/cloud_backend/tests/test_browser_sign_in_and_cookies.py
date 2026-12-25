"""Sign-in return is bound to the browser that started it, and the account cookies count only on this origin's pages."""
from __future__ import annotations

import base64
import hashlib
import re
import urllib.parse

import pytest

from tests.google_signin import google_code, pkce_pair, use_google

HOME = "https://testserver"
OURS = {"Origin": HOME}
READ = {"Sec-Fetch-Site": "same-origin"}
FOUNDER, SECOND, PERSON, OTHER = ("founder.desktop@example.test", "founder@example.test",
                                  "person@studio.example", "other@studio.example")


@pytest.fixture
def browser():
    """Each call is another browser, with its own cookies."""
    from fastapi.testclient import TestClient
    import main
    return lambda: TestClient(main.app, base_url=HOME, raise_server_exceptions=False)


def _finish(client, code, confirmed=False, headers=OURS):
    return client.post("/auth/return", json={"code": code, "confirmed": confirmed}, headers=headers)


def _me(client):
    r = client.get("/v1/me", headers=READ)
    return r.json()["email"] if r.status_code == 200 else None


def _bearer(email):
    import db
    return db.issue_token(db.get_or_create_user(email)["id"])


# ---------------------------------------------------------------- the browser that started it

def test_a_website_sign_in_finishes_at_once_in_its_own_browser(browser, monkeypatch):
    web = browser()
    r = _finish(web, google_code(web, monkeypatch, PERSON))
    assert r.json() == {"ok": True, "email": PERSON, "plan": "trial"}   # and no token for page script
    cookie = next(c for c in r.headers.get_list("set-cookie") if c.startswith("__Host-archhub_session="))
    low = cookie.lower()
    assert "httponly" in low and "secure" in low and "samesite=lax" in low and "path=/;" in low + ";" and "domain" not in low
    assert "storage" in r.headers["clear-site-data"]
    assert _me(web) == PERSON
    site = web.get("/v1/me", headers={"Origin": "https://archhub.io", "Sec-Fetch-Site": "same-site"})
    assert site.json()["email"] == PERSON and site.headers["access-control-allow-origin"] == "https://archhub.io"
    push = {"subscription": {"endpoint": "https://else.example/x", "keys": {"p256dh": "x", "auth": "x"}}}
    assert web.patch("/v1/phone/push", json=push, headers={"Origin": "https://archhub.io"}).status_code == 401
    assert web.patch("/v1/phone/push", json=push, headers=OURS).status_code != 401


def test_a_return_opened_in_another_browser_names_the_account_and_waits(browser, monkeypatch):
    code = google_code(browser(), monkeypatch, PERSON)
    phone = browser()
    asked = _finish(phone, code)
    assert asked.json() == {"ok": False, "confirm": True, "email": PERSON, "current": ""}
    assert "set-cookie" not in asked.headers and _me(phone) is None
    assert _finish(phone, code, confirmed=True).json()["ok"] is True   # the other-device sign-in still works
    assert _me(phone) == PERSON
    assert _finish(phone, code, confirmed=True).status_code == 400     # once


def test_another_account_never_replaces_the_one_signed_in_without_asking(browser, monkeypatch):
    web = browser()
    _finish(web, google_code(web, monkeypatch, PERSON))
    code = google_code(browser(), monkeypatch, OTHER)
    asked = _finish(web, code).json()
    assert asked["confirm"] and (asked["email"], asked["current"]) == (OTHER, PERSON)
    assert _me(web) == PERSON
    own = google_code(web, monkeypatch, OTHER)                         # even when this browser started it
    assert _finish(web, own).json()["confirm"] is True and _me(web) == PERSON
    assert _finish(web, own, confirmed=True).json()["ok"] and _me(web) == OTHER


@pytest.mark.parametrize("headers", [{}, {"Origin": "https://else.example"}, {"Origin": "null"},
                                     {"Origin": "https://archhub.io"}, {"Sec-Fetch-Site": "cross-site"}])
def test_only_this_origins_page_can_finish_or_confirm(browser, monkeypatch, headers):
    code = google_code(browser(), monkeypatch, PERSON)
    web = browser()
    r = _finish(web, code, confirmed=True, headers=headers)
    assert r.status_code == 403 and "set-cookie" not in r.headers
    assert _finish(web, code, confirmed=True).json()["ok"] is True     # and the refusal spent nothing


def test_a_browser_code_is_not_spendable_through_the_client_exchange(browser, monkeypatch):
    web = browser()
    code = google_code(web, monkeypatch, PERSON)
    r = web.post("/v1/auth/exchange", json={"code": code, "code_verifier": web.cookies["__Host-archhub_signin"]})
    assert r.status_code == 400 and "set-cookie" not in r.headers


# ---------------------------------------------------------------- apps

def _desktop_code(client, monkeypatch, challenge):
    use_google(monkeypatch, PERSON)
    asked = {"redirect": "http://127.0.0.1:5555/cb", "state": "pc-state", "client": "desktop"}
    if challenge:
        asked["code_challenge"] = challenge
    start = client.get("/v1/auth/google/start", params=asked)
    assert "set-cookie" not in start.headers
    state = urllib.parse.parse_qs(urllib.parse.urlparse(start.json()["auth_url"]).query)["state"][0]
    back = client.get("/v1/auth/google/callback", params={"code": "g", "state": state}, follow_redirects=False)
    sent = urllib.parse.urlparse(back.headers["location"])
    back = client.get(sent.path + "?" + sent.query, follow_redirects=False)
    landed = urllib.parse.urlparse(back.headers["location"])
    query = urllib.parse.parse_qs(landed.query)
    assert landed.netloc == "127.0.0.1:5555" and query["state"] == ["pc-state"]
    return query["code"][0]


@pytest.mark.parametrize("pkce", [True, False], ids=["desktop", "older desktop without PKCE"])
def test_the_desktop_signs_in_through_its_own_loopback(browser, monkeypatch, pkce):
    verifier, challenge = pkce_pair() if pkce else ("", "")
    code = _desktop_code(browser(), monkeypatch, challenge)
    pc = browser()                                                     # the app itself: no Origin, no cookies
    r = pc.post("/v1/auth/exchange", json={"code": code, "code_verifier": verifier})
    assert r.status_code == 200 and "set-cookie" not in r.headers      # it holds its own token; no browser is signed in
    auth = {"Authorization": "Bearer " + r.json()["token"]}
    assert pc.get("/v1/me", headers=auth).json()["email"] == PERSON
    assert pc.post("/v1/auth/refresh", headers=auth).status_code == 200


def test_a_code_an_app_started_is_left_for_the_app(browser, monkeypatch):
    verifier, challenge = pkce_pair()
    code = google_code(browser(), monkeypatch, PERSON, challenge=challenge)
    web = browser()
    r = _finish(web, code, confirmed=True)
    assert r.status_code == 409 and _me(web) is None
    assert web.post("/v1/auth/exchange", json={"code": code, "code_verifier": verifier}).status_code == 200


# ---------------------------------------------------------------- the pages keep no token

@pytest.mark.parametrize("path", ["/signin", "/auth/return?code=abcdefghijkl", "/invite?token=t", "/dashboard", "/brain"])
def test_no_page_keeps_or_reads_a_session_token(browser, path):
    page = browser().get(path).text
    assert "setItem('archhub_session_token'" not in page and "getItem('archhub_session_token'" not in page
    assert "Bearer" not in page


def test_the_invite_page_accepts_with_the_cookie_and_nothing_else_posts_with_it(browser, monkeypatch):
    web = browser()
    _finish(web, google_code(web, monkeypatch, PERSON))

    def accept(headers):
        return web.post("/v1/companies/invites/accept", json={"invite_token": "x" * 20}, headers=headers).status_code
    assert accept(OURS) not in (401, 403)                              # signed in; the invite itself is unknown
    for headers in ({}, {"Origin": "https://archhub.io"}, {"Origin": "https://else.example"}):
        assert accept(headers) == 401
    assert web.post("/v1/auth/refresh", headers=OURS).status_code == 401


# ---------------------------------------------------------------- every cookie route

def _cockpit_routes():
    """Read from the app itself, so a route added later is covered without editing this file."""
    from tests.test_one_signin_one_cloud_address import registered_routes
    import edge
    doors = edge.FOUNDER_PAGES | {"/founder/login", "/founder/logout"}
    return sorted({(method, re.sub(r"\{[^}]+\}", "x", route.path)) for route in registered_routes()
                   if route.path.startswith("/founder/") and route.path not in doors
                   for method in route.methods or () if method not in ("HEAD", "OPTIONS")})


@pytest.mark.parametrize("headers", [{}, {"Origin": "https://archhub.io"}, {"Origin": "https://baboom.archhub.io"},
                                     {"Origin": "null"}, {"Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Site": "none"},
                                     {"Origin": "https://else.example", "Sec-Fetch-Site": "same-origin"},
                                     {"Authorization": "Basic x"}])
def test_the_cockpit_cookie_is_refused_on_every_route_off_its_own_pages(browser, headers):
    import edge
    web = browser()
    web.cookies.set(edge.FOUNDER_COOKIE, _bearer(FOUNDER))
    routes = _cockpit_routes()
    assert len(routes) > 40
    answered = [(method, path) for method, path in routes
                if web.request(method, path, json=None if method == "GET" else {}, headers=headers,
                               follow_redirects=False).status_code != 403]
    assert answered == []


def test_the_cockpit_reads_queries_and_opens_from_its_own_page(browser):
    import edge
    web = browser()
    web.cookies.set(edge.FOUNDER_COOKIE, _bearer(FOUNDER))
    assert web.get("/founder/api/overview", headers=READ).status_code == 200
    asked = web.post("/founder/api/db/query", json={"sql": "SELECT COUNT(*) FROM users"}, headers=OURS)
    assert asked.json()["ok"] is True
    for headers in ({}, {"Sec-Fetch-Site": "cross-site"}):             # a bookmark, a link in a message
        assert web.get("/founder", headers=headers).status_code == 200


def test_a_bearer_client_needs_no_origin(browser):
    auth = {"Authorization": "Bearer " + _bearer(FOUNDER)}
    assert browser().get("/founder/api/overview", headers=auth).status_code == 200
    assert browser().post("/founder/api/agent-tasks/claim", headers=auth, json={}).status_code == 200


def test_the_account_cookie_reads_nothing_for_another_origin(browser):
    import edge
    web = browser()
    web.cookies.set(edge.SESSION_COOKIE, _bearer(PERSON))
    assert _me(web) == PERSON
    for headers in ({}, {"Origin": "https://baboom.archhub.io"}, {"Sec-Fetch-Site": "same-site"}, {"Sec-Fetch-Site": "none"}):
        assert web.get("/v1/me", headers=headers).status_code == 401
        assert web.get("/v1/offer", headers=headers).status_code == 200   # public routes stay public


def test_other_cookies_survive_and_plain_http_is_not_this_origin_on_the_server(monkeypatch):
    import asyncio
    import edge
    seen = []

    async def app(scope, receive, send):
        seen.append(dict(scope["headers"]).get(b"cookie"))

    def ask(headers):
        asyncio.run(edge.AccountCookies(app)(
            {"type": "http", "method": "GET", "path": "/oauth/authorize", "headers": headers}, None, None))
        return seen[-1]
    jar = b"a=1; __Host-archhub_session=s; __Host-archhub_mcp_consent=c; __Host-founder_session=f"
    kept = b"a=1; __Host-archhub_mcp_consent=c"
    assert ask([(b"cookie", jar)]) == kept
    monkeypatch.setenv("FLY_APP_NAME", "x")
    host = (b"host", b"api.archhub.io")
    assert ask([host, (b"origin", b"http://api.archhub.io"), (b"cookie", jar)]) == kept
    assert ask([host, (b"origin", b"https://api.archhub.io"), (b"cookie", jar)]) == jar


# ---------------------------------------------------------------- the Cockpit's door and pages

def _claim_code(client, email):
    minted = client.post("/founder/api/browser-code", headers={"Authorization": "Bearer " + _bearer(email)})
    return minted.json()["claim_url"].split("code=", 1)[1]


def test_a_cockpit_link_never_swaps_the_founder_account_without_asking(browser):
    web = browser()
    assert web.get("/founder/claim?code=" + _claim_code(web, FOUNDER), follow_redirects=False).status_code == 303
    held = web.cookies["__Host-founder_session"]
    code = _claim_code(web, SECOND)
    asked = web.get("/founder/claim?code=" + code, follow_redirects=False)
    assert asked.status_code == 200 and FOUNDER in asked.text and SECOND in asked.text
    assert web.cookies["__Host-founder_session"] == held
    assert web.post("/founder/claim", data={"code": code}, headers={"Origin": "https://else.example"},
                    follow_redirects=False).status_code == 403
    assert web.post("/founder/claim", data={"code": code}, headers=OURS, follow_redirects=False).status_code == 303
    assert web.cookies["__Host-founder_session"] != held


def test_the_cockpit_page_runs_only_its_own_script(browser):
    r = browser().get("/founder", headers={"Authorization": "Bearer " + _bearer(FOUNDER)})
    csp = r.headers["content-security-policy"]
    script = re.search(r"<script>(.*?)</script>", r.text, re.S).group(1)
    assert "script-src 'sha256-%s';" % base64.b64encode(hashlib.sha256(script.encode()).digest()).decode() in csp
    assert "frame-ancestors 'none'" in csp and "connect-src 'self'" in csp and "https:" not in csp
    assert r.text.count("<script") == 1 and not re.search(r"<[^>]+\son(click|error|load|input|submit)=", r.text)


def test_the_upgrade_page_shows_a_plan_name_as_text(browser):
    page = browser().get("/upgrade", params={"tier": "<img src=x onerror=1>"}).text
    assert "<img" not in page.lower() and "&lt;" in page


# ---------------------------------------------------------------- the operator review

def test_the_review_reads_what_is_stored_and_changes_nothing(tmp_path):
    import db
    import session_review
    person = db.get_or_create_user(PERSON)
    shell = tmp_path / "replicas" / person["id"] / "studio_shell"
    shell.mkdir(parents=True)
    (shell / "index.json").write_text('{"/studio/a.js": {"sha256": "x"}}', encoding="utf-8")
    db.log_founder_action(actor=FOUNDER, command="q", action="db.query", target=None, result='{"sql":"SELECT 1"}', ok=True)
    found = session_review.review_store(tmp_path / "replicas")
    assert [(k["account"], k["founder"], k["paths"]) for k in found["studio_files_kept"]] == [(PERSON, False, ["/studio/a.js"])]
    assert [(a["actor"], a["action"]) for a in found["founder_actions"]] == [(FOUNDER, "db.query")]
    assert "not recorded" in found["founder_action_addresses"]
    log = ['x INFO: 203.0.113.9:0 - "POST /founder/api/db/query HTTP/1.1" 200 OK',
           'x INFO: 198.51.100.7:0 - "GET /studio/ HTTP/1.1" 200 OK', "noise"]
    seen = session_review.review_log(log, {"198.51.100.7"})
    assert [(r["address"], r["known"]) for r in seen["cockpit_calls"]] == [("203.0.113.9", False)]
    assert [(r["path"], r["known"]) for r in seen["studio_served"]] == [("/studio/", True)]
