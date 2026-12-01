-- Version: Lua 5.4.4
-- This thread is the main thread and can call any commands.
-- =====================================================================================
-- src0.lua  -  Hilo principal: mueve el brazo (único hilo que puede llamar MovJ / MovL)
--
-- Usa los puntos enseñados 
--
--   JOB 1  tomar en banda       ARG1 = altura medida (1 chasis, 2 base/asientos)
--   JOB 2  cargar mesa          ARG1 = altura de la pieza que lleva
--   JOB 3  mesa -> destino      ARG1 = destino (0 descarte, 1..3 estación, 11..13 almacén)
--                               ARG2 = tipo (1 base, 2 asientos, 3 chasis)
--                               ARG3 = altura medida en la banda (1 alta, 2 baja)
--   JOB 4  almacén -> estación  ARG1 = slot (1..3), ARG2 = estación (1..3), ARG3 = tipo (2 o 3)
--   JOB 5  reposo               (si lleva pieza, la tira en descarte y va a HOME)
--
-- la red está en global.lua
-- =====================================================================================


-- =============================================================== 1. CORREDOR SEGURO
-- Puntos seguros del corredor.
local CORREDOR = {
  {"HOME",               P1},
  {"ABOVE_SENSOR",       P21},
  {"SAFE_ALL",           P8},    -- intermedio hacia la mesa de inspección
  {"ABOVE_INSPECTOR_AB", P25},   -- también es la salida del plato: fuera de la zona de giro
  {"TRASH_ABOVE",        P26},
  {"ENSAMBLE_SAFE",      P53},   -- 1_2_ENSAMBLE_SAFE: entrada y salida de las 3 estaciones
  {"3_SAFE",             P28},   -- entrada y salida del almacén 3 (el más cercano)
  {"2_SAFE",             P31},   -- entrada y salida del almacén 2
  {"1_SAFE",             P34},   -- entrada y salida del almacén 1 (el más lejano)
}

-- Tramos permitidos: el brazo solo se mueve directo entre dos puntos que estén en la
-- misma línea. Para ir más lejos encadena tramos (siempre el camino con menos tramos).
-- "ida y vuelta": se puede recorrer en los dos sentidos.
-- "solo ida":     solo del primero al segundo.
-- Flujo de la celda: todo pasa por HOME.
--   banda:            HOME - ABOVE_SENSOR
--   mesa y descarte:  HOME - SAFE_ALL - ABOVE_INSPECTOR_AB - TRASH_ABOVE
--   ensamble:         HOME - 1_2_ENSAMBLE_SAFE
--   almacén:          HOME - #_SAFE
--   almacén -> ensamble (trabajo 4): #_SAFE -> 1_2_ENSAMBLE_SAFE, sin pasar por HOME
local TRAMOS = {
  {"HOME",               "ABOVE_SENSOR",       "ida y vuelta"},
  {"HOME",               "SAFE_ALL",           "ida y vuelta"},
  {"SAFE_ALL",           "ABOVE_INSPECTOR_AB", "ida y vuelta"},
  {"ABOVE_INSPECTOR_AB", "TRASH_ABOVE",        "ida y vuelta"},
  {"HOME",               "ENSAMBLE_SAFE",      "ida y vuelta"},
  {"HOME",               "1_SAFE",             "ida y vuelta"},
  {"HOME",               "2_SAFE",             "ida y vuelta"},
  {"HOME",               "3_SAFE",             "ida y vuelta"},
  {"1_SAFE",             "ENSAMBLE_SAFE",      "solo ida"},
  {"2_SAFE",             "ENSAMBLE_SAFE",      "solo ida"},
  {"3_SAFE",             "ENSAMBLE_SAFE",      "solo ida"},
}


-- =============================================================== 2. PUNTOS DE TRABAJO

