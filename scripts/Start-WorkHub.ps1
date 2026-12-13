#Requires -Version 5.1
[CmdletBinding()]
param(
    [switch]$PrepareOnly,
    [switch]$Reset
)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\python.exe'
$dataRoot = Join-Path $project 'var\portfolio-demo'
$pointer = Join-Path $dataRoot 'active.txt'
$settings = @{
    WORKHUB_REPORT_TZ = 'Europe/Moscow'
    WORKHUB_OFFER_SECONDS = '300'
    WORKHUB_PARTIAL_BPS = '5000'
    WORKHUB_DATA = $null
}
$previous = @{}
foreach ($key in $settings.Keys) {
    $previous[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
}

function Assert-LocalPath([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Links are not supported in the local data path: $Path"
    }
}

function Invoke-WorkHubPython {
    & $python @args
    if ($LASTEXITCODE -ne 0) {
        throw "WorkHub command failed (exit $LASTEXITCODE)."
    }
}

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Create .venv and install the requirements from README.md first.'
}
foreach ($path in @($project, (Join-Path $project 'var'), $dataRoot)) {
    Assert-LocalPath $path
}
[IO.Directory]::CreateDirectory($dataRoot) | Out-Null
$lockPath = Join-Path $dataRoot 'launcher.lock'
Assert-LocalPath $lockPath
try {
    $lock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
} catch [IO.IOException] {
    throw 'The local workspace is already in use. Stop its launcher first.'
}

Push-Location -LiteralPath $project
try {
    Assert-LocalPath $pointer
    $hasActive = Test-Path -LiteralPath $pointer -PathType Leaf
    if ($Reset -and $hasActive) {
        $confirmation = Read-Host 'Create a new empty local database? Previous files are retained. Type RESET'
        if ($confirmation -cne 'RESET') {
            Write-Host 'Reset cancelled.'
            return
        }
    }

    if ($Reset -or -not $hasActive) {
        $run = 'run-' + [Guid]::NewGuid().ToString('N')
        $data = Join-Path $dataRoot $run
        if (Test-Path -LiteralPath $data) {
            throw 'Generated workspace directory already exists.'
        }
        $settings.WORKHUB_DATA = $data
        foreach ($key in $settings.Keys) {
            [Environment]::SetEnvironmentVariable($key, $settings[$key], 'Process')
        }
        Invoke-WorkHubPython -m alembic upgrade head
        Invoke-WorkHubPython -m app.cli seed --accounts-only
        $pending = Join-Path $dataRoot "$run.pending"
        [IO.File]::WriteAllText($pending, $run)
        if ($hasActive) {
            [IO.File]::Replace($pending, $pointer, (Join-Path $dataRoot "$run.previous"))
        } else {
            [IO.File]::Move($pending, $pointer)
        }
    }

    $run = [IO.File]::ReadAllText($pointer).Trim()
    if ($run -cnotmatch '^run-[0-9a-f]{32}$') {
        throw 'Invalid workspace pointer.'
    }
    $data = Join-Path $dataRoot $run
    Assert-LocalPath $data
    $credentials = Join-Path $data 'demo-credentials.tsv'
    $database = Join-Path $data 'workhub.sqlite3'
    foreach ($path in @($credentials, $database, "$database-wal", "$database-shm", (Join-Path $data 'attachments'))) {
        Assert-LocalPath $path
    }
    if (-not (Test-Path -LiteralPath $database -PathType Leaf) -or
        -not (Test-Path -LiteralPath $credentials -PathType Leaf)) {
        throw 'Local workspace data is incomplete. Use -Reset to prepare an isolated database.'
    }

    $settings.WORKHUB_DATA = $data
    foreach ($key in $settings.Keys) {
        [Environment]::SetEnvironmentVariable($key, $settings[$key], 'Process')
    }
    Write-Host "Local database: $database"
    Write-Host "Generated account credentials: $credentials"
    if (-not $PrepareOnly) {
        Write-Host 'Open http://127.0.0.1:8011/'
        Invoke-WorkHubPython -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8011 --no-access-log
    }
} finally {
    foreach ($key in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($key, $previous[$key], 'Process')
    }
    Pop-Location
    $lock.Dispose()
}

