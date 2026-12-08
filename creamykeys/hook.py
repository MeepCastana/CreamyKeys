"""Minimal Windows low-level keyboard hook (WH_KEYBOARD_LL) via ctypes.

Why not the ``keyboard`` package: Windows silently removes a low-level hook
whose callback is too slow (LowLevelHooksTimeout). The old code decoded an
MP3 from disk inside the callback, so after a while the hook got dropped and
the app went quiet while still sitting in the tray.

Here the callback only reads two integers and hands them to ``on_event``
(which must be fast, e.g. ``queue.put_nowait``). The hook is also
re-installed periodically as insurance against silent removal.

Nothing is stored or sent anywhere: only the virtual-key code and up/down
state are passed on, and only to decide which sound to play.
"""

import ctypes
import threading
from ctypes import wintypes

WH_KEYBOARD_LL = 13
HC_ACTION = 0
WM_KEYDOWN, WM_KEYUP = 0x0100, 0x0101
WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0104, 0x0105
WM_TIMER = 0x0113
WM_QUIT = 0x0012

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# Explicit signatures: without them ctypes truncates 64-bit handles/LPARAMs.
_user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
_user32.SetWindowsHookExW.restype = wintypes.HHOOK
_user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
_user32.CallNextHookEx.restype = LRESULT
_user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
_user32.UnhookWindowsHookEx.restype = wintypes.BOOL
_user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
_user32.GetMessageW.restype = ctypes.c_int
_user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
_user32.SetTimer.restype = ctypes.c_size_t
_user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
_user32.KillTimer.restype = wintypes.BOOL
_user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_user32.PostThreadMessageW.restype = wintypes.BOOL
_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE
_kernel32.GetCurrentThreadId.restype = wintypes.DWORD

_DOWN = (WM_KEYDOWN, WM_SYSKEYDOWN)
_UP = (WM_KEYUP, WM_SYSKEYUP)


class KeyboardHook:
    def __init__(self, on_event, reinstall_seconds: float = 30.0):
        """``on_event(is_down: bool, vk: int)`` runs on the hook thread and
        must return quickly."""
        self._on_event = on_event
        self._reinstall_ms = int(reinstall_seconds * 1000)
        # Keep a reference: if the ctypes callback is garbage-collected while
        # installed, the process crashes.
        self._proc = HOOKPROC(self._callback)
        self._hook = None
        self._tid = None
        self._thread = None
        self._ready = threading.Event()
        self._error = None
        self.reinstalls = 0

    def _callback(self, n_code, w_param, l_param):
        if n_code == HC_ACTION:
            try:
                if w_param in _DOWN:
                    self._on_event(True, KBDLLHOOKSTRUCT.from_address(l_param).vkCode)
                elif w_param in _UP:
                    self._on_event(False, KBDLLHOOKSTRUCT.from_address(l_param).vkCode)
            except Exception:
                pass  # never let an exception delay or break the hook chain
        return _user32.CallNextHookEx(None, n_code, w_param, l_param)

    def _install(self):
        hmod = _kernel32.GetModuleHandleW(None)
        new = _user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, hmod, 0)
        if not new:
            raise ctypes.WinError(ctypes.get_last_error())
        old, self._hook = self._hook, new
        if old:
            # Install-then-remove so there is no window with no hook at all.
            _user32.UnhookWindowsHookEx(old)

    def _run(self):
        self._tid = _kernel32.GetCurrentThreadId()
        try:
            self._install()
        except OSError as e:
            self._error = e
            self._ready.set()
            return
        timer = _user32.SetTimer(None, 0, self._reinstall_ms, None)
        self._ready.set()
        msg = wintypes.MSG()
        while _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_TIMER:
                try:
                    self._install()
                    self.reinstalls += 1
                except OSError:
                    pass
        if timer:
            _user32.KillTimer(None, timer)
        if self._hook:
            _user32.UnhookWindowsHookEx(self._hook)
            self._hook = None

    def start(self):
        self._thread = threading.Thread(target=self._run, name="keyboard-hook", daemon=True)
        self._thread.start()
        self._ready.wait(5)
        if self._error:
            raise self._error

    def stop(self):
        if self._tid:
            _user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        if self._thread:
            self._thread.join(timeout=2)
