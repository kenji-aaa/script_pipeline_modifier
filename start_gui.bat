@echo off
chcp 65001 >nul
cd /d "%~dp0"
python gui.py
if errorlevel 1 (
  echo.
  echo 起動に失敗しました。Python が入っているか確認してください。
  pause
)
