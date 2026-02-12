import streamlit as st
import subprocess
import json
import os
import re
import time
import signal
import threading
from collections import Counter

EXPORTS_DIR = os.path.join(os.path.dirname(__file__), "exports")
DOWNLOADS_DIR = os.path.join(os.path.dirname(__file__), "downloads")
PID_FILE = os.path.join(os.path.dirname(__file__), ".tdl_pid")
os.makedirs(EXPORTS_DIR, exist_ok=True)
os.makedirs(DOWNLOADS_DIR, exist_ok=True)

DEFAULT_PROXY = "socks5://127.0.0.1:7897"
NAS_MOUNT = "/Users/yujiao.zhao/NAS"

IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "tiff", "svg", "ico", "heic"}
VIDEO_EXTS = {"mp4", "mkv", "avi", "mov", "flv", "wmv", "webm", "m4v", "3gp"}
DOC_EXTS = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "csv", "rtf", "odt"}
ARCHIVE_EXTS = {"zip", "rar", "7z", "tar", "gz", "bz2", "xz", "zst"}
EBOOK_EXTS = {"epub", "mobi", "azw", "azw3", "djvu", "cbz", "cbr", "fb2"}

st.set_page_config(page_title="TDL Telegram 下载器", page_icon="📥", layout="wide")
st.title("📥 TDL Telegram 下载器")


# ── Core helpers ────────────────────────────────────────────────

def _build_cmd(args: list[str], proxy: str = "") -> list[str]:
    cmd = ["tdl"]
    p = proxy or st.session_state.get("proxy", DEFAULT_PROXY)
    if p:
        cmd += ["--proxy", p]
    cmd += args
    return cmd


def run_tdl(args: list[str], timeout: int = 30, proxy: str = "") -> tuple[int, str, str]:
    cmd = _build_cmd(args, proxy)
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        return -1, "", "Command timed out"
    except FileNotFoundError:
        return -1, "", "tdl not found"


def save_pid(pid: int):
    with open(PID_FILE, "w") as f:
        f.write(str(pid))


def clear_pid():
    try:
        os.remove(PID_FILE)
    except OSError:
        pass


from typing import Optional, List, Set, Tuple

def get_running_pid() -> Optional[int]:
    """Get PID of running tdl process, or None."""
    try:
        with open(PID_FILE) as f:
            pid = int(f.read().strip())
        # Check if process is still alive
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError, FileNotFoundError):
        clear_pid()
        return None


def kill_tdl():
    """Kill the running tdl process."""
    pid = get_running_pid()
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
            time.sleep(1)
            # Force kill if still alive
            try:
                os.kill(pid, 0)
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        except OSError:
            pass
        clear_pid()
        return True
    return False


def _dir_size_bytes(path: str) -> int:
    """Get total size of all files in a directory (non-recursive, skip tmp)."""
    total = 0
    try:
        for f in os.listdir(path):
            fp = os.path.join(path, f)
            if os.path.isfile(fp) and not f.startswith("."):
                total += os.path.getsize(fp)
    except OSError:
        pass
    return total


MAX_LOCAL_BYTES = 10 * 1024 * 1024 * 1024  # 10 GB threshold


