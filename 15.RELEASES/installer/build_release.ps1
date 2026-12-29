[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[A-Za-z0-9._-]{1,128}$')]
    [string]$BuildId,
    [Parameter(Mandatory = $true)]
    [string]$OutputDirectory,
    [string]$IsccPath,
    [string]$NodePath,
    # The output folder of packaging/windows/build_goose.py (pinned source). This build never downloads or builds Goose.
    [string]$GooseBuildPath,
    # ArchHub's whisper.cpp build (the whisper-b5454 artifact of speech-parts.yml, unpacked); pinned by speech-pin.json.
    [string]$SpeechBuildPath,
    [string]$PythonPath,
    [string]$RuntimePythonPath,
    [switch]$PrepareCandidateManifest,
    [string]$LocalCandidateManifest,
    [ValidatePattern('^[0-9a-fA-F]{64}$')]
    [string]$LocalCandidateManifestSha256,
    # The broker review record (archhub-broker-review/v1, nodelang/host_artifact_review.py):
    # an independent reviewer's decision on this exact bridges/ tree and revision.
    # Required for a release; a local candidate without it activates no host broker.
    [string]$BrokerReviewPath,
    # Retain the stable installer and release evidence for later publication.
    [switch]$BuildOnly
)

# Build only the selected colleague installer. No installed state, builder-home
# skills, PyInstaller runtime, or implicit sibling checkout enters this package.
$ErrorActionPreference = 'Stop'
if (-not $GooseBuildPath -or -not (Test-Path -LiteralPath (Join-Path $GooseBuildPath 'receipt.json') -PathType Leaf)) {
    throw 'Supply the Goose build folder (build_goose.py output with receipt.json) via -GooseBuildPath; no automatic download.'
}
$GooseBuildPath = (Resolve-Path -LiteralPath $GooseBuildPath).Path
$utf8 = [Text.UTF8Encoding]::new($false, $true)
$builtAt = [DateTime]::UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", [Globalization.CultureInfo]::InvariantCulture)
$selectedRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
if ((Split-Path -Leaf $selectedRoot) -ceq '03.TOOLS') { $selectedRoot = Split-Path -Parent $selectedRoot }
# PRODUCT-LAYOUT-2026-12-03: the repository root is 10.PRODUCT; the app is 11.ARCHHUB-APP and this script is in 15.RELEASES.
if ((Split-Path -Leaf $selectedRoot) -ceq '15.RELEASES') { $selectedRoot = Split-Path -Parent $selectedRoot }
$appPrefix = if (Test-Path -LiteralPath (Join-Path $selectedRoot '11.ARCHHUB-APP/01.APP/nodelang') -PathType Container) { '11.ARCHHUB-APP/' } else { '' }
# CANVASXY: the Studio build bundles the pinned xyflow package from this checkout's npm ci tree (sha256-pinned in compile_studio.cjs).
$checkoutNodeModules = Join-Path $selectedRoot ($appPrefix + 'node_modules')
# Repository locations are inputs; the snapshot and every installed path remain native.
$repositoryAreas = @{
    'nodelang' = '01.APP/nodelang'; 'app' = '01.APP/app'; 'bridges' = '01.APP/bridges'
    'colleague_setup.py' = '01.APP/colleague_setup.py'; 'archhub.ico' = '01.APP/archhub.ico'
    'tools' = '03.TOOLS/tools'; 'installer' = '03.TOOLS/installer'; 'packaging' = '03.TOOLS/packaging'
    'evidence' = '05.EVIDENCE'; 'tests' = '02.TESTS/tests'; 'docs' = '04.DOCS'
}
# Native prefix -> repository prefix outside the app folder (longest first), and repository-level files.
$productAreas = [ordered]@{
    'packaging/windows/' = '15.RELEASES/windows/'; 'packaging/website/' = '12.WEBSITE/'
    'installer/' = '15.RELEASES/installer/'; 'docs/' = '14.DOCS/'
}
$productFiles = @('NOTICE', 'LICENSE.md', 'README.md', 'SECURITY.md', 'CONTRIBUTING.md')
function Get-RepositoryPath([string]$Path, [string]$Checkout = $selectedRoot) {
    $prefix = if (Test-Path -LiteralPath (Join-Path $Checkout '11.ARCHHUB-APP/01.APP/nodelang') -PathType Container) { '11.ARCHHUB-APP/' } else { '' }
    if (-not (Test-Path -LiteralPath (Join-Path $Checkout ($prefix + '01.APP/nodelang')) -PathType Container)) { return $Path }
    if ($prefix) {
        if ($productFiles -ccontains $Path) { return $Path }
        foreach ($native in $productAreas.Keys) {
            if ($Path.StartsWith($native, [StringComparison]::Ordinal)) { return $productAreas[$native] + $Path.Substring($native.Length) }
            if (($Path + '/') -ceq $native) { return $productAreas[$native].TrimEnd('/') }
        }
    }
    $parts = $Path -split '/', 2
    if ($repositoryAreas.ContainsKey($parts[0])) {
        $mapped = $repositoryAreas[$parts[0]]
        if ($parts.Count -eq 2) { $mapped += '/' + $parts[1] }
        return $prefix + $mapped
    }
    return $prefix + $Path
}
function Get-PayloadPath([string]$Path) {
    foreach ($native in $productAreas.Keys) {
        if ($Path.StartsWith($productAreas[$native], [StringComparison]::Ordinal)) { return $native + $Path.Substring($productAreas[$native].Length) }
    }
    if ($Path.StartsWith('11.ARCHHUB-APP/', [StringComparison]::Ordinal)) { $Path = $Path.Substring(15) }
    if ($Path.StartsWith('04.DOCS/', [StringComparison]::Ordinal)) { return 'docs/' + $Path.Substring(8) }
    foreach ($area in @('01.APP/', '03.TOOLS/')) {
        if ($Path.StartsWith($area, [StringComparison]::Ordinal)) { return $Path.Substring($area.Length) }
    }
    return $Path
}
$compilerSourceRoot = if (Test-Path -LiteralPath (Join-Path $selectedRoot ($appPrefix + '03.TOOLS/tools'))) { Join-Path $selectedRoot ($appPrefix + '03.TOOLS') } else { $selectedRoot }
$acompilerInputs = @(
    'NOTICE', 'tools/__init__.py', 'tools/ratchet.py', 'tools/pipeline/__init__.py',
    'tools/pipeline/strict_check.py', 'tools/pipeline/build.py', 'tools/pipeline/land.py',
    'tools/pipeline/pre_commit.py', 'tools/pipeline/install_hooks.py', 'tools/pipeline/record_observation.py',
    'tools/pipeline/package_compiler.py', 'tools/archhub-compiler/Cargo.toml', 'tools/archhub-compiler/Cargo.lock',
    'tools/archhub-compiler/rules.json', 'tools/archhub-compiler/src/lib.rs', 'tools/archhub-compiler/src/main.rs',
    'tools/archhub-compiler/src/semantics.rs', 'tools/archhub-compiler/src/intent.rs', 'tools/archhub-compiler/src/deviation.rs', 'tools/archhub-compiler/src/choices.rs',
    'tools/archhub-compiler/THIRD_PARTY.md',
    'tools/pipeline/package_hook_launcher.py', 'tools/codex-hook-launcher/Cargo.toml',
    'tools/codex-hook-launcher/Cargo.lock', 'tools/codex-hook-launcher/rust-toolchain.toml', 'tools/codex-hook-launcher/src/main.rs',
    'tools/archhub-compiler/licenses/tree-sitter-html-0.23.2-LICENSE.txt',
    'tools/archhub-compiler/licenses/tree-sitter-json-0.24.8-LICENSE.txt',
    'tools/archhub-compiler/licenses/tree-sitter-sequel-0.3.11-LICENSE.txt',
    'tools/archhub-compiler/licenses/tree-sitter-toml-ng-0.7.0-LICENSE.txt',
    'tools/archhub-compiler/licenses/tree-sitter-typescript-0.23.2-LICENSE.txt'
)
$selectedInputs = @(
    'LICENSE.md',
    'nodelang', 'nodelang/outlook_graph.ps1', 'nodelang/repair_install.ps1', 'colleague_setup.py', 'docs/SPEC.md',
    'requirements.txt', 'installer', 'packaging/windows/Test-SourcePortability.ps1',
    'packaging/windows/publish_release.ps1', 'packaging/windows/check_update_offer.py',
    'packaging/windows/host-api-pins.json',
    'package.json', 'packaging/compile_studio.cjs', 'packaging/design_source.cjs', 'packaging/preflight_imports.py', 'packaging/pack_runtime.py',
    'tools/real_app_check/real_app_check.py', 'tools/real_app_check/profile_guard.py',
    'tools/real_app_check/graph_owner.py',
    'app/secrets_store.py', 'app/credential_lock.py', 'app/__init__.py', 'bridges', 'archhub.ico',
    'packaging/windows/licenses/Node-v24.13.0-LICENSE.txt',
    'packaging/windows/licenses/ArchHub-components-MIT.txt',
    'packaging/windows/stage_goose.py', 'packaging/windows/goose-pin.json',
    'packaging/windows/build_goose.py', 'packaging/windows/goose/patches', 'packaging/windows/goose/Cargo.lock',
    'packaging/windows/stage_betterleaks.py', 'packaging/windows/betterleaks-pin.json',
    'packaging/windows/stage_speech.py', 'packaging/windows/speech-pin.json',
    'packaging/windows/licenses/Goose-Apache-2.0.txt', 'packaging/windows/licenses/Hermes-MIT.txt',
    'packaging/windows/licenses/Betterleaks-MIT.txt'
) + $acompilerInputs

