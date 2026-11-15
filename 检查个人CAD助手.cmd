@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
if defined CAD_ASSISTANT_RUNTIME (
    set "CAD_ASSISTANT_PYTHON=%CAD_ASSISTANT_RUNTIME%\.venv\Scripts\python.exe"
) else (
    set "CAD_ASSISTANT_PYTHON=%~dp0..\个人项目运行环境\CAD规范助手\.venv\Scripts\python.exe"
)
if not exist "%CAD_ASSISTANT_PYTHON%" (
    echo 当前运行目录尚未安装。请先运行：py -3.12 setup_local.py
    pause
    exit /b 1
)
"%CAD_ASSISTANT_PYTHON%" -B doctor.py
pause
