# AI Vision Inspector · ERI
 
**ERI – Laboratorio de Electrónica y Robótica Industrial**, Universidad Galileo.
 
Operator station for the desk assembly line's **AI piece inspection**. The cobot places a piece on the turntable,
the turntable stops 8 times (45° each) while a Logitech C920 takes a photo at each stop, and one ONNX model on the
CPU decides **which piece** it is (Top / Middle / Base) and **whether it is defective** (shape defects and wrong
colour). The result goes to the Schneider PLC, which tells the cobot where to put the piece. When the AI is not
sure, the **operator decides**.
 
## Modes
 
| Mode | Start with | Hardware | Use |
|---|---|---|---|
| **INSPECTOR** | desktop shortcut *AI Vision Inspector*, `START_INSPECTOR.bat` | everything real; **AUTO** by default (the PLC starts each inspection) | production |
| **DEMO** | *… (DEMO)*, `START_DEMO.bat` | real turntable, light, camera and model; **no PLC** – the operator presses START and confirms PIECE REMOVED | demonstrations, collecting dataset photos |
| **SIMULATOR** | *… (SIMULATOR)*, `START_SIMULATOR.bat` | nothing real; **START INSPECTION asks for 8 photos** of one piece and the whole cycle (light, turntable, PLC, cobot) is simulated around them | trying the model on any set of station photos |
 
