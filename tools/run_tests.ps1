# Runs RunPilot's offline test suites.
#   core, members, guard  the C# suites in plugin\RunPilot.Core.Tests, at the same time, for 5 minutes at most
#   bridge         the Python bridge tests, their files side by side (tools\bridge_tests.py)
# Usage: tools/run_tests.ps1 [-Only core|members|guard|bridge[,...]] [-Files test_rounds[,...]] [-NoGame]
#   -Files         only these files of the bridge suite, and no other suite unless -Only names it
#   -NoGame        for a PC without the game and BepInEx, such as the GitHub runner: core and bridge only
# Exits 0 only when every suite it ran passed.
param([string[]]$Only, [string[]]$Files, [switch]$NoGame)

# Native tools report through exit codes; never let their stderr stop the script.
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$known = @('core', 'members', 'guard', 'bridge')

# powershell -File binds "-Only core,members" as the one string "core,members",
# so every item is split on commas.
function Split-Names($Items) {
    foreach ($item in $Items) {
        foreach ($name in ($item -split ',')) {
            if ($name.Trim()) { $name.Trim() }
        }
    }
}

$named = $PSBoundParameters.ContainsKey('Files')
$testFiles = @(Split-Names $Files)
if ($named -and $testFiles.Count -eq 0) {
    Write-Host "-Files names no bridge test file."
    exit 1
}

if ($Only) {
    $suites = @(Split-Names $Only | ForEach-Object { $_.ToLowerInvariant() })
} elseif ($named) {
    $suites = @('bridge')
} elseif ($NoGame) {
    $suites = @('core', 'bridge')
} else {
    $suites = $known
}

$unknown = @($suites | Where-Object { $known -notcontains $_ })
if ($unknown.Count -gt 0) {
    Write-Host ("Unknown test suite: " + ($unknown -join ', ') + ". Known suites: " + ($known -join ', ') + ".")
    exit 1
}
if ($suites.Count -eq 0) {
    Write-Host ("No test suite named. Known suites: " + ($known -join ', ') + ".")
    exit 1
}
$needGame = @($suites | Where-Object { $NoGame -and @('members', 'guard') -contains $_ })
if ($needGame.Count -gt 0) {
    Write-Host ("Needs the game, so -NoGame can't run it: " + ($needGame -join ', ') + ".")
    exit 1
}
if ($named -and $suites -notcontains 'bridge') {
    Write-Host "-Files names bridge test files, but -Only leaves the bridge out."
    exit 1
}

$failed = @()
$limitS = 300          # the C# suites take a few seconds; one that hangs must not keep the rest from being seen

# Starts a C# suite. What it says is copied to two files, stdout and stderr, which Windows deletes with their last
# handle: none is left behind, however this script ends. Start-Process can't start it where two environment names differ
# only in case, as Git Bash can set them.
function Start-Suite($Name) {
    $logs = foreach ($way in 'out', 'err') {
        New-Object IO.FileStream("$said-$Name.$way", [IO.FileMode]::CreateNew, [IO.FileAccess]::Write,
            [IO.FileShare]'ReadWrite, Delete', 1, [IO.FileOptions]::DeleteOnClose)
    }
    $start = New-Object Diagnostics.ProcessStartInfo (Get-Command dotnet -CommandType Application -TotalCount 1).Path
    $start.Arguments = "`"$tests`" --only $Name"
    $start.UseShellExecute = $false
    $start.RedirectStandardOutput = $start.RedirectStandardError = $true
    $process = [Diagnostics.Process]::Start($start)
    @{
        Name = $Name
        Process = $process
        Copies = @($process.StandardOutput.BaseStream.CopyToAsync($logs[0])
                   $process.StandardError.BaseStream.CopyToAsync($logs[1]))
        Logs = $logs
        Readers = @(foreach ($log in $logs) { [IO.File]::Open($log.Name, 'Open', 'Read', 'ReadWrite, Delete') })
    }
}

# Shows what a suite has said since the last look. A line it hasn't finished waits for the next look, or for the end.
function Show-Suite($Suite, [switch]$AtEnd) {
    foreach ($reader in $Suite.Readers) {
        $from = $reader.Position
        $new = New-Object byte[] ($reader.Length - $from)
        [void]$reader.Read($new, 0, $new.Length)
        $reader.Position = $from               # it moves on once the lines are out, because Ctrl+C can come before that
        $size = if ($AtEnd) { $new.Length } else { [Array]::LastIndexOf($new, [byte]10) + 1 }
        if ($size -eq 0) { continue }
        [Array]::Resize([ref]$new, $size)
        if ($new[-1] -ne 10) { $new += 13, 10 }
        [IO.File]::WriteAllBytes("$said.part", $new)
        $to = if ($reader -eq $Suite.Readers[1]) { '1>&2' }
        cmd /d /c "type `"$said.part`" $to & del `"$said.part`""
        $reader.Position = $from + $size
    }
}

