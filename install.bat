@echo off
chcp 936 >nul
title Kindle 屏保工具 - 安装
cd /d "%~dp0"
echo.
echo ========================================
echo   Kindle 屏保工具 - 安装
echo ========================================
echo.
echo 这一步只要做一次。装好以后，换屏保只要双击另一个图标。
echo.
if not exist "%~dp0scripts\install.ps1" (
  echo 出错了：没找到 scripts\install.ps1。
  echo 请确认 scripts 文件夹和这些 bat 在同一个目录里。
  echo.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1"
echo.
if errorlevel 1 (
  echo 安装没成功。请把屏幕上的字拍下来，发给懂电脑的人看。
) else (
  echo 装好了。以后换屏保，双击 start-workbench.bat 打开网页工作台。
  echo 网页提示"设备未连接"时去「连接设置」页：不知道地址点「搜索设备」，
  echo 没有私钥就把私钥内容粘贴进去保存。命令行入口在 scripts\bats\ 。
)
echo.
pause
