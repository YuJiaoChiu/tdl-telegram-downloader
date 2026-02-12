#!/usr/bin/env python3
"""
TDL Telegram 下载器 - 桌面 GUI
================================
流程：粘贴链接 → 一键下载 → 自动整理
  - 自动过滤图片/视频/Office文档，只下载 PDF/电子书/压缩包等
  - 下载完自动整理：每个文件建 T001 文件夹，放 PDF + 15 张预览 PNG
"""

import json
import os
import re
import shutil
import subprocess
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

# ── Paths ───────────────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
EXPORTS_DIR = os.path.join(BASE_DIR, "exports")
os.makedirs(EXPORTS_DIR, exist_ok=True)

DEFAULT_PROXY = "socks5://127.0.0.1:7897"
DEFAULT_SAVE_DIR = os.path.join(os.path.expanduser("~"), "Downloads", "TDL_Downloads")

# Extensions to SKIP — not downloaded at all
IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "tiff", "svg", "ico", "heic"}
VIDEO_EXTS = {"mp4", "mkv", "avi", "mov", "flv", "wmv", "webm", "m4v", "3gp"}
OFFICE_EXTS = {"doc", "docx", "ppt", "pptx", "xls", "xlsx", "rtf", "odt", "csv"}
SKIP_EXTS = IMAGE_EXTS | VIDEO_EXTS | OFFICE_EXTS

NUM_PREVIEW = 15  # number of preview PNGs to extract


def _get_ext(filename):
    if "." in filename:
        return filename.rsplit(".", 1)[-1].lower()
    return ""


def filter_export_no_media(export_path):
    """Remove image/video/office messages. Returns (filtered_path, kept_count, removed_count)."""
    with open(export_path) as f:
        data = json.load(f)
    msgs = data if isinstance(data, list) else data.get("messages", [])
    kept = []
    removed = 0
    for m in msgs:
        fname = m.get("file", "")
        if not fname:
            removed += 1
            continue
        ext = _get_ext(fname)
        if ext in SKIP_EXTS:
            removed += 1
        else:
            kept.append(m)
    base = os.path.splitext(os.path.basename(export_path))[0]
    out_path = os.path.join(EXPORTS_DIR, f"{base}_filtered.json")
    out_data = {"id": data.get("id", 0), "messages": kept} if isinstance(data, dict) else kept
    with open(out_path, "w") as f:
        json.dump(out_data, f, ensure_ascii=False)
    return out_path, len(kept), removed


# ── TDL command helpers ─────────────────────────────────────────
def build_tdl_cmd(args, proxy=""):
    cmd = ["tdl"]
    if proxy:
        cmd += ["--proxy", proxy]
    cmd += args
    return cmd


def run_tdl_simple(args, proxy="", timeout=60):
    cmd = build_tdl_cmd(args, proxy)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return -1, "", "Command timed out"
    except FileNotFoundError:
        return -1, "", "tdl not found"


# ── Simple file processing (no external tools, no hanging) ──────
def _safe_name(filename):
    """Make a filesystem-safe name."""
    name = os.path.splitext(filename)[0]
    name = re.sub(r'[^\w\s\-.]', '_', name)
    name = re.sub(r'_+', '_', name).strip('_')
    return name[:80] if name else "file"


def _natural_key(s):
    return [int(c) if c.isdigit() else c.lower() for c in re.split(r'(\d+)', s)]


