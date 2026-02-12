#!/bin/bash
cd "$(dirname "$0")"

VENV_DIR="venv"

# Create venv if needed
if [ ! -d "$VENV_DIR" ]; then
    echo "创建虚拟环境..."
    python3 -m venv "$VENV_DIR"
fi

source "$VENV_DIR/bin/activate"

# Install deps (quiet if already installed)
pip install -q --upgrade pip 2>/dev/null
pip install -q -r requirements.txt 2>/dev/null

echo "启动 TDL 下载器..."
python gui.py
