@echo off
setlocal
cd /d "%~dp0"
pyw ha8180_receiver.pyw
if errorlevel 1 (
  echo 無法啟動程式。請安裝 Python 3.10 或更新版本，並執行建立桌面版.ps1。
  pause
)

