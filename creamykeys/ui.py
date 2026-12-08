"""Settings window: flat, monochrome, compact.

Tk's canvas draws shapes without anti-aliasing on Windows, so the few
rounded shapes (cards, pills, knobs) are rendered by Pillow at 4x and
downsampled. Text stays native Tk (ClearType). No gradients.
All methods must run on the Tk (main) thread.
"""

import ctypes
import os
import tkinter as tk

from PIL import Image, ImageChops, ImageDraw, ImageTk

# Neutral palette
BG = (17, 17, 19)            # window
SURFACE = (26, 26, 29)       # cards
BORDER = (42, 42, 46)
CONTROL = (46, 46, 51)       # off track, segmented selection
FG = (237, 237, 239)         # primary text + "on" state
FG_DIM = (139, 139, 146)     # secondary text
GOOD = "#3fb950"
WARN = "#d29922"
MUTED = "#6e6e76"
DANGER = "#e5534b"

W, H = 360, 402
FONT = "Segoe UI"
SS = 4  # supersampling factor


def _hex(rgb):
    return "#%02x%02x%02x" % tuple(rgb[:3])


def _rrect(w, h, r, fill, outline=None):
    """Anti-aliased rounded rectangle sprite."""
    W_, H_, R = w * SS, h * SS, r * SS
    img = Image.new("RGBA", (W_, H_), tuple(fill) + (255,) if len(fill) == 3 else fill)
    mask = Image.new("L", (W_, H_), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, W_ - 1, H_ - 1), R, fill=255)
    img.putalpha(ImageChops.multiply(img.getchannel("A"), mask))
    if outline:
        ImageDraw.Draw(img).rounded_rectangle((0, 0, W_ - 1, H_ - 1), R,
                                              outline=tuple(outline) + (255,), width=SS)
    return img.resize((w, h), Image.LANCZOS)


def _circle(d, fill):
    big = Image.new("RGBA", (d * SS, d * SS), (0, 0, 0, 0))
    ImageDraw.Draw(big).ellipse((0, 0, d * SS - 1, d * SS - 1), fill=tuple(fill) + (255,))
    return big.resize((d, d), Image.LANCZOS)


def set_dark_title_bar(root):
    """Dark window frame matching the background (Windows 10 20H1+ / 11)."""
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        on = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old id)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
                break
        color = ctypes.c_int(BG[0] | (BG[1] << 8) | (BG[2] << 16))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color),
                                                   ctypes.sizeof(color))
    except Exception:
        pass


