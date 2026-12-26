@echo off
chcp 65001 >nul
setlocal EnableExtensions
title 星云智控 (Nebula OS) - 一键停止

echo ========================================================
echo          星云智控 (Nebula OS) 一键停止
echo ========================================================
echo.

set "BAT_SELF=%~f0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$raw = [System.IO.File]::ReadAllText($env:BAT_SELF, [System.Text.Encoding]::UTF8); $marker = '###PS_' + 'BEGIN###'; $idx = $raw.LastIndexOf($marker); if ($idx -lt 0) { exit 99 }; $code = $raw.Substring($idx + $marker.Length); & ([ScriptBlock]::Create($code))"
set "STOP_RC=%ERRORLEVEL%"

echo.
if "%STOP_RC%"=="0" (
    ping -n 3 127.0.0.1 >nul
    exit /b 0
)

pause
exit /b %STOP_RC%

###PS_BEGIN###
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Get-Port8000Pids {
    @(Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty OwningProcess -Unique |
        Where-Object { $_ -gt 4 })
}

function Send-CtrlCToPid([int]$TargetPid) {
    $helper = @"
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class WinCtrlC {
    [DllImport("kernel32.dll", SetLastError = true)] public static extern bool FreeConsole();
    [DllImport("kernel32.dll", SetLastError = true)] public static extern bool AttachConsole(uint dwProcessId);
    [DllImport("kernel32.dll", SetLastError = true)] public static extern bool SetConsoleCtrlHandler(IntPtr HandlerRoutine, bool Add);
    [DllImport("kernel32.dll", SetLastError = true)] public static extern bool GenerateConsoleCtrlEvent(uint dwCtrlEvent, uint dwProcessGroupId);
}
'@
[WinCtrlC]::FreeConsole() | Out-Null
if ([WinCtrlC]::AttachConsole([uint32]$TargetPid)) {
    [WinCtrlC]::SetConsoleCtrlHandler([IntPtr]::Zero, `$true) | Out-Null
    [WinCtrlC]::GenerateConsoleCtrlEvent(0, 0) | Out-Null
    Start-Sleep -Milliseconds 300
    [WinCtrlC]::FreeConsole() | Out-Null
    exit 0
}
exit 1
"@
    $encoded = [Convert]::ToBase64String([System.Text.Encoding]::Unicode.GetBytes($helper))
    $p = Start-Process -FilePath "powershell.exe" `
        -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", $encoded `
        -WindowStyle Hidden -PassThru
    $p.WaitForExit(5000) | Out-Null
    return ($p.HasExited -and $p.ExitCode -eq 0)
}

$listenPids = Get-Port8000Pids
if ($listenPids.Count -eq 0) {
    Write-Output "[信息] 当前未检测到 8000 端口监听进程，星云智控服务未在运行。"
    exit 0
}

$procMap = @{}
Get-CimInstance Win32_Process | ForEach-Object { $procMap[[int]$_.ProcessId] = $_ }

$targets = @()
$nonUvicorn = @()
$seenRoots = @{}

foreach ($lpid in $listenPids) {
    $chain = @()
    $visited = @{}
    $curId = [int]$lpid
    for ($depth = 0; $depth -lt 6; $depth++) {
        if (-not $procMap.ContainsKey($curId) -or $visited.ContainsKey($curId)) { break }
        $visited[$curId] = $true
        $proc = $procMap[$curId]
        if ($proc.Name -notmatch '^(?i)(python|pythonw|uvicorn)\.exe$') { break }
        $chain += $proc
        $curId = [int]$proc.ParentProcessId
    }

    $uvicornNodes = @($chain | Where-Object { $_.CommandLine -and ($_.CommandLine -match '(?i)\buvicorn\b') })
    if ($uvicornNodes.Count -eq 0) {
        $p = $procMap[[int]$lpid]
        $nonUvicorn += [PSCustomObject]@{
            PID = $lpid
            Name = if ($p) { $p.Name } else { "Unknown" }
            CommandLine = if ($p) { $p.CommandLine } else { "" }
        }
        continue
    }

    # 最顶层的 uvicorn/venv python 启动器进程（不会波及外层 cmd/powershell 或无关 python 进程）
    $rootNode = $uvicornNodes[$uvicornNodes.Count - 1]
    $rootPid = [int]$rootNode.ProcessId
    if (-not $seenRoots.ContainsKey($rootPid)) {
        $seenRoots[$rootPid] = $true
        $targets += [PSCustomObject]@{
            ListenPid = [int]$lpid
            RootPid = $rootPid
            RootName = $rootNode.Name
        }
    }
}

if ($targets.Count -eq 0) {
    Write-Output "[警告] 8000 端口当前被非 uvicorn 进程占用："
    foreach ($item in $nonUvicorn) {
        Write-Output ("       PID={0}  进程={1}" -f $item.PID, $item.Name)
    }
    Write-Output "[安全保护] 为避免误杀其他无关进程，脚本未执行终止操作。"
    exit 2
}

$usedForce = $false
foreach ($t in $targets) {
    Write-Output ("[1/2] 已定位星云智控 uvicorn 进程（监听 PID={0}，主进程 PID={1}），正在优雅停止..." -f $t.ListenPid, $t.RootPid)
    $sent = Send-CtrlCToPid -TargetPid $t.ListenPid

    $deadline = [DateTime]::UtcNow.AddSeconds(6)
    $stopped = $false
    while ([DateTime]::UtcNow -lt $deadline) {
        $stillListening = (Get-Port8000Pids) -contains $t.ListenPid
        $rootAlive = $null -ne (Get-Process -Id $t.RootPid -ErrorAction SilentlyContinue)
        if (-not $stillListening -and -not $rootAlive) {
            $stopped = $true
            break
        }
        Start-Sleep -Milliseconds 400
    }

    if (-not $stopped) {
        $usedForce = $true
        Write-Output ("[提示] 优雅退出超时，正在定向结束已确认的 uvicorn 进程树（PID={0}）..." -f $t.RootPid)
        $recheck = Get-CimInstance Win32_Process -Filter ("ProcessId = " + $t.RootPid) -ErrorAction SilentlyContinue
        if ($recheck -and $recheck.Name -match '^(?i)(python|pythonw|uvicorn)\.exe$' -and $recheck.CommandLine -match '(?i)\buvicorn\b') {
            & taskkill.exe /PID $t.RootPid /T /F | Out-Null
        }
        $recheckListen = Get-CimInstance Win32_Process -Filter ("ProcessId = " + $t.ListenPid) -ErrorAction SilentlyContinue
        if ($recheckListen -and ((Get-Port8000Pids) -contains $t.ListenPid) -and $recheckListen.Name -match '^(?i)(python|pythonw|uvicorn)\.exe$' -and $recheckListen.CommandLine -match '(?i)(uvicorn|multiprocessing)') {
            & taskkill.exe /PID $t.ListenPid /T /F | Out-Null
        }

        $deadline2 = [DateTime]::UtcNow.AddSeconds(3)
        while ([DateTime]::UtcNow -lt $deadline2) {
            if ((Get-Port8000Pids).Count -eq 0) { break }
            Start-Sleep -Milliseconds 300
        }
    }
}

$remainPids = Get-Port8000Pids
if ($remainPids.Count -eq 0) {
    if ($usedForce) {
        Write-Output "[2/2] 星云智控服务已停止，8000 端口已确认释放。"
    } else {
        Write-Output "[2/2] 星云智控服务已优雅停止，8000 端口已确认释放。"
    }
    exit 0
}

Write-Output "[错误] 8000 端口仍未完全释放，残留监听 PID: $($remainPids -join ', ')"
exit 1