-- Banda, plato de inspección y descarte (ALTA = chasis, BAJA = base o asientos)
local PUNTO = {
  BANDA_ALTA      = P22,   -- PICK_SENS_TOP     tomar el chasis en el sensor
  BANDA_BAJA      = P37,   -- BOT_MID_SEN_PICK  tomar base o asientos en el sensor
  MESA_DEJAR_ALTA = P23,   -- TOP_INS_LEAVE     dejar el chasis en el plato
  MESA_DEJAR_BAJA = P38,   -- BOT_MID_INS       dejar base o asientos en el plato
  MESA_TOMAR_ALTA = P24,   -- TOP_PICK_INS      tomar el chasis del plato
  MESA_TOMAR_BAJA = P39,   -- BOT_INS_PICK      tomar base o asientos del plato
  DESCARTE        = P27,   -- THROW             soltar los descartes
}

-- Estaciones de ensamble: [estación] = { [1] base, [2] asientos, [3] chasis }
local ESTACION = {
  [1] = { [1] = P54, [2] = P57, [3] = P64 },   -- 1_BOT_ENS, 1_MID_ENS, 1_TOP_ENS
  [2] = { [1] = P52, [2] = P58, [3] = P65 },   -- 2_BOT_ENS, 2_MID_ENS, 2_TOP_ENS
  [3] = { [1] = P50, [2] = P59, [3] = P66 },   -- 3_BOT_ENS, 3_MID_ENS, 3_TOP_ENS
}

-- Almacén: [slot] = { DEJAR y TOMAR por tipo: [2] asientos, [3] chasis }
-- (la base no se guarda en el almacén: el PLC la manda a una estación o a descarte)
local ALMACEN = {
  [1] = { DEJAR = { [2] = P44, [3] = P35 }, TOMAR = { [2] = P45, [3] = P36 } },  -- 1_MID_STORE/1_TOP_STORE, 1_MID_ST_PICK/1_TOP_ST_PICK
  [2] = { DEJAR = { [2] = P42, [3] = P32 }, TOMAR = { [2] = P43, [3] = P33 } },  -- 2_...
  [3] = { DEJAR = { [2] = P40, [3] = P29 }, TOMAR = { [2] = P41, [3] = P30 } },  -- 3_...
}


-- =============================================================== 3. ENTRADA Y SALIDA DE CADA ZONA
-- { desde qué punto del corredor va al punto de trabajo, a qué punto sube después }
--   banda:    ABOVE_SENSOR -> PICK_SENS_TOP -> ABOVE_SENSOR
--   estación: 1_2_ENSAMBLE_SAFE -> 2_BOT_ENS -> 1_2_ENSAMBLE_SAFE
--   almacén:  1_SAFE -> 1_MID_STORE -> 1_SAFE
-- Si entrada y salida son el mismo punto, baja y sube en línea recta (MovL).
-- Si son distintos, va al punto de trabajo con MovJ y sube a la salida con MovL.
local ZONA = {
  BANDA    = {"ABOVE_SENSOR",       "ABOVE_SENSOR"},
  MESA     = {"ABOVE_INSPECTOR_AB", "ABOVE_INSPECTOR_AB"},
  DESCARTE = {"TRASH_ABOVE",        "TRASH_ABOVE"},
  HOME     = {"HOME",               "HOME"},
  EST1     = {"ENSAMBLE_SAFE",      "ENSAMBLE_SAFE"},
  EST2     = {"ENSAMBLE_SAFE",      "ENSAMBLE_SAFE"},
  EST3     = {"ENSAMBLE_SAFE",      "ENSAMBLE_SAFE"},
  ALM1     = {"1_SAFE",             "1_SAFE"},
  ALM2     = {"2_SAFE",             "2_SAFE"},
  ALM3     = {"3_SAFE",             "3_SAFE"},
}

-- Al terminar los trabajos 3 y 4 (pieza ya colocada), regresar a HOME (true) o quedarse en
-- el punto de salida de la zona donde dejó la pieza (false).
local TERMINAR_EN_HOME = true

-- Al arrancar (o después de un error) el brazo sube en vertical esta cantidad (mm) desde donde
-- esté, sin pasar de la altura del punto del corredor más cercano, y después entra a ese punto.
local SUBIR_AL_ARRANCAR = 60


