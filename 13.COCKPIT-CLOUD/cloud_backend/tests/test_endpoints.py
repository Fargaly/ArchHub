"""End-to-end HTTP tests via FastAPI TestClient."""
from __future__ import annotations

import base64
import hashlib

import pytest

from tests.google_signin import google_code, google_sign_in


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app)


def _pkce_pair():
    import secrets
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return verifier, challenge


class TestHealthCheck:
    def test_healthz(self, client):
        r = client.get("/healthz")
        assert r.status_code == 200
        assert r.json()["ok"] is True


class TestAuthFlow:
    def test_google_sign_in_then_exchange(self, client, monkeypatch):
        verifier, challenge = _pkce_pair()
        code = google_code(client, monkeypatch, "flow@studio.com",
                           challenge=challenge)
        r2 = client.post("/v1/auth/exchange", json={
            "code": code,
            "code_verifier": verifier,
        })
        assert r2.status_code == 200
        body = r2.json()
        assert body["token"].startswith("ah_live_")
        assert body["plan"] == "trial"
        assert body["expires_at"] > 0

    def test_exchange_with_bad_verifier_rejected(self, client, monkeypatch):
        _, challenge = _pkce_pair()
        code = google_code(client, monkeypatch, "badverifier@studio.com",
                           challenge=challenge)
        r = client.post("/v1/auth/exchange", json={
            "code": code,
            "code_verifier": "completely-wrong-verifier-value-but-long-enough",
        })
        assert r.status_code == 400


class TestWebsiteAccountSignIn:
    """archhub.io sign-in ends signed in on archhub.io/account/ (2026-11-27)."""

    def test_next_account_returns_to_account_page(self, client):
        page = client.get("/signin?next=account").text
        assert 'const AFTER = "https://archhub.io/account/"' in page
        assert 'const AFTER = ""' in client.get("/signin?next=https://evil.com").text
        finisher = client.get("/auth/return?code=abc").text
        assert 'back === "https://archhub.io/account/"' in finisher

    def test_browser_session_cookie_reads_account_and_never_posts(self, monkeypatch):
        from fastapi.testclient import TestClient
        import main
        web = TestClient(main.app, base_url="https://testserver")
        code = google_code(web, monkeypatch, "websignin@studio.com")
        web.headers.update({"Origin": "https://testserver"})
        r = web.post("/auth/return", json={"code": code})
        assert r.status_code == 200 and "token" not in r.json()
        token = web.cookies["__Host-archhub_session"]
        cookie = r.headers["set-cookie"].lower()
        assert "archhub_session=" in cookie and "httponly" in cookie
        assert "secure" in cookie and "samesite=lax" in cookie
        me = web.get("/v1/me")
        assert me.status_code == 200 and me.json()["email"] == "websignin@studio.com"
        assert web.get("/v1/me").status_code == 200  # a refresh keeps the session
        # The cookie never stands in for the bearer on a POST.
        assert web.post("/v1/auth/refresh").status_code == 401
        web.post("/v1/auth/logout", headers={"Authorization": "Bearer " + token})
        assert web.get("/v1/me").status_code == 401


