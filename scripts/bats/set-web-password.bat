@echo off
chcp 936 >nul
title Kindle 屏保 - 设置公网密码
cd /d "%~dp0"
set "KSS=%USERPROFILE%\.kss\kss-server.py"
if not exist "%KSS%" set "KSS=%~dp0..\kss-server.py"
if not exist "%KSS%" (
  echo 找不到 kss-server.py。请先双击 install.bat。
  echo.
  pause
  exit /b 1
)
echo 接下来会提示输入两次密码（输入时屏幕不显示，属正常）。
echo 这个密码用于通过你的域名访问工作台，只保存在本机。
echo.
python "%KSS%" --set-password
echo.
pause
