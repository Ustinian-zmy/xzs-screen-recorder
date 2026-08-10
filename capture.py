"""设备发现与 ffmpeg 路径解析。"""
import os
import re
import shutil
import subprocess

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_ffmpeg(custom_path=""):
    """返回可用的 ffmpeg 路径;custom_path 优先,其次 PATH。"""
    if custom_path and _is_executable(custom_path):
        return custom_path
    found = shutil.which("ffmpeg")
    if found:
        return found
    # 常见 fallback
    candidates = [
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
    ]
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        candidates.append(os.path.join(local, "Microsoft", "WinGet", "Links", "ffmpeg.exe"))
    for p in candidates:
        if _is_executable(p):
            return p
    return "ffmpeg"


def _is_executable(path):
    return bool(path) and os.path.isfile(path)


def list_devices(ffmpeg_path):
    """用 dshow 列出视频/音频设备。

    返回 (video_devices, audio_devices)
    video_devices: [{"name": ..., "alt": ...}, ...]
    audio_devices: 同上
    """
    video, audio = [], []
    try:
        proc = subprocess.run(
            [ffmpeg_path, "-f", "dshow", "-list_devices", "true", "-i", "dummy"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=15,
            creationflags=NO_WINDOW,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
    except Exception:
        return video, audio
    # 顺序解析:遇到 "xxx" (video) 或 (audio),附带下一行的 Alternative name
    lines = out.splitlines()
    for i, line in enumerate(lines):
        m = re.search(r'\[in#[0-9]+[^]]*\]\s*"([^"]+)"\s+\((video|audio)\)', line)
        if m:
            entry = {"name": m.group(1), "alt": ""}
            # 下一行可能是 Alternative name
            if i + 1 < len(lines):
                am = re.search(r'Alternative name\s+"(@device[^"]+)"', lines[i + 1])
                if am:
                    entry["alt"] = am.group(1)
            (video if m.group(2) == "video" else audio).append(entry)
    return video, audio


def list_monitors():
    """枚举所有显示器,返回 [{x, y, w, h, is_primary}],坐标为虚拟桌面坐标(可为负)。"""
    import ctypes
    from ctypes import wintypes

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT),
                    ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]

    MONITORINFOF_PRIMARY = 1
    monitors = []

    def cb(h_monitor, _hdc, _rect, _data):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if ctypes.windll.user32.GetMonitorInfoW(h_monitor, ctypes.byref(info)):
            r = info.rcMonitor
            monitors.append({
                "x": r.left, "y": r.top,
                "w": r.right - r.left, "h": r.bottom - r.top,
                "is_primary": bool(info.dwFlags & MONITORINFOF_PRIMARY),
            })
        return True

    MONITORENUMPROC = ctypes.WINFUNCTYPE(
        ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(RECT), ctypes.c_void_p)
    ctypes.windll.user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    if not monitors:  # 兜底:取主屏
        w, h = get_primary_screen_size()
        monitors = [{"x": 0, "y": 0, "w": w, "h": h, "is_primary": True}]
    return monitors


def is_system_sound(device_name):
    """判断该音频设备是否可作系统声音内录(立体声混音/虚拟声卡)。"""
    name = device_name.lower()
    return any(k in name for k in ("立体声混音", "stereo mix", "virtual-audio-capturer", "vb-cable", "virtual audio"))


def get_primary_screen_size():
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    w = root.winfo_screenwidth()
    h = root.winfo_screenheight()
    root.destroy()
    return w, h