def run_tdl_live(args: list[str], status_ph, progress_bar,
                 detail_ph, file_list_ph, stop_btn_ph,
                 download_dir: str, total_files: int = 0,
                 on_file_done=None) -> tuple[int, str]:
    """Run tdl with live progress, stop button, and optional per-file callback.

    Args:
        on_file_done: optional callback(filepath) called when a new file finishes
                      downloading. Can be used for streaming post-processing.
    """
    cmd = _build_cmd(args)
    os.makedirs(download_dir, exist_ok=True)

    process = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=False,
    )
    save_pid(process.pid)

    existing_files = set()
    try:
        existing_files = set(os.listdir(download_dir))
    except OSError:
        pass
    processed_files = set()  # files already handed to on_file_done
    completed_files = []
    last_line = ""
    all_stderr = b""
    start_time = time.time()
    stopped = False
    paused = False  # True when tdl is paused due to disk limit

    stderr_buf = bytearray()
    stderr_lock = threading.Lock()
    read_done = threading.Event()

    def _read_stderr():
        nonlocal all_stderr
        try:
            while True:
                chunk = process.stderr.read(512)
                if not chunk:
                    break
                with stderr_lock:
                    stderr_buf.extend(chunk)
                    all_stderr += chunk
        except Exception:
            pass
        finally:
            read_done.set()

    t = threading.Thread(target=_read_stderr, daemon=True)
    t.start()

    try:
        while process.poll() is None:
            time.sleep(0.5)

            # Check if user requested stop
            if st.session_state.get("stop_download"):
                if paused:
                    os.kill(process.pid, signal.SIGCONT)
                process.terminate()
                time.sleep(1)
                if process.poll() is None:
                    process.kill()
                stopped = True
                st.session_state["stop_download"] = False
                break

            # Disk space throttle: pause tdl if local downloads exceed limit
            dir_size = _dir_size_bytes(download_dir)
            if dir_size > MAX_LOCAL_BYTES and not paused:
                os.kill(process.pid, signal.SIGSTOP)
                paused = True
                size_gb = dir_size / (1024 ** 3)
                detail_ph.caption(
                    f"⏸️ 本地已达 {size_gb:.1f} GB，暂停下载，等待处理释放空间..."
                )
            elif dir_size < MAX_LOCAL_BYTES * 0.5 and paused:
                # Resume when below 50% of threshold (5 GB)
                os.kill(process.pid, signal.SIGCONT)
                paused = False
                detail_ph.caption("▶️ 空间已释放，恢复下载...")

            # Process stderr buffer
            with stderr_lock:
                if stderr_buf:
                    try:
                        text = stderr_buf.decode("utf-8", errors="replace")
                    except Exception:
                        text = ""
                    stderr_buf.clear()
                    segments = text.split("\r")
                    for seg in segments:
                        seg = seg.strip()
                        if seg:
                            last_line = seg

            if last_line:
                pct_match = re.search(r"(\d+\.?\d*)%", last_line)
                if pct_match:
                    pct = float(pct_match.group(1)) / 100.0
                    progress_bar.progress(min(pct, 1.0))

                speed_match = re.search(
                    r"\[([^\]]*\d+\.?\d*\s*[KMGT]?i?B)\s+in\s+[^;]+;\s*([^\]]+)\]",
                    last_line,
                )
                if speed_match:
                    downloaded = speed_match.group(1)
                    speed = speed_match.group(2).strip()
                    elapsed = int(time.time() - start_time)
                    mins, secs = divmod(elapsed, 60)
                    time_str = f"{mins}m{secs:02d}s" if mins else f"{secs}s"
                    status_ph.markdown(
                        f"⏬ **下载中** | 已下载: {downloaded} | 速度: {speed} | 耗时: {time_str}"
                    )

                file_match = re.search(r":\d+~\s+(.+?)\s+\.\.\.", last_line)
                if file_match:
                    current_file = file_match.group(1).strip()
                    detail_ph.caption(f"📄 正在下载: {current_file}")

            # Check for newly completed files
            try:
                current_files = set(os.listdir(download_dir))
                new_files = current_files - existing_files
                done_files = sorted([f for f in new_files if not f.endswith(".tmp")])
                if len(done_files) != len(completed_files):
                    completed_files = done_files
                    n = len(completed_files)
                    if total_files > 0:
                        file_pct = min(n / total_files, 1.0)
                        progress_bar.progress(file_pct)
                    lines = [f"✅ 已完成 **{n}** 个文件" + (f" / {total_files}" if total_files else "")]
                    for f in completed_files[-10:]:
                        ext = f.rsplit(".", 1)[-1].lower() if "." in f else ""
                        icon = "📄" if ext in DOC_EXTS else "📦" if ext in ARCHIVE_EXTS else "📚" if ext in EBOOK_EXTS else "📎"
                        lines.append(f"  {icon} {f}")
                    if n > 10:
                        lines.append(f"  ... 以及 {n - 10} 个更早的文件")
                    file_list_ph.markdown("\n\n".join(lines))

                    # Stream process newly completed files
                    if on_file_done:
                        for f in done_files:
                            if f not in processed_files:
                                processed_files.add(f)
                                filepath = os.path.join(download_dir, f)
                                try:
                                    on_file_done(filepath)
                                except Exception:
                                    pass
            except Exception:
                pass

    except KeyboardInterrupt:
        if paused:
            os.kill(process.pid, signal.SIGCONT)
        process.kill()
        stopped = True

    # Resume if still paused before cleanup
    if paused and process.poll() is None:
        try:
            os.kill(process.pid, signal.SIGCONT)
        except OSError:
            pass

    # After download ends, process any remaining files
    if on_file_done:
        try:
            current_files = set(os.listdir(download_dir))
            new_files = current_files - existing_files
            for f in sorted(new_files):
                if not f.endswith(".tmp") and f not in processed_files:
                    processed_files.add(f)
                    filepath = os.path.join(download_dir, f)
                    try:
                        on_file_done(filepath)
                    except Exception:
                        pass
        except Exception:
            pass

    process.wait()
    read_done.wait(timeout=5)
    clear_pid()

    stderr_text = all_stderr.decode("utf-8", errors="replace")

    if stopped:
        return -2, stderr_text  # -2 = user stopped
    return process.returncode, stderr_text


