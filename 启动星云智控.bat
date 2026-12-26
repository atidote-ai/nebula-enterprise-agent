@echo off
chcp 65001 >nul
setlocal EnableExtensions
title 星云智控 (Nebula OS) - 一键启动

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

cd /d "%~dp0"
if errorlevel 1 goto :err_chdir

set "PROJECT_DIR=%CD%"
set "PYTHON_EXE=%PROJECT_DIR%\.venv\Scripts\python.exe"
set "DOCKER_EXE=docker"
if exist "%LOCALAPPDATA%\Programs\DockerDesktop\resources\bin\docker.exe" set "DOCKER_EXE=%LOCALAPPDATA%\Programs\DockerDesktop\resources\bin\docker.exe"
if exist "%ProgramFiles%\Docker\Docker\resources\bin\docker.exe" set "DOCKER_EXE=%ProgramFiles%\Docker\Docker\resources\bin\docker.exe"
set "DOCKER_DESKTOP=%LOCALAPPDATA%\Programs\DockerDesktop\Docker Desktop.exe"
if not exist "%DOCKER_DESKTOP%" if exist "%ProgramFiles%\Docker\Docker\Docker Desktop.exe" set "DOCKER_DESKTOP=%ProgramFiles%\Docker\Docker\Docker Desktop.exe"
set "MYSQL_CONTAINER=enterprise-mysql"
set "REDIS_CONTAINER=enterprise-redis"
set "APP_URL=http://127.0.0.1:8000"
set "HEALTH_URL=http://127.0.0.1:8000/health"

echo ========================================================
echo          星云智控 (Nebula OS) 一键启动
echo ========================================================
echo.

if not exist "%PYTHON_EXE%" goto :err_venv

rem ========================================================
rem [1/4] 检查并拉起 MySQL (127.0.0.1:3306 -> Docker: enterprise-mysql)
rem ========================================================
call :test_tcp_port 3306
if not errorlevel 1 goto :mysql_already_ok

echo [1/4] 检测到 MySQL (127.0.0.1:3306) 未启动，正在拉起 Docker 容器 %MYSQL_CONTAINER% ...
call :ensure_docker
if errorlevel 1 goto :fail_pause

"%DOCKER_EXE%" start %MYSQL_CONTAINER%
if errorlevel 1 goto :err_mysql_start

echo       正在等待 MySQL 完成初始化并监听 3306 端口...
set "MYSQL_TRY=0"
:wait_mysql_loop
set /a "MYSQL_TRY+=1"
call :test_tcp_port 3306
if errorlevel 1 goto :wait_mysql_next
"%DOCKER_EXE%" exec %MYSQL_CONTAINER% mysqladmin ping --silent >nul 2>&1
if not errorlevel 1 goto :mysql_started_ok

:wait_mysql_next
if %MYSQL_TRY% GEQ 15 goto :err_mysql_timeout
ping -n 3 127.0.0.1 >nul
goto :wait_mysql_loop

:mysql_already_ok
echo [1/4] MySQL (127.0.0.1:3306) 已就绪。
goto :check_redis

:mysql_started_ok
echo [1/4] MySQL (127.0.0.1:3306) 已拉起并就绪。
goto :check_redis

rem ========================================================
rem [2/4] 检查并拉起 Redis (127.0.0.1:6379 -> Docker: enterprise-redis)
rem ========================================================
:check_redis
call :test_tcp_port 6379
if not errorlevel 1 goto :redis_already_ok

echo [2/4] 检测到 Redis (127.0.0.1:6379) 未启动，正在拉起 Docker 容器 %REDIS_CONTAINER% ...
call :ensure_docker
if errorlevel 1 goto :fail_pause

"%DOCKER_EXE%" start %REDIS_CONTAINER%
if errorlevel 1 goto :err_redis_start

