# Integración con la celda: PLC, cobot y ESP32

La retroalimentación de la propuesta pidió agregar **el riesgo de integrar el PLC y el brazo robótico**. Este
documento describe cómo se integró la celda, qué riesgos aparecieron y cómo se controlaron.

## 1. Red y protocolos

| Enlace | Protocolo | Dirección / puerto | Quién inicia |
|---|---|---|---|
| PC ↔ PLC | Modbus TCP (FC16 escritura, FC03 lectura), cada 250 ms | PLC `10.40.43.150:502`, unit ID 1 | PC (cliente) |
| Cobot ↔ PLC | Modbus TCP | mismo PLC; registros `%MW230–237` | Dobot (cliente, `src1.lua`) |
| PC ↔ tornamesa | Serial 115200 baud, comandos de 1 carácter | COM (USB) | PC |
| PC ↔ luz | Serial 115200 baud | COM (USB) | PC |
| PC ↔ cámara | USB (UVC), 1920×1080 | – | PC |

Es una red aislada del laboratorio (`10.40.43.0/24`): el Dobot en `.5`, el PLC en `.150` y la PC en una IP fija del
mismo segmento. Nada sale a internet.

## 2. PLC Schneider TM221CE24T

* Programa: [`plc/Proyecto_PIA_Safe.smbp`](../plc/Proyecto_PIA_Safe.smbp) (EcoStruxure Machine Expert – Basic,
  proyecto "Demostraciones"). Versión imprimible con la configuración, la tabla de símbolos y todos los rungs:
  [`plc/Programa_PLC_TM221_Demostraciones.pdf`](../plc/Programa_PLC_TM221_Demostraciones.pdf) (63 páginas).
* Entradas físicas usadas: `%I0.0 SENSOR_1` (presencia en la banda), `%I0.3 BTN_START`, `%I0.4 BTN_STOP`.
* El PLC es **el coordinador de la celda**: reconoce la pieza en la banda, ordena trabajos al cobot, concede el giro
  de la mesa a la PC y decide el destino de la pieza según el resultado de la IA.
* Mapa completo de registros, handshakes y ciclo: [`inspection_app/PLC_REGISTERS.md`](../inspection_app/PLC_REGISTERS.md).

Códigos de alarma (`%MW222`): 0 ok · 1 pieza no tomada · 2 atasco · **3 altura no corresponde al tipo** ·
4 almacén lleno · 5 error del Dobot · **6 PC sin respuesta** (watchdog de 2 s sobre el heartbeat `%MW105`).

## 3. Cobot Dobot Magician E6 (Lua)

| Archivo | Función |
|---|---|
| [`cobot/global.lua`](../cobot/global.lua) | Configuración: IP del PLC, registros, `USAR_EN_MARCHA`, `MODO_PRUEBA` (recorre todos los puntos sin PLC) |
| [`cobot/src1.lua`](../cobot/src1.lua) | Hilo de comunicación: se conecta por Modbus (con reconexión), lee el trabajo `%MW230–234` y lo deja en un buzón |
| [`cobot/src0.lua`](../cobot/src0.lua) | Hilo de movimiento (el único que puede llamar `MovJ`/`MovL`): ejecuta el trabajo y escribe la secuencia terminada en `%MW236`, o un error en `%MW237` |

Trabajos: **1** tomar en la banda (según la altura medida) · **2** cargar la mesa · **3** mesa → destino (descarte,
estación o almacén por tipo) · **4** almacén → estación · **5** reposo.

**Corredor seguro:** el brazo solo se mueve en línea directa entre pares de puntos permitidos (HOME, sobre el
sensor, intermedio, sobre la mesa, descarte, estaciones, almacenes 1–3). Para llegar más lejos encadena tramos
por el camino más corto. Así no puede cruzar sobre la tornamesa mientras gira.

## 4. ESP32

Código y cableado en [`esp32_firmware/README.md`](../esp32_firmware/README.md).

* **Tornamesa** (`esp32_turntable/servo_base.ino`): servo de rotación continua MG996R por tiempo (7 pasos de 45° y
  regreso), sensor IR para home, parada de emergencia por software `s`. Responde `K` en cada posición, `HOK` al
  llegar a home, `AT`/`AF` (alineado / no alineado) y `E` si falla.
* **Luz** (`esp32_lighting/flashlight.ino`): 9 WS2812B, `o`/`f`. La luz se enciende siempre para las 8 fotos,
  porque el chequeo de color necesita la iluminación de referencia.

## 5. Riesgos de integración y cómo se controlaron

| Riesgo | Control implementado | Dónde |
|---|---|---|
| La mesa gira con el brazo dentro | La PC pide permiso (`%MW104`) y solo gira cuando el PLC lo concede (`%MW114`); el PLC no concede mientras el cobot carga, descarga o está en error | `plc.py`, rungs 9, 87–88 |
| La PC se cuelga y el PLC sigue esperando un resultado | Heartbeat a 4 Hz y watchdog de 2 s en el PLC → **ALARMA 6** | `plc.py`, rungs 6–8 |
| El PLC está en STOP pero responde Modbus | Sonda en `%MW112` cada 2 s: si el valor escrito no se sobrescribe, la PC muestra **PROGRAMA DEL PLC DETENIDO** y bloquea todo movimiento | `plc.py` |
| El resultado se pierde o se lee dos veces | Número de secuencia por resultado (`%MW102`), que el PLC confirma copiándolo en `%MW111`; nunca se repite | `plc.py`, rung 12 |
| El resultado sale antes de que la mesa esté en home | El resultado se escribe **solo después** de `HOK`; si el regreso falla, no se envía nada y el ciclo queda interrumpido | `ui/app.py` (prueba en línea: ciclo #35) |
| La IA se equivoca de tipo de pieza → agarre a la altura equivocada | Umbral de confianza (70 %) → revisión del operador; además, el PLC compara el tipo con la altura medida en la banda → **ALARMA 3** | `ai.py`, rung 45 |
| La IA dice "vacío" con una pieza encima | El plato vacío nunca se acepta automáticamente: el operador lo confirma 3 veces | `ui/app.py` |
| El plato no está alineado al iniciar | La ESP32 rechaza `g` con `AF`; no se toman fotos | firmware (prueba en línea: intentos #2 y #8) |
| Paro durante el movimiento | Botón STOP / Esc siempre activo → `s` a la ESP32; después de un STOP, HOME obligatorio | `esp32.py` |
| Seguridad de las personas | **El software no es una función de seguridad.** La celda mantiene su paro de emergencia cableado y la zona delimitada | celda |

## 6. Cómo se probó

1. **Contra un emulador de los rungs del PLC por Modbus TCP real** (ver "Tested" en `PLC_REGISTERS.md`): ciclos
   completos, plato vacío, colisión forzada de secuencia, STOP/RUN del PLC, ALARMA 3.
2. **`MODO_PRUEBA` del cobot:** recorre el corredor y todos los puntos sin el PLC.
3. **Modo DEMO** de la interfaz: hardware real (mesa, luz, cámara, modelo) sin PLC ni cobot.
4. **Prueba de extremo a extremo** en la línea (30-nov-2026): 35 piezas. Ver [resultados.md §7](resultados.md#7-prueba-en-la-línea-real-30-nov-2026).
