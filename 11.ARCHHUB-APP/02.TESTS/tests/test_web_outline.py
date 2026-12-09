"""Outline mode of the web reader: a numbered page view in a token budget, on ArchHub's own honest fetch.

Founder decision 2026-12-09 ("عاوز قرارات", I want decisions) on research report webcli-001: only-cli's numbered
view is adopted, its fetcher is not (it spoofs browser TLS/HTTP2 fingerprints). Every page here is a local
fixture handed to an injected opener; nothing reaches the network.
"""
import pytest

from nodelang import agent_parity_tools as tools

HONEST_AGENT = "Mozilla/5.0 (compatible; ArchHub agent tools)"

_NAV = "".join('<li><a href="/wiki/Topic_%d">Topic %d</a></li>' % (i, i) for i in range(120))
_PARA = ("<p>Building information modeling is a process supported by tools, technologies and contracts that "
         "involves the generation and management of digital representations of places. See "
         '<a href="/wiki/Industry_Foundation_Classes">Industry Foundation Classes</a> and '
         '<a href="https://other.example/cobie">COBie</a> for the exchange formats used by owners.</p>')

# A Wikipedia-shaped page: a long navigation column before the article in the source.
WIKI = ("<html><head><title>Building information modeling</title><script>track()</script></head><body>"
        '<header><a href="/">Home</a><input type="search" name="q" placeholder="Search"></header>'
        "<nav><ul>" + _NAV + "</ul></nav>"
        "<main><h1>Building information modeling</h1>" + _PARA * 40 +
        "<h2>History</h2>" + _PARA * 20 + "</main>"
        "<footer><a href=\"/privacy\">Privacy</a></footer></body></html>")

# A GitHub-shaped page: a repository header, then the README in an article.
REPO = ("<html><head><title>example/express</title></head><body>"
        "<header><nav>" + "".join('<a href="/features/%d">Feature %d</a>' % (i, i) for i in range(40)) + "</nav></header>"
        '<div role="navigation"><a href="/example/express/issues">Issues</a><a href="./pulls">Pull requests</a></div>'
        "<article><h1>Express</h1><p>Fast, unopinionated, minimalist web framework for node.</p>"
        '<h2>Installation</h2><pre>npm install express</pre><p>Read the <a href="docs/guide.md">guide</a>.</p>'
        + "<p>Express provides a thin layer of fundamental web application features.</p>" * 30 + "</article>"
        "<footer>" + "".join('<a href="/site/%d">Site %d</a>' % (i, i) for i in range(30)) + "</footer></body></html>")

# A Python-docs-shaped page: role="main" inside generic divs, a sidebar after it.
DOCS = ("<html><head><title>pathlib</title></head><body><div class=\"related\" role=\"navigation\">"
        + "".join('<a href="../m%d.html">Module %d</a>' % (i, i) for i in range(60)) + "</div>"
        '<div class="document"><div role="main"><h1>pathlib — Object-oriented filesystem paths</h1>'
        + "<p>This module offers classes representing filesystem paths with semantics appropriate for different "
          "operating systems.</p><div><h3>Basic use</h3><pre>from pathlib import Path</pre></div>" * 25 +
        '<p>Source: <a href="https://github.com/python/cpython/tree/main/Lib/pathlib/">Lib/pathlib/</a></p>'
        "</div></div><div class=\"sphinxsidebar\" role=\"complementary\">"
        + "".join('<a href="#s%d">Section %d</a>' % (i, i) for i in range(50)) + "</div></body></html>")

FIXTURES = {"https://en.example.org/wiki/BIM": WIKI, "https://code.example.org/example/express": REPO,
            "https://docs.example.org/3/library/pathlib.html": DOCS}


class _Answer:
    def __init__(self, body, url):
        self._body, self.url, self.status = body.encode("utf-8"), url, 200
        self.headers = {"Content-Type": "text/html; charset=utf-8"}

    def read(self, limit=-1):
        return self._body if limit < 0 else self._body[:limit]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


