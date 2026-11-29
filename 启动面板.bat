@echo off
setlocal
chcp 65001
cd /d "%~dp0"
set "PYW="
where /Q pythonw && set "PYW=pythonw"
if not defined PYW (
  where /Q pyw && set "PYW=pyw -3"
)
if not defined PYW if exist "E:\PY11\pythonw.exe" set "PYW=E:\PY11\pythonw.exe"
if not defined PYW (
  where /Q python && set "PYW=python"
)
if not defined PYW (
  where /Q py && set "PYW=py -3"
)
if not defined PYW (
  echo 未找到 Python。请安装 Python 3.11+ 并勾选 Add python.exe to PATH。
  echo 或手动在命令行运行: python run.py
  pause
  exit /b 1
)
start "" %PYW% "%~dp0run.py"
