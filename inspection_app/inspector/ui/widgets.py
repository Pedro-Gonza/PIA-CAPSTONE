"""HMI widgets in the ERI corporate style, drawn with plain Tk (light on CPU, no GPU needed)."""

import math
import sys
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageTk

from . import brand
from ..i18n import tr
from .brand import (ACCENT, ACCENT_LT, BG, BORDER, DIM, ERR, MUTED, OFF, OK, PANEL, PANEL2, TEXT, WARN,
                    mix)

STATE_COL = {"ok": OK, "warn": WARN, "error": ERR, "off": OFF, "busy": ACCENT_LT, "info": ACCENT_LT}
F = {}


def init_fonts(root, compact=False):
    fams = set(tkfont.families(root))
    title = next((f for f in ("Bebas Neue", "Bebas Neue Regular", "Bahnschrift SemiCondensed", "DejaVu Sans Condensed")
                  if f in fams), "TkDefaultFont")
    text = next((f for f in ("Tahoma", "Segoe UI", "Verdana", "DejaVu Sans") if f in fams), "TkDefaultFont")
    mono = next((f for f in ("Consolas", "Cascadia Mono", "DejaVu Sans Mono", "Courier New") if f in fams), "TkFixedFont")
    F.update({
        "title_family": title, "text_family": text, "mono_family": mono,
        "brand_ok": title.startswith("Bebas"),
        # Tahoma - text
        "tiny": (text, 8), "small": (text, 9), "body": (text, 10), "bodyb": (text, 10, "bold"), "lead": (text, 11, "bold"),
        # Bebas Neue - titles, numbers, buttons
        "h4": (title, 13), "h3": (title, 16), "h2": (title, 22), "h1": (title, 30), "huge": (title, 46),
        "led": (title, 16), "kpi": (title, 26), "btn": (title, 17), "bigbtn": (title, 24), "badge": (title, 14),
        "mono": (mono, 9), "compact": compact,
    })
    if compact:                                     # short screens (<= 900 px tall)
        F.update({"huge": (title, 34), "kpi": (title, 20), "bigbtn": (title, 21), "h1": (title, 26)})


# ------------------------------------------------------------------ vector glyphs (fonts don't carry symbols)
_glyphs = {}


def glyph(name, size=20, color=brand.WHITE):
    key = (name, size, color)
    if key in _glyphs:
        return _glyphs[key]
    s = size * 4                                        # supersample, then downscale = smooth edges
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5)) + (255,)
    w = max(4, s // 9)
    if name == "play":
        d.polygon([(s * .22, s * .12), (s * .22, s * .88), (s * .88, s * .5)], fill=c)
    elif name == "stop":
        d.rounded_rectangle([s * .16, s * .16, s * .84, s * .84], s // 10, fill=c)
    elif name == "home":
        d.polygon([(s * .5, s * .1), (s * .92, s * .5), (s * .78, s * .5), (s * .78, s * .9), (s * .22, s * .9),
                   (s * .22, s * .5), (s * .08, s * .5)], fill=c)
        d.rectangle([s * .42, s * .62, s * .58, s * .9], fill=(0, 0, 0, 0))
    elif name == "check":
        d.line([(s * .14, s * .52), (s * .4, s * .78), (s * .88, s * .22)], fill=c, width=w * 2, joint="curve")
    elif name == "cross":
        d.line([(s * .18, s * .18), (s * .82, s * .82)], fill=c, width=w * 2)
        d.line([(s * .82, s * .18), (s * .18, s * .82)], fill=c, width=w * 2)
    elif name == "warn":
        d.polygon([(s * .5, s * .08), (s * .95, s * .9), (s * .05, s * .9)], fill=c)
        d.rectangle([s * .45, s * .35, s * .55, s * .65], fill=(0, 0, 0, 0))
        d.ellipse([s * .44, s * .72, s * .56, s * .84], fill=(0, 0, 0, 0))
    elif name in ("rot_ccw", "rot_cw"):
        R, cx = s * .34, s * .5
        d.arc([cx - R, cx - R, cx + R, cx + R], 30, 320, fill=c, width=w * 2)
        a = math.radians(320)
        px, py = cx + R * math.cos(a), cx + R * math.sin(a)
        tx, ty = -math.sin(a), math.cos(a)                 # clockwise tangent
        nx, ny = math.cos(a), math.sin(a)
        d.polygon([(px + tx * s * .2, py + ty * s * .2), (px + nx * s * .16, py + ny * s * .16),
                   (px - nx * s * .16, py - ny * s * .16)], fill=c)
        if name == "rot_ccw":
            from PIL import ImageOps
            im = ImageOps.mirror(im)
    elif name == "camera":
        d.rounded_rectangle([s * .08, s * .28, s * .92, s * .86], s // 10, fill=c)
        d.rectangle([s * .32, s * .16, s * .62, s * .3], fill=c)
        d.ellipse([s * .32, s * .38, s * .68, s * .74], fill=(0, 0, 0, 0))
        d.ellipse([s * .41, s * .47, s * .59, s * .65], fill=c)
    elif name == "box":
        d.rectangle([s * .15, s * .3, s * .85, s * .88], outline=c, width=w)
        d.line([(s * .15, s * .3), (s * .5, s * .12), (s * .85, s * .3)], fill=c, width=w)
    elif name == "globe":
        d.ellipse([s * .1, s * .1, s * .9, s * .9], outline=c, width=w)
        d.ellipse([s * .32, s * .1, s * .68, s * .9], outline=c, width=w)
        d.line([(s * .1, s * .5), (s * .9, s * .5)], fill=c, width=w)
    elif name == "tag":                                  # dashed detection box with a label tab
        d.rectangle([s * .12, s * .34, s * .88, s * .9], outline=c, width=w)
        d.rectangle([s * .12, s * .12, s * .62, s * .34], fill=c)
    im = im.resize((size, size), Image.LANCZOS)
    _glyphs[key] = ImageTk.PhotoImage(im)
    return _glyphs[key]


_imgs = {}


def brand_photo(name, height=None, width=None, tint=None):
    key = (name, height, width, tint)
    if key not in _imgs:
        im = brand.image(name, height=height, width=width, tint=tint)
        _imgs[key] = ImageTk.PhotoImage(im) if im is not None else None
    return _imgs[key]


def bgr_to_photo(img, w, h, keep_aspect=True, bg=PANEL2):
    w, h = max(1, int(w)), max(1, int(h))
    ih, iw = img.shape[:2]
    s = min(w / iw, h / ih) if keep_aspect else 1
    nw, nh = max(1, int(iw * s)), max(1, int(ih * s))
    small = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
    canvas = np.empty((h, w, 3), np.uint8)
    canvas[:] = [int(bg[i:i + 2], 16) for i in (5, 3, 1)]
    y0, x0 = (h - nh) // 2, (w - nw) // 2
    canvas[y0:y0 + nh, x0:x0 + nw] = small
    return ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)))


