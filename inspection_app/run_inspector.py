#!/usr/bin/env python3
"""
AI Vision Inspector - operator HMI.

    python run_inspector.py            INSPECTOR: production, all real hardware, AUTO mode
    python run_inspector.py --demo     DEMO: real turntable, light, camera and model; no PLC (the operator does
                                       the PLC / cobot steps)
    python run_inspector.py --sim      SIMULATOR: no hardware; START asks for 8 photos of one piece
    --lang en|es                       interface language (default: config.json ui.language)
"""

import argparse
import atexit
import signal
import sys
import traceback
from pathlib import Path


def _crash_box(text):
    """Show start-up errors even when running without a console (pythonw / shortcut)."""
    try:
        log = Path(__file__).resolve().parent / "crash.log"
        log.write_text(text, encoding="utf-8")
    except Exception:
        log = None
    try:
        import tkinter as tk
        from tkinter import messagebox
        r = tk.Tk()
        r.withdraw()
        messagebox.showerror("AI Vision Inspector", f"Could not start:\n\n{text[-1500:]}"
                             + (f"\n\nFull log: {log}" if log else ""))
        r.destroy()
    except Exception:
        print(text, file=sys.stderr)


def install_safety_nets(app):
    """Every way the program can end closes the serial port / stops the turntable first."""
    def cleanup():
        try:
            app.shutdown()
        except Exception:
            pass

    atexit.register(cleanup)

    def on_signal(signum, frame):
        cleanup()
        try:
            app.root.after(0, app.root.destroy)
        except Exception:
            sys.exit(0)
    for name in ("SIGINT", "SIGTERM", "SIGBREAK", "SIGHUP"):
        if hasattr(signal, name):
            try:
                signal.signal(getattr(signal, name), on_signal)
            except (ValueError, OSError):
                pass

    old_hook = sys.excepthook

    def excepthook(*args):
        cleanup()
        old_hook(*args)
    sys.excepthook = excepthook

    keep = None
    if sys.platform.startswith("win"):
        try:
            import ctypes
            from ctypes import wintypes
            HANDLER = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

            def console_handler(event):
                cleanup()
                return False
            keep = HANDLER(console_handler)
            ctypes.windll.kernel32.SetConsoleCtrlHandler(keep, True)
        except Exception:
            pass
    return keep


def main():
    ap = argparse.ArgumentParser(description="AI Vision Inspector")
    ap.add_argument("--demo", action="store_true", help="real turntable/camera/model, PLC steps done by the operator")
    ap.add_argument("--sim", action="store_true", help="no hardware: START asks for 8 photos")
    ap.add_argument("--config", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--lang", choices=["en", "es"], default=None, help="interface language (default: config ui.language)")
    args = ap.parse_args()

    try:
        import tkinter as tk
        from inspector import i18n
        from inspector.config import Config
        from inspector.ui.app import App
        from inspector.ui.brand import register_fonts
        from inspector.ui.widgets import Splash, init_fonts, set_dpi_awareness
    except Exception:
        _crash_box(traceback.format_exc())
        return 1

    set_dpi_awareness()
    register_fonts()                       # ERI brand fonts, before Tk starts
    try:
        cfg = Config(args.config, mode="sim" if args.sim else ("demo" if args.demo else "normal"))
        i18n.set_language(args.lang or cfg["ui"].get("language", "en"))
        i18n.install_tk_hooks()            # before the first widget exists
    except Exception:
        _crash_box(traceback.format_exc())
        return 1
    root = tk.Tk()
    root.withdraw()
    splash = None
    try:
        init_fonts(root)
        try:
            splash = Splash(root, "Starting...")
        except Exception:
            splash = None
        app = App(root, cfg, splash)
        if splash:
            splash.finish()
        root.deiconify()
        app.maximize()
    except Exception:
        tb = traceback.format_exc()
        try:
            root.destroy()
        except Exception:
            pass
        _crash_box(tb)
        return 1
    keep = install_safety_nets(app)
    try:
        root.mainloop()
    finally:
        app.shutdown()
        del keep
    return 0


if __name__ == "__main__":
    sys.exit(main())
