# Exercise the production filter with synthetic XML only, even on Windows.
$ErrorActionPreference = 'Stop'
$helper = Join-Path $PSScriptRoot 'p1_player_faults.ps1'
# Parse the checked-out file using the runner's own engine before invocation.
# Emit only bounded parser metadata, never the offending source line.
$tokens = $null
$parseErrors = $null
$null = [System.Management.Automation.Language.Parser]::ParseFile($helper, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count) {
    $firstError = $parseErrors[0]
    throw ('Player helper parse failure {0} line {1}' -f $firstError.ErrorId, $firstError.Extent.StartLineNumber)
}
$scope = @{
    Player = "C:\test's checkout {0}\Windows\Release\PrimalPlayer.exe"
    StartUtc = [DateTime]::new(2026, 12, 12, 2, 0, 0, [DateTimeKind]::Utc)
    EndUtc = [DateTime]::new(2026, 12, 12, 2, 1, 0, [DateTimeKind]::Utc)
}
function New-FakeEvent([string]$App, [datetime]$When, [int]$Id=1000, [string]$Provider='Application Error') {
    $row = [pscustomobject]@{ Id=$Id; ProviderName=$Provider; TimeCreated=$When; App=$App }
    Add-Member -InputObject $row -MemberType ScriptMethod -Name ToXml -Value {
        "<Event><EventData><Data Name='AppPath'>$($this.App)</Data>
         <Data Name='ModulePath'>private</Data><Data Name='ModuleName'>C:\private\example.dll</Data>
         <Data Name='ModuleVersion'>1.2.3.4</Data><Data Name='ExceptionCode'>c0000005</Data>
         <Data Name='FaultingOffset'>0000000000012345</Data><Data Name='ProcessId'>0x12</Data>
         </EventData></Event>"
    }
    $row
}

$mock = @{ calls=0; mode='rows' }
function Get-WinEvent([string]$LogName, [string]$FilterXPath) {
    $mock.calls++
    $mock.log = $LogName
    $mock.filter = $FilterXPath
    switch ($mock.mode) {
        'denied' { throw [UnauthorizedAccessException]::new() }
        'none' { return }
        'noEvents' { Write-Error -Message 'private' -ErrorId NoMatchingEventsFound -ErrorAction Stop }
        'error' { throw 'private' }
        'malformed' {
            $record = New-FakeEvent $scope.Player $scope.StartUtc
            Add-Member -InputObject $record -MemberType ScriptMethod -Name ToXml -Force -Value { '<private' }
            return $record
        }
    }
    # Deliberately bypass the native filter to exercise the second check.
    New-FakeEvent 'C:\other\PrimalPlayer.exe' $scope.StartUtc
    New-FakeEvent $scope.Player $scope.StartUtc.AddTicks(-1)
    New-FakeEvent $scope.Player $scope.EndUtc.AddTicks(1)
    New-FakeEvent $scope.Player $scope.StartUtc 1001
    New-FakeEvent $scope.Player $scope.StartUtc 1000 'Other'
    New-FakeEvent $scope.Player $scope.StartUtc
    New-FakeEvent $scope.Player $scope.EndUtc
}
if ((Get-Command Get-WinEvent).CommandType -ne 'Function') { throw 'Synthetic event source unavailable' }
# Use the same named arguments and JSON serialization as windows-parity.yml.
$report = & $helper -Player $scope.Player -StartUtc $scope.StartUtc -EndUtc $scope.EndUtc
$encoded = ConvertTo-Json -InputObject $report -Depth 4
if (($encoded | ConvertFrom-Json).faults.Count -ne 2) { throw 'Fault receipt serialization failed' }
if ($mock.log -cne 'Application' -or $mock.calls -ne 1) { throw 'Unexpected log query' }
foreach ($token in "Provider[@Name='Application Error']", 'EventID=1000',
         "TimeCreated[@SystemTime >= '$($scope.StartUtc.ToString('o'))' and @SystemTime <= '$($scope.EndUtc.ToString('o'))']",
         ('Data[@Name=''AppPath'']="' + $scope.Player + '"')) {
    if (-not $mock.filter.Contains($token)) { throw 'Missing native query restriction' }
}
if ($report.status -ne 'matched' -or $report.faults.Count -ne 2 -or
    $report.stage -ne 'complete' -or $report.exception_type) { throw 'Fault isolation failed' }
if (($report | ConvertTo-Json -Depth 4) -match 'private|checkout|AppPath|ModulePath') { throw 'Unexpected path disclosure' }
$first = $report.faults[0]
if ($first.ProcessId -ne 18 -or $first.ModuleName -ne 'example.dll' -or $first.ModuleVersion -ne '1.2.3.4' -or
    $first.ExceptionCode -ne 'c0000005' -or $first.FaultingOffset -ne '0000000000012345') { throw 'Fault metadata lost' }
$cases = @{none='no_match';noEvents='no_match';denied='permission_denied';error='unavailable';malformed='unavailable'}
foreach ($case in $cases.GetEnumerator()) {
    $mock.mode = $case.Key
    $report = & $helper @scope
    if ($report.status -ne $case.Value -or $report.faults.Count) { throw "Unexpected status for $($case.Key)" }
    $expected = if ($case.Value -eq 'no_match') { 'complete' } elseif ($case.Key -eq 'malformed') { 'decode' } else { 'query' }
    if ($report.stage -ne $expected -or ([bool]$report.exception_type -ne ($case.Value -ne 'no_match'))) {
        throw "Missing failure stage or exception type for $($case.Key)"
    }
    if (($report | ConvertTo-Json -Depth 4) -match 'private|checkout|AppPath|ModulePath') { throw 'Leaked error text' }
}
$valid = $scope.Player
foreach ($invalid in 'PrimalPlayer.exe', 'C:\path"or"\PrimalPlayer.exe', 'C:\path\Other.exe') {
    $scope.Player = $invalid
    $report = & $helper @scope
    if ($report.status -ne 'invalid_scope' -or $report.stage -ne 'scope' -or $mock.calls -ne (1 + $cases.Count)) {
        throw 'Unscoped event access'
    }
}
$report = & $helper -Player $valid -StartUtc $scope.EndUtc -EndUtc $scope.StartUtc
if ($report.status -ne 'invalid_scope' -or $mock.calls -ne (1 + $cases.Count)) { throw 'Invalid time window queried' }
'Player application fault diagnostics passed'
