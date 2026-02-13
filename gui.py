#!/usr/bin/env python3
"""
TDL Telegram 下载器 - 桌面 GUI (Qt Version)
===========================================
流程：粘贴链接 → 一键下载 → 自动整理 → 上传NAS → 删本地
  - 自动过滤图片/视频，只下载 PDF/电子书/压缩包等
  - 边下载边整理：16线程并发转PDF+提取15张预览PNG
  - 本地占用超20GB自动暂停下载，等处理释放空间后继续
"""

import sys
import os
import re
import shutil
import subprocess
import threading
import signal
import time
import json
import platform

IS_WINDOWS = platform.system() == "Windows"

if not IS_WINDOWS:
    import pty

from concurrent.futures import ThreadPoolExecutor
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QTextEdit, QProgressBar, QSpinBox, QFileDialog,
                               QGroupBox, QMessageBox, QDialog, QCheckBox)
from PySide6.QtCore import Qt, QThread, Signal, Slot, QTimer

# Import enhanced process module (LibreOffice/textutil support)
from process import process_file as _process_file_ext, safe_filename as _safe_filename_ext

# ── Paths ───────────────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
EXPORTS_DIR = os.path.join(BASE_DIR, "exports")
DOWNLOADS_DIR = os.path.join(BASE_DIR, "downloads")
PROCESSED_DIR = os.path.join(BASE_DIR, "processed")  # 本地整理临时目录
os.makedirs(EXPORTS_DIR, exist_ok=True)
os.makedirs(DOWNLOADS_DIR, exist_ok=True)
os.makedirs(PROCESSED_DIR, exist_ok=True)

DEFAULT_PROXY = "socks5://127.0.0.1:7897"
NAS_MOUNT = os.path.expanduser("~/NAS") if not IS_WINDOWS else ""
MAX_LOCAL_BYTES = 20 * 1024 * 1024 * 1024  # 20 GB

# Extensions to SKIP
IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "tiff", "svg", "ico", "heic"}
VIDEO_EXTS = {"mp4", "mkv", "avi", "mov", "flv", "wmv", "webm", "m4v", "3gp"}
SKIP_EXTS = IMAGE_EXTS | VIDEO_EXTS

NUM_PREVIEW = 15


# ── Helper Functions ───────────────────────────────────────────
def _get_ext(filename):
    if "." in filename:
        return filename.rsplit(".", 1)[-1].lower()
    return ""


def filter_export_no_media(export_path):
    with open(export_path) as f:
        data = json.load(f)
    msgs = data if isinstance(data, list) else data.get("messages", [])
    
    # Sort messages by ID to ensure stable ordering for batch download
    msgs.sort(key=lambda x: x.get("id", 0))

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
    except Exception as e:
        return -1, "", str(e)


def _safe_name(filename, max_len=80):
    name = os.path.splitext(filename)[0]
    name = re.sub(r'[^\w\s\-.]', '_', name)
    name = re.sub(r'_+', '_', name).strip('_')
    return name[:max_len] if name else "file"


def _natural_key(s):
    return [int(c) if c.isdigit() else c.lower() for c in re.split(r'(\d+)', s)]


def _dir_size_bytes(path):
    total = 0
    try:
        for f in os.listdir(path):
            fp = os.path.join(path, f)
            if os.path.isfile(fp) and not f.startswith("."):
                total += os.path.getsize(fp)
    except OSError:
        pass
    return total


def _detect_nas():
    """Auto-detect NAS mount path (macOS + Windows)."""
    if not IS_WINDOWS:
        if os.path.ismount(NAS_MOUNT) or (os.path.isdir(NAS_MOUNT) and os.listdir(NAS_MOUNT)):
            return NAS_MOUNT
        try:
            for v in os.listdir("/Volumes"):
                if v == "Macintosh HD":
                    continue
                if "nas" in v.lower() or "fnos" in v.lower():
                    return f"/Volumes/{v}"
        except OSError:
            pass
    else:
        # Windows: check mapped network drives
        import string
        for letter in string.ascii_uppercase:
            drive = f"{letter}:\\"
            try:
                if os.path.isdir(drive) and os.path.exists(drive):
                    # Skip local drives (C, D usually)
                    if letter in ("C", "D"):
                        continue
                    return drive
            except OSError:
                continue
    return ""


