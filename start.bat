@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
title HotVault 热点采集归档翻译系统
set "PYTHONUTF8=1"
set "PATH=%~dp0.venv\Scripts;%PATH%"
echo ============================================================
echo   HotVault 热点采集归档翻译系统
echo   控制台地址: http://127.0.0.1:18765
echo   浏览器会自动打开控制台；关闭本窗口或按 Ctrl+C 停止服务
echo ============================================================
if not exist ".venv\Scripts\python.exe" (
  echo [错误] 未找到 .venv\Scripts\python.exe，请先按 README 第 1 步创建虚拟环境并安装依赖
  pause
  exit /b 1
)
set "HOTVAULT_PORT=18765"
if "%HOTVAULT_OPEN%"=="" set "HOTVAULT_OPEN=1"
".venv\Scripts\python.exe" app.py
set "EXITCODE=%ERRORLEVEL%"
echo.
if not "%EXITCODE%"=="0" (
  echo [错误] 服务异常退出，退出码 %EXITCODE%，请查看以上信息。
) else (
  echo 服务已停止。
)
pause
exit /b %EXITCODE%