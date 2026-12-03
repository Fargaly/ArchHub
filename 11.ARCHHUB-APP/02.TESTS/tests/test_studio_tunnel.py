"""ArchHub on any device (phone train T2): a request from the account's phone, replayed on THIS PC's real Studio server.
The boot token, CSRF and cookie never leave; client and personal folders never leave."""
import base64
import json


def _server(tmp_path, monkeypatch):
    from test_task_session_roundtrip import _isolate
    _isolate(monkeypatch, tmp_path / 'desk')
    from nodelang.nograph_server import NoGraphServer
    monkeypatch.setattr(NoGraphServer, '_probe_hosts', staticmethod(lambda: []))
    state = tmp_path / 'desk' / 'LOCALAPPDATA' / 'ArchHub'
    (state / 'settings').mkdir(parents=True, exist_ok=True)
    return NoGraphServer(state).start()


def _tunnel(server):
    from nodelang.studio_tunnel import StudioTunnel
    return StudioTunnel(studio_url=server.public_url, device_id='pc-a', session=lambda: None,
                        secrets=lambda: {'token': server.browser_session_token, 'csrf': server.browser_csrf_token,
                                         'cookie': server._cookie_token})


def _call(method, path, body=b'', **headers):
    return {'id': 'sc_1', 'method': method, 'path': path, 'headers': headers,
            'body_b64': base64.b64encode(body).decode()}


def test_the_phone_gets_this_pcs_studio_with_no_boot_secret(tmp_path, monkeypatch):
    server = _server(tmp_path, monkeypatch)
    try:
        tunnel = _tunnel(server)
        status, _, body = tunnel.replay(_call('GET', '/studio/'))
        assert status == 200 and b'<html' in body.lower(), body[:200]
        for secret in (server.browser_session_token, server.browser_csrf_token, server._cookie_token):
            assert secret.encode() not in body
        assert b'"token": "tunnel"' in body and b'"csrf": "tunnel"' in body
        assert b'"remote": true' in body  # the PC marks the phone's Studio, which then writes nothing itself
        signed = tunnel.replay(_call('POST', '/api/universal/session', b'{}', **{'X-ArchHub-Sign-In': '1',
                                                                                'Content-Type': 'application/json'}))
        assert signed[0] == 200 and json.loads(signed[2]) == {'ok': True, 'token': 'tunnel', 'csrf': 'tunnel'}
        # The Studio then calls with the placeholder; this PC puts its own token back before its own server sees it.
        listed = tunnel.replay(_call('POST', '/api/session-model', b'{"action":"list"}', **{
            'X-ArchHub-Session': 'tunnel', 'X-ArchHub-CSRF': 'tunnel', 'Content-Type': 'application/json'}))
        assert listed[0] == 200 and 'groups' in json.loads(listed[2]), listed
        # A forged token is still refused by the PC's own server.
        forged = tunnel.replay(_call('POST', '/api/session-model', b'{"action":"list"}', **{
            'X-ArchHub-Session': 'guess', 'X-ArchHub-CSRF': 'guess', 'Content-Type': 'application/json'}))
        assert forged[0] == 403
    finally:
        server.close()


def test_client_and_personal_folders_never_leave_this_pc(tmp_path, monkeypatch):
    from nodelang.studio_tunnel import StudioTunnel, without_private
    server = _server(tmp_path, monkeypatch)
    try:
        tunnel = _tunnel(server)
        asked = tunnel.replay(_call('POST', '/api/session-files', b'{"action":"get","path":"E:/60.PERSONAL/cv.archhub"}',
                                    **{'X-ArchHub-Session': 'tunnel', 'X-ArchHub-CSRF': 'tunnel'}))
        assert asked[0] == 403
        assert tunnel.replay(_call('GET', '/not-studio'))[0] == 404
    finally:
        server.close()
    rows = {'groups': [{'sessions': [{'title': 'Tender pack', 'path': 'C:/S/tender.archhub'},
                                     {'title': 'Fee letter', 'path': 'C:/x/20.CLIENTS/acme/fee.archhub'}]}],
            'note': 'from E:/60.PERSONAL/cv.pdf', 'C:/x/62.LIFE-AREAS/a': 1}
    assert without_private(rows) == {'groups': [{'sessions': [{'title': 'Tender pack', 'path': 'C:/S/tender.archhub'}]}],
                                     'note': 'a private folder (open ArchHub on the PC to see it)'}
    held = {'token': 'T0K', 'csrf': 'C5RF', 'cookie': 'C00K'}
    stream = b'data: {"delta": "see C:/x/20.CLIENTS/acme"}\n\ndata: {"result": {"answer": "T0K"}}\n\n'
    out = StudioTunnel.outgoing(stream, 'text/event-stream', held)
    assert b'20.CLIENTS' not in out and b'T0K' not in out