def check_login() -> bool:
    code, _, _ = run_tdl(["chat", "ls", "-o", "json"], timeout=15)
    return code == 0


def get_chats(filter_expr: str = "") -> list[dict]:
    args = ["chat", "ls", "-o", "json"]
    if filter_expr:
        args += ["-f", filter_expr]
    code, stdout, stderr = run_tdl(args, timeout=30)
    if code != 0:
        st.error(f"获取聊天列表失败: {stderr}")
        return []
    try:
        chats = json.loads(stdout) if stdout.strip() else []
        return chats if isinstance(chats, list) else []
    except json.JSONDecodeError:
        results = []
        for line in stdout.strip().split("\n"):
            line = line.strip()
            if line:
                try:
                    results.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return results


def get_ext(filename: str) -> str:
    if "." in filename:
        return filename.rsplit(".", 1)[-1].lower()
    return ""


def analyze_export(filepath: str) -> dict:
    try:
        with open(filepath) as f:
            data = json.load(f)
    except Exception:
        return {"error": "无法读取文件"}
    msgs = data if isinstance(data, list) else data.get("messages", [])
    ext_counter = Counter()
    no_file = 0
    for m in msgs:
        fname = m.get("file", "")
        if not fname:
            no_file += 1
        else:
            ext = get_ext(fname) or "no_ext"
            ext_counter[ext] += 1
    return {
        "total": len(msgs), "no_file": no_file, "extensions": ext_counter,
        "images": sum(ext_counter.get(e, 0) for e in IMAGE_EXTS),
        "videos": sum(ext_counter.get(e, 0) for e in VIDEO_EXTS),
        "documents": sum(ext_counter.get(e, 0) for e in DOC_EXTS),
        "archives": sum(ext_counter.get(e, 0) for e in ARCHIVE_EXTS),
        "ebooks": sum(ext_counter.get(e, 0) for e in EBOOK_EXTS),
    }


def filter_export(src: str, keep_exts: set[str] = None, remove_exts: set[str] = None):
    with open(src) as f:
        data = json.load(f)
    msgs = data if isinstance(data, list) else data.get("messages", [])
    filtered = []
    for m in msgs:
        fname = m.get("file", "")
        if not fname:
            continue
        ext = get_ext(fname)
        if keep_exts and ext not in keep_exts:
            continue
        if remove_exts and ext in remove_exts:
            continue
        filtered.append(m)
    base = os.path.splitext(os.path.basename(src))[0]
    out_path = os.path.join(EXPORTS_DIR, f"{base}_filtered.json")
    out_data = {"id": data.get("id", 0), "messages": filtered} if isinstance(data, dict) else filtered
    with open(out_path, "w") as f:
        json.dump(out_data, f, ensure_ascii=False)
    return out_path, len(filtered)


def build_dl_args(files, download_dir, threads, limit, use_takeout, skip_same):
    dl_args = ["dl"]
    for f in files:
        dl_args += ["-f", f]
    dl_args += ["-d", download_dir, "-t", str(threads), "-l", str(limit)]
    if use_takeout:
        dl_args.append("--takeout")
    if skip_same:
        dl_args.append("--skip-same")
    dl_args.append("--continue")
    return dl_args


def full_tdl_cmd(args: list[str]) -> str:
    p = st.session_state.get("proxy", DEFAULT_PROXY)
    parts = ["tdl"]
    if p:
        parts += ["--proxy", p]
    parts += args
    return " ".join(parts)


def count_export_messages(filepath: str) -> int:
    try:
        with open(filepath) as f:
            data = json.load(f)
        msgs = data if isinstance(data, list) else data.get("messages", [])
        return len(msgs)
    except Exception:
        return 0


