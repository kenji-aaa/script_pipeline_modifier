@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 紙芝居スタジオ モディファイア版（サーバー）
set STUDIO_PORT=8797
echo 紙芝居スタジオ（モディファイア版）をサーバーとして起動します（みんなで使う用）。
echo この窓を閉じるとサーバーとトンネルが止まります。
echo.
python studio.py --server
pause
