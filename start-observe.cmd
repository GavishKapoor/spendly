@echo off
rem Starts Claude Code in this folder with the agents-observe plugin.
set "PLUGIN=C:\tools\agents-observe"
set "VER=v0.9.12"
cd /d "%~dp0"

docker info >nul 2>&1
if errorlevel 1 goto nodocker

if exist "%PLUGIN%\.claude-plugin\plugin.json" goto haveplugin
git clone -c core.autocrlf=false --depth 1 --branch %VER% https://github.com/simple10/agents-observe.git "%PLUGIN%"
if errorlevel 1 goto noclone

:haveplugin
docker image inspect ghcr.io/simple10/agents-observe:%VER% >nul 2>&1
if not errorlevel 1 goto haveimage
echo Downloading the server image. Wait.
docker pull ghcr.io/simple10/agents-observe:%VER%
if errorlevel 1 goto nopull

:haveimage
echo Removing the old marketplace install. "Not found" is acceptable.
call claude plugin marketplace remove agents-observe

call claude --plugin-dir "%PLUGIN%"
goto :eof

:nodocker
echo STOP: Docker Desktop is not running. Open it, wait, then run this file again.
exit /b 1

:noclone
echo STOP: The code download failed. Read the error above.
exit /b 1

:nopull
echo STOP: The image download failed. Read the error above.
exit /b 1
