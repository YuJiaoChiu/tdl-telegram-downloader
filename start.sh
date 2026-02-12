#!/bin/bash
# TDL Telegram 下载器 - 一键启动脚本

set -e
cd "$(dirname "$0")"

# Check tdl
if ! command -v tdl &> /dev/null; then
    echo "❌ tdl 未安装，正在安装..."
    if command -v brew &> /dev/null; then
        brew install iyear/apps/tdl
    else
        echo "请先安装 Homebrew: https://brew.sh"
        echo "或手动安装 tdl: https://github.com/iyear/tdl"
        exit 1
    fi
fi

# Check Python
PYTHON=""
for p in python3 python; do
    if command -v "$p" &> /dev/null; then
        PYTHON="$p"
        break
    fi
done
if [ -z "$PYTHON" ]; then
    echo "❌ Python 未安装"
    exit 1
fi

# Install dependencies
echo "📦 检查依赖..."
$PYTHON -m pip install -q -r requirements.txt 2>/dev/null || \
    $PYTHON -m pip install --user -q -r requirements.txt

# Check 7z (optional)
if ! command -v 7z &> /dev/null; then
    echo "⚠️  7z 未安装（解压 rar/7z 需要）。安装: brew install p7zip"
fi

# Create directories
mkdir -p exports downloads

# Check tdl login
echo "🔐 检查 tdl 登录状态..."
if tdl chat ls -o json &> /dev/null; then
    echo "✅ tdl 已登录"
else
    echo "⚠️  tdl 未登录，请先运行:"
    echo "    tdl login -T qr"
    echo "  或"
    echo "    tdl login -T code"
    echo ""
    echo "登录后重新运行此脚本"
    exit 1
fi

# Start
echo ""
echo "🚀 启动 TDL Telegram 下载器..."
echo "   浏览器打开: http://localhost:8501"
echo "   按 Ctrl+C 停止"
echo ""

streamlit run app.py --server.port 8501
