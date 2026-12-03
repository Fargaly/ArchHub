# 15.RELEASES

Everything that turns the app into a release: the Windows installer, the release
build and publish tooling, and the changelog. Releases: https://github.com/Fargaly/ArchHub/releases

| File or folder | What it is |
|---|---|
| [installer/](installer/) | The Inno Setup installer (`ArchHub.iss`), launchers, host-bridge builder and the release build script. |
| [windows/](windows/) | Release tooling: Goose and Betterleaks build and staging, the update-offer check, signing, publishing and third-party licences. |
| [CHANGELOG.md](CHANGELOG.md) | The release history, kept in step with published GitHub releases by `12.WEBSITE/sync_changelog.py`. |

The release workflow is [../.github/workflows/release.yml](../.github/workflows/release.yml).
Installers themselves are release assets, never files in this folder.
