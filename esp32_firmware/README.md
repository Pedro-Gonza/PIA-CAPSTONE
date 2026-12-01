# ESP32 Turntable & Light Controller

Two ESP32 sketches for the Arduino IDE. Each runs on its own board and is controlled by single-character serial commands (115200 baud), so both are easy to drive from an external program.

---

## 1. Turntable — `servo_base.ino`

Rotates a turntable with a continuous-rotation MG996R servo in seven 45° steps, using an IR sensor to detect the home position.

### Wiring

| Part | ESP32 pin |
|------|-----------|
| Servo signal | GPIO 18 |
| IR sensor output | GPIO 4 (HIGH = aligned at home) |

Power the servo from a separate 5–6 V supply (≥ 3 A) with its ground connected to the ESP32's ground.

### Serial commands

| Command | Action | Reply |
|---------|--------|-------|
| `g` | Runs the step sequence: 7 × 45° steps clockwise, then returns counter-clockwise. Only starts if the plate is at home. | `K` after the start and after each step, then a newline. `AF` if not at home. |
| `h` | Finds home by stepping in small pulses and checking the IR sensor. | `HOK` if found, `E` if not |
| `a` / `d` | Moves one small step CCW / CW. | `AT` (aligned) or `AF` (not aligned) |
| `s` | Emergency stop during `g` or `h`. The servo stops immediately. | `ES` |
| `c` | Dead-zone test for tuning (prints `C <offset>` while trying each speed). | `C ...`, then `C done` |

On boot the board reports `AT` or `AF`.

### Tuning

Rotation is time-based (continuous servos have no position feedback). Tune these values at the top of the sketch:

- `STEP_MS`: time for one 45° step
- `RETURN_MS`: duration of the return trip
- `STOP_US`: the true stop pulse, if the servo creeps at 1500 µs
- `HOME_SETTLE_MS`, `HOME_LEG_NUDGES`, `HOME_MAX_LEGS`: homing speed and search range

---

## 2. Lights — 9× WS2812B NeoPixels

Turns a 9-LED WS2812B array on (full-brightness white) or off.

### Wiring

| Part | ESP32 pin |
|------|-----------|
| LED DIN | GPIO 14 (via a ~330 Ω resistor) |

Power the LEDs from 5 V (about 0.5 A at full white), not the 3.3 V pin, with a common ground. A 470–1000 µF capacitor across the LED power is recommended.

### Serial commands

| Command | Action | Reply |
|---------|--------|-------|
| `o` | All LEDs white, full brightness | `ON` |
| `f` | All LEDs off | `OFF` |

### Dependency

- [Adafruit NeoPixel](https://github.com/adafruit/Adafruit_NeoPixel): install via **Sketch → Include Library → Manage Libraries**

---

## Requirements

- Arduino IDE with the ESP32 board package (core 2.x or 3.x)
- Two ESP32 boards (developed on ESP32 WROVER)

