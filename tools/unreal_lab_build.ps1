# Packages a lab build of an Unreal Engine 5 game with RunPilot's plugin compiled in, for rp launch --game <id>.
#   -Project   the game's .uproject
#   -Out       a new or empty folder for the packaged build; RUNPILOT_GAME_DIR is its Windows folder
#   -Engine    the engine folder (default: $env:UE_ROOT, then the standard 5.8 install folder)
# The plugin is linked into the project's Plugins folder as a junction, and the link is kept out of the game's
# git repo through .git/info/exclude, so the game's own files don't change. The build is Development: the plugin
# compiles to nothing in Shipping.
param(
    [Parameter(Mandatory = $true)] [string]$Project,
    [Parameter(Mandatory = $true)] [string]$Out,
    [string]$Engine
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$plugin = Join-Path $root 'plugin\unreal\RunPilot'

$Project = (Resolve-Path -LiteralPath $Project).Path
if ([IO.Path]::GetExtension($Project) -ne '.uproject') { throw "-Project must name a .uproject file" }
if (-not $Engine) { $Engine = $env:UE_ROOT }
if (-not $Engine) { $Engine = Join-Path $env:ProgramFiles 'Epic Games\UE_5.8' }
$uat = Join-Path $Engine 'Engine\Build\BatchFiles\RunUAT.bat'
if (-not (Test-Path -LiteralPath $uat -PathType Leaf)) { throw "no RunUAT.bat under the engine folder; pass -Engine" }

$Out = [IO.Path]::GetFullPath($Out)
if ((Test-Path -LiteralPath $Out) -and (Get-ChildItem -LiteralPath $Out -Force | Select-Object -First 1)) {
    throw "the output folder isn't empty; name a new one"
}

# Link the plugin, or check the link that is there.
$projDir = Split-Path -Parent $Project
$link = Join-Path $projDir 'Plugins\RunPilot'
$item = Get-Item -LiteralPath $link -Force -ErrorAction SilentlyContinue
if ($null -eq $item) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $link) | Out-Null
    New-Item -ItemType Junction -Path $link -Target $plugin | Out-Null
    Write-Host "Linked Plugins\RunPilot to this repo's plugin."
} elseif ($item.LinkType -ne 'Junction' -or ([IO.Path]::GetFullPath(@($item.Target)[0]).TrimEnd('\') -ne $plugin.TrimEnd('\'))) {
    throw "Plugins\RunPilot is already there and isn't a link to this repo's plugin; move it away first"
}

# Keep the link out of the game's repo.
$gitDir = & git -C $projDir rev-parse --git-common-dir 2>$null
if ($LASTEXITCODE -eq 0 -and $gitDir) {
    if (-not [IO.Path]::IsPathRooted($gitDir)) { $gitDir = Join-Path $projDir $gitDir }
    $prefix = & git -C $projDir rev-parse --show-prefix
    $line = '/' + $prefix + 'Plugins/RunPilot'
    $exclude = Join-Path $gitDir 'info\exclude'
    $have = if (Test-Path -LiteralPath $exclude) { Get-Content -LiteralPath $exclude } else { @() }
    if ($have -notcontains $line) {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $exclude) | Out-Null
        Add-Content -LiteralPath $exclude -Value $line -Encoding ascii
        Write-Host "Added $line to the game repo's info/exclude."
    }
}

& $uat BuildCookRun "-project=$Project" -noP4 -platform=Win64 -clientconfig=Development -build -cook -stage -pak `
    -archive "-archivedirectory=$Out" -unattended -utf8output
if ($LASTEXITCODE -ne 0) {
    Write-Host "The package failed (exit $LASTEXITCODE)."
    exit $LASTEXITCODE
}
Write-Host ("Done. Set RUNPILOT_GAME_DIR to " + (Join-Path $Out 'Windows') + " for rp launch.")
