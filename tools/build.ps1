# Builds the RunPilot plugin and the guard preloader and copies them to plugin\out\.
# Usage: tools/build.ps1 [-Configuration Release]
param([string]$Configuration = 'Release')

# Native tools report through exit codes; never let their stderr stop the script.
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $root 'plugin\out'

New-Item -ItemType Directory -Force -Path $out | Out-Null

# Each project and the DLLs of it that go to plugin\out\: the plugin, and the guard preloader that lab profiles carry.
$builds = [ordered]@{
    'RunPilot'       = @('RunPilot.dll', 'RunPilot.Core.dll')
    'RunPilot.Guard' = @('RunPilot.Guard.dll')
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
