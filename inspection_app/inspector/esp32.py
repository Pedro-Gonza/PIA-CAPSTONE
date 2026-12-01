"""
ESP32 turntable link (USB serial, 115200 baud).

PC -> ESP32 (single chars):  g = inspection sequence, h = home, a = jog CCW, d = jog CW, s = STOP
ESP32 -> PC (tokens):        K = in position, take photo; AT / AF = aligned / not aligned after jog;
                             HOK = homed OK; E = error (manual intervention)

Firmware (final, cannot be changed): 'g' sends K at the start position and after each 45 deg step (8 in
all), then spins the plate back CCW and ends with Serial.println() - it never reports the home position.
The PC treats that line end as "spin back finished" and confirms the position with 'h' -> HOK.
'g' while the plate is not aligned -> AF, no motion. A HOK/AT/AF/E/K that nobody asked for while the
plate should be still is treated as "the table moved on its own" (alarm).

Tokens are recognised with or without newlines (Serial.print or Serial.println).
Anything that isn't a clean token (boot log, debug prints) is shown in the log but never acted on.
"""

import re
import sys
import threading
import time

import serial
import serial.tools.list_ports

IS_WIN = sys.platform.startswith("win")
TOKEN_RE = re.compile(r"HOK|AT|AF|K|E")
WORD_RE = re.compile(r"^(?:HOK|AT|AF|K|E)+$")
TOKEN_GAP_S = 0.05          # silence that ends a token when the ESP32 sends no newline
SIM_PORT = "SIMULATOR"
SIM_LIGHT_PORT = "SIMULATOR-LIGHT"
LIGHT_TOKENS = ("OFF", "ON")          # ESP32 #2 (overhead light): 'o' -> "ON", 'f' -> "OFF"

# USB-serial chips typically used on ESP32 dev boards
_ESP_HINTS = ("cp210", "ch340", "ch910", "ch343", "ch9102", "silicon labs", "usb-serial", "usb serial",
              "esp32", "jtag", "uart")


def list_ports(include_sim=False, light=False):
    """[(device, description)] sorted, plus the simulator entry."""
    out = []
    try:
        for p in sorted(serial.tools.list_ports.comports(), key=lambda p: p.device):
            out.append((p.device, p.description or ""))
    except Exception:
        pass
    if include_sim:
        out.append((SIM_LIGHT_PORT, "Simulated overhead light") if light else
                   (SIM_PORT, "Simulated turntable"))
    return out


def guess_esp_port(exclude=()):
    for dev, desc in list_ports(include_sim=False):
        if dev in exclude:
            continue
        if any(h in desc.lower() for h in _ESP_HINTS):
            return dev
    return None


class SerialLink:
    """Owns the serial port. close() is idempotent and safe from any thread."""

    def __init__(self, events, baud=115200, tag="esp", tokens=None):
        """tag: event prefix ('esp' = turntable, 'light' = overhead light). tokens: reply words to act on."""
        self.events = events
        self.baud = baud
        self.tag = tag
        if tokens:
            alt = "|".join(sorted(tokens, key=len, reverse=True))
            self.token_re, self.word_re = re.compile(alt), re.compile(rf"^(?:{alt})+$")
        else:
            self.token_re, self.word_re = TOKEN_RE, WORD_RE
        self.port = None
        self._ser = None
        self._thread = None
        self._stop = threading.Event()
        self._lock = threading.RLock()

    @property
    def is_open(self):
        s = self._ser
        return s is not None and s.is_open

    def open(self, port):
        with self._lock:
            self.close()
            ser = serial.Serial()
            ser.port = port
            ser.baudrate = self.baud
            ser.timeout = 0.02
            ser.write_timeout = 1.0
            ser.dtr = False             # don't push the ESP32 into reset / boot mode
            ser.rts = False
            if not IS_WIN:
                ser.exclusive = True
            ser.open()
            try:
                ser.reset_input_buffer()
                ser.reset_output_buffer()
                self._stop.clear()
                self._ser = ser
                self.port = port
                self._thread = threading.Thread(target=self._reader, args=(ser,), name=f"{self.tag}-reader", daemon=True)
                self._thread.start()
            except Exception:
                self._ser = None
                try:
                    ser.close()
                except Exception:
                    pass
                raise

    def write_char(self, ch):
        with self._lock:
            ser = self._ser
            if ser is None or not ser.is_open:
                raise serial.SerialException("not connected")
            ser.write(ch.encode("ascii"))
            ser.flush()

    def close(self):
        with self._lock:
            ser, self._ser = self._ser, None
            th, self._thread = self._thread, None
            self._stop.set()
        if ser is None:
            return
        try:
            ser.cancel_read()
        except Exception:
            pass
        if th is not None and th is not threading.current_thread():
            th.join(timeout=1.0)
        for fn in (ser.reset_input_buffer, ser.reset_output_buffer):
            try:
                fn()
            except Exception:
                pass
        try:
            ser.close()
        except Exception:
            pass

    def _reader(self, ser):
        buf, last = "", time.monotonic()
        try:
            while not self._stop.is_set():
                data = ser.read(ser.in_waiting or 1)
                now = time.monotonic()
                noise = []
                if data:
                    text = data.decode("ascii", errors="replace")
                    last = now
                    if self.tag == "esp" and "\n" in text:
                        # A line end is a signal of its own: the turntable firmware ends its 'g' routine with
                        # Serial.println() once the plate is back at the start. Words before it come first.
                        *lines, text = text.split("\n")
                        for ln in lines:
                            for w in re.split(r"\s+", buf + ln):
                                if w:
                                    self._word(w, now, noise)
                            buf = ""
                            self.events.put((f"{self.tag}_eol", now))
                    buf += text
                    *words, buf = re.split(r"\s+", buf)
                    for w in words:
                        if w:
                            self._word(w, now, noise)
                    if len(buf) > 256:
                        self._word(buf, now, noise)
                        buf = ""
                elif buf and now - last >= TOKEN_GAP_S:
                    self._word(buf, last, noise)
                    buf = ""
                if noise:
                    self.events.put((f"{self.tag}_text", " ".join(noise)[:160]))
        except Exception as e:
            if not self._stop.is_set():
                self.events.put((f"{self.tag}_lost", str(e) or type(e).__name__))

    def _word(self, w, t, noise):
        if self.word_re.match(w):
            for tok in self.token_re.findall(w):
                self.events.put((f"{self.tag}_tok", tok, t))
        else:
            noise.append(w)