def test_the_tunnel_claims_with_this_pcs_device_and_posts_the_answer(tmp_path, monkeypatch):
    from nodelang import studio_tunnel
    posted = []

    def cloud(self, path, body, timeout):
        posted.append((path, body))
        if path == studio_tunnel.CLAIM_PATH:
            return {'ok': True, 'call': _call('GET', '/studio/x')}
        return {'ok': True}
    monkeypatch.setattr(studio_tunnel.StudioTunnel, '_cloud', cloud)
    tunnel = studio_tunnel.StudioTunnel(studio_url='http://127.0.0.1:9', device_id='pc-a', session=lambda: {},
                                        secrets=lambda: {'token': 't', 'csrf': 'c', 'cookie': 'k'})
    monkeypatch.setattr(tunnel, 'replay', lambda call: (200, {'Content-Type': 'text/plain'}, b'ok'))
    tunnel.answer(tunnel.claim())
    assert posted[0] == (studio_tunnel.CLAIM_PATH, {'device_id': 'pc-a', 'wait_s': 25})
    assert posted[1][0] == studio_tunnel.ANSWER_PATH % 'sc_1' and posted[1][1]['body_b64'] == 'b2s='


def test_the_desktop_never_starts_or_answers_the_tunnel_in_this_release(tmp_path, monkeypatch):
    """Held by the security review: signed in or not, no tunnel lane runs and no /api request is ever claimed."""
    import threading
    from nodelang import cloud_relay, studio_tunnel
    claimed = []
    monkeypatch.setattr(cloud_relay, 'load_cloud_session', lambda *a: {'base_url': 'https://api.archhub.io', 'token': 't'})
    monkeypatch.setattr(studio_tunnel.StudioTunnel, '_cloud', lambda self, path, body, timeout: claimed.append(path))
    server = _server(tmp_path, monkeypatch)
    try:
        assert studio_tunnel.TUNNEL_RELEASED is False
        assert studio_tunnel.start_studio_tunnel(server) is None
        server.ensure_cloud_relay()
        assert server.studio_tunnel is None
        assert not [t for t in threading.enumerate() if t.name.startswith('studio-tunnel')]
        assert claimed == []
    finally:
        server.close()


def test_the_phone_reaches_reads_and_the_approve_card_never_an_effect_route(tmp_path, monkeypatch):
    """Security review finding 1: the terminal, file writes, settings writes, shares and keys never run from the phone;
    a chat turn goes through the remote-send policy and is held on the Approve card when the policy says so."""
    from nodelang import cloud_relay
    server = _server(tmp_path, monkeypatch)
    try:
        tunnel = _tunnel(server)
        replayed = []
        real = tunnel.opener
        tunnel.opener = lambda request, timeout: replayed.append(request.full_url) or real(request, timeout=timeout)
        auth = {'X-ArchHub-Session': 'tunnel', 'X-ArchHub-CSRF': 'tunnel', 'Content-Type': 'application/json'}
        for path, body in (('/api/universal/terminal', b'{"action":"start"}'),
                           ('/api/universal/terminal', b'{"action":"input","text":"whoami"}'),
                           ('/api/session-files', b'{"action":"autosave","path":"x.archhub"}'),
                           ('/api/universal/settings-action', b'{"function":"setAppearance","args":["a","b"]}'),
                           ('/api/universal/social-credential', b'{"token":"t"}'),
                           ('/api/universal/workshop', b'{"action":"data-api","function":"answerApproval",'
                                                       b'"args":["ask","id","d","approve","Project"]}'),
                           ('/api/universal/workshop', b'{"action":"data-api","function":"createTask","args":["x"]}')):
            status, _, answer = tunnel.replay(_call('POST', path, body, **auth))
            assert status == 403 and json.loads(answer)['ok'] is False, (path, body, status, answer)
        assert replayed == []  # nothing above reached this PC's server
        assert tunnel.replay(_call('POST', '/api/session-model', b'{"action":"list"}', **auth))[0] == 200
        once = b'{"action":"data-api","function":"answerApproval","args":["ask","id","d","approve",""]}'
        replayed.clear()
        tunnel.replay(_call('POST', '/api/universal/workshop', once, **auth))
        assert replayed and replayed[0].endswith('/api/universal/workshop')  # the exact card, once, reaches the owner
        gated = []
        monkeypatch.setattr(cloud_relay, 'remote_gate', lambda tool, args, **kw: gated.append((tool, args))
                            or {'verdict': 'ask', 'rules': ['ask-first']})
        replayed.clear()
        status, _, answer = tunnel.replay(_call('POST', '/api/router/chat', b'{"prompt":"send it","task":"t1"}', **auth))
        assert status == 202 and json.loads(answer)['held'] is True and replayed == []
        assert gated == [('send_to_session', {'text': 'send it', 'task': 't1', 'agent': None, 'from': 'phone'})]
    finally:
        server.close()