# ── Sidebar ─────────────────────────────────────────────────────
with st.sidebar:
    st.header("🔐 登录状态")
    if st.button("🔄 检查登录状态"):
        st.session_state["logged_in"] = check_login()
    if "logged_in" not in st.session_state:
        st.session_state["logged_in"] = False
    if st.session_state["logged_in"]:
        st.success("✅ 已登录")
    else:
        st.warning("❌ 未登录")
        st.markdown("---")
        st.markdown("在**终端**中运行：")
        st.code("tdl login -T qr", language="bash")
        st.caption("扫码登录")
        st.code("tdl login -T code", language="bash")
        st.caption("验证码登录")
        st.markdown("登录后点击 **检查登录状态**")

    st.markdown("---")
    st.header("🌐 代理设置")
    proxy = st.text_input("代理地址", value=DEFAULT_PROXY, key="proxy_input")
    st.session_state["proxy"] = proxy

    st.markdown("---")
    st.header("💾 NAS 设置 (飞牛 fnOS)")

    # Auto-detect NAS: check ~/NAS and /Volumes for nas-related mounts
    nas_path = ""
    if os.path.ismount(NAS_MOUNT) or (
        os.path.isdir(NAS_MOUNT) and os.listdir(NAS_MOUNT)
    ):
        nas_path = NAS_MOUNT
    else:
        # Scan /Volumes for NAS-like mounts (containing "nas" in name)
        try:
            for v in os.listdir("/Volumes"):
                if v == "Macintosh HD":
                    continue
                if "nas" in v.lower() or "fnos" in v.lower():
                    nas_path = f"/Volumes/{v}"
                    break
        except OSError:
            pass

    if nas_path:
        st.success(f"✅ NAS 已挂载: `{nas_path}`")
    else:
        st.warning("NAS 未挂载")
        st.markdown("**方法一：Finder 挂载（推荐）**")
        st.markdown("Finder → 前往 → 连接服务器，输入：")
        st.code("smb://yujiao@nas.v2l.me", language="text")
        st.caption("选择共享文件夹后会挂载到 /Volumes/xxx")
        st.markdown("**方法二：命令行挂载**")
        st.code(
            "# 先查看共享文件夹名\n"
            "smbutil view //yujiao@nas.v2l.me\n\n"
            "# 然后挂载（替换 SHARE 为实际名称）\n"
            "mount_smbfs //yujiao@nas.v2l.me/SHARE ~/NAS",
            language="bash",
        )
        # Show detected volumes as hints
        try:
            volumes = [v for v in os.listdir("/Volumes") if v != "Macintosh HD"]
            if volumes:
                st.markdown("**检测到的已挂载卷：**")
                for v in volumes:
                    st.caption(f"📁 `/Volumes/{v}`")
        except OSError:
            pass

    st.markdown("---")
    st.header("⚙️ 下载设置")
    # Always download locally first — WebDAV NAS is too slow for direct download
    default_dl = DOWNLOADS_DIR
    download_dir = st.text_input("下载目录", value=default_dl)
    threads = st.slider("线程数", 1, 16, 4)
    limit = st.slider("并发任务数", 1, 8, 2)
    use_takeout = st.checkbox("使用 Takeout（降低限速）", value=False)
    skip_same = st.checkbox("跳过同名同大小文件", value=True)

    # ── Stop button in sidebar (always visible) ──
    st.markdown("---")
    st.header("🛑 下载控制")
    running_pid = get_running_pid()
    if running_pid:
        st.warning(f"tdl 正在运行 (PID: {running_pid})")
        if st.button("⏹ 终止下载", type="primary", key="sidebar_stop"):
            killed = kill_tdl()
            st.session_state["stop_download"] = True
            if killed:
                st.success("✅ 已终止下载")
            else:
                st.info("进程已结束")
            st.rerun()
    else:
        st.caption("当前没有下载任务")

if not st.session_state["logged_in"]:
    st.info("👈 请先在终端中登录 tdl，然后点击侧边栏「检查登录状态」")
    st.stop()

# ── Tabs ────────────────────────────────────────────────────────
tab_quick, tab_channels, tab_topics, tab_download = st.tabs(
    ["🚀 快速导出下载", "📢 频道列表", "💬 Topic 浏览", "🔗 链接下载"]
)

