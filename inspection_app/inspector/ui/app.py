"""
Operator HMI: cycle state machine + layout. Everything here runs on the Tk (GUI) thread.

Modes: INSPECTOR (production, all real hardware, AUTO by default), DEMO (real turntable, light, camera and
model; the operator does the PLC / cobot steps), SIMULATOR (all hardware simulated around 8 chosen photos).

Cycle:
  [plate HOME] --START / PLC request--> ask PLC for motion grant (cobot out) --> 'g'
  --> K x 8 (photo at each stop)                       AI analysis starts in parallel
  --> the firmware spins the plate back CCW, then sends a line end (Serial.println())
  --> the PC sends 'h' to confirm the home position --> HOK --> home.  The cobot stays held out all along.
      (No line end within SPIN_BACK_TIMEOUT_S -> 'h' anyway.)
  --> ONLY when the plate is confirmed home AND the AI / operator has decided: result to the PLC
      (table state 3 = stopped with the piece, at home)
  --> wait until the PLC reports the cobot has taken the piece OUT and is clear
  --> table state 1 HOME_READY (no further motion): cobot may load the next piece
"""

import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from tkinter import ttk

import cv2
import numpy as np

from .. import config as C
from .. import i18n as I18N
from ..i18n import tr
from .. import plc as P
from ..ai import PIECE_ORDER, Inspector, crop_roi, draw_labels
from ..camera import Camera, Saver
from ..esp32 import LIGHT_TOKENS, SIM_LIGHT_PORT, SIM_PORT, SerialLink, guess_esp_port, list_ports
from ..plc import PLCLink
from ..records import Records
from ..sim import SimCamera, SimESP32, SimWorld
from . import brand
from .brand import ACCENT, ACCENT_LT, BG, BORDER, DIM, ERR, MUTED, OK, PANEL, PANEL2, TEXT, WARN, mix
from .widgets import (F, ConfirmDialog, Gauge, HButton, ImageWindow, Kpi, Led, LogView, OperatorCheck, Panel, ProbBars,
                      ScrollFrame, Tile, VerdictTile, VStepper, brand_photo, init_fonts)

STEPS = ["Piece loaded", "Capture 8 views", "Homing", "AI: piece type", "AI: defects", "Decision", "PLC: result",
         "Cobot unload"]
STEP_ICONS = ["icon5_white", "g:camera", "g:home", "icon3_white", "icon4_white", "eri_isotipo_white", "icon2_white",
              "icon1_white"]
S_LOAD, S_CAP, S_HOME, S_TYPE, S_DEF, S_DEC, S_PLC, S_UNLOAD = range(8)
N_VIEWS, STEP_DEG = 8, 45                       # fixed by the turntable firmware
REPLY_TIMEOUT_S = {"g": 120, "h": 90, "a": 10, "d": 10, "ret": 60}
SPIN_BACK_TIMEOUT_S = 20                        # no line end after the 8th K -> send 'h' anyway
LIGHT_SETTLE_S, LIGHT_REPLY_S = 0.3, 1.5
GRANT_WARN_S, ACK_WARN_S, UNLOAD_WARN_S = 10.0, 5.0, 60.0
CONFIRM_ARM_S = 0.6                             # confirmation buttons arm after this delay
BOX_REASONS = ["over-extended", "under-extended", "unrelated object"]

BUSY_TEXT = {"g": "inspection sequence", "h": "homing", "a": "jog CCW", "d": "jog CW",
             "ret": "spinning back to home"}
FINISHED = {"done", "aborted", "incomplete", "error"}
PIECE_WAITING = {"analyzing", "review", "ready", "dispatch", "unload"}   # piece on the table
POST_CAPTURE_OK = {"RETURNING", "HOMING", "PARKED"}   # plate states allowed while a piece waits

# plate state -> (LED colour, LED text, table state reported to the PLC)
PLATE = {
    "HOME": ("ok", "HOME", P.TABLE_HOME_READY),
    "PARKED": ("info", "HOME · PIECE", P.TABLE_PARKED),          # home, stopped, inspected piece on it
    "RETURNING": ("busy", "SPIN BACK", P.TABLE_HOMING),
    "ROTATING": ("busy", "INSPECTING", P.TABLE_INSPECTING),
    "HOMING": ("busy", "HOMING", P.TABLE_HOMING),
    "JOG": ("busy", "MOVING", P.TABLE_JOGGING),
    "UNKNOWN": ("warn", "UNKNOWN", P.TABLE_UNKNOWN),
    "NOT_ALIGNED": ("warn", "NOT ALIGNED", P.TABLE_UNKNOWN),
    "FAULT": ("error", "FAULT", P.TABLE_FAULT),
    "STOPPED": ("error", "STOPPED", P.TABLE_FAULT),
    "OFFLINE": ("off", "DISCONNECTED", P.TABLE_UNKNOWN),
}


def strip_lang_args(argv):
    """argv without any '--lang X' / '--lang=X' (the restart adds the new one)."""
    out, skip = [], False
    for a in argv:
        if skip:
            skip = False
        elif a == "--lang":
            skip = True
        elif not a.startswith("--lang="):
            out.append(a)
    return out


@dataclass
class Inspection:
    id: int
    folder: Path
    n: int
    trigger: str
    started: float = field(default_factory=time.monotonic)
    started_wall: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    phase: str = "capturing"
    shots: int = 0
    capture_done: bool = False
    table_home: bool = False               # plate confirmed home (HOK) after the 8 photos
    pending_dispatch: bool = False         # result decided, waiting for the plate to be home
    frames: list = None
    disp: list = None
    failed: list = None
    result: object = None
    final_type: int = None
    final_result: str = None
    source: str = None
    agrees: object = None
    agrees_type: object = None
    agrees_result: object = None
    seq: int = 0
    plc_type_code: int = 0
    plc_note: str = ""
    cycle_s: float = None
    t_phase: float = field(default_factory=time.monotonic)
    warned: bool = False
    interrupt_reason: str = ""
    labels: list = None                     # labelling model: boxes per view (full-frame px), or None
    labels_busy: bool = False
    light_at_capture: str = "default"       # overhead light when 'g' was sent: on | off | default (no light ESP32)
    box_ratings: dict = field(default_factory=dict)   # (view, box index) -> "good" | one of BOX_REASONS
    rate_boxes: bool = False                # label boxes of this inspection are rated for the report
    attempt: int = 1

    def __post_init__(self):
        self.frames = [None] * self.n
        self.disp = [None] * self.n
        self.failed = [None] * self.n

    def set_phase(self, ph):
        self.phase, self.t_phase, self.warned = ph, time.monotonic(), False