# Ends a suite if it still runs, and shows the rest of what it said.
function Close-Suite($Suite) {
    $late = -not $Suite.Process.HasExited
    if ($late) {
        try { $Suite.Process.Kill() } catch { }                        # it has just ended by itself
        [void]$Suite.Process.WaitForExit(10000)
    }
    [void][Threading.Tasks.Task]::WaitAll($Suite.Copies, 10000)        # they end when the process has
    Show-Suite $Suite -AtEnd
    $Suite.Closed = $true
    if ($late) {
        Write-Host ("{0} still ran after {1:0} s, so it was ended." -f $Suite.Name, $since.Elapsed.TotalSeconds)
    }
    $Suite.Passed = -not $late -and $Suite.Process.ExitCode -eq 0
    foreach ($file in $Suite.Readers + $Suite.Logs) { $file.Dispose() }
}

$csharp = @($known | Where-Object { $_ -ne 'bridge' -and $suites -contains $_ })
if ($csharp.Count -gt 0) {
    $project = Join-Path $root 'plugin\RunPilot.Core.Tests\RunPilot.Core.Tests.csproj'
    $built = $true
    if ($suites -contains 'core' -and -not $NoGame) {
        # The core suite reads the host's DLL. It stays in the project's bin folder, so a round that plays isn't disturbed.
        dotnet build (Join-Path $root 'plugin\RunPilot.Unity.Host\RunPilot.Unity.Host.csproj') -c Release -nologo -v quiet
        $built = $LASTEXITCODE -eq 0
    }
    dotnet build $project -c Release -nologo -v quiet "-p:NoGame=$($NoGame.ToString().ToLowerInvariant())"
    if ($LASTEXITCODE -ne 0 -or -not $built) {
        Write-Host "The C# test build failed."
        $failed += $csharp
    } else {
        $tests = Join-Path $root 'plugin\RunPilot.Core.Tests\bin\Release\net6.0\RunPilot.Core.Tests.dll'
        # They share nothing, so they run at the same time. Their lines come out in the same order every time: each
        # suite's as it says them, once the suites before it have ended.
        $said = Join-Path ([IO.Path]::GetTempPath()) ('runpilot-tests-' + [guid]::NewGuid())
        $running = @{}
        $since = [Diagnostics.Stopwatch]::StartNew()
        try {
            foreach ($suite in $csharp) { $running[$suite] = Start-Suite $suite }
            foreach ($suite in $csharp) {
                while (-not $running[$suite].Process.WaitForExit(250) -and $since.Elapsed.TotalSeconds -lt $limitS) {
                    Show-Suite $running[$suite]
                }
                Close-Suite $running[$suite]
            }
        } finally {
            # Ctrl+C comes here too. What the suites said so far may hold the failure one is looking for.
            foreach ($suite in $csharp) {
                if ($running[$suite] -and -not $running[$suite].Closed) {
                    try { Close-Suite $running[$suite] } catch { Write-Host "${suite}: $_" }
                }
            }
        }
        $failed += @($csharp | Where-Object { -not $running[$_].Passed })
    }
}

if ($suites -contains 'bridge') {
    # RUNPILOT_PYTHON names the interpreter to use; otherwise the per-user install, then PATH.
    $python = $env:RUNPILOT_PYTHON
    if (-not $python) {
        $python = Join-Path $env:LOCALAPPDATA 'Python\bin\python.exe'
        if (-not (Test-Path -LiteralPath $python)) { $python = 'python' }
    }
    Push-Location -LiteralPath $root
    # A program that can't start leaves $LASTEXITCODE as the last suite set it (0 after a
    # passing C# suite), so the exit code is cleared first and a start failure is caught.
    $global:LASTEXITCODE = $null
    $started = $true
    try {
        & $python -B -I tools/bridge_tests.py -- @testFiles         # after --, a name with a dash is no option
    } catch {
        $started = $false
    }
    if (-not $started -or $null -eq $LASTEXITCODE) {
        Write-Host ("Python couldn't start (" + $python + "), so the bridge tests didn't run.")
        $failed += 'bridge'
    } elseif ($LASTEXITCODE -ne 0) {
        $failed += 'bridge'
    }
    Pop-Location
}

if ($failed.Count -gt 0) {
    Write-Host ("FAILED: " + ($failed -join ', '))
    exit 1
}
$part = ''
if ($named) { $part = " (only " + ($testFiles -join ', ') + ")" }       # a part of the bridge suite isn't the suite
if ($NoGame) { $part += ' (not run without the game: members, guard)' }
Write-Host ("All suites passed: " + ($suites -join ', ') + $part)
exit 0