# ══════════════════════════════════════════════════════════════════
# Tab 1: Quick Export
# ══════════════════════════════════════════════════════════════════
with tab_quick:
    st.subheader("🚀 快速导出下载")
    st.markdown("粘贴频道/Topic 链接，导出并下载文件。")

    st.markdown("### ① 输入链接或 ID")

    def _on_link_change():
        """当链接输入变化时，自动解析并填充频道ID和Topic ID"""
        link = st.session_state.get("quick_link", "").strip()
        if not link:
            return
        m = re.match(r"https?://t\.me/c/(\d+)/(\d+)(?:/\d+)?", link)
        if m:
            st.session_state["quick_chat_id"] = m.group(1)
            st.session_state["quick_topic_id"] = m.group(2)
            return
        m = re.match(r"https?://t\.me/([^/]+)/(\d+)(?:/\d+)?", link)
        if m:
            st.session_state["quick_chat_id"] = m.group(1)
            st.session_state["quick_topic_id"] = m.group(2)

    quick_link = st.text_input(
        "频道/Topic 链接",
        placeholder="https://t.me/c/1603660516/98",
        key="quick_link",
        on_change=_on_link_change,
    )

    col_chat, col_topic = st.columns(2)
    with col_chat:
        quick_chat_id = st.text_input("频道 ID 或 @用户名", key="quick_chat_id")
    with col_topic:
        quick_topic_id = st.text_input("Topic ID（留空=整个频道）", key="quick_topic_id")

    if quick_chat_id:
        parts = [f"频道: `{quick_chat_id}`"]
        if quick_topic_id:
            parts.append(f"Topic: `{quick_topic_id}`")
        st.info("🔗 " + ", ".join(parts))

    st.markdown("### ② 导出消息")
    if st.button("📤 导出", type="primary", key="quick_export_btn"):
        if not quick_chat_id:
            st.warning("请输入频道 ID")
        else:
            suffix = f"_topic_{quick_topic_id}" if quick_topic_id else ""
            export_file = os.path.join(EXPORTS_DIR, f"quick_{quick_chat_id}{suffix}.json")
            export_args = ["chat", "export", "-c", quick_chat_id, "-o", export_file]
            if quick_topic_id:
                export_args += ["--topic", quick_topic_id]
            st.code(full_tdl_cmd(export_args), language="bash")
            with st.spinner("导出中..."):
                code, stdout, stderr = run_tdl(export_args, timeout=600)
            if code == 0:
                st.session_state["quick_export_file"] = export_file
                stats = analyze_export(export_file)
                st.session_state["quick_export_stats"] = stats
                st.success(f"✅ 导出成功！共 {stats['total']} 条消息")
            else:
                st.error(f"导出失败: {stderr}")

    quick_export = st.session_state.get("quick_export_file")
    stats = st.session_state.get("quick_export_stats")

    if quick_export and os.path.isfile(quick_export) and stats and "error" not in stats:
        st.markdown("### ③ 文件类型预览")
        col1, col2, col3, col4, col5 = st.columns(5)
        col1.metric("📄 文档", stats["documents"])
        col2.metric("📦 压缩包", stats["archives"])
        col3.metric("📚 电子书", stats["ebooks"])
        col4.metric("🖼️ 图片", stats["images"])
        col5.metric("🎬 视频", stats["videos"])

        with st.expander("📋 详细扩展名"):
            for ext, count in stats["extensions"].most_common():
                cat = "🖼️" if ext in IMAGE_EXTS else "🎬" if ext in VIDEO_EXTS else "📄" if ext in DOC_EXTS else "📦" if ext in ARCHIVE_EXTS else "📚" if ext in EBOOK_EXTS else "📎"
                st.text(f"  {cat} .{ext}: {count}")

        with st.expander("📂 文件列表（前 100 个）"):
            try:
                with open(quick_export) as f:
                    pdata = json.load(f)
                pmsgs = pdata.get("messages", pdata) if isinstance(pdata, dict) else pdata
                for m in pmsgs[:100]:
                    fname = m.get("file", "")
                    if fname:
                        ext = get_ext(fname)
                        cat = "🖼️" if ext in IMAGE_EXTS else "🎬" if ext in VIDEO_EXTS else "📄" if ext in DOC_EXTS else "📦" if ext in ARCHIVE_EXTS else "📚" if ext in EBOOK_EXTS else "📎"
                        st.text(f"  {cat} {fname}")
                if len(pmsgs) > 100:
                    st.caption(f"... 还有 {len(pmsgs) - 100} 个文件")
            except Exception:
                pass

        st.markdown("### ④ 选择要下载的文件类型")
        filter_mode = st.radio(
            "过滤方式",
            ["仅文档/压缩包/电子书（排除图片和视频）", "自定义选择类型", "全部下载（不过滤）"],
            key="quick_filter_mode",
        )

        filtered_file = quick_export

        if filter_mode == "仅文档/压缩包/电子书（排除图片和视频）":
            filtered_file, count = filter_export(quick_export, remove_exts=IMAGE_EXTS | VIDEO_EXTS)
            st.success(f"过滤后剩余 **{count}** 个文件（已排除图片和视频）")
        elif filter_mode == "自定义选择类型":
            st.markdown("勾选要**保留**的类型：")
            c1, c2, c3, c4, c5 = st.columns(5)
            keep_docs = c1.checkbox("📄 文档", value=True, key="keep_docs")
            keep_archives = c2.checkbox("📦 压缩包", value=True, key="keep_archives")
            keep_ebooks = c3.checkbox("📚 电子书", value=True, key="keep_ebooks")
            keep_images = c4.checkbox("🖼️ 图片", value=False, key="keep_images")
            keep_videos = c5.checkbox("🎬 视频", value=False, key="keep_videos")
            extra_exts = st.text_input("额外扩展名", placeholder="psd,ai", key="extra_exts")
            keep = set()
            if keep_docs: keep |= DOC_EXTS
            if keep_archives: keep |= ARCHIVE_EXTS
            if keep_ebooks: keep |= EBOOK_EXTS
            if keep_images: keep |= IMAGE_EXTS
            if keep_videos: keep |= VIDEO_EXTS
            if extra_exts:
                keep |= {e.strip().lower() for e in extra_exts.split(",") if e.strip()}
            if keep:
                filtered_file, count = filter_export(quick_export, keep_exts=keep)
                st.success(f"过滤后剩余 **{count}** 个文件")
            else:
                st.warning("请至少选择一种类型")
                filtered_file = None

        st.markdown("### ⑤ 下载 + 整理")
        st.markdown(
            "下载到本地 → 每完成一个文件立刻转 PDF + 提取预览图 → 存到 NAS → **删除本地源文件**。\n\n"
            "本地同时最多只占几个文件的空间。"
        )

        if filtered_file and os.path.isfile(filtered_file):
            dl_args = build_dl_args(
                [filtered_file], download_dir, threads, limit,
                use_takeout, skip_same,
            )
            total_files = count_export_messages(filtered_file)

            # Output directory for processed files
            if nas_path:
                _default_out = os.path.join(nas_path, "LTG", "tdl_processed")
            else:
                _default_out = os.path.join(os.path.dirname(DOWNLOADS_DIR), "processed")

            process_out_dir = st.text_input(
                "📁 整理输出目录（NAS 或本地）",
                value=_default_out,
                key="process_out_dir",
            )
            delete_after = st.checkbox(
                "🗑️ 每个文件处理完后立刻删除本地源文件",
                value=True,
                key="delete_after_process",
            )

            st.markdown(f"共 **{total_files}** 个文件 | 下载 → `{download_dir}` | 整理 → `{process_out_dir}`")
            st.code(full_tdl_cmd(dl_args), language="bash")

            col_start, col_stop = st.columns([1, 1])
            with col_start:
                start_clicked = st.button("⬇️ 开始下载+整理", type="primary", key="quick_dl_start")
            with col_stop:
                stop_clicked = st.button("⏹ 终止", key="quick_dl_stop")

            if stop_clicked:
                killed = kill_tdl()
                st.session_state["stop_download"] = True
                if killed:
                    st.warning("⏹ 已终止。已处理的文件保留在输出目录，可随时继续。")
                else:
                    st.info("当前没有正在运行的下载任务。")

            if start_clicked:
                try:
                    os.makedirs(download_dir, exist_ok=True)
                    os.makedirs(process_out_dir, exist_ok=True)
                except PermissionError as e:
                    st.error(f"❌ 没有权限创建目录: {e}\n\n请检查路径设置。")
                    st.stop()
                st.session_state["stop_download"] = False

                status_ph = st.empty()
                progress_bar = st.progress(0)
                detail_ph = st.empty()
                file_list_ph = st.empty()
                stop_btn_ph = st.empty()
                proc_ph = st.empty()  # post-processing status

                status_ph.markdown("⏳ **启动下载中...**")

                # ── Multi-threaded streaming processor ──
                from process import process_single_file, safe_filename
                from concurrent.futures import ThreadPoolExecutor, as_completed
                import queue

                file_counter = [0]
                counter_lock = threading.Lock()
                proc_results = []
                results_lock = threading.Lock()
                proc_ok = [0]
                proc_fail = [0]
                proc_queue = queue.Queue()      # files waiting to be processed
                proc_active = [0]               # how many threads are working now
                active_lock = threading.Lock()

                PROC_WORKERS = 6  # parallel processing threads (8-core CPU, leave 2 for system+tdl)

                def _process_one(filepath):
                    """Process a single file in a worker thread."""
                    filename = os.path.basename(filepath)
                    with counter_lock:
                        file_counter[0] += 1
                        idx = file_counter[0]
                    folder_name = f"T{idx:03d}_{safe_filename(filename)}"
                    dest_folder = os.path.join(process_out_dir, folder_name)

                    with active_lock:
                        proc_active[0] += 1

                    result = process_single_file(filepath, dest_folder)
                    result["folder"] = folder_name
                    result["src_path"] = filepath

                    with results_lock:
                        proc_results.append(result)
                        if result["status"] == "ok":
                            proc_ok[0] += 1
                            if delete_after:
                                try:
                                    os.remove(filepath)
                                except OSError:
                                    pass
                        else:
                            proc_fail[0] += 1

                    with active_lock:
                        proc_active[0] -= 1

                    return result

                # Start thread pool for processing
                executor = ThreadPoolExecutor(max_workers=PROC_WORKERS)
                futures = []

                def on_file_done(filepath):
                    """Submit file to thread pool — non-blocking."""
                    fut = executor.submit(_process_one, filepath)
                    futures.append(fut)

                returncode, stderr_text = run_tdl_live(
                    dl_args, status_ph, progress_bar, detail_ph, file_list_ph, stop_btn_ph,
                    download_dir, total_files, on_file_done=on_file_done,
                )

                # Wait for remaining processing tasks to finish
                if futures:
                    proc_ph.markdown(
                        f"⏳ **等待剩余 {sum(1 for f in futures if not f.done())} 个文件处理完成...**"
                    )
                    for fut in futures:
                        try:
                            fut.result(timeout=300)
                        except Exception:
                            pass
                executor.shutdown(wait=False)

                # Update UI with final results
                with results_lock:
                    ok_n, fail_n, total_n = proc_ok[0], proc_fail[0], len(proc_results)

                if returncode == 0:
                    progress_bar.progress(1.0)
                    status_ph.markdown("### ✅ 下载+整理完成！")
                elif returncode == -2:
                    status_ph.markdown("### ⏹ 已终止")
                    detail_ph.markdown("已处理的文件在输出目录中。再次点击可从断点继续。")
                else:
                    status_ph.markdown("### ❌ 下载出错")
                    if stderr_text:
                        with st.expander("错误详情"):
                            st.text(stderr_text[-3000:])

                # Show final summary
                if total_n > 0:
                    proc_ph.markdown(
                        f"📁 输出: `{process_out_dir}` | "
                        f"✅ {ok_n} 成功 | ❌ {fail_n} 失败 | 共 {total_n} 个"
                    )
                    st.markdown("---")
                    col_ok_m, col_fail_m, col_total_m = st.columns(3)
                    col_ok_m.metric("✅ 成功", ok_n)
                    col_fail_m.metric("❌ 失败", fail_n)
                    col_total_m.metric("📁 总计", total_n)

                    with st.expander("📋 处理详情", expanded=False):
                        with results_lock:
                            for r in proc_results:
                                if r["status"] == "ok":
                                    st.markdown(
                                        f"✅ **{r['folder']}** — PDF: `{r['pdf']}` | 预览: {r['pngs']} 张"
                                    )
                                else:
                                    st.markdown(
                                        f"❌ **{r.get('folder','')}** — {r['file']}: {r.get('error','')}"
                                    )


