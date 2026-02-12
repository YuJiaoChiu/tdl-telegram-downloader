"""
Post-processing: organize downloaded files into numbered folders.

For each file:
  1. Create folder T001_filename, T002_filename, ...
  2. Convert to PDF if not already PDF:
     - epub → PDF (via PyMuPDF)
     - zip/rar/7z → extract, find PDFs or images inside, merge images to PDF
     - cbz/cbr → same as zip/rar (comic archives)
     - images (jpg/png/...) → wrap into single-page PDF
     - mobi/azw/djvu → attempt via PyMuPDF
  3. Extract first 15 pages as PNG previews
  4. Final folder contents: 1 PDF + up to 15 PNGs
"""

import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import fitz  # PyMuPDF


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tiff", ".tif"}
ARCHIVE_EXTS = {".zip", ".rar", ".7z", ".cbz", ".cbr"}
EBOOK_EXTS = {".epub", ".mobi", ".azw", ".azw3", ".djvu", ".fb2"}
PDF_EXT = ".pdf"

NUM_PREVIEW_PAGES = 15
PNG_DPI = 72  # low res for fast preview; increase for quality


def natural_sort_key(s: str):
    """Sort key that handles embedded numbers naturally."""
    return [int(c) if c.isdigit() else c.lower() for c in re.split(r"(\d+)", s)]


def safe_filename(name: str, max_len: int = 80) -> str:
    """Clean a filename for use in folder names."""
    # Remove extension
    stem = Path(name).stem
    # Replace problematic chars
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', stem)
    # Collapse whitespace
    stem = re.sub(r'\s+', ' ', stem).strip()
    if len(stem) > max_len:
        stem = stem[:max_len].rstrip()
    return stem


def extract_archive(archive_path: str, dest_dir: str) -> bool:
    """Extract an archive (zip/rar/7z/cbz/cbr) to dest_dir."""
    ext = Path(archive_path).suffix.lower()

    try:
        if ext in (".zip", ".cbz"):
            with zipfile.ZipFile(archive_path, "r") as zf:
                zf.extractall(dest_dir)
            return True

        elif ext in (".rar", ".cbr"):
            # Try 7z first (works for most rar files)
            result = subprocess.run(
                ["7z", "x", archive_path, f"-o{dest_dir}", "-y"],
                capture_output=True, timeout=120,
            )
            return result.returncode == 0

        elif ext == ".7z":
            result = subprocess.run(
                ["7z", "x", archive_path, f"-o{dest_dir}", "-y"],
                capture_output=True, timeout=120,
            )
            return result.returncode == 0

    except Exception:
        pass
    return False


def find_files_recursive(directory: str, extensions: set[str]) -> list[str]:
    """Find all files with given extensions recursively, sorted naturally."""
    found = []
    for root, dirs, files in os.walk(directory):
        for f in files:
            if Path(f).suffix.lower() in extensions:
                found.append(os.path.join(root, f))
    found.sort(key=lambda x: natural_sort_key(os.path.basename(x)))
    return found


def images_to_pdf(image_paths: list[str], output_pdf: str) -> bool:
    """Convert a list of images to a single PDF using PyMuPDF."""
    try:
        doc = fitz.open()
        for img_path in image_paths:
            try:
                img_doc = fitz.open(img_path)
                # If it's a single-page image, insert as page
                if img_doc.page_count > 0:
                    # Get image dimensions
                    page = img_doc[0]
                    rect = page.rect
                    pdf_page = doc.new_page(width=rect.width, height=rect.height)
                    pdf_page.insert_image(rect, filename=img_path)
                img_doc.close()
            except Exception:
                # Try PIL fallback
                try:
                    from PIL import Image
                    img = Image.open(img_path)
                    w, h = img.size
                    pdf_page = doc.new_page(width=w, height=h)
                    pdf_page.insert_image(fitz.Rect(0, 0, w, h), filename=img_path)
                except Exception:
                    continue
        if doc.page_count > 0:
            doc.save(output_pdf)
            doc.close()
            return True
        doc.close()
    except Exception:
        pass
    return False


OFFICE_EXTS = {".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".rtf", ".odt", ".csv"}


def _find_libreoffice() -> str:
    """Return path to LibreOffice soffice binary, or empty string."""
    candidates = [
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        shutil.which("soffice") or "",
        shutil.which("libreoffice") or "",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return ""


def _convert_via_libreoffice(input_path: str, output_pdf: str) -> bool:
    """Convert any file to PDF using LibreOffice (headless)."""
    soffice = _find_libreoffice()
    if not soffice:
        return False
    try:
        with tempfile.TemporaryDirectory() as tmp_out:
            result = subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf",
                 "--outdir", tmp_out, input_path],
                capture_output=True, timeout=120,
            )
            if result.returncode != 0:
                return False
            # Find the generated PDF
            for f in os.listdir(tmp_out):
                if f.lower().endswith(".pdf"):
                    shutil.move(os.path.join(tmp_out, f), output_pdf)
                    return True
    except Exception:
        pass
    return False


