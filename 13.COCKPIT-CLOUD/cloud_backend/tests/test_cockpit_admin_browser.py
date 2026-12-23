"""The Cockpit admin panel in a real browser (founder: "Cockpit = admin panel (users, community, billing, feedback),
not a dashboard"; "Cockpit like the app").

The real server (uvicorn on main.app) serves /founder to a real Chromium signed in with the founder's cookie. The
court reads what the founder sees: the app's 64px rail with the four admin sections, each section drawn from the
server's own rows (the seeded person and feedback appear, nothing else), and every part that is not built drawn with
the app's one dashed "soon" chip on a control that cannot be pressed.

Run: python -m pytest cloud_backend/tests/test_cockpit_admin_browser.py -q
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

FOUNDER = "founder.desktop@example.test"
PERSON = "architect.two@studio.example"


def _launch(pw):
    """Playwright's own Chromium; on a machine whose cache holds another build, that build's chrome.exe."""
    try:
        return pw.chromium.launch()
    except sync_api.Error:
        root = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or Path.home() / "AppData/Local/ms-playwright")
        found = sorted(root.glob("chromium-*/chrome-win64/chrome.exe")) + sorted(root.glob("chromium-*/chrome-linux*/chrome"))
        if not found:
            raise
        return pw.chromium.launch(executable_path=str(found[-1]))


@pytest.fixture
def cockpit():
    import uvicorn
    import db
    import feedback
    import main
    person = db.get_or_create_user(PERSON)
    feedback.submit(person["id"], "Export to PDF loses the title block", "bug")
    token = db.issue_token(db.get_or_create_user(FOUNDER)["id"])
    server = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started, "uvicorn did not start"
    base = "http://127.0.0.1:%d" % server.servers[0].sockets[0].getsockname()[1]
    with sync_api.sync_playwright() as pw:
        browser = _launch(pw)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.goto(base + "/founder/claim?code=" + db.issue_code(db.user_for_token(token)["id"], ""))  # the app's link
        page.goto("about:blank")  # so each test loads the Cockpit afresh
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        try:
            yield page, base, errors
        finally:
            browser.close()
            server.should_exit = True
            thread.join(timeout=15)


def _soon(page, selector):
    """A part that is not built: drawn, its controls inert, with the app's one dashed chip saying it comes soon."""
    el = page.locator(selector)
    sync_api.expect(el).to_be_visible()
    assert el.get_attribute("aria-disabled") == "true"
    assert el.locator(".soon-part").get_attribute("inert") is not None, selector + " can be pressed"
    chip = el.locator(".soonchip")
    sync_api.expect(chip).to_be_visible()
    assert "soon" in chip.inner_text().lower()
    assert chip.evaluate("e => getComputedStyle(e).borderStyle") == "dashed", "not the app's dashed chip"


def test_the_four_admin_sections_read_real_rows_and_show_unbuilt_parts_as_coming_soon(cockpit):
    page, base, errors = cockpit
    page.goto(base + "/founder#users")
    rail = page.locator("nav.app-rail")
    assert rail.evaluate("e => e.getBoundingClientRect().width") == 64       # the app's rail
    for label in ("Users", "Community", "Billing", "Feedback"):
        sync_api.expect(rail.locator("button.nv[aria-label='%s']" % label)).to_be_visible()

    # Users: the seeded person, from /founder/api; the drawer shows the timed plan and grant as not built
    row = page.locator("tr.go", has_text=PERSON)
    sync_api.expect(row).to_be_visible()
    row.locator("td").nth(1).click()
    sync_api.expect(page.locator("aside.dr.on")).to_be_visible()
    _soon(page, "aside.dr [data-soon='timed']")
    page.locator("aside.dr button[aria-label='Close']").click()
    sync_api.expect(page.locator("aside.dr.on")).to_have_count(0)

    # Billing: what each office paid for is not recorded yet
    rail.locator("button.nv[aria-label='Billing']").click()
    sync_api.expect(page.locator(".ph h1", has_text="Billing")).to_be_visible()
    _soon(page, ".tabs [data-soon='sales']")

    # Community: its own review queue tab, empty because nothing is waiting
    rail.locator("button.nv[aria-label='Community']").click()
    sync_api.expect(page.locator(".tabs button", has_text="Review queue")).to_be_visible()
    sync_api.expect(page.locator(".q .empty")).to_contain_text("Nothing waits")

    # Feedback: the seeded row; the desktop app does not send here yet
    rail.locator("button.nv[aria-label='Feedback']").click()
    sync_api.expect(page.locator(".qi .txt", has_text="Export to PDF loses the title block")).to_be_visible()
    _soon(page, "[data-soon='appfeedback']")
    assert errors == [], errors

def _returned(page, base, monkeypatch, email):
    """Sign in with Google in this browser as far as the one-time code; the return address it is sent to."""
    from urllib.parse import parse_qs, urlparse
    from tests.google_signin import use_google
    use_google(monkeypatch, email)
    page.goto(base + "/signin")
    url = page.evaluate("async () => (await (await fetch('/v1/auth/google/start')).json()).auth_url")
    back = page.request.get(base + "/v1/auth/google/callback", max_redirects=0,
                            params={"code": "g", "state": parse_qs(urlparse(url).query)["state"][0]})
    return base + "/auth/return?" + urlparse(back.headers["location"]).query


def test_a_person_signs_in_and_another_browser_is_asked_first(cockpit, monkeypatch):
    page, base, errors = cockpit
    page.goto(_returned(page, base, monkeypatch, PERSON))
    sync_api.expect(page.locator("#card h1")).to_have_text("You're signed in.")
    page.goto(base + "/dashboard")
    sync_api.expect(page.locator("#dash")).to_contain_text(PERSON)
    assert page.evaluate("localStorage.getItem('archhub_session_token')") is None

    link = _returned(page, base, monkeypatch, "other@studio.example")   # started here, opened on another device
    other = page.context.browser.new_context().new_page()
    other.goto(link)
    sync_api.expect(other.locator("#card h1")).to_have_text("Sign in as other@studio.example?")
    page.goto(link)                                                    # and here it never swaps the account by itself
    sync_api.expect(page.locator("#card")).to_contain_text("This browser is signed in as " + PERSON)
    other.get_by_text("Continue as other@studio.example").click()
    sync_api.expect(other.locator("#card h1")).to_have_text("You're signed in.")
    page.goto(base + "/dashboard")
    sync_api.expect(page.locator("#dash")).to_contain_text(PERSON)
    assert errors == []
