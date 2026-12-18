# Builds the RunPilot plugin, the guard preloader and the selftest patcher and copies them to plugin\out\.
# Usage: tools/build.ps1 [-Configuration Release]
param([string]$Configuration = 'Release')

# Native tools report through exit codes; never let their stderr stop the script.
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $root 'plugin\out'

New-Item -ItemType Directory -Force -Path $out | Out-Null

# Each project and the DLLs of it that go to plugin\out\: the plugin, the guard preloader that lab profiles carry,
# and the throwing patcher that only rp selftest's fail-dead case copies into a profile for one launch.
$builds = [ordered]@{
    'RunPilot'            = @('RunPilot.dll', 'RunPilot.Core.dll')
    'RunPilot.Unity.Host' = @('RunPilot.Unity.Host.dll')
    'RunPilot.Guard'      = @('RunPilot.Guard.dll')
    'RunPilot.SelfTest'   = @('RunPilot.SelfTest.dll')
}
$repoManaged = if ($env:RepoDir) { Join-Path $env:RepoDir 'REPO_Data\Managed' } else { 'C:\Program Files (x86)\Steam\steamapps\common\REPO\REPO_Data\Managed' }
if (Test-Path -LiteralPath (Join-Path $repoManaged 'Assembly-CSharp.dll')) {
    $builds['RunPilot.Adapter.REPO'] = @('RunPilot.Adapter.REPO.dll')
}
foreach ($name in $builds.Keys) {
    $project = Join-Path $root "plugin\$name\$name.csproj"
    dotnet build $project -c $Configuration -nologo -v quiet
    if ($LASTEXITCODE -ne 0) {
        Write-Host ("The " + $name + " build failed.")
        exit 1
    }
    $bin = Join-Path $root "plugin\$name\bin\$Configuration\netstandard2.1"
    foreach ($file in $builds[$name]) {
        # A failed copy would leave the last build's DLL in plugin\out, and the lab would test old code.
        try {
            Copy-Item -LiteralPath (Join-Path $bin $file) -Destination $out -Force -ErrorAction Stop
        } catch {
            Write-Host ("Copying " + $file + " to plugin\out failed: " + $_.Exception.Message)
            exit 1
        }
    }
}
Write-Host ("Built " + $Configuration + ": " + $out)
exit 0