# ------------------------------------------------------------------ containers
class Panel(tk.Frame):
    """Panel with a Bebas title and the short Ukraine-Blue underline used in the brand manual."""

    def __init__(self, master, title=None, right=None, icon=None, **kw):
        super().__init__(master, bg=PANEL, highlightthickness=1, highlightbackground=BORDER, **kw)
        if title:
            head = tk.Frame(self, bg=PANEL)
            head.pack(fill="x", padx=14, pady=(10, 0))
            self.head = head
            if icon:
                ph = brand_photo(icon, height=18)
                if ph:
                    tk.Label(head, image=ph, bg=PANEL).pack(side="left", padx=(0, 8))
            tk.Label(head, text=title.upper(), bg=PANEL, fg=TEXT, font=F["h3"]).pack(side="left")
            self.head_right = tk.Label(head, text=right or "", bg=PANEL, fg=MUTED, font=F["small"])
            self.head_right.pack(side="right")
            ul = tk.Frame(self, bg=PANEL)
            ul.pack(fill="x", padx=14)
            tk.Frame(ul, bg=ACCENT, width=26, height=3).pack(side="left", pady=(2, 0))
        self.body = tk.Frame(self, bg=PANEL)
        self.body.pack(fill="both", expand=True, padx=14, pady=(6, 12))


class ScrollFrame(tk.Frame):
    def __init__(self, master, **kw):
        super().__init__(master, bg=BG, **kw)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0)
        self.sb = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview, bg=PANEL, troughcolor=BG, relief="flat")
        self.inner = tk.Frame(self.canvas, bg=BG)
        self._win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner.bind("<Configure>", self._update)
        self.canvas.bind("<Configure>", self._update)
        self.bind_all("<MouseWheel>", self._wheel, add="+")
        self.bind_all("<Button-4>", lambda e: self._wheel(e, -1), add="+")
        self.bind_all("<Button-5>", lambda e: self._wheel(e, 1), add="+")

    def _update(self, e=None):
        self.canvas.itemconfigure(self._win, width=self.canvas.winfo_width())
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        need = self.inner.winfo_reqheight() > self.canvas.winfo_height()
        if need and not self.sb.winfo_ismapped():
            self.sb.pack(side="right", fill="y")
        elif not need and self.sb.winfo_ismapped():
            self.sb.pack_forget()
            self.canvas.yview_moveto(0)

    def _wheel(self, e, direction=None):
        if not self.sb.winfo_ismapped() or not self.winfo_viewable():
            return
        x, y = self.winfo_pointerxy()
        w = self.winfo_containing(x, y)
        while w is not None and w is not self:
            w = w.master
        if w is self:
            d = direction if direction is not None else (-1 if e.delta > 0 else 1)
            self.canvas.yview_scroll(d * 3, "units")


# ------------------------------------------------------------------ controls
class HButton(tk.Label):
    """Flat button, identical on every OS, visibly disabled, optional vector icon."""

    def __init__(self, master, text, command=None, color=PANEL2, fg=TEXT, font=None, padx=14, pady=8,
                 icon=None, icon_size=None, **kw):
        super().__init__(master, text=text, bg=color, fg=fg, font=font or F["btn"], padx=padx, pady=pady,
                         cursor="hand2", compound="left", **kw)
        self.color, self.fgc, self.command, self.enabled = color, fg, command, True
        self.icon_name, self.icon_size = icon, icon_size or 18
        self._set_icon()
        self.bind("<Enter>", lambda e: self.enabled and self.configure(bg=mix(self.color, "#ffffff", 0.12)))
        self.bind("<Leave>", lambda e: self._paint())
        self.bind("<ButtonRelease-1>", self._click)

    def _set_icon(self):
        if self.icon_name:
            col = self.fgc if self.enabled else DIM
            self.configure(image=glyph(self.icon_name, self.icon_size, col))
            if self.cget("text"):
                self.configure(compound="left")

    def _paint(self):
        if self.enabled:
            self.configure(bg=self.color, fg=self.fgc, cursor="hand2")
        else:
            self.configure(bg=mix(self.color, PANEL, 0.72), fg=DIM, cursor="arrow")
        self._set_icon()

    def set_enabled(self, on):
        on = bool(on)
        if on != self.enabled:
            self.enabled = on
            self._paint()

    def set_text(self, text):
        self.configure(text=text)

    def set_color(self, color, fg=None):
        self.color = color
        if fg:
            self.fgc = fg
        self._paint()

    def set_icon(self, name):
        self.icon_name = name
        self._set_icon()

    def _click(self, e):
        if not self.enabled or not self.command:
            return
        if 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            self.command()


class Led(tk.Frame):
    def __init__(self, master, title, bg=PANEL, **kw):
        super().__init__(master, bg=bg, **kw)
        self.bgc = bg
        self.c = tk.Canvas(self, width=18, height=18, bg=bg, highlightthickness=0)
        self.c.grid(row=0, column=0, rowspan=2, padx=(6, 5), pady=6)
        self.glow = self.c.create_oval(1, 1, 17, 17, outline="", fill=bg)
        self.dot = self.c.create_oval(4, 4, 14, 14, outline="", fill=OFF)
        tk.Label(self, text=title.upper(), bg=bg, fg=MUTED, font=F["tiny"]).grid(row=0, column=1, sticky="sw", padx=(0, 4))
        self.val = tk.Label(self, text="-", bg=bg, fg=TEXT, font=F["led"])
        self.val.grid(row=1, column=1, sticky="nw", padx=(0, 4))
        self.state, self.blink = "off", False

    def set(self, state, value, blink=False):
        if (state, value, blink) == (self.state, getattr(self, "_value", None), self.blink):
            return
        self.state, self.blink, self._value = state, blink, value
        self.val.configure(text=value)
        self._draw(1.0)

    def _draw(self, k):
        col = STATE_COL.get(self.state, OFF)
        self.c.itemconfigure(self.dot, fill=mix(self.bgc, col, k))
        self.c.itemconfigure(self.glow, fill=mix(self.bgc, col, 0.28 * k) if self.state != "off" else self.bgc)

    def tick(self, t):
        if self.blink:
            self._draw(0.45 + 0.55 * (0.5 + 0.5 * math.sin(t * 6)))


