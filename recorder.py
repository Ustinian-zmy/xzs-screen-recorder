"""ffmpeg 录制管线:开始 / 停止 / 暂停(切段) / 合并。"""
import os
import shutil
import subprocess
import time

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def build_cmd(ffmpeg_path, params, out_path):
    """构建 ffmpeg 命令(list 参数,不经 shell)。

    params: {x, y, w, h, fps, crf, audio_device(str|None)}
    """
    cmd = [ffmpeg_path, "-y",
           "-f", "gdigrab",
           "-framerate", str(params["fps"]),
           "-offset_x", str(params["x"]),
           "-offset_y", str(params["y"]),
           "-video_size", "{}x{}".format(params["w"], params["h"]),
           "-i", "desktop"]
    if params.get("audio_device"):
        cmd += ["-f", "dshow", "-audio_buffer_size", "50",
                "-i", "audio=" + params["audio_device"]]
    cmd += ["-c:v", "libx264", "-preset", "veryfast",
            "-crf", str(params["crf"]), "-pix_fmt", "yuv420p"]
    if params.get("audio_device"):
        cmd += ["-c:a", "aac", "-b:a", "128k"]
    else:
        cmd += ["-an"]
    cmd += ["-movflags", "+faststart", out_path]
    return cmd


class Recorder:
    def __init__(self, ffmpeg_path):
        self.ffmpeg_path = ffmpeg_path
        self.proc = None
        self.log_fh = None
        self.segment_dir = None
        self.output_dir = None
        self.params = None
        self.segments = []          # 已完成的段文件路径
        self.cur_index = 0
        self.cur_start = None       # 当前段开始时刻
        self.state = "idle"         # idle / recording / paused
        self._total = 0.0           # 已结束段的累计时长(秒)
        self.error = None

    # ---------- 生命周期 ----------
    def start(self, output_dir, params):
        self.output_dir = output_dir
        self.params = dict(params)
        self.segments = []
        self.cur_index = 0
        self._total = 0.0
        self.error = None
        os.makedirs(output_dir, exist_ok=True)
        self.segment_dir = os.path.join(
            output_dir, ".seg_" + time.strftime("%Y%m%d_%H%M%S"))
        os.makedirs(self.segment_dir, exist_ok=True)
        self._begin_segment()

    def _begin_segment(self):
        path = os.path.join(self.segment_dir, "seg{}.mp4".format(self.cur_index))
        log_path = os.path.join(self.segment_dir, "seg{}.log".format(self.cur_index))
        cmd = build_cmd(self.ffmpeg_path, self.params, path)
        self.log_fh = open(log_path, "w", encoding="utf-8", errors="replace")
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                         stdout=subprocess.DEVNULL,
                                         stderr=self.log_fh,
                                         creationflags=NO_WINDOW)
        except Exception as e:  # noqa: BLE001
            self.error = "无法启动 ffmpeg:{}".format(e)
            self.log_fh.close()
            self.proc = None
            self.state = "idle"
            return
        self.cur_start = time.time()
        self.state = "recording"

    def _end_segment(self):
        """结束当前段,若失败则报错。"""
        if self.proc is not None:
            if self.proc.poll() is None:
                try:
                    self.proc.stdin.write(b"q")
                    self.proc.stdin.flush()
                    self.proc.wait(timeout=10)
                except Exception:  # noqa: BLE001
                    self.proc.kill()
            ret = self.proc.poll()
            if ret not in (0, None):
                self.error = "录制出错,ffmpeg 退出码 {}".format(ret)
            self.proc = None
        if self.log_fh is not None:
            self.log_fh.close()
            self.log_fh = None
        if self.cur_start is not None:
            self._total += time.time() - self.cur_start
            self.cur_start = None
        path = os.path.join(self.segment_dir, "seg{}.mp4".format(self.cur_index))
        if os.path.exists(path) and os.path.getsize(path) > 0:
            self.segments.append(path)
        elif self.error is None:
            self.error = "录制输出为空,可能采集失败"

    # ---------- 控制 ----------
    def pause(self):
        if self.state != "recording":
            return
        self._end_segment()
        if self.error is None:
            self.state = "paused"

    def resume(self):
        if self.state != "paused":
            return
        self.cur_index += 1
        self._begin_segment()

    def stop(self, final_name):
        """结束录制并合并为最终文件,返回最终路径。"""
        if self.state in ("recording", "paused"):
            self._end_segment()
        out_path = os.path.join(self.output_dir, final_name)
        if not self.segments:
            self.state = "idle"
            self._cleanup()
            return out_path
        if len(self.segments) == 1:
            os.replace(self.segments[0], out_path)
        else:
            self._concat(out_path)
        self.state = "idle"
        self._cleanup()
        return out_path

    def _concat(self, out_path):
        """合并多段;优先 -c copy,失败则重编码合并。"""
        list_file = os.path.join(self.segment_dir, "list.txt")
        with open(list_file, "w", encoding="utf-8") as f:
            for s in self.segments:
                f.write("file '{}'\n".format(os.path.basename(s)))
        cmd = [self.ffmpeg_path, "-y", "-f", "concat", "-safe", "0",
               "-i", list_file, "-c", "copy", out_path]
        if self._run(cmd):
            return
        n = len(self.segments)
        has_audio = bool(self.params.get("audio_device"))
        if has_audio:
            flt = "[0:v:0][0:a:0]concat=n={}:v=1:a=1[v][a]".format(n)
            map_args = ["-map", "[v]", "-map", "[a]",
                        "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", str(self.params["crf"]), "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "128k"]
        else:
            flt = "[0:v:0]concat=n={}:v=1:a=0[v]".format(n)
            map_args = ["-map", "[v]", "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", str(self.params["crf"]), "-pix_fmt", "yuv420p"]
        cmd = [self.ffmpeg_path, "-y", "-f", "concat", "-safe", "0",
               "-i", list_file, "-filter_complex", flt] + map_args + [out_path]
        if not self._run(cmd):
            self.error = "合并失败:请检查各段是否损坏"

    def _run(self, cmd):
        try:
            return subprocess.run(cmd, capture_output=True,
                                  creationflags=NO_WINDOW).returncode == 0
        except Exception:  # noqa: BLE001
            return False

    def _cleanup(self):
        if self.segment_dir and os.path.isdir(self.segment_dir):
            shutil.rmtree(self.segment_dir, ignore_errors=True)

    def elapsed(self):
        """已录制总时长(秒)。"""
        total = self._total
        if self.state == "recording" and self.cur_start is not None:
            total += time.time() - self.cur_start
        return total

    def output_size(self):
        """当前已写出的段文件总大小(字节)。"""
        total = 0
        if self.segment_dir and os.path.isdir(self.segment_dir):
            for f in os.listdir(self.segment_dir):
                if f.endswith(".mp4"):
                    total += os.path.getsize(os.path.join(self.segment_dir, f))
        return total

    def is_active(self):
        return self.state in ("recording", "paused")