def process_single_file(src_path, dest_folder, idx=0):
    """Delegate to enhanced process.py (LibreOffice/textutil/Office support)."""
    return _process_file_ext(src_path, dest_folder, index=idx)


# ── Worker Thread ──────────────────────────────────────────────

class DownloadWorker(QThread):
    progress = Signal(int)
    log = Signal(str, str)      # msg, color
    status = Signal(str)
    finished_ok = Signal(str)
    finished_error = Signal()

    def __init__(self, chat_id, topic_id, download_dir, output_dir,
                 proxy, threads, limit,
                 start_idx=0, end_idx=0, upload_nas=True):
        super().__init__()
        self.chat_id = chat_id
        self.topic_id = topic_id
        self.download_dir = download_dir
        self.output_dir = output_dir
        self.proxy = proxy
        self.threads = str(threads)
        self.limit = str(limit)
        
        self.start_idx = start_idx
        self.end_idx = end_idx
        self.upload_nas = upload_nas

        self.stopped = False
        self.proc = None

    def run(self):
        # ═══ Step 1: Export ═══
        suffix = f"_topic_{self.topic_id}" if self.topic_id else ""
        export_file = os.path.join(EXPORTS_DIR, f"quick_{self.chat_id}{suffix}.json")
        args = ["chat", "export", "-c", self.chat_id, "-o", export_file]
        if self.topic_id:
            args += ["--topic", self.topic_id]

        self.status.emit("① 导出消息列表…")
        self.log.emit("═══ 步骤 ① 导出消息列表 ═══", "#569cd6")

        code, _, stderr = run_tdl_simple(args, self.proxy, timeout=600)
        if code != 0:
            self.log.emit(f"❌ 导出失败: {stderr}", "#f44747")
            self.status.emit("❌ 导出失败")
            self.finished_error.emit()
            return

        try:
            with open(export_file) as f:
                data = json.load(f)
            msgs = data if isinstance(data, list) else data.get("messages", [])
            self.log.emit(f"   导出完成: 共 {len(msgs)} 条消息", "#4ec9b0")
        except:
            pass

        # ═══ Step 1.5: Filter + Batch Slice ═══
        self.status.emit("过滤图片/视频…")
        filtered_file, kept, removed = filter_export_no_media(export_file)

        # Apply Batch Logic
        final_file = filtered_file
        sliced_count = kept
        
        if self.start_idx > 0 or self.end_idx > 0:
            try:
                with open(filtered_file) as f:
                    fdata = json.load(f)
                fmsgs = fdata if isinstance(fdata, list) else fdata.get("messages", [])
                
                s_idx = max(0, self.start_idx)
                e_idx = self.end_idx if self.end_idx > 0 else len(fmsgs)
                
                fmsgs_sliced = fmsgs[s_idx:e_idx]
                sliced_count = len(fmsgs_sliced)
                
                base = os.path.splitext(os.path.basename(filtered_file))[0]
                sliced_filename = f"{base}_batch_{s_idx}_{e_idx}.json"
                final_file = os.path.join(EXPORTS_DIR, sliced_filename)
                
                out_data = {"id": fdata.get("id", 0), "messages": fmsgs_sliced} if isinstance(fdata, dict) else fmsgs_sliced
                with open(final_file, "w") as f:
                    json.dump(out_data, f, ensure_ascii=False, indent=2)
                
                self.log.emit(f"   分批截取: Range [{s_idx}:{e_idx}] → Only {sliced_count} files", "#dcdcaa")
            except Exception as e:
                self.log.emit(f"   ⚠️ 分批处理出错: {e}", "#f44747")

        self.log.emit(f"   过滤: {kept} -> {sliced_count} (Batch), 跳过 {removed} (媒体)", "#dcdcaa")

        if sliced_count == 0:
            self.log.emit("⚠️ 过滤后没有可下载的文件", "#dcdcaa")
            self.status.emit("⚠️ 没有文件可下载")
            self.finished_error.emit()
            return

        if self.stopped:
            return

        # ═══ Step 2: Download + Stream Process ═══
        self.log.emit(f"\n═══ 步骤 ② 下载 {sliced_count} 个文件（全速）+ 边下边整理 ═══", "#569cd6")
        self.status.emit(f"② 下载中… (共 {sliced_count} 个文件)")

        dl_args = ["dl", "-f", final_file, "-d", self.download_dir,
                   "-t", self.threads, "-l", self.limit,
                   "--skip-same", "--continue"]
        cmd = build_tdl_cmd(dl_args, self.proxy)

        # Start tdl process (PTY on Unix for real-time output, PIPE on Windows)
        if IS_WINDOWS:
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL
            )
            master_fd = None
        else:
            master_fd, slave_fd = pty.openpty()
            self.proc = subprocess.Popen(
                cmd, stdout=slave_fd, stderr=slave_fd, stdin=slave_fd, close_fds=True
            )
            os.close(slave_fd)

        # Snapshot existing files BEFORE download starts
        existing_files = set()
        try:
            for f in os.listdir(self.download_dir):
                existing_files.add(f)
        except OSError:
            pass
        processed_files = set()

        # Thread pool for processing (6 workers)
        file_counter = [0]
        counter_lock = threading.Lock()
        proc_ok = [0]
        proc_fail = [0]
        proc_skip = [0]
        executor = ThreadPoolExecutor(max_workers=6)
        futures = []

        def _process_one(filepath):
            filename = os.path.basename(filepath)
            with counter_lock:
                file_counter[0] += 1
                idx = file_counter[0]

            # 根据是否上传 NAS 决定处理方式
            if self.upload_nas:
                # 模式1: 先处理到本地临时目录，再上传到 NAS
                temp_dest = PROCESSED_DIR
                res = process_single_file(filepath, temp_dest, idx=idx)
                folder_name = res.get("folder", f"T{idx:03d}_{_safe_name(filename)}")
                local_folder = os.path.join(temp_dest, folder_name)
                
                if res["status"] == "ok":
                    proc_ok[0] += 1
                    self.log.emit(f"   ✅ [{idx}] {filename} → PDF+{res['pngs']}Img", "#4ec9b0")
                    
                    # 上传到 NAS 并删除本地临时文件
                    if os.path.isdir(local_folder):
                        nas_dest = os.path.join(self.output_dir, folder_name)
                        try:
                            shutil.copytree(local_folder, nas_dest, dirs_exist_ok=True)
                            shutil.rmtree(local_folder, ignore_errors=True)
                            self.log.emit(f"   📤 [{idx}] 已上传NAS", "#808080")
                        except Exception as e:
                            self.log.emit(f"   ⚠ [{idx}] NAS上传失败({e})，保留本地", "#dcdcaa")
                elif res["status"] == "skipped":
                    proc_skip[0] += 1
                    self.log.emit(f"   ⏭ [{idx}] {filename} ({res.get('error','')})", "#dcdcaa")
                else:
                    proc_fail[0] += 1
                    self.log.emit(f"   ❌ [{idx}] {filename}: {res.get('error','')}", "#f44747")
            else:
                # 模式2: 直接处理到用户指定的本地输出目录
                res = process_single_file(filepath, self.output_dir, idx=idx)
                folder_name = res.get("folder", f"T{idx:03d}_{_safe_name(filename)}")
                
                if res["status"] == "ok":
                    proc_ok[0] += 1
                    self.log.emit(f"   ✅ [{idx}] {filename} → PDF+{res['pngs']}Img", "#4ec9b0")
                elif res["status"] == "skipped":
                    proc_skip[0] += 1
                    self.log.emit(f"   ⏭ [{idx}] {filename} ({res.get('error','')})", "#dcdcaa")
                else:
                    proc_fail[0] += 1
                    self.log.emit(f"   ❌ [{idx}] {filename}: {res.get('error','')}", "#f44747")

            # 删除下载源文件（释放空间）
            try:
                os.remove(filepath)
            except OSError:
                pass

            return res

        # ── File monitor thread: detect completed downloads → submit processing ──
        monitor_stop = threading.Event()

        def _file_monitor():
            while not monitor_stop.is_set():
                try:
                    current = set(os.listdir(self.download_dir))
                    new_files = current - existing_files
                    for f in sorted(new_files):
                        if f.startswith(".") or f.endswith(".tmp"):
                            continue
                        if f in processed_files:
                            continue
                        fp = os.path.join(self.download_dir, f)
                        # Make sure file is not still being written (size stable)
                        try:
                            sz1 = os.path.getsize(fp)
                            time.sleep(0.3)
                            sz2 = os.path.getsize(fp)
                            if sz1 != sz2 or sz1 == 0:
                                continue  # still writing
                        except OSError:
                            continue
                        processed_files.add(f)
                        self.log.emit(f"   📦 发现完成: {f} ({sz2/(1024*1024):.1f}MB)", "#569cd6")
                        futures.append(executor.submit(_process_one, fp))
                except OSError:
                    pass
                monitor_stop.wait(1.0)

        monitor_thread = threading.Thread(target=_file_monitor, daemon=True)
        monitor_thread.start()

        # ── Read process output in background thread ──
        output_buf = bytearray()
        output_lock = threading.Lock()

        def _read_output():
            try:
                if IS_WINDOWS:
                    # Read from PIPE on Windows
                    while True:
                        data = self.proc.stdout.read(4096)
                        if not data:
                            break
                        with output_lock:
                            output_buf.extend(data)
                else:
                    # Read from PTY on Unix
                    while True:
                        try:
                            data = os.read(master_fd, 4096)
                            if not data:
                                break
                            with output_lock:
                                output_buf.extend(data)
                        except OSError:
                            break
            except:
                pass

        output_thread = threading.Thread(target=_read_output, daemon=True)
        output_thread.start()

        # ── Main loop: parse progress + disk throttle ──
        start_time = time.time()
        paused = False
        last_progress_line = ""

        while self.proc.poll() is None:
            if self.stopped:
                if paused and not IS_WINDOWS:
                    os.kill(self.proc.pid, signal.SIGCONT)
                self.proc.terminate()
                break

            # Disk throttle: pause tdl when local > 20GB
            dir_size = _dir_size_bytes(self.download_dir)
            if dir_size > MAX_LOCAL_BYTES and not paused:
                if not IS_WINDOWS:
                    os.kill(self.proc.pid, signal.SIGSTOP)
                else:
                    self.proc.terminate()  # Windows: can't pause, stop instead
                paused = True
                size_gb = dir_size / (1024 ** 3)
                self.status.emit(f"⏸ 本地 {size_gb:.1f}GB > 20GB，暂停下载等处理释放…")
                self.log.emit(f"   ⏸ 本地达 {size_gb:.1f}GB，暂停下载等处理释放空间", "#dcdcaa")
            elif dir_size < MAX_LOCAL_BYTES * 0.5 and paused:
                if not IS_WINDOWS:
                    os.kill(self.proc.pid, signal.SIGCONT)
                # Windows: process was terminated, would need restart (handled by --skip-same)
                paused = False
                total_done = proc_ok[0] + proc_skip[0] + proc_fail[0]
                self.status.emit(f"② ▶ 恢复下载 (已整理 {total_done} 个)")
                self.log.emit("   ▶️ 空间已释放，恢复下载", "#4ec9b0")

            # Parse PTY output for progress
            with output_lock:
                if output_buf:
                    text = output_buf.decode("utf-8", errors="replace")
                    output_buf.clear()
                    # Strip ANSI escape codes
                    text = re.sub(r'\x1b\[[0-9;]*[a-zA-Z]', '', text)
                    # Split by \r or \n to get latest progress lines
                    segments = re.split(r'[\r\n]+', text)
                    for seg in segments:
                        seg = seg.strip()
                        if not seg:
                            continue
                        last_progress_line = seg
                        # Parse percentage
                        m_pct = re.search(r'(\d+\.?\d*)%', seg)
                        if m_pct:
                            pct = int(float(m_pct.group(1)))
                            self.progress.emit(min(pct, 100))
                        # Parse speed/size info and update status
                        # tdl output: "Downloading... 45% |████  | [1.2 GiB in 3m20s; 6.1 MiB/s]"
                        m_info = re.search(r'\[([^\]]+)\]', seg)
                        if m_info:
                            elapsed = int(time.time() - start_time)
                            mins, secs = divmod(elapsed, 60)
                            t_str = f"{mins}m{secs:02d}s" if mins else f"{secs}s"
                            total_done = proc_ok[0] + proc_skip[0] + proc_fail[0]
                            pct_str = f"{m_pct.group(1)}%" if m_pct else ""
                            self.status.emit(
                                f"② 下载 {pct_str} | {m_info.group(1).strip()} | "
                                f"已整理 {total_done} | {t_str}"
                            )

            time.sleep(0.3)

        self.proc.wait()
        if master_fd is not None:
            try:
                os.close(master_fd)
            except OSError:
                pass

        if self.stopped:
            monitor_stop.set()
            executor.shutdown(wait=False)
            self.log.emit("⏹ 用户停止", "#dcdcaa")
            # Still process whatever is already downloaded
            total_done = proc_ok[0] + proc_skip[0] + proc_fail[0]
            if total_done > 0:
                self.log.emit(f"   已整理 {total_done} 个文件在输出目录中", "#dcdcaa")
            self.finished_error.emit()
            return

        # Download finished — wait a moment for last files to appear
        time.sleep(2)

        # Final sweep: pick up any remaining files
        try:
            current = set(os.listdir(self.download_dir))
            new_files = current - existing_files
            for f in sorted(new_files):
                if f.startswith(".") or f.endswith(".tmp"):
                    continue
                if f in processed_files:
                    continue
                fp = os.path.join(self.download_dir, f)
                if os.path.isfile(fp) and os.path.getsize(fp) > 0:
                    processed_files.add(f)
                    self.log.emit(f"   📦 最终扫描: {f}", "#569cd6")
                    futures.append(executor.submit(_process_one, fp))
        except OSError:
            pass

        monitor_stop.set()

        # Wait for all processing to finish
        pending = sum(1 for ft in futures if not ft.done())
        if pending > 0:
            self.status.emit(f"③ 等待 {pending} 个文件处理完成…")
            self.log.emit(f"\n═══ 步骤 ③ 等待 {pending} 个文件处理完成 ═══", "#569cd6")
        for ft in futures:
            try:
                ft.result(timeout=600)
            except Exception as e:
                self.log.emit(f"   ⚠ 处理异常: {e}", "#f44747")
        executor.shutdown(wait=False)

        self.progress.emit(100)
        total_proc = proc_ok[0] + proc_skip[0] + proc_fail[0]
        msg = f"✅ 完成 (成功{proc_ok[0]}/跳过{proc_skip[0]}/失败{proc_fail[0]}) 共{total_proc}个"
        self.log.emit(f"\n🏁 {msg}", "#4ec9b0")
        self.log.emit(f"   📁 输出: {self.output_dir}", "#569cd6")
        self.finished_ok.emit(msg)

    def stop(self):
        self.stopped = True
        if self.proc:
            self.proc.terminate()


