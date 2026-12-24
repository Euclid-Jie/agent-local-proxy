@echo off
setlocal
if "%~1"=="--version" if "%~2"=="" goto run
if "%~1"=="-V" if "%~2"=="" goto run
if "%~1"=="--help" if "%~2"=="" goto run
if "%~1"=="-h" if "%~2"=="" goto run
powershell.exe -NoProfile -Command "$c=New-Object Net.Sockets.TcpClient;try{$a=$c.BeginConnect('127.0.0.1',10811,$null,$null);if($a.AsyncWaitHandle.WaitOne(200,$false) -and $c.Connected){$c.EndConnect($a);exit 0};exit 1}catch{exit 1}finally{$c.Close()}" >nul 2>&1
if errorlevel 1 (
    >&2 echo [codex-local-proxy] 127.0.0.1:10811 is not listening. Please start 'codex-local-proxy' in PyLot Services first.
    exit /b 1
)
:run
set "HTTP_PROXY=http://127.0.0.1:10811"
set "HTTPS_PROXY=http://127.0.0.1:10811"
set "NO_PROXY=127.0.0.1,localhost,::1"
call "%APPDATA%\npm\codex.cmd" %*
set "CODE=%ERRORLEVEL%"
endlocal & exit /b %CODE%
