# Exercise the production filter with synthetic XML only, even on Windows.
$ErrorActionPreference = 'Stop'
$helper = Join-Path $PSScriptRoot 'p1_player_faults.ps1'
$scope = @{
    Player = "C:\test's checkout\Windows\Release\PrimalPlayer.exe"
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
        'error' { throw 'private' }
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
$report = & $helper @scope
if ($mock.log -cne 'Application' -or $mock.calls -ne 1) { throw 'Unexpected log query' }
foreach ($token in "Provider[@Name='Application Error']", 'EventID=1000',
         "TimeCreated[@SystemTime >= '$($scope.StartUtc.ToString('o'))' and @SystemTime <= '$($scope.EndUtc.ToString('o'))']",
         ('Data[@Name=''AppPath'']="' + $scope.Player + '"')) {
    if (-not $mock.filter.Contains($token)) { throw 'Missing native query restriction' }
}
if ($report.status -ne 'matched' -or $report.faults.Count -ne 2) { throw 'Fault isolation failed' }
if (($report | ConvertTo-Json -Depth 4) -match 'private|checkout|AppPath|ModulePath') { throw 'Unexpected path disclosure' }
$first = $report.faults[0]
if ($first.ProcessId -ne 18 -or $first.ModuleName -ne 'example.dll' -or $first.ModuleVersion -ne '1.2.3.4' -or
    $first.ExceptionCode -ne 'c0000005' -or $first.FaultingOffset -ne '0000000000012345') { throw 'Fault metadata lost' }
foreach ($case in @{none='no_match';denied='permission_denied';error='unavailable'}.GetEnumerator()) {
    $mock.mode = $case.Key
    if ((& $helper @scope).status -ne $case.Value) { throw "Unexpected status for $($case.Key)" }
}
$scope.Player = 'PrimalPlayer.exe'
if ((& $helper @scope).status -ne 'invalid_scope' -or $mock.calls -ne 4) { throw 'Unscoped event access' }
'Player application fault diagnostics passed'
