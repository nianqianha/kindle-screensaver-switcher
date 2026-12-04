@echo off
chcp 936 >nul
title Kindle 屏保工作台
cd /d "%~dp0"
if not exist "%USERPROFILE%\.kss\kss-server.py" (
  echo 找不到工作台。请先双击"install.bat"安装一次。
  echo.
  pause
  exit /b 1
)
echo 正在启动 Kindle 屏保工作台...
echo 浏览器会自动打开。如果没打开，用浏览器访问窗口里显示的地址。
echo 命令行功能（kss 菜单/拖放加图/恢复备份）见 scripts\bats\ 目录。
echo 使用期间请勿关闭这个黑色窗口。
echo.
where python >nul 2>nul
if errorlevel 1 (
  echo 找不到 Python。请先安装 Python 3（安装时勾选 "Add Python to PATH"），
  echo 装好后重新双击这个文件。
  echo.
  pause
  exit /b 1
)
python -u "%USERPROFILE%\.kss\kss-server.py" --open
pause
