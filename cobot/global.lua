-- This file is only used to define variables and sub functions.
--peticion = {}
--banda = 1

-- === CONFIGURACIÓN

-- Red: el M221 es el servidor Modbus TCP en ETH1; el Dobot es el cliente (maestro)
PLC_IP   = "10.40.43.150"
PLC_PORT = 502
PLC_UNIT = 1                 -- el M221 responde a %MW y %M con cualquier ID excepto 255

-- Coil del PLC con la celda en marcha (%M0 EN_MARCHA = coil 0).
-- true: el Dobot solo EMPIEZA un trabajo con la celda en marcha (BTN_STOP también
-- detiene el brazo al terminar el movimiento en curso). false: no se lee el coil.
USAR_EN_MARCHA = true
COIL_EN_MARCHA = 0

-- MODO_PRUEBA = true: src0 recorre el corredor y todos los puntos SIN el PLC
-- (src1 se conecta y lee, pero no entrega trabajos). false = operación normal.
MODO_PRUEBA = false


-- =============================================================== (no cambiar desde aquí)

-- Registros del PLC (holding registers = %MW)
REG_JOB   = 230              -- %MW230..234: JOB, ARG1, ARG2, ARG3, SEQ
REG_DONE  = 236              -- %MW236: el Dobot escribe aquí la SEQ terminada
REG_ERROR = 237              -- %MW237: 0 = ok, 1 = error

-- Buzón entre hilos. src1 escribe el trabajo y DESPUÉS suma 1 a PEDIDO;
-- src0 lo ejecuta y al terminar iguala ATENDIDO = PEDIDO.
JOB_T, JOB_A1, JOB_A2, JOB_A3 = 0, 0, 0, 0
JOB_SEQ   = 0                -- SEQ del PLC del trabajo entregado (para confirmarlo)
PEDIDO    = 0
ATENDIDO  = 0
HECHO_ERR = 0                -- resultado del último trabajo: 0 ok, 1 error

-- Estado (lo escribe un hilo y lo puede mirar el otro)
LISTO     = false            -- src0 validó puntos y corredor y está esperando trabajos
PLC_OK    = false            -- src1 tiene comunicación con el PLC
EN_MARCHA = false            -- último valor leído del coil %M0

function Log(texto)
  if Print ~= nil then Print(texto) else print(texto) end
end










