@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

echo ==== 下载并静默安装 Python 3.12 + Node.js 20（无需 winget） ====
echo 请「以管理员身份」运行。
echo.

set "TD=%TEMP%\geo-runtime-setup"
if not exist "%TD%" mkdir "%TD%"

set "PY=%TD%\python-3.12.10-amd64.exe"
set "NODE=%TD%\node-v20.19.0-x64.msi"

echo [1/4] 下载 Python ...
powershell -NoProfile -Command "Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe' -OutFile '%PY%'"
if errorlevel 1 (
  echo 下载 Python 失败，请检查网络或改用官网安装包。
  pause
  exit /b 1
)

echo [2/4] 安装 Python（静默，写入 PATH）...
"%PY%" /quiet InstallAllUsers=1 PrependPath=1 Include_test=0
if errorlevel 1 (
  echo Python 安装失败。
  pause
  exit /b 1
)

echo [3/4] 下载 Node.js ...
powershell -NoProfile -Command "Invoke-WebRequest -Uri 'https://nodejs.org/dist/v20.19.0/node-v20.19.0-x64.msi' -OutFile '%NODE%'"
if errorlevel 1 (
  echo 下载 Node 失败，请检查网络或改用官网安装包。
  pause
  exit /b 1
)

echo [4/4] 安装 Node.js（静默）...
msiexec /i "%NODE%" /qn
if errorlevel 1 (
  echo Node 安装失败。
  pause
  exit /b 1
)

echo.
echo 完成。请关闭所有终端窗口，重新打开后再执行：
echo   python --version
echo   node --version
echo   setup-lan.bat
echo.
pause
