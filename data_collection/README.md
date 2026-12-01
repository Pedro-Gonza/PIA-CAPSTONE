# Dataset Collector

GUI tool that photographs 3D-printed car pieces on an ESP32-driven turntable with a
Logitech C920, and names and logs every image for training a defect classifier.

One capture = 8 photos of one piece, 45° apart, then the plate returns to its start.

---

## Requirements

**Linux Mint / Ubuntu** (recommended)

```bash
sudo apt install python3-opencv python3-serial python3-pil python3-pil.imagetk python3-tk v4l-utils
sudo usermod -aG dialout $USER     # serial port access - then log out / reboot once
sudo apt remove brltty             # only if the ESP32 (CH340) port keeps disappearing
```

**Windows**

```bash
pip install pyserial opencv-python pillow
```

Hardware: ESP32 running `servo_base.ino` (115200 baud), Logitech C920 on USB.

## Run

```bash
python3 dataset_collector.py
```

Output goes to `dataset/` next to the script.

---

## Typical workflow

1. **Connect:** pick the ESP32 port and press **Connect**. The C920 is selected automatically.
2. **Home:** press **Home (h)** until the status says *Home reached*.
3. **Select what's on the plate:**
   - **Piece:** Top / Middle / Base
   - **Variant**
   - **Copy:** 1–4
   - **Background:** G / B / X
   - **Offset:** no offset / offset1 / offset2
   - **Notes:** optional
4. **Capture:** press **Capture 8 positions**.
5. **Next capture:** if the program says *Plate NOT aligned*, press **Home** first, then capture again.

For a balanced dataset, give every copy the same sessions on every background, including all
three possible offsets.

## Controls

| Control | What it does |
|---|---|
| Capture 8 positions | Sends `g`, saves one photo per `K`, finishes when the plate has returned |
| Redo last session | Deletes the newest session of the selected part (images + CSV rows), then captures it again |
| Home / Jog CCW / Jog CW | Sends `h` / `a` / `d` |
| **■ STOP (Esc)** | Emergency stop (`s`). Works even while busy; the ESP32 confirms with `ES` |
| Camera settings… | Live sliders for exposure, white balance, focus and more, with measurements. **Save as default** writes `camera_settings.json` |

While a command is running, every other button is locked, except STOP and Disconnect.

---

## Files and naming

```
dataset/
  raw/{part_id}/{part_id}_s{session:02d}_bg{G|B|X}_p{1-8}.jpg
  parts.csv        one row per physical piece
  captures.csv     one row per image
camera_settings.json   saved manual camera values
```

Example: `raw/M-FS-2/M-FS-2_s03_bgG_p5.jpg`

- **part_id** = `{variant}-{copy}`, e.g. `T-OK-1`, `B-WC-1`.
- **session** = next free number for that part, read from the files on disk.
- **No overwriting:** existing files are never overwritten. A name clash aborts the session.

### Backgrounds

| Code | Background | Split |
|---|---|---|
| G | Gray table | the piece's split |
| B | Black table | the piece's split |
| W | (depricated) White paper background | the piece's split |
| C | (depricated) Carboard on top of table | the piece's split |
| X | Cluttered gray table (production-like) | **always `test`** |

### Split rule (per physical piece, stored in `parts.csv`)

- **Test pieces:** copy 2 of a defect variant, copy 4 of `*-OK`, copy 2 of `*-WC`.
- **Everything else:** train.
- **Override:** only before the piece's first capture, through a confirm dialog.
- **bgX:** images on bgX are always `test` in `captures.csv`, to avoid model "memorizing" production line conditions.

### `parts.csv`

`part_id,piece,variant,colour,missing,fused,shape,wrong_colour,split,notes`

- **variant:** the shape variant. For `*-WC` pieces this is the matching `*-OK`.
- **missing / fused / shape / wrong_colour:** 0/1 defect flags.
- **colour:** purple (top), yellow (middle), black (base). For `*-WC` pieces it's asked once.

### `captures.csv`

`file,part_id,piece,variant,copy,session,background,position,split,timestamp,exposure,focus,white_balance,gain,notes`

