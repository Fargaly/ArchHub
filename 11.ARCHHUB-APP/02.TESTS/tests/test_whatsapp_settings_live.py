"""Settings › Connections › WhatsApp: each choice is one owner value, edited in Settings, live in its consumer."""
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from test_task_session_roundtrip import _isolate

CHAT, OTHER = "120363000000000001@g.us", "120363000000000002@g.us"  # made-up ids: the repository is public


def _owner():
    from nodelang import session_files as files
    from nodelang.nograph_server import JsonFile
    return JsonFile(files.profile_directory() / 'settings/settings.json', {})


def _store(home):
    home.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(home / "link.sqlite3") as db:
        db.execute("CREATE TABLE messages (seq INTEGER PRIMARY KEY, id TEXT, chat TEXT, sender TEXT, name TEXT,"
                   " from_me INTEGER, ts INTEGER, text TEXT)")
        db.execute("INSERT INTO messages (id, chat, sender, name, from_me, ts, text) VALUES"
                   " ('m1', ?, 'a@s.whatsapp.net', 'Office group', 0, 1, 'hi')", (OTHER,))


def test_numbers_and_switches_take_effect_live_in_their_consumers(tmp_path, monkeypatch):
    _isolate(monkeypatch, tmp_path / 'desk')
    from nodelang import whatsapp_link
    from nodelang.settings_owner import preference_settings, responder_routes, RESPONDER_ROUTES
    settings = _owner()
    # Untouched rows keep the values the code had, so nothing changes until he edits.
    assert whatsapp_link._live() == {'waResponder': True, 'waAskEmoji': '\U0001F916', 'waUrgent': 'Send',
                                     'waNoticePerHour': 6, 'waNoticeDedupeMin': 60, 'waTriggerMin': 30, 'waCardS': 60}
    assert responder_routes() == list(RESPONDER_ROUTES)
    # Train 1 (WhatsApp owner decision): the notice limit, windows and ask emoji are held at the installed values and
    # refused as edits; the switch rows still take effect live.
    with pytest.raises(ValueError):
        preference_settings('setAppearance', ['Connections.Notices to you per hour', 2], settings)
    preference_settings('setAppearance', ['Connections.Answer by itself', False], settings)
    assert whatsapp_link._live()['waNoticePerHour'] == 6 and whatsapp_link._live()['waResponder'] is False
    # tell_founder keeps the installed limit of six notices an hour.
    root = tmp_path / 'link'
    (root / 'whatsapp').mkdir(parents=True)
    whatsapp_link.set_channel(CHAT, root)
    monkeypatch.setattr(whatsapp_link, 'status', lambda base=None: {'state': 'linked', 'me_ids': []})
    assert [whatsapp_link.tell_founder('note %d' % n, root)['state'] for n in range(7)] == ['queued'] * 6 + ['refused']
    # A stricter limit he saved before this update still holds (never raised to six), and a wider one never applies.
    from nodelang.settings_owner import whatsapp_bridge_settings
    owner_file = Path(whatsapp_bridge_settings()[0])
    held = json.loads(owner_file.read_text(encoding='utf-8-sig')) if owner_file.exists() else {}
    owner_file.parent.mkdir(parents=True, exist_ok=True)
    owner_file.write_text(json.dumps({**held, 'waNoticePerHour': 2, 'waTriggerMin': 600}), encoding='utf-8')
    assert whatsapp_link._live()['waNoticePerHour'] == 2 and whatsapp_link._live()['waTriggerMin'] == 30
    fresh = tmp_path / 'link2'
    (fresh / 'whatsapp').mkdir(parents=True)
    whatsapp_link.set_channel(CHAT, fresh)
    assert [whatsapp_link.tell_founder('again %d' % n, fresh)['state'] for n in range(3)] == ['queued', 'queued', 'refused']
    with pytest.raises(ValueError):
        preference_settings('setAppearance', ['Connections.Notices to you per hour', 0], settings)
    # Who answers lives in router.json agents.Responder (the Models owner), read on every pass.
    preference_settings('setAppearance', ['Connections.Who answers, in order', 'local-cli/codex, local-cli/claude'], settings)
    assert responder_routes() == ['local-cli/codex', 'local-cli/claude']
    from nodelang.settings_owner import read_router_settings
    assert read_router_settings()['agents']['Responder'] == {'routes': ['local-cli/codex', 'local-cli/claude']}
    preference_settings('resetAppearance', ['Connections.Who answers, in order'], settings)
    assert responder_routes() == list(RESPONDER_ROUTES) and 'Responder' not in read_router_settings()['agents']


