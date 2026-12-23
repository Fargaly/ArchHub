# 12.WEBSITE

The archhub.io website: its generator, page data and images. Live at https://archhub.io.

| File or folder | What it is |
|---|---|
| [build_site.py](build_site.py) | The static website generator (Home, getting-started Docs, Community, Changelog, 404). It reads selected literal documentation from the app without starting it or loading a graph. |
| [data/](data/) | Page data, including `design.json` written by `export_design.py`. |
| [assets/](assets/) | Website images (screens and BABOOM sprites). |
| [static/](static/) | Files copied unchanged into the site. |
| [export_catalogue.py](export_catalogue.py) | Exports the node catalogue the site lists. |
| [export_design.py](export_design.py) | Turns the approved website design into `data/design.json`. |
| [sync_changelog.py](sync_changelog.py) | Rewrites [../15.RELEASES/CHANGELOG.md](../15.RELEASES/CHANGELOG.md) from published GitHub releases. |
| [release_surfaces.py](release_surfaces.py) | Propagates one published release to the changelog, the website, in-app docs, Notion and the Cockpit version, puts the website live for it (`site --deploy`), and checks they agree. |

The links source, release inputs, preview and deployment commands are in the
[publish step](../11.ARCHHUB-APP/03.TOOLS/packaging/README.md#website-publish-step).
Brand fonts and favicons stay with the app in `11.ARCHHUB-APP/01.APP/nodelang/data/website/`.
Generated output goes to an untracked folder, never here.
