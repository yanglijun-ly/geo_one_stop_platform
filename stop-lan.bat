@echo off
chcp 65001 >nul
setlocal
echo ==== 停止 GEO 一站式平台（8000 端口） ====

for /f "tokens=5" %%P in ('netstat -ano ^| findstr ":8000" ^| findstr "LISTENING"') do (
  echo 结束进程 PID=%%P
  taskkill /PID %%P /F >nul 2>&1
)

echo 完成。
pause
