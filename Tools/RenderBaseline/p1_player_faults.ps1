# Optional CI diagnostics. Never export event messages, paths or unrelated faults.
param(
    [Parameter(Mandatory)][string]$Player,
    [Parameter(Mandatory)][datetime]$StartUtc,
    [Parameter(Mandatory)][datetime]$EndUtc
)
$ErrorActionPreference = 'Stop'
$start = $StartUtc.ToUniversalTime()
$end = $EndUtc.ToUniversalTime()
$result = [ordered]@{
    status='unavailable'; stage='scope'; exception_type=$null
    start_utc=$start.ToString('o'); end_utc=$end.ToString('o'); faults=@()
}

# Windows forbids double quotes in file names. Use them for the XPath literal
# so an apostrophe in the checkout path need not weaken the native filter.
if ($end -lt $start -or $Player.Contains('"') -or $Player -notmatch '^(?:[a-z]:\\|\\\\).+\\PrimalPlayer\.exe$') {
    $result.status = 'invalid_scope'
} elseif (-not (Get-Command Get-WinEvent -ErrorAction SilentlyContinue)) {
    $result.stage = 'lookup'
    $result.status = 'unsupported'
} else {
    $query = @"
*[System[Provider[@Name='Application Error'] and EventID=1000 and TimeCreated[@SystemTime >= '$($result.start_utc)' and @SystemTime <= '$($result.end_utc)']] and EventData[Data[@Name='AppPath']="$Player"]]
"@
    try {
        $result.stage = 'query'
        $records = Get-WinEvent -LogName Application -FilterXPath $query -ErrorAction Stop
        foreach ($record in $records) {
            $result.stage = 'decode'
            $time = $record.TimeCreated.ToUniversalTime()
            if ($record.Id -ne 1000 -or $record.ProviderName -cne 'Application Error' -or
                $time -lt $start -or $time -gt $end) { continue }
            $data = @{}
            foreach ($field in ([xml]$record.ToXml()).Event.EventData.Data) {
                $data[$field.Name] = $field.InnerText
            }
            if (-not [string]::Equals($data.AppPath, $Player, [StringComparison]::OrdinalIgnoreCase)) { continue }
            $module = ($data.ModuleName -split '[\\/]')[-1]
            $result.faults += [ordered]@{
                time_utc = $time.ToString('o')
                ProcessId = if ($data.ProcessId -match '^(?:0x[0-9a-f]{1,8}|[0-9]{1,10})$') { [uint32]$data.ProcessId }
                ModuleName = if ($module -match '^[a-z0-9_+ .()-]{1,240}\.(?:dll|exe|drv)$') { $module }
                ModuleVersion = if ($data.ModuleVersion -match '^[0-9.]+$') { $data.ModuleVersion }
                ExceptionCode = if ($data.ExceptionCode -match '^(?:0x)?[0-9a-f]{8}$') { $data.ExceptionCode }
                FaultingOffset = if ($data.FaultingOffset -match '^(?:0x)?[0-9a-f]{1,16}$') { $data.FaultingOffset }
            }
        }
        $result.status = if ($result.faults.Count) { 'matched' } else { 'no_match' }
        $result.stage = 'complete'
    } catch {
        if ($result.stage -eq 'query' -and $_.FullyQualifiedErrorId -like 'NoMatchingEventsFound*') {
            $result.status = 'no_match'
            $result.stage = 'complete'
        } else {
            $result.exception_type = $_.Exception.GetType().Name
            if ($_.Exception -is [UnauthorizedAccessException] -or
                $_.CategoryInfo.Category -in 'PermissionDenied','SecurityError') {
                $result.status = 'permission_denied'
            }
        }
        # Keep the default unavailable status for other errors. Never retry
        # with a broader filter or publish the exception's event text.
    }
}
$result
