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
  echo 未找到 Python。请安装 Python 3.11+ 并勾选 Add python.exe to PATH。
  pause
  exit /b 1
)
echo 正在安装依赖，请保持网络连接…
"%PY%" %PYARGS% -m pip install -r "%~dp0requirements.txt"
echo.
pause