def test_channel_and_followups_rows_edit_their_own_owner_file(tmp_path, monkeypatch):
    _isolate(monkeypatch, tmp_path / 'desk')
    from nodelang import whatsapp_link
    from nodelang.settings_owner import PreferenceScope, preference_settings
    from nodelang.nograph_server import JsonFile
    _store(whatsapp_link.link_directory())
    settings = _owner()
    rows = {row['id']: row for row in preference_settings(settings=settings)['appearanceSettings']}
    channel = rows['Connections.Your channel']
    assert channel['value'] == '' and OTHER in channel['options'] and channel['optionLabels'][OTHER] == 'Office group'
    preference_settings('setAppearance', ['Connections.Your channel', OTHER], settings)
    assert whatsapp_link.channel() == OTHER
    assert 'waChannel' not in settings.read()  # one owner: channel.json, never a copy in settings.json
    # The follow-up grant is shown and can be revoked here; it is granted only by his own message in his channel.
    path = whatsapp_link.link_directory() / 'channel.json'
    path.write_text(json.dumps({'chat': OTHER, 'followups': 'm1'}), encoding='utf-8')
    rows = {row['id']: row for row in preference_settings(settings=settings)['appearanceSettings']}
    assert rows['Connections.Answer replies to agent messages']['value'] is True
    with pytest.raises(ValueError):
        preference_settings('setAppearance', ['Connections.Answer replies to agent messages', True], settings)
    preference_settings('setAppearance', ['Connections.Answer replies to agent messages', False], settings)
    assert whatsapp_link.followups_grant() == '' and whatsapp_link.channel() == OTHER
    path.write_text(json.dumps({'chat': OTHER, 'followups': 'm1'}), encoding='utf-8')
    preference_settings('setAppearance', ['Connections.Your channel', CHAT], settings)
    assert whatsapp_link.channel() == CHAT and whatsapp_link.followups_grant() == ''  # a new channel drops the grant
    preference_settings('setAppearance', ['Connections.Your channel', ''], settings)  # None
    assert whatsapp_link.channel() == ''
    preference_settings('setAppearance', ['Connections.Your channel', OTHER], settings)
    preference_settings('resetAppearance', ['Connections.Your channel'], settings)
    assert whatsapp_link.channel() == ''
    with pytest.raises(ValueError):  # the approval-decision emoji can never become the ask emoji
        preference_settings('setAppearance', ['Connections.Ask emoji', '✅'], settings)
    # These rows are never scoped preference keys, so another edit can never replay them.
    workspaces = JsonFile(whatsapp_link.link_directory().parent / 'settings/workspaces.json', {'roots': []})
    keys = PreferenceScope(settings, workspaces).keys
    assert 'Connections.Your channel' not in keys and 'Connections.Notices to you per hour' not in keys  # User only


def test_answer_by_itself_off_stops_whatsapp_only(tmp_path, monkeypatch):
    _isolate(monkeypatch, tmp_path / 'desk')
    from nodelang import telegram_link, whatsapp_link, whatsapp_responder
    from nodelang.settings_owner import preference_settings
    asked = []
    monkeypatch.setattr(whatsapp_link, 'numbers', lambda: asked.append('whatsapp') or [])
    monkeypatch.setattr(telegram_link, 'numbers', lambda: asked.append('telegram') or [])
    whatsapp_responder.tick({})
    preference_settings('setAppearance', ['Connections.Answer by itself', False], _owner())
    whatsapp_responder.tick({})
    assert asked == ['whatsapp', 'telegram', 'telegram']