# ══════════════════════════════════════════════════════════════════
# Tab 2: Channel List
# ══════════════════════════════════════════════════════════════════
with tab_channels:
    st.subheader("你加入的频道和群组")
    col1, col2 = st.columns([2, 1])
    with col1:
        chat_type_filter = st.selectbox(
            "类型过滤", ["全部", "频道 (channel)", "群组 (group)", "有 Topics 的群组"],
        )
    with col2:
        if st.button("🔄 刷新列表", key="refresh_chats"):
            st.session_state.pop("chats", None)

    filter_map = {
        "全部": "", "频道 (channel)": "Type contains 'channel'",
        "群组 (group)": "Type contains 'group'", "有 Topics 的群组": "len(Topics)>0",
    }
    filter_expr = filter_map[chat_type_filter]
    if "chats" not in st.session_state or st.session_state.get("chat_filter") != filter_expr:
        with st.spinner("加载聊天列表..."):
            st.session_state["chats"] = get_chats(filter_expr)
            st.session_state["chat_filter"] = filter_expr

    chats = st.session_state["chats"]
    if not chats:
        st.info("没有找到匹配的聊天。")
    else:
        st.caption(f"共 {len(chats)} 个")
        for i, chat in enumerate(chats):
            chat_id = chat.get("ID", chat.get("id", ""))
            chat_name = chat.get("VisibleName", chat.get("Title", str(chat_id)))
            chat_type = chat.get("Type", "unknown")
            topics = chat.get("Topics", [])
            col_name, col_type, col_topics, col_action = st.columns([3, 1, 1, 1])
            with col_name:
                st.write(f"**{chat_name}**")
            with col_type:
                st.caption(chat_type)
            with col_topics:
                if topics:
                    st.caption(f"📌 {len(topics)} topics")
            with col_action:
                if st.button("选择", key=f"select_chat_{i}"):
                    st.session_state["selected_chat"] = chat
                    st.session_state["selected_chat_name"] = chat_name