# ── Login Dialog ───────────────────────────────────────────────

class LoginDialog(QDialog):
    def __init__(self, parent, proxy=""):
        super().__init__(parent)
        self.setWindowTitle("登录 TDL (交互式终端)")
        self.resize(600, 400)
        self.proxy = proxy
        self.master_fd = None
        self.proc = None

        layout = QVBoxLayout(self)
        self.output = QTextEdit()
        self.output.setReadOnly(True)
        self.output.setStyleSheet("background: #1e1e1e; color: #d4d4d4; font-family: Consolas, Menlo, monospace;")
        layout.addWidget(self.output)

        input_layout = QHBoxLayout()
        input_layout.addWidget(QLabel("输入:"))
        self.input_field = QLineEdit()
        self.input_field.returnPressed.connect(self.send_input)
        input_layout.addWidget(self.input_field)
        btn = QPushButton("发送")
        btn.clicked.connect(self.send_input)
        input_layout.addWidget(btn)
        layout.addLayout(input_layout)

        QTimer.singleShot(100, self.start_login)

    def start_login(self):
        cmd = ["tdl", "login", "-T", "code"]
        if self.proxy:
            cmd += ["--proxy", self.proxy]
        self.append_log(f"正在启动: {' '.join(cmd)}\n请在下方输入手机号(如+86...)，然后按Enter发送。\n")
        try:
            if IS_WINDOWS:
                self.proc = subprocess.Popen(
                    cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT
                )
                self.master_fd = None
            else:
                master, slave = pty.openpty()
                self.master_fd = master
                self.proc = subprocess.Popen(cmd, stdin=slave, stdout=slave, stderr=slave, close_fds=True)
                os.close(slave)
            t = threading.Thread(target=self.reader, daemon=True)
            t.start()
        except Exception as e:
            self.append_log(f"\n❌ 启动失败: {e}")

    def reader(self):
        if IS_WINDOWS:
            while True:
                try:
                    data = self.proc.stdout.read(1024)
                    if not data:
                        break
                    text = data.decode("utf-8", errors="replace")
                    clean = re.sub(r'\x1b\[[0-9;]*m', '', text)
                    QTimer.singleShot(0, lambda t=clean: self.append_log(t))
                except Exception:
                    break
        else:
            while True:
                try:
                    data = os.read(self.master_fd, 1024)
                    if not data:
                        break
                    text = data.decode("utf-8", errors="replace")
                    clean = re.sub(r'\x1b\[[0-9;]*m', '', text)
                    QTimer.singleShot(0, lambda t=clean: self.append_log(t))
                except OSError:
                    break
        QTimer.singleShot(0, lambda: self.append_log("\n[进程已结束]"))

    def append_log(self, text):
        self.output.moveCursor(self.output.textCursor().MoveOperation.End)
        self.output.insertPlainText(text)
        self.output.ensureCursorVisible()

    def send_input(self):
        txt = self.input_field.text()
        if IS_WINDOWS:
            if self.proc and self.proc.stdin:
                self.proc.stdin.write((txt + "\n").encode("utf-8"))
                self.proc.stdin.flush()
        elif self.master_fd:
            os.write(self.master_fd, (txt + "\n").encode("utf-8"))
        self.input_field.clear()

    def closeEvent(self, event):
        if self.proc:
            self.proc.terminate()
        super().closeEvent(event)


