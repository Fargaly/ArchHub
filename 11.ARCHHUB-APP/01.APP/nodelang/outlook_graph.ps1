# Physical transport only. Fixed endpoints; category writes are explicit.
# The Microsoft SDK retains tokens in its protected CurrentUser cache, never here.
param([switch]$InteractiveSignIn, [switch]$CategoryAccess, [switch]$MeetingAccess)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
function Emit($value) { $value | ConvertTo-Json -Depth 12 -Compress }
try {
    $request = if ($InteractiveSignIn) { @{operation='connect'} } else { [Console]::In.ReadToEnd() | ConvertFrom-Json }
    $operation = [string]$request.operation
    if ($operation -notin @('prerequisites', 'status', 'setup_runtime', 'connect', 'inbox', 'disconnect', 'categories', 'categorize', 'meeting_transcripts', 'meeting_transcript')) {
        Emit @{ok=$false;state='unsupported';reason='Unsupported operation';out=@()}; exit
    }
    if ($PSVersionTable.PSVersion.Major -lt 7) {
        Emit @{ok=$false;state='dependency-missing';reason='PowerShell 7 is required for Microsoft Graph';out=@()}; exit
    }
    if ($operation -eq 'setup_runtime') {
        # No SDK import, account access or sign-in here. Gallery's version-specific
        # SHA512 authenticates the archive; every saved payload file is compared to it.
        $name = 'Microsoft.Graph.Authentication'
        $version = '2.39.0'
        $stage = Join-Path ([IO.Path]::GetTempPath()) ('archhub-graph-' + [guid]::NewGuid().ToString('N'))
        $mutex = [Threading.Mutex]::new($false, 'Local\ArchHubGraphAuthentication2390')
        $locked = $false
        try {
            try { $locked = $mutex.WaitOne(150000) }
            catch [Threading.AbandonedMutexException] { $locked = $true }
            if (-not $locked) { throw 'Pinned Graph runtime setup is already running' }
            if (-not (Get-Module -ListAvailable $name | Where-Object Version -eq $version)) {
                $repo = Get-PSRepository -Name PSGallery
                if ($repo.SourceLocation.TrimEnd('/') -ne 'https://www.powershellgallery.com/api/v2') { throw 'Unexpected PSGallery source' }
                [IO.Directory]::CreateDirectory($stage) | Out-Null
                $metadata = Invoke-RestMethod "https://www.powershellgallery.com/api/v2/Packages(Id='$name',Version='$version')"
                $properties = $metadata.entry.properties
                if (-not $properties) { $properties = $metadata.properties }
                if ($properties.PackageHashAlgorithm -ne 'SHA512' -or -not $properties.PackageHash) { throw 'Gallery package hash unavailable' }
                $package = Join-Path $stage 'module.nupkg'
                Invoke-WebRequest "https://www.powershellgallery.com/api/v2/package/$name/$version" -OutFile $package -TimeoutSec 60
                $actual = [Convert]::ToBase64String([Security.Cryptography.SHA512]::HashData([IO.File]::ReadAllBytes($package)))
                if ($actual -cne [string]$properties.PackageHash) { throw 'Graph package hash mismatch' }
                Save-Module -Name $name -RequiredVersion $version -Repository PSGallery -Path $stage -Force -Confirm:$false
                $saved = Join-Path $stage "$name/$version"
                $manifest = Import-PowerShellDataFile (Join-Path $saved "$name.psd1")
                if ([string]$manifest.ModuleVersion -ne $version) { throw 'Graph module version mismatch' }
                $archive = [IO.Compression.ZipFile]::OpenRead($package)
                try {
                    $verified = 0
                    $hashes = @{}
                    foreach ($entry in $archive.Entries) {
                        if (-not $entry.Name -or $entry.FullName -match '^(_rels/|package/|\[Content_Types\]\.xml$)' -or $entry.FullName -like '*.nuspec') { continue }
                        $file = [IO.Path]::GetFullPath((Join-Path $saved $entry.FullName))
                        if (-not $file.StartsWith([IO.Path]::GetFullPath($saved) + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid Graph package path' }
                        $stream = $entry.Open()
                        try { $expected = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($stream)) }
                        finally { $stream.Dispose() }
                        if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -cne $expected) { throw 'Saved Graph payload hash mismatch' }
                        $hashes[$entry.FullName] = $expected
                        $verified++
                    }
                    if ($verified -lt 1) { throw 'Empty Graph package' }
                } finally { $archive.Dispose() }
                Install-Module -Name $name -RequiredVersion $version -Repository PSGallery -Scope CurrentUser -Force -Confirm:$false
                try {
                    $installed = Get-Module -ListAvailable $name | Where-Object Version -eq $version | Select-Object -First 1
                    if (-not $installed) { throw 'Pinned Graph module is not discoverable' }
                    foreach ($relative in $hashes.Keys) {
                        if ((Get-FileHash -LiteralPath (Join-Path $installed.ModuleBase $relative) -Algorithm SHA256).Hash -cne $hashes[$relative]) {
                            throw 'Installed Graph payload hash mismatch'
                        }
                    }
                } catch {
                    # This attempt created the previously absent version. Never leave
                    # a failed payload discoverable for the next status/import.
                    Uninstall-Module -Name $name -RequiredVersion $version -Force -Confirm:$false -ErrorAction Stop
                    throw
                }
            }
            if (-not (Get-Module -ListAvailable $name | Where-Object Version -eq $version)) { throw 'Pinned Graph module is not discoverable' }
            Emit @{ok=$true;state='runtime-ready';out=@()}
        } finally {
            if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
            if ($locked) { $mutex.ReleaseMutex() }
            $mutex.Dispose()
        }
        exit
    }
    if (-not (Get-Module -ListAvailable Microsoft.Graph.Authentication | Where-Object Version -eq '2.39.0')) {
        Emit @{ok=$false;state='dependency-missing';reason='Pinned Microsoft Graph runtime will be prepared on first use';out=@()}; exit
    }
    # Passive prerequisite discovery stops before importing the SDK or reading
    # an authentication context. It never signs in or contacts Microsoft.
    if ($operation -eq 'prerequisites') {
        Emit @{ok=$true;state='prerequisites-ready';reason='PowerShell 7 and Microsoft Graph Authentication 2.39.0 are available; sign in explicitly before mailbox work';out=@()}; exit
    }
    Import-Module Microsoft.Graph.Authentication -RequiredVersion 2.39.0
    if ($operation -eq 'connect') {
        if (-not $InteractiveSignIn) {
            Emit @{ok=$false;state='sign-in-required';reason='Use the explicit interactive sign-in window';out=@()}; exit
        }
        # User-facing device flow requires no hidden-window WAM handle and does
        # not change the user's global authentication preferences.
        $WarningPreference = 'Continue'
        $scopes = if ($CategoryAccess) { @('User.Read','Mail.ReadWrite','MailboxSettings.ReadWrite') } else { @('User.Read','Mail.ReadBasic') }
        if ($MeetingAccess) { $scopes += 'OnlineMeetingTranscript.Read.All' }
        Connect-MgGraph -Scopes $scopes -ContextScope CurrentUser -Environment Global -UseDeviceCode -NoWelcome -ClientTimeout 120 | Out-Null
    }
    $context = Get-MgContext
    if ($operation -eq 'disconnect') {
        if ($null -ne $context) { Disconnect-MgGraph | Out-Null }
        Emit @{ok=$true;state='disconnected';out=@()}; exit
    }
    if ($null -eq $context) {
        Emit @{ok=$false;state='sign-in-required';reason='Microsoft Graph sign-in required; an IMAP login does not grant access to Outlook category metadata';out=@()}; exit
    }
    if ($context.AuthType -ne 'Delegated' -or $context.Environment -ne 'Global') {
        Emit @{ok=$false;state='unsupported-context';reason='A delegated Global Microsoft mailbox session is required';out=@()}; exit
    }
    if ($operation -eq 'status') {
        Emit @{ok=$true;state='authenticated';account=$context.Account;transport='microsoft-graph';category_consent=('Mail.ReadWrite' -in $context.Scopes -and 'MailboxSettings.ReadWrite' -in $context.Scopes);meeting_consent=('OnlineMeetingTranscript.Read.All' -in $context.Scopes);mailbox_read_verified=$false;out=@()}; exit
    }
    if ('User.Read' -notin $context.Scopes -or -not (@('Mail.ReadBasic','Mail.Read','Mail.ReadWrite') | Where-Object { $_ -in $context.Scopes })) {
        Emit @{ok=$false;state='consent-required';reason='Microsoft consent for User.Read and Mail.ReadBasic is required';out=@()}; exit
    }
    $profile = Invoke-MgGraphRequest -Method GET -Uri 'https://graph.microsoft.com/v1.0/me?$select=id,mail,userPrincipalName' -OutputType PSObject
    $account = if ($profile.mail) { [string]$profile.mail } else { [string]$profile.userPrincipalName }
    if ($operation -eq 'connect') {
        Emit @{ok=$true;state='authenticated';account=$account;account_id=$profile.id;transport='microsoft-graph';mailbox_read_verified=$false;out=@()}; exit
    }
    if (-not $request.account -or ([string]$request.account -ine $account -and [string]$request.account -ine [string]$profile.userPrincipalName)) {
        Emit @{ok=$false;state='account-mismatch';reason='The signed-in mailbox does not match the requested account';out=@()}; exit
    }
    if ($operation -in @('meeting_transcripts','meeting_transcript')) {
        # Only transcripts Teams itself made: someone in the meeting started transcription and Teams told everyone.
        if ('OnlineMeetingTranscript.Read.All' -notin $context.Scopes) {
            Emit @{ok=$false;state='consent-required';reason='Explicit Microsoft consent to read Teams meeting transcripts is required';out=@()}; exit
        }
        if ($operation -eq 'meeting_transcripts') {
            $since = (Get-Date).ToUniversalTime().AddDays(-[int]$request.days).ToString('yyyy-MM-ddTHH:mm:ssZ')
            $listUri = "https://graph.microsoft.com/v1.0/me/onlineMeetings/getAllTranscripts(meetingOrganizerUserId='" + $profile.id + "',startDateTime=" + $since + ")"
            $found = Invoke-MgGraphRequest -Method GET -Uri $listUri -OutputType PSObject
            Emit @{ok=$true;state='transcripts-read';account=$account;out=@($found.value | Sort-Object createdDateTime -Descending | ForEach-Object { @{meeting_id=$_.meetingId;transcript_id=$_.id;created=$_.createdDateTime} })}; exit
        }
        $contentUri = 'https://graph.microsoft.com/v1.0/me/onlineMeetings/' + [Uri]::EscapeDataString([string]$request.meeting_id) + '/transcripts/' + [Uri]::EscapeDataString([string]$request.transcript_id) + '/content?$format=text/vtt'
        $answer = Invoke-MgGraphRequest -Method GET -Uri $contentUri -OutputType HttpResponseMessage
        Emit @{ok=$true;state='transcript-read';account=$account;vtt=$answer.Content.ReadAsStringAsync().Result;out=@()}; exit
    }
    if ($operation -in @('categories','categorize')) {
        if (-not (@('MailboxSettings.Read','MailboxSettings.ReadWrite') | Where-Object { $_ -in $context.Scopes })) {
            Emit @{ok=$false;state='consent-required';reason='Explicit Microsoft category consent is required';out=@()}; exit
        }
        $catalogUri = 'https://graph.microsoft.com/v1.0/me/outlook/masterCategories'
        $catalog = Invoke-MgGraphRequest -Method GET -Uri $catalogUri -OutputType PSObject
        if ($catalog.'@odata.nextLink') {
            Emit @{ok=$false;state='catalog-incomplete';reason='Category catalog exceeds this bounded operation';out=@()}; exit
        }
        if ($operation -eq 'categories') {
            Emit @{ok=$true;state='categories-read';account=$account;out=@($catalog.value | ForEach-Object { @{id=$_.id;name=$_.displayName;color=$_.color} })}; exit
        }
        if (-not $request.message_id -or -not $request.internet_message_id -or $null -eq $request.categories -or $null -eq $request.expected_categories) { throw 'Invalid category request' }
        $itemUri = 'https://graph.microsoft.com/v1.0/me/messages/' + [Uri]::EscapeDataString([string]$request.message_id)
        $selectUri = $itemUri + '?$select=id,internetMessageId,categories,parentFolderId,isRead,changeKey'
        $before = Invoke-MgGraphRequest -Method GET -Uri $selectUri -OutputType PSObject
        if ([string]$before.internetMessageId -cne [string]$request.internet_message_id) {
            Emit @{ok=$false;state='message-mismatch';reason='Internet message identity does not match';out=@()}; exit
        }
        $baseline = @($before.categories | Sort-Object -CaseSensitive)
        $expected = @($request.expected_categories | Sort-Object -CaseSensitive)
        if (($baseline | ConvertTo-Json -Compress) -cne ($expected | ConvertTo-Json -Compress)) {
            Emit @{ok=$false;state='category-conflict';reason='Categories changed since the caller read them';out=@()}; exit
        }
        $missing = @($request.categories | Where-Object { $_ -cnotin @($catalog.value.displayName) })
        if (-not $request.apply) {
            Emit @{ok=$true;state='preview';account=$account;message_id=$before.id;before=@($before.categories);after=@($request.categories);categories_to_create=$missing;out=@()}; exit
        }
        if ('Mail.ReadWrite' -notin $context.Scopes -or 'MailboxSettings.ReadWrite' -notin $context.Scopes) {
            Emit @{ok=$false;state='consent-required';reason='Mail.ReadWrite and MailboxSettings.ReadWrite are required';out=@()}; exit
        }
        $etag = [string]$before.'@odata.etag'
        if (-not $etag) { Emit @{ok=$false;state='version-unavailable';reason='No message version available for a conditional category write';out=@()}; exit }
        foreach ($name in $missing) {
            $body = @{displayName=$name;color='preset0'} | ConvertTo-Json -Compress
            Invoke-MgGraphRequest -Method POST -Uri $catalogUri -Body $body -ContentType 'application/json' | Out-Null
        }
        $body = @{categories=@($request.categories)} | ConvertTo-Json -Compress
        Invoke-MgGraphRequest -Method PATCH -Uri $itemUri -Headers @{'If-Match'=$etag} -Body $body -ContentType 'application/json' | Out-Null
        $after = Invoke-MgGraphRequest -Method GET -Uri $selectUri -OutputType PSObject
        $actual = @($after.categories | Sort-Object -CaseSensitive)
        $wanted = @($request.categories | Sort-Object -CaseSensitive)
        if (($actual | ConvertTo-Json -Compress) -cne ($wanted | ConvertTo-Json -Compress) -or $after.parentFolderId -cne $before.parentFolderId -or $after.isRead -ne $before.isRead -or $after.internetMessageId -cne $before.internetMessageId) {
            Emit @{ok=$false;state='verification-failed';reason='Category write needs reconciliation; do not retry blindly';out=@()}; exit
        }
        Emit @{ok=$true;state='category-write-verified';account=$account;message_id=$after.id;before=@($before.categories);after=@($after.categories);folder_preserved=$true;read_state_preserved=$true;out=@()}; exit
    }
    $count = [int]$request.count
    if ($count -lt 1 -or $count -gt 50) {
        Emit @{ok=$false;state='invalid-count';reason='Inbox count must be from 1 to 50';out=@()}; exit
    }
    $folder = if ($request.folder) { [string]$request.folder } else { 'inbox' }
    if ($folder -notin @('inbox','sentitems')) { throw 'Invalid folder' }
    $uri = 'https://graph.microsoft.com/v1.0/me/mailFolders/' + $folder + '/messages?$select=id,internetMessageId,categories,subject,from,receivedDateTime,isRead&$orderby=receivedDateTime%20desc&$top=' + $count
    $messages = Invoke-MgGraphRequest -Method GET -Uri $uri -OutputType PSObject
    $rows = @($messages.value | ForEach-Object {
        @{id=$_.id;internet_message_id=$_.internetMessageId;categories=@($_.categories);subject=$_.subject;sender=$_.from.emailAddress.name;sender_address=$_.from.emailAddress.address;received=$_.receivedDateTime;unread=(-not $_.isRead)}
    })
    Emit @{ok=$true;state='connected';account=$account;account_id=$profile.id;transport='microsoft-graph';out=$rows;has_more=[bool]$messages.'@odata.nextLink'}
} catch {
    # SDK exceptions can include private data. Do not serialize exception text.
    $state = if ($operation -eq 'categorize' -and $request.apply) { 'write-outcome-unknown' } else { 'request-failed' }
    Emit @{ok=$false;state=$state;reason='Graph request failed; verify account support and consent. Reconcile any attempted write before retrying';out=@()}
}
