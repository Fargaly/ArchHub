# Real-app check

The founder's rule: no ArchHub task is handed over or accepted without real-app evidence. That means
the installed build, run isolated on a hidden Windows desktop, with one screenshot per step showing
what was asked, what the real window did, and the screenshot. Courts are review evidence, never done
evidence. Every agent uses this one tool, including F212 VERSIONSMOKE. Studio uses raw page CDP; native folder dialogs (the visible #32770 window) are driven with window messages on the rig desktop.

## Release gate: layout court (no waiver)

After the everything crawl of a candidate, the gate runs, against the last good build's crawl folder and the design shots:

```
python -B 03.TOOLS/tools/real_app_check/layout_court.py <last good crawl dir> <candidate crawl dir> --band-limit 20 --design <design shots dir> --out layout-court.json
```

A screen that loses a layout region (header, rail, left dock, right dock, strip), a working control, or whose fixed
bands differ from the last good build past the limit is a FAIL. The gate verdict is FAIL while this court fails; a
triage sheet or `crawl_compare --removed` cannot turn it into PASS (81342e1 shipped Home without both docks that way).
A removal the founder asked for lands as a new last good build only after he sees it.

Persona runs (USERSIM, D-012) are a building block of the same gate, never a review stage. Each persona in
`personas/` works through its jobs on the candidate, isolated like every run here, then its jobs are compared with
the last good build's run of the same persona:

```
python -B 03.TOOLS/tools/real_app_check/usersim.py run --persona personas/<id>.json --out <new dir> [--overlay <dir>] [--reuse-qa-profile <prior run>]
python -B 03.TOOLS/tools/real_app_check/usersim.py verdict --candidate <dir> --baseline <last good dir> --out usersim-verdict.json
```

It refuses only on a freeze, the app exiting or hanging, or a lost job (DONE on the last good build, not DONE now).
Every other BROKEN or UNREACHED job is listed in `reported` and never holds the release. A persona with
`"account": true` needs `--reuse-qa-profile` of an admitted synthetic QA run in the same proof folder.

Then the cross-surface stage, so the app, archhub.io, its docs, Notion and the Cockpit move together:

```
python -B 03.TOOLS/tools/real_app_check/surface_court.py --out surface-court.json
```

It opens archhub.io (home, download, changelog, getting-started docs) and the Cockpit admin page in headless Chrome (0 page errors,
no status >= 400, the Cockpit sends a visitor to sign-in) and runs `12.WEBSITE/release_surfaces.py check` (changelog,
website download and changelog, website docs, in-app docs, Notion, Cockpit version against the released BUILD_ID).
Any FAIL holds the release.

## Release gate: window scan (no waiver)

Founder rule 33: no unrequested window, pop-up or flash. The installed build runs a normal session on the
rig's hidden desktop (isolated profile) for five minutes while `nodelang.window_watch` listens to every
window shown there. One visible console window (`ConsoleWindowClass` or `CASCADIA_HOSTING_WINDOW_CLASS`),
fewer than 300 watched seconds, or a failed run is a FAIL. Run from `01.APP`, through the heavy queue:

```
python -B -m nodelang.window_watch gate --seconds 300 --out <evidence dir> -- python -B ../03.TOOLS/tools/real_app_check/real_app_check.py --scenario ../03.TOOLS/tools/real_app_check/scenarios/normal_session.mjs --out <evidence dir>/run --probe-seconds 900
```

`window-scan.txt` (one verdict line, then each window with its process chain) and `window-scan.json`
are attached to the release evidence. The same watcher is the standing watchdog inside the running app
(`start_watchdog()` from the launcher; one per desktop session): it logs each new console window with its
parent chain to `%LOCALAPPDATA%\ArchHub\logs\window-watch.jsonl` and posts one Workshop line per new source.

## Run

```
python -B 03.TOOLS/tools/real_app_check/real_app_check.py --scenario 03.TOOLS/tools/real_app_check/scenarios/smoke.mjs --out <new evidence dir>
```

Options:

- `--app <dir>`: the installed build (default `%LOCALAPPDATA%\ArchHub`). It is never modified. Its code
  is hashed before and after every run.
- `--overlay <dir>`: candidate files laid out like the app. Only files under the code allowlist
  (`nodelang`, `app`, `runtime`, `workflows`, `library`, `custom_nodes`, `ui_widgets`, `skills`,
  `01.APP/nodelang/launcher.py`) are accepted. Each must be contained in the overlay folder and must not be a
  link; anything else is refused before any copy. The files are laid over a copy of the installed code
  in the run folder, and every report row is labelled `CANDIDATE OVERLAY`. If the overlay holds Studio
  `.jsx` files, the copy's compiled Studio is rebuilt with this repository's
  `03.TOOLS/packaging/compile_studio.cjs`. Re-run without an overlay once the change is installed.
- `--input <json>`: data handed to the scenario as `ctx.input`.
  On a dedicated Windows QA machine, save `{"waitForSignIn":true}` in `qa-signin.json` and run this command from the repository root with a fresh evidence directory:

  ```powershell
  python -B 03.TOOLS/tools/real_app_check/real_app_check.py --scenario 03.TOOLS/tools/real_app_check/scenarios/settings_right_click.mjs --input qa-signin.json --out qa-signin-evidence
  ```

  Complete normal browser sign-in with the approved QA account within five minutes. If sign-in never finishes, the authenticated Settings checks and both Home and Canvas context-menu checks report `NOT EXERCISED` and the run is `INCOMPLETE`.
  To also exercise a real account-service outage, use `{"waitForSignIn":true,"verifyAccountOutage":true}` on the dedicated Windows QA machine. The runner refuses new account-service connections in the isolated Python process, keeps loopback available, then restores the connection. Each transition has a 150-second monotonic deadline. While waiting, the verifier reads local Studio state. It checks the protected backend once before disconnect and once at each transition or deadline.

  The Projects check uses its saved workflow and pending edit. A pass requires a successful protected read, a data-free 503 during the outage, the locked Studio screen, and a successful read with the same account and intact dirty document after reconnection. A missing sign-in leaves the outage evidence `NOT EXERCISED`. A backend/UI disagreement fails the check. The outage result records the observed HTTP statuses, locked screenshot filename and recovery checks. A pass also requires an explicit save and reopen. Check both the outage evidence and the runner verdict.

- `--boot-seconds` and `--probe-seconds`: bounds on app start and on the whole scenario.

Heavy runs go through the machine queue (`run-heavy.ps1`) like any test batch.

## Evidence

The `--out` folder must be new or empty. It receives:

- `steps.json`: one row per step, holding the label, what was asked, PASS or FAIL, what the window did,
  the data read, the HTTP errors, the expected refusals, and the screenshot path.
- One PNG per step.
- `native-folder-request.json`, containing only the rig desktop, owned PIDs and folder selection.
- `launcher-stdout.log`.
- `report.json`, which holds:
  - the label, build and overlay files;
  - the run-unique desktop name and the app windows found on it;
  - the state files the app wrote in the run folder;
  - the boot time and the native dialog transcript;
  - the installed-code digest before and after;
  - the overall result.

## Verdicts

A step passes only when its function returned `{pass: true}` with no failure reason, and every HTTP
error during the step is one it listed in `expected_http`. Any other return fails, including
`undefined`, `null` and `{}`.

A step this isolated run cannot honestly exercise returns `{not_exercised: '<why>'}` and is reported
as `NOT EXERCISED`, never as a pass. Such a run is `INCOMPLETE` (exit code 2).

The runner uses the NoGraph server port recorded by the isolated launcher and requires Studio to open.
It does not poll a retired graph's `/health` or require a graph ID. Profile checks and Job ownership
still apply. The launcher lock is scoped to the profile; foreign profile processes are never stopped.

The probe must finish. A scenario exports its step names as `steps`, and the harness prints them as
`DECLARED` before running. The run fails, whatever the step rows say, if any of these happen:

- the probe times out (`--probe-seconds`);
- it exits non-zero;
- it never prints `DONE`;
- the steps that ran differ from the declared ones.

The report is written on every path, including an exception, with the code digest and
the exception text.

The run passes only when all of these hold:

- every step passed;
- the app's window was on this run's own desktop;
- the app wrote its state in the run folder;
- the installed code is byte-identical before and after.

## Guarantees

- **Hidden desktop.** `CreateDesktopW` creates a new desktop with a run-unique name; an existing name is
  refused. Nothing draws on the founder's screen. Native dialogs open there and the rig drives
  them there with window messages.
- **Isolated profile.** APPDATA, LOCALAPPDATA, USERPROFILE (with its shell folders), HOME, TEMP,
  CLAUDE_CONFIG_DIR and ARCHHUB_TEST_STATE_DIR all point into the run folder. The launch directory is
  the run folder too. Agent and session variables are dropped. The run gets its own profile mutex and CDP port. No bytecode is written.
- **One Job owns everything.**
  - A Windows Job object with kill-on-close owns the app, the scenario probe and every winapp helper,
    each assigned at creation.
  - Every wait is bounded.
  - The Job is terminated in `finally` on every exit path.
  - No process is ever killed by number.
- **No signing.** The harness refuses signing controls and never opens CNG. The signed-owner key layer is retired (SPEC section 9.5).
- **Native driver.** Only the visible `#32770` dialog with the requested title is driven, by window
  messages (set the Folder field, read it back, press OK); Qt's hidden same-titled window is ignored.

## Scenarios

A scenario module exports `default async function (ctx)` and calls `ctx.step(asked, fn)` for each step.
`fn` returns `{pass: true|false, why, got, expected_http}`.

`ctx` provides:

- `js`: run an expression in the page.
- `mouse`, `rectOf` and `clickText`: real CDP mouse events at the element's centre.
- `until` and `sleep`.
- `native({kind: 'pick-folder', title, folder})`: answers a real Windows folder dialog. It types into
  the dialog's single Edit named `Folder:`, chosen by element type because a Text label shares that
  name. It verifies the typed path, then presses Enter until the dialog closes.
- `native({kind: 'agent-propose', title})`: a run-local agent session proposes one Work through the
  product's own `native.work_propose` (`agent_propose.py`: `NativeAgentSession` and
  `native_agent_mcp.build_server`). It runs as a Job-owned helper (`JobRunner`) under the app's
  environment, against this run's own runtime descriptor (`<run>\state\runtime-descriptor.json`) and
  keys; it never reads the founder's. Nothing is granted: the proposal is a Workshop message.
