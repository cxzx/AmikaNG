@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem 环境自检与自动安装：pip 依赖 / llama.cpp（按显卡选 Vulkan 或 CPU 轮子）/ whisper.cpp / 模型 / 配置
python -m amika_ng setup %*
pause