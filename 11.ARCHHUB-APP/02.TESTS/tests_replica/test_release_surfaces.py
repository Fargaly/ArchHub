"""release_surfaces.py: one release propagates to every surface, and the check names each one that disagrees.

Network, Notion and Fly are replaced by fakes; files are written only under tmp_path.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "../12.WEBSITE"))
import release_surfaces as rs  # noqa: E402

BODY = ("- Settings opens on the last page you used.\n"
        "- The desktop keeps a verified sign-in through a brief connection failure.\n\n"
        "## Build\nBUILD_ID: 20261125-1227-0d3464c\nBUILT_AT: 2026-11-25T09:01:38Z\n"
        "SHA256 ArchHub-Setup-0.exe: " + "b" * 64 + "\nSOURCE_REVISION: 0d3464c786933c5156f04b4a3bdedf26e00ad27e\n")
GOOD_DOCS = "<p>Build 20261125-1227-0d3464c. Desktop work needs an internet connection and a verified ArchHub account.</p>"
RELEASES = [{"tag_name": "build-20261124-1422-7a222b2", "published_at": "2026-11-24T14:00:00Z", "body": "## Build\nBUILD_ID: 20261124-1422-7a222b2\n"},
            {"tag_name": "build-20261125-1227-0d3464c", "published_at": "2026-11-25T09:30:00Z", "body": BODY}]


def test_released_reads_the_newest_build_block_and_unheaded_notes():
    rel = rs.released(RELEASES)
    assert rel["build_id"] == "20261125-1227-0d3464c"
    assert rel["source"].startswith("0d3464c7")
    assert rel["notes"][0].startswith("Settings opens")


def test_changelog_entry_keeps_notes_written_above_the_build_block():
    entry = rs.sync_changelog.entry_from_release(RELEASES[1])
    assert "- Settings opens on the last page you used." in entry
    assert "Published build" not in entry


def test_sync_keeps_next_build_notes_and_hand_written_entries(tmp_path, monkeypatch):
    log = tmp_path / "CHANGELOG.md"
    log.write_text("# Changelog\n\n## Next build\n\n- Phone approvals.\n\n## 20261124-1422-7a222b2\n\n"
                   "- Approve all on Home.\n- Published build 20261124-1422-7a222b2 (source 7a222b2).\n", encoding="utf-8")
    monkeypatch.setattr(rs.sync_changelog, "CHANGELOG", log)
    monkeypatch.setattr(rs.sync_changelog, "fetch_releases", lambda token=None: RELEASES)
    text = rs.sync_changelog.sync()
    assert text.index("- Phone approvals.") < text.index("## 20261125-1227-0d3464c")
    assert "- Approve all on Home." in text  # a bare Build-block release keeps the hand-written notes
    assert "- Settings opens on the last page you used." in text


def test_foreign_builds_flags_other_builds_only():
    rel = rs.released(RELEASES)
    text = "The November 20 stable build (9d03226d) differs from 20261124-0344-a4980b0; this is 20261125-1227-0d3464c (0d3464c7)."
    assert rs.foreign_builds(text, rel) == ["November 20 stable build", "(9d03226d)", "20261124-0344-a4980b0"]


def test_current_in_app_docs_pass_the_docs_court():
    rel = rs.released(RELEASES)
    source = (ROOT / "01.APP/nodelang/site_export.py").read_text(encoding="utf-8")
    assert rs.docs_problems(rs.templates_text(source), rel) == []


def test_docs_court_rejects_optional_sign_in_and_requires_the_account_wording():
    rel = rs.released(RELEASES)
    assert rs.docs_problems("Sign in later.", rel) == ["sign in later", "account-required sign-in wording missing"]
    assert rs.docs_problems("Nothing about accounts.", rel) == ["account-required sign-in wording missing"]
    assert rs.docs_problems(GOOD_DOCS, rel) == []


def test_unreadable_release_revision_is_not_replaced_by_the_working_tree():
    assert rs.docs_text("0" * 40) is None
    assert rs.docs_text("") is None


def test_research_ids_read_text_only_notion_search_answers():
    text = json.dumps({"results": [{"id": "423f57b4", "title": "R&D: 2026-11-23 (res-075)"},
                                   {"id": "x", "title": "Unrelated page"}]})
    assert rs.research_ids({"content": [{"type": "text", "text": text}]}) == {"res-075"}
    assert rs.research_ids({"structuredContent": {"results": [{"Name": "R&D: 2026-11-24 (res-077)"}]}}) == {"res-077"}
    assert rs.research_ids({"content": [{"type": "text", "text": json.dumps({"results": []})}]}) == set()


def test_unrecognised_notion_answer_is_unavailable_so_publish_refuses(tmp_path):
    for answer in ({"content": [{"type": "text", "text": "not json"}]}, {"content": [{"type": "text", "text": "{}"}]}, {}):
        assert rs.research_ids(answer) is None
    assert rs.posted_research(lambda tool, args: {"content": [{"type": "text", "text": "not json"}]}) is None
    folder = tmp_path / "rd"
    folder.mkdir()
    (folder / "archhub-claude-doc-res-075-2026-11-23.md").write_text("## R&D: 2026-11-23\n**Today.** x\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="cannot de-duplicate"):
        rs.publish_research(rs.research_rows(["075"], folder, None), None)


def test_check_passes_when_every_surface_agrees_and_fails_each_that_does_not(tmp_path, monkeypatch):
    rel = rs.released(RELEASES)
    fly = tmp_path / "fly.toml"
    fly.write_text('[env]\n  ARCHHUB_VERSION = "0"\n', encoding="utf-8")
    monkeypatch.setattr(rs, "FLY_TOML", fly)
    monkeypatch.setattr(rs, "ROOT", tmp_path)
    monkeypatch.setattr(rs.sync_changelog, "CHANGELOG", tmp_path / "CHANGELOG.md")
    monkeypatch.setattr(rs, "docs_text", lambda revision: GOOD_DOCS if revision else None)
    (tmp_path / "CHANGELOG.md").write_text("## Next build\n\n## " + rel["build_id"] + "\n\n"
                                           + "".join(f"- {n}\n" for n in rel["notes"]), encoding="utf-8")
    pages = {rs.SITE + "/download.json": json.dumps({"build_id": rel["build_id"]}),
             rs.SITE + "/changelog/": "<h2>2026-11-25 · 12:27</h2>",
             rs.SITE + "/docs/getting-started/": GOOD_DOCS,
             rs.CLOUD + "/healthz": json.dumps({"ok": True, "version": rel["build_id"]})}
    notion = lambda: "Current build:** 20261125-1227-0d3464c ([download]"  # noqa: E731
    rs.write(rel)
    assert 'ARCHHUB_VERSION = "20261125-1227-0d3464c"' in fly.read_text(encoding="utf-8")

    results = rs.check(rel, get=pages.get, notion=notion)
    assert [s for s, ok, _ in results if not ok] == []

    stale = dict(pages)
    stale[rs.SITE + "/changelog/"] = "<h2>2026-11-24 · 03:44</h2>"
    stale[rs.SITE + "/docs/getting-started/"] = "<p>Sign in later.</p>"
    failed = [s for s, ok, _ in rs.check(rel, get=stale.get, notion=lambda: None) if not ok]
    assert failed == ["website changelog", "website docs", "notion"]

    unreleased = dict(rel, source="")
    failed = [s for s, ok, _ in rs.check(unreleased, get=pages.get, notion=notion) if not ok]
    assert failed == ["in-app docs"]


@pytest.mark.skipif(sys.platform != "win32", reason="the release is built on Windows")
def test_notes_for_the_next_build_ship_in_the_release_and_leave_the_next_build_slot(tmp_path, monkeypatch):
    log = tmp_path / "CHANGELOG.md"
    log.write_text("# Changelog\n\n## Next build\n\n- Phone approvals “Ask” 🤖.\n- Rails are back.\n\n## 20261124-1422-7a222b2\n\n- Old.\n",
                   encoding="utf-8")
    script = rs.sync_changelog.REPO / "15.RELEASES/installer/build_release.ps1"
    function = re.search(r"(?ms)^function Get-NextBuildNotes.*?^}", script.read_text(encoding="utf-8"))[0]
    probe = tmp_path / "probe.ps1"
    probe.write_text("param($Log, $Out)\n$utf8 = [Text.UTF8Encoding]::new($false, $true)\n" + function
                     + "\n$notes = @(Get-NextBuildNotes $Log) + @('## Build', 'BUILD_ID: 20261125-1227-0d3464c')\n"
                       "[IO.File]::WriteAllText($Out, ($notes -join \"`n\"), $utf8)\n", encoding="utf-8")

    def notes():
        rs.subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(probe), str(log),
                           str(tmp_path / "out.md")], check=True)
        return (tmp_path / "out.md").read_text(encoding="utf-8")

    body = notes()
    assert body == ("## What changed\n\n- Phone approvals “Ask” 🤖.\n- Rails are back.\n\n"
                    "## Build\nBUILD_ID: 20261125-1227-0d3464c")

    log.write_text(log.read_text(encoding="utf-8").replace("- Rails are back.\n", "- Rails are back.\n- Written after the build.\n"),
                   encoding="utf-8")
    monkeypatch.setattr(rs.sync_changelog, "CHANGELOG", log)
    monkeypatch.setattr(rs.sync_changelog, "fetch_releases",
                        lambda _token=None: [{"tag_name": "build-20261125-1227-0d3464c", "body": body}])
    text = rs.sync_changelog.sync()
    waiting, released = text.split("## 20261125-1227-0d3464c")
    assert "- Written after the build." in waiting and "Rails" not in waiting and "Phone" not in waiting
    assert "- Phone approvals “Ask” 🤖.\n- Rails are back." in released.split("## 20261124")[0]
    assert rs.sync_changelog.sync() == text

    log.write_text("# Changelog\n\n## Next build\n\n## 20261124-1422-7a222b2\n\n- Old.\n", encoding="utf-8")
    assert notes() == "## Build\nBUILD_ID: 20261125-1227-0d3464c"


class _Commands:
    """Records the commands the site step runs; git answers from a table, a named program can fail."""

    def __init__(self, head="a1", status="", fail=""):
        self.ran, self.answers, self.fail = [], {"HEAD": head, "origin/main": "a1", "--untracked-files=all": status}, fail

    def __call__(self, words, **_options):
        name = Path(words[0]).name if words[0] in ("git", "flyctl") else Path(words[2]).name
        self.ran.append(name)
        if name == self.fail:
            raise rs.subprocess.CalledProcessError(1, words)
        self.last = words
        return rs.subprocess.CompletedProcess(words, 0, self.answers.get(words[-1], ""), "")


@pytest.fixture
def synced_release(tmp_path, monkeypatch):
    log = tmp_path / "CHANGELOG.md"
    log.write_text("# Changelog\n\n## 20261125-1227-0d3464c\n\n- Notes.\n", encoding="utf-8")
    monkeypatch.setattr(rs.sync_changelog, "CHANGELOG", log)
    return rs.released(RELEASES)


def test_site_builds_the_released_installer_and_goes_live_only_when_asked(synced_release, tmp_path):
    run = _Commands()
    rs.site(synced_release, tmp_path / "web", run=run)
    assert run.ran[-2:] == ["export_catalogue.py", "build_site.py"] and "flyctl" not in run.ran
    values = dict(zip(run.last[3::2], run.last[4::2]))
    assert values["--build-id"] == "20261125-1227-0d3464c" and values["--sha256"] == "b" * 64
    assert values["--installer-url"].endswith("/download/build-20261125-1227-0d3464c/ArchHub-Setup-0.exe")
    rs.site(synced_release, tmp_path / "web", deploy=True, run=run)
    assert run.ran[-1] == "flyctl"


@pytest.mark.parametrize("run", [_Commands(head="b2"), _Commands(status=" M x.py")], ids=["old checkout", "unsaved edits"])
def test_site_refuses_anything_but_clean_current_main(synced_release, tmp_path, run):
    with pytest.raises(SystemExit, match="clean checkout of the current main"):
        rs.site(synced_release, tmp_path / "web", deploy=True, run=run)
    assert set(run.ran) == {"git"}


def test_site_waits_for_the_changelog_and_a_failed_build_never_goes_live(synced_release, tmp_path):
    run = _Commands(fail="build_site.py")
    with pytest.raises(rs.subprocess.CalledProcessError):
        rs.site(synced_release, tmp_path / "web", deploy=True, run=run)
    assert "flyctl" not in run.ran
    rs.sync_changelog.CHANGELOG.write_text("# Changelog\n", encoding="utf-8")
    run = _Commands()
    with pytest.raises(SystemExit, match="no entry for 20261125-1227-0d3464c"):
        rs.site(synced_release, tmp_path / "web", deploy=True, run=run)
    assert set(run.ran) == {"git"}


def test_a_held_release_keeps_the_website_on_the_announced_one_until_a_newer_release(tmp_path, monkeypatch):
    rel, held = rs.released(RELEASES), tmp_path / "held.json"
    held.write_text(json.dumps({"held_back": rel["build_id"], "announce": "20261124-1422-7a222b2"}), encoding="utf-8")
    monkeypatch.setattr(rs, "HELD", held)
    monkeypatch.setattr(rs.sync_changelog, "fetch_releases", lambda _token=None: RELEASES)
    pages = {rs.SITE + "/changelog/": "<h2>2026-11-24 · 14:22</h2>"}
    changelog = lambda release: dict((s, ok) for s, ok, _ in rs.check(release, get=pages.get, notion=lambda: None))["website changelog"]  # noqa: E731
    assert changelog(rel)
    run = _Commands()
    with pytest.raises(SystemExit, match="held back"):
        rs.site(rel, tmp_path / "web", deploy=True, run=run)
    assert run.ran == []
    (tmp_path / "CHANGELOG.md").write_text("## 20261124-1422-7a222b2\n\n- Old.\n", encoding="utf-8")
    monkeypatch.setattr(rs.sync_changelog, "CHANGELOG", tmp_path / "CHANGELOG.md")
    with pytest.raises(SystemExit, match="build-20261124-1422-7a222b2 names no SHA-256"):
        rs.site(rel, tmp_path / "web", run=run)  # a preview is built for the announced release, not the held one

    def download(release, serves):
        found = {rs.SITE + "/download.json": json.dumps({"build_id": serves})}
        return next((ok, detail) for s, ok, detail in rs.check(release, get=found.get, notion=lambda: None) if s == "website download")
    assert download(rel, "20261124-1422-7a222b2") == (True, "serves 20261124-1422-7a222b2")
    ok, detail = download(rel, rel["build_id"])
    assert not ok and "held back but still public" in detail
    assert download(rel, "20261101-0000-ccccccc") == (False, "serves 20261101-0000-ccccccc")
    newer = dict(rel, build_id="20261126-0900-bbbbbbb")
    assert download(newer, newer["build_id"])[0] and not download(newer, "20261124-1422-7a222b2")[0]
    assert rs.announced(newer) is newer and not changelog(newer)
    pages.clear()
    assert not changelog(rel)


def test_check_without_notion_still_fails_on_a_stale_website(monkeypatch, capsys):
    monkeypatch.setattr(rs, "released", lambda: {"build_id": "b"})
    rows = [("website changelog", True, ""), ("notion", False, "unreadable")]
    monkeypatch.setattr(rs, "check", lambda rel, **_: rows)
    assert rs.main(["check"]) == 1
    assert rs.main(["check", "--without-notion"]) == 0
    assert "NOT CHECKED  notion" in capsys.readouterr().out
    rows[0] = ("website changelog", False, "absent")
    assert rs.main(["check", "--without-notion"]) == 1


def test_research_rows_skip_posted_ids_and_follow_the_library_schema(tmp_path):
    for n, day in (("075", "2026-11-23"), ("077", "2026-11-24")):
        (tmp_path / f"archhub-claude-doc-res-{n}-{day}.md").write_text(
            f"# ArchHub R&D: {day}\n\n## R&D: {day}\n**Today.** Free models listed.\n\n### Proposals\n"
            "| Proposal | For whom |\n|---|---|\n| Drop the dead slug | users |\n", encoding="utf-8")
    query = lambda tool, args: {"structuredContent": {"results": [{"Name": "R&D: 2026-11-23 (res-075)"}]}}  # noqa: E731
    posted = rs.posted_research(query)
    assert posted == {"res-075"}
    rows = rs.research_rows(["075", "077"], tmp_path, posted)
    assert [r["res"] for r in rows] == ["res-077"]
    props = rows[0]["properties"]
    assert props["Name"] == "R&D: 2026-11-24 (res-077)"
    assert props["How to apply"] == "Drop the dead slug"
    assert props["Status"] == "Read" and props["date:Read on:start"] == "2026-11-24"
    with pytest.raises(SystemExit):
        rs.research_rows(["099"], tmp_path, posted)


def test_a_refused_github_api_is_one_line_naming_the_cause(monkeypatch):
    import urllib.error

    def refuse(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "rate limit exceeded", {}, None)

    monkeypatch.setattr(rs.sync_changelog.urllib.request, "urlopen", refuse)
    with pytest.raises(SystemExit) as refused:
        rs.sync_changelog.fetch_releases("")
    assert str(refused.value) == ("GitHub releases API refused: HTTP 403 (rate limit); "
                                  "set GH_TOKEN or GITHUB_TOKEN, or sign in with gh")
    monkeypatch.setenv("GH_TOKEN", "")
    monkeypatch.setenv("GITHUB_TOKEN", "placeholder-env")
    seen = []
    monkeypatch.setattr(rs.sync_changelog.urllib.request, "urlopen",
                        lambda request, timeout: seen.append(request.get_header("Authorization")) or __import__("io").BytesIO(b"[]"))
    assert rs.sync_changelog.fetch_releases() == [] and seen == ["Bearer placeholder-env"]
