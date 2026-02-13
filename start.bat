@echo off
chcp 65001 >nul 2>&1
title TDL Telegram 下载器

echo 🚀 TDL Telegram 下载器
echo ================================

:: 检查 Python
where python >nul 2>&1
if %errorlevel% neq 0 (
    echo ❌ 未找到 Python，请先安装: https://www.python.org/downloads/
    pause
    exit /b 1
)
echo ✓ Python 已找到

:: 检查 tdl
where tdl >nul 2>&1
if %errorlevel% neq 0 (
    echo ⚠️  tdl 未安装
    echo 请前往 https://github.com/iyear/tdl/releases 下载安装
    echo 或使用: scoop install tdl
    pause
    exit /b 1
)
echo ✓ tdl 已安装

:: 安装依赖
echo 📦 检查依赖...
python -m pip install -q -r requirements.txt 2>nul
echo ✓ 依赖就绪

echo.
echo 🖥️  启动图形界面...
echo ================================
python gui.py

if %errorlevel% neq 0 (
    echo.
    echo ❌ 程序异常退出 (错误码: %errorlevel%)
    pause
)