# ══════════════════════════════════════════════════════════════════
# Tab 3: Topic Browse
# ══════════════════════════════════════════════════════════════════
with tab_topics:
    st.subheader("Topic 浏览")
    selected = st.session_state.get("selected_chat")
    if not selected:
        st.info("👆 请先在「频道列表」中选择一个聊天")
    else:
        chat_name = st.session_state.get("selected_chat_name", "")
        chat_id = selected.get("ID", selected.get("id", ""))
        topics = selected.get("Topics", [])
        st.write(f"当前: **{chat_name}** (ID: `{chat_id}`)")
        if not topics:
            st.warning("没有 Topics。用「快速导出下载」直接输入频道 ID。")
        else:
            st.write(f"共 {len(topics)} 个 Topics:")
            col_all, col_none = st.columns(2)
            with col_all:
                if st.button("全选"):
                    st.session_state["selected_topics"] = list(range(len(topics)))
            with col_none:
                if st.button("取消全选"):
                    st.session_state["selected_topics"] = []
            selected_topics = st.session_state.get("selected_topics", [])
            for i, topic in enumerate(topics):
                tid = topic.get("ID", topic.get("id", ""))
                tname = topic.get("Name", topic.get("Title", f"Topic {tid}"))
                checked = st.checkbox(f"📌 {tname} (ID: {tid})", value=i in selected_topics, key=f"topic_{i}")
                if checked and i not in selected_topics:
                    selected_topics.append(i)
                elif not checked and i in selected_topics:
                    selected_topics.remove(i)
            st.session_state["selected_topics"] = selected_topics

            if st.button("📤 导出选中的 Topics", type="primary"):
                if not selected_topics:
                    st.warning("请至少选择一个 Topic")
                else:
                    export_files = []
                    progress = st.progress(0)
                    for idx, ti in enumerate(selected_topics):
                        topic = topics[ti]
                        tid = topic.get("ID", topic.get("id", ""))
                        tname = topic.get("Name", topic.get("Title", f"topic_{tid}"))
                        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in tname)
                        ef = os.path.join(EXPORTS_DIR, f"chat_{chat_id}_topic_{tid}_{safe}.json")
                        with st.spinner(f"导出: {tname}..."):
                            code, _, stderr = run_tdl(
                                ["chat", "export", "-c", str(chat_id), "--topic", str(tid), "-o", ef],
                                timeout=300,
                            )
                        if code == 0:
                            export_files.append(ef)
                            st.success(f"✅ {tname}")
                        else:
                            st.error(f"❌ {tname}: {stderr}")
                        progress.progress((idx + 1) / len(selected_topics))
                    if export_files:
                        st.session_state["export_files"] = export_files
                        st.success(f"共导出 {len(export_files)} 个 Topic")


