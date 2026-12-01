"""
PLC link: Schneider TM221 running the automation team's program "Demostraciones", over Modbus TCP
(small built-in client, no extra library). The register map is fixed by that program (see PLC_REGISTERS.md).

The PC keeps an OUTPUT IMAGE and writes it on every poll, then reads the PLC's words. All handshakes are
echo handshakes: the PC writes a new non-zero number and waits until the PLC copies that same number back,
so a stale value can never pass for a fresh confirmation.

PC -> PLC   %MW100 piece type  %MW101 result  %MW102 result seq  %MW103 table state
            %MW104 motion request token  %MW105 heartbeat (+1 every write; the PLC's 2 s watchdog)
PLC -> PC   %MW110 new piece loaded (+1)  %MW111 result ack (= seq)  %MW112 status (= cobot state)
            %MW113 unload done (= seq)  %MW114 motion grant (= token)  %MW220-222 cobot / belt / alarm

Program check: a TM221 in STOP still answers Modbus. Every 2 s the PC writes 65535 into %MW112; the
running program overwrites it on every scan (Rung89). Still 65535 twice in a row -> PLC PROGRAM NOT RUNNING.

Modes: INSPECTOR = Modbus TCP, DEMO = no PLC (the operator does the PLC steps), SIMULATOR = sim.SimPLCBackend.
"""

import socket
import struct
import threading
import time


class ModbusError(Exception):
    pass


