# Decision log

## D-ONETASK One task owns one session file; composition references that file
Request (2026-11-07): "عاوز سيشن واحدة لكل تاسك بفايل واحد بتفتح في الكانفاس لوحدها. لو عاوز ادخل كذا سيشن في كانفاس واحد يبقى ده أوبشن ... السيشن نفسها ممكن تتشد كنود واحدة معمول لها جروب على الكانفاس عادي." (One session and one file per task, opened alone; composing sessions is optional, by placing a session as one grouped node.) Builder scope: commit only, no push or installation.
Prior art: [Node-RED subflows](https://nodered.org/docs/user-guide/editor/workspace/subflows) expose a reusable workflow as one instance with boundary sockets; [ComfyUI subgraphs](https://github.com/Comfy-Org/rfcs/blob/main/rfcs/0005-subgraph.md) preserve graph composition and entry into nested workflows. Fit the existing `session_files` skill engine and `workshop_tasks` file binding; no copied runtime, new store or dependency.
Replaces: the Agents fan-in canvas with a list that opens each task's own file; reuse of one task file across a native agent's changed purpose. Archived tasks retain their original file and work. Native calls project only inside the matching task request boundary.
Composition: Library Sessions, Home/Workshop drag and the existing canvas add-node tool place one linked skill/group. Its graph stays in its file; double-click/Enter enters it, breadcrumbs/Escape return. Boundary values use the existing typed skill sockets; migrated crossing sockets persist in the child file. Linked runs use the same invoke/approval object and record `called by` in the child's History. Identity follows APPTIDY renames and refuses a different replacement at the old path. Cycle checks precede Run effects; missing references remain openable for repair.
Migration/recovery: opening a legacy multi-session document splits agent-owned islands into readable task files and replaces the islands with references. Unowned content remains in the original file. The existing in-file checkpoint preserves the complete pre-migration document; Undo restores original nodes/wires, groups and notes, marking effects out of date. The file and recovery snapshots retain the migration version, so Undo/restore stays effective after saving, reopening and reloading. Explicit Detach makes an independent copy; ordinary insertion keeps the reference. Save workflow/skill and Add automation operate on the selected task file through the existing owners.
Budgets/evidence: retain the 8 MiB/10,000-node document limits; linked preflight is bounded to 8 nesting levels and 128 documents. Existing 94-task backfill, native transcript, browser interaction and release courts are reused; ONETASK adds isolation, linked-run History, rename/replacement, missing-reference repair and lossless migration checks. Exact interpreter, PATH, source hashes and release results belong to `05.EVIDENCE/onetask/`. These are source and isolated-browser checks; installed behavior and installed performance remain untested in this commit-only lane.

## D-MCPFRESH Refresh the existing stdio connector at an idle request boundary
Request: MCPFRESH, founder: "agent connectors pick up a new app build by themselves, and dead ones go away"; "restart your session" is rejected. Patch-only lane; installation remains with 717.
Prior art: MCP 2025-11-25 lifecycle -> retain negotiated initialization; Uvicorn reload -> drain active calls before replacing execution; VS Code Extension Host -> preserve caller lifetime; Microsoft CRT exec documentation -> Windows quoting and 32 KiB limitations. Sources: https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle ; https://github.com/Kludex/uvicorn/blob/main/uvicorn/supervisors/basereload.py ; https://code.visualstudio.com/api/advanced-topics/extension-host ; https://learn.microsoft.com/en-us/cpp/c-runtime-library/exec-wexec-functions . Clean-room adaptation, no third-party code copied.
Replaces: the existing entry point's unbounded stale-code lifetime, using the same SDK stdio server and same OS pipes. No daemon, store, key, installer change or second connector channel. Windows starts its replacement with inherited stdio then exits (CRT exec cannot preserve the actual -c launch arguments reliably); POSIX uses execve. Only unexecuted frames and initialization are retained; completed tool calls are never replayed.
Fitness: parent identity is PID plus creation time; parent/build probes reuse the Workshop instance_retry_ms parameter (500 ms default), while stdin peeks at the existing host_cancel_ms cadence (10 ms default). A stat-cached BUILD_ID change is admitted only when .archhub-ready begins venv-v1:<new build>:. Each request checks readiness before dispatch, retaining its frame before replacement. Windows starts the replacement before closing Stop; a failed launch logs once, adopts that build and keeps answering with Stop intact. Courts require eight sequential calls at median <60 ms, failed-launch survival, readiness ordering, parent metadata denial, and two connectors committing within the history busy timeout while one call waits. Existing process/Python MCP-client courts retain 100,000-character continuation coverage. Installed Claude/Codex lifecycle is not claimed by these courts.
Recovery: retain dynamic Work tools, unresolved Work receipts, logging preference and expected actors in process continuation, without copying transport credentials. A native owner with unresolved enrollment/rebind/release custody remains in its existing process with recovery tools callable; REATTACH owns that state. This exception preserves no automatic retry and terminal release semantics; it does not promise unconditional refresh of an unsettled owner. Already-running pre-MCPFRESH connectors cannot acquire a monitor they never loaded; deployment/bootstrap of those original processes remains a release concern, not an app-wide kill from this lane.

## D-012 USERSIM: persona runs on the built app refuse a release only on a freeze or a lost job
Request: F106 (USERSIM), founder 2026-10-22 "عاوز تيستات بتختبر الابليكيشن فعلا" (I want tests that actually test the application), after build 29 passed every court and froze in his hands.
Prior art: MiroFish -> personas with backstory and memory, a report agent and interviews (AGPL, mechanics only, no code); UXAgent -> a browser connector that turns the live page into actions and records a trace; OpenFlow -> a fresh-context critic re-checks each claim against a written bar.
Replaces: mechanical button traversal as user-job acceptance in the release; mechanical courts stay. No product runtime, store or channel is added.

Founder: “I want tests that actually test the application.” Learn persona memory/interviews from
MiroFish (AGPL, mechanics only), live browser interaction from UXAgent (2025 papers), fresh critics
from OpenFlow (MIT), and screenshot/action evidence from Playwright. Extend `real_app_check`'s
existing hidden desktop/Job; keep AGENTLINK. This replaces using mechanical button traversal as
user-job acceptance, without removing mechanical checks or adding a product runtime/store/channel.

Budgets: free-only persona/critic routing, BelowNormal, <=1800 seconds, 60k synthetic messages,
eleven load-reader processes, >=25GiB disk and >=8GiB free commit; retain <1GB lane output.
Installed measurements and exact artifacts belong to RESULT-USERSIM.md. Native clean-PC install,
tray update, Revit readback, journal scale, Work Board/interview integration and historical builds
remain open. RETURN 1 supersedes the all-core-proof refusal: observed hang/exit always refuses;
only installed-baseline DONE -> candidate BROKEN core jobs otherwise refuse. Other BROKEN, CONFUSING,
UNREACHED and qualification gaps are reported, not blocking. The installed report is retained beside
the evidence; actor typing uses the existing CDP runner with focus/value readback. Candidate-byte
acceptance remains distinct from this pre-build observation of the installed version.

Built 2026-12-06 (audit row D-012a "Not"): personas are data (`03.TOOLS/tools/real_app_check/personas/*.json`), `scenarios/persona.mjs` drives each job with the real mouse on real_app_check's hidden desktop and run-only profile and writes `usersim.json` (DONE, BROKEN, UNREACHED, FREEZE per job); `usersim.py verdict` refuses only on a freeze, a lost app or a lost job against the last good build, and reports the rest. Wired into the release gate section of `real_app_check/README.md` as a building block. Open: model-driven actors and interviews (free-only routing) and Work Board integration.

## D-NEWAPP-YAML Complete the delivered recipe parser dependency
Request: NEWAPP RESUME 6/8, "every button working" and "what works stays". The delivered recipe owner imports yaml; its real import check failed with ModuleNotFoundError. Retain that owner and pin PyYAML 6.0.3 in the existing offline desktop requirements.
Prior art: ComfyUI uses serialized workflows; Grasshopper uses saved graph definitions. For YAML parsing, PyYAML safe_load retains the delivered owner; replacing it with ruamel.yaml would add migration work without a requested round-trip editing feature. No parser, installer, or store is duplicated.
Replaces: missing runtime dependency; no existing parser implementation is replaced. Source: https://pypi.org/project/PyYAML/ (6.0.3, MIT, Windows CPython wheels). Validation: bounded YAML recipe import, unsafe tags and malformed input must be refused before writes. Budgets remain <=5 s usable window and <=100 ms gesture acknowledgement; installed measurements remain OPEN with 717. This is a WIP dependency repair, not release acceptance.

Every architecture-class change (store, runtime, launcher, dependency, gate, top-level package, file over 3,000 lines) adds one entry here in the same commit. `.githooks/pre-commit` → `tools/pipeline/decision_check.py` refuses the commit otherwise.

Entry format:

```
## D-<nnn> <title> (<date>, <agent>)
Request: F<n>
Prior art: <product> -> <mechanism>; <product> -> <mechanism>
Replaces: <what is replaced and deleted in this patch> | nothing exists
```

Open RED decisions (taken before this gate; to reverse or fix): see `70.COMPANY/72.HANDOFFS/72.03-ARCHHUB-INTEGRATED-REPAIR/01.WIP/ARCH-DECISIONS-AUDIT-2026-10-17.md`.

## D-MAINREL One automatic installer backup, measured installation guards (2026-10-18, Codex MAINREL)
Request: F31 (founder 2026-10-18: "go over these in depth so they don't cause problems like the earlier decisions"; MAINREL eight PREMORTEM-A guards). No live installation is authorized for this lane.
Prior art: Inno Setup OutputMarqueeProgressPage and ExecAndLogOutput -> visible phase and output during the existing installer backup; Squirrel.Windows -> retain prior version and verify package bytes (its official documentation explicitly says rollback is not built in); Chrome updater -> preflight space and retain last-known-good behavior. Clean-room adaptation of public behavior, no vendor code copied.
Replaces: removed automatic launcher recovery-directory backup and its retention helper; Setup remains the automatic pre-upgrade copy owner. Manual recovery APIs and existing armed v1 receipts remain readable. Existing Codex/Gemini retired module entries migrate in place with encrypted prior-file custody. The existing shared BOARD remains the desktop-off file fallback expressly permitted by PREMORTEM-B L3.
Fitness: Setup planned copies on the system disk must leave25GiB (off-system fixed drives keep256MiB); configured backup budget refusal is visible; startup adoption <=30 seconds on >=8.3 GiB fixture. Record actual fixture semantics, seconds, all open guards and artifact hashes in RESULT-MAINREL.md. A source court never stands in for built-payload or real0400 rollback acceptance. New automatic custody uses one installer-owned container, default ArchHub/backups or a dedicated per-profile child of the visible backup_location preference. Source-relative identities prevent same-name journals colliding. Round3 explicitly authorizes adopting0400 manifest-backed copies into the same count/byte retention only after a newer verified copy exists. A new verified copy replaces the prior pin. Unknown directories and armed recovery remain protected.
Disclosure: founder was told before implementation that the existing installer backup would refuse below25GiB and show progress/budget errors; live installation stays717-owned.
Sources: https://jrsoftware.org/is6help/topic_isxfunc_execandlogoutput.htm ; https://jrsoftware.org/ishelp/topic_isxfunc_createoutputmarqueeprogresspage.htm ; https://github.com/Squirrel/Squirrel.Windows/blob/develop/docs/using/update-process.md (MIT repository; behavior only).

Round2: measured evidence uses typed immutable value records, preserving original names/values; migration deadline is a declared typed30-second constant, not an editable observation. Home corrections use existing catalogue/shared rail owners. Microsoft Windows Sandbox read-only mappings+LogonCommand are adapted for the requested single rehearsal script: guest-only installs, atomic screenshots/hash receipt, exact-owned bounded disposal, no host profile access. Source/host courts do not close guards3/7 or the built-main gate.

Round3: replace the previous pre-upgrade pin only after complete verified custody and final reserve admission; share one visible backup_location preference with the application node. Existing0400 manifest-backed copies join that retention. Bounded validated managed_directories in the SAME preference keeps previous custom destinations inside that owner after a location switch. Mandatory armed0400 custody remains protected outside the ordinary rotating byte budget; actual retained bytes are reported and existing bytes still reduce real disk free space. Once disarmed, it returns to ordinary retention. The updater waits for Setup and forwards its refusal text verbatim. Unknown connector entries are left unchanged with named warnings, and migration after file replacement is nonfatal. A profile-scoped installer mutex prevents concurrent pending-copy cleanup; it does not gate agent/workspace access. Founder-approved private GitHub-hosted Windows is the disposable rehearsal target; reuse the same guest script with a native runneradmin guard, capacity receipt and failure artifacts. No release upload, workflow execution or installation occurs in this lane.

## D-ADOPT Existing journal stays at its flat path; old traces have verified cold custody (2026-10-18, Codex ADOPT)
Request: F38 (founder: "the app stays light and opens fast"); BRIEF-ADOPT.md RESUME4: "ADOPT IN PLACE = the journal stays at its existing flat path"; "the app stays light and opens fast". No founder data, no installs.
Prior art: Firefox profile reuse -> keep the user's profile files at their existing location; Git gc -> heavy housekeeping off the command path; SQLite backup and incremental_vacuum -> durable verified pre-upgrade custody and bounded optional reclamation.
Replaces: boot full-copy/restore/full-digest upgrade pipeline and same-volume journal rename/recovery; full VACUUM at idle; external founder-only backup producer. Removed in the cumulative ADOPT patch, with callers recorded in RESULT-ADOPT-final.md.
Fitness: isolated Studio saved-edit HTTP usable within45seconds on the scaled chain-valid trace fixture with blocking-copy trap; ordinary edits cause0 full partition reproofs and0 archived startup reads; exact e41d56aa kernel opens/saves partitioned flat journal without accelerators; strict/whole thresholds unchanged, final receipts required in RESULT. Installed8GB acceptance belongs to717; this lane performs no installations.
Disclosure: before implementation, the user was told this lane keeps the journal at its flat path, moves backup into the product installer, and uses incremental-only maintenance. Historical typed trace roots have compact projections only after exact original-version cold custody; current graph Cells remain unchanged. Main Workshop Older exposes non-room indexed sessions only to its authenticated owner, with source/application ownership checks, deferred cold reads and the existing final room admission.
RESUME5: the same adopted authority signs a verified unsigned legacy-kernel suffix, with its original signed ancestry audited and an immutable signed bridge binding the exact history digest. Generic signed authorities cannot opt into application recovery. Setup reuses verified same-head custody before reserving another copy; only the latest pre-ADOPT work journal is pinned, ordinary copies follow count/budget retention, and armed-update backups remain protected. Setup and adoption share the existing exact trace-family classifier. Replaced: unconditional daily pinned copies and refusal after a valid legacy save. Fitness adds real finalize -> e41d56aa saves -> restart/audit/signed-save and five-install bounded-disk courts.

## D-001 Restore the product pre-commit gate and refuse unrecorded decisions (2026-10-17, Claude c91e research)
Request: F76
Prior art: ArchUnit -> architecture rules fail the build; MADR/Nygard ADR -> one record per decision
Replaces: the .githooks/pre-commit deleted in 458fb512 (2026-07-27); this interim check is replaced by compiler E0600 (ACOMPILER3R) and then deleted

## D-002 BABOOM presence defaults to the tray; no new store (2026-10-18, Claude 717)
Request: F31
Prior art: Windows notification area -> status as a tray badge and tooltip, details on click; Discord/Slack tray presence -> background agents live in the tray, never float over other apps
Replaces: the always-on-top BABOOM companion window and its floating "Reconnecting to ArchHub…" panel and "Open ArchHub" button (removed in this patch). The "new store" flagged by decision_check is a test fixture opening a scratch SQLite file inside tests_replica/test_presence1_acceptance.py; no product store is added.

## D-003 AGENTLINK2 - one Workshop mailbox (2026-10-18, Codex)
Request: F37
Founder verbatim: "Every agent talks through one shared message store with two tools; the machinery it replaces is deleted in the same patch."
Founder verbatim: "ONE store (the existing Workshop messages table) plus MCP `send(to, text)` / `read(since)` on the existing agent MCP server, for every agent. No owner binding, no recovery mode, no relay."
Prior art: mcp_agent_mail -> mailbox plus send/read shape supplied in the founder brief (checked licence has OpenAI/Anthropic rider; no code adopted or analysed); Claude Code agent teams -> named peers sharing tasks and messages (official docs, clean-room behavior); OpenDesign (Apache-2.0) -> declarative runtime definitions and one registry, no native-owner state machine.
Replaces: native_mcp_launcher.py, deferred_codex_binding.py, native_resume_guard.py, recovery-only MCP server and coordination owner/rebind/attachment tools, the six bound cloud chat APIs, the unused clean browser participant path, and the obsolete bound generic writer/ack/list/register/lens adapter branches. No owner API remains on shared messaging. Caller-map evidence identifies separate Work/file/host/cloud dependencies retained under their existing authority.
Budget: exchange <2 s for two started independent agent client processes, each with its own MCP connector, measured separately from installed acceptance; zero idle graph growth; bounded incremental public read, 100 rows/240000 bytes. Installed acceptance remains 717's post-landing court.
Told: 2026-10-17 user-facing plan stated shared Workshop send/read, same-patch deletion, no binding or new UI.
Identity: server observes authenticated local named-pipe PID and creation time. Codex threadId and OpenCode ai.opencode/sessionID are read only from host MCP request metadata, then namespaced under the OS-observed connector identity. The existing author field records a registry-based generated project/session label with that unforgeable key. Readable labels survive connector restarts; absent host session metadata, project labels can be ambiguous. No per-session owner map or registration exists. Model-visible tools cannot set sender or context; the local CLI host owns its MCP metadata. Caller-provided sender fields are refused. The verified dispatch, checkpoint and existing Workshop route/scope guards apply; an OS peer may send 30 accepted notes per rolling minute regardless of host session metadata. No graph enrollment, Work grants, founder-private reads or tool effect replay.

Primary metadata contracts checked 2026-10-17: https://github.com/openai/codex/blob/main/codex-rs/app-server/src/request_processors/mcp_processor.rs (host overwrites threadId); https://dev.opencode.ai/v2/docs/mcp-servers/ (ai.opencode/sessionID). These are protocol correlation fields, never a sender tool argument.

Retained callers: NativeWorkDelivery contact effects serve workshop_workflow native execution and independent review, plus workshop_session_start native CLI start. NativeAgentSession/file permit release/recovery serve governed Work/file/host authority only. Signed clean host serves Workspace Settings and host/Work effects; remote OAuth work.claim remains independently authorized. Workshop physical transport remains only for Work contact effects, cloud native-session discovery/interruption and Goose ACP owned-process cleanup. The development-only NodeServer moves into its sole real caller tools/serve_grandmap.py; its behavior tests remain.
Private integration: the obsolete archhub_message branch in 00.GOVERNANCE/03.AGENT-HOOKS/opencode_native_gate.py and the stale messaging allow/deny names in hooks/native_workshop_launch.py are replaced by the pinned two-file companion, kept outside the public product patch.717 must land that companion with the product; adjacent archhub_work and private reviewed-candidate readiness checks are preserved. Installed acceptance remains717.

## D-MAINFIX His saved graph always opens; the release never ships worse than the installed build (2026-10-19, Codex MAINFIX, landed by 717)
Request: F31 (founder 2026-10-18: "كسم ٣ ايام" and "يسطا أنا عاوز الابليكيشن يخلص هو ايه اللي عامل العطلة كل ده؟"); verifier NO-GO on 20261018-2100-ce671c2 vs installed 1030.
Prior art: Firefox places.sqlite -> recover and open on a hot WAL, back up in the background, never refuse the user's own data; VS Code extension host -> a failed provider degrades one panel, never blocks the shell from rendering.
Replaces: ADOPT's boot-time refusal when installer custody is missing or invalidated by a reader-created empty WAL (an empty reader WAL does not invalidate the verified head; unavailable custody opens with a warning); raw-cell-count source ranking (now committed head first); the Workshop lazy loader's cached rejected/pending promise.
Fitness: the saved graph opens on first boot after an installer backup (verifier OG/OGF rows); saved 5/6 reopen; Studio <= 45 s on the 8 GB fixture; every walk row >= installed 1030. Measured by the verifier re-gate on the built payload.

Round-two repair: MAINREL's automatic backup fallback admits only physical local NTFS/ReFS volumes outside registered or recognised sync roots, with its existing capacity reserve. Unknown storage is ineligible; no eligible location refuses before copying with one actionable sentence. Windows volume/storage queries and the documented HKLM SyncRootManager registration supply the facts; no third-party implementation is copied. Workshop navigation reuses the existing deferred canvas read before choosing its mailbox, then keeps that resolved root. Home remains lazy. Settings and chat-error walk drift is repaired in the verifier's selectors, with acceptance criteria unchanged. The verifier owns the actual 8 GB and installed-artifact verdict.
The large-journal conversation read also reuses the kernel's existing prefix index for proposal declines. Its former full-head scan held the transcript mutation lock while the UI said it was reading; acknowledged content remained intact. The 8 GB lane court reads the previously acknowledged messages, sends two new ones, closes/reopens the owner and reads them again without a provider replay. Conversation identity, content location and archive format remain the existing ones. Setup's existing nonzero preservation refusal stays fail-closed; the verifier must also abort its simulated upgrade on that exit code.


## D-OPENWS OPENWS — own-account workspace writes default to allowed
Request: F62 / OPENWS correction, founder 2026-10-18.
Founder verbatim: "وكسم البريميشنز وقفل الشغل ده حاجة انا قلت متتكررش مليون مرة"
English gloss: permissions and work-locking must never stop his own agents again.
Founder verbatim: "مبقولش نمسح البيرميشن سيستم"
English gloss: I am NOT saying delete the permission system.
WHY: ProjA August 7 work stopped because the owner's own account agents needed a per-session private-root grant. Registered folders belong to the account, across agent runtimes and restarts.
Prior art: VS Code Workspace Trust -> trust per folder once per user, inherited by extensions (https://code.visualstudio.com/docs/editing/workspaces/workspace-trust); macOS TCC -> persistent app-identity consent, no per-session ceremony (https://support.apple.com/en-lamr/guide/security-pdf/secddd1d86a6/web); Google Drive sharing -> the owner retains access while permissions govern other people. These are clean-room behavior references; no upstream code copied.
FIT: extend authorize_universal_cde_write, the existing write-admission owner. Read the active graph-held session's subject and registered runtime; compare the subject with the instance account. A missing grant document needs no key access. Registered-root signature, current graph, folder identity, path containment and real-harm checks remain authoritative. Existing grant, Settings grant screen, receipts and picker stay for real boundaries.
Replaces: the per-session grant requirement for the owner's own agents, not the permission system. No store, channel, launcher, router or permission system is deleted or added. Existing non-owner explicit-grant and governed Work paths remain.
Visible and reversible: Own agents write without asking defaults ON on Settings > Workspaces. Its boolean lives in the existing signed grant document; absent legacy documents inherit ON. Turning it OFF restores existing explicit grants/Work admission. Grant/revoke and retired-key migration preserve the setting.
Budget: zero founder steps (zero grant records, permission prompts, CNG/Windows key dialogs or picker interactions) for an owner-agent write into a registered workspace, measured on the installed app. Isolated runtime evidence is separate from installed-app acceptance. Integration owner 717 measures the installed app; this lane must not install or touch live profiles.
Pre-mortem: a caller-supplied owner flag would allow impersonation; account identity is therefore read from the already authenticated graph-held session. A missing grant must not trigger credential initialization. Permission bypass must not admit private content into public targets or destroy data without a verified copy. Independent source review and runtime refusal courts cover these failure modes; unresolved installed fitness is disclosed in the final packet.
DROPPED: deleting permissions, new permission machinery, per-session owner grants, prompts and founder chores.
Permit evidence: optional write_evidence uses logical registered source_path/copy_path on the existing issue/receipt API. Public targets require an actually public registered source whose bytes match the proposed digest. Changed/deleted targets require an actual separate private copy; its root/path/content are bound into the existing signed container_digest and rechecked at receipt. No new grant or permit store is introduced. The external executor remains responsible for the interval between admission and writing; this patch does not claim atomic filesystem transactions.

## D-AGENTDECLARE One declaration node per session in the Workshop mailbox
Request: F37 / AGENTDECLARE (founder repeated request, explicit lane build/patch/commit only; do not install).
Founder verbatim: "المفروض كل ايجنت يعمل ديكليريشن هو بيعمل ايه علشان كل الايجنتس تعرف فيبقى معروف مين بيعمل ايه وفين. بالتالي لو في حاجة متداخلة معاه بينه وبين ايجنت تاني ينسقوها مع بعض. ولو في حاجة جديدة يبعتوهالي ... تبقوا شايفين بعض وابقى شايفكم. مكان واحد للتواصل وطريقة واحدة، مش مليون تشانل وكل واحد بيتكلم في حتة ومفيش أي كوردينيشن ولا تواصل. يعني لحد دلوقتي ده متعملش ليه برغم طلبي المتكرر ليه؟"
WHY: the founder repeatedly requests visible ownership, automatic overlap coordination and findings in the app. D-003 already owns public Workshop messages; no new mailbox/service is needed.
Prior art: archhub-prior-art and D-003 first; MCP Agent Mail -> generated identities, advisory path intent, shared threads, human oversight; Slack -> presence/status in the existing workspace; GitHub CODEOWNERS -> path-triggered notification; Linear -> assigned task/status. Common core is visible responsibility; MCP Agent Mail adds conflict context, Slack human presence, CODEOWNERS automatic path detection. Official behavior only, no third-party code imported. MCP Agent Mail Python now says superseded by Rust; its MIT-named licence has a vendor-use rider, so learn-only.
SOURCES: nodelang/native_agent_mcp.py; nodelang/installed_workshop_coordination.py; docs/DECISIONS.md D-003; https://github.com/Dicklesworthstone/mcp_agent_mail ; https://github.com/Dicklesworthstone/mcp_agent_mail/blob/main/LICENSE ; https://slack.com/intl/en-gb/help/articles/201864558-Set-your-Slack-status-and-availability/ ; https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners ; https://linear.app/docs/assigning-issues
FIT: existing authenticated MCP send/read plus declare(task,paths,status,request_id); graph relation nodes with field sockets, stable OS-bound session keys, exact paths and process liveness. Declaration rows and founder inbox are lenses inside the existing Workshop node. Home consumes the same current declaration rows, once per Workshop/session, without adding observed native contacts to the working count. Overlap notes reference both declaration nodes; send(reply_to=...) settles their thread. Findings are addressed to founder in the same messages table. Private conversation contents never auto-copy into the public mailbox.
DROPPED: a second service/store/router, advisory leases that can refuse the founder, separate agent registration, peer-chat pipes, scattered findings, copied private replies, a second UI panel, and graph heartbeat writes while idle. Existing governed Work/native execution remains an action adapter, with task text and completion replies in the one Workshop mailbox.
Replaces: BOARD.md + Workshop chatter. Public Workshop ask/send/reply forward to Workshop; public bridge serve/connect/reconnect no longer start an agent-chat pipe. Native task control passes only a mailbox pointer; task body and authenticated completion use Workshop. Old BOARD custody/dispatch writers belong to the existing governance/install owner; they archive to its digest when this installs, not during this no-install lane. Bootstrap coordination remains the explicitly requested BOARD STEP until that cutover.
Budget: zero agent messages outside the mailbox after install; zero new stores/services; zero graph heartbeat growth; no declaration/overlap refusal of founder work; whole MCP response below 256KiB, continuation below 240000 serialized bytes. Nodes accept at most128paths/16KiB, bounded relation traversal; messages retain existing rate limit. Fitness measured in isolated app/process courts; installed acceptance and BOARD cutover remain integration-owned.
Pre-mortem: reordered overlap claims can conflict on idempotency; canonicalize the pair/content/refs. Unicode can exceed a UTF-8-estimated pipe bound; budget the complete ASCII-escaped envelope. Process reuse can leave stale ownership; compare PID creation time. Missing app/declaration must remain an advisory reminder, never a gate. Private model output must retain its audience. A task receipt must survive immediate declaration completion; the same mailbox can read archived declarations.
Native completion limit: OpenCode discovery exposes process.pid as runtimeId; use that observed generation. Codex discovery has no per-target process identity, so completion remains uncertain/recipient_identity_unverified; a host correlation label is insufficient. Dispatch and Workshop participation remain available. No second identity registry is introduced to hide this limit.
Adversarial review: independent review in evidence/agentdeclare/review.md identified these concrete risks before court acceptance. Final revision-bound outputs and unresolved integration conditions are in RESULT-AGENTDECLARE-final.md. FOREIGN-SEAM: PM explicitly released the advisory pre_commit.py splice; 717 integrates and compiler owner reviews at landing.


## D-AGENTLINK Backend-only continuation of the researched Workshop fit
Request: F37 / AGENTLINK BUILD NOW, followed by failed-MCP and outside-cwd headless evidence. Candidate only; no installation or all-provider activation claim.
WHY: one visible thread must carry responsibility, overlap, findings and replies without routine grants or hidden peer-chat copies.
SOURCES: reviewed lane RESEARCH.md; existing D-003/AGENTLINK2/native_agent_mcp; MCP tools specification https://modelcontextprotocol.io/specification/2025-11-25/server/tools ; OpenCode plugin events https://dev.opencode.ai/docs/plugins/ ; permission patterns https://opencode.ai/docs/de/permissions/ ; adopted Goose ACP/MCP owner. Agent Mail/Slack/CODEOWNERS concepts are clean-room behavioral references; no third-party code copied.
FIT: existing OS-bound MCP declarations and advisory overlap; existing Work roots and conversation content behind the design's data functions; Goose's existing ACP adapter receives the same native MCP extension. Native wake-up control carries a validated public mailbox reference and Work root. All reply text stays in Workshop. Real provider outcomes require matching stored reply identity; plain vendor text cannot become a receipt. Persisted non-dispatch permits a distinct attempt; started/uncertain effects remain idempotent and are not replayed. Task projections expose bounded thread truncation and the mailbox continuation.
DROPPED: another channel/service/store/router, blocking reservations, fabricated completion, unrelated-provider substitution, private-to-public copying, app UI, installation. The old bridge CLI serve/connect/reconnect and answer protocol no longer establish public peer chat. Legacy state cleanup/discovery/native control remain separate from public text delivery.
OpenCode: terminal failed-tool events settle the exact admitted call; trusted-directory config allows only explicit roots and agent rules while the native gate remains active. Pending task control emits at most three follow-ups in the same thread. The release builder must qualify real OpenCode plus Goose, shared overlap readback, exact bytes, outside-cwd read and failed MCP recovery on fresh isolated state; any missing condition refuses packaging.
Limits: client specs are not installed client connections; Codex completion remains uncertain without a supported discovered PID; Antigravity must actually provide matching native session metadata. The new data API names unsupported internal native dispatch instead of silently choosing another provider. Existing built-in workflows keep their execution authority. These limits stay visible at integration.
Prior art: lane RESEARCH.md (41 dated sources): MCP 2026-07-28 spec -> tool transport; A2A -> explicit task/result states; Agent Client Protocol -> per-provider adapter boundary; MCP Agent Mail -> advisory file reservations with conflict report; GitHub CODEOWNERS -> path-triggered overlap notice; Slack -> one workspace with threads.
Replaces: BOARD.md and Workshop peer chatter as agent channels; new state: opencode_native_custody.py holds OpenCode tool-call settlement, and tools/real_app_check/agentlink_release.py writes the release-check evidence (lane RESULT-AGENTLINK-final.md); no second message channel.
Grand Map: orchestration (existing domain key); no new planning registry or unearned installed closure. Supplied founder ledger rows remain carried by the lane result.


## D-INSTALLFIX Setup owns SQLite clean close and verified custody
Request: F31 office release / INSTALLFIX, founder: "No, fix it in the product". Five Setup exit7 failures blocked the update. Preserve all saved rows; retry the same build; no live install by this lane.
Prior art: SQLite -> WAL/TRUNCATE and last-connection close (public domain); Microsoft Restart Manager -> resource/PID-generation discovery; Inno -> PrepareToInstall before replacement; Chromium -> installer lifecycle tests; VS Code -> product-owned updates (behavior study only). Full dated comparison: INSTALLFIX lane RESEARCH.md. No vendor implementation copied.
Fit: extend the existing application_recovery_files.py custody owner. Setup extracts its stdlib-only installer_closed_profile.py helper, discovers the same bounded journal inventory and companions, stops only verified ArchHub runtime holders, recovers/checkpoints under SQLite exclusive mode, verifies quick_check, then retains deny-write leases through backup/hash/readback. Unknown holders are named and left running. NTFS long resource names use existing short aliases. No store, service, identity or channel is added.
Replaces: file-existence-only WAL/journal refusal with content plus live-writer custody checks; fixed-name/manual driver prebackup is removed by the supplied SPRINT-INSTALL.patch at integration. Existing backup staging already uses unique names and verified reuse; same-build changed and unchanged retries exercise those paths unchanged. No source store or sidecar is manually deleted.
Fitness: zero lost/changed committed rows; zero unknown processes terminated; no new custody copy for identical same-build retry; source+backup row hash equality. Isolated Inno baseline7 -> current0 -> same-build0 on the founder's SHAPE, including a77076992-byte WAL and an empty WAL; graph/conversation/accelerator/legacy rows retained. Exact final proof hashes and targeted counts belong to RESULT-INSTALLFIX-final.md, not this decision. Full product packaging, design/release gate and installed acceptance remain717-owned.
Pre-mortem: a venv redirector's child has a different image/PID (pin actual process generation, owned argv[0] and configured base interpreter); helper respawn races (bounded close retries and retained leases); unrelated scripts can contain module names (parse actual invocation/AST); hot rollback journals (let SQLite recover); resource paths beyond MAX_PATH (existing aliases); changed same-build rows (unique custody, never overwrite old bytes).
Recovery: revert the code change through the same gate. Checkpoint moves committed WAL frames into the same SQLite file; verified existing custody/retention remains authoritative. This lane never touches the founder profile or installs the product.


## D-004 DESIGNWIRE: approved source becomes the studio (WIP)
Request: F30 (existing design ledger row), refined by DESIGNWIRE: "the approved design BECOMES the app; the backend is wired to it through its one data file"; no install in this lane.
KEEP: existing compiled/ build, DS path, authenticated backend owners, native BABOOM lifecycle and sprite.
ADAPT: approved UIATLAS JSX into studio; api.js translates actual canvas, signed interactions and Workshop data-api; missing operations return explicit not_connected.
Replaces: replaced studio screen modules in the same patch; history retains their prior bytes.
Prior art: MSW -> network boundary; Storybook -> one component source; Figma -> production component bindings. Sources: MSW browser guide (https://mswjs.io/guides/integrations/browser), Storybook network boundary (https://storybook.js.org/docs/writing-stories/mocking-data-and-modules/mocking-network-requests), Figma Code Connect (https://www.figma.com/blog/design-context-everywhere-you-build/). Reused boundary patterns only; no new dependency, store, router or vendor code.
Measured isolated build: 40 compiled files, 861197 output bytes; 49 rendered/backend checks, zero console/page errors; 38 reference/app screenshot pairs. Evidence bound by compiled manifest 0ba0985b4a7a40d8993c2f0e16fea9288fcb82a405d728766438fb7f82fbe664.
Not a release verdict: original 123 prototype PASS assertions are inventoried separately; their simulated backend outcomes are not claimed as real. Contract placeholders for fork/Convert/import/save/general approval require exact owners before equivalent success assertions can pass. No install.

## D-005 NEWAPP: same product; typed migration candidate, installed acceptance pending
Request: "أنا بس عاوز كسم أي حاجة غلط تتمسح وتتعاد من الأول بكل بساطة" (I want anything wrong deleted and redone from scratch, simply), followed by the requirement to send a working app on the approved design through the existing update.
KEEP: repository/history, QtWebEngine, compile_studio, Inno AppId, installation/profile locations, quiet_update feed, OS-protected account session, host bridges and Goose pin. No new product, shell, channel, installer identity or dependency.
ADAPT: the supplied DESIGNWIRE source. Account controls use cloud_signin's existing PKCE/loopback owner; a browser lease no longer claims account identity. Window actions use the existing Qt window through Qt's bundled WebChannel library. The separate supplied RELEASE-GATE remains the one acceptance owner; an overlapping harness experiment was removed without shipping it.
REPLACEMENT BOUNDARY: typed graph_documents and read-only graph_migration are candidates. They do not activate another desktop store. The old physical persistence cannot be deleted or switched until full semantic migration and installed-update proof exist. The inherited DESIGNWIRE patch removes the replaced Studio screen modules in this same change; git retains their prior contents.
Prior art: ComfyUI workflow JSON (https://docs.comfy.org/specs/workflow_json) and Houdini node groups (https://www.sidefx.com/docs/houdini/nodes/index.html) separate a user's graph document from execution traffic; learn behavior/schema boundaries only, no GPL or vendor code copied. SQLite strict tables and transactions (https://sqlite.org/stricttables.html) keep graph heads typed. Inno's stable AppId (https://jrsoftware.org/ishelp/topic_setup_appid.htm) preserves upgrade identity. Qt's documented renderer helpers are retained; one application owner does not mean disabling Chromium process isolation.
Measured candidate only: archived source 10,035,601,408 bytes; extracted 11 user nodes, 114 parameter records, 3 wires across 15 inspected application domains; 3,818 settings parameters round-tripped. Candidate store 1,597,440 bytes; open/read 16.70 ms. Source and persisted graph digest matched. These counts cover the extractor's semantic selection, not a full installed migration verdict.
Installed budgets remain unmeasured: usable window <=5 seconds; gesture acknowledgment <=100 ms; same account/data after the old updater installs the new package. The migration report must retain that distinction. No architecture acceptance or release is claimed.
Pre-mortem: hidden placements in product domains, legacy parameter types/assembly internals, cross-scope wires and generated Work can be misclassified. Import uses the existing user-placement classifier, traverses domain memberships and refuses ambiguous parameters, malformed sockets and wires crossing unmigrated nodes. Adoption remains pending complete semantic comparison. Candidate output is exclusive and read-back verified; no original database or secure account record is modified. Resume never overwrites an existing target.

## D-006 NEWAPP: Workshop public mailbox survives UI shutdown
Request: 717's FOUNDER PRIORITY: "the mailbox/Workshop must work with the app UI closed (one small always-on owner or file-backed mailbox inside the app install, same store)"; a real send/reply between agents with the app closed belongs in the first update.
KEEP: Workshop, MCP send/read/declare contracts, the selected profile path, existing Workshop conversation tables, public/private reply checks and OS-observed sender process lineage. Work/host authority is separate and unchanged.
REPLACE: native_agent_mcp's ordinary-mail runtime-pointer/signing-key dependency and the duplicate in-app mailbox implementation are removed. Both call workshop_mailbox; there is no new daemon, runtime, database, relay or message channel. Declaration writes move out of graph cells into typed rows in the same file. The selected profile must already contain its conversation binding; no replacement database is created on missing state.
Prior art: existing MCP stdio session tools and SQLite transactions are the adopted implementations. Jupyter's frontend/kernel lifecycle and VS Code's extension-host lifecycle are comparison patterns: frontend visibility is not the lifetime of durable work. No vendor implementation is copied. RESEARCH.md in the governed NEWAPP lane holds the source comparison.
Candidate evidence: two separate MCP processes exchanged a threaded message through the same file, re-read distinct senders, excluded a private message and refused its private reply reference. The graph sentinel digest was unchanged; no Qt window, graph owner, runtime-pointer resolution or signing key was opened. The fixture was 118,784 bytes. This is transport-process evidence, not two independent AI agents, installed acceptance or the old-updater test.
Budgets: ordinary messages must not read or mutate graph rows, spawn an application owner or prompt for a key. Real installed timing and a two-agent closed-app roundtrip remain unmeasured and OPEN. A missing primary conversation binding requires completion of the first-update migration; it is not permission to create a second profile/store or silently adopt another file.

Independent candidate review exposed unstable per-process addresses, broad ancestor
liveness, lost trusted in-app context and an unindexed quota scan. The same mailbox
now keys display addresses by host session metadata, captures the nearest observed
native runtime generation at declaration, and never follows surviving desktop
ancestors after that runtime exits. External pipe metadata cannot select a session;
trusted in-process application turns retain their own context. Execution authority
is unchanged. Sends accept an explicit sender-scoped retry key; quota lookup reads
at most the latest 31 indexed messages for that author. Old dead declarations are
selected outside the write transaction and deleted only if still stale. No new
database, service, transport or dependency was added. These are candidate repairs,
not an installed verdict; the final source still needs admission and real update
qualification. Account projection also stopped using local transport principals
as account IDs or names; it now follows the existing account owner's answer.


### NEWAPP integration: launcher and approved-design packaging
Founder request: "أنا بس عاوز كسم أي حاجة غلط تتمسح وتتعاد من الأول بكل بساطة" (delete and rebuild what is wrong, simply); same app through its existing update. 717 additionally assigns the root launcher move and every caller to NEWAPP.
KEEP: QtWebEngine, Inno AppId B6C0E10F-1F8E-4AAB-9A8F-4F2E3A2C4BAE, existing install directory, shortcuts, quiet_update and profile owners. Move the sole implementation to nodelang/launcher.py; desktop.py remains its existing module delegate. Relative application paths now resolve from the product root. Installer close recognizes old/new launch invocations; rollback retains support for old payloads.
ADAPT: manifest inventory is the existing compiler's output authority, replacing the retired fifteen-script inventory. Names are bounded, unique, local .js filenames; exact output inventory and hashes remain required. The installer deletes only explicitly retired product source/generated files and the old launcher. No data directory sweep.
Prior art: Qt's application/renderer ownership (https://doc.qt.io/qt-6/qtwebengine-overview.html) and Inno's stable AppId upgrade semantics (https://jrsoftware.org/ishelp/topic_setup_appid.htm). Existing mechanisms retained; no external code/dependency copied.
Source evidence: RESUME-LAUNCHER.log and RESUME-JS.log in the NEWAPP lane. Installed budgets remain <=5 s usable window and <=100 ms gesture acknowledgement; neither is measured or claimed by these isolated checks. 717 owns the installed/update qualification. This record does not admit or ship the complete application.

## NEWAPP external plugin reachability and runtime parameters
Founder RESUME 9: "declare that external entrypoint ... (no unused import)"; "move hard-coded behaviour into node parameters". KEEP the existing compiler, Workshop catalogue and desktop/update owner. ADAPT the authoritative NEWAPP intent with the exact Claude plugin source and Git blob digest; the scanner hashes the bytes it actually parses and follows real imports. No external code is executed or copied into the app. Undeclared, changed, missing and duplicate sources refuse. Registered UI navigation targets and terminal status messages are distinct from behavioral configuration; unregistered routes and actual timeout literals still refuse. Qt/VS Code explicit entry ownership and PyPA plugin entry-point metadata are prior art, learned from documentation; no vendor code copied. RETIRE implicit import workarounds and inline launcher/UI timing values. Existing node parameters and matching sockets now own those timings. Installed budgets remain <=5 s usable window and <=100 ms gesture acknowledgement; measurement is pending 717's installed gate, so this is not an installed decision verdict.

## NEWAPP candidate build from its assigned lane
Founder RESUME 1: "Work in a git archive/worktree copy inside this lane folder, NOT in the canonical checkout" and "717 installs". KEEP the single Inno/quiet_update builder and reviewed byte manifest. ADAPT its candidate path resolver to the authorized 01.WIP/PRODUCT copy layout, with output restricted to that lane's WIP and outside source. Snapshot hashes, ancestor checks, public payload allowlist and installer identity stay enforced. RETIRE the assumption that all reviewed candidates are built in the canonical checkout. Git worktree and GitHub Actions checkout are the two documented prior-art products for isolated source builds; no code copied. Missing routine register paperwork does not block. Installed <=5 s window and <=100 ms gesture budgets remain unmeasured; this is a build-path repair, not installed acceptance.

## NEWAPP immutable registration replay
The existing builder refused main's registration-only 633f2a0 because its declared REPOCLEAN intent is introduced by that same registry commit. Founder instruction: governance organizes and never blocks routine work; keep repository history. KEEP immutable authors, trailers, per-commit semantic admission and parent authority. ADAPT only classification of a strictly additive registry-only commit introducing its own declared intent: it is admitted by the already compiled ACOMPILER2B registry owner. Mixed product edits, changed/removed old authority and policy changes retain their original context and refusal. No history is rewritten, no baseline moved, no source check skipped and no cached PASS. Git immutable objects and compiler bootstrap phases are prior art; source is read, not executed. This is not a release verdict; installed budgets and the fixed founder-path gate remain required.

Saved Brain scope reopening: the Workshop Workbench replaced raw Workshop/Work registry cards but retained their old presentation-wire membership. Lazy restore then treated that hidden-endpoint system wire as a user canvas wire and refused reopening. Restore the existing Workshop owner before opening Brain, and remove the exact obsolete Brain wire incidence in the same owner reconciliation. The underlying authority and user wires remain; malformed user endpoints still refuse. The close/reopen proposal test reproduces the defect and checks persisted content, not source text.

## D-007 REPOCLEAN: revert the six-area relocation until it is repo-only (2026-10-21, Claude 717)
Request: F4
Prior art: Debian -> packaging layout is separate from installed file layout (dh_install maps source to /usr); Electron Forge -> repository folders never dictate the installed app tree (the packager maps them)
Replaces: the relocation commits 818ff56f and e0e9898b on main. Their payload moved the installed layout (ArchHub.iss DestDir {app}\01.APP\nodelang and {app}\03.TOOLS, host bridge payload under 01.APP/bridges/<host>/<year>, ReviewedCore.cs manifest regex, colleague_setup install-root paths); an update over the installed app would land a second application tree. SWITCHFIX and APPROVALS are carried over at their original paths; the relocation's woff2 non-code rule is kept. The next relocation lane moves repository folders only and leaves the installer, launcher and every installed-relative path untouched.

## D-008 REPOCLEAN3: repository identity is independent of installed layout (2026-10-21, Codex REPOCLEAN3 lane via 717)
Request: F95 (REPOCLEAN3), founder: "ايه الريبو اللي مش مترتبة ولا فيها حاجة شغالة دي؟" (the repository must be organized and working). D-007 remains binding: no installed-tree relocation.
Prior art: Debian -> dh_install maps source patterns to explicit installed destinations; Electron Forge -> packagerConfig separates repository inputs from package outputs; Cargo workspaces -> members move because consumers resolve them through the manifest
Replaces: path-dependent compiler semantic identities and deletion/addition scoring for recognized source moves; existing compiler and admission owner are extended, no second compiler. Source identity is emitted by the same binary and consumed against immutable baseline/candidate inventories; duplicate identities refuse admission. Physical paths remain authoritative for scope checks.
Fitness: zero relocation file/bucket regressions; source file destinations and bytes compared between native and relocated snapshots; installed-relative strings and all non-Source Inno text remain unchanged. No installation or behavior change is authorized; 717 owns release acceptance. Research: official Debian, Electron Forge and Cargo docs linked in the REPOCLEAN3 handoff research.

## D-009 NOKEY: the account is the identity; no signed-owner key layer may block the app (2026-10-22, Codex NOKEY lane + Claude 717)
Request: F98 (NOKEY), founder 2026-10-22: "الغي اللاير دي ... امسحها" (cancel this layer, delete it); "مش عاوز الخرا ده وأي حاجة شبهه هتعطلنا" (nothing like it that can block us); "ما ميتين أم اي حد يعمل أي حاجة ما هو ده الابليكيشن أصلا" (anything may act on ArchHub, that is the app); "احنا مش قلنا الاكونت هو الكي مش الجهاز" (the account is the key, never the machine); "الاكونت بتاعك على آركهب هو اللي بيشغل كل حاجة ... الويبسايت والكوكبيت ... وكل السيتينجز" (the ArchHub account runs the app, website, cockpit and every setting). Root: STAGE2B (4318376b) and ADOPT (397edc0f) made coordination, Workspaces, brokers and the Workshop agent channel depend on a signed commit owner adopted only after idle archival; on his migrated graph it never happened and every normal start refused with "selected application has no bound signed commit owner". No decision record existed for that layer.
Prior art: VS Code extension host -> local extensions talk to the editor over a local channel with no per-machine signing ceremony, identity from the signed-in account; Docker Desktop -> the local engine socket is trusted by being local to the user session, no adoption step before the CLI connects; both separate other OS users by socket ownership, not by an application key.
Replaces: the signed coordination identity and request envelope, caller-key bootstrap, independent coordination graph opener, automatic signed-owner binding on startup, idle finalize, dead bind_workspace_settings forwarding, the signed workspace-roots state statement with nonce, and the canonical-instance manifest read. Coordination binds to the running desktop application and its one CellStore; the identity is the signed-in cloud_session account; Settings -> Workspaces asks the same keyless owner route (POST /api/universal/workspace-roots) and reads the registry current state from the owner (GET /api/universal/workspace-roots-state). The Workshop mailbox keeps one store: the conversation store beside the graph. Historical signed-archive verification stays an explicit migration/audit API outside every normal connection path.
Fitness: a graph with no signed owner round-trips a Workshop message and an actual broker HTTP call that persists on reopen (red on the previous main with the exact ValueError); another OS user is refused by socket ownership; shutdown drains admitted requests before the graph closes; Workspaces forwarding, wire, graph-current, machine permit and private-grant courts pass on the keyless route (111 green at review). Timings are typed keyword defaults. No key, expiry window or idle gate remains on any path that can stop a connection (memory feedback_no-keys-no-blocking-gates).


### D-009 update — online desktop sign-in (2026-11-21)

The founder requires an archhub.io account to use the official desktop app, including when it opens a workflow file directly. The existing Google sign-in flow returns to the app through PKCE. The desktop verifies the protected session at the existing pinned `/v1/me` endpoint. The sign-in screen can open offline. Work requires a live account response. Sign-out or connection loss preserves drafts and stops new work. Reconnecting the same account resumes its workspace. A different account must not inherit the previous account's unsaved work. The website and repository remain public.

### D-009 implementation completion: WSOWNER

Founder request WSOWNER / F98: "the ArchHub account runs everything, every setting"; F97: "every visible button works". The installed NOKEY desktop owned coordination but Workspaces still called methods and signed-authority fields held only by the retired clean HTTP consumer.

KEEP the existing catalogue validation, folder identity/overlap checks, public hook projection signer, private-root grants, native folder picker, transport peer/Host/Origin admission and the selected CellStore. ADAPT the existing Workspaces/boot/private-grant methods into WorkspaceRootsOwner, inherited by both consumers. The desktop binds catalogue records to its own UniversalApplicationRegistry/account and journal using the same CellStore record pattern as SettingsOwner, with an index and one record per root. Existing clean-catalogue data is decoded from this same journal through its optional historical metadata index; the next write retains it in native records. Historical Cells are preserved; the native index is authoritative thereafter. No graph opener, signed-owner binding, caller key, new connection credential, admission ticket, process, manifest or canvas change is introduced. The existing hook-projection key and local grant protection remain; neither is a coordination admission ceremony.

The desktop HTTP route and SettingsOwner call the shared implementation in-process. Private-grant projection checks take the owner's current registry state, and session lists use its existing in-process session reader; these paths do not call back into their own HTTP/pipe server while holding the graph lock. External callers still use the keyless 8474 surface. Native requests reject obsolete signed-approval envelopes before any catalogue write; the retired consumer retains its explicit historical API. Registry digests include the existing projection's actual key_id, including app-written projections.

Prior art: VS Code's workspace-scoped settings service and Obsidian's vault-scoped settings attach settings to the opened data; MCP 2025-11-25 specifies loopback/Origin boundaries. Sources: https://code.visualstudio.com/docs/configure/settings , https://code.visualstudio.com/docs/editing/workspaces/workspaces , https://obsidian.md/help/data-storage , https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2025-11-25/basic/transports.mdx . Lane RESEARCH.md records the source dates, common core and fit. No vendor code or dependency is added.

Fitness: behavioral courts on the plain desktop fixture post list/state/register/grant/revoke/unregister through real CleanCoordinationHost HTTP, exercise the authenticated desktop browser route and picker callback, forbid self-forwarding during in-process Settings reads, retain missing-root refusals, and check persistence without a signed owner. List/state reads must commit nothing. Historical roots and fingerprint-only enrollment must survive native read/write/reopen. Timings remain typed keyword defaults. These isolated courts are not installed-app acceptance; 717 owns main landing, full release/design gate and updater installation, followed by visible Workspaces verification.
## D-010 WSINJECT: addressed Workshop notes reach the live session
Request: founder WSINJECT: "Workshop تبقى هي كور الووركشوب" (Workshop must be the core of the Workshop), "دايركت انجيكشن" (direct injection). A pull-only addressed note can be ignored and is insufficient.
Prior art: Slack mentions push while the channel remains the record; MCP 2025-06-18 logging supplies notifications/message and tool results can carry additional content. Sources: https://slack.com/help/articles/360025446073-Guide-to-Slack-notifications and https://modelcontextprotocol.io/specification/2025-06-18/server/utilities/logging and https://modelcontextprotocol.io/specification/2025-06-18/server/tools .
Replaces: pull-only addressed-note delivery. Extends the existing Workshop native adapters, shared_agent_mail sink, archhub-agent tools/call boundary, receipt projection and Studio message thread. One history store and unchanged message schema; no new channel, launcher, agent runtime or model. Native execution authority stays separate from untrusted public peer text.
Fitness: targeted RED courts precede implementation; fixture-native socket reception, real MCP notification/result delivery, once-only reminder/escalation and rendered message states are recorded with the lane patch SHA in RESULT-WSINJECT.md. Native submission is pending until recipient read/reply. Defaults are validated typed keywords (5 min reminder, 10 min escalation, 1 s application tick). Installed timing and activation remain for 717's main/updater acceptance; isolated measurements are never installed evidence.

## D-011 WSRECEIPTS: application-owned delivery progress without window lock contention
Request: F106 (WSRECEIPTS), founder 2026-10-22 "فين الابليكيشن يسطا؟" (where is the app) after build 29 froze on his live Workshop under eleven external polling processes. The application alone writes delivery receipts. External read/pending fallback uses mode=ro; external send/declare needs the running application. This replaces the per-message read receipt writes and external mode=rw fallback, in the same conversation database and message schema.

Prior art: Matrix Client-Server API -> the client posts a read receipt to the homeserver, which is the only writer; Slack conversations.mark -> the reader records one last-read cursor per channel instead of one row per message; SQLite WAL -> readers never block the single writer and a bounded busy timeout fails one request instead of the process. SQLite WAL/URI/busy-timeout docs (https://www.sqlite.org/wal.html , https://www.sqlite.org/uri.html , https://www.sqlite.org/c3ref/busy_timeout.html); Matrix Client-Server API v1.16 read receipts (https://spec.matrix.org/v1.16/client-server-api/#read-receipts); Slack conversations.mark (https://docs.slack.dev/reference/methods/conversations.mark/); Kafka 4.1.2 committed positions (https://kafka.apache.org/41/javadoc/org/apache/kafka/clients/consumer/KafkaConsumer.html). Learn server-owned monotone progress and short database transactions; no vendor code or dependency added. Lane RESEARCH.md records dates, common core and fit.

Replaces: read-time receipt writes by every caller and the external read-write fallback to the live conversation store (workshop_mailbox._read and call() direct path), and lock waits under owner.mutation_lock in the injection worker, HTTP and pipe paths. Same conversation database, one new cursor table inside it; no new store, channel or process.

The original note carries immutable recipient routing/control evidence; only the existing injection worker materializes receipt rows. The worker coalesces supplied reader since positions into one row per session in workshop_delivery_cursors inside the same conversation database. Fetching a page acknowledges nothing from that new page. Receipt messages remain in the room for existing badge projection but are omitted from agent read pages. A reminder requires an explicit cursor covering its receipt sequence; room head alone never acknowledges it. Late replies are reconciled independently of settled escalation parents. HTTP and verified-pipe callers use the same application sink, with independent connections to the same selected file and bounded busy waits outside mutation_lock; transport injection also stays outside that lock. No database, external table, service, channel, credential or admission gate is added; room message bodies remain immutable for archive/retention compatibility.

Fitness budgets: synthetic 60,000 addressed 1KB messages, ten concurrent real CleanCoordinationHost HTTP readers polling at 100ms while native delivery blocks for 5s across repeated ticks; each read <2s and each mutation_lock hold <200ms. External fallback must write zero rows, offline writes must refuse, and a ten-second held write lock must fail one request clearly while host reads continue and later writes recover (WAL and DELETE modes). Targeted and compiler results are bound to the patch SHA in RESULT-WSRECEIPTS.md. These isolated courts do not establish installed acceptance; 717 owns main landing, build 30 full release/design gate, updater installation and verification with the existing eleven external processes.
# GATECACHE — release admission inputs

Founder request F110: "After one new intent registration, the next release build re-admits only the new commits (minutes, not hours), and never times out rebuilding the compiler per commit."

ADAPT the existing strict_check command owner and build.py replay loop. When BABOOM reports idle/away, Cargo build runs before timed executable calls, once per unchanged source/configuration/binary in the release process; active/unknown presence retains the existing cargo run command until preparation is permitted; its JSON compiler-artifact selects the executable even with a configured target. KEEP all compiler rules. Set the existing Enforce compiler_timeout seed to600 seconds: the measured BelowNormal executable-only scan was439.688 seconds, multiplied by1.25 and rounded up to a whole minute. The original240-second executable attempt timed out; build and scan budgets are separate. Source/rules/configuration changes require another freshness build before execution. Scan stdout/stderr use temporary report files: a compiler descendant retaining inherited pipe handles must not extend the executable deadline; exit/schema/UTF-8 checks remain unchanged.

ADAPT the existing target/admitted.json key: immutable commit, compiler executable and pipeline/source digest, plus the effective intent's current registry entry and every HEAD intent's external_entrypoints. External pin additions, changes or removals invalidate every affected scan; unrelated entries without external inputs preserve prior keys. Historical checks still use the immutable parent registry and original author/why; additive registrations still resolve through ACOMPILER2B. The final whole-tree ratchets and exact HEAD admission remain mandatory. Legacy cache keys are safely cold once after this change; no unverified migration is attempted.

Learned from Bazel action-input content identity (https://bazel.build/remote/caching), Cargo freshness and artifact reporting (https://doc.rust-lang.org/cargo/commands/cargo-build.html), and MSBuild partial input/output invalidation (https://learn.microsoft.com/en-us/visualstudio/msbuild/incremental-builds). Replaces registry-wide cache invalidation and idle-release cargo run inside scan timeouts; no second store, runtime, authority or compiler. Fitness: unrelated registrations replay no old commits; an edited intent replays exactly its users; changed compiler identity invalidates all; a release-style executable scan on the real repository finishes below its measured600-second budget. Revision-bound results are in the GATECACHE lane RESULT-GATECACHE.md. Main landing/release/installation remains with 717.

# RELFLAKE — release gates on slow audited I/O

Founder request RELFLAKE: "release gates stop failing on a slow machine without weakening any proof". This is an isolated release-tool patch; no compiler rules, installed app, live data, security software or active release output changes.

ADAPT the existing AGENTLINK dependency preparation. Read exact-version registry metadata and SHA512-addressed artifacts from the account's existing npm cache through npm's installed cacache/semver readers. Restore only the required compatible closure into the disposable profile, independently verify archive SHA512 again in Python, bound decompression/entry counts and reject traversal, links, sparse files or manifest disagreement. Optional dependency optimizations are omitted (including an optional field overriding a required field); no lifecycle scripts execute. A missing cache retains the original90-second npm install fallback. Corrupt/unsafe bytes refuse. The account's1.18.21 plugin cannot satisfy the actual1.18.34 executable. Emit the required closure's minimal package-lock so OpenCode1.18.34 does not start another installer. No credential/configuration, qualification profile or PASS receipt is cached. Source digest also binds the new cache reader. Every existing real exchange/overlap, ordered filesystem/tool, governance and failed-call recovery proof remains mandatory.

Measured on this machine with actual release snapshot functions and the real allowlisted working candidate:567files,21517267bytes; inventory115.9435657s,copy43.7985836s, three re-verifications63.1327246/19.7499716/46.7577845s; total289.4085275s. Source revision context75be92da, scriptSHA2568e3f17cb437b6cb9934395616b131e24c265ec730e78a47194cb542d87934e55. The measurement stopwatch ran outside the existing budget so the full workload could complete; no file verification was removed. Test-only WorkingCandidate admission permits the lane's reviewed modifications and does not claim a clean public release build.

Set the existing aggregate copy/verification budget to420seconds:ceil(289.4085275*1.25/60)*60. KEEP all original stopwatch accounting, including every repeated rehash; KEEP every size/hash/plain-path/source-identity/committed-input check and all three Assert-BuildSnapshot call sites. No clock exclusions, retry, skipped gate or relaxed success predicate. This replaces only the unmeasured180-second machine-speed assumption. The initial inventory+copy already measured159.7421493s, so excluding only repeated hash time would leave little margin for the still-mandatory source checks and portability work.

Learned from npm content-addressed integrity (https://docs.npmjs.com/cli/v11/commands/npm-cache/), Bazel pinned external inputs (https://bazel.build/external/overview), setup-node's lock-aware package-manager cache (https://github.com/actions/setup-node), and pinned OpenCode Npm.install source (https://raw.githubusercontent.com/anomalyco/opencode/v1.18.34/packages/core/src/npm.ts). setup-node does not cache node_modules. The vulnerable installed node-tar7.5.1 is not used by this restoration path (GHSA-23hp-3jrh-7fpw); Python stdlib handles extraction. Full research, exact court results and three real fresh-profile AGENTLINK receipts belong to RESULT-RELFLAKE.md; main landing, full release and installation remain with717.

KEEP ownership of the constructed qualification application before invoking start. A startup exception must reach its existing close path before profile deletion, preserving the original refusal and releasing the SQLite handle. The behavioral court holds a real SQLite file open during an injected startup exception for each peer; cleanup must close it and remove only that fresh profile. No retry, force-unlock or ignored cleanup error is added. Real-provider limits remain release refusals and are recorded separately from local preparation and court passes.

RUN 3 founder authorization (717): the same OpenCode CLI first uses the requested explicitly free opencode model; only a new isolated-server stream error for that exact primary model stating `Free usage limit reached` selects `openrouter/thinkingmachines/inkling:free` once. The original turn deadline covers both routes. Unrelated/stale/title-model errors never trigger fallback. Explicit OpenRouter model selection requires the provider/model `:free` marker; all paid or unrecognized ids refuse before profile creation. Credentials use existing model_router.discover_key("openrouter") and child environment memory, never fixture files, argv or evidence. Evidence records requested/actual model and route reason; the selected route continues the same proof sequence and final exchange. No new router, paid request, retry loop, timeout increase, cached reply or waived proof. Current primary sources and fit are in lane RESEARCH.md.

Pin OpenCode small_model to the validated requested free model as well: its implicit provider-family title selection has no free filter. A live pre-final probe observed an unmarked automatic title model and is excluded from acceptance; no charge is inferred from the log. The explicit pin and existing server-start court prevent implicit paid title selection. Source observation and exact model identity are recorded in RESEARCH.md.


# FREEROUTE2 — bounded explicitly free release routes

Founder request: "the release agent check tries a second free OpenRouter model before refusing". ADAPT the existing `_opencode_turn`: requested free identity, then `openrouter/thinkingmachines/inkling:free`, then `openrouter/nvidia/nemotron-3-ultra-550b-a55b:free`, each at most once. Replace the single fallback; no second router, store, runtime or dependency. Learn the ordered fallback mechanism from [LiteLLM](https://docs.litellm.ai/docs/proxy/reliability) and [OpenRouter](https://openrouter.ai/docs/guides/routing/model-fallbacks), and streamed-error classification from [OpenRouter errors](https://openrouter.ai/docs/api_reference/errors-and-debugging).

Only fresh, exact-model, non-title stream errors or structured CLI errors for free quota, rate limit or harness-only403, empty output, bounded timeout, or a model's non-attempt of the required tool order can advance the route. Unclassified/auth/policy errors, failed native tools, and an attempted sequence without completed receipts refuse. Expected work-task-detach failure still requires the original paired native receipt and actual recovery. All original exchange, overlap, ordered completed-tool, exact-byte, outside-read, native-error/recovery, selected free stream and source-digest predicates remain required. The selected authenticated session supplies its own request and exact two-declaration overlap; prior attempts remain audit history and cannot qualify. Each fallback uses a fresh nonce so earlier files cannot supply its byte proofs.

The existing300-second initial turn deadline is unchanged. Each remaining identity receives a share of remaining time; credential lookup and child cleanup consume that deadline. No per-route restart of the total clock. Before retrying, the qualification-owned loopback OpenCode server must confirm cancellation of busy/retry sessions and an idle status readback through its documented API; the existing owned child runner bounds the entire HTTP operation, including slow response bodies. Credentials reuse the existing memory-only key. Success and refusal evidence retain each attempted free identity, nonce, assigned budget and classified reason. No retry of the peer/final exchange or of failed product proof. Fitness: real child-process courts on all classified failures, exhaustion, paid refusal, stale/unrelated/title logs, attempted/failed tools, deadline and attempt isolation; one bounded full real qualification on frozen source. Lane RESULT-FREEROUTE2.md holds exact outcomes; main landing/build/install remain with717.

# FREESEL — explicit release free-model allow-list

Founder FREESEL / Review 1 via 717: "replace the pattern with an explicit allow-list in ONE place in agentlink_release.py: exactly the release route ids (_FREE_FALLBACKS, _GOOSE_FALLBACKS, _GOOSE_MODEL, the requested OpenCode free model opencode/mimo-v2.6-flash-free). Anything not in the list is refused before any process starts, with a named refusal saying to add the id to the list deliberately. Keep the existing suffix/variant refusals as defence."

`_RELEASE_FREE_MODELS` freezes those exact identities at module load. The existing shared `_require_free_model` keeps GOOSEROUTE's single-variant grammar, then enforces membership; no selector-name patterns remain. `_free_turn` validates its entire pool before credentials or attempts; qualification entry and stream readback reuse the predicate. Unknown explicit-looking identities, including owl-alpha, also refuse. Changing a fallback tuple at runtime cannot enlarge admission. No routes, deadlines, proofs, dependency, build or installed-state change.

Prior art: [OpenRouter Auto Router](https://openrouter.ai/docs/guides/routing/routers/auto-router) documents dynamic model selection; [OpenRouter Free Router](https://openrouter.ai/docs/guides/routing/routers/free-router) remains a selector despite its free pool; [LiteLLM Access Groups](https://docs.litellm.ai/docs/proxy/access_groups) centralizes explicit allowed resources. Accessed 2026-10-25, publication dates unspecified. Lane RESEARCH.md records observed plain-source mechanisms. This replaces rejected fcf90b78's incomplete deny-pattern, extending GOOSEROUTE 7a8f5209 without weakening its suffix protection. Behavioral courts run red on main and green after, including every Review 1 bypass and every admitted route identity. No provider or installed-app acceptance claimed.

# GOOSEROUTE — peer and acknowledgement use the same free route walker

Run 3 (founder 717): carry FREEROUTE2 + GOOSEROUTE after ecf5f11f. Real release qualification reproduced build55's exact unique-declaration refusal: one OS-authenticated OpenCode connector row had native_session_id=null while the CLI stream had a ses_ id. Both completed declare calls returned the same root/sender; no second declaration existed. Bind the selected attempt to exactly one distinct (root,sender_key) from its own completed declare receipts, require exactly one matching persisted OpenCode row, retain any supplied native-session match and the fresh nonce request, then independently require its observed native process to be the qualification-owned server. Legitimate repeated declare calls can change paths/version but retain identity. Remove the invalid new-root subtraction from the prior d3aee89f/8a850c70 fix: the existing mailbox UPSERT deliberately preserves roots. Never rewrite mailbox metadata or retire production declarations. Missing, malformed, foreign, conflicting or multiple selected identities still refuse.

The queued free-model suffix court rejects nitro/floor/online and other stacked variants: the slug contains no colon and :free is the only final variant. No paid model or automatic selector is admitted. Full real release qualification, at most three runs, is authorized in a fresh disposable profile; release builds, installed/live state and out5x remain outside this lane.

Founder request: "the release Goose turn and final OpenCode ACK also try a second free model before refusing". ADAPT FREEROUTE2's existing loop into one shared walker; initial OpenCode, Goose and ACK all use it. KEEP existing300/180/150-second total deadlines and every original qualification predicate. Reserve at least120seconds for the first route when the total budget permits; refuse if authentication consumed that reserve. Remaining routes share only remaining time. Setup, cancellation and cleanup consume the original deadline. No second router/dependency/runtime/store or paid selector.

Goose tries dots-studio/dots-3-note-preview:free then thinkingmachines/inkling:free. Each route owns a fresh ACP process and a generated Workshop connector. The existing adapter optionally observes response errors in memory before its unchanged public redaction; only the same classified provider errors, no-send output or provider timeout can advance. Failed/pending tools, unclassified/auth/permission errors and incomplete attempted proofs refuse. All routes validate explicitly free identities before any process starts and record model, assigned budget and classified reason.

Each selected peer reply and ACK must be newer than that attempt's mailbox snapshot. Goose additionally binds its declaration/reply author to that attempt's trusted connector identity. Completed read receipts must contain the request/reply and exact overlap pair. The final predicates and evidence select the validated message ids; old attempts remain audit history and cannot qualify or veto the selected proof. ACK retains the selected initial OpenCode session and nonce and requires no file writes. Initial OpenCode tool ordering, file bytes, recovery, native governance, cancellation, selected free streams and source digest checks remain required.

Prior art: [LiteLLM ordered classified fallbacks](https://docs.litellm.ai/docs/routing), [OpenRouter ordered model routing](https://openrouter.ai/docs/guides/routing/model-fallbacks), and [ACP session setup](https://agentclientprotocol.com/protocol/v1/session-setup), accessed2026-10-24. Reuse plain-source mechanisms; no binary decompilation. Lane RESEARCH.md and RESULT-GOOSEROUTE.md record actual courts, compiler, probe and limits. A synthetic-MCP model-capability probe is not full release or installed-app acceptance. Main landing/build/install remain with717.

## D-012 Workshop send queue and reconnected-reply matching in the existing conversation store (2026-10-25, Claude 717 + Codex WSREPLY lane)
Request: F106 (Workshop delivery owner, extended); founder rule "Workshop = injection, not a log; addressed messages land inside the recipient session; unanswered ones escalate" (2026-10-22); live evidence 2026-10-24: dozens of false "No reply" escalations where the answer came from the same agent's new connection, and one Workshop message lost across the build 51 update restart.
Prior art: transactional outbox pattern (Debezium/Chris Richardson microservices.io) -> write the outgoing message durably in the same database, deliver after restart, delete once committed; Matrix client-server API -> client transaction id makes a resent message idempotent (exactly once); Slack/Matrix threads -> a reply is bound to the thread id, not the sender's socket.
Replaces: nothing exists. No new file or database: the workshop_send_queue table lives in the existing conversation store opened mode=rw (never created by this path). Rows are deleted as soon as the message is committed; pending rows are capped at 128 globally with a named refusal. Guarded expression/partial indexes (json_valid) are built on the first send only. Measured on a read-only copy of the founder's 2.1 GB store (63,221 messages): index builds 0.33 s and 1.81 s, first send 0.24 s, peak RAM 35 MB, file growth 0.5 MB; send median 1.5-4.1 ms and tick median 0.3-1.9 ms at 100,000 historical sends.

## D-013 Office/PDF libraries for the coordination-loop nodes (2026-10-26, Claude 717 + Codex NODES-OFFICE lane)
Request: F113, founder 2026-10-26, "أنا عاوز كل حاجة عملواه تتحول لووركفلو ينفع يتعاد ويتكررر بالنودز وتغيير الباراميتارز" (turn everything the sessions did into repeatable node workflows with parameters); the most repeated BAYATY loop (comment sheet -> check -> Excel deliverable with evidence images -> email draft) ran as one-off openpyxl/PyMuPDF/COM scripts every time.
Prior art: Power Automate -> Excel "read table / update row / add image" and Outlook "draft / reply / forward" are separate typed actions with parameters; n8n -> each Office operation is one node with editable parameters and typed inputs/outputs; openpyxl (MIT) -> pure-Python xlsx read/write with images and validation; pypdfium2 (Apache-2.0/BSD, PDFium) -> page text and clipped renders without AGPL PyMuPDF.
Replaces: the per-session ad-hoc scripts; no new bridge or store (engines use the existing Office/Outlook owners). Adds three pinned wheels to requirements.txt (openpyxl 3.1.5, Pillow 12.1.1, pypdfium2 5.8.0, about 30 MB installed); PyMuPDF deliberately not used. Fresh app venv built the release way imports all 12 engines; pip check clean.


# RELISO - release checks own their profile before app imports

Founder request: "the release build never touches the founder's real profile"; "the fix must not slow the build". Existing FIXWS86657d0a is retained. Its boot repair correctly acts on the selected profile; zero-idle's inherited-profile subprocess was incorrect. USERSIM's bounded model environment also inherited HOME/USERPROFILE. No installed/data changes.

ADAPT real_app_check.isolated_env as the one owner of seven fixture paths; AGENTLINK retains its provider exclusions and XDG roots. EXTRACT the existing tests_replica conftest guard into tools/real_app_check/profile_guard.py, leaving compatibility imports. The same pre-write audit refusal runs in check entrypoints, graph-owner/provisioning/model/poller children, zero-idle and publish checks, even with -I/-E; one receipt persists outside AGENTLINK cleanup and caught attempts exit3. build_release refuses3 rather than reporting advisory UNREACHED. Retain all original deadlines and release verdict predicates.

Prior art: Bazel sandboxing (https://bazel.build/docs/sandboxing), Windows Sandbox's explicit host mappings (https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-configure-using-wsb-file), CPython audit events (https://docs.python.org/3/library/audit_events.html), consulted2026-10-27; lane RESEARCH.md records versions and retrieval limits. Fit their explicit writable scope to existing helpers; no VM/dependency/new store/channel/second guard. Python audit is a correctness boundary for these Python checks, not an OS sandbox for hostile native code. Real-profile reproduction and installed app access expressly forbidden. Decoy boot, caught-write and original release-test comparison are the acceptance evidence; existing build gates still qualify the real release on admission.

## D-014 NOGRAPH: the app is nodes and files, not one universal graph (2026-10-28, Claude 717 + NOGRAPH-SERVER and DOCS-NOGRAPH lanes)
Request: founder 2026-10-27/28, verbatim: "عاوز حاجة سهلة زي جراسهوبر وداينامو و كومفي يو اي" (simple like Grasshopper, Dynamo and ComfyUI); "فكرة الابليكيشن بسيطة … بلوكات بتتوصل ببعضها" (blocks wired together); "زي البرامج اللي تعرف تسيف منها فايلات وتشيرها … وهي دي الوورفلوز والسكيلز" (like programs where you save and share files; those are the workflows and skills); "وكل حاجة نود معناها إن كل حاجة ممكن يتاخد منها وايرز وليها سوكيتس وباراميتارز — مش معناها إن كل حاجة محطوطة على … جراف واحد" (everything is a node = it can be wired and has sockets and parameters; NOT everything on one graph); "مش … جراف شغال طول الوقت وكل حاجة فيه شغالة ومعطلة الدنيا كلها" (not an always-running graph blocking everything); "أنا عاوز الأبلكيشن كله يبقى باراميتريك" (the whole app parametric); "أي كلام على جراف أو كانفاس … معناها … الووركسبيس بتاعت الكانفاس اللي فيها النودز اللي الايجنتس هتشتغل فيها" (graph/canvas = the canvas workspace of nodes where agents work); provider agnostic: everything works for ANY agent installed on the PC; "بس مش هنتخلى عن أي حاجة" (we give up nothing).
Prior art: Grasshopper -> a definition is one saved `.gh` file of components, sockets and wires; components re-solve when an input or slider changes, and the file is shared by copying it; Dynamo -> a graph is one JSON `.dyn` file, nodes have typed ports, Automatic run re-solves on edit while Manual waits for Run, and a saved graph is reused as a custom node; ComfyUI -> a workflow is one JSON file (also embedded in its output image) of nodes, inputs and links, executed only when queued and only for changed nodes, and shared by dropping the file in. Common core adopted: one document = one portable file; nodes with typed sockets and parameters; pure nodes solve on edit; side effects only on an explicit Run; reuse = save the document as a workflow or a skill.
Replaces: the universal Cell graph as the application store, its journal, agent enrollment into it, signed authority and relations at boot, and mutation_lock on the request path. `NoGraphServer` (`01.APP/nodelang/nograph_server.py`, commits 07a60e97 and 0e779a31) serves the same Studio from files: `.archhub` documents (`FORMAT.md`, `ARCHHUB.schema.json`), `settings/<owner>.json` (one small file per settings owner, replaced atomically), `workshop/messages.sqlite3` with Workshop, `settings/router.json` with `router.sqlite`, and direct host brokers. The launcher starts only this server; `application_server` is not imported and the graph journal is not opened at boot. The existing journal stays on disk untouched and unread; nothing new is written to it. The System graph remains as a live, read-only view of how the app is wired, not an editable store. Docs that described the Cell graph as the store (`SPEC.md`, `NODE-LANGUAGE-HANDBOOK.md`, `AUTHORITY.md`) are replaced in the same lane; their old bytes are kept in `04.DOCS/04.ARCHIVE/` with SHA-256 in `MANIFEST.md`.
Budgets (measured in a disposable profile with decoy graph files present): boot 0.403 s on the independent check (lane runs 0.533 to 1.072 s); 0 graph files opened from boot to shutdown; `application_server` not imported; 57 of 57 Studio routes answer (56 static paths plus the `brain-*` family), each from its real owner or a named refusal; graph coupling removed from the boot path: 45 files, 766 references. Evidence: `70.COMPANY/72.HANDOFFS/72.60-NEW-APP/APP-BUTTONS/RESULT-NOGRAPH-SERVER.md`. Routes whose data lived only in the graph answer an empty read or a plain `not_available` notice until their file owner lands; under "we give up nothing" each one is an open item, not a removal. Open: parametric solve (pure nodes re-solve on edit, effect nodes run on Run) and agent canvas tools are being built; installed-app acceptance remains with 717.


## D-PYQTPIN Release: PyQt6 and PyQt6-WebEngine pinned to the same minor (2026-10-29, Claude 717 + COURTOTEL lane)
Request: founder 2026-10-29, "ايه يسطا؟ فين الابليكيشن؟" (where's the app?) and the A5/F7 rule that a build is installed only after the full gate; the new installed-build gate (COURTOTEL) found a fresh install of release 20261029-0851-41fa167 refusing at setup: "ArchHub could not finish setup. Missing: PyQt6.QtWebEngineWidgets".
Prior art: uv / pip-tools lockfiles -> pin PyQt6, PyQt6-Qt6 and PyQt6-WebEngine to one Qt minor because Riverbank builds the WebEngine wheel against a single Qt minor; conda-forge pyqt/pyqtwebengine recipes -> pin both packages together to the same minor for the same ABI reason.
Replaces: the open range PyQt6>=6.11,<7 / PyQt6-WebEngine>=6.11,<7, which resolved PyQt6 6.12 with WebEngine 6.11 (DLL procedure error). Both are now >=6.11,<6.12. No new dependency. The installed-build gate (release_gate.ps1 -Installed) is the acceptance check for the rebuilt release.

## D-016 HOOKGUARD: one hook decision for every agent, hook-drift check, LiteLLM ban (2026-10-29, Claude Builder HOOKGUARD)
Request: founder 2026-10-29, verbatim: "ابعت للكوردينيتور وقول له اني عاوز كل الحاجات دي تبقى موجودة في الريليس الجاي" (tell the coordinator I want all of this in the next release); research rows rec_hook_decision_function_v2, rec_hook_drift_check; absorption plan C3, D7, D8, S0 (F20 LiteLLM ban).
Prior art: Cedar (AWS, Apache-2.0) -> permission rules as data, any forbid wins (policy text inside hook_decision.py: the compiler has no Cedar grammar); Betterleaks (MIT, gitleaks successor) and Kingfisher (MongoDB, Apache-2.0) -> secret scanners; Microsoft Presidio (MIT) -> PII recognizers; Invariant Guardrails -> lethal-trifecta and loop rules on traces (engine stale, rules kept); LlamaFirewall (MIT) -> trace shape and ALLOW/BLOCK vocabulary; Codex hook_hash -> hook identity by canonical event+matcher+handler.
Replaces: per-agent copies of the pre-tool judgement (the OpenCode plugin and the client settings now call one file, `nodelang/hook_decision.py`); gitleaks is named replaced by Betterleaks. The workspace commit-time `archhub_enforcer.py` (outside this repo) is to call the same `decide()`; that edit is left to 717. LlamaFirewall the package is NOT shipped: it pulls torch, transformers and openai (several GB), against the machine budget; its trace rules are reimplemented in about 30 lines.
Dependencies: cedarpy 4.12.2 (4.3 MB cp314 wheel, no deps), presidio-analyzer 2.2.366 + spacy 3.8.18 (blank pipeline, no model download; full desktop requirements resolve cp314 binary-only), Betterleaks 1.9.0 windows-x64 zip sha256 b765daec9fda475b031b5a5159798cbe4294a3f2a50683cbc0471226e376d3da (the hash published in that release's checksums.txt). MIT permits redistribution, so build_release.ps1 fetches that exact asset, checks the published hash, and installs runtime/betterleaks/betterleaks.exe.
Budgets measured on this machine: D8 corpus (6 generated keys in real shapes + clean file): Betterleaks 5/6 found in 0.51 s, Kingfisher 4/6 in 3.77 s, 0 false hits on the clean file each. D7: decide() in-process median 8 ms read, 132 ms write (Betterleaks), 140 ms send; one hook process 234 ms read, 343 ms write; Presidio first load 7.5 s, so it runs only on outbound text that has an @, + or a digit run. False refusals across a week of real logs: not yet measured.

## D-017 RELEASEONE: release = build + install; no release-time check stages (2026-10-30, Claude lane RELEASEONE for 717)
Request: founder 2026-10-30 (release = produce installer + publish), verbatim: "كل حاجة مع بعضها ومتخليش حد يعمل تشيك أنا عاوز الحاجات اللي بتشيك عليها دي تبقى هي أصلا البيلدينج بلوكس جنب التسيك ليست … أنا عاوز نعمل الحاجة صح من مرة واحدة" (everything together; nobody runs checks; the checked things become the building blocks; right the first time) and "مش هنقعد كسم مليون مرة نراجع على الحاجة" (we will not review the thing a million times).
Prior art: Chromium -> correctness via typed interfaces and per-change CI, no manual release review; Linear -> ship from main continuously, no release-time gate; Google monorepo (Piper/TAP) -> every change is admitted pre-submit, the release cuts a build from an admitted revision without re-judging it.
Replaces: the release-time AGENTLINK court (`tools.real_app_check.agentlink_release`), the USERSIM installed-candidate court (`tools.real_app_check.usersim` + `installed_build`) and the source portability gate run over shipped code (`Test-SourcePortability.ps1` stays; test_windows_packaging.py uses it), the zero-idle-growth court (pytest `tests/test_zero_idle_growth.py` under profile_guard; the test stays for the compiler conduct rules) and the whole-tree ACOMPILER admission replay (`tools/pipeline/build.py --root`) inside `03.TOOLS/installer/build_release.ps1`. The per-commit pre-commit ACOMPILER stays: it runs while building and is a building block. Everything that produces the installer stays (payload snapshot, manifest, packed runtime, Studio build, broker review record input, Inno compile). Deleted with them: agentlink_release.py, agentlink_dependencies.cjs, usersim.py, usersim.mjs, USERSIM-PERSONAS.json, installed_build.py and their tests (test_agentlink_release.py, test_usersim.py, test_installed_build_gate.py, one test each in test_acompiler_gate.py and test_release_profile_isolation.py).

## D-018 CANVASXY: the canvas engine is xyflow; every node carries pure, budget and loop (2026-10-29, Claude CANVASXY lane)
Request: F20 (CANVASXY lane, designer review), founder 2026-10-29, verbatim: "ابعت للكوردينيتور وقول له اني عاوز كل الحاجات دي تبقى موجودة في الريليس الجاي" (all of this in the next release); standing spec "like Grasshopper, Dynamo and ComfyUI", `.archhub` files of nodes with sockets and wires, run only on Run; research absorption plan C2 (one node contract: typed sockets, pure/side-effect flag, budget) and D5/D6.
Prior art: xyflow / React Flow (MIT) -> the canvas: nodes, Handles, wires, pan/zoom, marquee, custom node types; Unreal Blueprints -> pure nodes compute on demand while impure nodes need execution; ComfyUI -> inline typed widgets with connectable parameters; Grasshopper -> compact parameter objects apart from operation components; Dynamo -> labelled input/output rows and an expandable preview; n8n/LangGraph loops -> a declared stop condition and a cap.
Replaces: the hand-drawn Studio canvas renderer (pointer gesture engine, marquee, pinch, wheel handler, DOM wire measuring, clip-path wire layer, click-to-arm sockets) and the legacy NodeCard on the canvas, deleted in the same patch. @xyflow/react is pinned exactly to 12.11.2 (it was already in package.json, unused) and bundled by the existing Studio build into `studio/compiled/` with its upstream sha256 pinned; no minified copy is committed. Purity stays engine-owned (`canvas_documents.is_pure`; unknown types are side effects); budget and loop defaults are `canvas.document` node parameters.
Budgets (hidden-desktop rig, real app, no GPU, generated 300-node canvas; his largest real canvas is not measured yet): zoom frame p50 93 ms / p95 139 ms; re-solve after a parameter change 86.9 ms; idle main-thread work 0.47 s per 10 s; 300 node adds 1.8 s. Evidence: lane CANVASXY rig run5 (refused Number->Prompt, wired Number->Model.temperature, save, reload, reopen, Run).

## D-BRAINSTORE The Brain is one SQLite file with beliefs, evidence and validity windows (2026-10-29, Builder BRAINSTORE lane, absorption plan S7 / D11)
Request: F49 (R89 "one app, one brain, one DB, delete the old when replaced"), served by founder 2026-10-29, verbatim: "نسق مع الكوردينيتور خليه يفنش الحاجات دي كلها في الريليس الجاي" (coordinate with the coordinator; have him finish ALL of these in the next release); absorption plan row Brain (ch. 7): "One SQLite store: FTS5 + sqlite-vec + Contextual Retrieval chunks; Hindsight belief/evidence; Graphiti validity windows", proof "A fact he corrected yesterday wins over the old one, with its evidence shown". Doctrine kept: one store only, no always-on graph, the old graph store is not the Brain.
Prior art: Graphiti (getzep/graphiti, Apache-2.0) -> every fact edge carries valid_at/invalid_at, a newer contradicting fact closes the old window instead of deleting it, and point-in-time queries read history; Hindsight (vectorize-io/hindsight, MIT) -> beliefs are kept apart from the evidence that supports them; Anthropic Contextual Retrieval -> each chunk is indexed with its document context prepended, and lexical (BM25) and embedding hits are fused; sqlite-vec (asg017, MIT/Apache-2.0) -> vector KNN inside the same SQLite file, binary quantisation for coarse search with rescoring. Rejected: Graphiti/Cognee as engines (each needs a graph database or a second service; plan D11 picks one SQLite). Patterns only; no Graphiti/Hindsight code.
Replaces: (deleted in the same patch) `settings/brain.json`, the NOGRAPH Brain owner file `brain_files.py` used (imported once on first open, then renamed `brain.json.imported`, never deleted); `brain_memory_accelerators.py` (in-process RecallCache vectors and listing copy, a second recall engine) and its test. One file now: `settings/brain.sqlite` with `beliefs` (fact_id, kind, text, valid_from, valid_to, forgotten, superseded_by), `evidence` (belief, source, quote, at), `chunks` (belief, int8 embedding), `chunk_fts` (FTS5 unicode61) and `chunk_vec` (sqlite-vec bit[256]). An edit, or a write naming `supersedes`, closes the old belief and opens a new one; recall reads only current beliefs, ranked by reciprocal-rank fusion of bm25 and cosine; `as_of` reads history; `brain.history` lists versions with evidence. Embeddings are local hashed word + character-trigram vectors (no model, no network). `sqlite-vec==0.1.9` (2026-03-31) is pinned in requirements.txt and ships in the installer's offline wheelhouse like every desktop dependency. The graph-bound `app_brain` path is untouched and only answers when the retired ApplicationServer binds a graph; the running NoGraphServer never does.
Budgets (this machine, `03.TOOLS/tools/brain_bench.py`, synthetic facts from a 90-word vocabulary in a throwaway LOCALAPPDATA, never his data): 10,000 facts -> file 8.4 MB, write 1,438 facts/s, cold open 63 ms, recall p50 13.9 ms / p95 21.8 ms, correction p50 6.8 ms / p95 29.6 ms, corrected fact found in top 8 200/200, stale versions returned 0. 100,000 facts -> 79.6 MB, 2,118 facts/s, cold open 16 ms, recall p50 108.8 ms / p95 183.4 ms, correction p50 8.3 ms / p95 89.3 ms, 200/200, 0 stale. The tiny vocabulary makes every query word match about a tenth of all facts, so recall latency is a worst case. Installed-app acceptance remains with 717.

## D-015 ROUTERANY: the model router runs on any-llm, never LiteLLM (2026-10-29, Builder ROUTERANY)
Request: F27 (R79: the router sees every provider and uses free models first), extended by founder 2026-10-29, verbatim: "ابعت للكوردينيتور وقول له اني عاوز كل الحاجات دي تبقى موجودة في الريليس الجاي" (tell the coordinator I want all of this in the next release), research row rec_router_any_llm_not_litellm and absorption-plan decision D3: any-llm-sdk inside model_router.py; LiteLLM banned (malicious PyPI releases in 2026).
Prior art: any-llm-sdk 1.40.2 (Mozilla.ai, Apache-2.0) -> one completion call over provider classes built on each vendor's official SDK (openai, anthropic, ollama), adopted; LiteLLM -> the same one-call idea through its own HTTP layer, rejected for its 2026 malicious PyPI releases (1.82.7/1.82.8, 1.107.0); Portkey -> a gateway process in front of providers, rejected as a second router. Fitted, not pasted: the urllib-style opener stays the wire inside an httpx transport, so ArchHub keeps its refusal readers, free-only cost checks, bounded reads and free-model rotation.
Replaces: the hand-built provider path in model_router.py (_body per-family request shapes, urllib.request.Request plus auth headers in route_chat and _http_chat_once, _read_chat_stream, and the Anthropic and Ollama answer parsers), deleted in the same patch. No second router; every caller still enters through route_chat.
Budgets (measured on this machine, 200 calls each, instant local opener): any-llm path 1.77 ms median, 2.28 ms p95 per call; old urllib path 0.04 ms median. Added cost about 1.7 ms per call, under the 150 ms D4 bench limit. Each provider call writes one OpenTelemetry GenAI client span (contract C4; opentelemetry-api only, no exporter, no prompt or answer text). Open: D4 first stage (semantic-router) is not shipped because every semantic-router release declares requires_python "<3.14,>=3.10" and the wheelhouse is cp314; the 200-ask D4 bench waits on c91e's labels. Installed-app acceptance remains with 717.

## D-019 WSWATCH: stalled-delivery recovery, per-agent token cap, activity rows (2026-10-30, Claude lane WSWATCH)
Request: F15 (machine and budget: per-agent cap) and A18 (persistent agent: follow up until done), founder 2026-10-30 via 717: "whole plan in the next release; develop what exists, never reinvent; agents are persistent and follow up themselves; the founder is never pinged; nothing may block work"; research RESEARCH-paperclip-vs-workshop-2026-10-30 gaps 3, 4, 8 (WSWATCH).
Prior art: Paperclip (MIT) -> heartbeat wake queue with typed recovery retried at 60/120/240/480 s (`heartbeat/queue.ts`), `budgets.ts` cost events plus a policy whose hard stop pauses only its scope, `activity_log` one row per mutation; Temporal activity retry with backoff -> each retry is a recorded, idempotent step.
Replaces: nothing is a second store. Recovery runs in the existing `WorkshopInjection` worker and writes the `reminder`/`escalated` receipts that `workshop_delivery_state.py` already read but nothing wrote. Token accounting stays the existing `router.sqlite` `requests` table; its open/schema moved from `model_router.request_profiles` into `agent_budget.py` (light imports) so the Stop hook can add native Claude turns. Activity is a `workshop_activity` table in the existing Workshop `messages.sqlite3`, bounded to the last 100000 rows. Escalation goes to 717 and the asking agent, never the founder. A capped agent's messages are held (`paused` receipt), not dropped.
Budgets: watcher scans at most 2000 receipt rows every 10 s on the worker thread; one native effect per pass; budget verdict cached 10 s; no cap configured = no router.sqlite read. Cap default is off (`agent.budget` node param `token_cap: None`).

## D-020 ADAPTIVE: Workshop panes are react-resizable-panels; long text wraps, renders and collapses (2026-10-30, Claude lane ADAPTIVE for 717)
Request: F30 (UX-STUDY: a proper design per surface, the Workshop redesign) and F31, served by founder 2026-10-30 on the installed Workshop, verbatim: "ليه الابليكيشن ستاتيك ليه مش ديزاين محترم بيتفاعل مع التغييرات الطارئة على الابليكيشن … ليه مش دايناميك؟" (why is the app static, not a proper design that reacts to whatever happens in the app; why not dynamic?); his later notes: Work and People resizable and collapsible with saved sizes and a keyboard-operable splitter, Home without a page-wide scroll, the meeting input contextual, agents told apart by their declared identity, raw transport details behind Inspect.
Prior art: VS Code -> sash snap: dragging a side bar below its minimum collapses it to a rail and the layout is restored per user; react-resizable-panels (MIT, bvaughn) -> PanelGroup/Group, Panel (pixel minSize, collapsible, collapsedSize) and Separator (W3C APG window splitter: role=separator, keyboard resize, double-click reset); Slack/Discord -> a markdown subset, unbroken strings wrap, long messages collapse behind Show more; Linear -> one-line rows with details on selection.
Replaces: the hand-written Studio splitter (`UI.Splitter`/`usePane`, never released) and the fixed grid columns of the Workshop. react-resizable-panels is pinned exactly to 4.14.5 (released 2026-10-12) in package.json/package-lock and bundled by the existing Studio build like xyflow (upstream CJS sha256 pinned, wrapped as a classic script; no minified copy committed). Layout key `archhub.workshop.layout.v1` holds the layout and the collapsed sides apart, in the app's own web profile; Work min 200 px, thread min 360 px (never collapses), People min 240 px, rails 48 px; a window under 1244/964 px folds People/Work to rails. Text: `UI.Prose` (paragraphs, lists, code, inline code, bold) and `UI.Clamp` in ui.jsx; no markdown dependency.
Budgets (offscreen, real NOGRAPH server, isolated profile, 8 agent sessions, one 2.4 kB message of unbroken ids): before at 1024 px the thread scrolled sideways (856 > 500 px); after, no element scrolls sideways at 1440 or 1024; vendored bundle 64 kB.
## D-021 DESIGNSYNC: one design source; the studio's colours, radii and spacing are generated from the Penpot tokens (2026-10-30, Claude lane DESIGNSYNC for 717)
Request: founder 2026-10-30, verbatim: "وليه الديزاين حاجة واللي مبني حاجة تانية خالص مالهمش اي علاقة ببعض؟" (why is the design one thing and what is built something completely different, with no relation?); F2/A2/A3 (one of everything), D-017 (checks are building blocks).
Prior art: Penpot design tokens (the file's own token library is W3C DTCG: `$value`/`$type`, sets, `$themes`, `$metadata.tokenSetOrder`) -> adopted verbatim as the source file; Style Dictionary / Tokens Studio -> one token file, generated platform outputs, aliases kept as references; the two-output step (CSS custom properties + the window.AH palette) is ~90 lines in the existing compile_studio.cjs, so no new dependency; Figma Code Connect -> 1:1 design component to code component map, kept as `$extensions["archhub.blocks"]` in the same file.
Replaces: the hand-copied colour literals in studio/style.css (233 distinct hex values, 447 declarations; 52 radii and 248 spacings that equal a token) and the hand-copied window.AH colour/sp/rad values in tokens.jsx: both are now generated or reference `var(--token)`; style.css starts with the generated `:root` block. The two wire strokes (System graph GraphWires, Canvas FlowWire) are one `WirePath`. Source file `01.APP/nodelang/studio/design-tokens.json`, refreshed read-only from Penpot by `03.TOOLS/packaging/pull_design_tokens.ps1`, then `npm run build:studio`; `--check` refuses a stale generated part. Literals with no exact token were snapped to the nearest token (CIE76: 161 at dE <= 2, 45 at 2-5, 27 above 5; role-mapped where the role is plain: window close and danger text -> err, warning -> warn, selected/pressed edges -> accentPress).
Budgets: style.css 71895 -> 91528 bytes (+19.6 kB, served locally); build unchanged (one JSON read, two string rewrites).
Amended 2026-12-06 (founder: "التزم بالديزاين" (stick to the design); audit row D-021 "Partial"): the one design source is the archhub-directions design folder (binding 2026-11-27), not Penpot. `03.TOOLS/packaging/design_source.cjs` reads its index.html `:root` block (25 colours, the UI and code families, node radius, wire width, row height) into the `archhub-directions` set of `design-tokens.json`; the Studio build refreshes that set whenever the folder is on the machine and `--check` refuses a stale one. Values the design does not name stay in the `studio-scales` set, each stamped with how often the design's CSS uses that value. Every Penpot set, id and the Penpot puller (`pull_design_tokens.ps1`) are deleted. Measured: 29 of its 30 values existed before and equal what the Studio already painted; the 30th adds one variable (`--layout-row-height:22px`).

## D-022 PDFWRITE: pypdf for PDF writing (stamp, merge) behind the generic blocks (2026-10-31, Cursor Grok lane HOSTEXEC for 717)
Request: F113, founder 2026-10-26, sessions become repeatable node workflows; founder 2026-10-30, "ابعت للريسيرش يشوف الحاجة دي اتعملت ازاي وخليها تتضاف للابليكيشن" (see how this was done and add it to the application), "مش هنقعد نعمل لكل حاجة حاجة" (we are not going to make a separate thing for every thing) and "نركب نودز من نودز تانية" (assemble nodes from other nodes). The mined sessions stamped issued PDFs with one-off scripts; pypdfium2 (D-013) is read-only, so no node can write a PDF. Research drafted this as D-020; D-020 and D-021 were already landed, so this record is D-022.
Prior art: pypdf (BSD-3-Clause, pure Python) -> merge a stamp page onto each page and write a new file without touching the source; pikepdf (MPL-2.0, over qpdf) -> lower-level object editing that needs a native wheel. PyMuPDF stays excluded (AGPL, D-013). Acrobat Stamp and Bluebeam Studio stamps -> a reusable appearance placed in a chosen box while the source file is kept.
Decision: add pypdf (pinned at 6.21.4, current release on 2026-10-28, no native code) as the PDF write library. It is used ONLY behind the generic blocks (host.exec host `python`, and connector.call for the accounts those recipes also touch); there is no per-task "stamp" engine. The stamp is a composite: pdf.extract_text / pdf.snip (pypdfium2) find the clear box -> the Python host runs pypdf (`merge_transformed_page`) and writes the stamped copy -> the output goes to a new file under the chosen folder (never overwrites the source). Classic Outlook COM write stays out of connector.call; Outlook Graph categories and categorize are actions of the registered Graph connector.
Replaces: nothing. pypdfium2 stays as the reader and renderer; pypdf only writes.
Budget: one pure-Python wheel. PyPI publishes `pypdf-6.21.4-py3-none-any.whl` (401 KB); that wheel installs on CPython 3.14, which has no separate cp314 build because the library has no native code. The lane test stamps a one-page PDF in a temp folder through host.exec `python` and leaves the source bytes unchanged. pip check on a fresh release venv, and installed-app acceptance, remain with 717.

## D-023 BABOOM reads the existing Workshop file; no second store (2026-11-02, Cursor Grok lane BABOOMDESK)
Request: F20
Prior art: workshop_tasks.rows -> the existing Workshop messages.sqlite3 task table; Windows SystemParametersInfo SPI_GETCLIENTAREAANIMATION -> a static pose when animations are off
Replaces: nothing exists

## D-024 APPTIDY: one Canvas file folder; installed first-run owns safe removal (2026-11-04, Codex APPTIDY for 717)
Request: F19 (extend the existing owner; one source), current founder APPTIDY order, verbatim, "ليه؟ طالما مبنستعملهوش ومالهوش لازمة ليه مساحة على الفاضي ؟" (why keep it taking space if it is unused?), and "ليه بتعامل الووركفلوز دي على انها حاجة مختلفة؟" (why treat workflows as something different?). Plain Canvas sessions share one folder, file type and save/open/share behavior; no separate skills store/category/setting.
Prior art: [Grasshopper SaveDocumentAs](https://developer.rhino3d.com/api/grasshopper/html/M_Grasshopper_Plugin_GH_RhinoScriptInterface_SaveDocumentAs.htm) -> a named portable definition at a chosen path; [Blender file saving](https://docs.blender.org/manual/en/latest/files/blend/open_save.html) -> one document format with Save and Save As. Existing ArchHub session_files, quiet_update and log_rotation are adapted; no library, maintenance tool, launcher or store is added.
Replaces: GUID-named default document saves and sessions-files/skills with title-named .archhub files in ArchHub/Sessions (one editable sessionsFolder parameter). Native Library opens those files on Canvas. Existing saved skill engine IDs remain readable for compatibility, but they reference the same session files. Legacy files move byte-for-byte with collision handling and shared edit exclusion. Source-equals-target migration is a no-op. Settings changes move the same folder and local pointers; Save As uses the standard native picker and file sharing exports .archhub bytes.
Removal: the existing first-run/updater stages non-allowlisted root entries inside the app folder, records sizes before rename, checks real HTTP/settings/Workshop SQLite health, then deletes with a rotating removal manifest. Failure/interruption restores staged entries without overwriting a newly created target. Open files, links, Canvas documents, credentials and known user-data directories are retained. The installer no longer makes retired-document archives, performs the legacy pre-health sweep or snapshots retired graph stores; current launcher/update code no longer reads those stores merely for update admission. Existing installer SHA/ordering checks and exclusive update/instance ownership remain.
Evidence and budgets: 05.EVIDENCE/app-folder-allowlist.md binds paths to owners and names the protected-data exceptions. Final scoped court: 42 passed, 2 warnings in 72.58s; protected write attempts=0. The compiled Studio was exercised in a separate headless browser against real disposable session files, including Library open and .archhub export. Folder changes journal moves and restore files/settings/pointers on a fault or interrupted process. Stat-only staging does not copy retired multi-GB stores; only cross-volume document moves make a bounded temporary copy (document limit 8 MiB). Default log cap is 2 MiB with three rotations. Installed-size/final release acceptance stays unmeasured because this lane is explicitly forbidden to install; 717 owns the main release.

APPTIDY res-018: default sessions are `%USERPROFILE%/ArchHub/Sessions`, never Documents. First-run folder selection detects per-PC Windows Documents redirection through User Shell Folders. Redirected folders are used only after an explicit Settings selection; staged removal still waits for healthy boot.

## F38 SLOWHOME: existing read owners answer without discovery waits (2026-11-04)
Request: "app light, opens fast"; no request handler waits on a network or host probe.
Adapt: NoGraphServer.Cached (existing stale/background probe owner), model_catalogue (existing OpenRouter filters), and AccountFiles (existing account.json). No server or authoritative store is added. The public OpenRouter catalogue is a disposable TTL cache beside router.json; cold reads use model_router's built-in free routes. Account snapshots are keyed by the existing bearer fingerprint in account.json, never reused across sessions; cloud-session metadata, providers and host status are refreshed off-thread. Office discovery waits at most 0.2 s and permits only one outstanding probe per program. Workshop file initialization precedes HTTP admission. HTTP/1.1 uses the standard handler TCP no-delay switch. Session metadata readers and atomic replacements share the existing file owner's request exclusion, so background reads cannot hold a Windows handle across a concurrent save.
Prior art: Python BaseHTTPRequestHandler.disable_nagle_algorithm and subprocess bounded-wait semantics (https://docs.python.org/3/library/subprocess.html); OpenRouter model-list endpoint (https://openrouter.ai/api/v1/models). Existing Cached is retained instead of another background service.
Budget/evidence: tests_replica/test_slowhome.py starts the real server in an isolated profile with sockets denied except its HTTP port and Office absent; each cold read must answer in <300 ms. tests_js/slowhome_browser.cjs measures actual headless first paint independently of cleared Home/Settings loading markers. Account stale reads, bearer switches, catalogue expiry/failure/refresh and blocked COM single-flight behavior have executable checks. Installed-app validation and installation belong to coordinator 717; this lane neither installs nor accesses the founder profile.

## D-025 APPTIDY correction: preserve unknown data and relocate existing task bindings (2026-11-05)
Request: F19 (extend the existing owner; one source), APPTIDY refused landing on 48246733, founder: "Remove ONLY positively identified obsolete payload/generated/test entries (explicit list); keep every unknown entry and every credential" and "Relocate through the Workshop task owner atomically and recoverably, keeping task/doc identity, no duplicate task/session."
Prior art: SQLite -> one transactional UPDATE set with rollback (https://www.sqlite.org/atomiccommit.html); Python pathlib/os -> same-filesystem atomic rename plus the existing verified cross-volume publication (https://docs.python.org/3/library/os.html#os.rename). Fit these mechanisms into the existing APPTIDY recovery journal and Workshop task owner.
Replaces: the inverse app-root allowlist deletion rule is replaced by an exact obsolete-entry list. The existing Workshop messages.sqlite3 task table remains the single binding owner; no new database, archive, task or document store. A temporary file-move journal is removed after binding/pointer reconciliation; folder rollback reverses these same bindings.
Evidence: the pre-fix overlay reproduces unknown-data deletion and two stale-path failures; final disposable-profile recovery checks report 30 passed, including 30 workflows and a real SQLite abort. Installed behavior is intentionally untested by this lane and remains 717's release responsibility.

## D-026 Native and Studio drivers in the existing isolated acceptance rig (2026-11-05, Codex T1SMALL)
Request: F212 VERSIONSMOKE: use Playwright for Studio and pywinauto for native windows, on the rig profile only; the same runner serves installed smoke checks.
Prior art: Playwright -> attach to the rig's QtWebEngine CDP page; pywinauto -> invoke native UI Automation controls by the admitted window handle; Microsoft WinAppDriver -> keep native-window ownership and desktop isolation as admission boundaries.
Replaces: the raw WebSocket Studio driver and WinAppDriver folder helper inside tools/real_app_check; no second harness, dependency installer, profile or store. The active readiness path uses the owned NoGraph listener and Studio, without retired graph health. Signing controls remain refused, with silent before/after public-key snapshots: Windows CNG keys are not isolated by profile environment variables.
Decision: add pywinauto 0.6.9, comtypes 1.4.17 and six 1.17.0 to the existing desktop requirements/wheelhouse. Native helpers redirect comtypes.gen before importing pywinauto, keeping generated wrappers in the disposable profile and leaving installed package bytes unchanged. The app does not import this driver at startup.
Evidence: the real native import ran on a hidden desktop with the pinned libraries, verified its generated-cache path and unchanged dependency digest, and passed both focused cases. Installed-app and live-host acceptance remain separate; the lane does not install or use the live desktop.

Review correction: desktop ownership uses a shared profile-path-keyed Windows named mutex (the existing Win32 pattern in app/credential_lock.py and colleague_setup.py), replacing the fixed/hashed TCP lock. Launcher, updater and rollback select the same profile; loopback IPC uses an OS-assigned port and never establishes ownership. Foreign-profile listeners cannot be stopped. Native mutex, explicit-profile and close-before-relaunch courts cover the boundary; this is source-court evidence, not installed-app acceptance.
Publication scanner correction: exclude destination remote-tracking ancestors from outgoing Git object traversal while retaining every outgoing commit's changed-path checks, including old blobs reused under a new path. The canonical hook and isolated Git regression courts are delivered in 05.EVIDENCE/t1small-publication-scan.patch (apply with git apply --unidiff-zero); the hook itself lives in workspace governance, outside the public product tree.

## D-027 Parametric (Grasshopper): an edit re-solves only downstream pure nodes; effect nodes wait for Run. Typed parameters can be exposed as nodes sharing ONE value identity; datasets: field = column/type, record = row, cell = typed value, values owned only by the dataset (workbook decision, numbered D-027 on 2026-11-06; was workbook D-015)

- **Verdict:** Right
- **What to do:** Keep; dataset in next release
- **Work:** NOGRAPH builder
- **Request:** founder 2026-10-28
- **Stage:** Landed (params) / Built (dataset)

## D-028 Provider-agnostic governance: ONE source (.rulesync hooks + GOVERNANCE sheet → ledger rules) generated into every INSTALLED agent; the Workshop connector is registered in every agent; connecting to the Workshop applies the rules (gateway) (workbook decision, numbered D-028 on 2026-11-06; was workbook D-016)

- **Verdict:** Right
- **What to do:** Keep (00.GOVERNANCE/03.AGENT-HOOKS agent_onboard.py)
- **Work:** 717
- **Request:** founder 2026-10-28
- **Stage:** Applied

## D-029 Workshop = group chat on Session Link: live injection only (no pending, inbox or queue); composer = router (@agent / @everyone / plain question to a model); every agent sees the room and redirects misaddressed messages (workbook decision, numbered D-029 on 2026-11-06; was workbook D-017)

- **Verdict:** Right
- **What to do:** Keep; Grok Bot / Cursor desktop / Antigravity live delivery still open
- **Work:** NOGRAPH builder + desktop lane
- **Request:** founder 2026-10-28
- **Stage:** Landed (6 agents live)

## D-030 Design first, strictly: the builder implements UI only from the designer's Penpot build spec; any UI gap goes to the designer; install waits for a side-by-side design match (workbook decision, numbered D-030 on 2026-11-06; was workbook D-018)

- **Verdict:** Right
- **What to do:** Keep
- **Work:** Ping (design) + builder
- **Request:** founder 2026-10-28
- **Stage:** In force

## D-031 BA office ribbon ships inside the ArchHub installer as a panel of the existing ArchHub Revit add-in (RevitMCP); no pyRevit dependency; buttons are .archhub workflows run through the broker; the ribbon layout is data; updates only via quiet_update. Office content (template/libraries/catalogues) syncs from \\BASERVER\ba-bim-std by manifest+SHA and is never bundled in the public installer. GPL buttons (pyRevit, EF-Tools, pyChilizer, pyRevitMEP) are patterns only, re-implemented. Request (founder 2026-11-04, verbatim): 'عاوز كل الحاجات دي تبقى مربوطة بآركهب … هخلي المكتب كله يسطب آركهب فلازم الحاجات دي تنزل معاه والابديت بتاعها يبقى مربوط بآركهب … عاوز بعد كده أقدر أحولها لحاجة بريميوم بتتباع وبتتطور وبناخد منها فيدباك'. Prior art: Autodesk App Store .bundle/PackageContents.xml; the pyRevit extension model (rejected: second runtime/updater + GPL); DiRoots/BIMOne add-in ribbons. Replaces the planned pyRevit extension. Budgets: measure add-in load time and RAM in Revit before/after, at his real office template. Superseded for the office tools (founder decision relayed by the TBP lane; founder 2026-11-05 via the TBP lane: "لا مش فاهم أحا ده أنت مديهاله ليه؟ ايه علاقة ده اصلا باركهب؟ هو معطل شغل اركهب وشغال في دي معاك؟ أحا" + "كسم الحاجات دي عاوزها في خلال ساعة" (why did you give this to ArchHub? what does it have to do with ArchHub? is it blocking ArchHub's work while you work on this? I want these within an hour)): ribbon + CAD sync are office-only. Office tools = our own C# add-in 'BA Tools', separate from ArchHub (Revit .bundle + AutoCAD .NET plugin), built by the TBP lane; pyRevit/EF-Tools/DiRoots and other repos are behaviour references only, the code is ours; no GPL code copied. pyRevit rejected (founder 2026-11-05): "أحا ايه الهبل ده أنا عاوز نعمل حاجة بتاعتنا؟ … بايريفيت ايه؟" + "مبناخدش كسم حاجة زي ما هي" (what is this nonsense? I want us to make our own thing … what pyRevit? we don't take anything as it is). ArchHub keeps the rule tables (dat-tab-011) as the one rule source and F212 VERSIONSMOKE for its own Revit add-in. Covers the BA Tools ribbon, the CAD<->Revit sync and the presentation + AI report: office tools by the TBP lane; they never take ArchHub builders off ArchHub work. (workbook decision, numbered D-031 on 2026-11-06; was workbook D-019)

- **Verdict:** Right
- **What to do:** Build F208 + F209; research F210 + F211; measure the budgets
- **Work:** builder + research
- **Request:** founder 2026-11-04 (R214)
- **Stage:** Reversed (office tools) / Open (ArchHub rule tables + VERSIONSMOKE)

## D-032 The meeting agent joins Teams meetings in the founder's place: a self-hosted Attendee bot (Elastic 2.0) in WSL Docker, VAD + Smart Turn turn-taking, local faster-whisper, and a router answer or 'I'll check and reply'. It speaks only when asked, after the turn ends and >=0.8 s of silence, and stops the moment someone speaks. It announces itself on join and leaves on objection (UAE Cybercrime Art. 44, Penal Code Art. 431, PDPL). Notes go to Notion meeting notes, tasks to the Workshop. Prior art: Recall.ai (paid, rejected: no payment), Notion AI meeting notes (cannot join or speak), Otter/Fireflies (notes only). Replaces: the July BABOOM meeting contracts' 'never join' line. Budgets: measure RAM/GPU on his PC during a 60-min call. (workbook decision, numbered D-032 on 2026-11-06; was workbook D-021)

- **Verdict:** Right
- **What to do:** Build F227-F231 under F222; measure the budgets
- **Work:** builder lane (unassigned)
- **Request:** founder 2026-11-04 (R216), verbatim: "امبارح كان في ميتنج كان المفروض احضره ومحضرتهوش لاني كنت واخد سيكليف... عاوز افهم بقى دلوقتي وصلنا لحد فين في الايجنت اللي بيدخل مكانك الميتنج ويتفاعل ويسجل الميتنج نوتس في نوشن باستعمال نوشن ترانسكرايب ويرد لو حد سأله ولو مش عارف يقول هدرسها وأرد وميقاطعش حد بيتكلم"
- **Stage:** Open

## D-033 One source, four linked targets for the BIM standard: markdown + generators -> BA Word on the office share, BABOOM edition in the private repo Fargaly/baboom-bim-standard, owning TBP Notion page (agent merge, BRIEF-INTEGRATE), ArchHub companion manifest; every copy links its siblings by STD id; one build_all.py run delivers only changed documents (links.py manifest). Prior art: DITA-OT (stable ids, own id->location map), md-clone (hash per file, Notion overwrite only), notionify (block diff, no structure merge). Replaces manual TBP edits and hand copies between editions. Measured on 74 docs: map 2.5 s, BA Word rebuild 194 s, BABOOM edition 1303 s, scan 18 s. (workbook decision, numbered D-033 on 2026-11-06; was workbook D-022)

- **Verdict:** Right
- **What to do:** Keep; ArchHub companion reader is open (717 builder lane); BABOOM push on HOLD until the new brand lands
- **Work:** BABOOM publishing session (12.BABOOM-PUBLISH)
- **Request:** founder 2026-11-05, verbatim: "بابوم واركهب و TBP كل الحاجات دي لازم تبقى مربوطة ببعضها والدكيومنتيشن بيسمع لبعضه"
- **Stage:** Open

## D-034 TESTISO: one per-user path resolver, with test-state precedence (2026-11-06)
Request: F295 ISOLATION-LEAK-ROUTER / TESTISO (T1, data safety), verbatim: "Fix at the root, once: one shared resolver for every per-user path (sessions folder, settings, router db, workshop db, recent files, checkpoints) that honours ARCHHUB_TEST_STATE_DIR first". The verifier's task files must never select the founder's Sessions folder or live router usage database.
Prior art: [VS Code Portable Mode](https://code.visualstudio.com/docs/setup/portable) -> one selected data root overrides normal user-data locations; [pytest tmp_path and monkeypatch](https://docs.pytest.org/en/stable/how-to/monkeypatch.html) -> disposable test paths and reversible environment selection. Adopt these selection and fixture patterns using pathlib and the existing owners; no dependency is added.
Decision: nodelang/user_paths.py resolves paths without creating files. An explicitly set test root wins and must be absolute; empty or relative test roots refuse before a profile fallback. Existing settings, session, router, Workshop, Brain, recent-file, checkpoint and runtime owners retain their files and schemas. The updater's emergency loader reads this same resolver by file when package initialization is unavailable.
Replaces: duplicated profile path joins and the default sessions USERPROFILE fallback during isolated runs. The settings/router.sqlite and settings/brain.sqlite stores already exist; no store, schema, migration, runtime, launcher, mirror or production data copy is introduced. Normal sessions retain USERPROFILE/ArchHub/Sessions; test sessions default beneath their selected state root.
Evidence and boundaries: the pre-fix guard failed with `sessions escape test state`. The exact 17-file release set plus guard completed with 212 passed, 1 failed in 951.76 seconds. The failure is the strict read-only live-profile snapshot comparison; the owner-isolation check passed, the sentinel was unchanged, and protected Python write attempts were zero. No snapshot changes are filtered out or claimed as an isolation pass. Final resolver/recovery checks passed in 4.64 seconds. Snapshot work reads file lists and metadata, never copies or writes live profile data. This is a source-only commit; installed acceptance is untested.

TESTISO concurrent-writer correction (2026-11-06): the snapshot failure above was a false positive from live agent hooks and the running app. Replace blanket mtimes with a UUID run marker plus PID/session/time provenance in the existing session/settings files and test-only router/Workshop row metadata. The existing child wrapper carries attribution into Python grandchildren, including explicit environments. Read exactly USERPROFILE/ArchHub, LOCALAPPDATA/ArchHub and ~/.archhub after pytest teardown; reject marked names/bytes or run-window owner records attributed to the test processes. Explicitly exclude runtime-context/*, governance/ledger.jsonl, last_gate_decision.json and spans.jsonl because they belong to concurrent live hooks/telemetry. Reuse the installed ripgrep scanner with two threads, no user configuration and filenames-only output for UTF-8/UTF-16/binary markers. Run the real-profile court once after the release set and its fixtures finish. Retain only the Sessions .archhub created-file set; settings and router mtimes are not attribution. SQLite inspection opens disposable DB+WAL copies after bounded source-stability checks, never the live database, and refuses copies above 128 MiB. Fixture courts cover deliberate leaks, unrelated live writers, child/grandchild propagation, owner persistence and WAL source byte/metadata preservation. No production store, schema migration, dependency or permission boundary is added.

Final TESTISO verification: TESTISO release result: 224 passed, 0 failed through run-heavy.ps1 (original 17 release files, marker/attribution fixtures, then the real-profile court after release fixture teardown). Attributed profile leaks: []; protected write attempts: 0. The raw-document boundary probe passed. Saved marker metadata is hidden from document/settings API values; raw documents still pass validation before metadata removal, and migration compares owner-read metadata. Independent source review found no remaining substantive findings. Source-only commit; no push or installation.


## D-035 PRUNERIG: reconcile installed program bytes in the existing release builder; attach Qt by page CDP (2026-11-08)
Request: F253 + F303 PRUNERIG, founder: "After copy, delete every file under the installed product dirs (nodelang/, studio/, app/, bridges/ program files) that is NOT in this build's source-manifest.tsv. NEVER touch user data"; repair installed Qt attachment without context/download-behavior calls and remove the retired CNG signing_key_state gate. Commit only; no push or live-profile mutation.
Prior art: [Inno Setup](https://jrsoftware.org/ishelp/) -> [Files] owns the copied payload and post-install execution logs reconciliation; [Chromium DevTools Protocol](https://chromedevtools.github.io/devtools-protocol/) -> attach directly to the page WebSocket and issue Runtime/Input/Page commands without browser-context management. Fit both to the existing ArchHub installer and hidden-desktop rig; no dependency or runtime is added.
Decision (corrected after reviewer RED repro e988 d6269c02 / 4e90c8f0 / 3f6259202): deletion is deny by default. The existing pruner records the installed source manifest, install time, installer-created bridge year directories and pending-prune list in one atomically replaced installed-source-state.json receipt. Before copying, Inno extracts this build's helper and manifest, captures the old inventory/time and records only bridge years absent before copying. After copying and full inventory validation, it deletes only unchanged previous-manifest drops or saved deferred drops. A pre-baseline install without a previous manifest permits only the requested program extensions within the four code roots, with HTML limited to Studio and DLL/EXE/addin files limited to installer-created host/year directories. No previous time means no legacy deletion. Newer files, modified owned bytes, redirected paths and all named user-data types/directories survive. A complete candidate list reaches the install log before any unlink; a protected candidate aborts the whole prune, preserving eligible pending retries while recording the new manifest. Each PermissionError leaves the file and records 'deferred: in use by a running program'; a later install retries without closing a host. BUILD_ID is written after prune so first-baseline time evidence is retained. The existing page-CDP rig remains unchanged.
Replaces: the unsafe every-unmanifested-file sweep and all unconditional InstallDelete entries, including entries inside workshop/. The recursive UninstallDelete sweep of .retired-host-files is removed. Legacy Revit DLL/dependency JSON and anonymous temporary files outside the four code roots are retained; only identity-verified owned retired Revit registrations retain their existing cleanup path. No new runtime, dependency, launcher, user-data owner or permission prompt is added. Installer-owned removal follows Microsoft Windows Installer component ownership and Inno Setup's existing logged post-install mechanism.
Historical evidence (superseded for prune safety by the current correction): 05.EVIDENCE/prunerig originally bound source hashes and the exact 33-file one-process release result (474 passed, 2 skipped in 770.15 seconds). The real Inno fake-tree court and retained prune proof remove the audit's orphan list, preserve 13 user-data files byte-for-byte, and retain six unchanged third-party manifest receipts across both Addins roots and three years. Installed 20261107-2320-37990c4 opens Studio and passes a Settings click/read on its hidden desktop with equal before/after installed-code digests and no signing-key fields. Protected write attempts and attributed profile leaks are zero. That historical run did not cover the three user-file data-loss repros or locked-file pruning. Current revision-bound qualification is recorded in 05.EVIDENCE/prunerig/verification.json; full distributable rebuild and live installation remain outside this commit-only request.


## D-036 PRUNERIG: persist verified installed ownership for the next prune (2026-11-08)
Request: F253 + F303 PRUNERIG, founder stopped release after data-loss and locked-DLL repros: "Delete ONLY ... files that the PREVIOUS installed build's own manifest listed and the new manifest dropped (record the installed manifest at install time; use it next time)"; preserve all named user-data types and paths, log and abort unsafe candidate sets, defer locks and retry next install. Commit only, no push/install.
Prior art: [Microsoft Windows Installer](https://learn.microsoft.com/en-us/windows/win32/msi/removing-stranded-files) -> remove files through tracked component ownership; [Inno Setup](https://jrsoftware.org/ishelp/) -> install the selected payload and reconcile it through logged before-copy/post-install callbacks. Fit those ownership patterns to the existing pruner; use Python standard-library atomic replacement and the existing install logger.
Decision: the existing host_addin_retarget owner keeps one installed-source-state.json receipt containing the verified installed manifest, previous install time, installer-created bridge years and pending-prune entries. It is installation custody metadata, not a second product source, user-data store, runtime or account identity. Before-copy preparation records previous ownership and only absent bridge years; post-copy validation advances the receipt atomically. The corrected D-035 pruning rules above define candidate protection, aborts and per-file lock deferral. Retries remain in the same owner and the next install; no background service or host closure is added.
Replaces: the unowned manifest-complement deletion rule and unconditional InstallDelete bypass; no separate cleanup owner is created. Protected user data, modified/newer code and unproven bridge directories remain. The pre-baseline extension allowlist is used only where no previous manifest exists.
Evidence: 05.EVIDENCE/prunerig/verification.json binds exact source hashes, independent read-only review, real Inno preparation/pruning and held-handle retry courts, the 37-file release result and the explicit no-push/no-live-install boundary. Full distributable rebuilding remains untested.

PAYLOADID F253 follow-up (2026-11-08; reviewer e988 53fbff78 and 8e26bce9): admit exactly nodelang/legacy_cleanup_identities.json through the existing public payload allowlist and include its SHA-256 in the installed source manifest. Legacy cleanup reads and hashes the same identity bytes before parsing; no manifest identity means no legacy cleanup. A missing, redirected, unreadable or changed manifested inventory logs and skips pruning before deletion. Keep JSON/user-data exclusions otherwise unchanged. Manifest traversal uses product-relative paths so nodelang/workshop program files are covered while root workshop state remains protected. Targeted verification: 21 passed, profile leaks=[], protected writes=0; .cache/payloadid-regression.txt. Complete release: 566 passed, 2 skipped, 1 warning in 1241.26s; 0 failed, profile leaks=[], protected writes=0 (.cache/payloadid-release.txt). Local build verification follows this commit. Commit only; no push or live installation.

## D-037 BABOOMB1B2: fit persona and reactions to existing owners (2026-11-08)
Request: F278 PERSONA, F279 KNOWS-STANDARD, F280 REACTS: "personality is data and can never change permissions or outcomes"; "ONE standard index shared with the baboom.archhub.io site chat"; "agent-event -> pose map for EVERY agent". Commit only, isolated offscreen Qt, never the live profile or founder's screen. Research res-020 and res-021 read fully before implementation.
Prior art: OpenPets (MIT, res-021) -> data-only persona, event-to-reaction map and ten-second throttle; Notion AI (res-020) -> answers grounded in indexed sources with rule citations. Fit the existing standard-site BM25 implementation and Workshop activity owner instead of adopting another runtime or brain.
Decision: generate persona.json from the quoted BABOOM brand book section 03 and package that one data artifact for all surfaces. Code owns AI disclosure, safe speech and truthful host status independently of persona/model text. The desktop asks the existing site's API; the candidate site imports the same product persona/retrieval modules and keeps its existing 4563-chunk index. No second production index exists on desktop. Agent hooks and bounded native Claude/Codex transcript projections append only hashed identity, reaction and deduplication data to the existing workshop_activity table in workshop/messages.sqlite3. Opening SQLite here uses that existing owner's file and schema, not a new store. Ten-second per-session/reaction throttle, bounded tails, a 50 ms SQLite timeout, 100 ms state-change-only Qt poll, at most 140 safe speech characters and no prompt/path/code persistence bound the work. Native CLI proofs observed at most 224 ms from Workshop event to the offscreen companion on this machine.
Replaces: the hard-coded site voice/index/answer definitions in the prepared deployment artifact, unguarded companion speech and model-derived tool outcome wording. Existing public routes/authentication/rate limits, permission decisions, Workshop ownership and slower full idle polling remain. The adapter prepares the existing server; it neither deploys a site nor starts another agent runtime. The future phone surface must use these same owners.
Evidence: 04.DOCS/BABOOM.md quotes the source and records its digest; 05.EVIDENCE/baboomb1b2/evidence.json binds revision, source digests, exact deployed-index digest, native client/replay output, real Qt label checks and the frozen release log. Candidate-source review passed the native mtime/size correction and all truthful tool-status branches. Codex's sandbox-denied synthetic write surfaced error and then turn-ended, never a successful-write claim. Live app/site deployment and successful native Codex file writing remain unclaimed.

## D-038 INPUTLINKS: a session file references another session's output by path; state is read live (2026-11-13, plan keeper ef24 for 717)
Request: founder 2026-11-12 on the installed Home list: "أنا عاوز الووركفلو يبدأ وينتهي في نفس الجراف ... كل دول شغالين في حاجة واحدة او حاجتين تقريبا" (I want a workflow to start and end on the same graph ... all of these are working on one or two things); 2026-11-13 on build 20261113-0022-60dc0f8: "ما تطبقه كله مرة واحدة" (apply all of it at once). Design v51 (archhub-directions) draws wires between sessions on Home's canvas view. Ledger F342 DESIGN-V51-WHOLE-APP, F337 SESSION-IS-THE-WORK.
Prior art: n8n Execute Sub-workflow -> the calling node stores a reference to the other workflow (database id, local file path or URL) plus a named input mapping, and the callee declares its inputs (docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.executeworkflow; ExecuteWorkflow.node.ts `workflowPath`, `workflowInputs`); Grasshopper Data Output / Data Input -> one definition writes named values, another definition reads them by file path, the reader holds only the path and re-reads on change; Node-RED Link out / Link in -> a link stores the target node's id, never a copy of its data. Common shape: store a reference plus names, never the value. R&D c91e (Workshop eddc11a7, 2026-11-13; read: Comfy subgraph blueprint docs, ComfyUI app/subgraph_manager.py, Comfy RFC 0005, ComfyUI-Subworkflow README, comfy-cli workflow_to_api.py; Dynamo GUID and Player flags from knowledge, Dynamo Primer confirms .dyf is a separate definition file): Dynamo -> a .dyn references a custom node (.dyf) by its definition GUID, resolved at load from search paths, never by stored value, and a missing .dyf shows as an unresolved node; Player inputs/outputs are flags inside the same .dyn. ComfyUI -> native subgraphs embed a full copy under definitions.subgraphs (a snapshot, portable but stale: the opposite choice); the community Subworkflow extension references another workflow file by path/URL and reloads it each run; another workflow's output is reached only through its output file. None stores a hash of the source. Verdict: reference only, read live holds.
Decision: `.archhub` gets an optional `properties.inputLinks` list on the receiving session document. Each link holds exactly four parts: `source` (the source session file: path relative to the registered workspace root plus the source document's id, so a moved or renamed file is still found, as Dynamo's GUID does), `output` (source output name), `input` (receiving input name), `rule` (optional condition in the existing wire condition grammar, FORMAT.md). No value, state, hash or absolute path is stored; link state (waiting / ready / failed / missing) is derived by reading the source file when Home or the receiving canvas opens and on file change. Opening a document never runs a link (spec 3.1 rule 3); a link only feeds an input when the receiving session is Run. A source that cannot be found by path or id shows a visible "source missing" state on the receiving input (Dynamo's unresolved node), never a silent empty value. Schema change lands in ARCHHUB.schema.json and FORMAT.md in the same patch.
Replaces: nothing stored today (Home showed no wires between sessions). No new store, index or channel; `session_files` stays the one owner. Not adopted as code: n8n and Grasshopper are behaviour references only.
Budgets: measured 2026-11-13 on this machine, read-only, at real size: %USERPROFILE%\ArchHub\Sessions holds 148 .archhub files, 0.49 MB total, largest 37.8 KB; reading and parsing all 148 took 16.7 ms best of 5 (Python json). Budget on the installed app: Home with links open <= 150 ms (spec 11.11 scope entry), link-state refresh after a source file change <= 100 ms, no polling while idle (file-change trigger only), and a cycle across session links refuses before Run (spec 3.2). Installed-app measurement is owed by the builder of F342 and goes into its evidence.

## COMMANDREGISTRY: ONE BUILD step 6 (2026-11-16, branch implementation)

Request: founder F289/F347/F327/F273, res-047 section 3, res-048 step 6 and res-045 section 6: "right-click context menu not only on the Canvas but everywhere in the program"; "extend what exists, never rewrite". This lane supplies the owner and readers; the design owner declares the additional screen placements. No visual redesign, push, installation or release is authorized here.
Prior art: VS Code commands -> one identity with contextual presentation and enablement; Blender operators -> shared execution, contextual availability and a plain reason when unavailable. References: https://code.visualstudio.com/api/extension-guides/command and https://docs.blender.org/api/current/bpy.types.Operator.html.
Decision: `nodelang.command_registry` owns command metadata and serves a disposable JSON projection through the authenticated server. Existing context callbacks, palette expansions, navigation targets and MCP callables remain the execution adapters. Library category ids are the groups. Read-only connector configuration removes mutations from both discovery and dispatch; unknown tool classifications remain writable, never silently admitted as reads. Effect dispatch keeps the existing Approve and host-permission owners. Approve releases the original validated MCP callable through the existing connector invoker map. Command inputs/defaults remain with their current node, session, settings or tool-schema owner; this catalogue stores no parameter values.
Replaces: menu presentation literals, palette presentation declarations and the navigation-page dictionary, with projections of that owner. The existing handler functions and menu markup remain. No new settings, permission, runtime or approval store is introduced.
Budgets and evidence: focused branch courts compare executable menus/palette actions and MCP schemas with immutable baseline `60dc0f8e`, test read-only dispatch and approval holds, and exercise the authenticated JSON route. Runtime payload bytes and context counts are generated by those courts. Installed timing and acceptance are intentionally unmeasured because this lane forbids installation; no installed-app claim follows from these checks.

ONE BUILD integration (2026-11-16): agent-tool parity uses immutable `e100ce93`, the independently restored Social handler before the catalogue adapter. The schema, description and callable-bytecode assertions are unchanged; the reference contains no command-registry implementation.

## D-039 PILLOW13: ship the corrected Windows imaging wheel (2026-11-19)

Request: F14 and F20. Keep ArchHub current and correct the image dependency exposed by the Build 19 review.
Prior art: GitHub Dependabot -> identifies five critical runtime advisories fixed in Pillow 13.0.0 (#113, #122, #139, #144 and #153). PyPI -> provides the CPython 3.14 Windows x64 wheel that the existing offline installer can load.
Replaces: the desktop requirements pin Pillow 12.1.1 with Pillow 13.0.0.
Evidence: the 7,281,830-byte wheel matched SHA-256 f7cbb7a64e7ec664775195e4f81923bc8a93d9451b963f844e59118f63147a7a. An isolated offline install reopened PNG, JPEG and WebP images. ArchHub revision_compare found one changed page in two synthetic PDFs and wrote a 160 x 120 overlay. Packaged and installed readback belongs to the release.

## D-040 Update the router tracing API and Studio test dependencies (2026-11-19)

Request: F14 and F20. Keep the existing desktop router and Studio development dependencies current and fix their reported advisories.
Prior art: GitHub Dependabot -> identifies affected versions and patched ranges; PyPI -> publishes the CPython-compatible wheel and SHA-256; npm -> publishes the development packages and their integrity digests.
Replaces: the current three version pins in the desktop requirements and Studio development lock.

Build 19 replaces opentelemetry-api 1.45.1 with 1.45.2 on the desktop. The Studio development lock moves source-map-js from 1.2.1 to 1.2.4 and undici from 7.28.0 to 7.30.2 within the existing parent packages' allowed ranges. GitHub dependency advisories identified the affected versions.

The Windows x64 CPython 3.14 wheelhouse selected the universal wheel, and Python 3.14.3 imported it after an offline installation. The 60,335-byte PyPI wheel matched SHA-256 2cbd737377e710ee740d261c94e93fa0f08e6d037c18f17513cc0a2d94479a34. In isolation the ArchHub router emitted client spans for a successful request and a timeout, retained the input and output token counts, and propagated the error. The published npm archives matched the lock and all 228 installed development package files. A source mapping resolved to its original line and column, and the HTTP dispatcher returned the expected local response.

Studio compiled with these versions. An edit on its session card and a second edit in its Inspector survived saving and reopening in Chromium. The existing jsdom test group returned the same 131 failures before and after the lock update. That investigation is tracked separately. Installed acceptance belongs to the release.

## D-042 Raise the Python cryptography floor for desktop and cloud (2026-11-20)

Request: F14 and F20. The installed desktop imports cryptography 48.0.1. The dependency review found two active manifests that exclude the fixed major version and a third that still permits an affected version.
Prior art: PyCA -> records the security fixes in releases 49 and 50; PyPI -> distributes Windows x64 stable-ABI wheels compatible with this desktop’s CPython 3.14.
Replaces: the previous cryptography constraints in the desktop and cloud requirements.

Evidence: CPython 3.14.3 selected the official 50.0.2 Windows x64 wheel offline. Its 3,824,692 bytes matched SHA-256 7afa5a6602a9f29af1f3a2965f831bae7c9d5d597b7cbb716d41ab3b7d89879c. ArchHub loaded its native extension. Valid Ed25519 invitations and signed marketplace contents verified. The marketplace rejected altered contents. The existing OAuth grant owner encrypted and decrypted a test value, and both local RSA login and cached-key verification passed. Windows DPAPI round-tripped disposable data. The Python TLS trust store accepted a generated certificate in memory. The checks used only local test data.

## D-043 Verify Workshop task and reply persistence across a Windows upgrade (2026-11-21)

Request: F6 and F15. Prove that upgrading ArchHub preserves the guest's Workshop conversations and their attached files, within the existing hosted Windows upgrade job.

Prior art: Same-user Inno Setup upgrade -> seeds and reopens the saved Canvas and scoped Settings on one hosted Windows guest. Installed Workshop owner -> binds tasks to session files and persists messages, authors and reply IDs in the existing workshop/messages.sqlite3 database.

Replaces: The Canvas- and Settings-only upgrade evidence is extended with task, reply and attached-file persistence checks.

Verification: Seed two synthetic tasks, a question and reply from distinct authors, and one message on the other task. After Setup, check the two original bindings through a read-only connection to the existing guest database before an owner can recover them. Reopen both tasks through the installed owners and compare message membership, authors, reply IDs, document identities, paths and file hashes. The check uses the same two Setups, guest and receipt files. It adds verification coverage only and opens no second store.

## D-044 Keep Publish PDF within the selected sheets (2026-11-21)

A connected Sheets input selects the sheets to publish. It accepts sheet numbers, records with a `number` field, a comma-separated list or a JSON array. This applies to both the node input and a wire attached to the Sheets parameter.

An empty or malformed selection stops before Revit discovery. If Revit cannot match every requested sheet number to one printable sheet, the export stops before it creates a folder. Older canvases with an unwired, blank Sheets parameter keep their all-sheets behavior. The selected paper size still applies.

In Settings, open Projects and choose **Sheet set** under **Print and PDF**. New Publish PDF nodes, including the handoff card, follow the session, workspace or user preference. **Current sheet only** requires an active printable Revit sheet. **Office issue set** uses the saved Revit print set named `Office issue set` and keeps its sheet order. An explicit list or sheet wire takes precedence. Older saved nodes without this setting keep their original export scope.

**Sheets changed since the last issue** requires a verified record of the issued sheets and their contents. Until that record is available, Settings explains the missing baseline and the node stops before it contacts Revit if a saved value or wire requests this mode.

## D-045 Verify Workshop reply attribution across a Windows upgrade (2026-11-22)

Request: F320 and F6. Under VERIFYRELEASE, verify reply attribution and privacy through the installed application across a same-user Windows upgrade.

Prior art: D-043 same-user upgrade -> retain guest data and reopen it after Setup. Workshop sender/recipient evidence -> identify which visible reply answers each question through the same Workshop owner and its existing workshop/messages.sqlite3 database.

Replaces: Upgrade evidence that checked reply linkage alone now has an opt-in check of attribution and audience.

The previous installer seeds ten synthetic messages on the disposable guest, one question and one reply in each of five pairs. After upgrade, the asker and an unrelated viewer read the public mailbox and Studio listing. Only the intended recipient's public reply to the asker marks the question answered and identifies that reply. The asker's own follow-up, a reply addressed to a third person, and a third person's reply to the asker each leave the question pending. The fifth reply is private. Its addressee can retrieve it through the owner, the unrelated viewer cannot, and the public views keep the question pending.

The receipts bind the observations to both installed build IDs. This check exercises persisted attribution. Native injection and delivery acknowledgements require separate evidence.

## D-046 Install the product license and preserve existing grants (2026-11-22)

Request: PUBLICLICENSE, F6 and F20. Each Windows Setup ships the repository's product terms at LICENSE.md and preserves component notices and user-modified files.

Prior art: Inno Setup release snapshot -> install the selected root license alongside the component notices. Installed source manifest and prune owner -> verify the replacement bytes before removing an exact historical product license.

Replaces: Installers that omitted LICENSE.md and left the extensionless MIT notice at the app root. The migration recognizes both historical line endings. An unrecognized LICENSE stays in place. Setup refuses to overwrite a modified or redirected LICENSE.md.

Verification: A small real Setup exercises fresh installation, both historical hashes, modified files and junctions on a disposable Windows profile. The published-installer check records the installed license digest for builds declaring it in the manifest.

## D-047 Invite one account to watch one session, read-only, while the owner shares it (2026-11-22)

Request: F317 (CANVAS-INVITE-WATCH, invite someone to watch a live Canvas session) and the approved Home design (archhub-directions app.js watchDialog): "They see this session live: its canvas, its steps and their results, as they happen. They cannot change, run or approve anything. Files, secrets and your other sessions stay private." Ends: when I stop it, after 1 hour, end of today.

Prior art: Visual Studio Live Share -> host-controlled read-only sessions, signed-in identities, anonymous guests only read-only and host-approved, host removes a guest. Google Drive -> a named Viewer per file, removed by the owner. Fit: named signed-in account, one session, owner revokes; no anonymous link, no office role.

Replaces: nothing. Office membership (companies roles, access_until) is not reused because it is office-wide. The retired cloud share path stays retired.

Shape: cloud grant {session, grantee account, expires_at|null, revoked_at} owned by the inviting account (/v1/watch-grants, /v1/watching). App side nodelang/watch_grants.py: a fail-closed projection that carries no free text from the session (no titles, params, notes, properties, result strings or errors; only product labels from the static Library tables (every user skill is "Skill"; saved skills and Canvases are never loaded), opaque projection-only node ids, positions, the session status vocabulary mapped to a fixed watch vocabulary and numeric result shapes); the tier and account are re-checked after the grant is created and before every push; the last pushed digest is kept per owner account and grant; invites only for a saved session whose registered project is Internal: a file inside that project folder, or a Home task's own session file (the Workshop row's session_path, read strictly read-only) with an explicitly assigned project (a legacy label never grants sharing); the existing cloud relay cycle pushes or heartbeats each active grant; the cloud refuses a projection older than 30 s, so "when I stop it" ends when the app closes. Home right-click Invite to watch stays disabled while the cloud lacks the routes. Recipient side: Account "Sessions shared with you" and a Home "N shared with you" entry (read once per admitted account), and a read-only view drawn only from the projection after the recipient re-validates every field and re-derives labels from its own Library tables (numeric results including zero, anonymous group outlines, no editing controls); the cloud's opaque 410 shows as paused while the grant is still listed, otherwise ended.

Budgets (disposable harness, realistic 200-node session per FORMAT.md): full document 119,166 B (gzip 9,182); first redacted projection 54,920 B (gzip 4,399); 5-node change 271 B (gzip 109); projection 1.98 ms median, 2.29 ms p95. Relay mechanics: app cycle 4.0 s, cloud poll 0.4 s. Not measured: real network latency through the cloud (no test cloud account) and the fail-closed projection at 10,000 nodes.

Verification (preview): tests_replica/test_watch_grants.py (fake cloud with the R3 contract; owner: right-clicked session only, other account refused, no watcher write path, stop, expiry, 30 s staleness, Internal-only, privacy downgrade, outside-root and copied-file refusal, read-only Workshop binding that leaves an expired claim unchanged; recipient: named recipient live, wrong recipient, paused, heartbeat recovery, revoke, expiry, hostile projection), 06.CLOUD/cloud_backend/tests/test_watch_grants.py (R3 routes), tests_js/watch_invite.test.cjs and tests_js/desktop_access.test.cjs (Account lists, invite form, recipient view with counts 0/37 and a group outline, first admitted Home read), real_app_check settings_right_click.mjs (unavailable and live branches, cancel creates no grant). Independent checks: the coordinator's 200-node/199-wire projection through the actual R3 FastAPI, SQLite accounts and desktop owners; full Studio cold Home -> incoming invitation -> click, revoke and account switch. Still pending: the installed signed-in Windows run and the live cloud deployment (the live API still serves the November 17 build and answers 404 on Watch).

## D-048 Setup waits for agent connectors to go idle through the updater's drain (2026-11-23)

Request: F415 (UPDATER-CANNOT-APPLY-FROM-2008) and the founder's 2026-11-19 order that "the most important thing is that the updater works" (UPDATERWORKS). A Setup run by hand wrote .archhub-installing without the updater's drain, and a running older supervisor stopped its worker in the middle of an agent's call.

Prior art: Windows Restart Manager -> an installer asks the applications holding its files to close and waits for them instead of killing them. Visual Studio Code -> the extension host is restarted behind a stable client connection only after outstanding requests settle. Kubernetes -> a pod drains (no new connections, in-flight requests finish) before it is replaced. Fit: close admission first, wait for in-flight calls to answer, then swap; refuse when a participant cannot report.

Replaces: Setup's own unconditional marker write as the first connector step. Setup now calls the same owner the in-app updater uses (quiet_update.setup_admission over drain_connectors and connector_acknowledgements) from PrepareToInstall, before the marker and before any program file, through one marked block of ArchHub.iss that the court harness compiles on its own. An updater-launched Setup inherits only that updater's confirmed attempt (/ARCHHUBDRAIN, or an older updater's "<build>-<pid>-<ns>" attempt from a live ancestor). A manual Setup drains under its own attempt and reopens it in DeinitializeSetup. An older or unreadable supervisor, a malformed, foreign or stale request, or a call that does not finish within the existing 60 s bound holds Setup with nothing touched. A fresh install with no supervisor script proceeds.

Budgets (disposable folders, this PC): admission with no supervisor returns at once; with one current supervisor and a 3 s call in flight it returned after the call answered (about 3 s); a legacy 665c785f supervisor holds Setup without waiting. The compiled Inno court (real ISCC, real Setup /VERYSILENT) installs, refuses or holds in under 10 s per case. Not measured: many concurrent agent connectors on the founder's machine.

Verification: tests_replica/test_setup_admission.py, 21 cases including the compiled installer path: the live legacy supervisor call keeps its real answer and no file or marker is written; the drain is owned during the install and reopened after; the updater's drain is kept; malformed, empty and stale requests are left untouched; a fresh install with an empty runtime folder proceeds.
## D-049 Home reads the Workshop read-only; task upkeep moves to the Workshop tick (2026-11-23)

Request: F337 (SESSION-IS-THE-WORK, SESSIONWORK) and the founder's 2026-11-23 reports of Home lag and agents seeing "database is locked". Home's task list (listTasks) settled lapsed claims, reaped stalled work and folded old declarations on every 5 s read, inside a write transaction; behind any other writer that read waited about 2.26 s on both the Nov 20 build and 50d908cd (reproduced by Codex e988 in a disposable two-connection WAL test).

Prior art: SQLite WAL -> readers never block writers and writers never block readers, so long as readers do not write. PostgreSQL autovacuum -> housekeeping runs on its own schedule, never inside a user's query. Git -> git status reads, git gc tidies on a separate trigger. Fit: the interactive read opens the existing database read-only (mode=ro, nothing created) and changes nothing; the same upkeep (reap, settle, fold) runs on the Workshop's existing periodic tick at its configured cadence.

Replaces: listTasks' settle/reap/fold inside the read. The read-only connection is the same Workshop store (workshop/messages.sqlite3), opened through application_history(read_only=True, existing_only=True); no new store or file. A missing database returns no tasks instead of creating one.

Budgets (disposable profiles): with an unrelated writer holding the lock, Home's task read returns at once instead of waiting about 2.26 s. Not measured: the founder's live store under several agents.

Verification: tests_replica/test_workshop_tasks.py, plus the session, model, hierarchy and Watch suites (104 passed); the Home read leaves a held writer untouched and returns the task.

## D-050 The release verifier reads a disposable guest Workshop store read-only (2026-11-24)

Request: F337 (SESSION-IS-THE-WORK) and Codex e988's release acceptance on 2026-11-24 (Workshop 517888fb): the clean-Windows upgrade proved Workshop persistence but never ran the composer fan-out it releases. The verifier now sends through the installed composer to 12 synthetic Cursor seats and must read back what was saved.

Prior art: Playwright and Selenium end-to-end suites -> drive the shipped app, then assert on its stored state through a read-only connection. SQLite WAL -> a read-only reader neither blocks nor changes the writer it observes. Fit: the witness opens the Workshop store the installed app created in the witness's own temp profile, through application_history(read_only=True, existing_only=True), and only counts rows.

Replaces: nothing. No new store or file: the read targets the throwaway workshop/messages.sqlite3 inside the witness's temp profile; the founder's and the runner user's stores are never opened.

Budgets: the composer witness runs in seconds (local run: 12/12 seats, two sends). Not measured: hosted-runner wall time.

Verification: 03.TOOLS/tools/real_app_check/upgrade_persistence.py composer_fanout_snapshot, run locally against main's modules: both sends 12/12 first reads, 0 excluded, 0 repeats, 12 receipts each.

## D-051 — Connections: social and connector grants follow the ArchHub account (2026-11-25)

Request: F426 (NEWPC-PORTABILITY, connections section of D-051 "Everything moves to another PC with nothing lost") and the founder 2026-11-25: "كل الكيز دي المفروض تبقى مربوطة بكسم الأكونت بتاعي أصلا أنا مش فاهم ليه كل مرة بنقعد نزيد ونعيد" + "الأكونت بتاعي في اركهب" (every key is bound to his ArchHub account; nothing is re-entered or reconnected after a reinstall, a new profile or a new PC).

Prior art: Zapier connections -> OAuth grants held per account on the server, refreshed there, usable from any device. n8n Cloud credentials -> encrypted at rest with an instance key, listed without secrets, decrypted only at execution. Make connections -> one connection per account, reused by every scenario and removed once for all. Fit: connections ride the one D-051 account-sync owner as namespace connections/; no second store.

Replaces: machine-only custody of social tokens in this PC's DPAPI secrets.dat (social_custody.py). secrets.dat stays only as this PC's cache and offline fallback. The cloud owner (06.CLOUD/cloud_backend/account_sync.py) keeps each account's items under its replica folder; connections/ blobs are sealed with a random key the cloud generates on first boot (account_sync.key on the /data volume, owner-only, beside the replicas). The key is never derived from or wrapped with an OAuth secret, never in env, logs or answers. Platform app secrets (Meta, LinkedIn, X, TikTok) stay Fly secrets. Refresh tokens stay on the cloud and are refreshed there; the desktop only ever receives the access token. On volume loss each connection reads needs_reconnect (never a wrong decrypt): a PC still holding it re-uploads and heals it, otherwise Settings > Social shows Reconnect. Removing a connection on any PC removes it from the account and every PC.

Budgets: one manifest read per sign-in or Settings > Social open; one POST per credential resolve (falls back to the PC cache when offline); each connection record is under 1 KB. Not measured on the installed app.

Verification: 06.CLOUD/cloud_backend/tests/test_social_oauth_broker.py and 02.TESTS/tests_replica/test_cloud_social_oauth_finish.py (per-account isolation, no plaintext at rest, manifest without tokens, removal, server refresh, key survives restart and secret rotation, lost key -> needs_reconnect -> heal, one-time migration, new-PC restore, cache follows the account).

## D-052 Connections reads Antigravity and Cursor sign-in presence from their own state database (2026-11-25)

Request: founder screenshot 2026-11-25: Settings > Connections shows Antigravity and Cursor as "Installed · sign-in not checked" with a Sign in button, although he is signed in to both. F27 (R79: the router sees every provider on the machine; CUSTOMMCP: "status and Sign in in Settings").

Prior art: VS Code and its forks (Cursor, Antigravity) -> keep their own sign-in in User/globalStorage/state.vscdb (SQLite ItemTable key/value), which Cursor usage tools read for cursorAuth/accessToken. GitHub CLI gh auth status -> reports sign-in by checking the tool's own stored credential in place, as the existing Codex and Claude rows do. Fit: model_router.cli_signed_in asks each app's own file whether its sign-in key is present.

Replaces: the None ("sign-in not checked") answer for antigravity and cursor. No new store or file: the read opens the app's existing database with mode=ro (not immutable, the app may be writing), selects only 1 WHERE the key's value is non-empty, never the value, and closes. Missing, locked or unreadable -> None, never an error into Settings.

Budgets: one read-only query per row per Settings > Connections refresh, SQLite default lock wait. Not measured on the installed app.

Verification: 02.TESTS/tests_replica/test_custom_mcp.py test_antigravity_and_cursor_sign_in_is_read_from_their_state_database (present -> True, empty -> False, missing or corrupt -> None); live read on this PC: antigravity True, cursor True.

## D-055 Settings > Account rows that live on the ArchHub account: Brain, .archhub files, office policy, invite access (2026-11-27)

Request: founder screenshot via coordinator 717, 2026-11-27. Settings > Account showed "Off: needs the ArchHub cloud service, which does not offer this" on "Brain follows your account", "Sync .archhub files", "Office policy" and "Access ends". Design source archhub-directions app.js: syncBrain "Every PC and archhub.io read the same memories. Off keeps them on this PC"; syncFiles "Your tasks on your other PCs" with options Off / Office server / OneDrive / Google Drive; policyLock "An office admin can lock values for everyone"; accessEnds "Invites expire on their own". Also D-051 ("Everything moves to another PC with nothing lost").

Prior art: VS Code Settings Sync keeps one copy per account (Microsoft or GitHub) and every device merges into it. Obsidian Sync syncs each vault file per account and keeps conflict copies. Chrome Enterprise lets an admin set a policy users cannot change, or a default they can change, applied whenever a managed account signs in. Slack lets admins set when a guest's access expires. Fit: each row extends an owner that already exists, and none of them adds a store.

Decision:
- Brain: the desktop becomes a client of the existing per-account cloud Brain (/v1/brain/sync, brain_replica, the same replica /v1/brain/facts serves to archhub.io). Merge is last writer wins by time. A forget is sent as valid_until. A fact naming the client area never leaves the PC. No new cloud endpoint.
- .archhub files: "ArchHub account" is added as an option and is the sessions/ namespace of the D-051 account-sync owner, keyed by document id and written byte for byte. A displaced head becomes a conflict copy, as D-051 already does. OneDrive and Google Drive move the Sessions folder into that drive's own synced folder through the existing set_sessions_directory, and that drive's app does the syncing. "Office server" works the same way with the office server folder the row itself asks for (a folder field with Choose…, stored as the officeServer setting; a mapped drive such as Z:\Projects). The drive roots come from pc_maintenance.drive_root, the same answer the backup place uses. No second sync engine.
- Office policy: one row per company (company_policy) behind GET/PUT /v1/companies/{id}/policy. Only an owner or admin may write it. Locking publishes that admin's Projects values. While the policy is locked, a member's PC takes those values and refuses edits to them.
- Access ends: an invite carries access_days (30 or 90). Acceptance sets the existing company_members.access_until, which db.get_membership already enforces. "When the project ends" uses the active project's end date, which the row itself asks for (a date field saved as project_end on the project's row in the Project register owner, settings/workspaces.json). The invite then carries access_until set to that date.

Replaces: the four CLOUD "unavailable" markings in settings_owner.DECLARED_ROWS. The desktop's 64 KB answer cap for account-sync calls is raised to 16 MiB so a whole session can travel.

Budgets: Brain sync runs once per change and at most once a minute on a read, in a background thread, and opens nothing while signed out. A session uploads once per 20-second burst of saves, and each item stays at or under 8 MiB (the existing session limit). The drive check on Settings reads runs at most once a minute. The office policy read happens once per Settings > Account open. Not measured on the installed app.

Verification: 06.CLOUD/cloud_backend/tests/test_account_cloud_rows.py (7) and 02.TESTS/tests_replica/test_account_cloud_rows.py (16) both fail on origin/main and pass with this change. The live proof uses two profiles on the QA account and the built-app rows, in 72.60-NEW-APP/APP-BUTTONS/PROOF/account-cloud-rows-1.

## D-057 — Scoped approvals

The effective run mode is resolved through Everywhere, project, and session settings. A locked Everywhere mode takes precedence. Use the existing Settings and canvas document owners. Retain the existing approval store for held requests and remembered rules, and record nontrivial decisions in the existing decision log.

Keep explicit approval gates and raw scripts on the Approve path. Limit remembered rules to the offered project or session, tool, and target. A canvas run may use a scoped automatic allowance for a local write within an eligible workspace. Admission, attempt recording, atomic write, and readback still apply.

Prior art is Claude Code's deny-first permissions and managed bypass control, Codex's separate approval, sandbox, and trust settings, VS Code's scoped tool approvals and revocation, and GitHub environment reviewers. Use their distinction between a reusable permission and the conditions that still require review.

Acceptance uses two synthetic projects. Project A runs the local write without a card. Project B holds the same operation. A session override to Ask me in project A holds it again. A locked Everywhere mode overrides both. Built-app acceptance remains required.

Amendment 2026-12-01 (founder: "I want to approve up front, and to assign a project so the approvals inside it count as agreed"; "Where is the Approve All button?"). A fifth run mode, Approved up front, is a value of the same scope chain, so there is no second store. In that mode no card appears for routine and host work, except for writes into a host model (Revit, AutoCAD, 3ds Max, Rhino, Blender) that the founder has not set to Allowed. Payments and deploys, anything that leaves his account for other people or the public (review before sharing), and deleting founder data still ask; a tool or program set to Off is refused first (hook_decision.decide order, corrected 2026-12-03 to match the code). Home > Projects (right-click) and Settings > Approvals mark a project with it. A call with no session file belongs to the registered project whose folder it works in. A push to a repository the signed-in GitHub account owns is routine work (F1/A14). Listing cards never starts git. Approve all decides every pending card through the same Approve. Prior art: Claude Code's per-project allow lists and bypass mode, and GitHub environments with required reviewers only on protected targets. Court: 25 held cards on the compiled Studio. One Approve closed its card in 75 ms and Approve all cleared the rest in 865 ms, with no git process started.

## D-058 — WhatsApp linked device on the user's PC

Request: F426 (NEWPC-PORTABILITY: every connection is bound to his ArchHub account) and founder 2026-12-03, which replaces his 2026-11-25 "official route only" for WhatsApp: "في حاجات كتير اوبن سورس وبتدي الحق للايجنت يتحكم في الواتساب" (many open-source tools let an agent control WhatsApp), "مبناخدش حاجة زي ما هي ومبنستعملش خدمات خارجية إلا للضرورة" (we don't take anything as it is, and we use outside services only when necessary), and "عاوز الحاجات دي كلها تبقى مربوطة بحسابي" (I want all of this tied to my account). Meta's coexistence route needs an approved Tech Provider review, and that review is not reachable today.

Prior art: Baileys (MIT) -> the WhatsApp multi-device protocol in Node, with no browser; lharries/whatsapp-mcp and its TypeScript ports -> a linked device plus a local SQLite store, read by MCP tools; WhatsApp Desktop -> one linked device per computer, approved with a QR scan in the phone app.

Replaces: nothing exists. The Meta Cloud API connection remains for accounts that can use it. ArchHub's version stores messages through node:sqlite, so it needs no native build. It sends, reacts or marks read only on the user's own instruction to an agent (founder: "أنا عاوز من خلالك اقدر اتحكم في الواتساب بالكامل", I want to control WhatsApp fully through you), or through the Approve card for a reply an agent drafted on its own. The credentials are held as one account-sync item (whatsapp-link/session.json) instead of a machine-only folder.

Budget, measured on the founder's PC: one Node process with a 90 MB working set runs while the link is active. The first link installs 46 MB of packages into the state folder. The reply poll runs every 1.5 s against a local file. The live link on the founder's PC stored 290 history messages within a minute of the scan.

Risk: this is an unofficial client. WhatsApp can ban numbers that automate heavily. Acting one message at a time on the user's word, at human pace, keeps that risk low.

## D-059 — Older WhatsApp history without a second scan

Request: F426. Founder 2026-12-03: "ما انا عملت كده مرة" (I already scanned once). He refused a second scan, which was the only way to get the full archive at link time.

Prior art: WhatsApp Desktop -> "Load older messages" asks the phone for an older batch per chat (historySyncOnDemandRequest); Baileys fetchMessageHistory -> the same request from a linked device, with the batch arriving as messaging-history.set.

Replaces: the second link with syncFullHistory. The link restored from the account (whatsapp-link/session.json) with no scan. whatsapp.load_history queues one history row per chat in the existing outbox of link.sqlite3, so no new store is created. The store runs in WAL mode with a busy timeout, because the first live run hit "database is locked" when the app queued while the bridge wrote.

## D-060 — WhatsApp chat names on the linked device

Request: F426. On 2026-12-03 the founder asked for three chats by contact or group name. When asked for a hint, he answered "مستحيل" (impossible): ArchHub has to find chats by the names on his phone. Later: "متعملش لوك انا عاوزك شايف كل حاجة" (don't lock anything, I want you to see everything).

Prior art: WhatsApp Desktop -> contact names arrive through app-state sync (contactAction) and group subjects through the group list; Baileys -> resyncAppState emits contacts.upsert with fullName, and groupFetchAllParticipating returns subjects.

Replaces: nothing exists. A names table in the same link.sqlite3 maps a phone JID or LID to a name. The bridge resets app-state versions once, only while no contact name is held, so the phone sends a full snapshot. Live: group names and the full address book arrived, and all three chats were found by name. keep_only narrows the store to chosen chats, and an empty list restores every chat. Narrowing deletes the other chats' stored copies (the phone keeps them). A chat with no stored message has no anchor for paging back until a new message arrives.

## D-061 — Answer a WhatsApp message on the user's 🤖 reaction

Request: F426. Founder 2026-12-03: "أنا علوز طريقة لو جاتلي رسالة في اي شات وعاوزك ترد عليها مكاني اعمل ايه اخليك ترد ازاي؟" (when a message reaches me in any chat and I want you to answer it for me, how do I make you answer?). Also: one group he chose is his channel to the agent, and every agent reply starts with 🤖.

Prior art: Slack and Linear -> an emoji reaction as a command, for example react-to-file a ticket; WhatsApp Desktop -> reactions arrive as reactionMessage events, carrying the target key.

Replaces: nothing exists. An asks table in link.sqlite3 holds each 🤖 reaction from the user's own account, recording the chat and target message. Agents read it with whatsapp.asks and close it with whatsapp.ask_done. Messages keep the id they quote, in a quoted column. Library console output is silenced because libsignal printed session records (key bytes) into bridge.log during the first live run.

## D-062 One product repository rooted at 10.PRODUCT: app, website, cloud, docs and releases in their own folders (2026-12-03, Claude coordinator 717)

Request: F21 (everything in its governed place) and F2 (one of everything), founder 2026-12-03: "the folders are empty and all the work is in one folder"; "I want to open a folder and find everything in its place". Workspace Standard decision PRODUCT-LAYOUT-2026-12-03.

Prior art: Supabase -> one repository with sibling apps/studio, apps/docs and apps/www; Turborepo -> one repository with apps/web and apps/docs as top-level folders. Fit: the same shape with the workspace's numbered names; still one repository, one history, one main.

Replaces: the repository root at 10.PRODUCT/11.ARCHHUB-APP and the README-only navigation folders 12.WEBSITE, 13.COCKPIT-CLOUD, 14.DOCS and 15.RELEASES (their generated READMEs and the area writer and check in release_surfaces.py are removed). Moves (git mv, history kept): 03.TOOLS/packaging/website and 06.CLOUD/public_site -> 12.WEBSITE; 06.CLOUD -> 13.COCKPIT-CLOUD; 04.DOCS -> 14.DOCS; 03.TOOLS/installer -> 15.RELEASES/installer; 03.TOOLS/packaging/windows -> 15.RELEASES/windows; CHANGELOG.md -> 15.RELEASES/CHANGELOG.md; everything else -> 11.ARCHHUB-APP (the app, the hooks and every absolute path keep their physical place). .github, .gitignore, .gitattributes, README.md, LICENSE.md, NOTICE, SECURITY.md and CONTRIBUTING.md sit at the repository root. The compiler gate keeps 11.ARCHHUB-APP as its root (git paths are read relative to it), so its analysis and baselines do not change; the release builder maps native payload paths in both layouts.

Budgets: no copies; one commit of renames and reference fixes; the compiler is rebuilt once for the cwd-relative `git show`. Open (owner: product builder; recorded 2026-12-03 follow-up): the ArchHub compiler does not analyse 12-15. What still runs on every staged 12-15 file: the publication scan (00.GOVERNANCE/03.AGENT-HOOKS/product-hooks/publication_scan.py, repository-wide) and the contract/skill sync. What does not: intent authority (E0100/E0101) and the language rules, because strict_check selects staged paths with `git diff --relative` from 11.ARCHHUB-APP and `normalize` refuses paths outside that root. Why it is not a small fix: intent scopes are compiler-root-relative and `valid_scope` in 03.TOOLS/tools/archhub-compiler/src/intent.rs rejects `..`, and the registry lives in 11.ARCHHUB-APP/05.EVIDENCE; covering 12-15 needs either the compiler root at 10.PRODUCT (re-keys every baseline, ratchet and intent path) or a repository-relative scope form in intent.rs plus one compiler rebuild through run-heavy.ps1. Close when a staged 12.WEBSITE or 13.COCKPIT-CLOUD file outside a registered scope is refused with E0101 by the pre-commit gate.

Follow-up 2026-12-03 (main blocked): intent CLOUDHEADERS (2d12ed90, res-095) registered `../13.COCKPIT-CLOUD/...` and `../12.WEBSITE/...` scopes. The compiler reads intent authority from HEAD, so once that registry reached HEAD every commit failed with E0010 `invalid source/scope for intent CLOUDHEADERS`, the repair commit included; the commits after it passed only because they were created before it and rebased onto it (rebase runs no pre-commit), or touched only 12-15 files, which the compiler never sees. Fix: `merge_registry` in intent.rs drops `../` scopes (they can never match inside the compiler root) instead of refusing the registry; every other invalid scope still refuses. The `..` scopes were removed from CLOUDHEADERS. Until the compiler root moves to 10.PRODUCT, 12-15 file changes are covered by the publication scan only, and intents name no scope outside 11.ARCHHUB-APP.

## D-063 — WhatsApp link credentials encrypted at rest

Request: F426. Founder 2026-12-03: "مش عاوز اي تسريبات ولا اختراقات ولا تعطيل للشغل" (no leaks, no breaches, no disruption to the work).

Prior art: Signal Desktop -> its database key is protected with the OS keystore (safeStorage, DPAPI on Windows); Chromium -> cookie encryption with an AES-GCM key wrapped by DPAPI.

Replaces: the plain Baileys multi-file credential folder. Each credential file is now sealed with AES-256-GCM. The key is random per link, stored only DPAPI-protected (auth.key, current Windows user), and handed to the bridge through its environment, which it deletes on read. Plain files left by older versions are sealed on first start. The account item carries the key inside the account's own encryption, so another PC restores the link and re-protects the key under its own DPAPI. Windows EFS was tried first and refused by this PC's recovery policy. Live: both linked numbers sealed (4,238 and 7,870 files), still linked and sending.

## D-064 — WhatsApp actions only on the user's own request (broker review)

Request: F426 and spec §9.7. The independent broker review of 15086a34 refused the release because agents could send, react or mark read with no card: only tool text stopped them, and untrusted incoming text met a send tool. The founder's own words ask for immediate replies to his own requests ("أي رسالة ببعتها في الجروب ده اعتبرها متوجهالك وترد عليا فورا", and his 🤖 reaction to answer a chat).

Prior art: Slack bot permissions -> a bot acts on a slash command only from the invoking user, checked by user id, never message text; GitHub Actions -> workflows triggered by comments check the commenter's association, not the comment body.

Replaces: tool-text-only consent. nodelang/whatsapp_link.authorized approves an outbox row only for (a) his Approve on that exact card (card:<id>, status dispatching), (b) his own 🤖 reaction on that chat, or (c) his own message in his channel chat. His identity is the sender WhatsApp reports, matched against the JIDs his own linked credentials carry; the request must be within 30 minutes and must not be an agent's 🤖 reply. Any other text is held on the Approve card; react and read without a trigger are refused. The bridge re-checks the same rule before anything leaves. Third-party follow-ups are no longer answered automatically. Packages are pinned by a shipped lockfile (package-lock.json.txt, copied to package-lock.json at install) and installed with npm ci. The account item carries the link key only wrapped by the account's own key (account_sync.wrap, F426 owner), never next to the data.

## D-065 — Registered workspaces and Workshop tasks follow the ArchHub account; .archhub files follow by default

Request: F426 (NEWPC-PORTABILITY). Founder 2026-12-03: "موضوع مشتغل سوا ده هو نفسه موضوع اننا محتاجين طريقة ننقل بيها الشغل كله في اي لحظة من جهاز للتاني بدون ما نخسر حاجة" (working together is the same thing as moving all the work from one PC to another at any moment without losing anything).

Prior art: VS Code Settings Sync -> settings and workspace state ride the account, a three-way merge sends a local edit instead of overwriting it, and machine-only values stay local. Linear / Todoist -> tasks live on the account and every device is a cache; an assignee's live activity is not part of the task. Fit: two more namespaces on the one D-051 account-sync owner; no second store.

Gaps found on the live state folder (read-only, 2026-12-03): the account held only settings/preferences.json and whatsapp-link/*. Not on the account: settings/workspaces.json (2 registered workspaces), workshop_tasks (223 tasks), and no session file, because "Sync .archhub files" defaulted to Off and the row was never set. Not gaps: router.sqlite is the request meter (this PC's history, no routes; router.json absent); the pending approval cards are this PC's queue, bound to live agent processes; per-agent memory belongs to each vendor's own folder.

Replaces: (1) "Sync .archhub files" default Off -> ArchHub account (the account is the source; Off stays a choice). (2) The settings/ namespace also carries settings/workspaces.json (rows without available/identity, which are this PC's; a folder this PC lacks shows unavailable); it follows every workspace route write and the read-only switch. (3) New tasks/ namespace owned by workshop_tasks: one canonical JSON per task (title, status, result, purpose, project, parent, outcome, acceptance, archive state, revision, session file name). The live claim (owner, lease, seats, write lock) stays on its PC; a claimed task arrives open, and a live local claim is kept. A burst of task writes reaches the account once, 20 s later. A task removed on another PC is archived here, never deleted. (4) account_sync._restore: when only this PC changed since the last agreement, the local copy is uploaded instead of being overwritten by the account's older copy (a missed follow could lose an edit before). (5) Secrets that ride an account item are sealed first with the account's own key: account_sync.wrap/unwrap (AES-256-GCM) with a random 32-byte key per account, made once by the cloud owner and kept beside that account's items sealed under the cloud key; the desktop fetches it by POST /v1/account-sync/wrap-key (no-store) after sign-in and holds it in process memory only. Signed out or unreachable raises KeyUnavailable, never a plain fallback. The WhatsApp link key (D-063/D-064) is its first user.

Open: the approval rules stay with the approvals owner (its guard refuses this change); sharing work with a second account needs a share route the cloud does not have; text the cloud judges credential-like is refused per item and stays on this PC.

Budgets: one manifest read per follow burst or sign-in; each task item under 2 KB (223 tasks about 120 KB); workspaces item under 1 KB. Not measured on the installed app.

Verification: 02.TESTS/tests_replica/test_account_cloud_rows.py (two disposable profiles, one fake account): default follows, workspaces move with unavailable folders, unsent local edit uploads (shown failing without the fix), tasks move with their session and a claim stays on its PC, removal archives, a wrapped secret opens only for its account on another PC; 13.COCKPIT-CLOUD/cloud_backend/tests/test_account_sync_limits.py (wrap key per account, stable, no-store, 401 signed out).

## D-066 — No self-renewing agent sends; cards bound to their text

Request: F426 and spec §9.7. The independent re-review of 0801d3dd refused again. A bridge-sent message comes back as from_me (Baileys emitOwnEvents) and a bridge-sent 🤖 reaction was recorded as an ask, so agent output could become a new trigger in a loop. A card trigger was not bound to its text and was not single-use.

Prior art: OAuth authorization codes -> single-use, short-lived, bound to the client and redirect; Git commit signing -> the approval is over the exact content digest, not over a label.

Replaces: the text-prefix exclusion ("🤖"). Every id this bridge sent (its outbox message_id, state sent) is excluded in both checks, the owner's authorized() and the bridge's authorize.mjs, so nothing an agent sent can instruct. A card trigger is card:<id>:<sha256 of the exact text>. It holds only while that card is dispatching, for the same chat and the same text, within 60 s of the Approve, and it can be used once. The bridge verifies the digest and single use itself. The bridge check lives in authorize.mjs, tested in Node against an in-memory store: own message passes; a stranger, a forged "from:", an echo of a sent message, a self-reaction, a changed text, an expired card and a reused card fail.


## D-067 — A second ArchHub account works on a shared session (share by email, viewer or editor)

Request: F426 (NEWPC-PORTABILITY, D-051). Founder 2026-12-03: "موضوع مشتغل سوا ده هو نفسه موضوع اننا محتاجين طريقة ننقل بيها الشغل كله في اي لحظة من جهاز للتاني بدون ما نخسر حاجة" (working together is the same thing as moving all the work from one PC to another without losing anything): a colleague works on his files from their own account.

Prior art: Google Drive -> share one file by email as viewer or editor; the file stays the owner's and appears in the other person's "Shared with me"; removing access removes it. Figma -> share by email with can view / can edit; edits land on the owner's file. Fit: shares on the one D-051 account-sync owner; no second store, no second sync client.

Replaces: (1) D-065's open item "sharing work with a second account needs a share route the cloud does not have". Cloud: shares(owner_id, logical_path, grantee_email, role viewer|editor) in shares.sqlite3 beside the account-sync key; POST/DELETE /v1/account-sync/share for the owner's own sessions/ items only. The grantee's manifest lists each as shared/<owner id>/<path> with the owner's head, role and owner email; blob reads check the share and serve only the head; editor writes go to the owner's item and need the owner's current head as base. A stale base is refused (409, head named): never last-writer-wins over the owner (spec §8). A removed share stays as a tombstone row so the grantee's PC drops its copy. (2) Desktop: a shared/ namespace lands shared sessions in the Sessions folder; which files are shared copies is this PC's metadata (settings/shared-sessions.json per account). A shared copy is never uploaded as the grantee's own; its saves follow to the owner's item. On a conflict the grantee's edit stays as their own session "<title> (my copy)" beside the owner's head; the user chooses. A share that ends removes an untouched copy and keeps a changed one as the grantee's own. account_sync.register gains keep_copy for that. (3) The Share session node (Library > output, engine account.share): params Session, Share with (email), Role Viewer/Editor/Remove, Data class. It is an effect: Run, then the Approve card, whose exact payload carries the email, role and data class. A file under 20.CLIENTS is refused unless Data class is Client data, so the card names it. A session this account shared follows its saves even when "Sync .archhub files" is Off.

Open: an owner's list of who holds each share (the node shares and removes; no listing yet); live co-editing (the unit is one whole file, as in D-051); the cloud deploy waits for the Fly login (as D-065).

Budgets: one share row per grant; the grantee's manifest read adds one owner-head lookup per share; no polling. Not measured on the installed app.

Verification: 13.COCKPIT-CLOUD/cloud_backend/tests/test_account_share.py (TestClient: only the grantee reads; viewer cannot write; editor writes on the head; stale write refused with the owner's head kept; removal is a tombstone and closes reads; only an owner's existing session is shareable). 11.ARCHHUB-APP/02.TESTS/tests_replica/test_account_share.py (two disposable profiles, two accounts, one fake cloud: lands in Sessions and not on the grantee's account, editor change reaches the owner, conflict keeps both, client file needs Client data, ending removes an untouched copy). Both shown failing before the change.

## D-068 — Browse and Desktop nodes, ArchHub's universal agent, skills from any agent

Request: F367 (BROWSER-BROKER, DESKTOP-BROKER; F287 folded). Founder 2026-12-03: "ArchHub easily adopts any skill from any other agent ... did we build the ArchHub Browse node, Desktop control and Agent desktop?"; "model agnostic means every permission and capability of any model is available to any model".

Prior art: Playwright / Playwright MCP -> a headless browser driven through accessibility snapshots (Apache-2.0); Microsoft UFO2 / pywinauto -> Windows UI Automation patterns instead of mouse and keys (pywinauto already shipped); Agent Skills SKILL.md (Claude Code, Codex, Gemini CLI, skills.sh) and Goose recipes -> one portable instructions file per skill.

Replaces: vendor capability flags (acp_client.py _CODEX_ACTING, model_execution_broker _CODEX_CHAT_FEATURES_OFF) as the only browser and computer-use path; the orphan native_agentic_loop (no caller), which now runs as the ArchHub agent on any model_router route with every archhub-agent tool; skill import bound to the first runtime in RUNTIMES. Adds playwright==1.65.2 and greenlet==3.4.0 to the desktop requirements. The wheel carries its own driver and drives the installed Edge or Chrome. No browser is downloaded.

Evidence: 02.TESTS/tests_replica/test_agent_capabilities.py covers Browse read, extract and click on a local page; the canvas Approve hold for an acting node; the Desktop window list and the F13 refusal; four skill formats; and the same canvas tool calls through LM Studio and Ollama giving the same canvas. Not yet proven on the installed app: the release wheelhouse must carry Playwright.

## D-069 — ArchHub on any device: the account carries the PC's own Studio (phone train T2)

Request: founder 2026-12-03, "هو اركهب هيشتغل من التليفون امتى؟" (when will ArchHub work from the phone?), then the correction "بابوم مبني كويب ابليكيشن بيشتغل على أي جهاز واعتقد اركهب كده برضه" (BABOOM is a web app that runs on any device; ArchHub too). Rule: any model, any account, any device; the phone is one more device on the account.

Prior art: VS Code Remote Tunnels -> the editor UI is served from the machine through an outbound tunnel the account owns; no inbound port. Claude Code Remote Control -> the running session is driven from claude.ai/phone through the account, the work stays on the PC. Fit: the same shape on the existing account (cloud sign-in, device list, Approve card); no native app, no tunnel software, no inbound port.

Replaces: (1) the separate phone page api.archhub.io/m, its /v1/phone/approvals routes, the approval-call relay kind and the phone-only relay (b03ac9e8): the phone now answers the same Approve card inside the same Studio; /m redirects to /studio/. Its five Settings rows and the Approve on phone node went with it (they routed cards between PC and phone; with one Studio on both, every card shows on both). (2) Nothing on the PC: the Studio server stays loopback-only.

How: api.archhub.io/studio/, /assets/* and /api/* are queued per account and device in the cloud (studio_tunnel.py, table studio_calls; a call is deleted once answered, a call nobody took is withdrawn, never run later). The PC takes calls with an outbound long poll (nodelang/studio_tunnel.py, 25 s), replays each on its own Studio server with its own boot token and posts the answer. The token, CSRF and cookie never leave the PC (the phone sees "tunnel"); the account cookie never reaches the PC; a cross-site POST is refused (Lax cookie plus the Studio's own header). Client and personal folders: a request naming one is refused on the PC, answer rows naming one are dropped. Notifications: standard Web Push (RFC 8291/8292, VAPID key sealed in the cloud, subscriptions sealed per account, push-service hosts only); a new Approve card on any PC pushes "Needs you", a task that turns done in account sync pushes "Task finished".

Budgets (measured 2026-12-04 at 390 px, real Chromium, local uvicorn cloud plus a real PC Studio server on this PC, machine under load): Home ready straight from the PC 3.4-4.1 s; the same Home through the tunnel 14.5-20.2 s for 134-137 Studio requests (PC time 8-10 s of it); a session's thread opens in 3.0-4.0 s. Not yet measured over the internet to Fly; the boot is mostly sequential, so each request adds a round trip there. Next lever: serve the Studio's static files from the cloud copy T4 keeps (by integrity hash) instead of a PC round trip. One studio_calls row per in-flight request; the PC holds 6 lanes (one long poll each).

Open: the cloud deploy waits on the Fly sign-in; with no PC online the Studio cannot load (T4 owns the offline shell and cloud-model chat).


## D-070 — His standing order: answer anyone who replies to an agent message

Request: F426 and spec §9.7. The founder wrote in his own channel (2026-12-04): "اي حد يرد عليك رد عليه" (reply to anyone who replies to you). Before this, followups to agent replies were reported only and needed a new request from him each time, valid for 30 minutes.

Prior art: Gmail vacation responder -> a standing grant set by the account owner, answering only messages addressed to him, once per sender thread; Slack app scopes -> a bot may answer in a thread it joined only, never broadcast.

Replaces: the "report followups, never auto-answer" rule. whatsapp.allow_followups(grant_message_id) records the grant only when the cited message is his own (his JID or from_me) in his channel chat; "" stops it. The grant sits with the channel in channel.json (atomic write) and travels in the main number's account item, so a new PC gets it. With the grant, a message whose quoted id is one this bridge sent (outbox, state sent, same chat) authorizes one text answer in that same chat, within the 30-minute window, used once. Both checks enforce it: the owner's authorized() and the bridge's authorize.mjs, which reads the grant per row. Reactions and mark-read still need his own request. Untested boundary: a chat whose other side is itself an auto-responder can trade one answer per reply until he stops the grant.

Amended (release review of b7910e1a): decided by him as "Anyone: talk only", recorded in D-072.


## D-071 — New WhatsApp voice notes are heard on this PC

Request: F426 and the founder in his channel (2026-12-04): "اتفاعل معاهم" (interact with them) and "شوف طريقة تسمع بيها الفويسات بتاعتهم" (find a way to hear their voice notes). Until now a voice note was stored only as "[voice note]".

Prior art: WhatsApp's own voice-message transcripts -> on-device, the text shown in place of the audio; whisper.cpp (MIT) -> local multilingual speech recognition, already shipped as the app's Meeting minutes runtime (daily_work_nodes).

Replaces: the "[voice note]" placeholder for new messages. The bridge downloads a new voice note (messages.upsert notify), decodes Ogg/Opus in WASM (ogg-opus-decoder 1.7.5, MIT, pinned in the lockfile; no native build), averages to 16 kHz mono WAV in a private temporary folder, runs the app's verified whisper.cpp runtime with the small-q5_1 multilingual model (Egyptian Arabic needs it), and stores "[voice] <transcript>" as the message text; the audio is removed at once. One note at a time, 5-minute cap each; old history is not transcribed. No outside service: it runs on any PC. If the runtime cannot be fetched, messages still flow and voice notes stay "[voice note]". Measured: an 11 s Ogg/Opus speech sample transcribed correctly in 6 s on this PC.

Amended (release review of b548a2de): a voice note is fetched only from WhatsApp's own media hosts (Baileys' mmg.whatsapp.net and mmg-fallback.whatsapp.net, https, no port or user part; the URL Baileys would build is checked and its host pinned), so a sender cannot point the download at localhost or any other host. Each note is capped at 16 MB and 5 minutes (declared and actual, decoded in 64 KB pieces), one 5-minute budget covers download, decode and transcription together, and at most 20 notes wait; past that the oldest is stored unheard as "[voice note]". The bridge's dispatch now passes each row's created time, so an approved card goes out within its 60-second window instead of being refused.

Amended (broker review of 11c00338): the bridge fetches the voice note itself instead of through Baileys (whose fetch follows redirects and takes no cancel signal): no redirect is followed, the answering URL is re-checked, and the file is decrypted with WhatsApp's media scheme (HKDF-SHA256 keys, AES-256-CBC, 10-byte HMAC tag checked first). One abort signal starts before the first await and stops the download (the HTTP body is cancelled), every decoder step and whisper. Amended (broker review of 864cd908): decrypt, decode and resample run in a worker thread (bridges/whatsapp/voice-decode.mjs) that the bridge terminates at the deadline, so synchronous parsing or WASM cannot outlast the budget; every text the bridge sends sets linkPreview to null, so Baileys never fetches a URL from a message for a preview.


## D-072 — Anyone who replies to an agent gets talk only

Request: F426 and spec §9.7. The release review of b7910e1a found that a stranger's reply in a group could make the founder's agent send; the founder then decided D-070's form (2026-12-04): "Anyone: talk only". Anyone who replies to an agent message gets words; any action stays his.

Prior art: Gmail vacation responder -> answers anyone who writes, with fixed words only, and never acts on the message; Slack bots in shared channels -> a reply from an outside user can get a text answer, while actions need a workspace member's command.

Replaces: D-070's "a reply authorizes one text answer" for anyone else's reply. Now anyone else's reply to an agent message gets one plain text reply that quotes that reply, in that same chat, once, within the 30-minute window, written by whatsapp.answer_reply through a plain model call with no tools (model_router.composer_chat). It reads the existing link store (the agent's quoted message and the reply) and passes the reply as untrusted text, so a stranger's words can never drive an action. Any action (files or media, a send to another chat, tools, running work, reactions, mark-read) needs his own trigger (his JID as WhatsApp reports the sender, or from_me) or his Approve card; a tools agent that sends on a stranger's reply gets the card. Both checks enforce it: authorized(talk=True) only from answer_reply, and the bridge's authorize.mjs, which lets anyone else's reply through only as a text quoting that reply. His own replies work as in D-070. Budget: one model call per reply, at most once; no new store or process. Amended (broker review of 11c00338): the answer never goes through the configurable composer; it uses only the owner's chosen API chat routes (cloud, OpenRouter, OpenAI, Google, NVIDIA, Anthropic, LM Studio, Ollama), one HTTP turn with no tool list and only such fallbacks. Local CLI agents (Claude, Codex, Gemini plan mode and the rest) can read files, so they are never used; with no API route chosen the reply is refused and logged, nothing sent.


## D-073 — The images and videos he sends on WhatsApp are seen on this PC

Request: F426 and the founder (2026-12-06), relayed by the WhatsApp session: "انا مش هقبل موضوع انك مش عارف تشوف الفيديو ده" (I won't accept that you can't see this video) and "لازم اركهب يخلي الايجنتس بتاعتي تقدر تشوف وتعمل كل حاجة" (ArchHub must let my agents see and do everything). Until now images and videos were stored only as "[image]" and "[video]".

Prior art: Baileys downloadContentFromMessage (MIT) -> WhatsApp media keys and AES-CBC decryption, already used for voice notes in D-071; video-understanding models -> a few evenly spaced frames plus the transcript instead of the whole stream, done here with ffmpeg's fps filter (FFmpeg, run as its own program); yt-dlp (Unlicense) -> the standard downloader for links from video sites.

Replaces: the "[image]" and "[video]" placeholders, for new media that he sends himself (his own number, in any chat).
- An image is fetched only from WhatsApp's media hosts, with no redirect (voice.mjs fetchMedia), decrypted with "WhatsApp Image Keys" and its tag checked. It is kept as `<state>/whatsapp/media/<id>/image.jpg`, and the message is stored as "[image] <caption> | file: <path>".
- A video is decrypted the same way into a private temporary folder. The app's pinned ffmpeg 9.1 (only ffmpeg.exe is unpacked) keeps up to 8 evenly spaced 768 px frames, and whisper.cpp (D-071) hears its sound. The video is removed, and the message is stored as "[video] <caption> | said: <speech> | frames: <paths>".
- A shared https link to a listed video site (Instagram, YouTube, TikTok, Facebook, X) is fetched by the app's pinned yt-dlp, with no config file, no playlist and a size cap, then handled like a video.
- ffmpeg reads local files only (protocol whitelist), so a "video" that is really a playlist cannot reach the network.

Limits: images 16 MB, videos 64 MB and the first 10 minutes, at most 10 waiting, one 10-minute budget per item. Other people's media and old history are not fetched. Anything that cannot be seen is stored as before.

Budgets, measured on this PC: the runtimes were fetched and verified in 5.6 s (ffmpeg 106 MB unpacked, yt-dlp 23 MB). A 5 s clip with speech went from download to text in 5.4 s, with the speech transcribed exactly and 6 frames kept.

Amended (2026-12-06): an image sent as part of an album (associatedChildMessage), a view-once v2 message, an edited message or a captioned document read as empty and was skipped without a trace. Every reader now unwraps with Baileys' own normalizeMessageContent. Messages that arrived while the bridge was down ('append' upserts) are heard and seen like new ones.


## D-075 — Connections: every network, several accounts each, from inside ArchHub, bound to the ArchHub account

Request: F426 and the founder (2026-12-06), verbatim:
- "يعني ايه الواتساب يحل محل الميتاكلاود" (of course WhatsApp replaces Meta Cloud);
- "كل السوشيال ميديا" (all social media);
- "المفروض يعني يبقى الطريقة الجديدة هي اللي تشتغل ويبقى متاح ربط اكتر من حساب" (the new way should be the one that works, and more than one account can be connected);
- "تليجرام وواتساب وتيكتوك ولينكد ان" (Telegram, WhatsApp, TikTok, LinkedIn), "وجيميل برضه" (Gmail too), "حتى جيتهب و جوجل كلاود" (even GitHub and Google Cloud);
- "المفروض اكون قادر اكونكت اشتراكاتي كلها" (I should be able to connect all my subscriptions), "وكذا اكونت" (and several accounts), "وكله من جوة اركهب" (all of it from inside ArchHub).

Prior art: Beeper on-device connections -> one local connector per chat network, each with its own login, WhatsApp paired by a QR in the phone app (adopted for WhatsApp and Telegram, without a Matrix server; its cookie connectors are refused under F14 and AGPL); Zapier, Make and n8n -> one OAuth grant per account held and refreshed on the server and reused by every workflow (already ArchHub's model, D-051, kept for LinkedIn, Facebook, Instagram, X, TikTok, Google and GitHub); Unipile -> member-session inbox access whose own pages put the ban risk on the member (refused).

Replaces: the Meta Cloud API ("WhatsApp Business", Embedded Signup) path everywhere: the desktop connector operation, the cloud broker provider and routes, its rows, tests and Settings text. Also replaced: the one-account-per-network rule in social_connections.connection(), which kept only the first verified account.

Principle: each connection is one entry in the social_connections registry, with a kind:
- oauth: the cloud broker and custody, account-bound under connections/ (D-051);
- linked: a device link on the PC (a QR scanned in the phone's own app) whose sealed session follows the account (D-058, D-063);
- vendor_cli: the vendor's own CLI sign-in. Its tokens never leave the PC (Anthropic and OpenAI terms); only the list of subscriptions is account-bound.

Each network holds several accounts. Every row lists them, and "Add another account" connects one more. Every agent reaches every account through the one ArchHub MCP. A send to other people waits for his Approve or his own instruction (D-064, D-066, D-072).

Verdicts: WhatsApp adopt (the linked device; both his numbers list as two accounts). Telegram adopt through TDLib with a QR sign-in, and its content never goes to the Brain, memory or embeddings (Telegram API terms 1.5). LinkedIn posting, Facebook Pages, Instagram professional accounts and TikTok drafts go through the official routes; accounts with a role on the ArchHub Meta app need no app review. Gmail, Google Cloud and GitHub device flow: adopt. X writes are held as paid item PAID-X-API. Personal inboxes and profiles with no lawful route say so in their row and offer "Open in browser". Scrapers and cookie bridges are refused (F14).

Budgets: on this PC both linked WhatsApp numbers read into one row ("2 accounts") from their local status files. Settings > Connections keeps its 3 s budget for every row whatever the account count, because linked rows make no cloud call. Telegram: one TDLib process at 150 MB or less while linked (target, measured before done).

## D-076 — ArchHub is one integration layer at its foundation; every capability, connection, host program, model route and recurring request is an integration on it, usable by any model through the one ArchHub MCP and placeable as a node

Request: the founder, 2026-12-06, verbatim:
- "اركهب ميتين ام انتجريشن لاير في الاساس كفاونديشن ومبني فوقيها كل حاجة ... انتم ... بتختذلوا ... كلامي ليه وتمسكوا في ... الامثلة اللي بضربها" (ArchHub is an integration layer at its foundation, and everything is built on top of it; why do you reduce my words and cling to the examples I give?)
- "كل الصلاحيات والامكانيات بتاعت اي موديل تبقى متاحة لأي موديل" (every permission and capability of any model is available to any model)
- "ولا اتكلمت على ... كل الكابابيليتيز الابجنتك وطلباتي اللي متكررة اللي بتحتاج انتجريشن معينة؟" (didn't I speak about all the agentic capabilities, and my recurring requests that need a specific integration?)
- "المفروض اكون قادر اكونكت اشتراكاتي كلها" (I should be able to connect all my subscriptions)
- "وكذا اكونت" (and several accounts)
- "وكله من جوة اركهب" (all of it from inside ArchHub)

Builder: the integration-layer core builder (worktree wt-integrations); connections rows with the D-075 builder; capability rows with the capability builder.
ETA: 2026-12-06 23:59 for the core (steps 1, 2, 5, 6 and host classification); steps 3 (host registration), 4 (live MCP tools behind integrations.search), 7 (skills and recurring rows) and the Settings screen in the same release train.
Implemented: partial (core registry, derivation to MCP, commands, nodes and Settings route, the one guard, lists A/B/C deleted; host registration, host_exec's connector registry, skills/recurring rows and the Settings screen are open).

### Principle (first; his examples are test cases, never the scope)
ArchHub is **one integration layer**. Everything ArchHub can do is an **integration** on that layer, declared in **one shape**. From that one declaration ArchHub derives, with no second hand-written copy:
- the ArchHub MCP tools that every installed agent of every vendor sees;
- the canvas node and its Library card (spec §1: everything is a node);
- the permission class that the one decision (`hook_decision.decide`) and the one Approve card apply;
- the row in Settings, with its account picker and plain health.

The examples he gave (browser, desktop, skills, image generation, shell, multi-agent, voice, video, WhatsApp, Gmail, GitHub, Revit, AutoCAD, 3ds Max, subscriptions) are acceptance cases. A new kind of thing joins by adding one declaration, never a new tool layer.

### What exists today (measured on 2026-12-06)

ArchHub already has most of the pieces. They are scattered across **six registration mechanisms** and **three classification lists**.

| # | Mechanism today | Where (file:line) | What it covers | Problem |
|---|---|---|---|---|
| 1 | Hand-written `@server.tool` per tool | `native_agent_mcp.py:312–428` (Workshop), `:569–697` (work, social, 11 WhatsApp tools); `canvas_tools.py:96–297` (17); `agent_parity_tools.py:447–490` (9); `computer_tools.py:268–303` (6); `custom_mcp_gateway.py:14–24` (2) | 83 named tools in source | Each file invents its own call, admit and result path |
| 2 | Host table plus hand decorators for the same tools | `native_host_tools.py:119+` (decorators) **and** `:296–349` `HOST_TOOLS` (a second definition of the same 21 tools); `:351` `RESTORED_BROKERS`; `:450` `FOLDED_PROGRAMS` | Revit, AutoCAD, Max, Rhino, Blender, Office, Outlook, Notion, Dropbox | Two definitions of every host tool |
| 3 | Broker action table | `host_brokers.py:1324` `ENGINES`, `:1560` `BROKER_ACTIONS` (107 actions), `:618` `_CATALOGUE` (13 programs), `:635` `_CONNECTORS_NOT_BUILT` (11), `:1711` `HOST_EFFECT_PROGRAMS` (13) | Host verbs and probes | A good table; it is the model the layer generalises |
| 4 | Connector registry for the canvas "Connector action" node | `host_exec.py:762` `LISTERS`/`INVOKERS`, `:829` `register_connector`, `:843` `_ensure_registry`, `:927` `connector_call`; filled by `custom_mcp.py:404` and `command_registry` | The canvas side of hosts, Notion and his MCP servers | A third registry beside 1 and 2 |
| 5 | Connections and accounts | `social_connections.py:16` `NETWORKS` (6), `:48` keeps only `verified[0]`; `whatsapp_link.py`; `notion_mcp.py`; `host_brokers.py:1238` `notion_connect`; routes `nograph_server.py:3475` `/hosts`, `:3488–3501` (14 `social-*` routes), `:3502` `/provider-key`, `:3503` `/notion-connect` | Accounts | Four lists (coherence audit row 21); D-075 makes one owner |
| 6 | Model routes and subscriptions | `model_router.py:249` `_FAMILY_PREFIXES` (9 families), `:274` `LOCAL_CLI_ASSISTANTS` (7), `:1015` `CLI_SIGN_IN` (7), `:1099` `provider_rows`; `agent_runtime_registry.py` `RUNTIMES` (4 runtime definitions) | Models and vendor CLIs | Not offered as tools or nodes in the same shape |
| — | Catalogue derived from 1–3 | `command_registry.py:26` `describe_agent_tools`, `:144` `apply_agent_registry`, `:162` `_guard_agent_effects` | One command list for palette, menus and MCP | Classifies tools **by name prefix** (`:37–44`) and by hand lists |
| — | Classification list A | `command_registry.py:17` `READ_TOOLS` | Which tools are reads | Hand list |
| — | Classification list B | `agent_parity_tools.py:433` `READ_TOOLS` | The same for parity tools | Duplicate of A |
| — | Classification list C | `hook_decision.py:128` read-tool regex | The decision's read test | Third copy |
| — | Importers | `flow_import.py:202` Node-RED, `:254` Langflow, `:339` SKILL.md, `:373` Goose recipe, `:388` plain instructions; `computer_tools.py:235` `adopt_skill` | Skills and flows become `.archhub` files | Right shape (the file is the skill); not yet exposed as tools |

What this costs every new capability: in `wt-captools` (item 3), adding two tools (`read_image`, `watch_video`) touches `agent_parity_tools.py` (the tool and list B), `command_registry.py` (list A), `hook_decision.py` (regex C) and `library_engines.py` (the node). One capability, four files.

Counts at his real scale, from generated output on 2026-12-06:
- Source (28687bb7): 83 named MCP tools plus 107 broker actions (190 callables). The Revit and AutoCAD verbs fold into `revit_run` / `autocad_run`.
- Installed build 81342e1: the baked catalogue holds **88 agent commands** (21 effects, 42 reads); the profile cache holds 92.
- 166 Library item engines (`LIBRARY_ITEM_ENGINES`) and 36 thing engines (`THING_ENGINES`).
- 13 host programs with an effect switch, and 11 named host connectors not built yet.
- 9 model route families, 7 subscription CLIs with a sign-in, 4 agent runtime definitions, 6 social networks. D-075 widens connections to Telegram, Gmail, GitHub, Google Cloud and the AI subscriptions.
- His own MCP servers in ArchHub: 0 (`settings/mcp_servers.json` does not exist in his profile).

### Prior art (sources read on 2026-12-06)
- **Pipedream Connect** (pipedream.com/connect, /docs/connect/mcp, /docs/apps/connected-accounts) calls itself "the integration layer for AI agents": 3,000+ APIs behind one MCP endpoint, with the account named per call (`accountId`). It allows several accounts per app and puts OAuth and key-based integrations in one model. **Adopt:** one MCP endpoint, and an `account` argument on every tool of an account-bound integration.
- **Composio** (docs.composio.dev authentication, auth-configs, connected-accounts) splits an *auth config* (one blueprint per toolkit: method, scopes, credentials) from a *connected account* (one per user, several per toolkit, for example work and personal Gmail). When a tool needs an account, a session meta-tool returns a Connect Link. **Adopt:** the integration declares *how* it authenticates, and the D-075 owner holds the *accounts*. When an agent's call needs an account that is not connected, it gets a plain "Connect in ArchHub" answer, not an error.
- **Zapier** (docs.zapier.com how-zapier-works, build/auth, mcp/how-tools-work, how-connections-work) defines every integration as Authentication + Triggers + Actions (create, search). Once an account is connected, every action reuses the connection, and a second account is a second connection. Zapier MCP's agentic mode exposes 16 fixed meta-tools (discover, enable, `execute_zapier_read_action`, `execute_zapier_write_action`) instead of one tool per action. **Adopt:** triggers and actions in the contract, read and write separated at execution, and meta-tools above a tool budget (Budgets).
- **n8n** (docs.n8n.io node base file, credentials files, node types) declares a node with a description object that names its credential type. Credentials live in their own encrypted store, and only node types with access rights can read them. **Adopt:** the integration names an account kind and never holds a token.
- **Home Assistant** (developers.home-assistant.io manifest, config flow, file structure) gives each integration one folder with a `manifest.json` (domain, `integration_type` hub/device/service/helper/virtual, `config_flow`, `single_config_entry`, `quality_scale`). Features appear by file name: `diagnostics.py`, `system_health.py`, `repairs.py`, `application_credentials.py`. **Adopt:** one manifest per integration, with a type, a declared health and repair, and a quality level that maps to our courts.
- **Smithery** (per scalekit.com's comparison of 2026-10-07, now part of Arcade.dev) is a public catalogue of community MCP servers with a Connect API. **Adopt:** his own MCP servers come in as integrations from a pasted `mcpServers` entry (already `custom_mcp.py`). We do not host servers.
- **Refused:** third-party custody of his tokens (Pipedream, Composio and Zapier hold them on their servers). It conflicts with D-051 (account-bound custody) and with the vendor terms in D-075. Make was not read for this record.

### Decision

1. **One registry, `nodelang/integrations.py`.** It is the only place an integration is declared. Each existing owner module keeps its engine and data, and adds its declaration beside the code. This generalises the existing `HOST_TOOLS` / `BROKER_ACTIONS` pattern.
2. **The contract** (one shape for every integration):

   | Field | Meaning | Source today |
   |---|---|---|
   | `id`, `title`, `icon` | Stable id (never reused) and plain name | `BROKER_ACTIONS` id/title |
   | `type` | `capability` (shell, files, web, memory, browse, desktop, vision, video, voice, image, multi-agent), `connection` (a social, mail, developer or cloud service), `host` (a program on this PC), `model` (a route family or subscription CLI), `mcp` (his own MCP server), `skill` (a saved `.archhub` skill), `recurring` (a saved workflow with a trigger), `core` (canvas, Workshop, tasks) | HA `integration_type` |
   | `owner` | The module that runs it and holds its data (spec §3.1) | existing modules |
   | `account` | `none`, or one D-075 kind by name: `oauth`, `linked`, `vendor_cli`, `mcp_oauth`, `local_host`. Several accounts per integration. Never a token. | `social_connections`, `custom_mcp`, `model_router` |
   | `tools` | Each tool has a `name`, an `op` (`search`/`read`/`write`/`delete`), typed `params` with defaults (these are the node sockets), an `engine` (the callable), a `class` (below) and `untrusted_output` | `BROKER_ACTIONS` params/types |
   | `triggers` | Optional events a workflow can start from: a message arrives, a file changes, a schedule, a host event. Only triggers he set run (spec §1.5). | `whatsapp_link` inbox, automations |
   | `node` | Derived: one node per tool, with sockets from `params` and the Library category from `type`. A hand override is allowed only for layout. | `library_engines` |
   | `class` | Permission class per tool: `read`, `write-own`, `host-write`, `send-others`, `public`, `delete-his-data`, `spend`, `run-code`. **A missing class means an effect** (fail closed, as `command_registry.py:16` already says). | lists A, B and C |
   | `health()` | Live and bounded (3 s or less for all rows together). The state is one of `Ready`, `Needs sign-in`, `Not installed`, `Off`, `Coming soon`, `Held: paid` or `No lawful route`, each with one plain reason and one fix action. No background process runs for an integration nobody uses. | `probe_catalogue_rows`, `provider_rows`, `social_connections.rows` |
   | `quality` | `bronze`: tool + node + health + one court. `silver`: bronze plus the two-vendor parity court. `gold`: silver plus the installed-app court on the real path. | HA quality scale |

3. **Automatic derivation.**
   - **MCP:** `native_agent_mcp.build_server` registers every manifest tool with `FastMCP.add_tool(engine, name, description, annotations)`, and `readOnlyHint` comes from `class`. Nothing that has a manifest keeps a hand-written `@server.tool`.
   - **Commands:** `command_registry.describe_agent_tools` reads `op`, `class` and `type` from the manifest. The name-prefix guesses (`:37–44`) and lists A, B and C are deleted.
   - **Canvas:** each tool is a node type through the existing engine tables (`canvas_documents.THING_ENGINES`, `library_engines`). The connector-action node lists integrations from the registry, not from `host_exec.LISTERS`.
   - **Approve:** one guard. `_guard_agent_effects` is generalised, so every tool call goes `class` → `hook_decision.decide` → the one Approve card, or the project permission mode (D-074) where it applies. `agent_parity_tools._admit` and the host guard become this one path.
   - **Settings:** one route, `/api/universal/integrations`, returns every integration with its health and accounts. The D-075 connections owner supplies the account rows inside it.
   - **Scale:** when the tool count passes the tool-list budget (Budgets), the long tail is reached through the existing meta-tool pair, generalised from `mcp_tools`/`mcp_call` to `integrations.search` / `integrations.call` (Zapier's agentic mode). Read and write calls stay separate tools, so a client's own approval prompt keeps its meaning.
4. **Every model gets every capability (parity).** A `capability` integration is an ArchHub engine, never a vendor feature. All three paths call the same engine:
   - every installed agent reaches it through the MCP;
   - ArchHub's universal agent reaches it through `native_tool_specs`;
   - the canvas reaches it through the node.

   Court 7 (two vendors) is part of `silver`.
5. **Recurring requests become integrations.** A request he repeats is saved as an `.archhub` workflow (spec §2) with `type: recurring` and its trigger. It appears as one MCP tool, one node and one Library card. Opening it never runs it (spec §3.1.3). It runs on Run, on the trigger he set, or on an agent request, through the same Approve path.

### What it replaces (deleted or folded in the same patches; re-grep origin/main before each)
- The duplicate host definitions: the `HOST_TOOLS` literal table (`native_host_tools.py:296–349`) and its decorators (`:119+`). One survives, as manifest rows.
- `host_exec.py:762–857` `LISTERS`, `INVOKERS`, `register_connector` and `_ensure_registry` fold into the registry. `connector_call` (`:927`) calls `integrations.call`.
- The classification lists `command_registry.py:17` and `agent_parity_tools.py:433`, and the ArchHub tool names in `hook_decision.py:128`. Foreign tool names (other vendors' MCPs) stay in the decision's own rules.
- The name-prefix classification `command_registry.py:37–44`.
- Per-feature tool registration in `native_agent_mcp.py:569–697`, `canvas_tools.py`, `agent_parity_tools.py:440–490`, `computer_tools.py:268–303` and `custom_mcp_gateway.py` is replaced by manifest rows. The engines stay where they are.
- The per-feature status routes `nograph_server.py:3475` `/hosts`, `:3476` `/providers` (status part), `:3488–3490` `social-connections` / `social-credentials` and `:3503` `/notion-connect` are replaced by `/api/universal/integrations` and its `connect`, `disconnect` and `add-account` actions. The sign-in finish routes (OAuth callbacks) stay as the D-075 owner's routes.
- `host_brokers.py:635` `_CONNECTORS_NOT_BUILT`: each entry becomes a manifest row with health `Coming soon`, shown inert (standing founder rule 2026-11-18), never a hidden list.
- `social_connections.py:16` `NETWORKS` and the `verified[0]` rule (`:48`) become manifest rows plus D-075's multi-account rows.
- `agent-commands.json` (the baked catalogue, `command_registry.py:70`) stays as disposable acceleration, rebuilt from the registry.

### One owner and one file (spec §3.1)
- **Owner:** `nodelang/integrations.py`. The declarations are code, versioned with the release. The layer itself has **no data file**.
- Per-user state stays with the owners that already hold it, never copied:
  - accounts: the D-075 connections owner (`social_connections`, account-sync `connections/`, `whatsapp-link/`, `telegram-link/`, `subscriptions/manifest.json`);
  - his MCP servers: `custom_mcp` (`settings/mcp_servers.json` plus Credential Manager);
  - permission overrides per tool or program: the permissions settings file read by `hook_decision.read_permissions`;
  - model choice: `settings/router.json` (`model_router`);
  - skills and recurring workflows: `.archhub` files (`session_files`).
- It shows in these places, each reading the registry live (brief rule 31): the MCP tool list, the command palette and right-click menus, the Library, Settings (Connections, Agents › Programs, Models), the project canvas (D-074), the System graph, the website and docs integration list, the Cockpit count per type (never tokens), and one Notion documentation row.

### Budgets (measured where stated; the targets are measured on the installed app before "done")
- Measured today: a cold catalogue build takes 3–7 s (`command_registry.py:101` docstring). The installed build 81342e1 bakes 88 commands. Source holds 190 callables.
- Registry load (import plus derivation, baked): 100 ms or less at app start, with zero network and zero probes at boot (spec §3.1.4).
- MCP tools offered to a client: 128 or fewer directly; the rest sit behind `integrations.search`/`integrations.call`. The tool-list payload stays at 64 KB or less.
- Layer overhead per tool call (lookup, class, decide): 20 ms or less before the engine starts. The Approve card appears within 100 ms of an effect request (D-075 budget).
- `/api/universal/integrations` with every health row: 3 s or less in total. Each probe is bounded and cached for up to 10 s (the existing `hosts.state` `fresh_seconds`).
- Idle cost: 0 processes and 0 % CPU for any integration with no account linked and no trigger set. No polling shells.
- Adding an integration means one manifest row plus its engine. Proof: a court adds a test integration and asserts it appears as an MCP tool, a node, a command and a Settings row, with **no other file changed**.

### Security (real edges stay at the edges)
- `class` decides, through `hook_decision.decide`, never the agent. Routine reads and `write-own` in a registered workspace run with no prompt (spec §9.6, D-064).
- `send-others`, `public`, `host-write` to his models, `delete-his-data`, `spend` and `run-code` wait for the one Approve card, unless the project permission mode (D-074) or his own explicit instruction (D-064) covers them. Deny rules and the edges no mode reaches (D-074) win in every mode.
- A manifest cannot lower a class at run time, and agent output cannot renew its own permission (D-066). A foreign MCP server's `readOnlyHint` is only a hint: its tools default to effects until he marks them as reads in Settings.
- Tokens and keys never enter the registry, `.archhub` files, logs, prompts, URLs or command lines (spec §9.3). Accounts are referenced by label, and custody stays with D-051, D-063 and D-075.
- Every network or foreign-tool output is marked untrusted (`untrusted_output`), redacted (`agent_work.redact`) and never executed.
- Every effect leaves a receipt, and its result is re-read from the real target (spec §3.2).

### Risk and open items
- Moving 190 callables is a large diff. Mitigation: the strangler order in Part 2, one type at a time, each step with the "no other file changed" court and the standing regression set.
- Foreign MCP tools carry no types beyond their JSON schema. They get nodes with generic sockets until he types them.
- The items D-075 holds (X per-post cost, Google CASA, TikTok audit) show `Held: paid` or the platform's plain blocker.
- Landed on main with the core: rows for meetings (`meeting.minutes`), Telegram (D-077: `telegram.messages`, `telegram.send`, linked-account health) and `whatsapp.tell_founder` (D-078). Still open in the same train: the 21 host tools keep their `native_host_tools` decorators (the registry declares their class, op and node from `HOST_TOOLS`; deleting the decorators is step 3), and the Settings screen does not read `/api/universal/integrations` yet.

Implemented: pending the installed-app proof (Settings rows from the one route, and one capability called from two vendors' agents on the installed build).

## D-077 — Telegram connects as a linked account on this PC, beside WhatsApp

Request: F426 and the founder (2026-12-06): "تليجرام وواتساب وتيكتوك ولينكد ان" (Telegram, WhatsApp, TikTok, LinkedIn), "وكذا اكونت" (several accounts), "وكله من جوة اركهب" (all from inside ArchHub). D-075 chose TDLib for Telegram.

Prior art: Telegram Desktop -> the official client signs a new device in by a QR scanned in the phone's Telegram app, the same flow used here through TDLib; Beeper's Telegram connection -> one local connector per account, holding its own session (adopted without a Matrix server); tdl (MIT) -> the maintained Node binding of TDLib, with prebuilt-tdlib shipping the official library for win-x64.

Builder: the connections session that owns the linked-device pattern (D-075).

ETA: on main with the D-075 work. The real QR sign-in follows once TELEGRAM-API-ID exists.

Replaces: the Settings row "Talk to BABOOM from Telegram", which had no working route. A connected account's Saved Messages become his channel, as the WhatsApp group already is.

Decision: nodelang/telegram_link.py and bridges/telegram follow whatsapp_link exactly: the same interface, one pinned Node, a sealed session in account-sync telegram-link/, and sends only for his own request. The bridge uses tdl 8.1.0 with prebuilt-tdlib 0.1008071.0 (MIT, the official TDLib built for win-x64; pinned with integrity). ArchHub's own Telegram app id (api_id/api_hash) is created once by the company at my.telegram.org, never by him: held item TELEGRAM-API-ID. Until it exists, a connect starts nothing and the row says "Telegram linking waits for ArchHub's Telegram app id". Measured without it: the bridge exits in 1.6 s at a 59 MB peak, with no window.


## D-078 — Approve cards are decided from his WhatsApp channel; FOUNDER-NOW notes reach that channel at once

Request: F426 and the founder (2026-12-06), verbatim: "أنا لازم اقدر اعمل ابروفال من الواتساب" (I must be able to approve from WhatsApp); "اي حاجة محتاج أعرفها فورا" (anything I need to know, immediately).

Prior art: n8n "Send and wait for response" approval operation (Slack, Telegram, Gmail) -> a workflow posts an approval message and resumes on the reply; PagerDuty and Opsgenie acknowledge-by-reply -> an alert is decided by replying to the message that carried it, bound to that alert. Adopted: decide by replying to (or reacting on) the exact message that carried the card, bound to it. Refused: a hosted approval service or a second store; ArchHub keeps its own cards and its one decision.

Replaces: nothing removed. The cards stay with their owners (hook_decision's ask file, social, watcher) and the one decision (hook_decision.decide); the linked-device bridge (D-058..D-073) carries them. Before this, an agent's warning to him became an Approve card on his Home and never reached his phone; FOUNDER-NOW replaces that path for informational notes to his own channel. No new store: the bridge's existing link.sqlite3 gains a reactions table (his channel's check/cross reactions) and a decisions table (each decision message evaluated once), beside its outbox.

Principle: one integration on the D-076 layer. A pending card that is truly his decision (never routine agent work, F4) is posted once to his channel as a short robot note (what, who asks, the effect). His check/cross reaction or a yes/no reply quoting that note decides it through the same decide() as the app's Approve; first decision wins; the WhatsApp message id is the receipt. Accepted only from his own JIDs in his channel, newer than the note, within 30 minutes, once; never from a message the bridge sent or a quote of another message; edits never count. FOUNDER-NOW: informational text only, to his channel only (no destination argument), 6 per hour, the same text once per hour.

Budgets (targets, measured on the installed app before done): one SQLite read of the bridge's store every 3 s while WhatsApp is linked with a channel, no process and no shell; a decision applied within 6 s of the message reaching the PC; 0 cost when WhatsApp is not linked.

Builder: the WhatsApp-approve lane (wt-waapprove), landing with this record.

ETA: on main with this record (2026-12-06). The installed-app proof (one card posted to his channel and decided by him) follows the next release, on the coordinator's word.

Implemented: pending that installed-app proof.


## D-079 — The WhatsApp bridge runs Baileys 7.1.1 with the live WhatsApp Web version

Request: F426 and the founder (2026-12-07): "شغل ميتين ام الاسيستانت حالا" (turn the assistant on right now). The linked bridge stopped receiving messages at 12:51 while staying logged in.

Prior art: Baileys (MIT) -> 7.0.2 security advisories (unchecked noise certificates, retry receipts re-sending received messages as the account's own, remote crashes, sender-chosen media hosts) and 7.1.1, which serves the current WhatsApp Web version to older releases again; WhatsApp Web itself -> every client announces the current web build, and an outdated build is refused or degraded by the server.

Replaces: the Baileys 7.0.0 pin (D-064) with 7.1.1, an exact pin with integrity in the shipped lockfile. The socket also announces the current WhatsApp Web version from Baileys' own lookup, falling back to the built-in one.

Builder: the connections session that owns the linked-device bridge.

ETA: on main now; installed with the next release.

Budgets: install shrinks (p-queue and protobufjs dropped; 98 lockfile entries). The 12:51 receive stop was not cured by this change alone (no message events in 10 minutes after it); that stop stays open on its own.


## D-080 — ArchHub runs the WhatsApp and Telegram responder; any installed agent answers it

Request: F426 and the founder (2026-12-07), verbatim: "أنا عاوز دلوقتي الاسيستانت ده يبقى اوبيريتيد باي اركهب واي ايجنت موجود يسد مكانه مش لازم كلود... كوديكس جيميناي اوبن كود...الخ" (I want this assistant operated by ArchHub now, and any available agent fills its place, not necessarily Claude: Codex, Gemini, OpenCode, etc.).

Principle: the responder is one integration on the D-076 layer, owned by the app, not a vendor's chat session. Provider agnostic with capability parity.

Prior art: n8n chat-trigger workflows -> a WhatsApp or Telegram trigger node feeds an AI Agent node whose model has a fallback model; LiteLLM Router -> an ordered model list where a timeout or error moves the same request to the next model; Stripe idempotency keys -> one key per effect, so a retried request never charges twice. Adopted: trigger node, ordered agents with failover, one claim per event. Refused: a hosted bot service or a second store.

Replaces: the Claude Code responder session and its scratchpad watcher script (a Monitor polling the bridge store every 2 s from one vendor's session). It is retired once this is installed: the coordinator stops that session at the install, so only one responder runs.

Decision: nodelang/whatsapp_responder.py, node whatsapp.responder, one thread in the app server beside whatsapp_approvals (D-078):
- Events: his own messages in his channel chat (WhatsApp channel.json; Telegram Saved Messages), his robot-reaction asks, and replies to agent messages (followups, answered by whatsapp_link.answer_reply, D-072 words only).
- Trigger: each tick stats the linked stores; a store is read only when it changed. No process and no shell while idle.
- Once only (brief rule 41): each event is claimed by one INSERT into responder_events in the bridge's own link.sqlite3 (primary key), with a cursor table beside it. A claim left by a crash is taken again only by compare-and-set on its old time, at most 3 times. Proven: 12 parallel handlers give exactly 1 outbox row.
- Dispatch: the node parameter agents (default OpenCode free model, Copilot, Claude, Codex, Gemini) is tried in order through the existing connectors: ModelExecutionBroker.chat (the tools-off local-cli chat turn) or a model_router API route with no tools. An agent that fails or passes answer_budget (120 s) is stopped and the next one is asked.
- Only the service acts, through the owner functions the MCP tools wrap (whatsapp_link.send with the event as trigger, close_ask, tell_founder; telegram_link.send). An agent cannot send, so a late agent never makes a second reply. A WORKSHOP line in the answer becomes a Workshop note to the coordinator.
- Other people's text (asks) never reaches an agent that can read files on this PC (Gemini, OpenCode, Antigravity, Cursor).
- The responder brief ships as the node's instructions parameter (robot first, Egyptian Arabic, his laugh only, no personal details, work to the Workshop). No names or numbers in it.
- Broker fix found on the way: an OpenCode one-turn chat runs with automatic compaction off; on small-context models it re-prompted itself in a loop until the 64 KB cap (165 s, no answer). Its chat model follows the session stand-in rule (free Zen models or his Copilot subscription, never a paid key).

Builder: the responder-service lane (wt-waservice).

ETA: on main with this record (2026-12-07); installed with the next release.

Budgets, measured on this PC (2026-12-07, temp state root, real agents, test chat ids, simulated bridge, no real send):
- Idle: 0.24 ms per tick (1000 ticks over two unchanged stores), 0 process probes.
- OpenCode (opencode/big-pickle) answered his channel message end to end in 30.8 s.
- Failover: OpenCode's process tree was killed 4 s into its turn; Copilot answered, 14.9 s from the event. One reply.
- An ask (another person's message): OpenCode skipped, Copilot answered in its chat and the ask closed.
- Not available on this PC: Codex CLI is not signed in (401), and Google refuses Gemini CLI (IneligibleTierError). Both are skipped and the next agent answers.

Implemented: pending the installed-app proof (one channel message answered by a non-Claude agent on the installed build).


## D-081 — WhatsApp delete-for-everyone for an agent message in his own channel

Request: F426 and the founder (2026-12-09), verbatim: "امسحه" (delete it), about a duplicate bot message in his own channel group.

Prior art: Baileys (MIT) -> sock.sendMessage(jid, { delete: key }) sends WhatsApp's revoke protocol message for one's own message; WhatsApp Desktop -> "Delete for everyone" on one's own message, honoured by the server only inside its time window.

Replaces: nothing exists (the linked device had no revoke verb). No new store: whatsapp_link.delete reads the existing link.sqlite3 read-only and queues one row in its existing outbox (kind 'delete', trigger 'revoke:<id>'); one sendMessage call stays in the bridge.

Decision: whatsapp.delete(chat_id, message_id), class write-own (routine, no Approve card), registered on the D-076 layer like whatsapp.react, so every vendor's agent gets it. Only a text this bridge itself sent (its outbox) and held as from_me in his channel chat; never his own words, another chat or a message the store does not hold. The bridge checks it again against its own outbox and the channel setting read per row. state 'revoke_sent' only when WhatsApp returns the revoke id; anything else comes back as failed or refused.

Builder: the WhatsApp revoke builder lane (wt-wa-revoke).

ETA: on main with this record (2026-12-09); installed with the next release.

Budgets: one extra outbox row per delete; no new process, poll or store.

Implemented: pending the installed-app proof (the relay session revokes the duplicate on the installed build).


## D-082 — WhatsApp chats are chosen any time in Settings, the same value as a node parameter

Request: F426 (the WhatsApp linked device) and the founder (2026-12-09, WhatsApp), verbatim: "ايه الصعب في اني اختار شاتات واضيف شاتات في اي وقت؟" (what is hard about choosing chats and adding chats any time?), "كل حاجة تبقى كوديد؟" (does everything have to be hard-coded?) and "ممكن اختار الشاتات كلها او شات معين" (I can pick all chats or one chat).

Prior art: WhatsApp Desktop -> Settings > Chats lists every chat with search and per-chat choices that apply at once; Slack -> channel sidebar with "All channels" or the ticked ones, read again on every event; Beeper -> per-network chat picker over one local store.

Replaces: agents hand-writing whatsapp/allow.json, and whatsapp_link.keep_only with zero callers. No new store: the existing allow.json (owner whatsapp_link) and the existing link.sqlite3 are read; nothing is added.

Decision: Settings > Connections > WhatsApp shows "All chats" (no file) or the ticked chats; Save calls keep_only; the whatsapp.keep_chats node writes the same file. A picker save of none = no chat; unreadable or malformed = no chat (fail closed); a file from before the picker ({"chats": []}) still means every chat. Every linked number's bridge reads the first number's file at each store, ask and backfill. His ArchHub channel is always kept. Left-out chats leave every store with their media and stay choosable by name.

Builder: the WhatsApp chat picker lane (wt-wa-chatpicker).

ETA: on main with this record (2026-12-09); installed with the next release.

Budgets: one small file read per stored message in the bridge; chat list bounded to 300 rows (search narrows); no new process, poll or store.

Implemented: pending the installed-app proof (Settings > Connections > WhatsApp on the installed build, choice read back by the bridge).


## D-083 — An older-format WhatsApp card the bridge refuses ends Failed, and its asker is told

Request: F426 (the WhatsApp linked device) and the founder rule relayed by the coordinator (2026-12-10, train 1): never drop a message.

Prior art: WhatsApp -> an undelivered message keeps a "not sent" mark in place with a retry; Slack -> a failed message stays in the channel as "Not delivered" with Retry; Gmail -> a bounce comes back to the sender as a delivery-failure notice.

Replaces: the silent end of a "card:" row refused at dispatch since f57cfb4e ("refused / not asked for by the user", its card left Dispatching, nobody told). No new store: whatsapp_link reads the existing link.sqlite3 outbox and marks a row told in a new column of that same table; the notice goes to the existing Workshop room.

Decision: the bridge fails such a row with "This approval was made in the old format; approve again" and sends nothing; whatsapp_link.settle_legacy_cards (run by whatsapp_approvals.tick) sets its Approve card Failed with that reason and tells the asking agent once in the Workshop room to ask again for a new card.

Builder: the train 1 release-blocker lane (wt-t1h-merge).

ETA: on t1h-merge with this record (2026-12-10); installed with the train 1 release.

Budgets: one indexed read of the outbox per approvals tick; no new process, poll or store.

Implemented: pending the installed-app proof (an older-format row on the installed build ends Failed on its card, with the Workshop notice).


## D-085 — Only the running app decides an approval; no agent approves on his behalf

Number: D-085 rev 2 (D-083 is taken above; D-084 is held for the revoke-class record). Rev 2 replaces the rev 1 DPAPI seal file after the Codex review of 3399e455 (REJECT, 8 findings).

Request: the founder's rule, verbatim in the builder standard (brf-std-001) and his rules: "no agent approves on his behalf". Trigger: Codex security review P1 (train 1): the served shell_run tool runs admitted Python as his user, and that Python could import hook_decision and call ask_apply(id, digest, "approve") with the default decider "founder", or rewrite the approvals file directly.

Prior art: 1Password and Bitwarden -> an unlock or approval is decided only inside the trusted app process, never by a caller's claim; Windows UAC -> the consent prompt runs on the secure desktop, where same-session programs cannot click it; Windows Hello -> user presence proved by the OS before a sensitive action.

Replaces: the default decider "founder" in ask_apply and group_apply (every caller now names who decided: "founder" for the Studio Approve route, "founder (WhatsApp)" for his WhatsApp reply, "drafts never ask" and "routine work never asks" for the two automatic releases; a missing decider refuses), and trust in the approval file (a row's status alone no longer releases anything).

Decision:
(a) Decision capability: a random token issued once per process to the running Studio server when NoGraphServer starts, and held only inside closures (hook_decision's issuer and nograph_server's route holder), never on a module attribute; a second issue in the same process is refused. It is never written to disk, env or argv and no child process inherits it. ask_apply, group_apply, write_permissions (tool modes and their signature) and the startup tool-mode migration refuse without it; only the Studio approve route (answerApproval), the WhatsApp decision path, the Settings > Hooks route (setPermissions) and the startup migration use it. A writer or decider name grants nothing. A separate process (an agent's shell_run python) holds none. The two automatic releases run without it only for a card their own rule releases at that moment.
Where code runs: no agent-written or third-party code executes inside the server process today. Canvas Python code nodes run in their own interpreter (host_exec `python -I -B -c`), daily-work jobs in their own worker, his MCP servers as their own processes, host scripts inside the host program. In-process only: the expression node (a whitelist arithmetic evaluator, no exec) and the agent loop's tool-call parser (parse only). Skills he installs are documents (data).
(b) Rev 2 (after the Codex security review of 3399e455 rejected rev 1): the running server is the broker. A permit his Approve opens lives ONLY in the server's memory; the file row is a display record that opens nothing. An agent's hook asks the server to take its permit over a named pipe, and only for a HELD call; plain allow and refuse stay inside the hook, so a closed app never blocks normal work. With no trusted server answering, a held call refuses with "open ArchHub to approve" and nothing is held. Each decision row is sealed with an HMAC keyed by 32 random bytes made in the server's memory at start (never on disk, never DPAPI), over id, input digest, asker, held call, decided record, status and time; an approved status needs an approved decision. The server's own readers (waiting runs, Canvas releases) re-check it, so a sealed denial set to approved, a used permit set open again, or a restored expiry opens nothing. The two automatic releases re-check their rule on the locked row and recompute the row's input digest from the call it recorded; a row whose held call was swapped opens nothing. The digest of a held call includes the folder it runs in, so a held call moved to another folder is not the same call; the row keeps only non-content facts to recompute it (no copy of the call, no secret at rest twice). A decision counts only in the process that holds the broker pipe OF THAT STORE'S STATE FOLDER (a broker serving another folder grants nothing for the real store): the capability alone is not enough, so a process that issued itself a token while ArchHub runs decides nothing, and the social, watcher and host-skill owners refuse it too. A BABOOM card is reached by no route an agent can call.
The pipe: the server creates its first instance with FILE_FLAG_FIRST_PIPE_INSTANCE and all its instances (the fixed maximum) at start, then drops the create-instance right from the pipe's DACL, so no other process can add an instance while ArchHub runs. If another process holds the name before ArchHub starts, ArchHub's broker fails to start: held calls refuse with "open ArchHub to approve" (a visible denial of service), and the squatter must still pass the server checks below to answer. DACL: his own SID only; clients ask for read/write data rights only; local clients only. Every connection step has a deadline (overlapped I/O, then the instance is reset), so idle clients never block his decisions; a broker that cannot open at start is retried with backoff and Home shows "Approvals are paused" until it opens.
The one post-update Home notice takes other owners' lines through NOTICE_SECTIONS (B13 "N WhatsApp numbers kept as yours"; B3's line when it lands), never a second notice.
Standing court: 02.TESTS/tests_replica/test_approval_end_to_end.py runs a real server process, the real hook client and the Studio route with session/CSRF (and the WhatsApp path with a test-signed row): the identical retry runs once, a second is held again. It runs after every change to this record's code. Before trusting any answer the hook checks the pipe server's process: his own SID; the image is the base interpreter's pythonw.exe; its parent is this app's venv pythonw.exe launcher, still alive and older than the server. Measured over 60 held-call round trips in each of two runs: p50 0.67/0.68 ms, p95 0.80/0.90 ms, max 0.96/1.49 ms; normal calls pay nothing.
A restart forgets open permits: at every start the server quarantines approved-but-unused rows it did not seal into ONE Home notice ("N earlier approvals need a fresh yes", an unseen notice is extended, not repeated) listing them; nothing is replayed and no card is made. Each waiting agent gets one plain refusal telling it to ask again; its next ask is its normal single card, deduplicated by asker and input, at most 20 waiting per asker (checked under the store's insert lock); the notice lists at most the newest 100 and counts them all.
(c) Defence in depth only, bypassable: agent shell or python whose text reaches for the approval internals (ask_apply, group_apply, _ask_path, write_permissions, the approvals file, an import of hook_decision) is refused before it runs.

Standing rule for every classifier input, now and later: classifier inputs that come from outside ArchHub's own code (tool descriptions, MCP annotations such as readOnlyHint, server claims, call-supplied metadata) may only ESCALATE a verdict, never relax it. A read-only claim from a tool or server never turns an ask into an allow; only ArchHub's own classification and his own Settings may lower a verdict.

In one line, for him: an agent can't approve by accident or through ArchHub's tools; only a deliberately forged broker running as your Windows user could.

What each check stops, and what it does not:
- The capability plus holding the pipe stops a separate process that imports hook_decision, any caller naming a decider or writer string, and a process that issues itself a token while ArchHub runs. A same-user process can still run effects itself (it has his user's rights anyway), but it records no decision the server accepts and opens no permit any agent's hook can take.
- The in-memory permit and seal stop hand edits of the approvals file (forged approval, reopened permit, flipped denial, restored expiry). They do not stop code running inside the server process: in CPython it can reach the closures (gc.get_referrers, frames, __closure__) or call the routes; this is why agent-written code never runs in the server process.
- The pipe checks stop another user's process, a non-Python impostor, and a fake broker started with python.exe or any interpreter other than the app's launcher. While ArchHub is not running, a same-user process can squat the pipe name; the image and parent checks are what refuse it then.
- RESIDUAL (the open architecture question, escalated): the checks authenticate an interpreter and its ancestry, not ArchHub's code. A forged broker that runs the real venv pythonw.exe with foreign code passes them, and so does one whose parent is spoofed with PROC_THREAD_ATTRIBUTE_PARENT_PROCESS (UpdateProcThreadAttribute) once it can open the real launcher with PROCESS_CREATE_PROCESS. Such a broker, started while ArchHub is closed, could answer "taken" to a held call. This cannot be closed inside one Windows user; he chose to accept it rather than add friction to every approval (see Final below). A debugger attached to the server, and his own admin action, are outside this boundary too.
- WhatsApp: the server reads reaction rows from link.sqlite3 and verify_bridge_event FAILS CLOSED: a row without the spawned bridge's valid signature decides nothing. Until the WhatsApp builder (B13) makes the bridge sign rows with a per-spawn secret given over its stdin, WhatsApp decisions are refused; B10 and B13 land together.

Residual risk, named plainly: everything above is a same-user boundary only as far as stated; Windows gives one user's processes no isolation from each other. Skills and mods he installs himself may run in-process in future with the in-process risk above.

Final: option C (REQ-41aed2d0d4, his WhatsApp reply, 12:52 PC time). Asked whether to add a separate service account plus Windows Hello on every approval (option B), he answered: "لا طبعا مش عاوز هبل" ("no, of course not; I don't want nonsense"). Principle: no extra per-approval friction. Option B is not planned; the residual above stays named as the accepted limit.

Host note (B11 effect check, Revit and 3ds Max): agent code runs inside the host program, and the bridge judges what each run did (deletes, saves, syncs, closes, resets), rolling it back into his one card. It catches mistakes, not a deliberately hostile script: in-process host code can disable these guards (reflection on the Revit core, removing the Max callbacks or rebinding its guarded rt), the same residual as the in-process closure above. Max split: only the guarded Python rt path is stopped (saveMaxFile, saveNodes, resetMaxFile, loadMaxFile, fetchMaxFile, quitMax); MAXScript, rt.execute and a direct pymxs import cannot be stopped, because Max's pre-save and pre-reset notifications are notify-only, so the words check still ASKS before those paths run, and a save the bridge only saw is reported as done, never carded or re-run. Revit: Revit refuses a save inside the run's TransactionGroup; the attempt is attributed by call site and carded, and an approved save lands only on the exact model the script targeted, unchanged since the card.

Builder: train 1 builder B10 (wt-t1g-b10-approvecap).

ETA: on t1g-b10-approvecap with this record (2026-12-11); installed with the train 1 release.

Budgets: one HMAC (microseconds) per decision; one pipe round trip per held call only (p95 0.80-0.90 ms measured; the pipe's default wait when busy); one broker thread in the server; no new process, poll, file or store.

Implemented: rev 2 pending the installed-app proof (Approve on the installed Studio releases once; a shell_run python calling ask_apply is refused; a held call with the app closed says "open ArchHub to approve").

## D-089 — Host code is judged on a syntax tree: tree-sitter for C#, the stdlib parser for Python (2026-12-11, Claude B8)

Request: F344 (host safety: a host approval binds to the actual call, 37608a04), carried by coordinator e81cf, binding and approved for download (train 1, Codex B8 reviews 4 and 5): "adopt before build: stop hand-writing string/comment handling. Use real parsers." Hand-written string and comment handling mis-read C# verbatim strings, interpolation holes and comments, so a delete inside $"{...}" ran with no card while ordinary text could card.

Prior art: GitHub code navigation and Neovim -> tree-sitter grammars parse source incrementally for structure, never regular expressions; Semgrep -> rules match on a parsed syntax tree, so strings and comments are never mistaken for code; CPython's own ast module -> the Python standard way to read Python code as code.

Replaces: the regular-expression string, comment and receiver handling for C# and Python host code in hook_decision (_risky_host_write now uses _csharp_risky and _python_risky). The regular-expression rules stay only for MAXScript, which has no maintained grammar (checked 2026-12-11), and there any script whose strings, comments or brackets do not balance, or that runs code the rules cannot see (execute, fileIn, python.Execute, DOS/shell, .NET, callbacks), asks.

Dependency: tree-sitter==0.27.0 (tree_sitter-0.27.0-cp314-cp314-win_amd64.whl, SHA-256 9fd5b516aa6a499cc7bb43eb6e69694b41b8a09636c9bf201f9227391a013559, MIT) and tree-sitter-c-sharp==0.24.0 (tree_sitter_c_sharp-0.24.0-cp310-abi3-win_amd64.whl, SHA-256 f23bfec0bb3dd7b5bc1387255a0d4c955878fb24df78135597d89e63d8295ffa, MIT), both at least 14 days old when pinned. requirements.txt pins the versions; build_release.ps1 refuses a wheelhouse whose two wheels do not match those hashes (pip's hash mode is all-or-nothing for a requirements file). Court: 02.TESTS/tests_replica/test_host_code_parser_pins.py.

Budgets (measured on his PC, temp venv from the lock): the parser is imported only when host code is judged; a plain Bash decision imports no parser and decide() stays at a median p50 of 27 ms before and after. First C# parser load 17 ms; a 20-line C# script judged in p50 2.4 ms, p95 3.7 ms. Two wheels, 565 KB.

Residual risk, named plainly: a parser sees what the code says, not what it does. A destructive call on a handle taken from a collection, a parameter or a field, or one assembled across calls, is not seen; Revit and Max Python runs are covered by B11's effect check, AutoCAD, Rhino, Blender and MAXScript rely on these rules. Code that parses in none of the C# script forms, and any C# while the parser is missing, asks.

Builder: train 1 builder B8 (wt-t1g-b8-outside).

ETA: on t1g-b8-outside with this record (2026-12-11); installed with the train 1 release.

Implemented: pending the installed-app proof (the installed venv carries both pinned wheels; an AutoCAD $"{doc.CloseAndSave(p)}" asks and a plain edit runs).


## D-086 — A native fail-closed hook launcher: Codex's pre-tool entry, Claude's and Gemini's after-tool entry

Request: F20 (D-016 HOOKGUARD: one hook decision for every agent) and spec §1.6 (provider agnostic) with §9.4 (unknown fails closed). The Codex security review of B9 (train 1, 2026-12-11) found Codex runs a call whose hook crashed, timed out or printed something unusable, and asked for a launcher that does not depend on the venv; the coordinator (e81cf) set the after-tool budget at p95 100 ms or less with no pending card.

Prior art: Codex hooks (developers.openai.com/codex/hooks) -> a hook failure or unparsed output lets the call run, only a deny or exit 2 blocks; Claude Code and Gemini CLI command hooks -> any executable reading the event JSON on stdin; archhub-compiler -> a std-only Rust binary on the in-tree toolchain with a static CRT, no runtime DLL.

Replaces: Codex's pre-tool entry that ran the Python decision with no outer boundary, and the branch-only Python launcher entry (repair rewrites both to the native launcher and keeps every non-ArchHub hook); and a Python start on every Claude/Gemini after-tool call. The Python decision itself stays: the launcher runs it. New crate 03.TOOLS/tools/codex-hook-launcher with no dependencies, packaged by tools/pipeline/package_hook_launcher.py into runtime/hooks; hook_health.py owns the health record Home shows. No new store: the record and the per-session pending-ask markers are plain files under the state folder's hooks/.

Decision: codex_hook_launcher.exe --within <Codex timeout> runs hook_decision with the installed interpreter and passes only {}, an additionalContext note or a deny; anything else (interpreter missing or not startable, crash, hang past two thirds of the timeout, failed exit, unrecognised answer) is a deny naming the cause and the fix (Settings > Agents > Codex > Review channel repair) and a Home notice. With --after <vendor> it answers {} at once unless the session has a pending card.

Builder: B9 (wt-t1g-b9-vendorhold).

ETA: on t1g-b9-vendorhold with this record (2026-12-11); installed with the train 1 release.

Budgets: measured on this PC, 50 after-tool calls with no pending card: p50 27 ms, p95 40 ms, max 44 ms (the Python entry it replaces: p50 374 ms, p95 494 ms, max 671 ms). OpenCode's decision path: p95 3.13 s against its 30 s timeout. The exe is 451,072 bytes.

Implemented: partial; the release build packaging (build_release.ps1, ArchHub.iss) is not yet run, and the installed-app proof (a Codex call denied with the notice on the installed build) is pending.


## D-087 — The release gate runs each test suite in its own offline, lock-bound venv, judged only by the pinned gate

Request: F7 (a build is installed only after the full gate) and F106 (tests that actually test the application), applied by the coordinator decision (train 1, 2026-12-11): the gate's host re-run failed 120 cloud test ids on ImportError (email-validator) because 13.COCKPIT-CLOUD/cloud_backend tests ran in the installed desktop venv, which rightly carries no server packages (build_release.ps1 refuses them). Extended by the design owner (2026-12-11): every new desktop dependency (tree-sitter, B8 b79a8b43) failed the same way, because the desktop suite ran in the installed venv, which has the previous build's packages.

Prior art: tox -> one virtualenv per test environment, each from its own requirements; nox -> one session per suite with its own interpreter and installs; pip-tools / uv pip compile --generate-hashes with pip install --no-index --require-hashes -> offline, hash-checked installs.

Replaces: the single-interpreter host re-run in integrity_gate.rerun, which ran every test in the installed app's venv; and build.ps1's judge selection (the last tag's gate, else the release's own copy, plus a `def vendor_holds` bootstrap). Same file set and exit rule (0, or 5 = no tests); files whose real location (junctions resolved, case folded) is inside <repo>/13.COCKPIT-CLOUD/cloud_backend run with the cloud venv, every other file with the desktop venv. No test runs in the installed venv. New pinned file: cloud_backend/requirements-gate.txt (generated from requirements.txt with hashes). The desktop suite has no second lock: its lock is 11.ARCHHUB-APP/requirements.txt, and its wheelhouse is made with the installer's own pip download recipe. Venvs and wheelhouses live outside the repo at the fixed %LOCALAPPDATA%/ArchHub-gate/{desktop,cloud} (no environment override).

Decision: integrity_gate.suites() splits the named test files by subtree containment into separate desktop and cloud suite records; gate_test_env.py is the explicit prep step outside the gate (wheelhouse, and the cloud lock: network; venv: offline, --no-index --require-hashes, the desktop install set taken from wheelhouse.sha256), and writes manifest.json with the sha256 of every venv file and of the lock it was built from. Before any test runs, the gate refuses (exit 2, no fallback) unless, for each suite with tests: the launcher exists; the manifest names the sha256 of the judged revision's lock (for cloud, that lock must also hash to CLOUD_LOCK_SHA256, a constant in the reviewed gate); every venv file still matches the manifest; no suite runs in the installed interpreter running the gate; and the two suites do not share an interpreter. A release that adds a desktop dependency therefore needs its desktop venv rebuilt from that release's requirements.txt; a changed cloud lock also needs a reviewed gate carrying its hash.

Judge (build.ps1): the judge is ONLY the release's committed integrity_gate.py whose bytes hash to the one reviewed sha256 pin in build.ps1. There is no tag fallback and no working-tree or copied file. Before npm runs anything, build.ps1 reads the gate's bytes from the release commit id (never a ref) with replace objects off and refuses (exit 6) on any mismatch; it fixes the comparison base as a commit id there too. The queued judge runs `python -I -B -c <loader>` from an empty folder: the loader reads the same commit's bytes into memory with `git --no-replace-objects`, re-checks the pin and executes those same bytes, so no file, import path (cwd, PYTHONPATH, sitecustomize), tag or replace ref can swap the judge.

Pin-bump procedure (with "pinned gate only", every gate change needs it):
1. The gate's change owner bumps the pin in build.ps1 in the same patch as the gate change (the new pin is the sha256 of the committed integrity_gate.py).
2. Two reviews before merge: a Codex security review of the gate diff plus the build.ps1 pin, and the second-vendor reader (local qwen3:8b).
3. The old pin and its review record are archived in this record's pin history below, never deleted.
4. The release refuses (exit 6) until the bump is merged.

Pin history:
- 53422cfd880bd0461dcc73fd9697553ce6adf80c730397f7d5913b4a42b18293: integrity_gate.py; every gate pytest run gets only the GATE_ENV allowlist (no PYTHON*, PYTEST_* or other inherited variable) and runs python -E; reviews pending.
- 6fdd299b64c4c35c883f0c86144593f0d18f96ccd5e7b0d025f6106203af5653: integrity_gate.py at 9429baad3 (plugin autoload off, GATE_PLUGINS empty); Codex short pass found the copied environment kept PYTEST_PLUGINS and PYTEST_ADDOPTS, which load plugins outside GATE_PLUGINS; superseded by the pin above.
- 9e6d94d93d73be83714c6cf17d5dec68be21e25a65045ac89ef8cee5effec825: integrity_gate.py at 45b0aed2 (both suite venvs); Codex pin review #1 found an auto-loading plugin from the judged lock could rewrite results, the judged-dir cwd, and exit 5 = pass; superseded by the pin above.
- d947f1f1064c86674edebd48121c1146717dca689502b6d13dddcb0137bbee6d: integrity_gate.py at 446a6db7 (cloud venv only); Codex approved the gate source (findings 1-4 addressed) and rejected the build.ps1 judge patch, then superseded by the desktop-venv extension; never applied.

Trust (plain words): this gate trusts the revision it judges; it is not a defence against a hostile revision. What a hostile revision can still do: (1) its lock can install a package whose .pth file runs code when the suite's Python starts (pytest plugin autoload is off and plugins load only by name from GATE_PLUGINS, but .pth files still run); (2) pytest runs in the judged tree (cwd 11.ARCHHUB-APP), so its conftest.py and pytest configuration run and can change results; (3) exit 5 (a changed file holds no tests) counts as a pass, so a test file emptied of tests passes. Isolating a hostile revision is a next-update task. The gate trusts the environment it is started from (PATH, the node_modules and browser locations); it judges the release, not the machine.

Residual risk (stated, not solved): a process running as the same Windows user can rebuild both the venv and its manifest from the pinned lock, or change the base interpreter the venv launcher runs (outside the venv, not hashed). The manifest proves the venv matches the reviewed lock at gate time; it is not protection against a hostile same-user process. Network is not denied to the tests themselves.

Builder: train 1 lane B18 (wt-t1g-b18-gatecloud).

ETA: on the B18 branch with this record (2026-12-11); in force at the train 1 release gate once landed.

Budgets: one extra pytest process per gate run when a cloud test changed; per release, one offline desktop venv build from the installer's wheelhouse recipe; cloud wheelhouse 38 wheels; no network at gate time.

Implemented: pending the build.ps1 judge patch (not applied) and the release gate run on the build machine with both venvs prepared.


## D-090 — A colleague's WhatsApp attachment is kept as a descriptor and fetched on demand by an agent (LOCK 5)

Request: F426 (the D-073 request this extends: "لازم اركهب يخلي الايجنتس بتاعتي تقدر تشوف وتعمل كل حاجة") and REQ-3aac64d40b, the founder (2026-12-15) relayed by the coordinator: "ابعت لابن المتناكة ده وشوفوا طريقة المشاكل دي متحصلش تاني" (send this to that one and find a way these problems never happen again). The failure: a colleague's `revit_probe.txt` arrived with its download key stripped, so an agent asked the founder and the colleague to send it again.

Principle: an agent can read what his colleagues send without a chore for him. Nothing from other people is fetched until an agent asks for that one item.

Prior art: Baileys downloadMediaMessage (MIT) -> the media descriptor (url, directPath, mediaKey, fileSha256) is all a later download needs, no live socket; Matrix and Signal clients -> attachments are listed first and fetched on demand; the app's own D-071 and D-073 -> the same host allowlist, no redirect, MAC check and size cap (voice.mjs).

Replaces: the "[document] name" placeholder that carried no way to get the file (the link-preview title and description were dropped too).

Decision:
- bridges/whatsapp/link.mjs keeps one `media_items` row per document, image, video or voice note in a chat he kept (descriptor only, nothing fetched), and one `:preview` row with the thumbnail of a shared link. A link's title and description ride with its text as "[preview] ...".
- bridges/whatsapp/download.mjs opens no WhatsApp connection (never a second session on the live account). It fetches one item through voice.mjs, checks the decrypted bytes against the sender's SHA-256, and writes `<link folder>/downloads/<message id>/<safe name>`; the name can never leave that folder. 64 MB cap, 120 s budget.
- Agent tool `whatsapp_download_media(message_id)` (integrations.py, class read/write-own, marked untrusted) runs it through whatsapp_link.download_media. The file is another person's content: read as data, never run; the responder's untrusted-file rule applies to its path.
- The media key is a decryption key for a file on WhatsApp's own CDN. It sits as base64 in the same profile-private link.sqlite3 as the messages. shortcut: not sealed; seal it if that file is ever synced or exported.

Builder: session dc5bc991 (WhatsApp lane), Workshop task d36451e7.

ETA: on main with this record (2026-12-15); installed with the next release.

Budgets (measured on this PC, 2026-12-15, offline fixture): helper test 5 of 5 passing in 0.41 s; a document of 20 bytes decrypts, verifies and saves in 104 ms. Download of a real colleague file: pending the installed-app proof (Al-Amir's revit_probe.txt, message 3EB07DDEBEAFBAA6994130, is older than the descriptor table, so it cannot be fetched until WhatsApp sends it again or history re-delivers it).

Implemented: pending the installed-app proof.

## D-091 — Darwish: a free, local-ears voice colleague in any web meeting, as the meeting.join node (2026-12-16, Claude)

Request (verbatim): "انا عاوزه يدخل كسم اي ميتنج زوم بقى ميتنجز جوجل جن ازرق كل حاجة" (any meeting: Zoom, Google Meet, Teams, anything); "وكل ده المفروض يبقى بيحصل من خلال اركهب" (all through ArchHub); "أكيد مش كل ما نسطب اركهب على جهاز هننزل معاه لينكس" (no Linux/Docker); "يرد عليا كأنه إنسان بصوت واحد ثابت وشخصية مرحة" (one fixed voice, fun personality); "أنا عاوزه منطقي بيسمع ويرد كأني بكلم انسان" (hears and answers like a person); last verdict on the prototype: "ده خربان خالص لا بيرد ولا بيسمع عدل".

Prior art: Recall.ai and Vexa (a headless browser bot per meeting, audio tapped from the page; Vexa is open source but needs Docker/Linux); joinly (MIT; browser bot + MCP; failed to join here, "Failed to perform 'join'"); Pipecat and LiveKit Agents (the turn-taking recipe adopted here: VAD turn end, streaming LLM, sentence-by-sentence TTS, interruption); Notion AI Meeting Notes (listens only, never speaks). Real-time speech-to-speech APIs were probed and are not free on this account: OpenAI Realtime (insufficient_quota), Gemini Live (the keyring Google project: "Your prepayment credits are depleted").

Replaces: the prototype in another session's scratchpad (darwish_bot.py: fixed 3 s chunks, whisper small silently on the CPU, a 10-20 s CLI answer per turn, one voice socket per sentence), which produced the founder's verdict above. Its join method (hidden Edge via Playwright, getUserMedia and RTCPeerConnection hooks, the Teams /_#/meet/ rewrite, the animated sprite) is kept and extended.

Decision: meeting_voice.py, run by the nodes daily.meeting_join (link, name, brain, voice, greeting, end_of_turn_ms) and daily.meeting_leave, and the agent tools meeting.join / meeting.leave for every vendor.
- Ears: remote audio 48 kHz -> FIR low-pass -> 16 kHz; Silero VAD kept stateful (faster-whisper's call resets it and flickered: 27% vs 45% of a spoken clip); turn ends after 500 ms; language picked between Arabic and English only, leaning to the talk's language on short clips; faster-whisper large-v3-turbo on the GPU (small on a CPU-only PC); whisper's known inventions dropped.
- Brain: ArchHub's one router (model_router.route_chat), streamed, default openrouter nvidia/nemotron-3.5-super-vl:free with free fallbacks; persona: a witty Egyptian colleague who says plainly he is an AI when asked; 1:1 answers every turn, a group only when named (fuzzy) or answered back within 10 s.
- Voice: one fixed voice (Edge neural ar-EG-Shakir) in its own process over kept-open sockets, two clauses in flight, clauses played in order; a cached thinking sound at once; he stops when talked over (5 of 12 VAD chunks); a fragment split by a breath merges into one turn.
- Runtime: pinned and hash-locked ('meeting', 'meeting-gpu' only with an NVIDIA driver, models by revision + SHA-256), fetched on first Run; no install step for the user, no Linux, no key to paste.
- One Darwish at a time; Leave clicks Leave in the meeting; the meeting record (what he heard and said, with delays) is the node's output.

Budgets, measured on this PC in a live two-bot Jitsi meeting (rig rounds 12-14, 2026-12-16): turn end -> thinking sound 1.07-1.85 s; -> first words 2.3-3.3 s typical (6.2 s once, a slow free model); speech-to-text 0.4-0.9 s per turn on the GPU (CPU: 6 s small, 21 s turbo: unusable, so GPU-first); first LLM token 0.7-1.0 s after the text; a first clause synthesized in 0.32-0.64 s (a fresh socket per sentence was 2.2-2.9 s; one socket back to back ~2 s, the service paces it). GPU memory: turbo float16 about 1.6 GB.

Residual risk: meeting speech goes to a free OpenRouter model (redaction per router.json); free routes can stall or rate-limit (fallbacks, and he says he lost the thread); Edge read-aloud is an unofficial endpoint (edge-tts) that Microsoft can change; Meet and Zoom joins follow their current web pages (proved: Jitsi here; Teams by the prototype); Meet/Zoom hosts may block anonymous guests.

Builder: Claude Code (Darwish lane), branch darwish-meeting.

ETA: on the darwish-meeting branch with this record (2026-12-16); in force with the next release; done when Darwish holds a conversation in the founder's own meeting on the installed app (meeting record attached).

Implemented: partial; nodes, tools, runtime pins and tests on this branch; the release and the proof in the founder's own meeting on the installed app are pending.

## D-092 — VOICEFIX reuses the linked-message owner and serializes hearing

Request: F426 (existing WhatsApp capability), extended by the founder's VOICEFIX task: "Every incoming message the responder answers is stored in link.sqlite3 first." "If transcription still fails after retry, it sends nothing to the contact and posts one line to the founder channel naming the cause."

Prior art: SQLite -> atomic transactions serialize bridge and responder hearing in the existing database; whisper.cpp -> bounded local CLI transcription with explicit CPU threads, reused from the installed runtime.

Replaces: delayed initial voice persistence and the responder's missing-target fallback context; concurrent bridge/on-demand hearing is replaced by one bounded slot in the existing link.sqlite3. No new store, runtime, channel or dependency.

Decision: store the incoming voice placeholder before asynchronous hearing; enrich that same signed row on success. Reuse download_media and whisper-cli for on-demand recovery with one memory-failure retry. Keep transient hearing leases in the existing owner's database. Recover absent targets from the ask reaction's history anchor and refuse composition until the incoming row exists. On hearing failure, suppress the contact reply and emit a sanitized founder notice.

Builder: Codex VOICEFIX, fix/voice-always-heard.
ETA: source commit 2026-12-21 16:55 Asia/Dubai; installation explicitly outside this task.
Implemented: source and synthetic verification complete; not installed (founder instruction).
Proof: focused synthetic owner checks 122 passed in 121.30 s; bridge/download/backfill checks 11 passed in 0.589 s. After compiler-directed reuse of existing timing owners, 12 focused Python checks passed with 110 deselected in 75.55 s. Independent read-only review found no remaining blocking findings. No installed-app claim.
Budgets: hearing-slot acquisition and conversion/whisper each use the existing media owner 600 s budget; conversion and whisper including memory retry share that deadline; initial download retains its existing 130 s subprocess cap within that deadline. CPU threads 2, then 1 on memory retry; no GPU allocation. These are configured bounds, not live-message or installed-scale measurements.

## D-093 — BABOOM is ArchHub's own agent loop; the packaged Goose runtime is removed (2026-12-21, Claude)

Request: F20 (BABOOM a strong agent like Hermes or Claude, or stronger), restated by the founder, verbatim: "عاوز بابوم ده يبقى افشخ ايجنت في الدنيا" (I want BABOOM to be the best agent in the world; REQ-b96e304c9e, 2026-12-18). Design page "BABOOM One Core" (artifact 9532673a), options A (Goose fitted with our router), B (our own loop becomes BABOOM), C (keep both). Founder's choice, 2026-12-21: "B: our own loop".

Prior art: Hermes Agent (Nous) -> own loop, any OpenAI-compatible model, drives Claude Code / Codex / OpenCode as workers; OpenClaw -> one gateway and one session store for every channel; LiteLLM proxy -> one router before many providers.

Replaces: the Book ch.5 line "built from the Goose source and fitted" (R59) and STEP0-GOOSE.md. Measured before the choice (installed build 20261218-1132-3deccf4): BABOOM's Goose brain took only free OpenRouter or local Ollama routes and called OpenRouter itself with its own key (a second router); it was offered only the Workshop and canvas tools; any other model fell to a text-only answer; meanwhile native_agentic_loop.py, behind the agent.universal canvas node, already ran every ArchHub tool on every router route. Two loops, two model resolvers.

Decision:
- BABOOM's brain is native_agentic_loop (model_router.route_chat, every archhub-agent tool, the one Approve card, stop-everything, the agent token budget). Every BABOOM surface (composer, companion, Workshop @BABOOM, the canvas node, skills) runs it through baboom_nograph.ask.
- Routing has one owner, model_router: resolve(agent, task_type=None, budget=None) -> [route, ...], best first; callers pass list[0] with fallback_routes=list[1:], so an empty answer or an expired sign-in falls through inside the router. The composer and BABOOM use the same resolver. Ratings per (model, task type) from the Codeforces lane may reorder the list later without changing callers (agreed in the Workshop, 2026-12-21).
- The packaged Goose runtime (goose_adapter, goose_runtime, the pinned goose.exe build, its patches and release steps) is removed. Goose stays available as one of the user's installed agents over ACP, like Claude Code or Codex.

Stores: no new store. At start BABOOM opens the session files the retired Goose engine left on disk, only to remove old ArchHub credentials from them; the sessions stay and nothing else reads them.

Budgets: to be measured on the installed app before release: one BABOOM canvas tool turn end to end on a free route, Codex and Sonnet; memory with no goose.exe process.

Residual risk: local-cli routes do not carry tool calls (BABOOM answers text only on them, and says so); free routes can return nothing (falls through to the next route).

Builder: Claude Code (BABOOM owner lane), branch baboom-core-b.

ETA: 2026-12-21 14:00 Asia/Dubai for source landing; release and installed-budget verification remain with 717.

Implemented: no; this record comes first, then the code on branch baboom-core-b.

## D-103 — Signed in-place fixes: only our own release workflow can get code into an installed app (2026-12-23, Codex; reviewed and corrected by Claude)

Request: F415 (updates must work) and the founder's 2026-12-23 order: small fixes reach installed apps, his and everyone's, without a full release; users accept only signed fixes and stay safe.

Prior art: Sigstore / GitHub artifact attestations (https://docs.github.com/en/actions/concepts/security/artifact-attestations) -> short-lived workflow identity instead of a stored signing key; TUF (https://theupdateframework.github.io/specification/latest/index.html) -> expiry, monotonic numbers, signed withdrawals, exact file binding (not its full role protocol); Shorebird (https://docs.shorebird.dev/code-push/rollback/) -> patches bound to one exact release, undone when a start fails; Sparkle (https://sparkle-project.org/documentation/) -> a pinned identity inside the app, full update as the fallback.

Replaces: nothing exists; quiet_update and ApplicationUpdate stay the one updater and GitHub Latest the one feed.

Implementation: the exact UTF-8 manifest bytes are signed, including product, build IDs,
number, complete before/after inventory, creation, expiry and withdrawals. hotfix.sig is
the public Sigstore bundle; its certificate must match the installed identity policy.
Signature and payload bytes are checked before any
selection, at every start and new window load. Python and existing windows keep verified
immutable buffers; HTTP never reopens unchecked code paths. Core verifier,
trust, updater, bootstrap and known security owners are not patchable.

The selection and monotonic ledger are DPAPI-protected and anchored by a digest in
Windows Credential Manager, with no plaintext fallback or hotfix environment override.
Changed or missing state fails closed to previous valid signed code or installed code.
There is one ledger per installed build, because a package names its exact build: a lost or
damaged ledger stops fixes for that build only, and the next full release starts clean.
The vault holds the old and the new digest while a ledger is written, so a power cut leaves
one valid selection, and the next check finishes an unfinished swap with the same package.
Offline undo retains the observed high-water mark and refuses known signed withdrawals.
No offline client can learn a withdrawal it has not received. Expiry and the clock decide
whether an offer may be taken, never whether an installed fix keeps working: dropping a fix
on a date would put the fault it repaired back on the user's PC.
"Ask me first" also covers fixes: the check only reports one; Install fix downloads and
selects it. Failed-start recovery runs on the base Python, without vault or verifier: it
names the fix that did not start, and the next start loads the previous code and records it.

Enrollment is automatic in the full release: the workflow signs with its ambient GitHub
OIDC identity and an ephemeral Sigstore signing key, retaining only the public bundle.
The builder only seals/verifies that bundle; it never reads a private key. No real private
key was created or accessed during this run, and no repository signing secret is needed.
There is no runtime identity/environment override. Optional Ed25519 public pins remain
empty in production; isolated tests inject throwaway public keys without persisting keys.
The pinned public root data in hotfix-trust.json comes unchanged from sigstore-python
v4.6.0, commit c2e3f93e0cbc27afdc2a52ed002e16a164c03c48 (Apache-2.0), path
sigstore/_store/https%3A%2F%2Ftuf-repo-cdn.sigstore.dev/trusted_root.json.
Its installed SHA-256 is 6494e21ea73fa7ee769f85f57d5a3e6a08725eae1e38c755fc3517c9e6bc0b66.
This pins local trust data against replacement; it is not substituted for bundle signatures.
Trust-root rotation requires a full release. Verification uses checked root bytes, never
the local Sigstore/TUF cache or online root refresh. Missing verifier dependencies refuse
hotfixes without downloading anything or stopping the application.

Boundary: a program already running as the user can replace any user-owned file,
including this Python verifier/public pin, call internal Python, change the clock or
use/delete the user's OS credentials. This is not an OS sandbox or protection from
same-user execution, a malicious authorized signer, or a compromised full installer.
Signed ordinary Python remains trusted application code; path restrictions are not
a proof of its semantics. Initial/full-release distribution retains its existing trust.
Proved 2026-12-23 with sigstore 4.6.0 and cryptography 50.0.2 in a separate environment, offline and
with these roots: a genuine public bundle of another repository's workflow is refused by this policy,
accepted when the policy names that workflow, and refused again when the workflow, branch, repository,
owner, revision, artifact or signature is changed. Not proved until one real run: signing by our own
workflow, the packaged runtime and the visible window. Package admission tests use throwaway in-memory keys.

Builder: Codex (first version), Claude (independent review, corrections and tests), branch feat/hotfix-channel.

ETA: with the next full release, which carries the verifier and the trust roots; the first fix can follow it.

Implemented: partial; source and tests on this branch. Pending: one real signing run of release.yml, and a fix taken and undone on the installed app.
## D-104 — A late safety check never stops routine work

Request: F4 and the founder (2026-12-25): "المشكلة انه مش المفروض يعكل كسم الشغل" (the problem is that it must not stop the work).

Prior art: Kubernetes admission webhooks -> a `timeoutSeconds` limit (1 to 30, default 10) with a `failurePolicy` of Ignore (the call goes on) or Fail (rejected, the default), an explicit rejection always denying (https://kubernetes.io/docs/reference/access-authn-authz/extensible-admission-controllers/); Envoy ext_authz -> `failure_mode_allow` (default false) accepts the request when the authorization service cannot be reached, else Forbidden (https://www.envoyproxy.io/docs/envoy/latest/api-v3/extensions/filters/http/ext_authz/v3/ext_authz.proto).

Replaces: the starter's refusal of every action whose check is late. After 14 s the check answers itself and lets through only a closed list: local reads, ordinary file writes, everyday shell lines, and messages and tasks inside ArchHub and between his own sessions.

Still held when late: anything outside that list (delete, publish, pay, install, send to anyone else, host programs, connectors), secret, private and client paths, settings and hook files, a tool he set Off or Ask, a session card that forbids it, a run mode that asks, a read-only workspace (for writes), a message that carries a secret or goes outside, and anything that cannot be read. A check that crashes keeps its own refusal.

Builder: the LIVEFIX approvals builder.

ETA: on fix/live-7dec now; installed by the coordinator after review.

Budgets: the session card is one read-only lookup of the existing Workshop database (no new store), 0.28 to 0.36 s on the real one (27,383 declarations).

## D-093 — The safety check loads only what the call needs

Request: F4 and the founder (2026-12-25): "المشكلة انه مش المفروض يعكل كسم الشغل" (the problem is that it must not stop the work): `date` took 12 s through the installed starter.

Prior art: Mercurial demandimport -> a module is loaded the first time it is used, not at start-up; Python `importlib.util.LazyLoader` -> the same deferral in the standard library.

Replaces: loading the canvas engines and the network modules on every hook call, and parsing every Workshop declaration as JSON to find one. No verdict changes: 373 verdicts of the approval and late-check tests are identical before and after.

Builder: the LIVEFIX approvals builder.

ETA: on fix/live-7dec 2026-12-25; installed by the coordinator after review.

The personal-data scan runs the same regex and checksum rules itself instead of loading Presidio and spaCy (about 30 s on a file hand-over): same findings on 4,036 samples.

The late answer's session card lookup gets 3 s (0.5 s held ordinary work when four checks ran together), and its holds are tightened for split switches, loose root files and key values while whole-name matching frees ordinary folders.

## D-106 — ArchHub's own code and screens ship as one file, archhub.body (the Slime ArchHub)

Request: REQ-ac24c60452, the founder (2026-12-25): "أنا دلوقتي عاوز الأبديت الجاي للأركهب وأي أبديت بعد كده يبقى هو السلايم أركهب" (I want the next ArchHub update, and every update after it, to be the Slime ArchHub).

Prior art: Electron ASAR -> the app's sources in one archive, read in place through patched file calls, with files that native code opens kept unpacked beside it (https://www.electronjs.org/docs/latest/tutorial/asar-archives); Python zipimport -> modules imported straight from one archive, native modules excluded (https://docs.python.org/3/library/zipimport.html).

Replaces: the loose `nodelang` files of an installed ArchHub. Each file has one place only: in the body, or a real file because Windows, Node, PowerShell, a CAD program or the updater opens it itself. The safety hook and everything it imports stay real, so a damaged body never stops the check.

Not in the body yet: the Python packages, the host bridges and the Python runtime. Nothing learned or private is in it; what a person's ArchHub learns belongs in a separate file that Setup never replaces.

Budgets, beside a normal install of the same commit: start to the sign-in screen, memory after 60 seconds and size, measured by 03.TOOLS/packaging/check_body.py on every slime/** push. A clearly slower start or higher memory goes to the founder before release. Undo gives the previous install back byte for byte.

Builder: the Slime lane (body, packer and check), the coordinator (integration and release), branch slime/body-1.

ETA: with the next full release, after the body check, the full test run and the clean-PC test pass on that version.
