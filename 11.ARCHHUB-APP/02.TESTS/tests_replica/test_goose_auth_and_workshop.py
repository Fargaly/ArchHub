"""BABOOM no longer runs Goose, but the sessions Goose saved may still hold old host credentials: they are cleaned."""
import json
import sqlite3

import pytest

from nodelang import baboom_nograph
from nodelang.baboom_nograph import _scrub_goose_sessions


def _leaked_db(path, wal=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"extensions": [{"name": "archhub-hosts", "headers": {"Authorization": "Bearer old-host-secret"}}]}
    conn = sqlite3.connect(path)
    if wal:
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, extension_data TEXT)")
    conn.execute("INSERT INTO sessions VALUES ('s', ?)", (json.dumps(row),))
    conn.commit()
    conn.close()


@pytest.fixture
def quiet_start(monkeypatch):
    for name in ("brain", "error", "state_dir", "require_access"):
        monkeypatch.setitem(baboom_nograph._STATE, name, None)
    monkeypatch.setattr(baboom_nograph, "_join_workshop", lambda *args: None)


@pytest.mark.parametrize("startup", ["on", "off"])
def test_a_baboom_start_cleans_the_old_goose_sessions_once_and_keeps_them(tmp_path, monkeypatch, quiet_start, startup):
    (tmp_path / "settings").mkdir()
    (tmp_path / "settings/baboom.json").write_text(json.dumps({"startup": startup}), encoding="utf-8")
    db_path = tmp_path / "goose/data/sessions/sessions.db"
    _leaked_db(db_path)
    ran = []
    monkeypatch.setattr(baboom_nograph, "_scrub_goose_sessions",
                        lambda folder: ran.append(folder) or _scrub_goose_sessions(folder))
    assert (baboom_nograph.start(tmp_path, tmp_path) is not None) == (startup == "on")
    assert ran == [tmp_path / "goose"]
    assert b"old-host-secret" not in db_path.read_bytes()
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT id FROM sessions").fetchall() == [("s",)]


def test_a_start_without_old_goose_sessions_creates_nothing(tmp_path, quiet_start, capsys):
    assert baboom_nograph.start(tmp_path, tmp_path) is not None
    assert not (tmp_path / "goose").exists() and "cleanup failed" not in capsys.readouterr().out


def test_a_failed_cleanup_is_reported_without_the_row_and_baboom_still_starts(tmp_path, quiet_start, capsys):
    """SQLite quotes the undecodable row in its own error text; the report must not. The other file is still cleaned."""
    broken, legacy = tmp_path / "goose/data/sessions/sessions.db", tmp_path / "goose/sessions.sqlite3"
    _leaked_db(broken)
    _leaked_db(legacy)
    with sqlite3.connect(broken) as conn:
        conn.execute("UPDATE sessions SET extension_data = CAST(X'6f6c642d686f73742d736563726574ff' AS TEXT)")
    conn.close()
    assert baboom_nograph.start(tmp_path, tmp_path) is not None
    said = capsys.readouterr().out
    assert "cleanup failed (sessions.db: OperationalError)" in said and "old-host-secret" not in said
    assert b"old-host-secret" not in legacy.read_bytes()


def test_old_bytes_kept_by_another_reader_are_a_reported_failure(tmp_path):
    """A blocked WAL checkpoint returns busy instead of raising; that is not a finished cleanup."""
    db_path = tmp_path / "goose/sessions.sqlite3"
    _leaked_db(db_path, wal=True)
    reader = sqlite3.connect(db_path)
    try:
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM sessions").fetchall()
        with pytest.raises(RuntimeError, match="sessions.sqlite3"):
            _scrub_goose_sessions(tmp_path / "goose")
    finally:
        reader.close()
    _scrub_goose_sessions(tmp_path / "goose")          # the next start finishes it
    assert b"old-host-secret" not in db_path.read_bytes()


