@echo off
setlocal
chcp 65001
cd /d "%~dp0"
set "PY="
set "PYARGS="
where /Q python && set "PY=python"
if not defined PY (
  where /Q py && (set "PY=py" & set "PYARGS=-3")
)
if not defined PY if exist "E:\PY11\python.exe" set "PY=E:\PY11\python.exe"
if not defined PY (
  echo 未找到 Python，无法写入开机自启。
  pause
  exit /b 1
)
"%PY%" %PYARGS% "%~dp0run.py" --install-autostart
echo.
echo 开机自启已写入当前用户注册表（HKCU\Software\Microsoft\Windows\CurrentVersion\Run）。
pause