def test_the_bridge_is_handed_the_declared_ranges():
    """The bridge refuses a value outside the row's range (Codex release review 9422fb5c98ed)."""
    from nodelang import whatsapp_link
    ranges = json.loads(whatsapp_link._bridge_settings()["ARCHHUB_WA_RANGES"])
    assert ranges["waTriggerMin"] == [1, 1440] and ranges["waCardS"] == [10, 3600]


def test_the_bridge_holds_a_stricter_saved_limit_even_after_the_file_goes():
    """Train 1 fixes the bridge limits at the installed values; a stricter saved value holds, a wider one never does,
    and once read it survives the owner file going missing (never back to the default)."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js not on PATH")
    from nodelang import whatsapp_link
    module = (Path(whatsapp_link.__file__).resolve().parent.parent / "bridges" / "whatsapp" / "authorize.mjs").as_uri()
    script = f"""
import {{ mkdtempSync, writeFileSync, unlinkSync }} from 'node:fs';
import {{ join }} from 'node:path';
import {{ tmpdir }} from 'node:os';
import {{ stricterSetting }} from '{module}';
const file = join(mkdtempSync(join(tmpdir(), 'wa-')), 'settings.json');
const held = {{ file, defaults: {{ waNoticePerHour: 6, waTriggerMin: 30 }}, ranges: {{}}, seen: {{}}, last: {{}} }};
const seen = [stricterSetting(held, 'waNoticePerHour', 6, 1)];
writeFileSync(file, JSON.stringify({{ waNoticePerHour: 2, waTriggerMin: 600 }}));
seen.push(stricterSetting(held, 'waNoticePerHour', 6, 1), stricterSetting(held, 'waTriggerMin', 1800, 60));
unlinkSync(file);
seen.push(stricterSetting(held, 'waNoticePerHour', 6, 1));
// a restart (fresh state) with a mark from the earlier run and the owner file still missing: refused, never six
const mark = join(mkdtempSync(join(tmpdir(), 'wa-')), 'settings.seen');
const run1 = {{ ...held, seen: {{}}, last: {{}}, mark }};
writeFileSync(file, JSON.stringify({{ waNoticePerHour: 2 }}));
seen.push(stricterSetting(run1, 'waNoticePerHour', 6, 1));
unlinkSync(file);
const run2 = {{ ...held, seen: {{}}, last: {{}}, mark }};
seen.push(stricterSetting(run2, 'waNoticePerHour', 6, 1) === undefined);
console.log(JSON.stringify(seen));
"""
    # an invalid saved value still leaves the mark (the file was read), so a later restart with it missing refuses
    check = subprocess.run([node, "--input-type=module", "-e", f"""
import {{ mkdtempSync, writeFileSync, existsSync }} from 'node:fs';
import {{ join }} from 'node:path';
import {{ tmpdir }} from 'node:os';
import {{ stricterSetting }} from '{module}';
const dir = mkdtempSync(join(tmpdir(), 'wa-')), file = join(dir, 'settings.json'), mark = join(dir, 'settings.seen');
writeFileSync(file, JSON.stringify({{ waNoticePerHour: 'many' }}));
const held = {{ file, defaults: {{ waNoticePerHour: 6 }}, ranges: {{}}, seen: {{}}, last: {{}}, mark }};
console.log(JSON.stringify([stricterSetting(held, 'waNoticePerHour', 6, 1) === undefined, existsSync(mark)]));
"""], capture_output=True, text=True, timeout=60)
    assert json.loads(check.stdout) == [True, True], check.stderr
    # gone after a read (same run): refused (null), never back to six
    done = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert json.loads(done.stdout) == [6, 2, 1800, None, 2, True], done.stderr


def test_with_live_settings_off_the_bridge_opens_no_settings_file():
    """Codex release review edc47a96888b: reading saved settings ships off; the bridge then uses the installed limits
    and never opens the settings file (a link to a share could send his authentication); on, the stricter value holds."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js not on PATH")
    from nodelang import whatsapp_link
    module = (Path(whatsapp_link.__file__).resolve().parent.parent / "bridges" / "whatsapp" / "authorize.mjs").as_uri()
    done = subprocess.run([node, "--input-type=module", "-e", f"""
import {{ mkdtempSync, writeFileSync }} from 'node:fs';
import {{ join }} from 'node:path';
import {{ tmpdir }} from 'node:os';
import {{ installedOrStricter }} from '{module}';
const dir = mkdtempSync(join(tmpdir(), 'wa-')), file = join(dir, 'settings.json');
writeFileSync(file, JSON.stringify({{ waNoticePerHour: 2 }}));
const held = {{ file, defaults: {{ waNoticePerHour: 6 }}, ranges: {{}}, seen: {{}}, last: {{}} }};
const off = installedOrStricter(false, held, 'waNoticePerHour', 6, 1);
console.log(JSON.stringify([off, held.seen.read === undefined, installedOrStricter(true, held, 'waNoticePerHour', 6, 1)]));
"""], capture_output=True, text=True, timeout=60)
    assert json.loads(done.stdout) == [6, True, 2], done.stderr