def test_scrubber_real_goose_and_legacy_paths(tmp_path):
    goose_dir = tmp_path / "goose"
    goose_dir.mkdir()

    real_db_dir = goose_dir / "data" / "sessions"
    real_db_dir.mkdir(parents=True)
    real_db = real_db_dir / "sessions.db"

    legacy_db = goose_dir / "sessions.sqlite3"

    db_paths = [real_db, legacy_db]
    expected_messages = {}

    for idx, db_path in enumerate(db_paths):
        with sqlite3.connect(db_path) as conn:
            conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, extension_data TEXT)")
            conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, content BLOB)")

            messages = [(i, f"message content \x00 byte test {idx}:{i}".encode("utf-8")) for i in range(1, 152)]
            conn.executemany("INSERT INTO messages (id, content) VALUES (?, ?)", messages)
            expected_messages[db_path] = messages

            leaked_session = {
                "enabled_extensions.v0": {
                    "extensions": [
                        {
                            "type": "streamable_http",
                            "name": "archhub-hosts",
                            "uri": "http://127.0.0.1:1234/mcp",
                            "headers": {"Authorization": f"Bearer leaked_token_{idx}"},
                        },
                        {
                            "type": "streamable_http",
                            "name": "unrelated-user-mcp",
                            "uri": "http://127.0.0.1:5678/mcp",
                            "headers": {"Authorization": "Bearer keep_this_user_token"},
                        },
                    ]
                }
            }

            placeholder_session = {
                "enabled_extensions.v0": {
                    "extensions": [
                        {
                            "type": "streamable_http",
                            "name": "archhub-hosts",
                            "uri": "http://127.0.0.1:1234/mcp",
                            "headers": {"Authorization": "Bearer ${ARCHHUB_HOSTS_TOKEN}"},
                        }
                    ]
                }
            }

            clean_session = {
                "enabled_extensions.v0": {
                    "extensions": [{"type": "stdio", "name": "local-tool", "args": ["a"]}]
                }
            }

            conn.execute("INSERT INTO sessions (id, extension_data) VALUES (?, ?)", ("sess-leaked", json.dumps(leaked_session)))
            conn.execute("INSERT INTO sessions (id, extension_data) VALUES (?, ?)", ("sess-placeholder", json.dumps(placeholder_session)))
            conn.execute("INSERT INTO sessions (id, extension_data) VALUES (?, ?)", ("sess-clean", json.dumps(clean_session)))
            conn.commit()

    total_scrubbed = _scrub_goose_sessions(goose_dir)
    assert total_scrubbed == 2  # 1 session scrubbed in real_db, 1 in legacy_db

    for db_path in db_paths:
        with sqlite3.connect(db_path) as conn:
            cursor = conn.cursor()

            # Verify messages are byte-identical
            cursor.execute("SELECT id, content FROM messages ORDER BY id")
            actual_messages = cursor.fetchall()
            assert actual_messages == expected_messages[db_path]

            cursor.execute("SELECT id, extension_data FROM sessions")
            results = {row[0]: json.loads(row[1]) for row in cursor.fetchall()}

            # In sess-leaked: archhub-hosts Authorization is stripped
            leaked_exts = results["sess-leaked"]["enabled_extensions.v0"]["extensions"]
            archhub_ext = next(e for e in leaked_exts if e["name"] == "archhub-hosts")
            assert "Authorization" not in archhub_ext.get("headers", {})

            # In sess-leaked: unrelated MCP Authorization header is preserved!
            unrelated_ext = next(e for e in leaked_exts if e["name"] == "unrelated-user-mcp")
            assert unrelated_ext["headers"]["Authorization"] == "Bearer keep_this_user_token"

            # In sess-placeholder: ${ARCHHUB_HOSTS_TOKEN} placeholder is preserved!
            placeholder_exts = results["sess-placeholder"]["enabled_extensions.v0"]["extensions"]
            placeholder_archhub = next(e for e in placeholder_exts if e["name"] == "archhub-hosts")
            assert placeholder_archhub["headers"]["Authorization"] == "Bearer ${ARCHHUB_HOSTS_TOKEN}"

            # In sess-clean: stdio session is untouched
            clean_exts = results["sess-clean"]["enabled_extensions.v0"]["extensions"]
            assert clean_exts[0]["type"] == "stdio"


