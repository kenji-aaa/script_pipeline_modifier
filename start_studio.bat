@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 紙芝居スタジオ モディファイア版
set STUDIO_PORT=8782
echo 紙芝居スタジオ（モディファイア版）を起動しています…（この黒い窓は開いたままにしてください。スタジオの窓を閉じると自動で終わります）
python studio.py
if errorlevel 1 (
  echo.
  echo 起動に失敗しました。Python が入っているか確認してください。
  pause
)