-- =============================================================== 4. VENTOSA Y VELOCIDAD

-- Ventosa con dos salidas: VACÍO (succiona) y SOPLO (presión).
--   tomar:  vacío ON y se queda encendido mientras lleva la pieza
--   soltar: vacío OFF -> soplo ON -> espera -> soplo OFF
-- Si las salidas son de la herramienta (Tool I/O), cambien DO por ToolDO en ventosa() (abajo).
local DO_VACIO    = 2             -- salida digital del vacío      (revisar en DobotStudio Pro)
local DO_SOPLO    = 1             -- salida digital del soplo      (revisar en DobotStudio Pro)
local T_VACIO_ON  = 400           -- ms con vacío antes de subir, para que la pieza quede sujeta
local T_SOPLO     = 300           -- ms de soplo para despegar la pieza
local T_SOLTAR    = 200           -- ms después de apagar el soplo, antes de subir
-- Velocidad de cada movimiento, en % de la máxima (1 a 100). La velocidad real es
-- este valor POR la velocidad global de DobotStudio Pro: v = 50 con global 50 % = 25 %.
-- a = aceleración en % (1 a 100).
local VEL        = {v = 50, a = 50}   -- operación normal
local VEL_PRUEBA = {v = 35, a = 30}   -- modo prueba, al bajar a cada punto de trabajo
-- MODO_PRUEBA (recorrido sin PLC) se activa en global.lua


-- =============================================================== (no cambiar desde aquí)

local log = Log                      -- definido en global.lua

local function poseDe(p)
  if type(p) ~= "table" then return nil end
  if type(p.pose) == "table" then return p.pose end
  if type(p[1]) == "number" then return p end
  return nil
end

-- ---------- validar que todos los puntos existan (dice cuáles faltan)
local faltan = {}
local function revisar(nombre, p)
  if poseDe(p) == nil then table.insert(faltan, nombre) end
end
local IDX = {}
for i, par in ipairs(CORREDOR) do
  revisar("CORREDOR " .. par[1], par[2])
  IDX[par[1]] = i
end
local VECINOS = {}
for i = 1, #CORREDOR do VECINOS[i] = {} end
for _, t in ipairs(TRAMOS) do
  local a, b = IDX[t[1]], IDX[t[2]]
  if a == nil or b == nil then
    table.insert(faltan, "TRAMO " .. t[1] .. " - " .. t[2] .. " (nombre que no está en el corredor)")
  elseif t[3] ~= "ida y vuelta" and t[3] ~= "solo ida" then
    table.insert(faltan, "TRAMO " .. t[1] .. " - " .. t[2] .. " (el sentido debe ser \"ida y vuelta\" o \"solo ida\")")
  else
    table.insert(VECINOS[a], b)
    if t[3] == "ida y vuelta" then table.insert(VECINOS[b], a) end
  end
end

-- Camino con menos tramos entre dos puntos del corredor (lista de índices, sin el origen)
local function ruta(desde, hasta)
  if desde == hasta then return {} end
  local previo, cola, k = {[desde] = desde}, {desde}, 1
  while k <= #cola do
    local u = cola[k]; k = k + 1
    for _, v in ipairs(VECINOS[u]) do
      if previo[v] == nil then
        previo[v] = u
        if v == hasta then
          local camino, x = {}, hasta
          while x ~= desde do table.insert(camino, 1, x); x = previo[x] end
          return camino
        end
        table.insert(cola, v)
      end
    end
  end
  return nil
end
if #faltan == 0 then
  for i = 2, #CORREDOR do
    if ruta(i, 1) == nil then
      table.insert(faltan, "CORREDOR " .. CORREDOR[i][1] .. " sin tramos para regresar a " .. CORREDOR[1][1])
    end
  end
  for zona, es in pairs(ZONA) do
    if IDX[es[1]] ~= nil and ruta(1, IDX[es[1]]) == nil then
      table.insert(faltan, "ZONA " .. zona .. " (no hay tramos de " .. CORREDOR[1][1] .. " a " .. es[1] .. ")")
    end
  end
