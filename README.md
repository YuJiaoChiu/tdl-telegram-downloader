# 📥 TDL Telegram 下载器

一个功能强大的 Telegram 文件下载和管理工具，支持自动过滤、格式转换、预览生成和 NAS 上传。

## ✨ 功能特性

- **🔄 双模式界面**: 支持 Streamlit Web 界面和 PySide6 桌面 GUI
- **🎯 智能过滤**: 自动过滤图片/视频，只下载 PDF、电子书、压缩包等有用文件
- **⚡ 高效处理**: 16线程并发处理，边下载边整理
- **📄 格式转换**: 自动将各类文档转换为 PDF，方便统一管理
- **🖼️ 预览生成**: 自动提取文档前15页生成 PNG 预览图
- **💾 空间管理**: 本地占用超 20GB 自动暂停下载，释放空间后继续
- **🌐 代理支持**: 内置 SOCKS5 代理支持
- **📤 NAS 上传**: 支持自动上传处理后的文件到 NAS

## 🚀 快速开始

### 环境要求

- Python 3.9+
- macOS / Linux / Windows
- [tdl](https://github.com/iyear/tdl) - Telegram 下载工具
- (可选) LibreOffice - 用于 Office 文档转 PDF
- (可选) 7z - 用于解压 RAR/7Z 压缩包

### 安装步骤

1. **克隆仓库**
```bash
git clone <your-repo-url>
cd tdl
```

2. **安装 tdl 工具**
```bash
# macOS
brew install iyear/apps/tdl

# Linux
# 参考: https://github.com/iyear/tdl#installation
```

3. **登录 Telegram**
```bash
tdl login -T qr    # 二维码登录
# 或
tdl login -T code  # 手机号+验证码登录
```

4. **启动应用**
```bash
# 方式1: 一键启动 (推荐)
./start.sh

# 方式2: 启动 Web 界面
streamlit run app.py

# 方式3: 启动桌面 GUI
python gui.py
```

## 📁 项目结构

```
tdl/
├── app.py              # Streamlit Web 应用
├── gui.py              # PySide6 桌面 GUI
├── process.py          # 文件处理核心模块
├── start.sh            # 一键启动脚本
├── requirements.txt    # Python 依赖
├── exports/            # 导出文件目录
├── downloads/          # 下载文件目录
└── processed/          # 处理后文件目录
```

## 🛠️ 核心功能详解

### 1. 文件下载
- 支持从 Telegram 频道/群组批量下载文件
- 自动跳过已下载的文件
- 支持代理配置

### 2. 文件过滤
自动跳过的文件类型：
- 图片: jpg, jpeg, png, gif, webp, bmp, tiff, svg, ico, heic
- 视频: mp4, mkv, avi, mov, flv, wmv, webm, m4v, 3gp

支持的文件类型：
- 文档: pdf, doc, docx, ppt, pptx, xls, xlsx, txt, csv, rtf, odt
- 电子书: epub, mobi, azw, azw3, djvu, cbz, cbr, fb2
- 压缩包: zip, rar, 7z, tar, gz, bz2, xz, zst

### 3. 文件处理
- **Office 文档**: 使用 LibreOffice 转换为 PDF
- **压缩包**: 自动解压并转换内容
- **图片**: 可选转换
- **电子书**: 支持多种格式处理

### 4. 预览生成
- 从 PDF 提取前 15 页生成 PNG 预览
- 预览图分辨率: 150 DPI
- 方便快速浏览文件内容

## ⚙️ 配置说明

### 环境变量
```bash
# 代理设置 (默认: socks5://127.0.0.1:7897)
export TDL_PROXY="socks5://127.0.0.1:7897"

# NAS 挂载路径
export NAS_MOUNT="/path/to/nas"
```

### 修改配置
编辑 `gui.py` 或 `app.py` 中的配置常量：
```python
DEFAULT_PROXY = "socks5://127.0.0.1:7897"
NAS_MOUNT = "/path/to/nas"
MAX_LOCAL_BYTES = 20 * 1024 * 1024 * 1024  # 20 GB
```

## 🔧 依赖说明

| 包名 | 用途 |
|------|------|
| streamlit | Web 界面框架 |
| PySide6 | 桌面 GUI 框架 |
| PyMuPDF | PDF 处理 |
| Pillow | 图像处理 |

## 📝 使用流程

1. **复制 Telegram 链接** - 从频道/群组复制消息链接
2. **粘贴到应用** - 在输入框粘贴链接
3. **一键下载** - 点击下载按钮开始下载
4. **自动处理** - 文件自动转换格式、生成预览
5. **上传 NAS** - 处理完成后自动上传到 NAS
6. **清理本地** - 上传完成后自动删除本地文件

## 🤝 贡献

欢迎提交 Issue 和 Pull Request！

## 📄 许可证

MIT License

## 🙏 致谢

- [tdl](https://github.com/iyear/tdl) - Telegram 下载工具
- [Streamlit](https://streamlit.io/) - Web 应用框架
- [Qt](https://www.qt.io/) - 桌面 GUI 框架