function Assert-TrackedInputs([string]$Checkout, [string[]]$Inputs) {
    $Inputs = @($Inputs | ForEach-Object { Get-RepositoryPath $_ $Checkout })
    foreach ($relative in $Inputs) {
        if (-not (Test-Path -LiteralPath (Join-Path $Checkout $relative))) {
            throw "Missing release input: $relative"
        }
    }
    & git -C $Checkout diff --quiet HEAD -- @Inputs
    if ($LASTEXITCODE -ne 0) { throw 'Release inputs must match their committed revision.' }
    # Enumerate ignored files too, so an ignored admissible source file cannot
    # silently evade the committed-payload requirement. The compiler receives
    # only the tracked, allowlisted snapshot below: excluded caches and generated
    # Studio output cannot enter it and need not be deleted to build a release.
    $untracked = @(& git -C $Checkout ls-files --others -- @Inputs)
    if ($LASTEXITCODE -ne 0) {
        throw 'Release input tracking cannot be verified.'
    }
    if (@($untracked | Where-Object { Test-CandidateInput 'selected' (Get-PayloadPath $_) }).Count -ne 0) {
        throw 'Release inputs contain untracked admissible payload files.'
    }
}

# Local candidates are explicit reviewed byte inventories, not a dirty-tree
# exception for public releases. Manifest format (literal tabs, UTF-8):
# ARCHHUB_LOCAL_CANDIDATE_MANIFEST_V2
# build_id<TAB>candidate-...
# selected_root<TAB>absolute selected source directory
# selected_base_revision<TAB>40 lowercase hex (context, not payload identity)
# source<TAB>path<TAB>bytes<TAB>sha256
# selected<TAB>nodelang/__init__.py<TAB>123<TAB>64 lowercase hex
# Only listed files are copied. Retain a failed output intact for inspection;
# this helper never removes a previous candidate, state, or source directory.
# Directories already proven plain in this build. The leaf is always re-checked;
# an ancestor directory is walked once instead of once per file (528 files x ~12
# levels made the snapshot exceed its 180 s budget on a loaded machine).
$plainDirectories = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
function Assert-PlainAncestors([string]$Path) {
    $cursor = [IO.Path]::GetFullPath($Path)
    $walked = [Collections.Generic.List[string]]::new()
    while ($cursor) {
        if ($plainDirectories.Contains($cursor)) { break }
        $item = Get-Item -LiteralPath $cursor -Force -ErrorAction Stop
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "Candidate paths cannot contain symlinks or junctions: $cursor"
        }
        if ($item.PSIsContainer) { $walked.Add($cursor) }
        $parent = [IO.Path]::GetDirectoryName($cursor)
        if ($parent -eq $cursor) { break }
        $cursor = $parent
    }
    foreach ($directory in $walked) { [void]$plainDirectories.Add($directory) }
}

function Test-Below([string]$Path, [string]$Root) {
    return $Path.StartsWith($Root.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar,
        [StringComparison]::OrdinalIgnoreCase)
}

function Get-CandidateRoots([string]$Source) {
    $sourcePath = [IO.Path]::GetFullPath($Source)
    if (-not (Test-Path -LiteralPath $sourcePath -PathType Container) -or
        -not (Test-Path -LiteralPath (Join-Path $sourcePath '.git'))) {
        throw 'Candidate source must be the selected Git checkout.'
    }
    $parent = Split-Path -Parent $sourcePath
    if ((Split-Path -Leaf $parent) -ceq '10.PRODUCT') {
        return @($parent, (Join-Path (Split-Path -Parent $parent) '70.COMPANY/72.HANDOFFS'))
    }
    if ((Split-Path -Leaf $sourcePath) -ceq 'PRODUCT' -and
        (Split-Path -Leaf $parent) -ceq '01.WIP') {
        return $parent
    }
    throw 'Candidate source must be a public checkout or a governed lane 01.WIP/PRODUCT copy.'
}

function Get-SourceIdentity([string]$Path) {
    Assert-PlainAncestors $Path
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.PSIsContainer) { throw "Expected an ordinary candidate file: $Path" }
    return ('{0}:{1}:{2}' -f $item.Length, $item.CreationTimeUtc.Ticks, $item.LastWriteTimeUtc.Ticks)
}

function Test-CandidateInput([string]$Source, [string]$Path) {
    if ($Path -cmatch '^nodelang/(?:.*/)?(?:cell_[^/]*|universal_[^/]*|application_server|application_machine_transport|postgres_cell_journal|persistence|app_brain|canvas_graph_owner|core|laws_structure|laws_effect|laws_relation|laws_surface|laws_decision|serve_canvas|graph_api)\.py$') { return $false }
    if ($Path -cnotmatch '^[A-Za-z0-9_][A-Za-z0-9_./-]*$') { return $false }
    foreach ($part in $Path.Split('/')) {
        if (-not $part -or $part.StartsWith('.') -or $part.EndsWith('.') -or
            $part -match '^(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)' -or
            $part -match '^(?i:__pycache__|node_modules|build|dist|state|backups|sessions|tests|tests_replica|venv|archive)$') {
            return $false
        }
    }
    if ([IO.Path]::GetFileName($Path) -match '^(?i:cloud|credentials|secrets|tokens?)\.json$') {
        return $false
    }
    if ($Source -ceq 'selected') {
        if ($acompilerInputs -ccontains $Path) { return $true }
        # Generated scripts must come from this build's verified snapshot.
        # The generic JavaScript allowlist must never admit stale compiled files.
        if ($Path.StartsWith('nodelang/studio/compiled/', [StringComparison]::OrdinalIgnoreCase)) { return $false }
        if ($Path -cin @(
            'nodelang/legacy_cleanup_identities.json',
            'nodelang/launcher.py', 'nodelang/studio/style.css', 'nodelang/studio/design-tokens.json', 'nodelang/studio/app-manifest.json', 'colleague_setup.py', 'requirements.txt',
            'LICENSE.md', 'NOTICE', 'docs/SPEC.md', 'packaging/windows/goose-pin.json', 'packaging/windows/stage_goose.py',
            'packaging/windows/build_goose.py', 'packaging/windows/goose/Cargo.lock',
            'packaging/windows/betterleaks-pin.json', 'packaging/windows/stage_betterleaks.py',
            'packaging/windows/speech-pin.json', 'packaging/windows/stage_speech.py',
            'package.json', 'packaging/compile_studio.cjs', 'packaging/design_source.cjs', 'packaging/preflight_imports.py', 'packaging/pack_runtime.py',
    'tools/real_app_check/real_app_check.py', 'tools/real_app_check/profile_guard.py',
    'tools/real_app_check/graph_owner.py',
            'installer/ArchHub.iss', 'installer/ArchHub.bat', 'installer/ArchHub.vbs', 'installer/README.md', 'nodelang/README.md', 'app/README.md',
            'installer/legacy_sweep.iss', 'installer/legacy_doc_files.iss', 'installer/legacy_v1_files.iss', 'installer/host_file_staging.iss',
            'installer/build_release.ps1', 'packaging/windows/Test-SourcePortability.ps1',
            'packaging/windows/publish_release.ps1', 'packaging/windows/check_update_offer.py',
            'packaging/windows/host-api-pins.json',
            'packaging/windows/licenses/Node-v24.13.0-LICENSE.txt',
            'packaging/windows/licenses/ArchHub-components-MIT.txt',
            'packaging/windows/licenses/Goose-Apache-2.0.txt', 'packaging/windows/licenses/Hermes-MIT.txt',
            'packaging/windows/licenses/Betterleaks-MIT.txt',
            'app/secrets_store.py', 'app/credential_lock.py', 'app/__init__.py', 'archhub.ico',
            'bridges/rhino/archhub_mcp.py', 'bridges/blender/archhub_mcp/__init__.py',
            'bridges/sources/max_mcp/max_mcp_startup.py',
            'nodelang/workshop/vendor/LICENSE', 'nodelang/workshop/vendor/PROVENANCE.md',
            'nodelang/outlook_graph.ps1', 'nodelang/repair_install.ps1',
            'nodelang/workshop/README.md', 'nodelang/workshop/workshop.ps1',
            'nodelang/workshop/agent-skill.md',
            'nodelang/assets/LUCIDE-1.25.0-LICENSE.txt',
            'nodelang/assets/lucide-icons-1.25.0.json', 'nodelang/data/public_runtime_map.json',
            'nodelang/data/revit_read_members.txt',
            'nodelang/data/baboom/persona.json',
            'nodelang/samples/sample-plan.dxf'
        )) { return $true }
        # The public website the app serves carries brand files and the three OFL faces it
        # renders with, beside their licences. They are data, not code: named exactly, so the
        # generic allowlist never turns into "any binary under nodelang".
        if ($Path -ceq 'nodelang/studio/fonts/inter-variable.woff2') { return $true }
        if ($Path -cmatch '^packaging/windows/goose/patches/[A-Za-z0-9][A-Za-z0-9._-]*\.patch$') { return $true }
        if ($Path -cmatch '^nodelang/data/website/(favicon\.(ico|svg)|og\.png|fonts/[A-Za-z0-9][A-Za-z0-9._-]*\.(woff2|txt))$') { return $true }
        # The .NET add-in sources: build_host_bridges.ps1 compiles the Revit and
        # AutoCAD ones and only that compiled closure is installed. Their
        # provenance, licence and historical build manifests travel with them.
        if ($Path -cin @('installer/build_host_bridges.ps1', 'installer/host_registrations.iss',
                         'bridges/README.md', 'bridges/sources/PROVENANCE.md',
                         'bridges/sources/NOTICE.txt', 'bridges/sources/BUILD-PROPOSAL.md')) { return $true }
        # The WhatsApp (D-058..D-066) and Telegram (D-077) linked-account bridges, whole folders: ArchHub.iss installs each as one.
        if ($Path -cmatch '^bridges/(whatsapp|telegram)/[A-Za-z0-9][A-Za-z0-9._-]*\.(mjs|json|txt)$') { return $true }
        if ($Path -cmatch '^bridges/sources/(revit_mcp|revit_mcp_core|shared|acad_mcp|legacy-build-evidence)/[A-Za-z0-9][A-Za-z0-9_.-]*\.(cs|csproj|addin|json)$') { return $true }
        return $Path -cmatch '^nodelang/.+\.(py|jsx|js|mjs|cjs|html|png)$'
    }
    return $false
}