class Tile(tk.Canvas):
    """One of the 8 views: photo, angle, per-view AI scores, highlight, label boxes, scan animation."""

    _pat = {}

    def __init__(self, master, idx, angle, on_click=None, **kw):
        super().__init__(master, bg=PANEL2, highlightthickness=3, highlightbackground=PANEL2, cursor="hand2", **kw)
        self.idx, self.angle = idx, angle
        self.img = self.label_img = None
        self.show_labels = True
        self.score, self.type_txt, self.flag, self.scan, self.state_txt = None, "", "none", False, "waiting"
        self._photo = None
        self._scan_id = None
        self.bind("<Configure>", lambda e: self.redraw())
        if on_click:
            self.bind("<Button-1>", lambda e: on_click(self.idx))

    def clear(self):
        self.img = self.label_img = None
        self.score, self.type_txt, self.flag, self.scan, self.state_txt = None, "", "none", False, "waiting"
        self.redraw()

    def set_image(self, img):
        self.img, self.label_img = img, None
        self.state_txt = ""
        self.redraw()

    def _pattern(self, w, h):
        key = (w // 8, h // 8)
        if key not in Tile._pat:
            Tile._pat[key] = ImageTk.PhotoImage(brand.pattern_strip(w, h, base=PANEL2, opacity=0.07, fade=False, scale=0.3))
        return Tile._pat[key]

    def redraw(self):
        self.delete("all")
        self._scan_id = None
        w, h = self.winfo_width() - 6, self.winfo_height() - 6
        if w < 20 or h < 20:
            return
        col = {"none": PANEL2, "flag": WARN, "strong": ERR, "ok": OK}[self.flag]
        self.configure(highlightbackground=col, highlightcolor=col)
        src = self.label_img if (self.show_labels and self.label_img is not None) else self.img
        if src is not None:
            self._photo = bgr_to_photo(src, w, h)
            self.create_image(w // 2 + 3, h // 2 + 3, image=self._photo)
        else:
            self._photo = self._pattern(w + 6, h + 6)
            self.create_image(0, 0, image=self._photo, anchor="nw")
            self.create_text(w // 2 + 3, h // 2 + 3, text=self.state_txt.upper(), fill=MUTED, font=F["h3"])
        self.create_rectangle(6, 6, 58, 28, fill=brand.DOWNRIVER, outline="")
        self.create_text(32, 17, text=f"{self.angle}°", fill=brand.WHITE, font=F["badge"])
        self.create_text(w - 2, 17, text=f"#{self.idx + 1}", fill=MUTED, font=F["badge"], anchor="e")
        if self.type_txt and h > 120:
            self.create_rectangle(6, 31, 6 + 7 * len(self.type_txt) + 12, 49, fill=brand.DOWNRIVER, outline="")
            self.create_text(11, 40, text=self.type_txt, fill=TEXT, font=F["tiny"], anchor="w")
        if self.score is not None:
            y = h - 4
            bar = ERR if self.flag == "strong" else (WARN if self.flag == "flag" else OK)
            self.create_rectangle(6, y - 22, w, y, fill=brand.DOWNRIVER, outline="")
            self.create_rectangle(8, y - 6, 8 + (w - 12) * self.score, y - 2, fill=bar, outline="")
            self.create_text(10, y - 14, text=f"defect {self.score:.0%}", fill=bar, font=F["tiny"], anchor="w")
        if self.flag in ("flag", "strong"):
            txt = ("SUSPECT" if self.flag == "flag" else "DEFECT") if w > 230 else ""
            tx = w - 2
            if txt:
                self.create_text(tx, h - 18, text=txt, fill=col, font=F["badge"], anchor="e")
                tx -= 8 * len(txt) + 8
            self.create_polygon(tx - 14, h - 10, tx, h - 10, tx - 7, h - 24, fill=col, outline="")

    def tick(self, t):
        if not self.scan:
            if self._scan_id:
                self.delete("scan")
                self._scan_id = None
            return
        w, h = self.winfo_width(), self.winfo_height()
        y = 6 + (h - 12) * (0.5 + 0.5 * math.sin(t * 7))
        if self._scan_id is None:
            self.create_line(4, y, w - 4, y, fill=mix(PANEL2, ACCENT_LT, 0.45), width=11, tags=("scan", "scanglow"))
            self._scan_id = self.create_line(4, y, w - 4, y, fill=brand.WHITE, width=2, tags="scan")
        self.coords(self._scan_id, 4, y, w - 4, y)
        for it in self.find_withtag("scanglow"):
            self.coords(it, 4, y, w - 4, y)


class ProbBars(tk.Canvas):
    def __init__(self, master, mark=None, row_h=30, **kw):
        super().__init__(master, height=6 + 3 * row_h, bg=PANEL, highlightthickness=0, **kw)
        self.rows, self.hi, self.mark, self.row_h = [], -1, mark, row_h
        self.bind("<Configure>", lambda e: self.redraw())

    def set(self, rows, hi=-1):
        self.rows, self.hi = rows, hi
        h = 6 + self.row_h * max(3, len(rows))           # 4 rows when the model has "no piece"
        if int(self.cget("height")) != h:
            self.configure(height=h)
        self.redraw()

    def redraw(self):
        self.delete("all")
        w = self.winfo_width()
        if not self.rows:
            self.create_text(w // 2, 44, text="WAITING FOR INSPECTION", fill=DIM, font=F["h4"])
            return
        for i, (name, p) in enumerate(self.rows):
            y = 6 + i * self.row_h - (30 - self.row_h) // 3
            on = i == self.hi
            self.create_text(0, y + 9, text=name.upper(), fill=TEXT if on else MUTED, font=F["h4"], anchor="w")
            x0, x1 = 86, w - 46
            self.create_rectangle(x0, y + 3, x1, y + 15, fill=PANEL2, outline="")
            fill = ACCENT if on else DIM
            if on and self.mark is not None and p < self.mark:
                fill = WARN
            self.create_rectangle(x0, y + 3, x0 + (x1 - x0) * p, y + 15, fill=fill, outline="")
            if self.mark is not None:
                mx = x0 + (x1 - x0) * self.mark
                self.create_line(mx, y, mx, y + 18, fill=brand.WHITE, width=2)
            self.create_text(w - 2, y + 9, text=f"{p:.0%}", fill=TEXT if on else MUTED, font=F["h4"], anchor="e")


class Gauge(tk.Canvas):
    def __init__(self, master, lo, hi, label="max defect probability", zones=True, height=134, **kw):
        super().__init__(master, height=height, bg=PANEL, highlightthickness=0, **kw)
        self.H = height
        self.lo, self.hi, self.value, self.shown = lo, hi, None, 0.0
        self.label, self.zones = label, zones
        self.bind("<Configure>", lambda e: self.redraw())

    def set(self, v):
        self.value = v
        if v is None:
            self.shown = 0.0
        self.redraw()

    def tick(self, t):
        if self.value is not None and abs(self.shown - self.value) > 0.004:
            self.shown += (self.value - self.shown) * 0.25
            self.redraw()

    def redraw(self):
        self.delete("all")
        w = self.winfo_width()
        if w < 50:
            return
        # everything inside the canvas: top tick at cy-r-14, PASS/REJECT row at cy+16 (+ half a text line)
        r = max(40, min(84, w / 2 - 42, self.H - 46))
        cx, cy = w / 2, r + 20

        def arc(a0, a1, col, width, rr=r):
            self.create_arc(cx - rr, cy - rr, cx + rr, cy + rr, start=180 - a1 * 180, extent=(a1 - a0) * 180,
                            style="arc", outline=col, width=width)

        if self.zones:
            arc(0, self.lo, mix(PANEL, OK, 0.8), 14)
            arc(self.lo, self.hi, mix(PANEL, WARN, 0.8), 14)
            arc(self.hi, 1, mix(PANEL, ERR, 0.8), 14)
        else:                                   # no thresholds on this scale: smooth green -> red
            for j in range(20):
                arc(j / 20, (j + 1) / 20, mix(mix(PANEL, OK, 0.8), mix(PANEL, ERR, 0.8), j / 19), 14)
        marks = ((0, "0"), (self.lo, f"{self.lo:.0%}"), (self.hi, f"{self.hi:.0%}"), (1, "100%")) if self.zones else \
            ((0, "0"), (0.5, "50%"), (1, "100%"))
        for v, lbl in marks:
            a = math.pi * (1 - v)
            self.create_text(cx + (r + 22) * math.cos(a), cy - (r + 14) * math.sin(a), text=lbl, fill=DIM, font=F["tiny"])
        self.create_text(cx - r, cy + 16, text="PASS", fill=OK, font=F["badge"])
        self.create_text(cx + r, cy + 16, text="REJECT", fill=ERR, font=F["badge"])
        if self.value is None:
            self.create_text(cx, cy - 30, text="--", fill=DIM, font=F["h1"] if r >= 70 else F["h2"])
            self.create_text(cx, cy - 4, text=self.label, fill=DIM, font=F["tiny"])
            return
        v = max(0.0, min(1.0, self.shown))
        col = OK if v < self.lo else (WARN if v < self.hi else ERR)
        if not self.zones:
            col = OK if v < 0.5 else ERR
        if v > 0.003:
            arc(0, v, col, 6, r - 17)
        a = math.pi * (1 - v)
        px, py = cx + r * math.cos(a), cy - r * math.sin(a)
        self.create_oval(px - 9, py - 9, px + 9, py + 9, fill=PANEL, outline=col, width=3)
        self.create_text(cx, cy - 30, text=f"{v:.0%}", fill=col, font=F["h1"] if r >= 70 else F["h2"])
        self.create_text(cx, cy - 4, text=self.label, fill=MUTED, font=F["tiny"])


class Kpi(tk.Frame):
    def __init__(self, master, title, color=TEXT, **kw):
        super().__init__(master, bg=PANEL, highlightthickness=1, highlightbackground=BORDER, **kw)
        tk.Label(self, text=title.upper(), bg=PANEL, fg=MUTED, font=F["tiny"]).pack(anchor="w", padx=12, pady=(7, 0))
        self.v = tk.Label(self, text="0", bg=PANEL, fg=color, font=F["kpi"])
        self.v.pack(anchor="w", padx=12)
        self.s = tk.Label(self, text=" ", bg=PANEL, fg=DIM, font=F["tiny"])
        if not F.get("compact"):
            self.s.pack(anchor="w", padx=12, pady=(0, 7))

    def set(self, v, sub=None):
        self.v.configure(text=v)
        if sub is not None:
            self.s.configure(text=sub)


class LogView(tk.Frame):
    def __init__(self, master, **kw):
        super().__init__(master, bg=PANEL, **kw)
        self.t = tk.Text(self, bg=BG, fg=TEXT, insertbackground=TEXT, relief="flat", font=F["mono"],
                         state="disabled", wrap="word", highlightthickness=0, padx=8, pady=6)
        sb = tk.Scrollbar(self, command=self.t.yview, bg=PANEL, troughcolor=BG, relief="flat")
        self.t.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.t.pack(fill="both", expand=True)
        for tag, col in (("ok", OK), ("warn", WARN), ("error", ERR), ("info", TEXT), ("muted", MUTED), ("ai", ACCENT_LT)):
            self.t.tag_configure(tag, foreground=col)
        self.t.tag_configure("time", foreground=DIM)

    def add(self, text, level="info"):
        self.t.configure(state="normal")
        self.t.insert("end", time.strftime("%H:%M:%S  "), "time")
        self.t.insert("end", text + "\n", level)
        if int(self.t.index("end-1c").split(".")[0]) > 800:
            self.t.delete("1.0", "200.0")
        self.t.see("end")
        self.t.configure(state="disabled")


class ConfirmDialog(tk.Toplevel):
    """Big modal yes/cancel. YES is unarmed for a moment to stop double-click accidents."""

    def __init__(self, master, title, message, color, yes_text, arm_delay=0.6, detail="", yes_icon="check"):
        super().__init__(master, bg=BG)
        self.result = False
        self.title(title)
        self.transient(master)
        self.resizable(False, False)
        box = tk.Frame(self, bg=PANEL, highlightthickness=3, highlightbackground=color)
        box.pack()
        tk.Frame(box, bg=color, height=8).pack(fill="x")
        tk.Label(box, text=title.upper(), bg=PANEL, fg=color, font=F["h1"]).pack(padx=40, pady=(20, 4))
        tk.Label(box, text=message, bg=PANEL, fg=TEXT, font=F["lead"], justify="center", wraplength=560).pack(padx=40)
        if detail:
            tk.Label(box, text=detail, bg=PANEL, fg=MUTED, font=F["body"], justify="center", wraplength=560).pack(padx=40, pady=(6, 0))
        row = tk.Frame(box, bg=PANEL)
        row.pack(pady=24, padx=30, fill="x")
        self.no = HButton(row, "CANCEL", self._no, color=PANEL2, font=F["bigbtn"], padx=30, pady=12)
        self.no.pack(side="left", expand=True, fill="x", padx=8)
        self.yes = HButton(row, yes_text.upper(), self._yes, color=color, fg="#ffffff", font=F["bigbtn"], padx=30, pady=12,
                           icon=yes_icon, icon_size=22)
        self.yes.pack(side="left", expand=True, fill="x", padx=8)
        self.yes.set_enabled(False)
        self.after(int(arm_delay * 1000), lambda: self.yes.set_enabled(True))
        self.bind("<Escape>", lambda e: self._no())
        self.protocol("WM_DELETE_WINDOW", self._no)
        self.update_idletasks()
        mw, mh = master.winfo_width(), master.winfo_height()
        mx, my = master.winfo_rootx(), master.winfo_rooty()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        self.geometry(f"+{mx + (mw - w) // 2}+{my + (mh - h) // 3}")
        self.grab_set()
        self.focus_set()

    def _yes(self):
        self.result = True
        self.destroy()

    def _no(self):
        self.result = False
        self.destroy()

    @staticmethod
    def ask(master, *a, **kw):
        d = ConfirmDialog(master, *a, **kw)
        master.wait_window(d)
        return d.result


class Splash(tk.Toplevel):
    """Brand splash while models load."""

    def __init__(self, master, subtitle):
        super().__init__(master, bg=brand.DOWNRIVER)
        self.overrideredirect(True)
        W, H = 620, 400
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{W}x{H}+{(sw - W) // 2}+{(sh - H) // 2}")
        c = tk.Canvas(self, width=W, height=H, bg=brand.DOWNRIVER, highlightthickness=0)
        c.pack()
        self._bg = ImageTk.PhotoImage(brand.pattern_strip(W, H, base=brand.DOWNRIVER, opacity=0.12, fade=True, scale=0.5))
        c.create_image(0, 0, image=self._bg, anchor="nw")
        logo = brand_photo("eri_vertical_white", height=210)
        if logo:
            c.create_image(W // 2, 160, image=logo)
        c.create_text(W // 2, 300, text="AI VISION INSPECTOR", fill=brand.WHITE, font=F["h1"])
        self.msg = c.create_text(W // 2, 336, text=subtitle, fill=MUTED, font=F["body"])
        c.create_rectangle(0, H - 6, W, H, fill=brand.UKRAINE_BLUE, outline="")
        self.c = c
        self.t0 = time.monotonic()
        self.update()

    def finish(self, min_s=1.5):
        """Keep the brand splash up for at least min_s seconds, then close it."""
        rest = min_s - (time.monotonic() - self.t0)
        if rest > 0:
            self.say("Ready.")
            time.sleep(rest)
        self.destroy()

    def say(self, text):
        self.c.itemconfigure(self.msg, text=text)
        self.update()


_tinted = {}


def brand_icon(name, size, color):
    """Brand icon (white PNG) recoloured to a UI state colour."""
    key = (name, size, color)
    if key not in _tinted:
        im = brand.image(name, height=size, tint=color)
        _tinted[key] = ImageTk.PhotoImage(im) if im is not None else None
    return _tinted[key]


class VStepper(tk.Canvas):
    """Inspection cycle as a vertical line, one brand icon per step."""

    def __init__(self, master, steps, icons, **kw):
        super().__init__(master, bg=PANEL, highlightthickness=0, width=200, **kw)
        self.steps, self.icons = steps, icons
        self.states = ["pending"] * len(steps)
        self.subs = [""] * len(steps)
        self._t = 0
        self.bind("<Configure>", lambda e: self.redraw())

    def set(self, i, state, sub=None):
        self.states[i] = state
        if sub is not None:
            self.subs[i] = sub
        self.redraw()

    def reset(self):
        self.states = ["pending"] * len(self.steps)
        self.subs = [""] * len(self.steps)
        self.redraw()

    def redraw(self):
        self.delete("all")
        h = self.winfo_height()
        n = len(self.steps)
        if h < 60:
            return
        top, bot = 30, h - 34
        gap = (bot - top) / (n - 1)
        x = 34
        ys = [top + gap * i for i in range(n)]
        for i in range(n - 1):
            self.create_line(x, ys[i] + 18, x, ys[i + 1] - 18, fill=OK if self.states[i] == "done" else BORDER, width=3)
        for i, (y, st) in enumerate(zip(ys, self.states)):
            col = {"pending": DIM, "active": ACCENT_LT, "done": OK, "error": ERR, "warn": WARN, "skip": DIM}[st]
            if st == "active":
                k = 0.5 + 0.5 * math.sin(self._t * 5)
                r = 19 + 5 * k
                self.create_oval(x - r, y - r, x + r, y + r, outline=mix(PANEL, ACCENT_LT, 0.6 * (1 - k) + 0.2), width=2)
            filled = st in ("done", "error", "warn")
            self.create_oval(x - 17, y - 17, x + 17, y + 17, fill=col if filled else PANEL2, outline=col, width=2)
            ic = self.icons[i]
            icol = brand.DOWNRIVER if filled else (brand.WHITE if st == "active" else DIM)
            if ic.startswith("g:"):
                ph = glyph(ic[2:], 18, icol)
            else:
                ph = brand_icon(ic, 18, icol)
            if ph:
                self.create_image(x, y, image=ph)
            self.create_text(x + 28, y - 7, text=self.steps[i].upper(), fill=TEXT if st != "pending" else MUTED,
                             font=F["h4"], anchor="w")
            self.create_text(x + 28, y + 10, text=self.subs[i] or ("-" if st == "pending" else ""),
                             fill=col if st != "pending" else DIM, font=F["tiny"], anchor="w")

    def tick(self, t):
        self._t = t
        if "active" in self.states:
            self.redraw()


class VerdictTile(tk.Canvas):
    """9th cell of the 3x3 grid: the model's verdict on the brand pattern."""

    def __init__(self, master, piece_min=0.70, **kw):
        super().__init__(master, bg=PANEL2, highlightthickness=3, highlightbackground=PANEL2, **kw)
        self.piece_min = piece_min
        self.data = dict(color=DIM, title="WAITING", piece="", piece_conf=None, variant="", variant_conf=None, note="")
        self._bg = None
        self._size = None
        self.bind("<Configure>", lambda e: self.redraw())

    def set(self, **kw):
        self.data.update(kw)
        self.redraw()

    def clear(self, title="WAITING", note=""):
        self.data = dict(color=DIM, title=title, piece="", piece_conf=None, variant="", variant_conf=None, note=note)
        self.redraw()

    def redraw(self):
        self.delete("all")
        w, h = self.winfo_width() - 6, self.winfo_height() - 6
        if w < 40 or h < 40:
            return
        d = self.data
        col = d["color"]
        if self._size != (w, h):
            bg = brand.pattern_strip(w + 6, h + 6, base=PANEL, opacity=0.12, fade=False, scale=0.3)
            iso = brand.image("eri_isotipo_white", height=int(h * 0.7), tint=mix(PANEL, brand.WHITE, 0.07))
            if iso is not None:
                bg.alpha_composite(iso, (w + 6 - iso.width - 6, (h + 6 - iso.height) // 2))
            self._bg = ImageTk.PhotoImage(bg)
            self._size = (w, h)
        self.create_image(0, 0, image=self._bg, anchor="nw")
        self.configure(highlightbackground=col if col != DIM else PANEL2)
        self.create_rectangle(3, 3, w + 3, 9, fill=col if col != DIM else ACCENT, outline="")
        self.create_text(12, 24, text="AI VERDICT", fill=MUTED, font=F["h4"], anchor="w")
        big = F["h1"] if w < 260 else F["huge"]
        for f in (big, F["h1"], F["h2"], F["h3"]):         # long titles (or Spanish) shrink instead of being cut
            if tkfont.Font(font=f).measure(tr(d["title"]).upper()) <= w - 16:
                big = f
                break
        else:
            big = F["h3"]
        self.create_text(12, 26 + (24 if w < 260 else 30), text=d["title"], fill=col if col != DIM else TEXT,
                         font=big, anchor="w")
        y = 26 + (54 if w < 260 else 70)
        if d["piece"]:
            self.create_text(12, y, text=d["piece"].upper(), fill=TEXT, font=F["h2"], anchor="w")
            y += 26
            if d["piece_conf"] is not None:
                y = self._bar(12, y, w - 24, "piece type", d["piece_conf"], self.piece_min)
        if d["variant"]:
            self.create_text(12, y + 2, text=d["variant"], fill=TEXT, font=F["small"], anchor="w", width=w - 20)
            y += 18 if len(d["variant"]) * 6 < w else 32
            if d["variant_conf"] is not None:
                y = self._bar(12, y, w - 24, "defect type", d["variant_conf"], None)
        if d["note"] and y + 6 <= h - 14:                  # only if there is room: never on top of the bars
            self.create_text(12, y + 6, text=d["note"], fill=MUTED, font=F["tiny"], anchor="nw", width=w - 20)

    def _bar(self, x, y, w, label, v, mark):
        ok = mark is None or v >= mark
        col = (OK if ok else WARN) if mark is not None else ACCENT_LT
        self.create_text(x, y + 6, text=f"{label}  {v:.0%}", fill=col, font=F["tiny"], anchor="w")
        bx = x + 110
        bw = max(20, w - 110)
        self.create_rectangle(bx, y + 2, bx + bw, y + 10, fill=PANEL2, outline="")
        self.create_rectangle(bx, y + 2, bx + bw * max(0.0, min(1.0, v)), y + 10, fill=col, outline="")
        if mark is not None:
            mx = bx + bw * mark
            self.create_line(mx, y - 1, mx, y + 13, fill=brand.WHITE, width=2)
        return y + 22


class ImageWindow(tk.Toplevel):
    """The ONE enlarged-view window. Clicking another tile refreshes it instead of opening another."""

    def __init__(self, master, on_nav=None):
        super().__init__(master, bg=BG)
        self.on_nav = on_nav
        self.img = None
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.cw, self.ch = int(sw * 0.6), int(sh * 0.6)
        top = tk.Frame(self, bg=PANEL)
        top.pack(fill="x")
        self.prev_b = HButton(top, "< PREV", lambda: on_nav and on_nav(-1), font=F["h4"], padx=10, pady=4)
        self.prev_b.pack(side="left", padx=(10, 2), pady=6)
        self.next_b = HButton(top, "NEXT >", lambda: on_nav and on_nav(1), font=F["h4"], padx=10, pady=4)
        self.next_b.pack(side="left", padx=2, pady=6)
        self.title_l = tk.Label(top, text="", bg=PANEL, fg=TEXT, font=F["h2"])
        self.title_l.pack(side="left", padx=14)
        HButton(top, "CLOSE", self.destroy, font=F["h4"], padx=12, pady=4).pack(side="right", padx=8)
        self.lbl = tk.Label(self, bg=BG)
        self.lbl.pack(padx=10, pady=10)
        self.rate = tk.Frame(self, bg=PANEL, highlightthickness=2, highlightbackground=WARN)   # box rating (report)
        self.info = tk.Label(self, text="", bg=BG, fg=MUTED, font=F["body"], justify="left")
        self.info.pack(anchor="w", padx=12, pady=(0, 10))
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Left>", lambda e: on_nav and on_nav(-1))
        self.bind("<Right>", lambda e: on_nav and on_nav(1))
        self.transient(master)

    def show_image(self, title, img, info, rating=None):
        """rating: None, or (rows, reasons, on_rate) with rows = [(text, current)] - current None | "good" |
        a reason. on_rate(row index, "good" | reason) is called on every change."""
        self.title(title)
        self.title_l.configure(text=title.upper())
        self.img = img
        self.info.configure(text=info)
        self._rating(rating)
        self._p = bgr_to_photo(img, self.cw, self.ch, bg=BG)
        self.lbl.configure(image=self._p)
        self.deiconify()
        self.lift()
        self.focus_set()

    def _rating(self, rating):
        for w in self.rate.winfo_children():
            w.destroy()
        if rating is None:
            self.rate.pack_forget()
            return
        rows, reasons, on_rate = rating
        self.rate.pack(fill="x", padx=12, pady=(0, 8), before=self.info)
        tk.Label(self.rate, text="RATE THE LABEL BOXES (for the report)", bg=PANEL, fg=WARN, font=F["h4"],
                 anchor="w").pack(fill="x", padx=10, pady=(6, 2))
        if not rows:
            tk.Label(self.rate, text="No box drawn in this view.", bg=PANEL, fg=MUTED, font=F["body"],
                     anchor="w").pack(fill="x", padx=10, pady=(0, 6))
            return
        for n, (text, cur) in enumerate(rows):
            r = tk.Frame(self.rate, bg=PANEL)
            r.pack(fill="x", padx=10, pady=2)
            tk.Label(r, text=f"{n + 1}.  {text}", bg=PANEL, fg=TEXT, font=F["bodyb"], width=24, anchor="w").pack(side="left")
            shown = [tr(x) for x in reasons]               # translated in the list, stored in English
            var = tk.StringVar(value=shown[reasons.index(cur)] if cur in reasons else shown[0])
            box = ttk.Combobox(r, textvariable=var, values=shown, state="disabled", width=18, font=F["body"])

            def pick(v, n=n, var=var, shown=shown):
                on_rate(n, v if v == "good" else reasons[shown.index(var.get())] if var.get() in shown else "wrong")
            good = HButton(r, "BOX GOOD", lambda p=pick: p("good"), font=F["h4"], padx=10, pady=3,
                           color="#178a45" if cur == "good" else PANEL2, fg="#ffffff" if cur == "good" else MUTED)
            wrong = HButton(r, "BOX WRONG", lambda p=pick: p("wrong"), font=F["h4"], padx=10, pady=3,
                            color=ERR if cur in reasons else PANEL2, fg="#ffffff" if cur in reasons else MUTED)
            good.pack(side="left", padx=3)
            wrong.pack(side="left", padx=3)
            if cur in reasons:
                box.configure(state="readonly")
                box.bind("<<ComboboxSelected>>", lambda e, p=pick: p("wrong"))
                box.pack(side="left", padx=6)


class OperatorCheck(tk.Toplevel):
    """Manual intervention pop-up: the operator picks the piece type, then GOOD or DEFECTIVE."""

    EMPTY_ARM_S = 3.0                       # the final "plate is empty" button stays unarmed this long

    def __init__(self, master, title, reason, types, probs, thumbs, on_decide, on_reinspect, on_view, on_stop,
                 arm_delay=0.6, locked=None, empty_prob=None, ai_empty=False, ai_type=None):
        super().__init__(master, bg=BG)
        self.title("Operator check")
        self.on_decide, self.types, self.arm = on_decide, types, arm_delay
        self.sel = None
        self.locked = locked                    # "REJECT" when the AI found a wrong colour: GOOD is not allowed
        self.ai_empty, self.ai_type, self.empty_prob = ai_empty, ai_type, empty_prob
        self.EMPTY = len(types)                 # selection index of "no piece"
        self.transient(master)
        try:
            self.attributes("-topmost", True)
        except Exception:
            pass
        box = tk.Frame(self, bg=PANEL, highlightthickness=3, highlightbackground=WARN)
        box.pack(fill="both", expand=True)
        hdr = tk.Canvas(box, height=70, bg=PANEL, highlightthickness=0)
        hdr.pack(fill="x")
        self._hb = ImageTk.PhotoImage(brand.pattern_strip(900, 70, base=mix(PANEL, WARN, 0.18), opacity=0.12, fade=True, scale=0.3))
        hdr.create_image(0, 0, image=self._hb, anchor="nw")
        hdr.create_image(26, 35, image=glyph("warn", 30, WARN))
        hdr.create_text(54, 26, text="OPERATOR CHECK", fill=WARN, font=F["h1"], anchor="w")
        hdr.create_text(56, 54, text=title, fill=TEXT, font=F["lead"], anchor="w")
        tk.Label(box, text=reason, bg=PANEL, fg=MUTED, font=F["body"], justify="left", wraplength=820, anchor="w").pack(
            fill="x", padx=18, pady=(8, 6))
        th = tk.Frame(box, bg=PANEL)
        th.pack(padx=14)
        self._thumbs = []
        sh = self.winfo_screenheight()
        tw, tth = (196, 140) if sh >= 1000 else (168, 112) if sh >= 860 else (132, 88)
        for i, im in enumerate(thumbs):
            if im is None:
                continue
            ph = bgr_to_photo(im, tw, tth, bg=PANEL2)
            self._thumbs.append(ph)
            l = tk.Label(th, image=ph, bg=PANEL2, cursor="hand2", bd=0)
            l.grid(row=i // 4, column=i % 4, padx=3, pady=3)
            l.bind("<Button-1>", lambda e, k=i: on_view(k))
        tk.Label(box, text="Click a photo to enlarge it.", bg=PANEL, fg=DIM, font=F["tiny"]).pack()
        tk.Label(box, text="1   PIECE TYPE", bg=PANEL, fg=TEXT, font=F["h3"], anchor="w").pack(fill="x", padx=18, pady=(8, 2))
        tr = tk.Frame(box, bg=PANEL)
        tr.pack(fill="x", padx=16)
        self.type_btns = []
        for i, name in enumerate(types):
            p = probs[i] if i < len(probs) else 0
            b = HButton(tr, f"{name.upper()}\nAI {p:.0%}", lambda i=i: self.select(i), font=F["btn"], pady=8)
            b.pack(side="left", expand=True, fill="x", padx=3)
            self.type_btns.append(b)
        tk.Frame(tr, bg=BORDER, width=2).pack(side="left", fill="y", padx=8, pady=2)
        etxt = "NO PIECE\nplate empty" + (f" · AI {empty_prob:.0%}" if empty_prob is not None else "")
        self.empty_btn = HButton(tr, etxt, lambda: self.select(self.EMPTY), font=F["btn"], pady=8,
                                 color=mix(PANEL2, ERR, 0.25), fg=TEXT)
        self.empty_btn.pack(side="left", expand=True, fill="x", padx=3)
        self.type_btns.append(self.empty_btn)
        if locked == "REJECT":                   # a wrong colour was MEASURED on piece pixels: there is a piece
            self.empty_btn.set_enabled(False)
        self.step2 = tk.Label(box, text="2   RESULT", bg=PANEL, fg=TEXT, font=F["h3"], anchor="w")
        self.step2.pack(fill="x", padx=18, pady=(10, 2))
        self.slot = tk.Frame(box, bg=PANEL)                 # holds either the GOOD/DEFECTIVE row or the empty-plate check
        self.slot.pack(fill="x")
        rr = tk.Frame(self.slot, bg=PANEL)
        rr.pack(fill="x", padx=16)
        self.rr = rr
        self.good = HButton(rr, "GOOD", lambda: self.decide("PASS"), color="#178a45", fg="#ffffff", font=F["bigbtn"],
                            pady=14, icon="check", icon_size=28)
        self.good.pack(side="left", expand=True, fill="x", padx=3)
        self.bad = HButton(rr, "DEFECTIVE", lambda: self.decide("REJECT"), color="#b8262a", fg="#ffffff", font=F["bigbtn"],
                           pady=14, icon="cross", icon_size=28)
        self.bad.pack(side="left", expand=True, fill="x", padx=3)
        if locked == "REJECT":
            tk.Label(self.slot, text="WRONG COLOUR: this piece is DEFECTIVE. Only the piece type needs your decision.",
                     bg=PANEL, fg=ERR, font=F["h4"], anchor="w").pack(fill="x", padx=18, pady=(4, 0))
        self._build_empty_check()
        foot = tk.Frame(box, bg=PANEL)
        foot.pack(fill="x", padx=16, pady=(10, 14))
        HButton(foot, "RE-INSPECT THIS PIECE", on_reinspect, font=F["h4"], padx=12, pady=6, icon="rot_cw",
                icon_size=14).pack(side="left", padx=3)
        tk.Label(foot, text="Pick the piece type first.  Esc = STOP turntable.", bg=PANEL, fg=DIM,
                 font=F["small"]).pack(side="right")
        self.good.set_enabled(False)
        self.bad.set_enabled(False)
        self.bind("<Escape>", lambda e: on_stop())
        self.update_idletasks()
        mw, mh = master.winfo_width(), master.winfo_height()
        mx, my = master.winfo_rootx(), master.winfo_rooty()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        self.geometry(f"+{mx + max(0, (mw - w) // 2)}+{my + max(0, (mh - h) // 3)}")
        self.lift()
        self.focus_force()

    # ---- "no piece": three deliberate steps (select, tick "I looked", armed final confirmation)
    def _build_empty_check(self):
        f = tk.Frame(self.slot, bg=mix(PANEL, ERR, 0.10), highlightthickness=2, highlightbackground=ERR)
        self.empty_frame = f
        tk.Label(f, text="AN EMPTY PLATE TELLS THE COBOT THE TURNTABLE IS FREE", bg=f["bg"], fg=ERR, font=F["h3"],
                 anchor="w").pack(fill="x", padx=12, pady=(8, 0))
        tk.Label(f, text="The cobot will then place a NEW piece on the plate. If a piece is still there, the new piece "
                         "will be crashed onto it. Look at the turntable itself, not only at the photos.",
                 bg=f["bg"], fg=TEXT, font=F["body"], justify="left", wraplength=780, anchor="w").pack(fill="x", padx=12)
        if self.ai_empty:
            ai = f"The AI also thinks the plate is empty ({self.empty_prob:.0%})."
            col = MUTED
        else:
            ai = (f"WARNING: the AI thinks there IS a piece ({self.ai_type})." if self.ai_type else
                  "The AI did not detect an empty plate.")
            col = WARN
        tk.Label(f, text=ai, bg=f["bg"], fg=col, font=F["bodyb"], anchor="w").pack(fill="x", padx=12, pady=(2, 4))
        self.looked = tk.IntVar(value=0)
        cb = tk.Checkbutton(f, text="  I have looked at the turntable myself: there is NO piece on it.",
                            variable=self.looked, command=self._looked_changed, bg=f["bg"], fg=TEXT,
                            activebackground=f["bg"], activeforeground=TEXT, selectcolor=PANEL2, font=F["bodyb"],
                            anchor="w", padx=4, pady=4, cursor="hand2")
        cb.pack(fill="x", padx=8)
        self.empty_ok = HButton(f, "CONFIRM: PLATE IS EMPTY", self.confirm_empty, color=ERR, fg="#ffffff",
                                font=F["bigbtn"], pady=10, icon="cross", icon_size=22)
        self.empty_ok.pack(fill="x", padx=12, pady=(4, 10))
        self.empty_ok.set_enabled(False)

    def _looked_changed(self):
        self.empty_ok.set_enabled(bool(self.looked.get()) and self.sel == self.EMPTY)

    def confirm_empty(self):
        if self.sel != self.EMPTY or not self.looked.get():
            return
        ok = ConfirmDialog.ask(
            self, "Plate empty?", "Mark the turntable as EMPTY?", ERR, "Yes, the plate is empty", self.EMPTY_ARM_S,
            "Nothing will be sorted. The PLC is told the plate is free, the turntable homes and the cobot "
            "will LOAD A NEW PIECE onto it.\nIf there is any piece on the plate, press Cancel.", yes_icon="cross")
        if ok:
            self.destroy()
            self.on_decide(None, "EMPTY")

    def select(self, i):
        if i == self.EMPTY and not self.empty_btn.enabled:
            return
        self.sel = i
        for j, b in enumerate(self.type_btns):
            if j == self.EMPTY:
                b.set_color(ERR if j == i else mix(PANEL2, ERR, 0.25), "#ffffff" if j == i else TEXT)
            else:
                b.set_color(ACCENT if j == i else PANEL2, TEXT if j == i else MUTED)
        empty = i == self.EMPTY
        self.looked.set(0)
        self.empty_ok.set_enabled(False)
        if empty:
            self.step2.configure(text="2   CONFIRM THE PLATE IS EMPTY", fg=ERR)
            self.rr.pack_forget()
            self.empty_frame.pack(fill="x", padx=16, pady=(0, 2))
        else:
            self.step2.configure(text="2   RESULT", fg=TEXT)
            self.empty_frame.pack_forget()
            self.rr.pack(fill="x", padx=16)
        self.good.set_enabled(self.locked != "REJECT" and not empty)
        self.bad.set_enabled(not empty)
        self._keep_on_screen()

    def _keep_on_screen(self):
        self.update_idletasks()
        h, sh = self.winfo_reqheight(), self.winfo_screenheight()
        y = self.winfo_rooty()
        if y + h > sh - 8:
            self.geometry(f"+{self.winfo_rootx()}+{max(0, sh - h - 8)}")

    def decide(self, result):
        if self.sel is None or self.sel == self.EMPTY or (self.locked == "REJECT" and result == "PASS"):
            return
        name = self.types[self.sel]
        if result == "PASS":
            ok = ConfirmDialog.ask(self, "Confirm: good", f"This is a GOOD  {name}?", OK, "Yes, good", self.arm,
                                   "The PLC gets this piece type and sends it to the good line.", yes_icon="check")
        else:
            ok = ConfirmDialog.ask(self, "Confirm: defective", f"This  {name}  is DEFECTIVE?", ERR, "Yes, defective",
                                   self.arm, "The PLC gets this piece type and sends it to the reject bin.", yes_icon="cross")
        if ok:
            sel = self.sel
            self.destroy()
            self.on_decide(sel, result)


def set_dpi_awareness():
    if sys.platform.startswith("win"):
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
