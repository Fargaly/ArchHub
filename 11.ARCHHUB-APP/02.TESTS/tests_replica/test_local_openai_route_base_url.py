"""The local OpenAI-compatible route (lmstudio/) reaches the server router.json names.

llama.cpp, vLLM and LM Studio all serve /v1/chat/completions; the route used to be
pinned to LM Studio's port 1234. The base URL is now router.json's
``local_base_url`` (default LM Studio), and only loopback or LAN hosts pass.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from nodelang import model_router
from nodelang.model_router import LM_STUDIO_CHAT, ModelRouteRefused, resolve_model_route, route_chat
from nodelang.settings_owner import SettingsOwner, read_router_settings, router_settings_path

ASK = [{"role": "user", "content": "how many walls"}]


class _Stub(BaseHTTPRequestHandler):
    seen: list = []

    def do_POST(self):  # noqa: N802 - http.server contract
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append((self.path, body))
        answer = json.dumps({"id": "x", "object": "chat.completion", "model": body["model"],
                             "choices": [{"index": 0, "finish_reason": "stop",
                                          "message": {"role": "assistant", "content": "12 walls"}}],
                             "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *_args):
        pass


@pytest.fixture()
def stub_server():
    _Stub.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Stub)  # a free port, never LM Studio's 1234
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:%d" % server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def _owner():
    return SettingsOwner(None, dependencies=object())


def test_default_stays_lm_studio_for_existing_users():
    assert read_router_settings()["local_base_url"] == "http://127.0.0.1:1234"
    assert resolve_model_route("lmstudio/any").url == LM_STUDIO_CHAT


def test_a_routed_call_reaches_the_server_router_json_names(stub_server, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    _owner().setRouterSettings({"local_base_url": stub_server})
    assert json.loads(router_settings_path().read_text(encoding="utf-8"))["local_base_url"] == stub_server
    out = route_chat("lmstudio/qwen-stub", ASK, environ={}, secrets_loader=lambda _n: "", cloud_session=None)
    assert out["text"] == "12 walls"
    assert _Stub.seen and _Stub.seen[0][0] == "/v1/chat/completions"
    assert _Stub.seen[0][1]["model"] == "qwen-stub"


@pytest.mark.parametrize("url", ["http://192.168.1.20:8000", "http://10.0.0.5:8080/", "http://[::1]:9000",
                                 "http://localhost:8080"])
def test_loopback_and_lan_hosts_are_accepted(url):
    assert _owner().setRouterSettings({"local_base_url": url})["local_base_url"] == url.rstrip("/")


@pytest.mark.parametrize("url", ["https://api.example.com", "http://8.8.8.8:80", "http://169.254.169.254",
                                 "http://evil.example:1234", "ftp://127.0.0.1", "http://someone@127.0.0.1:1234",
                                 "http://127.0.0.1:1234/v1?x=1", "http://0.0.0.0:1234", "http://127.0.0.1:1234?",
                                 "http://127.0.0.1:1234#", "http://[fc00::1%25eth0]:80", "http://[::ffff:8.8.8.8]:80",
                                 "http://2130706433:80", "http://0177.0.0.1:80", "http://127.0.0.1:0",
                                 "http://127.0.0.1:99999"])
def test_a_non_local_host_is_refused(url):
    _owner().setRouterSettings({"local_base_url": "http://127.0.0.1:5555"})
    with pytest.raises(ValueError):
        _owner().setRouterSettings({"local_base_url": url})
    # the refused value never reaches the owner file
    assert json.loads(router_settings_path().read_text(encoding="utf-8"))["local_base_url"] == "http://127.0.0.1:5555"


def test_a_save_checks_lmstudio_routes_against_the_new_base_not_the_old_file():
    _owner().setRouterSettings({"default_model": "lmstudio/qwen", "local_base_url": "http://127.0.0.1:8080"})
    saved = _owner().setRouterSettings({"local_base_url": "http://127.0.0.1:8081"})
    assert saved["local_base_url"] == "http://127.0.0.1:8081"
    assert resolve_model_route("lmstudio/qwen").url == "http://127.0.0.1:8081/v1/chat/completions"


def test_an_address_written_with_v1_is_kept_and_asked_once():
    saved = _owner().setRouterSettings({"default_model": "lmstudio/qwen", "local_base_url": "http://127.0.0.1:8080/v1/"})
    assert saved["local_base_url"] == "http://127.0.0.1:8080/v1"
    assert resolve_model_route("lmstudio/qwen").url == "http://127.0.0.1:8080/v1/chat/completions"


def test_the_picker_lists_models_from_the_configured_server(stub_server):
    from nodelang.model_catalogue import local_models
    _owner().setRouterSettings({"local_base_url": "http://127.0.0.1:8090"})
    asked = []

    def opener(request, timeout=None):
        asked.append(getattr(request, "full_url", request))
        raise OSError("not running")
    local_models(opener=opener, timeout=0.1)
    assert "http://127.0.0.1:8090/v1/models" in asked
    assert not any(":1234" in url for url in asked)


def test_readiness_does_not_judge_a_moved_local_server_by_lm_studios_port():
    from nodelang.model_router import composer_readiness
    _owner().setRouterSettings({"local_base_url": "http://127.0.0.1:8091"})
    assert composer_readiness("lmstudio/qwen", environ={}, secrets_loader=lambda _n: "", cloud_session=None,
                              local_states={1234: False, 11434: False})["state"] == "ready"


def test_a_hand_edited_internet_host_is_refused_at_routing(monkeypatch):
    router_settings_path().parent.mkdir(parents=True, exist_ok=True)
    router_settings_path().write_text(json.dumps({"local_base_url": "https://api.example.com"}), encoding="utf-8")
    with pytest.raises(ModelRouteRefused):
        resolve_model_route("lmstudio/any")


def test_the_model_node_parameter_writes_the_same_owner_value(stub_server):
    from nodelang.canvas_documents import WRITE_THROUGH, thing_items
    WRITE_THROUGH[("thing.model", "local_base_url")](stub_server)
    assert read_router_settings()["local_base_url"] == stub_server
    card = next(item for item in thing_items() if item["id"] == "thing:model:default")
    assert card["params"]["local_base_url"] == stub_server and "local_base_url" in card["settingsKeys"]


def test_the_anthropic_route_is_unchanged():
    assert resolve_model_route("anthropic-api/claude-x").url == model_router.ANTHROPIC_MESSAGES == \
        "https://api.anthropic.com/v1/messages"