def _convert_via_textutil(input_path: str, output_pdf: str) -> bool:
    """Convert text-based files to PDF via macOS textutil → html → then cupsfilter or weasyprint."""
    ext = Path(input_path).suffix.lower()
    supported = {".doc", ".docx", ".rtf", ".odt", ".txt", ".html", ".htm"}
    if ext not in supported:
        return False
    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            html_path = os.path.join(tmp_dir, "output.html")
            result = subprocess.run(
                ["textutil", "-convert", "html", "-output", html_path, input_path],
                capture_output=True, timeout=60,
            )
            if result.returncode != 0:
                return False
            # Try cupsfilter to convert html to pdf
            result2 = subprocess.run(
                ["cupsfilter", html_path],
                capture_output=True, timeout=60,
            )
            if result2.returncode == 0 and result2.stdout:
                with open(output_pdf, "wb") as f:
                    f.write(result2.stdout)
                return True
    except Exception:
        pass
    return False


def convert_to_pdf(input_path: str, output_pdf: str) -> bool:
    """Convert a file to PDF. Returns True if successful.
    
    Tries multiple methods in order:
    1. Direct copy (if already PDF)
    2. PyMuPDF (ebooks, images)
    3. Archive extraction (zip/rar/7z)
    4. LibreOffice (Office docs and many other formats)
    5. macOS textutil (doc/docx/rtf as fallback)
    6. Generic PyMuPDF attempt
    """
    ext = Path(input_path).suffix.lower()

    # Already PDF
    if ext == PDF_EXT:
        if input_path != output_pdf:
            shutil.copy2(input_path, output_pdf)
        return True

    # Ebook formats (epub, mobi, djvu, fb2) — PyMuPDF can open many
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
        # Fallback to LibreOffice
        return _convert_via_libreoffice(input_path, output_pdf)

    # Single image
    if ext in IMAGE_EXTS:
        return images_to_pdf([input_path], output_pdf)

    # Archives: extract and find content
    if ext in ARCHIVE_EXTS:
        with tempfile.TemporaryDirectory() as tmp_dir:
            if not extract_archive(input_path, tmp_dir):
                return False

            # First, look for PDFs inside
            pdfs = find_files_recursive(tmp_dir, {".pdf"})
            if pdfs:
                # Use the first/largest PDF found
                pdfs.sort(key=lambda x: os.path.getsize(x), reverse=True)
                shutil.copy2(pdfs[0], output_pdf)
                return True

            # No PDFs — look for images and merge them
            images = find_files_recursive(tmp_dir, IMAGE_EXTS)
            if images:
                return images_to_pdf(images, output_pdf)

            # Look for Office docs inside the archive
            office_files = find_files_recursive(tmp_dir, OFFICE_EXTS | EBOOK_EXTS | {".txt", ".pdf"})
            if office_files:
                # Try converting the largest one
                office_files.sort(key=lambda x: os.path.getsize(x), reverse=True)
                return convert_to_pdf(office_files[0], output_pdf)

        return False

    # txt / csv files — create a simple text PDF
    if ext in (".txt", ".csv"):
        try:
            doc = fitz.open()
            with open(input_path, "r", errors="replace") as f:
                text = f.read()
            # Split into pages (~3000 chars each)
            page_size = 3000
            for i in range(0, max(len(text), 1), page_size):
                page = doc.new_page(width=595, height=842)  # A4
                chunk = text[i:i + page_size]
                page.insert_text((36, 36), chunk, fontsize=10)
            if doc.page_count > 0:
                doc.save(output_pdf)
                doc.close()
                return True
            doc.close()
        except Exception:
            pass
        return False

    # Office documents — try LibreOffice first, then textutil
    if ext in OFFICE_EXTS:
        if _convert_via_libreoffice(input_path, output_pdf):
            return True
        if _convert_via_textutil(input_path, output_pdf):
            return True
        return False

    # ── Generic fallback for ANY other format ──
    # 1) Try PyMuPDF (it can open many formats)
    try:
        doc = fitz.open(input_path)
        if doc.page_count > 0:
            doc.save(output_pdf)
            doc.close()
            return True
        doc.close()
    except Exception:
        pass

    # 2) Try LibreOffice as last resort
    if _convert_via_libreoffice(input_path, output_pdf):
        return True

    # 3) Try textutil as very last resort
    if _convert_via_textutil(input_path, output_pdf):
        return True

    return False