- `input` and `out`.

`scenarios/smoke.mjs` covers these steps:

1. Open the Studio.
2. Open each tab.
3. Place a library node.
4. Undo the placement.
5. Redo the placement.
6. Open Settings > Workspaces: the registry is read from the run's own graph owner.
7. Browse: prove the chosen folder lands in the field.
8. Add: `NOT EXERCISED` (the protected key).
9. A run-local agent proposes a Work.
10. The Workshop shows it as a card with Approve / Not now (NEEDS YOU).
11. Not now leaves it proposed ("Left for later"). Approve is not pressed: it binds a Work.

`scenarios/conversations.mjs` covers saved conversations, end to end:

1. Open the Studio, then the Workshop.
2. Create a saved conversation from the Conversations menu.
3. Its row is listed in the catalog ("on Workshop canvas" while the view is at the root canvas).
4. Select it from its row: the catalog's scope walk opens the room.
5. Reload the Studio page.
6. Reopen it from its row after the reload.

A row is clicked only once it is enabled: rows are disabled while the menu reads the catalog.

## The run's own graph owner

Settings > Workspaces reads its registry from the desktop owner's bound coordination surface.
Every run starts one desktop through `graph_owner.launch_graph_owner`, using `-m nodelang.desktop`
from the selected app source (`--app`, or the labelled candidate copy). That delegates to the
same launcher the installer uses; the rig never starts a second application server.

