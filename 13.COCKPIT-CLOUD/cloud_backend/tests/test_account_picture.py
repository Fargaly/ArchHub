"""Court: the account picture is one value, owned by the account (founder 2026-12-06).

"Why does the account panel show initials instead of the account photo ... why isn't everything
connected and propagated across the whole application?"

Google sign-in hands the `picture` claim; the account keeps it and /v1/me serves it, so every
desktop surface reads the same picture. Only an https URL on Google's image host is kept.
"""
from __future__ import annotations

import pytest

from tests.google_signin import google_sign_in

PICTURE = "https://lh3.googleusercontent.com/a/test-avatar=s96-c"


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app)


def _me(client, token):
    r = client.get("/v1/me", headers={"Authorization": "Bearer " + token})
    assert r.status_code == 200, r.text
    return r.json()


def test_google_picture_is_kept_on_the_account_and_served_by_me(client, monkeypatch):
    token = google_sign_in(client, monkeypatch, "pic@studio.test", picture=PICTURE)
    assert _me(client, token)["picture"] == PICTURE
    newer = PICTURE.replace("test-avatar", "test-avatar-2")
    token = google_sign_in(client, monkeypatch, "pic@studio.test", picture=newer)
    assert _me(client, token)["picture"] == newer, "the picture follows Google on each sign-in"


@pytest.mark.parametrize("bad", ["http://lh3.googleusercontent.com/a/x", "https://evil.test/a.png",
                                 "javascript:alert(1)", "https://lh3.googleusercontent.com.evil.test/a"])
def test_a_picture_off_googles_image_host_is_refused(client, monkeypatch, bad):
    token = google_sign_in(client, monkeypatch, "bad-pic@studio.test", picture=bad)
    assert _me(client, token)["picture"] == ""