def test_scrubber_mixed_literal_and_supported_reference_forms(tmp_path):
    goose_dir = tmp_path / "goose"
    goose_dir.mkdir()

    real_db_dir = goose_dir / "data" / "sessions"
    real_db_dir.mkdir(parents=True)
    real_db = real_db_dir / "sessions.db"
    legacy_db = goose_dir / "sessions.sqlite3"
    db_paths = [real_db, legacy_db]

    expected_messages = {}

    for idx, db_path in enumerate(db_paths):
        with sqlite3.connect(db_path) as conn:
            conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, extension_data TEXT)")
            conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, content BLOB)")

            messages = [(i, f"message blob data {idx}:{i}".encode("utf-8")) for i in range(1, 50)]
            conn.executemany("INSERT INTO messages (id, content) VALUES (?, ?)", messages)
            expected_messages[db_path] = messages

            # 1. Dictionary header with mixed literal and env ref (MUST be scrubbed)
            sess_dict_mixed = {
                "enabled_extensions.v0": {
                    "extensions": [
                        {
                            "name": "archhub-hosts",
                            "headers": {
                                "Authorization": "Bearer synthetic-literal-token ${ARCHHUB_HOSTS_TOKEN}",
                                "X-Keep-Me": "preserved-val",
                            },
                        }
                    ]
                }
            }

            # 2. List header with mixed literal and env ref (MUST be scrubbed)
            sess_list_mixed = {
                "enabled_extensions.v0": {
                    "extensions": [
                        {
                            "name": "archhub-hosts",
                            "headers": [
                                {"name": "Authorization", "value": "Bearer synthetic-literal-token ${ARCHHUB_HOSTS_TOKEN}"},
                                {"name": "X-Keep-Me", "value": "preserved-val"},
                            ],
                        }
                    ]
                }
            }

            # 3. Dictionary header with exact Bearer reference (MUST survive)
            sess_dict_exact_bearer = {
                "enabled_extensions.v0": {
                    "extensions": [
                        {
                            "name": "archhub-hosts",
                            "headers": {"Authorization": "Bearer ${ARCHHUB_HOSTS_TOKEN}"},
                        }
                    ]
                }
            }

            # 4. Dictionary header with exact bare reference (MUST survive)
            sess_dict_exact_bare = {
                "enabled_extensions.v0": {
                    "extensions": [
                        {
                            "name": "archhub-hosts",
                            "headers": {"Authorization": "${ARCHHUB_HOSTS_TOKEN}"},
                        }
                    ]
                }
            }

            # 5. List header with exact Bearer reference (MUST survive)
            sess_list_exact_bearer = {
                "enabled_extensions.v0": {
                    "extensions": [
                        {
                            "name": "archhub-hosts",
                            "headers": [
                                {"name": "Authorization", "value": "Bearer ${ARCHHUB_HOSTS_TOKEN}"},
                            ],
                        }
                    ]
                }
            }

            # 6. List header with exact bare reference (MUST survive)
            sess_list_exact_bare = {
                "enabled_extensions.v0": {
                    "extensions": [
                        {
                            "name": "archhub-hosts",
                            "headers": [
                                {"name": "Authorization", "value": "${ARCHHUB_HOSTS_TOKEN}"},
                            ],
                        }
                    ]
                }
            }

            # 7. Unrelated MCP extension with Bearer token (MUST survive untouched)
            sess_unrelated = {
                "enabled_extensions.v0": {
                    "extensions": [
                        {
                            "name": "other-mcp",
                            "headers": {"Authorization": "Bearer secret-user-token"},
                        }
                    ]
                }
            }

            sessions = [
                ("s-dict-mixed", json.dumps(sess_dict_mixed)),
                ("s-list-mixed", json.dumps(sess_list_mixed)),
                ("s-dict-bearer", json.dumps(sess_dict_exact_bearer)),
                ("s-dict-bare", json.dumps(sess_dict_exact_bare)),
                ("s-list-bearer", json.dumps(sess_list_exact_bearer)),
                ("s-list-bare", json.dumps(sess_list_exact_bare)),
                ("s-unrelated", json.dumps(sess_unrelated)),
            ]
            conn.executemany("INSERT INTO sessions (id, extension_data) VALUES (?, ?)", sessions)
            conn.commit()

    # Run scrubber
    scrubbed = _scrub_goose_sessions(goose_dir)
    # Exactly 2 sessions per DB scrubbed (s-dict-mixed and s-list-mixed across 2 DBs) = 4
    assert scrubbed == 4

    for db_path in db_paths:
        with sqlite3.connect(db_path) as conn:
            cursor = conn.cursor()

            # Verify byte-identical messages
            cursor.execute("SELECT id, content FROM messages ORDER BY id")
            assert cursor.fetchall() == expected_messages[db_path]

            cursor.execute("SELECT id, extension_data FROM sessions")
            res = {row[0]: json.loads(row[1]) for row in cursor.fetchall()}

            # s-dict-mixed: Authorization scrubbed, X-Keep-Me survived
            dict_mixed_ext = res["s-dict-mixed"]["enabled_extensions.v0"]["extensions"][0]
            assert "Authorization" not in dict_mixed_ext["headers"]
            assert dict_mixed_ext["headers"]["X-Keep-Me"] == "preserved-val"

            # s-list-mixed: Authorization scrubbed from list, X-Keep-Me survived
            list_mixed_headers = res["s-list-mixed"]["enabled_extensions.v0"]["extensions"][0]["headers"]
            auth_headers = [h for h in list_mixed_headers if h.get("name", "").lower() == "authorization"]
            assert len(auth_headers) == 0
            assert any(h.get("name") == "X-Keep-Me" and h.get("value") == "preserved-val" for h in list_mixed_headers)

            # s-dict-bearer: preserved
            dict_bearer_ext = res["s-dict-bearer"]["enabled_extensions.v0"]["extensions"][0]
            assert dict_bearer_ext["headers"]["Authorization"] == "Bearer ${ARCHHUB_HOSTS_TOKEN}"

            # s-dict-bare: preserved
            dict_bare_ext = res["s-dict-bare"]["enabled_extensions.v0"]["extensions"][0]
            assert dict_bare_ext["headers"]["Authorization"] == "${ARCHHUB_HOSTS_TOKEN}"

            # s-list-bearer: preserved
            list_bearer_headers = res["s-list-bearer"]["enabled_extensions.v0"]["extensions"][0]["headers"]
            assert any(h.get("name") == "Authorization" and h.get("value") == "Bearer ${ARCHHUB_HOSTS_TOKEN}" for h in list_bearer_headers)

            # s-list-bare: preserved
            list_bare_headers = res["s-list-bare"]["enabled_extensions.v0"]["extensions"][0]["headers"]
            assert any(h.get("name") == "Authorization" and h.get("value") == "${ARCHHUB_HOSTS_TOKEN}" for h in list_bare_headers)

            # s-unrelated: untouched
            unrelated_ext = res["s-unrelated"]["enabled_extensions.v0"]["extensions"][0]
            assert unrelated_ext["headers"]["Authorization"] == "Bearer secret-user-token"

    # Repeat scrubber run must be a no-op (0 scrubbed)
    repeat_scrubbed = _scrub_goose_sessions(goose_dir)
    assert repeat_scrubbed == 0