- **Camera values** are read back from the camera when each photo is taken.
- **notes** starts with the offset, followed by the operator's note if any,
  e.g. `offset2 | scuff on roof`. To get the offset: `notes.split(" | ")[0]`.
- **Saving:** both CSVs are UTF-8 and written row by row, so a crash loses nothing.
- **Deleted images:** rows whose images were deleted by hand are removed automatically, at
  startup and before every capture. The previous file is kept as `captures.csv.bak`.

---

## Camera

- **No auto features:** every time the camera opens, autofocus, auto exposure, auto white
  balance and backlight compensation are turned off, and the saved manual values are applied.
  On Linux this is done with `v4l2-ctl`, which is why `v4l-utils` is required.
- **Status label:** should read *Camera on (1920x1080), manual settings*. An orange warning
  names any value that didn't stick.
- **Exposure steps:** the C920 rounds exposure to fixed steps (Linux: about 39, 78, 156, 312),
  so it may report *camera rounded exposure 83→77*. That isn't an error.
- **Exposure units:** Windows and Linux use different units, so `camera_settings.json` is
  only loaded on the OS it was saved on.
- **Tuning target:** *Blown highlights* at 0%, and the black base still showing edges.
  Change the light rather than the camera values between backgrounds.

## ESP32 protocol

| PC sends | ESP32 replies |
|---|---|
| `g` | `AF` if the plate isn't at home. Otherwise `K` ×8, then the plate drives back and an empty line ends the sequence (no homing) |
| `h` | `HOK` or `E` (a homing search can take close to a minute) |
| `a` / `d` | `AT` (aligned) / `AF` (not aligned) |
| `s` | `ES`, but only while `g` or `h` is running |

## Serial safety

The port is closed on every exit route:
- Disconnect button
- window close
- Ctrl+C or kill
- crash
- console window closed (Windows)
- USB unplugged

Reads and writes have short timeouts, so the program can't hang while holding the port.

## Settings worth knowing

| Setting | Default | Meaning |
|---|---|---|
| `CAMERA_NAME` | `"C920"` | Camera picked by name (Linux) |
| `CAM_MANUAL` | see file | Default manual camera values (`camera_settings.json` overrides them) |
| `POWER_LINE_HZ` | 60 | Mains frequency for anti-flicker |
| `SETTLE_S` | 0.15 | Photo taken from a frame at least this long after `K` |
| `SEQUENCE_END_FALLBACK_S` | 8.0 | Finish the sequence this long after the 8th `K` if the end line is missed |
| `BACKGROUNDS`, `TEST_ONLY_BACKGROUNDS`, `OFFSETS` | G/B/X, X, 3 offsets | Selection options |

## Troubleshooting

| Message | Fix |
|---|---|
| *Could not open /dev/ttyUSB0: no permission* | `sudo usermod -aG dialout $USER`, then log out or reboot |
| *Plate NOT aligned with home* | Press Home, wait for *Home reached*, capture again |
| *manual settings NOT confirmed … install v4l-utils* | `sudo apt install v4l-utils`, then Restart camera |
| *parts.csv or captures.csv is open in another program* | Close the file (e.g. in Excel/LibreOffice) |
| *ESP32 did NOT confirm STOP* | Press STOP again or cut power. `s` only works during `g` / `h` |

---

## Version history

### Current version
- **Backgrounds** are now **G** (gray table), **B** (black table) and **X** (cluttered gray,
  production-like).
- **bgX is always test:** every bgX image is written as `split = test` in `captures.csv`,
  whatever the piece's own split. The GUI shows *test (forced by bgX)*.
- **`parts.csv` unchanged:** it still holds the piece's normal split.
- **Old photos:** existing `bgP` / `bgC` images are left on disk and still count for session
  numbers.

### Previous version
- **Offset toggle:** **no offset / offset1 / offset2**. It's stored only at the start of the
  `notes` column, never in the file name.
- **Backgrounds:** P (paper wrap), G (gray table), C (cardboard clutter), X (gray clutter).
- **Automatic clean-up of `captures.csv`:** rows whose images were deleted by hand are
  removed, so a retake never leaves duplicate rows. A backup is kept as `captures.csv.bak`.
