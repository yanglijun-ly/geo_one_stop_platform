@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==== GEO 一站式平台 · 环境安装（公用机 / 局域网） ====
echo 使用国内镜像：pip=清华，npm=npmmirror，playwright=npmmirror
echo.

where python >nul 2>&1
if errorlevel 1 (
  echo [错误] 未检测到 python。请先安装 Python 3.12+ 并勾选 Add to PATH
  exit /b 1
)

where node >nul 2>&1
if errorlevel 1 (
  echo [错误] 未检测到 node。请先安装 Node.js 20 LTS
  exit /b 1
)

echo [1/5] Python:
python --version
echo [2/5] Node:
node --version
call npm --version
echo.

if not exist ".venv\Scripts\python.exe" (
  echo [3/5] 创建虚拟环境 .venv ...
  python -m venv .venv
  if errorlevel 1 exit /b 1
) else (
  echo [3/5] 已存在 .venv，跳过创建
)

echo [4/5] 安装后端依赖 + Playwright Chromium（国内镜像）...
".venv\Scripts\python.exe" -m pip install -U pip -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m pip install -r backend\requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn
if errorlevel 1 exit /b 1

set "PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright"
".venv\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 exit /b 1

echo 配置 npm 镜像...
call npm config set registry https://registry.npmmirror.com

if not exist "backend\.env" (
  echo [5/5] 复制 .env.example -^> backend\.env
  copy /Y ".env.example" "backend\.env" >nul
  echo 请编辑 backend\.env，修改 SECRET_KEY 后再正式使用。
) else (
  echo [5/5] 已存在 backend\.env，跳过复制
)

echo.
echo ==== 环境准备完成 ====
echo 下一步:
echo   1. 编辑 backend\.env 修改 SECRET_KEY
echo   2. 防火墙放行 TCP 8000
echo   3. 双击 start-lan.bat 启动
echo.
pause