# ══════════════════════════════════════════════════════════════════
# Tab 4: Link Download
# ══════════════════════════════════════════════════════════════════
with tab_download:
    st.subheader("通过链接下载")
    st.markdown(
        "粘贴消息链接下载。链接必须指向含文件的消息。\n\n"
        "批量下载请用「🚀 快速导出下载」。"
    )
    links_text = st.text_area(
        "消息链接（每行一个）",
        placeholder="https://t.me/channelname/123\nhttps://t.me/c/1234567/456",
        height=150,
    )
    if st.button("⬇️ 通过链接下载", type="primary"):
        links = [l.strip() for l in links_text.strip().split("\n") if l.strip()]
        if not links:
            st.warning("请输入至少一个链接")
        else:
            dl_args = ["dl"]
            for link in links:
                dl_args += ["-u", link]
            dl_args += ["-d", download_dir, "-t", str(threads), "-l", str(limit)]
            if use_takeout: dl_args.append("--takeout")
            if skip_same: dl_args.append("--skip-same")

            st.code(full_tdl_cmd(dl_args), language="bash")
            status_ph = st.empty()
            progress_bar = st.progress(0)
            detail_ph = st.empty()
            file_list_ph = st.empty()
            stop_btn_ph = st.empty()
            status_ph.markdown("⏳ **启动下载中...**")

            returncode, stderr_text = run_tdl_live(
                dl_args, status_ph, progress_bar, detail_ph, file_list_ph, stop_btn_ph,
                download_dir, len(links),
            )
            if returncode == 0:
                progress_bar.progress(1.0)
                status_ph.markdown("### ✅ 下载完成！")
            elif returncode == -2:
                status_ph.markdown("### ⏹ 已终止")
            else:
                status_ph.markdown("### ❌ 下载出错")
                err = stderr_text[-1500:] if stderr_text else ""
                if "invalid message" in err:
                    st.error("链接不含可下载文件。用「🚀 快速导出下载」批量下载。")
                else:
                    with st.expander("错误详情"):
                        st.text(err)