end
for k, p in pairs(PUNTO) do revisar(k, p) end
for e = 1, 3 do
  for t = 1, 3 do revisar("ESTACION " .. e .. " tipo " .. t, ESTACION[e] and ESTACION[e][t]) end
end
for s = 1, 3 do
  for _, accion in ipairs({"DEJAR", "TOMAR"}) do
    for t = 2, 3 do
      revisar("ALMACEN " .. s .. " " .. accion .. " tipo " .. t, ALMACEN[s] and ALMACEN[s][accion] and ALMACEN[s][accion][t])
    end
  end
end
for zona, es in pairs(ZONA) do
  for _, nodo in ipairs(es) do
    if IDX[nodo] == nil then table.insert(faltan, "ZONA " .. zona .. " (" .. nodo .. " no está en el corredor)") end
  end
end
if #faltan > 0 then
  log("Faltan puntos o hay errores: " .. table.concat(faltan, ", "))
  error("Programa detenido: revisen las secciones 1 a 3")
end

-- ---------- movimiento
local nodo = nil                 -- punto del corredor donde está el brazo (nil = desconocido)
local cargando = false

local function opcionesDe(p)
  local o = {}
  for k, v in pairs(VEL) do o[k] = v end
  if type(p) == "table" then
    if p.user ~= nil then o.user = p.user end      -- respeta el sistema de usuario y herramienta
    if p.tool ~= nil then o.tool = p.tool end      -- con el que se guardó el punto
  end
  return o
end

local function irNodo(i)
  if MODO_PRUEBA then log("  corredor: " .. CORREDOR[i][1]) end
  MovJ(CORREDOR[i][2], opcionesDe(CORREDOR[i][2]))   -- el punto enseñado completo (con sus ángulos)
  nodo = i
end

-- Posición desconocida (arranque o después de un error): subir un poco en vertical desde
-- donde esté y entrar por el punto seguro más cercano.
local function entrarAlCorredor()
  local ok, pose = pcall(function()
    local g = GetPose()
    return (type(g) == "table" and type(g.pose) == "table") and g.pose or g
  end)
  if ok and type(pose) == "table" and type(pose[1]) == "number" then
    local mejor, dmin = 1, nil
    for i, par in ipairs(CORREDOR) do
      local s = poseDe(par[2])
      local d = (s[1] - pose[1]) ^ 2 + (s[2] - pose[2]) ^ 2
      if dmin == nil or d < dmin then mejor, dmin = i, d end
    end
    local zSubir = math.min(poseDe(CORREDOR[mejor][2])[3], pose[3] + SUBIR_AL_ARRANCAR)
    if zSubir > pose[3] then
      local arriba = {}
      for k = 1, #pose do arriba[k] = pose[k] end
      arriba[3] = zSubir
      log(string.format("Posición desconocida: sube en vertical de z=%.1f a z=%.1f", pose[3], zSubir))
      MovL({pose = arriba}, opcionesDe(nil))
    end
    log("Posición desconocida: entra al corredor por " .. CORREDOR[mejor][1])
    irNodo(mejor)
    return
  end
  log("Posición desconocida y sin GetPose: va directo a " .. CORREDOR[1][1] .. " (revisen que el camino esté libre)")
  irNodo(1)
end

-- Llega al punto del corredor de una zona siguiendo los tramos permitidos
local function irA(zona)
  if nodo == nil then entrarAlCorredor() end
  for _, i in ipairs(ruta(nodo, IDX[ZONA[zona][1]])) do irNodo(i) end
end

local function esperarFin()
  if Sync ~= nil then Sync() else Wait(200) end
end

local function ventosa(salida, estado)
  DO(salida, estado)              -- salidas de la herramienta: ToolDO(salida, estado)
end

-- Toma la pieza: succiona y deja el vacío encendido
local function succionar()
  esperarFin()                    -- el brazo ya llegó al punto
  ventosa(DO_SOPLO, OFF)
  ventosa(DO_VACIO, ON)
  Wait(T_VACIO_ON)