echo       正在等待 Redis 监听 6379 端口...
set "REDIS_TRY=0"
:wait_redis_loop
set /a "REDIS_TRY+=1"
call :test_tcp_port 6379
if errorlevel 1 goto :wait_redis_next
"%DOCKER_EXE%" exec %REDIS_CONTAINER% redis-cli ping >nul 2>&1
if not errorlevel 1 goto :redis_started_ok

:wait_redis_next
if %REDIS_TRY% GEQ 10 goto :err_redis_timeout
ping -n 3 127.0.0.1 >nul
goto :wait_redis_loop

:redis_already_ok
echo [2/4] Redis (127.0.0.1:6379) 已就绪。
goto :check_app_port

:redis_started_ok
echo [2/4] Redis (127.0.0.1:6379) 已拉起并就绪。
goto :check_app_port

rem ========================================================
rem [3/4] 防重复启动检查 (8000 端口)
rem ========================================================
:check_app_port
call :is_port_listening 8000
if errorlevel 1 goto :start_uvicorn

call :check_health_once
if "%ERRORLEVEL%"=="0" goto :already_running
if "%ERRORLEVEL%"=="2" goto :retry_existing_health

echo [错误] 8000 端口已被其他程序占用，且 %HEALTH_URL% 健康检查未通过，无法启动星云智控。
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { $p = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $_) -ErrorAction SilentlyContinue; Write-Output ('       PID=' + $_ + ' Name=' + $p.Name) }"
echo        请先关闭占用 8000 端口的程序，或双击「停止星云智控」后重试。
goto :fail_pause

:retry_existing_health
ping -n 3 127.0.0.1 >nul
call :check_health_once
if "%ERRORLEVEL%"=="0" goto :already_running
echo [警告] 检测到 8000 端口上的星云智控服务正在运行，但健康检查返回异常状态 (degraded)。
echo        请检查 MySQL / Redis 连通性，或双击「停止星云智控」后重新启动。
goto :fail_pause

:already_running
echo [3/4] 检测到星云智控服务已在运行且健康检查正常，无需重复启动。
echo [4/4] 正在打开默认浏览器访问 %APP_URL% ...
start "" "%APP_URL%"
exit /b 0

rem ========================================================
rem [4/4] 启动 uvicorn 并轮询健康检查（最多 15 秒）后弹浏览器
rem ========================================================
:start_uvicorn
echo [3/4] 正在启动星云智控服务 (127.0.0.1:8000，日常稳定模式)...
start "星云智控服务 (Nebula OS)" /min /D "%PROJECT_DIR%" ".\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000

echo [4/4] 正在轮询 %HEALTH_URL% 等待服务就绪（最多 15 秒）...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$deadline = [DateTime]::UtcNow.AddSeconds(15); $lastState = 1; while ([DateTime]::UtcNow -lt $deadline) { try { $r = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 2 -ErrorAction Stop; if ($r.status -eq 'ok') { exit 0 } elseif ($r.code -eq 200) { $lastState = 2 } } catch {} Start-Sleep -Milliseconds 500 }; exit $lastState"
set "HEALTH_RC=%ERRORLEVEL%"

if "%HEALTH_RC%"=="0" goto :start_success
if "%HEALTH_RC%"=="2" goto :err_health_degraded
goto :err_health_timeout

:start_success
echo.
echo [成功] 星云智控服务启动成功，健康检查正常！
echo [提示] 服务已在任务栏最小化窗口「星云智控服务 (Nebula OS)」中持续运行。
echo [提示] 如需关闭服务，请双击桌面「停止星云智控」快捷方式。
echo.
echo 正在打开默认浏览器: %APP_URL%
start "" "%APP_URL%"
ping -n 3 127.0.0.1 >nul
exit /b 0

rem ========================================================
rem 错误处理区域
rem ========================================================
:err_chdir
echo [错误] 无法切换到项目目录: %~dp0
goto :fail_pause

:err_venv
echo [错误] 未找到虚拟环境 Python: %PYTHON_EXE%
echo        请检查项目目录 .venv 是否完整。
goto :fail_pause

