"""Small Windows helpers: single instance, 'start with Windows', DPI."""

import ctypes
import os
import sys
import threading
from ctypes import wintypes

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateEventW.restype = wintypes.HANDLE
_kernel32.SetEvent.argtypes = [wintypes.HANDLE]
_kernel32.SetEvent.restype = wintypes.BOOL
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD

ERROR_ALREADY_EXISTS = 183
WAIT_OBJECT_0 = 0

_MUTEX_NAME = "Local\\CreamyKeys.SingleInstance"
_SHOW_EVENT_NAME = "Local\\CreamyKeys.ShowWindow"

_handles = []  # keep kernel handles alive for the life of the process


def acquire_single_instance() -> bool:
    """True if we are the first instance. A second instance asks the first
    one to show its window instead (two instances meant doubled clicks)."""
    mutex = _kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    already = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
    _handles.append(mutex)
    if already:
        event = _kernel32.CreateEventW(None, False, False, _SHOW_EVENT_NAME)
        if event:
            _kernel32.SetEvent(event)
        return False
    return True


def listen_for_show_requests(callback):
    """Run ``callback()`` (on a background thread) whenever another launch
    of the app asks us to show the window."""
    event = _kernel32.CreateEventW(None, False, False, _SHOW_EVENT_NAME)
    if not event:
        return
    _handles.append(event)

    def loop():
        while True:
            if _kernel32.WaitForSingleObject(event, 0xFFFFFFFF) == WAIT_OBJECT_0:
                callback()

    threading.Thread(target=loop, name="show-listener", daemon=True).start()


def enable_dpi_awareness():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # system DPI aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


# --- start with Windows -----------------------------------------------------

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE = "CreamyKeys"


def launch_command() -> str:
    """Command stored in the Run key. ``--tray`` starts hidden in the tray."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --tray'
    # Running from source: use pythonw so no console window appears.
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    script = os.path.abspath(sys.argv[0])
    return f'"{exe}" "{script}" --tray'


def get_start_with_windows() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, _RUN_VALUE)
            return bool(value)
    except OSError:
        return False


def set_start_with_windows(enabled: bool) -> None:
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, _RUN_VALUE, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(key, _RUN_VALUE)
            except FileNotFoundError:
                pass
