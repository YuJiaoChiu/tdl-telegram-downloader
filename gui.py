#!/usr/bin/env python3
"""
TDL Telegram 下载器 - 桌面 GUI
================================
流程：选保存位置 → 粘贴链接 → 点下载 → 自动整理
下载和整理在后台并行，互不阻塞。
"""

import json
import os
import re
import subprocess
import sys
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

# Extensions to SKIP (images & videos)
IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "tiff", "svg", "ico", "heic"}
VIDEO_EXTS = {"mp4", "mkv", "avi", "mov", "flv", "wmv", "webm", "m4v", "3gp"}
SKIP_EXTS = IMAGE_EXTS | VIDEO_EXTS


def _get_ext(filename):
    if "." in filename:
        return filename.rsplit(".", 1)[-1].lower()
    return ""


def filter_export_no_media(export_path):
    """Remove image/video messages from export file. Returns (filtered_path, kept, removed)."""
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


# ── TDL helpers ─────────────────────────────────────────────────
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


# ── GUI ─────────────────────────────────────────────────────────
class TDLApp:
    def __init__(self, root):
        self.root = root
        self.root.title("📥 TDL Telegram 下载器")
        self.root.geometry("750x650")
        self.root.minsize(650, 550)

        self.download_proc = None
        self.downloading = False

        self._build_ui()

    def _build_ui(self):
        # ── 设置区 ──
        settings = ttk.LabelFrame(self.root, text="⚙️  设置", padding=10)
        settings.pack(fill="x", padx=10, pady=(10, 5))

        # 代理
        r0 = ttk.Frame(settings)
        r0.pack(fill="x", pady=2)
        ttk.Label(r0, text="代理:").pack(side="left")
        self.proxy_var = tk.StringVar(value=DEFAULT_PROXY)
        ttk.Entry(r0, textvariable=self.proxy_var, width=35).pack(side="left", padx=5)
        self.login_label = ttk.Label(r0, text="", foreground="gray")
        self.login_label.pack(side="left", padx=(10, 5))
        ttk.Button(r0, text="检查登录", command=self._check_login).pack(side="left")

        # 保存位置
        r1 = ttk.Frame(settings)
        r1.pack(fill="x", pady=2)
        ttk.Label(r1, text="保存位置:").pack(side="left")
        self.save_dir_var = tk.StringVar(value=DEFAULT_SAVE_DIR)
        ttk.Entry(r1, textvariable=self.save_dir_var, width=50).pack(side="left", padx=5)
        ttk.Button(r1, text="浏览…", command=self._browse_dir).pack(side="left")

        # 自动整理开关
        r1b = ttk.Frame(settings)
        r1b.pack(fill="x", pady=2)
        self.auto_process_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(r1b, text="下载完成后自动整理（转PDF + 提取预览图 → 保存到 Organized 子文件夹）",
                        variable=self.auto_process_var).pack(side="left")

        # ── 输入区 ──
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

        # 下载参数 + 按钮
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

        # ── 进度区 ──
        self.progress = ttk.Progressbar(self.root, mode="determinate")
        self.progress.pack(fill="x", padx=10, pady=(5, 0))
        self.status_var = tk.StringVar(value="就绪 — 粘贴链接后点「一键下载」")
        ttk.Label(self.root, textvariable=self.status_var, foreground="gray").pack(anchor="w", padx=12)

        # ── 日志区 ──
        self.log = scrolledtext.ScrolledText(self.root, height=18, state="disabled",
                                             font=("Menlo", 11), wrap="word")
        self.log.pack(fill="both", expand=True, padx=10, pady=(5, 10))

    # ── Helpers ─────────────────────────────────────────────────
    def _log(self, msg):
        def _do():
            self.log.config(state="normal")
            self.log.insert("end", msg + "\n")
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

    # ── 一键下载 ────────────────────────────────────────────────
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

        # Run export + download + (optional) process in background
        threading.Thread(target=self._run_all, args=(chat_id, save_dir), daemon=True).start()

    def _run_all(self, chat_id, save_dir):
        proxy = self.proxy_var.get().strip()
        topic_id = self.topic_id_var.get().strip()

        # ── Step 1: Export ──
        suffix = f"_topic_{topic_id}" if topic_id else ""
        export_file = os.path.join(EXPORTS_DIR, f"quick_{chat_id}{suffix}.json")
        args = ["chat", "export", "-c", chat_id, "-o", export_file]
        if topic_id:
            args += ["--topic", topic_id]

        self._set_status("① 导出消息列表…")
        self._log(f"📤 导出消息列表: 频道={chat_id} Topic={topic_id or '全部'}")

        code, _, stderr = run_tdl_simple(args, proxy, timeout=600)
        if code != 0:
            self._log(f"❌ 导出失败: {stderr}")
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
        self._log(f"✅ 导出成功: {total_raw} 条消息")

        # ── Step 1.5: Filter out images & videos ──
        self._set_status("过滤图片/视频…")
        filtered_file, kept, removed = filter_export_no_media(export_file)
        self._log(f"🔍 过滤: 保留 {kept} 个文件，跳过 {removed} 个图片/视频/无文件消息")
        total = kept

        if total == 0:
            self._log("⚠️ 过滤后没有可下载的文件")
            self._set_status("⚠️ 没有文件")
            self._set_buttons(False)
            self.downloading = False
            return

        if not self.downloading:
            self._set_buttons(False)
            return

        # ── Step 2: Download ──
        dl_args = ["dl", "-f", filtered_file,
                   "-d", save_dir,
                   "-t", str(self.threads_var.get()),
                   "-l", str(self.limit_var.get()),
                   "--skip-same", "--continue"]

        self._set_status(f"② 下载中… ({total} 个文件 → {save_dir})")
        self._log(f"⬇️ 开始下载 {total} 个文件 → {save_dir}")

        cmd = build_tdl_cmd(dl_args, proxy)
        self.download_proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=False,
        )

        stderr_buf = bytearray()
        all_stderr = b""

        def _read():
            nonlocal all_stderr
            try:
                while True:
                    chunk = self.download_proc.stderr.read(512)
                    if not chunk:
                        break
                    stderr_buf.extend(chunk)
                    all_stderr += chunk
            except Exception:
                pass

        t = threading.Thread(target=_read, daemon=True)
        t.start()

        start_time = time.time()
        last_file = ""
        while self.download_proc.poll() is None:
            time.sleep(0.5)
            if not self.downloading:
                self.download_proc.terminate()
                try:
                    self.download_proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.download_proc.kill()
                break

            if stderr_buf:
                try:
                    text = bytes(stderr_buf).decode("utf-8", errors="replace")
                except Exception:
                    text = ""
                stderr_buf.clear()
                for seg in text.split("\r"):
                    seg = seg.strip()
                    if not seg:
                        continue

                    pct = re.search(r"(\d+\.?\d*)%", seg)
                    if pct:
                        self._set_progress(float(pct.group(1)))

                    speed = re.search(
                        r"\[([^\]]*\d+\.?\d*\s*[KMGT]?i?B)\s+in\s+[^;]+;\s*([^\]]+)\]", seg)
                    if speed:
                        elapsed = int(time.time() - start_time)
                        m, s = divmod(elapsed, 60)
                        ts = f"{m}m{s:02d}s" if m else f"{s}s"
                        self._set_status(f"⬇️ {speed.group(1)} | {speed.group(2).strip()} | {ts}")

                    fm = re.search(r":\d+~\s+(.+?)\s+\.\.\.", seg)
                    if fm:
                        fn = fm.group(1).strip()
                        if fn != last_file:
                            last_file = fn
                            self._log(f"  📄 {fn}")

        self.download_proc.wait()
        t.join(timeout=3)
        rc = self.download_proc.returncode
        self.download_proc = None

        if not self.downloading:
            self._log("⏹ 下载已停止")
            self._set_status("⏹ 已停止")
            self._set_buttons(False)
            return

        if rc != 0:
            err = all_stderr.decode("utf-8", errors="replace")[-300:]
            self._log(f"❌ 下载出错 (code={rc})\n{err}")
            self._set_status("❌ 下载出错")
            self._set_buttons(False)
            self.downloading = False
            return

        self._set_progress(100)
        self._log("✅ 下载完成！")

        # ── Step 3: Auto Process ──
        if self.auto_process_var.get():
            self._set_status("③ 自动整理中…")
            self._log("📂 开始自动整理…")
            self._do_process(save_dir)
        else:
            self._set_status("✅ 下载完成")

        self._set_buttons(False)
        self.downloading = False

    def _stop(self):
        self.downloading = False
        if self.download_proc and self.download_proc.poll() is None:
            self.download_proc.terminate()
            try:
                self.download_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.download_proc.kill()
        self._set_status("⏹ 已停止")
        self._log("⏹ 用户停止")

    # ── Process ─────────────────────────────────────────────────
    def _do_process(self, save_dir):
        try:
            from process import process_single_file, safe_filename, natural_sort_key
        except ImportError as e:
            self._log(f"❌ 无法导入 process.py: {e}")
            self._set_status("❌ 整理失败")
            return

        out_dir = os.path.join(save_dir, "Organized")
        os.makedirs(out_dir, exist_ok=True)

        files = []
        for f in sorted(os.listdir(save_dir), key=natural_sort_key):
            fp = os.path.join(save_dir, f)
            if os.path.isfile(fp) and not f.endswith(".tmp") and not f.startswith("."):
                files.append(fp)

        if not files:
            self._log("⚠️ 没有可整理的文件")
            self._set_status("✅ 下载完成（无需整理）")
            return

        total = len(files)
        ok = 0
        fail = 0
        self._log(f"共 {total} 个文件需要整理")

        for idx, filepath in enumerate(files):
            filename = os.path.basename(filepath)
            folder_name = f"T{idx + 1:03d}_{safe_filename(filename)}"
            dest_folder = os.path.join(out_dir, folder_name)

            # Skip already processed
            if os.path.isdir(dest_folder) and os.listdir(dest_folder):
                ok += 1
                pct = (idx + 1) / total * 100
                self._set_progress(pct)
                self._set_status(f"③ 整理 {idx + 1}/{total} (跳过已有)")
                continue

            self._set_status(f"③ 整理 {idx + 1}/{total}: {filename[:40]}")
            result = process_single_file(filepath, dest_folder)

            if result["status"] == "ok":
                ok += 1
                self._log(f"  ✅ {filename} → {folder_name}")
            else:
                fail += 1
                self._log(f"  ❌ {filename}: {result.get('error', '失败')}")

            self._set_progress((idx + 1) / total * 100)

        self._set_progress(100)
        self._log(f"\n🏁 整理完成！✅ {ok} 成功  ❌ {fail} 失败")
        self._log(f"📁 输出目录: {out_dir}")
        self._set_status(f"✅ 全部完成 ({ok}成功 / {fail}失败)")


# ── Main ────────────────────────────────────────────────────────
def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("aqua")
    except Exception:
        pass
    app = TDLApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
