# Builds the RunPilot plugin and copies it to plugin\out\.
# Usage: tools/build.ps1 [-Configuration Release]
param([string]$Configuration = 'Release')

# Native tools report through exit codes; never let their stderr stop the script.
$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $root 'plugin\out'

$project = Join-Path $root 'plugin\RunPilot\RunPilot.csproj'
dotnet build $project -c $Configuration -nologo -v quiet
if ($LASTEXITCODE -ne 0) {
    Write-Host "The plugin build failed."
    exit 1
}

New-Item -ItemType Directory -Force -Path $out | Out-Null
$bin = Join-Path $root "plugin\RunPilot\bin\$Configuration\netstandard2.1"
foreach ($file in @('RunPilot.dll', 'RunPilot.Core.dll')) {
    Copy-Item -LiteralPath (Join-Path $bin $file) -Destination $out -Force
}
Write-Host ("Built " + $Configuration + ": " + $out)
exit 0