class SettingsWindow:
    def __init__(self, root: tk.Tk, app, icon_path: str = None, version: str = ""):
        self.root = root
        self.app = app
        self.s = root.winfo_fpixels("1i") / 96.0
        self._imgs = []
        sw, sh = self.p(W), self.p(H)

        root.title("CreamyKeys")
        root.resizable(False, False)
        root.configure(bg=_hex(BG))
        if icon_path and os.path.exists(icon_path):
            try:
                root.iconbitmap(default=icon_path)
            except tk.TclError:
                pass
        root.geometry(f"{sw}x{sh}")
        set_dark_title_bar(root)

        self.c = tk.Canvas(root, width=sw, height=sh, highlightthickness=0, bd=0, bg=_hex(BG))
        self.c.pack(fill="both", expand=True)

        self._toggles = {}
        self._hit_areas = []  # (x1, y1, x2, y2, on_press, on_drag, on_release)
        self._active = None
        self._build(version)
        self.refresh()

        c = self.c
        c.bind("<Button-1>", self._press)
        c.bind("<B1-Motion>", self._drag)
        c.bind("<ButtonRelease-1>", self._release)
        c.bind("<Motion>", self._hover)
        root.bind("<Left>", lambda e: self._nudge_volume(-5))
        root.bind("<Right>", lambda e: self._nudge_volume(5))
        root.bind("<MouseWheel>", lambda e: self._nudge_volume(5 if e.delta > 0 else -5))
        root.bind("<Escape>", lambda e: app.hide_window())
        root.bind("m", lambda e: app.set_muted(not app.settings.muted))
        root.bind("t", lambda e: app.test_sound())

    # helpers ---------------------------------------------------------------------
    def p(self, v):
        return int(round(v * self.s))

    def photo(self, img):
        ph = ImageTk.PhotoImage(img)
        self._imgs.append(ph)
        return ph

    def font(self, size, weight="normal"):
        return (FONT, size, weight)

    def text(self, x, y, s, size=10, weight="normal", color=FG, anchor="w"):
        return self.c.create_text(self.p(x), self.p(y), text=s, anchor=anchor,
                                  fill=_hex(color) if isinstance(color, tuple) else color,
                                  font=self.font(size, weight))

    def hit(self, x1, y1, x2, y2, press, drag=None, release=None):
        self._hit_areas.append((self.p(x1), self.p(y1), self.p(x2), self.p(y2),
                                press, drag, release))

    # input (canvas-level hit testing; no invisible overlay items) ----------------
    def _find(self, e):
        for area in self._hit_areas:
            if area[0] <= e.x <= area[2] and area[1] <= e.y <= area[3]:
                return area
        return None

    def _press(self, e):
        self._active = self._find(e)
        if self._active:
            self._active[4](e)

    def _drag(self, e):
        if self._active and self._active[5]:
            self._active[5](e)

    def _release(self, e):
        if self._active and self._active[6]:
            self._active[6](e)
        self._active = None

    def _hover(self, e):
        cur = "hand2" if self._find(e) else ""
        if self.c.cget("cursor") != cur:
            self.c.config(cursor=cur)
        item, normal, hover, (x1, y1, x2, y2) = self._hover_swap
        inside = x1 <= e.x <= x2 and y1 <= e.y <= y2
        if inside != getattr(self, "_btn_hovered", False):
            self._btn_hovered = inside
            self.c.itemconfig(item, image=hover if inside else normal)
        q_inside = self.c.find_withtag("current") == (self._quit_item,)
        self.c.itemconfig(self._quit_item, fill=DANGER if q_inside else _hex(FG_DIM))

    # layout ------------------------------------------------------------------------
    def _build(self, version):
        c, p = self.c, self.p

        # Header
        self.text(20, 30, "CreamyKeys", 14, "bold")
        self._dot_sprites = {col: self.photo(_circle(p(8), tuple(int(col[i:i + 2], 16)
                                                                  for i in (1, 3, 5))))
                             for col in (GOOD, WARN, MUTED, _hex(FG))}
        self._status = self.text(340, 30, "", 9, color=FG_DIM, anchor="e")
        self._dot = c.create_image(0, p(30), image=self._dot_sprites[GOOD])
        self._dot_color = GOOD

        # Volume card
        y0 = 56
        c.create_image(p(16), p(y0), anchor="nw",
                       image=self.photo(_rrect(p(328), p(78), p(10), SURFACE, BORDER)))
        self.text(32, y0 + 24, "Volume", 10)
        self._vol_text = self.text(328, y0 + 24, "", 10, color=FG_DIM, anchor="e")
        self._sx1, self._sx2, self._sy = p(32), p(328), p(y0 + 54)
        self._th = p(4)
        c.create_image(self._sx1, self._sy, anchor="w",
                       image=self.photo(_rrect(self._sx2 - self._sx1, self._th, self._th // 2,
                                               CONTROL)))
        self._fill_full = _rrect(self._sx2 - self._sx1, self._th, self._th // 2, FG)
        self._fill_photo = None
        self._fill = c.create_image(self._sx1, self._sy, anchor="w")
        self._knob = c.create_image(0, self._sy, image=self.photo(_circle(p(14), FG)))
        self.hit(24, y0 + 40, 336, y0 + 70, self._slide, self._slide, self._slide_end)

        # Settings list card
        y1 = 150
        rows = 3
        row_h = 50
        c.create_image(p(16), p(y1), anchor="nw",
                       image=self.photo(_rrect(p(328), p(rows * row_h), p(10), SURFACE, BORDER)))
        for i in range(1, rows):
            y = y1 + i * row_h
            c.create_line(p(32), p(y), p(328), p(y), fill=_hex(BORDER))

        def cy(i):
            return y1 + i * row_h + row_h // 2

        for i, (key, label, setter) in enumerate([
            ("creamy", "Natural variation", self.app.set_creamy),
            ("muted", "Mute", self.app.set_muted),
            ("autostart", "Start with Windows", self.app.set_autostart),
        ]):
            self.text(32, cy(i), label, 10)
            self._toggles[key] = _Toggle(self, 328, cy(i), setter)

        # Footer
        y2 = y1 + rows * row_h + 20
        bw, bh = 104, 32
        btn_n = self.photo(_rrect(p(bw), p(bh), p(8), SURFACE, BORDER))
        btn_h = self.photo(_rrect(p(bw), p(bh), p(8), CONTROL, BORDER))
        b = c.create_image(p(16), p(y2), anchor="nw", image=btn_n)
        self.text(16 + bw / 2, y2 + bh / 2, "Test sound", 9, "bold", anchor="center")
        self.hit(16, y2, 16 + bw, y2 + bh, lambda e: self.app.test_sound())
        self._hover_swap = (b, btn_n, btn_h, (p(16), p(y2), p(16 + bw), p(y2 + bh)))

        q = self.text(344, y2 + bh / 2, "Quit", 9, "bold", color=FG_DIM, anchor="e")
        self.hit(300, y2, 344, y2 + bh, lambda e: self.app.quit())
        self._quit_item = q

        self.text(20, H - 22, "Runs in the tray. Nothing you type is stored or sent.", 8,
                  color=FG_DIM)
        self.text(340, H - 22, f"v{version}" if version else "", 8, color=FG_DIM, anchor="e")

    # volume ------------------------------------------------------------------------
    def _slide(self, e):
        frac = (e.x - self._sx1) / float(self._sx2 - self._sx1)
        vol = int(round(max(0.0, min(1.0, frac)) * 100))
        if vol != self.app.settings.volume:
            self.app.set_volume(vol, save=False)

    def _slide_end(self, e):
        self.app.set_volume(self.app.settings.volume, save=True)
        self.app.test_sound()

    def _nudge_volume(self, delta):
        self.app.set_volume(max(0, min(100, self.app.settings.volume + delta)))

    def _draw_volume(self, vol):
        x = self._sx1 + (self._sx2 - self._sx1) * vol / 100.0
        width = int(round(x - self._sx1))
        if width > 0:
            self._fill_photo = ImageTk.PhotoImage(self._fill_full.crop((0, 0, width, self._th)))
            self.c.itemconfig(self._fill, image=self._fill_photo, state="normal")
        else:
            self.c.itemconfig(self._fill, state="hidden")
        self.c.coords(self._knob, x, self._sy)
        self.c.itemconfig(self._vol_text, text=f"{vol}%")

    # public ----------------------------------------------------------------------------
    def refresh(self):
        st = self.app.settings
        self._draw_volume(st.volume)
        self._toggles["creamy"].set(st.creamy)
        self._toggles["muted"].set(st.muted)
        self._toggles["autostart"].set(self.app.autostart_enabled)
        self.set_status(*self.app.status())

    def set_status(self, text, color):
        if self.c.itemcget(self._status, "text") != text:
            self.c.itemconfig(self._status, text=text)
            x1 = self.c.bbox(self._status)[0]
            self.c.coords(self._dot, x1 - self.p(9), self.p(30))
        if color != self._dot_color:
            self._dot_color = color
            self.c.itemconfig(self._dot, image=self._dot_sprites.get(color,
                                                                     self._dot_sprites[GOOD]))

    def pulse(self):
        """Blink the status dot white when a key sound plays."""
        self.c.itemconfig(self._dot, image=self._dot_sprites[_hex(FG)])
        if getattr(self, "_pulse_job", None):
            self.root.after_cancel(self._pulse_job)
        self._pulse_job = self.root.after(
            80, lambda: self.c.itemconfig(self._dot, image=self._dot_sprites[self._dot_color]))


class _Toggle:
    """Monochrome switch: off = grey track, on = white track with dark knob."""

    def __init__(self, win, right_x, cy, on_change):
        p, c = win.p, win.c
        self.c = c
        w, h = 36, 20
        self.w, self.h = p(w), p(h)
        self.x1 = p(right_x - w)
        self.cy = p(cy)
        self.d = p(h - 6)
        self.off_track = win.photo(_rrect(self.w, self.h, self.h // 2, CONTROL))
        self.on_track = win.photo(_rrect(self.w, self.h, self.h // 2, FG))
        self.off_knob = win.photo(_circle(self.d, FG_DIM))
        self.on_knob = win.photo(_circle(self.d, BG))
        self.track = c.create_image(self.x1, self.cy, anchor="w", image=self.off_track)
        self.knob = c.create_image(0, self.cy, image=self.off_knob)
        self.value = None
        self._pos = 0.0
        self._job = None
        win.hit(right_x - w - 4, cy - h / 2 - 4, right_x + 4, cy + h / 2 + 4,
                lambda e: on_change(not self.value))

    def _place(self, pos):
        x = self.x1 + self.h / 2 + (self.w - self.h) * pos
        self.c.coords(self.knob, x, self.cy)

    def set(self, value):
        value = bool(value)
        self.c.itemconfig(self.track, image=self.on_track if value else self.off_track)
        self.c.itemconfig(self.knob, image=self.on_knob if value else self.off_knob)
        if self.value is None:
            self.value, self._pos = value, 1.0 if value else 0.0
            self._place(self._pos)
            return
        if value != self.value:
            self.value = value
            self._animate(1.0 if value else 0.0)

    def _animate(self, target, step=0):
        if self._job:
            self.c.after_cancel(self._job)
            self._job = None
        self._pos += (target - self._pos) * 0.5
        if abs(target - self._pos) < 0.02 or step > 12:
            self._pos = target
            self._place(target)
            return
        self._place(self._pos)
        self._job = self.c.after(12, self._animate, target, step + 1)