def process_single_file(src_path, dest_folder):
    """
    Process one file:
    1. If PDF → copy to dest_folder
    2. If ebook (epub/mobi/djvu/fb2) → convert to PDF via PyMuPDF
    3. If archive → extract, find PDF inside
    4. Extract 15 PNG previews from the PDF
    5. Otherwise → just copy the file and mark as 'skipped'
    
    Returns dict with status info.
    """
    import fitz  # PyMuPDF - import here to avoid import errors at top level
    
    filename = os.path.basename(src_path)
    ext = os.path.splitext(filename)[1].lower()
    result = {"file": filename, "status": "ok", "pdf": None, "pngs": 0, "error": None}
    
    os.makedirs(dest_folder, exist_ok=True)
    pdf_name = _safe_name(filename) + ".pdf"
    pdf_path = os.path.join(dest_folder, pdf_name)
    
    got_pdf = False
    
    # ── Case 1: Already PDF ──
    if ext == ".pdf":
        shutil.copy2(src_path, pdf_path)
        got_pdf = True
    
    # ── Case 2: Ebook → PyMuPDF ──
    elif ext in {".epub", ".mobi", ".azw", ".azw3", ".djvu", ".fb2", ".xps", ".oxps"}:
        try:
            doc = fitz.open(src_path)
            if doc.page_count > 0:
                doc.save(pdf_path)
                got_pdf = True
            doc.close()
        except Exception as e:
            result["error"] = f"电子书转换失败: {e}"
    
    # ── Case 3: Archive → find PDF inside ──
    elif ext in {".zip", ".cbz"}:
        import zipfile
        import tempfile
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with zipfile.ZipFile(src_path) as zf:
                    zf.extractall(tmp)
                # Find PDFs inside
                for root, _, files in os.walk(tmp):
                    for f in sorted(files):
                        if f.lower().endswith(".pdf") and not f.startswith("."):
                            shutil.copy2(os.path.join(root, f), pdf_path)
                            got_pdf = True
                            break
                    if got_pdf:
                        break
                # If no PDF found, try to find images and merge
                if not got_pdf:
                    imgs = []
                    for root, _, files in os.walk(tmp):
                        for f in sorted(files, key=_natural_key):
                            if _get_ext(f) in {"jpg", "jpeg", "png", "bmp", "gif", "webp", "tiff"}:
                                imgs.append(os.path.join(root, f))
                    if imgs:
                        try:
                            doc = fitz.open()
                            for img_path in imgs:
                                img_doc = fitz.open(img_path)
                                pdf_bytes = img_doc.convert_to_pdf()
                                img_doc.close()
                                img_pdf = fitz.open("pdf", pdf_bytes)
                                doc.insert_pdf(img_pdf)
                                img_pdf.close()
                            if doc.page_count > 0:
                                doc.save(pdf_path)
                                got_pdf = True
                            doc.close()
                        except Exception:
                            pass
        except Exception as e:
            result["error"] = f"解压失败: {e}"
    
    # ── Case 4: Try PyMuPDF as generic handler ──
    elif ext not in {".tmp"}:
        try:
            doc = fitz.open(src_path)
            if doc.page_count > 0:
                doc.save(pdf_path)
                got_pdf = True
            doc.close()
        except Exception:
            pass
    
    # ── No PDF obtained → copy original, mark skipped ──
    if not got_pdf:
        shutil.copy2(src_path, os.path.join(dest_folder, filename))
        if not result["error"]:
            result["error"] = f"无法转为PDF ({ext})"
        result["status"] = "skipped"
        return result
    
    result["pdf"] = pdf_name
    
    # ── Extract 15 preview PNGs ──
    try:
        doc = fitz.open(pdf_path)
        pages_to_extract = min(doc.page_count, NUM_PREVIEW)
        for i in range(pages_to_extract):
            page = doc[i]
            mat = fitz.Matrix(150 / 72, 150 / 72)  # 150 DPI
            pix = page.get_pixmap(matrix=mat)
            png_path = os.path.join(dest_folder, f"preview_{i + 1:02d}.png")
            pix.save(png_path)
            result["pngs"] += 1
        doc.close()
    except Exception as e:
        result["error"] = f"PNG提取失败: {e}"
    
    return result


