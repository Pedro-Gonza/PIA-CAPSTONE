# PLC interface – AI Vision Inspector ↔ TM221 program "Demostraciones"

The inspection software works with the automation team's PLC program **exactly as documented, with no changes to it**.
Everything below comes from their program documentation (symbol table and rungs). Nothing has to be added to the PLC.

## Connection

| Item | Value |
|---|---|
| PLC | Schneider TM221CE24T, Modbus TCP server enabled on ETH1 |
| IP address | **10.40.43.150**, mask 255.255.255.0, gateway 10.40.43.1. The ETH1 configuration page says .150. The description page says .110, so check on site. |
| Port / unit ID | 502 / **1** (any ID except 255. On the M221, 255 addresses the network objects %IWM/%QWM, not %MW.) |
| Inspection PC | Fixed IP on the same subnet, e.g. 10.40.43.20 / 255.255.255.0. Avoid .5 (the Dobot) and .150. |
| Poll | Every 250 ms: one FC16 write of %MW100–105, then one FC03 read of %MW110–114 and one FC03 read of %MW220–222 |

Settings in `config.json` → `"plc"`: `host`, `port`, `unit_id` (also editable in CONFIGURATION → PLC & cobot cell). The register map below is fixed by the PLC program and is not configurable. Only INSPECTOR mode talks to the PLC; DEMO has no PLC and SIMULATOR simulates it.

## Words the PC writes (FC16, every poll)

| %MW | PLC symbol | What the PC sends |
|---|---|---|
| 100 | PC_TIPO | 1 BASE, 2 ASIENTOS (middle), 3 CHASIS (top) |
| 101 | PC_RESULTADO | 1 PASS, 2 REJECT. The program treats any value other than 1 as reject (Rung10/11). |
| 102 | PC_RES_SEQ | New non-zero number per result. It is never equal to the last value acknowledged in %MW111, because Rung12 ignores a repeat. |
| 103 | PC_ESTADO_MESA | 1 = at home, ready to load. 3 = stopped with the inspected piece on it. 0/2/4/5/6 = moving / unknown / fault (keep out). |
| 104 | PC_MOTION_REQ | Non-zero token while the PC wants to turn the table, 0 otherwise. This drives MESA_LIBRE (Rung9). |
| 105 | PC_HEARTBEAT | +1 on every write (4 Hz). This feeds the program's 2 s watchdog (Rung6–8 → PC_VIVO, ALARMA 6). |

## Words the PC reads (FC03)

| %MW | PLC symbol | How the PC uses it |
|---|---|---|
| 110 | PLC_REQUEST_SEQ | When it changes, a new piece is on the turntable (Rung68). In AUTO mode, inspection starts. |
| 111 | PLC_ACK_SEQ | When it equals %MW102, the PLC has latched the result (Rung12). |
| 112 | PLC_STATUS | Copy of E_BRAZO (Rung89). Also used for the program-running check (below). |
| 113 | PLC_UNLOAD_SEQ | When it equals %MW102, the cobot has unloaded the table (Rung83). The table then homes. |
| 114 | PLC_MOTION_GRANT | When it equals %MW104, the table may turn (Rung87/88). |
| 220–222 | E_BRAZO, E_BANDA, ALARMA | Read only, to show the cobot state and alarm text on screen. |

## The one extra write: program-running check

A TM221 in STOP still answers Modbus, so "connected" does not prove the program runs. The program needs no edit for this check:

* Every 2 s the PC writes **65535 into %MW112**.
* Rung89 (`%MW112 := %MW220`) overwrites it on every scan. Nothing in the program reads %MW112.
* If the next read still shows 65535 twice in a row, the PC shows **PLC PROGRAM NOT RUNNING** and blocks all turntable motion.

65535 is not a valid E_BRAZO value and is never displayed.

## Cycle, as their program runs it

1. The table is at home and %MW103 = 1, with PC_VIVO and %MW104 = 0. The cobot loads a piece. %MW110 then goes +1 and PIEZA_EN_MESA is set.
2. The PC turns the table. %MW104 = token, and the PLC grants it in %MW114 unless E_BRAZO is 0/1/31/70/900. The PC takes 8 photos.
3. The plate spins back CCW (%MW103 = 4, %MW104 still asserted). When the turntable signals the end of its sequence, the PC runs the homing sequence (`h`) until `HOK`. Only then: %MW103 = 3, %MW104 = 0.
4. **Only after that**, the PC writes type and result to %MW100/101, then a new %MW102. The PLC copies it into %MW111. A homing failure or STOP sends nothing: the cycle is interrupted and %MW103 = 5.
5. Rung44 unloads when E_BRAZO = 10, EN_MARCHA, result pending, piece on table, %MW103 = 3 and MESA_LIBRE. PASS goes to storage by type; REJECT goes to destination 0 (discard). When done, %MW113 is set to the seq.
6. The table is already home, so nothing moves: %MW103 = 1 and the cycle repeats.

## Behaviour you should know about

* **"Plate is empty"** (operator-confirmed): the program has no empty code. The PC therefore sends **REJECT + type 3**. The cobot makes its discard move at the tallest-piece height, picks nothing, and clears PIEZA_EN_MESA, so the next piece can be loaded. Sending "empty" any other way would leave the program waiting forever (Rung44 needs a result).
* **Height cross-check:** on a PASS, Rung45 compares our type with the height the cobot measured (ALTURA_DET 1 = tall = CHASIS). If they disagree, the PLC raises **ALARMA 3** and the PC shows it. A REJECT never raises it.
* **Loading by hand:** PIEZA_EN_MESA is only set when the cobot loads (Rung68). If someone places a piece by hand, the PC can inspect it, but the cobot will not unload it. In production, let the cobot load.
* **Motion grant waits** while the cobot is starting (0/1), placing (31), unloading (70) or in Dobot error (900, cleared with START %I0.3). The PC screen shows the reason. EN_MARCHA (START on the panel) is needed for loading and unloading.

## Tested

The PC was run against an emulator of the rungs above (0, 6–12, 44–45, 54/66/68, 83, 86–89) over real Modbus TCP:

* Full cycles: load → inspect → result ack → reject unload → %MW113 echo → home → next load.
* An empty-plate cycle.
* A forced sequence collision with %MW111, which was skipped.
* PLC STOP / RUN detection.
* ALARMA 3 display.
* Only unit 1 was used. The only writes were %MW100–105 and the %MW112 probe.
