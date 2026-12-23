Windows installation, upgrade and release orchestration.

Version choice and Setup recovery (source changes awaiting the combined release):
The former updater ordered only against the current BUILD_ID, so a deliberate downgrade
made the abandoned release eligible again. The update owner now records the chosen and
abandoned builds and the abandoned release time. Releases at or below that boundary
are excluded; later releases are offered but cannot install automatically until Update.
The same apply check covers launch, unattended maintenance and the desktop handoff.
Deliberate rollback keeps the existing quiet_update, application_update, hotfix_security,
host_addin_retarget and VBS bootstrap from the verified recovery package; replacing
the updater with an older one would discard the choice enforcement. Application
files and BUILD_ID go back to the chosen release. The manifest and receipt record
the retained updater hashes explicitly; this is still one updater at its original path.
Reinstall does not count as accepting automatic version updates.
Hotfix admission still requires the exact installed BUILD_ID, including a chosen older build.

The former failure path reported Setup's exit without restoring product bytes, relying
on Inno undo while post-install prune also removed files. Setup and the updater now use
the same host_addin_retarget transaction: a SHA-256-verified local recovery package of
the previous owned files, retained across failure, including nodelang and the receipt.
The bootstrap restores this package before application imports. A finished Setup marks the
record finished: the next start keeps the new build, and only the updater that started that
Setup may still put the previous files back after its own identity check. The record is
written after its package and removed before it. When the package is damaged, a start still
opens an app whose files match its receipt; otherwise it says to run Setup again.
Versioned bridge destinations are immutable and filtered to the selected build; old
mapped DLLs stay untouched and the existing deferred-prune mechanism reclaims them later.

The receipt keeps the manifest without the Codex hook launcher row, and the full copy in owned_manifest.
Published Setup 0b5c1c3 refuses a receipt that lists a file it does not know, after it has copied its own files,
so going back by hand needs that row left out; the launcher file then stays behind, unused by that version.
The cost: an older updater still running after Setup would reject the receipt. Published versions make that check
only while the app starts, when the new code is already in place.
When such a Setup did stop halfway, the next Setup also reads the manifest it left on disk and removes the dropped
files whose bytes match it, also when they are newer than the installed build; changed files
and user data stay. Only the last stopped Setup's manifest is on disk, so files that only an
earlier stopped one copied remain. In the receipt,
installed_files records observed hashes for the current and deferred owned files.
Safe future rows are readable but never broaden prune authority. Before running an older
published installer, the updater projects the receipt to the legacy roots; failure restores
the exact prior receipt with the prior files. An unreadable receipt or manifest counts as
missing: Setup goes on, and only files that a readable list names by their exact bytes are
removed. No account, approval, or user-state migration
is part of this transaction. Direct already-issued installers do not acquire new code.

Hotfixes extend the same GitHub release and updater. Bootstrap support first needs a full
Setup release; older installed launchers cannot consume patches. From current main:
`python -B 11.ARCHHUB-APP/03.TOOLS/tools/build_hotfix.py BEFORE HEAD --build-id BUILD_ID --number N --created-at UTC_TIME --expires-at UTC_EXPIRY --output 15.RELEASES/_WIP/ArchHub-Hotfix.zip`.
BEFORE is the original full build's source revision. Packages are cumulative from that
baseline, so offline clients may skip patch numbers. Before hashes verify original
installed bytes, and existing overlay bytes are checked before selecting the next patch.
Only changed Python and Studio bytes are packaged; the existing Studio compiler also
generates the changed compiled scripts and integrity manifest. Changed dependency,
installer, bootstrap, bridge/broker, worker/process runtime and schema/migration files require Setup.
Semantic data-format or dependency changes inside ordinary application code also require
Setup: path admission cannot prove semantic compatibility. The release workflow's
`hotfix` mode attaches the asset to the latest stable release, preserving its installer.
Hotfix trust requires a release-identity signature over the complete manifest; HTTPS and
release hashes are transport checks only. D-103 in 14.DOCS/DECISIONS.md is the
current decision. The main release workflow signs keylessly using GitHub OIDC/Sigstore.
The builder emits a candidate; `build_hotfix.py --seal CANDIDATE DETACHED_SIGNATURE`
validates its public bundle before replacing the candidate. No tool accepts a private key.
The full release carries sigstore 4.6.0, pinned public trust roots and the exact workflow,
repository/owner IDs, main ref and hosted-runner policy. Offline verification never refreshes
trust from a local cache or network. No repository signing secret or manual key enrollment
is needed. Missing verification dependencies refuse hotfixes while the app keeps running.
Known signed withdrawals remain effective during offline undo. Python and HTTP use
verified buffers, with a DPAPI/Windows Credential Manager ledger protecting selection
and sequence against folder tampering. Same-user execution can replace the verifier
or use that user's OS credentials; this is not a sandbox or full-installer signature.
Changed bytes live in immutable sparse generations under the existing updater's directory;
one atomic selection replaces all effective files together without mutating installer bytes.
Studio pins a generation per window load; Python pins it at startup. No hotfix restarts
or closes anything. Existing launcher failure recovery rolls back before relaunching.
The existing health acknowledgement confirms startup; a subsequent unconfirmed start
also restores the previous generation. A different full-update BUILD_ID ignores all old
hotfix selections. Keep the current and immediately previous generation for rollback.

Fresh-machine court: run `python 03.TOOLS/tools/fresh_machine_check.py --out
05.EVIDENCE/freshmachine/latest` through the machine's heavy-work queue. It
downloads GitHub Latest with `gh`, redirects profile variables, removes external
tools from PATH, installs silently, and launches the installed shortcut headlessly.
Use a disposable Windows account with no existing ArchHub state: changing
USERPROFILE/LOCALAPPDATA does not isolate Inno shell-folder constants, HKCU,
Credential Manager, or machine-wide scheduled-task names. The court refuses a
protected account before executing the installer. `--inventory-only` is safe in
the builder account; `--installer` selects an already downloaded setup.

Installed agent governance uses `nodelang.agent_onboard`, generated from the
shipped specification and the existing hook renderers. No private workspace
ledger, global rulesync install, founder keys, or scheduled task is its source.
Claude, Codex and Gemini have portable adapters; other agents' native governance
remains explicitly unsupported until their product adapters are provided.