def extract_preview_pngs(pdf_path: str, output_dir: str, num_pages: int = 15, dpi: int = 150) -> list[str]:
    """Extract first N pages of a PDF as PNG images."""
    pngs = []
    try:
        doc = fitz.open(pdf_path)
        pages_to_extract = min(num_pages, doc.page_count)
        zoom = dpi / 72
        mat = fitz.Matrix(zoom, zoom)

        for i in range(pages_to_extract):
            page = doc[i]
            pix = page.get_pixmap(matrix=mat)
            png_path = os.path.join(output_dir, f"page_{i + 1:03d}.png")
            pix.save(png_path)
            pngs.append(png_path)

        doc.close()
    except Exception as e:
        print(f"Error extracting PNGs from {pdf_path}: {e}")
    return pngs


def process_single_file(src_path: str, dest_folder: str, progress_callback=None) -> dict:
    """
    Process a single downloaded file:
    1. Convert to PDF (if needed)
    2. Extract first 15 pages as PNG
    3. Clean up non-PDF originals

    Returns dict with status info.
    """
    filename = os.path.basename(src_path)
    ext = Path(filename).suffix.lower()
    result = {"file": filename, "status": "ok", "pdf": None, "pngs": 0, "error": None}

    os.makedirs(dest_folder, exist_ok=True)

    # Step 1: Get/convert to PDF
    pdf_name = safe_filename(filename) + ".pdf"
    pdf_path = os.path.join(dest_folder, pdf_name)

    if ext == PDF_EXT:
        # Already PDF, just copy
        shutil.copy2(src_path, pdf_path)
    else:
        # Convert
        if not convert_to_pdf(src_path, pdf_path):
            result["status"] = "failed"
            result["error"] = f"无法转换为 PDF: {ext}"
            # Still copy original as fallback
            shutil.copy2(src_path, os.path.join(dest_folder, filename))
            return result

    result["pdf"] = pdf_name

    # Step 2: Extract preview PNGs
    pngs = extract_preview_pngs(pdf_path, dest_folder, NUM_PREVIEW_PAGES, PNG_DPI)
    result["pngs"] = len(pngs)

    return result


def process_downloads(
    download_dir: str,
    output_dir: str,
    progress_callback=None,
) -> list[dict]:
    """
    Process all files in download_dir:
    - Create numbered folders T001_name, T002_name, ...
    - Convert each to PDF + extract 15 PNG previews

    Args:
        download_dir: directory with downloaded files
        output_dir: destination for organized folders
        progress_callback: function(current, total, filename) called for progress

    Returns:
        List of result dicts.
    """
    os.makedirs(output_dir, exist_ok=True)

    # Gather all non-tmp files
    files = []
    for f in sorted(os.listdir(download_dir), key=natural_sort_key):
        full_path = os.path.join(download_dir, f)
        if os.path.isfile(full_path) and not f.endswith(".tmp") and not f.startswith("."):
            files.append(full_path)

    results = []
    total = len(files)

    for idx, filepath in enumerate(files):
        filename = os.path.basename(filepath)
        folder_name = f"T{idx + 1:03d}_{safe_filename(filename)}"
        dest_folder = os.path.join(output_dir, folder_name)

        if progress_callback:
            progress_callback(idx, total, filename)

        result = process_single_file(filepath, dest_folder)
        result["folder"] = folder_name
        result["src_path"] = filepath
        results.append(result)

    if progress_callback:
        progress_callback(total, total, "完成")

    return results


# ── CLI usage ───────────────────────────────────────────────────
if __name__ == "__main__":
    import sys

    if len(sys.argv) < 3:
        print("Usage: python process.py <download_dir> <output_dir>")
        sys.exit(1)

    dl_dir = sys.argv[1]
    out_dir = sys.argv[2]

    def progress(cur, total, name):
        print(f"  [{cur + 1}/{total}] {name}")

    print(f"Processing {dl_dir} → {out_dir}")
    results = process_downloads(dl_dir, out_dir, progress)

    ok = sum(1 for r in results if r["status"] == "ok")
    fail = sum(1 for r in results if r["status"] == "failed")
    print(f"\nDone: {ok} succeeded, {fail} failed")
    for r in results:
        if r["status"] == "failed":
            print(f"  ❌ {r['file']}: {r['error']}")
