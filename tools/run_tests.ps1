# Runs RunPilot's offline test suites.
#   core, members, guard  the C# suites in plugin\RunPilot.Core.Tests, at the same time
#   bridge         the Python bridge tests, their files side by side (tools\bridge_tests.py)
# Usage: tools/run_tests.ps1 [-Only core|members|guard|bridge[,...]] [-Files test_rounds[,...]]
#   -Files         only these files of the bridge suite, and no other suite unless -Only names it
# Exits 0 only when every suite it ran passed.
param([string[]]$Only, [string[]]$Files)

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
if ($named -and $suites -notcontains 'bridge') {
    Write-Host "-Files names bridge test files, but -Only leaves the bridge out."
    exit 1
}

$failed = @()

$csharp = @($known | Where-Object { $_ -ne 'bridge' -and $suites -contains $_ })
if ($csharp.Count -gt 0) {
    $project = Join-Path $root 'plugin\RunPilot.Core.Tests\RunPilot.Core.Tests.csproj'
    dotnet build $project -c Release -nologo -v quiet
    if ($LASTEXITCODE -ne 0) {
        Write-Host "The C# test build failed."
        $failed += $csharp
    } else {
        $tests = Join-Path $root 'plugin\RunPilot.Core.Tests\bin\Release\net6.0\RunPilot.Core.Tests.dll'
        # They share nothing, so they run at the same time. What each one says goes to files first, and is shown once
        # it has ended, in the same order every time.
        $said = Join-Path ([IO.Path]::GetTempPath()) ('runpilot-tests-' + [guid]::NewGuid())
        [void](New-Item -ItemType Directory -Path $said)
        $dotnet = (Get-Command dotnet -CommandType Application -TotalCount 1).Path
        $running = @{}
        $copies = @{}
        foreach ($suite in $csharp) {
            # Start-Process can't start it where two environment names differ only in case, as Git Bash can set them.
            $start = New-Object Diagnostics.ProcessStartInfo $dotnet, "`"$tests`" --only $suite"
            $start.UseShellExecute = $false
            $start.RedirectStandardOutput = $start.RedirectStandardError = $true
            $running[$suite] = [Diagnostics.Process]::Start($start)
            $logs = [IO.File]::Create("$said\$suite.out"), [IO.File]::Create("$said\$suite.err")
            $copies[$suite] = @{
                Logs = $logs
                Tasks = @($running[$suite].StandardOutput.BaseStream.CopyToAsync($logs[0])
                          $running[$suite].StandardError.BaseStream.CopyToAsync($logs[1]))
            }
        }
        foreach ($suite in $csharp) {
            $running[$suite].WaitForExit()
            [void][Threading.Tasks.Task]::WaitAll($copies[$suite].Tasks)
            foreach ($log in $copies[$suite].Logs) { $log.Dispose() }
            cmd /d /c "type `"$said\$suite.out`" & type `"$said\$suite.err`" 1>&2"
            if ($running[$suite].ExitCode -ne 0) { $failed += $suite }
        }
        Remove-Item -LiteralPath $said -Recurse -ErrorAction SilentlyContinue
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
        & $python -B -I tools/bridge_tests.py @testFiles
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
Write-Host ("All suites passed: " + ($suites -join ', ') + $part)
exit 0