class App:
    def __init__(self, root: tk.Tk, cfg: C.Config, splash=None):
        self.root, self.cfg = root, cfg
        self.events = queue.Queue()
        self.world = SimWorld()
        self.N, self.step = N_VIEWS, STEP_DEG
        self._closed = False

        self.esp = None
        self.esp_want = None
        self.light = None                 # ESP32 #2: overhead light
        self.light_want = None
        self.light_state = None           # "ON" | "OFF" | None (unknown)
        self.light_sent = None            # (char, time) waiting for its reply
        self._g_wait = None               # 'g' held back until the light is ON
        self._esp_retry = 0.0
        self.esp_busy = None
        self.busy_since = 0.0
        self.timeout_warned = False
        self.plate = "OFFLINE"
        self.motion_token = 0               # asserted on the PLC while the table may move
        self._token = 0
        self.motion_wait = None             # {"cmd", "token", "ver", "t", "warned"}
        self.home_for = None                # inspection id whose post-cycle homing is running
        self._post_home = None              # inspection id whose plate is returning home after the photos
        self._reinspect_go = False
        self.plc_state = ("off", "")
        self.plc_regs = {}
        self.plc_ver = 0
        self.last_req = None
        self.pending_request = False
        self._result_seq = int(time.time()) % 30000 + 1
        self.insp = None
        self.auto_mode = cfg.mode == "normal"          # INSPECTOR starts in AUTO; DEMO / SIMULATOR are manual
        self.stats = dict(total=0, passed=0, rejected=0, reviews=0, agree=0, agree_n=0, agree_type=0, agree_result=0,
                          cycle=0.0, ai=0.0, incomplete=0, interrupted=0, reinspected=0, low_conf=0, faults=0, stops=0,
                          empty=0, empty_ai_overruled=0, empty_not_ai=0)
        self.session_start = datetime.now()
        self.session_rows = []              # one dict per finished / aborted inspection (for the report)
        self.session_events = []            # warnings and errors of this session (for the report)
        self.box_eval = {}                  # inspection id -> rated label boxes (for the report)
        self.review_type = 0

        self.compact = root.winfo_screenheight() <= 800
        init_fonts(root, self.compact)
        if splash:
            splash.say("Loading AI models...")
        self.records = Records(cfg.resolve(cfg["storage"]["data_dir"]))
        self.saver = Saver(self.events, cfg["camera"]["jpeg_quality"], cfg["camera"]["settle_s"])
        self.cam = None
        self.ai = Inspector(cfg)
        self.ai.load()
        self.types = self.ai.type_names
        self.reinspect_pending = None       # attempt number of the re-inspection waiting for HOK
        self.viewer = None                  # the single enlarged-view window
        self.viewer_k = None
        self.op_check = None                # operator-check pop-up
        self.plc = PLCLink(cfg, self.events, self.world)

        root.title(f"{C.APP_NAME} - ERI - {cfg['station_name']}")
        root.configure(bg=BG)
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.report_callback_exception = self._tk_error
        root.minsize(1240, 720)
        try:
            self._icon = tk.PhotoImage(file=str(C.app_dir() / "assets" / "icon.png"))
            root.iconphoto(True, self._icon)
        except Exception:
            pass
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{max(1240, sw - 40)}x{max(720, sh - 80)}+10+10")
        if splash is None:
            self.maximize()
        self._style()
        if splash:
            splash.say("Building operator panel...")
        self._build()

        self.log(f"{C.APP_NAME} v{C.VERSION} started. Data folder: {self.records.root}", "muted")
        if not F.get("brand_ok"):
            self.log("Brand font Bebas Neue not available - using a fallback font.", "warn")
        if cfg.error:
            self.log(cfg.error, "error")
        if cfg.cleaned:
            self.log(f"config.json tidied up for v{C.VERSION} (settings of older versions removed).", "info")
        for lvl, txt in self.ai.status:
            self.log("AI  " + txt, {"ok": "ok", "error": "error"}.get(lvl, "warn"))

        if splash:
            splash.say("Connecting camera, turntable and PLC...")
        self.start_camera(int(cfg["camera"]["index"]))
        self._sync_plc()
        self.plc.start()
        self._autoconnect()
        self._refresh_all()

        root.bind("<Escape>", lambda e: self.stop())
        root.bind("<F11>", lambda e: root.attributes("-fullscreen", not root.attributes("-fullscreen")))
        if cfg["ui"].get("fullscreen"):
            root.attributes("-fullscreen", True)
        root.after(30, self._poll)
        root.after(60, self._anim)
        root.after(500, self._health)

    def maximize(self):
        try:
            self.root.state("zoomed")          # Windows
        except Exception:
            pass

    # ================================================================== layout
    def _style(self):
        st = ttk.Style(self.root)
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure("TCombobox", fieldbackground=PANEL2, background=PANEL2, foreground=TEXT, arrowcolor=TEXT,
                     bordercolor=BORDER, lightcolor=PANEL2, darkcolor=PANEL2, selectbackground=PANEL2)
        st.map("TCombobox", fieldbackground=[("readonly", PANEL2), ("disabled", PANEL)], foreground=[("disabled", DIM)])
        self.root.option_add("*TCombobox*Listbox.background", PANEL2)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*TCombobox*Listbox.font", F["body"])
        st.configure("TSpinbox", fieldbackground=PANEL2, foreground=TEXT, background=PANEL2, arrowcolor=TEXT, bordercolor=BORDER)

    def _build(self):
        r = self.root
        r.grid_columnconfigure(0, weight=1)
        r.grid_rowconfigure(3, weight=1)
        self._build_top()
        tk.Frame(r, bg=ACCENT, height=3).grid(row=1, column=0, sticky="ew")
        self.banner = tk.Label(r, text="", bg=WARN, fg=BG, font=F["h3"], anchor="w", padx=16, pady=5)
        self.banner.grid(row=2, column=0, sticky="ew")
        self.banner.grid_remove()
        main = tk.Frame(r, bg=BG)
        main.grid(row=3, column=0, sticky="nsew", padx=10, pady=10)
        main.grid_columnconfigure(1, weight=1)
        main.grid_columnconfigure(2, weight=0, minsize=470)
        main.grid_rowconfigure(0, weight=1)
        cyc = Panel(main, "Cycle", icon="icon1_white")
        cyc.grid(row=0, column=0, sticky="ns", padx=(0, 10))
        self.stepper = VStepper(cyc.body, STEPS, STEP_ICONS)
        self.stepper.pack(fill="y", expand=True)
        mid = tk.Frame(main, bg=BG)
        mid.grid(row=0, column=1, sticky="nsew", padx=(0, 10))
        self._build_views(mid)
        right = tk.Frame(main, bg=BG, width=470)
        right.grid(row=0, column=2, sticky="nsew")
        right.pack_propagate(False)
        self._build_right(right)

    def _build_top(self):
        top = tk.Frame(self.root, bg=PANEL)
        top.grid(row=0, column=0, sticky="ew")
        H = 78
        logo = brand_photo("eri_horizontal_white", height=42)
        lw = logo.width() if logo else 120
        title_x = 22 + lw + 22
        import tkinter.font as tkfont
        narrow = self.root.winfo_screenwidth() < 1800
        sub = self.cfg['station_name'] if narrow else f"{self.cfg['station_name']}  ·  {self.cfg['line_name']}"
        W = title_x + max(tkfont.Font(font=F["h2"]).measure(tr("AI VISION INSPECTOR")),
                          tkfont.Font(font=F["small"]).measure(tr(sub))) + 24
        if narrow:                                   # 1366-wide screens: logo only, room for the five status lights
            W = 22 + lw + 18
        c = tk.Canvas(top, width=W, height=H, bg=PANEL, highlightthickness=0)
        c.pack(side="left")
        from PIL import ImageTk
        self._hdr_bg = ImageTk.PhotoImage(brand.pattern_strip(W, H, base=brand.DOWNRIVER, opacity=0.16, fade=True, scale=0.32))
        c.create_image(0, 0, image=self._hdr_bg, anchor="nw")
        if logo:
            c.create_image(22, H // 2, image=logo, anchor="w")
        if not narrow:
            c.create_line(title_x - 11, 18, title_x - 11, H - 18, fill=BORDER, width=2)
            c.create_text(title_x, 31, text="AI VISION INSPECTOR", fill=TEXT, font=F["h2"], anchor="w")
            c.create_text(title_x, 55, text=sub, fill=MUTED, font=F["small"], anchor="w")

        self.stop_btn = HButton(top, "STOP", self.stop, color=ERR, fg="#ffffff", font=F["h2"], padx=24, pady=10,
                                icon="stop", icon_size=22)
        self.stop_btn.pack(side="right", padx=(8, 12), pady=8)
        clockf = tk.Frame(top, bg=PANEL)
        clockf.pack(side="right", padx=10)
        self.clock = tk.Label(clockf, text="", bg=PANEL, fg=TEXT, font=F["h2"])
        self.clock.pack(anchor="e")
        self.date = tk.Label(clockf, text="", bg=PANEL, fg=MUTED, font=F["tiny"])
        self.date.pack(anchor="e")
        other = "es" if I18N.LANG == "en" else "en"
        narrow = self.root.winfo_screenwidth() < 1800
        self.lang_btn = HButton(top, other.upper() if narrow else ("ESPAÑOL" if other == "es" else "ENGLISH"),
                                lambda: self.switch_language(other), font=F["h4"], padx=6, pady=6, icon="globe",
                                icon_size=16)
        self.lang_btn.pack(side="right", padx=(0, 8))
        self.mode_btn = HButton(top, "", self.toggle_mode, font=F["h4"], padx=12, pady=6)
        if self.cfg.mode == "normal":                # AUTO / MANUAL only exists with the real PLC + cobot
            self.mode_btn.pack(side="right", padx=8)
        leds = tk.Frame(top, bg=PANEL)
        leds.pack(side="left", fill="y", padx=(10, 0))
        self.led = {}
        for key, title in (("esp", "Turntable"), ("plate", "Plate"), ("cam", "Camera"), ("light", "Light"),
                           ("plc", "PLC")):
            l = Led(leds, title)
            l.pack(side="left", padx=2 if narrow else 6, pady=8)
            self.led[key] = l
        for w in [self.led["esp"]] + list(self.led["esp"].winfo_children()):
            w.bind("<Button-1>", lambda e: self.show_tab("mt"))
            w.configure(cursor="hand2")

    def _build_views(self, mid):
        vp = Panel(mid, "Turntable views", icon="icon3_white")
        vp.pack(fill="both", expand=True)
        self.views_title = vp.head_right
        self.labels_on = False
        self.labels_btn = HButton(vp.head, "", self.toggle_labels, font=F["h4"], padx=10, pady=2, icon="tag",
                                  icon_size=14)
        self.labels_btn.pack(side="right", padx=(0, 12))
        # labels toolbar, shown under the header while LABELS is on: confidence slider (all modes, saved in
        # config.json -> labels.min_conf) and "Include in report" (rate the boxes for the session report)
        self.labels_bar = bar = tk.Frame(vp.body, bg=PANEL)
        tk.Label(bar, text="Min. confidence", bg=PANEL, fg=MUTED, font=F["small"]).pack(side="left", padx=(4, 4))
        self.labels_scale = tk.Scale(bar, from_=25, to=99, orient="horizontal", resolution=1, length=120,
                                     showvalue=False, command=self._labels_slider_moved, bg=ACCENT_LT, fg=TEXT,
                                     troughcolor=BORDER, highlightthickness=0, bd=0, sliderlength=16,
                                     activebackground=ACCENT, width=12, sliderrelief="flat")
        self.labels_scale.set(round(self.labels_min_conf() * 100))
        self.labels_scale.bind("<ButtonRelease-1>", self._labels_slider_saved)
        self.labels_scale.pack(side="left")
        self.rate_var = tk.IntVar(value=0)
        tk.Checkbutton(bar, text=" Include in report", variable=self.rate_var, command=self._rate_toggled, bg=PANEL,
                       fg=TEXT, activebackground=PANEL, activeforeground=TEXT, selectcolor=PANEL2, font=F["small"],
                       cursor="hand2").pack(side="left", padx=(12, 0))
        self.rate_hint = tk.Label(bar, text="", bg=PANEL, fg=WARN, font=F["small"])
        self.rate_hint.pack(side="left", padx=(8, 0))
        grid = tk.Frame(vp.body, bg=PANEL)
        self.views_grid = grid
        grid.pack(fill="both", expand=True)
        for c in range(3):
            grid.grid_columnconfigure(c, weight=1, uniform="t")
            grid.grid_rowconfigure(c, weight=1, uniform="t")
        self.tiles = []
        for i in range(self.N):
            t = Tile(grid, i, (i * self.step) % 360, on_click=self.open_view, width=150, height=110)
            t.grid(row=i // 3, column=i % 3, sticky="nsew", padx=4, pady=4)
            self.tiles.append(t)
        self.verdict = VerdictTile(grid, piece_min=float(self.cfg["ai"].get("piece_min") or 0.70), width=150, height=110)
        self.verdict.grid(row=2, column=2, sticky="nsew", padx=4, pady=4)
        self._paint_labels_btn()

    def _build_right(self, right):
        tabs = tk.Frame(right, bg=BG)
        tabs.pack(fill="x")
        self.tab_btns, self.tab_frames = {}, {}
        host = tk.Frame(right, bg=BG)
        host.pack(fill="both", expand=True, pady=(6, 0))
        host.grid_rowconfigure(0, weight=1)
        host.grid_columnconfigure(0, weight=1)
        for key, label in (("op", "Operation"), ("st", "Statistics"), ("mt", "Configuration"), ("log", "Log")):
            b = HButton(tabs, label.upper(), lambda k=key: self.show_tab(k), font=F["h4"], padx=8, pady=6)
            b.pack(side="left", padx=(0, 3), expand=True, fill="x")
            self.tab_btns[key] = b
            f = tk.Frame(host, bg=BG)
            f.grid(row=0, column=0, sticky="nsew")
            self.tab_frames[key] = f
        self._build_operation(self.tab_frames["op"])
        self._build_stats(self.tab_frames["st"])
        sf = ScrollFrame(self.tab_frames["mt"])
        sf.pack(fill="both", expand=True)
        self._build_maintenance(sf.inner)
        self.logview = LogView(self.tab_frames["log"])
        self.logview.pack(fill="both", expand=True)
        self.show_tab("op")

    def show_tab(self, key):
        self.tab_frames[key].tkraise()
        for k, b in self.tab_btns.items():
            b.set_color(ACCENT if k == key else PANEL2, TEXT if k == key else MUTED)

    def _build_operation(self, f):
        self.card = tk.Frame(f, bg=PANEL2, highlightthickness=2, highlightbackground=BORDER)
        self.card.pack(fill="x")
        self.card_bar = tk.Frame(self.card, bg=DIM, height=6)
        self.card_bar.pack(fill="x")
        tk.Label(self.card, text="CELL STATUS", bg=PANEL2, fg=MUTED, font=F["h4"]).pack(anchor="w", padx=16, pady=(6, 0))
        self.card_hdr = self.card.winfo_children()[-1]
        self.card_title = tk.Label(self.card, text="", bg=PANEL2, fg=TEXT, font=F["h1"])
        self.card_title.pack(anchor="w", padx=16)
        self.card_l1 = tk.Label(self.card, text="", bg=PANEL2, fg=TEXT, font=F["lead"], anchor="w", justify="left", wraplength=400)
        self.card_l1.pack(anchor="w", padx=16, fill="x")
        self.card_l2 = tk.Label(self.card, text="", bg=PANEL2, fg=MUTED, font=F["small"], anchor="w", justify="left", wraplength=400)
        self.card_l2.pack(anchor="w", padx=16, pady=(2, 0), fill="x")
        self.card_l3 = tk.Label(self.card, text="", bg=PANEL2, fg=ACCENT_LT, font=F["h4"], anchor="w", justify="left", wraplength=400)
        self.card_l3.pack(anchor="w", padx=16, pady=(2, 8), fill="x")

        self.action = tk.Frame(f, bg=BG)
        self.action.pack(fill="x", pady=(8, 0))
        idle = Panel(self.action, "Control", icon="icon5_white")
        brow = tk.Frame(idle.body, bg=PANEL)
        brow.pack(fill="x", pady=(2, 0))
        self.start_btn = HButton(brow, "START INSPECTION", lambda: self.start_inspection("operator"),
                                 color=ACCENT, fg="#ffffff", font=F["bigbtn"], pady=12, icon="play", icon_size=22)
        self.start_btn.pack(side="left", fill="both", expand=True)
        self.home_btn = HButton(brow, "HOME", lambda: self.request_motion("h"), font=F["btn"], padx=16, pady=6,
                                icon="home", icon_size=20)
        self.home_btn.pack(side="left", fill="y", padx=(6, 0))
        self.check_btn = HButton(idle.body, "OPEN OPERATOR CHECK", self.open_operator_check, color=WARN,
                                 fg=brand.DOWNRIVER, font=F["btn"], pady=8, icon="warn", icon_size=18)
        self.hint = tk.Label(idle.body, text="", bg=PANEL, fg=MUTED, font=F["body"], justify="left", anchor="nw", wraplength=420)
        self.hint.pack(fill="x", pady=(8, 0))
        self.idle_panel = idle

        tp = tk.Frame(self.action, bg=PANEL, highlightthickness=2, highlightbackground=ACCENT)
        self.task_title = tk.Label(tp, text="", bg=PANEL, fg=TEXT, font=F["h3"], anchor="w")
        self.task_title.pack(fill="x", padx=12, pady=(10, 0))
        self.task_msg = tk.Label(tp, text="", bg=PANEL, fg=MUTED, font=F["body"], justify="left", anchor="nw", wraplength=400)
        self.task_msg.pack(fill="x", padx=12, pady=(4, 8))
        self.task_btn = HButton(tp, "", None, color=ACCENT, fg="#ffffff", font=F["bigbtn"], pady=14, icon="box", icon_size=24)
        self.task_btn.pack(fill="x", padx=12, pady=(0, 12))
        self.task_panel = tp
        self.review_panel = None
        self._show_action(self.idle_panel)

        ev = Panel(f, "AI evidence", right="", icon="icon4_white")
        ev.pack(fill="x", pady=(8, 0))
        self.ev_panel = ev
        self.ev_right = ev.head_right
        row = tk.Frame(ev.body, bg=PANEL)
        row.pack(fill="x")
        row.grid_columnconfigure(0, weight=1)
        row.grid_columnconfigure(1, weight=1)
        lf = tk.Frame(row, bg=PANEL)
        lf.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        if not self.compact:                          # 768-high screens: no room for the caption
            tk.Label(lf, text="Piece type (white line = operator-check limit)", bg=PANEL, fg=MUTED,
                     font=F["tiny"]).pack(anchor="w")
        self.bars = ProbBars(lf, width=200, mark=float(self.cfg["ai"].get("piece_min") or 0.70),
                             row_h=23 if self.compact else 30)
        self.bars.pack(fill="x")
        self.gauge = Gauge(row, 0.5, 0.5, width=200, label="defect probability", zones=False,
                           height=108 if self.compact else 134)
        self.gauge.grid(row=0, column=1, sticky="nsew")
        self.ev_defect = tk.Label(ev.body, text="", bg=PANEL, fg=MUTED, font=F["tiny"] if self.compact else F["small"],
                                  anchor="w", justify="left", wraplength=2000 if self.compact else 400)
        # the model / top-variants line lives in the panel header (it used to push the panel off-screen)

    def _build_stats(self, f):
        p = Panel(f, "This session", icon="icon2_white")
        p.pack(fill="x")
        g = tk.Frame(p.body, bg=PANEL)
        g.pack(fill="x")
        g.grid_columnconfigure(0, weight=1, uniform="k")
        g.grid_columnconfigure(1, weight=1, uniform="k")
        self.kpi = {}
        for n, (key, title, col) in enumerate((("total", "Inspected", TEXT), ("passed", "Passed", OK),
                                                ("rejected", "Rejected", ERR), ("reviews", "Operator checks", WARN),
                                                ("agree", "AI - operator agreement", ACCENT_LT))):
            k = Kpi(g, title, col)
            k.grid(row=n // 2, column=n % 2, sticky="nsew", padx=3, pady=3)
            self.kpi[key] = k
        self.stats_extra = tk.Label(p.body, text="", bg=PANEL, fg=DIM, font=F["small"], anchor="w", justify="left",
                                    wraplength=420)
        self.stats_extra.pack(fill="x", pady=(6, 0))
        ex = Panel(f, "Session report", icon="icon4_white")
        ex.pack(fill="x", pady=(8, 0))
        tk.Label(ex.body, text="A written report of this session: statistics, every inspection, operator checks, "
                               "faults and other noteworthy events. Exporting again overwrites this session's report.",
                 bg=PANEL, fg=MUTED, font=F["small"], justify="left", wraplength=420, anchor="w").pack(fill="x")
        HButton(ex.body, "EXPORT CURRENT SESSION REPORT", self.export_report, color=ACCENT, fg="#ffffff",
                font=F["btn"], pady=10, icon="box", icon_size=18).pack(fill="x", pady=(8, 0))
        self.report_lbl = tk.Label(ex.body, text="", bg=PANEL, fg=DIM, font=F["tiny"], justify="left", wraplength=420,
                                   anchor="w")
        self.report_lbl.pack(fill="x", pady=(4, 0))

    # ---- DEMO only: dataset capture for the labelling / inspection models
    def _build_dataset(self, f):
        b = self._section(f, "Dataset capture (DEMO only)", icon="icon5_white")
        d = self.cfg.data.get("dataset", {})
        self.ds_on = tk.IntVar(value=0)
        tk.Checkbutton(b, text="  Save the 8 photos of every inspection to the dataset", variable=self.ds_on,
                       command=self._ds_changed, bg=PANEL, fg=TEXT, activebackground=PANEL, activeforeground=TEXT,
                       selectcolor=PANEL2, font=F["bodyb"], anchor="w", cursor="hand2").pack(fill="x")
        r = tk.Frame(b, bg=PANEL)
        r.pack(fill="x", pady=(4, 0))
        codes = self._dataset_codes()
        tk.Label(r, text="Piece on the plate", bg=PANEL, fg=MUTED, font=F["small"]).pack(side="left")
        self.ds_variant = tk.StringVar(value=codes[0] if codes else "")
        ttk.Combobox(r, textvariable=self.ds_variant, values=codes, state="readonly", width=7,
                     font=F["body"]).pack(side="left", padx=(4, 8))
        tk.Label(r, text="piece no.", bg=PANEL, fg=MUTED, font=F["small"]).pack(side="left")
        self.ds_copy = tk.IntVar(value=1)
        ttk.Spinbox(r, from_=1, to=99, width=4, textvariable=self.ds_copy).pack(side="left", padx=(4, 8))
        tk.Label(r, text="bg", bg=PANEL, fg=MUTED, font=F["small"]).pack(side="left")
        self.ds_bg = tk.StringVar(value=str(d.get("background", "X")))
        tk.Entry(r, textvariable=self.ds_bg, width=3, font=F["body"], bg=PANEL2, fg=TEXT, insertbackground=TEXT,
                 relief="flat").pack(side="left", padx=(4, 8))
        r = tk.Frame(b, bg=PANEL)
        r.pack(fill="x", pady=(4, 0))
        tk.Label(r, text="use for", bg=PANEL, fg=MUTED, font=F["small"]).pack(side="left")
        self.ds_split = tk.StringVar(value=str(d.get("split", "train")))
        ttk.Combobox(r, textvariable=self.ds_split, values=["train", "test"], state="readonly", width=6,
                     font=F["body"]).pack(side="left", padx=(4, 0))
        tk.Label(r, text="(train = training, test = evaluation only)", bg=PANEL, fg=DIM,
                 font=F["tiny"]).pack(side="left", padx=6)
        tk.Label(b, text="Set the piece BEFORE pressing START: its code and number are what the photos are "
                         "labelled with (e.g. T-OK-4 = correct Top, piece 4). NP = empty plate.",
                 bg=PANEL, fg=DIM, font=F["tiny"], anchor="w", justify="left", wraplength=400).pack(fill="x", pady=(2, 0))
        r = tk.Frame(b, bg=PANEL)
        r.pack(fill="x", pady=(4, 0))
        HButton(r, "OPEN DATASET FOLDER", self.open_dataset, font=F["h4"], padx=10, pady=3).pack(side="left")
        self.ds_lbl = tk.Label(b, text="", bg=PANEL, fg=MUTED, font=F["small"], anchor="w", justify="left",
                               wraplength=400)
        self.ds_lbl.pack(fill="x", pady=(4, 0))
        self._ds_changed()

    def _dataset_codes(self):
        pp = self.ai.pipe
        if pp is not None:
            codes = [c for c in pp.variants if c != "NP"] + (["NP"] if "NP" in pp.variants else [])
            return codes
        return ["T-OK", "T-WS", "T-DW", "T-BX", "T-WC", "M-OK", "M-NS", "M-FS", "M-BS", "M-WC",
                "B-OK", "B-NP", "B-SW", "B-DC", "B-WC", "NP"]

    def _dataset_dir(self):
        p = self.cfg.data.get("dataset", {}).get("folder") or ""
        return self.cfg.resolve(p) if p else self.records.root / "dataset"

    def _ds_changed(self):
        if not hasattr(self, "ds_lbl"):
            return
        on = bool(self.ds_on.get())
        w = getattr(self, "dataset", None)
        self.ds_lbl.configure(
            text=(f"ON - folder {self._dataset_dir()}" if on else "OFF - nothing is saved") +
                 (f"\nSaved this session: {w.saved} inspection(s)" if w and w.saved else ""),
            fg=OK if on else MUTED)

    def open_dataset(self):
        p = self._dataset_dir()
        p.mkdir(parents=True, exist_ok=True)
        self._open_path(p)

    def _maybe_save_dataset(self, i):
        """DEMO only: write the 8 photos of a complete capture (background thread)."""
        if self.cfg.mode != "demo" or not hasattr(self, "ds_on") or not self.ds_on.get():
            return
        from ..dataset import DatasetWriter
        if getattr(self, "dataset", None) is None or self.dataset.root != self._dataset_dir():
            self.dataset = DatasetWriter(self._dataset_dir(), self.ai.pipe.variants if self.ai.pipe else {})
        frames = list(i.frames)
        variant, copy = self.ds_variant.get(), int(self.ds_copy.get() or 1)
        bg, split = self.ds_bg.get(), self.ds_split.get()
        lighting = i.light_at_capture
        notes = f"inspection {i.id}; model {self.ai.name}"
        w = self.dataset

        def work():
            try:
                pid, ses, files = w.save(frames, variant, copy, bg, split, lighting, notes=notes)
                self.events.put(("dataset_saved", i.id, f"{pid} session {ses}: {len(files)} photos", None))
            except Exception as ex:
                self.events.put(("dataset_saved", i.id, None, str(ex)))
        threading.Thread(target=work, name="dataset", daemon=True).start()

    def _section(self, parent, title, icon=None):
        p = Panel(parent, title, icon=icon)
        p.pack(fill="x", pady=(0, 6))
        return p.body

    def _build_maintenance(self, f):
        b = self._section(f, "Turntable (ESP32)", icon="icon4_white")
        r1 = tk.Frame(b, bg=PANEL)
        r1.pack(fill="x")
        self.port_var = tk.StringVar()
        self.port_box = ttk.Combobox(r1, textvariable=self.port_var, state="readonly", width=30, postcommand=self.refresh_ports,
                                     font=F["body"])
        self.port_box.pack(side="left", fill="x", expand=True)
        self.conn_btn = HButton(r1, "CONNECT", self.toggle_esp, font=F["h4"], padx=10, pady=3, color=ACCENT)
        self.conn_btn.pack(side="left", padx=(6, 0))
        tk.Label(b, text="Commands (each one goes through the same safety checks as the main buttons):", bg=PANEL,
                 fg=MUTED, font=F["tiny"], anchor="w", justify="left", wraplength=400).pack(fill="x", pady=(8, 2))
        r2 = tk.Frame(b, bg=PANEL)
        r2.pack(fill="x")
        self.mt_btns = {}
        for cmd, txt, ic in (("g", "g  inspect", "play"), ("h", "h  home", "home"), ("a", "a  jog CCW", "rot_ccw"),
                             ("d", "d  jog CW", "rot_cw")):
            fn = (lambda: self.start_inspection("operator")) if cmd == "g" else (lambda c=cmd: self.request_motion(c))
            bt = HButton(r2, txt, fn, font=F["bodyb"], padx=6, pady=5, icon=ic, icon_size=14)
            k = len(self.mt_btns)
            bt.grid(row=k // 2, column=k % 2, sticky="ew", padx=2, pady=1)
            self.mt_btns[cmd] = bt
        r2.grid_columnconfigure(0, weight=1, uniform="c")
        r2.grid_columnconfigure(1, weight=1, uniform="c")
        HButton(b, "s  stop", self.stop, font=F["bodyb"], padx=6, pady=5, icon="stop", icon_size=14, color=ERR,
                fg="#ffffff").pack(fill="x", padx=2, pady=(4, 0))
        self.mt_plate = tk.Label(b, text="", bg=PANEL, fg=MUTED, font=F["small"], anchor="w", justify="left", wraplength=400)
        self.mt_plate.pack(fill="x", pady=(6, 0))
        tk.Label(b, text="SERIAL MONITOR   >> sent   << received", bg=PANEL, fg=MUTED, font=F["h4"], anchor="w").pack(fill="x", pady=(8, 0))
        self.serial_mon = tk.Text(b, bg=BG, fg=TEXT, relief="flat", font=F["mono"], height=7, state="disabled",
                                  highlightthickness=0)
        self.serial_mon.pack(fill="x")
        self.serial_mon.tag_configure("tx", foreground=ACCENT_LT)
        self.serial_mon.tag_configure("rx", foreground=OK)
        self.serial_mon.tag_configure("txt", foreground=DIM)

        if self.cfg.mode == "demo":
            self._build_dataset(f)
        b = self._section(f, "Overhead light (ESP32 #2)", icon="icon4_white")
        r1 = tk.Frame(b, bg=PANEL)
        r1.pack(fill="x")
        self.light_var = tk.StringVar()
        self.light_box = ttk.Combobox(r1, textvariable=self.light_var, state="readonly", width=30,
                                      postcommand=self.refresh_light_ports, font=F["body"])
        self.light_box.pack(side="left", fill="x", expand=True)
        self.light_conn_btn = HButton(r1, "CONNECT", self.toggle_light_link, font=F["h4"], padx=10, pady=3, color=ACCENT)
        self.light_conn_btn.pack(side="left", padx=(6, 0))
        r2 = tk.Frame(b, bg=PANEL)
        r2.pack(fill="x", pady=(6, 0))
        HButton(r2, "o  LIGHT ON (test)", lambda: self.light_test("o"), font=F["bodyb"], padx=6, pady=5).pack(
            side="left", expand=True, fill="x", padx=2)
        HButton(r2, "f  LIGHT OFF (test)", lambda: self.light_test("f"), font=F["bodyb"], padx=6, pady=5).pack(
            side="left", expand=True, fill="x", padx=2)
        self.light_use = tk.IntVar(value=int(bool(self.cfg["light"].get("use_during_inspection", True))))
        tk.Checkbutton(b, text="  Light ON during the inspection photos", variable=self.light_use,
                       command=self._light_use_changed, bg=PANEL, fg=TEXT, activebackground=PANEL, activeforeground=TEXT,
                       selectcolor=PANEL2, font=F["bodyb"], anchor="w", cursor="hand2").pack(fill="x", pady=(6, 0))
        tk.Label(b, text="Applies to production and DEMO alike. The colour check only works under the lighting its "
                         "reference photos were taken with.", bg=PANEL, fg=DIM, font=F["tiny"], anchor="w",
                 justify="left", wraplength=400).pack(fill="x")
        self.mt_light = tk.Label(b, text="", bg=PANEL, fg=MUTED, font=F["small"], anchor="w", justify="left",
                                 wraplength=400)
        self.mt_light.pack(fill="x", pady=(4, 0))
        tk.Label(b, text="The light should switch and the ESP32 answer ON / OFF (serial monitor above). If the turntable "
                         "reacts instead, the two ports are swapped.", bg=PANEL, fg=DIM, font=F["tiny"], anchor="w",
                 justify="left", wraplength=400).pack(fill="x")

        b = self._section(f, "Camera", icon="icon3_white")
        r = tk.Frame(b, bg=PANEL)
        r.pack(fill="x")
        tk.Label(r, text="Index", bg=PANEL, fg=MUTED, font=F["small"]).pack(side="left")
        self.cam_idx = tk.IntVar(value=int(self.cfg["camera"]["index"]))
        ttk.Spinbox(r, from_=-1, to=9, width=4, textvariable=self.cam_idx).pack(side="left", padx=6)
        HButton(r, "RESTART CAMERA", lambda: self.start_camera(self.cam_idx.get(), save=True), font=F["h4"],
                padx=10, pady=3).pack(side="left")
        tk.Label(r, text="(-1 = simulated)", bg=PANEL, fg=DIM, font=F["tiny"]).pack(side="left", padx=6)
        self.mt_cam = tk.Label(b, text="", bg=PANEL, fg=MUTED, font=F["small"], anchor="w", justify="left", wraplength=400)
        self.mt_cam.pack(fill="x", pady=(4, 0))
        self.mt_lock = tk.Label(b, text="Camera settings: not applied yet", bg=PANEL, fg=MUTED, font=F["small"], anchor="w",
                                justify="left", wraplength=400)
        self.mt_lock.pack(fill="x", pady=(2, 0))
        HButton(b, "CHECK CROP REGION", self.check_crop, font=F["h4"], padx=10, pady=3, icon="box",
                icon_size=14).pack(anchor="w", pady=(6, 0))

        b = self._section(f, "PLC & cobot cell", icon="icon2_white")
        p = self.cfg["plc"]
        if self.cfg.mode == "normal":
            r = tk.Frame(b, bg=PANEL)
            r.pack(fill="x", pady=(0, 4))
            self.plc_host, self.plc_port = tk.StringVar(value=str(p["host"])), tk.StringVar(value=str(p["port"]))
            self.plc_unit = tk.StringVar(value=str(p["unit_id"]))
            for lbl, var, w in (("Ethernet IP", self.plc_host, 15), ("port", self.plc_port, 6), ("unit", self.plc_unit, 4)):
                tk.Label(r, text=lbl, bg=PANEL, fg=MUTED, font=F["small"]).pack(side="left", padx=(0, 3))
                tk.Entry(r, textvariable=var, width=w, font=F["body"], bg=PANEL2, fg=TEXT, insertbackground=TEXT,
                         relief="flat").pack(side="left", padx=(0, 8))
            HButton(b, "SAVE & CONNECT", self.save_plc_address, font=F["h4"], padx=10, pady=3,
                    color=ACCENT).pack(anchor="w", pady=(0, 4))
        self.mt_plc = tk.Label(b, text="", bg=PANEL, fg=MUTED, font=F["small"], anchor="w", justify="left", wraplength=400)
        self.mt_plc.pack(fill="x")
        tk.Label(b, text="Piece codes sent to %MW100: " + ", ".join(f"{k.title()} = {v}" for k, v in P.PIECE_CODES.items()),
                 bg=PANEL, fg=DIM, font=F["tiny"], anchor="w").pack(fill="x")
        if not self.plc_off:
            HButton(b, "RECONNECT PLC", self.restart_plc, font=F["h4"], padx=10, pady=3).pack(anchor="w", pady=(4, 0))

        b = self._section(f, "AI model", icon="icon3_white")
        self.mt_ai = tk.Label(b, text="", bg=PANEL, fg=MUTED, font=F["small"], anchor="w", justify="left", wraplength=400)
        self.mt_ai.pack(fill="x")
        r = tk.Frame(b, bg=PANEL)
        r.pack(fill="x", pady=(4, 0))
        HButton(r, "RELOAD MODEL", self.reload_models, font=F["h4"], padx=10, pady=3).pack(side="left")
        HButton(r, "DATA FOLDER", self.open_data, font=F["h4"], padx=10, pady=3).pack(side="left", padx=6)
        HButton(r, "ABORT CYCLE", self.abort_cycle, font=F["h4"], padx=10, pady=3, color=mix(PANEL, ERR, 0.55)).pack(side="left")

    # ================================================================== helpers
    def _disk_log(self, line):
        """Event log + serial traffic, one file per day in <data_dir>/logs/ (English, for troubleshooting)."""
        try:
            d = self.cfg.resolve(self.cfg["storage"]["data_dir"]) / "logs"
            d.mkdir(parents=True, exist_ok=True)
            with open(d / f"{datetime.now():%Y-%m-%d}.log", "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%H:%M:%S.%f}"[:12] + " " + line + "\n")
        except Exception:
            pass

    def log(self, text, level="info"):
        self.logview.add(tr(text), level)
        self._disk_log(f"{level.upper():5s} {text}")
        if level in ("warn", "error"):
            self.session_events.append((datetime.now().strftime("%H:%M:%S"), level, text))
            del self.session_events[:-500]

    def serial_log(self, direction, text):
        """Serial monitor in CONFIGURATION: >> what the PC sent, << what the ESP32 answered."""
        self._disk_log(f"{direction:5s} {text}")
        m = self.serial_mon
        m.configure(state="normal")
        tag = {"TX": "tx", "RX": "rx"}.get(direction, "txt")
        m.insert("end", time.strftime("%H:%M:%S ") + {"TX": ">> ", "RX": "<< "}.get(direction, "   ") + text + "\n", tag)
        if int(m.index("end-1c").split(".")[0]) > 300:
            m.delete("1.0", "100.0")
        m.see("end")
        m.configure(state="disabled")

    def set_card(self, color, title, l1="", l2="", l3=None):
        neutral = color in (DIM, None)
        color = color or DIM
        bg = PANEL2 if neutral else mix(PANEL, color, 0.2)
        for w in (self.card, self.card_hdr, self.card_title, self.card_l1, self.card_l2, self.card_l3):
            w.configure(bg=bg)
        self.card.configure(highlightbackground=BORDER if neutral else color)
        self.card_bar.configure(bg=ACCENT if neutral else color)
        self.card_title.configure(text=title, fg=TEXT if neutral or color == ACCENT else color)
        self.card_l1.configure(text=l1)
        # long reasons are shortened here (full text: operator pop-up and event log) so the column never overflows
        lim = 130 if self.compact else 170
        self.card_l2.configure(text=l2 if len(tr(l2)) <= lim else tr(l2)[:lim - 1].rsplit(" ", 1)[0] + " …")
        if l3 is not None:
            self.card_l3.configure(text=l3)

    def card_status(self, text):
        self._card_l3_src = text
        self.card_l3.configure(text=text)

    def short(self, idx):
        name = self.types[idx] if idx is not None and 0 <= idx < len(self.types) else "?"
        return name.split()[-1][:8]

    def esp_ok(self):
        return self.esp is not None and self.esp.is_open

    def set_plate(self, name):
        """Single place where the plate state changes. Leaving PARKED while a piece waits = interruption."""
        old, self.plate = self.plate, name
        if name == "FAULT" and old != "FAULT":
            self.stats["faults"] += 1
        i = self.insp
        if i is not None and i.phase in PIECE_WAITING and name != "PARKED" and old == "PARKED":
            self.interrupt(f"turntable left its home position ({PLATE[name][1].lower()})")
        elif i is not None and i.phase in PIECE_WAITING and name not in POST_CAPTURE_OK:
            self.interrupt(f"turntable did not get back home ({PLATE[name][1].lower()})")
        self._sync_plc()

    def _table_state(self):
        if self.insp is not None and self.insp.phase == "interrupted":
            return P.TABLE_FAULT
        return PLATE[self.plate][2]

    def _sync_plc(self):
        """Mirror the turntable state and motion request into the PLC output image."""
        out = self.plc.outputs()
        want = {"pc_table_state": self._table_state(), "pc_motion_req": self.motion_token}
        if any(out[k] != v for k, v in want.items()):
            self.plc.set_outputs(**want)

    @property
    def plc_off(self):
        return self.plc.mode == "off"                # DEMO: the operator does the PLC / cobot steps

    # ================================================================== ESP32 connection
    def refresh_ports(self):
        ports = list_ports(include_sim=self.cfg.mode == "sim")
        self.port_map = {f"{d}  -  {desc}": d for d, desc in ports}
        self.port_box["values"] = list(self.port_map)
        cur = self.esp.port if self.esp else (self.cfg["esp32"]["port"] or guess_esp_port())
        for k, v in self.port_map.items():
            if v == cur:
                self.port_var.set(k)
                break
        else:
            if self.port_var.get() not in self.port_map:
                self.port_var.set("")

    def _autoconnect(self):
        self.refresh_ports()
        self.refresh_light_ports()
        e = self.cfg["esp32"]
        if not e.get("auto_connect", True):
            return
        lport = self.cfg["light"].get("port") or ""
        port = e["port"] or guess_esp_port(exclude=(lport,))
        if port:
            self.esp_connect(port, auto=True)
        else:
            self.log("ESP32 not found automatically - pick its port in CONFIGURATION.", "warn")
        if self.cfg["light"].get("auto_connect", True):
            if lport:
                self.light_connect(lport, auto=True)
            else:
                self.log("Overhead light (ESP32 #2) not set up - pick its port in CONFIGURATION.", "warn")

    def toggle_esp(self):
        if self.esp:
            self.esp_disconnect("Turntable controller disconnected by operator.", manual=True)
        else:
            port = self.port_map.get(self.port_var.get())
            if not port:
                self.log("Pick the ESP32 port first.", "warn")
                return
            self.esp_connect(port)

    def esp_connect(self, port, auto=False):
        if self.light is not None and self.light.port == port:
            self.log(f"{port} is the overhead-light ESP32 - pick the turntable's port.", "error")
            return False
        if self.esp:
            self.esp_disconnect(None, manual=True)
        link = SimESP32(self.events, self.world) if port == SIM_PORT else SerialLink(self.events)
        try:
            link.open(port)
        except Exception as ex:
            msg = str(ex)
            if any(k in msg.lower() for k in ("denied", "busy", "in use", "permission")):
                msg = f"{port} is in use by another program (close Arduino IDE / serial monitor)."
            if not auto or self.esp_want is None:
                self.log(f"Could not open {port}: {msg}", "error")
            return False
        self.esp = link
        self.esp_want = port
        self.esp_busy = None
        self.set_plate("UNKNOWN")
        if port == SIM_PORT:
            self.root.after(1500, lambda: self.request_motion("h", quiet=True))      # simulator: home by itself
        else:
            self.log(f"Turntable controller connected on {port}. Position unknown - press HOME.", "ok")
            self.cfg.set_and_save("esp32", "port", port)
        self.refresh_ports()
        self._refresh_all()
        return True

    def esp_disconnect(self, reason, manual=False, level="warn"):
        if self.esp:
            try:
                self.esp.close()
            except Exception:
                pass
        self.esp = None
        if manual:
            self.esp_want = None
        self._g_wait = None
        self.light_off("turntable disconnected")
        was = self.esp_busy
        self.esp_busy = None
        self.motion_wait = None
        if self.insp and self.insp.phase == "capturing":
            self._abort_capture("turntable controller disconnected")
        if self._post_home is not None:
            self.stepper.set(S_HOME, "error", "disconnected")
            self._post_home = None
            self.reinspect_pending = None
        self.set_plate("OFFLINE")
        if was and was != "g":
            self.stepper_home_state("error", "disconnected")
        if reason:
            self.log(reason, level)
        self._refresh_all()

    # ================================================================== motion (always gated by the PLC)
    def can_motion(self, cmd):
        if not self.esp_ok():
            return False, "Turntable controller (ESP32) not connected."
        if self.esp_busy:
            return False, f"Turntable busy ({BUSY_TEXT[self.esp_busy]}) - only STOP is accepted."
        if self.motion_wait:
            return False, "Waiting for the PLC to confirm the cobot is clear of the turntable."
        i = self.insp
        if i is not None and i.phase in PIECE_WAITING:
            return False, {"analyzing": "AI is analysing - the turntable stays still.",
                           "review": "Waiting for your decision on the current piece.",
                           "ready": "Result ready - waiting for the turntable to be home.",
                           "dispatch": "Handing the result to the PLC.",
                           "unload": "Waiting for the cobot to take the piece out - the turntable stays still."}[i.phase]
        if i is not None and i.phase == "interrupted":
            return False, "Cycle interrupted - remove the piece by hand and press RESOLVE first."
        if not self.plc_off and self.plc_state[0] != "online":
            if self.plc_state[0] == "noprogram":
                return False, "PLC connected but its PROGRAM is not running (PLC in STOP?) - the turntable won't move."
            return False, "PLC offline - the cobot can't be held out, so the turntable won't move."
        if cmd == "g":
            if i is not None and i.phase not in FINISHED:
                return False, "Inspection in progress."
            if self.plate != "HOME" and not (self.plate == "PARKED" and self._reinspect_go):
                return False, "Plate not confirmed at home - press HOME first."
            run, fps, age, res = self.cam.stats() if self.cam else (False, 0, None, None)
            if not run or age is None or age > 2.0:
                return False, "Camera is not delivering images."
            if not self.ai.ready:
                return False, "AI models not loaded (see CONFIGURATION)."
            need = self.ai.required_frame()
            if need and res and tuple(res) != tuple(need):
                return False, (f"Camera gives {res[0]}x{res[1]} but the model's crop needs {need[0]}x{need[1]} frames.")
        return True, ""

    def request_motion(self, cmd, quiet=False, prechecked=False):
        """Step 1 of every move: ask the PLC to keep the cobot out (echo handshake)."""
        ok, why = (True, "") if prechecked else self.can_motion(cmd)
        if not ok:
            if not quiet:
                self.log(why, "warn")
            return False
        if self.plc_off:
            return self._execute(cmd)
        self._token = self._token % 65000 + 1
        self.motion_token = self._token
        intent = {"g": P.TABLE_INSPECTING, "h": P.TABLE_HOMING, "a": P.TABLE_JOGGING, "d": P.TABLE_JOGGING}[cmd]
        ver = self.plc.set_outputs(pc_motion_req=self.motion_token, pc_table_state=intent)
        self.motion_wait = {"cmd": cmd, "token": self.motion_token, "ver": ver, "t": time.monotonic(), "warned": False}
        self.log(f"Asking the PLC to hold the cobot out before {BUSY_TEXT[cmd]}...", "info")
        self._refresh_all()
        return True

    def _execute(self, cmd, light_ready=False):
        """Step 2: the PLC has granted (or there is no PLC) -> send the command.
        'g' first switches the overhead light ON ('o') and waits for its "ON" (or the timeout)."""
        if cmd == "g" and not light_ready and not self.cfg["light"].get("use_during_inspection", True):
            self.light_off("light not used for inspection")
        elif cmd == "g" and not light_ready:
            if self.light is None:
                self.log("Overhead light not connected - inspecting without it (photos may be darker).", "warn")
            else:
                self.esp_busy = cmd                       # nothing else may start meanwhile
                self.busy_since = time.monotonic()
                self.light_state = None
                self.light_cmd("o")
                tok = object()
                self._g_wait = (tok, time.monotonic())
                self.card_status("Overhead light ON...")
                self.root.after(100, lambda: self._g_after_light(tok))
                return True
        if cmd == "h":
            self.light_off("table homing")
        if cmd == "g" and self.insp is not None:
            if not self.cfg["light"].get("use_during_inspection", True):
                self.insp.light_at_capture = "off" if self.light is not None else "default"
            else:
                self.insp.light_at_capture = ("on" if self.light_state == "ON" else "off") if self.light is not None \
                    else "default"
        self.esp_busy = cmd
        self.busy_since = time.monotonic()
        self.timeout_warned = False
        self.set_plate({"g": "ROTATING", "h": "HOMING", "a": "JOG", "d": "JOG"}[cmd])
        try:
            self.esp.write_char(cmd)
            self.serial_log("TX", f"{cmd}   ({BUSY_TEXT[cmd]})")
        except Exception as ex:
            self.esp_disconnect(f"Send to ESP32 failed ({ex}).", level="error")
            return False
        if cmd == "h":
            self.log("Homing the turntable (cobot held out, only STOP accepted).", "info")
            self.stepper_home_state("active", "homing")
        elif cmd in "ad":
            self.log("Jog " + ("CCW" if cmd == "a" else "CW"), "info")
        elif cmd == "g" and self.insp:
            self.stepper.set(S_CAP, "active", f"0/{self.N}")
            self.set_card(ACCENT, f"CAPTURING  0/{self.N}", f"Inspection #{self.insp.id}",
                          "Turntable rotating, one photo per stop.", "")
        self._refresh_all()
        return True

    def _g_after_light(self, tok):
        w = self._g_wait
        if w is None or w[0] is not tok:                  # cancelled (STOP / disconnect)
            return
        waited = time.monotonic() - w[1]
        if self.light_state != "ON" and waited < LIGHT_REPLY_S:
            self.root.after(50, lambda: self._g_after_light(tok))
            return
        if self.light_state == "ON" and waited < LIGHT_SETTLE_S:
            self.root.after(50, lambda: self._g_after_light(tok))
            return
        self._g_wait = None
        if self.light_state != "ON":
            self.log("Overhead light did not answer ON - inspecting anyway (check ESP32 #2).", "warn")
        if self.esp is None:
            self.esp_busy = None
            return
        self._execute("g", light_ready=True)

    # ================================================================== overhead light (ESP32 #2)
    def refresh_light_ports(self):
        ports = list_ports(include_sim=self.cfg.mode == "sim", light=True)
        self.light_port_map = {f"{d}  -  {desc}": d for d, desc in ports}
        self.light_box["values"] = list(self.light_port_map)
        cur = self.light.port if self.light else self.cfg["light"].get("port")
        for k, v in self.light_port_map.items():
            if v == cur:
                self.light_var.set(k)
                break

    def toggle_light_link(self):
        if self.light:
            self.light_disconnect("Overhead light disconnected by operator.", manual=True)
            return
        port = self.light_port_map.get(self.light_var.get()) if hasattr(self, "light_port_map") else None
        if not port:
            self.log("Pick the overhead-light ESP32 port first.", "warn")
            return
        self.light_connect(port)

    def light_connect(self, port, auto=False):
        if self.esp is not None and self.esp.port == port:
            self.log(f"{port} is the TURNTABLE ESP32 - pick the overhead light's port.", "error")
            return False
        if self.light:
            self.light_disconnect(None, manual=True)
        from ..sim import SimLight
        link = SimLight(self.events, self.world) if port == SIM_LIGHT_PORT else \
            SerialLink(self.events, tag="light", tokens=LIGHT_TOKENS)
        try:
            link.open(port)
        except Exception as ex:
            if not auto or self.light_want is None:
                self.log(f"Could not open overhead light on {port}: {ex}", "error")
            return False
        self.light, self.light_want, self.light_state = link, port, None
        self.log(f"Overhead light (ESP32 #2) connected on {port}. Use the LIGHT ON / OFF test buttons to check it.", "ok")
        if port != SIM_LIGHT_PORT:
            self.cfg.set_and_save("light", "port", port)
        if hasattr(self, "light_box"):
            self.refresh_light_ports()
        self.light_cmd("f")                                    # known state: off until an inspection starts
        self._refresh_all()
        return True

    def light_disconnect(self, reason, manual=False, level="warn"):
        if self.light:
            try:
                self.light.close()
            except Exception:
                pass
        self.light, self.light_state, self.light_sent = None, None, None
        if manual:
            self.light_want = None
        if reason:
            self.log(reason, level)
        self._refresh_all()

    def light_cmd(self, ch):
        if self.light is None:
            return False
        try:
            self.light.write_char(ch)
        except Exception as ex:
            self.light_disconnect(f"Send to overhead light failed ({ex}).", level="error")
            return False
        self.light_sent = (ch, time.monotonic())
        self.serial_log("TX", f"[light] {ch}   ({'light ON' if ch == 'o' else 'light OFF'})")
        sent = self.light_sent
        self.root.after(int(LIGHT_REPLY_S * 1000), lambda: self._light_timeout(sent))
        return True

    def _light_timeout(self, sent):
        if self.light_sent is sent:
            self.light_sent = None
            self.log(f"Overhead light did not answer '{sent[0]}' - is the right ESP32 selected?", "warn")

    def light_off(self, why=""):
        if self.light is not None and self.light_state != "OFF":
            self.light_cmd("f")

    def _light_use_changed(self):
        on = bool(self.light_use.get())
        self.cfg.set_and_save("light", "use_during_inspection", on)
        self.log("Overhead light will be " + ("ON" if on else "OFF") + " during the inspection photos.", "info")

    def light_test(self, ch):
        if self.esp_busy == "g" or self._g_wait:
            self.log("Not during an inspection.", "warn")
            return
        if self.light is None:
            self.log("Overhead light not connected.", "warn")
            return
        self.light_cmd(ch)

    def on_light_token(self, tok):
        self.serial_log("RX", f"[light] {tok}")
        self.light_state = tok
        self.light_sent = None
        self._refresh_all()

    def _release_motion(self):
        self.motion_token = 0
        self._sync_plc()

    def stop(self):
        """STOP is never blocked by anything."""
        sent = False
        if self.esp is not None:
            try:
                self.esp.write_char("s")
                self.serial_log("TX", "s   (stop)")
                sent = True
            except Exception:
                pass
        if self._g_wait is not None:
            self._g_wait = None
        self.light_off("stop")
        if self.motion_wait:
            self.log("Motion request cancelled.", "warn")
            self.motion_wait = None
            if not self.esp_busy:
                self._release_motion()
                self.home_for = None
        was = self.esp_busy
        self.esp_busy = None
        self.stats["stops"] += 1
        if was is not None:
            if self.insp and self.insp.phase == "capturing":
                self._abort_capture("STOP pressed")
            if was in ("h", "ret"):
                self.stepper_home_state("error", "stopped")
                if self._post_home is not None:
                    self.stepper.set(S_HOME, "error", "stopped")
                self._post_home = None
                self.reinspect_pending = None
            self.set_plate("STOPPED")         # token stays asserted: cobot keeps out
        self.log("STOP pressed" + (" - ESP32 told to stop." if sent else " (ESP32 not connected).")
                 + (" Plate position unknown: press HOME before continuing." if was else ""), "error")
        self._refresh_all()

    def on_plc_regs(self, regs, ver):
        self.plc_regs, self.plc_ver = regs, ver
        mw = self.motion_wait
        if mw and ver >= mw["ver"] and regs.get("plc_motion_grant") == mw["token"]:
            self.motion_wait = None
            self.log("PLC: cobot clear - turntable may move.", "ok")
            self._execute(mw["cmd"])
        i = self.insp
        if i is not None and i.phase == "dispatch" and regs.get("plc_ack_seq") == i.seq:
            self._on_result_acked("acknowledged")
        if i is not None and i.phase == "unload" and regs.get("plc_unload_seq") == i.seq:
            self.log("PLC: plate empty confirmed, cell clear." if i.final_result == "EMPTY" else
                     "PLC: cobot has taken the piece out and is clear.", "ok")
            self.piece_removed()
        req = regs.get("plc_request_seq")
        if self.last_req is None:
            self.last_req = req
        elif req != self.last_req:
            self.last_req = req
            self.log("PLC: new piece on the turntable." + ("" if self.auto_mode else " MANUAL mode - press START."), "info")
            if self.auto_mode:
                self.pending_request = True

    def on_token(self, tok, t):
        b = self.esp_busy
        i = self.insp
        if tok == "K":
            if b == "g" and i is not None and i.phase == "capturing":
                i.shots += 1
                idx = i.shots - 1
                self.saver.add(i.id, idx, t, i.folder / Records.view_name(idx, self.step))
                self.tiles[idx].state_txt = "capturing"
                self.tiles[idx].redraw()
                self.stepper.set(S_CAP, "active", f"{i.shots}/{self.N}")
                self.set_card(ACCENT, f"CAPTURING  {i.shots}/{self.N}", f"Inspection #{i.id}",
                              "Turntable rotating, one photo per stop.", "")
                if i.shots >= self.N:          # all photos taken: the plate now returns home, cobot still held out
                    self._start_return(i)
                    self._capture_finished(True)
                    self._refresh_all()
            else:
                self._unexpected(tok)
            return
        if b == "ret":
            self._on_return_token(tok)
            return
        if b == "g" and tok in ("AF", "AT"):
            self._g_refused(tok)
            return
        done = {"g": {"E"}, "h": {"HOK", "E"}, "a": {"AT", "AF", "E"}, "d": {"AT", "AF", "E"}}
        if b is None or tok not in done[b]:
            self._unexpected(tok)
            return
        self.esp_busy = None
        if b == "g":                                         # E during the sequence
            self.set_plate("FAULT")
            self.log("ESP32 reported an error during the inspection sequence - manual intervention needed.", "error")
            self._capture_finished(False)
        elif b == "h":
            if self._post_home is not None and i is not None and i.id == self._post_home:
                if tok == "HOK":
                    self._home_reached("homing finished, HOK")
                else:
                    self._post_home = None
                    self.reinspect_pending = None
                    self.log("HOMING FAILED after the inspection - nothing is sent to the PLC. Manual intervention "
                             "needed; the cobot stays blocked.", "error")
                    self.stepper.set(S_HOME, "error", "failed")
                    self.home_for = None
                    self.set_plate("FAULT")
                self._refresh_all()
                return
            if tok == "HOK":
                self.set_plate("HOME")
                if self.reinspect_pending:
                    att, self.reinspect_pending = self.reinspect_pending, None
                    self.log("Home reached - re-inspecting the same piece (the cobot stays out).", "info")
                    self.esp_busy = None
                    if not self.start_inspection("re-inspect", attempt=att):
                        self._release_motion()
                    self._refresh_all()
                    return
                self._release_motion()
                self.log("Home reached. The cobot may load the next piece.", "ok")
                self.stepper_home_state("done", "home")
            else:
                self.set_plate("FAULT")
                self.reinspect_pending = None
                self.log("HOMING FAILED - manual intervention needed. The cobot stays blocked.", "error")
                self.stepper_home_state("error", "failed")
        else:
            if tok == "AT":
                self.set_plate("HOME")
                self._release_motion()
                self.log("Jog done: aligned with home.", "ok")
            elif tok == "AF":
                self.set_plate("NOT_ALIGNED")
                self._release_motion()
                self.log("Jog done: not aligned with home.", "warn")
            else:
                self.set_plate("FAULT")
                self.log("Jog ERROR reported by ESP32.", "error")
        self._refresh_all()

    # ---- after the 8 photos the plate goes back home BEFORE the PLC gets the result
    def _start_return(self, i):
        """Called at the 8th K. The motion request stays asserted, so the cobot stays out while the plate moves."""
        self._post_home = i.id
        self.home_for = i.id
        self.stepper.set(S_HOME, "active", "spin back")
        self.esp_busy = "ret"
        self.busy_since = time.monotonic()
        self.timeout_warned = False
        self.set_plate("RETURNING")
        self.log("8 photos taken - plate spinning back CCW (cobot held out).", "info")
        self.root.after(SPIN_BACK_TIMEOUT_S * 1000, lambda: self._return_timeout(i.id, SPIN_BACK_TIMEOUT_S))

    def _return_timeout(self, iid, t):
        if self.esp_busy == "ret" and self._post_home == iid:
            self._post_capture_home(f"No end-of-sequence line end from the turntable {t:.0f} s after the photos")

    def _on_return_token(self, tok):
        if tok == "E":
            self.esp_busy = None
            self._post_home = None
            self.reinspect_pending = None
            self.stepper.set(S_HOME, "error", "ESP32 error")
            self.home_for = None
            self.log("ESP32 reported an error while spinning back - nothing is sent to the PLC.", "error")
            self.set_plate("FAULT")
        else:
            self._unexpected(tok)
        self._refresh_all()

    def on_eol(self):
        """Line end from the turntable. After the 8th K it means: the firmware's spin back has finished
        (Serial.println() at the end of runStepSequence). The firmware never reports the home state itself,
        so the PC now probes it with 'h' and waits for HOK."""
        if self.esp_busy != "ret":
            return
        self.serial_log("RX", "(end of line: spin back finished)")
        self._post_capture_home("Spin back finished")

    def _post_capture_home(self, why):
        """Plate not confirmed home: run the homing sequence (the PLC grant is still held)."""
        self.log(f"{why} - running the homing sequence before telling the PLC.", "warn" if why.startswith("No ")
                 else "info")
        self.timeout_warned = False
        self.esp_busy = None
        self.stepper.set(S_HOME, "active", "homing")
        if not self._execute("h"):
            self._post_home = None

    def _home_reached(self, how):
        """Plate confirmed home with the piece on it. Only now may the result go to the PLC."""
        i = self.insp
        self.esp_busy = None
        self._post_home = None
        self.home_for = None
        self.set_plate("PARKED")                    # table state 3: stopped with the piece (at home)
        self._release_motion()
        self.stepper.set(S_HOME, "done", "home")
        if i is None or i.phase == "interrupted" or self.reinspect_pending:
            self.log(f"Turntable home ({how}).", "ok")
            if i is not None and self.reinspect_pending:
                self._start_reinspect()
            return
        self.log(f"Turntable home ({how}). The result can now be sent to the PLC.", "ok")
        i.table_home = True
        if self.reinspect_pending:
            self._start_reinspect()
        elif i.pending_dispatch and i.phase == "ready":
            i.pending_dispatch = False
            self.dispatch()

    def _start_reinspect(self):
        att, self.reinspect_pending = self.reinspect_pending, None
        self.log("Plate home - re-inspecting the same piece (the cobot stays out).", "info")
        self._reinspect_go = True
        try:
            ok = self.start_inspection("re-inspect", attempt=att)
        finally:
            self._reinspect_go = False
        if not ok:
            self.log("Re-inspection could not start - press START again.", "warn")
        self._refresh_all()

    def _g_refused(self, tok):
        """The ESP32 checks the plate position on every 'g'. Not aligned -> it answers AF and does nothing."""
        i = self.insp
        self.esp_busy = None
        self._g_wait = None
        self.light_off("inspection refused")
        self.set_plate("NOT_ALIGNED")
        self._release_motion()
        self.log(f"Turntable refused the inspection ('{tok}'): the plate is not aligned with home. "
                 "Nothing was photographed or sent to the PLC. Press HOME, then START again.", "warn")
        if i is not None and i.phase == "capturing":
            i.set_phase("aborted")
            i.interrupt_reason = "plate not aligned (ESP32 answered AF to 'g')"
            self.stats["incomplete"] += 1
            self._session_row(i, "refused: plate not aligned")
            self.stepper.set(S_CAP, "error", "not aligned")
            self.verdict.set(color=WARN, title="NOT ALIGNED", piece="", piece_conf=None, variant="",
                             variant_conf=None, note="Press HOME, then START.")
            self.set_card(WARN, "PLATE NOT ALIGNED", "The turntable did not start: the plate is not at home.",
                          "Nothing was sent to the PLC. Press HOME, then START the inspection again.", "")
        self._refresh_all()

    def _unexpected(self, tok):
        """A token nobody asked for. Moving tokens while the table should be still = alarm."""
        if self.plate in ("HOME", "PARKED", "NOT_ALIGNED") and tok in ("HOK", "AT", "AF", "E", "K"):
            self.log(f"ESP32 sent '{tok}' without being asked - it may have moved on its own "
                     "(old firmware that homes after the sequence?). Position is now UNKNOWN.", "error")
            self.set_plate("FAULT" if tok == "E" else "UNKNOWN")
        else:
            self.log(f"ESP32: {tok} (unsolicited - ignored)", "muted")

    def stepper_home_state(self, state, sub):
        if self.home_for is not None and self.insp is not None and self.insp.id == self.home_for:
            self.stepper.set(S_HOME, state, sub)
            if state == "done":
                prev = getattr(self, "_card_l3_src", "") or ""
                self.card_status(prev.replace("Homing the turntable...", "").rstrip(" ·") +
                                 (" · " if prev.strip() else "") + "Turntable home - ready for the next piece.")
            if state in ("done", "error"):
                self.home_for = None

    # ================================================================== inspection cycle
    def start_inspection(self, trigger, attempt=1):
        ok, why = self.can_motion("g")
        if not ok:
            self.log(why, "warn")
            return False
        if self.cfg.mode == "sim" and trigger == "operator" and not self._sim_pick_photos():
            return False
        iid = self.records.next_id()
        i = Inspection(iid, self.records.folder_for(iid), self.N, trigger, attempt=attempt)
        self.insp = i
        self.home_for = None
        self.close_viewer()
        self._close_operator_check()
        self._reset_views()
        self.verdict.clear("CAPTURING", "Turntable rotating, one photo per stop.")
        self.close_review()
        self.stepper.set(S_LOAD, "done", {"PLC": "by PLC", "re-inspect": f"re-inspect #{attempt - 1}"}.get(trigger, "manual"))
        self.stepper.set(S_CAP, "active", "cell check")
        self._update_rate_hint()
        self.set_card(ACCENT, "CELL CHECK", f"Inspection #{iid}",
                      "Making sure the cobot is clear before the turntable moves.", "")
        if not self.request_motion("g", prechecked=True):
            i.set_phase("aborted")
            self.stepper.set(S_CAP, "error", "not started")
            self.set_card(ERR, "NOT STARTED", "The turntable did not accept the command.", "", "")
            return False
        self.log(f"Inspection #{iid} started ({trigger}" + (f", attempt {attempt}" if attempt > 1 else "") + ").", "info")
        self._refresh_all()
        return True

    def _sim_pick_photos(self):
        """SIMULATOR: the operator chooses the 8 photos of one piece; they become the piece on the turntable."""
        from tkinter import filedialog
        paths = filedialog.askopenfilenames(
            parent=self.root, title=tr("Choose the 8 photos of one piece (view 1 = 0°, view 8 = 315°)"),
            filetypes=[(tr("Photos"), "*.jpg *.jpeg *.png *.bmp"), (tr("All files"), "*.*")])
        if not paths:
            return False
        if len(paths) != self.N:
            self.log(f"Choose exactly {self.N} photos ({len(paths)} chosen).", "warn")
            return False
        import re
        paths = sorted(paths, key=lambda p: [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", Path(p).name)])
        need = self.ai.required_frame() or (1920, 1080)
        imgs = []
        for p in paths:
            img = cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_COLOR)
            if img is None:
                self.log(f"Not an image: {Path(p).name}", "error")
                return False
            if (img.shape[1], img.shape[0]) != tuple(need):
                self.log(f"{Path(p).name} is {img.shape[1]}x{img.shape[0]}; the model needs {need[0]}x{need[1]} "
                         "photos from the station camera.", "error")
                return False
            imgs.append(img)
        self.world.load_piece(imgs)
        self.log("Simulated piece = " + ", ".join(Path(p).name for p in paths) + " (in this order, 0° to 315°).", "info")
        return True

    def _reset_views(self):
        self.stepper.reset()
        for t in self.tiles:
            t.clear()
        self.bars.set([])
        self.gauge.set(None)
        self.ev_defect.configure(text="")
        self.ev_right.configure(text="")

    def _abort_capture(self, why):
        self.light_off("capture aborted")
        i = self.insp
        i.set_phase("aborted")
        self.stats["interrupted"] += 1
        i.interrupt_reason = why
        self._session_row(i, "aborted during capture")
        self.stepper.set(S_CAP, "error", why[:18])
        for t in self.tiles:
            t.scan = False
        self.verdict.set(color=ERR, title="NO RESULT", piece="", piece_conf=None, variant="", variant_conf=None,
                         note=f"Stopped: {why}.")
        self.set_card(ERR, "ABORTED", f"Inspection #{i.id} stopped: {why}.",
                      "Nothing was sent to the PLC. HOME the plate, then run the inspection again.", "")

    def _capture_finished(self, ok):
        i = self.insp
        if i is None or i.phase != "capturing":
            return
        i.capture_done = True
        if not ok or i.shots < self.N:
            self.light_off("capture incomplete")
            i.set_phase("incomplete")
            self.stats["incomplete"] += 1
            i.interrupt_reason = f"only {i.shots}/{self.N} photos"
            self._session_row(i, "incomplete capture")
            self.stepper.set(S_CAP, "error", f"{i.shots}/{self.N}")
            self.verdict.set(color=ERR, title="NO RESULT", piece="", piece_conf=None, variant="", variant_conf=None,
                             note="Capture incomplete.")
            self.set_card(ERR, "INCOMPLETE", f"Only {i.shots} of {self.N} photos were taken.",
                          "Nothing was sent to the PLC. Check the turntable, HOME it and run the inspection again.", "")
            return
        self.stepper.set(S_CAP, "done", f"{self.N}/{self.N}")
        iid = i.id
        self.root.after(5000, lambda: self._light_fallback(iid))   # safety: never leave the light on
        self._maybe_analyze()

    def _light_fallback(self, iid):
        if self.insp is not None and self.insp.id == iid and self.esp_busy != "g" and not self._g_wait:
            self.light_off("fallback after capture")

    def on_frame(self, insp_id, idx, frame, err):
        i = self.insp
        if i is None or i.id != insp_id:
            return
        if frame is None:
            i.failed[idx] = err or "failed"
            self.tiles[idx].state_txt = "camera failed"
            self.tiles[idx].redraw()
            self.log(f"View {idx + 1}: photo FAILED ({err}).", "error")
        else:
            i.frames[idx] = frame
            crop = frame                              # the tiles show the whole frame
            s = min(1.0, 720 / crop.shape[1])
            i.disp[idx] = cv2.resize(crop, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else crop
            if i.phase in ("capturing", "analyzing"):
                self.tiles[idx].set_image(i.disp[idx])
            if err:
                self.log(f"View {idx + 1}: {err}", "warn")
        self._maybe_analyze()

    def _maybe_analyze(self):
        i = self.insp
        if i is None or i.phase != "capturing" or not i.capture_done:
            return
        if any(f is None and e is None for f, e in zip(i.frames, i.failed)):
            return
        self.light_off("8th photo stored")              # only now: the 8th photo is really taken
        if any(i.failed):
            bad = [str(k + 1) for k, e in enumerate(i.failed) if e]
            i.set_phase("incomplete")
            self.stats["incomplete"] += 1
            i.interrupt_reason = f"camera failed on view(s) {', '.join(bad)}"
            self._session_row(i, "camera error")
            self.stepper.set(S_CAP, "error", "camera")
            self.set_card(ERR, "CAMERA ERROR", f"Photo(s) {', '.join(bad)} could not be taken.",
                          "Nothing was sent to the PLC. Check the camera, HOME and run the inspection again.", "")
            return
        i.set_phase("analyzing")
        self._maybe_save_dataset(i)
        self.stepper.set(S_TYPE, "active", "")
        self.verdict.clear("ANALYSING", f"{self.N} views, one batch on the CPU")
        self.set_card(ACCENT, "AI ANALYSING", f"Inspection #{i.id}  ·  {self.N} views",
                      "Identifying the piece, then scanning every view for defects.", "")
        frames, iid = list(i.frames), i.id

        def work():
            try:
                res = self.ai.analyze(frames, progress=lambda st, k: self.events.put(("ai_progress", iid, st, k)))
                self.events.put(("ai_result", iid, res))      # the verdict never waits for the labels
                if self.labels_on and self.ai.has_labels():
                    self.events.put(("ai_labels", iid, self.ai.detect_labels(frames, res), None))
            except Exception as ex:
                self.events.put(("ai_error", iid, f"{ex}\n{traceback.format_exc()}"))
        self._ai_thread = threading.Thread(target=work, name="ai", daemon=True)
        self._ai_thread.start()

    def on_ai_progress(self, iid, stage, k):
        if not self.insp or self.insp.id != iid:
            return
        self.scan_all = stage == "batch"
        for j, t in enumerate(self.tiles):
            t.scan = (j == k) if not self.scan_all else False
        if stage == "batch":
            self.stepper.set(S_TYPE, "active", f"{self.N} views, 1 batch")
            self.stepper.set(S_DEF, "active", "same pass")
            return
        if stage == "type":
            self.stepper.set(S_TYPE, "active", f"view {k + 1}/{self.N}")
        else:
            if self.stepper.states[S_TYPE] == "active":
                self.stepper.set(S_TYPE, "done")
            self.stepper.set(S_DEF, "active", f"view {k + 1}/{self.N}")

    def on_ai_result(self, iid, r):
        i = self.insp
        if i is None or i.id != iid or i.phase != "analyzing":
            return
        i.result = r
        self.scan_all = False
        lo, hi = 0.4, 0.6                     # per-view tile highlight: suspect >= 40 %, defect >= 60 %
        for t in self.tiles:
            t.scan = False
        if r.empty:
            self.stepper.set(S_TYPE, "warn", f"EMPTY? {r.empty_prob:.0%}")
            self.stepper.set(S_DEF, "skip", "no piece?")
        else:
            self.stepper.set(S_TYPE, "warn" if r.piece_check else "done", f"{self.short(r.type_idx)} {r.type_conf:.0%}")
            self.stepper.set(S_DEF, "warn" if r.uncertain else ("error" if r.variant_flags else "done"),
                             f"{r.variant} {r.variant_conf:.0%}")
        show_flags = r.verdict == "REJECT" or (r.verdict == "REVIEW" and r.suggestion == "REJECT")
        for k, t in enumerate(self.tiles):
            vc, vp = r.view_variant[k]
            t.type_txt = f"{vc} {vp:.0%}"
            t.score = p = r.view_defect[k]
            t.flag = ("strong" if p >= hi else "flag" if p >= lo else "none") if show_flags else "none"
            if i.disp[k] is not None and t.img is None:
                t.img = i.disp[k]
            t.redraw()
        rows = [(n, p) for n, p in zip(self.types, r.type_probs)]
        if self.ai.pipe is not None and self.ai.pipe.none_classes:
            rows.append(("No piece", r.empty_prob))
        self.bars.set(rows, len(self.types) if r.empty else r.type_idx)
        self.gauge.set(r.defect_score)
        self.ev_right.configure(text=f"model {self.ai.name}  ·  {r.timings['total_ms']:.0f} ms on CPU")
        flagged = [k + 1 for k in r.flagged]
        dline = "Top variants: " + "  ·  ".join(f"{c} {p:.0%}" for c, p in r.top)
        if r.notes:
            dline += "\n" + " ".join(r.notes)
        self.ev_defect.configure(text=dline)
        self.log(f"AI #{i.id}: {r.variant} ({r.variant_conf:.0%}) = {r.type_name}, {r.variant_desc}"
                 + f" -> {'UNCERTAIN' if r.uncertain else r.verdict}"
                 + (f" (suggests {r.suggestion})" if r.verdict == "REVIEW" else "") + f"  [{r.timings['total_ms']:.0f} ms]", "ai")
        notes = list(r.notes)
        if r.uncertain:
            notes.insert(0, f"Low defect-type confidence ({r.variant_conf:.0%}) - the result still goes ahead.")
        note = ("\n" + " ".join(notes)) if notes else ""
        if r.verdict == "PASS":
            self.set_card(OK, "PASS", f"{r.type_name}  ·  correct ({r.variant})",
                          f"Piece type {r.type_conf:.0%}  ·  variant {r.variant_conf:.0%}" + note, "")
        elif r.verdict == "REJECT":
            self.set_card(ERR, "REJECT", f"{r.type_name}  ·  {r.defect_name}",
                          f"Piece type {r.type_conf:.0%}  ·  variant {r.variant_conf:.0%}  ·  "
                          f"evidence in view(s) {', '.join(map(str, flagged))}" + note, "")
        self._verdict_from_result(r)
        if r.verdict != "REVIEW":
            self.stepper.set(S_DEC, "done" if r.verdict == "PASS" else "error", f"AI: {r.verdict}")
            self.decide(r.type_idx, r.verdict, "AI")
        else:
            self.open_review(r)

    # ---- re-inspection of the same piece (piece stays on the table, cobot stays out)
    def reinspect(self, auto=False):
        i = self.insp
        if i is None or i.phase not in ("analyzing", "review"):
            return
        i.final_result, i.source = "RE-INSPECT", ("AI" if auto else "OPERATOR")
        i.plc_note = "not sent - re-inspected"
        i.cycle_s = time.monotonic() - i.started
        i.set_phase("aborted")
        self.records.finish(i, self.types, self.ai.name)
        self.stats["reinspected"] += 1
        self._session_row(i, "re-inspected")
        self.close_review()
        self.stepper.set(S_DEC, "warn", "re-inspect")
        self.verdict.clear("RE-INSPECTING")
        self.set_card(ACCENT, "RE-INSPECTING", f"Inspection #{i.id} is being repeated.",
                      "Taking all 8 photos again once the plate is home.", "")
        self.reinspect_pending = i.attempt + 1
        if self._post_home == i.id:
            self.log("Re-inspection starts as soon as the plate is home.", "info")
        elif self.plate == "PARKED" and not self.esp_busy:
            self._start_reinspect()
        else:
            self.reinspect_pending = None
            self.log("Re-inspection could not start - press HOME, then START.", "warn")
        self._refresh_all()

    def on_ai_error(self, iid, msg):
        i = self.insp
        if i is None or i.id != iid:
            return
        i.set_phase("error")
        self.stats["incomplete"] += 1
        i.interrupt_reason = "AI error: " + msg.splitlines()[0][:120]
        self._session_row(i, "AI error")
        for t in self.tiles:
            t.scan = False
        self.stepper.set(S_TYPE, "error", "AI error")
        self.verdict.set(color=ERR, title="AI ERROR", piece="", piece_conf=None, variant="", variant_conf=None,
                         note=msg.splitlines()[0][:120])
        self.set_card(ERR, "AI ERROR", "The model could not evaluate this piece.", msg.splitlines()[0][:200],
                      "Nothing was sent to the PLC.")
        self.log("AI error: " + msg, "error")

    # ---- verdict tile (9th cell of the grid)
    def _verdict_from_result(self, r):
        if r.empty:
            self.verdict.set(color=WARN, title="EMPTY PLATE?", piece="No piece", piece_conf=r.empty_prob,
                             variant="the operator must confirm", variant_conf=None, note="")
            return
        if r.verdict == "REVIEW":
            col, title = WARN, "OPERATOR CHECK"
        else:
            col, title = (OK, "PASS") if r.verdict == "PASS" else (ERR, "REJECT")
        flags = ", ".join(f.replace("_", " ") for f in r.variant_flags)
        variant = (f"{r.variant} + WRONG COLOUR" if r.colour_wrong else
                   f"{r.variant} - {r.variant_desc}" + (f"  ({flags})" if flags and len(r.variant_desc) < 18 else ""))
        note = "Low defect-type confidence" if r.uncertain else ""
        if r.colour is None and self.ai.pipe and self.ai.pipe.colour_cfg:
            note = (note + "  ·  " if note else "") + "colour check not active"
        self.verdict.set(color=col, title=title, piece=r.type_name, piece_conf=r.type_conf, variant=variant,
                         variant_conf=r.variant_conf, note=note)

    # ---- operator check (pop-up window)
    def open_review(self, r):
        i = self.insp
        i.set_phase("review")
        self.stepper.set(S_DEC, "active", "operator")
        self.set_card(WARN, "OPERATOR CHECK", "Waiting for the operator's decision.",
                      "; ".join(r.reasons) if r.reasons else f"{r.verdict} - configured to ask for confirmation.", "")
        self.open_operator_check()
        self._refresh_all()
        try:
            self.root.bell()
        except Exception:
            pass

    def open_operator_check(self):
        i = self.insp
        if i is None or i.phase != "review":
            return
        if self.op_check is not None and self.op_check.winfo_exists():
            self.op_check.lift()
            return
        r = i.result
        piece_part = (f"AI piece type: {r.type_name} at {r.type_conf:.0%}" if r else "")
        if r and r.empty:
            piece_part = (f"AI: the plate looks EMPTY ({r.empty_prob:.0%}). Best real piece type: {r.type_name} "
                          f"at {r.type_conf:.0%}. Choose NO PIECE only after looking at the turntable.")
        elif r:
            piece_part += f"  ·  best variant {r.variant} ({r.variant_desc}) at {r.variant_conf:.0%}"
        reason = ("Why: " + "; ".join(r.reasons) + ".\n" if r and r.reasons else "") + piece_part + \
            "\nThe piece type you choose is sent to the PLC (it sets the cobot's pick height)."
        self.op_check = OperatorCheck(
            self.root, f"Inspection #{i.id}: decide the piece type and the result", reason, self.types,
            r.type_probs if r else [0] * len(self.types), list(i.disp), self._operator_decided,
            self._operator_reinspect, self.open_view, self.stop, CONFIRM_ARM_S,
            locked="REJECT" if r is not None and r.colour_wrong else None,
            empty_prob=r.empty_prob if r is not None and self.ai.pipe and self.ai.pipe.none_classes else None,
            ai_empty=bool(r is not None and r.empty),
            ai_type=(f"{r.type_name} {r.type_conf:.0%}" if r is not None else None))

    def _close_operator_check(self):
        if self.op_check is not None:
            try:
                self.op_check.destroy()
            except Exception:
                pass
        self.op_check = None

    def _operator_decided(self, type_idx, result):
        i = self.insp
        self.op_check = None
        if i is None or i.phase != "review":
            return
        r = i.result
        ai_said = ("EMPTY" if r is not None and getattr(r, "empty", False)
                   else f"{r.suggestion} ({r.type_name})" if r is not None else "-")
        if result == "EMPTY":
            self.stepper.set(S_DEC, "warn", "operator: EMPTY")
            self.verdict.set(color=WARN, title="PLATE EMPTY", piece="No piece", piece_conf=None,
                             variant="confirmed by the operator", variant_conf=None, note=f"AI suggested {ai_said}")
            self.set_card(WARN, "PLATE EMPTY", "Confirmed by the operator - nothing to sort",
                          f"AI suggested {ai_said}. The PLC is told the plate is free.", "")
            self.log(f"#{i.id}: operator CONFIRMED THE PLATE IS EMPTY (AI suggested {ai_said}).", "warn")
            self.decide(None, "EMPTY", "OPERATOR")
            return
        name = self.types[type_idx]
        self.stepper.set(S_DEC, "done" if result == "PASS" else "error", f"operator: {result}")
        self.verdict.set(color=OK if result == "PASS" else ERR, title=result, piece=name, piece_conf=None,
                         note=f"Decided by the operator · AI suggested {ai_said}")
        self.set_card(OK if result == "PASS" else ERR, result, f"{name}  ·  decided by the operator",
                      f"AI suggested {ai_said}.", "")
        self.decide(type_idx, result, "OPERATOR")

    def _operator_reinspect(self):
        i = self.insp
        if i is not None and i.phase == "review":
            self._close_operator_check()
            self.log(f"Operator asked to re-inspect #{i.id}.", "info")
            self.reinspect(auto=False)

    def _show_action(self, panel):
        for p in (self.idle_panel, self.task_panel):
            if p is not panel:
                p.pack_forget()
        if not panel.winfo_ismapped():
            panel.pack(fill="x")

    def close_review(self):
        self._show_action(self.idle_panel)

    def decide(self, type_idx, result, source):
        i = self.insp
        if result == "PASS" and i.result is not None and getattr(i.result, "colour_wrong", False):
            result = "REJECT"                                       # wrong colour = defect, full stop
            cs = getattr(i.result, "colour", None)
            self.log(f"#{i.id}: wrong colour - result forced to REJECT (overhead light {i.light_at_capture.upper()} "
                     "during the photos" + (f", colour score {cs[0]:.3f} > limit {cs[1]:.3f}" if cs else "") + ").",
                     "warn")
        i.final_type, i.final_result, i.source = type_idx, result, source
        if source == "OPERATOR" and i.result is not None:
            ai_empty = bool(getattr(i.result, "empty", False))
            i.agrees_type = (type_idx is None) if ai_empty else (type_idx == i.result.type_idx)
            i.agrees_result = result == i.result.suggestion
            i.agrees = i.agrees_type and i.agrees_result
            if ai_empty and result != "EMPTY":
                self.log(f"#{i.id}: the AI thought the plate was EMPTY but the operator found a "
                         f"{self.types[type_idx]} on it.", "warn")
            if result == "EMPTY" and not ai_empty:
                self.log(f"#{i.id}: operator marked the plate EMPTY although the AI saw a piece.", "warn")
        if result == "EMPTY":
            self.dispatch()
            return
        if source == "OPERATOR" and i.result is not None:
            self.log(f"Operator decided {result} / {self.types[type_idx]} "
                     f"({'agrees with' if i.agrees else 'OVERRIDES'} the AI).", "ok" if i.agrees else "warn")
        self.dispatch()

    def dispatch(self):
        i = self.insp
        if not i.table_home:              # the PLC only hears about the piece once the plate is home
            if self._post_home == i.id:
                i.pending_dispatch = True
                i.set_phase("ready")
                self.stepper.set(S_PLC, "active", "after homing")
                self.card_status("Result ready - it goes to the PLC as soon as the turntable is home.")
                self.log(f"#{i.id}: {i.final_result} decided - waiting for the turntable to be home before "
                         "telling the PLC.", "info")
                self._refresh_all()
                return
            self.interrupt("turntable not confirmed home when the result was ready")
            return
        if self.plate != "PARKED" or self.esp_busy:
            self.interrupt("turntable not parked when the result was ready")
            return
        self._result_seq = self._result_seq % 65000 + 1
        # the PLC ignores a sequence equal to the last one it saw (Rung12: %MW102 <> LAST_RES_SEQ = %MW111)
        while self._result_seq in (self.plc_regs.get("plc_ack_seq"), self.plc_regs.get("plc_unload_seq"), 0):
            self._result_seq = self._result_seq % 65000 + 1
        i.seq = self._result_seq
        i.set_phase("dispatch")
        self.stepper.set(S_PLC, "active", "sending")
        if self.plc_off:
            self._on_result_acked("PLC disabled - logged only")
            return
        if i.final_result == "EMPTY":
            # The PLC program has no 'empty' code (%MW101 <> 1 = REJECT). REJECT + the tallest type makes the cobot
            # do its unload move at the safe height, find nothing, and clear its 'piece on table' flag.
            i.plc_type_code, result = P.EMPTY_AS
        else:
            i.plc_type_code = self.plc_piece_code(i.final_type)
            result = P.PASS if i.final_result == "PASS" else P.REJECT
        self.plc.set_outputs(pc_piece_type=i.plc_type_code, pc_result=result, pc_result_seq=i.seq)
        self.card_status("PLC: sending the result...")
        self._refresh_all()

    def _on_result_acked(self, note):
        i = self.insp
        i.plc_note = note
        i.set_phase("unload")
        self.stepper.set(S_PLC, "done" if not self.plc_off else "skip", "acknowledged" if not self.plc_off else "PLC off")
        self.stepper.set(S_UNLOAD, "active", "cobot" if not self.plc_off else "by hand")
        if i.final_result == "EMPTY":
            self.stepper.set(S_UNLOAD, "skip", "no piece")
            self.log(f"#{i.id}: EMPTY plate handed over ({note}).", "warn")
            if self.plc_off:
                self.piece_removed()                     # already triple-confirmed: nothing to take off
            else:
                self.card_status("PLC has 'plate empty'. Waiting for the PLC to confirm the cell is clear...")
                self._refresh_all()
            return
        dest = "good line" if i.final_result == "PASS" else "reject bin"
        if self.plc_off:
            self.card_status("Take the piece off the turntable, then press PIECE REMOVED.")
            self.show_task("PIECE READY TO UNLOAD",
                           f"Move this {self.types[i.final_type]} to the {dest}, then confirm the piece is off "
                           "and your hands are clear.",
                           "PIECE REMOVED", ACCENT, "box", self.operator_piece_removed)
        else:
            self.card_status(f"PLC has the result. Cobot taking the piece to the {dest}...")
        self.log(f"#{i.id}: {i.final_result} / {self.types[i.final_type]} handed over ({note}).", "ok")
        self._refresh_all()

    def operator_piece_removed(self):
        i = self.insp
        if i is None or i.phase != "unload":
            return
        if not ConfirmDialog.ask(self.root, "Hands clear?", "Is the piece off the turntable and are your hands clear?",
                                 ACCENT, "Yes, piece is off", 0.5, "The station is then ready for the next piece.",
                                 yes_icon="check"):
            return
        self.piece_removed()

    def piece_removed(self):
        """Piece is out of the cell: record it, then (and only then) home the turntable."""
        i = self.insp
        self.hide_task()
        i.cycle_s = time.monotonic() - i.started
        i.set_phase("done")
        self.stepper.set(S_UNLOAD, "done", "clear")
        err = self.records.finish(i, self.types, self.ai.name)
        if err:
            self.log(f"Could not write records: {err}", "error")
        s = self.stats
        empty = i.final_result == "EMPTY"
        ai_empty = bool(i.result is not None and getattr(i.result, "empty", False))
        if empty:
            s["empty"] += 1                              # not a piece: kept out of yield / cycle averages
            s["empty_not_ai"] += int(not ai_empty)
        else:
            s["total"] += 1
            s["passed" if i.final_result == "PASS" else "rejected"] += 1
            s["cycle"] += i.cycle_s
            s["ai"] += i.result.timings.get("total_ms", 0) if i.result else 0
            s["empty_ai_overruled"] += int(ai_empty)
        if i.source == "OPERATOR":
            s["reviews"] += 1
        if i.agrees is not None:
            s["agree_n"] += 1
            s["agree"] += int(i.agrees)
            s["agree_type"] += int(i.agrees_type)
            s["agree_result"] += int(i.agrees_result)
        if i.result is not None and getattr(i.result, "uncertain", False) and not empty:
            s["low_conf"] += 1
        self._session_row(i, "done")
        if self.plate == "PARKED" and not self.esp_busy:
            # the plate has been home since the end of the inspection - nothing moves now
            self.set_plate("HOME")
            self.card_status(("Plate empty" if empty else f"Piece out · cycle {i.cycle_s:.1f} s") +
                             " · Turntable home - ready for the next piece.")
            self.log("Turntable home and empty. The cobot may load the next piece.", "ok")
        else:
            self.card_status("Piece out · Homing the turntable...")
            if not self.request_motion("h"):
                self.log("Press HOME before the next piece.", "warn")
        self._refresh_all()

    # ---- interruptions
    def _session_row(self, i, status):
        r = i.result
        self.session_rows.append({
            "id": i.id, "time": i.started_wall[11:19], "status": status, "attempt": i.attempt,
            "final_type": (self.types[i.final_type] if i.final_type is not None else
                           "No piece" if i.final_result == "EMPTY" else ""),
            "ai_empty": bool(r and getattr(r, "empty", False)), "empty_prob": getattr(r, "empty_prob", 0.0) if r else 0.0,
            "final_result": i.final_result or "", "source": i.source or "",
            "model": self.ai.name if r else "",
            "ai_type": r.type_name if r else "", "ai_type_conf": r.type_conf if r else None,
            "variant": (r.variant or "") if r else "", "variant_desc": (r.variant_desc or r.defect_name or "") if r else "",
            "variant_conf": r.variant_conf if r and r.variant else None,
            "flags": list(r.variant_flags) if r else [], "colour_wrong": bool(r and getattr(r, "colour_wrong", False)), "ai_verdict": r.verdict if r else "",
            "suggestion": r.suggestion if r else "", "piece_check": bool(r and r.piece_check),
            "uncertain": bool(r and r.uncertain), "reasons": list(r.reasons) if r else [],
            "agrees_type": i.agrees_type, "agrees_result": i.agrees_result,
            "cycle_s": i.cycle_s, "ai_ms": r.timings.get("total_ms") if r else None,
            "note": i.interrupt_reason or (i.plc_note if i.plc_note not in ("acknowledged",) else ""),
        })

    def export_report(self):
        from ..report import build_report
        folder = self.records.root / "reports"
        path = folder / f"session_{self.session_start:%Y%m%d_%H%M%S}_report.html"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            existed = path.exists()
            path.write_text(build_report(self), encoding="utf-8")
        except Exception as e:
            self.log(f"Report export failed: {e}", "error")
            self.report_lbl.configure(text=f"Export failed: {e}", fg=ERR)
            return
        self.log(f"Session report {'updated' if existed else 'written'}: {path}", "ok")
        self.report_lbl.configure(text=f"{'Updated' if existed else 'Saved'} {datetime.now():%H:%M:%S}:  {path}", fg=OK)
        if not os.environ.get("INSPECTOR_NO_OPEN"):
            try:
                if sys.platform.startswith("win"):
                    os.startfile(str(path))
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", str(path)])
                else:
                    subprocess.Popen(["xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass

    def interrupt(self, reason):
        i = self.insp
        if i is None or i.phase not in PIECE_WAITING:
            return
        i.interrupt_reason = reason
        i.set_phase("interrupted")
        self.stats["interrupted"] += 1
        self._close_operator_check()
        self.verdict.set(color=ERR, title="INTERRUPTED", piece="", piece_conf=None, variant="", variant_conf=None,
                         note="Nothing more is sent to the PLC for this piece.")
        for t in self.tiles:
            t.scan = False
        self.close_review()
        for k in (S_DEC, S_PLC, S_UNLOAD):
            if self.stepper.states[k] == "active":
                self.stepper.set(k, "error", "interrupted")
        self.set_card(ERR, "INTERRUPTED", f"Inspection #{i.id}: {reason}.",
                      "The cobot is held out. The piece must be taken off by hand.", "")
        self.show_task("CYCLE INTERRUPTED",
                       "Take the piece off the turntable by hand, check the cell is clear, then press RESOLVE. "
                       "Afterwards HOME the turntable.", "PIECE REMOVED - RESOLVE", WARN, "box", self.resolve_interrupt)
        self.log(f"Cycle #{i.id} INTERRUPTED: {reason}. Cobot held out (table state FAULT).", "error")
        self._sync_plc()

    def resolve_interrupt(self):
        i = self.insp
        if i is None or i.phase != "interrupted":
            return
        if not ConfirmDialog.ask(self.root, "Resolve", "Is the piece off the turntable and the cell clear?", WARN,
                                 "Yes, resolved", 0.5, "The cycle is logged as ABORTED.", yes_icon="check"):
            return
        self.hide_task()
        i.final_result, i.source = "ABORTED", i.source or "OPERATOR"
        i.plc_note = f"interrupted: {i.interrupt_reason}"
        i.cycle_s = time.monotonic() - i.started
        i.set_phase("aborted")
        self.records.finish(i, self.types, self.ai.name)
        self._session_row(i, "interrupted, removed by hand")
        if self.plc.mode == "sim":
            self.world.remove_piece()
        self.set_card(WARN, "RESOLVED", f"Inspection #{i.id} logged as aborted.", "Press HOME to bring the turntable back.", "")
        self.log(f"Cycle #{i.id} resolved by the operator (aborted).", "warn")
        self._sync_plc()
        self._refresh_all()

    def abort_cycle(self):
        i = self.insp
        if i is None or i.phase in FINISHED or i.phase == "interrupted":
            self.log("No active cycle to abort.", "muted")
            return
        if self.esp_busy:
            self.log("Press STOP first - the turntable is moving.", "warn")
            return
        if not ConfirmDialog.ask(self.root, "Abort cycle", f"Abort inspection #{i.id}?", WARN, "Yes, abort",
                                 0.4, "Nothing more is sent to the PLC for this piece.", yes_icon="cross"):
            return
        if i.phase == "capturing":
            self._abort_capture("aborted by the operator")
        else:
            self.interrupt("aborted by the operator")

    def show_task(self, title, msg, btn, color, icon, cmd):
        self.task_title.configure(text=title, fg=color if color != ACCENT else TEXT)
        self.task_msg.configure(text=msg)
        self.task_btn.configure(text=btn)
        self.task_btn.command = cmd
        self.task_btn.set_color(color, brand.DOWNRIVER if color == WARN else "#ffffff")
        self.task_btn.set_icon(icon)
        self.task_panel.configure(highlightbackground=color)
        if self.root.winfo_height() < 1000:
            self.ev_panel.pack_forget()
        self._show_action(self.task_panel)
        self.show_tab("op")

    def hide_task(self):
        self.close_review()

    # ================================================================== misc actions
    def toggle_mode(self):
        self.auto_mode = not self.auto_mode
        self.pending_request = False
        self.log(f"Mode: {'AUTO - inspection starts when the PLC reports a new piece' if self.auto_mode else 'MANUAL'}", "info")
        self._refresh_all()

    def open_view(self, k):
        """Show view k in THE enlarged-view window (created once, refreshed on every click)."""
        i = self.insp
        if i is None or k is None or not (0 <= k < self.N) or i.disp[k] is None:
            return
        roi = self.ai.pipe.roi if self.ai.pipe else None
        full = crop_roi(i.frames[k], roi) if i.frames[k] is not None else i.disp[k]
        lab_info, rating = "", None
        if self.labels_on and i.labels and k < len(i.labels):
            shown = self._allowed_labels(i, i.labels[k])
            rate = self._rating_active(i)
            full = draw_labels(full, shown, roi, self._label_highlight(i), numbered=rate)
            why = self._labels_blocked(i)
            lab_info = "\nLabels (information only): " + (
                f"none drawn - {why}" if why else
                ", ".join(b[4] if b[5] is None else f"{b[4]} {b[5]:.0%}" for b in shown) or
                f"no {i.result.variant} label at >= {self.labels_min_conf():.0%} in this view")
            if rate:
                rows = [(b[4] if b[5] is None else f"{b[4]} {b[5]:.0%}", i.box_ratings.get(self._box_key(k, b)))
                        for b in shown]
                rating = (rows, BOX_REASONS, lambda n, v, k=k, shown=shown: self._rate_box(k, shown[n], v))
        elif self.labels_on and i.labels_busy:
            lab_info = "\nLabels: still being computed..."
        info = f"View {k + 1} of {self.N}  ·  turntable {(k * self.step) % 360}°   (arrow keys: previous / next view)"
        if i.result:
            vc, vp = i.result.view_variant[k]
            info += f"\nThis view alone: {vc} ({vp:.0%})  ·  probability of some defect {i.result.view_defect[k]:.0%}"
        info += lab_info
        if self.viewer is None or not self.viewer.winfo_exists():
            self.viewer = ImageWindow(self.root, on_nav=self._viewer_nav)
        self.viewer_k = k
        self.viewer.show_image(f"Inspection #{i.id} - view {k + 1}", full, info, rating)
        if self.op_check is not None and self.op_check.winfo_exists():
            self.viewer.attributes("-topmost", True)

    # ---- rating the label boxes for the report ("Include in report", only while LABELS is on)
    @staticmethod
    def _box_key(k, b):
        return f"{k}:{b[4]}:{b[0]},{b[1]},{b[2]},{b[3]}"

    def _rating_active(self, i):
        return i is not None and i.rate_boxes and self.labels_on and bool(self.rate_var.get())

    def _rate_toggled(self):
        i = self.insp
        if self.rate_var.get() and i is not None and i.labels is not None:
            i.rate_boxes = True
            self._store_box_ratings(i)
        self._update_rate_hint()
        if self.viewer is not None and self.viewer_k is not None and self.viewer.winfo_exists():
            self.open_view(self.viewer_k)

    def _shown_boxes(self, i):
        return [(k, b) for k in range(min(self.N, len(i.labels or []))) for b in self._allowed_labels(i, i.labels[k])]

    def _rate_box(self, k, b, value):
        i = self.insp
        if i is None:
            return
        if value == "wrong":                          # BOX WRONG pressed: keep the reason already chosen
            prev = i.box_ratings.get(self._box_key(k, b))
            value = prev if prev in BOX_REASONS else BOX_REASONS[0]
        i.box_ratings[self._box_key(k, b)] = value
        self._store_box_ratings(i)
        self._update_rate_hint()
        self.open_view(k)

    def _store_box_ratings(self, i):
        """Keep this inspection's rated boxes for the report and next to its photos."""
        boxes = [{"view": k + 1, "label": b[4], "conf": None if b[5] is None else round(b[5], 3),
                  "rating": i.box_ratings.get(self._box_key(k, b))} for k, b in self._shown_boxes(i)]
        doc = {"id": i.id, "time": i.started_wall[11:19], "variant": i.result.variant if i.result else "",
               "min_conf": self.labels_min_conf(), "boxes": boxes}
        self.box_eval[i.id] = doc
        self.records.save_box_ratings(i.folder, doc)

    def _update_rate_hint(self):
        """Panel caption '#id · model vX'; in the labels toolbar, the rating progress while boxes are rated."""
        i = self.insp
        self.views_title.configure(text=f"#{i.id}  ·  model {self.ai.pipe.version}" if i and self.ai.pipe else "")
        if not self._rating_active(i) or not i.labels:
            self.rate_hint.configure(text="")
            return
        shown = self._shown_boxes(i)
        done = sum(1 for k, b in shown if self._box_key(k, b) in i.box_ratings)
        self.rate_hint.configure(text=("No box to rate" if not shown else
                                       f"{done}/{len(shown)} boxes rated"),
                                 fg=OK if shown and done == len(shown) else WARN)

    # ---- LABELS toggle (second, labelling model; information only, never decides anything)
    def _paint_labels_btn(self):
        if not self.ai.has_labels():
            self.labels_btn.set_text("LABELS: N/A")
            self.labels_btn.set_enabled(False)
            return
        self.labels_btn.set_enabled(True)
        self.labels_btn.set_text((f"LABELS: ON  ≥{self.labels_min_conf():.0%}" if self.labels_on else "LABELS: OFF"))
        self.labels_btn.set_color(ACCENT if self.labels_on else PANEL2, TEXT if self.labels_on else MUTED)
        if self.labels_on:
            self.labels_bar.pack(fill="x", pady=(0, 4), before=self.views_grid)
        else:
            self.labels_bar.pack_forget()
        self._update_rate_hint()

    def toggle_labels(self):
        if not self.ai.has_labels():
            return
        self.labels_on = not self.labels_on
        self._paint_labels_btn()
        self.log(f"Labels {'shown' if self.labels_on else 'hidden'} (labelling model {self.ai.labeler.path.name}).", "info")
        i = self.insp
        if self.labels_on and i is not None and i.result is not None and i.labels is None and not i.labels_busy \
                and all(f is not None for f in i.frames):
            i.labels_busy = True
            frames, iid, res = list(i.frames), i.id, i.result

            def work():
                try:
                    self.events.put(("ai_labels", iid, self.ai.detect_labels(frames, res), None))
                except Exception as ex:
                    self.events.put(("ai_labels", iid, None, str(ex)))
            threading.Thread(target=work, name="labels", daemon=True).start()
        self._apply_labels()
        if self.viewer is not None and self.viewer_k is not None:
            self.open_view(self.viewer_k)

    def _label_highlight(self, i):
        r = i.result
        return r.variant if r is not None and r.variant_flags else None

    def _labels_blocked(self, i):
        """Reason why NO label may be drawn for this inspection, or None."""
        r = i.result
        if r is None:
            return "no AI result"
        if getattr(r, "colour_wrong", False):
            return None                                   # wrong colour is measured, not guessed: always shown
        if getattr(r, "empty", False):
            return "the AI thinks the plate is empty"
        if r.piece_check:
            return f"piece type uncertain ({r.type_conf:.0%})"
        if r.uncertain:
            return f"variant uncertain ({r.variant} {r.variant_conf:.0%})"
        return None

    def _allowed_labels(self, i, boxes):
        """Only the variant the inspection model predicted, only >= labels.min_conf; nothing if uncertain."""
        if self._labels_blocked(i):
            return []
        if getattr(i.result, "colour_wrong", False):
            return [b for b in boxes if b[5] is None]     # only the wrong-colour box, never the shape '-OK' label
        mc = self.labels_min_conf()
        return [b for b in boxes if b[4] == i.result.variant and b[5] is not None and b[5] >= mc]

    def labels_min_conf(self):
        return float(self.cfg.data.get("labels", {}).get("min_conf", 0.75))

    def on_ai_labels(self, iid, boxes, err=None):
        i = self.insp
        if i is None or i.id != iid:
            return
        i.labels_busy = False
        if err or boxes is None:
            if err:
                self.log(f"Labelling model failed: {err}", "warn")
            return
        i.labels = boxes
        if self.rate_var.get():
            i.rate_boxes = True
            self._store_box_ratings(i)
            self.log(f"#{iid}: rate the label boxes for the report - click each photo and mark every box.", "info")
        n = sum(len(self._allowed_labels(i, b)) for b in boxes)
        why = self._labels_blocked(i)
        what = "WRONG COLOUR" if getattr(i.result, "colour_wrong", False) else i.result.variant
        self.log(f"Labels #{iid}: " + (f"none drawn ({why})." if why else
                                       f"{n} {what} label(s) drawn on {self.N} views."), "info")
        self._render_labels(i)
        self._update_rate_hint()

    def _render_labels(self, i):
        """(Re)draw the label overlays of inspection i on the tiles and the enlarged view."""
        if i is None or not i.labels:
            return
        roi = None                                    # tiles show the whole frame
        hl = self._label_highlight(i)
        for k, t in enumerate(self.tiles):
            f = i.frames[k] if k < len(i.frames) else None
            if f is None or k >= len(i.labels):
                continue
            t.label_img = draw_labels(crop_roi(f, roi), self._allowed_labels(i, i.labels[k]), roi, hl, width=300)
        self._apply_labels()
        if self.viewer is not None and self.viewer_k is not None:
            self.open_view(self.viewer_k)

    # ---- DEMO: label-confidence slider (the value is saved; production uses the last saved value)
    def _labels_slider_moved(self, v):
        v = round(float(v)) / 100
        self.cfg.data.setdefault("labels", {})["min_conf"] = v
        self._paint_labels_btn()
        if getattr(self, "_slider_job", None):
            self.root.after_cancel(self._slider_job)
        self._slider_job = self.root.after(150, lambda: self._render_labels(self.insp))

    def _labels_slider_saved(self, _e=None):
        v = self.labels_min_conf()
        self.cfg.set_and_save("labels", "min_conf", v)
        self.log(f"Label confidence set to {v:.0%} (saved).", "info")
        i = self.insp
        if i is not None and i.rate_boxes and i.labels:
            self._store_box_ratings(i)                  # the set of boxes shown has changed
            self._update_rate_hint()

    def _apply_labels(self):
        for t in self.tiles:
            t.show_labels = self.labels_on
            t.redraw()

    def _viewer_nav(self, d):
        if self.viewer_k is not None:
            self.open_view((self.viewer_k + d) % self.N)

    def close_viewer(self):
        if self.viewer is not None:
            try:
                self.viewer.destroy()
            except Exception:
                pass
        self.viewer, self.viewer_k = None, None

    def start_camera(self, index, save=False):
        if self.cam:
            self.cam.stop()
        if self.cfg.mode == "sim":
            self.cam = SimCamera(self.events, self.world)
            self.cam.start()
            if hasattr(self, "mt_lock"):
                self.mt_lock.configure(text="Camera settings lock: not applicable (simulated camera)", fg=MUTED)
        else:
            self.cam = Camera(self.events, 1920, 1080, 30, lock=self.cfg["camera"]["lock"])
            self.cam.start(index)
        self.saver.cam = self.cam
        if save:
            self.cfg.set_and_save("camera", "index", index)

    def check_crop(self):
        """Show the live frame with the model's crop region: every piece must sit fully inside it."""
        frame, _ = self.cam.latest() if self.cam else (None, 0)
        if frame is None:
            self.log("No camera image to check.", "warn")
            return
        roi = self.ai.pipe.roi if self.ai.pipe else None
        img = frame.copy()
        h, w = img.shape[:2]
        if roi:
            x, y, rw, rh = roi
            cv2.rectangle(img, (x, y), (x + rw, y + rh), (0, 255, 0), 6)
        need = self.ai.required_frame()
        info = (f"Frame {w}x{h}" + (f"  (model needs {need[0]}x{need[1]})" if need and (w, h) != tuple(need) else "") +
                f"\nGreen box = crop the model sees {roi}. Every piece must sit fully inside it.\n"
                "If the camera or the plate has moved, the model developer must recalculate the crop.")
        if self.viewer is None or not self.viewer.winfo_exists():
            self.viewer = ImageWindow(self.root, on_nav=None)
        self.viewer_k = None
        self.viewer.show_image("Crop region check", img, info)

    def switch_language(self, lang):
        """Restart the program in the other language (only between cycles)."""
        if self.esp_busy or self._g_wait or (self.insp and self.insp.phase in PIECE_WAITING):
            self.log("Change the language between cycles (no inspection running).", "warn")
            return
        name = I18N.LANGS[lang]
        if not ConfirmDialog.ask(self.root, "Language", f"Restart the program in {name}?", ACCENT,
                                 "Restart" if I18N.LANG == "en" else "Reiniciar", 0.3,
                                 "Takes a few seconds. The turntable must be homed again afterwards.",
                                 yes_icon="check"):
            return
        self.cfg.set_and_save("ui", "language", lang, persist=True)
        args = strip_lang_args(sys.argv)
        self._closed = True
        self.shutdown()
        try:
            subprocess.Popen([sys.executable] + args + ["--lang", lang], cwd=str(Path(sys.argv[0]).resolve().parent))
        finally:
            self.root.destroy()

    def plc_piece_code(self, idx):
        """%MW100 code for piece-type index idx (Top 3, Middle 2, Base 1)."""
        return 0 if idx is None else P.PIECE_CODES[PIECE_ORDER[idx]]

    def save_plc_address(self):
        host = self.plc_host.get().strip()
        try:
            port, unit = int(self.plc_port.get()), int(self.plc_unit.get())
            if not host or not (0 < port < 65536) or not (0 <= unit <= 255):
                raise ValueError
        except ValueError:
            self.log("PLC address not valid: IP, port 1-65535, unit 0-255.", "error")
            return
        for k, v in (("host", host), ("port", port), ("unit_id", unit)):
            self.cfg.set_and_save("plc", k, v)
        self.log(f"PLC address saved: Modbus TCP {host}:{port} unit {unit}. Connecting...", "info")
        self.restart_plc()

    def restart_plc(self):
        self.plc.stop()
        self.last_req = None
        self.plc.start()
        self._sync_plc()
        self.log(f"PLC link restarted ({self.plc.describe()}).", "info")

    def reload_models(self):
        if self.insp and self.insp.phase == "analyzing":
            self.log("Wait for the current analysis to finish.", "warn")
            return
        self.ai.load()
        for lvl, txt in self.ai.status:
            self.log("AI  " + txt, {"ok": "ok", "error": "error"}.get(lvl, "warn"))
        self._refresh_all()

    def open_data(self):
        self._open_path(self.records.root)

    def _open_path(self, p):
        p = str(p)
        try:
            if sys.platform.startswith("win"):
                os.startfile(p)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", p])
            else:
                subprocess.Popen(["xdg-open", p])
        except Exception as e:
            self.log(f"Could not open folder: {e}", "warn")

    # ================================================================== periodic loops
    def _poll(self):
        try:
            for _ in range(200):
                ev = self.events.get_nowait()
                k = ev[0]
                if k == "esp_tok":
                    self.serial_log("RX", ev[1])
                    self.on_token(ev[1], ev[2])
                elif k == "esp_eol":
                    self.on_eol()
                elif k == "log":
                    self.log(ev[1], ev[2])
                elif k == "esp_text":
                    self.serial_log("RX?", ev[1])
                    self.log(f"ESP32 (ignored): {ev[1]}", "muted")
                elif k == "esp_lost":
                    if self.esp is not None:
                        self.esp_disconnect(f"Connection to ESP32 lost ({ev[1]}). Retrying.", level="error")
                elif k == "dataset_saved":
                    if ev[3]:
                        self.log(f"Dataset: photos of #{ev[1]} NOT saved: {ev[3]}", "error")
                    else:
                        self.log(f"Dataset: #{ev[1]} saved as {ev[2]}.", "ok")
                    self._ds_changed()
                elif k == "light_tok":
                    self.on_light_token(ev[1])
                elif k == "light_text":
                    self.serial_log("RX?", "[light] " + ev[1])
                elif k == "light_lost":
                    if self.light is not None:
                        self.light_disconnect(f"Connection to the overhead light lost ({ev[1]}).", level="error")
                elif k == "frame":
                    self.on_frame(*ev[1:])
                elif k == "cam":
                    self.log(ev[2], "ok" if ev[1] else "error")
                elif k == "cam_lock":
                    self.log(ev[2], "ok" if ev[1] else "warn")
                    self.mt_lock.configure(text=ev[2], fg=MUTED if ev[1] else WARN)
                elif k == "ai_progress":
                    self.on_ai_progress(*ev[1:])
                elif k == "ai_result":
                    self.on_ai_result(*ev[1:])
                elif k == "ai_labels":
                    self.on_ai_labels(*ev[1:])
                elif k == "ai_error":
                    self.on_ai_error(*ev[1:])
                elif k == "plc_state":
                    if ev[1] != self.plc_state[0] and ev[1] in ("online", "offline", "error", "noprogram"):
                        self.log({"noprogram": "PLC PROGRAM NOT RUNNING"}.get(ev[1], f"PLC {ev[1].upper()}") + f": {ev[2]}",
                                 {"online": "ok"}.get(ev[1], "error"))
                    self.plc_state = (ev[1], ev[2])
                elif k == "plc_regs":
                    self.on_plc_regs(ev[1], ev[2])
        except queue.Empty:
            pass

        now = time.monotonic()
        if self.esp_busy and not self.timeout_warned:
            lim = REPLY_TIMEOUT_S.get(self.esp_busy, 60)
            if now - self.busy_since > lim:
                self.timeout_warned = True
                self.log(f"No reply from ESP32 after {lim:.0f} s ({BUSY_TEXT[self.esp_busy]}). Still locked - "
                         "check the turntable, press STOP, then HOME.", "error")
        mw = self.motion_wait
        if mw and not mw["warned"] and now - mw["t"] > GRANT_WARN_S:
            mw["warned"] = True
            self.log(f"PLC has not confirmed 'cobot clear' after {GRANT_WARN_S:.0f} s. Still waiting - "
                     "check the cell, or press STOP to cancel.", "warn")
        i = self.insp
        if i is not None and not i.warned:
            if i.phase == "dispatch" and now - i.t_phase > ACK_WARN_S:
                i.warned = True
                self.log(f"PLC has not acknowledged result #{i.id} yet - check the PLC program.", "warn")
                self.stepper.set(S_PLC, "warn", "no ack yet")
            elif i.phase == "unload" and not self.plc_off and now - i.t_phase > UNLOAD_WARN_S:
                i.warned = True
                self.log(f"Cobot has not reported the piece removed after {UNLOAD_WARN_S:.0f} s.", "warn")
                self.stepper.set(S_UNLOAD, "warn", "waiting")
        if self.pending_request and self.auto_mode:
            ok, _ = self.can_motion("g")
            if ok:
                self.pending_request = False
                self.start_inspection("PLC")
        if not self._closed:
            self.root.after(30, self._poll)

    def _anim(self):
        t = time.monotonic()
        if getattr(self, "scan_all", False) and self.insp is not None and self.insp.phase == "analyzing":
            k = int(t * 10) % self.N
            for j, tl in enumerate(self.tiles):
                tl.scan = j == k
        self.stepper.tick(t)
        self.gauge.tick(t)
        for l in self.led.values():
            l.tick(t)
        for tl in self.tiles:
            tl.tick(t)
        if not self._closed:
            self.root.after(60, self._anim)

    def _health(self):
        if self.esp is None and self.esp_want and time.monotonic() > self._esp_retry:
            self._esp_retry = time.monotonic() + 3.0
            if self.esp_want == SIM_PORT or self.esp_want in [d for d, _ in list_ports(False)]:
                self.esp_connect(self.esp_want, auto=True)
        self._refresh_all()
        if not self._closed:
            self.root.after(500, self._health)

    def _refresh_all(self):
        now = datetime.now()
        self.clock.configure(text=now.strftime("%H:%M:%S"))
        self.date.configure(text=now.strftime("%a %d %b %Y"))
        if self.esp is None:
            self.led["esp"].set("error" if self.esp_want else "off", "DISCONNECTED", blink=bool(self.esp_want))
        else:
            self.led["esp"].set("ok", "CONNECTED")
        st, txt, _ = PLATE[self.plate]
        if self.motion_wait:
            st, txt = "busy", "CELL CHECK"
        self.led["plate"].set(st, txt, blink=st in ("busy", "error"))
        run, fps, age, res = self.cam.stats() if self.cam else (False, 0, None, None)
        if run and age is not None and age < 1.5:
            self.led["cam"].set("ok", "CONNECTED")
        else:
            self.led["cam"].set("error", "DISCONNECTED", blink=True)
        if self.light is None:
            self.led["light"].set("error" if self.light_want else "off", "DISCONNECTED", blink=bool(self.light_want))
        else:
            self.led["light"].set("ok", {"ON": "ON", "OFF": "OFF"}.get(self.light_state, "CONNECTED"))
        if hasattr(self, "mt_light"):
            self.mt_light.configure(text=(f"Connected on {self.light.port} · light {self.light_state or 'state unknown'}"
                                          if self.light else "Not connected"))
            self.light_conn_btn.configure(text="DISCONNECT" if self.light else "CONNECT")
        pst = self.plc_state[0]
        if self.plc_off:
            self.led["plc"].set("off", "MANUAL (DEMO)" if self.cfg.mode == "demo" else "DISABLED")
        else:
            self.led["plc"].set({"online": "ok"}.get(pst, "error"),
                                "RUNNING" if pst == "online" else ("NO PROGRAM" if pst == "noprogram" else "DISCONNECTED"),
                                blink=pst != "online")
        self.mode_btn.configure(text=f"MODE\n{'AUTO' if self.auto_mode else 'MANUAL'}")
        self.mode_btn.set_color(ACCENT if self.auto_mode else PANEL2, TEXT if self.auto_mode else MUTED)

        ok_g, why_g = self.can_motion("g")
        ok_h, why_h = self.can_motion("h")
        self.start_btn.set_enabled(ok_g)
        self.home_btn.set_enabled(ok_h and self.plate != "HOME")
        for c, b in self.mt_btns.items():
            b.set_enabled(ok_h)
        self.conn_btn.configure(text="DISCONNECT" if self.esp else "CONNECT")
        self.conn_btn.set_enabled(self.esp_busy is None)
        self.port_box.configure(state="disabled" if self.esp else "readonly")

        i = self.insp
        if ok_g:
            hint = "Ready. " + ("AUTO: the inspection starts when the cobot has loaded a piece (or press START)."
                                if self.auto_mode else "Load a piece and press START.")
        elif self.motion_wait:
            arm = self.plc_regs.get("plc_arm_state", self.plc_regs.get("plc_status"))
            hint = ("Waiting for the PLC to confirm the cobot is outside the turntable zone. STOP cancels." +
                    (f"\nThe PLC holds the turntable: cobot {P.ARM_STATES.get(arm, arm)}."
                     if arm in P.ARM_HOLDS_TABLE else ""))
        elif self.plate == "FAULT":
            hint = "The turntable reported a FAULT. Free the plate by hand, then press HOME."
        else:
            hint = why_g
        self.hint.configure(text=hint)
        if i is None and not self.esp_busy and not self.motion_wait:
            if self.esp is None:
                self.set_card(DIM, "OFFLINE", "Turntable controller not connected.", "Connect it in CONFIGURATION.", "")
            elif self.plate != "HOME":
                self.set_card(WARN, "HOME REQUIRED", "Plate position unknown.", "Press HOME before inspecting.", "")
            else:
                self.set_card(DIM, "READY", "Waiting for a piece.", "Turntable home - the cobot may load.", "")

        msgs = []
        if self.plate == "FAULT":
            msgs.append((ERR, "TURNTABLE FAULT - manual intervention required, then press HOME.  The cobot is held out."))
        if i is not None and i.phase == "interrupted":
            msgs.append((ERR, "CYCLE INTERRUPTED - take the piece off by hand, then RESOLVE.  The cobot is held out."))
        if self.plate == "STOPPED":
            msgs.append((ERR, "STOPPED - plate position unknown. Press HOME to continue.  The cobot is held out."))
        if not self.plc_off and self.plc_state[0] == "offline":
            msgs.append((ERR, "PLC OFFLINE - the turntable will not move until the PLC link is back."))
        if not self.plc_off and self.plc_state[0] == "noprogram":
            msgs.append((ERR, "PLC PROGRAM NOT RUNNING - the PLC answers, but its program is stopped (STOP?). "
                              "The turntable will not move."))
        if not self.plc_off and self.plc_state[0] == "online":
            alarm = self.plc_regs.get("plc_alarm")
            if alarm:
                msgs.append((WARN, f"PLC ALARM {alarm}: {P.ALARMS.get(alarm, 'see the PLC panel')}"))
        if self.cfg.mode == "demo":
            msgs.append((ACCENT, "DEMO MODE - real turntable, camera and AI model.  No Modbus: the PLC / cobot steps are done by the operator."))
        elif self.cfg.mode == "sim":
            msgs.append((ACCENT, "SIMULATOR - all hardware simulated; START asks for 8 photos.  Not for production decisions."))
        if msgs:
            col, txt = msgs[0]
            if len(msgs) > 1 and msgs[-1][0] == ACCENT and col != ACCENT:
                txt += "      |  " + ("DEMO MODE" if self.cfg.mode == "demo" else "SIMULATOR")
            self.banner.configure(text=txt.upper(), bg=col, fg="#ffffff" if col in (ERR, ACCENT) else brand.DOWNRIVER)
            self.banner.grid()
        else:
            self.banner.grid_remove()

        out = self.plc.outputs()
        self.mt_plate.configure(text=f"Plate: {PLATE[self.plate][1]}   ·   ESP32: "
                                     f"{'busy - ' + BUSY_TEXT[self.esp_busy] if self.esp_busy else ('idle' if self.esp else 'not connected')}"
                                     f"\nReported to PLC: table state {out['pc_table_state']} "
                                     f"({P.TABLE_NAMES.get(out['pc_table_state'], '?')}), motion request {out['pc_motion_req']}")
        need = self.ai.required_frame()
        kind = "SIMULATED · " if self.cfg.mode == "sim" else ""
        self.mt_cam.configure(text=(f"{kind}Running · {res[0]}x{res[1]} · {fps:.1f} fps · last frame {age * 1000:.0f} ms ago"
                                    + (f"\nWRONG RESOLUTION: the model needs {need[0]}x{need[1]}" if need and res and tuple(res) != tuple(need) else "")
                                    if run and res and age is not None else "Not delivering images (retrying every 3 s)"))
        regs = ", ".join(f"{k.replace('plc_', '')}={v}" for k, v in self.plc_regs.items()) or "-"
        arm = self.plc_regs.get("plc_arm_state", self.plc_regs.get("plc_status"))
        alarm = self.plc_regs.get("plc_alarm")
        self.mt_plc.configure(text=f"{self.plc.describe()}\nState: {self.plc_state[0]}   ·   heartbeat {out['pc_heartbeat']}"
                                   f"\nFrom PLC: {regs}" +
                                   (f"\nCobot: {P.ARM_STATES.get(arm, arm)}" if arm is not None and not self.plc_off else "") +
                                   (f"   ·   alarm {alarm}: {P.ALARMS.get(alarm, '?')}" if alarm else ""))
        self.mt_ai.configure(text="\n".join(t for _, t in self.ai.status) +
                             f"\nOperator check below {float(self.cfg['ai']['piece_min']):.0%} piece-type confidence")

        s = self.stats
        n = s["total"]
        self.kpi["total"].set(str(n), "this session")
        self.kpi["passed"].set(str(s["passed"]), f"{s['passed'] / n:.0%} yield" if n else " ")
        self.kpi["rejected"].set(str(s["rejected"]), f"{s['rejected'] / n:.0%}" if n else " ")
        self.kpi["reviews"].set(str(s["reviews"]), f"{s['reviews'] / max(1, n):.0%} of pieces" if n else " ")
        if s["agree_n"]:
            self.kpi["agree"].set(f"{s['agree'] / s['agree_n']:.0%}",
                                  f"type {s['agree_type']}/{s['agree_n']} · good/defect {s['agree_result']}/{s['agree_n']}")
        else:
            self.kpi["agree"].set("-", "no operator checks yet")
        self.stats_extra.configure(text=(f"Agreement = operator checks where the operator chose the same piece type AND the same\n"
                                         f"good/defective result as the AI's best guess ({s['agree']}/{s['agree_n']}).\n" if s["agree_n"] else "") +
                                   ((f"Average cycle {s['cycle'] / n:.1f} s (start to piece out) · "
                                     f"average AI time {s['ai'] / n:.0f} ms") if n else "") +
                                   (f"\nEmpty plates confirmed by the operator: {s['empty']}" if s["empty"] else "") +
                                   (f"\nAI said 'empty' but there was a piece: {s['empty_ai_overruled']}"
                                    if s["empty_ai_overruled"] else ""))
        if i is not None and i.phase == "review" and (self.op_check is None or not self.op_check.winfo_exists()):
            if not self.check_btn.winfo_ismapped():
                self.check_btn.pack(fill="x", pady=(8, 0), before=self.hint)
        elif self.check_btn.winfo_ismapped():
            self.check_btn.pack_forget()

    # ================================================================== shutdown
    def shutdown(self):
        self.ai.cancel.set()                   # stop a running labels job before the process exits
        th = getattr(self, "_ai_thread", None)
        if th is not None and th.is_alive():
            th.join(timeout=3.0)
        try:
            if self.esp is not None:
                if self.esp_busy:
                    try:
                        self.esp.write_char("s")
                    except Exception:
                        pass
                self.esp.close()
        except Exception:
            pass
        try:
            if self.light is not None:
                self.light.write_char("f")
                time.sleep(0.1)
                self.light.close()
        except Exception:
            pass
        try:
            self.plc.set_outputs(pc_table_state=P.TABLE_UNKNOWN)
            time.sleep(0.3)                       # let one last image reach the PLC
            self.plc.stop()
        except Exception:
            pass
        try:
            if self.cam:
                self.cam.stop()
        except Exception:
            pass

    def on_close(self):
        if self._closed:
            return
        if self.esp_busy or (self.insp and self.insp.phase in PIECE_WAITING):
            if not ConfirmDialog.ask(self.root, "Exit?", "A cycle is in progress.", WARN, "Stop & exit", 0.4,
                                     "The turntable will be stopped and the PLC told the turntable state is unknown.",
                                     yes_icon="stop"):
                return
        self._closed = True
        self.shutdown()
        try:
            self.root.destroy()
        except Exception:
            pass

    def _tk_error(self, exc, val, tb):
        traceback.print_exception(exc, val, tb)
        try:
            self.log(f"Internal error: {val}", "error")
        except Exception:
            pass
