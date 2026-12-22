@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem AmikaNG 一体化启动：自动检测并补齐缺失环境 → 大脑网关 + 托盘 + 实时同传/字幕
python -m amika_ng run %*
if errorlevel 1 pause