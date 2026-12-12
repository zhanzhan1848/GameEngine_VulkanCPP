# Optional CI diagnostics. Never export event messages, paths or unrelated faults.
param(
    [Parameter(Mandatory)][string]$Player,
    [Parameter(Mandatory)][datetime]$StartUtc,
    [Parameter(Mandatory)][datetime]$EndUtc
)
$ErrorActionPreference = 'Stop'
$start = $StartUtc.ToUniversalTime()
$end = $EndUtc.ToUniversalTime()
$result = [ordered]@{ status='unavailable'; start_utc=$start.ToString('o'); end_utc=$end.ToString('o'); faults=@() }

# Windows forbids double quotes in file names. Use them for the XPath literal
# so an apostrophe in the checkout path need not weaken the native filter.
if ($end -lt $start -or $Player.Contains('"') -or $Player -notmatch '^(?:[a-z]:\\|\\\\).+\\PrimalPlayer\.exe$') {
    $result.status = 'invalid_scope'
} elseif (-not (Get-Command Get-WinEvent -ErrorAction SilentlyContinue)) {
    $result.status = 'unsupported'
} else {
    $query = @"
*[System[Provider[@Name='Application Error'] and EventID=1000 and TimeCreated[@SystemTime >= '$($result.start_utc)' and @SystemTime <= '$($result.end_utc)']] and EventData[Data[@Name='AppPath']="$Player"]]
"@
    try {
        $events = Get-WinEvent -LogName Application -FilterXPath $query -ErrorAction Stop
        foreach ($event in $events) {
            $time = $event.TimeCreated.ToUniversalTime()
            if ($event.Id -ne 1000 -or $event.ProviderName -cne 'Application Error' -or
                $time -lt $start -or $time -gt $end) { continue }
            $data = @{}
            foreach ($field in ([xml]$event.ToXml()).Event.EventData.Data) {
                $data[$field.Name] = $field.InnerText
            }
            if (-not [string]::Equals($data.AppPath, $Player, [StringComparison]::OrdinalIgnoreCase)) { continue }
            $result.faults += [ordered]@{
                time_utc = $time.ToString('o')
                ProcessId = if ($data.ProcessId -match '^(?:0x[0-9a-f]{1,8}|[0-9]{1,10})$') { [uint32]$data.ProcessId }
                ModuleName = ($data.ModuleName -split '[\\/]')[-1]
                ModuleVersion = if ($data.ModuleVersion -match '^[0-9.]+$') { $data.ModuleVersion }
                ExceptionCode = if ($data.ExceptionCode -match '^(?:0x)?[0-9a-f]{8}$') { $data.ExceptionCode }
                FaultingOffset = if ($data.FaultingOffset -match '^(?:0x)?[0-9a-f]{1,16}$') { $data.FaultingOffset }
            }
        }
        $result.status = if ($result.faults.Count) { 'matched' } else { 'no_match' }
    } catch {
        if ($_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*') {
            $result.status = 'no_match'
        } elseif ($_.Exception -is [UnauthorizedAccessException] -or
                  $_.CategoryInfo.Category -in 'PermissionDenied','SecurityError') {
            $result.status = 'permission_denied'
        }
        # Keep the default unavailable status for other errors. Never retry
        # with a broader filter or publish the exception's event text.
    }
}
$result
