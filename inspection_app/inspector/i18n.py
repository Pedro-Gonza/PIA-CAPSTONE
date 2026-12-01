"""
Interface language (English default, Spanish optional).

All operator-facing text passes through tr() where it reaches the screen: widget 'text' options, canvas
text, window titles, the event log. English is the source language; Spanish comes from the tables in
i18n_es.py. Anything without a translation is shown in English (never blank).

Technical documentation (README, config.json, session report, CSV files) stays in English.
"""

import re

LANG = "en"
LANGS = {"en": "English", "es": "Español"}
_cache = {}

EXACT, PATTERNS = {}, []
_SPLIT = re.compile(r"(\s+·\s+|\s{3,}|\s\|\s|\n)")
_HAS_ALPHA = re.compile(r"[A-Za-z]")


def set_language(lang):
    global LANG, EXACT, PATTERNS
    LANG = lang if lang in LANGS else "en"
    _cache.clear()
    if LANG == "es":
        from . import i18n_es
        EXACT = {k.lower(): v for k, v in i18n_es.EXACT.items()}
        PATTERNS = [(re.compile(p, re.I), r) for p, r in i18n_es.PATTERNS]


def _case(src, dst):
    if src.isupper() and any(c.isalpha() for c in src):
        return dst.upper()
    return dst


def _one(seg):
    """Translate one segment (no separators inside)."""
    s = seg.strip()
    if not s or not _HAS_ALPHA.search(s):
        return seg
    lead, trail = seg[:len(seg) - len(seg.lstrip())], seg[len(seg.rstrip()):]
    k = s.lower()
    if k in EXACT:
        return lead + _case(s, EXACT[k]) + trail
    for end in (".", ":", "...", "?"):          # same text with / without the final punctuation
        if k.endswith(end) and k[:-len(end)] in EXACT:
            return lead + _case(s, EXACT[k[:-len(end)]] + end) + trail
    for rx, rep in PATTERNS:
        m = rx.fullmatch(s)
        if m:
            out = rx.sub(rep, s) if isinstance(rep, str) else rep(m, tr)
            return lead + _case(s, out) + trail
    return seg


def tr(text):
    if LANG == "en" or not isinstance(text, str) or not text:
        return text
    hit = _cache.get(text)
    if hit is not None:
        return hit
    whole = _one(text)
    if whole is text and _SPLIT.search(text):
        parts = _SPLIT.split(text)
        whole = "".join(p if i % 2 else _one(p) for i, p in enumerate(parts))
    if len(_cache) > 20000:
        _cache.clear()
    _cache[text] = whole
    return whole


def install_tk_hooks():
    """Translate every 'text' that reaches a Tk widget, canvas item or window title."""
    if LANG == "en":
        return
    import tkinter as tk

    base_init = tk.BaseWidget.__init__

    def init(self, master, widgetName, cnf={}, kw={}, extra=()):
        if "text" in kw:
            kw = dict(kw, text=tr(kw["text"]))
        if cnf and "text" in cnf:
            cnf = dict(cnf, text=tr(cnf["text"]))
        base_init(self, master, widgetName, cnf, kw, extra)
    tk.BaseWidget.__init__ = init

    base_conf = tk.Misc.configure

    def configure(self, cnf=None, **kw):
        if "text" in kw:
            kw["text"] = tr(kw["text"])
        if isinstance(cnf, dict) and "text" in cnf:
            cnf = dict(cnf, text=tr(cnf["text"]))
        return base_conf(self, cnf, **kw)
    tk.Misc.configure = tk.Misc.config = configure

    base_ct = tk.Canvas.create_text

    def create_text(self, *a, **kw):
        if "text" in kw:
            kw["text"] = tr(kw["text"])
        return base_ct(self, *a, **kw)
    tk.Canvas.create_text = create_text

    base_ic = tk.Canvas.itemconfigure

    def itemconfigure(self, tagOrId, cnf=None, **kw):
        if "text" in kw:
            kw["text"] = tr(kw["text"])
        return base_ic(self, tagOrId, cnf, **kw)
    tk.Canvas.itemconfigure = tk.Canvas.itemconfig = itemconfigure

    base_title = tk.Wm.wm_title

    def title(self, string=None):
        return base_title(self, tr(string) if string else string)
    tk.Wm.wm_title = tk.Wm.title = title
