@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==== GEO 一站式平台 · 公司公用机 / 局域网启动 ====
echo.

if not exist "backend\.env" (
  echo [提示] 未找到 backend\.env，正在从 .env.example 复制...
  copy /Y ".env.example" "backend\.env" >nul
  echo 请编辑 backend\.env，至少修改 SECRET_KEY 后再用于正式环境。
  echo.
)

if not exist ".venv\Scripts\python.exe" (
  echo [错误] 未找到 .venv，请先执行 setup-lan.bat
  echo 或手动（国内镜像）：
  echo   python -m venv .venv
  echo   .\.venv\Scripts\pip install -U pip -i https://pypi.tuna.tsinghua.edu.cn/simple
  echo   .\.venv\Scripts\pip install -r backend\requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
  echo   set PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright
  echo   .\.venv\Scripts\python -m playwright install chromium
  exit /b 1
)

echo [1/2] 构建前端 ^(首次或代码有改动时需要，使用 npmmirror^)...
call npm config set registry https://registry.npmmirror.com
pushd frontend
call npm install --no-fund --no-audit
if errorlevel 1 (
  popd
  exit /b 1
)
call npm run build
if errorlevel 1 (
  popd
  exit /b 1
)
popd

echo.
echo [2/2] 启动后端 ^(监听 0.0.0.0:8000，同端口托管前端^)...
echo 本机访问:   http://127.0.0.1:8000/
echo 同事访问:   http://本机局域网IP:8000/
echo API 文档:   http://127.0.0.1:8000/docs
echo.
echo 请在 Windows 防火墙放行 TCP 8000；平台「登录」请在本机屏幕前完成。
echo.

pushd backend
"..\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8000
popd
