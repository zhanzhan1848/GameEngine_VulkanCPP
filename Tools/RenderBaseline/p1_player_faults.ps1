# Optional CI diagnostics. Never export event messages, paths or unrelated faults.
param(
    [Parameter(Mandatory=$true)][string]$Player,
    [Parameter(Mandatory=$true)][datetime]$StartUtc,
    [Parameter(Mandatory=$true)][datetime]$EndUtc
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
    # Keep the script ASCII and avoid expandable here-strings in Windows
    # PowerShell. Format arguments are data, including braces in a file name.
    $filter = '*[System[Provider[@Name=''Application Error''] and EventID=1000 and TimeCreated[@SystemTime >= ''{0}'' and @SystemTime <= ''{1}'']] and EventData[Data[@Name=''AppPath'']="{2}"]]'
    $query = $filter -f $result.start_utc, $result.end_utc, $Player
    try {
        $result.stage = 'query'
        $records = Get-WinEvent -LogName Application -FilterXPath $query -ErrorAction Stop
        foreach ($record in $records) {
            $result.stage = 'decode'
            $time = $record.TimeCreated.ToUniversalTime()
            if ($record.Id -ne 1000 -or $record.ProviderName -cne 'Application Error' -or
                $time -lt $start -or $time -gt $end) { continue }
            [xml]$eventXml = $record.ToXml()
            $fields = @{}
            foreach ($field in $eventXml.Event.EventData.Data) {
                $fields[$field.GetAttribute('Name')] = $field.InnerText
            }
            if (-not [string]::Equals($fields.AppPath, $Player, [StringComparison]::OrdinalIgnoreCase)) { continue }
            # Build the fixed schema first. Only whitelisted values leave the
            # helper, even if a host returns unexpected event metadata.
            $fault = [ordered]@{
                time_utc = $time.ToString('o')
                ProcessId = $null
                ModuleName = $null
                ModuleVersion = $null
                ExceptionCode = $null
                FaultingOffset = $null
            }
            $module = ($fields.ModuleName -split '[\\/]')[-1]
            if ($fields.ProcessId -match '^(?:0x[0-9a-f]{1,8}|[0-9]{1,10})$') {
                $fault.ProcessId = [uint32]$fields.ProcessId
            }
            if ($module -match '^[a-z0-9_+ .()-]{1,240}\.(?:dll|exe|drv)$') {
                $fault.ModuleName = $module
            }
            if ($fields.ModuleVersion -match '^[0-9.]+$') { $fault.ModuleVersion = $fields.ModuleVersion }
            if ($fields.ExceptionCode -match '^(?:0x)?[0-9a-f]{8}$') { $fault.ExceptionCode = $fields.ExceptionCode }
            if ($fields.FaultingOffset -match '^(?:0x)?[0-9a-f]{1,16}$') { $fault.FaultingOffset = $fields.FaultingOffset }
            $result.faults += $fault
        }
        $result.status = 'no_match'
        if ($result.faults.Count) { $result.status = 'matched' }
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
