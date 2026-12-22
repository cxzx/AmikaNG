@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist "config.json" (
  python -m amika_ng doctor --config "config.json"
) else (
  python -m amika_ng doctor --config "config.example.json"
)
pause