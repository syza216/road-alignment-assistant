@echo off
chcp 65001 >nul
"%~dp0..\个人项目运行环境\CAD规范助手\.venv\Scripts\python.exe" -B "%~dp0doctor.py"
pause
