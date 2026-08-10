"""全局快捷键:ctypes RegisterHotKey + 隐藏窗口 + 队列。

用法:
    hm = HotkeyManager([("start_stop", VK_F8, MOD_CONTROL), ...])
    hm.start()
    # 主线程轮询: hm.q.get_nowait() -> 名称
"""
import ctypes
import ctypes.wintypes as w
import queue
import threading

MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

VK_F8 = 0x77
VK_F9 = 0x78

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", w.HWND), ("message", w.UINT), ("wParam", w.WPARAM),
                ("lParam", w.LPARAM), ("time", w.DWORD), ("pt", w.POINT)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", w.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", w.HINSTANCE),
        ("hIcon", w.HICON),
        ("hCursor", w.HICON),
        ("hbrBackground", w.HBRUSH),
        ("lpszMenuName", w.LPCWSTR),
        ("lpszClassName", w.LPCWSTR),
    ]


def _setup_windows_api():
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.RegisterClassW.restype = w.ATOM
    user32.CreateWindowExW.argtypes = [
        w.UINT, w.LPCWSTR, w.LPCWSTR, w.UINT,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    user32.CreateWindowExW.restype = w.HWND
    user32.RegisterHotKey.argtypes = [w.HWND, ctypes.c_int, w.UINT, w.UINT]
    user32.RegisterHotKey.restype = w.BOOL
    user32.UnregisterHotKey.argtypes = [w.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = w.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), w.HWND, w.UINT, w.UINT]
    user32.GetMessageW.restype = w.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
    user32.DispatchMessageW.restype = LRESULT
    user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    user32.PostMessageW.restype = w.BOOL
    user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.DestroyWindow.argtypes = [w.HWND]
    kernel32.GetModuleHandleW.argtypes = [w.LPCWSTR]
    kernel32.GetModuleHandleW.restype = w.HMODULE


class HotkeyManager:
    def __init__(self, hotkeys):
        """hotkeys: [(name, vk, modifiers), ...]"""
        self.hotkeys = list(hotkeys)
        self.q = queue.Queue()
        self._thread = None
        self._running = False
        self._hwnd = None
        self._wc = None
        self._wndproc = None
        self._user32 = ctypes.windll.user32

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        if not self._running:
            return
        self._running = False
        if self._hwnd:
            self._user32.PostMessageW(self._hwnd, WM_QUIT, 0, 0)
            self._thread.join(timeout=2)

    def _run(self):
        user32 = self._user32
        kernel32 = ctypes.windll.kernel32

        def wndproc(hwnd, msg, wp, lp):
            if msg == WM_HOTKEY:
                idx = wp - 1
                if 0 <= idx < len(self.hotkeys):
                    self.q.put(self.hotkeys[idx][0])
            return user32.DefWindowProcW(hwnd, msg, wp, lp)

        self._wndproc = WNDPROC(wndproc)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = kernel32.GetModuleHandleW(None)
        wc.lpszClassName = "XZS_HOTKEY_WND"
        self._wc = wc
        if not user32.RegisterClassW(ctypes.byref(wc)):
            return
        self._hwnd = user32.CreateWindowExW(
            0, wc.lpszClassName, "xzs", 0, 0, 0, 0, 0,
            None, None, wc.hInstance, None)
        for idx, (name, vk, mods) in enumerate(self.hotkeys):
            user32.RegisterHotKey(self._hwnd, idx + 1, mods, vk)
        msg = MSG()
        while self._running:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret == 0 or ret == -1:
                break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        if self._hwnd:
            for idx in range(len(self.hotkeys)):
                user32.UnregisterHotKey(self._hwnd, idx + 1)
            user32.DestroyWindow(self._hwnd)
            self._hwnd = None


_setup_windows_api()