class TestMeEndpoint:
    def test_me_requires_auth(self, client):
        r = client.get("/v1/me")
        assert r.status_code == 401

    def test_me_with_invalid_token(self, client):
        r = client.get("/v1/me",
                        headers={"Authorization": "Bearer wrong"})
        assert r.status_code == 401

    def test_me_returns_plan_and_quota(self, client, monkeypatch):
        token = google_sign_in(client, monkeypatch, "me@studio.com")
        r = client.get("/v1/me",
                        headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 200
        body = r.json()
        assert body["email"] == "me@studio.com"
        assert body["plan"] == "trial"
        assert body["remaining_messages"] > 0


class TestBilling:
    def test_checkout_requires_auth(self, client):
        r = client.post("/v1/billing/checkout", json={"tier": "solo"})
        assert r.status_code == 401

    def test_checkout_unknown_tier_rejected(self, client, monkeypatch):
        token = google_sign_in(client, monkeypatch, "bill@studio.com")
        r = client.post("/v1/billing/checkout", json={"tier": "enterprise"},
                          headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 400


class TestSigninLanding:
    def test_signin_page_renders(self, client):
        r = client.get("/signin?challenge=abc123&redirect=http://127.0.0.1:5555/cb")
        assert r.status_code == 200
        assert "Sign in" in r.text
        assert "abc123" in r.text
        assert "127.0.0.1:5555" in r.text
        # One button: Google. No email form, no email sign-in call.
        assert "Continue with Google" in r.text
        assert "/v1/auth/google/start" in r.text
        assert "type='email'" not in r.text
        assert "/v1/auth/register" not in r.text


class TestAuthReturn:
    def test_redirects_to_desktop_with_code(self, client):
        r = client.get(
            "/auth/return?code=test_code&redirect=http://127.0.0.1:5555/cb",
            follow_redirects=False,
        )
        assert r.status_code == 302
        assert "127.0.0.1:5555/cb" in r.headers["location"]
        assert "code=test_code" in r.headers["location"]

    def test_no_redirect_shows_confirmation(self, client):
        r = client.get("/auth/return?code=test_code")
        assert r.status_code == 200
        assert "signed in" in r.text.lower()

    # ── Cross-domain WEBSITE return (founder 2026-06-22) ──────────────
    def test_accepts_allowlisted_website_origin(self, client):
        """An allowlisted website origin (archhub.io) is honoured: the
        code is bounced to {origin}/signin?code=… so the website finishes
        the exchange and the user lands signed-in ON the website."""
        r = client.get(
            "/auth/return?code=abc123&redirect=https://archhub.io",
            follow_redirects=False,
        )
        assert r.status_code == 302
        loc = r.headers["location"]
        assert loc.startswith("https://archhub.io/signin?code=abc123")

    def test_accepts_second_allowlisted_website_origin(self, client):
        r = client.get(
            "/auth/return?code=abc123&redirect=https://archhub-web.fly.dev",
            follow_redirects=False,
        )
        assert r.status_code == 302
        assert r.headers["location"].startswith(
            "https://archhub-web.fly.dev/signin?code=abc123")

    def test_rejects_arbitrary_external_host(self, client):
        """A non-allowlisted host is NOT an open redirect — rejected 400,
        never bounced (the one-time code must never leak off-allowlist)."""
        r = client.get(
            "/auth/return?code=abc123&redirect=https://evil.com",
            follow_redirects=False,
        )
        assert r.status_code == 400

    def test_rejects_protocol_relative_evil(self, client):
        """"//evil.com" has no scheme/host of its own — must be rejected,
        not reinterpreted by the browser as a redirect to evil.com."""
        r = client.get(
            "/auth/return?code=abc123&redirect=//evil.com",
            follow_redirects=False,
        )
        assert r.status_code == 400

    def test_rejects_lookalike_subdomain(self, client):
        """A suffix/lookalike host ("archhub.io.evil.com") is an EXACT-match
        miss — rejected, proving the allowlist is not a substring check."""
        r = client.get(
            "/auth/return?code=abc123&redirect=https://archhub.io.evil.com",
            follow_redirects=False,
        )
        assert r.status_code == 400


class TestWebsiteReturnGuard:
    """Unit-level checks on the fixed website-origin allowlist guard +
    its use in the Google start route (open-redirect defence)."""

    def test_guard_accepts_allowlisted(self):
        import main
        assert main._website_return_origin("https://archhub.io") == \
            "https://archhub.io"
        assert main._website_return_origin("https://archhub.io/anything") == \
            "https://archhub.io"
        assert main._website_return_origin(
            "https://archhub-web.fly.dev") == "https://archhub-web.fly.dev"

    def test_guard_rejects_evil_and_relative(self):
        import main
        for bad in ("https://evil.com", "//evil.com",
                    "https://archhub.io.evil.com", "http://archhub.io",
                    "javascript:alert(1)", "", "/signin"):
            assert main._website_return_origin(bad) == "", bad

    def test_google_start_accepts_website_origin(self, client):
        """Google start tolerates an allowlisted website origin as redirect
        (so the website's Google sign-in returns home). With Google login
        unconfigured it 503s AFTER passing the redirect guard — proving the
        guard did not 400 the allowlisted origin."""
        r = client.get(
            "/v1/auth/google/start?redirect=https://archhub.io")
        # 503 (unconfigured) means the redirect guard PASSED; a 400 would
        # mean it was rejected as not-allowed.
        assert r.status_code in (503, 200)

    def test_google_start_rejects_evil_redirect(self, client):
        r = client.get(
            "/v1/auth/google/start?redirect=https://evil.com")
        assert r.status_code == 400
        assert r.json()["detail"]["error"] == "google_redirect_not_allowed"


class TestDashboardPage:
    """Customer admin dashboard — GET /dashboard (roadmap #P2)."""

    def test_dashboard_renders(self, client):
        r = client.get("/dashboard")
        assert r.status_code == 200
        assert "text/html" in r.headers["content-type"]
        assert "Your ArchHub account" in r.text

    def test_dashboard_reads_account_endpoints(self, client):
        # The page is self-contained — it drives the existing account
        # APIs client-side rather than adding new ones.
        r = client.get("/dashboard")
        for endpoint in ("/v1/auth/google/start", "/v1/me",
                          "/v1/companies/mine"):
            assert endpoint in r.text