The launch is refused, and the run fails with the reasons in `report.json` (`graph_owner_refused`),
unless all three gates pass at the spawn itself, in this order:

1. **Plan.** Every root the owner and the desktop derive under the spawn environment lies in the run,
   and the environment's endpoint is the run's own. Nothing is provisioned otherwise.
2. **Provisioning read-back.** After provisioning, `CURRENT` in the run's runtime root selects the
   provisioned graph, and that generation opens (signature checked) from inside the run.
3. **Pinned endpoint.** The exact module entry, `ARCHHUB_COORDINATION_ENDPOINT`,
   `ARCHHUB_TEST_HTTP_PORT` and `ARCHHUB_TEST_STATE_DIR` name the run's own ports and root,
   and both ports are still free.

The owner is accepted only when `/health` on the run's port answers with the provisioned graph id.

Every helper child of the launch (the plan resolve, the provisioning, the read-back) runs through
`JobRunner`: it starts suspended, joins the run's Job before its first instruction, keeps its handle and
is waited on with a bound. The owner is spawned only when no helper is still alive in the Job.

The owner is provisioned with `owner_grand_map.json`, a small fixture map pinned by this tool. A run
proves the app against that fixture graph; it is not acceptance of the full Grand Map.

The owner:

- **Provisioning.** The product's own `provision_clean_runtime` (`owner_provision.py`) runs under the
  run's environment. The runtime root, the authority DPAPI provider and the caller key store all
  resolve inside the run folder.
- **Pinned sources.** `SPEC.md` from this repository and `owner_grand_map.json` from this tool are
  pinned by sha256. A wrong pin refuses provisioning.
- **Ports.** Its own two free ports, never the live owner's 8474 or 8475. The desktop is pointed at it
  through `ARCHHUB_COORDINATION_ENDPOINT`, so no default endpoint is ever used.
- **Paths.** The owner's and the desktop's roots are resolved under the planned environment: the
  DPAPI stores, the runtime root, the runtime descriptor, Workshop state, assistant state and home.
  Every one must lie in the run folder.
- **Lifecycle.** It starts only through the run's hidden desktop, so the run's Job owns and ends it.

Workspaces **Add** stays `NOT EXERCISED` in real runs. It signs with the Windows user's protected key
(`CngSigner`, `ArchHub-workspace-roots-v1`), and the production signing boundary has no test seam by
design. Fixture signing belongs only in component courts, labelled `fixture-signing`.
