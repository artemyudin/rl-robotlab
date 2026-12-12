<#
.SYNOPSIS
    Launch and supervise the SMART-E host bridge (agent/src/server.js).

.DESCRIPTION
    Same lifecycle pattern as RunClientWrapper.ps1 for Unity: register in
    the stack-state dir, start the child, and restart it when it exits or
    stops answering HTTP /status. Uses role=agent so Stop-Clients /
    Unity relaunches do not tear this supervisor down.

    Health is HTTP (GET http://127.0.0.1:<port>/status), not Win32
    .Responding — node has no message pump. Optional private-memory and
    age recycles mirror the Unity gym limits.

.PARAMETER Port
    Bridge port. Default AGENT_PORT from repo .env, else 8790.

.PARAMETER PollSeconds
    Seconds between health checks. Default 15.

.PARAMETER UnhealthyStrikes
    Consecutive failed /status polls before recycle. Default 3 (~45s).

.PARAMETER MaxPrivateMemoryGB
    Recycle the node process when PrivateMemorySize exceeds this.
    Default 4. Set 0 to disable.

.PARAMETER MaxAgeHours
    Recycle after this many hours. Default 24. Set 0 to disable.

.PARAMETER ReadyTimeoutSec
    How long to wait after spawn for /status to answer. Default 45.
#>
[CmdletBinding()]
param(
    [int]$Port = 0,
    [int]$PollSeconds = 15,
    [int]$UnhealthyStrikes = 3,
    [double]$MaxPrivateMemoryGB = 4,
    [double]$MaxAgeHours = 24,
    [int]$ReadyTimeoutSec = 45
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path $PSScriptRoot -Parent
$agentDir = Join-Path $repoRoot 'agent'
$serverJs = Join-Path $agentDir 'src\server.js'
if (-not (Test-Path -LiteralPath $serverJs)) {
    throw "Agent bridge not found at $serverJs"
}

. (Join-Path $PSScriptRoot '_StackState.ps1')

function Get-AgentPortFromEnv {
    $envFile = Join-Path $repoRoot '.env'
    if (-not (Test-Path -LiteralPath $envFile)) { return 8790 }
    foreach ($line in Get-Content -LiteralPath $envFile) {
        if ($line -match '^\s*AGENT_PORT\s*=\s*(\d+)\s*$') { return [int]$Matches[1] }
    }
    return 8790
}

if ($Port -le 0) { $Port = Get-AgentPortFromEnv }
$statusUrl = "http://127.0.0.1:$Port/status"

$nodeCmd = Get-Command node -ErrorAction SilentlyContinue
if (-not $nodeCmd) {
    throw "node is not on PATH; install Node.js >= 22 to run the SMART-E bridge."
}
$node = $nodeCmd.Source

$logDir = Join-Path $repoRoot 'tmpdata'
if (-not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
}
$outLog = Join-Path $logDir 'agent.out.log'
$errLog = Join-Path $logDir 'agent.err.log'

function Test-AgentStatus {
    try {
        $req = [System.Net.HttpWebRequest]::Create($statusUrl)
        $req.Method = 'GET'
        $req.Timeout = 4000
        $req.Proxy = $null
        $resp = $req.GetResponse()
        $resp.Close()
        return $true
    } catch {
        return $false
    }
}

function Get-OrphanNodePids {
    $pids = @()
    try {
        foreach ($c in @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) {
            if ($c.OwningProcess) { $pids += [int]$c.OwningProcess }
        }
    } catch { }
    Get-CimInstance Win32_Process -Filter "Name='node.exe'" -ErrorAction SilentlyContinue |
        Where-Object {
            $_.CommandLine -and (
                $_.CommandLine -like "*$serverJs*" -or
                $_.CommandLine -like '*agent\src\server.js*' -or
                $_.CommandLine -like '*agent/src/server.js*'
            )
        } |
        ForEach-Object { $pids += [int]$_.ProcessId }
    return @($pids | Sort-Object -Unique)
}

function Stop-OrphanNodes {
    foreach ($pidToKill in @(Get-OrphanNodePids)) {
        Write-Host "[agent] stopping orphan node PID=$pidToKill"
        Stop-Process -Id $pidToKill -Force -ErrorAction SilentlyContinue
    }
}

function Start-AgentProcess {
    # Truncate logs each spawn so a crash dump is from this generation.
    '' | Set-Content -LiteralPath $outLog -Encoding UTF8
    '' | Set-Content -LiteralPath $errLog -Encoding UTF8
    $p = Start-Process -FilePath $node -ArgumentList $serverJs `
        -WorkingDirectory $agentDir `
        -RedirectStandardOutput $outLog `
        -RedirectStandardError $errLog `
        -PassThru -WindowStyle Hidden

    $deadline = (Get-Date).AddSeconds($ReadyTimeoutSec)
    while (-not (Test-AgentStatus)) {
        if ((Get-Date) -gt $deadline) {
            Write-Host "[agent] /status not up within ${ReadyTimeoutSec}s (PID=$($p.Id)); check $errLog"
            break
        }
        if ($p.HasExited) {
            Write-Host "[agent] exited during boot (code $($p.ExitCode)); check $errLog"
            break
        }
        Start-Sleep -Milliseconds 500
    }
    return $p
}

$host.UI.RawUI.WindowTitle = "SMART-E agent supervisor (port $Port)"
Register-Supervisor -ProcessId $PID -Index -1 -Exe $serverJs -Role agent

try {
    Stop-OrphanNodes
    Start-Sleep -Milliseconds 500
    $proc = Start-AgentProcess
    Write-Host "[agent] started PID=$($proc.Id) -> $statusUrl"
    Write-Host "[agent] logs: $outLog"
    Write-Host ("[agent] recycle: unhealthy x{0}, private>{1} GB, age>{2} h (0 = off)" -f `
        $UnhealthyStrikes, $MaxPrivateMemoryGB, $MaxAgeHours)

    $missStreak = 0

    while ($true) {
        Start-Sleep -Seconds $PollSeconds

        $current = Get-Process -Id $proc.Id -ErrorAction SilentlyContinue
        if (-not $current) {
            Write-Host '[agent] Status = Exited: Restart...'
            Stop-OrphanNodes
            $proc = Start-AgentProcess
            Write-Host "[agent] respawned PID=$($proc.Id)"
            $missStreak = 0
            continue
        }

        $privateGB = [math]::Round($current.PrivateMemorySize64 / 1GB, 2)
        $ageHours = ((Get-Date) - $current.StartTime).TotalHours
        $memOver = ($MaxPrivateMemoryGB -gt 0) -and ($privateGB -ge $MaxPrivateMemoryGB)
        $ageOver = ($MaxAgeHours -gt 0) -and ($ageHours -ge $MaxAgeHours)
        if ($memOver -or $ageOver) {
            $why = if ($memOver) {
                "private ${privateGB} GB >= MaxPrivateMemoryGB ${MaxPrivateMemoryGB}"
            } else {
                ("age {0:N1} h >= MaxAgeHours {1}" -f $ageHours, $MaxAgeHours)
            }
            Write-Host "[agent] MEMORY RECYCLE (PID=$($current.Id)): $why - killing and restarting"
            try { $current.Kill() } catch { Write-Host "[agent] kill failed: $_" }
            try { $current.WaitForExit(10000) | Out-Null } catch { }
            Stop-OrphanNodes
            $proc = Start-AgentProcess
            Write-Host "[agent] respawned PID=$($proc.Id) after memory/age recycle"
            $missStreak = 0
            continue
        }

        if (-not (Test-AgentStatus)) {
            $missStreak++
            if ($missStreak -ge $UnhealthyStrikes) {
                Write-Host "[agent] Status = Unhealthy x$missStreak (PID=$($current.Id)): killing and restarting"
                try { $current.Kill() } catch { Write-Host "[agent] kill failed: $_" }
                try { $current.WaitForExit(10000) | Out-Null } catch { }
                Stop-OrphanNodes
                $proc = Start-AgentProcess
                Write-Host "[agent] respawned PID=$($proc.Id)"
                $missStreak = 0
            } else {
                Write-Host "[agent] Status = Unhealthy x$missStreak (PID=$($current.Id)): tolerating (boot / MCP catalog stalls)"
            }
        } else {
            if ($missStreak -gt 0) {
                Write-Host "[agent] healthy again (PID=$($current.Id)) after $missStreak unhealthy poll(s)"
            } else {
                Write-Host ("[agent] working fine (PID={0}, private={1} GB, age={2:N1} h)" -f `
                    $current.Id, $privateGB, $ageHours)
            }
            $missStreak = 0
        }
    }
} finally {
    Unregister-Supervisor -ProcessId $PID
}
