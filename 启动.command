#!/bin/bash
# TDL Telegram 下载器 - 双击启动

cd "$(dirname "$0")"

# 颜色输出
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${GREEN}🚀 TDL Telegram 下载器${NC}"
echo "================================"

# 检查 Python
PYTHON=""
for p in python3 python; do
    if command -v "$p" &> /dev/null; then
        PYTHON="$p"
        break
    fi
done

if [ -z "$PYTHON" ]; then
    echo -e "${RED}❌ 未找到 Python${NC}"
    exit 1
fi

echo -e "${GREEN}✓${NC} Python: $PYTHON"

# 检查 tdl
if ! command -v tdl &> /dev/null; then
    echo -e "${YELLOW}⚠️  tdl 未安装，尝试安装...${NC}"
    if command -v brew &> /dev/null; then
        brew install iyear/apps/tdl
    else
        echo -e "${RED}❌ 请先安装 Homebrew: https://brew.sh${NC}"
        read -p "按回车键退出..."
        exit 1
    fi
fi

echo -e "${GREEN}✓${NC} tdl 已安装"

# 检查依赖
echo "📦 检查依赖..."
$PYTHON -m pip install -q -r requirements.txt 2>/dev/null || true

echo -e "${GREEN}✓${NC} 依赖就绪"
echo ""

# 启动 GUI
echo -e "${GREEN}🖥️  启动图形界面...${NC}"
echo "================================"
$PYTHON gui.py

# 如果失败，显示错误
if [ $? -ne 0 ]; then
    echo ""
    echo -e "${RED}❌ 程序异常退出 (错误码: $?)${NC}"
    read -p "按回车键关闭..."
fi
