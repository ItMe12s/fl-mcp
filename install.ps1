# Installs the FL Studio MCP server on Windows. Safe to run again, for example after an update.
#   powershell -ExecutionPolicy Bypass -File install.ps1

$ErrorActionPreference = "Stop"

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv is missing. Install it from https://docs.astral.sh/uv/ and run this again."
}

Write-Host "Installing Python packages..."
# --no-dev: users need no test tools. --inexact: a developer's installed ones stay.
uv sync --project $PSScriptRoot --no-dev --inexact
if ($LASTEXITCODE -ne 0) {
    throw "uv sync failed. If a file is in use, close the programs that use this MCP server first."
}

# The same places settings_dir() in src/fl_mcp/live/link.py looks at
$settings = $env:FL_MCP_SETTINGS_DIR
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
$modules = Join-Path $controller "flmcp"
New-Item -ItemType Directory -Force $modules | Out-Null
# FL imports every module here, so one that an update deleted must not stay behind
Get-ChildItem -LiteralPath $modules -Filter *.py -File | Remove-Item -Force
Copy-Item "$PSScriptRoot\fl_controller\device_FLStudioMCP.py" $controller -Force
Copy-Item "$PSScriptRoot\fl_controller\flmcp\*.py" $modules -Force
Write-Host "Controller script copied to $controller"

if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Warning "FFmpeg is not on PATH. Measuring and exporting audio needs it: winget install Gyan.FFmpeg"
}

if (Get-Command claude -ErrorAction SilentlyContinue) {
    # Windows PowerShell turns redirected stderr of a program into an error, which "Stop" would throw
    $ErrorActionPreference = "Continue"
    try {
        # The server's old name. Another project's "fl-studio" stays.
        $old = claude mcp get fl-studio 2>&1 | Out-String
        if ($old -match "(?m)Args: run --directory .* fl-studio-mcp\s*$") {
            claude mcp remove --scope user fl-studio
            if ($LASTEXITCODE -ne 0) { Write-Warning "Could not remove the old fl-studio server." }
        }
        # An existing entry can have old arguments or another folder. Fails when there is none.
        claude mcp remove --scope user fl-mcp *> $null
        # '--' is quoted so that a claude.ps1 shim receives it too
        claude mcp add --scope user fl-mcp '--' uv run --no-sync --directory $PSScriptRoot fl-mcp
        if ($LASTEXITCODE -ne 0) { Write-Warning "Could not add fl-mcp to Claude Code." }
    } catch {
        Write-Warning "Could not add fl-mcp to Claude Code: $_"
    }
    $ErrorActionPreference = "Stop"
}

Write-Host @"

For Claude Desktop and other MCP clients, add this server:
  command: uv
  args:    run --no-sync --directory "$PSScriptRoot" fl-mcp

Once, in FL Studio:
  1. Install loopMIDI (https://www.tobias-erichsen.de/software/loopmidi.html), add a port, keep it running.
  2. Options > MIDI Settings > Input: select that port and enable it.
  3. Set its controller type to "FL Studio MCP Controller".
Then restart FL Studio and the MCP client.
"@
