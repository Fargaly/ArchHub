"""Every response from archhub.io and api.archhub.io carries the security headers.

Self-audit res-095 (task cceeb493) found both hosts sent none. The cloud app adds
them in one middleware; the website's Caddy serves the same values. The cloud
side is played through its real routes: the door (/), an API route (/healthz)
and the Cockpit page (/founder, signed in as the founder and signed out).

Run: python -m pytest 13.COCKPIT-CLOUD/cloud_backend/tests/test_every_response_carries_security_headers.py -q
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

FOUNDER = "founder.desktop@example.test"
WEBSITE = Path(__file__).resolve().parents[3] / "12.WEBSITE" / "build_site.py"
REQUIRED = ("strict-transport-security", "x-content-type-options", "referrer-policy",
            "x-frame-options", "permissions-policy", "content-security-policy")


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app, raise_server_exceptions=False)


def _founder() -> dict:
    import db
    user = db.get_or_create_user(FOUNDER)
    return {"Authorization": "Bearer " + db.issue_token(user["id"])}


def _assert_headers(response, *, own_policy=False):
    h = response.headers
    for name in REQUIRED:
        assert h.get(name), f"{response.request.url.path} is missing {name}"
    assert "max-age=31536000" in h["strict-transport-security"]
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "DENY"
    csp = h["content-security-policy"]
    if own_policy:  # the Cockpit pages name their own script and load nothing from elsewhere
        for directive in ("default-src 'none'", "script-src 'sha256-", "frame-ancestors 'none'",
                          "object-src 'none'", "base-uri 'none'"):
            assert directive in csp, directive
        assert "https:" not in csp
        return
    for directive in ("default-src 'self'", "frame-ancestors 'none'", "object-src 'none'",
                      "base-uri 'self'"):
        assert directive in csp, directive
    # What the pages load (live inventory): BABOOM companion, GitHub release
    # reads, the account API, Meta's SDK on the WhatsApp link page, Google fonts.
    for origin in ("https://baboom.archhub.io", "https://api.github.com",
                   "https://api.archhub.io", "https://connect.facebook.net",
                   "https://fonts.googleapis.com", "https://fonts.gstatic.com"):
        assert origin in csp, origin


@pytest.mark.parametrize("path", ["/", "/healthz", "/founder"])
def test_cloud_routes_carry_headers(client, path):
    _assert_headers(client.get(path, follow_redirects=False))


def test_signed_in_cockpit_page_carries_headers(client):
    r = client.get("/founder", headers=_founder())
    assert r.status_code == 200 and "<script>" in r.text
    _assert_headers(r, own_policy=True)


def test_website_serves_the_same_headers():
    spec = importlib.util.spec_from_file_location("archhub_build_site", WEBSITE)
    site = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(site)
    import main
    assert site.SECURITY_HEADERS == main.SECURITY_HEADERS
    caddy = site.CADDYFILE
    for name, value in site.SECURITY_HEADERS.items():
        assert f'{name} "{value}"' in caddy, name
    # Pages and the 404 page both get them.
    assert caddy.count("import security_headers") == 2
