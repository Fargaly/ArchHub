"""Courts never start a real vendor agent CLI (tokens, network, its XDG folders in the profile). Every vendor name on
PATH is a stub that fails; a court marked real_vendor_cli(name) gets the real program for that one name only."""
from pathlib import Path
import shutil
import subprocess

import pytest

VENDOR_CLIS = ('opencode', 'codex', 'claude', 'gemini', 'goose', 'cursor-agent', 'copilot', 'qwen', 'crush', 'amp')


def test_an_unmarked_court_that_starts_codex_gets_the_stub():
    found = shutil.which('codex')
    assert found and Path(found).parent.name == 'agent-stubs' and found.lower().endswith('codex.cmd'), found
    run = subprocess.run([found, '--version'], capture_output=True, text=True, timeout=30,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert run.returncode == 1 and not run.stdout.strip()   # it starts nothing and answers nothing
    for name in VENDOR_CLIS:
        assert Path(shutil.which(name)).parent.name == 'agent-stubs', name


def test_the_vendor_watch_counts_only_the_courts_own_server_tree(tmp_path):
    """His installed ArchHub tray probes OpenCode on its own; only what the court's server starts counts."""
    import os
    import time
    from test_approval_end_to_end import VendorWatch
    fake = tmp_path / 'opencode.exe'   # a vendor-named program: Windows' ping, renamed
    shutil.copyfile(Path(os.environ['SYSTEMROOT']) / 'System32' / 'PING.EXE', fake)
    quiet = {'stdout': subprocess.DEVNULL, 'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0)}
    started = []
    try:
        watch = VendorWatch()
        watch.follow(started.append(subprocess.Popen(['cmd', '/c', 'ping -n 4 127.0.0.1'], **quiet)) or started[-1])
        started.append(subprocess.Popen([str(fake), '-n', '4', '127.0.0.1'], **quiet))   # the PC's own, not the court's
        time.sleep(1.5)
        assert watch.stop() == []
        watch = VendorWatch()
        watch.follow(started.append(subprocess.Popen(['cmd', '/c', str(fake) + ' -n 4 127.0.0.1'], **quiet)) or started[-1])
        time.sleep(1.5)
        assert watch.stop() == ['opencode']   # a vendor child of the court's server is still caught
    finally:
        for process in started:
            process.kill()
            process.wait(timeout=30)


def test_the_vendor_watch_walk_is_one_snapshot_bounded_by_depth_and_time():
    """The watch judges one parent map in memory: a chain deeper than its cap, a self-parent and a loop all end the
    walk instead of hanging; a whole look on this PC stays well under the watch's time cap."""
    import os
    import time
    from test_approval_end_to_end import VendorWatch
    assert VendorWatch.descends({11: 10, 12: 11}, 12, 10, 16) is True
    assert VendorWatch.descends({11: 10, 12: 11}, 12, 10, 1) is False            # depth cap
    chain = {pid: pid - 1 for pid in range(11, 60)}
    assert VendorWatch.descends(chain, 59, 10, 16) is False                      # deeper than the cap
    assert VendorWatch.descends({0: 0}, 0, 10, 16) is False                      # System Idle is its own parent
    assert VendorWatch.descends({20: 21, 21: 20}, 20, 10, 16) is False           # a cycle ends at the cap
    watch = VendorWatch()
    started = time.monotonic()
    try:
        watch._root = (os.getpid(), 0.0)   # watch this test's own (vendor-free) tree for a few looks
        time.sleep(1.0)
        assert watch.stop() == [] and time.monotonic() - started < 3
    finally:
        watch._stop.set()


@pytest.mark.real_vendor_cli('codex')
def test_a_marked_court_gets_only_the_named_real_cli_offline_and_without_login():
    import os
    real = shutil.which('codex')
    if real is None:
        pytest.skip('Codex is not installed on this PC')
    assert Path(real).parent.name != 'agent-stubs-except', real   # the real program, past the stubs
    for name in VENDOR_CLIS:
        if name != 'codex':
            assert Path(shutil.which(name)).parent.name == 'agent-stubs-except', name
    assert os.environ['HTTPS_PROXY'] == 'http://127.0.0.1:9' and not any(
        key.upper().endswith('_API_KEY') for key in os.environ)