end

-- Suelta la pieza: apaga el vacío, sopla y apaga el soplo
local function soltarPieza()
  esperarFin()
  ventosa(DO_VACIO, OFF)
  ventosa(DO_SOPLO, ON)
  Wait(T_SOPLO)
  ventosa(DO_SOPLO, OFF)
  Wait(T_SOLTAR)
end

-- Todo apagado, sin soplar (al arrancar, o antes de intentar otra toma en la banda)
local function apagarVentosa()
  esperarFin()
  ventosa(DO_VACIO, OFF)
  ventosa(DO_SOPLO, OFF)
end

-- Va de la entrada de la zona al punto de trabajo p, hace la acción y sube a la salida
local function enPunto(zona, p, accion)
  irA(zona)
  local entrada, salida = IDX[ZONA[zona][1]], IDX[ZONA[zona][2]]
  if entrada == salida then
    MovL(p, opcionesDe(p))                             -- baja en línea recta
  else
    MovJ(p, opcionesDe(p))                             -- de HOME al punto de trabajo
  end
  accion()
  if MODO_PRUEBA and entrada ~= salida then log("  corredor: " .. CORREDOR[salida][1]) end
  MovL(CORREDOR[salida][2], opcionesDe(CORREDOR[salida][2]))          -- sube a la salida
  nodo = salida
end

local function tomar(zona, p)
  enPunto(zona, p, succionar)
  cargando = true
end

local function dejar(zona, p)
  enPunto(zona, p, soltarPieza)
  cargando = false
end

local function alta(a) return a == 1 end           -- código de altura: 1 = chasis (alta)

-- ---------- trabajos
local function ejecutar(job, a1, a2, a3)
  if job == 1 then                                   -- tomar en banda
    if a1 ~= 1 and a1 ~= 2 then return false end
    apagarVentosa()                                  -- si la toma alta no agarró nada
    tomar("BANDA", alta(a1) and PUNTO.BANDA_ALTA or PUNTO.BANDA_BAJA)
    -- queda en ABOVE_SENSOR; el PLC lee el sensor para saber si la pieza subió

  elseif job == 2 then                               -- cargar mesa
    if a1 ~= 1 and a1 ~= 2 then return false end
    dejar("MESA", alta(a1) and PUNTO.MESA_DEJAR_ALTA or PUNTO.MESA_DEJAR_BAJA)
    -- termina en ABOVE_INSPECTOR_AB, fuera de la zona de giro, ANTES de confirmar

  elseif job == 3 then                               -- mesa -> destino
    if a2 < 1 or a2 > 3 then return false end
    -- Altura de agarre = altura MEDIDA en la banda (ARG3), no el tipo de la visión.
    -- Plato vacío (el inspector manda REJECT + tipo 3): baja, no toma nada y va a descarte.
    local esAlta = (a2 == 3)
    if a3 == 1 or a3 == 2 then esAlta = alta(a3) end
    tomar("MESA", esAlta and PUNTO.MESA_TOMAR_ALTA or PUNTO.MESA_TOMAR_BAJA)
    if a1 == 0 then
      dejar("DESCARTE", PUNTO.DESCARTE)
    elseif a1 >= 1 and a1 <= 3 then
      dejar("EST" .. a1, ESTACION[a1][a2])
    elseif a1 >= 11 and a1 <= 13 and (a2 == 2 or a2 == 3) then
      dejar("ALM" .. (a1 - 10), ALMACEN[a1 - 10].DEJAR[a2])
    else
      dejar("DESCARTE", PUNTO.DESCARTE)              -- destino inválido: no dejar la pieza colgando
      irA("HOME")
      return false
    end
    if TERMINAR_EN_HOME then irA("HOME") end

  elseif job == 4 then                               -- almacén -> estación
    if a1 < 1 or a1 > 3 or a2 < 1 or a2 > 3 or (a3 ~= 2 and a3 ~= 3) then return false end
    tomar("ALM" .. a1, ALMACEN[a1].TOMAR[a3])
    dejar("EST" .. a2, ESTACION[a2][a3])
    if TERMINAR_EN_HOME then irA("HOME") end

  elseif job == 5 then                               -- reposo
    if cargando then
      irA("DESCARTE")
      enPunto("DESCARTE", PUNTO.DESCARTE, soltarPieza)
      cargando = false
    else
      apagarVentosa()
    end
    irA("HOME")

  else
    return false
  end

  esperarFin()                                       -- confirmar solo con el brazo detenido
  return true