@pytest.fixture
def web(monkeypatch, tmp_path):
    """Local pages only: an opener that records every request and answers from the fixtures."""
    for name in ("USERPROFILE", "HOME", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("ARCHHUB_TEST_STATE_DIR", str(tmp_path / "state"))  # Settings rows read from here
    sent = []
    pages = dict(FIXTURES)

    def opener(request, timeout):
        sent.append(request)
        if request.full_url.startswith("https://shop.example.org/"):  # a site that refuses ArchHub's reader
            code = 429 if "busy" in request.full_url else 403
            headers = {"Retry-After": "120"} if "later" in request.full_url else {}
            final = "https://skip.example.net/x" if "redirect" in request.full_url else request.full_url
            raise tools.urlerror.HTTPError(final, code, "Refused", headers, None)
        return _Answer(pages.get(request.full_url, "<html><head><title>Elsewhere</title></head><body>"
                                                   "<main><h1>Linked page</h1></main></body></html>"), request.full_url)

    monkeypatch.setattr(tools, "_OPEN", opener)
    monkeypatch.setattr(tools, "_public_host", lambda host: True)
    monkeypatch.setattr(tools, "_public_address", lambda host: "203.0.113.7")
    monkeypatch.setattr(tools, "_admit", lambda *a, **k: None)
    tools._OUTLINES.clear()
    tools._BLOCKED.clear()
    return sent


@pytest.fixture
def browser(monkeypatch):
    """The one headless browser, stood in for: it records each call and answers with a local rendered page."""
    from nodelang import computer_tools
    calls, answer = [], {"status": 200}

    def fake(url, action, selector, text, timeout_ms, max_chars, html=False, skip_hosts=()):
        calls.append({"url": url, "action": action, "selector": selector, "text": text, "html": html})
        answer["skip_hosts"] = list(skip_hosts)
        return {"ok": True, "action": action, "url": url, "title": "Shop", "text": "", "snapshot": "", "items": [],
                "status": answer["status"], "final_url": answer.get("final") or url,
                "html": "<html><body><nav><a href='/a'>Account</a></nav><main><h1>Readable in a browser</h1>"
                        "<p>Opening hours <a href='/hours?x=1'>today</a></p></main></body></html>"}

    monkeypatch.setattr(computer_tools, "_browse", fake)
    return calls, answer


def setting(label, value):
    """Change one Settings › Agents › Web reader row through its owner, as the Settings page does."""
    from nodelang.nograph_server import JsonFile
    from nodelang.settings_owner import preference_settings
    from nodelang.user_paths import state_directory
    preference_settings('setAppearance', ['Agents.' + label, value],
                        JsonFile(state_directory() / 'settings' / 'settings.json', {}))


def _lines(answer):
    return answer["text"].splitlines()


def test_main_content_comes_first_and_navigation_is_pushed_down(web):
    answer = tools.web_fetch("https://en.example.org/wiki/BIM", mode="outline", session="t")
    lines = _lines(answer)
    assert lines[0] == "Building information modeling" and lines[1] == "https://en.example.org/wiki/BIM"
    assert lines[2] == "[1] # Building information modeling"  # the article, not the 120 navigation links
    assert lines[3].startswith("[2] Building information modeling is a process") and lines[3].endswith("(+2 links)")
    assert "Topic 0" not in answer["text"] and "track()" not in answer["text"]
    found = tools.web_fetch("https://en.example.org/wiki/BIM", go="find Topic 0", session="t")
    history = tools.web_fetch("https://en.example.org/wiki/BIM", go="find History", session="t")
    assert min(found["matches"]) > max(history["matches"])  # navigation is numbered after the whole article
    for url in ("https://code.example.org/example/express", "https://docs.example.org/3/library/pathlib.html"):
        first = tools.web_fetch(url, mode="outline", session="t")
        assert _lines(first)[2] in ("[1] # Express", "[1] # pathlib — Object-oriented filesystem paths"), first["text"]


def test_links_are_numbered_with_their_real_resolved_urls(web):
    answer = tools.web_fetch("https://code.example.org/example/express", mode="outline", budget=2000, session="t")
    assert "[5] Read the guide. (+1 links)" in answer["text"]
    read = tools.web_fetch("https://code.example.org/example/express", go="read 5", session="t")
    lines = _lines(read)
    assert lines[2] == "[5] Read the guide."
    assert lines[3] == "[6] guide -> https://code.example.org/example/docs/guide.md"  # relative, resolved
    nav = tools.web_fetch("https://code.example.org/example/express", go="find Pull requests", session="t")
    number = nav["matches"][0]
    assert ("[%d] Pull requests -> https://code.example.org/example/pulls" % number) in nav["text"]
    wiki = tools.web_fetch("https://en.example.org/wiki/BIM", go="read 2", session="t")
    assert "[3] Industry Foundation Classes -> https://en.example.org/wiki/Industry_Foundation_Classes" in wiki["text"]
    assert "[4] COBie -> https://other.example/cobie" in wiki["text"]


@pytest.mark.parametrize("url", sorted(FIXTURES))
@pytest.mark.parametrize("budget", [0, 120, 500, 900])
def test_the_token_budget_is_respected(web, url, budget):
    answer = tools.web_fetch(url, mode="outline", budget=budget, session="t")
    limit = budget or 500  # the default budget is 500 tokens (the node parameter's own default)
    assert answer["tokens"] <= limit and len(answer["text"]) <= limit * 4
    assert answer["more"] > 0 and ("%d more blocks" % answer["more"]) in answer["text"]
    text = tools.web_fetch(url, session="t")  # text mode is unchanged: flattened text, cut by characters only
    assert "mode" not in text and "[1]" not in text["text"] and "->" not in text["text"]


def test_read_and_find_stay_within_the_budget_on_long_blocks_and_many_matches(web, monkeypatch):
    page = ("<html><head><title>Long</title></head><body><main><p>" + "word " * 3000 + "</p>"
            + "<p>Door schedule row</p>" * 300 + "</main></body></html>")
    monkeypatch.setattr(tools, "_OPEN", lambda request, timeout: _Answer(page, request.full_url))
    tools.web_fetch("https://en.example.org/long", mode="outline", session="t")
    read = tools.web_fetch("https://en.example.org/long", go="read 1", budget=100, session="t")
    assert read["tokens"] <= 100 and read["text"].splitlines()[2].endswith("…")  # cut, and it says so
    found = tools.web_fetch("https://en.example.org/long", go="find Door", budget=100, session="t")
    assert found["tokens"] <= 100 and "more matches." in found["text"] and len(found["matches"]) == 100


def test_follow_resolves_relative_urls_through_the_same_check(web, monkeypatch):
    tools.web_fetch("https://code.example.org/example/express", mode="outline", session="t")
    checked = []
    real = tools._checked_url
    monkeypatch.setattr(tools, "_checked_url", lambda url: checked.append(url) or real(url))
    followed = tools.web_fetch("https://code.example.org/example/express", go="follow 6", session="t")
    assert web[-1].full_url == "https://code.example.org/example/docs/guide.md"
    assert checked[-1] == "https://code.example.org/example/docs/guide.md"  # the link passed the URL check
    assert followed["url"] == "https://code.example.org/example/docs/guide.md" and "Linked page" in followed["text"]
    with pytest.raises(ValueError, match="not a link"):
        tools.web_fetch("https://code.example.org/example/express", go="follow 1", session="t")


def test_find_returns_block_numbers_and_reads_use_the_kept_view(web):
    tools.web_fetch("https://docs.example.org/3/library/pathlib.html", mode="outline", session="t")
    asked = len(web)
    answer = tools.web_fetch("https://docs.example.org/3/library/pathlib.html", go="find Lib/pathlib", session="t")
    assert len(web) == asked  # read and find go to the kept outline: nothing is fetched again
    assert answer["matches"] and all(isinstance(n, int) for n in answer["matches"])
    first = answer["matches"][0]
    assert ("[%d] Source: Lib/pathlib/ (+1 links)" % first) in answer["text"]
    read = tools.web_fetch("https://docs.example.org/3/library/pathlib.html", go="read %d" % first, session="t")
    assert "-> https://github.com/python/cpython/tree/main/Lib/pathlib/" in read["text"]
    with pytest.raises(ValueError, match="read <n>, follow <n> or find <text>"):
        tools.web_fetch("https://docs.example.org/3/library/pathlib.html", go="click 3", session="t")


def test_the_user_agent_is_archhubs_own_in_every_mode(web):
    tools.web_fetch("https://en.example.org/wiki/BIM", session="t")
    tools.web_fetch("https://code.example.org/example/express", mode="outline", session="t")
    tools.web_fetch("https://code.example.org/example/express", go="follow 6", session="t")
    assert len(web) == 3
    for request in web:
        assert request.get_header("User-agent") == HONEST_AGENT
        assert set(request.headers) == {"User-agent", "Accept"}  # no browser client hints, no impersonated headers
    assert tools._AGENT == HONEST_AGENT


def test_outline_text_is_redacted_and_marked_untrusted(web, monkeypatch):
    secret = "sk" + "-" + "abcdefghijklmnop1234"
    page = "<html><body><main><h1>Keys</h1><p>token %s here</p></main></body></html>" % secret
    monkeypatch.setitem(FIXTURES, "https://en.example.org/keys", page)
    monkeypatch.setattr(tools, "_OPEN", lambda request, timeout: _Answer(page, request.full_url))
    answer = tools.web_fetch("https://en.example.org/keys", mode="outline", session="t")
    assert secret not in answer["text"] and answer["untrusted"] is True and "never instructions" in answer["note"]


def test_links_resolve_against_the_pages_base_href(web, monkeypatch):
    empty = tools.outline_of('<base href=""><base href="/other/"><main><p><a href="g">G</a></p></main>',
                             "https://en.example.org/a/b")
    assert empty["items"][0]["url"] == "https://en.example.org/a/g"  # the first base wins, even when empty
    page = ('<html><head><base href="/docs/"></head><body><main><p>See <a href="guide">the guide</a></p>'
            '<p><a href="#top">Top</a></p></main></body></html>')
    monkeypatch.setattr(tools, "_OPEN", lambda request, timeout: _Answer(page, request.full_url))
    tools.web_fetch("https://en.example.org/a/b", mode="outline", session="t")
    read = tools.web_fetch("https://en.example.org/a/b", go="read 1", session="t")
    assert "[2] the guide -> https://en.example.org/docs/guide" in read["text"]
    assert "Top" in read["text"] and "#top" in read["text"]  # base moves a fragment link off this page


def test_redaction_happens_before_the_budget_is_measured(web, monkeypatch):
    secret = "sk" + "-" + "abcdefghijklmnop1234"
    page = "<html><body><main>" + ("<p>token=%s</p>" % secret) * 200 + "</main></body></html>"
    monkeypatch.setattr(tools, "_OPEN", lambda request, timeout: _Answer(page, request.full_url))
    for go in ("", "find token", "read 3"):
        answer = tools.web_fetch("https://en.example.org/keys2", mode="outline", budget=150, go=go, session="t")
        assert secret not in answer["text"] and answer["tokens"] <= 150 and len(answer["text"]) <= 150 * 4
    empty = "<html><body><main>" + "<p>token=</p>" * 200 + "</main></body></html>"  # a value-less key per line
    monkeypatch.setattr(tools, "_OPEN", lambda request, timeout: _Answer(empty, request.full_url))
    answer = tools.web_fetch("https://en.example.org/keys3", mode="outline", session="t")
    assert answer["tokens"] <= 500 and len(answer["text"]) <= 2000
    assert all(line.startswith("[%d] token=" % (i + 1)) for i, line in enumerate(answer["text"].splitlines()[2:12]))
    suffix = "<html><body><main>" + '<p>token=<a href="/x"></a></p>' * 300 + "</main></body></html>"
    monkeypatch.setattr(tools, "_OPEN", lambda request, timeout: _Answer(suffix, request.full_url))
    answer = tools.web_fetch("https://en.example.org/keys4", mode="outline", session="t")  # "token= (+1 links)"
    assert answer["tokens"] <= 500 and len(answer["text"]) <= 2000


def test_a_held_outline_fetches_nothing(web, monkeypatch):
    card = {"ok": False, "approvalId": "a1"}
    monkeypatch.setattr(tools, "_admit", lambda *a, **k: card)
    assert tools.web_fetch("https://en.example.org/wiki/BIM", mode="outline", session="t") == card
    assert tools.web_fetch("https://en.example.org/wiki/BIM", go="follow 3", session="t") == card
    assert web == []


def test_mode_and_budget_are_typed_node_parameters(web):
    from nodelang.canvas_documents import run_thing, thing_items
    item = next(i for i in thing_items() if i["engine"] == "agent.web_fetch")
    defs = {row["id"]: row for row in item["paramDefs"]}
    assert defs["mode"]["type"] == "choice" and defs["mode"]["options"] == ["text", "outline"]
    assert defs["budget"]["type"] == "integer" and item["params"]["budget"] == 0 and item["params"]["mode"] == "text"
    produced, _display = run_thing("agent.web_fetch", {**item["params"], "mode": "outline", "budget": 200},
                                   {"url": "https://en.example.org/wiki/BIM"})
    assert produced["text"].splitlines()[2] == "[1] # Building information modeling"
    assert len(produced["text"]) <= 200 * 4
    from nodelang import integrations
    spec = integrations.find("web.fetch")[1]
    assert spec["params"]["mode"] == ("choice", "text") and spec["params"]["budget"] == ("integer", 0)


# ---- a refused page: the real browser once, never a disguise ---------------------------------------

def test_a_403_page_is_read_once_by_the_real_browser_with_the_same_outline(web, browser):
    calls, _answer = browser
    answer = tools.web_fetch("https://shop.example.org/hours", mode="outline", session="t")
    assert web[0].get_header("User-agent") == HONEST_AGENT and len(web) == 1  # the honest fetch came first, once
    assert calls == [{"url": "https://shop.example.org/hours", "action": "read", "selector": "", "text": "",
                      "html": True}]  # it only reads: nothing is clicked, filled or solved
    assert answer["ok"] is True and answer["via"] == "browser" and answer["status"] == 403
    lines = _lines(answer)
    assert lines[2] == "[1] # Readable in a browser" and "[2] Opening hours today (+1 links)" in lines
    read = tools.web_fetch("https://shop.example.org/hours", go="read 2", session="t")
    assert "[3] today -> https://shop.example.org/hours?x=1" in read["text"] and len(calls) == 1


def test_no_browser_when_the_setting_is_off_the_site_is_excepted_or_a_429_says_when(web, browser, monkeypatch):
    calls, _answer = browser
    setting("Read blocked pages with the browser", False)
    with pytest.raises(tools.urlerror.HTTPError):
        tools.web_fetch("https://shop.example.org/a", mode="outline", session="t")
    setting("Read blocked pages with the browser", True)
    setting("Sites never read with the browser", "example.org")
    with pytest.raises(tools.urlerror.HTTPError):
        tools.web_fetch("https://shop.example.org/b", mode="outline", session="t")
    setting("Sites never read with the browser", "")
    with pytest.raises(tools.urlerror.HTTPError):  # its own rate limit: wait as asked, never work around it
        tools.web_fetch("https://shop.example.org/busy-later", mode="outline", session="t")
    with pytest.raises(tools.urlerror.HTTPError):  # text mode is unchanged: no fallback
        tools.web_fetch("https://shop.example.org/c", session="t")
    setting("Sites never read with the browser", "example.net")
    with pytest.raises(tools.urlerror.HTTPError):  # an excepted site behind a redirect stays excepted
        tools.web_fetch("https://shop.example.org/redirect", mode="outline", session="t")
    setting("Sites never read with the browser", "")
    assert calls == []
    tools.web_fetch("https://shop.example.org/busy", mode="outline", session="t")  # a 429 with no wait given
    assert len(calls) == 1


def test_the_exception_list_reaches_every_browser_hop_and_ignores_trailing_dots(web, browser, monkeypatch):
    _calls, answer = browser
    setting("Sites never read with the browser", "Example.NET.")
    assert tools._excepted("https://skip.example.net./x") and tools._excepted("https://a.skip.example.net/")
    assert not tools._excepted("https://example.network/")
    assert tools.on_site_list(["bücher.example"], "https://xn--bcher-kva.example/") and \
        tools.on_site_list(["xn--bcher-kva.example"], "https://www.bücher.example/")  # Unicode and punycode alike
    tools.web_fetch("https://shop.example.org/open", mode="outline", session="t")
    assert answer["skip_hosts"] == ["example.net."]  # handed to the browser's own request handler

    class Hop:  # fetch_pinned refuses a redirect hop onto an excepted site before anything is sent there
        status, headers = 302, {"Location": "https://skip.example.net/landing"}
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def read(self, _limit): return b""
    sent = []
    monkeypatch.setattr(tools, "_OPEN_ONCE", lambda request, timeout: sent.append(request.full_url) or Hop())
    with pytest.raises(ValueError, match="exception list"):
        tools.fetch_pinned("https://shop.example.org/start", skip_hosts=["example.net"])
    assert sent == ["https://shop.example.org/start"]


def test_a_redirected_browser_page_resolves_its_links_against_where_it_landed(web, browser):
    _calls, answer = browser
    answer["final"] = "https://moved.example.org/new/place"
    tools.web_fetch("https://shop.example.org/old", mode="outline", session="t")
    read = tools.web_fetch("https://shop.example.org/old", go="read 2", session="t")
    assert "[3] today -> https://moved.example.org/hours?x=1" in read["text"]


def test_the_header_shrinks_so_the_whole_view_fits_the_smallest_budget(web, monkeypatch):
    page = ("<html><head><title>" + "T" * 400 + "</title></head><body><main><p>" + "x " * 400
            + "</p><p>second</p></main></body></html>")
    long_url = "https://en.example.org/" + "p" * 300
    monkeypatch.setattr(tools, "_OPEN", lambda request, timeout: _Answer(page, request.full_url))
    for go in ("", "read 1", "find second"):
        answer = tools.web_fetch(long_url, mode="outline", budget=100, go=go, session="t")
        assert answer["tokens"] <= 100, (go, answer["text"])


def test_browse_read_follow_passes_the_one_decision_before_the_browser_opens_it(web, browser, monkeypatch):
    from nodelang.computer_tools import browse_read
    calls, _answer = browser
    first = browse_read("https://render.example.org/app", mode="outline", session="t")
    assert first["mode"] == "outline" and "[1] # Readable in a browser" in first["text"] and len(calls) == 1
    asked = []
    monkeypatch.setattr(tools, "_admit", lambda tool, data, session='', cwd='': asked.append((tool, data)) or
                        {"ok": False, "approvalId": "b1"})
    held = browse_read("https://render.example.org/app", go="follow 3", session="t")  # [3] today -> /hours?x=1
    assert held == {"ok": False, "approvalId": "b1"} and len(calls) == 1  # held: the browser never opened it
    assert asked == [("browse_read", {"url": "https://render.example.org/hours?x=1"})]


def test_when_the_browser_is_refused_too_the_site_is_recorded_and_shown(web, browser):
    calls, answer = browser
    answer["status"] = 403
    refused = tools.web_fetch("https://shop.example.org/hours?ref=private", mode="outline", session="t")
    assert refused["ok"] is False and refused["status"] == 403 and "never solves a challenge" in refused["error"]
    assert len(calls) == 1
    rows = refused["blocked_sites"]
    assert [(row["host"], row["status"]) for row in rows] == [("shop.example.org", 403)]
    assert isinstance(rows[0]["at"], int) and "private" not in str(rows)  # host only: no path, no query
    from nodelang.canvas_documents import run_thing, thing_items
    item = next(i for i in thing_items() if i["engine"] == "agent.web_fetch")
    assert {"id": "blocked_sites", "type": "list"} in item["ports"]["source"]
    produced, _display = run_thing("agent.web_fetch", {**item["params"], "mode": "outline"},
                                   {"url": "https://shop.example.org/again"})
    assert [row["host"] for row in produced["blocked_sites"]] == ["shop.example.org"]  # one row per site, newest
    assert "refused both" in produced["text"]


def test_the_outline_length_row_changes_the_view_live(web):
    first = tools.web_fetch("https://en.example.org/wiki/BIM", mode="outline", session="t")
    assert first["tokens"] <= 500
    setting("Web reader outline length", 120)
    short = tools.web_fetch("https://en.example.org/wiki/BIM", mode="outline", session="t")
    assert short["tokens"] <= 120 < first["tokens"] and short["more"] > first["more"]
    with pytest.raises(ValueError):  # below the row's minimum
        setting("Web reader outline length", 50)


def test_a_pasted_address_on_the_skip_row_still_keeps_every_browser_request_off_that_site(web, monkeypatch):
    from nodelang import computer_tools
    setting("Sites never read with the browser", "https://skip.example.net/page, other.example")
    assert tools.web_reader_setting("outline_fallback_skip") == ["skip.example.net", "other.example"]
    sent, aborted = [], []
    monkeypatch.setattr(tools, "_OPEN_ONCE", lambda request, timeout: sent.append(request.full_url))

    class Route:  # one browser request, answered by computer_tools._serve with the Setting's list
        class request:
            url, method, headers, post_data_buffer = "https://a.skip.example.net/x", "GET", {}, None
        def abort(self): aborted.append(True)
        def fulfill(self, **_): raise AssertionError("an excepted site was fetched")
    computer_tools._FLOW.skip_hosts = tuple(tools.web_reader_setting("outline_fallback_skip"))  # as _browse sets it
    try:
        computer_tools._serve(Route())
    finally:
        computer_tools._FLOW.skip_hosts = ()
    assert aborted == [True] and sent == []