def test_a_settings_mark_that_is_a_link_is_never_written_through():
    """Codex release review 5fcc50450be9: a dangling link at settings.seen is never written through; the read refuses."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js not on PATH")
    from nodelang import whatsapp_link
    module = (Path(whatsapp_link.__file__).resolve().parent.parent / "bridges" / "whatsapp" / "authorize.mjs").as_uri()
    linked = subprocess.run([node, "--input-type=module", "-e", f"""
import {{ mkdtempSync, writeFileSync, symlinkSync, existsSync }} from 'node:fs';
import {{ join }} from 'node:path';
import {{ tmpdir }} from 'node:os';
import {{ stricterSetting }} from '{module}';
const dir = mkdtempSync(join(tmpdir(), 'wa-')), file = join(dir, 'settings.json'), mark = join(dir, 'settings.seen');
const outside = join(dir, 'outside.txt');
try {{ symlinkSync(outside, mark); }} catch (error) {{
  if (error.code === 'EPERM' || error.code === 'EACCES') {{ console.log(JSON.stringify('skip')); process.exit(0); }}
  throw error;
}}
writeFileSync(file, JSON.stringify({{ waNoticePerHour: 2 }}));
const held = {{ file, defaults: {{ waNoticePerHour: 6 }}, ranges: {{}}, seen: {{}}, last: {{}}, mark }};
console.log(JSON.stringify([stricterSetting(held, 'waNoticePerHour', 6, 1) === undefined, existsSync(outside)]));
"""], capture_output=True, text=True, timeout=60)
    result = json.loads(linked.stdout)
    if result == 'skip':
        pytest.skip('no symlink privilege on this PC')
    assert result == [True, False], linked.stderr


def test_the_bridge_reads_the_same_owner_value_live():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js not on PATH")
    from nodelang import whatsapp_link
    module = (Path(whatsapp_link.__file__).resolve().parent.parent / "bridges" / "whatsapp" / "authorize.mjs").as_uri()
    script = f"""
import {{ mkdtempSync, writeFileSync }} from 'node:fs';
import {{ join }} from 'node:path';
import {{ tmpdir }} from 'node:os';
import {{ settingFrom }} from '{module}';
const file = join(mkdtempSync(join(tmpdir(), 'wa-')), 'settings.json');
const defaults = {{ waNoticePerHour: 6, waAskEmoji: 'R' }};
const seen = [settingFrom(file, defaults, 'waNoticePerHour')];
writeFileSync(file, JSON.stringify({{ waNoticePerHour: 2 }}));
seen.push(settingFrom(file, defaults, 'waNoticePerHour'), settingFrom(file, defaults, 'waAskEmoji'));
writeFileSync(file, JSON.stringify({{ waNoticePerHour: 'many' }}));  // a hand edit of the wrong type counts as unset
seen.push(settingFrom(file, defaults, 'waNoticePerHour'));
console.log(JSON.stringify(seen));
"""
    done = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert json.loads(done.stdout) == [6, 2, 'R', None], done.stderr  # a stored value of the wrong type is no value (refused)
