@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==== GEO 一站式平台 · 后台启动（可关窗口） ====
echo.

if not exist "backend\.env" (
  copy /Y ".env.example" "backend\.env" >nul
  echo 已生成 backend\.env，请先修改 SECRET_KEY 后再正式使用。
)

if not exist ".venv\Scripts\python.exe" (
  echo [错误] 未找到 .venv，请先运行 setup-lan.bat
  pause
  exit /b 1
)

if not exist "frontend\dist\index.html" (
  echo 前端尚未构建，先执行构建...
  call npm config set registry https://registry.npmmirror.com
  pushd frontend
  call npm install --no-fund --no-audit
  if errorlevel 1 ( popd & pause & exit /b 1 )
  call npm run build
  if errorlevel 1 ( popd & pause & exit /b 1 )
  popd
)

if not exist "logs" mkdir logs
set "LOG=%~dp0logs\server.log"
set "ERR=%~dp0logs\server.err.log"

echo 正在后台启动 uvicorn ...
pushd backend
start "GEO-One-Stop" /MIN "..\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8000
popd

timeout /t 2 /nobreak >nul
echo.
echo 已后台启动（独立窗口，最小化；关掉本窗口不影响服务）。
echo 本机:     http://127.0.0.1:8000/
echo 局域网:   http://本机IP:8000/
echo 停止服务: 双击 stop-lan.bat
echo.
pause
