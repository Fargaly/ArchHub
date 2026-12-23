Build-time compilation, licenses and platform packaging helpers.

## Website publish step

The one public links source is `03.TOOLS/packaging/links.json`; its reader is
`03.TOOLS/packaging/links.py`. The generated README Links table, every page footer
and the Community destinations all read it. Edit addresses there and regenerate
the README table. The repository, latest release, website, Docs, Community,
and BABOOM are linked from that source. Issues and Discussions are listed
there too. Publishing this site does not update the content of external surfaces;
the coordinator reconciles those at release time.

The active generator is `12.WEBSITE/build_site.py` (stdlib only).
It reads `CHANGELOG.md`, the links reader, selected literal in-app documentation
from `01.APP/nodelang/site_export.py`, and existing licensed fonts. It never
imports the application, catalogue runtime or retired Cell graph. The previous
`cell_website.py` publication path was removed; its instructions survive in Git
history, not as a second publisher.

The page layout follows frozen `archhub-directions-v48/site.html`. The four
1600 × 1000 PNG screens under `website/assets/` are headless renders of that
design's `index.html`: Home, Canvas, Library and the Session node with its thread.
Captions identify design/example data rather than completed work. The generator
copies these assets and root branding into its output. The Docker build includes
both asset directories and retains the coordinator's runtime static COPY.
Public release notes omit source lines and commit identifiers; `CHANGELOG.md`
keeps them. Exact build, installer name and SHA-256 come from the newest release's own `release.json`, which `/download.json` redirects to.

Write each user-facing change under `Next build` in `CHANGELOG.md` when it lands.
The release build copies those notes into the release as "What changed", and the
changelog sync then files them under that build and empties the slot. Notes
describe Git changes, not unverified installed behavior. The build id, asset URL
and SHA-256 on the build line come from the release and show until the page reads the
newest release. The Download button itself is GitHub's fixed latest-release
address and `/download.json` is a redirect to the newest release's own
`release.json`, so both follow every release without a redeploy. Do not invent a
hash or label one build's installer with another build id.

Run one command from a clean checkout of the current `main`, after the "Sync public
changelog" workflow has added the release to `CHANGELOG.md`. It takes the build id,
installer address and SHA-256 from the published release itself:

```powershell
python -B 12.WEBSITE/release_surfaces.py site
```

It refuses an old checkout, unsaved edits, or a changelog without this release, then
prints the folder of the preview it built.

Review all four pages in the output folder and confirm each footer and build id.
The output also includes `404.html` and font assets. A preview is not deployment.
The builder scans all generated HTML before writing the Fly context. The
generated serving configuration lives alongside the public `site/` directory.
The image serves that directory with Caddy, which sends
`/download.json` to the latest release record, redirects `/baboom` to
baboom.archhub.io, and proxies BABOOM chat and sign-in.

The coordinator puts the site live after review. This builds it again from the same
`main`, deploys it and checks every surface against the release:

```powershell
python -B 12.WEBSITE/release_surfaces.py site --deploy
```

The "Sync public changelog" workflow runs the same check after each release and stays
red until the website and the Cockpit serve it. It cannot read Notion, and says so.

To hold a published release back from the website, name it in
`12.WEBSITE/data/held_release.json` with the build the website keeps announcing. The
check then compares the website pages with that build and `--deploy` refuses. The next
newer release ends the hold by itself. Builds after the announced
one, up to the held one, stay out of the website changelog, both the built page and the
live GitHub list, for as long as the file names them. The hold does not change
the Download button: that always serves GitHub's latest release. While it still serves the
held build, the check fails with "held back but still public".

After publication, read back Home, Docs, Community and Changelog on the public
site, check their build line, that Download and `/download.json` lead to the
newest release, and all footer destinations. Confirm the GitHub release and BABOOM
references agree before announcing them.
The website-and-links builder only prepares branch commits and a local preview;
it does not push, publish, deploy or install.