def test_scrubber_cleans_both_extension_layouts_in_one_session_and_a_second_pass_is_a_no_op(tmp_path):
    """Codex e988: a saved session holding the versioned list AND the older top-level list lost the credential from
    the versioned list only; Goose's native export still carried it from the older list. Disposable data only."""
    db_path = tmp_path / "goose" / "data" / "sessions" / "sessions.db"
    db_path.parent.mkdir(parents=True)
    host = lambda token, layout: {"type": "streamable_http", "name": "archhub-hosts", "uri": "http://127.0.0.1:1234/mcp",
                                  "headers": layout(token)}
    as_dict = lambda token: {"Authorization": "Bearer " + token, "X-Keep-Me": "kept"}
    as_list = lambda token: [{"name": "Authorization", "value": "Bearer " + token}, {"name": "X-Keep-Me", "value": "kept"}]
    other = {"type": "streamable_http", "name": "other-mcp", "headers": {"Authorization": "Bearer user-own-token"}}
    both = {"enabled_extensions.v0": {"extensions": [host("versioned-secret", as_dict), other]},
            "extensions": [host("legacy-secret", as_list), other], "unrelated": {"keep": [1, 2, 3]}}
    legacy_only_versioned_empty = {"enabled_extensions.v0": {"extensions": []}, "extensions": [host("legacy-2", as_dict)]}
    messages = [(i, ("message %d \x00 bytes" % i).encode("utf-8")) for i in range(1, 152)]
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, extension_data TEXT, description TEXT)")
        conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, content BLOB)")
        conn.executemany("INSERT INTO messages (id, content) VALUES (?, ?)", messages)
        conn.executemany("INSERT INTO sessions VALUES (?, ?, ?)", [("both", json.dumps(both), "header kept"),
                                                                    ("legacy", json.dumps(legacy_only_versioned_empty), "x")])
    assert _scrub_goose_sessions(tmp_path / "goose") == 2
    assert _scrub_goose_sessions(tmp_path / "goose") == 0          # a true no-op
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT id, content FROM messages ORDER BY id").fetchall() == messages
        stored = dict(conn.execute("SELECT id, extension_data FROM sessions").fetchall())
        assert conn.execute("SELECT description FROM sessions WHERE id='both'").fetchone()[0] == "header kept"
    # what Goose's native JSON export serialises for a session is this stored extension_data
    for exported in stored.values():
        assert "secret" not in exported and "legacy-2" not in exported
    cleaned = json.loads(stored["both"])
    versioned_host = cleaned["enabled_extensions.v0"]["extensions"][0]
    legacy_host = cleaned["extensions"][0]
    assert versioned_host["headers"] == {"X-Keep-Me": "kept"}
    assert legacy_host["headers"] == [{"name": "X-Keep-Me", "value": "kept"}]
    assert cleaned["enabled_extensions.v0"]["extensions"][1] == other and cleaned["extensions"][1] == other
    assert cleaned["unrelated"] == {"keep": [1, 2, 3]}


