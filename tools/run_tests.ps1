# Runs RunPilot's offline test suites.
#   core, members, guard  the C# suites in plugin\RunPilot.Core.Tests
#   bridge         the Python bridge tests (python -B -I -m unittest)
# Usage: tools/run_tests.ps1 [-Only core|members|guard|bridge[,...]]
# Exits 0 only when every suite it ran passed.
param([string[]]$Only)

# Native tools report through exit codes; never let their stderr stop the script.
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$known = @('core', 'members', 'guard', 'bridge')

# powershell -File binds "-Only core,members" as the one string "core,members",
# so every item is split on commas.
$suites = @()
if ($Only) {
    foreach ($item in $Only) {
        foreach ($name in ($item -split ',')) {
            $name = $name.Trim().ToLowerInvariant()
            if ($name) { $suites += $name }
        }
    }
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
        foreach ($suite in $csharp) {
            dotnet $tests --only $suite
            if ($LASTEXITCODE -ne 0) { $failed += $suite }
        }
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
        & $python -B -I -m unittest discover -s bridge/tests -t bridge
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
Write-Host ("All suites passed: " + ($suites -join ', '))
exit 0