# ------------------------------------------------------------------ transports
class ModbusTCP:
    def __init__(self, host, port=502, unit=1, timeout=0.5):
        self.host, self.port, self.unit, self.timeout = host, int(port), int(unit), float(timeout)
        self.sock = None
        self.tid = 0

    def connect(self):
        self.close()
        s = socket.create_connection((self.host, self.port), timeout=max(self.timeout, 1.0))
        s.settimeout(self.timeout)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock = s

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception:
                pass
        self.sock = None

    def _recv(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ModbusError("connection closed by PLC")
            buf += chunk
        return buf

    def _xfer(self, pdu):
        if self.sock is None:
            self.connect()
        self.tid = (self.tid + 1) & 0xFFFF
        self.sock.sendall(struct.pack(">HHHB", self.tid, 0, len(pdu) + 1, self.unit) + pdu)
        while True:
            tid, _, length, _ = struct.unpack(">HHHB", self._recv(7))
            body = self._recv(length - 1)
            if tid == self.tid:
                break                       # skip stale replies from an earlier timeout
        if body[0] & 0x80:
            raise ModbusError(f"PLC exception code {body[1]}")
        return body

    def read_holding(self, addr, count):
        b = self._xfer(struct.pack(">BHH", 3, addr, count))
        return list(struct.unpack(f">{count}H", b[2:2 + 2 * count]))

    def write_multiple(self, addr, values):
        vals = [int(v) & 0xFFFF for v in values]
        self._xfer(struct.pack(f">BHHB{len(vals)}H", 16, addr, len(vals), 2 * len(vals), *vals))


TABLE_UNKNOWN = 0       # position unknown (start-up, after STOP, not aligned)  -> cobot keep out
TABLE_HOME_READY = 1    # home, still, empty-or-loadable                         -> cobot may LOAD
TABLE_INSPECTING = 2    # rotating through the 8 views                           -> keep out
TABLE_PARKED = 3        # stopped at home with the inspected piece on it         -> cobot may UNLOAD once the result is acknowledged
TABLE_HOMING = 4        # homing                                                 -> keep out
TABLE_FAULT = 5         # ESP32 error / interrupted cycle, needs a person         -> keep out
TABLE_JOGGING = 6       # maintenance jog                                        -> keep out
TABLE_NAMES = {0: "UNKNOWN", 1: "HOME_READY", 2: "INSPECTING", 3: "PARKED", 4: "HOMING", 5: "FAULT", 6: "JOGGING"}

# Register map of the PLC program (Schneider %MWn = holding-register offset n). The PC writes 100-105 in one
# FC16 every poll, then reads 110-114 and 220-222 (FC03).
OUT_KEYS = ["pc_piece_type", "pc_result", "pc_result_seq", "pc_table_state", "pc_motion_req", "pc_heartbeat"]
OUT_BASE = 100                      # %MW100 PC_TIPO ... %MW105 PC_HEARTBEAT, in OUT_KEYS order
IN_KEYS = ["plc_request_seq", "plc_ack_seq", "plc_status", "plc_unload_seq", "plc_motion_grant"]
IN_BASE = 110                       # %MW110 PLC_REQUEST_SEQ ... %MW114 PLC_MOTION_GRANT
EXTRA_KEYS = ["plc_arm_state", "plc_belt_state", "plc_alarm"]
EXTRA_BASE = 220                    # %MW220 E_BRAZO, %MW221 E_BANDA, %MW222 ALARMA (read only, for the screen)
STATUS_REG = 112                    # %MW112 PLC_STATUS (= E_BRAZO, Rung89): also the program-running probe

PIECE_CODES = {"top": 3, "middle": 2, "base": 1}      # %MW100: 1 BASE, 2 ASIENTOS, 3 CHASIS
PASS, REJECT = 1, 2                                   # %MW101: 1 PASS, anything else REJECT
EMPTY_AS = (PIECE_CODES["top"], REJECT)               # no 'empty' code: REJECT at the tallest-piece height
POLL_S, TIMEOUT_S, PROBE_EVERY_S = 0.25, 0.5, 2.0
PROBE = 65535          # never a valid E_BRAZO value: written into %MW112, the running program overwrites it

# PLC program "Demostraciones" (TM221CE24T), as documented by the automation team:
ARM_STATES = {        # %MW220 E_BRAZO = %MW112 PLC_STATUS (copied every scan by Rung89)
    0: "starting", 1: "initialising the Dobot", 10: "ready",
    20: "picking a piece from the belt", 21: "picking a piece from the belt", 23: "picking a piece from the belt",
    24: "picking a piece from the belt", 25: "piece not picked - cleaning the belt",
    30: "holding a piece, waiting to place it on the turntable", 31: "placing a piece on the turntable",
    60: "moving a piece from storage to assembly", 70: "unloading the turntable",
    90: "DOBOT ERROR", 900: "DOBOT ERROR - press START on the PLC panel",
}
ARM_HOLDS_TABLE = {0, 1, 31, 70, 900}      # Rung86 MESA_BLOQUEADA: no motion grant in these states
ALARMS = {            # %MW222 ALARMA
    0: "", 1: "piece not picked from the belt", 2: "belt jam",
    3: "piece height does not match the piece type", 4: "storage full", 5: "Dobot error", 6: "PC heartbeat lost",
}


class PLCLink:
    def __init__(self, cfg, events, sim_world=None):
        self.cfg, self.events, self.world = cfg, events, sim_world
        self.mode = {"normal": "tcp", "demo": "off", "sim": "sim"}[cfg.mode]
        self._lock = threading.Lock()
        self.out = {k: 0 for k in OUT_KEYS}
        self.out_version = 0
        self._stop = threading.Event()
        self._thread = None
        self.client = None
        self.last_regs = {}
        self._state = None

    # ---- called from the GUI thread
    def set_outputs(self, **kw):
        """Update the output image. Returns its version; a plc_regs event carrying
        version >= this number proves the PLC has received these values."""
        with self._lock:
            for k, v in kw.items():
                if k not in self.out:
                    raise KeyError(k)
                self.out[k] = int(v) & 0xFFFF
            self.out_version += 1
            return self.out_version

    def outputs(self):
        with self._lock:
            return dict(self.out)

    # ---- lifecycle
    def start(self):
        self.stop()
        p = self.cfg["plc"]
        if self.mode == "tcp":
            self.client = ModbusTCP(p["host"], p["port"], p["unit_id"], TIMEOUT_S)
        elif self.mode == "sim":
            from .sim import SimPLCBackend
            self.client = SimPLCBackend(self.world)
        else:
            self.client = None
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="plc", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        th, self._thread = self._thread, None
        if th is not None:
            th.join(timeout=2)
        if self.client is not None:
            try:
                self.client.close()
            except Exception:
                pass

    def describe(self):
        p = self.cfg["plc"]
        return {"off": "no PLC (DEMO)", "tcp": f"Modbus TCP {p['host']}:{p['port']} (unit {p['unit_id']})",
                "sim": "Simulated PLC"}[self.mode]

    def _post_state(self, state, msg=""):
        if (state, msg) != self._state:
            self._state = (state, msg)
            self.events.put(("plc_state", state, msg))

    def _read_inputs(self):
        vals = self.client.read_holding(IN_BASE, len(IN_KEYS))
        regs = dict(zip(IN_KEYS, vals))
        regs.update(zip(EXTRA_KEYS, self.client.read_holding(EXTRA_BASE, len(EXTRA_KEYS))))
        return regs

    # ---- main loop
    def _run(self):
        next_connect, connected, hb = 0.0, False, 0
        probe_pending, probe_misses, probe_ok, next_probe = False, 0, None, 0.0
        last_status = None
        while not self._stop.is_set():
            time.sleep(POLL_S)
            if self.client is None:
                self._post_state("off", self.describe())
                continue
            try:
                if not connected:
                    if time.monotonic() < next_connect:
                        continue
                    self.client.connect()
                    connected = True
                with self._lock:
                    hb = (hb + 1) & 0xFFFF
                    self.out["pc_heartbeat"] = hb
                    img, ver = dict(self.out), self.out_version
                self.client.write_multiple(OUT_BASE, [img[k] for k in OUT_KEYS])      # one atomic write
                regs = self._read_inputs()
                now = time.monotonic()
                st = regs.get("plc_status")
                if probe_pending:
                    probe_pending = False
                    if st == PROBE:
                        probe_misses += 1
                    else:
                        probe_misses, probe_ok = 0, True
                if st == PROBE:
                    regs["plc_status"] = last_status if last_status is not None else 0
                else:
                    last_status = st
                if now >= next_probe:
                    self.client.write_multiple(STATUS_REG, [PROBE])
                    probe_pending, next_probe = True, now + PROBE_EVERY_S
                self.last_regs = regs
                if probe_misses >= 2:
                    self._post_state("noprogram", f"{self.describe()}: connected, but the PLC PROGRAM is not running "
                                                  "(PLC in STOP? %MW112 is no longer refreshed by the program)")
                else:
                    self._post_state("online", self.describe() + (" · program running" if probe_ok else ""))
                self.events.put(("plc_regs", regs, ver))
            except Exception as e:
                connected = False
                probe_pending, probe_misses, probe_ok, next_probe = False, 0, None, 0.0
                try:
                    self.client.close()
                except Exception:
                    pass
                next_connect = time.monotonic() + 1.5
                self._post_state("offline", f"{self.describe()}: {e}")
