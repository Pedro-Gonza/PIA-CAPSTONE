# fixes.ps1 - corrections from the 2026-11-26 validation run (final version)
# Run from the Training folder:   powershell -ExecutionPolicy Bypass -File fixes.ps1
# Every command keeps a backup of captures.csv (captures_<date>_<time>.bak.csv). Nothing is deleted.
$py = "C:\insp\venv\Scripts\python.exe"
$v  = "validate_dataset.py"

# 1) Placeholder T-BX-4 s08 -> empty plate, production backdrop, lights on (becomes NP_s08_bgX)
& $py $v relabel --apply --session T-BX-4_s08_bgB --part NP --bg X --light on

# 2) Swapped / missing light notes (bgP)
& $py $v relabel --light off --apply --session B-OK-3_s04_bgP B-OK-3_s05_bgP B-OK-3_s06_bgP B-OK-4_s07_bgP B-OK-4_s08_bgP B-OK-4_s09_bgP M-OK-3_s07_bgP M-OK-3_s08_bgP M-OK-3_s09_bgP M-OK-4_s04_bgP M-OK-4_s05_bgP M-OK-4_s06_bgP M-WC-1_s10_bgP M-WC-1_s11_bgP M-WC-1_s12_bgP T-OK-3_s02_bgP T-OK-4_s03_bgP B-OK-1_s04_bgP B-OK-1_s05_bgP B-OK-1_s06_bgP
& $py $v relabel --light on  --apply --session B-OK-3_s07_bgP B-OK-3_s08_bgP B-OK-3_s09_bgP B-OK-4_s04_bgP B-OK-4_s05_bgP B-OK-4_s06_bgP M-OK-3_s04_bgP M-OK-3_s05_bgP M-OK-3_s06_bgP M-OK-4_s07_bgP M-OK-4_s08_bgP M-OK-4_s09_bgP T-OK-3_s03_bgP T-OK-4_s02_bgP

# 3) Production line: light will always be on during capture -> the unlit night sessions are not a
#    production condition any more. Moved to dataset\excluded (kept, not deleted).
& $py $v drop --apply --reason "unlit production line; light is now always on during capture" --session B-DC-2_s10_bgX B-NP-2_s10_bgX B-OK-4_s10_bgX B-SW-2_s10_bgX M-BS-2_s10_bgX M-FS-2_s10_bgX M-NS-2_s10_bgX M-OK-4_s10_bgX B-WC-2_s01_bgX M-WC-2_s01_bgX T-WC-2_s01_bgX T-DW-2_s04_bgX T-OK-4_s04_bgX NP_s07_bgX

# 4) The remaining (lit) production-line sessions: record the lighting
& $py $v relabel --light on --apply --session B-DC-2_s11_bgX B-NP-2_s11_bgX B-OK-4_s11_bgX B-SW-2_s11_bgX M-BS-2_s11_bgX M-OK-4_s11_bgX B-WC-2_s02_bgX M-WC-2_s02_bgX T-WC-2_s02_bgX T-DW-2_s05_bgX

# 5) Check again
& $py $v check