Every mode exists in English and Spanish (the shortcuts, or the EN/ES button in the top bar). Each mode keeps its
own data folder: `data\`, `data_demo\`, `data_sim\`.
 
## Install (Windows 10/11)
 
1. Copy this folder to the PC, e.g. `C:\AIInspector\`.
2. Run **`INSTALL.bat`**. It installs Python 3.11 if needed (this user only), puts all libraries in a private
   `.venv`, creates the desktop shortcuts (3 modes × 2 languages, with the version number) and can start the
   inspector at login.
3. First start: in CONFIGURATION pick the two ESP32 ports (turntable, overhead light) and check the PLC address.
No internet on the operator PC: run `PREPARE_OFFLINE.bat` on a PC with internet, then copy the folder over.
 
## Operating
 
| Step | What happens |
|---|---|
| Start-up | Press **HOME**. The PLC first confirms the cobot is clear (*cell check*), then the turntable homes. |
| Load | The cobot loads a piece. **AUTO** starts the inspection by itself; in **MANUAL** press **START INSPECTION**. |
| Capture | Light on, 8 photos, light off. The plate spins back and is confirmed at home (`h` → `HOK`) while the AI works. |
| Result | **PASS / REJECT** go to the PLC only once the plate is home; the cobot takes the piece to storage or the reject bin. |
| **Operator check** | Pop-up when the piece type is below 70 % or the photos are bad: enlarge the photos, choose the piece type, then GOOD or DEFECTIVE. **RE-INSPECT** repeats the 8 photos. |
| Wrong colour | Checked only on pieces the model finds correct (`-OK`): an OK shape in the wrong colour is REJECTED as *wrong colour*. On pieces with a shape defect the colour result is ignored (none of the manufactured pieces is both defective and the wrong colour), so only the defect type and its boxes are shown. |
| Empty plate | The AI never acts on "no piece" alone: the operator must confirm it three times (the cobot would otherwise place a second piece on top). |
| **STOP** | Red button or **Esc**, always active. It stops the **turntable only**; to stop the cell, use the PLC stop or the hard-wired E-stop. After a STOP during motion, press HOME. |
 
> ⚠ The software STOP is not a safety-rated emergency stop. The cell keeps its hard-wired E-stop circuit.
 
**What the program guarantees:** the turntable never moves without the PLC's grant (the cobot is out and locked
out); one turntable command at a time; the plate stays still while a piece waits for the cobot; the position is
believed only after `HOK`; any unexpected movement, fault or lost connection while a piece waits **interrupts**
the cycle (nothing more is sent to the PLC, the operator removes the piece and presses RESOLVE).
 
### Labels and rating them for the report
 
**LABELS** (top of the photo grid) draws the boxes of the labelling model `boxes_v2.onnx` – information only, it
never decides. While labels are on, a toolbar shows:
 
* **Min. confidence** – slider for the lowest box confidence drawn (saved in `config.json`, all modes).
* **Include in report** – while ticked, the boxes of each inspection are rated: click a photo, and under the
  enlarged photo mark each numbered box **BOX GOOD** or **BOX WRONG** (then the reason: *over-extended*,
  *under-extended* or *unrelated object*). The toolbar counts the rated boxes.
STATISTICS → **EXPORT CURRENT SESSION REPORT** writes an HTML report (print to PDF from the browser). With rated
boxes it includes a **Label boxes** section: box precision, why boxes were wrong, and precision per label and per
confidence band – the data for choosing the slider value or asking for a better labelling model.
 
## Accuracy and known limits (EU AI Act Art. 13)
 
**Measured accuracy (model v4).** On 98 test inspections of physical parts never used for training:
piece variant correct in 98/98; defective parts accepted as good: 0 of 74 (recall 100 %, 95 % CI 95.1–100);
good parts rejected: 1 of 24 (precision 98.7 %, 95 % CI 92.8–99.8); wrong colour caught 3/3, with 3 false
colour alarms in 95 (3.2 %). On the real line (30-Nov and 1-Dec-2026): 47/47 correct decisions.
Sources: `experiments/v4/`, `docs/resultados.md`, `reports/`.
 
**What can lower accuracy. Stop and re-check if any of these happens:**
- **New background, layout or camera position.** v4 was trained with photos of the final cell scene; on a
  background it had never seen, v3 dropped to 12/16 fully correct inspections.
- **Light off or camera settings changed** (exposure 77, focus 65, white balance 5200, gain 0). The program
  logs the camera settings at start-up and on every inspection, but a change does not stop the inspection.
  The light is checked only by the ESP32 answering "light on": a burnt-out LED is not detected.
- **A defect that is not one of the 9 designed ones.** The model assigns it to the closest variant, often OK.
- **Yellow Middle parts under the cell light** cause most false colour alarms; a filament with a similar
  shade to the correct one may pass the colour check.
- **Small test set:** one physical copy per variant, so results have a margin of about ±5 points.
- **Network.** Run the cell only on its isolated subnet (10.40.43.0/24), with no internet access and no
  unregistered devices: Modbus TCP has no authentication. Port security on that subnet is the lab's job.
**When the operator decides.** If the piece-type confidence is below 70 % (`piece_min`), the operator
picks the piece type before the cobot gets anything. An empty plate is never accepted automatically.
The software STOP only stops the turntable; to stop the cell, use the PLC stop or the hard-wired E-stop.
 
## Configuration (`config.json`)
 
Created on the first start; older files are tidied up automatically (unknown settings removed). Everything can
stay at its default except the ports and the PLC address, which are set from CONFIGURATION.
 
| Setting | Meaning |
|---|---|
| `station_name`, `line_name` | Shown in the title bar and the report |
| `ui.language`, `ui.fullscreen` | `en` / `es`; F11 toggles fullscreen |
| `esp32.port`, `light.port` | Serial ports of the turntable and the overhead light (set in CONFIGURATION) |
| `light.use_during_inspection` | Light on for the 8 photos (the colour check needs the reference lighting) |
| `camera.index`, `camera.lock` | Webcam number; manual exposure (**-7**), focus, white balance – applied every time the camera opens |
| `ai.piece_min` | Piece-type confidence below this → operator check (default 0.70) |
| `ai.uncertain_below` | Defect-type confidence below this is reported as low (does not stop the line) |
| `labels.min_conf` | Lowest label confidence drawn (the slider) |
| `plc.host`, `plc.port`, `plc.unit_id` | TM221 at 10.40.43.150:502, unit 1 |
| `dataset.*` | DEMO dataset capture: target folder, background code, split |
 
## Hardware interfaces
 
**Turntable ESP32** (115200 baud). PC → `g` inspect, `h` home, `a`/`d` jog, `s` stop. ESP32 → `K` (in position,
take the photo), `HOK` (homed), `AT`/`AF` (aligned / not aligned, after a jog or when `g` is refused), `E` (error).
The firmware sends `K` at the start and after each 45° step, spins back CCW and ends with a line end; the program
then confirms home with `h`.
 
**Overhead light ESP32**: `o` → `ON`, `f` → `OFF`.
 
**PLC**: Modbus TCP to the automation team's TM221 program, used as it is. Registers, handshakes and the cycle are
in **`PLC_REGISTERS.md`**.
 
## AI model
 
`models\` holds the only model the program runs:
 
| File | Role |
|---|---|
| `inspection.onnx` + `pipeline.json` | Inspection model (EfficientNet-B0 v4): crop, size, normalisation, classes, decision limits and colour references are all read from `pipeline.json` |
| `train_v2.py` | Model developer's script, **unchanged** – the wrong-colour check uses its `colour_features()` |
| `boxes_v2.onnx` | Labelling model (boxes only) |
 
If the camera or the plate moves, the crop no longer fits: CONFIGURATION → **CHECK CROP REGION** shows it, and the
model developer must deliver a new `pipeline.json`.
 
## Data written
 
```
data\inspections.csv                       one row per piece (decision, AI result, confidences, cycle time)
data\review_labels.csv                     every operator decision (labelled data for retraining)
data\inspections\<date>\<id>\              the 8 photos, result.json, box_ratings.json (if rated)
data\logs\<date>.log                       event log + turntable / light serial traffic
data\reports\                              exported session reports
data_demo\dataset\                         DEMO dataset capture (train_v2.py file names)
```
 
## Troubleshooting
 
| Symptom | Fix |
|---|---|
| Turntable won't move, *cell check* never ends | The PLC has not granted the motion. CONFIGURATION shows the cobot state (e.g. placing, unloading, Dobot error – press START on the PLC panel). STOP cancels. |
| PLC: NO PROGRAM | The PLC answers but is in STOP. Put it in RUN. |
| PLC: OFFLINE | Ping 10.40.43.150; the PC must be on 10.40.43.x; unit ID 1. |
| PLC ALARM 3 | The cobot measured a height that does not match the piece type sent on a PASS. Check the piece. |
| Stuck at *Cobot taking the piece out* | The PLC unloads only when the cobot is ready, START was pressed on the panel, and the cobot loaded that piece. |
| "COMx is in use" | Close Arduino IDE / serial monitors, reconnect in CONFIGURATION. |
| Camera DISCONNECTED or wrong resolution | Close other camera apps (Teams, Camera…), RESTART CAMERA. The model needs 1920×1080. |
| Many operator checks / wrong colours | Light, exposure or camera position differ from the training photos: check `camera.lock` and CHECK CROP REGION. |
| The program does not open | See `crash.log` in the program folder. |
 
## Files
 
```
run_inspector.py          entry point (--demo, --sim, --lang)
inspector/                ai.py (model + labels), colour.py (wrong-colour check), camera.py, esp32.py, plc.py,
                          sim.py (SIMULATOR hardware), records.py, report.py, dataset.py (DEMO capture),
                          config.py, i18n.py + i18n_es.py (Spanish), ui/ (screens, widgets, ERI brand)
models/                   inspection.onnx, pipeline.json, train_v2.py, boxes_v2.onnx
assets/                   ERI logo, icons, pattern, Bebas Neue font (SIL OFL), program icon
INSTALL.bat, PREPARE_OFFLINE.bat, make_shortcuts.ps1    installation
START_INSPECTOR.bat, START_DEMO.bat, START_SIMULATOR.bat
PLC_REGISTERS.md          PLC interface for the automation team
```
 
Corporate identity follows the ERI brand manual (Downriver, Ukraine Blue, Bebas Neue, Tahoma). Green, amber and
red appear only where they carry machine-state meaning (IEC 60073).
 
