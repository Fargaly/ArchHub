# Repair ArchHub (the Start-menu entry ArchHub.iss writes): re-run the Setup of the build installed NOW, with no Python.
# The in-app path is Home's Reinstall ArchHub (quiet_update.stage_repair); this one serves an install whose Python or
# Studio cannot start. Same rules: the installed BUILD_ID names the build, that build's own GitHub release.json gives
# the installer SHA-256, the cached updates\ArchHub-Setup-0.exe is used only when its bytes hash to it (never by
# name), otherwise the build's asset is downloaded and verified. Then the updater's quiet Setup flags. Any mismatch
# refuses with a plain cause and runs nothing.
param([string]$AppDir = '', [string]$StateDir = '')
# A pwsh 7 parent hands down its own module folders first; Windows PowerShell 5.1 then cannot load Get-FileHash.
# This PowerShell's own defaults, whatever started it (its children, Setup included, inherit them).
# A folder Windows cannot name (no Documents in an isolated profile) is left out, never an empty entry.
$env:PSModulePath = @(@([Environment]::GetFolderPath('MyDocuments'), $env:ProgramFiles) | Where-Object { $_ } |
                      ForEach-Object { "$_\WindowsPowerShell\Modules" }) + "$PSHOME\Modules" -join ';'
$ErrorActionPreference = 'Stop'
$AssetName = 'ArchHub-Setup-0.exe'
$ReleaseBase = 'https://github.com/Fargaly/ArchHub/releases/download'

function Get-RepairUrl([string]$Url, [string]$OutFile = '') {
    # One HTTPS GET. Tests replace this function; nothing else reaches the network.
    $ProgressPreference = 'SilentlyContinue'
    if ($OutFile) { Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $OutFile -TimeoutSec 300 | Out-Null; return }
    [Text.Encoding]::UTF8.GetString((Invoke-WebRequest -UseBasicParsing -Uri $Url -TimeoutSec 30).RawContentStream.ToArray())
}

function Invoke-RepairSetup([string]$Installer, [string[]]$Arguments) {
    (Start-Process -FilePath $Installer -ArgumentList $Arguments -Wait -PassThru -WindowStyle Hidden).ExitCode
}

function Get-RepairBlockers([string]$AppDir) {
    # A running ArchHub holds its files; Setup with /NOCLOSEAPPLICATIONS would fail half way.
    $root = [IO.Path]::GetFullPath($AppDir).TrimEnd('\') + '\'
    @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($root, [StringComparison]::OrdinalIgnoreCase) })
}

function Get-RepairSha([string]$Path) { (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() }

function Repair-ArchHub([string]$AppDir, [string]$StateDir) {
    $buildFile = Join-Path $AppDir 'BUILD_ID'
    $build = if (Test-Path -LiteralPath $buildFile -PathType Leaf) { (Get-Content -LiteralPath $buildFile -Raw).Trim() } else { '' }
    if ($build -notmatch '^[A-Za-z0-9._-]{1,128}$') { throw 'Reinstall refused: this install has no build identity (BUILD_ID).' }
    $tag = "build-$build"
    try { $record = Get-RepairUrl "$ReleaseBase/$([uri]::EscapeDataString($tag))/release.json" | ConvertFrom-Json }
    catch { throw "Reinstall refused: the release record of $tag could not be read ($($_.Exception.Message))." }
    $sha, $hook = [string]$record.asset_sha256, $record.hook_launcher_sha256
    $bytes = $record.asset_bytes
    $sized = ($bytes -is [int] -or $bytes -is [long]) -and $bytes -gt 0
    if (($record.build_id -cne $build) -or ($record.asset_name -cne $AssetName) -or ($sha -notmatch '^[0-9a-fA-F]{64}$') -or
        (-not $sized) -or ($null -ne $hook -and $hook -cnotmatch '^[0-9a-f]{64}$')) {
        throw "Reinstall refused: the release record of $tag is incomplete."
    }
    $sha = $sha.ToLowerInvariant()
    $blockers = @(Get-RepairBlockers $AppDir)
    if ($blockers.Count) { throw "Reinstall refused: ArchHub is still running ($($blockers[0].Name)). Quit ArchHub, then choose Repair ArchHub again." }
    $updates = Join-Path $StateDir 'updates'
    $installer = Join-Path $updates $AssetName
    if (-not (Test-Path -LiteralPath $installer -PathType Leaf) -or (Get-RepairSha $installer) -cne $sha) {
        # Downloaded beside the updater's package, never over it: its staged.json still describes those bytes.
        $folder = Join-Path $updates 'repair'
        New-Item -ItemType Directory -Force -Path $folder | Out-Null
        $installer = Join-Path $folder $AssetName
        $part = "$installer.part"
        try {
            try { Get-RepairUrl "$ReleaseBase/$([uri]::EscapeDataString($tag))/$AssetName" $part }
            catch { throw "Reinstall refused: the installer of $tag could not be downloaded ($($_.Exception.Message))." }
            if ((Get-RepairSha $part) -cne $sha) { throw "Reinstall refused: the downloaded installer of $tag does not match its release SHA-256." }
            Move-Item -LiteralPath $part -Destination $installer -Force
        } finally {
            if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part -Force }
        }
    }
    $log = Join-Path $updates 'setup.log'
    # quiet_update.apply_staged's flags; Setup run by hand owns its own connector drain (setup_admission).
    $arguments = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/NOCLOSEAPPLICATIONS', '/NORESTARTAPPLICATIONS',
                   '/SP-', "/LOG=`"$log`"", "/DIR=`"$AppDir`"")
    $code = Invoke-RepairSetup $installer $arguments
    if ($code -ne 0) { throw "Reinstall failed: Setup exited $code. Its log: $log" }
    if ((Get-Content -LiteralPath $buildFile -Raw).Trim() -cne $build) { throw "Reinstall failed: Setup did not leave build $build installed." }
    if ($hook) {
        $launcher = Join-Path $AppDir 'runtime\hooks\codex_hook_launcher.exe'
        if (-not (Test-Path -LiteralPath $launcher -PathType Leaf) -or (Get-RepairSha $launcher) -cne $hook) {
            throw "Reinstall failed: the installed hook launcher does not match build $build's release."
        }
    }
    $build
}

if ($MyInvocation.InvocationName -ne '.') {
    $local = if ($env:LOCALAPPDATA) { $env:LOCALAPPDATA } else { Join-Path $env:USERPROFILE 'AppData\Local' }
    if (-not $AppDir) { $AppDir = Join-Path $local 'ArchHub' }
    if (-not $StateDir) { $StateDir = if ($env:ARCHHUB_STATE_DIR) { $env:ARCHHUB_STATE_DIR } else { $AppDir } }
    Add-Type -AssemblyName System.Windows.Forms
    try {
        $build = Repair-ArchHub $AppDir $StateDir
        Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\wscript.exe') -ArgumentList "`"$(Join-Path $AppDir 'ArchHub.vbs')`""
        [Windows.Forms.MessageBox]::Show("ArchHub build $build was reinstalled.", 'Repair ArchHub') | Out-Null
    } catch {
        [Windows.Forms.MessageBox]::Show($_.Exception.Message, 'Repair ArchHub') | Out-Null
        exit 1
    }
}
