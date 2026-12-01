# Cobot Dobot Magician E6 (Lua 5.4, DobotStudio Pro)

| Archivo | Hilo | Función |
|---|---|---|
| `global.lua` | – | Configuración: IP/puerto/unit del PLC, registros Modbus, `USAR_EN_MARCHA`, `MODO_PRUEBA` |
| `src0.lua` | principal | Único hilo con movimiento (`MovJ`/`MovL`): corredor seguro y trabajos 1–5 |
| `src1.lua` | secundario | Comunicación Modbus TCP con el PLC (reconexión automática), buzón de trabajos para `src0` |

Los puntos (`P1`, `P8`, `P21`…) se enseñan en DobotStudio Pro sobre la celda real: los scripts los referencian por
nombre. Para probar los movimientos sin PLC, poner `MODO_PRUEBA = true` en `global.lua`.

Detalle de trabajos y corredor seguro: [docs/integracion.md §3](../docs/integracion.md#3-cobot-dobot-magician-e6-lua).
