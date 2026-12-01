"""
ERI corporate identity for the HMI (ERI brand manual).

Brand colours  : Downriver #082359 (primary), Ukraine Blue #0051C6, White.
Brand fonts    : Bebas Neue (titles), Tahoma (text). Altroned is reserved for the logo,
                 which is used as the supplied artwork, never re-typeset.

Status colours (green / amber / red) are NOT brand colours. They are used only where they
carry a machine-state meaning (IEC 60073 convention: green = normal, amber = attention,
red = stop / fault / reject). Everything else is drawn in the brand palette and its tints.
"""

import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image

from ..config import app_dir

# ---- brand palette
DOWNRIVER = "#082359"
UKRAINE_BLUE = "#0051c6"
WHITE = "#ffffff"


def mix(c1, c2, t):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


# ---- UI roles derived from the palette (shades / tints only)
BG = mix(DOWNRIVER, "#000000", 0.38)          # window background: deep Downriver
PANEL = DOWNRIVER                              # panels: Downriver itself
PANEL2 = mix(DOWNRIVER, UKRAINE_BLUE, 0.22)    # wells, tiles, idle buttons
BORDER = mix(DOWNRIVER, UKRAINE_BLUE, 0.45)
ACCENT = UKRAINE_BLUE                          # primary actions, active tab, bars
ACCENT_LT = mix(UKRAINE_BLUE, WHITE, 0.42)     # thin lines / text accents on navy
TEXT = WHITE
MUTED = mix(WHITE, DOWNRIVER, 0.32)
DIM = mix(WHITE, DOWNRIVER, 0.62)

# ---- status colours (meaning only)
OK = "#22b25a"
WARN = "#f2a516"
ERR = "#e5383b"
OFF = mix(WHITE, DOWNRIVER, 0.7)

ASSETS = app_dir() / "assets"
FONT_DIR = ASSETS / "fonts"
BRAND_DIR = ASSETS / "brand"


def register_fonts():
    """Make the bundled brand fonts available to Tk. Call BEFORE creating tk.Tk()."""
    files = sorted(FONT_DIR.glob("*.ttf")) + sorted(FONT_DIR.glob("*.otf"))
    if not files:
        return
    if sys.platform.startswith("win"):
        try:
            import ctypes
            FR_PRIVATE = 0x10                      # visible to this process only, nothing installed
            for f in files:
                ctypes.windll.gdi32.AddFontResourceExW(str(f), FR_PRIVATE, 0)
        except Exception:
            pass
    else:                                          # Linux / macOS (development machines)
        try:
            target = Path.home() / ".local" / "share" / "fonts"
            target.mkdir(parents=True, exist_ok=True)
            new = False
            for f in files:
                if not (target / f.name).exists():
                    shutil.copy2(f, target / f.name)
                    new = True
            if new and shutil.which("fc-cache"):
                subprocess.run(["fc-cache", "-f", str(target)], timeout=20, capture_output=True)
        except Exception:
            pass


_cache = {}


def image(name, height=None, width=None, tint=None):
    """Brand PNG (assets/brand/<name>.png) scaled with high quality -> PIL RGBA (cached)."""
    key = (name, height, width, tint)
    if key in _cache:
        return _cache[key]
    p = BRAND_DIR / f"{name}.png"
    if not p.exists():
        return None
    im = Image.open(p).convert("RGBA")
    if height:
        im = im.resize((max(1, round(im.width * height / im.height)), height), Image.LANCZOS)
    elif width:
        im = im.resize((width, max(1, round(im.height * width / im.width))), Image.LANCZOS)
    if tint:
        r, g, b = (int(tint[i:i + 2], 16) for i in (1, 3, 5))
        solid = Image.new("RGBA", im.size, (r, g, b, 255))
        solid.putalpha(im.getchannel("A"))
        im = solid
    _cache[key] = im
    return im


def pattern_strip(width, height, base=PANEL, opacity=0.10, fade=True, scale=0.42):
    """The ERI hexagon pattern tiled over a solid brand colour, optionally fading to the right."""
    pat = image("pattern_white")
    bg = Image.new("RGBA", (width, height), base)
    if pat is None:
        return bg
    t = pat.resize((max(8, int(pat.width * scale)), max(8, int(pat.height * scale))), Image.LANCZOS)
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    for y in range(0, height, t.height):
        for x in range(0, width, t.width):
            layer.paste(t, (x, y))
    a = layer.getchannel("A").point(lambda v: int(v * opacity))
    if fade:
        ramp = Image.linear_gradient("L").rotate(-90, expand=True).resize((width, height))  # 255 -> 0 left->right
        a = Image.composite(a, Image.new("L", (width, height), 0), ramp)
    layer.putalpha(a)
    bg.alpha_composite(layer)
    return bg
