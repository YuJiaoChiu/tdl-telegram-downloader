"""
文件处理核心模块：下载文件 → 创建文件夹 → 转PDF → 提取15张预览图
"""

import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Optional

import fitz  # PyMuPDF

# ── 配置 ─────────────────────────────────────────────────────────
NUM_PREVIEW_PAGES = 15
PNG_DPI = 150  # 预览图清晰度

# 文件类型定义
ARCHIVE_EXTS = {".zip", ".rar", ".7z", ".cbz", ".cbr"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tiff", ".tif"}
EBOOK_EXTS = {".epub", ".mobi", ".azw", ".azw3", ".djvu", ".fb2"}
OFFICE_EXTS = {".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".rtf", ".odt", ".csv"}


# ── 工具函数 ─────────────────────────────────────────────────────

def safe_filename(name: str, max_len: int = 60) -> str:
    """清理文件名，用于文件夹命名"""
    stem = Path(name).stem
    # 替换非法字符
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', stem)
    # 合并连续空格
    stem = re.sub(r'\s+', ' ', stem).strip()
    # 限制长度
    if len(stem) > max_len:
        stem = stem[:max_len].rstrip()
    return stem or "file"


def find_libreoffice() -> Optional[str]:
    """查找 LibreOffice 可执行文件 (macOS + Windows + Linux)"""
    import platform
    candidates = [
        shutil.which("soffice"),
        shutil.which("libreoffice"),
    ]
    if platform.system() == "Darwin":
        candidates += [
            "/Applications/LibreOffice.app/Contents/MacOS/soffice",
            "/Applications/LibreOffice.app/Contents/MacOS/soffice.bin",
        ]
    elif platform.system() == "Windows":
        for pf in [os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")]:
            if pf:
                candidates.append(os.path.join(pf, "LibreOffice", "program", "soffice.exe"))
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


# ── 核心转换函数 ─────────────────────────────────────────────────

def extract_archive(archive_path: str, dest_dir: str) -> bool:
    """解压压缩包到目标目录"""
    ext = Path(archive_path).suffix.lower()
    
    try:
        if ext in (".zip", ".cbz"):
            with zipfile.ZipFile(archive_path, 'r') as zf:
                zf.extractall(dest_dir)
            return True
        
        # RAR, 7Z 等使用 7z 命令
        if shutil.which("7z"):
            result = subprocess.run(
                ["7z", "x", archive_path, f"-o{dest_dir}", "-y"],
                capture_output=True, timeout=120
            )
            return result.returncode == 0
            
    except Exception as e:
        print(f"解压失败 {archive_path}: {e}")
    
    return False


def find_files_by_ext(directory: str, extensions: set) -> list:
    """递归查找指定扩展名的文件，按自然排序"""
    found = []
    for root, _, files in os.walk(directory):
        for f in files:
            if Path(f).suffix.lower() in extensions:
                found.append(os.path.join(root, f))
    
    # 自然排序
    found.sort(key=lambda x: [int(c) if c.isdigit() else c.lower() 
                              for c in re.split(r'(\d+)', os.path.basename(x))])
    return found


def images_to_pdf(image_paths: list, output_pdf: str) -> bool:
    """将多张图片合并为PDF"""
    if not image_paths:
        return False
    
    try:
        doc = fitz.open()
        for img_path in image_paths:
            try:
                # 用 PyMuPDF 打开图片
                img_doc = fitz.open(img_path)
                if img_doc.page_count > 0:
                    rect = img_doc[0].rect
                    page = doc.new_page(width=rect.width, height=rect.height)
                    page.insert_image(rect, filename=img_path)
                img_doc.close()
            except Exception:
                # PIL 备选
                try:
                    from PIL import Image
                    img = Image.open(img_path)
                    if img.mode in ('RGBA', 'P'):
                        img = img.convert('RGB')
                    w, h = img.size
                    page = doc.new_page(width=w, height=h)
                    page.insert_image(fitz.Rect(0, 0, w, h), filename=img_path)
                except Exception:
                    continue
        
        if doc.page_count > 0:
            doc.save(output_pdf)
            doc.close()
            return True
        doc.close()
    except Exception as e:
        print(f"图片转PDF失败: {e}")
    
    return False


def convert_with_libreoffice(input_path: str, output_pdf: str) -> bool:
    """使用 LibreOffice 转换文档为 PDF"""
    soffice = find_libreoffice()
    if not soffice:
        return False
    
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            result = subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", 
                 "--outdir", tmp_dir, input_path],
                capture_output=True, timeout=180
            )
            if result.returncode != 0:
                return False
            
            # 找到生成的PDF
            for f in os.listdir(tmp_dir):
                if f.lower().endswith(".pdf"):
                    shutil.move(os.path.join(tmp_dir, f), output_pdf)
                    return True
    except Exception as e:
        print(f"LibreOffice 转换失败: {e}")
    
    return False


def convert_to_pdf(input_path: str, output_pdf: str) -> bool:
    """
    将任意文件转换为 PDF
    
    优先级：
    1. 已经是PDF -> 直接复制
    2. 图片 -> 转为PDF
    3. 电子书(epub/mobi等) -> PyMuPDF转换
    4. Office文档 -> LibreOffice转换
    5. 文本文件 -> 生成文本PDF
    6. 其他 -> 尝试PyMuPDF或LibreOffice
    """
    ext = Path(input_path).suffix.lower()
    
    # 1. 已经是PDF
    if ext == ".pdf":
        shutil.copy2(input_path, output_pdf)
        return True
    
    # 2. 单张图片
    if ext in IMAGE_EXTS:
        return images_to_pdf([input_path], output_pdf)
    
    # 3. 电子书格式
    if ext in EBOOK_EXTS:
        try:
            doc = fitz.open(input_path)
            if doc.page_count > 0:
                doc.save(output_pdf)
                doc.close()
                return True
            doc.close()
        except Exception:
            pass
        # 备选：LibreOffice
        return convert_with_libreoffice(input_path, output_pdf)
    
    # 4. Office文档
    if ext in OFFICE_EXTS:
        return convert_with_libreoffice(input_path, output_pdf)
    
    # 5. 文本文件
    if ext in (".txt", ".csv", ".md"):
        try:
            doc = fitz.open()
            with open(input_path, "r", encoding="utf-8", errors="ignore") as f:
                text = f.read()
            
            # 每页约3000字符
            page_size = 3000
            for i in range(0, max(len(text), 1), page_size):
                page = doc.new_page(width=595, height=842)  # A4
                chunk = text[i:i+page_size]
                page.insert_text((36, 36), chunk, fontsize=10, fontname="helv")
            
            if doc.page_count > 0:
                doc.save(output_pdf)
                doc.close()
                return True
            doc.close()
        except Exception as e:
            print(f"文本转PDF失败: {e}")
        return False
    
    # 6. 其他格式，尝试PyMuPDF
    try:
        doc = fitz.open(input_path)
        if doc.page_count > 0:
            doc.save(output_pdf)
            doc.close()
            return True
        doc.close()
    except Exception:
        pass
    
    # 7. 最后尝试LibreOffice
    return convert_with_libreoffice(input_path, output_pdf)


def handle_archive(archive_path: str, output_pdf: str) -> bool:
    """
    处理压缩包：解压 -> 找PDF或转换 -> 生成PDF
    
    策略：
    1. 解压到临时目录
    2. 找里面的PDF文件，有就直接用最大的那个
    3. 没有PDF就找图片，合成PDF
    4. 没有图片就找其他可转换文件
    5. 都没找到返回False
    """
    with tempfile.TemporaryDirectory() as tmp_dir:
        # 1. 解压
        if not extract_archive(archive_path, tmp_dir):
            return False
        
        # 2. 找PDF
        pdfs = find_files_by_ext(tmp_dir, {".pdf"})
        if pdfs:
            # 用最大的PDF
            pdfs.sort(key=lambda x: os.path.getsize(x), reverse=True)
            shutil.copy2(pdfs[0], output_pdf)
            return True
        
        # 3. 找图片合成PDF
        images = find_files_by_ext(tmp_dir, IMAGE_EXTS)
        if images:
            return images_to_pdf(images, output_pdf)
        
        # 4. 找可转换的文档（Office、电子书等）
        docs = find_files_by_ext(tmp_dir, OFFICE_EXTS | EBOOK_EXTS | {".txt"})
        if docs:
            # 用最大的文件尝试转换
            docs.sort(key=lambda x: os.path.getsize(x), reverse=True)
            return convert_to_pdf(docs[0], output_pdf)
    
    return False


# ── 主处理函数 ───────────────────────────────────────────────────

def extract_preview_pngs(pdf_path: str, output_dir: str, num_pages: int = 15) -> int:
    """
    从PDF提取前N页为PNG预览图
    
    返回：实际提取的页数
    """
    if not os.path.exists(pdf_path):
        return 0
    
    try:
        doc = fitz.open(pdf_path)
        pages_to_extract = min(num_pages, doc.page_count)
        
        zoom = PNG_DPI / 72
        mat = fitz.Matrix(zoom, zoom)
        
        for i in range(pages_to_extract):
            page = doc[i]
            pix = page.get_pixmap(matrix=mat)
            png_path = os.path.join(output_dir, f"page_{i+1:03d}.png")
            pix.save(png_path)
        
        doc.close()
        return pages_to_extract
        
    except Exception as e:
        print(f"提取预览图失败: {e}")
        return 0


def process_file(src_path: str, output_dir: str, index: int = 0) -> dict:
    """
    处理单个下载的文件
    
    流程：
    1. 创建文件夹 T{index:03d}_{safe_name}
    2. 如果是压缩包 -> 解压处理 -> 得到PDF
    3. 如果不是PDF -> 尝试转换
    4. 如果是PDF -> 直接使用
    5. 提取15张预览图
    
    Args:
        src_path: 源文件路径
        output_dir: 输出目录（NAS或本地）
        index: 文件序号，用于文件夹命名
    
    Returns:
        {
            "status": "ok" | "skipped" | "failed",
            "folder": 文件夹名称,
            "pdf": PDF文件名或None,
            "pngs": 提取的预览图数量,
            "error": 错误信息或None
        }
    """
    filename = os.path.basename(src_path)
    ext = Path(filename).suffix.lower()
    
    # 创建目标文件夹
    folder_name = f"T{index:03d}_{safe_filename(filename)}"
    dest_folder = os.path.join(output_dir, folder_name)
    os.makedirs(dest_folder, exist_ok=True)
    
    result = {
        "status": "ok",
        "folder": folder_name,
        "pdf": None,
        "pngs": 0,
        "error": None
    }
    
    # 确定PDF输出路径
    pdf_name = safe_filename(filename) + ".pdf"
    pdf_path = os.path.join(dest_folder, pdf_name)
    
    # ── 核心处理逻辑 ─────────────────────────
    success = False
    
    # 1. 压缩包处理
    if ext in ARCHIVE_EXTS:
        print(f"  📦 解压处理: {filename}")
        success = handle_archive(src_path, pdf_path)
        if not success:
            result["status"] = "failed"
            result["error"] = "压缩包解压后无有效内容"
            return result
    
    # 2. 普通文件转换
    elif ext != ".pdf":
        print(f"  🔄 转换PDF: {filename}")
        success = convert_to_pdf(src_path, pdf_path)
        if not success:
            result["status"] = "failed"
            result["error"] = f"无法转换格式: {ext}"
            # 保留原文件作为后备
            shutil.copy2(src_path, os.path.join(dest_folder, filename))
            return result
    
    # 3. 已经是PDF
    else:
        print(f"  📄 复制PDF: {filename}")
        shutil.copy2(src_path, pdf_path)
        success = True
    
    # ── 提取预览图 ──────────────────────────
    if success and os.path.exists(pdf_path):
        result["pdf"] = pdf_name
        num_pngs = extract_preview_pngs(pdf_path, dest_folder, NUM_PREVIEW_PAGES)
        result["pngs"] = num_pngs
        print(f"  ✅ 完成: {pdf_name} + {num_pngs}张预览")
    
    return result


# ── 批量处理 ─────────────────────────────────────────────────────

def process_downloads(
    download_dir: str, 
    output_dir: str,
    progress_callback=None
) -> list:
    """
    批量处理下载目录中的所有文件
    
    Args:
        download_dir: 下载目录
        output_dir: 输出目录
        progress_callback: 进度回调函数(current, total, filename)
    
    Returns:
        处理结果列表
    """
    os.makedirs(output_dir, exist_ok=True)
    
    # 收集所有非临时文件
    files = []
    for f in os.listdir(download_dir):
        if f.startswith(".") or f.endswith(".tmp"):
            continue
        full_path = os.path.join(download_dir, f)
        if os.path.isfile(full_path):
            files.append(full_path)
    
    # 自然排序
    files.sort(key=lambda x: [int(c) if c.isdigit() else c.lower() 
                              for c in re.split(r'(\d+)', os.path.basename(x))])
    
    results = []
    total = len(files)
    
    for idx, filepath in enumerate(files, 1):
        filename = os.path.basename(filepath)
        
        if progress_callback:
            progress_callback(idx, total, filename)
        
        print(f"[{idx}/{total}] 处理: {filename}")
        result = process_file(filepath, output_dir, index=idx)
        result["src_path"] = filepath
        results.append(result)
    
    if progress_callback:
        progress_callback(total, total, "完成")
    
    return results


# ── CLI 测试 ─────────────────────────────────────────────────────
if __name__ == "__main__":
    import sys
    
    if len(sys.argv) < 3:
        print("用法: python process.py <下载目录> <输出目录>")
        print("示例: python process.py ./downloads ./processed")
        sys.exit(1)
    
    dl_dir = sys.argv[1]
    out_dir = sys.argv[2]
    
    if not os.path.isdir(dl_dir):
        print(f"错误: 下载目录不存在: {dl_dir}")
        sys.exit(1)
    
    print(f"处理: {dl_dir} -> {out_dir}")
    print("-" * 50)
    
    def show_progress(cur, total, name):
        pass  # 已在process_file中打印
    
    results = process_downloads(dl_dir, out_dir, show_progress)
    
    # 统计
    ok = sum(1 for r in results if r["status"] == "ok")
    failed = sum(1 for r in results if r["status"] == "failed")
    total_pngs = sum(r["pngs"] for r in results)
    
    print("-" * 50)
    print(f"完成: ✅ {ok} 成功 | ❌ {failed} 失败 | 共 {len(results)} 个文件")
    print(f"      生成 {total_pngs} 张预览图")
    
    if failed > 0:
        print("\n失败列表:")
        for r in results:
            if r["status"] == "failed":
                print(f"  ❌ {r['folder']}: {r['error']}")
