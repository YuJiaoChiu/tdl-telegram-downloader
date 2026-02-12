#!/usr/bin/env python3
"""
TDL Telegram 下载器 - 桌面 GUI 版
===================================
两步走：
  1. 下载 → 先把文件全部下到一个文件夹
  2. 处理 → 对文件夹里的文件做转 PDF + 提取预览图
下载和处理互不干扰，可以同时跑。
"""

import json
import os
import re
import signal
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


# ── TDL helpers ─────────────────────────────────────────────────
def build_tdl_cmd(args, proxy=""):
    cmd = ["tdl"]
    if proxy:
        cmd += ["--proxy", proxy]
    cmd += args
    return cmd


def run_tdl_simple(args, proxy="", timeout=60):
    """Run tdl and return (returncode, stdout, stderr)."""
    cmd = build_tdl_cmd(args, proxy)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return -1, "", "Command timed out"
    except FileNotFoundError:
        return -1, "", "tdl not found — please install tdl first"


# ── GUI ─────────────────────────────────────────────────────────
class TDLApp:
    def __init__(self, root):
        self.root = root
        self.root.title("📥 TDL Telegram 下载器")
        self.root.geometry("820x700")
        self.root.minsize(700, 600)

        # State
        self.download_proc = None
        self.process_thread = None
        self.downloading = False
        self.processing = False

        self._build_ui()

    # ── Build UI ────────────────────────────────────────────────
    def _build_ui(self):
        # Top: settings
        settings_frame = ttk.LabelFrame(self.root, text="⚙️  设置", padding=10)
        settings_frame.pack(fill="x", padx=10, pady=(10, 5))

        # Proxy
        row0 = ttk.Frame(settings_frame)
        row0.pack(fill="x", pady=2)
        ttk.Label(row0, text="代理地址:").pack(side="left")
        self.proxy_var = tk.StringVar(value=DEFAULT_PROXY)
        ttk.Entry(row0, textvariable=self.proxy_var, width=40).pack(side="left", padx=(5, 15))

        # Login check
        self.login_label = ttk.Label(row0, text="登录状态: 未检查", foreground="gray")
        self.login_label.pack(side="left", padx=(0, 5))
        ttk.Button(row0, text="检查登录", command=self._check_login).pack(side="left")

        # Save dir
        row1 = ttk.Frame(settings_frame)
        row1.pack(fill="x", pady=2)
        ttk.Label(row1, text="保存位置:").pack(side="left")
        self.save_dir_var = tk.StringVar(value=DEFAULT_SAVE_DIR)
        ttk.Entry(row1, textvariable=self.save_dir_var, width=55).pack(side="left", padx=5)
        ttk.Button(row1, text="浏览…", command=self._browse_save_dir).pack(side="left")

        # Middle: Notebook with two tabs
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill="both", expand=True, padx=10, pady=5)

        # ── Tab 1: Download ──
        dl_frame = ttk.Frame(notebook, padding=10)
        notebook.add(dl_frame, text="⬇️  下载")

        # Link / ID input
        input_frame = ttk.LabelFrame(dl_frame, text="频道信息", padding=8)
        input_frame.pack(fill="x", pady=(0, 5))

        r1 = ttk.Frame(input_frame)
        r1.pack(fill="x", pady=2)
        ttk.Label(r1, text="链接:").pack(side="left")
        self.link_var = tk.StringVar()
        link_entry = ttk.Entry(r1, textvariable=self.link_var, width=60)
        link_entry.pack(side="left", padx=5)
        self.link_var.trace_add("write", self._on_link_change)

        r2 = ttk.Frame(input_frame)
        r2.pack(fill="x", pady=2)
        ttk.Label(r2, text="频道 ID:").pack(side="left")
        self.chat_id_var = tk.StringVar()
        ttk.Entry(r2, textvariable=self.chat_id_var, width=25).pack(side="left", padx=5)
        ttk.Label(r2, text="Topic ID:").pack(side="left", padx=(15, 0))
        self.topic_id_var = tk.StringVar()
        ttk.Entry(r2, textvariable=self.topic_id_var, width=15).pack(side="left", padx=5)
        ttk.Label(r2, text="(留空=整个频道)").pack(side="left")

        # Download params
        param_frame = ttk.Frame(dl_frame)
        param_frame.pack(fill="x", pady=5)
        ttk.Label(param_frame, text="线程:").pack(side="left")
        self.threads_var = tk.IntVar(value=4)
        ttk.Spinbox(param_frame, from_=1, to=16, textvariable=self.threads_var, width=4).pack(side="left", padx=(2, 10))
        ttk.Label(param_frame, text="并发:").pack(side="left")
        self.limit_var = tk.IntVar(value=2)
        ttk.Spinbox(param_frame, from_=1, to=8, textvariable=self.limit_var, width=4).pack(side="left", padx=(2, 10))
        self.skip_same_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(param_frame, text="跳过已有", variable=self.skip_same_var).pack(side="left", padx=5)

        # Buttons
        btn_frame = ttk.Frame(dl_frame)
        btn_frame.pack(fill="x", pady=5)
        self.export_btn = ttk.Button(btn_frame, text="① 导出消息列表", command=self._export)
        self.export_btn.pack(side="left", padx=(0, 10))
        self.dl_btn = ttk.Button(btn_frame, text="② 开始下载", command=self._start_download)
        self.dl_btn.pack(side="left", padx=(0, 10))
        self.stop_dl_btn = ttk.Button(btn_frame, text="⏹ 停止下载", command=self._stop_download, state="disabled")
        self.stop_dl_btn.pack(side="left")

        # Download progress
        self.dl_progress = ttk.Progressbar(dl_frame, mode="determinate")
        self.dl_progress.pack(fill="x", pady=5)
        self.dl_status_var = tk.StringVar(value="就绪")
        ttk.Label(dl_frame, textvariable=self.dl_status_var, foreground="gray").pack(anchor="w")

        # Download log
        self.dl_log = scrolledtext.ScrolledText(dl_frame, height=12, state="disabled",
                                                  font=("Menlo", 11), wrap="word")
        self.dl_log.pack(fill="both", expand=True, pady=(5, 0))

        # ── Tab 2: Process ──
        proc_frame = ttk.Frame(notebook, padding=10)
        notebook.add(proc_frame, text="📂  处理 / 整理")

        ttk.Label(proc_frame, text="从下载文件夹中读取文件，转 PDF + 提取预览图，输出到整理文件夹。",
                  wraplength=700).pack(anchor="w", pady=(0, 8))

        # Source dir (default = save_dir)
        r_src = ttk.Frame(proc_frame)
        r_src.pack(fill="x", pady=2)
        ttk.Label(r_src, text="源文件夹:").pack(side="left")
        self.proc_src_var = tk.StringVar(value="")
        ttk.Entry(r_src, textvariable=self.proc_src_var, width=55).pack(side="left", padx=5)
        ttk.Button(r_src, text="浏览…", command=self._browse_proc_src).pack(side="left")
        ttk.Button(r_src, text="用下载目录", command=lambda: self.proc_src_var.set(self.save_dir_var.get())).pack(side="left", padx=5)

        # Output dir
        r_dst = ttk.Frame(proc_frame)
        r_dst.pack(fill="x", pady=2)
        ttk.Label(r_dst, text="输出文件夹:").pack(side="left")
        self.proc_dst_var = tk.StringVar(value="")
        ttk.Entry(r_dst, textvariable=self.proc_dst_var, width=55).pack(side="left", padx=5)
        ttk.Button(r_dst, text="浏览…", command=self._browse_proc_dst).pack(side="left")

        # Process buttons
        p_btn = ttk.Frame(proc_frame)
        p_btn.pack(fill="x", pady=8)
        self.proc_btn = ttk.Button(p_btn, text="▶️  开始处理", command=self._start_processing)
        self.proc_btn.pack(side="left", padx=(0, 10))
        self.proc_status_var = tk.StringVar(value="就绪")
        ttk.Label(p_btn, textvariable=self.proc_status_var, foreground="gray").pack(side="left")

        # Process progress
        self.proc_progress = ttk.Progressbar(proc_frame, mode="determinate")
        self.proc_progress.pack(fill="x", pady=5)

        # Process log
        self.proc_log = scrolledtext.ScrolledText(proc_frame, height=14, state="disabled",
                                                    font=("Menlo", 11), wrap="word")
        self.proc_log.pack(fill="both", expand=True, pady=(5, 0))

    # ── Helpers ─────────────────────────────────────────────────
    def _log(self, widget, msg):
        """Append text to a scrolledtext widget (thread-safe)."""
        def _do():
            widget.config(state="normal")
            widget.insert("end", msg + "\n")
            widget.see("end")
            widget.config(state="disabled")
        self.root.after(0, _do)

    def _set_progress(self, bar, value):
        self.root.after(0, lambda: bar.configure(value=value))

    def _browse_save_dir(self):
        d = filedialog.askdirectory(title="选择保存位置")
        if d:
            self.save_dir_var.set(d)

    def _browse_proc_src(self):
        d = filedialog.askdirectory(title="选择源文件夹")
        if d:
            self.proc_src_var.set(d)

    def _browse_proc_dst(self):
        d = filedialog.askdirectory(title="选择输出文件夹")
        if d:
            self.proc_dst_var.set(d)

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

    # ── Login ───────────────────────────────────────────────────
    def _check_login(self):
        self.login_label.config(text="检查中…", foreground="orange")
        self.root.update()
        code, _, _ = run_tdl_simple(["chat", "ls", "-o", "json"], self.proxy_var.get(), timeout=15)
        if code == 0:
            self.login_label.config(text="✅ 已登录", foreground="green")
        else:
            self.login_label.config(text="❌ 未登录 — 请在终端运行 tdl login", foreground="red")

    # ── Export ──────────────────────────────────────────────────
    def _export(self):
        chat_id = self.chat_id_var.get().strip()
        if not chat_id:
            messagebox.showwarning("提示", "请输入频道 ID 或链接")
            return

        topic_id = self.topic_id_var.get().strip()
        suffix = f"_topic_{topic_id}" if topic_id else ""
        export_file = os.path.join(EXPORTS_DIR, f"quick_{chat_id}{suffix}.json")

        args = ["chat", "export", "-c", chat_id, "-o", export_file]
        if topic_id:
            args += ["--topic", topic_id]

        self.export_btn.config(state="disabled")
        self._log(self.dl_log, f"📤 导出中… 频道={chat_id} Topic={topic_id or '全部'}")
        self.dl_status_var.set("导出中…")

        def _run():
            code, stdout, stderr = run_tdl_simple(args, self.proxy_var.get(), timeout=600)
            if code == 0:
                # Count messages
                try:
                    with open(export_file) as f:
                        data = json.load(f)
                    msgs = data if isinstance(data, list) else data.get("messages", [])
                    count = len(msgs)
                except Exception:
                    count = "?"
                self._log(self.dl_log, f"✅ 导出成功！共 {count} 条消息 → {export_file}")
                self.root.after(0, lambda: self.dl_status_var.set(f"导出完成: {count} 条消息"))
                # Save for later download
                self._export_file = export_file
            else:
                self._log(self.dl_log, f"❌ 导出失败: {stderr}")
                self.root.after(0, lambda: self.dl_status_var.set("导出失败"))
            self.root.after(0, lambda: self.export_btn.config(state="normal"))

        threading.Thread(target=_run, daemon=True).start()

    # ── Download ────────────────────────────────────────────────
    def _start_download(self):
        export_file = getattr(self, "_export_file", None)
        if not export_file or not os.path.isfile(export_file):
            messagebox.showwarning("提示", "请先点「导出消息列表」")
            return

        save_dir = self.save_dir_var.get().strip()
        if not save_dir:
            messagebox.showwarning("提示", "请选择保存位置")
            return
        os.makedirs(save_dir, exist_ok=True)

        args = ["dl", "-f", export_file,
                "-d", save_dir,
                "-t", str(self.threads_var.get()),
                "-l", str(self.limit_var.get())]
        if self.skip_same_var.get():
            args.append("--skip-same")
        args.append("--continue")

        self.downloading = True
        self.dl_btn.config(state="disabled")
        self.stop_dl_btn.config(state="normal")
        self.dl_status_var.set("下载中…")
        self._set_progress(self.dl_progress, 0)
        self._log(self.dl_log, f"⬇️ 开始下载 → {save_dir}")

        def _run():
            cmd = build_tdl_cmd(args, self.proxy_var.get())
            self.download_proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=False,
            )

            stderr_buf = bytearray()
            all_stderr = b""

            def _read_stderr():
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

            t = threading.Thread(target=_read_stderr, daemon=True)
            t.start()

            start_time = time.time()
            while self.download_proc.poll() is None:
                time.sleep(0.5)
                if not self.downloading:
                    break

                # Parse progress from stderr
                if stderr_buf:
                    try:
                        text = bytes(stderr_buf).decode("utf-8", errors="replace")
                    except Exception:
                        text = ""
                    stderr_buf.clear()

                    segments = text.split("\r")
                    for seg in segments:
                        seg = seg.strip()
                        if not seg:
                            continue

                        # Percentage
                        pct = re.search(r"(\d+\.?\d*)%", seg)
                        if pct:
                            val = float(pct.group(1))
                            self._set_progress(self.dl_progress, val)

                        # Speed
                        speed = re.search(
                            r"\[([^\]]*\d+\.?\d*\s*[KMGT]?i?B)\s+in\s+[^;]+;\s*([^\]]+)\]", seg
                        )
                        if speed:
                            dl_size = speed.group(1)
                            spd = speed.group(2).strip()
                            elapsed = int(time.time() - start_time)
                            m, s = divmod(elapsed, 60)
                            ts = f"{m}m{s:02d}s" if m else f"{s}s"
                            self.root.after(0, lambda _s=f"⬇️ {dl_size} | {spd} | {ts}":
                                            self.dl_status_var.set(_s))

                        # Current file
                        fm = re.search(r":\d+~\s+(.+?)\s+\.\.\.", seg)
                        if fm:
                            fn = fm.group(1).strip()
                            self._log(self.dl_log, f"  📄 {fn}")

            self.download_proc.wait()
            t.join(timeout=3)

            rc = self.download_proc.returncode
            self.download_proc = None
            self.downloading = False

            if rc == 0:
                self._set_progress(self.dl_progress, 100)
                self._log(self.dl_log, "✅ 下载完成！")
                self.root.after(0, lambda: self.dl_status_var.set("✅ 下载完成"))
            elif rc is None or rc < 0:
                self._log(self.dl_log, "⏹ 下载已停止")
                self.root.after(0, lambda: self.dl_status_var.set("⏹ 已停止"))
            else:
                err = all_stderr.decode("utf-8", errors="replace")[-500:]
                self._log(self.dl_log, f"❌ 下载出错 (code={rc})\n{err}")
                self.root.after(0, lambda: self.dl_status_var.set("❌ 下载出错"))

            self.root.after(0, lambda: self.dl_btn.config(state="normal"))
            self.root.after(0, lambda: self.stop_dl_btn.config(state="disabled"))

        threading.Thread(target=_run, daemon=True).start()

    def _stop_download(self):
        self.downloading = False
        if self.download_proc and self.download_proc.poll() is None:
            self.download_proc.terminate()
            try:
                self.download_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.download_proc.kill()
        self.dl_status_var.set("⏹ 已停止")
        self._log(self.dl_log, "⏹ 用户停止下载")

    # ── Process ─────────────────────────────────────────────────
    def _start_processing(self):
        src = self.proc_src_var.get().strip()
        dst = self.proc_dst_var.get().strip()

        if not src:
            # Default to save_dir
            src = self.save_dir_var.get().strip()
            self.proc_src_var.set(src)
        if not dst:
            dst = os.path.join(src, "Organized")
            self.proc_dst_var.set(dst)

        if not os.path.isdir(src):
            messagebox.showwarning("提示", f"源文件夹不存在: {src}")
            return

        os.makedirs(dst, exist_ok=True)

        if self.processing:
            messagebox.showinfo("提示", "处理正在进行中")
            return

        self.processing = True
        self.proc_btn.config(state="disabled")
        self.proc_status_var.set("处理中…")
        self._set_progress(self.proc_progress, 0)
        self._log(self.proc_log, f"📂 开始处理: {src} → {dst}")

        def _run():
            try:
                from process import process_single_file, safe_filename, natural_sort_key
            except ImportError as e:
                self._log(self.proc_log, f"❌ 无法导入 process.py: {e}")
                self.root.after(0, lambda: self.proc_status_var.set("❌ 导入失败"))
                self.root.after(0, lambda: self.proc_btn.config(state="normal"))
                self.processing = False
                return

            # Gather files
            files = []
            for f in sorted(os.listdir(src), key=natural_sort_key):
                fp = os.path.join(src, f)
                if os.path.isfile(fp) and not f.endswith(".tmp") and not f.startswith("."):
                    files.append(fp)

            if not files:
                self._log(self.proc_log, "⚠️ 没有找到可处理的文件")
                self.root.after(0, lambda: self.proc_status_var.set("没有文件"))
                self.root.after(0, lambda: self.proc_btn.config(state="normal"))
                self.processing = False
                return

            total = len(files)
            ok_count = 0
            fail_count = 0
            self._log(self.proc_log, f"找到 {total} 个文件")

            for idx, filepath in enumerate(files):
                filename = os.path.basename(filepath)
                folder_name = f"T{idx + 1:03d}_{safe_filename(filename)}"
                dest_folder = os.path.join(dst, folder_name)

                # Skip if already processed
                if os.path.isdir(dest_folder) and os.listdir(dest_folder):
                    self._log(self.proc_log, f"  ⏭ {filename} — 已处理过，跳过")
                    ok_count += 1
                    pct = (idx + 1) / total * 100
                    self._set_progress(self.proc_progress, pct)
                    self.root.after(0, lambda _i=idx + 1: self.proc_status_var.set(f"处理中 {_i}/{total}"))
                    continue

                self._log(self.proc_log, f"  [{idx + 1}/{total}] {filename}")
                self.root.after(0, lambda _i=idx + 1: self.proc_status_var.set(f"处理中 {_i}/{total}"))

                result = process_single_file(filepath, dest_folder)

                if result["status"] == "ok":
                    ok_count += 1
                    self._log(self.proc_log, f"    ✅ → {folder_name}  (PDF + {result['pngs']} 张预览)")
                else:
                    fail_count += 1
                    self._log(self.proc_log, f"    ❌ {result.get('error', '失败')}")

                pct = (idx + 1) / total * 100
                self._set_progress(self.proc_progress, pct)

            self._set_progress(self.proc_progress, 100)
            self._log(self.proc_log, f"\n🏁 处理完成！✅ {ok_count} 成功  ❌ {fail_count} 失败")
            self.root.after(0, lambda: self.proc_status_var.set(f"✅ 完成 ({ok_count}成功 / {fail_count}失败)"))
            self.root.after(0, lambda: self.proc_btn.config(state="normal"))
            self.processing = False

        threading.Thread(target=_run, daemon=True).start()


# ── Main ────────────────────────────────────────────────────────
def main():
    root = tk.Tk()

    # macOS: use native style
    try:
        style = ttk.Style()
        style.theme_use("aqua")
    except Exception:
        pass

    app = TDLApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
