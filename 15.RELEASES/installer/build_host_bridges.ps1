[CmdletBinding()]
param(
    # bridges/sources of the verified release snapshot (never a live checkout).
    [Parameter(Mandatory = $true)]
    [string]$SourceRoot,
    # New directory; receives bridges/revit/<year>/, bridges/autocad/<year>/ and HOST_ARTIFACTS.json.
    [Parameter(Mandatory = $true)]
    [string]$OutputRoot,
    # Source revision the host bridges were built from (40-64 lowercase hex).
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[0-9a-f]{40,64}$')]
    [string]$SourceRevision,
    # The independent custody review of THIS authenticated bridge source. Without
    # it the manifests say so and setup activates nothing
    # (nodelang/host_broker_installation.py, colleague_setup.register_max_startup);
    # this script never invents one.
    [string]$BrokerReviewPath,
    [string]$DotnetPath,
    # One path segment. DLLs land in bridges/<host>/<year>/<BuildId>/ so an
    # install never overwrites a DLL a running Revit or AutoCAD has loaded.
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^[A-Za-z0-9._-]{1,128}$')]
    [string]$BuildId,
    # packaging/windows/host-api-pins.json of the same snapshot: the host years
    # to build and the size and SHA-256 of each year's Autodesk API assemblies.
    [Parameter(Mandatory = $true)]
    [string]$PinsPath
)

# Build the authenticated host bridges once per host year in the committed host
# API pins, each against that year's own API assemblies (the installed ones, or
# the NuGet reference packages the projects fall back to), and write the index
# setup reads (HOST_ARTIFACTS.json):
#   revit.<year>   -> bridges/revit/<year>/ + host-artifacts.json, the
#                     archhub-host-artifacts/v1 manifest setup verifies before
#                     it registers the add-in for that year;
#   autocad.<year> -> bridges/autocad/<year>/AcadMCP.dll (+ deps), pinned; setup
#                     copies the verified closure into the user's
#                     ApplicationPlugins bundle when the review is present
#                     (nodelang/autocad_broker_installation.py);
#   max            -> the single startup script shipped at bridges/max/, pinned,
#                     deployed by setup only when the review is present.
# The host API pins come from PinsPath, never from this machine: the file is
# written from real installations by packaging/windows/write_host_api_pins.py.
$ErrorActionPreference = 'Stop'
$utf8 = [Text.UTF8Encoding]::new($false, $true)

