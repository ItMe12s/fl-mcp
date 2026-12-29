# Installs the FL Studio MCP server on Windows. Safe to run again, for example after an update.
#   powershell -ExecutionPolicy Bypass -File install.ps1

$ErrorActionPreference = "Stop"

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv is missing. Install it from https://docs.astral.sh/uv/ and run this again."
}

Write-Host "Installing Python packages..."
uv sync --project $PSScriptRoot
if ($LASTEXITCODE -ne 0) {
    throw "uv sync failed. If a file is in use, close the programs that use this MCP server first."
}

# The same places settings_dir() in src/fl_studio_mcp/link.py looks at
$settings = $env:FL_STUDIO_MCP_SETTINGS_DIR
if (-not $settings) {
    $paths = Get-ItemProperty "HKCU:\Software\Image-Line\Shared\Paths" -ErrorAction SilentlyContinue
    $settings = @($paths."Shared data", (Join-Path ([Environment]::GetFolderPath("MyDocuments")) "Image-Line")) |
        Where-Object { $_ } |
        ForEach-Object { Join-Path $_ "FL Studio\Settings" } |
        Where-Object { Test-Path -LiteralPath $_ } |
        Select-Object -First 1
}
if (-not $settings) {
    throw "FL Studio's settings folder was not found. Start FL Studio once, then run this again."
}

$controller = Join-Path $settings "Hardware\FLStudioMCP"
New-Item -ItemType Directory -Force (Join-Path $controller "flmcp") | Out-Null
Copy-Item "$PSScriptRoot\fl_controller\device_FLStudioMCP.py" $controller -Force
Copy-Item "$PSScriptRoot\fl_controller\flmcp\*.py" (Join-Path $controller "flmcp") -Force
Write-Host "Controller script copied to $controller"

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Warning "FFmpeg is not on PATH. Measuring and exporting audio needs it: winget install Gyan.FFmpeg"
}

$claude = Get-Command claude -ErrorAction SilentlyContinue
if ($claude) {
    claude mcp get fl-studio *> $null
    if ($LASTEXITCODE -ne 0) {
        claude mcp add --scope user fl-studio -- uv run --directory $PSScriptRoot fl-studio-mcp
    }
}

Write-Host @"

For Claude Desktop and other MCP clients, add this server:
  command: uv
  args:    run --directory "$PSScriptRoot" fl-studio-mcp

Once, in FL Studio:
  1. Install loopMIDI (https://www.tobias-erichsen.de/software/loopmidi.html), add a port, keep it running.
  2. Options > MIDI Settings > Input: select that port and enable it.
  3. Set its controller type to "FL Studio MCP Controller".
Then restart FL Studio and the MCP client.
"@
