"""dll_check.py - which file does Windows block, and why?  (does NOT import torch)
Run:  C:\\insp\\venv\\Scripts\\python.exe dll_check.py
"""
import ctypes
import os
import site
import sys
import winreg
from pathlib import Path

# 1) Smart App Control state
try:
    k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\CI\Policy")
    v, _ = winreg.QueryValueEx(k, "VerifiedAndReputablePolicyState")
    print("Smart App Control:", {0: "OFF", 1: "ON (enforcing)", 2: "EVALUATION mode"}.get(v, v))
except OSError:
    print("Smart App Control: state not found in the registry (probably not present / off)")

# 2) Try to load every ROCm / torch DLL on its own
roots = [Path(p) for p in site.getsitepackages()]
dlls = []
for r in roots:
    for sub in ("_rocm_sdk_core", "_rocm_sdk_libraries_custom", "rocm_sdk", "rocm_sdk_core", "torch/lib"):
        d = r / sub
        if d.exists():
            dlls += sorted(d.rglob("*.dll"))
    dlls += sorted(p for p in r.glob("_rocm*/**/*.dll"))
dlls = list(dict.fromkeys(dlls))
print(f"Checking {len(dlls)} DLLs under {', '.join(str(r) for r in roots)}")
for d in {p.parent for p in dlls}:
    try:
        os.add_dll_directory(str(d))
    except OSError:
        pass
blocked, other = [], []
for p in dlls:
    try:
        ctypes.WinDLL(str(p))
    except OSError as e:
        (blocked if getattr(e, "winerror", None) == 4551 else other).append((p, e))
print(f"\nBLOCKED by Application Control policy: {len(blocked)}")
for p, e in blocked[:30]:
    print("  ", p)
print(f"\nOther load errors (usually just a missing dependency, ignore unless nothing is blocked): {len(other)}")
for p, e in other[:5]:
    print("  ", p.name, "-", e)
