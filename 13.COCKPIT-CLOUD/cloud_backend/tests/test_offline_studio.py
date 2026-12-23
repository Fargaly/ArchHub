"""Chat with no PC online (T3/T4): it answers on the cloud model and says that changes wait for a PC."""
import pytest


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    import main
    return TestClient(main.app, raise_server_exceptions=False)


def _user(email="a@offline.test"):
    import db
    user = db.get_or_create_user(email)
    return user, db.issue_token(user["id"])


def test_offline_chat_is_the_cloud_model_and_says_changes_wait_for_a_pc(client, monkeypatch):
    import proxy
    from fastapi.responses import StreamingResponse
    asked = []

    async def cloud(*, user, body):
        asked.append((user["email"], body))

        async def stream():
            yield b'data: {"choices":[{"delta":{"content":"cloud answer"}}]}\n\ndata: [DONE]\n\n'
        return StreamingResponse(stream(), media_type="text/event-stream")
    monkeypatch.setattr(proxy, "chat_completions", cloud)
    _, token = _user()
    answer = client.patch("/v1/offline/chat", headers={"Authorization": "Bearer " + token},
                          json={"text": "still there?", "history": [{"role": "user", "content": "hi"}]})
    assert answer.status_code == 200 and answer.headers["X-ArchHub-PC"] == "offline" and "cloud answer" in answer.text
    email, body = asked[0]
    assert email == "a@offline.test" and body["model"] == "auto" and body["stream"] is True
    assert body["messages"][1:] == [{"role": "user", "content": "hi"}, {"role": "user", "content": "still there?"}]
    assert "waits until ArchHub is open on a PC" in body["messages"][0]["content"]


def test_offline_chat_needs_the_account(client):
    assert client.patch("/v1/offline/chat", json={"text": "hi"}).status_code == 401
    assert client.post("/v1/offline/chat", json={"text": "hi"}).status_code == 405   # no cookie-POST route (CSRF)