$source = (Resolve-Path -LiteralPath $SourceRoot).Path
$output = [IO.Path]::GetFullPath($OutputRoot)
if (Test-Path -LiteralPath $output) { throw 'OutputRoot must be new.' }
if (-not $DotnetPath) {
    $DotnetPath = (Get-Command dotnet.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
}
$dotnet = (Resolve-Path -LiteralPath $DotnetPath).Path

$review = $null
$revitApiContracts = $null
if ($BrokerReviewPath) {
    $reviewFile = (Resolve-Path -LiteralPath $BrokerReviewPath).Path
    $review = [ordered]@{
        eligibility   = 'reviewed-authenticated-broker'
        review_sha256 = (Get-FileHash -LiteralPath $reviewFile -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    $revitApiContracts = (Get-Content -LiteralPath $reviewFile -Raw | ConvertFrom-Json).revit_api_contracts
}

function Get-Pin([string]$Path) {
    $item = Get-Item -LiteralPath $Path
    return [ordered]@{
        size   = [int64]$item.Length
        sha256 = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
    }
}

$pins = Get-Content -LiteralPath $PinsPath -Raw | ConvertFrom-Json
if ($pins.schema -cne 'archhub-host-api-pins/v1') { throw 'PinsPath is not a host API pins file.' }

# The committed pins of one host year. An installed assembly that no longer
# matches stops the build: the record is stale and must be written and committed
# again. A year whose program is not installed builds from the committed record.
function Get-HostApi($Row, [string]$HostDir, [string[]]$Names) {
    $result = [ordered]@{}
    foreach ($name in $Names) {
        $pin = $Row.$name
        if (-not ($pin.size -gt 0 -and $pin.sha256 -cmatch '^[0-9a-f]{64}$')) { throw "Host API pins lack $name for $HostDir." }
        $installed = Join-Path $HostDir $name
        if ((Test-Path -LiteralPath $installed -PathType Leaf) -and (Get-Pin $installed).sha256 -cne $pin.sha256) {
            throw "$installed differs from the committed host API pin; run write_host_api_pins.py and commit the result."
        }
        $result[$name] = [ordered]@{ size = [int64]$pin.size; sha256 = [string]$pin.sha256 }
    }
    return $result
}

function Get-Framework([int]$Year, [int]$LastNet48) {
    if ($Year -le 2020) { return 'net47' }
    if ($Year -le $LastNet48) { return 'net48' }
    # Autodesk 2027 hosts run on .NET 10: their API assemblies reference
    # System.Runtime 10.0, which a net8 build cannot compile against (CS1705).
    if ($Year -ge 2027) { return 'net10.0-windows' }
    return 'net8.0-windows'
}

# The compiler server can still hold a file of a finished build for a moment;
# a failed scratch delete must not fail the whole release.
function Remove-BuildScratch([string]$Path) {
    $target = [IO.Path]::GetFullPath($Path)
    if (-not $target.StartsWith($output + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Build cleanup escapes OutputRoot: $target"
    }
    for ($attempt = 1; $attempt -le 5; $attempt++) {
        try { Remove-Item -LiteralPath $Path -Recurse -Force -ErrorAction Stop; return }
        catch {
            if ($attempt -eq 1) { & $dotnet build-server shutdown *> $null }
            Start-Sleep -Seconds (2 * $attempt)
        }
    }
    Remove-Item -LiteralPath $Path -Recurse -Force
}

# One project built for one host year into $Payload, from a fresh copy so restore
# state for one framework never leaks into another.
function Build-Project([string]$Project, [string[]]$Properties, [string]$Payload, [string]$Work) {
    if (-not (Test-Path -LiteralPath $Work)) { Copy-Item -LiteralPath $source -Destination $Work -Recurse }
    & $dotnet restore (Join-Path $Work $Project) @Properties -v q
    if ($LASTEXITCODE -ne 0) { throw "Restore failed for $Project ($($Properties -join ' '))." }
    # No shared compiler / MSBuild node servers: they outlive the build and hold
    # the machine queue (run-heavy waits for every process the job started).
    & $dotnet build (Join-Path $Work $Project) --no-restore -c Release -nologo -v q @Properties -o $Payload -p:UseSharedCompilation=false -nodeReuse:false
    if ($LASTEXITCODE -ne 0) { throw "Build failed for $Project ($($Properties -join ' '))." }
}

function Get-Closure([string]$Payload, [string]$Relative) {
    # Only the loadable closure ships; build byproducts do not.
    # A just-compiled .pdb can stay open for a moment (antivirus, indexer), so each
    # byproduct gets ten one-second retries before the release fails on it.
    foreach ($byproduct in @(Get-ChildItem -LiteralPath $Payload -File | Where-Object { $_.Extension -in '.pdb', '.xml' })) {
        for ($attempt = 1; ; $attempt++) {
            try { Remove-Item -LiteralPath $byproduct.FullName -Force -ErrorAction Stop; break }
            catch [System.IO.IOException] {
                if ($attempt -ge 10) { throw }
                Start-Sleep -Seconds 1
            }
        }
    }
    return @(Get-ChildItem -LiteralPath $Payload -File | Where-Object { $_.Name -ne 'host-artifacts.json' } |
        Sort-Object Name | ForEach-Object {
            $pin = Get-Pin $_.FullName
            [ordered]@{ path = "$Relative/$($_.Name)"; size = $pin.size; sha256 = $pin.sha256 }
        })
}

New-Item -ItemType Directory -Path $output | Out-Null
$index = [ordered]@{
    schema = 'archhub-host-artifacts-index/v1'; source_revision = $SourceRevision
    revit = [ordered]@{}; autocad = [ordered]@{}; max = $null
}
$autodesk = Join-Path $env:ProgramFiles 'Autodesk'

foreach ($year in @($pins.revit.PSObject.Properties | ForEach-Object { [int]$_.Name } | Sort-Object)) {
    $hostDir = Join-Path $autodesk "Revit $year"
    $hostApi = Get-HostApi $pins.revit."$year" $hostDir @('RevitAPI.dll', 'RevitAPIUI.dll')
    $framework = Get-Framework $year 2024
    $work = Join-Path $output ".build-revit-$year"
    $folder = "bridges/revit/$year/$BuildId"
    $payload = Join-Path $output $folder
    New-Item -ItemType Directory -Path $payload -Force | Out-Null
    try {
        foreach ($project in 'revit_mcp_core/RevitMCPCore.csproj', 'revit_mcp/RevitMCP.csproj') {
            Build-Project $project @("-p:TargetFramework=$framework", "-p:RevitYear=$year", "-p:RevitInstallDir=$hostDir") $payload $work
        }
    } catch {
        # No admitted replacement: setup preserves this year's working registration.
        Write-Warning "Revit $year unsupported by this build; existing ArchHub registration will be kept: $_"
        if (Test-Path -LiteralPath $work) { Remove-BuildScratch $work }
        Remove-BuildScratch $payload
        continue
    }
    Remove-BuildScratch $work
    $manifest = [ordered]@{
        schema          = 'archhub-host-artifacts/v1'
        source_revision = $SourceRevision
        host            = 'revit'
        host_version    = "$year"
        assembly        = "$folder/RevitMCP.dll"
        files           = (Get-Closure $payload $folder)
        host_api        = $hostApi
    }
    if ($review) {
        $manifest.runtime_closure_reviewed = $true
        $manifest.activation = $review
        # Copy only the independent review's explicit compatibility decision.
        # Never derive admission from the build machine's patch version.
        $contract = if ($revitApiContracts) { $revitApiContracts.PSObject.Properties["$year"] } else { $null }
        if ($contract) { $manifest.host_api_contract = $contract.Value }
    }
    $manifestPath = Join-Path $output "bridges/revit/$year/host-artifacts.json"
    [IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 6) + "`n", $utf8)
    $index.revit["$year"] = [ordered]@{
        manifest  = "bridges/revit/$year/host-artifacts.json"
        sha256    = (Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash.ToLowerInvariant()
        framework = $framework
        reviewed  = [bool]$review
    }
}

foreach ($year in @($pins.autocad.PSObject.Properties | ForEach-Object { [int]$_.Name } | Sort-Object)) {
    $hostDir = Join-Path $autodesk "AutoCAD $year"
    $hostApi = Get-HostApi $pins.autocad."$year" $hostDir @('acmgd.dll', 'acdbmgd.dll', 'accoremgd.dll')
    $framework = Get-Framework $year 2024
    $work = Join-Path $output ".build-autocad-$year"
    $folder = "bridges/autocad/$year/$BuildId"
    $payload = Join-Path $output $folder
    New-Item -ItemType Directory -Path $payload -Force | Out-Null
    Build-Project 'acad_mcp/AcadMCP.csproj' @("-p:TargetFramework=$framework", "-p:AcadYear=$year", "-p:AcadInstallDir=$hostDir") $payload $work
    Remove-BuildScratch $work
    $index.autocad["$year"] = [ordered]@{
        assembly  = "$folder/AcadMCP.dll"
        files     = (Get-Closure $payload $folder)
        host_api  = $hostApi
        framework = $framework
        reviewed  = [bool]$review
        registration = 'user ApplicationPlugins bundle (nodelang/autocad_broker_installation.py)'
    }
    if ($review) { $index.autocad["$year"].activation = $review }
}

$maxScript = Join-Path $source 'max_mcp/max_mcp_startup.py'
$index.max = [ordered]@{
    script   = 'bridges/max/max_mcp_startup.py'
    sha256   = (Get-FileHash -LiteralPath $maxScript -Algorithm SHA256).Hash.ToLowerInvariant()
    reviewed = [bool]$review
}
if ($review) { $index.max.activation = $review }

[IO.File]::WriteAllText((Join-Path $output 'HOST_ARTIFACTS.json'), ($index | ConvertTo-Json -Depth 8) + "`n", $utf8)
Write-Output ("Revit add-in built for: " + (($index.revit.Keys | Sort-Object) -join ', '))
Write-Output ("AutoCAD add-in built for: " + (($index.autocad.Keys | Sort-Object) -join ', '))