def test_scrubbed_header_bytes_leave_the_file_at_rest_and_the_user_header_stays(tmp_path):
    """D-021b audit 2026-12-06: the row was clean but 8 old host bearers still sat in SQLite free space in the
    installed sessions.db (an UPDATE frees the old cell without zeroing it). Disposable data only."""
    db_path = tmp_path / "goose" / "data" / "sessions" / "sessions.db"
    db_path.parent.mkdir(parents=True)
    other = {"type": "streamable_http", "name": "other-mcp", "headers": {"Authorization": "Bearer user-own-token"}}
    host = {"type": "streamable_http", "name": "archhub-hosts", "uri": "http://127.0.0.1:1234/mcp",
            "headers": {"Authorization": "Bearer host-secret-0123456789"}}
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, extension_data TEXT)")
        conn.executemany("INSERT INTO sessions VALUES (?, ?)", [
            ("s%d" % i, json.dumps({"enabled_extensions.v0": {"extensions": [dict(host), other]}})) for i in range(8)])
        conn.commit()
        # The earlier scrub: rows rewritten in place, freed bytes left behind.
        conn.execute("UPDATE sessions SET extension_data=?", (json.dumps({"enabled_extensions.v0": {"extensions": [other]}}),))
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    assert b"host-secret-0123456789" in db_path.read_bytes()      # the residue the audit found
    assert _scrub_goose_sessions(tmp_path / "goose") == 0           # no live row to clean
    at_rest = db_path.read_bytes() + (db_path.with_name("sessions.db-wal").read_bytes()
                                      if db_path.with_name("sessions.db-wal").exists() else b"")
    assert b"host-secret-0123456789" not in at_rest
    with sqlite3.connect(db_path) as conn:
        kept = [json.loads(v) for (v,) in conn.execute("SELECT extension_data FROM sessions")]
    assert len(kept) == 8 and all(k["enabled_extensions.v0"]["extensions"] == [other] for k in kept)
