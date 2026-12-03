# Archived documentation

Historical evidence only, not active authority. Bytes are kept exactly as they
were before replacement. Superseded by decision D-014 NOGRAPH (2026-10-28) in
[../DECISIONS.md](../DECISIONS.md).

| File | Replaced | SHA-256 | Reason |
|---|---|---|---|
| SPEC-universal-cell-2026-07-16.md | ../SPEC.md | 424465ee9b481a9bb6e72bfe6c41b6e947923775a2a5cce214ab3b67e5c73f89 | Described one universal Cell graph as the only store; the app now runs from files and nodes (D-014). |
| NODE-LANGUAGE-HANDBOOK-universal-cell-2026-07-22.md | ../NODE-LANGUAGE-HANDBOOK.md | 3daa4d66d19e855ba1a6bc1a42ae45c30797145671a50fd268e50fc0b12a98f0 | Taught the Cell floor, match/rewrite kernel and one-graph store; replaced by the node, file and solve model (D-014). |
| AUTHORITY-universal-cell-2026-07-16.md | ../AUTHORITY.md | 6f0b586666243a0ffef8e283ff359c857244bca6f18b63cfe7fe7a1e27b24c58 | Ranked a Universal Cell specification as product authority (D-014). |

## Retired Studio page files

Moved with `git mv` into `studio-retired/`, bytes unchanged. Commit db362e3a
(2026-11-27) dropped them from the Studio build list (`studio.html`,
`compile_studio.cjs`); the design shows their parts as Settings cards and
dialogs instead. Nothing in the app or tests loads them.

| File | Was | SHA-256 | Page |
|---|---|---|---|
| studio-retired/brain.jsx | 01.APP/nodelang/studio/brain.jsx | ff71bd9971c17e8801718981a51936f042f290814375085e176bd5f3edb9352f | Brain |
| studio-retired/ds_baboom.jsx | 01.APP/nodelang/studio/ds_baboom.jsx | 0106217ffe3d5587cbed4a4bef707c8c0fccb0a43113474af7a2feb896ff930b | Providers |
| studio-retired/ds_colleagues.jsx | 01.APP/nodelang/studio/ds_colleagues.jsx | 2cbc9a8aa35cb4138d9c6788974e2a51b88183a8d6af9c91f357c5f1944bf06a | Colleagues |
| studio-retired/ds_watch_edit.jsx | 01.APP/nodelang/studio/ds_watch_edit.jsx | fa917f7ee8c477a3b9adecf5d44aa1e1c0a0a8c38a991649ac56d806268a22ba | Watcher |
| studio-retired/meetings.jsx | 01.APP/nodelang/studio/meetings.jsx | 19c6b4ab4412e015f5f39c44da1731ffba79e19f34e1a4736e30c3665cb2248c | Meetings |
| studio-retired/routing.jsx | 01.APP/nodelang/studio/routing.jsx | 5a30fccb3351fdd7193285605637db1dc17245d0d7aeafa2d06afa4a8d9634af | Routing |
| studio-retired/social.jsx | 01.APP/nodelang/studio/social.jsx | e96d1c120123038155cf1952e0fba6358539d73b32c1ca4742ca3875471983ba | Social media |
| studio-retired/xray.jsx | 01.APP/nodelang/studio/xray.jsx | 3ad701494aa838d3523c4cf425e94891bd33a24f2c76f4bd962537ebf489d3da | X-RAY |

Older archived specification: `90.ARCHIVE/node-language-authority/2026-07-16/`
in the workspace (unchanged).