end

-- ---------- modo prueba: recorrer corredor y puntos sin PLC (sin piezas en la celda)
local function recorrido()
  log("MODO PRUEBA: cada tramo del corredor en su sentido permitido, saliendo de HOME")
  apagarVentosa()
  entrarAlCorredor()
  irA("HOME")
  for _, t in ipairs(TRAMOS) do                       -- al regresar a HOME recorre la vuelta
    for _, j in ipairs(ruta(nodo, IDX[t[1]])) do irNodo(j) end
    irNodo(IDX[t[2]])
    irA("HOME")
  end
  local visitas = {
    {"BANDA", PUNTO.BANDA_ALTA, "BANDA_ALTA"}, {"BANDA", PUNTO.BANDA_BAJA, "BANDA_BAJA"},
    {"MESA", PUNTO.MESA_DEJAR_ALTA, "MESA_DEJAR_ALTA"}, {"MESA", PUNTO.MESA_DEJAR_BAJA, "MESA_DEJAR_BAJA"},
    {"MESA", PUNTO.MESA_TOMAR_ALTA, "MESA_TOMAR_ALTA"}, {"MESA", PUNTO.MESA_TOMAR_BAJA, "MESA_TOMAR_BAJA"},
    {"DESCARTE", PUNTO.DESCARTE, "DESCARTE"},
  }
  for e = 1, 3 do
    for t = 1, 3 do table.insert(visitas, {"EST" .. e, ESTACION[e][t], "ESTACION " .. e .. " tipo " .. t}) end
  end
  for s = 1, 3 do
    for t = 2, 3 do
      table.insert(visitas, {"ALM" .. s, ALMACEN[s].DEJAR[t], "ALMACEN " .. s .. " DEJAR tipo " .. t})
      table.insert(visitas, {"ALM" .. s, ALMACEN[s].TOMAR[t], "ALMACEN " .. s .. " TOMAR tipo " .. t})
    end
  end
  local lento = VEL
  VEL = VEL_PRUEBA
  for n, par in ipairs(visitas) do
    local q = poseDe(par[2])
    log(string.format("Punto %d de %d: %s (x=%.1f y=%.1f z=%.1f)", n, #visitas, par[3], q[1], q[2], q[3]))
    enPunto(par[1], par[2], function() Wait(1000) end)
  end
  VEL = lento
  irA("HOME")
  esperarFin()
  log("MODO PRUEBA terminado: corredor y " .. #visitas .. " puntos alcanzados")
end

-- ---------- lazo principal
if MODO_PRUEBA then
  recorrido()
else
  LISTO = true
  log("src0 listo: esperando trabajos del PLC")
  while true do
    if PEDIDO ~= ATENDIDO then
      local job, a1, a2, a3 = JOB_T, JOB_A1, JOB_A2, JOB_A3
      log("Trabajo " .. job .. " (" .. a1 .. ", " .. a2 .. ", " .. a3 .. ") seq=" .. JOB_SEQ)
      local ok, resultado = pcall(ejecutar, job, a1, a2, a3)
      if ok and resultado == true then
        HECHO_ERR = 0
      else
        HECHO_ERR = 1
        nodo = nil                                     -- posición incierta: reentra por el corredor
        log("Trabajo " .. job .. " falló: " .. tostring(resultado))
      end
      ATENDIDO = PEDIDO                                -- al final: src1 confirma al PLC
    end
    Wait(20)
  end
end