# ── Main Window ────────────────────────────────────────────────

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("📥 TDL Telegram 下载器")
        self.resize(900, 750)

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)

        # ── Settings ──
        grp_set = QGroupBox("⚙️ 设置")
        l_set = QVBoxLayout(grp_set)

        r1 = QHBoxLayout()
        r1.addWidget(QLabel("代理:"))
        self.proxy_edit = QLineEdit(DEFAULT_PROXY)
        r1.addWidget(self.proxy_edit)
        self.login_status = QLabel("未检测")
        r1.addWidget(self.login_status)
        btn_login = QPushButton("登录")
        btn_login.clicked.connect(self.show_login)
        r1.addWidget(btn_login)
        btn_check = QPushButton("检查状态")
        btn_check.clicked.connect(self.check_login)
        r1.addWidget(btn_check)
        l_set.addLayout(r1)

        r2 = QHBoxLayout()
        r2.addWidget(QLabel("本地下载:"))
        self.dl_edit = QLineEdit(DOWNLOADS_DIR)
        r2.addWidget(self.dl_edit)
        l_set.addLayout(r2)

        # 整理输出位置
        r2b = QHBoxLayout()
        self.out_label = QLabel("整理输出:")
        r2b.addWidget(self.out_label)
        nas = _detect_nas()
        self.default_nas_path = os.path.join(nas, "LTG", "tdl_processed") if nas else ""
        self.default_local_path = os.path.join(BASE_DIR, "processed")
        default_out = self.default_nas_path if nas else self.default_local_path
        self.out_edit = QLineEdit(default_out)
        r2b.addWidget(self.out_edit)
        btn_browse = QPushButton("浏览…")
        btn_browse.clicked.connect(self.browse_out)
        r2b.addWidget(btn_browse)
        l_set.addLayout(r2b)

        # 上传 NAS 选项
        r2c = QHBoxLayout()
        self.chk_nas = QCheckBox("上传到 NAS (Output Dir)")
        self.chk_nas.setChecked(True if nas else False)
        self.chk_nas.stateChanged.connect(self.on_nas_toggle)
        r2c.addWidget(self.chk_nas)
        self.nas_status_label = QLabel()
        if nas:
            self.nas_status_label.setText(f"✅ NAS: {nas}")
        else:
            self.nas_status_label.setText("⚠️ NAS未检测到")
            self.chk_nas.setEnabled(False)
            self.chk_nas.setChecked(False)
        r2c.addWidget(self.nas_status_label)
        r2c.addStretch()
        l_set.addLayout(r2c)

        layout.addWidget(grp_set)

        # ── Download ──
        grp_dl = QGroupBox("📥 下载")
        l_dl = QVBoxLayout(grp_dl)

        r3 = QHBoxLayout()
        r3.addWidget(QLabel("链接:"))
        self.link_edit = QLineEdit()
        self.link_edit.setPlaceholderText("https://t.me/c/12345/6789")
        self.link_edit.textChanged.connect(self.parse_link)
        r3.addWidget(self.link_edit)
        l_dl.addLayout(r3)

        r4 = QHBoxLayout()
        r4.addWidget(QLabel("频道ID:"))
        self.chat_edit = QLineEdit()
        r4.addWidget(self.chat_edit)
        r4.addWidget(QLabel("Topic ID:"))
        self.topic_edit = QLineEdit()
        self.topic_edit.setPlaceholderText("(选填)")
        r4.addWidget(self.topic_edit)
        l_dl.addLayout(r4)

        # Batch Range Inputs
        r_batch = QHBoxLayout()
        r_batch.addWidget(QLabel("分批下载 (Start-End):"))
        self.spin_start = QSpinBox()
        self.spin_start.setRange(0, 999999)
        self.spin_start.setValue(0)
        self.spin_start.setSuffix(" (起)")
        r_batch.addWidget(self.spin_start)
        
        r_batch.addWidget(QLabel("→"))
        
        self.spin_end = QSpinBox()
        self.spin_end.setRange(0, 999999)
        self.spin_end.setValue(0)
        self.spin_end.setSuffix(" (止, 0=无限)")
        r_batch.addWidget(self.spin_end)
        r_batch.addStretch()
        l_dl.addLayout(r_batch)

        r5 = QHBoxLayout()
        r5.addWidget(QLabel("线程:"))
        self.thread_spin = QSpinBox()
        self.thread_spin.setRange(1, 16)
        self.thread_spin.setValue(16)
        r5.addWidget(self.thread_spin)
        r5.addWidget(QLabel("并发:"))
        self.limit_spin = QSpinBox()
        self.limit_spin.setRange(1, 8)
        self.limit_spin.setValue(8)
        r5.addWidget(self.limit_spin)
        self.btn_go = QPushButton("▶️ 一键下载+整理")
        self.btn_go.setStyleSheet("font-size: 14px; padding: 6px 16px;")
        self.btn_go.clicked.connect(self.start_download)
        r5.addWidget(self.btn_go)
        self.btn_stop = QPushButton("⏹ 停止")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_download)
        r5.addWidget(self.btn_stop)
        l_dl.addLayout(r5)

        layout.addWidget(grp_dl)

        # ── Progress ──
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setStyleSheet("QProgressBar { min-height: 20px; }")
        layout.addWidget(self.progress_bar)
        self.status_label = QLabel("就绪")
        self.status_label.setStyleSheet("font-size: 13px; font-weight: bold;")
        layout.addWidget(self.status_label)

        # ── Log ──
        self.log_area = QTextEdit()
        self.log_area.setReadOnly(True)
        self.log_area.setStyleSheet(
            "background: #1e1e1e; font-family: Consolas, Menlo, monospace; font-size: 12px;"
        )
        layout.addWidget(self.log_area)

        self.worker = None
        self.check_login()

    def check_login(self):
        exit_code, _, _ = run_tdl_simple(["chat", "ls", "-o", "json"], self.proxy_edit.text(), timeout=10)
        if exit_code == 0:
            self.login_status.setText("✅ 已登录")
            self.login_status.setStyleSheet("color: green; font-weight: bold;")
        else:
            self.login_status.setText("❌ 未登录")
            self.login_status.setStyleSheet("color: red; font-weight: bold;")

    def show_login(self):
        dlg = LoginDialog(self, self.proxy_edit.text())
        dlg.exec()
        self.check_login()

    def browse_out(self):
        d = QFileDialog.getExistingDirectory(self, "选择整理输出位置")
        if d:
            self.out_edit.setText(d)

    def on_nas_toggle(self, state):
        """当 NAS 上传选项变化时更新界面"""
        upload_nas = bool(state)
        if upload_nas:
            self.out_label.setText("NAS 输出:")
            # 如果当前路径是本地路径，切换到 NAS 路径
            if self.default_nas_path and self.out_edit.text() == self.default_local_path:
                self.out_edit.setText(self.default_nas_path)
        else:
            self.out_label.setText("本地输出:")
            # 切换到本地路径
            if self.out_edit.text() == self.default_nas_path:
                self.out_edit.setText(self.default_local_path)

    def parse_link(self):
        link = self.link_edit.text().strip()
        m = re.match(r"https?://t\.me/c/(\d+)/(\d+)", link)
        if m:
            self.chat_edit.setText(m.group(1))
            self.topic_edit.setText(m.group(2))
            return
        m = re.match(r"https?://t\.me/([^/]+)/(\d+)", link)
        if m:
            self.chat_edit.setText(m.group(1))
            self.topic_edit.setText(m.group(2))

    def append_log(self, text, color="#d4d4d4"):
        self.log_area.append(f'<span style="color:{color}">{text}</span>')

    def start_download(self):
        chat_id = self.chat_edit.text().strip()
        dl_dir = self.dl_edit.text().strip()
        out_dir = self.out_edit.text().strip()
        if not chat_id:
            return QMessageBox.warning(self, "提示", "请填写频道 ID")

        try:
            os.makedirs(dl_dir, exist_ok=True)
            os.makedirs(out_dir, exist_ok=True)
        except PermissionError as e:
            return QMessageBox.warning(self, "权限错误", f"无法创建目录: {e}")

        # Get batch params
        start_idx = self.spin_start.value()
        end_idx = self.spin_end.value()
        upload_nas = self.chk_nas.isChecked()

        self.worker = DownloadWorker(
            chat_id, self.topic_edit.text().strip(),
            dl_dir, out_dir,
            self.proxy_edit.text(),
            self.thread_spin.value(), self.limit_spin.value(),
            start_idx=start_idx, end_idx=end_idx, upload_nas=upload_nas
        )
        self.worker.log.connect(self.append_log)
        self.worker.status.connect(self.status_label.setText)
        self.worker.progress.connect(self.progress_bar.setValue)
        self.worker.finished_ok.connect(self.on_finished)
        self.worker.finished_error.connect(lambda: self.set_running(False))

        self.progress_bar.setValue(0)
        self.set_running(True)
        self.worker.start()

    def stop_download(self):
        if self.worker:
            self.worker.stop()
            self.worker.wait()
        self.set_running(False)
        self.status_label.setText("⏹ 已停止")

    def on_finished(self, msg):
        self.set_running(False)
        self.status_label.setText(msg)
        QMessageBox.information(self, "完成", msg)

    def set_running(self, running):
        self.btn_go.setEnabled(not running)
        self.btn_stop.setEnabled(running)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