function Get-BetterleaksPayload([string]$PinPath, [string]$StagedDirectory) {
    # Runtime payload allowlist: the installed scanner, and only that path.
    $allowed = @('runtime/betterleaks/betterleaks.exe')
    $pin = [IO.File]::ReadAllText($PinPath) | ConvertFrom-Json
    $exe = Join-Path $StagedDirectory 'betterleaks.exe'
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw 'Betterleaks payload is missing betterleaks.exe.' }
    $sha = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::Open($exe, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try { $hash = ([BitConverter]::ToString($sha.ComputeHash($stream))).Replace('-', '').ToLowerInvariant() }
    finally { $stream.Dispose(); $sha.Dispose() }
    if ($hash -cne $pin.executable_sha256) { throw 'Betterleaks executable SHA-256 differs from the pin.' }
    $manifest = [IO.File]::ReadAllText((Join-Path $StagedDirectory 'manifest.json')) | ConvertFrom-Json
    if ($manifest.version -cne $pin.version -or $manifest.archive_sha256 -cne $pin.sha256 -or $manifest.executable_sha256 -cne $hash) {
        throw 'Betterleaks manifest does not match the pin.'
    }
    return @($allowed | ForEach-Object { "$_`t$hash" })
}

function Read-CandidateManifest([string]$Path) {
    Assert-PlainAncestors $Path
    $identity = Get-SourceIdentity $Path
    $stream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    try {
        $length = $stream.Length
        if ($length -le 0 -or $length -gt 262144) { throw 'Candidate manifest must be at most 256 KiB.' }
        $bytes = [byte[]]::new([int]$length)
        $offset = 0
        while ($offset -lt $length) {
            $read = $stream.Read($bytes, $offset, [int]$length - $offset)
            if ($read -eq 0) { throw 'Candidate manifest changed while read.' }
            $offset += $read
        }
        if ($stream.ReadByte() -ne -1) { throw 'Candidate manifest grew while read.' }
    } finally { $stream.Dispose() }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $digest = ([BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
    if ($digest -cne $LocalCandidateManifestSha256.ToLowerInvariant() -or
        (Get-SourceIdentity $Path) -cne $identity) {
        throw 'Candidate manifest does not match the reviewed SHA256 or changed while read.'
    }
    $lines = @($utf8.GetString($bytes).Split("`n") | ForEach-Object { $_.TrimEnd("`r") })
    if ($lines[-1] -ceq '') { $lines = $lines[0..($lines.Count - 2)] }
    $headers = @(
        'ARCHHUB_LOCAL_CANDIDATE_MANIFEST_V2', "build_id`t$BuildId",
        "selected_root`t$selectedRoot",
        "selected_base_revision`t$sourceRevision",
        "source`tpath`tbytes`tsha256"
    )
    if ($lines.Count -le $headers.Count -or $lines.Count -gt ($headers.Count + 1024)) {
        throw 'Candidate manifest requires 1..1024 file rows.'
    }
    for ($i = 0; $i -lt $headers.Count; $i++) {
        if ($lines[$i] -cne $headers[$i]) { throw "Candidate manifest header $i does not match the explicit build inputs." }
    }
    $seen = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    $rows = [Collections.Generic.List[object]]::new()
    [long]$total = 0
    foreach ($line in $lines[$headers.Count..($lines.Count - 1)]) {
        $fields = $line.Split("`t")
        if ($fields.Count -ne 4 -or -not (Test-CandidateInput $fields[0] $fields[1]) -or
            $fields[2] -cnotmatch '^(0|[1-9][0-9]{0,7})$' -or $fields[3] -cnotmatch '^[0-9a-f]{64}$') {
            throw 'Invalid candidate file row; only explicit public code/assets are admitted.'
        }
        if (-not $seen.Add($fields[0] + '/' + $fields[1])) { throw 'Duplicate or case-aliased candidate file.' }
        [long]$fileBytes = $fields[2]
        $total += $fileBytes
        if ($fileBytes -gt 16MB -or $total -gt 128MB) { throw 'Candidate input exceeds 16 MiB per file or 128 MiB total.' }
        $root = $selectedRoot
        $sourcePath = [IO.Path]::GetFullPath((Join-Path $root (Get-RepositoryPath $fields[1] $root)))
        if (-not (Test-Below $sourcePath $root)) { throw 'Candidate source escaped its explicit root.' }
        $sourceIdentity = Get-SourceIdentity $sourcePath
        if ((Get-Item -LiteralPath $sourcePath).Length -ne $fileBytes) { throw "Candidate size changed: $($fields[1])" }
        $rows.Add([pscustomobject]@{
            Source = $fields[0]; Path = $fields[1]; Bytes = $fileBytes; Sha256 = $fields[3]
            SourcePath = $sourcePath; Identity = $sourceIdentity
        })
    }
    $required = @(
        'selected/LICENSE.md', 'selected/nodelang/launcher.py', 'selected/colleague_setup.py', 'selected/requirements.txt', 'selected/docs/SPEC.md',
        'selected/nodelang/agent_onboard.py', 'selected/nodelang/hook_decision.py',
        'selected/nodelang/native_stop_hook.py', 'selected/nodelang/workshop_config.py',
        'selected/installer/ArchHub.iss', 'selected/installer/ArchHub.bat', 'selected/installer/ArchHub.vbs',
        'selected/installer/legacy_sweep.iss', 'selected/installer/legacy_doc_files.iss', 'selected/installer/legacy_v1_files.iss', 'selected/installer/host_file_staging.iss',
        'selected/installer/build_release.ps1', 'selected/packaging/windows/Test-SourcePortability.ps1',
        'selected/package.json', 'selected/packaging/compile_studio.cjs', 'selected/packaging/design_source.cjs', 'selected/packaging/preflight_imports.py',
        'selected/packaging/windows/licenses/Node-v24.13.0-LICENSE.txt',
        'selected/nodelang/workshop_transport.py',
        'selected/nodelang/outlook_graph.ps1', 'selected/nodelang/repair_install.ps1',
        'selected/nodelang/workshop/worker.mjs', 'selected/nodelang/workshop/ask.mjs',
        'selected/nodelang/workshop/bridge.mjs', 'selected/nodelang/workshop/native.mjs',
        'selected/nodelang/workshop/extra-apps.mjs', 'selected/nodelang/workshop/paths.mjs',
        'selected/nodelang/workshop/opencode-plugin.mjs',
        'selected/nodelang/workshop/scoped-attachment.mjs',
        'selected/nodelang/workshop/workshop.ps1',
        'selected/nodelang/workshop/agent-skill.md',
        'selected/nodelang/workshop_config.py',
        'selected/nodelang/workshop/vendor/src/peer-protocol.mjs',
        'selected/nodelang/workshop/vendor/src/platform.mjs',
        'selected/nodelang/workshop/vendor/src/reload-control.mjs',
        'selected/nodelang/workshop/vendor/LICENSE',
        'selected/nodelang/workshop/vendor/PROVENANCE.md',
        'selected/nodelang/studio/studio.html', 'selected/nodelang/studio/vendor/babel.js',
        'selected/nodelang/studio/tokens.jsx', 'selected/nodelang/studio/ds/index.jsx',
        'selected/nodelang/studio/api.js', 'selected/nodelang/studio/app.jsx', 'selected/nodelang/studio/style.css',
        'selected/nodelang/__init__.py',
        'selected/bridges/rhino/archhub_mcp.py', 'selected/bridges/blender/archhub_mcp/__init__.py',
        'selected/archhub.ico', 'selected/app/secrets_store.py', 'selected/app/credential_lock.py', 'selected/app/__init__.py',
        'selected/packaging/windows/licenses/ArchHub-components-MIT.txt'
    )
    $required += @($acompilerInputs | ForEach-Object { "selected/$_" })
    foreach ($name in $required) {
        if (-not $seen.Contains($name)) { throw "Candidate manifest omits required input: $name" }
    }
    if ($seen.Contains('selected/nodelang/assets/lucide-icons-1.25.0.json') -and
        -not $seen.Contains('selected/nodelang/assets/LUCIDE-1.25.0-LICENSE.txt')) {
        throw 'The Lucide asset requires its accompanying license.'
    }
    return [pscustomobject]@{
        Rows = $rows; Bytes = $bytes; Sha256 = $digest; TotalBytes = $total
        SelectedCheckout = $selectedRoot
    }
}

function Assert-CandidateBudget {
    # Measured 567 files / 21.5 MB: 289.41s inventory, copy and three rehashes; 1.25x rounded up to a minute.
    if ($candidateClock.Elapsed.TotalSeconds -gt 420) { throw 'Source snapshot copy/verification exceeded 420 seconds.' }
}

function Read-CandidateFile($Row, [string]$Path, [string]$Destination, [switch]$CollectDigest) {
    if ($CollectDigest -and ($Destination -or $Row.Sha256)) {
        throw 'Digest collection is only for an unpopulated committed-source manifest row.'
    }
    Assert-CandidateBudget
    Assert-PlainAncestors $Path
    $inputStream = [IO.File]::Open($Path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
    $outputStream = $null
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        if ($inputStream.Length -ne $Row.Bytes) { throw "Candidate file size changed: $($Row.Path)" }
        if ($Destination) {
            $parent = [IO.Path]::GetDirectoryName($Destination)
            [IO.Directory]::CreateDirectory($parent) | Out-Null
            Assert-PlainAncestors $parent
            $outputStream = [IO.File]::Open($Destination, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
        }
        [long]$count = 0
        while (($read = $inputStream.Read($candidateBuffer, 0, $candidateBuffer.Length)) -gt 0) {
            Assert-CandidateBudget
            $count += $read
            if ($count -gt $Row.Bytes) { throw "Candidate file grew: $($Row.Path)" }
            [void]$sha.TransformBlock($candidateBuffer, 0, $read, $candidateBuffer, 0)
            if ($outputStream) { $outputStream.Write($candidateBuffer, 0, $read) }
            # One serial stream, 1 MiB working buffer, no worker or parallel hash.
            [Threading.Thread]::Sleep(5)
        }
        [void]$sha.TransformFinalBlock([byte[]]::new(0), 0, 0)
        $digest = ([BitConverter]::ToString($sha.Hash)).Replace('-', '').ToLowerInvariant()
        if ($count -ne $Row.Bytes -or (-not $CollectDigest -and $digest -cne $Row.Sha256)) {
            throw "Source content differs from its bound bytes: $($Row.Path)"
        }
        if ($outputStream) { $outputStream.Flush($true) }
        if ($CollectDigest) { return $digest }
    }
    finally {
        if ($outputStream) { $outputStream.Dispose() }
        $inputStream.Dispose()
        $sha.Dispose()
    }
}

function Assert-CandidateSources($Manifest) {
    $selectedHead = (& git -C $Manifest.SelectedCheckout rev-parse HEAD).Trim()
    if ($LASTEXITCODE -ne 0 -or $selectedHead -cne $sourceRevision) { throw 'Selected candidate base revision changed.' }
    foreach ($row in $Manifest.Rows) {
        if ((Get-SourceIdentity $row.SourcePath) -cne $row.Identity) {
            throw "Candidate source identity changed: $($row.Path)"
        }
    }
}

function Get-GitBlobId([string]$Path) {
    # Git's object id of these exact bytes, computed without any clean filter.
    $bytes = [IO.File]::ReadAllBytes($Path)
    $header = [Text.Encoding]::ASCII.GetBytes("blob $($bytes.Length)`0")
    $sha1 = [Security.Cryptography.SHA1]::Create()
    try {
        [void]$sha1.TransformBlock($header, 0, $header.Length, $header, 0)
        [void]$sha1.TransformFinalBlock($bytes, 0, $bytes.Length)
        return ([BitConverter]::ToString($sha1.Hash)).Replace('-', '').ToLowerInvariant()
    } finally { $sha1.Dispose() }
}

function Assert-CommittedBlobBytes([string]$Checkout, [string[]]$Scope, $Rows, [switch]$WorkingCandidate) {
    $Scope = @($Scope | ForEach-Object { Get-RepositoryPath $_ $Checkout })
    # A tracked file whose content is unchanged must ship exactly the bytes Git
    # holds. Under text=auto eol=lf a CRLF working copy still reads as clean,
    # so without this check the package carries bytes whose sha256 matches no
    # committed blob. Content-changed candidate files are reviewed as working
    # bytes and are not held to HEAD.
    $committed = @{}
    $listing = (& git -C $Checkout ls-tree -r -z HEAD -- @Scope) -join "`n"
    if ($LASTEXITCODE -ne 0) { throw 'Committed blob enumeration failed.' }
    foreach ($entry in $listing.Split([char]0)) {
        if ($entry -cmatch '^[0-7]{6} blob ([0-9a-f]{40})\t(.+)$') { $committed[(Get-PayloadPath $Matches[2])] = $Matches[1] }
    }
    $changed = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    if ($WorkingCandidate) {
        $names = (& git -C $Checkout diff --name-only -z HEAD -- @Scope) -join "`n"
        if ($LASTEXITCODE -ne 0) { throw 'Candidate change enumeration failed.' }
        foreach ($name in $names.Split([char]0)) { if ($name) { [void]$changed.Add((Get-PayloadPath $name)) } }
    }
    foreach ($row in $Rows) {
        if (-not $committed.ContainsKey($row.Path) -or $changed.Contains($row.Path)) { continue }
        if ((Get-GitBlobId $row.SourcePath) -cne $committed[$row.Path]) {
            throw ("Release source bytes are not the committed blob (line endings?): $($row.Path). " +
                   'Restore the checkout copy from Git before building.')
        }
    }
}

function Read-ReleaseSnapshotManifest([switch]$WorkingCandidate) {
    # Public builds retain the original clean/committed checks. Enumerate only
    # those exact tracked scopes; the build compiler never receives a checkout.
    $rows = [Collections.Generic.List[object]]::new()
    $seen = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    [long]$total = 0
    foreach ($role in @('selected')) {
        $checkout = $selectedRoot
        $scope = @($selectedInputs | ForEach-Object { Get-RepositoryPath $_ $checkout })
        $paths = if ($WorkingCandidate) {
            @(& git -C $checkout ls-files --cached --others --exclude-standard -- @scope | Sort-Object -Unique)
        } else { @(& git -C $checkout ls-files -- @scope) }
        if ($LASTEXITCODE -ne 0 -or $paths.Count -eq 0) { throw 'Committed release input enumeration failed.' }
        if ($WorkingCandidate) {
            # Cached Git paths include unstaged deletions. A candidate describes
            # the reviewed working payload, including retired source removals.
            # Required payload entries are still checked by Read-CandidateManifest.
            $deleted = @(& git -C $checkout ls-files --deleted -- @scope)
            if ($LASTEXITCODE -ne 0) { throw 'Candidate deletion enumeration failed.' }
            $paths = @($paths | Where-Object { $_ -cnotin $deleted })
        }
        foreach ($sourceRelative in $paths) {
            $relative = Get-PayloadPath $sourceRelative
            # Retired Studio surfaces are kept in the repository for history only; replaced code never ships.
            if ($WorkingCandidate -and -not (Test-CandidateInput $role $relative)) { continue }
            if (-not (Test-CandidateInput $role $relative) -or -not $seen.Add($role + '/' + $relative)) {
                throw "Committed release input is outside the selected public payload: $role/$relative"
            }
            $sourcePath = [IO.Path]::GetFullPath((Join-Path $checkout $sourceRelative))
            if (-not (Test-Below $sourcePath $checkout)) { throw 'Committed source escaped its selected root.' }
            $identity = Get-SourceIdentity $sourcePath
            [long]$size = (Get-Item -LiteralPath $sourcePath).Length
            $total += $size
            if ($rows.Count -ge 1024 -or $size -gt 16MB -or $total -gt 128MB) {
                throw 'Release snapshot exceeds 1024 files, 16 MiB per file or 128 MiB total.'
            }
            $row = [pscustomobject]@{
                Source = $role; Path = $relative; Bytes = $size; Sha256 = $null
                SourcePath = $sourcePath; Identity = $identity
            }
            $row.Sha256 = Read-CandidateFile $row $sourcePath '' -CollectDigest
            if ((Get-SourceIdentity $sourcePath) -cne $identity) { throw 'Committed source changed while hashing.' }
            $rows.Add($row)
        }
    }
    Assert-CommittedBlobBytes $selectedRoot $selectedInputs $rows -WorkingCandidate:$WorkingCandidate
    $marker = if ($WorkingCandidate) { 'ARCHHUB_LOCAL_CANDIDATE_MANIFEST_V2' } else { 'ARCHHUB_RELEASE_SOURCE_MANIFEST_V2' }
    $revisionKey = if ($WorkingCandidate) { 'selected_base_revision' } else { 'selected_revision' }
    $manifestRoot = if ($WorkingCandidate) { $selectedRoot } else { '.' }
    $lines = @(
        $marker, "build_id`t$BuildId",
        "selected_root`t$manifestRoot",
        "$revisionKey`t$sourceRevision",
        "source`tpath`tbytes`tsha256"
    )
    $lines += @($rows | ForEach-Object { "$($_.Source)`t$($_.Path)`t$($_.Bytes)`t$($_.Sha256)" })
    $bytes = $utf8.GetBytes(($lines -join "`n") + "`n")
    if ($bytes.Length -gt 262144) { throw 'Release source manifest exceeds 256 KiB.' }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $digest = ([BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
    return [pscustomobject]@{
        Rows = $rows; Bytes = $bytes; Sha256 = $digest; TotalBytes = $total
        SelectedCheckout = $selectedRoot
    }
}

function Assert-BuildSnapshot($Manifest) {
    foreach ($row in $Manifest.Rows) {
        Read-CandidateFile $row (Join-Path (Join-Path (Join-Path $output 'source') $row.Source) $row.Path) ''
    }
    Assert-CandidateSources $Manifest
    if (-not $isCandidate) {
        Assert-TrackedInputs $Manifest.SelectedCheckout $selectedInputs
    }
}

function Read-StudioBuild {
    $generated = Join-Path $selectedRoot 'nodelang/studio/compiled'
    Assert-PlainAncestors $generated
    $manifestPath = Join-Path $generated 'manifest.json'
    $manifestInfo = Get-Item -LiteralPath $manifestPath
    if ($manifestInfo.PSIsContainer -or ($manifestInfo.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw 'Studio compiler manifest must be a regular file.'
    }
    if ($manifestInfo.Length -gt 32kb) { throw 'Studio compiler manifest exceeds 32 KiB.' }
    $bytes = [IO.File]::ReadAllBytes($manifestPath)
    $manifest = $utf8.GetString($bytes) | ConvertFrom-Json
    if ($manifest.format -ne 1 -or $manifest.files.Count -lt 1 -or $manifest.files.Count -gt 256) {
        throw 'Unsupported Studio compiler manifest.'
    }
    $names = @($manifest.files | ForEach-Object { $_.output })
    $unique = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach ($name in $names) {
        if ($name -cnotmatch '^[A-Za-z0-9][A-Za-z0-9_.-]*\.js$' -or -not $unique.Add($name)) {
            throw 'Invalid or duplicate Studio output name.'
        }
    }
    # CANVASXY: the pinned xyflow bundle (package, exact version, upstream sha256 in compile_studio.cjs).
    $vendor = @()
    if ($manifest.vendor) { $vendor = @($manifest.vendor) }
    $vendorNames = [Collections.Generic.List[string]]::new()
    foreach ($item in $vendor) {
        $vendorPath = Join-Path $generated $item.output
        $vendorSize = (Get-Item -LiteralPath $vendorPath).Length
        $vendorHash = (Get-FileHash -LiteralPath $vendorPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($item.output -cnotmatch '^[a-z0-9][a-z0-9.-]*\.(js|css)$' -or -not $unique.Add($item.output)) { throw 'Invalid Studio vendor output name.' }
        if ($item.license -cne 'MIT' -or $item.version -cnotmatch '^\d+\.\d+\.\d+$') { throw 'Studio vendor bundle lacks its pinned licence or version.' }
        if ($vendorSize -gt 1048576 -or $item.sha256 -cne $vendorHash) { throw 'Studio vendor bundle does not match its manifest.' }
        $vendorNames.Add($item.output)
    }
    $entries = @(Get-ChildItem -LiteralPath $generated -Force)
    if ($entries.Count -ne ($names.Count + $vendor.Count + 1)) { throw 'Studio output inventory differs from its manifest.' }
    foreach ($entry in $entries) {
        if ($entry.PSIsContainer -or ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0 -or
            ($entry.Name -cne 'manifest.json' -and $names.IndexOf($entry.Name) -lt 0 -and $vendorNames.IndexOf($entry.Name) -lt 0)) {
            throw 'Unexpected Studio compiler output.'
        }
    }
    # --check has reconciled source inputs, options and output bytes. Also bind
    # the exact physical output inventory here before handing it to Inno.
    [long]$total = 0
    for ($i = 0; $i -lt $names.Count; $i++) {
        $record = $manifest.files[$i]
        $path = Join-Path $generated $names[$i]
        $size = (Get-Item -LiteralPath $path).Length
        if ($record.output -cne $names[$i] -or $size -gt 2MB -or $record.bytes -ne $size -or
            $record.sha256 -cne (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()) {
            throw 'Studio compiler output does not match its manifest.'
        }
        $total += $size
    }
    if ($total -gt 4MB) { throw 'Studio compiler output exceeds 4 MiB total.' }
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $digest = ([BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
    return [pscustomobject]@{ Bytes = $bytes; Sha256 = $digest; TotalBytes = $total; Files = $names.Count }
}

$sourceRevision = (& git -C $selectedRoot rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $sourceRevision -notmatch '^[0-9a-f]{40}$') {
    throw 'Selected source revision is unavailable.'
}
$candidate = $null
if ($PrepareCandidateManifest) {
    if ($BuildId -cnotmatch '^candidate-[A-Za-z0-9._-]+$' -or $env:CI -or $env:GITHUB_ACTIONS -or
        $LocalCandidateManifest -or $LocalCandidateManifestSha256) {
        throw 'Preparation is local candidate-* mode only; do not supply a prior manifest.'
    }
    $candidateRoots = @(Get-CandidateRoots $selectedRoot)
    $preparedOutput = [IO.Path]::GetFullPath($OutputDirectory)
    if (@($candidateRoots | Where-Object { Test-Below $preparedOutput $_ }).Count -eq 0 -or
        (Test-Below $preparedOutput $selectedRoot) -or (Test-Path -LiteralPath $preparedOutput)) {
        throw 'Preparation requires a new governed directory outside the canonical checkout.'
    }
    Assert-PlainAncestors $selectedRoot
    Assert-PlainAncestors (Split-Path -Parent $preparedOutput)
    $candidateClock = [Diagnostics.Stopwatch]::StartNew()
    $candidateBuffer = [byte[]]::new(1MB)
    $prepared = Read-ReleaseSnapshotManifest -WorkingCandidate
    New-Item -ItemType Directory -Path $preparedOutput -ErrorAction Stop | Out-Null
    $preparedPath = Join-Path $preparedOutput 'candidate-manifest.tsv'
    [IO.File]::WriteAllBytes($preparedPath, $prepared.Bytes)
    $LocalCandidateManifestSha256 = $prepared.Sha256
    $null = Read-CandidateManifest $preparedPath
    Write-Output "Prepared manifest: $preparedPath"
    Write-Output "SHA256: $($prepared.Sha256)"
    Write-Output "Files: $($prepared.Rows.Count); bytes: $($prepared.TotalBytes). Review before building; no compiler or application launched."
    return
}
# Admission happens per commit (pre-commit ACOMPILER); the release only builds and installs.
$isCandidate = -not [string]::IsNullOrEmpty($LocalCandidateManifest)
if ($isCandidate -ne (-not [string]::IsNullOrEmpty($LocalCandidateManifestSha256))) {
    throw 'LocalCandidateManifest and its reviewed SHA256 must be supplied together.'
}
if ($isCandidate) {
    if ($BuildId -cnotmatch '^candidate-[A-Za-z0-9._-]+$' -or $env:CI -or $env:GITHUB_ACTIONS) {
        throw 'Candidate mode is local only and requires a candidate-* BuildId.'
    }
    $candidateRoots = @(Get-CandidateRoots $selectedRoot)
    Assert-PlainAncestors $selectedRoot
    $candidate = Read-CandidateManifest ([IO.Path]::GetFullPath($LocalCandidateManifest))
} else {
    Assert-TrackedInputs $selectedRoot $selectedInputs
}
if (-not $BrokerReviewPath -and -not $isCandidate) {
    throw 'Release refused: -BrokerReviewPath (archhub-broker-review/v1) is required; without it no host broker activates on a colleague machine.'
}
if ($BrokerReviewPath) { $BrokerReviewPath = (Resolve-Path -LiteralPath $BrokerReviewPath).Path }

if (-not $IsccPath) {
    $candidates = @(
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6/ISCC.exe'),
        (Join-Path $env:ProgramFiles 'Inno Setup 6/ISCC.exe')
    )
    $IsccPath = $candidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
        Select-Object -First 1
}
if (-not $IsccPath -or -not (Test-Path -LiteralPath $IsccPath -PathType Leaf)) {
    throw 'Inno Setup 6 ISCC.exe is required; pass its installed absolute path.'
}
$compiler = (Resolve-Path -LiteralPath $IsccPath).Path
if (-not $NodePath) {
    $NodePath = (Get-Command node.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
}
if (-not (Test-Path -LiteralPath $NodePath -PathType Leaf)) { throw 'Node.js 24 is required for the Studio build.' }
$node = (Resolve-Path -LiteralPath $NodePath).Path
$nodeVersion = (& $node --version).Trim()
if ($LASTEXITCODE -ne 0 -or $nodeVersion -cnotmatch '^v24\.[0-9]+\.[0-9]+$') {
    throw 'The reviewed Studio build requires Node.js 24.'
}
$nodeRuntimeSha = 'd14ba95cdce1ef7dc9ad3ac74949ca5db38b27378ee30f30a23cf26f9e875a11'
if ((Get-FileHash -LiteralPath $node -Algorithm SHA256).Hash.ToLowerInvariant() -cne $nodeRuntimeSha) {
    throw 'Bundled Workshop runtime must match the pinned Node v24.13.0 Windows x64 executable.'
}
$output = [IO.Path]::GetFullPath($OutputDirectory)
if (Test-Path -LiteralPath $output) {
    throw 'OutputDirectory must be new; previous build artifacts are never overwritten.'
}
if (-not (Test-Path -LiteralPath (Split-Path -Parent $output) -PathType Container)) {
    throw 'OutputDirectory must have an existing parent.'
}

$buildOutputCreated = $false
$statusName = if ($candidate) { 'candidate-status.txt' } else { 'build-status.txt' }
try {
if ($candidate) {
    if (@($candidateRoots | Where-Object { Test-Below $output $_ }).Count -eq 0) {
        throw 'Candidate output must be a new governed WIP directory under 10.PRODUCT or 70.COMPANY/72.HANDOFFS.'
    }
}
Assert-PlainAncestors (Split-Path -Parent $output)
if (Test-Below $output $selectedRoot) {
    throw 'Build output must be outside the selected source checkout.'
}
# No -Force: refuse a concurrent creator of the new output directory. Public
# builds use the same bounded snapshot path, retaining their committed gates.
New-Item -ItemType Directory -Path $output -ErrorAction Stop | Out-Null
$buildOutputCreated = $true
Assert-PlainAncestors $output
[IO.File]::WriteAllText((Join-Path $output $statusName), "COPYING: not an installable or accepted artifact.`n", $utf8)
$candidateClock = [Diagnostics.Stopwatch]::StartNew()
$candidateBuffer = [byte[]]::new(1MB)
$snapshot = if ($candidate) { $candidate } else { Read-ReleaseSnapshotManifest }
$volume = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($output))
if ($volume.AvailableFreeSpace -lt ($snapshot.TotalBytes * 2 + 8MB + 256MB)) {
    throw 'Source snapshot, generated Studio files and installer require their logical size plus a 256 MiB disk reserve.'
}
$sourceManifestName = if ($candidate) { 'candidate-manifest.tsv' } else { 'source-manifest.tsv' }
[IO.File]::WriteAllBytes((Join-Path $output $sourceManifestName), $snapshot.Bytes)
Assert-CandidateSources $snapshot
if (-not $isCandidate) {
    Assert-TrackedInputs $snapshot.SelectedCheckout $selectedInputs
}
foreach ($row in $snapshot.Rows) {
    $destination = Join-Path (Join-Path (Join-Path $output 'source') $row.Source) $row.Path
    Read-CandidateFile $row $row.SourcePath $destination
}
Assert-CandidateSources $snapshot
$selectedRoot = Join-Path $output 'source/selected'

if (-not $PythonPath) {
    $PythonPath = (Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
}
if (-not $RuntimePythonPath) { $RuntimePythonPath = $PythonPath }
& $RuntimePythonPath -I -B -c 'import sys; raise SystemExit(sys.version_info[:2] != (3, 14))'
if ($LASTEXITCODE -ne 0) { throw 'The packed connector runtime requires CPython 3.14; pass -RuntimePythonPath.' }
$hostApiPins = Join-Path $selectedRoot 'packaging/windows/host-api-pins.json'
if (-not $isCandidate) {
    # A stable installer pins every supported host year; name the uncovered ones before any compile.
    $missingPins = & $PythonPath -E -s -B (Join-Path $selectedRoot 'packaging/windows/check_update_offer.py') --missing-host-pins $hostApiPins
    if ($LASTEXITCODE -ne 0) {
        throw "Stable release needs host API pins that host-api-pins.json lacks: $missingPins. Run write_host_api_pins.py on the CAD computer and commit the file; no installer was compiled."
    }
}

Assert-BuildSnapshot $snapshot
$candidateClock.Stop()
[IO.File]::WriteAllText((Join-Path $output $statusName), "COMPILING STUDIO: verified source snapshot; no runtime or installer acceptance.`n", $utf8)
$studioCompiler = Join-Path $selectedRoot 'packaging/compile_studio.cjs'
$studioOutput = Join-Path $selectedRoot 'nodelang/studio/compiled'
if (Test-Path -LiteralPath $studioOutput) { throw 'Verified source snapshot already contains generated Studio output.' }
# Serial, explicit build only. 192 MiB bounds V8 old space, not total RSS;
# local physical builds additionally run under the parent's process-tree guard.
# The compiler uses only vendored Babel; no npm install or runtime JSX compiler.
$env:ARCHHUB_NODE_MODULES = $checkoutNodeModules
& $node --max-old-space-size=256 $studioCompiler
if ($LASTEXITCODE -ne 0) { throw 'Studio compilation failed; retained output must not be installed.' }
& $node --max-old-space-size=256 $studioCompiler --check
if ($LASTEXITCODE -ne 0) { throw 'Studio compiled output failed its source/output reconciliation.' }
$candidateClock.Start()
Assert-BuildSnapshot $snapshot
$studioBuild = Read-StudioBuild
[IO.File]::WriteAllBytes((Join-Path $output 'studio-build.json'), $studioBuild.Bytes)
$candidateClock.Stop()
# Build the one compiler from this verified snapshot. Only its inspected static
# runtime closure enters the installer; no Cargo, Rustup or target tree ships.
$compilerPackager = Join-Path $selectedRoot 'tools/pipeline/package_compiler.py'
& $PythonPath $compilerPackager --root $selectedRoot --toolchain-root $compilerSourceRoot
if ($LASTEXITCODE -ne 0) { throw 'Static ACOMPILER packaging failed; retain source evidence only.' }
& $PythonPath $compilerPackager --root $selectedRoot --verify
if ($LASTEXITCODE -ne 0) { throw 'Generated ACOMPILER runtime closure failed verification.' }
# Codex's native fail-closed hook entry (std only), from the same verified snapshot and toolchain.
& $PythonPath (Join-Path $selectedRoot 'tools/pipeline/package_hook_launcher.py') --root $selectedRoot --toolchain-root $compilerSourceRoot
if ($LASTEXITCODE -ne 0) { throw 'Codex hook launcher packaging failed.' }
# The shipped runtime/hooks/provenance.json carries the launcher sha256 that repair and drift verify against.
$hookLauncher = Join-Path $selectedRoot 'runtime/hooks/codex_hook_launcher.exe'
$hookProvenance = Join-Path $selectedRoot 'runtime/hooks/provenance.json'
$hookLauncherSha = (Get-Content -LiteralPath $hookProvenance -Raw | ConvertFrom-Json).executable_sha256
if ($hookLauncherSha -notmatch '^[0-9a-f]{64}$' -or (Get-FileHash -LiteralPath $hookLauncher -Algorithm SHA256).Hash.ToLowerInvariant() -cne $hookLauncherSha) {
    throw 'Codex hook launcher does not match its provenance.'
}
$hookProvenanceSha = (Get-FileHash -LiteralPath $hookProvenance -Algorithm SHA256).Hash.ToLowerInvariant()
$compilerProvenance = Join-Path $selectedRoot 'runtime/acompiler/provenance.json'
$compilerProvenanceSha = (Get-FileHash -LiteralPath $compilerProvenance -Algorithm SHA256).Hash.ToLowerInvariant()
$compilerPayload = Get-Content -LiteralPath $compilerProvenance -Raw | ConvertFrom-Json
[IO.File]::WriteAllText((Join-Path $output $statusName), "COMPILING INSTALLER: source inputs and generated Studio output verified.`n", $utf8)
$requirementsSha = (Get-FileHash -LiteralPath (Join-Path $selectedRoot 'requirements.txt') -Algorithm SHA256).Hash.ToLowerInvariant()
$buildMetadataPath = Join-Path $output 'BUILD_METADATA.json'
$buildMetadata = [ordered]@{ format = 1; build_id = $BuildId; built_at = $builtAt }
[IO.File]::WriteAllText($buildMetadataPath, ($buildMetadata | ConvertTo-Json -Compress) + "`n", $utf8)
$buildMetadataSha = (Get-FileHash -LiteralPath $buildMetadataPath -Algorithm SHA256).Hash.ToLowerInvariant()
$installer = Join-Path $selectedRoot 'installer/ArchHub.iss'
$nodeLicense = Join-Path $selectedRoot 'packaging/windows/licenses/Node-v24.13.0-LICENSE.txt'
if (-not (Test-Path -LiteralPath $nodeLicense -PathType Leaf)) { throw 'Bundled Node license is missing.' }
# The desktop wheelhouse: every wheel requirements.txt needs on the colleague's
# CPython 3.14 x64, so setup installs with --no-index behind any proxy. Binary
# wheels only; the desktop list carries no server package (requirements-cloud.txt).
# pip judges dependency markers by the Python running it, so download with the 3.14 runtime.
$wheelhouse = Join-Path $output 'wheelhouse'
New-Item -ItemType Directory -Path $wheelhouse -ErrorAction Stop | Out-Null
$wheelArguments = @('-m', 'pip', 'download', '--disable-pip-version-check', '--only-binary=:all:',
    '--platform', 'win_amd64', '--python-version', '3.14', '--implementation', 'cp',
    '-d', $wheelhouse, '-r', (Join-Path $selectedRoot 'requirements.txt'))
& $RuntimePythonPath @wheelArguments
if ($LASTEXITCODE -ne 0) { throw 'The desktop wheelhouse could not be assembled.' }
$wheels = @(Get-ChildItem -LiteralPath $wheelhouse -Filter '*.whl' -File)
if ($wheels.Count -eq 0) { throw 'The desktop wheelhouse is empty.' }
# Hash-locked wheels (the host-code check's C# parser): the exact files pinned in requirements.txt, by SHA-256.
$pinnedWheelHashes = [ordered]@{
    'tree_sitter-0.27.0-cp314-cp314-win_amd64.whl' = '9fd5b516aa6a499cc7bb43eb6e69694b41b8a09636c9bf201f9227391a013559'
    'tree_sitter_c_sharp-0.24.0-cp310-abi3-win_amd64.whl' = 'f23bfec0bb3dd7b5bc1387255a0d4c955878fb24df78135597d89e63d8295ffa'
}
foreach ($pinned in $pinnedWheelHashes.GetEnumerator()) {
    $wheel = Join-Path $wheelhouse $pinned.Key
    if (-not (Test-Path -LiteralPath $wheel -PathType Leaf)) { throw "The wheelhouse lacks the pinned wheel $($pinned.Key)." }
    $actual = (Get-FileHash -LiteralPath $wheel -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $pinned.Value) { throw "The wheel $($pinned.Key) is not the pinned file (SHA-256 $actual)." }
}
# uvicorn/starlette arrive only as dependencies of mcp (the personal brain);
# the desktop never imports them. These are the cloud's alone.
if (@($wheels | Where-Object { $_.Name -match '^(?i:psycopg|boto3|botocore|fastapi|opencv)' }).Count -ne 0) {
    throw 'A server-only package reached the desktop wheelhouse.'
}
# S0 (F20): LiteLLM is banned (PyPI litellm 1.82.7 and 1.82.8, March 2026, shipped a credential stealer).
if (@($wheels | Where-Object { $_.Name -match '^(?i:litellm)-' }).Count -ne 0 -or
    (Select-String -LiteralPath (Join-Path $selectedRoot 'requirements.txt') -Pattern '(?im)^\s*litellm\b' -Quiet)) {
    throw 'LiteLLM is banned (litellm 1.82.7 and 1.82.8, March 2026, carried a credential stealer); remove it from requirements.txt.'
}
# The Work completion court runs pytest gates with the installed interpreter,
# so a release without the pytest wheel would ship a court that cannot pass.
if (@($wheels | Where-Object { $_.Name -match '^(?i:pytest)-' }).Count -ne 1) {
    throw 'The desktop wheelhouse must carry exactly one pytest wheel for the Work court.'
}
$wheelLines = @($wheels | Sort-Object Name | ForEach-Object {
    "$((Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant())  $($_.Name)" })
[IO.File]::WriteAllText((Join-Path $output 'wheelhouse.sha256'), ($wheelLines -join "`n") + "`n", $utf8)
# Pack the same checked dependency set Setup installs, in a fresh site directory.
& $RuntimePythonPath -I -B (Join-Path $selectedRoot 'packaging/pack_runtime.py') --out (Join-Path $selectedRoot 'packed') --wheelhouse $wheelhouse
if ($LASTEXITCODE -ne 0) { throw 'Connector runtime packing failed; no release without the packed runtime.' }
# The authenticated host brokers, built per pinned Revit / AutoCAD year
# from the snapshot's bridges/sources. They carry activation only with the
# broker review record (-BrokerReviewPath); setup refuses them otherwise.
$hostPayload = Join-Path $output 'hostpayload'
$revision = (& git -C $snapshot.SelectedCheckout rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0) { throw 'The source revision for the Revit add-in could not be read.' }
$reviewCheck = Join-Path $selectedRoot 'nodelang/host_artifact_review.py'
$bridgeArgs = @{ SourceRoot = (Join-Path $selectedRoot 'bridges/sources'); OutputRoot = $hostPayload; SourceRevision = $revision; BuildId = $BuildId; PinsPath = $hostApiPins }
if ($BrokerReviewPath) { $bridgeArgs.BrokerReviewPath = $BrokerReviewPath }
& (Join-Path $selectedRoot 'installer/build_host_bridges.ps1') @bridgeArgs
# Release check: the review must decide these exact bridge bytes, and every
# shipped Revit / AutoCAD year and the Max script must carry it.
$hostBrokersReviewed = $false
if ($BrokerReviewPath) {
    & $PythonPath -E -s $reviewCheck 'check' --index (Join-Path $hostPayload 'HOST_ARTIFACTS.json') `
        --review $BrokerReviewPath --revision $revision --bridges (Join-Path $selectedRoot 'bridges')
    if ($LASTEXITCODE -ne 0) { throw 'Release refused: a shipped host broker is unreviewed or the review does not decide this source.' }
    $hostBrokersReviewed = $true
} elseif (-not $candidate) {
    throw 'Release refused: a shipped host broker is unreviewed.'
}
$goosePayload = Join-Path $output 'goose-payload'
& $PythonPath -E -s (Join-Path $selectedRoot 'packaging/windows/stage_goose.py') $GooseBuildPath $goosePayload --archhub-rev $sourceRevision
if ($LASTEXITCODE -ne 0) { throw 'Pinned Goose staging failed; no installer was compiled.' }
$gooseManifest = [IO.File]::ReadAllText((Join-Path $goosePayload 'manifest.json')) | ConvertFrom-Json
if (-not $SpeechBuildPath -or -not (Test-Path -LiteralPath $SpeechBuildPath -PathType Container)) {
    throw 'Supply the speech build folder (speech-parts.yml artifact, unpacked) via -SpeechBuildPath; no installer was compiled.'
}
$speechPayload = Join-Path $output 'speech-payload'
& $PythonPath -E -s (Join-Path $selectedRoot 'packaging/windows/stage_speech.py') (Resolve-Path -LiteralPath $SpeechBuildPath).Path $speechPayload
if ($LASTEXITCODE -ne 0) { throw 'The speech build differs from its pins; no installer was compiled.' }
$betterleaksPayload = Join-Path $output 'betterleaks-payload'
& $PythonPath -E -s (Join-Path $selectedRoot 'packaging/windows/stage_betterleaks.py') $betterleaksPayload
if ($LASTEXITCODE -ne 0) { throw 'Pinned Betterleaks fetch failed; no installer was compiled.' }
$betterleaksPin = Join-Path $selectedRoot 'packaging/windows/betterleaks-pin.json'
$betterleaksRows = @(Get-BetterleaksPayload $betterleaksPin $betterleaksPayload)
if ($betterleaksRows.Count -ne 1 -or $betterleaksRows[0] -cnotmatch '^runtime/betterleaks/betterleaks.exe\t[0-9a-f]{64}$') {
    throw 'Betterleaks payload check did not list runtime/betterleaks/betterleaks.exe with the pinned hash.'
}
$betterleaksManifest = [IO.File]::ReadAllText((Join-Path $betterleaksPayload 'manifest.json')) | ConvertFrom-Json
foreach ($name in 'site.zip', 'stdlib.zip', 'stamp.json') {
    if (-not (Test-Path -LiteralPath (Join-Path $selectedRoot "packed/$name") -PathType Leaf)) {
        throw "The installer snapshot lacks packed/$name; no installer was compiled."
    }
}
# STUDIOPERF: bake the agent command catalogue into the installed nodelang, keyed on the staged sources and the
# packed MCP version, so a cold start reads it instead of importing MCP. Acceleration only: a failed bake leaves the
# app to build it on first start, so it never fails the release.
# Isolated (-E -s: no PYTHON* variables, no user site), paths passed explicitly, bounded at 120 s.
$bakeSourcePaths = @($selectedRoot)
if ($RuntimePythonPath -eq $PythonPath) { $bakeSourcePaths = @((Join-Path $selectedRoot 'packed/site.zip'), $selectedRoot) }
$bakePaths = ConvertTo-Json -InputObject $bakeSourcePaths -Compress
$bakeCode = "import json,sys; sys.path[:0]=json.loads(sys.argv[1]); from nodelang.command_registry import bake_catalogue; bake_catalogue()"
try {
    $bake = [Diagnostics.ProcessStartInfo]::new($PythonPath)
    foreach ($argument in '-E', '-s', '-B', '-c', $bakeCode, $bakePaths) { $bake.ArgumentList.Add($argument) }
    $bake.UseShellExecute = $false
    $bake.CreateNoWindow = $true
    $baking = [Diagnostics.Process]::Start($bake)
    if (-not $baking.WaitForExit(120000)) {
        $baking.Kill($true)
        Write-Warning 'Agent command catalogue bake exceeded 120 s and was stopped; the app builds it on first start.'
    } elseif ($baking.ExitCode -ne 0) {
        Write-Warning 'Agent command catalogue was not baked; the app builds it on first start.'
    }
} catch {
    Write-Warning "Agent command catalogue was not baked ($_); the app builds it on first start."
}
# A stopped bake can leave its unique temporary; it never enters the payload.
Get-ChildItem -LiteralPath (Join-Path $selectedRoot 'nodelang') -Filter '.agent-commands-*.tmp' -File -ErrorAction SilentlyContinue |
    Remove-Item -Force -ErrorAction SilentlyContinue
$preflightOutput = Join-Path $output 'preflight'
& $PythonPath -I -B (Join-Path $selectedRoot 'packaging/preflight_imports.py') --source $selectedRoot --output $preflightOutput
if ($LASTEXITCODE -ne 0) { throw 'Preflight import closure generation failed; no installer was compiled.' }
# Exact installed product inventory, after generated Studio and gated host payloads exist.
$installedManifest = Join-Path $output 'installed-source-manifest.tsv'
& $PythonPath -B (Join-Path $selectedRoot 'nodelang/host_addin_retarget.py') --manifest $selectedRoot $hostPayload $installedManifest
if ($LASTEXITCODE -ne 0) { throw 'Installed source manifest generation failed.' }
# Every bridges/<name> folder nodelang opens at runtime must be in the payload (build b0fad45 shipped no bridges/whatsapp).
& $PythonPath -B (Join-Path $selectedRoot 'nodelang/host_addin_retarget.py') --check-bridges $selectedRoot $installedManifest
if ($LASTEXITCODE -ne 0) { throw 'A bridges folder the app opens at runtime is missing from the installed payload; no installer was compiled.' }
if (-not ([IO.File]::ReadAllLines($installedManifest) -ccontains "runtime/hooks/codex_hook_launcher.exe`t$hookLauncherSha")) {
    throw 'The installed source manifest does not list the packaged hook launcher with its sha256.'
}
$installedManifestSha = (Get-FileHash -LiteralPath $installedManifest -Algorithm SHA256).Hash.ToLowerInvariant()
if (-not $candidate) {
    $hostChecker = Join-Path $selectedRoot 'packaging/windows/check_update_offer.py'
    $checkHostCoverage = 'import runpy,sys; from pathlib import Path; runpy.run_path(sys.argv[1])[sys.argv[4]](Path(sys.argv[2]),sys.argv[3])'
    & $PythonPath -E -s -B -c $checkHostCoverage $hostChecker $installedManifest $BuildId check_host_payloads
    if ($global:LASTEXITCODE -ne 0) { throw 'Stable release native host coverage failed; no installer was compiled.' }
}
& $compiler "/DInstalledManifestPath=$installedManifest" "/DInstalledManifestSha256=$installedManifestSha" "/DBuildId=$BuildId" "/DRequirementsSha256=$requirementsSha" "/DBuildMetadataPath=$buildMetadataPath" "/DNodeRuntimePath=$node" "/DNodeLicensePath=$nodeLicense" "/DGoosePayloadPath=$goosePayload" "/DBetterleaksPayloadPath=$betterleaksPayload" "/DSpeechPayloadPath=$speechPayload" "/DCompilerPayloadPath=$(Join-Path $selectedRoot 'runtime/acompiler')" "/DHookLauncherPath=$(Join-Path $selectedRoot 'runtime/hooks')" "/DWheelhousePath=$wheelhouse" "/DHostPayloadPath=$hostPayload" "/DPreflightFilesPath=$(Join-Path $preflightOutput 'preflight-files.iss')" "/DPreflightCodePath=$(Join-Path $preflightOutput 'preflight-code.iss')" "/O$output" $installer
if ($LASTEXITCODE -ne 0) { throw "Selected installer compilation failed with exit code $LASTEXITCODE." }
if ((Get-FileHash -LiteralPath $node -Algorithm SHA256).Hash.ToLowerInvariant() -cne $nodeRuntimeSha) {
    throw 'Node runtime changed during installer compilation; retain artifact for inspection only.'
}

& $node --max-old-space-size=256 $studioCompiler --check
if ($LASTEXITCODE -ne 0) { throw 'Studio output changed during installer compilation.' }
& $PythonPath $compilerPackager --root $selectedRoot --verify
if ($LASTEXITCODE -ne 0 -or (Get-FileHash -LiteralPath $compilerProvenance -Algorithm SHA256).Hash.ToLowerInvariant() -cne $compilerProvenanceSha) {
    throw 'ACOMPILER runtime/provenance changed during installer compilation.'
}
if ((Get-FileHash -LiteralPath $hookLauncher -Algorithm SHA256).Hash.ToLowerInvariant() -cne $hookLauncherSha -or
    (Get-FileHash -LiteralPath $hookProvenance -Algorithm SHA256).Hash.ToLowerInvariant() -cne $hookProvenanceSha) {
    throw 'Codex hook launcher or its provenance changed during installer compilation.'
}
$candidateClock.Start()
Assert-BuildSnapshot $snapshot
$finalStudioBuild = Read-StudioBuild
if ($finalStudioBuild.Sha256 -cne $studioBuild.Sha256) { throw 'Studio build manifest changed during installer compilation.' }
if ((Get-FileHash -LiteralPath $buildMetadataPath -Algorithm SHA256).Hash.ToLowerInvariant() -cne $buildMetadataSha) {
    throw 'Installed build ordering metadata changed during installer compilation.'
}
$candidateClock.Stop()
$assetName = 'ArchHub-Setup-0.exe'
$assetPath = Join-Path $output $assetName
if (-not (Test-Path -LiteralPath $assetPath -PathType Leaf)) {
    throw 'Compiler did not produce the exact updater asset.'
}
Assert-PlainAncestors $assetPath
$assetSha = (Get-FileHash -LiteralPath $assetPath -Algorithm SHA256).Hash.ToLowerInvariant()
if ($candidate) {
    $metadata = [ordered]@{
        format = 1
        kind = 'local_candidate'
        build_id = $BuildId
        built_at = $builtAt
        build_metadata_sha256 = $buildMetadataSha
        payload_manifest = 'candidate-manifest.tsv'
        payload_manifest_sha256 = $candidate.Sha256
        source_base_revision = $sourceRevision
        payload_files = $candidate.Rows.Count
        payload_bytes = $candidate.TotalBytes
        requirements_sha256 = $requirementsSha
        acompiler_provenance_sha256 = $compilerProvenanceSha
        acompiler_executable_sha256 = $compilerPayload.executable_sha256
        acompiler_source_sha256 = $compilerPayload.source_sha256
        hook_launcher_sha256 = $hookLauncherSha
        hook_launcher_provenance_sha256 = $hookProvenanceSha
        betterleaks_version = $betterleaksManifest.version
        betterleaks_sha256 = $betterleaksManifest.archive_sha256
        betterleaks_executable_sha256 = $betterleaksManifest.executable_sha256
        goose_source_commit = $gooseManifest.source_commit
        goose_executable_sha256 = $gooseManifest.executable_sha256
        studio_manifest = 'studio-build.json'
        studio_manifest_sha256 = $studioBuild.Sha256
        studio_files = $studioBuild.Files
        studio_bytes = $studioBuild.TotalBytes
        studio_node_version = $nodeVersion
        asset_name = $assetName
        asset_sha256 = $assetSha
        asset_bytes = (Get-Item -LiteralPath $assetPath).Length
        installation_boundary = 'Build only. The installer retains the real application AppId, registry and shortcuts. It is not an isolated-install fixture. Installing requires the reviewed activation of the real application.'
        acceptance = 'Exact reviewed source bytes compiled; no installed behavior, public release or product-completion claim.'
        host_brokers = $(if ($hostBrokersReviewed) { 'reviewed: setup activates them' } else { 'unreviewed: setup activates no host broker' })
    }
    [IO.File]::WriteAllText((Join-Path $output 'candidate.json'), ($metadata | ConvertTo-Json) + "`n", $utf8)
    [IO.File]::WriteAllText((Join-Path $output 'candidate-status.txt'), "COMPILED LOCAL CANDIDATE: build only; installation and runtime acceptance remain open.`n", $utf8)
    Write-Output "Built local candidate $assetName with BUILD_ID $BuildId. Nothing installed or published."
} else {
$metadata = [ordered]@{
    format = 1
    build_id = $BuildId
    built_at = $builtAt
    build_metadata_sha256 = $buildMetadataSha
    source_revision = $sourceRevision
    requirements_sha256 = $requirementsSha
    acompiler_provenance_sha256 = $compilerProvenanceSha
    acompiler_executable_sha256 = $compilerPayload.executable_sha256
    acompiler_source_sha256 = $compilerPayload.source_sha256
    hook_launcher_sha256 = $hookLauncherSha
    hook_launcher_provenance_sha256 = $hookProvenanceSha
    betterleaks_version = $betterleaksManifest.version
    betterleaks_sha256 = $betterleaksManifest.archive_sha256
    betterleaks_executable_sha256 = $betterleaksManifest.executable_sha256
    goose_source_commit = $gooseManifest.source_commit
    goose_executable_sha256 = $gooseManifest.executable_sha256
    payload_manifest = $sourceManifestName
    payload_manifest_sha256 = $snapshot.Sha256
    payload_files = $snapshot.Rows.Count
    payload_bytes = $snapshot.TotalBytes
    studio_manifest = 'studio-build.json'
    studio_manifest_sha256 = $studioBuild.Sha256
    studio_files = $studioBuild.Files
    studio_bytes = $studioBuild.TotalBytes
    studio_node_version = $nodeVersion
    asset_name = $assetName
    asset_sha256 = $assetSha
    asset_bytes = (Get-Item -LiteralPath $assetPath).Length
    installed_source_manifest_sha256 = $installedManifestSha
    broker_review_sha256 = (Get-FileHash -LiteralPath $BrokerReviewPath -Algorithm SHA256).Hash.ToLowerInvariant()
}
[IO.File]::WriteAllText((Join-Path $output 'release.json'), ($metadata | ConvertTo-Json) + "`n", $utf8)
$notes = @(
    "## Build",
    "BUILD_ID: $BuildId",
    "BUILT_AT: $builtAt",
    "SHA256 ${assetName}: $assetSha",
    "SOURCE_REVISION: $sourceRevision",
    "REQUIREMENTS_SHA256: $requirementsSha"
)
[IO.File]::WriteAllText((Join-Path $output 'release-notes.md'), ($notes -join "`n") + "`n", $utf8)
[IO.File]::WriteAllText((Join-Path $output $statusName), "COMPILED: source snapshot and Studio output reconciled; nothing installed or published.`n", $utf8)
if ($env:GITHUB_ACTIONS) {
    # The workflow's contents:write job publishes this exact retained artifact.
    Write-Output "Built $assetName with BUILD_ID $BuildId; automatic workflow publication follows."
} elseif ($BuildOnly) {
    Write-Output "Built stable artifact $assetName with BUILD_ID $BuildId. Nothing installed or published."
} else {
    # A reviewed local release must not end at a file the founder installs by
    # hand. Use the same reconciler/publisher as CI; candidates never enter here.
    & (Join-Path $selectedRoot 'packaging/windows/publish_release.ps1') `
        -ReleaseDirectory $output -ExpectedSourceRevision $sourceRevision -PythonPath $PythonPath -DryRun
    & (Join-Path $selectedRoot 'packaging/windows/publish_release.ps1') `
        -ReleaseDirectory $output -ExpectedSourceRevision $sourceRevision -PythonPath $PythonPath
    [IO.File]::WriteAllText((Join-Path $output $statusName), "PUBLISHED: exact reviewed release promoted and read back through the installed updater.`n", $utf8)
}
}
} catch {
    if ($buildOutputCreated) {
        try {
            [IO.File]::WriteAllText((Join-Path $output $statusName),
                "FAILED: partial source/build output retained for inspection. Do not install or publish.`n", $utf8)
        } catch { Write-Warning "Could not record build failure status at $output" }
        Write-Warning "Failed build output retained at $output; no source or previous artifact was removed."
    }
    throw
}
