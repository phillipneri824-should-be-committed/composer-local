<#
.SYNOPSIS
  Set up composer-local on Windows: pick a data folder, then run the setup wizard, which detects
  your GPU and RAM, recommends a model, and writes the MCP config and chat launcher.

.EXAMPLE
  .\setup.ps1                         # asks for everything
  .\setup.ps1 -DataDir D:\composer    # keep config, output, uv's Python and cache under D:\composer
  .\setup.ps1 -Yes                    # accept all defaults
  .\setup.ps1 -DryRun                 # show what would happen; write and install nothing
  .\setup.ps1 -Model qwen3.5:9b -ModelsDir D:\ollama-models -NoPull

  If PowerShell refuses to run scripts, use setup.cmd instead (same options).
#>
[CmdletBinding()]
param(
    [string]$DataDir,       # config, output, and (for a custom folder) uv's Python and cache
    [string]$Model,         # Ollama model tag instead of the recommendation
    [string]$ModelsDir,     # folder for Ollama's models (sets OLLAMA_MODELS)
    [switch]$Yes,           # accept every default without asking
    [switch]$DryRun,        # show what would happen; write and install nothing
    [switch]$NoEnv,         # don't save environment variables
    [switch]$NoOllmcp,      # don't install the ollmcp chat client
    [switch]$NoPull         # don't download the model
)
$ErrorActionPreference = 'Stop'
$repo = $PSScriptRoot

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host 'composer-local needs uv (a Python package manager; it also installs Python for you).'
    Write-Host 'Install it, open a new terminal, and run this script again:'
    Write-Host '  winget install --id=astral-sh.uv -e'
    Write-Host '  or see https://docs.astral.sh/uv/getting-started/installation/'
    exit 1
}

$default = if ($env:COMPOSER_LOCAL_HOME) { $env:COMPOSER_LOCAL_HOME } else { Join-Path $env:LOCALAPPDATA 'composer-local' }
if (-not $DataDir) {
    if ($Yes) { $DataDir = $default }
    else {
        Write-Host 'Data folder for config, generated MIDI and caches. Pick a roomy drive if you also'
        Write-Host 'want Ollama models stored there (they are 3-65 GB each).'
        $answer = Read-Host "Data folder [$default]"
        $DataDir = if ($answer) { $answer.Trim('"') } else { $default }
    }
}
$DataDir = [System.IO.Path]::GetFullPath($DataDir)
if (-not $DryRun) { New-Item -ItemType Directory -Force -Path $DataDir | Out-Null }
$env:COMPOSER_LOCAL_HOME = $DataDir

# A custom data folder (often another drive) also holds uv's Python and package cache,
# unless you already chose places for them.
$defaultFull = [System.IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'composer-local'))
if (-not $DryRun -and $DataDir -ne $defaultFull) {
    if (-not $env:UV_CACHE_DIR) { $env:UV_CACHE_DIR = Join-Path $DataDir 'uv-cache' }
    if (-not $env:UV_PYTHON_INSTALL_DIR) { $env:UV_PYTHON_INSTALL_DIR = Join-Path $DataDir 'uv-python' }
}

$wizard = @('--home', $DataDir)
if ($Model) { $wizard += @('--model', $Model) }
if ($ModelsDir) { $wizard += @('--models-dir', $ModelsDir) }
if ($Yes) { $wizard += '--yes' }
if ($DryRun) { $wizard += '--dry-run' }
if ($NoEnv) { $wizard += '--no-env' }
if ($NoOllmcp) { $wizard += '--no-ollmcp' }
if ($NoPull) { $wizard += '--no-pull' }

Write-Host 'Preparing Python and midikit (first run downloads about 100 MB)...'
uv run --directory (Join-Path $repo 'midikit') midikit-setup @wizard
exit $LASTEXITCODE
