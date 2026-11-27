"""Two racing requests on a read-then-write never both win.

Each test runs two threads and holds both at the moment they read, if they
can both get there. With a write lock taken before the read only one ever
reads before the other has committed; without it both read the same row and
both spend it.
"""
from __future__ import annotations

import sqlite3
import threading


def _race(monkeypatch, read_sql: str, call):
    meeting = threading.Barrier(2)
    real_connect = sqlite3.connect

    def tracing_connect(*args, **kwargs):
        con = real_connect(*args, **kwargs)

        def hold(statement):
            if statement.lstrip().startswith(read_sql):
                try:
                    meeting.wait(timeout=1.0)   # meet the other reader, if it can get here
                except threading.BrokenBarrierError:
                    pass
        con.set_trace_callback(hold)
        return con

    monkeypatch.setattr(sqlite3, "connect", tracing_connect)
    results, errors = [], []

    def run():
        try:
            results.append(call())
        except Exception as exc:   # a "database is locked" deadlock counts as a failure
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    return results, errors


def test_the_database_runs_in_wal_mode():
    import config
    with sqlite3.connect(config.DATABASE_URL) as con:
        assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_one_sign_in_code_is_redeemed_once(monkeypatch):
    import db
    user = db.get_or_create_user("race-code@example.com")
    code = db.issue_code(user["id"], "")
    results, errors = _race(monkeypatch, "SELECT user_id, code_challenge",
                            lambda: db.consume_code(code, ""))
    assert errors == []
    assert sorted(results, key=str) == [None, user["id"]]


def test_one_credit_is_spent_once(monkeypatch):
    import db
    user = db.get_or_create_user("race-credit@example.com")
    db.grant_credits(messages=1, user_id=user["id"])
    results, errors = _race(monkeypatch, "SELECT id, remaining FROM credit_grants",
                            lambda: db.consume_credit(n=1, user_id=user["id"]))
    assert errors == []
    assert sorted(r["consumed"] for r in results) == [0, 1]
    assert db.credit_balance(user_id=user["id"]) == 0
