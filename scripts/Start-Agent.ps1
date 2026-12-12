<#
.SYNOPSIS
    Start the supervised SMART-E assistant bridge (agent/ on port 8790).

.DESCRIPTION
    Launches RunAgentWrapper.ps1 in a minimized PowerShell window. The
    wrapper registers as role=agent in the stack-state dir and restarts
    the node bridge if it exits or stops answering /status.

    Idempotent: if an agent supervisor is already registered, or
    /status already answers and a supervisor is present, exits 0.
    Pass -Force to kill existing supervisor + node and start fresh.

    Start-Stack.ps1 calls this after compose is up unless -SkipAgent.

.PARAMETER Port
    Bridge port. Default: AGENT_PORT from the repo .env, else 8790.

.PARAMETER Force
    Stop any existing agent supervisor and node process, then start again.

.EXAMPLE
    .\scripts\Start-Agent.ps1

.EXAMPLE
    .\scripts\Start-Agent.ps1 -Force
#>
[CmdletBinding()]
param(
    [int]$Port = 0,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path $PSScriptRoot -Parent
$wrapper = Join-Path $PSScriptRoot 'RunAgentWrapper.ps1'
if (-not (Test-Path -LiteralPath $wrapper)) {
    throw "RunAgentWrapper.ps1 not found at $wrapper"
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

function Test-AgentUp {
    try {
        $req = [System.Net.HttpWebRequest]::Create($statusUrl)
        $req.Method = 'GET'
        $req.Timeout = 2000
        $req.Proxy = $null
        $resp = $req.GetResponse()
        $resp.Close()
        return $true
    } catch {
        return $false
    }
}

$existing = @(Get-RegisteredSupervisors -Role agent)
if ($existing.Count -gt 0 -and -not $Force) {
    if (Test-AgentUp) {
        Write-Host "SMART-E supervisor already running (PID=$($existing[0].ProcessId)); bridge up at $statusUrl"
        exit 0
    }
    Write-Host "SMART-E supervisor PID=$($existing[0].ProcessId) registered but /status is down; waiting for recycle..."
    $deadline = (Get-Date).AddSeconds(60)
    while (-not (Test-AgentUp)) {
        if ((Get-Date) -gt $deadline) {
            Write-Warning "Supervisor did not restore /status within 60s; pass -Force to relaunch."
            exit 1
        }
        Start-Sleep -Seconds 2
    }
    Write-Host "SMART-E bridge restored at $statusUrl"
    exit 0
}

if ($Force) {
    Write-Host 'Force: stopping existing SMART-E supervisor(s) and node...'
    & (Join-Path $PSScriptRoot 'Stop-Agent.ps1') -Port $Port
    Start-Sleep -Seconds 1
}

$powershellExe = Join-Path $PSHOME 'powershell.exe'
Write-Host "Starting SMART-E supervisor (RunAgentWrapper.ps1, port $Port)..."
Start-Process -FilePath $powershellExe -ArgumentList @(
    '-NoExit', '-NoProfile', '-ExecutionPolicy', 'Bypass',
    '-File', $wrapper, '-Port', "$Port"
) -WindowStyle Minimized | Out-Null

$deadline = (Get-Date).AddSeconds(60)
while (-not (Test-AgentUp)) {
    if ((Get-Date) -gt $deadline) {
        Write-Warning "Bridge did not answer $statusUrl within 60s. Check the minimized SMART-E supervisor window and tmpdata\agent.err.log"
        exit 1
    }
    Start-Sleep -Seconds 1
}

$sup = @(Get-RegisteredSupervisors -Role agent)
$supPid = if ($sup.Count) { $sup[0].ProcessId } else { '?' }
Write-Host "SMART-E bridge up at $statusUrl (supervisor PID=$supPid)"
