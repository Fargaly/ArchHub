"""Pytest fixtures — isolate DB per test."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_ROOT))


def _prefer_cloud_backend_main() -> None:
    """Cloud backend tests import top-level ``main``; other suites may have
    cached app/main.py under that name in the same pytest process."""
    if str(BACKEND_ROOT) in sys.path:
        sys.path.remove(str(BACKEND_ROOT))
    sys.path.insert(0, str(BACKEND_ROOT))
    loaded = sys.modules.get("main")
    if loaded is not None:
        loaded_path = Path(getattr(loaded, "__file__", "") or "")
        if loaded_path.resolve() != (BACKEND_ROOT / "main.py").resolve():
            sys.modules.pop("main", None)


def pytest_collection_modifyitems(session, items):
    """A test module's autouse fixture serves that module only, in every batch.

    Run from the app folder with app tests (the release gate's one batch), each file here lies outside pytest's rootdir
    and is an initial path, so its module node id is "" -- and an autouse fixture registered under "" applies to the
    whole session. test_cockpit_test_accounts' founder address then reached test_mcp_oauth, so the founder's own
    sign-in minted no lane (12 founder-lane failures), and every such fixture reached the app tests too. A fixture a
    module defines for itself is taken back off every other module's test here; conftest and plugin fixtures stay.
    """
    leaky = set(session._fixturemanager._nodeid_autousenames.get("", ()))
    for item in items:
        info, module = getattr(item, "_fixtureinfo", None), getattr(getattr(item, "module", None), "__name__", None)
        if info is None or module is None:
            continue
        foreign = {name for name in info.initialnames if name in leaky and name not in info.argnames
                   and all(_test_module_of(d) not in (None, module) for d in info.name2fixturedefs.get(name, ()))}
        if foreign:
            object.__setattr__(info, "initialnames", tuple(n for n in info.initialnames if n not in foreign))
            info.prune_dependency_tree()


def _test_module_of(fixturedef):
    """The test module (test_*.py) that defined this fixture, or None for a conftest or plugin fixture."""
    name = getattr(getattr(fixturedef, "func", None), "__module__", "") or ""
    return name if name.rpartition(".")[2].startswith("test_") else None


@pytest.fixture(autouse=True)
def _isolate_db(tmp_path, monkeypatch):
    # The founder list comes only from the FOUNDER_EMAIL secret; tests
    # own two placeholder addresses (tests may override).
    monkeypatch.setenv("FOUNDER_EMAIL", "founder.desktop@example.test,founder@example.test")
    for other in ("FOUNDER_EMAILS", "ARCHHUB_FOUNDER_EMAIL"):
        monkeypatch.delenv(other, raising=False)  # a dev box's own secret never joins
    _prefer_cloud_backend_main()
    db_path = tmp_path / "test.db"
    monkeypatch.setenv("DATABASE_URL", str(db_path))
    # Force config to pick up the new path on the next module load.
    import config
    monkeypatch.setattr(config, "DATABASE_URL", str(db_path))
    # cloud-brain-unify (2026-05-31): the memory DAO + /v1/brain/sync now
    # share ONE per-user store (the replica fragments). Isolate that store
    # per-test too — repoint BOTH config.REPLICAS_ROOT and the module-level
    # brain_replica.DEFAULT_REPLICAS_ROOT at the same tmp dir so a test's
    # facts/fragments never leak into the dev box's cloud_backend/data/replicas
    # and the two APIs resolve to the identical brain.db file.
    # NB: do NOT pre-create the dir here. BrainReplica.open() lazily creates
    # <root>/<user_id> with parents=True, and several test modules define
    # their OWN `replicas_root` fixture that does a bare `mkdir()` on the
    # same tmp path — pre-creating it would make that bare mkdir collide.
    replicas_root = tmp_path / "replicas"
    monkeypatch.setattr(config, "REPLICAS_ROOT", str(replicas_root))
    import brain_replica
    monkeypatch.setattr(brain_replica, "DEFAULT_REPLICAS_ROOT", replicas_root)
    # Google id_token local-JWKS verification keeps a module-level signing-key
    # cache (google_auth._JWKS_CACHE). Reset it per test so a cached key — or a
    # post-failure cooldown — from one test never leaks into the next; this
    # keeps the tokeninfo-fallback tests and the local-verify tests mutually
    # isolated. setattr (not clear()) so monkeypatch auto-restores after.
    import google_auth
    monkeypatch.setattr(google_auth, "_JWKS_CACHE",
                        {"keys": {}, "exp": 0, "retry_after": 0, "last_refetch": 0})
    # ALWAYS run init_schema for the freshly-pathed DB.
    import db
    db.init_schema()
    import edge
    edge.reset()  # rate-limit counters never leak between tests
    yield