# ══════════════════════════════════════════════════════════════════
# GUI
# ══════════════════════════════════════════════════════════════════
class TDLApp:
    def __init__(self, root):
        self.root = root
        self.root.title("📥 TDL Telegram 下载器")
        self.root.geometry("800x700")
        self.root.minsize(700, 550)

        self.download_proc = None
        self.downloading = False
        self._build_ui()

    def _build_ui(self):
        # ── Settings ──
        settings = ttk.LabelFrame(self.root, text="⚙️  设置", padding=10)
        settings.pack(fill="x", padx=10, pady=(10, 5))

        r0 = ttk.Frame(settings)
        r0.pack(fill="x", pady=2)
        ttk.Label(r0, text="代理:").pack(side="left")
        self.proxy_var = tk.StringVar(value=DEFAULT_PROXY)
        ttk.Entry(r0, textvariable=self.proxy_var, width=32).pack(side="left", padx=5)
        self.login_label = ttk.Label(r0, text="", foreground="gray")
        self.login_label.pack(side="left", padx=(10, 5))
        ttk.Button(r0, text="检查登录", command=self._check_login).pack(side="left")

        r1 = ttk.Frame(settings)
        r1.pack(fill="x", pady=2)
        ttk.Label(r1, text="保存位置:").pack(side="left")
        self.save_dir_var = tk.StringVar(value=DEFAULT_SAVE_DIR)
        ttk.Entry(r1, textvariable=self.save_dir_var, width=50).pack(side="left", padx=5)
        ttk.Button(r1, text="浏览…", command=self._browse_dir).pack(side="left")

        # ── Input ──
        input_frame = ttk.LabelFrame(self.root, text="📥  下载", padding=10)
        input_frame.pack(fill="x", padx=10, pady=5)

        r2 = ttk.Frame(input_frame)
        r2.pack(fill="x", pady=2)
        ttk.Label(r2, text="链接:").pack(side="left")
        self.link_var = tk.StringVar()
        ttk.Entry(r2, textvariable=self.link_var, width=60).pack(side="left", padx=5)
        self.link_var.trace_add("write", self._on_link_change)

        r3 = ttk.Frame(input_frame)
        r3.pack(fill="x", pady=2)
        ttk.Label(r3, text="频道ID:").pack(side="left")
        self.chat_id_var = tk.StringVar()
        ttk.Entry(r3, textvariable=self.chat_id_var, width=20).pack(side="left", padx=5)
        ttk.Label(r3, text="Topic ID:").pack(side="left", padx=(10, 0))
        self.topic_id_var = tk.StringVar()
        ttk.Entry(r3, textvariable=self.topic_id_var, width=12).pack(side="left", padx=5)
        ttk.Label(r3, text="(留空=整个频道)").pack(side="left")

        r4 = ttk.Frame(input_frame)
        r4.pack(fill="x", pady=(8, 2))
        ttk.Label(r4, text="线程:").pack(side="left")
        self.threads_var = tk.IntVar(value=4)
        ttk.Spinbox(r4, from_=1, to=16, textvariable=self.threads_var, width=3).pack(side="left", padx=(2, 8))
        ttk.Label(r4, text="并发:").pack(side="left")
        self.limit_var = tk.IntVar(value=2)
        ttk.Spinbox(r4, from_=1, to=8, textvariable=self.limit_var, width=3).pack(side="left", padx=(2, 15))

        self.go_btn = ttk.Button(r4, text="▶️  一键下载", command=self._go)
        self.go_btn.pack(side="left", padx=(0, 10))
        self.stop_btn = ttk.Button(r4, text="⏹ 停止", command=self._stop, state="disabled")
        self.stop_btn.pack(side="left")

        # ── Progress ──
        prog_frame = ttk.Frame(self.root)
        prog_frame.pack(fill="x", padx=10, pady=(5, 0))

        self.progress = ttk.Progressbar(prog_frame, mode="determinate")
        self.progress.pack(fill="x")

        self.status_var = tk.StringVar(value="就绪 — 粘贴链接后点「一键下载」")
        status_label = ttk.Label(self.root, textvariable=self.status_var, foreground="#555")
        status_label.pack(anchor="w", padx=12)

        # ── Log ──
        self.log = scrolledtext.ScrolledText(self.root, height=20, state="disabled",
                                             font=("Menlo", 11), wrap="word",
                                             bg="#1e1e1e", fg="#d4d4d4",
                                             insertbackground="white")
        self.log.pack(fill="both", expand=True, padx=10, pady=(5, 10))
        # Tag for colored text
        self.log.tag_config("ok", foreground="#4ec9b0")
        self.log.tag_config("err", foreground="#f44747")
        self.log.tag_config("warn", foreground="#dcdcaa")
        self.log.tag_config("info", foreground="#569cd6")
        self.log.tag_config("dim", foreground="#808080")

    # ── UI helpers ──────────────────────────────────────────────
    def _log(self, msg, tag=None):
        def _do():
            self.log.config(state="normal")
            self.log.insert("end", msg + "\n", tag)
            self.log.see("end")
            self.log.config(state="disabled")
        self.root.after(0, _do)

    def _set_progress(self, value):
        self.root.after(0, lambda: self.progress.configure(value=value))

    def _set_status(self, text):
        self.root.after(0, lambda: self.status_var.set(text))

    def _set_buttons(self, running):
        def _do():
            self.go_btn.config(state="disabled" if running else "normal")
            self.stop_btn.config(state="normal" if running else "disabled")
        self.root.after(0, _do)

    def _browse_dir(self):
        d = filedialog.askdirectory(title="选择保存位置")
        if d:
            self.save_dir_var.set(d)

    def _on_link_change(self, *_):
        link = self.link_var.get().strip()
        if not link:
            return
        m = re.match(r"https?://t\.me/c/(\d+)/(\d+)(?:/\d+)?", link)
        if m:
            self.chat_id_var.set(m.group(1))
            self.topic_id_var.set(m.group(2))
            return
        m = re.match(r"https?://t\.me/([^/]+)/(\d+)(?:/\d+)?", link)
        if m:
            self.chat_id_var.set(m.group(1))
            self.topic_id_var.set(m.group(2))

    def _check_login(self):
        self.login_label.config(text="检查中…", foreground="orange")
        self.root.update()
        code, _, _ = run_tdl_simple(["chat", "ls", "-o", "json"], self.proxy_var.get(), timeout=15)
        if code == 0:
            self.login_label.config(text="✅ 已登录", foreground="green")
        else:
            self.login_label.config(text="❌ 未登录", foreground="red")
            messagebox.showinfo("登录提示", "请先在终端运行:\n\ntdl login -T code\n\n或\n\ntdl login -T qr")

    # ── Main flow ───────────────────────────────────────────────
    def _go(self):
        chat_id = self.chat_id_var.get().strip()
        if not chat_id:
            messagebox.showwarning("提示", "请输入频道链接或 ID")
            return
        save_dir = self.save_dir_var.get().strip()
        if not save_dir:
            messagebox.showwarning("提示", "请选择保存位置")
            return
        os.makedirs(save_dir, exist_ok=True)

        self._set_buttons(True)
        self.downloading = True
        self._set_progress(0)
        threading.Thread(target=self._run_all, args=(chat_id, save_dir), daemon=True).start()

    def _stop(self):
        self.downloading = False
        if self.download_proc and self.download_proc.poll() is None:
            self.download_proc.terminate()
            try:
                self.download_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.download_proc.kill()
        self._set_status("⏹ 已停止")
        self._log("⏹ 用户停止", "warn")

    def _run_all(self, chat_id, save_dir):
        proxy = self.proxy_var.get().strip()
        topic_id = self.topic_id_var.get().strip()

        # ════════════ STEP 1: Export ════════════
        suffix = f"_topic_{topic_id}" if topic_id else ""
        export_file = os.path.join(EXPORTS_DIR, f"quick_{chat_id}{suffix}.json")
        args = ["chat", "export", "-c", chat_id, "-o", export_file]
        if topic_id:
            args += ["--topic", topic_id]

        self._set_status("① 导出消息列表…")
        self._log(f"═══ 步骤 ① 导出消息列表 ═══", "info")
        self._log(f"   频道={chat_id}  Topic={topic_id or '全部'}", "dim")

        code, _, stderr = run_tdl_simple(args, proxy, timeout=600)
        if code != 0:
            self._log(f"❌ 导出失败: {stderr}", "err")
            self._set_status("❌ 导出失败")
            self._set_buttons(False)
            self.downloading = False
            return

        try:
            with open(export_file) as f:
                data = json.load(f)
            msgs = data if isinstance(data, list) else data.get("messages", [])
            total_raw = len(msgs)
        except Exception:
            total_raw = 0
        self._log(f"   导出完成: 共 {total_raw} 条消息", "ok")

        # ════════════ STEP 1.5: Filter ════════════
        self._set_status("过滤图片/视频/Office…")
        filtered_file, kept, removed = filter_export_no_media(export_file)
        self._log(f"   过滤: 保留 {kept} 个, 跳过 {removed} 个 (图片/视频/Office/无文件)", "warn")

        if kept == 0:
            self._log("⚠️ 过滤后没有可下载的文件", "warn")
            self._set_status("⚠️ 没有文件可下载")
            self._set_buttons(False)
            self.downloading = False
            return

        if not self.downloading:
            self._set_buttons(False)
            return

        # ════════════ STEP 2: Download ════════════
        self._log(f"\n═══ 步骤 ② 下载 {kept} 个文件 ═══", "info")
        self._log(f"   目标: {save_dir}", "dim")
        self._set_status(f"② 下载中… (共 {kept} 个文件)")

        dl_args = ["dl", "-f", filtered_file,
                   "-d", save_dir,
                   "-t", str(self.threads_var.get()),
                   "-l", str(self.limit_var.get()),
                   "--skip-same", "--continue"]

        cmd = build_tdl_cmd(dl_args, proxy)
        self.download_proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=False,
        )

        # Track new files in download dir
        existing = set()
        try:
            existing = set(os.listdir(save_dir))
        except OSError:
            pass
        file_count = 0

        stderr_buf = bytearray()
        all_stderr = b""
        buf_lock = threading.Lock()

        def _reader():
            nonlocal all_stderr
            try:
                while True:
                    chunk = self.download_proc.stderr.read(512)
                    if not chunk:
                        break
                    with buf_lock:
                        stderr_buf.extend(chunk)
                    all_stderr += chunk
            except Exception:
                pass

        reader = threading.Thread(target=_reader, daemon=True)
        reader.start()

        start_time = time.time()
        last_file_logged = ""

        while self.download_proc.poll() is None:
            time.sleep(0.3)
            if not self.downloading:
                self.download_proc.terminate()
                try:
                    self.download_proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.download_proc.kill()
                break

            # Parse stderr for progress
            with buf_lock:
                raw = bytes(stderr_buf)
                stderr_buf.clear()
            if raw:
                text = raw.decode("utf-8", errors="replace")
                for seg in text.replace("\n", "\r").split("\r"):
                    seg = seg.strip()
                    if not seg:
                        continue

                    # Percentage
                    pct_m = re.search(r"(\d+\.?\d*)%", seg)
                    if pct_m:
                        self._set_progress(float(pct_m.group(1)))

                    # Speed info
                    spd_m = re.search(
                        r"\[([^\]]*\d+\.?\d*\s*[KMGT]?i?B)\s+in\s+[^;]+;\s*([^\]]+)\]", seg)
                    if spd_m:
                        elapsed = int(time.time() - start_time)
                        m, s = divmod(elapsed, 60)
                        ts = f"{m}m{s:02d}s" if m else f"{s}s"
                        self._set_status(
                            f"② 下载中 | {spd_m.group(1)} | {spd_m.group(2).strip()} | {ts}")

                    # Current file being downloaded
                    fm = re.search(r":\d+~?\s+(.+?)\s+\.\.\.", seg)
                    if fm:
                        fn = fm.group(1).strip()
                        if fn != last_file_logged:
                            last_file_logged = fn
                            self._log(f"   ⬇️ {fn}", "dim")

            # Count completed files
            try:
                now_files = set(os.listdir(save_dir))
                new = now_files - existing
                done = [f for f in new if not f.endswith(".tmp") and not f.startswith(".")]
                if len(done) > file_count:
                    file_count = len(done)
                    self._set_status(f"② 下载中… 已完成 {file_count} / {kept}")
            except OSError:
                pass

        self.download_proc.wait()
        reader.join(timeout=3)
        rc = self.download_proc.returncode
        self.download_proc = None

        if not self.downloading:
            self._log("⏹ 下载已停止", "warn")
            self._set_status("⏹ 已停止")
            self._set_buttons(False)
            return

        if rc != 0:
            err = all_stderr.decode("utf-8", errors="replace")[-300:]
            self._log(f"❌ 下载出错 (code={rc})", "err")
            self._log(err, "dim")
            self._set_status("❌ 下载出错")
            self._set_buttons(False)
            self.downloading = False
            return

        self._set_progress(100)
        self._log(f"   ✅ 下载完成！共 {file_count} 个文件\n", "ok")

        # ════════════ STEP 3: Auto Process ════════════
        self._log(f"═══ 步骤 ③ 自动整理 ═══", "info")
        self._set_status("③ 整理中…")
        self._do_process(save_dir)

        self._set_buttons(False)
        self.downloading = False

    # ── Processing ──────────────────────────────────────────────
    def _do_process(self, save_dir):
        out_dir = os.path.join(save_dir, "Organized")
        os.makedirs(out_dir, exist_ok=True)

        # Gather all files (skip .tmp, hidden, and the Organized folder itself)
        files = []
        for f in sorted(os.listdir(save_dir), key=_natural_key):
            if f == "Organized" or f.startswith(".") or f.endswith(".tmp"):
                continue
            fp = os.path.join(save_dir, f)
            if os.path.isfile(fp):
                files.append(fp)

        if not files:
            self._log("   ⚠️ 没有可整理的文件", "warn")
            self._set_status("✅ 下载完成（无需整理）")
            return

        total = len(files)
        ok = 0
        fail = 0
        skip = 0
        cleaned = 0
        self._log(f"   共 {total} 个文件需要整理", "dim")
        self._log(f"   输出: {out_dir}\n", "dim")

        for idx, filepath in enumerate(files):
            filename = os.path.basename(filepath)
            folder_name = f"T{idx + 1:03d}_{_safe_name(filename)}"
            dest_folder = os.path.join(out_dir, folder_name)

            # Skip already processed
            if os.path.isdir(dest_folder) and os.listdir(dest_folder):
                ok += 1
                # Delete original if it still exists
                if os.path.isfile(filepath):
                    try:
                        os.remove(filepath)
                        cleaned += 1
                    except OSError:
                        pass
                self._set_progress((idx + 1) / total * 100)
                self._set_status(f"③ 整理 {idx + 1}/{total} (跳过已有)")
                continue

            self._set_status(f"③ 整理 {idx + 1}/{total}: {filename[:50]}")
            self._log(f"   [{idx + 1}/{total}] {filename}", "dim")

            result = process_single_file(filepath, dest_folder)

            if result["status"] == "ok":
                ok += 1
                self._log(f"   ✅ → {folder_name}  (PDF + {result['pngs']} 张预览)", "ok")
                # Delete original — already copied/converted to organized folder
                try:
                    os.remove(filepath)
                    cleaned += 1
                except OSError:
                    pass
            elif result["status"] == "skipped":
                skip += 1
                self._log(f"   ⏭ → {folder_name}  ({result.get('error', '无法转PDF，已复制原文件')})", "warn")
                # Also delete original — file was copied to organized folder
                try:
                    os.remove(filepath)
                    cleaned += 1
                except OSError:
                    pass
            else:
                fail += 1
                self._log(f"   ❌ {result.get('error', '失败')} — 保留原文件", "err")

            self._set_progress((idx + 1) / total * 100)

        self._set_progress(100)
        self._log(f"\n🏁 全部完成！", "ok")
        self._log(f"   ✅ 成功: {ok}  ⏭ 跳过: {skip}  ❌ 失败: {fail}", "ok")
        self._log(f"   🗑️ 已清理 {cleaned} 个原始下载文件", "dim")
        self._log(f"   📁 输出: {out_dir}", "info")
        self._set_status(f"✅ 全部完成 (成功{ok} / 跳过{skip} / 失败{fail})")


# ── Main ────────────────────────────────────────────────────────
def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("aqua")
    except Exception:
        pass
    TDLApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
