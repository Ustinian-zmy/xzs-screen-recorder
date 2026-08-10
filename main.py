"""小张录像机 — 屏幕录制软件主程序。"""
import json
import os
import subprocess
import sys
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import capture
import hotkeys
import recorder

APP_NAME = "小张录像机"
QUALITY_PRESETS = {"流畅": 28, "均衡": 23, "高清": 20, "超清": 17}
FPS_CHOICES = [15, 24, 30, 60]
DEFAULT_HOTKEYS = [
    ("start_stop", hotkeys.VK_F8, hotkeys.MOD_CONTROL),
    ("pause_resume", hotkeys.VK_F9, hotkeys.MOD_CONTROL),
]


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def settings_path():
    return os.path.join(app_dir(), "settings.json")


def fmt_time(seconds):
    seconds = int(seconds)
    return "{:02d}:{:02d}".format(seconds // 60, seconds % 60)


class RegionOverlay(tk.Toplevel):
    """全屏半透明覆盖层,鼠标拖拽选取录制区域。"""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        monitors = capture.list_monitors()
        min_x = min(m["x"] for m in monitors)
        min_y = min(m["y"] for m in monitors)
        max_x = max(m["x"] + m["w"] for m in monitors)
        max_y = max(m["y"] + m["h"] for m in monitors)
        self.origin_x, self.origin_y = min_x, min_y
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.attributes("-alpha", 0.3)
        self.geometry("{}x{}+{}+{}".format(max_x - min_x, max_y - min_y, min_x, min_y))
        self.configure(bg="black")
        self.canvas = tk.Canvas(self, bg="black", highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.start_xy = None
        self.rect_id = None
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Escape>", lambda e: self.destroy())

    def _on_press(self, e):
        self.start_xy = (e.x_root, e.y_root)

    def _on_motion(self, e):
        if not self.start_xy:
            return
        x0, y0 = self.start_xy
        if self.rect_id:
            self.canvas.delete(self.rect_id)
        self.rect_id = self.canvas.create_rectangle(
            x0 - self.origin_x, y0 - self.origin_y,
            e.x_root - self.origin_x, e.y_root - self.origin_y,
            outline="red", width=2)

    def _on_release(self, e):
        if not self.start_xy:
            return
        x0, y0 = self.start_xy
        x1, y1 = e.x_root, e.y_root
        x, y = min(x0, x1), min(y0, y1)
        w, h = abs(x1 - x0), abs(y1 - y0)
        self.destroy()
        self.app.set_region((x, y, w, h) if w >= 4 and h >= 4 else None)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.resizable(False, False)
        self.settings = self._load_settings()
        self.ffmpeg = capture.find_ffmpeg(self.settings.get("ffmpeg_path", ""))
        self.rec = recorder.Recorder(self.ffmpeg)
        self.monitors = []
        self.devices = {"video": [], "audio": []}
        self.region = self.settings.get("region")
        self._rec_name = None
        self._countdown_id = None
        self._countdown_left = 0
        self._limit_id = None
        self._mode = tk.StringVar(value=self.settings.get("mode", "full"))
        self._monitor_var = tk.StringVar()
        self._audio_var = tk.StringVar(value="不录音")
        self._fps_var = tk.StringVar(value=str(self.settings.get("fps", 30)))
        self._quality_var = tk.StringVar(value=self.settings.get("quality", "均衡"))
        self._countdown_var = tk.StringVar(value=str(self.settings.get("countdown", 0)))
        self._limit_var = tk.StringVar(value=str(self.settings.get("limit", 0)))
        self._region_label = None
        self._status_var = tk.StringVar(value="就绪")
        self._list = None
        self._file_list = []
        self._hotkeys = None
        self._build_ui()
        self._refresh_monitors()
        self._refresh_devices()
        self._load_recordings()
        self._start_hotkeys()
        self._update_buttons()
        self._tick()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- 设置 ----------
    def _load_settings(self):
        default = {
            "output_dir": os.path.join(app_dir(), "录像"),
            "fps": 30, "quality": "均衡",
            "audio_device": "", "monitor": 0, "mode": "full",
            "countdown": 0, "limit": 0,
            "region": None, "ffmpeg_path": "",
        }
        try:
            with open(settings_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
            default.update(data)
        except Exception:  # noqa: BLE001
            pass
        return default

    def _save_settings(self):
        try:
            with open(settings_path(), "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=2)
        except Exception:  # noqa: BLE001
            pass

    # ---------- UI ----------
    def _build_ui(self):
        pad = {"padx": 8, "pady": 3}
        body = ttk.Frame(self, padding=10)
        body.pack(fill="both", expand=True)

        # 屏幕选择
        row = ttk.Frame(body)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="录制屏幕:").pack(side="left")
        self._monitor_cb = ttk.Combobox(row, state="readonly", width=24, textvariable=self._monitor_var)
        self._monitor_cb.pack(side="left", padx=6)
        ttk.Button(row, text="刷新", width=6, command=self._refresh_monitors).pack(side="left")

        # 录制模式
        row = ttk.Frame(body)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="录制模式:").pack(side="left")
        ttk.Radiobutton(row, text="全屏", value="full", variable=self._mode,
                        command=self._update_buttons).pack(side="left", padx=4)
        ttk.Radiobutton(row, text="区域", value="region", variable=self._mode,
                        command=self._update_buttons).pack(side="left", padx=4)
        ttk.Button(row, text="选择区域", command=self._choose_region).pack(side="left", padx=6)
        self._region_label = ttk.Label(row, text="", foreground="#888")
        self._region_label.pack(side="left")

        # 音频源
        row = ttk.Frame(body)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="音频源:").pack(side="left")
        self._audio_cb = ttk.Combobox(row, state="readonly", width=34, textvariable=self._audio_var)
        self._audio_cb.pack(side="left", padx=6)
        ttk.Button(row, text="刷新", width=6, command=self._refresh_devices).pack(side="left")

        # 画面设置
        row = ttk.Frame(body)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="帧率:").pack(side="left")
        self._fps_cb = ttk.Combobox(row, state="readonly", width=6,
                                    values=[str(f) for f in FPS_CHOICES], textvariable=self._fps_var)
        self._fps_cb.pack(side="left", padx=4)
        ttk.Label(row, text="画质:").pack(side="left", padx=(14, 0))
        self._quality_cb = ttk.Combobox(row, state="readonly", width=8,
                                        values=list(QUALITY_PRESETS.keys()),
                                        textvariable=self._quality_var)
        self._quality_cb.pack(side="left", padx=4)

        # 定时
        row = ttk.Frame(body)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="倒计时开始(秒):").pack(side="left")
        ttk.Entry(row, width=6, textvariable=self._countdown_var).pack(side="left", padx=4)
        ttk.Label(row, text="时长上限(分钟,0=不限):").pack(side="left", padx=(14, 0))
        ttk.Entry(row, width=6, textvariable=self._limit_var).pack(side="left", padx=4)

        # 控制按钮
        row = ttk.Frame(body)
        row.pack(fill="x", pady=10)
        self._btn_start = ttk.Button(row, text="开始录制", command=self.start_recording, width=12)
        self._btn_start.pack(side="left", padx=4)
        self._btn_pause = ttk.Button(row, text="暂停", command=self.toggle_pause, width=8)
        self._btn_pause.pack(side="left", padx=4)
        self._btn_stop = ttk.Button(row, text="停止", command=self.stop_recording, width=8)
        self._btn_stop.pack(side="left", padx=4)
        self._status_label = ttk.Label(body, textvariable=self._status_var, foreground="#1a6f36")
        self._status_label.pack(fill="x", padx=8)

        # 录制列表
        ttk.Label(body, text="最近录制:").pack(anchor="w", padx=8)
        self._list = tk.Listbox(body, height=8)
        self._list.pack(fill="x", padx=8, pady=(2, 4))
        self._list.bind("<Double-Button-1>", lambda e: self._open_selected())
        row = ttk.Frame(body)
        row.pack(fill="x", padx=8)
        ttk.Button(row, text="打开文件夹", command=self._open_folder).pack(side="left", padx=2)
        ttk.Button(row, text="打开所选视频", command=self._open_selected).pack(side="left", padx=2)
        ttk.Button(row, text="更改保存位置", command=self._choose_output).pack(side="left", padx=2)

        ttk.Label(body, text="快捷键: Ctrl+F8 开始/停止  Ctrl+F9 暂停/继续",
                  foreground="#888").pack(side="bottom", anchor="w", padx=8, pady=6)
        ttk.Label(body, text="录系统声音需在 Windows 声音设置里启用\"立体声混音\"",
                  foreground="#888").pack(side="bottom", anchor="w", padx=8)

    # ---------- 数据刷新 ----------
    def _refresh_monitors(self):
        self.monitors = capture.list_monitors()
        names = []
        for i, m in enumerate(self.monitors):
            suffix = "(主屏)" if m["is_primary"] else ""
            names.append("屏幕{} {}x{}{}".format(i + 1, m["w"], m["h"], suffix))
        self._monitor_cb["values"] = names
        idx = self.settings.get("monitor", 0)
        if not 0 <= idx < len(names):
            idx = next((i for i, m in enumerate(self.monitors) if m["is_primary"]), 0)
        self._monitor_var.set(names[idx])
        self._monitor_cb.current(idx)
        self.settings["monitor"] = idx

    def _refresh_devices(self):
        self.devices = {"video": [], "audio": []}
        try:
            v, a = capture.list_devices(self.ffmpeg)
            self.devices = {"video": v, "audio": a}
        except Exception:  # noqa: BLE001
            pass
        values = ["不录音"]
        for d in self.devices["audio"]:
            values.append(d["name"])
        self._audio_cb["values"] = values
        saved = self.settings.get("audio_device", "")
        if saved in values:
            self._audio_var.set(saved)
        else:
            self._audio_var.set(values[0])
            self.settings["audio_device"] = ""

    def _choose_region(self):
        self._mode.set("region")
        RegionOverlay(self)

    def set_region(self, region):
        self.region = region
        self.settings["region"] = region
        self._update_buttons()
        self._save_settings()

    # ---------- 录制控制 ----------
    def _selected_monitor(self):
        idx = self._monitor_cb.current()
        if 0 <= idx < len(self.monitors):
            return self.monitors[idx]
        return self.monitors[0]

    def start_recording(self):
        if self.rec.is_active():
            return
        if self._mode.get() == "region" and not self.region:
            messagebox.showinfo(APP_NAME, "请先点击\"选择区域\"拖拽框选要录制的区域。")
            return
        countdown = self._int(self._countdown_var, 0)
        if countdown > 0:
            self._countdown_left = countdown
            self._status_var.set("倒计时 {} 秒后开始...".format(countdown))
            self._update_buttons()
            self._countdown_id = self.after(1000, self._countdown_tick)
            return
        self._do_start()

    def _countdown_tick(self):
        self._countdown_left -= 1
        if self._countdown_left <= 0:
            self._countdown_id = None
            self._do_start()
        else:
            self._status_var.set("倒计时 {} 秒后开始...".format(self._countdown_left))
            self._countdown_id = self.after(1000, self._countdown_tick)

    def _cancel_countdown(self):
        if self._countdown_id is not None:
            self.after_cancel(self._countdown_id)
            self._countdown_id = None
        self._status_var.set("已取消")

    def _do_start(self):
        if not self.ffmpeg:
            messagebox.showerror(APP_NAME, "未找到 ffmpeg,请先安装或将路径写入 settings.json。")
            return
        monitor = self._selected_monitor()
        if self._mode.get() == "full":
            x, y, w, h = monitor["x"], monitor["y"], monitor["w"], monitor["h"]
        else:
            x, y, w, h = self.region
        params = {
            "x": x, "y": y, "w": w, "h": h,
            "fps": int(self._fps_var.get()),
            "crf": QUALITY_PRESETS[self._quality_var.get()],
            "audio_device": self._audio_var.get() if self._audio_var.get() != "不录音" else None,
        }
        self.settings["audio_device"] = params["audio_device"] or ""
        self.settings["fps"] = params["fps"]
        self.settings["quality"] = self._quality_var.get()
        self.settings["mode"] = self._mode.get()
        self._save_settings()
        self._rec_name = "小张录像_{}.mp4".format(time.strftime("%Y%m%d_%H%M%S"))
        self.rec.start(self.settings["output_dir"], params)
        if self.rec.error:
            messagebox.showerror(APP_NAME, self.rec.error)
            self._update_buttons()
            return
        self._status_var.set("正在录制...")
        self._update_buttons()
        limit = self._int(self._limit_var, 0)
        if limit > 0:
            self._limit_id = self.after(limit * 60000, self._auto_stop)

    def _auto_stop(self):
        self._limit_id = None
        if self.rec.is_active():
            self.stop_recording()

    def toggle_pause(self):
        if self.rec.state == "recording":
            self.rec.pause()
            if self.rec.error:
                messagebox.showerror(APP_NAME, self.rec.error)
        elif self.rec.state == "paused":
            self.rec.resume()
        self._status_var.set("已暂停" if self.rec.state == "paused" else "正在录制...")
        self._update_buttons()

    def stop_recording(self):
        if self._countdown_id is not None:
            self._cancel_countdown()
            self._update_buttons()
            return
        if not self.rec.is_active():
            return
        if self._limit_id is not None:
            self.after_cancel(self._limit_id)
            self._limit_id = None
        self._status_var.set("正在保存...")
        self.update_idletasks()
        out = self.rec.stop(self._rec_name)
        if self.rec.error:
            messagebox.showerror(APP_NAME, self.rec.error)
        if os.path.exists(out):
            self._status_var.set("已保存: " + out)
        else:
            self._status_var.set("停止录制")
        self._load_recordings()
        self._update_buttons()
        self._save_settings()

    # ---------- 状态刷新 ----------
    def _tick(self):
        if self.rec.state == "recording":
            self._status_var.set("正在录制 {}  {} MB".format(
                fmt_time(self.rec.elapsed()), round(self.rec.output_size() / 1048576, 1)))
        elif self.rec.state == "paused":
            self._status_var.set("已暂停 {}  {} MB".format(
                fmt_time(self.rec.elapsed()), round(self.rec.output_size() / 1048576, 1)))
        self._poll_hotkeys()
        self.after(500, self._tick)

    def _update_buttons(self):
        state = self.rec.state
        counting = self._countdown_id is not None
        if state == "idle":
            self._btn_start.config(state="normal")
            self._btn_pause.config(state="disabled", text="暂停")
            self._btn_stop.config(state="normal" if counting else "disabled")
        else:
            self._btn_start.config(state="disabled")
            self._btn_pause.config(state="normal",
                                   text="继续" if state == "paused" else "暂停")
            self._btn_stop.config(state="normal")
        if self._mode.get() == "region":
            self._region_label.config(text=("{}x{}".format(self.region[2], self.region[3])
                                            if self.region else "未选择"))
        else:
            self._region_label.config(text="")

    # ---------- 快捷键 ----------
    def _start_hotkeys(self):
        defs = []
        for name, vk, mods in DEFAULT_HOTKEYS:
            cfg = self.settings.get("hotkey_" + name)
            if isinstance(cfg, dict):
                defs.append((name, cfg.get("vk", vk), cfg.get("mods", mods)))
            else:
                defs.append((name, vk, mods))
        self._hotkeys = hotkeys.HotkeyManager(defs)
        self._hotkeys.start()

    def _poll_hotkeys(self):
        if not self._hotkeys:
            return
        try:
            while True:
                name = self._hotkeys.q.get_nowait()
                if name == "start_stop":
                    if self.rec.is_active():
                        self.stop_recording()
                    else:
                        self.start_recording()
                elif name == "pause_resume":
                    self.toggle_pause()
        except Exception:  # noqa: BLE001
            pass

    # ---------- 录制列表 ----------
    def _load_recordings(self):
        if self._list is None:
            return
        self._list.delete(0, "end")
        self._file_list = []
        out_dir = self.settings["output_dir"]
        if os.path.isdir(out_dir):
            files = [f for f in os.listdir(out_dir) if f.lower().endswith(".mp4")]
            files.sort(key=lambda f: os.path.getmtime(os.path.join(out_dir, f)), reverse=True)
            for f in files:
                self._file_list.append(os.path.join(out_dir, f))
                self._list.insert("end", f)

    def _open_folder(self):
        out_dir = self.settings["output_dir"]
        os.makedirs(out_dir, exist_ok=True)
        os.startfile(out_dir)

    def _open_selected(self):
        sel = self._list.curselection()
        if sel and 0 <= sel[0] < len(self._file_list):
            os.startfile(self._file_list[sel[0]])

    def _choose_output(self):
        d = filedialog.askdirectory(initialdir=self.settings["output_dir"])
        if d:
            self.settings["output_dir"] = d
            self._save_settings()
            self._load_recordings()

    # ---------- 其它 ----------
    @staticmethod
    def _int(var, default):
        try:
            return int(var.get())
        except Exception:  # noqa: BLE001
            return default

    def _on_close(self):
        if self.rec.is_active():
            if not messagebox.askyesno(APP_NAME, "正在录制,确定要停止并退出吗?"):
                return
            self.stop_recording()
        if self._hotkeys:
            self._hotkeys.stop()
        self._save_settings()
        self.destroy()


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
