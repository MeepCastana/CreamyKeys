"""Wires the keyboard hook, audio engine, tray icon and settings window.

Threads:
  main          Tk mainloop; the ONLY thread that touches Tk.
  keyboard-hook Win32 message loop; callback does dict ops + queue put only.
  audio         pygame mixer: decode once, play, self-heal on device errors.
  tray          pystray; menu actions are posted to the main thread.
"""

import os
import queue
import sys
import time
import tkinter as tk

from . import __version__, keystate, winutil
from .audio import AudioEngine
from .hook import KeyboardHook
from .settings import Settings, default_path

POLL_MS = 40


def resource_dir() -> str:
    if hasattr(sys, "_MEIPASS"):
        return sys._MEIPASS
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class App:
    def __init__(self, start_hidden: bool):
        self.settings_path = default_path()
        self.settings = Settings.load(self.settings_path)
        self.autostart_enabled = winutil.get_start_with_windows()
        self._ui_queue = queue.Queue()
        self._save_job = None
        self._pulse_pending = False
        self._visible = False

        res = resource_dir()
        self.icon_path = os.path.join(res, "ico.ico")

        # Audio + keyboard first: they are what the user actually needs.
        self.audio = AudioEngine(os.path.join(res, "sounds"), lambda: self.settings)
        self.audio.on_play = self._on_play
        self.audio.start()
        self.keys = keystate.KeyState()
        self.hook = KeyboardHook(self._on_key)
        self.hook.start()

        # UI
        self.root = tk.Tk()
        self.root.withdraw()
        from .ui import SettingsWindow
        self.window = SettingsWindow(self.root, self, self.icon_path, __version__)
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)

        self._start_tray()
        winutil.listen_for_show_requests(lambda: self._post("show"))

        if self.settings.first_run or not start_hidden:
            self.settings.first_run = False
            self._schedule_save()
            self.show_window()
        self.root.after(POLL_MS, self._poll)

    # keyboard hook thread ------------------------------------------------------
    def _on_key(self, is_down: bool, vk: int):
        if is_down:
            if self.keys.down(vk, time.monotonic()):
                self.audio.press(keystate.classify(vk))
        else:
            self.keys.up(vk)

    # audio thread ------------------------------------------------------------------
    def _on_play(self, _kind):
        if self._visible and not self._pulse_pending:
            self._pulse_pending = True
            self._ui_queue.put("pulse")

    # tray --------------------------------------------------------------------------
    def _start_tray(self):
        import threading
        import pystray
        from PIL import Image

        try:
            image = Image.open(self.icon_path)
        except OSError:
            image = Image.new("RGB", (64, 64), (179, 48, 225))
        item = pystray.MenuItem
        menu = pystray.Menu(
            item("Open CreamyKeys", lambda: self._post("show"), default=True),
            item("Natural variation", lambda: self._post("toggle_creamy"),
                 checked=lambda _i: self.settings.creamy),
            item("Mute", lambda: self._post("toggle_mute"),
                 checked=lambda _i: self.settings.muted),
            pystray.Menu.SEPARATOR,
            item("Quit", lambda: self._post("quit")),
        )
        self.tray = pystray.Icon("CreamyKeys", image, self._tray_title(), menu)
        threading.Thread(target=self.tray.run, name="tray", daemon=True).start()

    def _tray_title(self) -> str:
        if self.settings.muted:
            return "CreamyKeys - muted"
        return f"CreamyKeys - volume {self.settings.volume}%"

    def _post(self, action: str):
        self._ui_queue.put(action)

    # main thread ---------------------------------------------------------------------
    def _poll(self):
        try:
            while True:
                action = self._ui_queue.get_nowait()
                if action == "pulse":
                    self._pulse_pending = False
                    if self._visible:
                        self.window.pulse()
                elif action == "show":
                    self.show_window()
                elif action == "toggle_mute":
                    self.set_muted(not self.settings.muted)
                elif action == "toggle_creamy":
                    self.set_creamy(not self.settings.creamy)
                elif action == "quit":
                    self.quit()
                    return
        except queue.Empty:
            pass
        # Status can change on its own (audio device lost / recovered).
        if self._visible:
            self.window.set_status(*self.status())
        self.root.after(POLL_MS, self._poll)

    def status(self):
        from .ui import GOOD, MUTED, WARN
        if self.settings.muted:
            return "Muted", MUTED
        if self.audio.last_error and not self.audio.ready.is_set():
            return "No audio device", WARN
        if self.audio.last_error:
            return "Reconnecting audio", WARN
        if not self.audio.ready.is_set():
            return "Starting", WARN
        return "Active", GOOD

    def _settings_changed(self, save=True):
        self.window.refresh()
        try:
            self.tray.title = self._tray_title()
            self.tray.update_menu()
        except Exception:
            pass
        if save:
            self._schedule_save()

    def _schedule_save(self):
        if self._save_job:
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(400, self._save_now)

    def _save_now(self):
        self._save_job = None
        try:
            self.settings.save(self.settings_path)
        except OSError:
            pass

    # actions used by the UI -------------------------------------------------------------
    def set_volume(self, value: int, save: bool = True):
        self.settings.volume = int(value)
        if value > 0 and self.settings.muted:
            self.settings.muted = False
        self._settings_changed(save)

    def set_muted(self, muted: bool):
        self.settings.muted = bool(muted)
        self._settings_changed()

    def set_creamy(self, creamy: bool):
        self.settings.creamy = bool(creamy)
        self._settings_changed()
        self.test_sound()

    def set_autostart(self, enabled: bool):
        try:
            winutil.set_start_with_windows(enabled)
        except OSError:
            pass
        self.autostart_enabled = winutil.get_start_with_windows()
        self._settings_changed(save=False)

    def test_sound(self):
        self.audio.press(keystate.KEY)

    def show_window(self):
        self._visible = True
        self.window.refresh()
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(200, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def hide_window(self):
        self._visible = False
        self.root.withdraw()
        if not self.settings.tray_hint_shown:
            self.settings.tray_hint_shown = True
            self._schedule_save()
            try:
                self.tray.notify("Still running in the tray. Right-click the icon for options.",
                                 "CreamyKeys")
            except Exception:
                pass

    def quit(self):
        if self._save_job:
            self.root.after_cancel(self._save_job)
        self._save_now()
        self.hook.stop()
        self.audio.stop()
        try:
            self.tray.stop()
        except Exception:
            pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not winutil.acquire_single_instance():
        return 0  # the running instance shows its window instead
    winutil.enable_dpi_awareness()
    App(start_hidden="--tray" in argv).run()
    return 0