:err_mysql_start
echo [错误] 启动 Docker 容器 %MYSQL_CONTAINER% 失败。
echo        请检查 Docker Desktop 状态、3306 端口占用情况，或尝试以管理员身份运行后重试。
goto :fail_pause

:err_mysql_timeout
echo [错误] 等待 MySQL (127.0.0.1:3306) 就绪超时（30 秒）。
echo        请打开 Docker Desktop 查看容器 %MYSQL_CONTAINER% 日志。
goto :fail_pause

:err_redis_start
echo [错误] 启动 Docker 容器 %REDIS_CONTAINER% 失败。
echo        请检查 Docker Desktop 状态、6379 端口占用情况，或尝试以管理员身份运行后重试。
goto :fail_pause

:err_redis_timeout
echo [错误] 等待 Redis (127.0.0.1:6379) 就绪超时（20 秒）。
echo        请打开 Docker Desktop 查看容器 %REDIS_CONTAINER% 日志。
goto :fail_pause

:err_health_degraded
echo.
echo [警告] 服务已在 8000 端口响应，但 15 秒内健康检查仍显示依赖未完全就绪 (degraded)。
echo        请查看任务栏「星云智控服务 (Nebula OS)」窗口日志及 MySQL / Redis 状态。
goto :fail_pause

:err_health_timeout
echo.
echo [错误] 等待 15 秒后仍未通过 %HEALTH_URL% 健康检查，服务可能启动失败。
echo        请查看任务栏「星云智控服务 (Nebula OS)」窗口日志排查原因。
goto :fail_pause

:fail_pause
echo.
pause
exit /b 1

rem ========================================================
rem 子程序区域
rem ========================================================
:ensure_docker
"%DOCKER_EXE%" info >nul 2>&1
if not errorlevel 1 exit /b 0

if not exist "%DOCKER_DESKTOP%" goto :err_no_docker_desktop

echo       Docker 引擎未运行，正在自动启动 Docker Desktop（最多等待 60 秒）...
start "" "%DOCKER_DESKTOP%"

set "DOCKER_TRY=0"
:wait_docker_loop
set /a "DOCKER_TRY+=1"
"%DOCKER_EXE%" info >nul 2>&1
if not errorlevel 1 goto :docker_ready
if %DOCKER_TRY% GEQ 30 goto :err_docker_timeout
ping -n 3 127.0.0.1 >nul
goto :wait_docker_loop

:docker_ready
echo       Docker 引擎已就绪。
exit /b 0

:err_no_docker_desktop
echo [错误] Docker 引擎未运行，且未找到 Docker Desktop 程序:
echo        %DOCKER_DESKTOP%
echo        请先手动启动 Docker Desktop 后重试。
exit /b 1

:err_docker_timeout
echo [错误] 等待 Docker Desktop 就绪超时（60 秒），或因权限不足无法启动后台服务。
echo        请手动确认 Docker Desktop 已完全启动（如提示权限请允许或以管理员身份运行）后重试。
exit /b 1

:test_tcp_port
powershell -NoProfile -ExecutionPolicy Bypass -Command "$c = New-Object System.Net.Sockets.TcpClient; try { $ar = $c.BeginConnect('127.0.0.1', %~1, $null, $null); if ($ar.AsyncWaitHandle.WaitOne(1000, $false) -and $c.Connected) { $c.EndConnect($ar); exit 0 } else { exit 1 } } catch { exit 1 } finally { $c.Close() }"
exit /b %ERRORLEVEL%

:is_port_listening
powershell -NoProfile -ExecutionPolicy Bypass -Command "$conns = Get-NetTCPConnection -LocalPort %~1 -State Listen -ErrorAction SilentlyContinue; if ($conns) { exit 0 } else { exit 1 }"
exit /b %ERRORLEVEL%

:check_health_once
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { $r = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 3 -ErrorAction Stop; if ($r.status -eq 'ok') { exit 0 } elseif ($r.code -eq 200) { exit 2 } else { exit 1 } } catch { exit 1 }"
exit /b %ERRORLEVEL%
